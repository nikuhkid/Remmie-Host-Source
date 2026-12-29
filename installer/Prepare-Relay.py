"""Generate new relay configuration and pairing files without modifying Remmie."""
import argparse
import json
import os
from pathlib import Path
import secrets
from urllib.parse import urlsplit


def prepare(directory, origin, tls, tcp, username, credential):
    parsed=urlsplit(origin)
    if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ('','/'):
        raise ValueError('A public HTTPS origin is required')
    directory=Path(directory)
    if directory.exists():raise FileExistsError('Choose a new directory; existing configuration will not be overwritten')
    from remmie.connection_methods import turn_servers
    servers=[dict(urls=[tls,tcp],username=username,credential=credential)]
    if not turn_servers(servers,'tls') or not turn_servers(servers,'tcp'):
        raise ValueError('Both TURN/TLS and TURN/TCP URLs with transport=tcp and credentials are required')
    directory.mkdir(parents=True,mode=0o700)
    room,host_key,viewer_key=(secrets.token_urlsafe(24),secrets.token_urlsafe(32),secrets.token_urlsafe(32))
    url=origin.rstrip('/')+'/api/relay/'+room+'/'
    config=dict(room=room,host_key=host_key,viewer_key=viewer_key,viewer_origins=['https://nikuhkid.github.io'],
                ice_servers=servers)
    outputs={'relay-server.local.json':json.dumps(config,indent=2)+'\n',
             'relay.local.json':json.dumps(dict(enabled=True,url=url,host_key=host_key),indent=2)+'\n',
             'viewer-relay-link.local.txt':url+'#'+viewer_key+'\n'}
    for name,content in outputs.items():
        path=directory/name
        with path.open('x',encoding='utf-8') as stream:stream.write(content)
        if os.name!='nt':path.chmod(0o600)
    return list(outputs)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory',required=True,type=Path);parser.add_argument('--origin',required=True)
    parser.add_argument('--turn-tls',required=True);parser.add_argument('--turn-tcp',required=True)
    parser.add_argument('--turn-username',required=True);parser.add_argument('--turn-credential-file',required=True,type=Path)
    args=parser.parse_args()
    import sys
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    prepare(args.directory,args.origin,args.turn_tls,args.turn_tcp,args.turn_username,args.turn_credential_file.read_text().strip())
    print('Generated private relay configuration and pairing files. No installed files were changed.')
