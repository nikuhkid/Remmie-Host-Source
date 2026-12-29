"""Migration fault tests use temporary files/fake SCM; never stop a service."""
import importlib.util
import ctypes
import io
import json
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

SCRIPT=Path(__file__).resolve().parents[1]/"installer/Apply-DesktopTextUpdate.py"
spec=importlib.util.spec_from_file_location("desktop_text_update",SCRIPT)
update=importlib.util.module_from_spec(spec);spec.loader.exec_module(update)


class Fixture:
    def __init__(self,folder):
        self.root=Path(folder)/"installed";self.stage=Path(folder)/"stage";self.data=Path(folder)/"data"
        self.running=True;self.owner_alive=True;self.starts=0;self.events=[];self.now=0
        entries=[];original=[]
        for name in update.FILES:
            target=self.root/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(b"original "+name.encode())
            staged=self.stage/"files"/name;staged.parent.mkdir(parents=True,exist_ok=True);staged.write_bytes(b"candidate "+name.encode())
            original.append({"path":name,"sha256":update.runtime.sha(target)})
            entries.append({"path":name,"sha256":update.runtime.sha(staged)})
        update.runtime.save(self.root/"bundle-manifest.json",{"files":original})
        update.runtime.save(self.stage/"update-manifest.json",{"files":entries})
        update.runtime.save(self.data/"app.local/desired.local.json",{"sharing":True})
        update.runtime.atomic(self.data/"app.local/settings.local.json",b"original settings")
        self.status("old")
        self.migration=update.Migration(self.stage,self.root,self.data,self,alive=lambda owner:bool(owner) and self.owner_alive,
            probe=self.probe,clock=self.clock,pause=lambda _:None,timeout=60)

    def clock(self):self.now+=20;return self.now
    def state(self,name):return update.Services.RUNNING if self.running else update.Services.STOPPED
    def stop(self,name):
        self.events.append(("stop",name));self.running=False;self.owner_alive=False
    def start(self,name):
        self.events.append(("start",name));self.starts+=1;self.running=True;self.owner_alive=True
        self.status("new-"+str(self.starts))
    def status(self,instance):
        update.runtime.save(self.data/"recovery.local/status.local.json",{"instance":instance,"ready":True,"phase":"running","supervisor":{"pid":100+self.starts}})
        update.runtime.save(self.data/"direct.local/session.local.json",{"instance":instance,"updated":time.time(),"viewer_presented":True})
    def probe(self):return {"ok":True,"text_input":self.starts==1}
    def run(self):
        with redirect_stdout(io.StringIO()):return self.migration.run()
    def result(self):return update.runtime.read(self.stage/"result.local.json")
    def original(self):
        for name in update.FILES:
            if (self.root/name).read_bytes()!=b"original "+name.encode():return False
        return True


class DesktopTextUpdateTests(unittest.TestCase):
    def service_fixture(self,wait_result):
        events=[];service=object.__new__(update.Services)
        service.Status=lambda:ctypes.c_int()
        service.status=lambda name:SimpleNamespace(state=update.Services.RUNNING,pid=77)
        service.handles={"RemmieDesktopBroker":123}
        service.api=SimpleNamespace(ControlService=lambda *args:events.append("stop") or True)
        service.wait=lambda *args:events.append("scm-stopped")
        service.kernel=SimpleNamespace(OpenProcess=lambda *args:events.append(("open",args)) or 999,
            WaitForSingleObject=lambda *args:events.append(("wait",args)) or wait_result,
            CloseHandle=lambda handle:events.append(("close",handle)))
        return service,events

    def test_service_stop_waits_for_the_original_process_handle_before_replacement(self):
        service,events=self.service_fixture(0);service.stop("RemmieDesktopBroker")
        self.assertEqual(events,[("open",(0x100000,False,77)),"stop","scm-stopped",("wait",(999,15000)),("close",999)])

    def test_executable_exit_timeout_refuses_replacement_and_closes_its_handle(self):
        service,events=self.service_fixture(258)
        with self.assertRaisesRegex(TimeoutError,"still running"):service.stop("RemmieDesktopBroker")
        self.assertEqual(events[-1],("close",999))

    def test_complete_explicit_migration_rearms_watcher_and_requires_decoded_picture_and_text_worker(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Fixture(folder);result=f.run()
            self.assertTrue(result["decoded_viewer"]);self.assertTrue(result["desktop_text_capability"])
            self.assertEqual(f.result()["phase"],"activated");self.assertFalse(f.result()["watcher_preserved"])
            self.assertEqual(f.events,[("stop","RemmieDesktopBroker"),("stop","RemmieTransport"),("start","RemmieDesktopBroker")])
            self.assertTrue(update.runtime.read(f.data/"app.local/desired.local.json")["sharing"])
            for entry in update.runtime.read(f.root/"bundle-manifest.json")["files"]:
                self.assertEqual(update.runtime.sha(f.root/entry["path"]),entry["sha256"])

    def test_hash_failure_or_incomplete_set_never_stops_services(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Fixture(folder);(f.stage/"files/RemmieServices.exe").write_bytes(b"tampered")
            with self.assertRaises(ValueError):f.run()
            self.assertEqual(f.events,[]);self.assertTrue(f.original())
        with tempfile.TemporaryDirectory() as folder:
            f=Fixture(folder);f.migration.transaction.entries.pop()
            with self.assertRaises(ValueError):f.run()
            self.assertEqual(f.events,[])

    def test_no_native_capability_or_fresh_picture_rolls_back_source_and_worker_and_rearms(self):
        for kind in ("native","picture","stale"):
            with self.subTest(kind=kind),tempfile.TemporaryDirectory() as folder:
                f=Fixture(folder);original_probe=f.migration.probe
                if kind=="native":f.migration.probe=lambda:{"ok":True,"text_input":False}
                else:
                    original_start=f.start
                    def start(name):
                        original_start(name)
                        if f.starts==1:
                            telemetry=f.data/"direct.local/session.local.json";value=update.runtime.read(telemetry)
                            value.update({"viewer_presented":False} if kind=="picture" else {"updated":time.time()-30})
                            update.runtime.save(telemetry,value)
                    f.start=start
                with self.assertRaises(TimeoutError):f.run()
                self.assertTrue(f.original());self.assertTrue(f.running)
                self.assertEqual(f.result()["phase"],"rolled-back-recovered");self.assertEqual(f.starts,2)

    def test_partial_write_failure_rolls_back_before_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Fixture(folder);original=f.migration.transaction.apply
            def apply():original();raise OSError("injected partial failure")
            f.migration.transaction.apply=apply
            with self.assertRaises(OSError):f.run()
            self.assertTrue(f.original());self.assertTrue(f.running)
            self.assertEqual(f.result()["phase"],"rolled-back-recovered")

    def test_deliberate_stop_during_update_is_not_overridden(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Fixture(folder);original_start=f.start
            def start(name):
                update.runtime.save(f.data/"app.local/desired.local.json",{"sharing":False});original_start(name)
            f.start=start;f.run()
            self.assertFalse(update.runtime.read(f.data/"app.local/desired.local.json")["sharing"])
            self.assertEqual(f.result()["phase"],"applied-sharing-deliberately-stopped")

    def test_failed_stop_does_not_mutate_files_and_attempts_to_rearm_broker(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Fixture(folder)
            def stop(name):f.running=False;raise OSError("stop failed")
            f.stop=stop
            with self.assertRaises(OSError):f.run()
            self.assertTrue(f.original());self.assertTrue(f.running)
            self.assertEqual(f.result()["phase"],"rolled-back-recovered")

    def test_unknown_targets_remain_forbidden_and_default_updater_cannot_replace_native_worker(self):
        self.assertFalse(update.runtime.allowed("RemmieServices.exe"))
        for name in ("remmie/supervisor.py","remmie/service_entry.py","service.json","runtime/python.exe","../RemmieServices.exe"):
            self.assertFalse(update.allowed(name))

    def test_recovery_failure_is_explicit_instead_of_claiming_success(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Fixture(folder);f.migration.probe=lambda:{"ok":False}
            with self.assertRaisesRegex(RuntimeError,"could not confirm recovery"):f.run()
            self.assertTrue(f.original());self.assertTrue(f.running)
            self.assertEqual(f.result()["phase"],"rollback-needs-local-attention")


if __name__=="__main__":unittest.main()
