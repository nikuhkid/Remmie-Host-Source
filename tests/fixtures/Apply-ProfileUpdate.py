"""Manual, elevated runtime transaction. Never stops the broker or supervisor.

The existing independent supervisor consumes restart.request. This process keeps
the old source until a new authenticated viewer reports a decoded picture, and
restores it on timeout. No router, firewall, service or startup settings change.
"""
import argparse
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):return json.loads(path.read_text("utf-8-sig"))


def atomic(path, raw):
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name(path.name+".update-"+str(os.getpid()))
    temporary.write_bytes(raw)
    temporary.replace(path)


def save(path,value):atomic(path,(json.dumps(value,indent=2)+"\n").encode())


def target(root, relative):
    relative=relative.replace("\\","/")
    parts=relative.split("/")
    if any(p in ("",".","..") or ":" in p or p.endswith((" ",".")) for p in parts):raise ValueError("Unsafe update path")
    path=(root/relative).resolve()
    if not path.is_relative_to(root.resolve()):raise ValueError("Update escaped its root")
    return path


def allowed(relative):
    path=relative.replace("\\","/")
    if path in ("requirements.txt","runtime-update.json"):return True
    if path.startswith("remmie/") and path.count("/")==1 and path.endswith(".py"):
        return path not in ("remmie/supervisor.py","remmie/winprocess.py","remmie/service_entry.py")
    if path in ("viewer/app.js","viewer/index.html","viewer/style.css"):return True
    if path.startswith("runtime/Lib/site-packages/"):
        package=path.split("/")[3]
        return package in ("dxcam","comtypes","numpy","numpy.libs","dxcam-0.3.0.dist-info","comtypes-1.4.17.dist-info","numpy-2.5.4.dist-info")
    return False


def secure_config_backups(root,data):
    """Settings inherit the restricted data ACL, never the app's Users-read ACL."""
    updates=root/".updates"
    protected=data/"app.local/update-backups.local"
    moved=0
    for folder in updates.glob("runtime-*"):
        if not folder.resolve().is_relative_to(updates.resolve()):raise ValueError("Unsafe backup folder")
        for name in ("host-config.local.json","post-update-config.local.json"):
            source=folder/name
            if not source.is_file():continue
            if not source.resolve().is_relative_to(updates.resolve()):raise ValueError("Unsafe backup source")
            destination=protected/folder.name/name
            if not destination.resolve().is_relative_to(protected.resolve()):raise ValueError("Unsafe protected backup target")
            atomic(destination,source.read_bytes())
            if sha(source)!=sha(destination):raise OSError("Backup migration integrity failed")
            source.unlink()
            moved+=1
    return moved


class Transaction:
    def __init__(self,stage,root,allow=allowed):
        self.stage,self.root=stage.resolve(),root.resolve()
        self.allowed=allow
        self.entries=read(stage/"update-manifest.json")["files"]
        self.manifest_path=root/"bundle-manifest.json"
        self.original=read(self.manifest_path)
        self.backup=root/".updates"/("runtime-"+uuid.uuid4().hex)
        self.applied=[]

    def validate(self):
        names=set()
        installed={e["path"].replace("\\","/").casefold():e for e in self.original["files"]}
        for entry in self.entries:
            name=entry["path"].replace("\\","/")
            if not self.allowed(name) or name.casefold() in names:raise ValueError("Disallowed/duplicate runtime update target")
            names.add(name.casefold())
            source=target(self.stage/"files",name);destination=target(self.root,name)
            if not source.is_file() or sha(source)!=entry["sha256"]:raise ValueError("Staged file integrity failed: "+name)
            old=installed.get(name.casefold())
            if destination.exists() and (not old or sha(destination)!=old["sha256"]):
                raise ValueError("Installed file differs from its manifest: "+name)

    def apply(self):
        self.validate()
        self.backup.mkdir(parents=True)
        shutil.copy2(self.manifest_path,self.backup/"bundle-manifest.json")
        installed={e["path"].replace("\\","/").casefold():dict(e) for e in self.original["files"]}
        for entry in self.entries:
            name=entry["path"].replace("\\","/")
            path=target(self.root,name)
            exists=path.exists()
            if exists:
                backup=target(self.backup,name);backup.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,backup)
            self.applied.append((name,exists))
            atomic(path,target(self.stage/"files",name).read_bytes())
            installed[name.casefold()]={"path":name.replace("/","\\"),"sha256":sha(path),"bytes":path.stat().st_size}
        save(self.manifest_path,{**self.original,"files":list(installed.values())})

    def rollback(self):
        installed={e["path"].replace("\\","/").casefold():dict(e) for e in self.original["files"]}
        for name,existed in reversed(self.applied):
            path=target(self.root,name)
            if existed:atomic(path,target(self.backup,name).read_bytes())
            # Added optional dependencies may be loaded by a child process.
            # Retain/hash them rather than deleting a mapped DLL during recovery.
            elif path.exists():
                if name=="runtime-update.json":save(path,{"patch":"performance-profiles-1","state":"rolled-back"})
                installed[name.casefold()]={"path":name.replace("/","\\"),"sha256":sha(path),"bytes":path.stat().st_size}
        save(self.manifest_path,{**self.original,"files":list(installed.values())})



def online_ready(root,status,telemetry,before,entries,fetch=None):
    """Explicit owner waiver of decoded-picture acceptance, never fake telemetry."""
    if (status.get('instance')==before.get('instance') or not status.get('ready')
            or status.get('phase')!='running' or telemetry.get('instance')!=status.get('instance')
            or time.time()-telemetry.get('updated',0)>5 or not telemetry.get('local_relay_ready')):
        return False
    installed={e['path'].replace('\\','/').casefold():e for e in read(root/'bundle-manifest.json')['files']}
    if any(sha(target(root,e['path']))!=e['sha256'] or
           installed.get(e['path'].replace('\\','/').casefold(),{}).get('sha256')!=e['sha256'] for e in entries):
        raise ValueError('Online acceptance failed installed-file integrity')
    if fetch is None:
        import urllib.request
        def fetch(path):
            request=urllib.request.Request('https://host.example.invalid/api/'+path,
                headers={'Cache-Control':'no-cache'})
            with urllib.request.urlopen(request,timeout=5) as response:
                raw=response.read(65537)
            if len(raw)>65536:raise ValueError('Oversized public readiness response')
            return json.loads(raw)
    health=fetch('health');capabilities=fetch('ice')
    expected={'office':['vp9'],'general':['h264-software','vp9'],
              'media':['av1','h264-software','vp9'],
              'gaming':['h264-hardware','av1','h264-software','vp9']}
    return (health.get('instance')==status['instance'] and health.get('signaling')=='ready'
        and capabilities.get('profileRoutes')==expected
        and capabilities.get('automaticBandwidthBudget') is True)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--stage",type=Path,required=True)
    parser.add_argument("--timeout",type=int,default=180)
    parser.add_argument("--secure-backups-only",action="store_true")
    parser.add_argument('--accept-online-only',action='store_true')
    args=parser.parse_args()
    if not ctypes.windll.shell32.IsUserAnAdmin():raise PermissionError("Windows administrator approval is required")
    root=Path(os.environ["ProgramFiles"])/"RemmieHost"
    data=Path(os.environ["ProgramData"])/"RemmieHost"
    moved=secure_config_backups(root,data)
    if args.secure_backups_only:
        result={"phase":"backup-storage-corrected","moved":moved,"hostRestarted":False,"watcherStopped":False}
        save(args.stage/"backup-cleanup.local.json",result)
        print(json.dumps(result),flush=True)
        return
    state=data/"recovery.local"
    sys.path.insert(0,str(root))
    from remmie.service_bridge import service_command
    from remmie.winprocess import is_running
    before=read(state/"status.local.json")
    owner=before["supervisor"]
    broker=service_command("status")
    if not is_running(owner) or not broker["desired"] or not broker["host_alive"]:
        raise RuntimeError("The existing sharing watcher must already be running")
    transaction=Transaction(args.stage,root)
    config_backup=data/"app.local/update-backups.local"/transaction.backup.name
    transaction.validate()
    original_config=(data/"app.local/settings.local.json").read_bytes()
    result=args.stage/"result.local.json"
    def record(phase,**fields):
        save(result,{"phase":phase,"watcher_pid":owner["pid"],"updated":time.time(),**fields})
        print(phase,flush=True)
    def restart():
        if not is_running(owner):raise RuntimeError("The watcher changed; refusing a host restart")
        if not read(data/"app.local/desired.local.json").get("sharing"):return False
        save(state/"restart.request",{})
        return True
    try:
        record("applying")
        transaction.apply()
        atomic(config_backup/"host-config.local.json",original_config)
        preflight="import importlib.metadata as m; import remmie.session,remmie.capture,remmie.audio_encoder,numpy; from remmie.host_config import load; from pathlib import Path; load(Path(r'"+str(data/"app.local/settings.local.json")+"')); assert all(m.version(n)==v for n,v in [('dxcam','0.3.0'),('numpy','2.5.4'),('comtypes','1.4.17')]); print('Runtime preflight passed')"
        subprocess.run([str(root/"runtime/python.exe"),"-B","-c",preflight],cwd=root,check=True,timeout=30)
        if not restart():
            record("applied-sharing-deliberately-stopped");return
        record("waiting-for-decoded-viewer")
        deadline=time.monotonic()+max(60,min(args.timeout,600))
        while time.monotonic()<deadline:
            if not is_running(owner):raise RuntimeError("The watcher stopped or changed")
            if not read(data/"app.local/desired.local.json").get("sharing"):
                record("applied-sharing-deliberately-stopped");return
            status=read(state/"status.local.json")
            telemetry=read(data/"direct.local/session.local.json") if (data/"direct.local/session.local.json").exists() else {}
            if args.accept_online_only and online_ready(root,status,telemetry,before,transaction.entries):
                record('activated-online-only',watcher_unchanged=True,viewer_confirmation_deferred=True,
                       public_endpoint_verified=True,installed_files_verified=True)
                return
            if (status.get("instance")!=before.get("instance") and status.get("ready")
                    and status.get("phase")=="running" and telemetry.get("instance")==status.get("instance")
                    and time.time()-telemetry.get("updated",0)<5 and telemetry.get("viewer_presented")):
                record("activated",capture=telemetry.get("capture_backend"),codec=telemetry.get("codec"),watcher_unchanged=True)
                return
            time.sleep(1)
        raise TimeoutError("No decoded-viewer confirmation arrived before the update deadline")
    except Exception as error:
        record("rolling-back",reason=str(error))
        transaction.rollback()
        config=data/"app.local/settings.local.json"
        if config.read_bytes()!=original_config:
            atomic(config_backup/"post-update-config.local.json",config.read_bytes())
            atomic(config,original_config)
        restarted=restart()
        record("rolled-back-restart-requested" if restarted else "rolled-back-sharing-deliberately-stopped",reason=str(error))
        raise


if __name__=="__main__":main()
