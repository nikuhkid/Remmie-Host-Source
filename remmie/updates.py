"""Private release checks. Installation credentials are not GitHub credentials."""
import base64
import hashlib
import json
import os
import re
import ssl
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.exceptions import InvalidSignature

PRODUCT='RemmieHost'
MAX_MANIFEST=65536
MAX_PACKAGE=512*1024*1024
PACKAGE_NAME=re.compile(r'Remmie-Host-[0-9]+\.[0-9]+\.[0-9]+-windows-x64-setup\.exe\Z')


class UpdateError(ValueError):pass


def read(path):return json.loads(Path(path).read_text('utf-8-sig'))


def local_file(path):
    path=Path(path)
    if not path.is_absolute() or (os.name=='nt' and not re.fullmatch(r'[A-Za-z]:',path.drive)):
        raise UpdateError('Update files must be on a local disk')
    current=Path(path.anchor)
    for part in path.parts[1:]:
        current=current/part;info=current.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&0x400:
            raise UpdateError('Update files cannot use reparse points or symbolic links')
    if not stat.S_ISREG(path.lstat().st_mode):raise UpdateError('Expected a regular update file')
    return path


def origin(value):
    try:parsed=urllib.parse.urlsplit(value);port=parsed.port
    except ValueError:raise UpdateError('Invalid update service address') from None
    if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.path not in ('','/') or parsed.query or parsed.fragment or port not in (None,443):
        raise UpdateError('The update service must use a plain HTTPS origin')
    return 'https://'+parsed.netloc


def channel(project):
    path=Path(project)/'update-channel.json'
    if not path.is_file():raise UpdateError('Updates are not configured for this installation. Ask the publisher for an update-enabled installer.')
    try:
        value=read(path)
        if set(value)!={'format','origin','credential','public_key'} or value['format']!=1:raise ValueError()
        value['origin']=origin(value['origin'])
        if not isinstance(value['credential'],str) or not re.fullmatch(r'[A-Za-z0-9_-]{43,128}',value['credential']):raise ValueError()
        Ed25519PublicKey.from_public_bytes(base64.b64decode(value['public_key'],validate=True))
        return value
    except (ValueError,TypeError,KeyError):raise UpdateError('The installed update channel is invalid. Ask the publisher for a repaired installer.') from None


def build(project):
    path=Path(project)/'update-build.json'
    if not path.is_file():return {'sequence':0,'display_version':(Path(project)/'VERSION').read_text('utf-8').strip()}
    value=read(path)
    if set(value)!={'format','sequence','display_version'} or value['format']!=1 or type(value['sequence']) is not int or not 1<=value['sequence']<2**53 or not isinstance(value['display_version'],str) or len(value['display_version'])>100:
        raise UpdateError('The installed update build information is invalid')
    return value


def manifest(envelope,public_key):
    try:
        if not isinstance(envelope,dict) or set(envelope)!={'payload','signature'}:raise ValueError()
        raw=base64.b64decode(envelope['payload'],validate=True)
        if len(raw)>MAX_MANIFEST:raise ValueError()
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key,validate=True)).verify(base64.b64decode(envelope['signature'],validate=True),raw)
        value=json.loads(raw)
        fields={'format','product','platform','version','sequence','notes','asset_id','filename','bytes','sha256'}
        if not isinstance(value,dict) or set(value)!=fields or value['format']!=1 or value['product']!=PRODUCT or value['platform']!='windows-x64':raise ValueError()
        if not isinstance(value['version'],str) or not re.fullmatch(r'\d+\.\d+\.\d+',value['version']):raise ValueError()
        if any(type(value[k]) is not int or not 1<=value[k]<2**53 for k in ('sequence','asset_id','bytes')):raise ValueError()
        if value['bytes']>MAX_PACKAGE or not isinstance(value['sha256'],str) or not re.fullmatch(r'[0-9a-f]{64}',value['sha256']):raise ValueError()
        if not isinstance(value['filename'],str) or not PACKAGE_NAME.fullmatch(value['filename']):raise ValueError()
        if value['filename']!=f"Remmie-Host-{value['version']}-windows-x64-setup.exe":raise ValueError()
        if not isinstance(value['notes'],str) or len(value['notes'])>8000:raise ValueError()
        return value
    except (ValueError,TypeError,KeyError,InvalidSignature):raise UpdateError('The update metadata could not be verified. No update was accepted.') from None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,request,fp,code,msg,headers,newurl):
        raise UpdateError('The update service returned an unexpected redirect')


def open_request(config,path,timeout=20):
    if not re.fullmatch(r'/v1/(?:latest|package/[1-9][0-9]*)',path):raise UpdateError('Invalid update request')
    request=urllib.request.Request(config['origin']+path,headers={
        'Authorization':'Bearer '+config['credential'],'User-Agent':'RemmieHost-Updater/1',
        'Accept':'application/json' if path.endswith('latest') else 'application/octet-stream'})
    opener=urllib.request.build_opener(NoRedirect(),urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    try:return opener.open(request,timeout=timeout)
    except urllib.error.HTTPError as error:
        if error.code in (401,403):raise UpdateError('Update access was not accepted. Ask the publisher for a replacement installer.') from None
        if error.code==429:raise UpdateError('The update service is busy. Try again later.') from None
        raise UpdateError('The update service is temporarily unavailable. Try again later.') from None
    except (OSError,urllib.error.URLError):raise UpdateError('Could not reach the update service. Check the connection and try again.') from None


def check(project,*,request=open_request):
    config=channel(project);current=build(project)
    with request(config,'/v1/latest') as response:
        if response.status==204:return {'available':False,'current':current,'checked':time.time(),'empty_channel':True}
        if response.status!=200:raise UpdateError('Unexpected update response')
        raw=response.read(MAX_MANIFEST+1)
    if len(raw)>MAX_MANIFEST:raise UpdateError('The update response was too large')
    try:envelope=json.loads(raw)
    except ValueError:raise UpdateError('The update response was invalid') from None
    value=manifest(envelope,config['public_key'])
    return {'available':value['sequence']>current['sequence'],'current':current,'release':value,
            'envelope':envelope,'checked':time.time()}


def download(project,result,cache,*,cancel=None,progress=None,request=open_request):
    config=channel(project);value=manifest(result['envelope'],config['public_key'])
    if value['sequence']<=build(project)['sequence']:raise UpdateError('This update is not newer than the installed build')
    cache=Path(cache);cache.mkdir(parents=True,exist_ok=True)
    destination=cache/value['filename']
    descriptor,temporary=tempfile.mkstemp(prefix='download-',suffix='.partial',dir=cache)
    digest=hashlib.sha256();received=0
    try:
        with os.fdopen(descriptor,'wb') as output,request(config,'/v1/package/'+str(value['asset_id'])) as response:
            if response.status!=200:raise UpdateError('Unexpected package response')
            while True:
                if cancel and cancel.is_set():raise InterruptedError('Update download cancelled')
                block=response.read(128*1024)
                if not block:break
                received+=len(block)
                if received>value['bytes']:raise UpdateError('The downloaded update exceeded its signed size')
                output.write(block);digest.update(block)
                if progress:progress(received,value['bytes'])
        if received!=value['bytes'] or digest.hexdigest()!=value['sha256']:raise UpdateError('The downloaded update failed its integrity check')
        Path(temporary).replace(destination)
        return destination
    finally:Path(temporary).unlink(missing_ok=True)


def prepare_install(project,request_file,staging):
    """Called elevated from the protected installed helper; never execute request code."""
    config=channel(project);current=build(project)
    request_file=local_file(request_file)
    with request_file.open('rb') as input_file:raw=input_file.read(MAX_MANIFEST*2+1)
    if len(raw)>MAX_MANIFEST*2:raise UpdateError('Invalid installation request')
    request=json.loads(raw)
    if set(request)!={'envelope','package'}:raise UpdateError('Invalid installation request')
    value=manifest(request['envelope'],config['public_key'])
    if value['sequence']<=current['sequence']:raise UpdateError('Refusing to install an older or equal build')
    source=local_file(request['package'])
    if source.stat().st_size!=value['bytes']:raise UpdateError('The verified package is missing or changed')
    staging=Path(staging);staging.mkdir(parents=True,exist_ok=True)
    destination=staging/value['filename']
    # The elevated caller chooses an administrator-protected staging root.
    digest=hashlib.sha256();received=0
    with source.open('rb') as input_file,destination.open('xb') as output:
        while block:=input_file.read(128*1024):
            received+=len(block)
            if received>value['bytes']:raise UpdateError('The package changed while staging')
            output.write(block);digest.update(block)
    if received!=value['bytes'] or digest.hexdigest()!=value['sha256']:
        destination.unlink(missing_ok=True);raise UpdateError('The elevated package check failed')
    return destination


def launch_install(project,result,package,cache):
    project=Path(project)
    if not (project/'installed.marker').is_file():raise UpdateError('Install updates from the installed Remmie Host app')
    config=channel(project);value=manifest(result['envelope'],config['public_key'])
    if value['sequence']<=build(project)['sequence']:raise UpdateError('The installed build has already reached this update')
    cache=Path(cache);cache.mkdir(parents=True,exist_ok=True)
    descriptor,request_path=tempfile.mkstemp(prefix='install-',suffix='.json',dir=cache)
    with os.fdopen(descriptor,'w',encoding='utf-8') as output:json.dump({'envelope':result['envelope'],'package':str(Path(package).resolve())},output)
    # Only a fixed, protected installed script is elevated. No command text is
    # taken from the update manifest, HTTP response or request file.
    script=project/'installer/Install-ApprovedUpdate.ps1'
    if not script.is_file():raise UpdateError('The installed update helper is missing; repair the installation')
    import ctypes
    from ctypes import wintypes
    arguments=subprocess.list2cmdline(['-NoProfile','-ExecutionPolicy','Bypass','-File',str(script),'-RequestFile',request_path])
    execute=ctypes.windll.shell32.ShellExecuteW
    execute.argtypes=[wintypes.HWND,wintypes.LPCWSTR,wintypes.LPCWSTR,wintypes.LPCWSTR,wintypes.LPCWSTR,ctypes.c_int]
    execute.restype=ctypes.c_void_p
    result=execute(None,'runas',str(Path(os.environ['WINDIR'])/'System32/WindowsPowerShell/v1.0/powershell.exe'),arguments,str(Path(os.environ['WINDIR'])/'System32'),0) or 0
    if result<=32:raise UpdateError('Installation was not started. Windows UAC may have been cancelled.')


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--prepare-install',type=Path,required=True)
    parser.add_argument('--staging',type=Path,required=True)
    args=parser.parse_args()
    import ctypes
    if not ctypes.windll.shell32.IsUserAnAdmin():raise PermissionError('Administrator approval is required')
    project=Path(__file__).resolve().parent.parent
    print(prepare_install(project,args.prepare_install,args.staging))
