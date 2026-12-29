import importlib.util
from pathlib import Path
import tempfile
import unittest

path=Path(__file__).resolve().parents[1]/'installer/Apply-ConnectionMethodsUpdate.py'
spec=importlib.util.spec_from_file_location('connection_update',path)
update=importlib.util.module_from_spec(spec);spec.loader.exec_module(update)


class BaselineTests(unittest.TestCase):
    def test_refuses_to_overwrite_a_later_installed_change(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/'root';stage=Path(folder)/'stage'
            original=root/'remmie/session.py';original.parent.mkdir(parents=True);original.write_bytes(b'old')
            manifest={'files':[{'path':'remmie/session.py','expectedInstalledSHA256':update.runtime.sha(original)}]}
            update.runtime.save(stage/'update-manifest.json',manifest)
            update.validate_baselines(stage,root)
            original.write_bytes(b'a later approved change')
            with self.assertRaises(ValueError):update.validate_baselines(stage,root)
            self.assertEqual(original.read_bytes(),b'a later approved change')
    def test_new_file_collision_and_unsafe_paths_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/'root';root.mkdir();stage=Path(folder)/'stage'
            manifest={'files':[{'path':'remmie/relay_agent.py','expectedInstalledSHA256':None}]}
            update.runtime.save(stage/'update-manifest.json',manifest);update.validate_baselines(stage,root)
            target=root/'remmie/relay_agent.py';target.parent.mkdir();target.write_bytes(b'unrelated')
            with self.assertRaises(ValueError):update.validate_baselines(stage,root)
            manifest['files'][0]['path']='../outside.py';update.runtime.save(stage/'update-manifest.json',manifest)
            with self.assertRaises(ValueError):update.validate_baselines(stage,root)
