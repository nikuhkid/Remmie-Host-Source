"""Exact GUI-only setup update; never starts or restarts sharing."""
import argparse
import ctypes
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

spec=importlib.util.spec_from_file_location('first_launch_gui_guard',Path(__file__).with_name('Apply-HostUxUpdate.py'))
gui=importlib.util.module_from_spec(spec);spec.loader.exec_module(gui)
FILES=frozenset(('remmie/host_app.py','remmie/host_setup.py','remmie/setup_ui.py','runtime-update.json'))
# Narrow this process's existing GUI transaction to this exact feature.
gui.FILES=FILES
apply=gui.apply


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--stage',required=True,type=Path)
    args=parser.parse_args()
    if not ctypes.windll.shell32.IsUserAnAdmin():raise PermissionError('Windows UAC approval required')
    root=Path(os.environ['ProgramFiles'])/'RemmieHost';data=Path(os.environ['ProgramData'])/'RemmieHost'
    sys.path.insert(0,str(root))
    from remmie.winprocess import is_running
    def preflight():
        code=("import remmie.host_app,remmie.host_setup,remmie.setup_ui;"
              "from pathlib import Path;from remmie.host_config import load;"
              "load(Path("+repr(str(data/'app.local/settings.local.json'))+"));print('First-launch imports and configuration passed')")
        subprocess.run([str(root/'runtime/python.exe'),'-B','-c',code],cwd=root,check=True,timeout=20,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    apply(args.stage,root,data,alive=is_running,preflight=preflight)


if __name__=='__main__':main()
