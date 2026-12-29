"""Audit the actual release bundle, including every byte in its manifest."""
import argparse,hashlib,json,re,subprocess,sys
from pathlib import Path
parser=argparse.ArgumentParser();parser.add_argument('--bundle',required=True,type=Path)
parser.add_argument('--output',required=True,type=Path);parser.add_argument('--installed',type=Path)
parser.add_argument('--viewer-fallback',type=Path)
args=parser.parse_args();root=args.bundle.resolve();source=Path(__file__).resolve().parents[1]
read=lambda p:json.loads(p.read_text('utf-8-sig'))
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
manifest=read(root/'bundle-manifest.json');seen=set()
for entry in manifest['files']:
    name=entry['path'].replace('\\','/');path=(root/name).resolve()
    assert path.is_relative_to(root) and name.casefold() not in seen,name
    seen.add(name.casefold());assert path.stat().st_size==entry['bytes'] and sha(path)==entry['sha256'],name
for path in root.rglob('*'):
    if not path.is_file():continue
    name=path.relative_to(root).as_posix()
    assert name=='bundle-manifest.json' or name.casefold() in seen,('Unmanifested file',name)
    assert not re.search(r'(?i)(^|/)[^/]*\.local(?:[/.]|$)|\.(?:pfx|p12|key|dpapi)$',name),name
    if path.stat().st_size<4_000_000 and path.suffix.lower() in ('.py','.json','.pem','.txt','.ps1','.html','.js'):
        assert not re.search(rb'(?m)^-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----\r?$',path.read_bytes()),name
for forbidden in ('service.json','installation.json','app.local','direct.local','recovery.local'):
    assert not (root/forbidden).exists(),forbidden
modules=list((source/'remmie').glob('*.py'))
for path in modules:
    actual=(root/'remmie'/path.name).read_bytes().replace(b'\r\n',b'\n')
    assert actual==path.read_bytes().replace(b'\r\n',b'\n'),path.name
    if args.installed:assert actual==(args.installed/'remmie'/path.name).read_bytes().replace(b'\r\n',b'\n'),path.name
sys.path.insert(0,str(source))
from build_viewer import render
for name in ('app.js','index.html','style.css'):
    expected=(source/'viewer'/name).read_bytes()
    if name=='app.js':
        expected=render(expected,args.viewer_fallback)
    assert (root/'viewer'/name).read_bytes()==expected,name
release=read(root/'release.json');metadata=read(root/'runtime-update.json')
expected_version=(source/'VERSION').read_text().strip()
assert release['version']==expected_version and release['sourceDirty'] is False
assert metadata['baseInstaller']==expected_version and metadata['configurationIncluded'] is False and metadata['freshInstallSharing'] is False
assert metadata['requiresPasswordBeforeStart'] is True and metadata['lanHttpsWithoutDns'] is True
assert metadata['profileFallbackTest']['routes']['office']==['vp9']
assert metadata['profileFallbackTest']['automaticBandwidthBudget'] is True
assert metadata['localRelayEnabled'] is True
notices=read(root/'relay-notices/modules.json');assert len(notices)>0 and all(m['notices'] for m in notices)
for module in notices:
    for path in module['notices']:assert (root/'relay-notices'/path).is_file()
code="import sys,json,importlib.metadata as m; print(json.dumps({'prefix':sys.prefix,'packages':{p.metadata['Name']:p.version for p in m.distributions()}}))"
runtime=json.loads(subprocess.check_output([str(root/'runtime/python.exe'),'-I','-B','-c',code],cwd=root,text=True))
assert Path(runtime['prefix']).resolve()==(root/'runtime').resolve()
for line in (root/'requirements.txt').read_text().splitlines():
    if not line.strip() or line.lstrip().startswith('#'):continue
    name,version=line.strip().split('==');assert runtime['packages'][name]==version,name
report={'passed':True,'filesVerified':len(seen),'sourceModulesVerified':len(modules),
    'matchesCurrentInstalledPython':bool(args.installed),'neutralBundledViewerMatches':args.viewer_fallback is None,
    'configuredViewerMatches':args.viewer_fallback is not None,
    'localConfigurationOrPrivateKeyFiles':False,'sourceCommit':release['sourceCommit'],
    'releaseVersion':release['version'],'runtimeSelfContained':True,'pinnedPackages':runtime['packages'],
    'relayDependencyModules':len(notices),'relayNotices':sum(len(m['notices']) for m in notices),
    'runtimeMetadataCurrent':True,'bundleManifestSHA256':sha(root/'bundle-manifest.json')}
args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps({k:report[k] for k in ('passed','filesVerified','sourceModulesVerified','matchesCurrentInstalledPython','runtimeSelfContained','relayDependencyModules')}))
