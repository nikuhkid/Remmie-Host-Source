"""Guarded viewer/input update for the installed Tailscale-enabled host.

No firewall, certificate trust, password, service or controller changes. The
existing independent watcher restarts only the sharing host. Local verification
checks both existing HTTPS identities, private ICE, native capture and live
input-policy telemetry; remote-device acceptance remains separate.
"""
import argparse,ctypes,importlib.util,json,os,subprocess,sys,time
from pathlib import Path

def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path);value=importlib.util.module_from_spec(spec)
    sys.modules[name]=value;spec.loader.exec_module(value);return value

alias=module('certificate_input_alias_guard',Path(__file__).with_name('Apply-TailscaleIpUpdate.py'))
runtime=alias.runtime
FILES=frozenset(('remmie/direct.py','remmie/host_app.py','remmie/host_config.py','remmie/host_control.py',
    'remmie/host_runtime.py','remmie/input_policy.py','remmie/session.py',
    'viewer/app.js','viewer/index.html','viewer/style.css','runtime-update.json'))
# This task-specific allowlist is local to this updater process; the shared
# generic updater and the live isolated controller are not modified.
alias.FILES=FILES

class NoFirewallChanges:
    def apply(self,address):pass
    def restore(self,address):pass

class Migration(alias.Migration):
    def __init__(self,stage,root,data,**kw):
        super().__init__(stage,root,data,firewall=NoFirewallChanges(),**kw)
    def record(self,phase,**fields):
        super().record(phase,**fields,firewall_modified=False,certificate_trust_modified=False,settings_written=False)

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--stage',required=True,type=Path);parser.add_argument('--timeout',type=int,default=240)
    args=parser.parse_args()
    if not ctypes.windll.shell32.IsUserAnAdmin():raise PermissionError('Windows UAC approval is required')
    root=Path(os.environ['ProgramFiles'])/'RemmieHost';data=Path(os.environ['ProgramData'])/'RemmieHost'
    sys.path.insert(0,str(root))
    from remmie.host_config import load
    from remmie.tailnet import discover
    from remmie.service_bridge import service_command
    from remmie.winprocess import is_running
    config=load(data/'app.local/settings.local.json')
    node=discover(config['network']['tailscale_executable'],expected=config['network']['tailscale_hostname'])
    def preflight():
        code="from pathlib import Path;from remmie.host_config import load,validate;import remmie.input_policy;validate(load(Path("+repr(str(data/'app.local/settings.local.json'))+")),ready=True)"
        subprocess.run([str(root/'runtime/python.exe'),'-B','-c',code],cwd=root,check=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
    def capture():
        from remmie.service_bridge import DesktopBridge,BridgeCapture
        frame,bounds=BridgeCapture(DesktopBridge(service_command('status')['session']),1,640,360).grab()
        if frame.width<=0 or bounds[2]<=0:raise RuntimeError('No native display capture')
    def probe(node,instance):
        alias.private_alias_health(node,instance,data)
        code=("import json,time;from pathlib import Path;from remmie.host_config import load;d=Path("+repr(str(data))+");"
              "s=json.loads((d/'direct.local/session.local.json').read_text());"
              "assert s.get('instance')=="+repr(instance)+" and time.time()-s.get('updated',0)<5,'Stale input telemetry';"
              "assert s.get('input_policy')==load(d/'app.local/settings.local.json')['input'],'Live input policy mismatch';"
              "assert not s.get('input_policy_error'),'Input policy failed';print('Live input policy confirmed')")
        result=subprocess.run([str(root/'runtime/python.exe'),'-B','-c',code],cwd=root,capture_output=True,text=True,timeout=15,creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:raise RuntimeError('The updated host has not confirmed its live input policy yet')
    Migration(args.stage,root,data,node=node,alive=is_running,broker=lambda:service_command('status'),preflight=preflight,
              probe=probe,capture=capture,local_checks=True,timeout=args.timeout).run()

if __name__=='__main__':main()
