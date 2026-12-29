import importlib.util
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

path=Path(__file__).resolve().parents[1]/'installer/Apply-StoppedCursorUpdate.py'
spec=importlib.util.spec_from_file_location('stopped_cursor_update',path)
update=importlib.util.module_from_spec(spec);spec.loader.exec_module(update)


class Fixture:
    def __init__(self,folder):
        self.root=Path(folder)/'installed';self.stage=Path(folder)/'stage';self.data=Path(folder)/'data'
        self.running=True;self.owner=False;self.events=[];self.now=0
        entries=[]
        for name in update.FILES:
            old=self.root/name;old.parent.mkdir(parents=True,exist_ok=True);old.write_bytes(b'old '+name.encode())
            new=self.stage/'files'/name;new.parent.mkdir(parents=True,exist_ok=True);new.write_bytes(b'new '+name.encode())
            entries.append({'path':name,'sha256':update.runtime.sha(new)})
        update.runtime.save(self.root/'bundle-manifest.json',{'files':[{'path':e['path'],'sha256':update.runtime.sha(self.root/e['path'])} for e in entries]})
        update.runtime.save(self.stage/'update-manifest.json',{'files':entries})
        update.runtime.save(self.data/'app.local/desired.local.json',{'sharing':False})
        update.runtime.atomic(self.data/'app.local/settings.local.json',b'original settings')
        update.runtime.save(self.data/'recovery.local/status.local.json',{'phase':'stopped','supervisor':{'pid':77}})
        self.migration=update.Migration(self.stage,self.root,self.data,self,alive=lambda _:self.owner,
            probe=lambda:{'desired':False,'host_alive':False},clock=self.clock,pause=lambda _:None)
    def clock(self):self.now+=5;return self.now
    def state(self,name):return update.Services.RUNNING if name=='RemmieDesktopBroker' and self.running else update.Services.STOPPED
    def stop(self,name):self.events.append(('stop',name));self.running=False
    def start(self,name):self.events.append(('start',name));self.running=True
    def run(self):
        with redirect_stdout(io.StringIO()):return self.migration.run()
    def original(self):return all((self.root/name).read_bytes()==b'old '+name.encode() for name in update.FILES)


class StoppedCursorTests(unittest.TestCase):
    def test_success_keeps_sharing_stopped_and_rearms_broker(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Fixture(folder);result=f.run()
            self.assertFalse(result['sharing']);self.assertTrue(result['broker_running'])
            self.assertFalse(update.runtime.read(f.data/'app.local/desired.local.json')['sharing'])
            self.assertEqual((f.data/'app.local/settings.local.json').read_bytes(),b'original settings')
            self.assertEqual(f.events,[('stop','RemmieDesktopBroker'),('stop','RemmieTransport'),('start','RemmieDesktopBroker')])
            self.assertEqual(update.runtime.read(f.stage/'result.local.json')['phase'],'activated-sharing-stopped')
    def test_hash_failure_and_active_sharing_never_stop_or_replace(self):
        for kind in ('hash','sharing'):
            with tempfile.TemporaryDirectory() as folder:
                f=Fixture(folder)
                if kind=='hash':(f.stage/'files/RemmieServices.exe').write_bytes(b'tamper')
                else:update.runtime.save(f.data/'app.local/desired.local.json',{'sharing':True})
                with self.assertRaises((ValueError,RuntimeError)):f.run()
                self.assertFalse(f.events);self.assertTrue(f.original())
    def test_preflight_failure_restores_files_and_broker(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Fixture(folder);f.migration.preflight=lambda:(_ for _ in ()).throw(RuntimeError('preflight'))
            with self.assertRaisesRegex(RuntimeError,'preflight'):f.run()
            self.assertTrue(f.original());self.assertTrue(f.running)
            self.assertEqual(update.runtime.read(f.stage/'result.local.json')['phase'],'rolled-back-sharing-stopped')
    def test_partial_replacement_failure_restores_files(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Fixture(folder);apply=f.migration.transaction.apply
            def failure():apply();raise OSError('partial replacement')
            f.migration.transaction.apply=failure
            with self.assertRaises(OSError):f.run()
            self.assertTrue(f.original());self.assertTrue(f.running)
    def test_failed_service_stop_restarts_without_replacing_files(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Fixture(folder)
            def failure(_):f.running=False;raise OSError('stop')
            f.stop=failure
            with self.assertRaises(OSError):f.run()
            self.assertTrue(f.original());self.assertTrue(f.running)
    def test_recovery_failure_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            f=Fixture(folder);f.migration.probe=lambda:{'desired':False,'host_alive':True}
            with self.assertRaisesRegex(RuntimeError,'could not confirm'):f.run()
            self.assertTrue(f.original())
            self.assertEqual(update.runtime.read(f.stage/'result.local.json')['phase'],'rollback-needs-local-attention')


if __name__=='__main__':unittest.main()
