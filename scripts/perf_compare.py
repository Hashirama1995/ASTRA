"""Serial performance comparison. Uses the local supervisor and its telemetry."""
import argparse, csv, json, os, time, urllib.request, re
from pathlib import Path
import local_ai as ai
from check_context import EXPECTED, make_prompt
from dual_sensors import sample

def post(body):
    req=urllib.request.Request('http://127.0.0.1:9931/v1/chat/completions',json.dumps(body).encode(),
        {'Authorization':'Bearer '+ai.KEY.read_text().strip(),'Content-Type':'application/json'})
    with ai.HTTP.open(req,timeout=140) as response:
        if not body.get('stream'):
            return json.load(response)
        first=None
        parts=[]
        timings=None
        for line in response:
            if not line.startswith(b'data: '): continue
            payload=line[6:].strip()
            if payload==b'[DONE]': break
            item=json.loads(payload)
            if 'error' in item: raise RuntimeError(item['error'])
            if 'timings' in item: timings=item['timings']
            for choice in item.get('choices',[]):
                delta=choice.get('delta',{})
                if first is None and (delta.get('content') or delta.get('reasoning_content') or delta.get('reasoning')):
                    first=time.time()
                parts.append(delta.get('content') or '')
        if not timings: raise RuntimeError('No streaming timings')
        return dict(first=first,timings=timings,choices=[dict(message=dict(content=''.join(parts)))])

def trial(layout,spec,ctx,kv8,long=False,high=False,workload=None):
    profile='Bench-'+layout+'-'+spec
    os.environ['LOCAL_INF_UV_CHECK']='1'
    os.environ['LOCAL_INF_STRESS_HOTSPOT_100']='1'
    os.environ.pop('LOCAL_INF_STRESS_HOTSPOT_LOG_ONLY',None)
    os.environ.pop('LOCAL_INF_POST_SERVICE_332W',None)
    if high:
        if sample()['3090_limit_W']!=297.5: raise RuntimeError('Expected PL85')
        os.environ['LOCAL_INF_BENCH_85']='1'
    else:
        os.environ.pop('LOCAL_INF_BENCH_85',None)
    with ai.exclusive_file(ai.STATE/'control.lock'):
        if ai.running(): raise RuntimeError('GPU busy')
        state=ai.start('agent',ctx,False,False,kv8=kv8,budget=2048 if workload else 512,dual=profile,duration=300)
    log=Path(state['log'])
    print(profile,log,flush=True)
    try:
        if workload:
            workload(profile,log,state)
            return
        records=make_prompt(1050 if long else 64).split('\n\n')[1]
        jobs=[('warm','Write OK',16),('cpp','Output ONLY 18 C++ lines following this pattern for integers 1 through 18 inclusive, one per line. No markdown. Example for zero: static_assert(square(0) == 0);',960),
        ('lookup','For release ORBIT-417 find its source_revision, failed gate and route_to. Return one JSON object with exactly three keys revision, failed_gate, owner_queue and their exact string values. No markdown.\n'+records+'\nReturn JSON only.',768)]
        for kind,prompt,limit in jobs:
            if ai.read_json(ai.REQUEST).get('ticket')!=state['ticket']: raise RuntimeError('Server changed')
            start=time.time()
            data=post(dict(model='qwen3.8-27b',temperature=0,seed=42,max_tokens=limit,stream=True,messages=[dict(role='user',content=prompt)]))
            answer=data['choices'][0]['message'].get('content') or ''
            t=data['timings']
            ok=None
            if kind=='lookup':
                try: ok=json.loads(answer.strip())==EXPECTED
                except ValueError: ok=False
            if kind=='cpp':
                ok=re.sub(r'\s','',answer)==''.join(f'static_assert(square({i})=={i*i});' for i in range(1,19))
            row=dict(profile=profile,context=ctx,kv8=kv8,job=kind,start=start,end=time.time(),ok=ok,timings=t,answer=answer)
            row.update(long=long,ttft=data['first']-start if data['first'] else None)
            with log.with_suffix('.perf.jsonl').open('a',encoding='utf8') as out: print(json.dumps(row),file=out)
            print(kind,ok,round(row['end']-start,2),t,flush=True)
    finally:
        with ai.exclusive_file(ai.STATE/'control.lock',30):
            if ai.read_json(ai.REQUEST).get('ticket')==state['ticket']: ai.stop()
        with log.with_suffix('.csv').open() as telemetry:
            rows=list(csv.DictReader(telemetry))
        if rows[-1]['stop']: raise RuntimeError(rows[-1]['stop'])
    print({k:max(float(r[k]) for r in rows) for k in ('3090_hot','3090_mem','3090_MiB','5060_MiB')},flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('runs',nargs='+')
    p.add_argument('--ctx',type=int,choices=[16384,32768,65536],default=65536)
    p.add_argument('--kv8',action='store_true')
    p.add_argument('--long',action='store_true')
    a=p.parse_args()
    if a.long and a.ctx!=65536: p.error('long requires --ctx 65536')
    for run in a.runs:
        for i in range(90):
            r=sample()
            if r['3090_mem']<=60 and r['3090_core']<=47: break
            time.sleep(2)
        else: raise RuntimeError('Cooldown timeout')
        trial(*run.split('-'),a.ctx,a.kv8,a.long)
