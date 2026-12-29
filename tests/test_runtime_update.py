import hashlib
import importlib.util
import json
import io
import os
import sys
import time
from contextlib import redirect_stdout
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT=Path(__file__).resolve().parents[1]/"installer/Apply-RuntimeUpdate.py"
spec=importlib.util.spec_from_file_location("runtime_update",SCRIPT)
update=importlib.util.module_from_spec(spec);spec.loader.exec_module(update)


class UpdateTests(unittest.TestCase):
    def test_settings_backups_use_data_storage_and_migrate_out_of_the_app_tree(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/"program";data=Path(folder)/"data"
            source=root/".updates/runtime-test/host-config.local.json"
            source.parent.mkdir(parents=True);source.write_bytes(b"fixture verifier record")
            self.assertEqual(update.secure_config_backups(root,data),1)
            self.assertFalse(source.exists())
            self.assertEqual((data/"app.local/update-backups.local/runtime-test/host-config.local.json").read_bytes(),b"fixture verifier record")

    def case(self,folder):
        root=Path(folder)/"installed";stage=Path(folder)/"stage"
        (root/"remmie").mkdir(parents=True);(stage/"files/remmie").mkdir(parents=True)
        (root/"remmie/session.py").write_bytes(b"original")
        (root/"remmie/supervisor.py").write_bytes(b"watcher remains")
        manifest={"files":[{"path":"remmie/"+name,"sha256":update.sha(root/"remmie"/name),"bytes":(root/"remmie"/name).stat().st_size} for name in ("session.py","supervisor.py")]}
        (root/"bundle-manifest.json").write_text(json.dumps(manifest))
        for name in ("session.py","capture.py"):(stage/"files/remmie"/name).write_bytes(b"candidate")
        entries=[{"path":"remmie/"+name,"sha256":update.sha(stage/"files/remmie"/name)} for name in ("session.py","capture.py")]
        (stage/"update-manifest.json").write_text(json.dumps({"files":entries}))
        return root,stage

    def test_update_and_rollback_preserve_watcher_and_manifest_integrity(self):
        with tempfile.TemporaryDirectory() as folder:
            root,stage=self.case(folder);transaction=update.Transaction(stage,root)
            transaction.apply()
            self.assertEqual((root/"remmie/session.py").read_bytes(),b"candidate")
            transaction.rollback()
            self.assertEqual((root/"remmie/session.py").read_bytes(),b"original")
            self.assertEqual((root/"remmie/supervisor.py").read_bytes(),b"watcher remains")
            for entry in update.read(root/"bundle-manifest.json")["files"]:
                self.assertEqual(update.sha(update.target(root,entry["path"])),entry["sha256"])

    def test_tampered_stage_or_install_is_rejected_before_writing(self):
        with tempfile.TemporaryDirectory() as folder:
            root,stage=self.case(folder)
            (stage/"files/remmie/capture.py").write_bytes(b"tampered")
            with self.assertRaises(ValueError):update.Transaction(stage,root).apply()
            self.assertEqual((root/"remmie/session.py").read_bytes(),b"original")
        with tempfile.TemporaryDirectory() as folder:
            root,stage=self.case(folder);(root/"remmie/session.py").write_bytes(b"local edit")
            with self.assertRaises(ValueError):update.Transaction(stage,root).apply()

    def test_partial_write_failure_restores_original_without_deleting_loaded_dependencies(self):
        with tempfile.TemporaryDirectory() as folder:
            root,stage=self.case(folder);transaction=update.Transaction(stage,root)
            original=update.atomic
            def failing(path,raw):
                if path==root/"remmie/capture.py":raise OSError("Injected write failure")
                original(path,raw)
            with patch.object(update,"atomic",side_effect=failing):
                with self.assertRaises(OSError):transaction.apply()
            transaction.rollback()
            self.assertEqual((root/"remmie/session.py").read_bytes(),b"original")

    def test_router_service_supervisor_and_traversal_targets_are_forbidden(self):
        for name in ("remmie/supervisor.py","remmie/winprocess.py","remmie/service_entry.py","RemmieServices.exe","service.json","../session.py","runtime/python.exe"):
            self.assertFalse(update.allowed(name),name)
        with tempfile.TemporaryDirectory() as folder:
            for name in ("../escape","a/../../escape","a/../escape","a./b","a /b","C:/escape"):
                with self.assertRaises(ValueError):update.target(Path(folder),name)

    def main_case(self,folder):
        root,stage=self.case(folder)
        program=Path(folder)/"program";program.mkdir()
        root.rename(program/"RemmieHost")
        data=Path(folder)/"data/RemmieHost"
        (data/"app.local").mkdir(parents=True);(data/"direct.local").mkdir();(data/"recovery.local").mkdir()
        update.save(data/"app.local/desired.local.json",{"sharing":True})
        update.atomic(data/"app.local/settings.local.json",b"original config")
        status={"supervisor":{"pid":123},"instance":"old","ready":True,"phase":"running"}
        update.save(data/"recovery.local/status.local.json",status)
        return program,stage,data,status

    def test_timeout_requests_rollback_through_the_same_running_watcher(self):
        with tempfile.TemporaryDirectory() as folder:
            program,stage,data,status=self.main_case(folder)
            with patch.dict(os.environ,{"ProgramFiles":str(program),"ProgramData":str(data.parent)}),patch.object(sys,"argv",[str(SCRIPT),"--stage",str(stage)]),patch.object(sys,"path",list(sys.path)),patch.object(update.ctypes.windll.shell32,"IsUserAnAdmin",return_value=True),patch("remmie.service_bridge.service_command",return_value={"desired":True,"host_alive":True}) as broker,patch("remmie.winprocess.is_running",return_value=True),patch.object(update.subprocess,"run"),patch.object(update.time,"monotonic",side_effect=[0,181]),redirect_stdout(io.StringIO()):
                with self.assertRaises(TimeoutError):update.main()
            self.assertEqual((program/"RemmieHost/remmie/session.py").read_bytes(),b"original")
            self.assertTrue((data/"recovery.local/restart.request").exists())
            self.assertEqual(update.read(stage/"result.local.json")["phase"],"rolled-back-restart-requested")
            broker.assert_called_once_with("status")

    def test_decoded_viewer_confirmation_commits_without_replacing_watcher(self):
        with tempfile.TemporaryDirectory() as folder:
            program,stage,data,status=self.main_case(folder)
            update.save(data/"direct.local/session.local.json",{"instance":"new","updated":time.time(),"viewer_presented":True,"capture_backend":"DXGI","codec":"H264"})
            original_read=update.read;calls=0
            def progressing(path):
                nonlocal calls
                if path==data/"recovery.local/status.local.json":
                    calls+=1
                    return status if calls==1 else {**status,"instance":"new"}
                return original_read(path)
            with patch.dict(os.environ,{"ProgramFiles":str(program),"ProgramData":str(data.parent)}),patch.object(sys,"argv",[str(SCRIPT),"--stage",str(stage)]),patch.object(sys,"path",list(sys.path)),patch.object(update.ctypes.windll.shell32,"IsUserAnAdmin",return_value=True),patch("remmie.service_bridge.service_command",return_value={"desired":True,"host_alive":True}) as broker,patch("remmie.winprocess.is_running",return_value=True),patch.object(update.subprocess,"run"),patch.object(update,"read",side_effect=progressing),redirect_stdout(io.StringIO()):
                update.main()
            result=update.read(stage/"result.local.json")
            self.assertEqual(result["phase"],"activated");self.assertEqual(result["watcher_pid"],123)
            self.assertTrue(result["watcher_unchanged"])
            broker.assert_called_once_with("status")


if __name__=="__main__":unittest.main()
