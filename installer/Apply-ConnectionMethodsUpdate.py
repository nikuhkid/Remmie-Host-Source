"""Refuse a stale prepared update, then use the existing guarded runtime updater."""
import argparse
import importlib.util
import os
from pathlib import Path

spec=importlib.util.spec_from_file_location('connection_runtime_update',Path(__file__).with_name('Apply-RuntimeUpdate.py'))
runtime=importlib.util.module_from_spec(spec);spec.loader.exec_module(runtime)


def validate_baselines(stage,root):
    entries=runtime.read(Path(stage)/'update-manifest.json')['files']
    for entry in entries:
        if 'expectedInstalledSHA256' not in entry:raise ValueError('Missing prepared baseline hash')
        name=entry['path']
        if not runtime.allowed(name):raise ValueError('Disallowed update target')
        path=runtime.target(Path(root),name)
        expected=entry['expectedInstalledSHA256']
        if expected is None:
            if path.exists():raise ValueError('A newly prepared module now exists; rebuild the update')
        elif not path.is_file() or runtime.sha(path)!=expected:
            raise ValueError('The installed baseline changed; rebuild the update before applying it')


if __name__=='__main__':
    parser=argparse.ArgumentParser(add_help=False);parser.add_argument('--stage',required=True,type=Path)
    args,_=parser.parse_known_args()
    validate_baselines(args.stage,Path(os.environ['ProgramFiles'])/'RemmieHost')
    runtime.main()
