import ctypes
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from remmie.host_app import HostApp,MODULES
from remmie.host_control import Control
from remmie.host_widgets import MappedChoice,ToggleSwitch,opus_choices
from remmie.playback_devices import PlaybackDevice,PropertyVariant,playback_choices


class HostUxTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory(prefix='remmie-host-ux-')
        self.root=tk.Tk();self.root.withdraw()
        self.tray=patch('remmie.tray.TrayIcon');self.tray.start()
        self.discovery=patch('remmie.host_app.list_playback_devices',return_value=[]);self.discovery.start()
        self.control=Control(Path(self.folder.name))
        self.app=HostApp(self.root,self.control);self.app.mode.set("Advanced")

    def tearDown(self):
        self.root.destroy();self.discovery.stop();self.tray.stop();self.folder.cleanup()

    def test_switch_toggles_and_disabled_state_preserve_native_checkbutton_behavior(self):
        self.app.render('Input')
        switches=[w for frame,_ in self.app.field_rows for w in frame.winfo_children() if isinstance(w,ToggleSwitch)]
        self.assertEqual(len(switches),4)
        variable=self.app.vars[('input','keyboard')];self.assertTrue(variable.get())
        with patch.object(self.control,'set_input_policy',return_value=False):
            switches[0].invoke();self.assertFalse(variable.get())
        switches[0].state(['disabled']);switches[0].invoke();self.assertFalse(variable.get())

    def test_playback_refresh_changes_labels_without_overwriting_selected_id(self):
        selected=self.app.vars[('sound','device_id')];selected.set('headset-id')
        self.app.render('Sound')
        self.app.audio_refreshing=False
        self.app.audio_devices=[PlaybackDevice('speaker-id','Speakers',True),PlaybackDevice('headset-id','Headphones')]
        self.app.update_audio_choices();self.assertEqual(self.app.endpoint_choice.get(),'Headphones')
        self.app.audio_devices=[PlaybackDevice('speaker-id','Speakers',True)]
        self.app.update_audio_choices();self.assertIn('unavailable',self.app.endpoint_choice.get())
        self.assertEqual(selected.get(),'headset-id')
        self.app.endpoint_choice.label_variable.set('Follow Windows default');self.app.endpoint_choice.selected()
        self.assertEqual(selected.get(),'')
        self.assertFalse(self.control.config_path.exists())

    def test_refresh_error_and_late_completion_keep_the_selection(self):
        self.app.vars[('sound','device_id')].set('selected-id');self.app.render('Sound')
        self.app.audio_devices=[PlaybackDevice('selected-id','Selected')]
        self.app.audio_events.put((None,'Audio device is busy'));self.app.process_audio_events()
        self.assertEqual(self.app.vars[('sound','device_id')].get(),'selected-id')
        self.assertIn('Existing selection kept',self.app.audio_device_status.cget('text'))
        self.app.render('Video')
        self.app.audio_events.put(([PlaybackDevice('new-id','New output')],None));self.app.process_audio_events()
        self.assertEqual(self.app.audio_devices[0].id,'new-id')
        self.assertEqual(self.app.collect()['sound']['device_id'],'selected-id')

    def test_quality_presets_and_existing_custom_bitrate_round_trip(self):
        self.app.mode.set('Advanced');self.app.vars[('sound','bitrate_kbps')].set('200');self.app.render('Sound')
        self.assertEqual(self.app.bitrate_choice.get(),'200 kbps · Custom')
        self.assertTrue(self.app.bitrate_choice.instate(['disabled']))
        self.app.vars[('sound','profile_defaults')].set(False);self.app.update_sound_manual()
        self.assertFalse(self.app.bitrate_choice.instate(['disabled']))
        self.app.bitrate_choice.label_variable.set('256 kbps · Very high');self.app.bitrate_choice.selected()
        self.assertEqual(self.app.collect()['sound']['bitrate_kbps'],256)
        self.assertEqual({int(v) for _,v in opus_choices()},{32,48,64,96,128,160,192,256,320})
        self.assertFalse(self.control.config_path.exists())

    def test_all_modules_and_modes_preserve_draft_and_field_order(self):
        self.app.vars[('sound','bitrate_kbps')].set('200')
        self.app.vars[('sound','device_id')].set('disconnected-device')
        self.app.vars[('clipboard','interval')].set('1.25');before=self.app.collect()
        initial_traces=len(self.app.vars[('sound','bitrate_kbps')].trace_info())
        for page in MODULES:
            for mode in ('Advanced','Simple','Advanced'):
                self.app.mode.set(mode);self.app.render(page);self.root.update_idletasks()
                self.assertEqual(self.app.collect(),before)
                packed=list(self.app.fields_body.pack_slaves()) if self.app.field_rows else []
                expected=[f for f,advanced in self.app.field_rows if not advanced or mode=='Advanced']
                self.assertEqual(packed,expected)
        self.assertEqual(len(self.app.vars[('sound','bitrate_kbps')].trace_info()),initial_traces)

    def test_duplicate_device_names_have_unique_choices_and_stable_values(self):
        choices=playback_choices([PlaybackDevice('a','Speakers'),PlaybackDevice('b','Speakers'),PlaybackDevice('c','Speakers (2)')])
        self.assertEqual(len({label for label,_ in choices}),len(choices))
        self.assertEqual([v for _,v in choices],['','a','b','c'])

    def test_propvariant_matches_windows_pointer_width(self):
        self.assertEqual(ctypes.sizeof(PropertyVariant),24 if ctypes.sizeof(ctypes.c_void_p)==8 else 16)


if __name__=='__main__':unittest.main()
