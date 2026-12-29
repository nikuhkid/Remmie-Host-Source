"""Explicitly invoked host migration with a bounded rollback to the prior host."""
import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from .host_control import Control
from .host_config import validate
from .supervisor import exclusive, read_json, write_json


def wait_stopped(control, timeout=40):
    deadline=time.monotonic()+timeout
    while control.status()["alive"]:
        if time.monotonic()>deadline:raise RuntimeError("The previous controller did not finish stopping")
        time.sleep(.25)


def migrate(stop_previous, start_candidate, wait_candidate, stop_candidate, restore_previous):
    # Restore only after a failed migration; an intentional candidate Stop is respected.
    stop_previous()
    try:
        start_candidate()
        return wait_candidate()
    except Exception:
        stop_candidate()
        restore_previous()
        raise


def activate(project,previous,timeout=180):
    project,previous=Path(project).resolve(),Path(previous).resolve()
    if project==previous:raise ValueError("Candidate and previous host must be different directories")
    candidate=Control(project)
    validate(candidate.configuration(),ready=True)
    if candidate.status()["alive"]:raise ValueError("Candidate controller is already running")
    observed=Control(project,observe=previous)
    if not observed.status()["alive"]:raise ValueError("The previous supervisor is not running")
    legacy_state=previous/"recovery.local"
    legacy=read_json(legacy_state/"settings.local.json")
    command=legacy.get("command",[])
    if "password" not in legacy or "--caddy" not in command:
        raise ValueError("Previous host does not have the supported legacy rollback configuration")
    hostname=urlsplit(legacy["health_url"]).hostname
    caddy=command[command.index("--caddy")+1]
    directory=project/"activation.local"
    directory.mkdir(exist_ok=True)
    def status(phase,**fields):write_json(directory/"status.local.json",{"phase":phase,"updated":time.time(),**fields})
    def stop_previous():
        status("stopping-previous")
        write_json(legacy_state/"stop.request",{})
        wait_stopped(observed)
    def start_candidate():
        # Reuse trusted certificates after their owning Caddy process has stopped.
        source=previous/"direct.local"/"certificates"
        if source.is_dir():shutil.copytree(source,project/"direct.local"/"certificates",dirs_exist_ok=True)
        status("restart-delay",seconds=20)
        time.sleep(20)
        status("starting-candidate")
        candidate.start()
    def wait_candidate():
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            current=candidate.status()
            if not read_json(candidate.desired_path).get("sharing",False):
                status("stopped-by-user");return False
            if current["ready"]:
                status("candidate-ready",instance=current["instance"]);return True
            time.sleep(1)
        raise RuntimeError("Candidate did not become ready within the activation deadline")
    def restore_previous():
        status("restoring-previous")
        environment=dict(os.environ)
        environment["REMMIE_ROLLBACK_PASSWORD"]=legacy["password"]
        try:
            result=subprocess.run([sys.executable,"-B","-m","remmie.supervisor","start",
                "--state",str(legacy_state),"--hostname",hostname,"--caddy",caddy,
                "--password-env","REMMIE_ROLLBACK_PASSWORD"],cwd=previous,env=environment,
                capture_output=True,text=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
        finally:environment.pop("REMMIE_ROLLBACK_PASSWORD",None)
        if result.returncode:raise RuntimeError("Previous controller could not be restored")
        deadline=time.monotonic()+180
        while time.monotonic()<deadline:
            if observed.status()["ready"]:
                status("previous-restored");return
            time.sleep(1)
        raise RuntimeError("Previous controller started but HTTPS readiness was not confirmed")
    with exclusive(directory/"handoff.lock"):
        try:migrate(stop_previous,start_candidate,wait_candidate,candidate.stop,restore_previous)
        except Exception as error:
            # Do not serialize the previous credential settings or subprocess environment.
            write_json(directory/"last-error.local.json",{"error":type(error).__name__,"updated":time.time()})
            raise


def main():
    parser=argparse.ArgumentParser(description="Activate a host candidate with bounded legacy rollback")
    parser.add_argument("--previous",required=True,type=Path)
    parser.add_argument("--activate",action="store_true",help="Required explicit live-activation switch")
    args=parser.parse_args()
    if not args.activate:parser.error("This command requires explicit --activate")
    activate(Path(__file__).resolve().parent.parent,args.previous)


if __name__=="__main__":main()
