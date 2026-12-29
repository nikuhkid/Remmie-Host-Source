"""Authenticated, mode-gated, SHA-256 verified streaming over a reliable data channel."""
import asyncio
import hashlib
import hmac
import json
import os
import secrets
import shutil
import struct
from contextlib import suppress
from pathlib import Path
from .files import FILE_LIMIT, disk_io, pace, safe_name
from .profiles import files_allowed
from .session import SessionError

LABEL='remmie-files-v1'
CHUNK=16*1024


class FileChannel:
    def __init__(self,session,channel):
        self.session,self.channel=session,channel
        self.queue=asyncio.Queue(maxsize=2)
        self.task=None
        if (not channel.ordered or channel.maxRetransmits is not None or channel.maxPacketLifeTime is not None
                or not self.allowed() or session.file_tasks
                or getattr(session.manager,'bandwidth_probe_owner',None)):
            channel.close();return
        self.task=asyncio.create_task(self.run())
        session.file_tasks.add(self.task)
        self.task.add_done_callback(self.finished)
        channel.on('message',self.receive)
        channel.on('close',lambda:self.task.cancel() if self.task else None)

    def allowed(self,direction=None):
        s=self.session
        service=s.manager.files
        return (s.authenticated and not s.close_task and s.manager.active is s and service is not None
                and files_allowed(s.profile) and not s.manager.desktop_locked()
                and (direction is None or (getattr(service,direction) and s.permissions[direction])))

    def receive(self,raw):
        if not self.task or self.task.done():return
        if not self.allowed() or not isinstance(raw,(str,bytes)) or len(raw)>(65536 if isinstance(raw,str) else CHUNK+8):
            self.task.cancel();return
        if isinstance(raw,str):
            try:
                value=json.loads(raw)
                if isinstance(value,dict) and value.get('type')=='cancel':self.task.cancel();return
            except (ValueError,RecursionError):self.task.cancel();return
        try:self.queue.put_nowait(raw)
        except asyncio.QueueFull:self.task.cancel()

    def send(self,kind,**fields):
        if self.channel.readyState=='open':self.channel.send(json.dumps({'type':kind,**fields}))

    async def command(self):
        raw=await asyncio.wait_for(self.queue.get(),30)
        if not isinstance(raw,str):raise ValueError('Expected a file command')
        value=json.loads(raw)
        if not isinstance(value,dict):raise ValueError('Invalid file command')
        return value

    def check(self,direction):
        if not self.allowed(direction):raise ValueError('File transfer is unavailable in this mode or denied by the host')

    def size(self,value):
        if type(value) is not int or not 0<=value<=min(self.session.manager.files.limit,FILE_LIMIT):
            raise ValueError('File exceeds the host or browser protocol limit')
        return value

    async def run(self):
        try:
            command=await self.command()
            kind=command.get('type')
            if kind=='upload':await self.upload(command)
            elif kind=='pick':await self.pick()
            elif kind=='download':await self.download(command)
            else:raise ValueError('Unknown file operation')
        except (ValueError,OSError,TimeoutError,SessionError) as error:
            self.send('error',message=str(error) if not isinstance(error,OSError) else 'File read/write failed. Check permissions and available disk space.')

    def finished(self,task):
        self.session.file_tasks.discard(task)
        if task.cancelled() and self.channel.readyState=='open':self.channel.close()
        if not task.cancelled():task.exception()

    async def upload(self,command):
        self.check('uploads')
        name=safe_name(command.get('name'));size=self.size(command.get('size'))
        service=self.session.manager.files
        await disk_io(lambda:service.inbox.mkdir(parents=True,exist_ok=True))
        if (await disk_io(shutil.disk_usage,service.inbox)).free<size:raise ValueError('Not enough free space in the upload destination')
        partial=service.inbox/('.remmie-'+secrets.token_hex(16)+'.part')
        handle=partial.open('xb');offset=0;digest=hashlib.sha256()
        try:
            self.send('ready',size=size,chunk=CHUNK)
            while offset<size:
                self.check('uploads')
                raw=await asyncio.wait_for(self.queue.get(),30)
                if not isinstance(raw,bytes) or not 8<len(raw)<=CHUNK+8 or struct.unpack('!Q',raw[:8])[0]!=offset:
                    raise ValueError('Invalid upload offset or chunk')
                block=raw[8:]
                if offset+len(block)>size:raise ValueError('Upload exceeds its declared size')
                written=await disk_io(handle.write,block)
                if written!=len(block):raise OSError('Incomplete disk write')
                digest.update(block);offset+=len(block)
                await pace(self.session,len(block))
                self.send('ack',offset=offset)
            end=await self.command()
            if end.get('type')!='finish' or not isinstance(end.get('sha256'),str) or not hmac.compare_digest(end['sha256'],digest.hexdigest()):
                raise ValueError('Upload integrity verification failed')
            self.check('uploads')
            await disk_io(handle.flush);await disk_io(os.fsync,handle.fileno());handle.close()
            original=Path(name)
            for index in range(10000):
                target=service.inbox/(name if not index else f'{original.stem} ({index}){original.suffix}')
                try:await disk_io(os.link,partial,target);break
                except FileExistsError:continue
            else:raise ValueError('Too many files with that name')
            self.send('complete',name=target.name,size=offset,sha256=digest.hexdigest())
        finally:
            handle.close()
            with suppress(FileNotFoundError):partial.unlink()

    async def pick(self):
        self.check('downloads')
        path=await self.session.manager.files.picker()
        if path is None:self.send('selected',cancelled=True);return
        path=Path(path);info=await disk_io(path.stat)
        if not path.is_file():raise ValueError('Choose a regular file')
        self.size(info.st_size)
        ticket={'id':secrets.token_hex(16),'path':path,'size':info.st_size,'mtime':info.st_mtime_ns}
        self.session.download_ticket=ticket
        self.send('selected',id=ticket['id'],name=path.name,size=info.st_size)

    async def download(self,command):
        self.check('downloads')
        ticket=self.session.download_ticket
        if not ticket or command.get('id')!=ticket['id']:raise ValueError('Choose the download again')
        self.size(ticket['size'])
        handle=ticket['path'].open('rb');digest=hashlib.sha256();offset=0
        try:
            info=os.fstat(handle.fileno())
            if (info.st_size,info.st_mtime_ns)!=(ticket['size'],ticket['mtime']):raise ValueError('The source file changed; choose it again')
            self.send('ready',size=ticket['size'],name=ticket['path'].name,chunk=CHUNK)
            while offset<ticket['size']:
                self.check('downloads')
                block=await disk_io(handle.read,min(CHUNK,ticket['size']-offset))
                if not block:raise ValueError('The source file ended early')
                digest.update(block)
                await pace(self.session,len(block))
                self.channel.send(struct.pack('!Q',offset)+block);offset+=len(block)
                ack=await self.command()
                if ack.get('type')!='ack' or type(ack.get('offset')) is not int or ack['offset']!=offset:
                    raise ValueError('Invalid download acknowledgement')
            info=os.fstat(handle.fileno())
            if (info.st_size,info.st_mtime_ns)!=(ticket['size'],ticket['mtime']):raise ValueError('The source file changed during transfer')
            self.send('digest',size=offset,sha256=digest.hexdigest())
            verified=await self.command()
            if verified.get('type')!='verified' or verified.get('sha256')!=digest.hexdigest():raise ValueError('Download integrity verification failed')
            self.send('complete',size=offset,sha256=digest.hexdigest())
        finally:handle.close()
