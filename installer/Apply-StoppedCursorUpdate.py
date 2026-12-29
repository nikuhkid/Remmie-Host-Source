"""Approved cursor migration while sharing is stopped; never enables sharing."""
import argparse
import contextlib
import ctypes
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import time

spec=importlib.util.spec_from_file_location('cursor_migration_base',Path(__file__).with_name('Apply-DesktopTextUpdate.py'))
base=importlib.util.module_from_spec(spec);spec.loader.exec_module(base)
FILES=frozenset(('RemmieServices.exe','remmie/cursor.py','remmie/capture.py',
    'remmie/service_bridge.py','remmie/session.py','viewer/app.js','viewer/index.html',
    'viewer/style.css','runtime-update.json'))
base.FILES=FILES
runtime=base.runtime
Services=base.Services


class Migration(base.Migration):
    def __init__(self,*args,preflight=lambda:None,**kwargs):
        super().__init__(*args,**kwargs)
        self.preflight=preflight

    def validate(self):
        if {e['path'].replace('\\','/') for e in self.transaction.entries}!=FILES:
            raise ValueError('Complete cursor update required')
        self.transaction.validate()
        if self.desired():raise RuntimeError('This updater requires sharing to remain stopped')
        if self.services.state('RemmieDesktopBroker')!=Services.RUNNING:
            raise RuntimeError('The existing broker must be running')
        if self.services.state('RemmieTransport')!=Services.STOPPED:
            raise RuntimeError('The transport must be stopped before this update')
        self.before=runtime.read(self.status_path)
        self.original_config=self.config_path.read_bytes()

    def wait_stopped(self):
        deadline=self.clock()+30
        while self.clock()<deadline:
            if self.desired():raise RuntimeError('Sharing intent changed during migration')
            try:status=self.probe()
            except OSError:status={}
            if (self.services.state('RemmieDesktopBroker')==Services.RUNNING
                    and self.services.state('RemmieTransport')==Services.STOPPED
                    and status.get('desired') is False and status.get('host_alive') is False):
                return {'sharing':False,'broker_running':True,'transport_stopped':True}
            self.pause(.2)
        raise TimeoutError('Broker did not return with sharing stopped')

    def run(self):
        self.validate()
        stopped=False
        try:
            self.record('stopping-broker-sharing-already-stopped')
            stopped=True
            self.quiesce(self.before.get('supervisor'))
            if self.desired():raise RuntimeError('Sharing intent changed before replacement')
            self.transaction.apply()
            protected=self.data/'app.local/update-backups.local'/self.transaction.backup.name
            runtime.atomic(protected/'host-config.local.json',self.original_config)
            self.preflight()
            if self.config_path.read_bytes()!=self.original_config:
                raise RuntimeError('Host settings changed during migration')
            self.services.start('RemmieDesktopBroker')
            result=self.wait_stopped()
            self.record('activated-sharing-stopped',backup=str(self.transaction.backup),**result)
            return result
        except Exception as error:
            self.record('rolling-back',reason=str(error))
            try:
                if self.transaction.applied:
                    self.quiesce(None)
                    self.transaction.rollback()
                if stopped:self.services.start('RemmieDesktopBroker')
                result=self.wait_stopped()
                self.record('rolled-back-sharing-stopped',reason=str(error),**result)
            except Exception as recovery:
                self.record('rollback-needs-local-attention',reason=str(error),recovery_error=str(recovery))
                raise RuntimeError('Cursor rollback could not confirm broker recovery: '+str(recovery)) from error
            raise


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage',required=True,type=Path)
    parser.add_argument('--allow-broker-restart',action='store_true')
    args=parser.parse_args()
    if not args.allow_broker_restart:raise PermissionError('Explicit broker-restart approval required')
    if not ctypes.windll.shell32.IsUserAnAdmin():raise PermissionError('Windows administrator approval required')
    root=Path(os.environ['ProgramFiles'])/'RemmieHost';data=Path(os.environ['ProgramData'])/'RemmieHost'
    sys.path.insert(0,str(root))
    from remmie.winprocess import is_running
    from remmie.service_bridge import service_command
    services=Services()
    try:
        def preflight():
            for name in FILES:
                if name.endswith('.py'):compile((root/name).read_bytes(),name,'exec')
            subprocess.run([str(root/'RemmieServices.exe'),'--self-test'],check=True,timeout=15)
            code="import remmie.capture,remmie.session,numpy; from importlib.metadata import version; assert version('dxcam')=='0.3.0'; assert version('numpy')=='2.5.4'; assert version('comtypes')=='1.4.17'; print('Installed runtime imports passed')"
            subprocess.run([str(root/'runtime/python.exe'),'-B','-c',code],cwd=root,check=True,timeout=30)
        Migration(args.stage,root,data,services,alive=is_running,
            probe=lambda:service_command('status'),preflight=preflight).run()
    finally:services.close()


if __name__=='__main__':
    # The elevated process is independent of Remmie's watcher and logs to stage.
    stage=Path(sys.argv[sys.argv.index('--stage')+1])
    with (stage/'migration.log').open('a',encoding='utf-8',buffering=1) as log:
        with contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
            main()
