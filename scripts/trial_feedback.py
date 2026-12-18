"""Summarize compiler and test output without relying on the last lines."""
import re
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

ERROR = re.compile(r'^(.+?):(\d+):\d+: (?:fatal )?error: (.+)$')
INCLUDE = re.compile(r'^In file included from (.+?):(\d+):$')


def diagnostics(text):
    groups = {}
    locations = []
    hints = []
    for line in text.splitlines():
        match = INCLUDE.match(line)
        if match and '/work/' in match[1].replace('\\','/'):
            locations.append(f'{Path(match[1]).name}:{match[2]}')
        match = ERROR.match(line)
        if match:
            name, number, message = match.groups()
            key = (name.replace('\\','/').split('/work/')[-1], message)
            groups.setdefault(key, set()).add(int(number))
        if 'expanded from macro' in line or 'cannot convert argument of incomplete type' in line:
            hints.append(line.split('note: ')[-1])
    if not groups:
        return text.strip()
    lines = []
    for (name,msg),numbers in sorted(groups.items(),key=lambda x:Path(x[0][0]).is_absolute()):
        lines.append(f'{name}:{",".join(map(str,sorted(numbers)))}: {msg}')
    if locations:
        lines.append('Include sites: '+', '.join(dict.fromkeys(locations)))
    return '\n'.join(lines+list(dict.fromkeys(hints)))


def fixture_context(work, error):
    """Read bounded, local test inputs only. Never infer bytes from rendered text."""
    names = re.findall(r'Test\s+#\d+:\s+([\w.-]+)\s+\.+\*\*\*Failed', error)
    lines = []
    for name in list(dict.fromkeys(names))[:6]:
        path = work/'tests'/(name+'.in')
        if path.resolve()!=path or not path.is_file() or path.stat().st_size>65536:
            continue
        raw = path.read_bytes()
        crlf = raw.count(b'\r\n')
        escaped = raw.count(b'\\r\n')
        bom = raw.startswith(b'\xef\xbb\xbf')
        lines.append(f'{path.name}: CRLF={crlf}, LF-only={raw.count(bytes([10]))-crlf}, '
                     f'UTF8-BOM={bom}, literal backslash+r before LF={escaped}')
        if 'crlf' in name.lower() and not crlf:
            lines.append('Missing actual CRLF. Generate a build-directory fixture using '
                         'configure_file(input output @ONLY NEWLINE_STYLE CRLF) on clean LF text. '
                         'Remove accidental literal backslash+r first. Point the test at the generated file.')
    return '\n'.join(lines)


def score(text):
    # Compare only within the same milestone. A later check is always better.
    match = re.search(r'acceptance=(\d+)/(\d+)',text)
    if match:
        return (4,int(match[1]))
    match = re.search(r'(\d+) tests failed out of (\d+)',text)
    if match:
        return (3,int(match[2])-int(match[1]))
    if 'ctest.exe' in text.lower():
        return (3,-1)
    if ' --build ' in text or 'errors generated.' in text:
        counts = re.findall(r'(\d+) errors? generated\.',text.split('ninja: build stopped')[0])
        return (2,-sum(map(int,counts))) if counts else (2,-1000000)
    if ' -S ' in text:
        return (1,0)
    return (0,0)


def strategy(folder,data,key):
    failures=[r for r in data['history'] if r['stage']==key and r['result']=='failed']
    if not failures:
        return '',False
    traces=[]
    for row in failures[-3:]:
        path=folder/('check-'+row['id']+'.log')
        traces.append(path.read_text(encoding='utf8',errors='replace') if path.is_file() else '')
    def failed_tests(text):
        return set(re.findall(r'Test\s+#\d+:\s+(.+?)\s+\.+\*\*\*Failed',text))
    repeated=len(traces)>1 and failed_tests(traces[-1]) & failed_tests(traces[-2])
    regex=bool(re.search(r'(Error regular expression found|Required regular expression not found)',traces[-1],re.I))
    ctest='Supervisor: CTest failed' in traces[-1] or '***Failed' in traces[-1]
    if repeated and regex:
        return ('Repeated CTest regex failure in '+', '.join(sorted(repeated))+
                '. Change approach. Replace regex-based checks with exit-status tests backed by independent CLI checks. '
                'Keep all test commands. Remove conflicting PASS/FAIL regex properties, including on WILL_FAIL cases. '
                'If independent checks pass, edit only CMakeLists.txt. Do not iterate on escaping.'),True
    if len(failures)>=2:
        return ('Recovery: identify the broken invariant before editing. Use a different implementation from the last attempt. '
                'Isolate the first failing case and preserve working paths.'),bool(repeated or ctest)
    return 'Repair the first failing check with a minimal targeted edit.',regex or ctest


def repair_context(work,error):
    """Include source context for local compiler errors, never follow paths from logs outside work."""
    excerpts=[]
    for line in error.splitlines():
        match=re.match(r'^(.+?\.(?:cpp|cc|cxx|hpp|h)):(\d{1,8})(?:,\d+)*:',line,re.I)
        if not match:
            continue
        path=work/match[1]
        if '..' in path.parts or ':' in match[1] or not path.is_relative_to(work) or path.resolve()!=path or not path.is_file():
            continue
        if path.stat().st_size>1000000:
            continue
        n=int(match[2])
        lines=path.read_text(encoding='utf8',errors='replace').splitlines()
        if not 1<=n<=len(lines):
            continue
        excerpts.append(f'{match[1]}:{n}\n'+'\n'.join(f'{i+1} {lines[i][:220]}' for i in range(max(n-2,0),min(n+1,len(lines)))))
        if len(excerpts)>=3:
            break
    return '\n'.join(excerpts)


def previous(folder,data,key):
    last = next((r for r in reversed(data['history']) if r['stage']==key and r['result']=='failed'),None)
    if last:
        log=folder/("check-"+last['id']+".log")
        if log.is_file():
            text=log.read_text(encoding='utf-8')
            return (diagnostics(text) if any(ERROR.match(l) for l in text.splitlines())
                    else data.get('error','')),score(text)
    return data.get('error',''),None


def checkpoint(work,folder,tag):
    dest=folder/f'before-{tag}.zip'
    if dest.exists():
        return
    tmp=dest.with_suffix('.tmp')
    with ZipFile(tmp,'w',ZIP_DEFLATED) as archive:
        for path in work.rglob('*'):
            if path.resolve()!=path:
                raise ValueError(f'Unexpected link {path}')
            if path.is_file():
                archive.write(path,path.relative_to(work))
    tmp.replace(dest)

if __name__=='__main__':
    import sys
    import local_ai as server
    from trial_guard import ReadGuard,events
    from build_loop import snapshot
    folder=Path(sys.argv[1]).resolve()
    if folder.parent!=server.ROOT/'04-autonomy':
        raise SystemExit('Not a trial folder')
    data=server.read_json(folder/'progress.json')
    job=server.read_json(folder/'job.json')
    project=Path(job['project']).resolve()
    if project.parent!=server.ROOT/'projects' or snapshot(project,['TASK.md','trial.json'])!=job['snapshot']:
        raise SystemExit('Project inputs changed')
    print('Input hashes OK. Status:',data['status'])
    for row in data['history']:
        tag=row['id']
        trace=folder/f'agent-{tag}.jsonl'
        if not trace.exists():
            continue
        guard=ReadGuard()
        with trace.open('rb') as stream:
            rows=list(events(stream))
        hit=next((e for e in rows if guard.observe(e)),None)
        if hit:
            print(tag,'read-loop detected, seconds to last event:',round((rows[-1]['timestamp']-hit['timestamp'])/1000,1))
    stages=server.read_json(project/'trial.json')['stages']
    if data['next']<len(stages):
        key=stages[data['next']]['id']
        print('Next stage:',key)
        print(previous(folder,data,key)[0])
