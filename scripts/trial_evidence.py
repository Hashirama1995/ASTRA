"""Offline CMake trial snapshots, independent replay and evidence cards."""
import argparse
import csv
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
import time

import cmake_trial as trial

ROOT = trial.server.ROOT
BASE = ROOT / '04-autonomy'
SKILL = Path('.opencode/skills/cmake-ctest/SKILL.md')


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2)+'\n', encoding='utf8')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inventory(folder):
    result = {}
    for p in sorted(folder.rglob('*')):
        if p.resolve() != p or p.is_symlink() or p.is_junction():
            raise ValueError(f'Linked input: {p}')
        if p.is_file():
            result[p.relative_to(folder).as_posix()] = digest(p)
    return result


def verify(bundle):
    manifest = read(bundle/'manifest.json')
    if inventory(bundle/'snapshot') != manifest['sha256']:
        raise ValueError('Snapshot integrity check failed')
    return manifest


def audit(bundle):
    verify(bundle)
    if (bundle/'card.json').exists():
        data = read(bundle/'card.json')
        if digest(bundle/'manifest.json') != data['snapshot']:
            raise ValueError('Snapshot does not match card')
        for name,value in data['sources'].items():
            if digest(ROOT/name)!=value:
                raise ValueError(f'Changed evidence: {name}')


def freeze(task, bundle, last):
    job = read(task/'job.json')
    project = Path(job['project']).resolve()
    if not project.is_relative_to(ROOT/'projects'):
        raise ValueError(project)
    before = inventory(task/'work'), digest(task/'progress.json')
    progress = read(task/'progress.json')
    if progress['status'] == 'running' or progress['history'][-1]['id'] != last:
        raise ValueError('Unexpected trial state or attempt')
    bundle.mkdir(parents=True, exist_ok=False)
    snap = bundle/'snapshot'
    shutil.copytree(task/'work', snap/'work')
    for name in ['progress.json', 'job.json', 'toolchain.json', 'plan.json']:
        shutil.copy2(task/name, snap/name)
    (snap/'project').mkdir()
    for name in ['TASK.md','trial.json']:
        dest = snap/'project'/name
        shutil.copy2(project/name, dest)
        if digest(dest) != job['snapshot'][name]:
            raise ValueError(f'Changed acceptance input: {name}')
    if digest(snap/'work/TASK.md') != digest(snap/'project/TASK.md'):
        raise ValueError('Task mismatch')
    for path in [SKILL, Path('opencode.json'), *[p.relative_to(ROOT) for p in (ROOT/'scripts').glob('*.py')]]:
        dest = snap/'capture'/path
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT/path, dest)
    if before != (inventory(snap/'work'),digest(snap/'progress.json')) or before != (inventory(task/'work'),digest(task/'progress.json')):
        raise ValueError('Source changed during capture')
    write(bundle/'manifest.json', dict(task=task.name, after=last, captured=datetime.now().astimezone().isoformat(),
         scope='capture/ is harness at snapshot time, not historical', sha256=inventory(snap)))
    verify(bundle)


def ctest(text):
    m = re.search(r'(\d+) tests failed out of (\d+)',text)
    if m:
        return [int(m[2])-int(m[1]), int(m[2])]
    return None


def replay(bundle):
    manifest = verify(bundle)
    snap = bundle/'snapshot'
    index = read(snap/'progress.json')['next']
    spec = trial.load(snap/'project')
    log = []
    deadline = time.monotonic()+120
    with tempfile.TemporaryDirectory(dir=BASE) as tmp:
        tmp = Path(tmp)
        work = shutil.copytree(snap/'work', tmp/'work')
        build = tmp/'build'
        try:
            trial.check(work,build,spec,index,deadline,log)
        except trial.CTestFailure:
            pass
        else:
            raise ValueError('Expected CTest failure did not recur')
        counts = ctest(log[-1])
        failed = sorted(set(re.findall(r'Test\s+#\d+:\s+(\S+).*?\*\*\*Failed',log[-1])))
        exe = build/(spec['target']+'.exe')
        if not exe.is_file() or exe.resolve()!=exe:
            raise ValueError(exe)
        ids = {s['id'] for s in spec['stages'][:index+1]}
        cases = []
        for n,c in enumerate(spec['cases'],1):
            if c['stage'] not in ids:
                continue
            rc,out,err = trial.invoke([exe,*c['args']],build,deadline,log,c['stdin']*c.get('repeat',1),15,exact_lf=spec['exact_lf'])
            expected = (c['code'],c['stdout'],c['stderr'])
            cases.append(dict(number=n,stage=c['stage'],args=c['args'],passed=(rc,out,err)==expected,
                              normalized=(rc,out.replace('\r\n','\n'),err)==expected))
    verify(bundle)
    task = BASE/manifest['task']
    unchanged = inventory(task/'work') == inventory(snap/'work') and digest(task/'progress.json')==digest(snap/'progress.json')
    result = dict(ctest=counts,failed_tests=failed,strict=sum(c['passed'] for c in cases),
                  normalized=sum(c['normalized'] for c in cases),cases=cases,source_matches_snapshot=unchanged,
                  harness=digest(Path(trial.__file__)),toolchain=trial.tools())
    (bundle/'replay.log').write_text('\n'.join(log),encoding='utf8')
    write(bundle/'replay.json',result)
    print(counts,result['strict'],result['normalized'],len(cases),'source matches:',unchanged)
    if not counts or counts[0]==counts[1] or result['strict']==result['normalized'] or result['normalized']!=len(cases):
        raise ValueError('Both defects required')


def classify(row, text, error):
    tests = ctest(text)
    cli = re.search(r'acceptance=(\d+)/(\d+)',text)
    status = 'unknown'
    if not text.strip() and not error and row['result']!='infra':
        return dict(outcome=status,error=None,ctest=None,cli=None,cli_status='unknown')
    if error or row['result']=='infra' or 'OpenCode failed' in text:
        status = 'infra'
    elif row['result']=='passed':
        status = 'passed'
    elif tests and tests[0]<tests[1]:
        status = 'ctest_failed'
    elif 'Exact LF required' in text or cli and cli[1]!=cli[2]:
        status = 'cli_failed'
    elif row['result']=='interrupted':
        status = 'interrupted'
    elif row['result']=='failed':
        status = 'failed'
    skipped = status in ('ctest_failed','infra') and not cli
    return dict(outcome=status,error=error or row.get('stop') or None,ctest=tests,
                cli=[int(cli[1]),int(cli[2])] if cli else None,
                cli_status='measured' if cli else 'skipped' if skipped else 'unknown')


def trace_stats(path):
    times,seen = [],set()
    reads = repeats = denied = 0
    error = None
    for line in path.read_text(encoding='utf8').splitlines():
        e = json.loads(line)
        if e.get('timestamp'):
            times.append(e['timestamp']/1000)
        if e['type']=='error':
            error = e['error'].get('type')
        if e['type']!='tool_use':
            continue
        part = e['part']
        state = part['state']
        if part['tool']=='read':
            if state['status']=='completed':
                reads+=1
                key = json.dumps(state.get('input'),sort_keys=True)
                repeats+=key in seen
                seen.add(key)
            elif state['status']=='error':
                denied+=1
        elif part['tool'] in ('write','edit','patch','apply_patch') and state['status']=='completed':
            seen.clear()
    return error, (min(times),max(times)) if times else None, dict(reads=reads,repeats=repeats,read_errors=denied)


def telemetry(rows, window):
    start,end = window
    wh = covered = 0
    valid = [r for r in rows if start<=r['ts']<=end]
    for a,b in zip(valid,valid[1:]):
        dt = b['ts']-a['ts']
        watts = [r.get(g+'_W') for r in (a,b) for g in ('3090','5060')]
        if 0<dt<=3 and all(watts):
            covered+=dt
            wh+=sum(map(float,watts))*dt/7200
    fields = ['3090_hot','3090_mem','3090_limit_W','3090_MiB','5060_MiB']
    return dict(gpu_wh=round(wh,3) if covered else None,covered_s=round(covered,2),
                span_s=round(end-start,2),peaks={k:max((float(r[k]) for r in valid if r.get(k)),default=None) for k in fields})


def card(bundle, first):
    manifest = verify(bundle)
    audit(bundle)
    task = BASE/manifest['task']
    snap = bundle/'snapshot'
    history = read(snap/'progress.json')['history']
    ids = [r['id'] for r in history]
    if first not in ids:
        raise ValueError('Unknown first attempt')
    rows = history[ids.index(first):]
    if len({r.get('server_log') for r in rows})!=1:
        raise ValueError('Select attempts from a single run')
    sources = {}
    def source(p):
        key = p.relative_to(ROOT).as_posix()
        if p.is_file():
            sources[key] = digest(p)
            return p.read_text(encoding='utf-8-sig',errors='replace')
        return ''
    server = Path(rows[-1]['server_log']) if rows[-1].get('server_log') else None
    samples = []
    raw = source(server) if server else ''
    if server:
        for sample in csv.DictReader(source(server.with_suffix('.csv')).splitlines()):
            sample['ts'] = datetime.fromisoformat(sample['time']).timestamp()
            samples.append(sample)
    model = re.search(r"loading model '([^']+)'",raw)
    params = {}
    for key in ['temp','top_k','top_p','min_p','seed']:
        values = sorted(set(re.findall(r'\b'+key+r'\s*=\s*([-\d.]+)',raw)))
        params[key] = values or None
    records = []
    for row in rows:
        tag = row['id']
        trace = task/f'agent-{tag}.jsonl'
        text = source(task/f'check-{tag}.log')
        error,window,stats = trace_stats(trace) if source(trace) else (None,None,{})
        rec = {k:row.get(k) for k in ('id','stage','result','gpu_profile','context','budget','tokens','seconds','peak')}
        rec.update(classify(row,text,error),**stats)
        rec['telemetry'] = telemetry(samples,window) if samples and window else None
        rec['event_window'] = window
        records.append(rec)
    job = read(snap/'job.json')
    report = dict(generator=digest(Path(__file__)),task=task.name,after=manifest['after'],snapshot=digest(bundle/'manifest.json'),
        model=Path(model[1]).name if model else None,sampling=params,inputs=job['snapshot'],
        historical_harness=None,historical_skill=None,ram_peak=None,human_interventions=None,
        thermal_limits=None,time_budget=None,attempts=records,sources=sources,
        seconds=round(sum(r['seconds'] for r in records),2),
        output_tokens=sum(r['tokens'] for r in records) if all(r['tokens'] is not None for r in records) else None)
    write(bundle/'card.json',report)
    def show(v):
        return 'н/д' if v is None else str(v)
    def pair(v):
        return '/'.join(map(str,v)) if v else 'н/д'
    lines = [f"# Карточка {first} — {manifest['after']}",'',
        f"Задача {task.name}. Модель {show(report['model'])}. Профиль {show(rows[-1].get('gpu_profile'))}, контекст {show(rows[-1].get('context'))}, budget {show(rows[-1].get('budget'))}.",
        f"Сумма попыток {report['seconds']} с, выходных токенов {show(report['output_tokens'])}.",
        '', '| Попытка | Исход | CTest | CLI при запуске | Секунды | Токены | Чтения / повторы | Пик VRAM, МиБ | GPU, Вт·ч | Покрытие, с |',
        '|---|---|---|---|---:|---:|---:|---:|---:|---:|']
    for r in records:
        t = r['telemetry'] or {}
        cli = 'пропущено' if r['cli_status']=='skipped' else pair(r['cli'])
        coverage = f"{t['covered_s']} / {t['span_s']}" if t else 'н/д'
        link = f"[{r['id']}](../../{task.name}/check-{r['id']}.log)" if (task/f"check-{r['id']}.log").exists() else r['id']
        lines.append('| '+' | '.join(map(show,[link,r['error'] or r['outcome'],pair(r['ctest']),cli,r['seconds'],r['tokens'],
            f"{r['reads']} / {r['repeats']}" if 'reads' in r else None,r['peak'],t.get('gpu_wh'),coverage]))+' |')
    lines+=['','Пик VRAM взят из progress. Повтором считается идентичный запрос чтения до следующего успешного редактирования.',
        'Энергия оценена по сумме мощности обеих GPU между первым и последним событием OpenCode каждой попытки. Интегрирование трапециями, интервалы более 3 с исключены. Это часть запуска, включая фоновую нагрузку GPU.',
        'н/д означает отсутствие подтверждённых данных. Версии харнесса и навыка на момент старого запуска, лимиты температуры и времени, пик RAM и ручные вмешательства неизвестны. Текущие версии сохранены отдельно.',
        '', '[Данные и хеши журналов](card.json) · [Манифест снимка после запуска](manifest.json)']
    (bundle/'card.md').write_text('\n'.join(lines)+'\n',encoding='utf8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['freeze','verify','replay','card'])
    parser.add_argument('bundle',type=lambda x:Path(x).resolve())
    parser.add_argument('--task',type=lambda x:Path(x).resolve())
    parser.add_argument('--after')
    parser.add_argument('--first')
    args = parser.parse_args()
    if args.action=='freeze':
        if not args.task or not args.after or args.bundle.is_relative_to(args.task):
            parser.error('Supply --task, --after and a new folder outside the task')
        freeze(args.task,args.bundle,args.after)
    elif args.action=='card':
        if not args.first:
            parser.error('Supply --first')
        card(args.bundle,args.first)
    elif args.action=='replay':
        replay(args.bundle)
    else:
        audit(args.bundle)
    print(args.action,'OK')


if __name__=='__main__':
    main()
