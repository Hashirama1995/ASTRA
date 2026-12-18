import unittest
from unittest.mock import patch
import tempfile
import io
import json
import os
import sys
from pathlib import Path
import dual_gpu as d
import dual_sensors as sensors


class DualTests(unittest.TestCase):
    def test_uv_hot_log_only(self):
        with patch.dict(os.environ,LOCAL_INF_STRESS_HOTSPOT_LOG_ONLY='1',LOCAL_INF_UV_CHECK='1'):
            g=sensors.Guard('test.csv',1290)
            r={**self.row,'3090_hot':101,'3090_sw_thermal_us':0}
            self.assertFalse(g.evaluate(r,0))
            self.assertFalse(g.evaluate({**r,'3090_sw_thermal_us':2000000},15))
            self.assertIn('core',g.evaluate({**r,'3090_core':83},16))
            self.assertIn('hot',sensors.Guard('test.csv').reason(r,0))

    def test_palit_memory(self):
        g=sensors.Guard('test.csv')
        r={**self.row,'3090_mem':99}
        self.assertFalse(g.reason(r,0))
        high={**r,'3090_mem':100}
        self.assertFalse(g.reason(high,1))
        self.assertFalse(g.reason({**high,'3090_mem':102},11))
        self.assertFalse(g.reason(r,12))
        self.assertFalse(g.reason(high,13))
        self.assertFalse(g.reason(high,23))
        self.assertIn('3090 mem',g.reason(high,23.01))
        self.assertIn('5060 mem',g.reason({**r,'5060_mem':96},3))

    def test_bench85(self):
        with patch.dict(os.environ,LOCAL_INF_UV_CHECK='1',LOCAL_INF_BENCH_85='1',LOCAL_INF_POST_SERVICE_332W='0'):
            g=sensors.Guard('test.csv',300)
            r={**self.row,'3090_limit_W':297.5}
            self.assertFalse(g.reason(r,0))
            self.assertIn('297.5',g.reason({**r,'3090_limit_W':301},1))
            self.assertIn('280',sensors.Guard('test.csv').reason(r,0))

    def test_palit105(self):
        g=sensors.Guard('test.csv')
        g.uv_check=g.palit105=True
        r={**self.row,'3090_hot':104.9,'3090_sw_thermal_us':0}
        self.assertFalse(g.evaluate(r,0))
        self.assertFalse(g.evaluate({**r,'3090_sw_thermal_us':1500000},15))
        self.assertIn('3090 hot',g.evaluate({**r,'3090_hot':105},16))
        self.assertIn('5060 hot',g.evaluate({**r,'5060_hot':100},17))
        self.assertIn('core',g.evaluate({**r,'3090_core':83},18))
        self.assertIn('hot',sensors.Guard('test.csv').reason(r,0))

    def test_log_only(self):
        with patch.dict(os.environ,LOCAL_INF_STRESS_HOTSPOT_LOG_ONLY='1'):
            g=sensors.Guard('test.csv',1200)
            r={**self.row,'3090_hot':104,'5060_hot':101}
            for t in (0,15):
                self.assertFalse(g.evaluate(r,t))
                self.assertIn('hotspot',r['warning'])
            self.assertIn('hot',sensors.Guard('test.csv').reason(r,0))
            self.assertIn('core',g.reason({**r,'3090_core':83},16))

    def test_sw_recheck(self):
        with tempfile.TemporaryDirectory(dir=d.ai.STATE) as tmp:
            guard=sensors.Guard(Path(tmp)/'test.csv',900)
            base=dict(self.row,stamp=20,**{'3090_sw_thermal_us':0})
            alert={**base,'3090_sw_thermal':1,'3090_alarm':1}
            self.assertFalse(guard.evaluate(alert.copy(),1))
            brief={**base,'3090_sw_thermal_us':71791}
            self.assertFalse(guard.evaluate(brief,2))
            self.assertIn('+71791',brief['event'])
            self.assertFalse(guard.evaluate({**brief,'3090_sw_thermal_us':999999},3))
            self.assertIn('>=1s',guard.evaluate({**brief,'3090_sw_thermal_us':1000000},4))
            self.assertFalse(guard.evaluate({**brief,'3090_sw_thermal_us':1100000},65))
            self.assertFalse(guard.evaluate({**alert,'3090_sw_thermal_us':1100000},66))
            self.assertIn('sustained',guard.evaluate({**alert,'3090_sw_thermal_us':1100000},68))
            self.assertIn('power_brake',guard.evaluate({**alert,'3090_power_brake':1},7))
            self.assertIn('3090 hot',guard.evaluate({**alert,'3090_hot':100},8))

    def test_worker_stops_dummy_process(self):
        ai=d.ai
        with tempfile.TemporaryDirectory(dir=ai.STATE) as tmp:
            root=Path(tmp)
            request=root/'request.json'
            progress=root/'status.json'
            ai.write_json(request,dict(mode='agent',ticket='fake',dual='Baseline'))
            cmd=[sys.executable,'-B','-c','import time; time.sleep(8)']
            readings=iter([self.row.copy(),{**self.row,'3090_hot':101}])
            with patch.multiple(ai,LLAMA=root,RUNTIME_LOCK=root/'gpu.lock',
                                REQUEST=request,PROGRESS=progress),patch.object(
                    ai,'server_command',return_value=(cmd,root,os.environ.copy())),patch.object(
                    ai,'supervise_process_tree'),patch.object(ai,'check_ports'),patch.object(
                    ai,'probe',return_value=True),patch.object(sensors,'sample',side_effect=readings):
                ai.worker('fake')
            state=ai.read_json(progress)
            self.assertIn('pid',state)
            self.assertEqual(state['phase'],'failed')
            self.assertIn('3090 hot',state['error'])

    def test_benchmark(self):
        state=dict(log='',ticket='test',dual='DualGPU-64K',context=65536,budget=512)
        with tempfile.TemporaryDirectory(dir=d.ai.STATE) as tmp:
            path=Path(tmp)/'test.log'
            state['log']=str(path)
            reply=dict(choices=[dict(message=dict(content=json.dumps(d.EXPECTED)))])
            with patch.object(d.ai,'running',return_value=True),patch.object(
                    d.ai,'read_json',return_value=state),patch.object(
                    d.ai.HTTP,'open',return_value=io.BytesIO(json.dumps(reply).encode())) as send,patch.object(
                    d.time,'monotonic',side_effect=[0,1,2,3,61]):
                d.benchmark(state,1,True)
            prompt=json.loads(send.call_args.args[0].data)['messages'][0]['content']
            for value in d.EXPECTED.values():
                self.assertIn(value,prompt)
            self.assertTrue(json.loads(path.with_suffix('.jsonl').read_text())['correct'])

    def setUp(self):
        self.row = {'cpu_C':65,'3090_limit_W':280}
        for gpu in ('3090','5060'):
            self.row.update({gpu+'_'+k:v for k,v in dict(core=60,mem=70,hot=92,alarm=0).items()})
        self.guard = sensors.Guard('unused')

    def test_stress_only_hotspot(self):
        guard=sensors.Guard('unused',1500)
        row={**self.row,'3090_hot':99.9}
        with patch.dict(os.environ,LOCAL_INF_STRESS_HOTSPOT_100='1'):
            for t in (0,11):
                self.assertFalse(guard.reason(row,t))
            self.assertTrue(guard.reason({**row,'3090_hot':100},12))
            self.assertFalse(guard.reason({**row,'3090_mem':96},12))
            self.assertFalse(self.guard.reason(row,0))
            self.assertTrue(self.guard.reason(row,11))

    def test_hot(self):
        self.row['3090_hot']=96
        self.assertFalse(self.guard.reason(self.row,0))
        self.assertTrue(self.guard.reason(self.row,10))
        self.row['3090_hot']=94
        self.assertFalse(self.guard.reason(self.row,11))
        self.row['3090_hot']=97
        self.assertFalse(self.guard.reason(self.row,12))

    def test_limits(self):
        for flag in ('sw_thermal','hw_thermal','power_brake'):
            self.assertIn(flag,self.guard.reason({**self.row,'3090_alarm':1,'3090_'+flag:1},0))
        for key,v in [('3090_limit_W',350),('5060_alarm',1),('3090_hot',100),
                      ('5060_mem',96),('cpu_C',90),('3090_core',83)]:
            self.assertTrue(self.guard.reason({**self.row,key:v},0))
        self.guard.end=10
        self.assertTrue(self.guard.reason(self.row,11))

    def test_post_service_cap(self):
        row={**self.row,'3090_limit_W':332.5}
        with patch.dict(os.environ,LOCAL_INF_POST_SERVICE_332W='0'):
            self.assertTrue(self.guard.reason(row,0))
        with patch.dict(os.environ,LOCAL_INF_POST_SERVICE_332W='1'):
            self.assertFalse(self.guard.reason(row,0))
            self.assertTrue(self.guard.reason({**row,'3090_limit_W':350},0))
            self.assertTrue(self.guard.reason({**row,'3090_hot':100},0))

    def test_stop_recorded(self):
        with tempfile.TemporaryDirectory(dir=d.ai.STATE) as tmp:
            path=Path(tmp)/'stop.csv'
            with patch.object(sensors,'sample',return_value={**self.row,'3090_hot':101}):
                with self.assertRaises(RuntimeError):
                    sensors.Guard(path).check()
            self.assertIn('3090 hot',path.read_text())

    def test_stale(self):
        with patch.object(sensors,'hwinfo',return_value={'stamp':0}),patch.object(
                sensors.subprocess,'check_output',return_value='a\nb'):
            with self.assertRaises(RuntimeError):
                sensors.sample()

    def test_exclusion(self):
        with patch.object(d.ai,'running',return_value=True),patch.object(d.ai,'stop') as stop:
            with self.assertRaises(RuntimeError):
                d.ai.start('agent',65536,False,False,dual='DualGPU-64K')
            stop.assert_not_called()

    def test_draft_devices(self):
        with patch.object(d.ai,'require_files'):
            for n in (2,4,8,12,16):
                cmd,_,env=d.ai.server_command('agent',dict(context=65536,dual=f'Bench-100-draft{n}'))
                self.assertNotIn('CUDA_VISIBLE_DEVICES',env)
                self.assertEqual(cmd[cmd.index('--device')+1],'CUDA0')
                self.assertEqual(cmd[cmd.index('--spec-draft-device')+1],'CUDA1')
                self.assertEqual(cmd[cmd.index('--spec-draft-n-max')+1],str(n))
            with self.assertRaises(ValueError):
                d.ai.server_command('agent',dict(context=65536,dual='Bench-77-draft4'))

    def test_args(self):
        for key,(ctx,budget) in d.PROFILES.items():
            with patch.object(d.ai,'require_files'):
                cmd,_,env=d.ai.server_command('agent',dict(context=ctx,budget=budget,dual=key))
            if key.startswith('DualDraft'):
                self.assertIn('draft-simple',cmd)
                self.assertEqual(cmd[cmd.index('--spec-draft-n-max')+1],key[9:])
            elif key in ('Single','Solo64','SoloSpec'):
                self.assertEqual('ngram-simple' in cmd,key=='SoloSpec')
                self.assertEqual(env['CUDA_VISIBLE_DEVICES'],'0')
            else:
                self.assertIn('94,6' if key=='Palit94' else '77,23',cmd)
            self.assertIn(str(budget),cmd)
            self.assertEqual('Q6_K' in str(cmd[2]),key=='Q6')
        self.assertNotIn('--tensor-split',d.ai.server_command('agent',dict(context=32768))[0])


if __name__=='__main__':
    unittest.main()
