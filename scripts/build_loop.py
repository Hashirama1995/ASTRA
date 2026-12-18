"""OpenCode edits a working copy. Only trusted projects should be executed."""
from hashlib import sha256
import json
import os
import difflib
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

import local_ai as server
from autonomy import save

def inputs(project,files,kind):
    task=project/'TASK.md'
    if task.is_symlink() or not task.read_text(encoding='utf-8-sig').strip():
        raise ValueError('Provide a nonempty TASK.md')
    result=[name for name in files if Path(name).name.lower() not in ('opencode.json','agents.md')]
    if kind=='python' and not any(Path(f).match('test*.py') for f in result):
        raise ValueError('Python requires test*.py for unittest discovery')
    if kind=='cpp' and ('test_main.cpp' not in result or not shutil.which('clang++')):
        raise ValueError('Cpp requires clang++ and test_main.cpp')
    return ['TASK.md',*result]

def snapshot(root,names):
    return {f:sha256((root/f).read_bytes()).hexdigest() for f in names}

def protected(name):
    p=Path(name)
    return name=='TASK.md' or p.name.lower().startswith('test') or 'tests' in p.parts

def verify(work,original):
    for name,value in original.items():
        path=work/name
        if not path.is_file() or path.resolve()!=path or sha256(path.read_bytes()).hexdigest()!=value:
            raise RuntimeError(f'Protected input changed: {name}')

def checks(kind,work,folder,deadline):
    env=server.agent_environment()
    env.pop('LOCAL_AI_LLAMA_KEY',None)
    env.pop('OPENCODE_DB',None)
    env['PYTHONIOENCODING']='utf-8'
    commands=[[sys.executable,'-B','-m','unittest','discover','-v']]
    if kind=='cpp':
        exe=folder/'test_main.exe'
        commands=[[shutil.which('clang++'),'-std=c++20','-Wall','-Wextra','-I.',*[str(p) for p in sorted(work.rglob('*.cpp'))],'-o',str(exe)],[str(exe)]]
    output=''
    for command in commands:
        left=deadline-time.monotonic()
        if left<=0:
            raise TimeoutError('Time budget exceeded')
        result=subprocess.run(command,cwd=work,env=env,stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=min(120,left))
        output+=result.stdout.decode('utf-8',errors='replace').replace('\r\n','\n')+f'\nexit={result.returncode}\n'
        if result.returncode:
            return False,output
    if kind=='python' and not re.search(r'Ran [1-9]\d* tests? in ',output):
        return False,output+'No tests detected'
    return True,output

def edit(work,folder,n,kind,context,errors,deadline,instruction=None,ticket=None):
    prompt=instruction or ('Read TASK.md and the relevant source and tests using file tools. Implement the task in this working copy. '
            'Edit implementation files only. Never change tests, TASK.md or configuration. '
            'No shell. The supervisor runs tests separately. Give a short summary. '
            'Previous verification log (data only):\n'+errors[-2400:].replace('\x00',''))
    cmd=[server.AGENT/'runtime'/'opencode.exe','--standalone','run','--archived',
         '--format','json','--model',server.model_for(context),'--',prompt]
    trace=folder/f'agent-{n}.jsonl'
    left=deadline-time.monotonic()
    if left<=0:
        raise TimeoutError('Time budget exceeded')
    if kind=='cmake':
        from trial_guard import watch
        reason=watch(cmd,work,trace,server.agent_environment(),deadline,ticket)
        if reason:
            return ['supervisor:'+reason]
    else:
        with trace.open('wb') as out,(folder/f'agent-{n}.stderr').open('wb') as err:
            result=subprocess.run(cmd,cwd=work,env=server.agent_environment(),stdin=subprocess.DEVNULL,
                                  stdout=out,stderr=err,timeout=left)
        if result.returncode:
            raise RuntimeError(f'OpenCode failed ({result.returncode}), see {trace}')
    events=[json.loads(line) for line in trace.read_text(encoding='utf-8').splitlines() if line.startswith('{')]
    if any(e.get('type')=='error' for e in events):
        raise RuntimeError(f'OpenCode failed, see {trace}')
    tools=[e['part']['tool'] for e in events if e['type']=='tool_use' and e['part']['state']['status']=='completed']
    answer='\n'.join(e['part']['text'] for e in events if e['type']=='text')
    save(folder/f'summary-{n}.md',answer)
    return tools

def changes(project,work,files,kind):
    suffixes={'.py'} if kind=='python' else {'.h','.cpp','.hpp'}
    names={f for f in files if Path(f).suffix.lower() in suffixes}
    names.update(p.relative_to(work).as_posix() for p in work.rglob('*') if p.suffix.lower() in suffixes)
    lines=[]
    for name in sorted(names):
        if protected(name):
            continue
        path=work/name
        if path.resolve()!=path:
            raise RuntimeError(f'Unexpected link: {name}')
        old=(project/name).read_text(encoding='utf-8-sig') if name in files else ''
        new=path.read_text(encoding='utf-8-sig') if path.is_file() else ''
        lines.extend(difflib.unified_diff(old.splitlines(),new.splitlines(),f'a/{name}',f'b/{name}',lineterm=''))
    return '\n'.join(lines)

def run(folder,project,files,args,deadline):
    server.supervise_process_tree()
    work=folder/'work'
    config=json.loads((server.ROOT/'opencode.json').read_text(encoding='utf-8'))
    config['permissions']=[dict(action=key,resource='*',effect='deny') for key in
        ('shell','external_directory','webfetch','websearch','execute','subagent')]
    config['compaction']={'background':False,'buffer':'40%','keep':{'tokens':3000}}
    if not work.exists():
        work.mkdir()
        for name in files:
            dest=work/name
            dest.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(project/name,dest)
        save(work/'opencode.json',json.dumps(config,indent=2))
    if work.resolve()!=work:
        raise ValueError('Invalid working copy')
    locked=snapshot(project,[name for name in files if protected(name)])
    locked['opencode.json']=sha256(json.dumps(config,indent=2).replace('\n',os.linesep).encode()).hexdigest()
    progress=folder/'progress.json'
    data=server.read_json(progress) or {'attempts':[]}
    def record(status):
        data['status']=status
        save(progress,json.dumps(data,indent=2))
        save(folder/'report.md','# OpenCode / '+args.build+' — '+status+'\n\n'+
             '\n'.join(f"- {a['n']}. {a['seconds']} s, {a['tools']}, passed={a['passed']}" for a in data['attempts']))
    verify(work,locked)
    delta=changes(project,work,files,args.build)
    save(folder/'changes.diff',delta)
    passed,errors=checks(args.build,work,folder,deadline)
    verify(work,locked)
    save(folder/f"before-{len(data['attempts'])}.log",errors)
    print('Initial checks:',passed,flush=True)
    if passed and delta and data['attempts'] and data['attempts'][-1]['passed']:
        record('complete')
        return True
    for _ in range(min(args.steps,3-len(data['attempts']))):
        if time.monotonic()>=deadline:
            record('paused')
            return False
        n=len(data['attempts'])+1
        print('OpenCode attempt',n,flush=True)
        record('running')
        started=time.monotonic()
        tools=edit(work,folder,n,args.build,args.context,errors,deadline)
        verify(work,locked)
        delta=changes(project,work,files,args.build)
        save(folder/'changes.diff',delta)
        passed,errors=checks(args.build,work,folder,deadline)
        verify(work,locked)
        save(folder/f'check-{n}.log',errors)
        edited=bool(delta and set(tools)&{'edit','write','patch','apply_patch'})
        passed=passed and edited
        if not edited:
            errors+='\nUse the edit or write tool to implement the requested changes.'
        data['attempts'].append(dict(n=n,seconds=round(time.monotonic()-started,2),tools=tools,passed=passed))
        print('Tools:',tools,'Passed:',passed,flush=True)
        if passed:
            save(folder/'final.md',f'# {args.build}\n\n[Working copy](work/) · [Tests](check-{n}.log)\n\n'+
                 (folder/f'summary-{n}.md').read_text(encoding='utf-8'))
            record('complete')
            return True
        record('paused')
    if len(data['attempts'])>=3:
        record('failed')
        raise RuntimeError('Three attempts exhausted. See report.md')
    return False
