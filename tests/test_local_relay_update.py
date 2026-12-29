import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('relay_update',ROOT/'installer/Apply-LocalRelayUpdate.py')
update=importlib.util.module_from_spec(spec);spec.loader.exec_module(update)
from remmie.winprocess import process_identity


class RecoveryTests(unittest.TestCase):
    def test_preparation_refuses_stale_install_and_does_not_change_installed_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)/'root';stage=Path(directory)/'stage';backup=Path(directory)/'backup'
            installed=root/'remmie/direct.py';update.atomic(installed,b'old source')
            update.save(root/'bundle-manifest.json',{'files':[{'path':'remmie/direct.py','sha256':update.sha(installed)}]})
            source=stage/'files/remmie/direct.py';update.atomic(source,b'new source')
            update.save(stage/'update-manifest.json',{'files':[{'path':'remmie/direct.py','sha256':update.sha(source),
                'expectedInstalledSHA256':update.sha(installed)}]})
            update.prepare(stage,root,backup)
            self.assertEqual(installed.read_bytes(),b'old source')
            installed.write_bytes(b'later approved change')
            with self.assertRaises(ValueError):update.prepare(stage,root,backup)
            self.assertEqual(installed.read_bytes(),b'later approved change')

    def test_commit_requires_new_live_instance_fresh_decoded_video_and_local_relay(self):
        now=time.time();status=dict(phase='running',mode='live',ready=True,instance='new')
        view=dict(instance='new',updated=now,viewer=True,viewer_presented=True,local_relay_ready=True)
        self.assertTrue(update.verified_viewer(status,view,'old',now))
        for field,value in [('instance','old'),('viewer_presented',False),('local_relay_ready',False),('updated',now-8)]:
            self.assertFalse(update.verified_viewer(status,{**view,field:value},'old',now))
        self.assertFalse(update.verified_viewer({**status,'mode':'last-good'},view,'old',now))

    def test_independent_guardian_restores_after_updater_dies_or_hangs(self):
        for hung in (False,True):
            with self.subTest(hung=hung),tempfile.TemporaryDirectory() as directory:
                folder=Path(directory);root=folder/'root';data=folder/'data';backup=folder/'backup';stage=folder/'stage'
                (root/'remmie').mkdir(parents=True);(root/'remmie/__init__.py').write_text('')
                shutil.copy2(ROOT/'remmie/winprocess.py',root/'remmie/winprocess.py')
                original=root/'remmie/direct.py';original.write_bytes(b'known working source')
                caddy=root/'caddy.exe';caddy.write_bytes(b'original direct listener - never updated')
                update.save(root/'bundle-manifest.json',{'files':[{'path':'remmie/direct.py','sha256':update.sha(original)},
                    {'path':'caddy.exe','sha256':update.sha(caddy)}]})
                original_hash=update.sha(original);update.atomic(backup/'files/remmie/direct.py',original.read_bytes())
                update.atomic(backup/'bundle-manifest.json',(root/'bundle-manifest.json').read_bytes())
                original.write_bytes(b'partially applied candidate')
                update.save(data/'app.local/desired.local.json',{'sharing':True})
                updater=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)'],creationflags=subprocess.CREATE_NO_WINDOW)
                supervisor=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)'],creationflags=subprocess.CREATE_NO_WINDOW)
                try:
                    identity=process_identity(updater.pid)
                    update.save(backup/'journal.local.json',dict(root=str(root),data=str(data),stage=str(stage),
                        timeout=1 if hung else 10,updater=identity,supervisor=process_identity(supervisor.pid),instance='old',
                        address='127.0.0.1',files=[],originals=[dict(path='remmie/direct.py',existed=True,sha256=original_hash)]))
                    update.save(backup/'phase.local.json',{'phase':'applying'})
                    guard=subprocess.Popen([sys.executable,'-B',str(ROOT/'installer/Apply-LocalRelayUpdate.py'),'--guard',str(backup)],
                        stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW)
                    if not hung:updater.terminate();updater.wait(5)
                    out,err=guard.communicate(timeout=12)
                    self.assertEqual(guard.returncode,0,(out+err).decode())
                    self.assertEqual(update.read(backup/'guard.local.json')['phase'],'rolled-back-restart-requested')
                    self.assertEqual(original.read_bytes(),b'known working source')
                    self.assertEqual(caddy.read_bytes(),b'original direct listener - never updated')
                    self.assertTrue((data/'recovery.local/restart.request').exists())
                    self.assertIsNone(supervisor.poll(),'The guardian must not stop the watcher')
                    updater.wait(5)
                finally:
                    for process in (updater,supervisor):
                        if process.poll() is None:process.terminate();process.wait(5)


if __name__=='__main__':unittest.main()
