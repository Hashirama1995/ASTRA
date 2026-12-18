"""Read-only Thermolog speed probe. No tool execution or project edits."""
import csv,json,sys,time,zipfile,hashlib
from perf_compare import ai,post,trial,sample

folder=ai.ROOT/'04-autonomy/task-20261216-164248-8ff797'
def prompts():
    with zipfile.ZipFile(folder/'perf-before-338d1a.zip') as archive:
        files={p.split('/')[-1]:archive.read(p).decode('utf-8-sig') for p in archive.namelist()
               if p.endswith(('.cpp','.hpp','TASK.md','CMakeLists.txt'))}
    task='You are a C++20 coding agent. Diagnose failed summary tests. Return a minimal unified diff and explain the causes. No tools.\n'
    src='\n'.join(name+'\n'+files[name] for name in sorted(files))
    feedback=(folder/'feedback-016-summary.txt').read_text(encoding='utf8')
    trace=[json.loads(line) for line in (folder/'agent-016-summary.jsonl').read_text(encoding='utf8').splitlines()]
    history='\n'.join(str(e['part']['state'].get('output','')) for e in trace if e['type']=='tool_use')
    return task+src+feedback,task+'Previous tool outputs:\n'+history+'\nCurrent files:\n'+src+feedback

def probe(profile,log,state):
    short,long=prompts()
    for name,prompt,temp,n in [('warm','Write OK',0,16),('short',short,1,256),('long',long,1,256),('greedy',long,0,256)]:
        if name=='greedy' and 'draft' not in profile: continue
        if ai.read_json(ai.REQUEST).get('ticket')!=state['ticket']: raise RuntimeError('Server changed')
        start=time.time()
        data=post(dict(model='qwen3.8-27b',temperature=temp,seed=42,max_tokens=n,stream=True,messages=[dict(role='user',content=prompt)]))
        t=data['timings']
        row=dict(profile=profile,case=name,temperature=temp,sha=hashlib.sha256(prompt.encode()).hexdigest(),start=start,end=time.time(),timings=t)
        with log.with_suffix('.probe.jsonl').open('a',encoding='utf8') as out: print(json.dumps(row),file=out)
        print(name,t['prompt_n']+t['cache_n'],t['predicted_n'],round(t['predicted_per_second'],2),t.get('draft_n_accepted'),t.get('draft_n'),flush=True)

if __name__=='__main__':
    for spec in sys.argv[1:]:
        for _ in range(90):
            r=sample()
            if r['3090_mem']<=54 and r['3090_core']<=47: break
            time.sleep(2)
        else: raise RuntimeError('Cooldown')
        trial('100',spec,65536,False,workload=probe)

