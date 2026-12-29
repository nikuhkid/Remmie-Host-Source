import importlib.util,io,tempfile,unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import test_network_update as legacy

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('tailnet_ip_update_tests',ROOT/'installer/Apply-TailscaleIpUpdate.py')
update=importlib.util.module_from_spec(spec);spec.loader.exec_module(update)

class Fixture(legacy.Fixture):
    def __init__(self,folder,withhold=False):
        with patch.object(legacy.update,'FILES',update.FILES):super().__init__(folder,private=True,withhold=withhold)
        (self.root/'viewer').mkdir(exist_ok=True)
        for name in ('app.js','index.html','style.css'):(self.root/'viewer'/name).write_text('unchanged viewer fixture')
        self.migration=update.Migration(self.stage,self.root,self.data,node=SimpleNamespace(hostname='node.example.ts.net',address='100.90.80.70'),
            alive=lambda owner:owner==self.owner,broker=lambda:{'host_alive':True},preflight=lambda:None,firewall=self.firewall,
            probe=lambda node,instance:self.events.append(('both-aliases',instance)),clock=self.clock,pause=lambda _:None,timeout=60)
        self.migration.restart=self.restart
        update.runtime.save(self.migration.network,{'format':1,'values':{'mode':'both','tailscale_hostname':'node.example.ts.net'}})
        self.original_network=self.migration.network.read_bytes()
    def restored(self):return all((self.root/name).read_bytes()==b'original '+name.encode() for name in update.FILES)

class GuardTests(unittest.TestCase):
    def test_success_preserves_network_and_watcher_and_refreshes_last_good(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Fixture(folder);f.run();r=f.result()
            self.assertEqual(r['phase'],'activated');self.assertTrue(r['watcher_unchanged']);self.assertTrue(r['dns_and_ip_https_verified'])
            self.assertEqual(f.migration.network.read_bytes(),f.original_network)
            self.assertEqual(f.events,[('firewall-add','100.90.80.70'),('restart',1),('both-aliases','new-1')])
            self.assertEqual((f.data/'recovery.local/last-good/remmie/local_network.py').read_bytes(),b'candidate remmie/local_network.py')
    def test_picture_timeout_rolls_back_source_and_own_rule_then_recovers(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Fixture(folder,withhold=True)
            with self.assertRaises(TimeoutError):f.run()
            self.assertTrue(f.restored());self.assertEqual(f.result()['phase'],'rolled-back-recovered')
            self.assertEqual(f.migration.network.read_bytes(),f.original_network)
            self.assertIn(('firewall-restore','100.90.80.70'),f.events)
    def test_bad_ip_tls_rolls_back_and_never_promotes_recovery(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Fixture(folder)
            def reject(*args):raise OSError('IP certificate mismatch')
            f.migration.probe=reject
            with self.assertRaises(OSError):f.run()
            self.assertTrue(f.restored());self.assertEqual(f.result()['phase'],'rolled-back-recovered')
            self.assertTrue((f.data/'recovery.local/last-good/remmie/original.py').exists())
    def test_tampering_is_rejected_before_firewall_or_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Fixture(folder);(f.stage/'files/remmie/local_network.py').write_bytes(b'tampered')
            with self.assertRaises(ValueError):f.run()
            self.assertEqual(f.events,[])
    def test_deliberate_stop_never_restarts(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Fixture(folder)
            f.migration.preflight=lambda:update.runtime.save(f.data/'app.local/desired.local.json',{'sharing':False})
            f.run();self.assertEqual(f.restarts,0);self.assertEqual(f.result()['phase'],'applied-sharing-deliberately-stopped')
    def test_controller_copy_services_and_other_firewall_scripts_are_not_update_targets(self):
        self.assertNotIn('remmie/service_entry.py',update.FILES)
        self.assertNotIn('installer/Network-Firewall.ps1',update.FILES)
        self.assertFalse(any('controller/' in p or p.endswith('.exe') for p in update.FILES))

    def test_explicit_local_mode_verifies_tls_and_capture_without_a_remote_viewer(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Fixture(folder,withhold=True);f.migration.local_checks=True
            f.migration.capture=lambda:f.events.append(('capture-verified',True))
            f.run();r=f.result()
            self.assertEqual(r['phase'],'activated');self.assertEqual(r['verification'],'local-https-and-native-capture')
            self.assertFalse(r['decoded_viewer_required']);self.assertFalse(r['separate_tailnet_device_tested'])
            self.assertIn(('capture-verified',True),f.events)

    def test_local_capture_failure_restores_the_baseline_and_verifies_recovery(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Fixture(folder,withhold=True);f.migration.local_checks=True
            def capture():
                if f.restarts==1:raise OSError('Synthetic missing display')
            f.migration.capture=capture
            with patch.object(update.network,'private_health',return_value=None):
                with self.assertRaises(TimeoutError):f.run()
            self.assertTrue(f.restored());self.assertEqual(f.result()['phase'],'rolled-back-recovered')

if __name__=='__main__':unittest.main()
