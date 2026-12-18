import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import cmake_trial as trial
import trial_guard as guard
import trial_feedback as feedback


def read(path,offset=1):
    return dict(type='tool_use',part=dict(tool='read',state=dict(status='completed',input=dict(path=path,offset=offset))))


class Recovery(unittest.TestCase):
    def test_exact_lf(self):
        cmd=[sys.executable,'-B','-c',"import sys; sys.stdout.buffer.write(b'ok\\r\\n')"]
        for strict,expected in [(False,'ok\n'),(True,'ok\r\n')]:
            self.assertEqual(trial.invoke(cmd,self.folder,self.deadline,[],exact_lf=strict)[1],expected)

    def test_scattered_repeats(self):
        detector=guard.ReadGuard()
        for i in range(16):
            self.assertFalse(detector.observe(read(f'file{i}.cpp')))
        self.assertFalse(detector.observe(read('file0.cpp')))
        self.assertTrue(detector.observe(read('file1.cpp')))
        detector.observe(dict(type='tool_use',part=dict(tool='write',state=dict(status='completed'))))
        self.assertFalse(detector.observe(read('file1.cpp')))

    def test_fixture_bytes(self):
        folder=self.folder/'tests'
        folder.mkdir()
        path=folder/'summary_crlf.in'
        error='17/27 Test #17: summary_crlf ........***Failed'
        path.write_bytes(b'a\\r\nb\\r\n')
        info=feedback.fixture_context(self.folder,error)
        self.assertIn('before LF=2',info)
        self.assertIn('Missing actual CRLF',info)
        path.write_bytes(b'\xef\xbb\xbfa\r\nb\r\n')
        info=feedback.fixture_context(self.folder,error)
        self.assertIn('CRLF=2',info)
        self.assertIn('UTF8-BOM=True',info)
        self.assertNotIn('Missing',info)
        self.assertFalse(feedback.fixture_context(self.folder,'Test #1: ../secret ....***Failed'))
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=trial.server.ROOT/'04-autonomy')
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.project=trial.server.ROOT/'projects/logbook-cpp'
        self.args=SimpleNamespace(context=32768,steps=10)
        self.spec=trial.load(self.project)
        self.spec['stages']=self.spec['stages'][1:2]
        self.spec['stages'][0]['files']=[]
        self.deadline=time.monotonic()+60

    def job(self,edit):
        with patch.object(trial.server,'supervise_process_tree'),patch.object(trial.build_loop,'edit',edit),contextlib.redirect_stdout(io.StringIO()):
            return trial.run(self.folder,self.project,self.spec,self.args,self.deadline)

    def test_reads(self):
        detector=guard.ReadGuard()
        for i in range(50):
            self.assertFalse(detector.observe(read('file.cpp',i*20)))
        for i in range(3):
            self.assertFalse(detector.observe(read('test')))
        self.assertTrue(detector.observe(read('test')))
        detector.observe(dict(type='tool_use',part=dict(tool='edit',state=dict(status='completed'))))
        self.assertFalse(detector.observe(read('test')))

    def test_live_watch(self):
        trace=self.folder/'events.jsonl'
        code='import time;print('+repr((json.dumps(read('a'))+'\n')*4)+',flush=True);time.sleep(30)'
        cmd=[sys.executable,'-B','-c',code]
        self.assertEqual(guard.watch(cmd,self.folder,trace,os.environ.copy(),time.monotonic()+8),'read-loop')
        self.assertEqual(guard.watch([sys.executable,'-B','-c','import time; time.sleep(10)'],
                                     self.folder,trace,os.environ.copy(),time.monotonic()+.5),'timeout')

    def test_diagnostics(self):
        text='A:/work/test.cpp:17:4: error: first\n'+'...'*5000+'\nA:/work/test.cpp:23:4: error: first\nA:/work/test.cpp:82:2: error: last\n'
        self.assertEqual(feedback.diagnostics(text),'test.cpp:17,23: first\ntest.cpp:82: last')

    def test_adaptive(self):
        def check(work,build,spec,i,deadline,log):
            n=int((self.folder/'progress.json').read_text().split('"current": "')[1][:3])
            if n==5:
                return 3
            log.append(' --build x\n'+str([17,17,4,4][n-1])+' errors generated.')
            raise trial.Failure('build failure')
        with patch.object(trial,'check',check):
            self.assertTrue(self.job(lambda *a:[]))
        data=trial.server.read_json(self.folder/'progress.json')
        self.assertEqual(data['history'][2]['trend'],'progress')
        self.assertEqual(data['next'],1)

    def test_timeout_checks_real_build(self):
        def edit(work,*args):
            (work/'CMakeLists.txt').write_text('cmake_minimum_required(VERSION 3.20)\nproject(probe LANGUAGES CXX)\nenable_testing()\nadd_executable(probe probe.cpp)\nadd_test(NAME starts COMMAND probe)\n')
            (work/'probe.cpp').write_text('int main(){return 0;}')
            raise subprocess.TimeoutExpired('fixture',900)
        self.spec['target']='probe'
        self.spec['cases']=[dict(stage='skeleton',args=[],code=0,stdin='',stdout='',stderr='')]
        self.assertTrue(self.job(edit))
        data=trial.server.read_json(self.folder/'progress.json')
        self.assertEqual(data['history'][0]['stop'],'timeout')
        with ZipFile(self.folder/'before-001-skeleton.zip') as archive:
            self.assertIn('TASK.md',archive.namelist())
            self.assertNotIn('probe.cpp',archive.namelist())

    def test_loop_must_pass_checks(self):
        self.args.steps=1
        with patch.object(trial,'check',side_effect=trial.Failure('not built')):
            self.assertFalse(self.job(lambda *a:['supervisor:read-loop']))
        self.assertEqual(trial.server.read_json(self.folder/'progress.json')['next'],0)

if __name__=='__main__':
    unittest.main()
