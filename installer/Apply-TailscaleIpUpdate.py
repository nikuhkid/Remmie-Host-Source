"""Explicit hostname/IP alias update; preserves the running watcher and broker.

Installs source for the next controller start without writing its isolated live
controller copy. Adds only the relay's scoped tailnet TCP 443 rule. Credentials,
network mode and native binaries remain unchanged. No system CA is installed.
"""
import argparse,ctypes,http.client,json,os,socket,ssl,subprocess,sys
from pathlib import Path
import importlib.util

def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path);value=importlib.util.module_from_spec(spec)
    sys.modules[name]=value;spec.loader.exec_module(value);return value

network=module('tailnet_ip_network_guard',Path(__file__).with_name('Apply-NetworkUpdate.py'))
runtime=network.runtime
FILES=frozenset(('remmie/direct.py','remmie/host_app.py','remmie/host_config.py','remmie/host_control.py',
    'remmie/local_network.py','remmie/session.py','remmie/signaling.py','remmie/supervisor.py','remmie/tailnet.py',
    'installer/Manage-Install.ps1','installer/TailscaleIp-Firewall.ps1','Uninstall-App.ps1','runtime-update.json'))

def private_alias_health(node,instance,data):
    network.private_health(node,instance)
    from remmie.local_network import ca_file
    context=ssl.create_default_context(cafile=str(ca_file(data/'direct.local')))
    for path in ('health','ice'):
        with socket.create_connection((node.address,443),timeout=8) as tcp:
            with context.wrap_socket(tcp,server_hostname=node.address) as secured:
                secured.sendall(f'GET /api/{path} HTTP/1.1\r\nHost: {node.address}\r\nConnection: close\r\n\r\n'.encode())
                response=http.client.HTTPResponse(secured);response.begin();value=json.loads(response.read(65537))
                if response.status!=200:raise RuntimeError('Tailscale IP HTTPS failed')
                if path=='health' and (value.get('service')!='Remmie' or value.get('instance')!=instance):raise RuntimeError('Tailscale IP does not identify the updated host')
                if path=='ice' and value.get('iceServers')!=[]:raise RuntimeError('Tailscale IP did not select private ICE')

class Firewall:
    def __init__(self,stage,root):self.stage,self.root=stage,root;self.before=None
    def call(self,action,address):
        result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',
            str(self.stage/'files/installer/TailscaleIp-Firewall.ps1'),'-Action',action,'-NodeAddress',address,'-Root',str(self.root)],
            capture_output=True,text=True,timeout=45,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if result.returncode:raise RuntimeError('Scoped Tailscale relay firewall operation failed: '+result.stderr)
        return json.loads(result.stdout)
    def apply(self,address):
        self.before=self.call('check',address);self.call('apply',address)
    def restore(self,address):
        if self.before is not None and not self.before['exists']:self.call('restore',address)

class Migration(network.Migration):
    def __init__(self,stage,root,data,*,node,firewall=None,probe=None,local_checks=False,capture=None,**kw):
        # The existing transaction accepts a task-specific allowlist; do not
        # widen the generic runtime updater or write the live controller copy.
        super().__init__(stage,root,data,node=node,firewall=firewall or Firewall(stage,root),probe=probe or (lambda node,instance:private_alias_health(node,instance,data)),**kw)
        self.transaction=runtime.Transaction(stage,root,allow=lambda name:name.replace('\\','/') in FILES)
        self.local_checks=local_checks;self.capture=capture;self.rolling_back=False

    def wait_picture(self,previous):
        if not self.local_checks:return super().wait_picture(previous)
        deadline=self.clock()+self.timeout;last_error=''
        while self.clock()<deadline:
            if not self.alive(self.owner):raise RuntimeError('The original watcher stopped')
            if not self.desired():return None
            state=runtime.read(self.data/'recovery.local/status.local.json')
            if state.get('supervisor')==self.owner and state.get('instance')!=previous.get('instance') and state.get('ready') and state.get('phase')=='running' and state.get('mode')=='live':
                try:
                    if self.rolling_back:network.private_health(self.node,state['instance'])
                    else:self.probe(self.node,state['instance'])
                    if self.capture is None:raise RuntimeError('The local capture verifier is missing')
                    self.capture();return state
                except (OSError,ValueError,RuntimeError) as error:last_error=str(error)
            self.pause(1)
        raise TimeoutError('Local HTTPS/native capture verification did not complete: '+last_error)

    def run(self):
        if {e['path'].replace('\\','/') for e in self.transaction.entries}!=FILES:raise ValueError('Incomplete Tailscale IP update')
        self.transaction.validate()
        self.before=runtime.read(self.data/'recovery.local/status.local.json');self.owner=self.before['supervisor']
        service=self.broker()
        if not self.alive(self.owner) or not self.before.get('ready') or self.before.get('mode')!='live' or not service.get('host_alive') or not self.desired():raise RuntimeError('A healthy host and its existing watcher are required')
        original=self.network.read_bytes() if self.network.exists() else None
        if not original or json.loads(original)['values'].get('mode') not in ('both','tailscale'):raise ValueError('Enable Tailscale normally before applying this alias update')
        try:
            self.record('applying');self.transaction.apply();self.firewall.apply(self.node.address)
            self.preflight()
            if not self.restart():self.record('applied-sharing-deliberately-stopped');return
            self.record('waiting-for-local-https-and-capture' if self.local_checks else 'waiting-for-decoded-viewer');state=self.wait_picture(self.before)
            if state is None:self.record('applied-sharing-deliberately-stopped');return
            self.record('checking-dns-and-ip-https');self.probe(self.node,state['instance'])
            if (self.network.read_bytes() if self.network.exists() else None)!=original:raise RuntimeError('Network settings changed during activation')
            self.snapshot.promote()
            self.record('activated',instance=state['instance'],watcher_unchanged=True,dns_and_ip_https_verified=True,
                network_settings_unchanged=True,last_good_refreshed=True,client_certificate_trust_required=True,
                separate_tailnet_device_tested=False,verification='local-https-and-native-capture' if self.local_checks else 'decoded-viewer-and-https',decoded_viewer_required=not self.local_checks)
        except Exception as error:
            self.record('rolling-back',reason=str(error));errors=[]
            self.rolling_back=True
            for action in (self.snapshot.rollback,self.transaction.rollback,lambda:self.firewall.restore(self.node.address)):
                try:action()
                except Exception as recovery:errors.append(str(recovery))
            try:
                previous=runtime.read(self.data/'recovery.local/status.local.json')
                restored=self.wait_picture(previous) if self.restart() else None
            except Exception as recovery:errors.append(str(recovery));restored=None
            self.record('rollback-needs-local-attention' if errors else 'rolled-back-recovered' if restored else 'rolled-back-sharing-deliberately-stopped',reason=str(error),recovery_errors=errors)
            raise

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--stage',required=True,type=Path);parser.add_argument('--timeout',type=int,default=240)
    parser.add_argument('--local-checks',action='store_true',help='Explicitly use trusted DNS/IP HTTPS, private ICE and native RAM capture instead of requiring a decoded external viewer')
    args=parser.parse_args()
    if not ctypes.windll.shell32.IsUserAnAdmin():raise PermissionError('Windows administrator approval is required')
    root=Path(os.environ['ProgramFiles'])/'RemmieHost';data=Path(os.environ['ProgramData'])/'RemmieHost'
    sys.path.insert(0,str(root))
    from remmie.host_config import load
    from remmie.service_bridge import service_command
    from remmie.winprocess import is_running
    config=load(data/'app.local/settings.local.json')
    candidate=module('tailnet_ip_candidate',args.stage/'files/remmie/tailnet.py')
    node=candidate.discover(config['network']['tailscale_executable'],expected=config['network']['tailscale_hostname'])
    def preflight():
        code="from pathlib import Path;from remmie.host_config import load,validate;validate(load(Path(r'"+str(data/'app.local/settings.local.json')+"')),ready=True)"
        subprocess.run([str(root/'runtime/python.exe'),'-B','-c',code],cwd=root,check=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
    def capture():
        from remmie.service_bridge import DesktopBridge,BridgeCapture
        session=service_command('status')['session'];device=BridgeCapture(DesktopBridge(session),1,640,360)
        frame,bounds=device.grab()
        if frame.width<=0 or frame.height<=0 or bounds[2]<=0:raise RuntimeError('Native desktop capture returned no display')
    Migration(args.stage,root,data,node=node,alive=is_running,broker=lambda:service_command('status'),preflight=preflight,timeout=args.timeout,local_checks=args.local_checks,capture=capture).run()

if __name__=='__main__':main()
