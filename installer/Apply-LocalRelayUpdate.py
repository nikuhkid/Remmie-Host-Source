"""Elevated, journaled update with a second independent rollback process.

No broker/supervisor/service replacement, router change, or password change.
The original caddy.exe and recovery copy remain untouched. A fresh, decoded
viewer on the new live instance is required before the guardian commits.
"""
import argparse
import ctypes
import importlib.util
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

spec=importlib.util.spec_from_file_location('local_runtime_update',Path(__file__).with_name('Apply-RuntimeUpdate.py'))
runtime=importlib.util.module_from_spec(spec);spec.loader.exec_module(runtime)
read,save,atomic,target,sha=runtime.read,runtime.save,runtime.atomic,runtime.target,runtime.sha


def allowed(name):
    return name == 'remmie-relay.exe' or runtime.allowed(name)


def prepare(stage,root,backup):
    transaction=runtime.Transaction(stage,root,allow=allowed)
    transaction.validate()
    originals=[]
    for entry in transaction.entries:
        name=entry['path'];path=target(root,name)
        expected=entry.get('expectedInstalledSHA256','missing')
        if expected == 'missing':raise ValueError('Missing installed baseline hash')
        if (expected is None and path.exists()) or (expected is not None and (not path.is_file() or sha(path)!=expected)):
            raise ValueError('Installed baseline changed: '+name)
        existed=path.exists()
        if existed:atomic(target(backup/'files',name),path.read_bytes())
        originals.append({'path':name,'existed':existed,'sha256':sha(path) if existed else None})
    atomic(backup/'bundle-manifest.json',(root/'bundle-manifest.json').read_bytes())
    return originals


def restore(root,backup,entries):
    original=read(backup/'bundle-manifest.json')
    retained=[]
    for entry in reversed(entries):
        name=entry['path'];path=target(root,name)
        if entry['existed']:
            source=target(backup/'files',name)
            if sha(source)!=entry['sha256']:raise ValueError('Rollback backup failed integrity: '+name)
            atomic(path,source.read_bytes())
        elif path.is_file():
            # The optional executable may still be mapped. Keep and account for
            # inert added files rather than deleting running binaries. The old
            # direct.py never imports them, and the old update marker is restored.
            if name=='runtime-update.json':save(path,{'patch':'local-relay-1','localRelayEnabled':False,'state':'rolled-back'})
            retained.append({'path':name.replace('/','\\'),'sha256':sha(path),'bytes':path.stat().st_size})
    original['files'].extend(retained)
    save(root/'bundle-manifest.json',original)


def verified_viewer(status,telemetry,before_instance,now):
    return bool(status.get('phase')=='running' and status.get('mode')=='live' and status.get('ready')
        and status.get('instance') and status.get('instance')!=before_instance
        and telemetry.get('instance')==status.get('instance')
        and 0<=now-telemetry.get('updated',0)<5 and telemetry.get('viewer')
        and telemetry.get('viewer_presented') and telemetry.get('local_relay_ready'))


def firewall(stage,root,address,action):
    subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',
        str(stage/'LocalRelay-Firewall.ps1'),'-Action',action,'-LocalAddress',address,'-Root',str(root)],
        check=True,capture_output=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)


def owner_alive(identity):
    # A just-exited process may still have an open object but refuse image-name
    # queries (WinError 31). Check its signalled state before querying identity.
    from remmie.winprocess import KERNEL, identity_from_handle
    handle=KERNEL.OpenProcess(0x1000|0x100000,False,identity['pid'])
    if not handle:
        if ctypes.get_last_error() in (87,1168):return False
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if KERNEL.WaitForSingleObject(handle,0)!=258:return False
        try:return identity_from_handle(handle,identity['pid'])==identity
        except OSError:
            if KERNEL.WaitForSingleObject(handle,0)!=258:return False
            raise
    finally:KERNEL.CloseHandle(handle)


def guardian(backup):
    journal=read(backup/'journal.local.json')
    root=Path(journal['root']);data=Path(journal['data']);stage=Path(journal['stage'])
    sys.path.insert(0,str(root))
    from remmie.winprocess import is_running, process_identity, identity_from_handle, KERNEL
    result=backup/'guard.local.json'
    save(result,{'phase':'armed','guardian':process_identity(os.getpid()),'updated':time.time()})
    deadline=time.monotonic()+journal['timeout']
    state=data/'recovery.local'
    while time.monotonic()<deadline:
        try:
            phase=read(backup/'phase.local.json')
            if phase.get('phase')=='waiting-for-viewer':
                status=read(state/'status.local.json');telemetry=read(data/'direct.local/session.local.json')
                if (verified_viewer(status,telemetry,journal['instance'],time.time())
                        and status.get('supervisor')==journal['supervisor']
                        and owner_alive(journal['supervisor'])):
                    if not all(sha(target(root,e['path']))==e['sha256'] for e in journal['files']):
                        raise ValueError('Installed candidate changed before commit')
                    save(result,{'phase':'activated','updated':time.time(),'instance':status['instance'],
                        'connection_method':telemetry.get('connection_method'),'watcher_unchanged':is_running(journal['supervisor'],strict=True)})
                    return
            if not owner_alive(journal['updater']):break
        except (OSError,ValueError,KeyError):pass
        time.sleep(.5)
    # Stop only this transaction's updater if it is stuck, before restoring
    # files, so it cannot resume writing after the guardian's rollback.
    if owner_alive(journal['updater']):
        handle=KERNEL.OpenProcess(0x0001|0x1000|0x100000,False,journal['updater']['pid'])
        if not handle:raise OSError('Cannot stop the verified updater for rollback')
        try:
            if identity_from_handle(handle,journal['updater']['pid'])==journal['updater']:
                from ctypes import wintypes
                KERNEL.TerminateProcess.argtypes=(wintypes.HANDLE,wintypes.UINT)
                KERNEL.TerminateProcess.restype=wintypes.BOOL
                if not KERNEL.TerminateProcess(handle,1):raise OSError('Cannot terminate updater')
                KERNEL.WaitForSingleObject(handle,5000)
        finally:KERNEL.CloseHandle(handle)
    changed=any((target(root,e['path']).exists() if not e['existed'] else
        not target(root,e['path']).is_file() or sha(target(root,e['path']))!=e['sha256']) for e in journal['originals'])
    if not changed and not (backup/'firewall-intent.local.json').exists():
        save(result,{'phase':'aborted-host-untouched','updated':time.time()});return
    save(result,{'phase':'rolling-back','updated':time.time()})
    restore(root,backup,journal['originals'])
    firewall_error=None
    if (backup/'firewall-intent.local.json').exists():
        try:firewall(stage,root,journal['address'],'restore')
        except Exception as error:firewall_error=type(error).__name__
    if is_running(journal['supervisor'],strict=True) and read(data/'app.local/desired.local.json').get('sharing'):
        save(state/'restart.request',{})
        phase='rolled-back-restart-requested'
    else:phase='rolled-back-sharing-not-restarted'
    save(result,{'phase':phase,'updated':time.time(),'firewall_error':firewall_error})


def main(stage,timeout):
    if not ctypes.windll.shell32.IsUserAnAdmin():raise PermissionError('Windows administrator approval is required')
    root=Path(os.environ['ProgramFiles'])/'RemmieHost';data=Path(os.environ['ProgramData'])/'RemmieHost'
    sys.path.insert(0,str(root))
    from remmie.winprocess import is_running,process_identity
    from remmie.service_bridge import service_command
    status=read(data/'recovery.local/status.local.json');owner=status['supervisor']
    broker=service_command('status')
    if not is_running(owner,strict=True) or not broker['desired'] or not broker['host_alive'] or not status.get('ready'):
        raise RuntimeError('The existing healthy sharing watcher is required')
    direct=read(data/'direct.local/runtime.local.json')
    if direct['instance']!=status['instance']:raise RuntimeError('Current host identity mismatch')
    backup=data/'app.local/update-backups.local'/('local-relay-'+uuid.uuid4().hex)
    backup.mkdir(parents=True)
    originals=prepare(stage,root,backup)
    entries=read(stage/'update-manifest.json')['files']
    save(backup/'journal.local.json',dict(root=str(root),data=str(data),stage=str(stage),timeout=timeout,
        instance=status['instance'],address=direct['lan_address'],supervisor=owner,
        updater=process_identity(os.getpid()),originals=originals,files=entries))
    save(backup/'phase.local.json',{'phase':'prepared'})
    save(stage/'activation.local.json',{'backup':str(backup),'phase':'prepared'})
    guard=subprocess.Popen([str(root/'runtime/python.exe'),'-B',str(Path(__file__).resolve()),'--guard',str(backup)],
        cwd=root,creationflags=subprocess.CREATE_NO_WINDOW|subprocess.CREATE_NEW_PROCESS_GROUP|subprocess.CREATE_BREAKAWAY_FROM_JOB,
        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    deadline=time.monotonic()+10
    while time.monotonic()<deadline:
        if (backup/'guard.local.json').exists():break
        if guard.poll() is not None:raise RuntimeError('Guardian failed before activation; host untouched')
        time.sleep(.1)
    else:raise RuntimeError('Guardian did not arm; host untouched')
    # All original bytes are already backed up and the independent guardian is
    # armed before the first installed write.
    save(backup/'phase.local.json',{'phase':'applying'})
    manifest=read(root/'bundle-manifest.json')
    indexed={entry['path'].replace('\\','/').casefold():dict(entry) for entry in manifest['files']}
    for entry in entries:
        name=entry['path'];source=target(stage/'files',name)
        if sha(source)!=entry['sha256']:raise ValueError('Stage changed after validation')
        atomic(target(root,name),source.read_bytes())
        indexed[name.casefold()]={'path':name.replace('/','\\'),'sha256':entry['sha256'],'bytes':source.stat().st_size}
    save(root/'bundle-manifest.json',{**manifest,'files':list(indexed.values())})
    preflight=subprocess.run([str(root/'runtime/python.exe'),'-B','-c',
        'import remmie.local_relay,remmie.session,remmie.signaling,remmie.direct'],cwd=root,
        capture_output=True,timeout=20,creationflags=subprocess.CREATE_NO_WINDOW)
    if preflight.returncode:raise RuntimeError('Installed source preflight failed; guardian will restore it')
    save(backup/'firewall-intent.local.json',{})
    firewall(stage,root,direct['lan_address'],'apply')
    if not is_running(owner,strict=True) or not read(data/'app.local/desired.local.json').get('sharing'):
        raise RuntimeError('Sharing intent changed; guardian will restore the candidate')
    save(data/'recovery.local/restart.request',{})
    save(backup/'phase.local.json',{'phase':'waiting-for-viewer'})
    while guard.poll() is None:time.sleep(.5)
    result=read(backup/'guard.local.json');save(stage/'activation.local.json',{**result,'backup':str(backup)})
    if result.get('phase')!='activated':raise RuntimeError('Candidate was rolled back by the guardian')


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--stage',type=Path);parser.add_argument('--guard',type=Path)
    parser.add_argument('--timeout',type=int,default=180)
    args=parser.parse_args()
    if args.guard:guardian(args.guard)
    elif args.stage:main(args.stage.resolve(),max(60,min(args.timeout,300)))
    else:parser.error('--stage or --guard is required')
