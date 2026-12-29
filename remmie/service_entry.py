import argparse
import logging
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--state-root",required=True,type=Path)
    parser.add_argument("--session",required=True,type=int)
    parser.add_argument("--prelogin",action="store_true")
    args=parser.parse_args()
    data=args.state_root.resolve()
    os.environ["REMMIE_STATE_ROOT"]=str(data)
    os.environ["REMMIE_DESKTOP_SESSION"]=str(args.session)
    if args.prelogin:os.environ["REMMIE_PRELOGIN"]="1"
    from .host_config import load,validate
    from .supervisor import exclusive,read_json,start
    from .winprocess import is_running
    state=data/"recovery.local"
    config_path=data/"app.local/settings.local.json"
    logging.basicConfig(filename=str(data/"entry.log"),level=logging.INFO)
    with exclusive(data/"entry.lock"):
        if not read_json(data/"app.local/desired.local.json").get("sharing",False):return
        config=validate(load(config_path),ready=True)
        from .tailnet import primary_hostname
        start(SimpleNamespace(config=config_path,hostname=primary_hostname(config),caddy=Path(config["network"]["caddy"]),
            host_state=data/"direct.local",password_env=None,adopt_host=None,adopt_caddy=None),state,Path(__file__).resolve().parent.parent)
        while True:
            owner=read_json(state/"status.local.json").get("supervisor")
            if not owner or not is_running(owner):return
            time.sleep(.5)


if __name__=="__main__":
    try:main()
    except Exception:
        logging.exception("Windows service entry failed")
        raise
