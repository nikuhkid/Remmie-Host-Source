import copy
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from remmie.host_config import defaults, load
from remmie.host_setup import analyze, apply_recommendation, dimensions, recommendations
from remmie.host_control import Control


def hardware(width=1920,height=1080):
    return {'cpu':'Test CPU','logical_cpus':8,'ram_gib':16,'gpus':['Test GPU'],
            'displays':[{'number':1,'width':width,'height':height,'primary':True}], 'warnings':[]}


def sample(project,route,width,height,timeout):
    return {'route':route,'width':width,'height':height,'supported':True,
            'median_ms':3,'slowest_ms':5,'frames':8}


def report():return analyze(Path('.'),discover=hardware,sample=sample)


class RecommendationTests(unittest.TestCase):
    def test_all_profiles_keep_requested_routes_and_office_30(self):
        choices=recommendations(report())
        self.assertEqual({k:v['route'] for k,v in choices.items()},
            {'general':'h264-software','gaming':'h264-hardware','media':'av1','office':'vp9'})
        self.assertEqual({k:v['fps'] for k,v in choices.items()},
            {'general':30,'gaming':60,'media':60,'office':30})

    def test_non_nvidia_uses_software_without_inventing_hardware_support(self):
        def software(project,route,width,height,timeout):
            if route in ('av1','h264-hardware'):raise RuntimeError('Unavailable')
            return sample(project,route,width,height,timeout)
        r=analyze(Path('.'),discover=hardware,sample=software)
        choices=recommendations(r)
        self.assertEqual(choices['gaming']['route'],'h264-software')
        self.assertEqual(choices['media']['route'],'h264-software')
        self.assertEqual(choices['office']['route'],'vp9')
        self.assertEqual(apply_recommendation(defaults(),choices['gaming'],r)['video']['h264_encoder'],'software')

    def test_no_display_uses_conservative_size_without_upscaling(self):
        h=hardware();h['displays']=[]
        display,sizes=dimensions(h)
        self.assertEqual((display['width'],display['height']),(1280,720))
        self.assertTrue(all(w<=1280 and h<=720 for _,w,h in sizes))

    def test_small_and_wide_displays_preserve_supported_bounds(self):
        for width,height in ((1024,768),(1366,768),(3440,1440),(3840,2160)):
            _,sizes=dimensions(hardware(width,height))
            self.assertTrue(sizes)
            self.assertTrue(all(w<=width and h<=height for _,w,h in sizes))
            self.assertLessEqual(len(sizes),3)

    def test_av1_probe_respects_implemented_1080p_bound(self):
        calls=[]
        def measure(project,route,width,height,timeout):
            calls.append((route,width,height));return sample(project,route,width,height,timeout)
        analyze(Path('.'),discover=lambda:hardware(3840,2160),sample=measure)
        self.assertTrue(all(w<=1920 and h<=1080 for route,w,h in calls if route=='av1'))

    def test_ultrawide_still_tests_a_bounded_av1_size(self):
        r=analyze(Path('.'),discover=lambda:hardware(3440,1440),sample=sample)
        self.assertTrue(any(s['route']=='av1' and s['supported'] for s in r['samples']))

    def test_slow_encode_reduces_fps_and_tries_smaller_frames(self):
        def slow(project,route,width,height,timeout):
            return {**sample(project,route,width,height,timeout),'slowest_ms':25 if width>1280 else 7}
        choices=recommendations(analyze(Path('.'),discover=hardware,sample=slow))
        self.assertEqual(choices['gaming']['resolution'],'1280x720')
        self.assertEqual(choices['gaming']['fps'],60)
        self.assertEqual(choices['office']['resolution'],'1280x720')

    def test_no_success_never_claims_a_recommendation(self):
        def fail(*args):raise RuntimeError('No encoder')
        self.assertEqual(recommendations(analyze(Path('.'),discover=hardware,sample=fail)),{})

    def test_cancel_and_total_time_budget(self):
        cancel=threading.Event();cancel.set()
        with self.assertRaises(InterruptedError):analyze(Path('.'),discover=hardware,sample=sample,cancel=cancel)
        r=analyze(Path('.'),discover=hardware,sample=Mock(),clock=iter((0,31,31,31)).__next__)
        self.assertTrue(r['warnings']);self.assertFalse(r['samples'])

    def test_save_changes_only_reviewed_media_settings_and_keeps_password_gate(self):
        config=defaults();config['network']['hostname']='example.test';config['input']['keyboard']=False
        before=copy.deepcopy(config);r=report();choice=recommendations(r)['gaming']
        result=apply_recommendation(config,choice,r)
        self.assertEqual(config,before)
        for module in ('network','access','input','sound','files','clipboard'):
            self.assertEqual(result[module],before[module])
        self.assertIsNone(result['access']['password_verifier'])
        self.assertEqual(result['video']['preferred_codec'],'Auto')
        self.assertEqual(result['general']['profile'],'gaming')

    def test_no_unmeasured_size_or_combined_maxima_can_be_saved(self):
        r=report();choice=recommendations(r)['general']
        with self.assertRaises(ValueError):apply_recommendation(defaults(),{**choice,'resolution':'3840x2160'},r)
        with self.assertRaises(ValueError):apply_recommendation(defaults(),{**choice,'fps':60},r)


class SetupGuiTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from remmie.host_app import HostApp
        self.temp=tempfile.TemporaryDirectory()
        self.environment=patch.dict(os.environ,{'REMMIE_STATE_ROOT':self.temp.name});self.environment.start()
        self.control=Control(self.temp.name)
        self.root=tk.Tk();self.root.withdraw()
        self.tray=patch('remmie.tray.TrayIcon',side_effect=OSError('Test tray disabled'));self.tray.start()
        self.app=HostApp(self.root,self.control)

    def tearDown(self):
        self.root.destroy();self.tray.stop();self.environment.stop();self.temp.cleanup()

    def test_fresh_opens_setup_without_writing_or_sharing(self):
        self.assertEqual(self.app.page,'Main')
        self.assertFalse(self.control.config_path.exists())
        self.assertFalse(self.control.desired_path.exists())
        self.assertFalse(self.app.setup_flow.path.exists())
        self.assertFalse(self.app.save_button.winfo_manager())

    def test_existing_configuration_is_not_replaced_or_auto_prompted(self):
        self.control.save(defaults())
        self.assertFalse(self.app.setup_flow.is_first_launch())

    def test_skip_persists_only_assistant_state_and_keeps_password_required(self):
        self.app.setup_flow.skip()
        self.assertEqual(self.app.page,'Settings')
        self.assertFalse(self.control.config_path.exists())
        self.assertFalse(self.control.desired_path.exists())
        self.assertEqual(json.loads(self.app.setup_flow.path.read_text())['status'],'skipped')

    def test_analysis_and_review_leave_settings_untouched(self):
        flow=self.app.setup_flow;flow.events.put((report(),None));flow.process()
        self.assertEqual(flow.step,1);self.root.update_idletasks()
        flow.review();self.root.update_idletasks()
        self.assertEqual(flow.step,2)
        self.assertFalse(self.control.config_path.exists())
        self.assertFalse(self.control.desired_path.exists())

    def test_explicit_save_goes_to_access_and_never_starts(self):
        flow=self.app.setup_flow;flow.report=report();flow.step=1;flow.profile.set('gaming');flow.review()
        with patch('remmie.setup_ui.messagebox.askyesno',return_value=True):flow.save()
        config=load(self.control.config_path)
        self.assertEqual(config['general']['profile'],'gaming');self.assertEqual(config['video']['fps'],60)
        self.assertIsNone(config['access']['password_verifier']);self.assertEqual(self.app.page,'Settings')
        self.assertFalse(self.control.desired_path.exists())
        self.assertEqual(json.loads(flow.path.read_text())['status'],'saved')

    def test_decline_and_unsaved_drafts_are_preserved(self):
        flow=self.app.setup_flow;flow.report=report();flow.step=1;flow.review()
        with patch('remmie.setup_ui.messagebox.askyesno',return_value=False):flow.save()
        self.assertFalse(self.control.config_path.exists())
        self.app.vars['video','fps'].set('15')
        with patch('remmie.setup_ui.messagebox.showinfo') as prompt:flow.save()
        prompt.assert_called_once();self.assertFalse(self.control.config_path.exists())


if __name__=='__main__':unittest.main()
