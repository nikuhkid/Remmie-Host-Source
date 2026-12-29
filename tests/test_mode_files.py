import asyncio
import hashlib
import json
import struct
import tempfile
import unittest
import importlib.util
from pathlib import Path
from types import SimpleNamespace as NS
from remmie.file_channel import FileChannel,CHUNK
from remmie.files import FileService,FILE_LIMIT
from remmie.profiles import files_allowed,settings,receiver_candidates
from remmie.host_config import defaults,load,save


class Channel:
    label='remmie-files-v1';ordered=True;maxRetransmits=maxPacketLifeTime=None;readyState='open'
    def __init__(self):self.events={};self.sent=asyncio.Queue()
    def on(self,k,fn):self.events[k]=fn
    def send(self,v):self.sent.put_nowait(v)
    def close(self):self.readyState='closed';self.events.get('close',lambda:None)()


class FilesTests(unittest.IsolatedAsyncioTestCase):
    def owner(self,folder,profile='general'):
        manager=NS(active=None,desktop_locked=lambda:False,files=FileService(folder),policy=None)
        owner=NS(manager=manager,authenticated=True,close_task=None,profile=profile,file_tasks=set(),
                 permissions={'uploads':True,'downloads':True},download_ticket=None)
        manager.active=owner;return owner
    async def response(self,channel):
        raw=await asyncio.wait_for(channel.sent.get(),2)
        return json.loads(raw) if isinstance(raw,str) else raw
    def command(self,transfer,**value):transfer.receive(json.dumps(value))

    async def test_all_mode_rules_and_office_default(self):
        self.assertEqual(settings('office',60)['fps'],30)
        self.assertEqual([files_allowed(p) for p in ('general','office','gaming','media')],[True,True,False,False])
        self.assertEqual(FILE_LIMIT,2**53-1)
        for profile in ('gaming','media'):
            with tempfile.TemporaryDirectory() as d:
                owner=self.owner(d,profile);channel=Channel();FileChannel(owner,channel)
                self.assertEqual(channel.readyState,'closed');self.assertFalse(owner.file_tasks)

    async def upload(self,folder,*,wrong=False,profile='general'):
        owner=self.owner(folder,profile);channel=Channel();transfer=FileChannel(owner,channel)
        payload=bytes(range(256))*130
        self.command(transfer,type='upload',name='example.bin',size=len(payload));self.assertEqual((await self.response(channel))['type'],'ready')
        offset=0
        for start in range(0,len(payload),CHUNK):
            block=payload[start:start+CHUNK];transfer.receive(struct.pack('!Q',start)+block);offset+=len(block)
            self.assertEqual((await self.response(channel))['offset'],offset)
        digest=hashlib.sha256(payload).hexdigest()
        self.command(transfer,type='finish',sha256='0'*64 if wrong else digest)
        reply=await self.response(channel);await transfer.task
        return payload,reply

    async def test_verified_uploads_in_general_and_office(self):
        for profile in ('general','office'):
            with tempfile.TemporaryDirectory() as d:
                payload,reply=await self.upload(d,profile=profile)
                self.assertEqual(reply['type'],'complete');self.assertEqual((Path(d)/'example.bin').read_bytes(),payload)
                self.assertFalse(list(Path(d).glob('*.part')))

    async def test_wrong_hash_never_publishes_a_file(self):
        with tempfile.TemporaryDirectory() as d:
            payload,reply=await self.upload(d,wrong=True)
            self.assertEqual(reply['type'],'error');self.assertFalse(list(Path(d).iterdir()))

    async def test_invalid_filename_returns_error_without_opening_a_destination(self):
        with tempfile.TemporaryDirectory() as d:
            owner=self.owner(d);channel=Channel();transfer=FileChannel(owner,channel)
            self.command(transfer,type='upload',name='../escape.bin',size=1)
            self.assertEqual((await self.response(channel))['type'],'error')
            await transfer.task;self.assertFalse(list(Path(d).iterdir()))

    async def test_verified_download_and_backpressure(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'source.bin';payload=b'file-transfer'*4000;path.write_bytes(payload)
            owner=self.owner(d);info=path.stat();owner.download_ticket={'id':'x','path':path,'size':info.st_size,'mtime':info.st_mtime_ns}
            channel=Channel();transfer=FileChannel(owner,channel);self.command(transfer,type='download',id='x')
            self.assertEqual((await self.response(channel))['type'],'ready');received=bytearray()
            while len(received)<len(payload):
                block=await self.response(channel);self.assertEqual(struct.unpack('!Q',block[:8])[0],len(received));received.extend(block[8:])
                await asyncio.sleep(.001);self.assertTrue(channel.sent.empty())
                self.command(transfer,type='ack',offset=len(received))
            digest=await self.response(channel);self.assertEqual(digest['sha256'],hashlib.sha256(received).hexdigest())
            self.command(transfer,type='verified',sha256=digest['sha256']);self.assertEqual((await self.response(channel))['type'],'complete');await transfer.task
            self.assertEqual(bytes(received),payload)

    async def test_cancel_cleans_partial_and_releases_owner(self):
        with tempfile.TemporaryDirectory() as d:
            owner=self.owner(d);channel=Channel();transfer=FileChannel(owner,channel)
            self.command(transfer,type='upload',name='cancel.bin',size=100000);await self.response(channel)
            task=transfer.task;channel.close();await asyncio.gather(task,return_exceptions=True);await asyncio.sleep(0)
            self.assertFalse(owner.file_tasks);self.assertFalse(list(Path(d).iterdir()))

    async def test_metadata_over_old_16gib_limit_and_safe_integer_boundary(self):
        with tempfile.TemporaryDirectory() as d:
            transfer=FileChannel(self.owner(d),Channel())
            self.assertEqual(transfer.size(32*1024**3),32*1024**3)
            self.assertEqual(transfer.size(FILE_LIMIT),FILE_LIMIT)
            with self.assertRaises(ValueError):transfer.size(FILE_LIMIT+1)
            transfer.task.cancel();await asyncio.gather(transfer.task,return_exceptions=True)


class ConfigurationTests(unittest.TestCase):
    def test_automatic_mode_prefers_a_codec_preserving_resolution_and_fps(self):
        cases={'H264':{'width':1920,'height':1080,'fps':30},'VP9':{'width':1920,'height':1080,'fps':60}}
        self.assertEqual(receiver_candidates(['H264','VP9'],cases,1920,1080,60),['VP9'])
        self.assertEqual(receiver_candidates(['H264','VP9'],{},1920,1080,60),['H264','VP9'])
        with self.assertRaises(ValueError):receiver_candidates(['H264'],{'H264':{'width':True,'height':1080,'fps':30}},1920,1080,30)
    def test_new_file_option_is_kept_out_of_legacy_configuration_and_advanced_sidecar(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'settings.json';value=defaults();save(path,value)
            self.assertNotIn('unlimited',json.loads(path.read_text())['files'])
            self.assertNotIn('unlimited',json.loads(path.with_name('advanced-'+path.name).read_text())['values']['files'])
            self.assertTrue(load(path)['files']['unlimited'])
            value['files']['unlimited']=False;save(path,value);self.assertFalse(load(path)['files']['unlimited'])

    def test_actual_installed_reader_can_still_read_new_saved_configuration(self):
        import os
        legacy_path=Path(os.environ.get('REMMIE_COMPAT_ROOT',r'C:\Program Files\RemmieHost'))/'remmie/host_config.py'
        spec=importlib.util.spec_from_file_location('remmie.legacy_configuration_canary',legacy_path)
        legacy=importlib.util.module_from_spec(spec);spec.loader.exec_module(legacy)
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'settings.json';save(path,defaults())
            old=legacy.load(path)
            self.assertEqual(old['files']['limit_mib'],16384)
            self.assertTrue(old['files']['uploads'])
            self.assertTrue(old['files']['downloads'])
            self.assertNotIn('unlimited',json.loads(path.read_text())['files'])

    def test_legacy_http_endpoints_cannot_bypass_gaming_media_file_policy(self):
        from remmie.session import SessionError
        for profile in ('gaming','media'):
            owner=NS(authenticated=True,close_task=None,file_token='test-token',profile=profile)
            request=NS(headers={'Authorization':'Bearer test-token'})
            with self.assertRaises(SessionError) as caught:FileService().owner(NS(active=owner),request)
            self.assertEqual(caught.exception.status,403)


if __name__=='__main__':unittest.main()
