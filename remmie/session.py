import asyncio
import hashlib
import hmac
import json
import logging
import secrets
import time
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from fractions import Fraction
from pathlib import Path

from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
from aiortc import VideoStreamTrack
from aiortc.mediastreams import MediaStreamError
from .profiles import PROFILES


LOG = logging.getLogger(__name__)
AUTH_TIMEOUT = 45
HEARTBEAT_TIMEOUT = 45
INPUT_RELEASE_TIMEOUT = 12
SIGNAL_TIMEOUT = 20
SDP_LIMIT = 32768
CONTROL_LABEL = "remmie-control-v1"
RESOLUTIONS = {"native": (7680, 7680), **{f"{w}x{h}": (w, h) for w, h in (
    (3840,2160), (3840,1600), (3440,1440), (2560,1600), (2560,1440), (2560,1080),
    (1920,1200), (1920,1080), (1680,1050), (1600,1200), (1600,900), (1366,768),
    (1280,1024), (1280,800), (1280,720), (1024,768), (960,540), (640,360))}}



class SessionError(Exception):
    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


def description(value, expected_type):
    if not isinstance(value, dict) or value.get("type") != expected_type:
        raise SessionError(f"Expected a WebRTC {expected_type}", 400)
    sdp = value.get("sdp")
    if not isinstance(sdp, str) or not 1 <= len(sdp) <= SDP_LIMIT:
        raise SessionError("Invalid session description", 400)
    return {"type": expected_type, "sdp": sdp}


class Password:
    def __init__(self, value):
        encoded = value.encode("utf-8")
        if len(value) < 8 or len(encoded) > 256:
            raise ValueError("Use at least eight characters and at most 256 UTF-8 bytes")
        self.salt = secrets.token_bytes(16)
        self.verifier = self._derive(encoded)

    def record(self):
        return {"scheme":"scrypt-v1", "salt":self.salt.hex(), "verifier":self.verifier.hex()}

    @classmethod
    def from_record(cls, record):
        if not isinstance(record,dict) or set(record)!={"scheme","salt","verifier"} or record.get("scheme")!="scrypt-v1":
            raise ValueError("Invalid password verifier")
        try:
            salt, verifier = bytes.fromhex(record["salt"]), bytes.fromhex(record["verifier"])
        except (TypeError,ValueError):
            raise ValueError("Invalid password verifier") from None
        if len(salt)!=16 or len(verifier)!=32:
            raise ValueError("Invalid password verifier")
        result = cls.__new__(cls)
        result.salt, result.verifier = salt, verifier
        return result

    def _derive(self, encoded):
        return hashlib.scrypt(encoded, salt=self.salt, n=2**14, r=8, p=1, dklen=32)

    def matches(self, value):
        if not isinstance(value, str):
            return False
        try:
            encoded = value.encode("utf-8")
        except UnicodeError:
            return False
        return 8 <= len(value) and len(encoded) <= 256 and hmac.compare_digest(
            self.verifier, self._derive(encoded)
        )


class DesktopTrack(VideoStreamTrack):
    def __init__(self, capture, frames_per_second, on_error, on_state=None, recovery_timeout=8, recovery_interval=.1):
        super().__init__()
        self.capture = capture
        self.on_error = on_error
        self.on_state = on_state or (lambda state:None)
        self.recovery_timeout,self.recovery_interval=recovery_timeout,recovery_interval
        self.recovering=False
        self.recovery_count=0
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="remmie-capture")
        self.ready = asyncio.Event()
        self.interval = 1 / frames_per_second
        self.bounds = None
        self.started_at = None
        self.next_frame = 0
        self.last_pts = -1
        self.changing_monitor = False
        from .metrics import Timings
        self.timings = Timings()

    async def recv(self):
        await self.ready.wait()
        if self.readyState != "live":
            raise MediaStreamError
        loop = asyncio.get_running_loop()
        now = loop.time()
        if self.started_at is None:
            self.started_at = now
            self.next_frame = now
        if self.next_frame > now:
            await asyncio.sleep(self.next_frame - now)
        # Keep the cadence when a Windows timer wakes late; do not accumulate drift.
        self.next_frame = max(self.next_frame + self.interval, loop.time())
        failed_at=None
        while self.readyState=="live":
            try:
                capture_started=time.perf_counter()
                frame,bounds=await loop.run_in_executor(self.executor,self.capture.grab)
                self.timings.add((time.perf_counter()-capture_started)*1000)
                if not self.changing_monitor:self.bounds=bounds
                if self.recovering:
                    self.recovering=False
                    self.on_state("available")
                    LOG.info("Desktop capture recovered without replacing the session")
                break
            except OSError as error:
                self.bounds=None
                if failed_at is None:
                    failed_at=loop.time();self.recovering=True;self.recovery_count+=1
                    LOG.warning("Desktop capture temporarily unavailable: %s",error)
                    self.on_state("unavailable")
                if loop.time()-failed_at>=self.recovery_timeout:
                    self.on_error("The host display is still unavailable. Reconnecting automatically.")
                    raise MediaStreamError from None
                await asyncio.sleep(self.recovery_interval)
            except Exception:
                LOG.exception("Desktop capture failed")
                self.bounds=None
                self.on_error("Desktop capture failed. Reconnecting automatically.")
                raise MediaStreamError from None
        else:raise MediaStreamError

        pts = round((loop.time() - self.started_at) * 90000)
        self.last_pts = max(pts, self.last_pts + 1)
        frame.pts = self.last_pts
        frame.time_base = Fraction(1, 90000)
        return frame

    async def displays(self):
        return await asyncio.get_running_loop().run_in_executor(
            self.executor, self.capture.describe_displays,
        )

    async def select_monitor(self, number):
        self.changing_monitor = True
        self.bounds = None
        try:
            return await asyncio.get_running_loop().run_in_executor(
                self.executor, self.capture.select_monitor, number,
            )
        finally:
            self.bounds = None
            self.changing_monitor = False

    async def set_resolution(self, width, height):
        await asyncio.get_running_loop().run_in_executor(
            self.executor, self.capture.set_resolution, width, height)

    async def shutdown(self):
        self.stop()
        self.ready.set()
        try:
            await asyncio.get_running_loop().run_in_executor(self.executor, self.capture.close)
        finally:
            self.executor.shutdown(wait=False)


class DesktopSession:
    def __init__(self, manager, network_mode='public'):
        self.manager = manager
        self.network_mode=network_mode
        self.connection_method = 'direct'
        self.attempt_id = secrets.token_urlsafe(24)
        self.cancel_key = None
        self.peer = RTCPeerConnection(RTCConfiguration(
            iceServers=[RTCIceServer(**server) for server in manager.ice_servers] if network_mode in ('public','relay') else []
        ))
        self.track = DesktopTrack(manager.capture_factory(), manager.fps, self.capture_failed,self.capture_state)
        self.audio = None
        self.resolution = f"{getattr(self.track.capture, 'max_width', 1280)}x{getattr(self.track.capture, 'max_height', 720)}"
        self.native_download = None
        self.channel = None
        self.authenticated = False
        self.connected_at = None
        self.auth_task = None
        self.close_task = None
        self.control_task = None
        self.control_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="remmie-clipboard")
        self.last_heartbeat = time.monotonic()
        self.watchdog = asyncio.create_task(self.check_liveness())
        self.clipboard_task = None
        self.clipboard_lock = asyncio.Lock()
        self.clipboard_last = None
        self.file_token = None
        self.speed_token = None
        self.file_tasks = set()
        self.upload_ticket = self.download_ticket = None
        self.video_codec = None
        self.video_backend = None
        self.video_limits = None
        self.encoder = None
        self.direct_text = False
        self.last_text_id = 0
        self.audio_settings = None
        self.codec_reason = "Mutual negotiation"
        self.max_fps = 60
        self.keyframe_repairs = 0
        self.handover_token = secrets.token_urlsafe(32)
        self.handover_from = None
        self.superseded = False
        from .profiles import PointerState
        self.pointer_state = PointerState()
        self.pointer_channel = None
        from .bandwidth_probe import BandwidthProbe
        self.bandwidth_probe = BandwidthProbe(self)
        self.profile = manager.policy["general"].get("profile","general") if manager.policy else "general"
        self.probe_process = None
        self.presented = False
        self.requested_fps = min(manager.fps,60)
        self.viewer_id=secrets.token_urlsafe(24)
        self.allow_control=True
        self.permissions=manager.permission_defaults()
        self.peer.on("datachannel", self.accept_channel)
        self.peer.on("connectionstatechange", self.connection_changed)

    def accept_channel(self, channel):
        if channel.label == 'remmie-files-v1':
            from .file_channel import FileChannel
            FileChannel(self,channel)
            return
        if channel.label == 'remmie-bandwidth-v1':
            self.bandwidth_probe.attach(channel)
            return
        if channel.label == "remmie-pointer-v1" and self.pointer_channel is None and not channel.ordered and channel.maxRetransmits == 0:
            self.pointer_channel = channel
            channel.on("message",self.receive_pointer)
            return
        if self.channel is not None or channel.label != CONTROL_LABEL:
            channel.close()
            return
        self.channel = channel
        channel.on("message", self.receive)
        channel.on("close", lambda: self.end())

    def connection_changed(self):
        if self.peer.connectionState in ("failed", "closed"):
            self.end()

    def send(self, kind, **fields):
        if self.channel and self.channel.readyState == "open":
            self.channel.send(json.dumps({"type": kind, **fields}, ensure_ascii=False))

    def receive(self, raw):
        if self.close_task or not isinstance(raw, str) or len(raw) > 65536:
            return
        try:
            message = json.loads(raw)
        except (ValueError, RecursionError):
            return
        if not isinstance(message, dict):
            return
        kind = message.get("type")
        if not self.authenticated:
            if kind == "auth" and self.auth_task is None:
                self.auth_task = asyncio.create_task(self.authenticate(message.get("password")))
            return
        if self.handover_from and self.manager.active is not self and kind not in ("ping","disconnect","handover-commit","monitors-get","video-settings"):
            return
        if kind == "ping":
            self.last_heartbeat = time.monotonic()
            self.send("pong",timings={"backend":getattr(self.track.capture,"backend","CPU"),"capture":self.track.timings.report(),
                                     "encode":self.encoder.timings.report() if hasattr(self.encoder,"timings") else None,
                                     "video":self.encoder.report() if hasattr(self.encoder,"report") else None})
        elif kind == "disconnect":
            self.end()
        elif kind == "handover-commit" and self.handover_from:
            asyncio.create_task(self.manager.commit_handover(self))
        elif kind == "pointer-reset" and self.manager.active is self:
            self.pointer_state.reset(message.get("epoch"))
        elif kind == "receiver-report" and self.manager.active is self:
            self.adapt(message)
        elif kind == "viewer-presented":
            self.presented=True
            self.manager.connection_attempts.record(self.attempt_id, self.connection_method, 'connected')
        elif kind == "connection-attempts" and self.manager.active is self:
            self.manager.connection_attempts.import_client(message.get('attempts'))
        elif kind == "text-input":
            self.receive_text(message)
        elif kind == "relative-cursor":
            if (self.manager.active is self and self.manager.allow_input and self.permissions["mouse"]
                    and (message.get('enabled') is False or self.manager.input_policy['immersive_mouse'])
                    and type(message.get("enabled")) is bool
                    and hasattr(self.track.capture, "set_relative_cursor")):
                self.track.capture.set_relative_cursor(message["enabled"])
        elif kind in ("monitors-get", "monitor-select", "clipboard-get", "clipboard-set", "clipboard-sync", "video-settings", "probe-start", "probe-stop", "bandwidth-apply"):
            self.start_control(message)
        elif self.manager.active is self and self.manager.allow_input and self.track.bounds is not None:
            try:
                from .input_policy import permitted
                if not permitted(message,self.permissions,self.manager.input_policy):return
                if self.permissions["mouse"] and isinstance(message.get("pointer"),dict):
                    if not message['pointer'].get('relative') or self.manager.input_policy['immersive_mouse']:
                        self.pointer_state.apply(message["pointer"],self.manager.input_device,self.track.bounds)
                self.manager.input_device.apply(message, self.track.bounds)
            except OSError:
                LOG.exception("Windows input injection failed")
                self.send("input-error", message="Windows refused that input.")

    def receive_pointer(self, raw):
        if not self.authenticated or self.manager.active is not self or self.close_task or not self.manager.allow_input or not self.permissions["mouse"] or not self.manager.input_policy['mouse'] or self.track.bounds is None:return
        if not isinstance(raw,str) or len(raw)>1024:return
        try:
            message=json.loads(raw)
            if isinstance(message,dict):
                if message.get('relative') and not self.manager.input_policy['immersive_mouse']:return
                self.pointer_state.apply(message,self.manager.input_device,self.track.bounds)
                if self.pointer_channel.readyState=="open":
                    self.pointer_channel.send(json.dumps({"epoch":self.pointer_state.epoch,"seq":self.pointer_state.sequence}))
        except (ValueError,TypeError,OSError):pass

    def receive_text(self, message):
        request_id = message.get('id')
        if type(request_id) is not int or not 0 < request_id <= 9007199254740991:
            return
        if request_id <= self.last_text_id:
            self.send('text-result', id=request_id, ok=False, message='Text edit already handled or out of order')
            return
        self.last_text_id = request_id
        try:
            if (not self.direct_text or self.manager.active is not self or not self.manager.allow_input
                    or not self.permissions['keyboard'] or not self.manager.input_policy['keyboard'] or self.track.bounds is None or self.track.recovering):
                raise ValueError('Direct typing is unavailable for this session')
            text, erase, keys = message.get('text', ''), message.get('erase', 0), message.get('keys', [])
            from .text_input import validate_edit
            validate_edit(text, erase, keys)
            # Keep the same ordered input dispatch as mouse/key messages. The
            # bridge sends one bounded native batch, avoiding clipboard writes
            # and async text arriving after a later focus-changing mouse click.
            self.manager.input_device.text_input(text=text, erase=erase, keys=keys)
            self.send('text-result', id=request_id, ok=True)
        except (OSError, ValueError, UnicodeError) as error:
            self.send('text-result', id=request_id, ok=False, message=str(error))

    def adapt(self,message):
        if not self.manager.policy or not self.manager.policy["video"].get("adaptive_fps"):return
        now=time.monotonic()
        if now-getattr(self,"adapted_at",0)<4:return
        loss,buffer=message.get("loss"),message.get("buffer")
        if any(type(v) not in (int,float) or not __import__('math').isfinite(v) or v<0 for v in (loss,buffer)):return
        self.adapted_at=now
        current=round(1/self.track.interval)
        choices=[f for f in (5,10,15,20,30,60) if f<=self.requested_fps]
        if loss>2 or buffer>150:target=max(5,next((f for f in reversed(choices) if f<current),5))
        elif loss<.5 and buffer<50:target=next((f for f in choices if f>current),current)
        else:return
        self.track.interval=1/target
        self.send("video-settings",fps=target,resolution=self.resolution,profile=self.profile,adaptive=True)

    def start_control(self, message):
        if self.control_task is not None:
            self.send("control-error", operation=message["type"], message="A desktop operation is still in progress.")
            return
        self.control_task = asyncio.create_task(self.control(message))

    async def control(self, message):
        kind = message["type"]
        try:
            if kind in ("probe-start","probe-stop"):
                if self.probe_process:
                    if self.probe_process.returncode is None:self.probe_process.terminate()
                    await self.probe_process.wait();self.probe_process=None
                if kind=="probe-start":
                    if self.manager.active is not self or not self.manager.allow_input or not self.permissions["keyboard"] or self.manager.desktop_locked() or not self.track.bounds:
                        raise ValueError("The input test requires an unlocked, controlled desktop")
                    self.probe_process=await asyncio.create_subprocess_exec(sys.executable,"-B","-m","remmie.latency_probe",
                        *map(str,self.track.bounds),cwd=Path(__file__).resolve().parent.parent,
                        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,creationflags=0x08000000)
                    line=await asyncio.wait_for(self.probe_process.stdout.readline(),3)
                    if not line:raise ValueError("The test window could not open; its F13 hotkey may be unavailable.")
                    target=json.loads(line)
                    self.send("probe-ready",**target)
            elif kind == 'bandwidth-apply':
                from .bandwidth_policy import apply_completed_probe
                self.send('bandwidth-applied',**apply_completed_probe(self,message))
            elif kind == "video-settings":
                from .profiles import settings
                profile=message.get("profile",self.profile)
                profile_settings=settings(profile,self.max_fps)
                if profile!=self.profile:
                    raise ValueError("Changing mode requires the updated viewer so video and audio can swap together")
                fps = message.get("fps", round(1 / self.track.interval))
                if "profile" in message:fps=profile_settings["fps"]
                if type(fps) is not int or fps not in (5, 10, 15, 20, 30, 60):
                    raise ValueError("Choose a supported FPS limit")
                if fps > self.max_fps:
                    raise ValueError(f"This {self.video_codec} session supports at most {self.max_fps} FPS")
                resolution = message.get("resolution", self.resolution)
                if "resolution" in message:
                    if not hasattr(self.track.capture, "set_resolution"):
                        raise ValueError("This host cannot change stream resolution")
                    if not isinstance(resolution, str) or resolution not in RESOLUTIONS:
                        raise ValueError("Choose a supported stream resolution")
                    width, height = RESOLUTIONS[resolution]
                    if self.manager.policy:
                        maximum = RESOLUTIONS[self.manager.policy["video"]["resolution"]]
                        if resolution != "native" and (width>maximum[0] or height>maximum[1]):
                            raise ValueError("Resolution exceeds the host's configured limit")
                        width,height = min(width,maximum[0]),min(height,maximum[1])
                    if self.video_codec == "AV1":
                        limit = self.video_limits
                        if resolution != "native" and (width > limit["width"] or height > limit["height"]):
                            raise ValueError(f"This AV1 receiver supports up to {limit['width']}x{limit['height']}")
                        width, height = min(width, limit["width"]), min(height, limit["height"])
                    await self.track.set_resolution(width, height)
                    self.resolution = resolution
                self.track.interval = 1 / fps
                self.requested_fps=fps
                self.profile=profile
                self.track.next_frame = asyncio.get_running_loop().time()
                self.send("video-settings", fps=fps, resolution=self.resolution,profile=self.profile,bufferMs=profile_settings["buffer_ms"])
            elif kind in ("monitors-get", "monitor-select"):
                if not hasattr(self.track.capture, "describe_displays"):
                    raise ValueError("This host does not support display selection")
                if kind == "monitor-select":
                    self.manager.input_device.release_all()
                    state = await self.track.select_monitor(message.get("id"))
                else:
                    state = await self.track.displays()
                self.send("monitors", **state)
            else:
                if self.manager.clipboard is None or not self.permissions["clipboard"] or self.manager.desktop_locked():
                    raise ValueError("Clipboard sharing is unavailable on this host")
                loop = asyncio.get_running_loop()
                async with self.clipboard_lock:
                    if kind in ("clipboard-set", "clipboard-sync"):
                        text = message.get("text")
                        if not isinstance(text, str) or "\x00" in text or len(text.encode("utf-8")) > self.manager.clipboard_limit:
                            raise ValueError("Clipboard text exceeds the host limit or contains a null character")
                        await loop.run_in_executor(self.control_executor, self.manager.clipboard.set_text, text)
                        self.clipboard_last = text
                        if message.get("paste") is True and hasattr(self.manager.input_device, "shortcut"):
                            self.manager.input_device.shortcut("paste")
                        self.send("clipboard-synced" if kind == "clipboard-sync" else "clipboard-set", text=text)
                    else:
                        text = await loop.run_in_executor(self.control_executor, self.manager.clipboard.get_text)
                        if len(text.encode("utf-8")) > self.manager.clipboard_limit:
                            raise ValueError("Clipboard exceeds the configured limit")
                        self.send("clipboard-text", text=text)
        except (OSError, ValueError, UnicodeError,TimeoutError) as error:
            self.send("control-error", operation=kind, message=str(error))
        finally:
            self.control_task = None

    def mode_settings(self):
        from .profiles import settings
        values=settings(self.profile,self.max_fps)
        policy=self.manager.policy
        return {"bufferMs":values["buffer_ms"], "fps":round(1/self.track.interval),
                "fileTransferMbps":min(values["transfer_mbps"],policy["files"].get("transfer_mbps",50)) if policy else None}

    async def authenticate(self, value):
        if not await asyncio.to_thread(self.manager.password.matches, value):
            self.manager.retry_at = time.monotonic() + 2
            self.send("denied", message="Incorrect Remmie password.")
            await asyncio.sleep(0.35)
            self.end()
            return
        if self.close_task:
            return
        self.authenticated = True
        self.direct_text = bool(self.manager.allow_input and hasattr(self.manager.input_device, 'text_input')
                                and getattr(self.manager.input_device, 'direct_text', False))
        self.connected_at = time.monotonic()
        self.last_heartbeat = time.monotonic()
        if self.manager.files is not None:
            self.file_token = secrets.token_urlsafe(32)
        self.speed_token = secrets.token_urlsafe(32)
        self.send("ready", input=self.manager.allow_input and (self.permissions["keyboard"] or self.permissions["mouse"]), fileToken=self.file_token, fps=round(1 / self.track.interval),
                  speedToken=self.speed_token,
                  permissions=self.permissions.copy(),
                  inputOptions=self.manager.input_options(),
                  handoverToken=self.handover_token, handoverCandidate=self.handover_from is not None,
                  profile=self.profile,
                  profileSettings=self.mode_settings(), audioSettings=self.audio_settings,
                  codecReason=self.codec_reason,
                  videoLimits=self.video_limits,
                  videoCodec=self.video_codec, encoder=self.video_backend or self.manager.codec_backends.get(self.video_codec, "CPU"), maxFPS=self.max_fps,
                  videoRoute=getattr(self,'video_route',None),automaticProfile=getattr(self,'automatic_profile',False),
                  profileRouteOrder=list(PROFILES[self.profile]['routes']),
                  bandwidthBudget=getattr(self,'bandwidth_budget',None),
                  resolution=self.resolution, resolutions=[key for key, (w, h) in RESOLUTIONS.items()
                    if (self.video_codec != "AV1" or key == "native" or (w <= self.video_limits["width"] and h <= self.video_limits["height"]))
                    and (not self.manager.policy or key == "native" or (w<=RESOLUTIONS[self.manager.policy["video"]["resolution"]][0]
                         and h<=RESOLUTIONS[self.manager.policy["video"]["resolution"]][1]))], features={
            "clipboard": self.permissions["clipboard"],
            "clipboardSync": self.permissions["clipboard"],
            "videoSettings": True,
            "resolutions": hasattr(self.track.capture, "set_resolution"),
            "audio": self.audio is not None and self.permissions["sound"],
            "browserDownloads": self.manager.files is not None and self.network_mode != 'relay',
            "files": (self.permissions["uploads"] or self.permissions["downloads"]) and self.profile in ('general','office'),
            "fileDataChannel":self.manager.files is not None,
            "fileLimit":self.manager.files.limit if self.manager.files else None,
            "filesModeAllowed":self.profile in ('general','office'),
            "videoProbe":True,
            "monitors": hasattr(self.track.capture, "describe_displays"),
            "relativeMouse": self.manager.allow_input and getattr(self.manager.input_device, "relative_mouse", False),
            "relativeCursor": hasattr(self.track.capture, "set_relative_cursor"),
            "connectionMethods": True,
            "bandwidthProbe": True,
            'profileFallbacks':True,'automaticBandwidthBudget':True,
            "shortcuts": self.manager.allow_input and hasattr(self.manager.input_device, "shortcut"),
            "directText": self.direct_text,
            "connectionPath":self.network_mode,
            "heartbeat": True,
            "pointerState":True, "profiles":True, "profileDefaults":True, "hostTimings":True,
            "inputProbe":self.manager.allow_input and self.permissions["keyboard"] and sys.platform=="win32",
            "speedTest":getattr(self.manager,"speed_test",None) is not None and not self.manager.desktop_locked() and self.network_mode != 'relay',
            **self.input_features(),
        })
        self.track.ready.set()
        self.manager.connection_attempts.record(self.attempt_id, self.connection_method, 'authenticated')
        self.send('connection-method', method=self.connection_method, attempt=self.attempt_id)
        if self.audio:
            self.audio.ready.set()
        if self.manager.clipboard is not None and self.handover_from is None:
            self.clipboard_task = asyncio.create_task(self.watch_clipboard())
        if hasattr(self.track.capture, "describe_displays"):
            self.start_control({"type": "monitors-get"})
        LOG.info("Viewer authenticated")

    def input_features(self):
        policy=self.manager.input_policy;device=self.manager.input_device
        return {'immersiveKeyboard':bool(self.manager.allow_input and self.permissions['keyboard'] and policy['immersive_keyboard']),
                'relativeMouse':bool(self.manager.allow_input and self.permissions['mouse'] and policy['immersive_mouse'] and getattr(device,'relative_mouse',False)),
                'shortcuts':bool(self.manager.allow_input and self.permissions['keyboard'] and policy['immersive_keyboard'] and hasattr(device,'shortcut')),
                'directText':bool(self.direct_text and self.permissions['keyboard']),
                'inputProbe':bool(self.manager.allow_input and self.permissions['keyboard'] and sys.platform=='win32')}

    def send_input_permissions(self):
        self.send('permissions',permissions=self.permissions.copy(),inputOptions=self.manager.input_options(),inputFeatures=self.input_features())

    async def watch_clipboard(self):
        baseline = False
        while True:
            try:
                if not self.permissions["clipboard"] or self.manager.desktop_locked():
                    baseline=False
                    await asyncio.sleep(self.manager.clipboard_interval)
                    continue
                async with self.clipboard_lock:
                    text = await asyncio.get_running_loop().run_in_executor(
                        self.control_executor, self.manager.clipboard.get_text)
                    if len(text.encode("utf-8")) > self.manager.clipboard_limit:
                        raise ValueError("Clipboard exceeds the configured limit")
                    if baseline and text != self.clipboard_last:
                        self.send("clipboard-sync", text=text)
                    self.clipboard_last = text
                    baseline = True
            except (OSError, ValueError, UnicodeError):
                # Images/files/oversized text are left on the native clipboard untouched.
                baseline = True
            await asyncio.sleep(self.manager.clipboard_interval)

    async def check_liveness(self):
        try:
            await asyncio.wait_for(self.track.ready.wait(), AUTH_TIMEOUT)
        except TimeoutError:
            self.end()
            return
        released = False
        while True:
            await asyncio.sleep(2)
            if self.handover_from and self.connected_at and time.monotonic()-self.connected_at>20:
                self.end()
                return
            silence = time.monotonic() - self.last_heartbeat
            if self.manager.active is self and silence > INPUT_RELEASE_TIMEOUT and not released:
                try:
                    self.manager.input_device.release_all()
                except OSError:
                    LOG.exception("Could not release input after heartbeat loss")
                released = True
            elif silence <= INPUT_RELEASE_TIMEOUT:
                released = False
            if silence > HEARTBEAT_TIMEOUT:
                self.end()
                return

    def capture_state(self,state):
        if self.close_task:return
        if state=="unavailable" and self.manager.active is self:
            with suppress(OSError):self.manager.input_device.release_all()
        self.send("capture-state",state=state)

    def capture_failed(self, message):
        self.send("capture-retry", message=message)
        self.end()

    def audio_state(self, state):
        if not self.close_task:
            self.send("audio-state", state=state)

    def encoding_failed(self, name):
        if not self.close_task:
            if getattr(self,'route_protocol',False) and getattr(self,'automatic_profile',False):
                if not getattr(self,'encoding_failure_reported',False):
                    self.encoding_failure_reported=True
                    self.send('codec-error',codec=name,route=self.video_route,profileFallback=True,
                              message=f'{name} encoder stopped; trying the next profile route.')
                return
            self.send("codec-error", codec=name, message=f"{name} encoding stopped. Returning to automatic video.")
            self.end()

    def end(self):
        if self.close_task is None:
            self.close_task = asyncio.create_task(self.shutdown())
        return self.close_task

    async def close_peer(self):
        closing = asyncio.create_task(self.peer.close())
        try:
            await asyncio.wait_for(asyncio.shield(closing), 3)
        except TimeoutError:
            # Windows can leave a UDP close waiting for queued datagrams to drain.
            # Abort only transports belonging to this already-closing peer.
            LOG.warning("Desktop transport close stalled; aborting its owned UDP transports")
            transports = {t.sender.transport.transport for t in self.peer.getTransceivers()}
            if self.peer.sctp:
                transports.add(self.peer.sctp.transport.transport)
            for transport in transports:
                for protocol in getattr(getattr(transport, "_connection", None), "_protocols", ()):
                    udp = getattr(protocol, "transport", None)
                    if udp is not None:
                        udp.abort()
            try:
                await asyncio.wait_for(closing, 3)
            except (TimeoutError, OSError):
                LOG.warning("Desktop transport cleanup reached its deadline")

    async def shutdown(self):
        await self.bandwidth_probe.close()
        if self.probe_process and self.probe_process.returncode is None:
            with suppress(ProcessLookupError):self.probe_process.terminate()
            await self.probe_process.wait()
        self.file_token = None
        self.speed_token = None
        tasks = list(self.file_tasks)
        speed_test = getattr(self.manager, "speed_test", None)
        if speed_test:
            tasks.extend(speed_test.cancel_owner(self))
        if self.clipboard_task:
            tasks.append(self.clipboard_task)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.watchdog.cancel()
        if self.auth_task:
            self.auth_task.cancel()
        if self.control_task:
            self.control_task.cancel()
            with suppress(asyncio.CancelledError):
                await self.control_task
        try:
            try:
                if not self.superseded and self.manager.active is self:
                    self.manager.input_device.release_all()
            except OSError:
                LOG.exception("Could not release all remote input")
            try:
                await self.close_peer()
            finally:
                try:
                    if self.encoder:
                        await asyncio.to_thread(self.encoder.close)
                finally:
                    try:
                        if self.audio:
                            await self.audio.shutdown()
                    finally:
                        await self.track.shutdown()
        finally:
            try:
                if self.manager.clipboard is not None and not self.handover_from:
                    await asyncio.get_running_loop().run_in_executor(
                        self.control_executor, self.manager.clipboard.close,
                    )
            finally:
                self.control_executor.shutdown(wait=False)
                if self.manager.active is self:
                    self.manager.active = None
                if self.manager.candidate is self:
                    self.manager.candidate = None


class DesktopHost:
    def __init__(self, password, capture_factory, input_device, fps=20, ice_servers=(), allow_input=True,
                 clipboard=None, files=None, audio_factory=None, policy=None):
        self.password = password
        self.capture_factory = capture_factory
        self.input_device = input_device
        self.fps = fps
        self.ice_servers = ice_servers
        self.network_modes=frozenset(('public',))
        self.default_network_mode='public'
        self.tailnet_address=None
        self.allow_input = allow_input
        self.input_capable=allow_input
        from .input_policy import DEFAULTS
        self.input_policy={**DEFAULTS,**(policy.get('input',{}) if policy else {})}
        self.allow_input=bool(allow_input and (self.input_policy['keyboard'] or self.input_policy['mouse']))
        self.clipboard = clipboard
        self.files = files
        self.audio_factory = audio_factory
        self.desktop_locked = lambda:False
        self.policy = policy
        self.clipboard_limit = policy["clipboard"]["max_bytes"] if policy else 8192
        self.clipboard_interval = policy["clipboard"]["interval"] if policy else 0.75
        self.active = None
        self.candidate = None
        self.handover_lock = asyncio.Lock()
        from .connection_methods import Attempts
        self.connection_attempts = Attempts()
        self.retry_at = 0
        from .video_codecs import install
        self.codec_backends = install()
        from .h264_nvenc import available
        self.h264_hardware = (not policy or policy["video"].get("h264_encoder","auto") != "software") and available()
        if self.h264_hardware:
            self.codec_backends["H264"] = "GPU · NVIDIA NVENC (software fallback)"

    async def cancel_connection_attempt(self, attempt, key):
        from .connection_methods import TOKEN
        if not isinstance(key, str) or not TOKEN.fullmatch(key): return {'cancelled': False}
        for session in (self.candidate, self.active):
            if (session and session.attempt_id == attempt and session.cancel_key
                    and isinstance(key, str) and hmac.compare_digest(key, session.cancel_key)
                    and (session is self.candidate or not session.authenticated or not session.presented)):
                await session.end()
                self.connection_attempts.record(attempt, session.connection_method, 'cancelled')
                return {'cancelled': True}
        return {'cancelled': False}

    async def accept_offer(self, payload, *, network_mode=None, connection_method='direct', attempt_id=None):
        from .connection_methods import METHODS, TOKEN
        if not isinstance(payload, dict): raise SessionError('Invalid connection offer', 400)
        if connection_method not in METHODS: raise SessionError('Unknown connection method', 400)
        attempt_id = attempt_id or payload.get('connectionAttempt') or secrets.token_urlsafe(24)
        if not isinstance(attempt_id, str) or not TOKEN.fullmatch(attempt_id):
            raise SessionError('Invalid connection attempt', 400)
        self.connection_attempts.record(attempt_id, connection_method, 'starting')
        network_mode=network_mode or self.default_network_mode
        if network_mode not in self.network_modes or (network_mode=='tailscale' and not self.tailnet_address):
            raise SessionError('The requested connection path is unavailable',503)
        offer = description(payload, "offer")
        lines = offer["sdp"].splitlines()
        media = [index for index, line in enumerate(lines) if line.startswith("m=")]
        sections = [lines[index][2:].split(" ", 1)[0] for index in media]
        if sections not in (["video", "application"], ["video", "audio", "application"]):
            raise SessionError("Expected desktop video, optional playback audio, and one control channel", 400)
        directions = {"a=recvonly", "a=sendonly", "a=sendrecv", "a=inactive"}
        for i, kind in enumerate(sections[:-1]):
            media_directions = [line for line in lines[media[i]:media[i+1]] if line in directions]
            if media_directions != ["a=recvonly"]:
                raise SessionError(f"The viewer must receive desktop {kind} only", 400)
        previous = self.active
        handover = bool(previous and previous.authenticated and not previous.close_task
                        and isinstance(payload.get("handover"),str)
                        and hmac.compare_digest(payload["handover"], previous.handover_token))
        if self.active and not handover:
            raise SessionError("The host already has a viewer. Disconnect it or wait for it to time out.", 409)
        if getattr(self,'bandwidth_probe_owner',None):
            raise SessionError('Wait for the bandwidth measurement to finish.',409)
        if handover and (self.candidate or previous.file_tasks):
            raise SessionError("Finish the current transfer or codec handover first.",409)
        if time.monotonic() < self.retry_at:
            raise SessionError("Wait a moment before trying the password again.", 429)

        from .profiles import settings, audio_settings, choose_route, PROFILES, ROUTES
        profile=payload.get("profile", previous.profile if handover else
                            self.policy["general"].get("profile","general") if self.policy else "general")
        try:
            mode=settings(profile,self.fps)
            requested_fps=payload.get("fps",mode["fps"])
            if type(requested_fps) is not int or requested_fps not in (5,10,15,20,30,60):
                raise ValueError("Choose a supported FPS limit")
            if requested_fps>self.fps:raise ValueError("FPS exceeds the host's configured limit")
            if profile=='office':requested_fps=min(requested_fps,30)
            resolution=payload.get("resolution",previous.resolution if handover else
                                   self.policy["video"]["resolution"] if self.policy else None)
            if resolution is not None and (not isinstance(resolution,str) or resolution not in RESOLUTIONS):
                raise ValueError("Choose a supported stream resolution")
            if self.policy and resolution is not None:
                maximum=RESOLUTIONS[self.policy["video"]["resolution"]]
                if resolution!="native" and any(v>m for v,m in zip(RESOLUTIONS[resolution],maximum)):
                    raise ValueError("Resolution exceeds the host's configured limit")
            codec_request=payload.get("codec","auto")
            if codec_request not in ("auto","VP8","H264","VP9","AV1"):
                raise ValueError("Choose a supported video codec")
            if payload.get('h264Encoder') not in (None,'hardware','software'):
                raise ValueError('Choose a supported H264 encoder')
            if payload.get('h264Encoder') is not None and codec_request!='H264':
                raise ValueError('An H264 encoder override requires explicit H264')
        except ValueError as error:
            raise SessionError(str(error),400) from None

        session = DesktopSession(self,network_mode)
        session.connection_method, session.attempt_id = connection_method, attempt_id
        cancel_key = payload.get('cancelKey')
        session.cancel_key = cancel_key if isinstance(cancel_key, str) and TOKEN.fullmatch(cancel_key) else None
        session.profile=profile
        session.route_protocol=payload.get('profileRoutesVersion')==1
        session.requested_fps=requested_fps
        if handover:
            session.handover_from = previous
            session.permissions=previous.permissions.copy()
            session.viewer_id=previous.viewer_id
            session.allow_control=previous.allow_control
            self.candidate = session
            # DXcam owns one camera per output. Candidate uses the independent
            # worker until the old capture releases that output after commit.
            if hasattr(session.track.capture,"requested_backend"):
                session.track.capture.requested_backend = "gdi"
        else:
            self.active = session
        try:
            if resolution is not None and hasattr(session.track.capture,"set_resolution"):
                width,height=RESOLUTIONS[resolution]
                if self.policy:
                    width,height=min(width,maximum[0]),min(height,maximum[1])
                await session.track.set_resolution(width,height)
                session.resolution=resolution
            if handover and hasattr(session.track.capture,"select_monitor") and hasattr(previous.track.capture,"monitor_number"):
                await session.track.select_monitor(previous.track.capture.monitor_number)
            await session.peer.setRemoteDescription(RTCSessionDescription(**offer))
            if "audio" in sections and self.audio_factory:
                from .audio import DesktopAudioTrack
                sound=audio_settings(session.profile,self.policy["sound"] if self.policy else {})
                session.audio_settings={"codec":"Opus",**sound,"sample_rate":48000,"channels":2}
                session.audio = DesktopAudioTrack(self.audio_factory, session.audio_state,samples=sound.get("packet_ms",20)*48)
                session.audio.permitted=lambda:session.permissions["sound"]
                audio_sender = session.peer.addTrack(session.audio)
                from .audio_encoder import TunedOpusEncoder
                audio_sender._RTCRtpSender__encoder=TunedOpusEncoder(sound.get("bitrate_kbps",192)*1000,sound.get("packet_ms",20),sound.get("application","audio"))
                from aiortc import RTCRtpSender
                audio_transceiver = next(t for t in session.peer.getTransceivers() if t.sender is audio_sender)
                audio_transceiver.setCodecPreferences([c for c in RTCRtpSender.getCapabilities("audio").codecs
                                                       if c.mimeType.lower() == "audio/opus"])
            sender = session.peer.addTrack(session.track)
            transceiver = next(t for t in session.peer.getTransceivers() if t.sender is sender)
            from aiortc.sdp import SessionDescription
            remote = SessionDescription.parse(offer["sdp"])
            av1_remote=next((c for m in remote.media if m.kind=="video" for c in m.rtp.codecs if c.name=="AV1"),None)
            av1_level=int(av1_remote.parameters.get("level-idx",5)) if av1_remote else 5
            allowed=self.policy["video"]["allowed_codecs"] if self.policy else [c.name for c in transceiver._codecs]
            preferred=codec_request if codec_request!="auto" else self.policy["video"]["preferred_codec"] if self.policy else "Auto"
            available=[c.name for c in transceiver._codecs]
            if codec_request!="auto" and (codec_request not in available or codec_request not in allowed):
                raise ValueError("The requested codec is not mutually supported and permitted")
            width,height=getattr(session.track.capture,"max_width",1280),getattr(session.track.capture,"max_height",720)
            if codec_request=='auto':
                from .profiles import receiver_candidates
                if preferred=='Auto':available=[c for c in available if c in PROFILES[profile]['codecs']]
                available=receiver_candidates(available,payload.get('receiveConfigs',{}),width,height,requested_fps)
            route=choose_route(profile,available,allowed,preferred=preferred,
                width=width,height=height,fps=requested_fps,av1_level=av1_level,hardware_h264=self.h264_hardware,
                requested=payload.get('videoRoute') if codec_request=='auto' and preferred=='Auto' else None,
                manual_encoder=payload.get('h264Encoder'))
            chosen,session.codec_reason=route['codec'],route['reason']
            session.video_route=route['id'];session.automatic_profile=codec_request=='auto' and preferred=='Auto'
            if codec_request!="auto":session.codec_reason="Manual viewer codec"
            codecs=[c for c in transceiver._codecs if c.name==chosen]
            transceiver._codecs=codecs
            negotiated = next(iter(getattr(transceiver, "_codecs", ())), None)
            session.video_codec = negotiated.name if negotiated else None
            session.video_backend = self.codec_backends.get(session.video_codec,"CPU")
            if chosen=='H264':session.video_backend='GPU · NVIDIA NVENC' if route['encoder']=='hardware' else 'CPU · libx264'
            loop=asyncio.get_running_loop()
            if negotiated and negotiated.name in ("VP9", "AV1") and negotiated.name in self.codec_backends:
                from .video_codecs import DesktopVideoEncoder, av1_limits
                loop = asyncio.get_running_loop()
                level = 5
                if negotiated.name == "AV1":
                    from aiortc.sdp import SessionDescription
                    remote = SessionDescription.parse(offer["sdp"])
                    remote_codec = next(c for m in remote.media if m.kind == "video" for c in m.rtp.codecs
                                        if c.payloadType == negotiated.payloadType and c.name == "AV1")
                    level = int(remote_codec.parameters.get("level-idx",5))
                    session.video_limits = av1_limits(level)
                    if payload.get('av1Receive') is not None:
                        from .video_codecs import av1_receive_configuration
                        try:
                            session.video_limits=av1_receive_configuration(payload['av1Receive'],level)
                        except ValueError as error:
                            raise SessionError(str(error),400) from error
                    else:
                        # Cached/legacy viewers and unknown capability answers keep
                        # their original conservative rate bounds.
                        session.video_limits['bitrate']=min(session.video_limits['bitrate'],
                            12_000_000 if level>=9 else 8_000_000 if level>=8 else 4_000_000)
                session.max_fps = session.video_limits["fps"] if session.video_limits else 60
                session.track.interval = 1 / min(requested_fps, session.max_fps)
                session.encoder = DesktopVideoEncoder(negotiated.name,
                    on_error=lambda: loop.call_soon_threadsafe(session.encoding_failed, negotiated.name),
                    frame_rate=lambda: 1 / session.track.interval,
                    maximum=min(self.policy["video"].get("bitrate_mbps",20)*1_000_000 if self.policy else 20_000_000,
                                session.video_limits['bitrate'] if session.video_limits else 20_000_000),
                    av1_level=level)
                if session.video_limits and hasattr(session.track.capture,"set_resolution"):
                    width=min(getattr(session.track.capture,"max_width",1280),session.video_limits["width"])
                    height=min(getattr(session.track.capture,"max_height",720),session.video_limits["height"])
                    await session.track.set_resolution(width,height)
                    session.resolution=f"{width}x{height}"
                if self.policy:session.encoder.target_bitrate=self.policy["video"].get("bitrate_mbps",20)*1_000_000
                # aiortc 1.15.0 has no public encoder factory; the version-pinned adapter owns this slot.
                sender._RTCRtpSender__encoder = session.encoder
                from aiortc.rtp import RTP_HISTORY_SIZE
                retransmit = sender._retransmit
                last_repair = 0
                async def repair_missing_packet(sequence_number):
                    nonlocal last_repair
                    packet = sender._RTCRtpSender__rtp_history.get(sequence_number % RTP_HISTORY_SIZE)
                    if (packet is None or packet.sequence_number != sequence_number) and time.monotonic() - last_repair > 1:
                        last_repair = time.monotonic()
                        session.keyframe_repairs += 1
                        sender._send_keyframe()
                    await retransmit(sequence_number)
                sender._retransmit = repair_missing_packet
            elif negotiated and negotiated.name == "VP8":
                from .vp8 import DesktopVp8Encoder
                session.encoder = DesktopVp8Encoder(maximum=self.policy["video"].get("bitrate_mbps",20)*1_000_000 if self.policy else 20_000_000)
            elif negotiated and negotiated.name == "H264" and route['encoder']=='hardware':
                from .h264_nvenc import NvencH264Encoder
                session.encoder = NvencH264Encoder(frame_rate=lambda:1/session.track.interval,
                    maximum=self.policy["video"].get("bitrate_mbps",20)*1_000_000 if self.policy else 20_000_000,
                    on_fallback=lambda:loop.call_soon_threadsafe(setattr,session,"video_backend","CPU · libx264 (NVENC fallback)"),
                    allow_software_fallback=not session.route_protocol,
                    on_error=lambda:loop.call_soon_threadsafe(session.encoding_failed,'H264'))
            elif negotiated and negotiated.name=='H264':
                from .h264_software import SoftwareH264Encoder
                session.encoder=SoftwareH264Encoder(maximum=self.policy['video'].get('bitrate_mbps',20)*1_000_000 if self.policy else 20_000_000,
                    frame_rate=lambda:1/session.track.interval)
            else:
                from aiortc.codecs import get_encoder
                session.encoder = get_encoder(negotiated)
            receive=payload.get('receiveConfigs',{})
            if not isinstance(receive,dict) or len(receive)>4 or set(receive)-{'AV1','VP8','VP9','H264'}:
                raise ValueError('Invalid receiver capability map')
            configuration=receive.get(session.video_codec)
            if configuration is not None and session.video_codec!='AV1':
                if not isinstance(configuration,dict) or set(configuration)!={'width','height','fps'}:
                    raise ValueError('Invalid receiver configuration')
                w,h,f=(configuration[k] for k in ('width','height','fps'))
                if any(type(v) is not int for v in (w,h,f)) or not 2<=w<=3840 or not 2<=h<=2160 or w%2 or h%2 or f not in (5,10,15,20,30,60):
                    raise ValueError('Invalid receiver configuration bounds')
                session.max_fps=min(self.fps,f)
                session.video_limits={'width':w,'height':h,'fps':session.max_fps,
                    'bitrate':self.policy['video'].get('bitrate_mbps',20)*1_000_000 if self.policy else 20_000_000}
                if hasattr(session.track.capture,'set_resolution'):
                    width=min(getattr(session.track.capture,'max_width',1280),w)
                    height=min(getattr(session.track.capture,'max_height',720),h)
                    await session.track.set_resolution(width,height)
                    session.resolution=f'{width}x{height}'
            from .metrics import MeasuredEncoder
            maximum=self.policy["video"].get("bitrate_mbps",20)*1_000_000 if self.policy else 20_000_000
            session.encoder = MeasuredEncoder(session.encoder,maximum)
            inherited=getattr(previous,'bandwidth_budget',None) if handover else None
            if inherited and time.monotonic()-inherited['completed']<120:
                session.bandwidth_budget={**inherited,'bps':session.encoder.apply_network_budget(inherited['bps'])}
            sender._RTCRtpSender__encoder = session.encoder
            if self.policy:
                session.max_fps = min(session.max_fps,self.fps)
            if session.profile=='office':
                session.max_fps=min(session.max_fps,30)
                if session.video_limits:session.video_limits['fps']=min(session.video_limits['fps'],30)
            session.track.interval = 1/min(requested_fps,session.max_fps)
            answer = await session.peer.createAnswer()
            if network_mode=='tailscale':
                from .tailnet import bind_peer
                bind_peer(session.peer,self.tailnet_address)
            elif network_mode=='local':
                from .tailnet import bind_peer
                bind_peer(session.peer,self.local_address,allow_loopback=True)
            await asyncio.wait_for(session.peer.setLocalDescription(answer), SIGNAL_TIMEOUT)
            result = session.peer.localDescription
            return {"type": result.type, "sdp": result.sdp}
        except asyncio.CancelledError:
            await session.end()
            raise
        except Exception:
            LOG.exception("WebRTC negotiation failed")
            await session.end()
            raise SessionError("The host could not negotiate the WebRTC connection.", 502) from None

    async def close(self):
        if self.candidate:
            await self.candidate.end()
        if self.active:
            await self.active.end()

    async def commit_handover(self, session):
        async with self.handover_lock:
            previous = session.handover_from
            if (session is not self.candidate or not session.authenticated or not previous
                    or self.active is not previous or previous.close_task or previous.file_tasks):
                session.send("error",message="Codec handover could not be committed; keep the previous stream.")
                await session.end()
                return
            previous.superseded = True
            session.permissions=previous.permissions.copy()
            session.viewer_id=previous.viewer_id
            session.allow_control=previous.allow_control
            self.active, self.candidate = session, None
            # One set of held inputs and one set of file grants survive the swap.
            session.file_token = previous.file_token
            session.download_ticket, session.upload_ticket = previous.download_ticket, previous.upload_ticket
            session.native_download = previous.native_download
            session.send("handover-active",fileToken=session.file_token,profile=session.profile)
            await previous.end()
            session.handover_from = None
            if hasattr(session.track.capture,"requested_backend"):
                session.track.capture.requested_backend = self.policy["video"].get("capture_backend","auto") if self.policy else "auto"
            if self.clipboard is not None:
                session.clipboard_task = asyncio.create_task(session.watch_clipboard())

    def permission_defaults(self):
        policy=self.policy or {}
        return {"keyboard":bool(self.input_capable and self.input_policy['keyboard']),
                "mouse":bool(self.input_capable and self.input_policy['mouse']),
                "clipboard":bool(self.clipboard is not None and policy.get('clipboard',{}).get('enabled',True)),
                "sound":bool(self.audio_factory is not None and policy.get('sound',{}).get('enabled',True)),
                "uploads":bool(self.files and self.files.uploads and policy.get('files',{}).get('uploads',True)),
                "downloads":bool(self.files and self.files.downloads and policy.get('files',{}).get('downloads',True))}

    def _apply_session_permissions(self, session, updates, *, release=False):
        previous=session.permissions
        session.permissions=updates.copy()
        if release or any(previous.get(k,False) and not updates.get(k,False) for k in ('keyboard','mouse')):
            try:self.input_device.release_all()
            except OSError:LOG.exception('Session restriction applied; held input could not be released')
        if any(previous.get(k,False) and not updates.get(k,False) for k in ('uploads','downloads')):
            for task in tuple(getattr(session,'file_tasks',())):task.cancel()
        if not updates.get('downloads',False):
            session.download_ticket=None;session.native_download=None
        if not updates.get('uploads',False):session.upload_ticket=None
        if session.authenticated:session.send_input_permissions()

    def set_control_enabled(self, enabled):
        session=self.active
        if not session or not session.authenticated:raise ValueError('No authenticated viewer')
        if type(enabled) is not bool:raise ValueError('Invalid control permission')
        values=self.permission_defaults() if enabled else {k:bool(v if k=='sound' else False) for k,v in session.permissions.items()}
        for peer in (session,self.candidate):
            if peer is None:continue
            peer.allow_control=enabled
            self._apply_session_permissions(peer,values,release=not enabled)

    def set_session_permissions(self, updates):
        session=self.active
        if not session or not session.authenticated:raise ValueError("No authenticated viewer")
        if not isinstance(updates,dict) or set(updates)!=set(session.permissions) or any(type(v) is not bool for v in updates.values()):raise ValueError("Invalid session permissions")
        maximum=self.permission_defaults()
        if any(updates[k] and not maximum[k] for k in updates):raise ValueError("A session cannot exceed the host permissions")
        if not getattr(session,'allow_control',True) and any(v for k,v in updates.items() if k!='sound'):
            raise ValueError('Enable Allow Control on Main before granting remote control permissions')
        self._apply_session_permissions(session,updates)
        if self.candidate:self._apply_session_permissions(self.candidate,updates)

    def refresh_permission_defaults(self, config):
        self.set_input_policy(config['input'])
        if self.policy is None:return
        changed=False
        for module,keys in (('sound',('enabled',)),('clipboard',('enabled',)),('files',('uploads','downloads'))):
            for key in keys:
                if self.policy[module][key]!=config[module][key]:
                    self.policy[module][key]=config[module][key];changed=True
        if not changed:return
        maximum=self.permission_defaults()
        for session in (self.active,self.candidate):
            if session:
                values={k:bool(v and maximum[k]) for k,v in session.permissions.items()}
                self._apply_session_permissions(session,values)

    def input_options(self):
        from .input_policy import options
        return options(self.input_policy)

    def set_input_policy(self,updates):
        from .input_policy import validate
        updates=validate(updates)
        if updates==self.input_policy:return
        previous=self.input_policy.copy()
        self.input_policy=updates
        self.allow_input=bool(self.input_capable and (updates['keyboard'] or updates['mouse']))
        if self.policy is not None:self.policy['input']=updates.copy()
        setter=getattr(self.input_device,'set_policy',None)
        if setter:setter(updates)
        try:self.input_device.release_all()
        except OSError:LOG.exception('Input revocation applied, but Windows did not release all held input')
        from .profiles import PointerState
        for session in (self.active,self.candidate):
            if session is None:continue
            for key in ('keyboard','mouse'):
                if updates[key]!=previous[key]:session.permissions[key]=bool(session.permissions[key] and self.input_capable and updates[key] and getattr(session,'allow_control',True))
            session.pointer_state=PointerState()
            session.direct_text=bool(self.allow_input and hasattr(self.input_device,'text_input') and getattr(self.input_device,'direct_text',False))
            if not updates['mouse'] or not updates['immersive_mouse']:
                setter=getattr(session.track.capture,'set_relative_cursor',None)
                if setter:
                    try:setter(False)
                    except OSError:LOG.exception('Input restriction applied; cursor capture could not be reset')
            if session.authenticated:session.send_input_permissions()
