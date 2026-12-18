import tempfile
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from pathlib import Path
import build_loop as loop

class BuildTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=loop.server.ROOT/'04-autonomy')
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.project=loop.server.ROOT/'projects/build-python'
        self.files=['TASK.md','shipping.py','test_shipping.py']
        self.args=SimpleNamespace(context=32768,build='python',steps=1)
    def job(self,edit):
        with patch.object(loop.server,'supervise_process_tree'),patch.object(loop,'edit',edit):
            return loop.run(self.folder,self.project,self.files,self.args,time.monotonic()+30)
    def test_retry(self):
        def edit(work,folder,n,kind,context,errors,deadline):
            self.assertIn('FAIL',errors)
            code='return count' if n==1 else 'return 7*count+3 if count else 0'
            (work/'shipping.py').write_text('def fee(count): '+code+'\n')
            (folder/f'summary-{n}.md').write_text('done')
            return ['edit']
        self.assertFalse(self.job(edit))
        self.assertTrue(self.job(edit))
        self.assertTrue(self.job(None))
        self.assertEqual(len(loop.server.read_json(self.folder/'progress.json')['attempts']),2)
    def test_tampering(self):
        def edit(work,*args):
            (work/'test_shipping.py').write_text('pass')
            return ['edit']
        with self.assertRaisesRegex(RuntimeError,'Protected'):
            self.job(edit)
    def test_limit(self):
        self.args.steps=9
        with self.assertRaisesRegex(RuntimeError,'Three attempts'):
            self.job(lambda *args: [])
        self.assertEqual(len(loop.server.read_json(self.folder/'progress.json')['attempts']),3)

if __name__=='__main__':
    unittest.main()
