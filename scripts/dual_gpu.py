"""Standalone guarded agent or repeatable local long-context benchmark."""
import argparse
import threading
from concurrent.futures import Future
import csv
import json
import statistics
import time
import urllib.request
from pathlib import Path
import local_ai as ai
from check_context import EXPECTED, make_prompt
from dual_sensors import sample

PROFILES = {'DualDraft12': (65536,2048), 'DualDraft16': (65536,2048), 'DualDraft8': (65536,2048), 'Solo64': (65536,2048), 'SoloSpec': (65536,2048), 'Single': (32768,512), 'Baseline': (32768,512), 'DualGPU-64K': (65536,512),
            'DualGPU-Quality': (65536,2048), 'Palit94': (65536,2048), 'Palit77': (65536,2048), 'Q6': (65536,2048)}


def summarize(path):
    with Path(path).open(encoding='utf8') as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError('Empty log')
    print(rows[0]['time'],rows[-1]['time'],len(rows),'samples')
    for key in ('3090_hot','3090_mem','5060_hot','5060_mem','cpu_C','3090_MiB','5060_MiB','total_MiB','3090_W','5060_W'):
        vals = [float(r[key]) for r in rows]
        print(key,'median',round(statistics.median(vals),2),'peak',max(vals))
    print('Simultaneous GPU peak W',max(round(float(r['3090_W'])+float(r['5060_W']),2) for r in rows))
    print('3090 >95 C samples',sum(float(r['3090_hot'])>95 for r in rows))
    print('Stop:',rows[-1].get('stop') or '-')


def benchmark(state, minutes, long, strict=False):
    path = Path(state['log']).with_suffix('.jsonl')
    deadline = time.monotonic()+minutes*60
    n = 0
    while (remaining:=deadline-time.monotonic())>0:
        if ai.read_json(ai.REQUEST).get('ticket') != state['ticket'] or not ai.running():
            raise RuntimeError('Server stopped or changed')
        count = (64, 480, 1050 if long and state['context']==65536 else 480)[n%3]
        if strict and remaining<14:
            time.sleep(remaining)
            break
        if strict and remaining<55:
            count=64
        records = make_prompt(count).split('\n\n')[1]
        prompt = ('For release ORBIT-417 find its source_revision, failed gate and route_to. '
                  'Return one JSON object with exactly three keys revision, failed_gate, owner_queue '
                  'and their exact string values. No markdown.\n'+records+'\nReturn JSON only.')
        body = dict(model='qwen3.8-27b',temperature=0,seed=42,max_tokens=state['budget']+256,
                    messages=[dict(role='user',content=f'Run {n}\n'+prompt)])
        req = urllib.request.Request('http://127.0.0.1:9931/v1/chat/completions',
                json.dumps(body).encode(),{'Authorization':'Bearer '+ai.KEY.read_text().strip(),
                                           'Content-Type':'application/json'})
        started_ns=time.time_ns()
        start = time.monotonic()
        with ai.HTTP.open(req,timeout=420) as response:
            data = json.load(response)
        answer = data['choices'][0]['message'].get('content') or ''
        try:
            ok = json.loads(answer.strip()) == EXPECTED
        except ValueError:
            ok = False
        result = dict(started_ns=started_ns,finished_ns=time.time_ns(),run=n,profile=state['dual'],rows=count,seconds=round(time.monotonic()-start,2),
                      correct=ok,usage=data.get('usage'),timings=data.get('timings'),answer=answer)
        with path.open('a',encoding='utf8') as out:
            print(json.dumps(result),file=out)
        print(n,count,ok,result['usage'],(result['timings'] or {}).get('predicted_per_second'),flush=True)
        n+=1


def timed_benchmark(state, minutes, long):
    result = Future()
    def run():
        try:
            result.set_result(benchmark(state, minutes, long, strict=True))
        except Exception as exc:
            result.set_exception(exc)
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(minutes*60+2)
    if thread.is_alive():
        print('Time limit reached. Closing server, unfinished request excluded.',flush=True)
    else:
        result.result()


def main():
    p=argparse.ArgumentParser()
    p.add_argument('action',choices=['Sensors','Agent','Stress','Summary','Preview','Compare'])
    p.add_argument('--profile',choices=PROFILES,default='DualGPU-64K')
    p.add_argument('--minutes',type=int,choices=range(1,61),default=5,metavar='1..60')
    p.add_argument('--project')
    p.add_argument('--log')
    p.add_argument('--long',action='store_true')
    p.add_argument('--strict-time',action='store_true')
    a=p.parse_args()
    if a.action=='Compare':
        for path in sorted((ai.LLAMA/'logs').glob('agent-*.jsonl')):
            rows=[json.loads(line) for line in path.read_text(encoding='utf8').splitlines() if line.strip()]
            for size in sorted({r['rows'] for r in rows if 'profile' in r and 'rows' in r}):
                group=[r for r in rows if r.get('rows')==size]
                speeds=[(r['timings'] or {}).get('predicted_per_second') for r in group]
                speeds=[v for v in speeds if v]
                print(path.stem,group[0]['profile'],size,'rows',sum(r['correct'] for r in group),
                      '/',len(group),'correct, median seconds',round(statistics.median(r['seconds'] for r in group),2),
                      'tok/s',round(statistics.median(speeds),2) if speeds else 'n/a')
        return
    if a.action=='Sensors':
        print(sample())
        return
    if a.action=='Summary':
        if not a.log:
            p.error('--log is required')
        return summarize(a.log)
    context,budget=PROFILES[a.profile]
    if a.action=='Preview':
        print(ai.server_command('agent',dict(context=context,budget=budget,dual=a.profile))[0])
        return
    stress=a.action=='Stress'
    with ai.exclusive_file(ai.STATE/'control.lock'):
        if ai.running():
            raise RuntimeError('GPU busy. Existing server left untouched.')
        project=None if stress else ai.project_path(a.project)
        state=ai.start('agent',context,False,False,budget=budget,dual=a.profile,
                       duration=a.minutes*60+90 if stress else 0)
    print(state['log'],flush=True)
    try:
        if stress:
            with ai.exclusive_file(ai.CLIENT_LOCK):
                (timed_benchmark if a.strict_time else benchmark)(state,a.minutes,a.long)
        else:
            return ai.client(['--model',ai.model_for(context)],project,state['ticket'])
    finally:
        with ai.exclusive_file(ai.STATE/'control.lock',30):
            if ai.read_json(ai.REQUEST).get('ticket')==state['ticket']:
                ai.stop()
        log=Path(state['log']).with_suffix('.csv')
        if log.exists():
            summarize(log)


if __name__=='__main__':
    raise SystemExit(main())
