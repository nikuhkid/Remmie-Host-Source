import unittest
from types import SimpleNamespace
from remmie.text_input import key_events, validate_edit
from remmie.windows import WindowsInput
from remmie.service_bridge import bridge_input
from remmie.session import DesktopSession
from remmie.host_runtime import PolicyInput


class Recorded(WindowsInput):
    def __init__(self): self.events=[];self.keys=set();self.buttons=set()
    def _send(self,event): self.events.append((event.key.wScan,event.key.dwFlags))


class TextTests(unittest.TestCase):
    def test_production_policy_forwards_native_text_capability_and_input(self):
        device=Recorded();policy=PolicyInput(device)
        self.assertTrue(getattr(policy,'direct_text',False))
        policy.text_input('Olá 🙂',erase=1)
        self.assertEqual(device.events,key_events('Olá 🙂',erase=1))
        policy.text_input(keys=['ControlLeft','KeyA'])
        self.assertEqual(device.events[-4:],key_events(keys=['ControlLeft','KeyA']))

    def test_production_policy_denies_text_when_keyboard_disabled_or_device_missing(self):
        device=Recorded();policy=PolicyInput(device,keyboard=False)
        self.assertFalse(getattr(policy,'direct_text',False))
        with self.assertRaises(ValueError):policy.text_input('a')
        self.assertEqual(device.events,[])
        for unsupported in (SimpleNamespace(direct_text=True),SimpleNamespace(text_input=lambda **kw:None)):
            self.assertFalse(getattr(PolicyInput(unsupported),'direct_text',False))

    def test_unicode_surrogate_pairs_and_erase_order(self):
        device=Recorded();device.text_input('Olá 🙂世界',erase=2)
        expected=key_events('Olá 🙂世界',erase=2)
        self.assertEqual(device.events,expected)
        self.assertEqual(device.events[:4],[(14,8),(14,10),(14,8),(14,10)])
        self.assertIn((0xD83D,4),device.events);self.assertIn((0xDE42,6),device.events)
    def test_line_endings_tabs_and_chord_pairing(self):
        self.assertEqual(key_events('\r\n\t'),[(28,8),(28,10),(15,8),(15,10)])
        self.assertEqual(key_events(keys=['ControlLeft','KeyA']),[(29,8),(30,8),(30,10),(29,10)])
    def test_invalid_and_oversized_edits_are_rejected_before_events(self):
        for text in ('\0','\uD800','\uDC00','x'*65):
            with self.assertRaises(ValueError): validate_edit(text)
        for kwargs in ({'erase':True},{'erase':33},{'keys':['unknown']},{'keys':['KeyA']*2},{'text':'a','keys':['KeyA']}):
            with self.assertRaises(ValueError): validate_edit(**kwargs)
    def test_partial_failure_releases_only_the_pending_down(self):
        device=Recorded();original=device._send
        def send(event):
            if len(device.events)==1: device.events.append(('failed',0));raise OSError('synthetic partial failure')
            original(event)
        device._send=send
        with self.assertRaises(OSError): device.text_input('é')
        self.assertEqual(device.events,[(233,4),('failed',0),(233,6)])
    def test_bridge_uses_one_bounded_rpc_and_detects_old_worker(self):
        class Bridge:
            capable=False
            def __init__(self):self.calls=[]
            def call(self,op,**fields):self.calls.append((op,fields));return {'text_input':self.capable},b''
        bridge=Bridge();device=bridge_input(bridge)
        self.assertFalse(device.direct_text);bridge.capable=True;self.assertTrue(device.direct_text)
        device.text_input('🙂',erase=1)
        self.assertEqual(bridge.calls[-1],('text',{'text':'🙂','erase':1,'keys':[]}))
    def fixture(self):
        replies=[];device=Recorded()
        session=SimpleNamespace(last_text_id=0,direct_text=True,permissions={'keyboard':True},
            track=SimpleNamespace(bounds=(0,0,100,100),recovering=False),
            send=lambda kind,**fields:replies.append({'type':kind,**fields}))
        session.manager=SimpleNamespace(input_policy={'keyboard':True,'mouse':True,'immersive_keyboard':True,'immersive_mouse':True},active=session,allow_input=True,input_device=device)
        return session,device,replies
    def test_session_edit_is_ordered_deduplicated_and_never_echoes_text(self):
        session,device,replies=self.fixture()
        DesktopSession.receive_text(session,{'id':1,'text':'é'})
        self.assertTrue(replies[-1]['ok']);self.assertNotIn('text',replies[-1])
        before=list(device.events);DesktopSession.receive_text(session,{'id':1,'text':'é'})
        self.assertEqual(device.events,before);self.assertFalse(replies[-1]['ok'])
    def test_permissions_display_and_nonactive_sessions_reject_without_input(self):
        for change in ('permission','active','capture','feature'):
            session,device,replies=self.fixture()
            if change=='permission':session.permissions['keyboard']=False
            if change=='active':session.manager.active=None
            if change=='capture':session.track.recovering=True
            if change=='feature':session.direct_text=False
            DesktopSession.receive_text(session,{'id':1,'text':'secret'})
            self.assertFalse(replies[-1]['ok']);self.assertEqual(device.events,[])
    def test_bad_ids_and_keys_are_rejected(self):
        session,device,replies=self.fixture()
        DesktopSession.receive_text(session,{'id':True,'text':'a'});self.assertEqual(replies,[])
        DesktopSession.receive_text(session,{'id':1,'text':'a'*65})
        self.assertFalse(replies[-1]['ok']);self.assertEqual(device.events,[])


if __name__=='__main__':unittest.main()
