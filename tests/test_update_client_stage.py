import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('update_client_stage',ROOT/'installer/Apply-UpdateClient.py')
update=importlib.util.module_from_spec(spec);spec.loader.exec_module(update)


class StageTests(unittest.TestCase):
    def fixture(self,folder,sharing=False):
        root=Path(folder);stage=root/'stage';install=root/'install';data=root/'data'
        (install/'remmie').mkdir(parents=True);(stage/'files').mkdir(parents=True)
        old=install/'remmie/host_app.py';old.write_text('old GUI')
        (install/'bundle-manifest.json').write_text(json.dumps({'files':[{'path':'remmie/host_app.py','sha256':hashlib.sha256(old.read_bytes()).hexdigest()}]}))
        entries=[]
        for name in sorted(update.FILES):
            path=stage/'files'/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('candidate')
            entries.append({'path':name,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
        (stage/'update-manifest.json').write_text(json.dumps({'files':entries}))
        (stage/'Apply-RuntimeUpdate.py').write_bytes((ROOT/'installer/Apply-RuntimeUpdate.py').read_bytes())
        (data/'app.local').mkdir(parents=True);(data/'recovery.local/last-good').mkdir(parents=True)
        (data/'app.local/settings.local.json').write_text('kept private state')
        (data/'app.local/desired.local.json').write_text(json.dumps({'sharing':sharing}))
        (data/'recovery.local/status.local.json').write_text(json.dumps({'host':{'pid':1},'supervisor':{'pid':2},'instance':'unchanged','ready':True}))
        return stage,install,data

    def test_gui_update_preserves_both_stopped_and_running_hosts(self):
        for sharing in (False,True):
            with self.subTest(sharing=sharing),tempfile.TemporaryDirectory() as folder:
                stage,install,data=self.fixture(folder,sharing)
                update.apply(stage,install,data,alive=lambda *args:True,preflight=lambda:None)
                receipt=json.loads((stage/'activation.local.json').read_text())
                self.assertEqual(receipt['sharingEnabled'],sharing);self.assertFalse(receipt['hostRestarted'])
                self.assertFalse((data/'recovery.local/restart.request').exists())
                self.assertEqual((data/'app.local/settings.local.json').read_text(),'kept private state')

    def test_import_failure_rolls_back_without_requesting_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            stage,install,data=self.fixture(folder)
            def fail():raise RuntimeError('Test import failure')
            with self.assertRaises(RuntimeError):update.apply(stage,install,data,alive=lambda *args:True,preflight=fail)
            self.assertEqual((install/'remmie/host_app.py').read_text(),'old GUI')
            self.assertEqual(json.loads((stage/'activation.local.json').read_text())['phase'],'rolled-back')


if __name__=='__main__':unittest.main()
