import tempfile
import contextlib
import io
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
import cmake_trial as trial

class Trial(unittest.TestCase):
    def setUp(self):
        self.project=trial.server.ROOT/'projects/logbook-cpp'
        self.spec=trial.load(self.project)
        tmp=tempfile.TemporaryDirectory(dir=trial.server.ROOT/'04-autonomy')
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.work=self.folder/'smoke'
        self.work.mkdir()
    def test_build(self):
        (self.work/'CMakeLists.txt').write_text("""cmake_minimum_required(VERSION 3.20)
project(probe LANGUAGES CXX)
enable_testing()
add_executable(probe main.cpp)
add_test(NAME starts COMMAND probe)
""")
        (self.work/'main.cpp').write_text('#include <iostream>\nint main(){static_assert(__cplusplus>=202002L); std::cout << "probe" << std::endl;}')
        spec=dict(target='probe',stages=[dict(id='probe',files=['main.cpp'],tests=1)],
                  cases=[dict(stage='probe',args=[],code=0,stdin='',stdout='probe\n',stderr='')])
        self.assertEqual(trial.check(self.work,self.folder/'build',spec,0,time.monotonic()+120,[]),1)
        spec['cases'][0]['stdout']='wrong'
        with self.assertRaisesRegex(trial.Failure,'Case 1'):
            trial.check(self.work,self.folder/'build',spec,0,time.monotonic()+120,[])
        with (self.work/'CMakeLists.txt').open('a') as f:
            f.write('set_tests_properties(starts PROPERTIES FAIL_REGULAR_EXPRESSION "probe")\n')
        self.assertIn('both failed',trial.diagnose(self.work,self.folder,spec,0,time.monotonic()+60))
        spec['cases'][0]['stdout']='probe\n'
        self.assertIn('all 1 independent',trial.diagnose(self.work,self.folder,spec,0,time.monotonic()+60))
        with self.assertRaises(trial.Failure):
            trial.check(self.work,self.folder/'build',spec,0,time.monotonic()+60,[])

    def test_local_compiler_context(self):
        (self.work/'x.cpp').write_text('first\nmissing();\nlast')
        (self.folder/'outside.cpp').write_text('OUTSIDE')
        excerpt=trial.feedback.repair_context(self.work,'x.cpp:2: error\n../outside.cpp:1: error')
        self.assertIn('2 missing();',excerpt)
        self.assertNotIn('OUTSIDE',excerpt)

    def test_strategy_after_resume(self):
        history=[]
        for i in ('001','002'):
            history.append(dict(id=i,stage='cli',result='failed'))
            (self.folder/f'check-{i}.log').write_text('1/4 Test #1: help ....***Failed Error regular expression found')
        strategy,probe=trial.feedback.strategy(self.folder,dict(history=history),'cli')
        self.assertTrue(probe)
        self.assertIn('Repeated CTest regex failure in help',strategy)
        self.assertEqual(trial.feedback.strategy(self.folder,dict(history=history),'other'),('',False))
    def test_resume(self):
        args=SimpleNamespace(context=32768,steps=1)
        def edit(work,*params):
            (work/'ARCHITECTURE.md').write_text('sample')
            return ['write']
        with contextlib.redirect_stdout(io.StringIO()),patch.object(trial.server,'supervise_process_tree'),patch.object(trial.build_loop,'edit',edit):
            for expected in [1,1]:
                self.assertFalse(trial.run(self.folder,self.project,self.spec,args,time.monotonic()+30))
                data=trial.server.read_json(self.folder/'progress.json')
                self.assertEqual(data['next'],expected)
            self.assertIn('CMakeLists.txt',data['error'])
            args.steps=10
            with patch.object(trial,'check',return_value=1):
                self.assertTrue(trial.run(self.folder,self.project,self.spec,args,time.monotonic()+30))
            self.assertEqual(trial.server.read_json(self.folder/'progress.json')['next'],11)

    def test_first_ctest_failure(self):
        (self.folder/'check-one.log').write_text('Supervisor: CTest failed')
        data=dict(history=[dict(id='one',stage='cli',result='failed')])
        self.assertTrue(trial.feedback.strategy(self.folder,data,'cli')[1])

    def test_compaction_recovery(self):
        args=SimpleNamespace(context=32768,steps=6)
        prompts=[]
        def edit(work,folder,tag,*params):
            prompts.append(params[-2])
            (folder/f'agent-{tag}.jsonl').write_text('{"type":"error","error":{"type":"compaction.failed"}}')
            raise RuntimeError('OpenCode failed (1)')
        with contextlib.redirect_stdout(io.StringIO()),patch.object(trial.server,'supervise_process_tree'),patch.object(trial.build_loop,'edit',edit):
            self.assertFalse(trial.run(self.folder,self.project,self.spec,args,time.monotonic()+30))
        data=trial.server.read_json(self.folder/'progress.json')
        self.assertEqual((data['status'],data['next']),('paused',0))
        self.assertEqual([r['result'] for r in data['history']],['infra','infra'])
        self.assertIn('Fresh session',prompts[1])

    def test_limit(self):
        args=SimpleNamespace(context=32768,steps=10)
        with contextlib.redirect_stdout(io.StringIO()),patch.object(trial.server,'supervise_process_tree'),patch.object(trial.build_loop,'edit',return_value=[]):
            with self.assertRaisesRegex(RuntimeError,'repeated failures'):
                trial.run(self.folder,self.project,self.spec,args,time.monotonic()+30)
            data=trial.server.read_json(self.folder/'progress.json')
            self.assertEqual((data['status'],len(data['history'])),('blocked',3))
            self.assertFalse(trial.run(self.folder,self.project,self.spec,args,time.monotonic()-1))

if __name__=='__main__':
    unittest.main()
