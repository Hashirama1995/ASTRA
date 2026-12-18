"""Summarize one balanced 8/12/16 sweep starting at a named agent log."""
import csv
import json
import sys
from pathlib import Path
from statistics import median

LOGS = Path(__file__).resolve().parents[1] / '01-local-llm/logs'
ORDER = (12,16,8,16,8,12,8,12,16)


def summarize(first):
    files = sorted(p for p in LOGS.glob('agent-*.perf.jsonl') if p.name >= first)[:9]
    if len(files) != 9 or not files[0].name.startswith(first):
        raise ValueError('Expected nine runs starting at ' + first)
    groups = {8: [], 12: [], 16: []}
    for n, path in zip(ORDER, files):
        jobs = [json.loads(line) for line in path.read_text(encoding='utf8').splitlines()]
        if [j['job'] for j in jobs] != ['warm','cpp','lookup'] or any(
                j['profile'] != f'Bench-100-draft{n}' or j['context'] != 65536
                or j['long'] or j['kv8'] for j in jobs):
            raise ValueError(path)
        _, cpp, lookup = jobs
        with path.with_suffix('').with_suffix('.csv').open() as f:
            samples = list(csv.DictReader(f))
        if not samples or any(r['stop'] or float(r['3090_limit_W']) != 280 for r in samples):
            raise ValueError(path)
        t = cpp['timings']
        groups[n].append((t['predicted_per_second'],lookup['timings']['predicted_per_second'],
                          lookup['end']-cpp['start'],100*t['draft_n_accepted']/t['draft_n'],
                          int(cpp['ok'])+int(lookup['ok']),
                          *(max(float(r[k]) for r in samples) for k in
                            ('3090_hot','3090_mem','3090_MiB','5060_MiB'))))
    for n, rows in groups.items():
        cols = list(zip(*rows))
        values = [median(c) for c in cols[:4]] + [sum(cols[4])] + [max(c) for c in cols[5:]]
        print('|', n, '|', ' | '.join(f'{v:.2f}' if i < 4 or i == 5 else str(int(v))
                                      for i,v in enumerate(values)), '|')


if __name__ == '__main__':
    summarize(sys.argv[1])
