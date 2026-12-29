import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

from . import host_config
from .supervisor import read_json, write_json
from .winprocess import is_running


class Control:
    def __init__(self, project, *, observe=None):
        self.project = Path(project).resolve()
        self.data = Path(os.environ.get("REMMIE_STATE_ROOT",str(self.project))).resolve()
        self.installed = (self.project/"installed.marker").is_file() and self.data!=self.project
        self.root = self.data/"app.local"
        self.config_path = self.root/"settings.local.json"
        self.ui_path = self.root/"ui.local.json"
        self.desired_path = self.root/"desired.local.json"
        self.observe = Path(observe).resolve() if observe else None
        self.owner = self.observe or self.data
        self.state = self.owner/"recovery.local"

    def configuration(self):
        config=host_config.load(self.config_path)
        if not self.config_path.exists():
            caddy=self.project/"caddy.exe" if self.installed else self.project/".."/".."/"work"/"caddy-2.11.9"/"caddy.exe"
            if caddy.is_file():config["network"]["caddy"]=str(caddy.resolve())
        return config

    def status(self):
        status = read_json(self.state/"status.local.json")
        owner = status.get("supervisor")
        alive = bool(owner and is_running(owner))
        phase = status.get("phase","stopped") if alive else "stopped"
        service=None
        if self.installed and not self.observe:
            from .service_bridge import service_command
            try:
                service=service_command("status");alive=service["host_alive"]
                phase=status.get("phase","starting") if alive else "starting" if service["desired"] else "stopped"
            except OSError:
                phase="service unavailable"
        telemetry = read_json(self.owner/"direct.local"/"session.local.json")
        if telemetry.get("instance")!=status.get("instance") or time.time()-telemetry.get("updated",0)>5 or not alive:
            telemetry = {}
        return {"phase":phase,"ready":alive and phase=="running" and status.get("ready",False),"mode":status.get("mode","live"),
                "restarts":status.get("restarts",0),"last_error":status.get("last_error",""),
                "countdown":max(0,round(status.get("restart_at",0)-time.time())),"session":telemetry,
                "observer":self.observe is not None,"alive":alive,"instance":status.get("instance"),"windows_service":service}

    def ensure_control(self):
        if self.observe:
            raise ValueError("Read-only preview cannot control the observed host")

    def save(self, config):
        self.ensure_control()
        host_config.save(self.config_path, config)

    def set_input_policy(self,values,*,timeout=5):
        self.ensure_control()
        from .input_policy import validate
        values=validate(values);config=self.configuration();config['input']=values
        self.save(config)
        if not self.status()['alive']:return False
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            status=self.status();current=status.get('session',{})
            if current.get('input_policy')==values:return True
            if current.get('input_policy_error'):raise ValueError('Input settings saved, but live application failed: '+current['input_policy_error'])
            if not status['alive']:return False
            time.sleep(.1)
        raise ValueError('Input settings saved, but the running host has not confirmed them. The controls are not confirmed active; reconnect or restart the host and check Diagnostics.')

    def command(self, operation):
        self.ensure_control()
        status = self.status()
        if not status["alive"] or not status["instance"]:
            raise ValueError("The managed host is not running")
        action=operation.get('action') if isinstance(operation,dict) else operation
        if action in ('permissions','allow-control'):
            viewer=status.get('session',{}).get('viewer_id')
            if not viewer:raise ValueError('No authenticated viewer is connected')
            operation={**operation,'viewer_id':operation.get('viewer_id',viewer)}
            if operation['viewer_id']!=viewer:raise ValueError('The viewer changed; apply permissions to the current connection')
        directory = self.data/"direct.local"/"commands.local"
        directory.mkdir(parents=True,exist_ok=True)
        write_json(directory/(secrets.token_hex(12)+".json"),
                   {**(operation if isinstance(operation,dict) else {"action":operation}),"instance":status["instance"],"created":time.time()})
        if isinstance(operation,dict) and action in ('permissions','allow-control'):
            deadline=time.monotonic()+3
            while time.monotonic()<deadline:
                current=self.status().get("session",{})
                if current.get('viewer_id')!=operation['viewer_id']:raise ValueError('The viewer disconnected or changed; no new connection was modified')
                if action=='permissions' and current.get("permissions")==operation.get("permissions"):return
                if action=='allow-control' and current.get('allow_control') is operation.get('enabled'):return
                time.sleep(.1)
            raise ValueError("The host did not confirm these session permissions. Check the saved category limits and the current viewer in Main.")

    def start(self):
        self.ensure_control()
        config = host_config.validate(self.configuration(),ready=True)
        if self.installed:
            from .service_bridge import service_command
            try:service_command("start")
            except OSError:
                result=subprocess.run(["sc.exe","start","RemmieDesktopBroker"],capture_output=True,text=True,creationflags=subprocess.CREATE_NO_WINDOW)
                if result.returncode not in (0,1056):raise ValueError("Windows could not start the Remmie controller service")
                deadline=time.monotonic()+10
                while True:
                    try:service_command("start");break
                    except OSError:
                        if time.monotonic()>deadline:raise
                        time.sleep(.2)
            return
        if self.status()["alive"]:
            raise ValueError("The host controller is already running")
        self.root.mkdir(parents=True,exist_ok=True)
        write_json(self.desired_path,{"sharing":True})
        python=Path(sys.executable)
        from .tailnet import primary_hostname
        if python.name.lower()=="pythonw.exe":python=python.with_name("python.exe")
        args = [str(python),"-B","-m","remmie.supervisor","start","--state",str(self.state),
                "--config",str(self.config_path),"--hostname",primary_hostname(config),
                "--caddy",config["network"]["caddy"]]
        process = subprocess.run(args,cwd=self.project,capture_output=True,text=True,timeout=25,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        if process.returncode:
            write_json(self.desired_path,{"sharing":False})
            raise ValueError(process.stderr.strip() or "The controller could not start")

    def restart(self):
        self.ensure_control()
        config = host_config.validate(self.configuration(),ready=True)
        if self.installed:
            from .service_bridge import service_command
            service_command("restart");return
        if not self.status()["alive"]:
            raise ValueError("Start sharing first")
        settings = read_json(self.state/"settings.local.json")
        command = settings.get("command",[])
        from .tailnet import primary_hostname
        automatic_local=not config['network']['hostname'] and config['network'].get('mode')!='tailscale'
        if (not automatic_local and primary_hostname(config) not in command) or config["network"]["caddy"] not in command:
            raise ValueError("Server or Caddy changed: use Stop, then Start to apply those settings")
        write_json(self.state/"restart.request",{})

    def stop(self, timeout=35):
        self.ensure_control()
        self.root.mkdir(parents=True,exist_ok=True)
        write_json(self.desired_path,{"sharing":False})
        if self.installed:
            from .service_bridge import service_command
            try:service_command("stop")
            except OSError:
                if not self.status()["alive"]:return
                raise
        if not self.status()["alive"]:
            return
        write_json(self.state/"stop.request",{})
        deadline = time.monotonic()+timeout
        while self.status()["alive"]:
            if time.monotonic()>deadline:
                raise ValueError("Stop has not completed; keep this window open and check Diagnostics")
            time.sleep(0.2)

    def set_mode(self, mode):
        if mode not in ("Simple","Advanced"):raise ValueError("Choose Simple or Advanced")
        self.save_ui(mode=mode)

    def ui_preferences(self):
        value=read_json(self.ui_path)
        return {"mode":value.get("mode") if value.get("mode") in ("Simple","Advanced") else "Simple",
                "close_action":value.get("close_action") if value.get("close_action") in ("exit","tray") else "exit"}

    def save_ui(self, **values):
        self.root.mkdir(parents=True,exist_ok=True)
        write_json(self.ui_path,{**read_json(self.ui_path),**values})

    def set_close_action(self, action):
        self.ensure_control()
        if action not in ("exit","tray"):raise ValueError("Choose exit or minimize to tray")
        self.save_ui(close_action=action)

    def diagnostics(self):
        # Explicit allowlist: no credentials, clipboard, file payloads or raw logs.
        status = self.status()
        status.pop("instance",None)
        status["last_error"] = "See local component log" if status["last_error"] else ""
        version_path=self.project/"VERSION"
        version=version_path.read_text("utf-8").strip() if version_path.is_file() else "development"
        return json.dumps({"app_version":version,"runtime_update":read_json(self.project/"runtime-update.json"),"status":status,
                           "sign_in":"Windows desktop worker installed; see runtime mode" if self.installed else "Not installed",
                           "startup":"Windows service" if self.installed else "Not installed"},indent=2)
