"""Exercise automatic OpenCode compaction on a synthetic, multi-turn CI log."""
import json, time, sqlite3
from contextlib import closing
from pathlib import Path
from check_context import make_prompt, measure, EXPECTED
from local_ai import ROOT, PROGRESS, CLIENT_LOCK, read_json, exclusive_file

with exclusive_file(CLIENT_LOCK, 900):
    state = read_json(PROGRESS)
    if state.get('phase') != 'ready' or state.get('context') != 32768:
        raise SystemExit('Start Agent -ServeOnly -Context 32768')
    folder = ROOT/'projects'/time.strftime('compact-%Y%m%d-%H%M%S')
    folder.mkdir()
    cfg = json.loads((ROOT/'opencode.json').read_text())
    cfg['compaction'] = {'background':False,'buffer':'40%','keep':{'tokens':3000}}
    cfg['providers']['local']['models']['qwen']['limit']['output']=8192
    cfg['permissions'] += [dict(action=a, resource='*', effect='deny') for a in ('execute','subagent')]
    cfg['permissions'][1]['effect']='deny'
    (folder/'opencode.json').write_text(json.dumps(cfg,indent=2))
    rows = make_prompt(420).splitlines()[2:-2]
    prompts = ['Remember the ORBIT-417 facts for later. Reply only OK. No tools.\n' +
               '\n'.join(rows[i:i+106]) for i in range(0,len(rows),106)]
    prompts.append('Use the earlier ORBIT-417 records. '+make_prompt(1).splitlines()[0])
    result, elapsed, idle, samples, timing = measure(folder,prompts,Path(state['log']))
    lines = (folder/'opencode.jsonl').read_text(encoding='utf-8').splitlines()
    session = next(json.loads(line)['result']['sessionId'] for line in lines if json.loads(line).get('id')==2)
    with closing(sqlite3.connect((ROOT/'02-opencode/profile/data/opencode.db').as_uri()+'?mode=ro', uri=True)) as db:
        events = db.execute("SELECT json_extract(data,'$.status'), json_extract(data,'$.tokens') FROM session_message WHERE session_id=? AND type='compaction'",(session,)).fetchall()
    report = dict(result=result, session=session, compactions=events, seconds=elapsed,peak=max(x[0] for x in samples), timing=timing,
                  correct=read_json(folder/'incident.json')==EXPECTED)
    (folder/'report.json').write_text(json.dumps(report,indent=2))
    print(folder, result, elapsed,report['correct'])
    if not report['correct'] or not events or any(status=='failed' for status,_ in events):
        raise SystemExit('Check report.json: missing compaction, failure or wrong result')
