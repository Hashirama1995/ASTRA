"""Run short solo comparisons at 280 and 297.5 W. Requires the verified UV curve."""
import argparse,subprocess,sys,time
from pathlib import Path
from perf_compare import trial,sample,ai
def limit(percent):
    if ai.running(): raise RuntimeError('GPU busy')
    subprocess.run([sys.executable,'-B',str(Path(__file__).with_name('uv3090.py')),f'pl{percent}'],check=True)
    time.sleep(2)
    if abs(sample()['3090_limit_W']-3.5*percent)>.1: raise RuntimeError('Limit mismatch')
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--spec',choices=['plain','ngram'],default='plain')
    args=parser.parse_args()
    if ai.running() or sample()['3090_limit_W']!=280: raise RuntimeError('Requires idle server and 280 W')
    try:
        for pl in (80,85):
            limit(pl)
            for i in range(90):
                r=sample()
                if r['3090_mem']<=60 and r['3090_core']<=47: break
                time.sleep(2)
            else: raise RuntimeError('Cooldown timeout')
            trial('100',args.spec,65536,False,high=pl==85)
    finally:
        if not ai.running():
            limit(80)
