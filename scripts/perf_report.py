import json,csv,statistics as st
from pathlib import Path
from datetime import datetime
base=Path(__file__).resolve().parents[1]/'01-local-llm/logs'
columns=['Лог','Слои и режим','Окно','KV8','Лимит, Вт','C++ ток/с','Поиск ток/с','Обработка ток/с','Время, с','Верно из 2','Пик МиБ 3090/5060','Макс. ядро/Hotspot/память','Среднее обеих карт, Вт','Вход без кеша','TTFT поиска, с','ток/Вт·ч']
print('| '+' | '.join(columns)+' |')
print('|'+'---|'*len(columns))
for path in sorted(base.glob('agent-*.perf.jsonl')):
    with path.open(encoding='utf8') as f: jobs=[json.loads(line) for line in f if line.strip()]
    if len(jobs)!=3:continue
    _,a,b=jobs
    log=path.with_suffix('').with_suffix('.csv')
    with log.open() as f: rows=[r for r in csv.DictReader(f) if a['start']<=datetime.fromisoformat(r['time']).timestamp()<=b['end']]
    if not rows:continue
    def peak(*keys):
        return '/'.join(str(round(max(float(r[k]) for r in rows))) for k in keys)
    watts=st.mean(float(r['3090_W'])+float(r['5060_W']) for r in rows)
    eff=3600*sum(j['timings']['predicted_n'] for j in (a,b))/(watts*(b['end']-a['start']))
    print('|', ' | '.join(map(str,['['+path.stem.split('.')[0]+'](../01-local-llm/logs/'+path.name+')',a['profile'][6:],a['context'],a['kv8'],rows[0]['3090_limit_W'],
        round(a['timings']['predicted_per_second'],2),round(b['timings']['predicted_per_second'],2),round(b['timings']['prompt_per_second']),
        round(b['end']-a['start'],2),int(a['ok'])+int(b['ok']),peak('3090_MiB','5060_MiB'),peak('3090_core','3090_hot','3090_mem'),
        round(watts),b['timings']['prompt_n'],round(b['ttft'],2) if b.get('ttft') else '-',round(eff)])),'|')
