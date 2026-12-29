import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('setup_update',ROOT/'installer/Apply-FirstLaunchUpdate.py')
update=importlib.util.module_from_spec(spec);spec.loader.exec_module(update)


class SetupUpdateTests(unittest.TestCase):
    def fixture(self,folder,sharing=False):
        root=Path(folder);stage=root/'stage';install=root/'install';data=root/'data'
        (install/'remmie').mkdir(parents=True);(stage/'files').mkdir(parents=True)
        path=install/'remmie/host_app.py';path.write_text('original GUI')
        (install/'bundle-manifest.json').write_text(json.dumps({'files':[{'path':'remmie/host_app.py','sha256':hashlib.sha256(path.read_bytes()).hexdigest()}]}))
        entries=[]
        for name in sorted(update.FILES):
            path=stage/'files'/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('candidate')
            entries.append({'path':name,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
        (stage/'update-manifest.json').write_text(json.dumps({'files':entries}))
        (stage/'Apply-RuntimeUpdate.py').write_bytes((ROOT/'installer/Apply-RuntimeUpdate.py').read_bytes())
        (data/'app.local').mkdir(parents=True);(data/'recovery.local/last-good').mkdir(parents=True)
        (data/'app.local/desired.local.json').write_text(json.dumps({'sharing':sharing}))
        (data/'app.local/settings.local.json').write_text('existing verifier/settings')
        (data/'recovery.local/status.local.json').write_text(json.dumps({'supervisor':{'pid':1},'host':{'pid':2},'instance':'same','ready':True}))
        return stage,install,data

    def test_stopped_and_running_intent_are_preserved_without_restart(self):
        for sharing in (False,True):
            with self.subTest(sharing=sharing),tempfile.TemporaryDirectory() as folder:
                stage,install,data=self.fixture(folder,sharing)
                update.apply(stage,install,data,alive=lambda identity:True,preflight=lambda:None)
                result=json.loads((stage/'activation.local.json').read_text())
                self.assertEqual(result['sharingEnabled'],sharing);self.assertFalse(result['hostRestarted'])
                self.assertTrue(result['hostAndWatcherUnchanged'])
                self.assertEqual((data/'app.local/settings.local.json').read_text(),'existing verifier/settings')
                self.assertFalse((data/'recovery.local/restart.request').exists())

    def test_bad_preflight_rolls_back_gui_and_leaves_host_alone(self):
        with tempfile.TemporaryDirectory() as folder:
            stage,install,data=self.fixture(folder)
            def fail():raise RuntimeError('Import failed')
            with self.assertRaises(RuntimeError):update.apply(stage,install,data,alive=lambda identity:True,preflight=fail)
            self.assertEqual((install/'remmie/host_app.py').read_text(),'original GUI')
            self.assertEqual(json.loads((stage/'activation.local.json').read_text())['phase'],'rolled-back')

    def test_no_media_or_network_file_can_enter_gui_update(self):
        with tempfile.TemporaryDirectory() as folder:
            stage,install,data=self.fixture(folder)
            path=stage/'update-manifest.json';manifest=json.loads(path.read_text())
            manifest['files'].append({'path':'remmie/session.py','sha256':'bad'});path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError,'Unexpected'):update.apply(stage,install,data,alive=lambda identity:True,preflight=lambda:None)
            self.assertEqual((install/'remmie/host_app.py').read_text(),'original GUI')


if __name__=='__main__':unittest.main()
