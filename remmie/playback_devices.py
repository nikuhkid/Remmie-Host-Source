"""Read-only Core Audio playback endpoint discovery; never opens a stream."""
import ctypes as C
from dataclasses import dataclass

from .audio import GUID, WindowsLoopback


@dataclass(frozen=True)
class PlaybackDevice:
    id: str
    name: str
    default: bool = False


class PropertyKey(C.Structure):
    _fields_ = [('fmtid', GUID), ('pid', C.c_ulong)]


class VariantValue(C.Union):
    # PROPVARIANT's largest non-decimal member includes a count and a pointer.
    _fields_ = [('text', C.c_void_p), ('storage', C.c_byte * (16 if C.sizeof(C.c_void_p)==8 else 8))]


class PropertyVariant(C.Structure):
    _fields_ = [('vt',C.c_ushort),('reserved1',C.c_ushort),('reserved2',C.c_ushort),
                ('reserved3',C.c_ushort),('value',VariantValue)]


FRIENDLY_NAME = PropertyKey(GUID('a45c254e-df1c-4efd-8020-67d146a850e0'),14)


def _identity(source, device):
    pointer=C.c_void_p()
    try:
        source.call(device,5,(C.POINTER(C.c_void_p),),(C.byref(pointer),))
        return C.wstring_at(pointer)
    finally:
        if pointer:source.ole.CoTaskMemFree(pointer)


def _name(source, device, fallback):
    store=C.c_void_p();value=PropertyVariant()
    try:
        source.call(device,4,(C.c_ulong,C.POINTER(C.c_void_p)),(0,C.byref(store)))
        source.call(store,5,(C.POINTER(PropertyKey),C.POINTER(PropertyVariant)),
                    (C.byref(FRIENDLY_NAME),C.byref(value)))
        return C.wstring_at(value.value.text) if value.vt==31 and value.value.text else fallback
    except OSError:
        return fallback
    finally:
        source.ole.PropVariantClear(C.byref(value))
        if store:source.call(store,2,check=False)


def list_playback_devices():
    """Return active rendering endpoints, with the multimedia default marked.

    Construct, enumerate and release COM on the caller's worker thread. Device
    names are local UI data, not diagnostics or remote-session telemetry.
    """
    source=WindowsLoopback();default_id='';default=C.c_void_p()
    try:
        source._com()
        source.ole.PropVariantClear.argtypes=(C.POINTER(PropertyVariant),)
        source.ole.PropVariantClear.restype=C.c_long
        try:
            source.call(source.enumerator,4,(C.c_int,C.c_int,C.POINTER(C.c_void_p)),(0,1,C.byref(default)))
            default_id=_identity(source,default)
        except OSError:
            pass  # An empty machine can have no default output.
        finally:
            if default:source.call(default,2,check=False)
        result=[]
        for identity in source.render_devices():
            device=C.c_void_p()
            try:
                source.call(source.enumerator,5,(C.c_wchar_p,C.POINTER(C.c_void_p)),(identity,C.byref(device)))
                result.append(PlaybackDevice(identity,_name(source,device,'Playback device'),identity==default_id))
            except OSError:
                continue  # A device can disappear during a refresh.
            finally:
                if device:source.call(device,2,check=False)
        return sorted(result,key=lambda d:(not d.default,d.name.casefold(),d.id))
    finally:
        source.close()


def playback_choices(devices):
    """Unique readable labels, retaining stable endpoint IDs as saved values."""
    result=[('Follow Windows default','')]
    counts={}
    for device in devices:
        base=device.name+(' · Windows default' if device.default else '')
        counts[base]=counts.get(base,0)+1
        label=base if counts[base]==1 else f'{base} ({counts[base]})'
        while any(existing==label for existing,_ in result):label+=' ·'
        result.append((label,device.id))
    return result
