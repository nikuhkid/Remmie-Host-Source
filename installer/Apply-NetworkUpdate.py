"""Explicit network-source migration, optionally adding Tailscale beside DDNS.

Never activates Tailscale-only mode remotely. Public health/decoded recovery and
the existing watcher remain the fallback during the first private-path test.
"""
import argparse
import ctypes
import hashlib
import http.client
import importlib.util
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import time
import uuid
from pathlib import Path


def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path);value=importlib.util.module_from_spec(spec)
    sys.modules[name]=value;spec.loader.exec_module(value);return value


runtime=module('network_runtime_update',Path(__file__).with_name('Apply-RuntimeUpdate.py'))
FILES=frozenset(('remmie/direct.py','remmie/host_app.py','remmie/host_config.py','remmie/host_control.py',
    'remmie/host_runtime.py','remmie/service_entry.py','remmie/session.py','remmie/signaling.py',
    'remmie/supervisor.py','remmie/tailnet.py','viewer/app.js','viewer/index.html','viewer/style.css',
    'installer/Manage-Install.ps1','Uninstall-App.ps1','runtime-update.json'))


def private_health(node,instance):
    """Trusted TLS only; this may provision a node certificate when approved."""
    for path in ('health','ice'):
        with socket.create_connection((node.address,443),timeout=8) as tcp:
            with ssl.create_default_context().wrap_socket(tcp,server_hostname=node.hostname) as secured:
                secured.sendall(f'GET /api/{path} HTTP/1.1\r\nHost: {node.hostname}\r\nConnection: close\r\n\r\n'.encode())
                response=http.client.HTTPResponse(secured);response.begin()
                if response.status!=200:raise RuntimeError('Private HTTPS did not return a successful response')
                raw=response.read(65537)
                if len(raw)>65536:raise RuntimeError('Private endpoint returned an oversized response')
                value=json.loads(raw)
                if path=='health' and (value.get('service')!='Remmie' or value.get('instance')!=instance):
                    raise RuntimeError('Private HTTPS does not identify this host instance')
                if path=='ice' and value.get('iceServers')!=[]:
                    raise RuntimeError('Private endpoint did not select the private ICE policy')


class LastGood:
    def __init__(self,root,data):
        self.root=root.resolve();self.recovery=(data/'recovery.local').resolve()
        token=uuid.uuid4().hex
        self.target=self.recovery/'last-good';self.prepared=self.recovery/('network-prepared-'+token)
        self.backup=self.recovery/('network-previous-'+token);self.rejected=self.recovery/('network-rejected-'+token)
        self.promoted=False

    def safe(self):
        for path in (self.target,self.prepared,self.backup,self.rejected):
            if not path.resolve().is_relative_to(self.recovery):raise ValueError('Snapshot path escaped recovery storage')

    def promote(self):
        self.safe();self.prepared.mkdir()
        for name in ('remmie','viewer'):(self.prepared/name).mkdir()
        for source in list((self.root/'remmie').glob('*.py'))+[self.root/'viewer'/n for n in ('app.js','index.html','style.css')]:
            destination=self.prepared/source.parent.name/source.name;shutil.copy2(source,destination)
            if runtime.sha(source)!=runtime.sha(destination):raise OSError('Recovery snapshot integrity failed')
        self.safe()
        if self.target.exists():self.target.rename(self.backup)
        try:self.prepared.rename(self.target)
        except Exception:
            if self.backup.exists():self.backup.rename(self.target)
            raise
        self.promoted=True

    def rollback(self):
        if not self.promoted:return
        self.safe();self.target.rename(self.rejected)
        if self.backup.exists():self.backup.rename(self.target)
        self.promoted=False


class Firewall:
    def __init__(self,stage,root,backup):self.stage,self.root,self.backup=stage,root,backup;self.attempted=False
    def call(self,action,address):
        subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',
            str(self.stage/'Network-Firewall.ps1'),'-Action',action,'-NodeAddress',address,'-Root',str(self.root),
            '-Snapshot',str(self.backup/'firewall.local.json')],check=True,timeout=45,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    def apply(self,address):self.attempted=True;self.call('apply',address)
    def restore(self,address):
        if self.attempted:self.call('restore',address)


class Migration:
    def __init__(self,stage,root,data,*,alive,broker,preflight,node=None,firewall=None,probe=private_health,
                 clock=time.monotonic,pause=time.sleep,timeout=240):
        self.stage,self.root,self.data=stage,root,data
        self.alive,self.broker,self.preflight=alive,broker,preflight
        self.node,self.probe=node,probe;self.clock,self.pause=clock,pause;self.timeout=max(60,min(timeout,600))
        self.transaction=runtime.Transaction(stage,root,allow=lambda name:name.replace('\\','/') in FILES)
        self.network=data/'app.local/network-settings.local.json'
        self.backup=data/'app.local/update-backups.local'/self.transaction.backup.name
        self.firewall=firewall or Firewall(stage,root,self.backup)
        self.snapshot=LastGood(root,data)

    def record(self,phase,**fields):
        runtime.save(self.stage/'result.local.json',{'phase':phase,'updated':time.time(),'watcher_pid':self.owner['pid'],**fields})
        print(phase,flush=True)

    def desired(self):return runtime.read(self.data/'app.local/desired.local.json').get('sharing') is True

    def restart(self):
        if not self.alive(self.owner):raise RuntimeError('The original watcher changed or stopped')
        if not self.desired():return False
        runtime.save(self.data/'recovery.local/restart.request',{});return True

    def wait_picture(self,previous):
        deadline=self.clock()+self.timeout
        while self.clock()<deadline:
            if not self.alive(self.owner):raise RuntimeError('The original watcher stopped')
            if not self.desired():return None
            state=runtime.read(self.data/'recovery.local/status.local.json')
            path=self.data/'direct.local/session.local.json';view=runtime.read(path) if path.exists() else {}
            if (state.get('supervisor')==self.owner and state.get('instance')!=previous.get('instance')
                    and state.get('ready') and state.get('phase')=='running' and state.get('mode')=='live'
                    and view.get('instance')==state.get('instance') and view.get('viewer_presented')
                    and time.time()-view.get('updated',0)<5):return state
            self.pause(1)
        raise TimeoutError('No decoded picture returned from the updated live installation')

    def run(self):
        if {e['path'].replace('\\','/') for e in self.transaction.entries}!=FILES:raise ValueError('Incomplete network migration set')
        self.transaction.validate()
        self.before=runtime.read(self.data/'recovery.local/status.local.json');self.owner=self.before['supervisor']
        service=self.broker()
        if not self.alive(self.owner) or not self.before.get('ready') or self.before.get('mode')!='live' or not service.get('host_alive') or not self.desired():
            raise RuntimeError('A healthy public host and its existing watcher are required')
        self.original=self.network.read_bytes() if self.network.exists() else None
        if self.original and json.loads(self.original)['values'].get('mode')!='public':
            raise ValueError('This first migration requires public mode; it never removes the working public path')
        try:
            self.record('applying');self.transaction.apply()
            if self.original is not None:runtime.atomic(self.backup/'network-settings.local.json',self.original)
            if self.node:
                self.firewall.apply(self.node.address)
                runtime.save(self.network,{'format':1,'values':{'mode':'both','tailscale_hostname':self.node.hostname,'tailscale_executable':''}})
            self.preflight()
            if not self.restart():self.record('applied-sharing-deliberately-stopped');return
            self.record('waiting-for-decoded-public-viewer');state=self.wait_picture(self.before)
            if state is None:self.record('applied-sharing-deliberately-stopped');return
            if self.node:
                self.record('checking-trusted-private-https');self.probe(self.node,state['instance'])
            self.snapshot.promote()
            self.record('activated',instance=state['instance'],watcher_unchanged=True,
                tailnet_enabled=self.node is not None,private_https_verified=self.node is not None,
                private_webrtc_pc_acceptance=False,last_good_refreshed=True)
        except Exception as error:
            self.record('rolling-back',reason=str(error))
            errors=[]
            def restore(action):
                try:action()
                except Exception as recovery:errors.append(str(recovery))
            restore(self.snapshot.rollback)
            if self.transaction.applied:restore(self.transaction.rollback)
            restore(lambda:self.network.unlink(missing_ok=True) if self.original is None else runtime.atomic(self.network,self.original))
            if self.node:restore(lambda:self.firewall.restore(self.node.address))
            previous=runtime.read(self.data/'recovery.local/status.local.json')
            try:
                restarted=self.restart()
                restored=self.wait_picture(previous) if restarted else None
            except Exception as recovery:
                errors.append(str(recovery));restored=None
            if errors:self.record('rollback-needs-local-attention',reason=str(error),recovery_errors=errors)
            else:self.record('rolled-back-recovered' if restored else 'rolled-back-sharing-deliberately-stopped',reason=str(error))
            raise


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage',required=True,type=Path)
    parser.add_argument('--enable-tailscale',action='store_true')
    parser.add_argument('--allow-node-certificate',action='store_true')
    parser.add_argument('--timeout',type=int,default=240)
    args=parser.parse_args()
    if not ctypes.windll.shell32.IsUserAnAdmin():raise PermissionError('Windows administrator approval is required')
    if args.enable_tailscale and not args.allow_node_certificate:
        raise PermissionError('Explicit node-certificate approval is required; issuance publishes its hostname in Certificate Transparency')
    root=Path(os.environ['ProgramFiles'])/'RemmieHost';data=Path(os.environ['ProgramData'])/'RemmieHost'
    node=None
    if args.enable_tailscale:
        tailnet=module('staged_tailnet',args.stage/'files/remmie/tailnet.py');node=tailnet.discover()
    sys.path.insert(0,str(root))
    from remmie.service_bridge import service_command
    from remmie.winprocess import is_running
    def preflight():
        subprocess.run([str(root/'runtime/python.exe'),'-B','-c',
            "from remmie.host_config import load,validate;from pathlib import Path;import remmie.tailnet;validate(load(Path(r'"+str(data/'app.local/settings.local.json')+"')),ready=True)"],
            cwd=root,check=True,timeout=30,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    Migration(args.stage,root,data,alive=is_running,broker=lambda:service_command('status'),preflight=preflight,
        node=node,timeout=args.timeout).run()


if __name__=='__main__':main()
