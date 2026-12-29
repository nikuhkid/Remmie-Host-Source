"""Publisher tools. Never place the publisher's DPAPI files in an installation."""
import argparse
import base64
import ctypes
import hashlib
import json
import os
import secrets
import sys
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from remmie.updates import MAX_PACKAGE,PACKAGE_NAME,manifest,origin


def dpapi(raw,protect):
    from ctypes import wintypes as W
    class Blob(ctypes.Structure):_fields_=[('size',W.DWORD),('data',ctypes.POINTER(ctypes.c_ubyte))]
    buffer=ctypes.create_string_buffer(raw);input_value=Blob(len(raw),ctypes.cast(buffer,ctypes.POINTER(ctypes.c_ubyte)));output=Blob()
    crypto=ctypes.WinDLL('crypt32',use_last_error=True);kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.LocalFree.argtypes=[ctypes.c_void_p];kernel.LocalFree.restype=ctypes.c_void_p
    if protect:
        function=crypto.CryptProtectData
        function.argtypes=[ctypes.POINTER(Blob),W.LPCWSTR,ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.c_void_p,W.DWORD,ctypes.POINTER(Blob)]
        ok=function(ctypes.byref(input_value),'Remmie update publisher',None,None,None,1,ctypes.byref(output))
    else:
        function=crypto.CryptUnprotectData
        function.argtypes=[ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.c_void_p,W.DWORD,ctypes.POINTER(Blob)]
        ok=function(ctypes.byref(input_value),None,None,None,None,1,ctypes.byref(output))
    if not ok:raise OSError(ctypes.get_last_error(),'Could not access the local publisher key')
    try:return ctypes.string_at(output.data,output.size)
    finally:kernel.LocalFree(output.data)


def write(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x',encoding='utf-8') as output:json.dump(value,output,indent=2);output.write('\n')


def initialize(folder,service_origin):
    folder=Path(folder)
    if folder.exists():raise ValueError('Refusing to overwrite publisher material')
    service_origin=origin(service_origin);folder.mkdir(parents=True)
    key=Ed25519PrivateKey.generate();credential=secrets.token_urlsafe(32)
    (folder/'signing-key.dpapi').write_bytes(dpapi(key.private_bytes_raw(),True))
    (folder/'application-key.dpapi').write_bytes(dpapi(credential.encode(),True))
    public=base64.b64encode(key.public_key().public_bytes_raw()).decode()
    write(folder/'publisher.json',{'format':1,'origin':service_origin,'public_key':public,
          'application_key_sha256':hashlib.sha256(credential.encode()).hexdigest()})


def export_channel(folder,destination):
    folder=Path(folder);values=json.loads((folder/'publisher.json').read_text('utf-8'))
    write(destination,{'format':1,'origin':values['origin'],'public_key':values['public_key'],
          'credential':dpapi((folder/'application-key.dpapi').read_bytes(),False).decode()})


def sign_release(folder,setup,version,sequence,asset_id,notes,destination):
    folder=Path(folder);setup=Path(setup)
    if not PACKAGE_NAME.fullmatch(setup.name) or setup.name!=f'Remmie-Host-{version}-windows-x64-setup.exe' or not 1<=setup.stat().st_size<=MAX_PACKAGE:
        raise ValueError('Choose the exact bounded Windows installer for this version')
    with setup.open('rb') as input_file:digest=hashlib.file_digest(input_file,'sha256').hexdigest()
    value={'format':1,'product':'RemmieHost','platform':'windows-x64','version':version,'sequence':sequence,
           'notes':notes,'asset_id':asset_id,'filename':setup.name,'bytes':setup.stat().st_size,
           'sha256':digest}
    key=Ed25519PrivateKey.from_private_bytes(dpapi((folder/'signing-key.dpapi').read_bytes(),False))
    raw=json.dumps(value,separators=(',',':'),sort_keys=True).encode()
    envelope={'payload':base64.b64encode(raw).decode(),'signature':base64.b64encode(key.sign(raw)).decode()}
    manifest(envelope,base64.b64encode(key.public_key().public_bytes_raw()).decode())
    write(destination,envelope)


def main():
    parser=argparse.ArgumentParser(description=__doc__);commands=parser.add_subparsers(dest='operation',required=True)
    init=commands.add_parser('init');init.add_argument('--publisher',type=Path,required=True);init.add_argument('--origin',required=True)
    channel=commands.add_parser('channel');channel.add_argument('--publisher',type=Path,required=True);channel.add_argument('--output',type=Path,required=True)
    sign=commands.add_parser('sign');sign.add_argument('--publisher',type=Path,required=True);sign.add_argument('--setup',type=Path,required=True)
    sign.add_argument('--version',required=True);sign.add_argument('--sequence',type=int,required=True);sign.add_argument('--asset-id',type=int,required=True)
    sign.add_argument('--notes',type=Path,required=True);sign.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.operation=='init':initialize(args.publisher,args.origin)
    elif args.operation=='channel':export_channel(args.publisher,args.output)
    else:sign_release(args.publisher,args.setup,args.version,args.sequence,args.asset_id,args.notes.read_text('utf-8'),args.output)
    print(json.dumps({'operation':args.operation,'complete':True,'credentialsPrinted':False}))


if __name__=='__main__':main()
