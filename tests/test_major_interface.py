"""Major-interface acceptance checks; execute only in the owned test guest."""
import asyncio,copy,json,os,tempfile,tkinter as tk,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch

if os.environ.get('USERNAME')!='WDAGUtilityAccount' or not Path('C:/RemmieTests/sandbox-only.marker').is_file():
    raise RuntimeError('Run candidate functional tests in the marked disposable Sandbox only')

from remmie import host_config
from remmie.host_app import HostApp
from remmie.host_control import Control
from remmie.host_interface import SIMPLE_PAGES,ADVANCED_PAGES
from remmie.session import DesktopHost,DesktopSession,Password

PROJECT=Path(__file__).resolve().parents[1]

def labels(widget):
    result=[]
    for child in widget.winfo_children():
        try:result.append(child.cget('text'))
        except tk.TclError:pass
        result.extend(labels(child))
    return result

class InterfaceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.env=patch.dict(os.environ,{'REMMIE_STATE_ROOT':self.temp.name});self.env.start()
        self.root=tk.Tk();self.root.withdraw()
        self.tray=patch('remmie.tray.TrayIcon');self.tray.start()
        self.devices=patch('remmie.host_app.list_playback_devices',return_value=[]);self.devices.start()
        self.control=Control(PROJECT);self.app=HostApp(self.root,self.control)
    def tearDown(self):
        self.root.destroy();self.devices.stop();self.tray.stop();self.env.stop();self.temp.cleanup()
    def test_navigation_and_mode_transition(self):
        self.assertEqual(self.app.visible_pages(),SIMPLE_PAGES)
        self.assertEqual([p for p,b in self.app.nav_buttons.items() if b.winfo_manager()],list(SIMPLE_PAGES))
        self.app.mode.set('Advanced');self.app.render('Video')
        self.assertEqual([p for p,b in self.app.nav_buttons.items() if b.winfo_manager()],list(ADVANCED_PAGES))
        self.app.mode.set('Simple');self.app.mode_changed();self.assertEqual(self.app.page,'Main')
        self.assertEqual(ADVANCED_PAGES[-2:],('Diagnostics','About'))
    def test_only_persistent_configuration_pages_have_save(self):
        self.app.mode.set('Advanced')
        for page in ADVANCED_PAGES:
            self.app.render(page)
            self.assertEqual(bool(self.app.save_button.winfo_manager()),page in ('Settings','Video','Sound','Clipboard','Files','Network'),page)
        self.app.setup_open=True;self.app.render('Settings');self.assertFalse(self.app.save_button.winfo_manager())
    def test_settings_merge_and_exact_labels(self):
        self.app.render('Settings');simple=labels(self.app.content)
        for text in ('Host Name','Default Profile','Automatic Setup','Close Behavior'):self.assertIn(text,simple)
        for text in ('Watchdog Delay','Startup Behavior','Local Host Password'):self.assertNotIn(text,simple)
        self.app.mode.set('Advanced');self.app.render('Settings');advanced=labels(self.app.content)
        for text in ('Host Name','Default Profile','Automatic Setup','Close Behavior','Watchdog Delay','Startup Behavior','Local Host Password'):self.assertIn(text,advanced)
        self.assertTrue({'Setup','General','Access','Overview','Connection','Updates'}.isdisjoint(self.app.nav_buttons))
    def test_main_actions_and_viewer_telemetry(self):
        view=self.status();view['session'].update(codec='VP9',resolution='1920x1080',target_fps=30,connected_seconds=12)
        with patch.object(self.control,'status',return_value=view):self.app.render('Main')
        for name in ('Start','Restart','Stop','Disconnect Viewer','Allow Control'):self.assertIn(name,labels(self.app.content))
        self.assertIn('1920x1080',self.app.connection_details.cget('text'))
        self.assertIn('VP9',self.app.connection_details.cget('text'))
    def status(self):
        status=self.control.status();status.update(alive=True,instance='fixture-host')
        status['session']={'viewer':True,'viewer_id':'viewer-A','allow_control':True,'permissions':{k:True for k in ('keyboard','mouse','clipboard','sound','uploads','downloads')},'permission_limits':{k:True for k in ('keyboard','mouse','clipboard','sound','uploads','downloads')}}
        return status
    def test_simple_grouped_permissions_apply_immediately_without_config_changes(self):
        status=self.status();status['session']['permissions']['sound']=False
        self.app.run=lambda operation,after=None:operation()
        before=self.control.config_path.exists()
        with patch.object(self.control,'status',return_value=status),patch.object(self.control,'command') as command:
            self.app.render('Permissions')
            self.assertEqual([tuple(k) for k,_,_ in self.app.permission_groups],[('keyboard','mouse'),('uploads','downloads'),('clipboard',),('sound',)])
            self.app.permission_groups[0][2].invoke()
            value=command.call_args.args[0]
            self.assertFalse(value['permissions']['keyboard']);self.assertFalse(value['permissions']['mouse'])
            self.assertFalse(value['permissions']['sound']);self.assertEqual(value['viewer_id'],'viewer-A')
            self.app.permission_groups[1][2].invoke();self.assertFalse(command.call_args.args[0]['permissions']['uploads']);self.assertFalse(command.call_args.args[0]['permissions']['downloads'])
            self.assertNotIn('Release remote keys and buttons',labels(self.app.content))
        self.assertEqual(self.control.config_path.exists(),before)
    def test_combined_enable_respects_individual_saved_limits(self):
        status=self.status();status['session']['permissions'].update(keyboard=False,mouse=False);status['session']['permission_limits']['mouse']=False
        self.app.run=lambda operation,after=None:operation()
        with patch.object(self.control,'status',return_value=status),patch.object(self.control,'command') as command:
            self.app.render('Permissions');self.app.permission_groups[0][2].invoke()
            self.assertTrue(command.call_args.args[0]['permissions']['keyboard']);self.assertFalse(command.call_args.args[0]['permissions']['mouse'])
    def test_stale_viewer_and_no_viewer_cannot_receive_a_permission_change(self):
        status=self.status()
        with patch.object(self.control,'status',return_value=status),patch.object(self.control,'command') as command:
            self.app.render('Permissions');status['session']['viewer_id']='viewer-B'
            self.app.permission_changed(('clipboard',),False);command.assert_not_called()
            status['session']={};self.app.update_permissions({})
            self.assertTrue(all('disabled' in switch.state() for _,_,switch in self.app.permission_groups))
    def test_master_off_blocks_permission_widgets_except_sound(self):
        status=self.status();status['session']['allow_control']=False
        with patch.object(self.control,'status',return_value=status):self.app.render('Permissions')
        for keys,_,switch in self.app.permission_groups:self.assertEqual('disabled' in switch.state(),keys!=('sound',))
    def test_advanced_permissions_and_release_action(self):
        self.app.mode.set('Advanced')
        with patch.object(self.control,'status',return_value=self.status()):self.app.render('Permissions')
        self.assertEqual(len(self.app.permission_groups),6)
        self.assertIn('Release remote keys and buttons',labels(self.app.content))
    def test_password_dialog_cancel_and_save_do_not_start_sharing(self):
        with patch('remmie.host_interface.PasswordDialog',return_value=SimpleNamespace(value=None)),patch.object(self.control,'start') as start:
            self.assertFalse(self.app.ensure_password());self.assertFalse(self.control.config_path.exists());start.assert_not_called()
        record=Password('sandbox-password-1').record()
        with patch('remmie.host_interface.PasswordDialog',return_value=SimpleNamespace(value=record)),patch.object(self.control,'start') as start:
            self.assertTrue(self.app.ensure_password());self.assertEqual(self.control.configuration()['access']['password_verifier'],record);start.assert_not_called()
        self.assertFalse(self.control.desired_path.exists())
    def test_existing_password_does_not_prompt_or_change(self):
        config=self.control.configuration();config['access']['password_verifier']=Password('saved-sandbox-password').record();self.control.save(config);before=self.control.config_path.read_bytes()
        with patch('remmie.host_interface.PasswordDialog') as dialog:self.assertTrue(self.app.ensure_password());dialog.assert_not_called()
        self.assertEqual(self.control.config_path.read_bytes(),before)
    def test_real_password_modal_rejects_mismatch_then_saves_without_sharing(self):
        def all_widgets(widget):
            for child in widget.winfo_children():
                yield child
                yield from all_widgets(child)
        def fill_dialog():
            dialog=next(w for w in self.root.winfo_children() if isinstance(w,tk.Toplevel))
            widgets=list(all_widgets(dialog));entries=[w for w in widgets if w.winfo_class()=='TEntry']
            save=next(w for w in widgets if w.winfo_class()=='TButton' and w.cget('text')=='Save password')
            entries[0].insert(0,'generated-guest-password');entries[1].insert(0,'mismatch');save.invoke()
            self.assertTrue(dialog.winfo_exists());self.assertFalse(self.control.config_path.exists())
            entries[1].delete(0,'end');entries[1].insert(0,'generated-guest-password');save.invoke()
        self.root.after(50,fill_dialog)
        with patch('remmie.host_interface.messagebox.showerror') as error:
            self.assertTrue(self.app.ensure_password());error.assert_called_once()
        self.assertIsNotNone(self.control.configuration()['access']['password_verifier'])
        self.assertFalse(self.control.desired_path.exists())
    def test_about_identity_is_runtime_machine_and_version_not_host_label(self):
        with patch('remmie.about.platform.node',return_value='SANDBOX-COMPUTER'):
            self.app.render('About');text=labels(self.app.content)
        self.assertIn('Version: 1.0.0',text);self.assertIn('Author: nikuhkid\nMachine: SANDBOX-COMPUTER',text)
        self.assertIn('View Licences',text)
    def test_factory_network_and_saved_explicit_choice(self):
        self.assertEqual(self.app.config['network']['mode'],'public');self.assertEqual(self.app.config['network']['hostname'],'')
        value=self.app.collect();value['network'].update(mode='both',tailscale_hostname='fixture.tail.ts.net');self.control.save(value)
        loaded=self.control.configuration();self.assertEqual(loaded['network']['mode'],'both')

class SessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from test_host_app import Capture
        self.config=host_config.defaults();self.device=SimpleNamespace(release_all=Mock(),apply=Mock())
        self.files=SimpleNamespace(uploads=True,downloads=True)
        with patch('remmie.h264_nvenc.available',return_value=False):
            self.host=DesktopHost(Password('sandbox-session-password'),Capture,self.device,clipboard=SimpleNamespace(close=Mock()),files=self.files,audio_factory=lambda:None,policy=self.config)
        self.peer=SimpleNamespace(permissions=self.host.permission_defaults(),authenticated=True,viewer_id='A',allow_control=True,file_tasks=set(),download_ticket='old',upload_ticket='old',native_download='old',send_input_permissions=Mock(),track=SimpleNamespace(capture=Capture()))
        self.host.active=self.peer
    async def test_master_off_revokes_real_permissions_and_pending_transfers_for_both_peers(self):
        self.peer.permissions['sound']=False
        pending=asyncio.get_running_loop().create_future();self.peer.file_tasks.add(pending)
        candidate=SimpleNamespace(**{**self.peer.__dict__,'permissions':self.peer.permissions.copy(),'send_input_permissions':Mock(),'file_tasks':set()})
        self.host.candidate=candidate;before=copy.deepcopy(self.config)
        self.host.set_control_enabled(False)
        for peer in (self.peer,candidate):self.assertFalse(peer.allow_control);self.assertFalse(any(peer.permissions.values()));self.assertIsNone(peer.download_ticket)
        self.assertTrue(pending.cancelled());self.device.release_all.assert_called();self.assertEqual(self.config,before)
        with self.assertRaises(ValueError):self.host.set_session_permissions({**self.peer.permissions,'keyboard':True})
        self.host.set_session_permissions({**self.peer.permissions,'sound':True});self.assertTrue(self.peer.permissions['sound'])
    async def test_master_on_applies_saved_defaults_and_never_grants_beyond_them(self):
        self.config['input']['mouse']=False;self.host.input_policy['mouse']=False;self.config['clipboard']['enabled']=False
        self.host.set_control_enabled(False);self.host.set_control_enabled(True)
        self.assertEqual(self.peer.permissions,self.host.permission_defaults());self.assertFalse(self.peer.permissions['mouse']);self.assertFalse(self.peer.permissions['clipboard'])
    async def test_master_off_keeps_only_previously_allowed_sound(self):
        self.host.set_control_enabled(False)
        self.assertTrue(self.peer.permissions['sound'])
        self.assertFalse(any(value for key,value in self.peer.permissions.items() if key!='sound'))
    async def test_individual_changes_are_immediate_and_survive_pending_handover(self):
        candidate=SimpleNamespace(**{**self.peer.__dict__,'permissions':self.peer.permissions.copy(),'send_input_permissions':Mock(),'file_tasks':set()});self.host.candidate=candidate
        before=copy.deepcopy(self.config)
        for key in self.peer.permissions:
            self.host.set_session_permissions({**self.peer.permissions,key:False});self.assertFalse(candidate.permissions[key])
            self.host.set_session_permissions({**self.peer.permissions,key:True});self.assertTrue(candidate.permissions[key])
        self.assertEqual(self.config,before)
    async def test_new_session_uses_defaults_instead_of_previous_restrictions(self):
        self.host.set_control_enabled(False)
        session=DesktopSession(self.host)
        try:self.assertTrue(session.allow_control);self.assertEqual(session.permissions,self.host.permission_defaults());self.assertNotEqual(session.viewer_id,self.peer.viewer_id)
        finally:await session.end()
    async def test_saved_input_policy_cannot_bypass_master_gate(self):
        self.host.set_control_enabled(False)
        self.host.set_input_policy({**self.host.input_policy,'keyboard':False})
        self.host.set_input_policy({**self.host.input_policy,'keyboard':True})
        self.assertFalse(self.peer.permissions['keyboard'])

class ScheduleTests(unittest.TestCase):
    setUp=InterfaceTests.setUp
    tearDown=InterfaceTests.tearDown
    def test_launch_then_24h_and_manual_checks_do_not_move_automatic_schedule(self):
        flow=self.app.updates_flow;flow.configured=True;flow.next_check=100
        def thread(**kwargs):return SimpleNamespace(start=kwargs['target'])
        result={'available':False,'current':{'display_version':'1.0.0'}}
        with patch('remmie.updates_ui.threading.Thread',side_effect=thread),patch('remmie.updates_ui.updates.check',return_value=result) as check,patch('remmie.updates_ui.time.monotonic',return_value=100) as clock:
            flow.process();flow.process();self.assertEqual(check.call_count,1);self.assertEqual(flow.next_check,86500)
            clock.return_value=500;flow.check();flow.process();self.assertEqual(check.call_count,2);self.assertEqual(flow.next_check,86500)
            clock.return_value=86499;flow.process();self.assertEqual(check.call_count,2)
            clock.return_value=86500;flow.process();flow.process();self.assertEqual(check.call_count,3);self.assertEqual(flow.next_check,172900)

    def test_check_failure_waits_24h_and_disabled_automatic_does_not_run(self):
        flow=self.app.updates_flow;flow.configured=True;flow.next_check=100
        def thread(**kwargs):return SimpleNamespace(start=kwargs['target'])
        with patch('remmie.updates_ui.threading.Thread',side_effect=thread),patch('remmie.updates_ui.updates.check',side_effect=OSError('offline')) as check,patch('remmie.updates_ui.time.monotonic',return_value=100):
            flow.process();flow.process();flow.process();self.assertEqual(check.call_count,1)
            self.assertEqual(flow.next_check,86500);self.assertIn('offline',flow.message)
            flow.next_check=0;flow.automatic.set(False);flow.process();self.assertEqual(check.call_count,1)
