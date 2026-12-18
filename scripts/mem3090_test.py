"""Compare RTX3090 memory offsets using guarded Solo64 inference."""
import json,sys,time,subprocess,threading
from sensor_sources import hwinfo
from pathlib import Path
from perf_compare import trial,ai,post,sample
from thermolog_probe import prompts

def change(mhz):
    if ai.running(): raise RuntimeError('busy')
    subprocess.run([sys.executable,'-B',str(Path(__file__).with_name('uv3090.py')),f'mem{mhz}'],check=True)

def monitor(log,done):
    with log.with_suffix('.chips.jsonl').open('a') as f:
        while not done.is_set():
            data=hwinfo()
            readings={k.split(' | ')[-1]:v for k,v in data.items() if 'RTX 3090' in k and ' | GPU Memory ' in k and 'Temperature' in k}
            print(json.dumps(dict(stamp=data.get('stamp'),**readings)),file=f,flush=True)
            done.wait(1)

def bench(profile,log,state):
    done=threading.Event()
    watcher=threading.Thread(target=monitor,args=(log,done),daemon=True)
    watcher.start()
    try:
        workload(log,state)
    finally:
        done.set()
        watcher.join()

def workload(log,state):
    start=time.monotonic()
    while time.monotonic()-start<65:
        if ai.read_json(ai.REQUEST).get('ticket')!=state['ticket']: raise RuntimeError('server changed')
        t=post(dict(model='qwen3.8-27b',temperature=1,seed=42,max_tokens=512,stream=True,messages=[dict(role='user',content=prompt)]))['timings']
        with log.with_suffix('.mem.jsonl').open('a') as out:
            print(json.dumps(dict(offset=offset,timings=t)),file=out)
        r=sample()
        print(offset,round(time.monotonic()-start),round(t['predicted_per_second'],2),r['3090_mem_MHz'],r['3090_mem'],r['3090_hot'],flush=True)
        if r['3090_mem']>=96: break
        if not 9400+offset<=r['3090_mem_MHz']<=9600+offset: raise RuntimeError('clock mismatch')

if __name__=='__main__':
    prompt=prompts()[1]
    for offset in (-250,):
        for _ in range(120):
            r=sample()
            if r['3090_mem']<=48 and r['3090_core']<=40:break
            time.sleep(2)
        else: raise RuntimeError('cooldown')
        if ai.running() or r['3090_limit_W']!=280:raise RuntimeError('check power and server')
        try:
            change(offset)
            trial('100','plain',65536,False,workload=bench)
        finally:
            change(0)
