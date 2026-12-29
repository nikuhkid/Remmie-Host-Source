"""Run after administrator setup, in the original user's unelevated context."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .host_config import load,save
from .supervisor import read_json,write_json


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--previous',required=True,type=Path)
    parser.add_argument('--installed',required=True,type=Path);parser.add_argument('--data',required=True,type=Path)
    args=parser.parse_args()
    previous=args.previous.resolve();installed=args.installed.resolve();data=args.data.resolve()
    # Control must run from the previous checkout to preserve its correct project/state.
    config=load(previous/'app.local/settings.local.json')
    should_share=read_json(previous/'app.local/desired.local.json').get('sharing',False)
    config['network']['caddy']=str(installed/'caddy.exe')
    save(data/'app.local/settings.local.json',config)
    script="from pathlib import Path;from remmie.host_control import Control;Control(Path.cwd()).stop()"
    subprocess.run([sys.executable,'-B','-c',script],cwd=previous,check=True,timeout=45)
    try:
        certificates=previous/'direct.local/certificates'
        if certificates.is_dir():shutil.copytree(certificates,data/'direct.local/certificates',dirs_exist_ok=True)
        from .service_bridge import service_command
        if not should_share:
            service_command('stop')
            write_json(data/'installation.local.json',{'phase':'installed-stopped'})
            return
        service_command('start')
        deadline=time.monotonic()+180
        while time.monotonic()<deadline:
            status=read_json(data/'recovery.local/status.local.json')
            if status.get('phase')=='running' and status.get('ready'):
                write_json(data/'installation.local.json',{'phase':'ready','instance':status['instance']})
                return
            time.sleep(1)
        raise RuntimeError('Installed host did not become ready')
    except Exception:
        from .service_bridge import service_command
        service_command('stop')
        deadline=time.monotonic()+45
        while service_command('status')['host_alive']:
            if time.monotonic()>deadline:raise RuntimeError('Installed controller did not stop; refusing overlapping rollback')
            time.sleep(.5)
        script="from pathlib import Path;from remmie.host_control import Control;Control(Path.cwd()).start()"
        subprocess.run([sys.executable,'-B','-c',script],cwd=previous,check=True,timeout=30)
        raise


if __name__=='__main__':main()
