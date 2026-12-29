import importlib.util
import io
import json
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

SCRIPT=Path(__file__).resolve().parents[1]/'installer/Apply-NetworkUpdate.py'
spec=importlib.util.spec_from_file_location('network_update_tests',SCRIPT)
update=importlib.util.module_from_spec(spec);spec.loader.exec_module(update)
WORK=Path(__file__).resolve().parents[1]/'network-update-fixtures.local';WORK.mkdir(exist_ok=True)


class Fixture:
    def __init__(self,folder,private=False,withhold=False):
        self.root=Path(folder)/'installed';self.stage=Path(folder)/'stage';self.data=Path(folder)/'data'
        entries=[];original=[]
        for name in update.FILES:
            old=self.root/name;new=self.stage/'files'/name
            old.parent.mkdir(parents=True,exist_ok=True);new.parent.mkdir(parents=True,exist_ok=True)
            old.write_bytes(b'original '+name.encode());new.write_bytes(b'candidate '+name.encode())
            original.append({'path':name,'sha256':update.runtime.sha(old)})
            entries.append({'path':name,'sha256':update.runtime.sha(new)})
        update.runtime.save(self.root/'bundle-manifest.json',{'files':original})
        update.runtime.save(self.stage/'update-manifest.json',{'files':entries})
        update.runtime.save(self.data/'app.local/desired.local.json',{'sharing':True})
        self.owner={'pid':123,'created':456};self.restarts=0;self.now=0;self.events=[];self.withhold=withhold
        self.state('old',True)
        previous=self.data/'recovery.local/last-good/remmie/original.py';previous.parent.mkdir(parents=True);previous.write_bytes(b'previous recovery code')
        self.firewall=SimpleNamespace(apply=lambda ip:self.events.append(('firewall-add',ip)),restore=lambda ip:self.events.append(('firewall-restore',ip)))
        node=SimpleNamespace(hostname='node.example.ts.net',address='100.90.80.70') if private else None
        self.migration=update.Migration(self.stage,self.root,self.data,alive=lambda owner:owner==self.owner,
            broker=lambda:{'host_alive':True},preflight=lambda:None,node=node,firewall=self.firewall,
            probe=lambda node,instance:self.events.append(('trusted-https',instance)),clock=self.clock,pause=lambda _:None,timeout=60)
        self.migration.restart=self.restart

    def clock(self):self.now+=20;return self.now
    def state(self,instance,picture):
        update.runtime.save(self.data/'recovery.local/status.local.json',{'supervisor':self.owner,'instance':instance,'phase':'running','mode':'live','ready':True})
        update.runtime.save(self.data/'direct.local/session.local.json',{'instance':instance,'updated':time.time(),'viewer_presented':picture})
    def restart(self):
        if not self.migration.desired():return False
        self.restarts+=1;self.events.append(('restart',self.restarts))
        self.state('new-'+str(self.restarts),not self.withhold or self.restarts>1);return True
    def run(self):
        with redirect_stdout(io.StringIO()):self.migration.run()
    def result(self):return update.runtime.read(self.stage/'result.local.json')
    def restored(self):return all((self.root/name).read_bytes()==b'original '+name.encode() for name in update.FILES)


class NetworkUpdateTests(unittest.TestCase):
    def test_dormant_install_preserves_watcher_and_refreshes_network_aware_recovery_without_network_changes(self):
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            f=Fixture(folder);f.run()
            self.assertEqual(f.result()['phase'],'activated');self.assertTrue(f.result()['watcher_unchanged'])
            self.assertFalse(f.result()['tailnet_enabled']);self.assertEqual(f.events,[('restart',1)])
            self.assertEqual((f.data/'recovery.local/last-good/remmie/tailnet.py').read_bytes(),b'candidate remmie/tailnet.py')

    def test_optional_private_enable_keeps_public_mode_and_verifies_https_before_snapshot_promotion(self):
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            f=Fixture(folder,private=True);f.run()
            config=update.runtime.read(f.data/'app.local/network-settings.local.json')
            self.assertEqual(config['values']['mode'],'both');self.assertTrue(f.result()['private_https_verified'])
            self.assertFalse(f.result()['private_webrtc_pc_acceptance'])
            self.assertEqual(f.events,[('firewall-add','100.90.80.70'),('restart',1),('trusted-https','new-1')])

    def test_tampered_stage_is_rejected_before_network_or_lifecycle_changes(self):
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            f=Fixture(folder,private=True);(f.stage/'files/remmie/tailnet.py').write_bytes(b'tampered')
            with self.assertRaises(ValueError):f.run()
            self.assertEqual(f.events,[]);self.assertTrue(f.restored())

    def test_decoded_timeout_rolls_back_files_sidecar_and_firewall_and_recovers(self):
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            f=Fixture(folder,private=True,withhold=True)
            with self.assertRaises(TimeoutError):f.run()
            self.assertTrue(f.restored());self.assertFalse(f.migration.network.exists())
            self.assertEqual(f.result()['phase'],'rolled-back-recovered');self.assertEqual(f.restarts,2)
            self.assertIn(('firewall-restore','100.90.80.70'),f.events)
            self.assertTrue((f.data/'recovery.local/last-good/remmie/original.py').exists())

    def test_bad_private_tls_never_promotes_snapshot_and_restores_the_public_connection(self):
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            f=Fixture(folder,private=True)
            def reject(*args):raise OSError('certificate or route mismatch')
            f.migration.probe=reject
            with self.assertRaises(OSError):f.run()
            self.assertTrue(f.restored());self.assertFalse(f.migration.network.exists())
            self.assertEqual(f.result()['phase'],'rolled-back-recovered')
            self.assertTrue((f.data/'recovery.local/last-good/remmie/original.py').exists())

    def test_deliberate_stop_is_respected_without_restarting(self):
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            f=Fixture(folder)
            f.migration.preflight=lambda:update.runtime.save(f.data/'app.local/desired.local.json',{'sharing':False})
            f.run();self.assertEqual(f.restarts,0);self.assertEqual(f.result()['phase'],'applied-sharing-deliberately-stopped')

    def test_failed_firewall_rollback_still_requests_host_recovery_and_reports_attention(self):
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            f=Fixture(folder,private=True)
            def fail(*args):raise OSError('synthetic policy failure')
            f.migration.preflight=fail;f.firewall.restore=fail
            with self.assertRaises(OSError):f.run()
            self.assertTrue(f.restored());self.assertEqual(f.restarts,1)
            self.assertEqual(f.result()['phase'],'rollback-needs-local-attention')

    def test_existing_private_only_mode_and_escaped_snapshot_targets_are_refused(self):
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            f=Fixture(folder);update.runtime.save(f.migration.network,{'format':1,'values':{'mode':'tailscale'}})
            with self.assertRaises(ValueError):f.run()
            self.assertEqual(f.events,[])
            f.migration.snapshot.target=Path(folder)/'outside-recovery'
            with self.assertRaises(ValueError):f.migration.snapshot.promote()


if __name__=='__main__':unittest.main()
