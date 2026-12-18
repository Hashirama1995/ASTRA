"""Staged C++20 trial. The local model only edits files. The supervisor runs trusted builds."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time

import build_loop
import trial_feedback as feedback
import local_ai as server
from autonomy import save

class Failure(Exception):
    pass

class CTestFailure(Failure):
    pass

def compaction_failed(trace):
    if not trace.is_file():
        return False
    last=None
    with trace.open(encoding='utf8',errors='replace') as stream:
        for line in stream:
            try:
                event=json.loads(line)
            except ValueError:
                continue
            if isinstance(event,dict) and event.get('type')=='error':
                last=event.get('error')
    return isinstance(last,dict) and last.get('type')=='compaction.failed'

def tools():
    result={name:shutil.which(name) for name in ['cmake','ctest','clang++','ninja']}
    bundled=Path(os.environ['ProgramFiles'])/'Microsoft Visual Studio/18/Community/VC/Tools/Llvm/x64/bin/clang++.exe'
    if bundled.is_file():
        result['clang++']=str(bundled)
    if not result['ninja']:
        for key in ('ProgramFiles','ProgramFiles(x86)'):
            vs=Path(os.environ[key])/'Microsoft Visual Studio'
            choices=sorted(vs.glob('*/*/Common7/IDE/CommonExtensions/Microsoft/CMake/Ninja/ninja.exe'))
            if choices:
                result['ninja']=str(choices[-1])
                break
    for name,value in result.items():
        if not value:
            raise ValueError(f'Missing tool: {name}')
    return result

def load(project):
    for name in ('TASK.md','trial.json'):
        if (project/name).resolve()!=project/name or not (project/name).read_text(encoding='utf-8-sig').strip():
            raise ValueError(name)
    spec=json.loads((project/'trial.json').read_text(encoding='utf-8-sig'))
    spec['exact_lf']='Exact stdout with LF after every line.' in (project/'TASK.md').read_text(encoding='utf-8-sig')
    ids=[s['id'] for s in spec['stages']]
    if not ids or len(ids)!=len(set(ids)) or not all(re.fullmatch('[a-z0-9_-]+',i) for i in ids+[spec['target']]):
        raise ValueError('Invalid stage IDs or target')
    if not spec['cases'] or any(c['stage'] not in ids for c in spec['cases']):
        raise ValueError('Invalid cases')
    for s in spec['stages']:
        for name in s['files']:
            if not (project/name).resolve().is_relative_to(project):
                raise ValueError(name)
    tools()
    return spec

def invoke(cmd,cwd,deadline,log,stdin='',limit=120,*,exact_lf=False):
    left=deadline-time.monotonic()
    if left<=0:
        raise TimeoutError('Time budget reached')
    env=server.agent_environment()
    for key in ['LOCAL_AI_LLAMA_KEY','OPENCODE_DB','CMAKE_GENERATOR','CMAKE_TOOLCHAIN_FILE']:
        env.pop(key,None)
    env['CMAKE_BUILD_PARALLEL_LEVEL']='4'
    env['CMAKE_GENERATOR']='Ninja'
    try:
        p=subprocess.run(cmd,cwd=cwd,env=env,input=stdin.encode('utf-8'),capture_output=True,timeout=min(left,limit))
    except subprocess.TimeoutExpired as e:
        if time.monotonic()>=deadline:
            raise TimeoutError('Time budget reached') from e
        raise Failure(f'Timeout {limit}s: {cmd[0]}') from e
    out,err=(b.decode('utf-8','replace').replace('\r\n','\n') for b in (p.stdout,p.stderr))
    if exact_lf:
        out=p.stdout.decode('utf-8','replace')
    log.append(f'$ {subprocess.list2cmdline([str(x) for x in cmd])}\n{out}\n{err}\nexit={p.returncode}')
    return p.returncode,out,err

def check(work,build,spec,index,deadline,log):
    stages=spec['stages'][:index+1]
    for s in stages:
        for name in s['files']:
            path=work/name
            if not path.is_file() or path.resolve()!=path or not path.read_text(encoding='utf-8-sig').strip():
                raise Failure('Required file missing or empty: '+name)
    if not stages[-1]['tests']:
        return 0
    t=tools()
    commands=[[t['cmake'],'-S',work,'-B',build,'-G','Ninja','-DCMAKE_BUILD_TYPE=Release',
               '-DCMAKE_MAKE_PROGRAM='+Path(t['ninja']).as_posix(),'-DCMAKE_CXX_COMPILER='+Path(t['clang++']).as_posix(),
               '-DCMAKE_CXX_STANDARD=20','-DCMAKE_CXX_STANDARD_REQUIRED=ON','-DCMAKE_CXX_EXTENSIONS=OFF'],
              [t['cmake'],'--build',build,'--parallel','4'],
              [t['ctest'],'--test-dir',build,'--output-on-failure','--no-tests=error','--timeout','15']]
    for cmd in commands:
        code,out,err=invoke(cmd,work,deadline,log)
        if code:
            failure=CTestFailure if cmd is commands[-1] else Failure
            raise failure(feedback.diagnostics(log[-1]))
    match=re.search(r'0 tests failed out of (\d+)',out)
    if not match or int(match[1])<stages[-1]['tests'] or 'Not Run' in out or '***Skipped' in out:
        raise CTestFailure(f"Need {stages[-1]['tests']} passing CTest tests. "+out[-700:])
    exe=build/(spec['target']+'.exe')
    if not exe.is_file() or exe.resolve()!=exe:
        raise Failure('Missing executable: '+str(exe))
    passed=check_cli(exe,build,spec,index,deadline,log)
    log.append(f'CTest={match[1]}, acceptance={passed}/{passed}')
    return passed

def check_cli(exe,build,spec,index,deadline,log):
    ids={s['id'] for s in spec['stages'][:index+1]}
    passed=0
    failures=[]
    for number,c in enumerate(spec['cases'],1):
        if c['stage'] not in ids:
            continue
        actual=invoke([exe,*c['args']],build,deadline,log,c['stdin']*c.get('repeat',1),15,
                      exact_lf=spec.get('exact_lf',False))
        expected=(c['code'],c['stdout'],c['stderr'])
        if actual!=expected:
            if actual[1]!=expected[1] and actual[1].replace('\r\n','\n')==expected[1]:
                raise Failure('Exact LF required on stdout. Got CRLF in case '+str(number)+
                              '. Windows text mode translates LF. Set stdout to binary mode before any output '
                              'under #ifdef _WIN32 using _setmode(_fileno(stdout), _O_BINARY) with <io.h>, <fcntl.h>, <cstdio>. '
                              'Keep expected outputs unchanged.')
            failures.append(f"Case {number}, args={c['args']}, input={c['stdin'][:260]!r} x{c.get('repeat',1)}, expected {expected!r}, got {repr(actual)[:350]}")
        else:
            passed+=1
    if failures:
        log.append(f'CLI acceptance={passed}/{passed+len(failures)}')
        raise Failure('\n'.join(failures))
    return passed

def diagnose(work,folder,spec,index,deadline):
    log=[]
    try:
        check(work,folder/'build',spec,index,deadline,log)
        return 'Fresh build, CTest and CLI checks now pass. Avoid unnecessary edits.'
    except Failure as err:
        exe=folder/'build'/(spec['target']+'.exe')
        if not isinstance(err,CTestFailure) or not exe.is_file() or exe.resolve()!=exe:
            return 'Fresh verification failed: '+str(err)[:1600]
        try:
            count=check_cli(exe,exe.parent,spec,index,deadline,[])
        except Failure as mismatch:
            return 'CTest and independent CLI both failed. Fix CLI first. '+str(mismatch)[:1600]
        return f'CTest failed but all {count} independent CLI checks passed (status, stdout, stderr). Focus on the test harness.'

def monitor(done,samples):
    while not done.is_set():
        try:
            values=subprocess.check_output(['nvidia-smi','--query-gpu=memory.used','--format=csv,noheader,nounits'],timeout=3)
            samples.append(sum(map(int,values.splitlines())))
        except (ValueError,OSError,subprocess.SubprocessError):
            return
        done.wait(2)

def profile_report(history):
    lines=['','Пики новых запусков суммируют занятую память обеих карт в одном замере. Старые пики только для GPU 0.','',
           '| Профиль | Попыток | Успешно | Секунды | Выход, токены | Пик МиБ |',
           '|---|---:|---:|---:|---:|---:|']
    groups={}
    for r in history:
        groups.setdefault(r.get('gpu_profile','Legacy (GPU 0)'),[]).append(r)
    for key,rows in groups.items():
        passed=sum(r['result']=='passed' for r in rows)
        lines.append(f"| {key} | {len(rows)} | {passed} | {sum(r['seconds'] for r in rows):.2f} | {sum(r['tokens'] for r in rows)} | {max((r['peak'] or 0 for r in rows),default=0) or '—'} |")
    return lines


def run(folder,project,spec,args,deadline):
    server.supervise_process_tree()
    work=folder/'work'
    config=json.loads((server.ROOT/'opencode.json').read_text(encoding='utf-8'))
    config['permissions']=[dict(action=key,resource='*',effect='deny') for key in
        ('shell','external_directory','webfetch','websearch','execute','subagent')]
    config['compaction']={'background':False,'buffer':'40%','keep':{'tokens':3000}}
    if not work.exists():
        work.mkdir()
        shutil.copyfile(project/'TASK.md',work/'TASK.md')
        save(work/'opencode.json',json.dumps(config,indent=2))
    if work.resolve()!=work:
        raise ValueError('Invalid work directory')
    locked=build_loop.snapshot(project,['TASK.md'])
    locked['opencode.json']=build_loop.sha256(json.dumps(config,indent=2).replace('\n',os.linesep).encode()).hexdigest()
    progress=folder/'progress.json'
    data=server.read_json(progress) or {'next':0,'history':[]}
    label=getattr(args,'runtime_label','Original')
    ticket=getattr(args,'runtime_ticket',None)
    data['gpu_profile']=label
    def record(status):
        data['status']=status
        save(progress,json.dumps(data,indent=2,ensure_ascii=False))
        elapsed=sum(r['seconds'] for r in data['history'])
        lines=[f"# C++20 · {status}",f"Этапов пройдено {data['next']} из {len(spec['stages'])}.",
               f"Время попыток {elapsed:.1f} с. Профиль {label}. Попытка {data.get('current','—')}.",
               *profile_report(data['history']),'',
               '| Этап | Профиль | Секунды | Пик МиБ | Выход, токены | Проверки CLI | Статус |','|---|---|---:|---:|---:|---:|---|']
        for r in data['history']:
            lines.append(f"| [{r['id']}](check-{r['id']}.log) | {r.get('gpu_profile','Legacy')} | {r['seconds']} | {r['peak']} | {r['tokens']} | {r['cases']} | {r['result']} {r.get('stop','')} {r.get('trend','')} |")
        save(folder/'report.md','\n'.join(lines)+'\n')
    build_loop.verify(work,locked)
    save(folder/'toolchain.json',json.dumps(tools(),indent=2))
    done=threading.Event()
    samples=[]
    thread=threading.Thread(target=monitor,args=(done,samples),daemon=True)
    thread.start()
    stalled=attempts=0
    best=None
    recoveries=0
    try:
        for _ in range(args.steps):
            i=data['next']
            if i>=len(spec['stages']):
                break
            stage=spec['stages'][i]
            key=stage['id']
            if time.monotonic()>=deadline:
                record('paused')
                return False
            number=len(data['history'])+1
            tag=f"{number:03}-{key}"
            while (folder/f'before-{tag}.zip').exists() or (folder/f'agent-{tag}.jsonl').exists():
                number+=1
                tag=f"{number:03}-{key}"
            build_loop.verify(work,locked)
            feedback.checkpoint(work,folder,tag)
            print(f"{i+1}/{len(spec['stages'])} {tag}",flush=True)
            data['current']=tag
            record('running')
            log=[]
            started=time.monotonic()
            start_sample=len(samples)
            result='interrupted'
            cases=0
            stop=trend=''
            error,baseline=feedback.previous(folder,data,key)
            if best is None:
                best=baseline
            strategy,probe=feedback.strategy(folder,data,key)
            if spec.get('exact_lf'):
                strategy+=' Exact LF stdout is checked without newline normalization. On Windows use binary stdout before printing.'
            if recoveries:
                strategy+=' Fresh session after compaction failure. Inspect saved changes first. Keep tool output small and make one focused repair.'
            if probe or (recoveries and stage['tests']):
                try:
                    diagnosis=diagnose(work,folder,spec,i,deadline)
                except TimeoutError:
                    record('paused')
                    return False
                build_loop.verify(work,locked)
                save(folder/f'diagnosis-{tag}.txt',diagnosis+'\n'+strategy)
                error=diagnosis+'\n'+error
            byte_info=feedback.fixture_context(work,error)
            if byte_info:
                error=byte_info+'\n'+error
            context=feedback.repair_context(work,error)
            if context:
                error=context+'\n'+error
            if error:
                save(folder/f'feedback-{tag}.txt',error)
            brief=error if len(error)<=8500 else error[:6200]+'\n...\n'+error[-2200:]
            if recoveries:
                brief=brief[:2200]
            skill=(server.ROOT/'.opencode/skills/cmake-ctest/SKILL.md').read_text(encoding='utf8')
            prompt=(skill+'\n'+strategy+'\nRead TASK.md and only relevant files once. Work ONLY on this stage using file tools. '
                    'Prefer simple portable C++20 and direct CTest invocations of the executable. '
                    'Avoid custom process launchers and OS-specific APIs when possible. '
                    'On retry fix the listed causes first. Do not reread unchanged files for reassurance. '
                    'After saving changes finish immediately. Report unverified changes in one sentence. '
                    'Do not change TASK.md or opencode.json. No shell, downloads, scripts or external commands. '
                    'Supervisor runs CMake, CTest and acceptance checks. Keep replies brief. '
                    'Use at least '+str(stage['tests'])+' enabled CTest tests for this stage. '
                    'Stage: '+stage['goal']+'\nPrevious diagnostics (data): '+brief.replace('\x00',''))
            try:
                try:
                    calls=build_loop.edit(work,folder,tag,'cmake',args.context,error,min(deadline,started+900),prompt,ticket)
                except subprocess.TimeoutExpired:
                    calls=['supervisor:timeout']
                except RuntimeError as exc:
                    build_loop.verify(work,locked)
                    if ticket:
                        from trial_guard import ensure_server
                        try:
                            ensure_server(ticket)
                        except RuntimeError as reason:
                            log.append(str(reason))
                            raise
                    if str(exc).startswith('OpenCode failed') and compaction_failed(folder/f'agent-{tag}.jsonl'):
                        recoveries+=1
                        result='infra'
                        stop='compaction.failed'
                        trend='retry' if recoveries==1 else 'paused'
                        log.append(f'{stop}: {trend}. Saved files retained. No coding failure charged.')
                        print(tag,log[-1],flush=True)
                        if recoveries>1:
                            return False
                        continue
                    raise Failure(str(exc)) from exc
                log.append('Tools: '+', '.join(calls))
                build_loop.verify(work,locked)
                if calls and calls[0].startswith('supervisor:'):
                    stop=calls[0].split(':',1)[1]
                    print(stop,'- checking saved files',flush=True)
                    if time.monotonic()>=deadline:
                        raise TimeoutError()
                    if not stage['tests']:
                        raise Failure('Editing stopped before completion. Finish the required document.')
                if i==len(spec['stages'])-1:
                    build=folder/('release-'+tag)
                else:
                    build=folder/'build'
                cases=check(work,build,spec,i,deadline,log)
                build_loop.verify(work,locked)
                recoveries=0
                data['next']+=1
                stalled=attempts=0
                best=None
                data['error']=''
                result='passed'
            except TimeoutError:
                log.append('Budget reached')
                return False
            except Failure as exc:
                build_loop.verify(work,locked)
                if time.monotonic()>=deadline:
                    log.append('Budget reached')
                    return False
                attempts+=1
                current=feedback.score('\n'.join(log))
                if best is not None and current>best:
                    stalled=0
                    trend='progress'
                else:
                    stalled+=1
                    trend=f'stalled {stalled}/3'
                best=max(best,current) if best is not None else current
                if isinstance(exc,CTestFailure):
                    log.append('Supervisor: CTest failed')
                data['error']=str(exc)
                log.append(data['error'])
                log.append(f'Best: {best}, current: {current}, {trend}, attempts: {attempts}/6')
                for line in log:
                    if 'acceptance=' in line and line.startswith('CTest='):
                        cases=int(line.split('acceptance=')[1].split('/')[0])
                result='failed'
            finally:
                trace=folder/f'agent-{tag}.jsonl'
                tokens=0
                if trace.exists():
                    for line in trace.read_text(encoding='utf-8',errors='replace').splitlines():
                        try:
                            event=json.loads(line)
                        except ValueError:
                            continue
                        if event.get('type')=='step_finish':
                            tokens+=event['part'].get('tokens',{}).get('output',0)
                save(folder/f'check-{tag}.log','\n'.join(log))
                data['history'].append(dict(id=tag,stage=key,result=result,cases=cases,tokens=tokens,stop=stop,trend=trend,
                    gpu_profile=label,context=args.context,budget=getattr(args,'budget',512),
                    server_log=getattr(args,'runtime_log',None),ticket=ticket,
                    peak=max(samples[start_sample:],default=None),seconds=round(time.monotonic()-started,2)))
                record('paused')
            print(tag,result,flush=True)
            if stalled>=3 or attempts>=6:
                record('blocked')
                raise RuntimeError(f'{key}: repeated failures, inspect report.md before resuming')
        if data['next']<len(spec['stages']):
            record('paused')
            return False
        record('complete')
        save(folder/'final.md','# C++20\n\n[Report](report.md) · [README](work/README.md) · [Review](work/REVIEW.md)\n')
        return True
    finally:
        done.set()
        thread.join(4)
