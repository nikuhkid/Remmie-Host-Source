import asyncio
import copy
import json
import secrets
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from av import VideoFrame

from remmie.host_config import defaults, load, save, validate
from remmie.host_control import Control
from remmie.host_runtime import PolicyInput, monitor
from remmie.session import DesktopHost, Password
from remmie.files import FileService
from remmie.signaling import local_app

TEST_ROOT = Path(__file__).resolve().parent.parent/"tests.local"
TEST_ROOT.mkdir(exist_ok=True)


def temporary():
    return tempfile.TemporaryDirectory(prefix="case-",dir=TEST_ROOT)


class ConfigTests(unittest.TestCase):
    def test_verifier_roundtrip_without_plaintext(self):
        secret=secrets.token_urlsafe(18)
        password=Password(secret)
        self.assertTrue(Password.from_record(password.record()).matches(secret))
        self.assertFalse(Password.from_record(password.record()).matches(secret+"x"))
        with temporary() as directory:
            path=Path(directory)/"settings.local.json"
            config=defaults();config["access"]["password_verifier"]=password.record()
            save(path,config)
            self.assertNotIn(secret,path.read_text())
            self.assertEqual(load(path),config)

    def test_reject_invalid_config_without_overwriting(self):
        with temporary() as directory:
            path=Path(directory)/"settings.local.json";save(path,defaults());before=path.read_bytes()
            bad=defaults();bad["video"]["fps"]=1000
            with self.assertRaises(ValueError):save(path,bad)
            self.assertEqual(path.read_bytes(),before)
        for module,key,value in [("network","hostname","https://host/path"),("files","inbox","relative"),
                                 ("clipboard","interval",float("nan")),("video","allowed_codecs",[]),
                                 ("access","password_verifier",{"scheme":"scrypt-v1","salt":"00","verifier":"00"})]:
            config=defaults();config[module][key]=value
            with self.assertRaises(ValueError):validate(config)

    def test_input_permissions_are_independent(self):
        calls=[];device=SimpleNamespace(apply=lambda m,b:calls.append(m["type"]),release_all=lambda:None,shortcut=lambda n:calls.append(n))
        input=PolicyInput(device,keyboard=False,mouse=True)
        for kind in ("key","shortcut","move","relative-move","button","wheel","release"):input.apply({"type":kind},None)
        self.assertEqual(calls,["move","relative-move","button","wheel","release"])

    def test_mode_switch_and_deliberate_stop_do_not_rewrite_settings(self):
        with temporary() as directory:
            control=Control(directory);config=defaults();config["clipboard"]["interval"]=1.25;control.save(config)
            before=control.config_path.read_bytes()
            control.set_mode("Advanced");control.set_mode("Simple")
            control.stop()
            self.assertEqual(control.config_path.read_bytes(),before)
            self.assertFalse(json.loads(control.desired_path.read_text())["sharing"])
            self.assertFalse(Control(directory).status()["alive"])

    def test_observer_cannot_modify_or_stop_host(self):
        with temporary() as directory:
            control=Control(directory,observe=directory)
            for action in (lambda:control.save(defaults()),control.start,control.restart,control.stop,lambda:control.command("disconnect")):
                with self.assertRaises(ValueError):action()
            self.assertFalse(control.desired_path.exists())

    def test_supervisor_honors_persisted_stop_before_start_or_countdown(self):
        from remmie.supervisor import Supervisor,write_json
        with temporary() as directory:
            root=Path(directory);desired=root/"desired.local.json"
            write_json(desired,{"sharing":False})
            with patch("remmie.supervisor.process_identity",return_value={"pid":999}),patch.object(Supervisor,"adopt"),patch.object(Supervisor,"start_host") as start,patch.object(Supervisor,"stop_host") as stop:
                controller=Supervisor({"desired_file":str(desired)},root)
                controller.next_start=time.monotonic()+20
                controller.run()
                start.assert_not_called();stop.assert_called_once()
            self.assertEqual(json.loads((root/"status.local.json").read_text())["phase"],"stopped")

    def test_failed_handoff_restores_previous_but_intentional_stop_does_not(self):
        from remmie.handoff import migrate
        events=[]
        def record(name):return lambda:events.append(name)
        def failed():raise RuntimeError("not ready")
        with self.assertRaises(RuntimeError):
            migrate(record("stop-old"),record("start-new"),failed,record("stop-new"),record("restore-old"))
        self.assertEqual(events,["stop-old","start-new","stop-new","restore-old"])
        events.clear()
        self.assertFalse(migrate(record("stop-old"),record("start-new"),lambda:False,record("stop-new"),record("restore-old")))
        self.assertEqual(events,["stop-old","start-new"])


class Capture:
    max_width,max_height=640,360
    def grab(self):return VideoFrame(640,360,"yuv420p"),(0,0,640,360)
    def close(self):pass
    def set_resolution(self,w,h):self.max_width,self.max_height=w,h


class Clipboard:
    def __init__(self):self.text="initial"
    def get_text(self):return self.text
    def set_text(self,text):self.text=text
    def close(self):pass


class MediaTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_rtc_auth_video_clipboard_without_input_and_host_disconnect(self):
        secret=secrets.token_urlsafe(18);clipboard=Clipboard();config=defaults()
        config["input"]={"keyboard":False,"mouse":False};config["video"]["allowed_codecs"]=["VP8"]
        device=SimpleNamespace(release_all=lambda:None)
        host=DesktopHost(Password(secret),Capture,device,ice_servers=[],allow_input=False,clipboard=clipboard,policy=config)
        peer=RTCPeerConnection(RTCConfiguration(iceServers=[]));peer.addTransceiver("video",direction="recvonly")
        channel=peer.createDataChannel("remmie-control-v1");messages=[];opened=asyncio.Event();video=asyncio.Event()
        @peer.on("track")
        def track_received(track):
            async def receive():
                frame=await track.recv()
                if frame.width==640:video.set()
            asyncio.create_task(receive())
        @channel.on("open")
        def on_open():channel.send(json.dumps({"type":"auth","password":secret}));opened.set()
        @channel.on("message")
        def on_message(raw):messages.append(json.loads(raw))
        try:
            await peer.setLocalDescription(await peer.createOffer())
            answer=await host.accept_offer({"type":"offer","sdp":peer.localDescription.sdp,"codec":"VP8"})
            await peer.setRemoteDescription(RTCSessionDescription(**answer))
            await asyncio.wait_for(opened.wait(),10);await asyncio.wait_for(video.wait(),10)
            ready=next(m for m in messages if m["type"]=="ready")
            self.assertFalse(ready["input"]);self.assertTrue(ready["features"]["clipboardSync"])
            self.assertEqual(host.active.video_codec,"VP8")
            channel.send(json.dumps({"type":"clipboard-set","text":"both directions"}))
            for _ in range(60):
                if clipboard.text=="both directions":break
                await asyncio.sleep(.05)
            self.assertEqual(clipboard.text,"both directions")
            await asyncio.sleep(.8);clipboard.text="host update"
            for _ in range(60):
                if any(m.get("type")=="clipboard-sync" and m.get("text")=="host update" for m in messages):break
                await asyncio.sleep(.05)
            self.assertTrue(any(m.get("text")=="host update" for m in messages))
            with temporary() as directory:
                task=asyncio.create_task(monitor(host,Path(directory),"test-instance"))
                await asyncio.sleep(.1)
                commands=Path(directory)/"commands.local"
                (commands/"disconnect.json").write_text(json.dumps({"action":"disconnect","instance":"test-instance","created":time.time()}))
                for _ in range(100):
                    if not host.active:break
                    await asyncio.sleep(.05)
                task.cancel();await asyncio.gather(task,return_exceptions=True)
                self.assertIsNone(host.active)
            self.assertTrue(any(m.get("type")=="error" and "disconnected" in m.get("message","") for m in messages))
        finally:
            await peer.close();await host.close()

    async def test_upload_download_permissions_enforced_over_http(self):
        session=SimpleNamespace(authenticated=True,close_task=None,file_token="test-token",file_tasks=set(),upload_ticket=None)
        files=FileService(uploads=False,downloads=False)
        host=SimpleNamespace(active=session,files=files,ice_servers=[],codec_backends={},audio_factory=None,close=lambda:None)
        app=web.Application()
        from remmie.signaling import errors,read_json
        app.middlewares.append(errors);files.routes(app,host,read_json)
        async with TestClient(TestServer(app)) as client:
            headers={"Authorization":"Bearer test-token"}
            for route,payload in [("upload",{"name":"test.txt","size":1}),("pick",{}),("browser-download",{})]:
                response=await client.post("/api/files/"+route,json=payload,headers=headers)
                self.assertEqual(response.status,403)

    async def test_upload_size_and_atomic_file_publication(self):
        with temporary() as directory:
            session=SimpleNamespace(authenticated=True,close_task=None,file_token="test-token",file_tasks=set(),upload_ticket=None)
            files=FileService(directory,uploads=True,downloads=False,limit=4)
            host=SimpleNamespace(active=session)
            app=web.Application()
            from remmie.signaling import errors,read_json
            app.middlewares.append(errors);files.routes(app,host,read_json)
            async with TestClient(TestServer(app)) as client:
                headers={"Authorization":"Bearer test-token"}
                denied=await client.post("/api/files/upload",json={"name":"test.txt","size":5},headers=headers)
                self.assertEqual(denied.status,400)
                for expected in ("test.txt","test (1).txt"):
                    begin=await client.post("/api/files/upload",json={"name":"test.txt","size":4},headers=headers)
                    ticket=await begin.json()
                    result=await client.put("/api/files/upload/"+ticket["id"],data=b"test",headers=headers)
                    self.assertEqual(result.status,200)
                    self.assertEqual((Path(directory)/expected).read_bytes(),b"test")


class GuiTests(unittest.TestCase):
    def test_all_modules_and_mode_switch_preserve_unsaved_custom_values(self):
        import tkinter as tk
        from remmie.host_app import HostApp,MODULES
        with temporary() as directory:
            control=Control(directory)
            root=tk.Tk();root.withdraw()
            try:
                app=HostApp(root,control)
                app.vars[("clipboard","interval")].set("1.25")
                app.vars[("files","limit_mib")].set("32")
                before=app.collect()
                for page in MODULES:
                    app.render(page)
                    for mode in ("Advanced","Simple"):
                        app.mode.set(mode);app.mode_changed();root.update_idletasks()
                        self.assertEqual(app.collect(),before)
                self.assertEqual(before["clipboard"]["interval"],1.25)
                self.assertFalse(control.config_path.exists())
            finally:root.destroy()


if __name__=="__main__":unittest.main()
