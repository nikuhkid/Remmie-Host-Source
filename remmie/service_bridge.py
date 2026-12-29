"""Length-bounded JSON/bytes over local ACL-protected named pipes; no pickle."""
import json
import math
import os
import struct
import time
from functools import lru_cache

MAX_FRAME=64*1024**2


@lru_cache(maxsize=1)
def _pipe_waiter():
    import ctypes
    from ctypes import wintypes
    wait=ctypes.WinDLL("kernel32",use_last_error=True).WaitNamedPipeW
    wait.argtypes=(wintypes.LPCWSTR,wintypes.DWORD)
    wait.restype=wintypes.BOOL
    return wait


def exact(stream,size):
    blocks=[]
    while size:
        block=stream.read(size)
        if not block:raise OSError("The local desktop worker closed its pipe")
        blocks.append(block);size-=len(block)
    return b"".join(blocks)


def read_reply(stream):
    size=struct.unpack("<I",exact(stream,4))[0]
    if not 2<=size<=32768:raise ValueError("Invalid local worker response")
    result=json.loads(exact(stream,size))
    size=struct.unpack("<I",exact(stream,4))[0]
    if size>MAX_FRAME:raise ValueError("Oversized desktop frame")
    payload=exact(stream,size)
    if not isinstance(result,dict) or result.get("ok") is not True:
        raise OSError(result.get("error","Local worker failed") if isinstance(result,dict) else "Invalid local worker response")
    return result,payload


def request(name, message, timeout=2):
    raw=json.dumps(message,allow_nan=False).encode("utf-8")
    if len(raw)>16384:raise ValueError("Local command too large")
    path="\\\\.\\pipe\\"+name
    deadline=time.monotonic()+timeout
    while True:
        try:stream=open(path,"r+b",buffering=0);break
        except OSError:
            remaining=deadline-time.monotonic()
            if remaining<=0:raise OSError("Remmie's Windows service/desktop worker is unavailable") from None
            if os.name=="nt":
                # A worker can finish a reply just before its next pipe
                # instance is listening. Wait for availability, not 25 ms.
                available=_pipe_waiter()(path,max(1,min(50,math.ceil(remaining*1000))))
                if not available:
                    # WaitNamedPipe returns immediately while no instance
                    # exists; retain a small bounded backoff in that case.
                    time.sleep(min(.001,max(0,deadline-time.monotonic())))
            else:time.sleep(min(.025,remaining))
    with stream:
        stream.write(struct.pack("<I",len(raw))+raw)
        return read_reply(stream)


def service_command(op):
    return request("RemmieHostControl",{"op":op})[0]


class DesktopBridge:
    def __init__(self,session):
        self.name="RemmieDesktop-"+str(int(session))
        self.secure=True
        self.desktop="unknown"

    def call(self,op,**fields):
        try:result,payload=request(self.name,{"op":op,**fields})
        except OSError:
            self.desktop="unavailable";self.secure=True
            raise
        if "desktop" in result:
            self.desktop=result["desktop"];self.secure=self.desktop!="Default"
        return result,payload

    def locked(self):
        try:self.call("state")
        except OSError:self.secure=True
        return self.secure


class BridgeCapture:
    def __init__(self,bridge,monitor,max_width,max_height):
        self.bridge,self.monitor_number=bridge,monitor
        self.max_width,self.max_height=max_width,max_height
        self.relative_cursor=False

    def set_relative_cursor(self,enabled):
        if type(enabled) is not bool:raise ValueError("Invalid cursor mode")
        self.relative_cursor=enabled

    def describe_displays(self):
        result,_=self.bridge.call("displays")
        return {"selected":self.monitor_number,"displays":result["displays"]}

    def select_monitor(self,number):
        state=self.describe_displays()
        if type(number) is not int or number not in [d["id"] for d in state["displays"]]:
            raise ValueError("That display is unavailable")
        self.monitor_number=number;state["selected"]=number;return state

    def set_resolution(self,width,height):self.max_width,self.max_height=width,height

    def grab(self):
        from av import VideoFrame
        info,raw=self.bridge.call("capture",monitor=self.monitor_number,cursor=self.relative_cursor)
        width,height=info["width"],info["height"]
        if type(width) is not int or type(height) is not int or width<=0 or height<=0 or width*height*4!=len(raw):
            raise ValueError("Invalid desktop frame dimensions")
        frame=VideoFrame(width,height,"bgra");plane=frame.planes[0];stride=width*4
        if plane.line_size==stride:plane.update(raw)
        else:
            target,source=memoryview(plane),memoryview(raw)
            for row in range(height):target[row*plane.line_size:row*plane.line_size+stride]=source[row*stride:(row+1)*stride]
        scale=min(1,self.max_width/width,self.max_height/height)
        frame=frame.reformat(width=max(2,int(width*scale)&~1),height=max(2,int(height*scale)&~1),format="yuv420p")
        return frame,(info["left"],info["top"],width,height)

    def close(self):pass


def bridge_input(bridge):
    from .windows import WindowsInput
    class Input(WindowsInput):
        @property
        def direct_text(self):
            try: return bridge.call('state')[0].get('text_input') is True
            except OSError: return False
        def text_input(self,text='',erase=0,keys=()):
            from .text_input import validate_edit
            _,scans=validate_edit(text,erase,keys)
            bridge.call('text',text=text,erase=erase,keys=scans)
        def _send(self,event):
            if event.type==1:bridge.call("input",kind=1,scan=event.key.wScan,flags=event.key.dwFlags)
            else:
                # The installed worker's input protocol rejects NOCOALESCE.
                # Preserve relative MOVE/deltas and every other flag rather
                # than rejecting motion before it can reach Windows SendInput.
                flags=event.mouse.dwFlags & ~0x2000
                bridge.call("input",kind=0,dx=event.mouse.dx,dy=event.mouse.dy,data=event.mouse.mouseData,flags=flags)
        def _move(self,message,bounds):
            x,y=message.get("x"),message.get("y")
            if not all(type(v) in (int,float) and math.isfinite(v) and 0<=v<=1 for v in (x,y)):return False
            bridge.call("move",x=x,y=y,bounds=list(bounds));return True
        def shortcut(self,name):
            if name=="secure-attention":service_command("sas")
            else:super().shortcut(name)
        def release_all(self):
            try:super().release_all()
            finally:bridge.call("release")
    return Input()


class SecureLoopback:
    def __init__(self,bridge,**options):
        from .audio import WindowsLoopback
        self.bridge,self.source=bridge,WindowsLoopback(**options)
    def set_packet_samples(self,samples):self.source.set_packet_samples(samples)
    @property
    def dropped_samples(self):return self.source.dropped_samples
    def grab(self):
        if self.bridge.secure:
            from .audio import silence
            self.source.close();return silence(self.source.samples),"blocked-on-secure-desktop"
        return self.source.grab()
    def close(self):self.source.close()
