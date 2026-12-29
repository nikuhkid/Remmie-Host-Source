"""Versioned host configuration shared by the app and supervised host."""
import copy
import json
import re
from pathlib import Path

VERSION = 1
DEFAULTS = {
    "general": {"name": "Remmie host", "restart_delay": 20, "profile":"general"},
    "network": {"hostname": "", "caddy": "", "ice_servers": [{"urls": "stun:stun.cloudflare.com:3478"}],
                "mode":"public", "tailscale_hostname":"", "tailscale_executable":""},
    "access": {"password_verifier": None},
    "video": {"monitor": 1, "resolution": "1280x720", "fps": 20, "preferred_codec": "Auto",
              "allowed_codecs": ["VP8", "H264", "VP9", "AV1"], "capture_backend":"auto",
              "h264_encoder":"auto", "bitrate_mbps":20, "adaptive_fps":False},
    "sound": {"enabled": True, "device_id":"", "bitrate_kbps":192, "packet_ms":20, "application":"audio", "profile_defaults":True},
    "input": {"keyboard": True, "mouse": True, "immersive_keyboard":True, "immersive_mouse":True},
    "clipboard": {"enabled": True, "max_bytes": 8192, "interval": 0.75},
    "files": {"uploads": True, "downloads": True, "inbox": str(Path.home()/"Downloads"/"Remmie"), "limit_mib": 16384, "transfer_mbps":50, "unlimited":True},
}
NETWORK_ADDED={'mode','tailscale_hostname','tailscale_executable'}
FILES_ADDED={'unlimited'}
INPUT_ADDED={'immersive_keyboard','immersive_mouse'}
ADDED = {"general":{"profile"}, "video":{"capture_backend","h264_encoder","bitrate_mbps","adaptive_fps"},
         "sound":{"device_id","bitrate_kbps","packet_ms","application","profile_defaults"}, "files":{"transfer_mbps"}}


def validate(value, *, ready=False):
    # Additive migration is in memory only. Reading an installed v1 file never
    # rewrites it or invalidates the independent old supervisor's recovery copy.
    value = copy.deepcopy(value)
    if isinstance(value,dict):
        if isinstance(value.get('files'),dict):
            value['files'].setdefault('unlimited',True)
        if isinstance(value.get('input'),dict):
            for key in INPUT_ADDED:value['input'].setdefault(key,True)
        if isinstance(value.get('network'),dict):
            for key in NETWORK_ADDED:value['network'].setdefault(key,copy.deepcopy(DEFAULTS['network'][key]))
        for module,keys in ADDED.items():
            if isinstance(value.get(module),dict):
                for key in keys:value[module].setdefault(key,copy.deepcopy(DEFAULTS[module][key]))
    if not isinstance(value, dict) or type(value.get("version")) is not int or value.get("version") != VERSION:
        raise ValueError("Unsupported host configuration version")
    if set(value) != {"version", *DEFAULTS}:
        raise ValueError("Unknown or missing configuration modules")
    result = copy.deepcopy(value)
    for module, defaults in DEFAULTS.items():
        if not isinstance(value[module], dict) or set(value[module]) != set(defaults):
            raise ValueError(f"Unknown or missing {module} options")
    def integer(module, key, low, high):
        item = value[module][key]
        if type(item) is not int or not low <= item <= high:
            raise ValueError(f"{module}: {key} must be {low}–{high}")
    for module, keys in {"sound":["enabled","profile_defaults"], "video":["adaptive_fps"], "input":["keyboard","mouse","immersive_keyboard","immersive_mouse"],
                         "clipboard":["enabled"], "files":["uploads","downloads","unlimited"]}.items():
        for key in keys:
            if type(value[module][key]) is not bool:
                raise ValueError(f"{module}: {key} must be on or off")
    name = value["general"]["name"]
    if not isinstance(name,str) or not name.strip() or len(name)>80:
        raise ValueError("Host name must contain 1–80 characters")
    integer("general", "restart_delay", 5, 300)
    from .profiles import PROFILES
    if value["general"]["profile"] not in PROFILES:raise ValueError("Choose a supported profile")
    if value["video"]["capture_backend"] not in ("auto","gdi"):raise ValueError("Choose Auto DXGI or GDI capture")
    if value["video"]["h264_encoder"] not in ("auto","software"):raise ValueError("Choose automatic or software H264")
    integer("video","bitrate_mbps",1,50)
    integer("sound","bitrate_kbps",32,320)
    if type(value["sound"]["packet_ms"]) is not int or value["sound"]["packet_ms"] not in (10,20):raise ValueError("Choose 10 or 20 ms audio packets")
    if value["sound"]["application"] not in ("audio","voip","lowdelay"):raise ValueError("Choose a supported Opus mode")
    if not isinstance(value["sound"]["device_id"],str) or len(value["sound"]["device_id"])>512:raise ValueError("Invalid audio endpoint")
    integer("files","transfer_mbps",1,500)
    integer("video", "monitor", 1, 32)
    if value["video"]["fps"] not in (5,10,15,20,30,60) or type(value["video"]["fps"]) is not int:
        raise ValueError("Choose a supported FPS limit")
    from .session import RESOLUTIONS, Password
    if not isinstance(value["video"]["resolution"],str) or value["video"]["resolution"] not in RESOLUTIONS:
        raise ValueError("Choose a supported stream resolution")
    codecs = value["video"]["allowed_codecs"]
    if not isinstance(codecs,list) or not codecs or any(c not in ("VP8","H264","VP9","AV1") for c in codecs) or len(set(codecs))!=len(codecs):
        raise ValueError("Allow at least one supported video codec")
    preferred = value["video"]["preferred_codec"]
    if preferred != "Auto" and preferred not in codecs:
        raise ValueError("Preferred codec must also be allowed")
    integer("clipboard", "max_bytes", 256, 8192)
    interval = value["clipboard"]["interval"]
    if type(interval) not in (int,float) or not 0.25 <= interval <= 5:
        raise ValueError("Clipboard polling must be 0.25–5 seconds")
    integer("files", "limit_mib", 1, 16384)
    inbox = value["files"]["inbox"]
    if not isinstance(inbox,str) or not inbox or not Path(inbox).is_absolute():
        raise ValueError("Choose an absolute upload folder")
    hostname = value["network"]["hostname"]
    if not isinstance(hostname,str) or (hostname and (len(hostname)>253 or not all(re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?",label) for label in hostname.split(".")))):
        raise ValueError("Enter a DNS hostname without https://, paths or ports")
    caddy = value["network"]["caddy"]
    if not isinstance(caddy,str):
        raise ValueError("Choose the Caddy executable")
    network=value['network']
    if network['mode'] not in ('public','both','tailscale'):raise ValueError('Choose a supported network mode')
    from .tailnet import hostname as tailnet_hostname,ipv4 as tailnet_ipv4
    if not isinstance(network['tailscale_hostname'],str) or (network['tailscale_hostname'] and not (tailnet_hostname(network['tailscale_hostname']) or tailnet_ipv4(network['tailscale_hostname']))):
        raise ValueError('Enter this PC\'s full lowercase Tailscale .ts.net hostname or Tailscale IPv4 address')
    if not isinstance(network['tailscale_executable'],str) or (network['tailscale_executable'] and not Path(network['tailscale_executable']).is_absolute()):
        raise ValueError('Choose an absolute Tailscale executable path or leave it blank for the installed default')
    from .signaling import validate_ice_servers
    validate_ice_servers(value["network"]["ice_servers"])
    record = value["access"]["password_verifier"]
    if record is not None:
        Password.from_record(record)
    if ready:
        if record is None:raise ValueError('Set a local host password in Settings before starting sharing')
        if not Path(caddy).is_file():raise ValueError('The bundled Caddy executable is missing; repair the installation or choose it in Network')
        if network['mode']!='tailscale' and hostname:
            import ipaddress
            from .local_network import private_ipv4
            try:ip=ipaddress.ip_address(hostname)
            except ValueError:ip=None
            if ip is not None and not private_ipv4(hostname):
                raise ValueError('This version supports direct LAN/private IPv4 addresses; public-IP internet hosting is not enabled')
        if network['mode']!='public':
            if not network['tailscale_hostname']:raise ValueError('Detect or enter this PC\'s Tailscale hostname or IPv4 address')
            from .tailnet import executable
            if network['mode']=='tailscale':executable(network['tailscale_executable'])
    return result


def defaults():
    return {"version":VERSION, **copy.deepcopy(DEFAULTS)}


def load(path):
    path = Path(path)
    result=validate(json.loads(path.read_text("utf-8"))) if path.exists() else defaults()
    advanced=path.with_name("advanced-"+path.name)
    if advanced.exists():
        extra=json.loads(advanced.read_text("utf-8"))
        if not isinstance(extra,dict) or set(extra)!={"format","values"} or extra["format"]!=1 or not isinstance(extra["values"],dict):raise ValueError("Invalid advanced settings file")
        for module,values in extra["values"].items():
            if module not in ADDED or not isinstance(values,dict) or not set(values)<=ADDED[module]:raise ValueError("Unknown advanced setting")
            result[module].update(values)
    network=path.with_name('network-'+path.name)
    file_options=path.with_name('files-'+path.name)
    input_options=path.with_name('input-'+path.name)
    if input_options.exists():
        extra=json.loads(input_options.read_text('utf-8'))
        if not isinstance(extra,dict) or set(extra)!={'format','values'} or extra['format']!=1 or not isinstance(extra['values'],dict) or set(extra['values'])!=INPUT_ADDED:
            raise ValueError('Invalid input settings file')
        result['input'].update(extra['values'])
    if file_options.exists():
        extra=json.loads(file_options.read_text('utf-8'))
        if not isinstance(extra,dict) or set(extra)!={'format','values'} or extra['format']!=1 or not isinstance(extra['values'],dict) or set(extra['values'])!=FILES_ADDED:
            raise ValueError('Invalid file settings file')
        result['files'].update(extra['values'])
    if network.exists():
        extra=json.loads(network.read_text('utf-8'))
        if not isinstance(extra,dict) or set(extra)!={'format','values'} or extra['format']!=1 or not isinstance(extra['values'],dict) or set(extra['values'])!=NETWORK_ADDED:
            raise ValueError('Invalid network settings file')
        result['network'].update(extra['values'])
    return validate(result)


def save(path, value):
    from .supervisor import write_json
    from .supervisor import read_json
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    full=validate(value)
    base=copy.deepcopy(full)
    input_values={key:base['input'].pop(key) for key in INPUT_ADDED}
    file_values={key:base['files'].pop(key) for key in FILES_ADDED}
    network_values={key:base['network'].pop(key) for key in NETWORK_ADDED}
    extra={}
    for module,keys in ADDED.items():
        extra[module]={key:base[module].pop(key) for key in keys}
    # The independent 0.3 watcher/fallback can still read the base v1 file
    # after a new GUI saves advanced options. Never break that recovery path.
    advanced=path.with_name("advanced-"+path.name)
    network=path.with_name('network-'+path.name)
    file_options=path.with_name('files-'+path.name)
    input_options=path.with_name('input-'+path.name)
    # Keep new network fields out of the legacy advanced file too: an older
    # still-open GUI can save ordinary settings without erasing this sidecar.
    previous={p:read_json(p) if p.exists() else None for p in (advanced,network,file_options,input_options)}
    try:
        write_json(advanced,{"format":1,"values":extra})
        write_json(network,{'format':1,'values':network_values})
        write_json(file_options,{'format':1,'values':file_values})
        write_json(input_options,{'format':1,'values':input_values})
        write_json(path,base)
    except Exception:
        for old_path,old_value in previous.items():
            if old_value is None:old_path.unlink(missing_ok=True)
            else:write_json(old_path,old_value)
        raise


def changes(before, after):
    return [f"{module}.{key}" for module in DEFAULTS for key in DEFAULTS[module]
            if before[module][key] != after[module][key]]
