"""Installer preflight: import packaged dependencies without starting sharing."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import aiohttp
import aiortc
import av
import cryptography
import mss
import miniupnpc
import tkinter
import remmie.host_app
import remmie.host_widgets
import remmie.playback_devices
import remmie.h264_software
import remmie.local_relay
import remmie.local_network
import remmie.tailnet
import numpy
import importlib.metadata
root=Path(__file__).resolve().parents[1]
for line in (root/'requirements.txt').read_text('utf-8').splitlines():
    if not line.strip() or line.lstrip().startswith('#'):continue
    name,version=line.strip().split('==')
    if importlib.metadata.version(name)!=version:
        raise RuntimeError("Unexpected bundled dependency: "+name)
assert 'libx264' in av.codecs_available and 'libvpx-vp9' in av.codecs_available

print('runtime-ok')
