"""GUI-only transaction: do not stop/restart the host, broker or watcher."""
import argparse,ctypes,hashlib,importlib.util,json,os,subprocess,sys
from pathlib import Path

FILES=frozenset(('remmie/host_app.py','remmie/host_widgets.py','remmie/playback_devices.py','runtime-update.json'))

def apply(stage,install,data,*,alive,preflight):
    spec=importlib.util.spec_from_file_location('host_ux_runtime',stage/'Apply-RuntimeUpdate.py')
    guard=importlib.util.module_from_spec(spec);spec.loader.exec_module(guard)
    transaction=guard.Transaction(stage,install)
    if {e['path'] for e in transaction.entries}!=FILES:raise ValueError('Unexpected host UX update targets')
    transaction.validate()
    status_path=data/'recovery.local/status.local.json';desired_path=data/'app.local/desired.local.json'
    before=guard.read(status_path);intent=guard.read(desired_path)['sharing']
    if type(intent) is not bool:raise ValueError('Invalid sharing intent')
    if intent and (not before.get('ready') or not all(before.get(k) and alive(before[k]) for k in ('host','supervisor'))):
        raise RuntimeError('The existing host/watcher are not ready; retry after recovery completes')
    settings={p:p.read_bytes() for p in (data/'app.local').glob('*settings.local.json')}
    recovery=data/'recovery.local/last-good'
    fallback={p:p.read_bytes() for p in recovery.rglob('*.py')}
    def unchanged():
        after=guard.read(status_path)
        if guard.read(desired_path)['sharing'] is not intent or any(before.get(k)!=after.get(k) for k in ('host','supervisor','instance')):
            raise RuntimeError('Sharing intent or host/watcher identity changed')
        if any(p.read_bytes()!=value for p,value in settings.items()):raise RuntimeError('Host settings changed during GUI update')
        if any(p.read_bytes()!=value for p,value in fallback.items()):raise RuntimeError('Recovery snapshot changed during GUI update')
        if intent and not all(alive(after[k]) for k in ('host','supervisor')):raise RuntimeError('The host/watcher became unavailable')
    try:
        transaction.apply();preflight();unchanged()
        guard.save(stage/'activation.local.json',{'phase':'installed-gui-refresh-pending','files':len(FILES),
            'sharingIntentPreserved':True,'sharingEnabled':intent,'hostAndWatcherUnchanged':True,
            'hostRestarted':False,'settingsUnchanged':True,'recoverySnapshotUnchanged':True,
            'transactionBackup':str(transaction.backup)})
    except BaseException as error:
        failures=[]
        try:
            if transaction.applied:transaction.rollback()
        except Exception as recovery_error:failures.append(str(recovery_error))
        guard.save(stage/'activation.local.json',{'phase':'rollback-needs-attention' if failures else 'rolled-back',
            'reason':str(error),'recoveryErrors':failures,'hostRestarted':False})
        if failures:raise RuntimeError('GUI rollback needs attention: '+'; '.join(failures)) from error
        raise

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--stage',required=True,type=Path);args=parser.parse_args()
    if not ctypes.windll.shell32.IsUserAnAdmin():raise PermissionError('Windows UAC approval required')
    install=Path(os.environ['ProgramFiles'])/'RemmieHost';data=Path(os.environ['ProgramData'])/'RemmieHost'
    sys.path.insert(0,str(install));from remmie.winprocess import is_running
    def preflight():
        code='import remmie.host_app,remmie.host_widgets,remmie.playback_devices;from remmie.host_config import load;from pathlib import Path;load(Path('+repr(str(data/'app.local/settings.local.json'))+'));print("Host UX import/configuration preflight passed")'
        subprocess.run([str(install/'runtime/python.exe'),'-B','-c',code],cwd=install,
            check=True,timeout=20,creationflags=subprocess.CREATE_NO_WINDOW)
    apply(args.stage,install,data,alive=is_running,preflight=preflight)

if __name__=='__main__':main()
