"""Owned loopback HTTPS feed serving the exact signed candidate installer."""
import ipaddress,json,os,ssl,sys,time,threading,uuid,urllib.request
from datetime import datetime,timedelta,timezone
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from cryptography import x509
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
assert os.environ.get('USERNAME')=='WDAGUtilityAccount' and Path('C:/RemmieTests/sandbox-only.marker').is_file()
root=Path('C:/Program Files/RemmieHost');fixture=Path('C:/RemmieUpdateFixture');fixture.mkdir(exist_ok=True)
config=json.loads((root/'update-channel.json').read_text('utf-8-sig'))
envelope=Path('C:/RemmieTests/major-update-envelope.json').read_bytes()
value=json.loads(__import__('base64').b64decode(json.loads(envelope)['payload']))
package=Path('C:/RemmiePackage')/value['filename']
assert package.stat().st_size==value['bytes']
key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'Remmie fixture '+uuid.uuid4().hex)])
now=datetime.now(timezone.utc)
cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
      .not_valid_before(now-timedelta(minutes=1)).not_valid_after(now+timedelta(days=1))
      .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]),critical=False)
      .add_extension(x509.BasicConstraints(ca=True,path_length=None),critical=True).sign(key,hashes.SHA256()))
(fixture/'tls.key').write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
(fixture/'tls.pem').write_bytes(cert.public_bytes(serialization.Encoding.PEM));(fixture/'tls.cer').write_bytes(cert.public_bytes(serialization.Encoding.DER))
import subprocess
subprocess.run(['certutil.exe','-addstore','-f','Root',str(fixture/'tls.cer')],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_GET(self):
        if self.headers.get('Authorization')!='Bearer '+config['credential']:self.send_error(403);return
        with (Path('C:/RemmieTests')/'upgrade-http-requests.jsonl').open('a') as log:log.write(json.dumps({'path':self.path,'at':time.time()})+'\n')
        if self.path=='/v1/latest':
            self.send_response(200);self.send_header('Content-Length',str(len(envelope)));self.end_headers();self.wfile.write(envelope)
        elif self.path=='/v1/package/'+str(value['asset_id']):
            self.send_response(200);self.send_header('Content-Length',str(value['bytes']));self.end_headers()
            with package.open('rb') as stream:
                while block:=stream.read(128*1024):self.wfile.write(block)
        else:self.send_error(404)
server=ThreadingHTTPServer(('127.0.0.1',443),Handler)
context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(fixture/'tls.pem',fixture/'tls.key');server.socket=context.wrap_socket(server.socket,server_side=True)
threading.Thread(target=server.serve_forever,daemon=True).start()
request=urllib.request.Request('https://127.0.0.1/v1/latest',headers={'Authorization':'Bearer '+config['credential']})
with urllib.request.urlopen(request,timeout=10) as response:assert response.status==200 and response.read()==envelope
Path('C:/RemmieTests/upgrade-server-ready.marker').write_text('Default Windows/Python trust verified; original publisher key and installer credential preserved')
threading.Event().wait()
