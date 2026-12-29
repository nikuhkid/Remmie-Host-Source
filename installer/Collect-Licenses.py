"""Index packaged notices and read linked media-library build declarations."""
import importlib.metadata as metadata,json,sys
from pathlib import Path

def collect(root):
    root=Path(root).resolve();components=[]
    def add(name,version,license,paths):
        files=[]
        for path in paths:
            path=Path(path).resolve()
            if not path.is_relative_to(root):raise ValueError('Licence path outside the bundle')
            if path.is_file():files.append(path.relative_to(root).as_posix())
        components.append({'name':name,'version':version,'license':license or 'See bundled licence texts','files':sorted(set(files))})
    add('Python runtime','3.12','Python Software Foundation and included notices',[root/'runtime/LICENSE.txt'])
    terms=list((root/'runtime/tcl').glob('*/license.terms'))
    if terms:add('Tcl / Tk','Bundled','See original licence terms',terms)
    for dist in metadata.distributions(path=[str(root/'runtime/Lib/site-packages')]):
        declared=dist.metadata.get('License-Expression') or dist.metadata.get('License') or 'See bundled licence texts'
        # Metadata can contain the complete licence; keep it intact in the index.
        files=[]
        for item in dist.files or []:
            value=str(item).replace('\\','/');name=Path(value).name.lower()
            if '.dist-info/' in value and ('/licenses/' in value or name.startswith(('license','licence','copying','notice'))):
                path=Path(dist.locate_file(item)).resolve()
                if path.is_file():files.append(path)
        add(dist.metadata.get('Name','Python package'),dist.version,declared,files)
    add('Caddy','Bundled','See Caddy licence',[root/'installer/Caddy-LICENSE.txt'])
    add('NSIS installer build tools','Bundled','See NSIS and included component licences',[root/'installer/NSIS-LICENSE.txt'])
    relay=root/'relay-notices/modules.json'
    if relay.is_file():
        for item in json.loads(relay.read_text('utf-8-sig')):
            add(item.get('path',item.get('module','Relay dependency')),item.get('version','Bundled'),'See original module notices',
                [root/'relay-notices'/name for name in item['notices']])
    for name in ('LICENSE','LICENSE.txt','LICENSE.md'):
        if (root/name).is_file():add('Remmie Host',(root/'VERSION').read_text().strip(),'See project licence',[root/name]);break
    target=root/'component-licenses';target.mkdir(exist_ok=True)
    from av._core import library_meta
    media=target/'media-build.txt'
    media.write_text('Linked FFmpeg libraries: original compiled version, licence and configuration declarations\n\n'+json.dumps(library_meta,indent=2)+'\n','utf-8')
    for name,value in library_meta.items():
        add('FFmpeg / '+name,'.'.join(map(str,value['version'])),value['license'],
            [media,root/'installer/FFmpeg-COPYING.LGPLv3.txt',root/'installer/FFmpeg-COPYING.GPLv3.txt'])
    result={'format':1,'components':sorted(components,key=lambda c:c['name'].lower())}
    (target/'index.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    return {'components':len(components),'licenceFiles':len({p for c in components for p in c['files']}),
            'withoutSeparateText':[c['name'] for c in components if not c['files']]}

if __name__=='__main__':print(json.dumps(collect(Path(sys.argv[1]))))
