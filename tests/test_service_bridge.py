import io
import json
import os
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from remmie.service_bridge import DesktopBridge,BridgeCapture,bridge_input,read_reply,request,MAX_FRAME


class ProtocolTests(unittest.TestCase):
    def test_busy_pipe_waits_for_availability_without_fixed_delay(self):
        raw=json.dumps({'ok':True,'desktop':'Default'}).encode()
        class Pipe:
            def __init__(self):self.reader=io.BytesIO(struct.pack('<I',len(raw))+raw+struct.pack('<I',0));self.sent=[]
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,n):return self.reader.read(n)
            def write(self,value):self.sent.append(value);return len(value)
        pipe=Pipe()
        with patch('remmie.service_bridge.open',side_effect=[OSError('busy'),pipe]),patch('remmie.service_bridge._pipe_waiter') as waiter,patch('remmie.service_bridge.time.sleep') as sleep:
            waiter.return_value.return_value=True
            self.assertEqual(request('fixture',{'op':'state'})[0]['desktop'],'Default')
            waiter.return_value.assert_called_once();sleep.assert_not_called()
        self.assertEqual(json.loads(b''.join(pipe.sent)[4:]),{'op':'state'})

    def test_missing_pipe_retains_deadline_and_small_nonspinning_backoff(self):
        with patch('remmie.service_bridge.open',side_effect=OSError('missing')),patch('remmie.service_bridge._pipe_waiter') as waiter,patch('remmie.service_bridge.time.sleep') as sleep,patch('remmie.service_bridge.time.monotonic',side_effect=[0,.1,.2,2.1]):
            waiter.return_value.return_value=False
            with self.assertRaises(OSError):request('fixture',{'op':'state'},timeout=2)
            sleep.assert_called_once_with(.001)

    def test_lengths_and_explicit_worker_failure_are_rejected(self):
        for data in (struct.pack('<I',40000),struct.pack('<I',2)+b'{}'+struct.pack('<I',MAX_FRAME+1)):
            with self.assertRaises(ValueError):read_reply(io.BytesIO(data))
        data=json.dumps({'ok':False,'error':'denied'}).encode()
        with self.assertRaises(OSError):read_reply(io.BytesIO(struct.pack('<I',len(data))+data+struct.pack('<I',0)))

    def test_remote_input_uses_rpc_and_releases_recorded_keys(self):
        class Bridge:
            def __init__(self):self.calls=[]
            def call(self,op,**fields):self.calls.append((op,fields));return {},b''
        bridge=Bridge();device=bridge_input(bridge)
        device.apply({'type':'key','code':'KeyA','pressed':True},(0,0,100,100))
        device.apply({'type':'move','x':.5,'y':.5},(0,0,100,100))
        device.release_all()
        self.assertEqual([c[0] for c in bridge.calls],['input','move','input','release'])
        self.assertEqual(bridge.calls[0][1]['flags'],8)
        self.assertEqual(bridge.calls[2][1]['flags'],10)

    def test_service_entry_never_reenables_a_deliberate_stop(self):
        from remmie import service_entry
        from remmie.supervisor import write_json
        root=Path(__file__).resolve().parent.parent/'tests.local'
        root.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as directory:
            data=Path(directory);(data/'app.local').mkdir();write_json(data/'app.local/desired.local.json',{'sharing':False})
            with patch.dict(os.environ),patch.object(sys,'argv',['service_entry','--state-root',str(data),'--session','1']),patch('remmie.service_entry.logging.basicConfig'),patch('remmie.supervisor.start') as start:
                service_entry.main();start.assert_not_called()

    def test_relative_motion_buttons_and_wheel_fit_the_installed_worker_contract(self):
        class Bridge:
            def __init__(self):self.calls=[]
            def call(self,op,**fields):
                # Native worker whitelist, not the broader Win32 API mask.
                if op=='input' and fields['kind']==0 and fields['flags'] & ~0xD87F:
                    raise OSError('Invalid pointer event')
                self.calls.append((op,fields));return {},b''
        bridge=Bridge();device=bridge_input(bridge);bounds=(0,0,100,100)
        device.apply({'type':'relative-move','dx':-17,'dy':23},bounds)
        device.apply({'type':'button','button':0,'pressed':True,'relative':True},bounds)
        device.apply({'type':'button','button':0,'pressed':False,'relative':True},bounds)
        device.apply({'type':'wheel','dx':-120,'dy':120,'relative':True},bounds)
        self.assertEqual([fields['flags'] for op,fields in bridge.calls],[1,2,4,0x800,0x1000])
        self.assertEqual((bridge.calls[0][1]['dx'],bridge.calls[0][1]['dy']),(-17,23))
        self.assertEqual(bridge.calls[-1][1]['data'],0xFFFFFF88)

    def test_button_snapshot_can_catch_up_relative_motion_without_blocking_click(self):
        from remmie.profiles import PointerState
        class Bridge:
            def __init__(self):self.calls=[]
            def call(self,op,**fields):
                if op=='input' and fields['kind']==0 and fields['flags'] & ~0xD87F:raise OSError('Invalid pointer event')
                self.calls.append((op,fields));return {},b''
        bridge=Bridge();device=bridge_input(bridge);state=PointerState();state.reset('owned-input')
        state.apply({'epoch':'owned-input','seq':3,'relative':True,'totalX':9,'totalY':-4},device,None)
        device.apply({'type':'button','button':0,'pressed':True,'relative':True},None)
        device.release_all()
        self.assertEqual([fields.get('flags') for op,fields in bridge.calls if op=='input'],[1,2,4])

    def test_bridge_does_not_strip_other_invalid_flags_or_change_direct_injection(self):
        from remmie.windows import Input,MouseInput,WindowsInput
        class Bridge:
            def call(self,op,**fields):
                if fields['flags'] & ~0xD87F:raise OSError('Invalid pointer event')
        device=bridge_input(Bridge());event=Input(type=0);event.mouse=MouseInput(1,1,0,0x2001|0x40000,0,0)
        with self.assertRaisesRegex(OSError,'Invalid pointer event'):device._send(event)
        direct=WindowsInput()
        with patch.object(direct,'_send') as send:
            direct.apply({'type':'relative-move','dx':2,'dy':3},None)
            self.assertEqual(send.call_args.args[0].mouse.dwFlags,0x2001)


@unittest.skipUnless(sys.platform=='win32' and (Path(__file__).resolve().parent.parent/'RemmieServices.exe').is_file(),'Native Windows worker is not compiled')
class NativeWorkerTests(unittest.TestCase):
    def test_current_user_capture_and_protocol_in_ram(self):
        root=Path(__file__).resolve().parent.parent
        session=2147000000+os.getpid()%10000
        process=subprocess.Popen([str(root/'RemmieServices.exe'),'--agent',str(session)],cwd=root,creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            bridge=DesktopBridge(session)
            state,_=bridge.call('state')
            self.assertIn('desktop',state)
            capture=BridgeCapture(bridge,1,640,360)
            frame,bounds=capture.grab()
            self.assertGreater(frame.width,0);self.assertLessEqual(frame.width,640)
            self.assertGreater(bounds[2],0)
            if os.environ.get('REMMIE_TEST_INPUT')=='1':
                if state.get('secure') or state.get('shift_down'):self.skipTest('Normal desktop and released Shift required for opt-in input check')
                device=bridge_input(bridge)
                try:
                    device.apply({'type':'key','code':'ShiftLeft','pressed':True},bounds)
                    time.sleep(.1)
                    self.assertTrue(bridge.call('state')[0]['shift_down'])
                finally:device.release_all()
                time.sleep(.1)
                self.assertFalse(bridge.call('state')[0]['shift_down'])
            with self.assertRaises(OSError):bridge.call('unsupported-command')
            with self.assertRaises(OSError):bridge.call('input',kind=9)
        finally:
            process.terminate();process.wait(timeout=5)


if __name__=='__main__':unittest.main()
