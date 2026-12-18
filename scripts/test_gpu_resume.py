import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import task_manager as m
import cmake_trial as c
import trial_guard


class ProfileResume(unittest.TestCase):
    def test_change_only_context(self):
        old=dict(context=32768,build='cmake',snapshot={'task':'a'},kv8=False,direct=False)
        args=SimpleNamespace(context=32768,build='cmake',gpu_profile='DualGPU-Quality',direct=False,kv8=False)
        for key,value in [('snapshot',{}),('direct',True),('kv8',True),('build','cpp')]:
            with self.assertRaises(ValueError):
                m.select_runtime(args,dict(old),dict(old,**{key:value}))
        new=old.copy()
        m.select_runtime(args,new,old)
        self.assertEqual((args.context,args.budget),(65536,2048))
        args.gpu_profile=None
        again=old.copy()
        m.select_runtime(args,again,new)
        self.assertEqual(again,new)
        args.gpu_profile='Original'
        m.select_runtime(args,old.copy(),new)
        self.assertEqual((args.context,args.budget,args.dual),(32768,512,None))

    def test_guard_error(self):
        with patch.object(m.server,'read_json',return_value=dict(ticket='test',phase='failed',error='hot')):
            with self.assertRaisesRegex(RuntimeError,'hot'):
                trial_guard.ensure_server('test')

    def test_copy_resume(self):
        # Exercise the actual manager, report and checkpoint logic without claiming the GPU.
        src=m.ROOT/'projects/logbook-cpp'
        with tempfile.TemporaryDirectory(dir=m.BASE) as tmp,contextlib.ExitStack() as stack:
            root=Path(tmp)
            stack.enter_context(patch.object(m,'BASE',root))
            state=dict(ticket='test',log='probe.log')
            (root/'request.json').write_text(json.dumps(state))
            stack.enter_context(patch.multiple(m.server,STATE=root,CLIENT_LOCK=root/'client.lock',
                REQUEST=root/'request.json',supervise_process_tree=lambda:None,running=lambda:False,stop=lambda:None))
            start=stack.enter_context(patch.object(m.server,'start',return_value=state))
            edit=stack.enter_context(patch.object(c.build_loop,'edit',return_value=['write']))
            stack.enter_context(patch.object(c,'check',return_value=1))
            stack.enter_context(patch.object(c,'monitor',lambda done,samples:None))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            argv=['task_manager','--project',str(src),'--build','cmake','--steps','1']
            with patch.object(sys,'argv',argv):
                m.main()
            folder=next(root.glob('task-*'))
            progress=folder/'progress.json'
            prior=m.server.read_json(progress)
            prior['history'][0].pop('gpu_profile')
            progress.write_text(json.dumps(prior))
            (folder/'work'/'sentinel').write_text('kept')
            (folder/'before-002-skeleton.zip').write_bytes(b'old')
            with patch.object(sys,'argv',argv+['--resume','--gpu-profile','DualGPU-Quality']):
                m.main()
            self.assertEqual(start.call_args.args[1],65536)
            self.assertEqual(start.call_args.args[-1],2048)
            self.assertEqual(start.call_args.kwargs['dual'],'DualGPU-Quality')
            self.assertEqual(edit.call_args.args[4],65536)
            self.assertEqual((folder/'work'/'sentinel').read_text(),'kept')
            after=m.server.read_json(progress)
            self.assertEqual(after['next'],2)
            self.assertEqual(after['history'][0],prior['history'][0])
            self.assertEqual(after['history'][1]['id'],'003-skeleton')
            self.assertIn('DualGPU-Quality',(folder/'report.md').read_text(encoding='utf8'))
            self.assertEqual((folder/'before-002-skeleton.zip').read_bytes(),b'old')
