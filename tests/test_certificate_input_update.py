import importlib.util,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import test_network_update as legacy

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('certificate_input_update_tests',ROOT/'installer/Apply-CertificateInputUpdate.py')
update=importlib.util.module_from_spec(spec);spec.loader.exec_module(update)

class GuardTests(unittest.TestCase):
    def fixture(self,folder,fail=False):
        with patch.object(legacy.update,'FILES',update.FILES):f=legacy.Fixture(folder,private=True,withhold=fail)
        (f.root/'viewer').mkdir(exist_ok=True)
        for name in ('app.js','index.html','style.css'):
            if not (f.root/'viewer'/name).exists():(f.root/'viewer'/name).write_text('existing viewer')
        f.migration=update.Migration(f.stage,f.root,f.data,node=SimpleNamespace(hostname='node.example.ts.net',address='100.90.80.70'),
            alive=lambda owner:owner==f.owner,broker=lambda:{'host_alive':True},preflight=lambda:None,
            probe=lambda node,instance:None,capture=lambda:None,local_checks=True,clock=f.clock,pause=lambda _:None,timeout=60)
        f.migration.restart=f.restart
        update.runtime.save(f.migration.network,{'format':1,'values':{'mode':'both','tailscale_hostname':'node.example.ts.net'}})
        return f
    def test_activation_uses_no_firewall_or_trust_change_and_preserves_watcher(self):
        with tempfile.TemporaryDirectory() as folder:
            f=self.fixture(folder);f.run();r=f.result()
            self.assertEqual(r['phase'],'activated');self.assertTrue(r['watcher_unchanged']);self.assertFalse(r['firewall_modified'])
            self.assertFalse(r['certificate_trust_modified']);self.assertFalse(r['settings_written'])
            self.assertFalse(r['decoded_viewer_required']);self.assertEqual(f.events,[('restart',1)])
    def test_incomplete_stage_never_restarts_or_modifies_files(self):
        with tempfile.TemporaryDirectory() as folder:
            f=self.fixture(folder);p=f.stage/'update-manifest.json';v=update.runtime.read(p);v['files'].pop();update.runtime.save(p,v)
            # Construct a new transaction so it rereads the modified manifest.
            f.migration.transaction=update.runtime.Transaction(f.stage,f.root,allow=lambda p:p in update.FILES)
            with self.assertRaises(ValueError):f.run()
            self.assertEqual(f.events,[])
    def test_bad_live_policy_restores_previous_source_and_recovers(self):
        with tempfile.TemporaryDirectory() as folder:
            f=self.fixture(folder)
            def reject(*args):raise RuntimeError('Live input policy mismatch')
            f.migration.probe=reject
            with patch.object(update.alias.network,'private_health',return_value=None):
                with self.assertRaises(TimeoutError):f.run()
            self.assertEqual(f.result()['phase'],'rolled-back-recovered')
            self.assertTrue(all((f.root/name).read_bytes()==b'original '+name.encode() for name in update.FILES))
    def test_native_controller_and_network_helpers_are_outside_the_update(self):
        self.assertEqual(len(update.FILES),11)
        for name in ('remmie/supervisor.py','RemmieServices.exe','installer/TailscaleIp-Firewall.ps1','service.json'):
            self.assertNotIn(name,update.FILES)

if __name__=='__main__':unittest.main()
