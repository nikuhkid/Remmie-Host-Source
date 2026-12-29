"""Explicit, elevated desktop-text migration; not the watcher-preserving updater.

The broker's normal stop path also stops its supervisor. This independent
updater therefore owns rollback and restarts the broker, which rearms a new
supervisor. It never changes sharing intent, startup policy or network rules.
No native input is injected by its preflight or recovery checks.
"""
import argparse
import ctypes
import importlib.util
import os
import subprocess
import sys
import time
from pathlib import Path

_spec=importlib.util.spec_from_file_location("remmie_runtime_update",Path(__file__).with_name("Apply-RuntimeUpdate.py"))
runtime=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(runtime)
FILES=frozenset(("RemmieServices.exe","remmie/text_input.py","remmie/windows.py",
    "remmie/service_bridge.py","remmie/session.py","viewer/app.js","viewer/index.html",
    "viewer/style.css","runtime-update.json"))


def allowed(name):return name.replace("\\","/") in FILES


class Services:
    """SCM calls use numeric Windows states, independent of display language."""
    STOPPED=1;RUNNING=4

    def __init__(self):
        from ctypes import wintypes as w
        self.api=ctypes.WinDLL("advapi32",use_last_error=True)
        class Status(ctypes.Structure):
            _fields_=[(name,w.DWORD) for name in ("kind","state","controls","exit","specific","checkpoint","wait","pid","flags")]
        self.Status=Status
        self.api.OpenSCManagerW.argtypes=(w.LPCWSTR,w.LPCWSTR,w.DWORD);self.api.OpenSCManagerW.restype=w.HANDLE
        self.api.OpenServiceW.argtypes=(w.HANDLE,w.LPCWSTR,w.DWORD);self.api.OpenServiceW.restype=w.HANDLE
        self.api.QueryServiceStatusEx.argtypes=(w.HANDLE,ctypes.c_int,ctypes.c_void_p,w.DWORD,ctypes.POINTER(w.DWORD));self.api.QueryServiceStatusEx.restype=w.BOOL
        self.api.StartServiceW.argtypes=(w.HANDLE,w.DWORD,ctypes.c_void_p);self.api.StartServiceW.restype=w.BOOL
        self.api.ControlService.argtypes=(w.HANDLE,w.DWORD,ctypes.c_void_p);self.api.ControlService.restype=w.BOOL
        self.api.CloseServiceHandle.argtypes=(w.HANDLE,);self.api.CloseServiceHandle.restype=w.BOOL
        self.kernel=ctypes.WinDLL("kernel32",use_last_error=True)
        self.kernel.OpenProcess.argtypes=(w.DWORD,w.BOOL,w.DWORD);self.kernel.OpenProcess.restype=w.HANDLE
        self.kernel.WaitForSingleObject.argtypes=(w.HANDLE,w.DWORD);self.kernel.WaitForSingleObject.restype=w.DWORD
        self.kernel.CloseHandle.argtypes=(w.HANDLE,);self.kernel.CloseHandle.restype=w.BOOL
        self.manager=self.api.OpenSCManagerW(None,None,1)
        if not self.manager:raise ctypes.WinError(ctypes.get_last_error())
        self.handles={}
        try:
            for name in ("RemmieDesktopBroker","RemmieTransport"):
                handle=self.api.OpenServiceW(self.manager,name,4|16|32)
                if not handle:raise ctypes.WinError(ctypes.get_last_error())
                self.handles[name]=handle
        except Exception:self.close();raise

    def close(self):
        for handle in self.handles.values():self.api.CloseServiceHandle(handle)
        self.handles.clear()
        if self.manager:self.api.CloseServiceHandle(self.manager);self.manager=None

    def status(self,name):
        from ctypes import wintypes as w
        value=self.Status();needed=w.DWORD()
        if not self.api.QueryServiceStatusEx(self.handles[name],0,ctypes.byref(value),ctypes.sizeof(value),ctypes.byref(needed)):
            raise ctypes.WinError(ctypes.get_last_error())
        return value

    def state(self,name):return self.status(name).state

    def wait(self,name,wanted,timeout=120):
        deadline=time.monotonic()+timeout
        while self.state(name)!=wanted:
            if time.monotonic()>=deadline:raise TimeoutError(name+" did not reach the required state")
            time.sleep(.2)

    def stop(self,name):
        before=self.status(name)
        if before.state==self.STOPPED:return
        # A stopped SCM state can precede the executable's final exit. Hold a
        # handle to this exact process before stopping it, avoiding PID reuse.
        process=self.kernel.OpenProcess(0x100000,False,before.pid) if before.pid else None
        if before.pid and not process:
            code=ctypes.get_last_error()
            if code!=87:raise ctypes.WinError(code)
        try:
            value=self.Status()
            if not self.api.ControlService(self.handles[name],1,ctypes.byref(value)):
                code=ctypes.get_last_error()
                if code!=1062:raise ctypes.WinError(code)
            self.wait(name,self.STOPPED)
            if process:
                result=self.kernel.WaitForSingleObject(process,15000)
                if result==258:raise TimeoutError(name+" executable is still running; refusing replacement")
                if result!=0:raise ctypes.WinError(ctypes.get_last_error())
        finally:
            if process:self.kernel.CloseHandle(process)

    def start(self,name):
        if self.state(name)==self.RUNNING:return
        if not self.api.StartServiceW(self.handles[name],0,None):
            code=ctypes.get_last_error()
            if code!=1056:raise ctypes.WinError(code)
        self.wait(name,self.RUNNING,30)


class Migration:
    def __init__(self,stage,root,data,services,*,alive,probe,clock=time.monotonic,pause=time.sleep,timeout=180):
        self.stage,self.root,self.data=stage,root,data
        self.services,self.alive,self.probe=services,alive,probe
        self.clock,self.pause=clock,pause;self.timeout=max(60,min(timeout,600))
        self.transaction=runtime.Transaction(stage,root,allow=allowed)
        self.status_path=data/"recovery.local/status.local.json"
        self.desired_path=data/"app.local/desired.local.json"
        self.config_path=data/"app.local/settings.local.json"

    def record(self,phase,**fields):
        runtime.save(self.stage/"result.local.json",{"phase":phase,"updated":time.time(),
            "watcher_preserved":False,"independent_updater":True,**fields})
        print(phase,flush=True)

    def desired(self):return runtime.read(self.desired_path).get("sharing") is True

    def validate(self):
        if {entry["path"].replace("\\","/") for entry in self.transaction.entries}!=FILES:
            raise ValueError("This migration requires the complete desktop-text update set")
        self.transaction.validate()
        if self.services.state("RemmieDesktopBroker")!=Services.RUNNING or not self.desired():
            raise RuntimeError("Start and connect Remmie before this migration")
        self.before=runtime.read(self.status_path)
        if not self.alive(self.before.get("supervisor",{})) or not self.before.get("ready"):
            raise RuntimeError("The existing sharing supervisor must be healthy")
        self.original_config=self.config_path.read_bytes()

    def quiesce(self,owner):
        self.services.stop("RemmieDesktopBroker")
        self.services.stop("RemmieTransport")
        # The broker owns graceful shutdown. Never kill a PID or a new watcher.
        if owner and self.alive(owner):raise RuntimeError("The previous watcher has not stopped; refusing to replace files")

    def wait_recovery(self,previous,require_text):
        deadline=self.clock()+self.timeout
        while self.clock()<deadline:
            if not self.desired():return {"sharing_deliberately_stopped":True}
            status=runtime.read(self.status_path)
            telemetry_path=self.data/"direct.local/session.local.json"
            telemetry=runtime.read(telemetry_path) if telemetry_path.exists() else {}
            if (status.get("instance")!=previous.get("instance") and status.get("ready")
                    and status.get("phase")=="running" and self.alive(status.get("supervisor",{}))
                    and telemetry.get("instance")==status.get("instance")
                    and time.time()-telemetry.get("updated",0)<5 and telemetry.get("viewer_presented")):
                try:worker=self.probe()
                except OSError:worker={}
                if worker.get("ok") and (not require_text or worker.get("text_input") is True):
                    return {"instance":status["instance"],"watcher_pid":status["supervisor"]["pid"],
                        "desktop_text_capability":worker.get("text_input") is True,"decoded_viewer":True}
            self.pause(1)
        raise TimeoutError("No fresh decoded viewer with the required desktop worker returned")

    def run(self):
        self.validate()  # All hashes and services checked before the first stop.
        stopped=False
        try:
            self.record("stopping-broker-and-watcher")
            stopped=True
            self.quiesce(self.before["supervisor"])
            self.record("applying")
            self.transaction.apply()
            protected=self.data/"app.local/update-backups.local"/self.transaction.backup.name
            runtime.atomic(protected/"host-config.local.json",self.original_config)
            self.services.start("RemmieDesktopBroker")
            self.record("waiting-for-rearmed-watcher-and-decoded-viewer")
            result=self.wait_recovery(self.before,True)
            self.record("applied-sharing-deliberately-stopped" if result.get("sharing_deliberately_stopped") else "activated",**result)
            return result
        except Exception as error:
            self.record("rolling-back",reason=str(error))
            try:
                if stopped and self.transaction.applied:
                    current=runtime.read(self.status_path).get("supervisor",{})
                    try:self.quiesce(current if self.alive(current) else None)
                    except Exception:
                        # Even a failed stop must not strand the broker off.
                        self.services.start("RemmieDesktopBroker")
                        raise
                if self.transaction.applied:self.transaction.rollback()
                if self.config_path.read_bytes()!=self.original_config:
                    protected=self.data/"app.local/update-backups.local"/self.transaction.backup.name
                    runtime.atomic(protected/"post-update-config.local.json",self.config_path.read_bytes())
                    runtime.atomic(self.config_path,self.original_config)
                self.services.start("RemmieDesktopBroker")
                result=self.wait_recovery(self.before if self.transaction.applied else {},False)
                self.record("rolled-back-sharing-deliberately-stopped" if result.get("sharing_deliberately_stopped") else "rolled-back-recovered",reason=str(error),**result)
            except Exception as recovery:
                self.record("rollback-needs-local-attention",reason=str(error),recovery_error=str(recovery))
                raise RuntimeError("Independent rollback could not confirm recovery: "+str(recovery)) from error
            raise


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage",required=True,type=Path)
    parser.add_argument("--allow-broker-restart",action="store_true")
    parser.add_argument("--timeout",type=int,default=180)
    args=parser.parse_args()
    if not args.allow_broker_restart:raise PermissionError("Explicit --allow-broker-restart is required; this migration stops and rearms the watcher")
    if not ctypes.windll.shell32.IsUserAnAdmin():raise PermissionError("Windows administrator approval is required")
    root=Path(os.environ["ProgramFiles"])/"RemmieHost";data=Path(os.environ["ProgramData"])/"RemmieHost"
    sys.path.insert(0,str(root))
    from remmie.winprocess import is_running
    from remmie.service_bridge import DesktopBridge
    services=Services()
    try:
        def probe():
            session=ctypes.windll.kernel32.WTSGetActiveConsoleSessionId()
            return DesktopBridge(session).call("state")[0]
        migration=Migration(args.stage,root,data,services,alive=is_running,probe=probe,timeout=args.timeout)
        migration.validate()
        subprocess.run([str(args.stage/"files/RemmieServices.exe"),"--self-test"],check=True,timeout=15)
        # Compile staged Python without importing or generating bytecode.
        for name in FILES:
            if name.endswith(".py"):compile((args.stage/"files"/name).read_bytes(),name,"exec")
        migration.run()
    finally:services.close()


if __name__=="__main__":main()
