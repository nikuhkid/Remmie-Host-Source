"""Loopback UI fixture with generated video; desktop/OS input are unavailable."""
from pathlib import Path
from unittest.mock import patch
from aiohttp import web
from remmie.session import DesktopHost,Password
from remmie import signaling
from test_local_relay import Capture,Input

with patch('remmie.h264_nvenc.available',return_value=False):
    host=DesktopHost(Password('synthetic-test-password'),Capture,Input(),fps=10,ice_servers=(),allow_input=False)
signaling.VIEWER_DIR=Path(__file__).resolve().parents[3]/'outputs/Remmie Automatic Connection/viewer'
web.run_app(signaling.local_app(host),host='127.0.0.1',port=18946,access_log=None)
