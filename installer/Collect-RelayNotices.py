"""Copy dependency root licences/notices and a path-free version inventory."""
import argparse,hashlib,json,shutil
from pathlib import Path
parser=argparse.ArgumentParser();parser.add_argument('--modules',required=True,type=Path)
parser.add_argument('--build-info',required=True,type=Path)
parser.add_argument('--output',required=True,type=Path);parser.add_argument('--goroot',required=True,type=Path)
args=parser.parse_args();decoder=json.JSONDecoder();raw=args.modules.read_text('utf-8-sig');modules=[]
while raw.strip():
    item,end=decoder.raw_decode(raw.lstrip());raw=raw.lstrip()[end:];modules.append(item)
args.output.mkdir(parents=True,exist_ok=True);inventory=[]
used={parts[1] for line in args.build_info.read_text('utf-8-sig').splitlines()
      if len(parts:=line.strip().split('\t'))>=3 and parts[0]=='dep'}
for module in modules:
    if module.get('Main') or module['Path'] not in used:continue
    directory=Path(module['Dir']) if module.get('Dir') else None
    names=[]
    if directory:
        for source in directory.iterdir():
            if source.is_file() and source.name.upper().startswith(('LICENSE','LICENCE','NOTICE','COPYING')):
                sub=hashlib.sha256((module['Path']+'@'+module.get('Version','')).encode()).hexdigest()[:16]
                destination=args.output/sub/source.name;destination.parent.mkdir(exist_ok=True)
                shutil.copy2(source,destination);names.append(destination.relative_to(args.output).as_posix())
    inventory.append({'module':module['Path'],'version':module.get('Version'),'sum':module.get('Sum'),'notices':names})
shutil.copy2(args.goroot/'LICENSE',args.output/'Go-LICENSE.txt')
(args.output/'modules.json').write_text(json.dumps(inventory,indent=2)+'\n',encoding='utf-8')
missing=[m['module'] for m in inventory if not m['notices']]
print(json.dumps({'modules':len(inventory),'notices':sum(len(m['notices']) for m in inventory),'missingRootNotices':missing}))
if set(m['module'] for m in inventory)!=used or missing:raise RuntimeError('Relay dependency notices need review before packaging')
