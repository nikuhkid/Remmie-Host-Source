import hashlib,importlib.util,json,tempfile,unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('host_ux_update',ROOT/'installer/Apply-HostUxUpdate.py')
update=importlib.util.module_from_spec(spec);spec.loader.exec_module(update)

class HostUxUpdateTests(unittest.TestCase):
    def fixture(self,folder):
        root=Path(folder);stage=root/'stage';install=root/'install';data=root/'data'
        (install/'remmie').mkdir(parents=True);(stage/'files/remmie').mkdir(parents=True)
        (install/'remmie/host_app.py').write_text('original GUI')
        old=install/'bundle-manifest.json'
        old.write_text(json.dumps({'files':[{'path':'remmie/host_app.py','sha256':hashlib.sha256((install/'remmie/host_app.py').read_bytes()).hexdigest()}]}))
        entries=[]
        for name in sorted(update.FILES):
            path=stage/'files'/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('candidate')
            entries.append({'path':name,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
        (stage/'update-manifest.json').write_text(json.dumps({'files':entries}))
        (stage/'Apply-RuntimeUpdate.py').write_bytes((ROOT/'installer/Apply-RuntimeUpdate.py').read_bytes())
        for name in ('app.local','recovery.local/last-good/remmie'):(data/name).mkdir(parents=True)
        (data/'app.local/desired.local.json').write_text('{"sharing":true}')
        (data/'app.local/settings.local.json').write_text('existing settings/verifier')
        (data/'recovery.local/last-good/remmie/host_app.py').write_text('recovery GUI')
        status={'supervisor':{'pid':1},'host':{'pid':2},'instance':'same','ready':True,'phase':'running'}
        (data/'recovery.local/status.local.json').write_text(json.dumps(status))
        return stage,install,data

    def test_success_changes_only_gui_files_and_preserves_intent_settings_and_recovery(self):
        with tempfile.TemporaryDirectory() as folder:
            stage,install,data=self.fixture(folder)
            update.apply(stage,install,data,alive=lambda identity:True,preflight=lambda:None)
            result=json.loads((stage/'activation.local.json').read_text())
            self.assertEqual(result['phase'],'installed-gui-refresh-pending')
            self.assertFalse(result['hostRestarted']);self.assertTrue(result['hostAndWatcherUnchanged'])
            self.assertEqual((data/'app.local/settings.local.json').read_text(),'existing settings/verifier')
            self.assertEqual((data/'recovery.local/last-good/remmie/host_app.py').read_text(),'recovery GUI')

    def test_preflight_failure_restores_old_gui_and_never_requests_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            stage,install,data=self.fixture(folder)
            def fail():raise ValueError('Isolated failure')
            with self.assertRaisesRegex(ValueError,'Isolated failure'):
                update.apply(stage,install,data,alive=lambda identity:True,preflight=fail)
            self.assertEqual((install/'remmie/host_app.py').read_text(),'original GUI')
            self.assertEqual(json.loads((stage/'activation.local.json').read_text())['phase'],'rolled-back')
            self.assertFalse((data/'recovery.local/restart.request').exists())

    def test_unexpected_files_and_changed_running_identity_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            stage,install,data=self.fixture(folder)
            m=stage/'update-manifest.json';value=json.loads(m.read_text());value['files'].append({'path':'remmie/supervisor.py','sha256':'bad'});m.write_text(json.dumps(value))
            with self.assertRaisesRegex(ValueError,'Unexpected'):
                update.apply(stage,install,data,alive=lambda identity:True,preflight=lambda:None)
            self.assertEqual((install/'remmie/host_app.py').read_text(),'original GUI')
        with tempfile.TemporaryDirectory() as folder:
            stage,install,data=self.fixture(folder)
            def changed():
                p=data/'recovery.local/status.local.json';v=json.loads(p.read_text());v['instance']='changed';p.write_text(json.dumps(v))
            with self.assertRaisesRegex(RuntimeError,'identity changed'):
                update.apply(stage,install,data,alive=lambda identity:True,preflight=changed)
            self.assertEqual((install/'remmie/host_app.py').read_text(),'original GUI')

if __name__=='__main__':unittest.main()
