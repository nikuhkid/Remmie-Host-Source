"""Exact GUI/updater transaction; preserve sharing, broker and independent watcher."""
import argparse
import ctypes
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

FILES=frozenset(('remmie/host_app.py','remmie/updates.py','remmie/updates_ui.py','remmie/tray.py',
    'installer/Install-ApprovedUpdate.ps1','update-channel.json','update-build.json','runtime-update.json'))


def apply(stage,root,data,*,alive,preflight):
    spec=importlib.util.spec_from_file_location('update_client_transaction',stage/'Apply-RuntimeUpdate.py')
    guard=importlib.util.module_from_spec(spec);spec.loader.exec_module(guard)
    transaction=guard.Transaction(stage,root,allow=lambda name:name in FILES)
    if {e['path'] for e in transaction.entries}!=FILES:raise ValueError('Unexpected update-client payload')
    transaction.validate()
    before=guard.read(data/'recovery.local/status.local.json');intent=guard.read(data/'app.local/desired.local.json')['sharing']
    if type(intent) is not bool:raise ValueError('Invalid sharing intent')
    settings={path:path.read_bytes() for path in (data/'app.local').glob('*settings.local.json')}
    fallback={path:path.read_bytes() for path in (data/'recovery.local/last-good').rglob('*.py')}
    if intent and (not before.get('ready') or not all(before.get(k) and alive(before[k]) for k in ('host','supervisor'))):raise RuntimeError('Wait for the running host to be ready')
    try:
        transaction.apply();preflight()
        after=guard.read(data/'recovery.local/status.local.json')
        if guard.read(data/'app.local/desired.local.json')['sharing'] is not intent or any(before.get(k)!=after.get(k) for k in ('host','supervisor','instance')):raise RuntimeError('Sharing intent or process identity changed')
        if any(path.read_bytes()!=value for path,value in settings.items()):raise RuntimeError('Saved sharing settings changed')
        if any(path.read_bytes()!=value for path,value in fallback.items()):raise RuntimeError('Recovery snapshot changed')
        if intent and not all(alive(after[k]) for k in ('host','supervisor')):raise RuntimeError('The running host or watcher became unavailable')
        guard.save(stage/'activation.local.json',{'phase':'installed-gui-refresh-pending','files':len(FILES),'sharingEnabled':intent,
            'sharingIntentPreserved':True,'hostAndWatcherUnchanged':True,'settingsUnchanged':True,
            'recoverySnapshotUnchanged':True,'hostRestarted':False})
    except Exception as error:
        transaction.rollback();guard.save(stage/'activation.local.json',{'phase':'rolled-back','reason':str(error),'hostRestarted':False});raise


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--stage',type=Path,required=True);args=parser.parse_args()
    if not ctypes.windll.shell32.IsUserAnAdmin():raise PermissionError('Windows UAC approval required')
    root=Path(os.environ['ProgramFiles'])/'RemmieHost';data=Path(os.environ['ProgramData'])/'RemmieHost'
    sys.path.insert(0,str(root));from remmie.winprocess import is_running
    def preflight():
        code="import remmie.host_app,remmie.updates_ui;from remmie.updates import channel,build;from pathlib import Path;p=Path.cwd();channel(p);build(p);print('Update client preflight passed')"
        subprocess.run([str(root/'runtime/python.exe'),'-B','-c',code],cwd=root,check=True,timeout=20,creationflags=subprocess.CREATE_NO_WINDOW)
    apply(args.stage,root,data,alive=is_running,preflight=preflight)


if __name__=='__main__':main()
