"""Inspectable mode defaults over the existing engine, within owner limits."""
from copy import deepcopy

PROFILES = {
    "general": {"fps":30, "buffer_ms":40, "transfer_mbps":20,
                "codecs":("H264","VP9"), "routes":('h264-software','vp9'),
                "audio":{"bitrate_kbps":192,"packet_ms":20,"application":"audio"}},
    "gaming": {"fps":60, "buffer_ms":0, "transfer_mbps":0,
               "codecs":("H264","AV1","VP9"), "routes":('h264-hardware','av1','h264-software','vp9'),
               "audio":{"bitrate_kbps":192,"packet_ms":10,"application":"lowdelay"}},
    "media": {"fps":60, "buffer_ms":100, "transfer_mbps":0,
              "codecs":("AV1","H264","VP9"), "routes":('av1','h264-software','vp9'),
              "audio":{"bitrate_kbps":256,"packet_ms":20,"application":"audio"}},
    "office": {"fps":30, "buffer_ms":40, "transfer_mbps":20,
               "codecs":("VP9",), "routes":('vp9',),
               "audio":{"bitrate_kbps":192,"packet_ms":20,"application":"audio"}},
}


def files_allowed(profile):
    return profile in ('general','office')


def receiver_candidates(available, configurations, width, height, fps):
    """Prefer confirmed codecs preserving the requested tuple before mode ordering."""
    if not isinstance(configurations,dict) or len(configurations)>4 or set(configurations)-{'AV1','H264','VP8','VP9'}:
        raise ValueError('Invalid receiver capability map')
    for c in configurations.values():
        if not isinstance(c,dict) or set(c)!={'width','height','fps'}:
            raise ValueError('Invalid receiver configuration')
        w,h,f=(c[k] for k in ('width','height','fps'))
        if any(type(v) is not int for v in (w,h,f)) or not 2<=w<=3840 or not 2<=h<=2160 or w%2 or h%2 or f not in (5,10,15,20,30,60):
            raise ValueError('Invalid receiver configuration bounds')
    preserving=[name for name in available if name in configurations and
                configurations[name]['width']>=width and configurations[name]['height']>=height and configurations[name]['fps']>=fps]
    return preserving or available


def settings(name, max_fps):
    if not isinstance(name,str) or name not in PROFILES: raise ValueError("Choose General, Gaming, Media or Office")
    return {**deepcopy(PROFILES[name]), "fps":min(PROFILES[name]["fps"],max_fps)}


def audio_settings(name, owner):
    """Explicit owner audio settings override mode presets when opted out."""
    values=settings(name,60)["audio"] if owner.get("profile_defaults",True) else owner
    return {key:values.get(key,default) for key,default in
            (("bitrate_kbps",192),("packet_ms",20),("application","audio"))}


ROUTES = {
    'h264-hardware':{'codec':'H264','encoder':'hardware','label':'H264 · Hardware'},
    'h264-software':{'codec':'H264','encoder':'software','label':'H264 · Software'},
    'av1':{'codec':'AV1','encoder':'hardware','label':'AV1'},
    'vp9':{'codec':'VP9','encoder':'software','label':'VP9'},
    'vp8':{'codec':'VP8','encoder':'software','label':'VP8 · Manual only'},
}


def route_support(host):
    """Advertise only installed backends permitted by the host's codec policy."""
    policy=getattr(host,'policy',None);backends=getattr(host,'codec_backends',{})
    allowed=policy['video']['allowed_codecs'] if policy else list(('H264','AV1','VP9','VP8'))
    return {key:(value['codec'] in allowed and
        (getattr(host,'h264_hardware',False) if key=='h264-hardware' else
         value['codec'] in backends if key in ('av1','vp9') else True))
        for key,value in ROUTES.items()}


def profile_capabilities(host):
    return {'profileRoutes':{name:list(values['routes']) for name,values in PROFILES.items()},
            'profileAutomatic':not getattr(host,'policy',None) or host.policy['video']['preferred_codec']=='Auto',
            'videoRouteSupport':route_support(host),'automaticBandwidthBudget':True}


def choose_route(name, offered, allowed, *, preferred="Auto", width=1280,
                 height=720, fps=30, av1_level=5, hardware_h264=False,
                 requested=None, manual_encoder=None):
    """Choose an explicit encoder route. VP8 never enters an automatic chain."""
    settings(name,60)
    common=set(offered)&set(allowed)
    if preferred!="Auto" and preferred in common:
        if preferred=='H264':
            if manual_encoder not in (None,'hardware','software'):raise ValueError('Choose a supported H264 encoder')
            if manual_encoder=='hardware' and not hardware_h264:raise ValueError('Hardware H264 is unavailable or disabled')
            key='h264-hardware' if hardware_h264 and manual_encoder!='software' else 'h264-software'
        else:key=preferred.lower()
        return {**ROUTES[key],'id':key,'reason':'Explicit codec preference'}
    if preferred!='Auto':raise ValueError('The requested codec is not permitted or mutually supported')
    order=list(PROFILES[name]['routes'])
    if requested is not None:
        if requested not in order:raise ValueError('This encoder route is outside the selected profile order')
        order=order[order.index(requested):]
    from .video_codecs import av1_limits
    limits=av1_limits(av1_level,width,height)
    av1_fits=width<=limits["width"] and height<=limits["height"] and fps<=limits["fps"]
    for key in order:
        route=ROUTES[key]
        if route['codec'] not in common or key=='h264-hardware' and not hardware_h264:continue
        if key=='av1' and not av1_fits:continue
        return {**route,'id':key,'reason':f'{name.title()} profile order'}
    raise ValueError(f'{name.title()} automatic encoder order has no supported route for this size/FPS. Choose a codec manually or another profile.')


def choose_codec(name,offered,allowed,**options):
    route=choose_route(name,offered,allowed,**options)
    return route['codec'],route['reason']


class PointerState:
    """Latest state lane; cumulative relative movement survives lost datagrams."""
    def __init__(self):
        self.epoch = None
        self.sequence = -1
        self.x = self.y = 0

    def reset(self, epoch):
        if not isinstance(epoch,str) or not 1<=len(epoch)<=64: return False
        self.epoch,self.sequence,self.x,self.y = epoch,-1,0,0
        return True

    def apply(self, message, device, bounds):
        import math
        sequence = message.get("seq")
        if (message.get("epoch") != self.epoch or type(sequence) is not int
                or not self.sequence < sequence < 2**53): return False
        if message.get("relative") is True:
            x,y = message.get("totalX"),message.get("totalY")
            if any(type(v) is not int or abs(v)>2**40 for v in (x,y)): return False
            dx,dy=x-self.x,y-self.y
            if abs(dx)>65534 or abs(dy)>65534:
                self.x,self.y=x,y
                self.sequence=sequence
                return False
            while dx or dy:
                step_x,step_y=max(-32767,min(32767,dx)),max(-32767,min(32767,dy))
                device.apply({"type":"relative-move","dx":step_x,"dy":step_y},bounds)
                dx-=step_x;dy-=step_y
            self.x,self.y=x,y
        else:
            x,y=message.get("x"),message.get("y")
            if any(type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=1 for v in (x,y)):return False
            device.apply({"type":"move","x":x,"y":y},bounds)
        self.sequence=sequence
        return True
