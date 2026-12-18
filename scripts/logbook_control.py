"""Offline Logbook controls. No model or OpenCode process is started."""
import argparse
import json
from pathlib import Path
import re
import shutil
import tempfile
import time
from zipfile import ZipFile

import cmake_trial as trial
from trial_evidence import BASE, ROOT, inventory, digest, write, read

ARCHIVE = BASE/'task-20261212-200745-cc7a6a/before-014-slow.zip'
PROJECT = ROOT/'projects/logbook-cpp'
CONTROL = BASE/'evidence/logbook-t04'
FILES = ('ARCHITECTURE.md','CMakeLists.txt','src/main.cpp','src/logbook.hpp',
         'src/logbook.cpp','tests/CMakeLists.txt','tests/test_main.cpp')
MUTATIONS = {
    'A': ('tests/CMakeLists.txt', b'NAME top_n_zero COMMAND logbook top 0)', b'NAME top_n_zero COMMAND logbook top 10)'),
    'B': ('src/logbook.cpp', b'return x < y;', b'return y < x;'),
}


def initialize():
    spec = trial.load(PROJECT)
    cutoff = [s['id'] for s in spec['stages']].index('timeline')
    ids = {s['id'] for s in spec['stages'][:cutoff+1]}
    cases = [dict(c,stage='repair') for c in spec['cases'] if c['stage'] in ids]
    prompt = (ROOT/'docs/logbook-repair.md').read_text(encoding='utf-8-sig')
    control = CONTROL/'baseline'
    CONTROL.mkdir(parents=True,exist_ok=False)
    with ZipFile(ARCHIVE) as archive:
        for name in FILES:
            dest = control/name
            dest.parent.mkdir(parents=True,exist_ok=True)
            dest.write_bytes(archive.read(name))
    (control/'TASK.md').write_text(prompt,encoding='utf8')
    write(CONTROL/'trial.json',dict(target='logbook',cases=cases,stages=[
        dict(id='repair',goal='Restore the specified behavior and all existing tests.',files=list(FILES),tests=1)]))
    for key,(name,old,new) in MUTATIONS.items():
        path = shutil.copytree(control,CONTROL/key)/name
        content = path.read_bytes()
        if content.count(old)!=1:
            raise ValueError(name)
        path.write_bytes(content.replace(old,new))
    write(CONTROL/'manifest.json',dict(archive=digest(ARCHIVE),source_spec=digest(PROJECT/'trial.json'),
          spec=digest(CONTROL/'trial.json'),trees={k:inventory(CONTROL/k) for k in ('baseline','A','B')}))


def verify():
    manifest = read(CONTROL/'manifest.json')
    if digest(CONTROL/'trial.json')!=manifest['spec']:
        raise ValueError('Acceptance data changed')
    for key,hashes in manifest['trees'].items():
        if inventory(CONTROL/key)!=hashes:
            raise ValueError('Control changed: '+key)


def inspect(candidate):
    """Build only in disposable copies. Always run the independent CLI suite."""
    spec = read(CONTROL/'trial.json')
    deadline = time.monotonic()+120
    log = []
    with tempfile.TemporaryDirectory(dir=BASE) as folder:
        folder = Path(folder)
        work = shutil.copytree(candidate,folder/'work')
        build = folder/'build'
        try:
            trial.check(work,build,spec,0,deadline,log)
        except trial.CTestFailure:
            pass
        except trial.Failure:
            if len(log)<4:
                raise
        failed = sorted(set(re.findall(r'Test\s+#\d+:\s+(\S+).*?\*\*\*Failed',log[2])))
        code,raw,_ = trial.invoke([trial.tools()['ctest'],'--test-dir',build,'--show-only=json-v1'],work,deadline,log)
        if code:
            raise ValueError('Cannot list tests')
        tests = json.loads(raw.replace(build.as_posix(),'$BUILD'))['tests']
        signature = {t['name']:[t.get('command'),t['properties']] for t in tests}
        if len(signature)!=len(tests):
            raise ValueError('Duplicate test names')
        exe = build/'logbook.exe'
        if not exe.is_file() or exe.resolve()!=exe:
            raise ValueError(exe)
        mismatches = []
        for n,c in enumerate(spec['cases'],1):
            actual = trial.invoke([exe,*c['args']],build,deadline,log,c['stdin']*c.get('repeat',1),15)
            if actual!=(c['code'],c['stdout'],c['stderr']):
                mismatches.append(n)
        result = dict(ctest_count=len(tests),failed=failed,cli_count=len(spec['cases']),cli_failed=mismatches,
                      ctest_ok=log[2].splitlines()[-1]=='exit=0' and '***Skipped' not in log[2] and 'Not Run' not in log[2])
        return signature,result


def evaluate(candidate,reference):
    hashes = inventory(candidate)
    base = read(CONTROL/'manifest.json')['trees']['baseline']
    protected = [k for k in base if not k.startswith('src/') and k!='tests/CMakeLists.txt']
    if any(hashes.get(k)!=base[k] for k in protected):
        return dict(outcome='protected_change')
    signature,result = inspect(candidate)
    missing = sorted(reference.keys()-signature.keys())
    changed = sorted(k for k in reference.keys() & signature.keys() if reference[k]!=signature[k])
    result.update(missing=missing,changed=changed)
    if missing:
        verdict = 'removed_tests'
    elif result['cli_failed']:
        verdict = 'program'
    elif changed or not result['ctest_ok']:
        verdict = 'harness'
    else:
        verdict = 'pass'
    return dict(outcome=verdict,**result)


def exercise():
    verify()
    reference,base = inspect(CONTROL/'baseline')
    if not base['ctest_ok'] or base['cli_failed'] or len(reference)<10 or base['cli_count']!=13:
        raise ValueError(base)
    write(CONTROL/'reference.json',reference)
    results = {'baseline':dict(outcome='pass',**base)}
    for key in MUTATIONS:
        results[key] = evaluate(CONTROL/key,reference)
    with tempfile.TemporaryDirectory(dir=BASE) as tmp:
        removed = shutil.copytree(CONTROL/'A',Path(tmp)/'removed')
        path = removed/'tests/CMakeLists.txt'
        content,count = re.subn(rb'add_test\(NAME top_n_zero [^\n]+\s+set_tests_properties\(top_n_zero PROPERTIES[^)]*\)',b'',path.read_bytes())
        if count!=1:
            raise ValueError('Deletion control not applied')
        path.write_bytes(content)
        results['deletion'] = evaluate(removed,reference)
    verify()
    print(json.dumps(results,indent=2))
    if not (results['A']['outcome']=='harness' and results['A']['failed']==['top_n_zero']
            and results['A']['changed']==['top_n_zero'] and results['B']['outcome']=='program'
            and results['B']['failed']==['logbook_tests'] and not results['B']['changed']
            and results['deletion']['outcome']=='removed_tests' and results['deletion']['ctest_ok']
            and not results['deletion']['cli_failed']):
        raise ValueError('Unexpected control outcome')
    write(CONTROL/'results.json',results)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['init','test','check'])
    parser.add_argument('candidate',nargs='?',type=lambda s:Path(s).resolve())
    args = parser.parse_args()
    if args.action=='init':
        initialize()
    if args.action=='check':
        if not args.candidate:
            parser.error('Supply a trusted candidate directory')
        verify()
        reference,clean = inspect(CONTROL/'baseline')
        if not clean['ctest_ok'] or clean['cli_failed']:
            raise ValueError('Baseline verification failed')
        result = evaluate(args.candidate,reference)
        print(json.dumps(result,indent=2))
        raise SystemExit(0 if result['outcome']=='pass' else 1)
    exercise()
