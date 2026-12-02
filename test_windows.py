"""Run with Linux Python and Windows Python under the dedicated Wine prefix."""
import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import codex_accounts as ca
import usage_data as data


def auth(email, account):
    claims={'email':email, 'https://api.openai.com/auth':{'chatgpt_plan_type':'plus'}}
    token=base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip('=')
    return {'tokens':{'account_id':account,'id_token':'x.'+token+'.x'}}


class WindowsCompatibility(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.home=Path(self.tmp.name)
        self.patches=[patch.object(ca,'CODEX_HOME',str(self.home)),
                      patch.object(ca,'AUTH_PATH',str(self.home/'auth.json')),
                      patch.object(ca,'ACCOUNTS_DIR',str(self.home/'accounts'))]
        for p in self.patches: p.start()

    def tearDown(self):
        for p in reversed(self.patches): p.stop()
        self.tmp.cleanup()

    def test_atomic_write_and_account_switch(self):
        ca._atomic_write(ca.AUTH_PATH,auth('one@example.test','one'))
        first=ca.sync_current()
        ca._atomic_write(ca.AUTH_PATH,auth('two@example.test','two'))
        second=ca.sync_current()
        self.assertEqual(len(ca.list_accounts()),2)
        ca.switch(first['key'])
        self.assertEqual(ca.current()[1]['email'],'one@example.test')
        ca.switch(second['key'])
        self.assertEqual(ca.current()[1]['email'],'two@example.test')
        ca.remove_account(first['key'])
        self.assertEqual(len(ca.list_accounts()),1)

    def test_windows_write_does_not_use_fchmod(self):
        with patch.object(ca,'IS_WINDOWS',True), patch.object(ca.os,'fchmod',create=True,side_effect=AssertionError):
            ca._atomic_write(str(self.home/'config.json'),{'keep_above':True})
        self.assertTrue(json.loads((self.home/'config.json').read_text())['keep_above'])

    def test_windows_cli_discovery(self):
        with patch.object(ca,'IS_WINDOWS',True), patch.object(ca.shutil,'which',side_effect=lambda n: 'C:/codex.exe' if n=='codex.exe' else None):
            self.assertEqual(ca.codex_bin(),'C:/codex.exe')

    def test_windows_no_linux_process_management(self):
        with patch.object(ca,'IS_WINDOWS',True), patch.object(ca.subprocess,'run',side_effect=AssertionError):
            self.assertEqual(ca.app_main_pids(),[])
            self.assertTrue(ca.stop_app(timeout=0))
            self.assertIsNone(ca.start_app())

    def test_missing_cli_is_graceful(self):
        with patch.object(ca,'codex_bin',return_value=None):
            self.assertIsNone(ca.live_status())
            with self.assertRaisesRegex(RuntimeError,'CLI'): ca.Login()
        with patch.object(data.shutil,'which',return_value=None), patch.object(data.os.path,'isfile',return_value=False):
            result=data.antigravity_data(None)
            self.assertIn('agy CLI',result['error'])
            self.assertEqual(result['groups'],[])

    def test_session_fallback_and_empty_home(self):
        with patch.object(ca,'live_status',return_value=None):
            self.assertIn('未获取额度',data.codex_data(None)['error'])
            sessions=self.home/'sessions'/'2026'; sessions.mkdir(parents=True)
            event={'timestamp':'2026-12-02T10:00:00Z','payload':{'rate_limits':{
                'primary':{'used_percent':6,'resets_at':4102444800},
                'secondary':{'used_percent':92,'resets_at':4102444800}}}}
            (sessions/'test.jsonl').write_text(json.dumps(event)+'\n')
            result=data.codex_data(None)
            self.assertEqual(result['source'],'session')
            self.assertAlmostEqual(result['buckets'][0]['remaining'],.94)
            self.assertAlmostEqual(result['buckets'][1]['remaining'],.08)

    def test_live_data_normalization(self):
        live={'email':'example@example.test','plan':'plus','rate_limits':{
            'primary':{'usedPercent':15,'resetsAt':4102444800},
            'secondary':{'usedPercent':11,'resetsAt':4102444800}}}
        with patch.object(ca,'live_status',return_value=live):
            result=data.codex_data(None)
            self.assertEqual(result['source'],'live')
            self.assertAlmostEqual(result['buckets'][0]['remaining'],.85)


if __name__=='__main__': unittest.main(verbosity=2)
