import base64
import copy
import hashlib
import io
import json
import os
import tempfile
import threading
import unittest
import ssl
import ipaddress
from datetime import datetime,timedelta,timezone
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography import x509
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from remmie import updates


class Response(io.BytesIO):
    def __init__(self,data=b'',status=200):super().__init__(data);self.status=status


class UpdateFixture:
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.key=Ed25519PrivateKey.generate();self.public=base64.b64encode(self.key.public_key().public_bytes_raw()).decode()
        self.package=b'MZ' + b'owned test package'*4096
        self.value={'format':1,'product':'RemmieHost','platform':'windows-x64','version':'0.4.2','sequence':200,
            'notes':'Owned test release','asset_id':123,'filename':'Remmie-Host-0.4.2-windows-x64-setup.exe',
            'bytes':len(self.package),'sha256':hashlib.sha256(self.package).hexdigest()}
        (self.root/'VERSION').write_text('0.4.1')
        (self.root/'update-build.json').write_text(json.dumps({'format':1,'sequence':100,'display_version':'Test current build'}))
        (self.root/'update-channel.json').write_text(json.dumps({'format':1,'origin':'https://updates.example.test','credential':'a'*43,'public_key':self.public}))

    def tearDown(self):self.temp.cleanup()

    def envelope(self,value=None):
        raw=json.dumps(value or self.value,separators=(',',':')).encode()
        return {'payload':base64.b64encode(raw).decode(),'signature':base64.b64encode(self.key.sign(raw)).decode()}

    def request(self,config,path):
        self.assertNotIn('github',config['credential'])
        return Response(json.dumps(self.envelope()).encode() if path=='/v1/latest' else self.package)

class UpdateTests(UpdateFixture,unittest.TestCase):
    def test_check_newer_equal_and_older_builds(self):
        self.assertTrue(updates.check(self.root,request=self.request)['available'])
        for sequence in (100,99):
            self.value['sequence']=sequence
            self.assertFalse(updates.check(self.root,request=self.request)['available'])

    def test_local_runtime_build_prevents_old_installer_downgrade(self):
        self.value['sequence']=2026113001
        (self.root/'update-build.json').write_text(json.dumps({'format':1,'sequence':2026120201,'display_version':'Development build'}))
        result=updates.check(self.root,request=self.request)
        self.assertFalse(result['available'])
        with self.assertRaises(updates.UpdateError):updates.download(self.root,result,self.root/'cache',request=self.request)

    def test_unconfigured_and_invalid_channel_are_explicit_without_auth_prompts(self):
        (self.root/'update-channel.json').unlink()
        with self.assertRaisesRegex(updates.UpdateError,'not configured'):updates.check(self.root)
        for target in ('http://updates.example.test','https://user:password@updates.example.test','https://updates.example.test/private?key=secret'):
            with self.assertRaises(updates.UpdateError):updates.origin(target)

    def test_bad_signature_tampering_and_wrong_key_rejected(self):
        envelope=self.envelope();value=copy.deepcopy(self.value);value['notes']='tampered'
        envelope['payload']=base64.b64encode(json.dumps(value).encode()).decode()
        with self.assertRaises(updates.UpdateError):updates.manifest(envelope,self.public)
        other=Ed25519PrivateKey.generate().public_key().public_bytes_raw()
        with self.assertRaises(updates.UpdateError):updates.manifest(self.envelope(),base64.b64encode(other).decode())

    def test_signed_metadata_still_requires_exact_safe_product_and_package(self):
        for field,value in (('product','OtherProduct'),('platform','linux'),('filename','../setup.exe'),('bytes',updates.MAX_PACKAGE+1),('asset_id',True),('sha256','not a hash'),('version','0.4.2; command')):
            item={**self.value,field:value}
            with self.subTest(field=field),self.assertRaises(updates.UpdateError):updates.manifest(self.envelope(item),self.public)

    def test_missing_release_and_oversized_response(self):
        result=updates.check(self.root,request=lambda *args:Response(status=204))
        self.assertTrue(result['empty_channel']);self.assertFalse(result['available'])
        with self.assertRaises(updates.UpdateError):updates.check(self.root,request=lambda *args:Response(b'x'*(updates.MAX_MANIFEST+1)))

    def test_download_is_bounded_verified_and_never_installs(self):
        result=updates.check(self.root,request=self.request);progress=[]
        path=updates.download(self.root,result,self.root/'cache',request=self.request,progress=lambda a,b:progress.append((a,b)))
        self.assertEqual(path.read_bytes(),self.package);self.assertEqual(progress[-1],(len(self.package),len(self.package)))
        self.assertFalse(list((self.root/'cache').glob('*.partial')))
        self.assertFalse((self.root/'app.local').exists())

    def test_corruption_oversize_and_cancel_leave_no_executable(self):
        result=updates.check(self.root,request=self.request)
        for index,payload in enumerate((b'bad',self.package+b'extra')):
            cache=self.root/('bad'+str(index))
            with self.assertRaises(updates.UpdateError):updates.download(self.root,result,cache,request=lambda *a:Response(payload))
            self.assertFalse(list(cache.glob('*.exe')));self.assertFalse(list(cache.glob('*.partial')))
        cancel=threading.Event();cancel.set()
        with self.assertRaises(InterruptedError):updates.download(self.root,result,self.root/'cancelled',cancel=cancel,request=self.request)

    def test_redirect_is_refused_before_any_credential_can_be_forwarded(self):
        with self.assertRaises(updates.UpdateError):updates.NoRedirect().redirect_request(None,None,302,'',{},'https://other.example.test')

    def test_elevated_prepare_reverifies_source_and_signed_build_without_execution(self):
        source=self.root/'download.exe';source.write_bytes(self.package)
        request=self.root/'request.json';request.write_text(json.dumps({'envelope':self.envelope(),'package':str(source)}))
        path=updates.prepare_install(self.root,request,self.root/'protected-fixture')
        self.assertEqual(path.read_bytes(),self.package)
        source.write_bytes(b'changed')
        with self.assertRaises(updates.UpdateError):updates.prepare_install(self.root,request,self.root/'other-fixture')


class UpdateGuiTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from remmie.host_control import Control
        from remmie.host_app import HostApp
        self.temp=tempfile.TemporaryDirectory();self.environment=patch.dict(os.environ,{'REMMIE_STATE_ROOT':self.temp.name});self.environment.start()
        self.root=tk.Tk();self.root.withdraw();self.tray=patch('remmie.tray.TrayIcon');self.tray.start()
        self.app=HostApp(self.root,Control(self.temp.name))

    def tearDown(self):self.root.destroy();self.tray.stop();self.environment.stop();self.temp.cleanup()

    def test_new_page_does_not_save_or_start_anything(self):
        self.app.render('About');self.root.update_idletasks()
        self.assertFalse(self.app.save_button.winfo_ismapped())
        self.assertFalse(self.app.control.config_path.exists());self.assertFalse(self.app.control.desired_path.exists())
        self.assertFalse(self.app.updates_flow.configured)

    def test_new_release_notifies_once_and_never_downloads_automatically(self):
        flow=self.app.updates_flow
        value={'available':True,'release':{'version':'0.4.2','bytes':100,'notes':'Test'},'current':{}}
        with patch('remmie.updates.download') as download,patch('remmie.updates.launch_install') as install:
            for _ in range(2):flow.events.put(('check',value));flow.process()
        self.app.tray.notify.assert_called_once();download.assert_not_called();install.assert_not_called()
        self.assertEqual(self.app.nav_buttons['About'].cget('text'),'About (1)')

    def test_denial_and_download_failure_do_not_change_host_settings(self):
        flow=self.app.updates_flow
        flow.events.put(('error','Update access was not accepted.'));flow.process()
        self.assertIn('not accepted',flow.message)
        self.assertFalse(self.app.control.config_path.exists());self.assertFalse(self.app.control.desired_path.exists())


class HttpsTests(UpdateFixture,unittest.TestCase):
    def run_https(self,action):
        key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        subject=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'Owned Remmie test')])
        now=datetime.now(timezone.utc)
        cert=(x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1)).not_valid_after(now+timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]),critical=False)
            .add_extension(x509.BasicConstraints(ca=True,path_length=None),critical=True).sign(key,hashes.SHA256()))
        (self.root/'tls.key').write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        (self.root/'tls.pem').write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        outer=self;calls=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                calls.append(self.path)
                if self.headers.get('Authorization')!='Bearer '+'a'*43:self.send_error(401);return
                if self.path=='/v1/latest':body=json.dumps(outer.envelope()).encode()
                elif self.path=='/v1/package/123':body=outer.package
                else:self.send_error(404);return
                self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(self.root/'tls.pem',self.root/'tls.key')
        server.socket=context.wrap_socket(server.socket,server_side=True)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        trusted=ssl.create_default_context(cafile=str(self.root/'tls.pem'))
        def request(config,path):
            # Only this fixture substitutes an owned ephemeral loopback port.
            return updates.open_request({**config,'origin':f'https://127.0.0.1:{server.server_port}'},path)
        try:
            with patch('remmie.updates.ssl.create_default_context',return_value=trusted):action(request,calls)
        finally:server.shutdown();server.server_close();thread.join(timeout=3)

    def test_real_https_check_and_download_without_os_trust_changes(self):
        def action(request,calls):
            result=updates.check(self.root,request=request)
            output=updates.download(self.root,result,self.root/'https-cache',request=request)
            self.assertEqual(output.read_bytes(),self.package)
            self.assertEqual(calls,['/v1/latest','/v1/package/123'])
        self.run_https(action)

    def test_real_https_denial_is_not_a_login_prompt_or_a_success(self):
        def action(request,calls):
            config=json.loads((self.root/'update-channel.json').read_text());config['credential']='b'*43
            (self.root/'update-channel.json').write_text(json.dumps(config))
            with self.assertRaisesRegex(updates.UpdateError,'access was not accepted'):updates.check(self.root,request=request)
            self.assertEqual(calls,['/v1/latest'])
        self.run_https(action)


if __name__=='__main__':unittest.main()
