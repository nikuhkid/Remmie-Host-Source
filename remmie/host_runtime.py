"""Host-local commands and sanitized status. No remote management endpoint."""
import asyncio
import json
import time
from pathlib import Path


class PolicyInput:
    def __init__(self, device, keyboard=True, mouse=True,immersive_keyboard=True,immersive_mouse=True):
        self.device=device
        self.set_policy(dict(keyboard=keyboard,mouse=mouse,immersive_keyboard=immersive_keyboard,immersive_mouse=immersive_mouse))

    def set_policy(self,policy):
        from .input_policy import validate
        self.policy=validate(policy);self.keyboard=self.policy['keyboard'];self.mouse=self.policy['mouse']

    @property
    def relative_mouse(self):return self.mouse and self.policy['immersive_mouse'] and getattr(self.device,'relative_mouse',False)

    @property
    def direct_text(self):
        return bool(self.keyboard and callable(getattr(self.device,"text_input",None))
                    and getattr(self.device,"direct_text",False))

    def text_input(self,text='',erase=0,keys=()):
        handler=getattr(self.device,"text_input",None)
        if not self.keyboard or not callable(handler):
            raise ValueError("Keyboard input is disabled or unavailable")
        handler(text=text,erase=erase,keys=keys)

    def apply(self, message, bounds):
        kind = message.get("type")
        from .input_policy import permitted
        if permitted(message,{'keyboard':self.keyboard,'mouse':self.mouse},self.policy):
            self.device.apply(message,bounds)

    def shortcut(self, name):
        if self.keyboard and self.policy['immersive_keyboard']:
            self.device.shortcut(name)

    def release_all(self):
        self.device.release_all()


def snapshot(host, instance):
    session = host.active
    authenticated = bool(session and session.authenticated and not session.close_task)
    return {"instance":instance,"updated":time.time(),"viewer":authenticated,
            "local_relay_ready":bool(getattr(host,'local_relay_ready',False)),
            "viewer_presented":bool(authenticated and session.presented),
            "connection_path":getattr(session,'network_mode','public') if authenticated else None,
            "connection_method":getattr(session,'connection_method','direct') if authenticated else None,
            "connection_attempts":host.connection_attempts.report() if hasattr(host,'connection_attempts') else [],
            "connected_seconds":round(time.monotonic()-session.connected_at) if authenticated else 0,
            "codec":session.video_codec if authenticated else None,
            "backend":session.video_backend or host.codec_backends.get(session.video_codec,"CPU") if authenticated else None,
            "resolution":session.resolution if authenticated else None,
            "target_fps":round(1/session.track.interval) if authenticated else None,
            "transfers":len(session.file_tasks) if authenticated else 0,
            "permissions":session.permissions.copy() if authenticated else None,
            "viewer_id":getattr(session,'viewer_id',None) if authenticated else None,
            "allow_control":getattr(session,'allow_control',True) if authenticated else False,
            "permission_limits":host.permission_defaults(),
            "profile":session.profile if authenticated else None,
            "mode_settings":session.mode_settings() if authenticated else None,
            "audio_settings":session.audio_settings if authenticated else None,
            "codec_reason":session.codec_reason if authenticated else None,
            "capture_backend":getattr(session.track.capture,"backend","GDI") if authenticated else None,
            "capture_timing":session.track.timings.report() if authenticated else None,
            "capture_recovering":session.track.recovering if authenticated else False,
            "capture_recoveries":session.track.recovery_count if authenticated else 0,
            "encode_timing":session.encoder.timings.report() if authenticated and hasattr(session.encoder,"timings") else None,
            "video_rate":session.encoder.report() if authenticated and hasattr(session.encoder,"report") else None,
            "audio_clock":session.audio.report() if authenticated and session.audio else None,
            "codecs":host.codec_backends,"input":host.allow_input,
            "input_policy":host.input_policy.copy(),"input_policy_error":getattr(host,'input_policy_error',''),
            "clipboard":host.clipboard is not None,"audio":host.audio_factory is not None}


async def monitor(host, state, instance):
    from .supervisor import write_json
    state = Path(state)
    directory = state/"commands.local"
    directory.mkdir(parents=True,exist_ok=True)
    while True:
        config_path=getattr(host,'config_path',None)
        if config_path and Path(config_path).is_file():
            try:
                from .host_config import load
                host.refresh_permission_defaults(load(config_path));host.input_policy_error=''
            except (OSError,ValueError,TypeError) as error:host.input_policy_error=str(error)
        write_json(state/"session.local.json", snapshot(host,instance))
        for path in list(directory.glob("*.json"))[:32]:
            try:
                if path.stat().st_size > 2048:
                    continue
                command = json.loads(path.read_text("utf-8"))
                if command.get("instance") != instance or abs(time.time()-command.get("created",0))>15:
                    continue
                session = host.active
                if command.get("action") == "disconnect" and session:
                    session.send("error",message="The host disconnected this viewer. Connect again to request access.")
                    await asyncio.sleep(0.2)
                    await session.end()
                elif command.get("action") == "release-input":
                    host.input_device.release_all()
                elif command.get("action") in ('permissions','allow-control'):
                    if not session or command.get('viewer_id')!=getattr(session,'viewer_id',None):continue
                    if command['action']=='permissions':host.set_session_permissions(command.get("permissions"))
                    else:host.set_control_enabled(command.get('enabled'))
            except (OSError,ValueError,TypeError):
                pass
            finally:
                path.unlink(missing_ok=True)
        await asyncio.sleep(0.5)
