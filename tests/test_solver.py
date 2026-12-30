"""Only generated projects and temporary files. No serial or camera requests."""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'Engine'))
import desktop_api
import core

spec = importlib.util.spec_from_file_location('sample_solver', ROOT / 'examples' / 'solver.py')
example = importlib.util.module_from_spec(spec)
spec.loader.exec_module(example)


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.client = desktop_api.Desktop(self.folder / 'history', self.folder / 'results')
        self.addCleanup(self.client.close)
        sample = json.loads((ROOT / 'examples/merge-hold.json').read_text(encoding='utf-8'))
        self.client.call('save', dict(rev=0, key='project', value=sample))
        self.req = self.rpc('solver_request', rev=1)
        self.reply = example.solve(self.req)

    def rpc(self, op, **kwargs):
        return self.client.call('mcp_call', dict(name='epd_' + op, arguments=kwargs))

    def test_minimal_request(self):
        self.assertEqual(set(self.req), {'schema','rev','requestId','project','capabilities'})
        self.assertEqual(64, len(self.req['requestId']))
        self.assertEqual(self.client.call('solver_request', {'rev':1}), self.req)
        self.assertEqual(self.req['capabilities']['hold'], '0')

    def test_cli_and_fingerprint(self):
        src = self.folder / 'request.json'
        dst = self.folder / 'candidate.json'
        src.write_text(json.dumps(self.req), encoding='utf-8')
        subprocess.run([sys.executable, '-I', '-B', ROOT / 'examples/solver.py', src, dst], check=True)
        c = json.loads(dst.read_bytes())
        self.assertEqual(c, self.reply)
        plan = self.rpc('solver_check', rev=1, candidate=c)
        self.assertEqual(plan['scans'], 8)
        self.assertEqual(plan['groups'], 2)
        self.assertFalse(plan['hardware'])
        self.assertEqual(self.rpc('document')['rev'], 1)
        self.assertEqual(core.plan(self.req['project'])[0][0],core.plan(c['project'])[0][0])
        self.assertEqual(self.rpc('solver_apply', rev=1, candidate=c,
                                 candidateSha256=plan['candidateSha256'], confirm=True)['rev'], 2)
        self.assertEqual(self.rpc('document')['project'], c['project'])
        self.assertEqual(self.rpc('history'), [])
        self.assertIsNone(self.rpc('status')['device'])

    def test_reject_modified_candidate(self):
        token = self.rpc('solver_check', rev=1, candidate=self.reply)['candidateSha256']
        self.reply['project']['name'] = 'changed'
        with self.assertRaises(ValueError):
            self.rpc('solver_apply', rev=1, candidate=self.reply, confirm=True, candidateSha256=token)
        self.assertEqual(self.rpc('document')['rev'],1)

    def test_reject_unknown_fields(self):
        for key in ('script','port','mode','target','path','run'):
            with self.subTest(key=key),self.assertRaises(ValueError):
                self.rpc('solver_check', rev=1, candidate={**self.reply,key:'ignored'})
        self.reply['project']['extra']=1
        with self.assertRaises(ValueError):
            self.rpc('solver_check', rev=1, candidate=self.reply)

    def test_reject_old_revision(self):
        self.client.call('patch', {'rev':1, 'name':'new project'})
        for rev in (1,2):
            with self.assertRaises(ValueError):
                self.rpc('solver_check', rev=rev, candidate=self.reply)

    def test_reject_bad_limits(self):
        for key, value in [('cycles',211),('pll',8),('ticks',0),('cycles',210)]:
            with self.subTest(key=key,value=value),self.assertRaises(ValueError):
                c=copy.deepcopy(self.reply)
                c['project'][key]=value
                self.rpc('solver_check', rev=1, candidate=c)
        self.reply['project']['groups'][0]['wave'][0][1]=84
        with self.assertRaises(ValueError):
            self.rpc('solver_check', rev=1, candidate=self.reply)

    def test_explicit_confirmation(self):
        plan = self.rpc('solver_check', rev=1, candidate=self.reply)
        for confirm in (False,None,1,'yes'):
            with self.subTest(confirm=confirm),self.assertRaises(ValueError):
                self.rpc('solver_apply', rev=1, candidate=self.reply, confirm=confirm,
                         candidateSha256=plan['candidateSha256'])

    def test_neutral_solver_boundaries(self):
        for w in ([['K',83],['K',1]], [['0',80],['0',83],['0',7]], [['S',3],['W',1],['W',12]]):
            merged=example.coalesce(w,83)
            self.assertEqual(''.join(v*n for v,n in w),''.join(v*n for v,n in merged))
            self.assertTrue(all(1<=n<=83 for _,n in merged))


if __name__=='__main__':
    unittest.main()
