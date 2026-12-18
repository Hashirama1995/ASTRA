import tempfile
import unittest
from pathlib import Path
from task_manager import BASE, plan

class ManagerTests(unittest.TestCase):
    def setUp(self):
        BASE.mkdir(exist_ok=True)
        tmp=tempfile.TemporaryDirectory(dir=BASE)
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        (self.root/'TASK.md').write_text('Python @example',encoding='utf-8')
    def test_select(self):
        skill=self.root/'.opencode/skills/example'
        skill.mkdir(parents=True)
        (skill/'SKILL.md').write_text('special rules')
        (self.root/'secret.json').write_text('hidden')
        (self.root/'source.cpp').write_text('data')
        role,skills,stages=plan(self.root,'auto',False,32768)
        self.assertEqual(role,'developer')
        self.assertEqual(skills,['example'])
        self.assertIn('special rules',stages[0]['instructions'])
        self.assertEqual(stages[0]['files'],['source.cpp'])
        self.assertEqual([s['thinking'] for s in stages],[True,True,True,False])
    def test_merge(self):
        (self.root/'data.txt').write_text('x'*40000)
        _,_,stages=plan(self.root,'writer',True,32768)
        self.assertTrue(any(s['id'].startswith('merge-') for s in stages))
        seen=set()
        for stage in stages:
            self.assertFalse(stage['thinking'])
            self.assertTrue(set(stage['needs'])<=seen)
            seen.add(stage['id'])
    def test_empty(self):
        (self.root/'TASK.md').write_text('')
        with self.assertRaises(ValueError):
            plan(self.root,'auto',True,32768)

if __name__=='__main__':
    unittest.main()
