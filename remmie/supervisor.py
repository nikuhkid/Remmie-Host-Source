import argparse
import http.client
import json
import logging
import msvcrt
import os
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from contextlib import contextmanager, suppress
from pathlib import Path

from .winprocess import ProcessJob, console_interrupt, is_running, process_identity


LOG = logging.getLogger("remmie.supervisor")
RESTART_DELAY = 20


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_json(path, value):
    temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps(value, indent=2), encoding="utf-8")
    for attempt in range(10):
        try:
            temporary.replace(path)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.02)


@contextmanager
def exclusive(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        lock.seek(0)
        if not lock.read(1):
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        yield


def snapshot(project, destination):
    if destination.exists():
        return
    temporary = Path(tempfile.mkdtemp(prefix="checkpoint-", dir=destination.parent))
    try:
        (temporary / "remmie").mkdir()
        (temporary / "viewer").mkdir()
        for source in (project / "remmie").glob("*.py"):
            shutil.copy2(source, temporary / "remmie" / source.name)
        for name in ("index.html", "app.js", "style.css"):
            shutil.copy2(project / "viewer" / name, temporary / "viewer" / name)
        temporary.rename(destination)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)


def gateway():
    import miniupnpc

    device = miniupnpc.UPnP()
    device.discoverdelay = 700
    device.discover()
    device.selectigd()
    return device


def clean_mapping(record):
    if not record or record.get("mapping_description") is None:
        return
    device = gateway()
    current = device.getspecificportmapping(443, "TCP")
    expected = (record["lan_address"], 443, record["mapping_description"])
    if current and current[:3] == expected:
        if not device.deleteportmapping(443, "TCP"):
            raise RuntimeError("The router refused cleanup of Remmie's mapping")
        LOG.info("Removed the stopped host's HTTPS mapping")


def healthy(settings, instance, record=None):
    try:
        local=bool(settings.get('local_https'))
        endpoint = urlsplit((record.get('health_url') if local and record else None) or settings["health_url"])
        if record and endpoint.scheme == "https":
            context = ssl.create_default_context()
            if local:context.load_verify_locations(cafile=settings['local_ca_file'])
            with socket.create_connection((record["lan_address"], endpoint.port or 443), timeout=2) as connection:
                with context.wrap_socket(connection, server_hostname=endpoint.hostname) as secured:
                    secured.sendall(
                        f"GET {endpoint.path or '/'} HTTP/1.1\r\nHost: {endpoint.netloc}\r\nConnection: close\r\n\r\n".encode()
                    )
                    response = http.client.HTTPResponse(secured)
                    response.begin()
                    if response.status != 200:
                        return False
                    result = json.loads(response.read(4096))
        else:
            options={}
            if local:
                context=ssl.create_default_context(cafile=settings['local_ca_file']);options['context']=context
            with urllib.request.urlopen(settings["health_url"], timeout=2,**options) as response:
                result = json.loads(response.read(4096))
        return result.get("service") == "Remmie" and (
            instance is None or result.get("instance") == instance
        )
    except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException):
        return False


class Supervisor:
    def __init__(self, settings, state):
        self.settings = settings
        self.state = state
        self.owner = process_identity(os.getpid())
        self.job = None
        self.record = None
        self.instance = None
        self.was_ready = False
        self.failures = 0
        self.restarts = 0
        self.mode = "live"
        self.next_start = time.monotonic()
        self.deadline = 0
        self.last_error = ""
        self.delay = settings.get("restart_delay", RESTART_DELAY)

    def status(self, phase, **fields):
        write_json(self.state / "status.local.json", {
            "supervisor": self.owner, "phase": phase, "mode": self.mode,
            "host": self.job.identity if self.job else None,
            "instance": self.instance, "ready": self.was_ready,
            "restarts": self.restarts, "startup_failures": self.failures,
            "last_error": self.last_error, "updated": time.time(), **fields,
        })

    def request(self, name):
        path = self.state / f"{name}.request"
        if not path.exists():
            return False
        path.unlink(missing_ok=True)
        return True

    def adopt(self):
        record = self.settings.get("adopt")
        if not record:
            return
        if not is_running(record["host"]):
            raise RuntimeError("The host stopped before supervisor adoption")
        self.job = ProcessJob()
        children = [record["caddy"]] if is_running(record["caddy"]) else []
        self.job.adopt(record["host"], children)
        self.record = record
        self.instance = None
        self.was_ready = healthy(self.settings, None, record)
        self.deadline = time.monotonic() + self.settings.get("startup_timeout", 120)
        LOG.info("Armed recovery around existing host PID %s", record["host"]["pid"])
        self.status("running" if self.was_ready else "starting")

    def refresh_record(self):
        if self.instance is None:
            return
        record = read_json(Path(self.settings["host_state"]) / "runtime.local.json")
        if record.get("instance") == self.instance:
            self.record = record

    def start_host(self):
        self.instance = secrets.token_hex(6)
        self.record = None
        self.was_ready = False
        self.mode = "last-good" if self.failures >= 2 else "live"
        project = Path(self.settings["project"])
        cwd = self.state / "last-good" if self.mode == "last-good" else project
        environment = dict(os.environ)
        environment["PYTHONPATH"] = str(cwd)
        if "password" in self.settings:
            environment["REMMIE_SUPERVISED_PASSWORD"] = self.settings["password"]
        command = list(self.settings["command"]) + [
            "--state-dir", self.settings["host_state"],
            "--instance-id", self.instance,
        ]
        if "password" in self.settings:
            command += ["--password-env", "REMMIE_SUPERVISED_PASSWORD"]
        self.job = ProcessJob()
        try:
            self.job.start(command, cwd, environment, visible=self.settings.get("visible", True))
        except Exception:
            self.job.close()
            self.job = None
            raise
        self.restarts += 1
        self.deadline = time.monotonic() + self.settings.get("startup_timeout", 120)
        LOG.info("Started %s host PID %s", self.mode, self.job.identity["pid"])
        self.status("starting")

    def stop_host(self, *, graceful):
        if self.job is None:
            clean_mapping(self.record)
            self.record = None
            return
        self.refresh_record()
        try:
            if graceful and self.job.poll() is None:
                try:
                    if self.instance:
                        request = Path(self.settings["host_state"]) / f"stop-{self.instance}.request"
                        request.write_text("stop", encoding="ascii")
                    else:
                        console_interrupt(self.job.identity["pid"])
                except Exception:
                    LOG.exception("Graceful stop could not be signaled; applying process cleanup")
                deadline = time.monotonic() + 15
                while self.job.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.25)
            self.job.terminate()
            deadline = time.monotonic() + 5
            while self.job.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
        finally:
            self.job.close()
            self.job = None
        clean_mapping(self.record)
        self.record = None

    def schedule(self, reason):
        LOG.warning("%s; restarting in %s seconds", reason, self.delay)
        self.last_error = reason
        self.next_start = time.monotonic() + self.delay
        self.was_ready = False
        self.status("waiting", restart_at=time.time() + self.delay)

    def run(self):
        self.adopt()
        if self.job is None:
            self.status("armed")
        while True:
            deliberate_stop = self.settings.get("desired_file") and not read_json(Path(self.settings["desired_file"])).get("sharing",False)
            if deliberate_stop or self.request("stop"):
                self.status("stopping")
                try:
                    self.stop_host(graceful=True)
                except Exception:
                    LOG.exception("Cleanup encountered an error during full stop")
                self.was_ready = False
                self.status("stopped")
                return
            if self.request("restart"):
                self.status("restarting")
                try:
                    self.stop_host(graceful=True)
                    self.failures = 0
                except Exception as error:
                    LOG.exception("Restart cleanup failed")
                    self.last_error = str(error)
                self.schedule("Restart requested")
            try:
                if self.job is None:
                    if time.monotonic() < self.next_start:
                        self.status("waiting", restart_at=time.time() + self.next_start - time.monotonic())
                    else:
                        clean_mapping(self.record)
                        self.record = None
                        self.start_host()
                else:
                    self.refresh_record()
                    code = self.job.poll()
                    if code is not None:
                        was_ready = self.was_ready
                        self.stop_host(graceful=False)
                        self.failures = 0 if was_ready else self.failures + 1
                        self.schedule(f"Host exited with code {code}")
                    elif healthy(self.settings, self.instance, self.record):
                        if not self.was_ready:
                            LOG.info("Verified %s host readiness", self.mode)
                        self.was_ready = True
                        self.failures = 0
                        self.last_error = ""
                        self.status("running")
                    elif not self.was_ready and time.monotonic() >= self.deadline:
                        self.stop_host(graceful=False)
                        self.failures += 1
                        self.schedule("Host startup did not become ready")
                    else:
                        self.status("running" if self.was_ready else "starting", health_probe=False)
            except Exception as error:
                LOG.exception("Host recovery attempt failed")
                self.last_error = str(error)
                if self.job is not None:
                    with suppress(Exception):
                        self.stop_host(graceful=False)
                self.failures += 1
                self.schedule(str(error))
            time.sleep(self.settings.get("poll_interval", 1))


def worker(state):
    with exclusive(state / "worker.lock"):
        logging.basicConfig(
            level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
            handlers=[logging.FileHandler(state / "supervisor.log", encoding="utf-8")],
        )
        settings = read_json(state / "settings.local.json")
        Supervisor(settings, state).run()


def start(args, state, project):
    with exclusive(state / "control.lock"):
        status = read_json(state / "status.local.json")
        if status.get("phase") != "stopped" and status.get("supervisor") and is_running(status["supervisor"]):
            print("The supervisor is already running.")
            return
        password = os.environ.get(args.password_env, "") if args.password_env else ""
        config = None
        if args.config:
            from .host_config import load, validate
            config = validate(load(args.config),ready=True)
        if not args.hostname:
            if not config:
                raise ValueError("Supply --hostname or --config when starting the supervisor")
            from .tailnet import primary_hostname
            args.hostname = primary_hostname(config)
        if not config and len(password) < 8:
            raise ValueError("Supply a password of at least eight characters through --password-env")
        caddy = args.caddy.resolve(strict=True)
        host_state = (getattr(args,"host_state",None) or project / "direct.local").resolve()
        host_state.mkdir(parents=True,exist_ok=True)
        adopt = None
        if args.adopt_host or args.adopt_caddy:
            if not args.adopt_host or not args.adopt_caddy:
                raise ValueError("Specify both adoption process IDs")
            host_identity = process_identity(args.adopt_host)
            caddy_identity = process_identity(args.adopt_caddy)
            if Path(host_identity["image"]).name.lower() != "python.exe":
                raise ValueError("The adoption target is not a Python host")
            if Path(caddy_identity["image"]).resolve() != caddy:
                raise ValueError("The HTTPS adoption target does not match the configured Caddy")
            device = gateway()
            mapping = device.getspecificportmapping(443, "TCP")
            if not mapping or mapping[0] != device.lanaddr or not mapping[2].startswith("Remmie HTTPS "):
                raise ValueError("The current router mapping does not identify this Remmie host")
            adopt = {"host": host_identity, "caddy": caddy_identity,
                     "mapping_description": mapping[2], "lan_address": mapping[0], "instance": None}
        snapshot(project, state / "last-good")
        controller = state / "controller"
        package = controller / "remmie"
        package.mkdir(parents=True, exist_ok=True)
        for name in ("__init__.py", "supervisor.py", "winprocess.py"):
            shutil.copy2(project / "remmie" / name, package / name)
        settings = {
            "project": str(project), "host_state": str(host_state),
            "command": [sys.executable, "-B", "-m", "remmie.direct", args.hostname, "--caddy", str(caddy)],
            "password": password, "health_url": f"https://{args.hostname}/api/health",
            "restart_delay": RESTART_DELAY, "startup_timeout": 120, "adopt": adopt,
        }
        if config:
            settings.pop("password")
            settings["command"] += ["--config",str(args.config.resolve())]
            settings["restart_delay"] = config["general"]["restart_delay"]
            settings["visible"] = False
            settings["desired_file"] = str(args.config.resolve().parent/"desired.local.json")
            from .local_network import uses_local,ca_file
            if uses_local(config):
                settings['local_https']=True
                settings['local_ca_file']=str(ca_file(host_state))
            write_json(Path(settings["desired_file"]),{"sharing":True})
        write_json(state / "settings.local.json", settings)
        for name in ("stop.request", "restart.request"):
            (state / name).unlink(missing_ok=True)
        environment = dict(os.environ)
        environment["PYTHONPATH"] = str(controller)
        if args.password_env:
            environment.pop(args.password_env, None)
        with (state / "controller-output.log").open("ab") as output:
            subprocess.Popen(
                [sys.executable, "-B", "-m", "remmie.supervisor", "_run", "--state", str(state)],
                cwd=controller, env=environment, stdout=output, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            status = read_json(state / "status.local.json")
            if status.get("supervisor") and is_running(status["supervisor"]) and status.get("phase") != "stopped":
                print(json.dumps(status, indent=2))
                return
            time.sleep(0.2)
        raise RuntimeError("Supervisor did not arm. Check recovery.local/controller-output.log")


def main():
    parser = argparse.ArgumentParser(description="Remmie local restart supervisor")
    parser.add_argument("command", choices=("start", "restart", "stop", "status", "_run"))
    parser.add_argument("--state", type=Path)
    parser.add_argument("--hostname")
    parser.add_argument("--caddy", type=Path)
    parser.add_argument("--password-env")
    parser.add_argument("--config",type=Path)
    parser.add_argument("--host-state",type=Path)
    parser.add_argument("--adopt-host", type=int)
    parser.add_argument("--adopt-caddy", type=int)
    args = parser.parse_args()
    project = Path(__file__).resolve().parent.parent
    state = (args.state or project / "recovery.local").resolve()
    state.mkdir(parents=True, exist_ok=True)
    try:
        if args.command == "_run":
            worker(state)
        elif args.command == "start":
            if args.caddy is None:
                raise ValueError("--caddy is required when starting the supervisor")
            start(args, state, project)
        else:
            status = read_json(state / "status.local.json")
            if args.command == "status":
                status["supervisor_running"] = bool(status.get("supervisor") and is_running(status["supervisor"]))
                print(json.dumps(status, indent=2))
            else:
                if not status.get("supervisor") or not is_running(status["supervisor"]):
                    raise RuntimeError("The supervisor is not running")
                (state / f"{args.command}.request").touch()
                print(f"{args.command.capitalize()} requested.")
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"Remmie supervisor: {error}\n")


if __name__ == "__main__":
    main()
