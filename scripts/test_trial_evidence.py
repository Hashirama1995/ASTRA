import tempfile
import unittest
from pathlib import Path
import trial_evidence as ev


class Evidence(unittest.TestCase):
    def test_hashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            snap = root/'snapshot'
            snap.mkdir()
            path = snap/'input'
            path.write_bytes(b'a\n')
            ev.write(root/'manifest.json',dict(sha256=ev.inventory(snap)))
            ev.verify(root)
            path.write_bytes(b'a\r\n')
            with self.assertRaises(ValueError):
                ev.verify(root)
            path.unlink()
            with self.assertRaises(ValueError):
                ev.verify(root)

    def test_infrastructure(self):
        rec = ev.classify(dict(result='failed'),'OpenCode failed (1)','compaction.failed')
        self.assertEqual((rec['outcome'],rec['ctest'],rec['cli_status']),('infra',None,'skipped'))

    def test_missing(self):
        rec = ev.classify(dict(result='failed'),'',None)
        self.assertEqual((rec['cli_status'],rec['ctest']),('unknown',None))

    def test_ctest(self):
        rec = ev.classify(dict(result='failed'),'10 tests failed out of 45',None)
        self.assertEqual((rec['ctest'],rec['cli_status']),([35,45],'skipped'))

    def test_cli_zero(self):
        rec = ev.classify(dict(result='failed'),'0 tests failed out of 45\nCLI acceptance=0/29',None)
        self.assertEqual((rec['outcome'],rec['cli']),('cli_failed',[0,29]))

    def test_energy_gap(self):
        rows = [dict(ts=t,**{'3090_W':'260','5060_W':'10'}) for t in (0,2,8)]
        r = ev.telemetry(rows,(0,8))
        self.assertEqual((r['covered_s'],r['gpu_wh']),(2,0.15))
        self.assertIsNone(ev.telemetry([], (0,8))['gpu_wh'])


if __name__=='__main__':
    unittest.main()
