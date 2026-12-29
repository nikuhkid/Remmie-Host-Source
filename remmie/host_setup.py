"""Bounded local setup checks. No desktop pixels, network traffic or settings writes."""
import argparse
import copy
import ctypes
import json
import math
import os
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROUTES = ('h264-hardware', 'av1', 'h264-software', 'vp9')
FPS = (5, 10, 15, 20, 30, 60)
TIMEOUT = 30
LABELS = {'h264-hardware':'H264 · NVIDIA hardware', 'av1':'AV1 · NVIDIA hardware',
          'h264-software':'H264 · CPU', 'vp9':'VP9 · CPU'}


def inventory():
    """Only hardware names/capacity and current display geometry, never identifiers."""
    value = {'cpu':platform.processor() or 'CPU information unavailable',
             'logical_cpus':os.cpu_count() or 1, 'ram_gib':None, 'gpus':[], 'displays':[], 'warnings':[]}
    if sys.platform != 'win32':
        value['warnings'].append('Windows hardware discovery is unavailable.');return value
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'HARDWARE\DESCRIPTION\System\CentralProcessor\0') as key:
            value['cpu'] = winreg.QueryValueEx(key, 'ProcessorNameString')[0].strip()
    except OSError:pass
    class Memory(ctypes.Structure):
        _fields_ = [('length',ctypes.c_ulong),('load',ctypes.c_ulong)] + [(n,ctypes.c_ulonglong) for n in
                    ('physical','available','page','available_page','virtual','available_virtual','extended')]
    memory=Memory();memory.length=ctypes.sizeof(memory)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
        value['ram_gib']=round(memory.physical/2**30,1)
    # EnumDisplayMonitors matches the existing native capture's one-based order.
    class Rect(ctypes.Structure):_fields_=[(n,ctypes.c_long) for n in ('left','top','right','bottom')]
    class Monitor(ctypes.Structure):
        _fields_=[('size',ctypes.c_ulong),('rect',Rect),('work',Rect),('flags',ctypes.c_ulong),('device',ctypes.c_wchar*32)]
    callback_type=ctypes.WINFUNCTYPE(ctypes.c_int,ctypes.c_void_p,ctypes.c_void_p,ctypes.POINTER(Rect),ctypes.c_ssize_t)
    def monitor(handle,dc,rect,data):
        info=Monitor();info.size=ctypes.sizeof(info)
        if ctypes.windll.user32.GetMonitorInfoW(ctypes.c_void_p(handle),ctypes.byref(info)):
            r=info.rect
            value['displays'].append({'number':len(value['displays'])+1,'width':r.right-r.left,
                                      'height':r.bottom-r.top,'primary':bool(info.flags&1)})
        return 1
    callback=callback_type(monitor)
    ctypes.windll.user32.EnumDisplayMonitors(None,None,callback,0)
    # Registry adapter descriptions avoid WMI's truncated 32-bit AdapterRAM.
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r'SYSTEM\CurrentControlSet\Control\Video') as adapters:
            for i in range(winreg.QueryInfoKey(adapters)[0]):
                name=winreg.EnumKey(adapters,i)
                try:
                    with winreg.OpenKey(adapters,name+r'\0000') as key:
                        label=winreg.QueryValueEx(key,'DriverDesc')[0]
                        if isinstance(label,str) and label not in value['gpus']:value['gpus'].append(label[:160])
                except OSError:pass
    except OSError:pass
    if not value['displays']:value['warnings'].append('No active display detected; using a conservative 720p starting point.')
    return value


def dimensions(hardware, monitor=None):
    displays=hardware.get('displays',[])
    display=next((d for d in displays if d['number']==monitor),None)
    display=display or next((d for d in displays if d.get('primary')),None)
    display=display or (displays[0] if displays else {'number':1,'width':1280,'height':720})
    from .session import RESOLUTIONS
    w,h=display['width'],display['height'];aspect=w/h
    candidates=[(key,x,y) for key,(x,y) in RESOLUTIONS.items() if key!='native' and x<=w and y<=h
                and abs(x/y/aspect-1)<.14]
    if not candidates:
        candidates=[(key,x,y) for key,(x,y) in RESOLUTIONS.items() if key!='native' and x<=w and y<=h]
    candidates.sort(key=lambda c:c[1]*c[2],reverse=True)
    # Check native-ish geometry, then 1080p-ish, then 720p-ish without upscaling.
    chosen=[]
    for pixels in (3840*2160,1920*1080,1280*720):
        match=next((c for c in candidates if c[1]*c[2]<=pixels),None)
        if match and match not in chosen:chosen.append(match)
    return display,chosen


def encode_sample(route,width,height):
    """Exercise production encoders with moving generated YUV frames, in a child."""
    import av
    import numpy as np
    from aiortc.mediastreams import VIDEO_TIME_BASE
    if route in ('av1','vp9'):
        import importlib.metadata
        if importlib.metadata.version('aiortc')!='1.15.0':
            raise RuntimeError('The installed runtime does not enable these extra codecs')
    maximum=20_000_000 if route=='av1' else 50_000_000
    if route=='h264-hardware':
        from .h264_nvenc import NvencH264Encoder
        encoder=NvencH264Encoder(lambda:60,maximum,allow_software_fallback=False)
    elif route=='h264-software':
        from .h264_software import SoftwareH264Encoder
        encoder=SoftwareH264Encoder(maximum,lambda:60)
    else:
        from .video_codecs import DesktopVideoEncoder
        encoder=DesktopVideoEncoder('AV1' if route=='av1' else 'VP9',frame_rate=lambda:60,maximum=maximum,av1_level=9)
    elapsed=[]
    # Generated desktop-like edges and a moving textured region; not a quality score.
    y=np.indices((height,width),dtype=np.uint16)
    base=((y[1]//24%2)*100+(y[0]//18%2)*60+32).astype(np.uint8)
    del y
    try:
        encoder.target_bitrate=min(maximum,max(8_000_000,width*height*8))
        started=time.perf_counter()
        for i in range(10):
            frame=av.VideoFrame(width,height,'yuv420p')
            pixels=np.roll(base,i*11,axis=1)
            for index,plane in enumerate(frame.planes):
                if index==0:
                    padded=np.zeros((plane.height,plane.line_size),dtype=np.uint8)
                    padded[:height,:width]=pixels;plane.update(padded.tobytes())
                else:plane.update(bytes([128+i%4])*plane.buffer_size)
            frame.pts=i*1500;frame.time_base=VIDEO_TIME_BASE
            mark=time.perf_counter();payloads,_=encoder.encode(frame,i==0)
            cost=(time.perf_counter()-mark)*1000
            if not payloads:raise RuntimeError('Encoder returned no immediate frame')
            if i>=2:elapsed.append(cost)
        return {'route':route,'width':width,'height':height,'frames':len(elapsed),
                'median_ms':round(statistics.median(elapsed),3),'slowest_ms':round(max(elapsed),3),
                'elapsed_ms':round((time.perf_counter()-started)*1000,1),'supported':True}
    finally:encoder.close()


def run_sample(project,route,width,height,timeout):
    result=subprocess.run([sys.executable,'-B','-m','remmie.host_setup','--sample',route,
                           '--width',str(width),'--height',str(height)],cwd=project,
                          capture_output=True,text=True,timeout=timeout,
                          creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if result.returncode:raise RuntimeError('Encoder did not complete the local check')
    value=json.loads(result.stdout)
    if not value.get('supported') or value.get('width')!=width or value.get('height')!=height:
        raise ValueError('Encoder sample returned an unexpected size')
    return value


def analyze(project,*,monitor=None,cancel=None,discover=inventory,sample=run_sample,clock=time.monotonic):
    started=clock();hardware=discover();display,sizes=dimensions(hardware,monitor)
    tests=[];warnings=list(hardware.get('warnings',[]))
    for route in ROUTES:
        route_sizes=[s for s in sizes if route!='av1' or s[1]<=1920 and s[2]<=1080]
        if route=='av1' and not route_sizes:
            from .session import RESOLUTIONS
            # An ultrawide display can still fit inside a 1080p bounding box.
            route_sizes=sorted([(key,w,h) for key,(w,h) in RESOLUTIONS.items() if key!='native'
                and w<=min(display['width'],1920) and h<=min(display['height'],1080)],key=lambda s:s[1]*s[2],reverse=True)[:1]
        for key,w,h in route_sizes:
            if cancel and cancel.is_set():raise InterruptedError('Local analysis cancelled')
            remaining=TIMEOUT-(clock()-started)
            if remaining<1:
                warnings.append('The quick-check time budget was reached; untested paths are not recommended.');break
            try:
                value=sample(project,route,w,h,min(4,remaining));value['resolution']=key;tests.append(value)
                # Keep testing lower sizes if this leaves insufficient room for capture.
                if value['slowest_ms']<=1000/60*.65:break
            except (OSError,ValueError,RuntimeError,subprocess.TimeoutExpired):
                tests.append({'route':route,'resolution':key,'width':w,'height':h,'supported':False})
                # An absent hardware API will not become available at a smaller size.
                if route in ('av1','h264-hardware'):break
        if clock()-started>=TIMEOUT:break
    return {'format':1,'hardware':hardware,'display':display,'samples':tests,
            'warnings':list(dict.fromkeys(warnings)),'elapsed_seconds':round(clock()-started,2),
            'scope':'Generated-frame encoder check; excludes capture, network, browser and picture-quality measurement.'}


def recommendations(report):
    from .profiles import PROFILES
    result={}
    for name,profile in PROFILES.items():
        route=next((r for r in profile['routes'] if any(t.get('supported') and t['route']==r for t in report['samples'])),None)
        if route is None:continue
        options=[]
        for sample in report['samples']:
            if not sample.get('supported') or sample['route']!=route:continue
            # 35% of the frame interval is left for work the encoder test excludes.
            ceiling=1000*.65/max(.1,sample['slowest_ms'])
            fps=max((f for f in FPS if f<=min(profile['fps'],ceiling)),default=5)
            if ceiling<5:continue
            estimate=max(8,math.ceil(sample['width']*sample['height']*fps*.20/1_000_000))
            bitrate=min(20 if route=='av1' else 50,next((r for r in (8,10,15,20,25,30,40,50) if r>=estimate),50))
            options.append({'resolution':sample['resolution'],'fps':fps,'bitrate_mbps':bitrate,
                            'width':sample['width'],'height':sample['height'],'slowest_ms':sample['slowest_ms']})
        if options:
            best=max(options,key=lambda o:(o['fps']>=profile['fps'],o['width']*o['height'],o['fps']))
            result[name]={**best,'profile':name,'route':route,'options':options,
                          'monitor':report['display']['number']}
    return result


def apply_recommendation(config,choice,report):
    """Only reviewed media defaults are changed; credentials/access/network survive."""
    from .host_config import validate
    expected=recommendations(report).get(choice.get('profile'))
    if not expected or choice not in [{**expected,**o} for o in expected['options']]:
        raise ValueError('Choose a measured recommendation from this analysis')
    value=copy.deepcopy(config)
    value['general']['profile']=choice['profile']
    value['video'].update(monitor=choice['monitor'],resolution=choice['resolution'],fps=choice['fps'],
                          bitrate_mbps=choice['bitrate_mbps'],preferred_codec='Auto',
                          h264_encoder='auto' if any(s.get('supported') and s['route']=='h264-hardware' for s in report['samples']) else 'software',
                          capture_backend='auto')
    needed={'h264-hardware':'H264','h264-software':'H264','av1':'AV1','vp9':'VP9'}
    supported={needed[s['route']] for s in report['samples'] if s.get('supported')}
    value['video']['allowed_codecs']=[c for c in ('H264','AV1','VP9','VP8') if c in supported or c=='VP8']
    return validate(value)


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--sample',choices=ROUTES)
    parser.add_argument('--width',type=int);parser.add_argument('--height',type=int)
    args=parser.parse_args()
    if args.sample:
        if not args.width or not args.height or args.width%2 or args.height%2 or not 2<=args.width<=3840 or not 2<=args.height<=2160:
            raise ValueError('Invalid bounded sample dimensions')
        print(json.dumps(encode_sample(args.sample,args.width,args.height)))
    else:print(json.dumps(analyze(Path(__file__).resolve().parent.parent)))


if __name__=='__main__':main()
