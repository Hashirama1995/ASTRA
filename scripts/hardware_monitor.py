"""Read-only, one-second Windows telemetry on A:. No load generator."""
import csv
import ctypes as c
from datetime import datetime
import os
from pathlib import Path
import subprocess
import sys
import time

from local_ai import exclusive_file, LockBusy
from sensor_sources import msi, hwinfo, k

BASE=Path(__file__).resolve().parents[1]/'05-monitor'
LOGS=BASE/'logs'
LOCK=BASE/'monitor.lock'
STOP=BASE/'stop.request'
QUERY='temperature.gpu,temperature.memory,fan.speed,power.draw,power.limit,clocks.current.graphics,clocks.current.memory,utilization.gpu,utilization.memory,memory.used,memory.total,clocks_event_reasons.active,clocks_event_reasons.sw_power_cap,clocks_event_reasons.hw_slowdown,clocks_event_reasons.hw_thermal_slowdown,clocks_event_reasons.hw_power_brake_slowdown'
FIELDS='gpu_C mem_C fan_pct gpu_W limit_W gfx_MHz mem_MHz gpu_pct memory_util_pct vram_MiB total_vram_MiB reasons power_cap hw_slow thermal_slow power_brake'.split()
HEADER=['time',*FIELDS,*'cpu_pct ram_free_MiB cpu_C cpu_W fan1_rpm fan2_rpm hotspot_C hwinfo_age_s msi_age_s errors'.split()]

RAILS={'GPU PCIe +12V Input Voltage':'slot_V','GPU PCIe +12V Input Power':'slot_W',
       'GPU 8-pin #1 Input Voltage':'pin1_V','GPU 8-pin #2 Input Voltage':'pin2_V',
       'GPU 8-pin #1 Input Power':'pin1_W','GPU 8-pin #2 Input Power':'pin2_W',
       'GPU Fan1':'fan1_rpm','GPU Fan2':'fan2_rpm','GPU Core Voltage':'core_V'}
HEADER+=['slot_V','slot_W','pin1_V','pin2_V','pin1_W','pin2_W','core_V','back_max_C','board12_V','mos_C']

def times():
    idle,kern,user=[c.c_ulonglong() for _ in range(3)]
    if not k.GetSystemTimes(c.byref(idle),c.byref(kern),c.byref(user)):
        raise c.WinError()
    return idle.value,kern.value+user.value

def sample(prev):
    row={name:'' for name in HEADER}
    row['time']=datetime.now().astimezone().isoformat(timespec='milliseconds')
    errors=[]
    idle,total=times()
    if total>prev[1]:
        row['cpu_pct']=round(100*(1-(idle-prev[0])/(total-prev[1])),1)
    memory=(c.c_ulonglong*8)()
    memory[0]=64
    if k.GlobalMemoryStatusEx(c.byref(memory)):
        row['ram_free_MiB']=memory[2]//1048576
    try:
        out=subprocess.check_output(['nvidia-smi','-i','0','--query-gpu='+QUERY,'--format=csv,noheader,nounits'],
            stderr=subprocess.STDOUT,timeout=3,creationflags=subprocess.CREATE_NO_WINDOW).decode('ascii','replace')
        row.update(zip(FIELDS,[v.strip() for v in out.strip().split(',')],strict=True))
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        errors.append(type(exc).__name__)
    for name,get in [('msi',msi),('hwinfo',hwinfo)]:
        try:
            values=get()
            if not values:
                continue
            age=round(time.time()-values['stamp'],1)
            row[name+'_age_s']=age
            if abs(age)>10:
                errors.append(name+' stale')
                continue
            if name=='msi':
                for col,label in [('cpu_C','CPU temperature'),('cpu_W','CPU power'),('fan1_rpm','GPU2 fan tachometer'),('fan2_rpm','GPU2 fan tachometer 2')]:
                    row[col]=values.get(label,'')
            else:
                back=[]
                for key,val in values.items():
                    label=key.lower()
                    sensor=key.split(' | ')[-1]
                    if '3090' in label and sensor in RAILS:
                        row[RAILS[sensor]]=val
                    if '3090' in label and label.endswith('temperature back'):
                        back.append(val)
                    if 'nuvoton' in label and sensor in ('+12V','MOS'):
                        row['board12_V' if sensor=='+12V' else 'mos_C']=val
                    if '3090' in label and 'hot spot' in label:
                        row['hotspot_C']=val
                    if '3090' in label and 'memory junction' in label:
                        row['mem_C']=val
                    if '9900x' in label and 'cpu (tctl/tdie)' in label:
                        row['cpu_C']=val
                    if '9900x' in label and 'cpu package power' in label:
                        row['cpu_W']=val
                row['back_max_C']=max(back,default='')
        except Exception as exc:
            errors.append(name+' '+type(exc).__name__)
    row['errors']=' '.join(errors)
    return row,(idle,total)

def active():
    try:
        with exclusive_file(LOCK):
            return False
    except LockBusy:
        return True

def record():
    with exclusive_file(LOCK):
        STOP.unlink(missing_ok=True)
        prior=times()
        due=time.monotonic()
        while not STOP.exists():
            file=LOGS/datetime.now().strftime('sensors-%Y%m%d-v2.csv')
            with file.open('a',encoding='utf-8',newline='') as stream:
                writer=csv.DictWriter(stream,fieldnames=HEADER,delimiter=';')
                if not stream.tell():
                    writer.writeheader()
                while not STOP.exists() and file.name==datetime.now().strftime('sensors-%Y%m%d-v2.csv'):
                    row,prior=sample(prior)
                    writer.writerow(row)
                    stream.flush()
                    os.fsync(stream.fileno())
                    due=max(due+1,time.monotonic())
                    time.sleep(max(0,due-time.monotonic()))

def main(action):
    LOGS.mkdir(exist_ok=True,parents=True)
    if action=='worker':
        return record()
    if action=='start' and not active():
        with (BASE/'worker.log').open('ab') as out:
            p=subprocess.Popen([sys.executable,'-B',__file__,'worker'],cwd=BASE,stdin=subprocess.DEVNULL,
                  stdout=out,stderr=out,creationflags=subprocess.CREATE_NO_WINDOW)
        for _ in range(50):
            if active():break
            if p.poll() is not None:raise SystemExit('See 05-monitor/worker.log')
            time.sleep(.1)
        time.sleep(1.2)
        if not active():raise SystemExit('Monitor failed to start')
    if action=='stop' and active():
        STOP.touch()
        for _ in range(70):
            if not active():break
            time.sleep(.1)
    print('Running:',active())
    paths=sorted(LOGS.glob('sensors-*-v2.csv'))
    if paths:
        print(paths[-1])
        if action=='summary':
            stats={}
            count=0
            with paths[-1].open(encoding='utf-8',errors='replace') as stream:
                for row in csv.DictReader(stream,delimiter=';'):
                    count+=1
                    for col in 'gpu_C hotspot_C mem_C back_max_C gpu_W limit_W slot_V pin1_V pin2_V pin1_W pin2_W board12_V cpu_C cpu_W mos_C'.split():
                        try:
                            v=float(row[col])
                        except (ValueError,TypeError,KeyError):
                            continue
                        lo,hi,n=stats.get(col,(v,v,0))
                        stats[col]=min(lo,v),max(hi,v),n+1
            print('Rows:',count,'\nSensor            min       max    samples')
            for col,(lo,hi,n) in stats.items():
                print(f'{col:14} {lo:9.3f} {hi:9.3f} {n:7}')
            return
        with paths[-1].open('rb') as stream:
            stream.seek(max(0,paths[-1].stat().st_size-4096))
            lines=stream.read().decode('utf-8','replace').splitlines()
        if lines:
            print(dict(zip(HEADER,lines[-1].split(';'))))

if __name__=='__main__':
    main(sys.argv[1])
