"""Input revocation tests use synthetic capture and recording devices, never SendInput."""
import asyncio,copy,json,os,tempfile,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from aiortc import RTCPeerConnection,RTCConfiguration,RTCSessionDescription
from av import VideoFrame
from remmie import host_config
from remmie.host_control import Control
from remmie.host_runtime import PolicyInput,monitor
from remmie.input_policy import DEFAULTS
from remmie.session import DesktopHost,Password
from remmie.supervisor import write_json
from remmie.winprocess import process_identity

class Device:
    relative_mouse=True;direct_text=True
    def __init__(self):self.events=[];self.held=set()
    def apply(self,message,bounds):
        self.events.append(message.copy())
        if message['type'] in ('key','button'):
            identity=(message['type'],message.get('code',message.get('button')))
            if message.get('pressed'):self.held.add(identity)
            else:self.held.discard(identity)
    def shortcut(self,name):self.events.append({'type':'shortcut','name':name})
    def text_input(self,**edit):self.events.append({'type':'text-input',**edit})
    def release_all(self):self.events.append({'type':'release'});self.held.clear()

class Capture:
    def grab(self):
        frame=VideoFrame(640,360,'yuv420p')
        for plane in frame.planes:plane.update(bytes(plane.buffer_size))
        return frame,(0,0,640,360)
    def close(self):pass
    def set_relative_cursor(self,enabled):self.relative=enabled

class PolicyTests(unittest.TestCase):
    def test_new_immersive_options_round_trip_outside_legacy_base_input(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'settings.local.json';v=host_config.defaults();v['input'].update(keyboard=False,immersive_mouse=False)
            host_config.save(p,v);base=json.loads(p.read_text())
            self.assertEqual(set(base['input']),{'keyboard','mouse'});self.assertEqual(host_config.load(p)['input'],v['input'])
            base['input']['mouse']=False;p.write_text(json.dumps(base))
            self.assertFalse(host_config.load(p)['input']['mouse']);self.assertFalse(host_config.load(p)['input']['immersive_mouse'])
            p.with_name('input-'+p.name).unlink();self.assertTrue(host_config.load(p)['input']['immersive_mouse'])
            self.assertFalse(host_config.load(p)['input']['keyboard'])

    def test_hard_and_immersive_options_are_independent_at_the_device_boundary(self):
        device=Device();gate=PolicyInput(device,immersive_keyboard=False,immersive_mouse=False)
        for message in ({'type':'key'},{'type':'move'},{'type':'button'},{'type':'wheel'},{'type':'relative-move'},{'type':'shortcut'}):gate.apply(message,None)
        self.assertEqual([m['type'] for m in device.events],['key','move','button','wheel'])
        gate.set_policy({**DEFAULTS,'keyboard':False,'mouse':False})
        for kind in ('key','move','relative-move','button','wheel','shortcut'):gate.apply({'type':kind},None)
        self.assertEqual(len(device.events),4)
        with self.assertRaises(ValueError):gate.text_input(text='blocked')
        gate.apply({'type':'release'},None);self.assertEqual(device.events[-1]['type'],'release')

    def test_live_toggle_only_reports_success_after_host_acknowledgment(self):
        with tempfile.TemporaryDirectory() as folder:
            c=Control(folder);values={**DEFAULTS,'mouse':False}
            with patch.object(c,'status',side_effect=[{'alive':True},{'alive':True,'session':{'input_policy':values}}]):self.assertTrue(c.set_input_policy(values))
            self.assertEqual(c.configuration()['input'],values)
            with patch.object(c,'status',return_value={'alive':True,'session':{}}),self.assertRaisesRegex(ValueError,'not confirmed active'):c.set_input_policy(DEFAULTS,timeout=0)

    def test_stopped_host_saves_for_next_start_and_observer_cannot_write(self):
        with tempfile.TemporaryDirectory() as folder:
            c=Control(folder)
            with patch.object(c,'status',return_value={'alive':False}):self.assertFalse(c.set_input_policy({**DEFAULTS,'keyboard':False}))
            self.assertFalse(c.configuration()['input']['keyboard'])
            observer=Control(folder,observe=folder)
            before=c.config_path.read_bytes()
            with self.assertRaises(ValueError):observer.set_input_policy(DEFAULTS)
            self.assertEqual(c.config_path.read_bytes(),before)

    def test_host_can_reenable_input_after_starting_with_both_devices_disabled(self):
        config=host_config.defaults();config['input'].update(keyboard=False,mouse=False);device=Device()
        host=DesktopHost(Password('fixture-permissions'),Capture,PolicyInput(device,**config['input']),policy=config)
        self.assertFalse(host.allow_input)
        host.set_input_policy(DEFAULTS);self.assertTrue(host.allow_input);self.assertTrue(host.input_device.relative_mouse)

    def test_handover_candidate_and_active_viewer_are_both_revoked(self):
        config=host_config.defaults();device=Device();host=DesktopHost(Password('fixture-permissions'),Capture,PolicyInput(device),policy=config)
        sessions=[]
        for _ in range(2):
            s=SimpleNamespace(permissions={'keyboard':True,'mouse':True},authenticated=True,track=SimpleNamespace(capture=Capture()),send_input_permissions=lambda:None)
            sessions.append(s)
        host.active,host.candidate=sessions
        host.set_input_policy({**DEFAULTS,'keyboard':False,'mouse':False})
        self.assertTrue(all(not s.permissions['keyboard'] and not s.permissions['mouse'] for s in sessions))

    def test_failed_native_release_cannot_prevent_host_or_session_revocation(self):
        config=host_config.defaults();device=Device();host=DesktopHost(Password('fixture-permissions'),Capture,PolicyInput(device),policy=config)
        permissions={'keyboard':True,'mouse':True,'sound':False,'clipboard':False,'uploads':False,'downloads':False}
        session=SimpleNamespace(permissions=permissions.copy(),authenticated=True,track=SimpleNamespace(capture=Capture()),send_input_permissions=lambda:None)
        host.active=session
        with patch.object(device,'release_all',side_effect=OSError('fixture release failure')),patch('remmie.session.LOG.exception'):
            host.set_session_permissions({**permissions,'keyboard':False})
            self.assertFalse(session.permissions['keyboard'])
            host.set_input_policy({**DEFAULTS,'mouse':False})
            self.assertFalse(host.input_policy['mouse']);self.assertFalse(session.permissions['mouse'])

class GuiTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from remmie.host_app import HostApp
        self.folder=tempfile.TemporaryDirectory(prefix='remmie-input-gui-');self.root=tk.Tk();self.root.withdraw()
        self.tray=patch('remmie.tray.TrayIcon');self.tray.start()
        self.audio=patch('remmie.host_app.list_playback_devices',return_value=[]);self.audio.start()
        self.control=Control(self.folder.name);self.app=HostApp(self.root,self.control);self.app.mode.set('Advanced');self.app.render('Input')
    def tearDown(self):
        self.root.destroy();self.audio.stop();self.tray.stop();self.folder.cleanup()
    def test_toggle_saves_only_input_without_a_separate_save_click(self):
        from remmie.host_widgets import ToggleSwitch
        self.app.vars['sound','bitrate_kbps'].set('256')
        self.app.run=lambda operation,after=None:(operation(),after() if after else None)
        switches=[w for frame,_ in self.app.field_rows for w in frame.winfo_children() if isinstance(w,ToggleSwitch)]
        with patch.object(self.control,'set_input_policy',return_value=True) as apply:
            switches[0].invoke()
            self.assertFalse(apply.call_args.args[0]['keyboard']);self.assertTrue(apply.call_args.args[0]['mouse'])
            self.assertFalse(self.app.config['input']['keyboard']);self.assertEqual(self.app.vars['sound','bitrate_kbps'].get(),'256')
            switches[2].invoke();self.assertFalse(apply.call_args.args[0]['immersive_keyboard'])
            self.assertTrue(apply.call_args.args[0]['mouse']);self.assertIn('active',self.app.notice.cget('text'))
        labels=[w.cget('text') for w in switches]
        self.assertEqual(labels,['Allow viewer keyboard input','Allow viewer mouse input','Allow immersive keyboard capture','Allow immersive mouse (relative movement)'])
    def test_async_completion_keeps_status_polling_and_reconciles_the_applied_switches(self):
        values={**DEFAULTS,'keyboard':False};self.control.save({**self.control.configuration(),'input':values})
        self.app.events.put((None,lambda:None))
        current=self.control.status();current['alive']=True;current['session']={'input_policy':values}
        with patch.object(self.control,'status',return_value=current),patch.object(self.root,'after') as schedule:
            self.app.poll();schedule.assert_called_once()
        self.assertFalse(self.app.vars['input','keyboard'].get());self.assertIn('confirmed',self.app.input_status.cget('text'))

    def test_connection_keyboard_toggle_applies_immediately_without_applying_other_drafts(self):
        permissions={'keyboard':True,'mouse':True,'sound':True,'clipboard':True,'uploads':True,'downloads':True}
        status=self.control.status();status['session']={'viewer':True,'viewer_id':'fixture-viewer','permissions':permissions,'permission_limits':permissions.copy(),'input_policy':DEFAULTS}
        with patch.object(self.control,'status',return_value=status),patch.object(self.control,'command') as command:
            self.app.render('Permissions');self.app.run=lambda operation,after=None:(operation(),after() if after else None)
            self.app.session_permissions['sound'].set(False)
            self.app.session_input_widgets['keyboard'].invoke()
            value=command.call_args.args[0]['permissions']
            self.assertFalse(value['keyboard']);self.assertTrue(value['mouse']);self.assertTrue(value['sound'])

class LiveTests(unittest.IsolatedAsyncioTestCase):
    async def test_saved_policy_revokes_real_data_channels_and_releases_held_input_without_restart(self):
        with tempfile.TemporaryDirectory(prefix='remmie-input-policy-') as folder:
            control=Control(folder);config=control.configuration();config['video'].update(preferred_codec='VP8',resolution='640x360',fps=10)
            control.save(config);device=Device();host=DesktopHost(Password('isolated-live-policy'),Capture,PolicyInput(device),fps=10,policy=config,ice_servers=[])
            host.config_path=control.config_path;host.instance_id='policy-fixture'
            control.state.mkdir(parents=True,exist_ok=True)
            write_json(control.state/'status.local.json',{'supervisor':process_identity(os.getpid()),'phase':'running','ready':True,'instance':host.instance_id})
            task=asyncio.create_task(monitor(host,Path(folder)/'direct.local',host.instance_id))
            peer=RTCPeerConnection(RTCConfiguration(iceServers=[]));peer.addTransceiver('video',direction='recvonly')
            channel=peer.createDataChannel('remmie-control-v1');pointer=peer.createDataChannel('remmie-pointer-v1',ordered=False,maxRetransmits=0)
            ready=asyncio.Event();picture=asyncio.Event();pong=asyncio.Event();messages=[]
            @channel.on('open')
            def opened():channel.send(json.dumps({'type':'auth','password':'isolated-live-policy'}))
            @channel.on('message')
            def received(raw):
                m=json.loads(raw);messages.append(m)
                if m.get('type')=='ready':ready.set()
                if m.get('type')=='pong':pong.set()
            @peer.on('track')
            def track(track):
                async def receive():
                    frame=await track.recv();self.assertEqual(frame.width,640);picture.set()
                asyncio.create_task(receive())
            async def send(message):
                pong.clear();channel.send(json.dumps(message));channel.send(json.dumps({'type':'ping'}))
                await asyncio.wait_for(pong.wait(),5)
            async def apply(**changes):
                values={**control.configuration()['input'],**changes}
                self.assertTrue(await asyncio.to_thread(control.set_input_policy,values));return values
            try:
                await asyncio.wait_for(peer.setLocalDescription(await peer.createOffer()),20)
                answer=await asyncio.wait_for(host.accept_offer({'type':'offer','sdp':peer.localDescription.sdp,'codec':'VP8'}),20)
                await peer.setRemoteDescription(RTCSessionDescription(**answer));await asyncio.wait_for(ready.wait(),12);await asyncio.wait_for(picture.wait(),12)
                await send({'type':'key','code':'KeyA','pressed':True});await send({'type':'button','button':2,'pressed':True})
                self.assertEqual(len(device.held),2)
                # Connection-page permissions use the existing local command
                # path and affect only this authenticated viewer.
                await asyncio.to_thread(control.command,{'action':'permissions','permissions':{**host.active.permissions,'keyboard':False}})
                self.assertTrue(host.input_policy['keyboard']);self.assertTrue(control.configuration()['input']['keyboard'])
                start=len(device.events);await send({'type':'key','code':'KeyA','pressed':True})
                self.assertEqual(len(device.events),start);self.assertFalse(device.held)
                await asyncio.to_thread(control.command,{'action':'permissions','permissions':{**host.active.permissions,'keyboard':True}})
                await apply(keyboard=False);self.assertFalse(device.held)
                start=len(device.events)
                for m in ({'type':'key','code':'KeyA','pressed':True},{'type':'shortcut','name':'alt-tab'},{'type':'text-input','id':1,'text':'blocked'}):await send(m)
                self.assertEqual(len(device.events),start)
                await send({'type':'move','x':.2,'y':.2});self.assertEqual(device.events[-1]['type'],'move')
                await apply(keyboard=True,mouse=False)
                self.assertFalse(host.active.permissions['keyboard'])
                await asyncio.to_thread(control.command,{'action':'permissions','permissions':{**host.active.permissions,'keyboard':True}})
                start=len(device.events)
                for m in ({'type':'move','x':.5,'y':.5},{'type':'relative-move','dx':5,'dy':5},{'type':'button','button':0,'pressed':True},{'type':'wheel','dx':0,'dy':120}):await send(m)
                await send({'type':'pointer-reset','epoch':'blocked-pointer'})
                pointer.send(json.dumps({'epoch':'blocked-pointer','seq':1,'relative':False,'x':.3,'y':.3}));await asyncio.sleep(.15)
                self.assertEqual(len(device.events),start)
                await send({'type':'key','code':'KeyB','pressed':True});self.assertEqual(device.events[-1]['type'],'key')
                await apply(mouse=True,immersive_keyboard=False,immersive_mouse=False)
                await asyncio.to_thread(control.command,{'action':'permissions','permissions':{**host.active.permissions,'mouse':True}})
                start=len(device.events)
                await send({'type':'relative-move','dx':5,'dy':5});await send({'type':'shortcut','name':'alt-tab'})
                self.assertEqual(len(device.events),start)
                await send({'type':'move','x':.3,'y':.3});await send({'type':'key','code':'KeyC','pressed':True})
                self.assertEqual([m['type'] for m in device.events[-2:]],['move','key'])
                await apply(keyboard=False,mouse=False)
                self.assertFalse(host.allow_input);start=len(device.events)
                await send({'type':'key','code':'KeyD','pressed':True});await send({'type':'move','x':.5,'y':.5})
                self.assertEqual(len(device.events),start)
                await apply(keyboard=True,mouse=True,immersive_keyboard=True,immersive_mouse=True)
                await asyncio.to_thread(control.command,{'action':'allow-control','enabled':True})
                await send({'type':'key','code':'KeyE','pressed':True});self.assertEqual(device.events[-1]['type'],'key')
                saved=control.config_path.read_bytes()
                await asyncio.to_thread(control.command,{'action':'allow-control','enabled':False})
                self.assertFalse(device.held);self.assertFalse(any(host.active.permissions.values()))
                start=len(device.events)
                await send({'type':'key','code':'KeyF','pressed':True});await send({'type':'button','button':0,'pressed':True})
                self.assertEqual(len(device.events),start)
                await asyncio.to_thread(control.command,{'action':'allow-control','enabled':True})
                await send({'type':'key','code':'KeyG','pressed':True});self.assertEqual(device.events[-1]['code'],'KeyG')
                self.assertEqual(control.config_path.read_bytes(),saved)
                self.assertEqual(peer.connectionState,'connected');self.assertTrue(any(m.get('inputOptions',{}).get('immersiveKeyboard') is False for m in messages))
                self.assertEqual(host.instance_id,'policy-fixture')
            finally:
                task.cancel();await asyncio.gather(task,return_exceptions=True)
                await asyncio.wait_for(host.close(),15)
                await asyncio.wait_for(peer.close(),10)

if __name__=='__main__':unittest.main()
