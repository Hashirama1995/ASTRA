import contextlib
import io
import tempfile
import unittest
from autonomy import *

class ResumeTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=ROOT/'04-autonomy')
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.stages=[dict(id='first',files=['source.txt'],task='extract'),
                     dict(id='second',needs=['first'],task='review')]
        save(self.folder/'source.txt','one')
        self.calls=[]

    def generate(self,prompt,*args):
        self.calls.append(prompt)
        return 'one two three four five '+digest(prompt),dict(finish='stop')

    def job(self,count=10):
        return execute(self.stages,self.folder,self.folder,32768,time.monotonic()+10,count,self.generate,len)

    def test_resume(self):
        self.assertFalse(self.job(1))
        self.assertTrue(self.job())
        self.assertEqual(len(self.calls),2)
        self.assertTrue(self.job())
        self.assertEqual(len(self.calls),2)
        save(self.folder/'source.txt','two')
        self.assertTrue(self.job())
        self.assertEqual(len(self.calls),4)
        save(self.folder/'second.md','changed')
        self.job()
        self.assertEqual(len(self.calls),5)
        with contextlib.redirect_stdout(io.StringIO()) as capture:
            search(self.folder,'three')
        self.assertIn('second.md',capture.getvalue())

    def test_failure(self):
        self.stages[1]['contains']=['impossible']
        with self.assertRaises(RuntimeError):
            self.job()
        self.assertEqual(len(self.calls),3)
        self.assertFalse((self.folder/'second.md').exists())
        self.assertEqual(len(list(self.folder.glob('*.partial.txt'))),2)
        self.stages[1].pop('contains')
        self.job()
        self.assertEqual(len(self.calls),4)

    def test_limits(self):
        self.stages[0]['cap']=9000
        with self.assertRaises(ValueError):
            self.job()
        self.assertFalse(self.calls)
        with self.assertRaises(ValueError):
            read_file(self.folder,'../other.md')

    def test_sources(self):
        for item in cards(BOOK):
            self.assertTrue(read_file(BOOK,item['files'][0]))
        self.assertEqual(len(writer(self.folder)),9)

if __name__=='__main__':
    unittest.main()
