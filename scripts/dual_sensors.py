"""Read both NVIDIA cards. Only a dual-profile supervisor enforces stops."""
import csv
import math
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path
from sensor_sources import hwinfo

QUERY = ('name,power.draw,power.limit,memory.used,utilization.gpu,clocks.gr,clocks.mem,'
         'clocks_event_reasons.sw_thermal_slowdown,clocks_event_reasons.hw_thermal_slowdown,'
         'clocks_event_reasons.hw_power_brake_slowdown,'
         'clocks_event_reasons_counters.sw_thermal_slowdown,'
         'clocks_event_reasons_counters.hw_thermal_slowdown,'
         'clocks_event_reasons_counters.hw_power_brake_slowdown')


def sample():
    rows = subprocess.check_output(['nvidia-smi', '--query-gpu='+QUERY,
                                   '--format=csv,noheader,nounits'], text=True, timeout=4).splitlines()
    data = hwinfo()
    age = time.time() - data.get('stamp', 0)
    if not -1 <= age <= 6 or len(rows) != 2:
        raise RuntimeError('Need fresh HWiNFO shared memory and two GPUs')

    def value(card, name):
        hits = [v for k,v in data.items() if card in k and k.endswith(' | '+name)]
        if len(hits) != 1 or not 0 < hits[0] < 150:
            raise RuntimeError('Invalid sensor '+card+' '+name)
        return hits[0]

    row = dict(time=datetime.now().isoformat(timespec='milliseconds'), stamp=data['stamp'], age_s=round(age,2),
               cpu_C=value('9900X','CPU (Tctl/Tdie)'))
    for card,line in zip(('3090','5060'),rows):
        name,w,limit,mem,use,graphics,memory,*fields = [part.strip() for part in line.split(',')]
        row[card+'_MHz']=int(graphics)
        row[card+'_mem_MHz']=int(memory)
        row[card+'_V']=next((v for k,v in data.items() if 'RTX '+card in k and k.endswith(' | GPU Core Voltage')), '')
        flags=fields[:3]
        if len(fields)!=6 or not all(v.isdigit() for v in fields[3:]):
            raise RuntimeError('Missing NVIDIA counters: '+line)
        if card not in name or len(flags)!=3 or set(flags)-{'Active','Not Active'}:
            raise RuntimeError('Check GPU order and driver flags: '+line)
        for key,num in zip(('W','limit_W','MiB','pct'),(w,limit,mem,use)):
            row[card+'_'+key] = float(num)
            if not math.isfinite(float(num)):
                raise RuntimeError('Invalid nvidia-smi reading')
        row[card+'_alarm'] = int('Active' in flags)
        for flag,status,count in zip(('sw_thermal','hw_thermal','power_brake'),flags,fields[3:]):
            row[card+'_'+flag] = int(status=='Active')
            row[card+'_'+flag+'_us'] = int(count)
        for fan in (1, 2):
            row[f'{card}_fan{fan}_rpm'] = next(
                (v for k,v in data.items() if 'RTX '+card in k and k.endswith(f' | GPU Fan{fan}')), '')
        for key,label in [('core','GPU'),('hot','GPU Hot Spot'),('mem','GPU Memory Junction')]:
            row[card+'_'+key] = value('RTX '+card,label+' Temperature')
    row['total_MiB'] = row['3090_MiB'] + row['5060_MiB']
    return row


class Guard:
    def __init__(self, path, duration=0):
        self.path = Path(path)
        self.next = 0
        self.palit105 = False
        self.mem_since = None
        self.hot_since = None
        self.previous = {}
        self.uv_check = bool(duration and duration<=1290 and os.environ.get('LOCAL_INF_UV_CHECK')=='1')
        self.hot_log_only = bool(duration and os.environ.get('LOCAL_INF_STRESS_HOTSPOT_LOG_ONLY')=='1')
        self.sw_history = {}
        self.active_since = {}
        self.end = time.monotonic()+duration if duration else None

    def reason(self, row, now):
        if self.end and now >= self.end:
            return 'time limit'
        for card in ('3090','5060'):
            for key,limit in [('alarm',1),('core',83),('hot',100),('mem',96)]:
                if key=='mem' and card=='3090':
                    if row['3090_mem'] < 100:
                        self.mem_since = None
                    elif self.mem_since is None:
                        self.mem_since = now
                    elif now - self.mem_since > 10:
                        return '3090 mem >=100 C for >10s'
                    continue
                if key=='hot' and card=='3090' and self.palit105:
                    limit=105
                if key=='hot' and self.hot_log_only:
                    continue
                if row[card+'_'+key] >= limit:
                    if key=='alarm':
                        flags=[f for f in ('sw_thermal','hw_thermal','power_brake') if row.get(card+'_'+f)]
                        if (self.end or (self.uv_check and card=='3090')) and flags==['sw_thermal']:
                            continue
                        return card+' alarm '+','.join(flags) if flags else card+' alarm'
                    return card+' '+key
        if row['cpu_C'] >= 90:
            return 'CPU temperature'
        cap = 332.5 if os.environ.get('LOCAL_INF_POST_SERVICE_332W') == '1' else 280
        if self.end and self.uv_check and os.environ.get('LOCAL_INF_BENCH_85')=='1':
            cap=297.5
        if row['3090_limit_W'] > cap + 0.1:
            return f'set RTX 3090 limit to {cap} W or lower'
        if self.hot_log_only or self.palit105:
            return ''
        if os.environ.get('LOCAL_INF_STRESS_HOTSPOT_100') == '1' and self.end:
            return ''
        if row['3090_hot'] > 95:
            if self.hot_since is None:
                self.hot_since = now
            if now-self.hot_since >= 10:
                return '3090 hotspot >95 C for 10 s'
        else:
            self.hot_since = None
        return ''

    def evaluate(self,row,now):
        row['warning']=' '.join(c+' hotspot >95' for c in ('3090','5060') if row[c+'_hot']>95)
        row['event']=''
        reason=self.reason(row,now)
        if self.mem_since is not None:
            row['warning'] += f' 3090 VRAM >=100 C: {now-self.mem_since:.1f}s'
        if reason:
            return reason
        for k,v in row.items():
            if not k.endswith('_us'):
                continue
            old=self.previous.get(k,v)
            self.previous[k]=v
            if old==v:
                continue
            if (not self.end and not (self.uv_check and k=='3090_sw_thermal_us')) or not k.endswith('_sw_thermal_us') or v<old:
                return f'{k} changed {old} -> {v}'
            history=self.sw_history.setdefault(k,[])
            history.append((now,v-old))
            history[:]=[(t,d) for t,d in history if now-t<60]
            total=sum(d for _,d in history)
            row['event']+=f'{k} +{v-old} window={total} '
            if total>=1_000_000 and not (self.uv_check and k=='3090_sw_thermal_us'):
                return k+' >=1s in 60s'
        for card in ('3090','5060'):
            if row.get(card+'_sw_thermal'):
                row['event']+=card+' SW thermal '
                if now-self.active_since.setdefault(card,now)>=2:
                    return card+' sustained SW thermal'
            else:
                self.active_since.pop(card,None)
        return ''

    def check(self):
        now = time.monotonic()
        if now < self.next:
            return
        self.next = now+1
        row = sample()
        row['stop'] = self.evaluate(row, now)
        if self.active_since:
            self.next=now+0.2
        with self.path.open('a', encoding='utf8', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=row)
            if not f.tell():
                writer.writeheader()
            writer.writerow(row)
            f.flush()
            os.fsync(f.fileno())
        if row['stop']:
            raise RuntimeError('Dual GPU stop: '+row['stop'])


if __name__ == '__main__':
    print(sample())
