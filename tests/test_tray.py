import json
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from remmie.host_control import Control
from remmie.host_app import HostApp
from remmie.tray import menu_items


class FakeTray:
    def __init__(self,*args):self.available=True;self.stopped=False
    def update(self,**values):pass
    def stop(self):self.stopped=True;self.available=False


class FixtureControl(Control):
    def __init__(self,folder):
        super().__init__(folder);self.alive=True;self.stop_calls=0;self.stop_error=False
    def status(self):
        return {"alive":self.alive,"ready":self.alive,"phase":"running" if self.alive else "stopped",
                "session":{},"mode":"test","restarts":0,"last_error":"","countdown":0}
    def stop(self):
        self.stop_calls+=1
        if self.stop_error:raise ValueError("Deliberate stop failure")
        self.alive=False


class TrayPreferenceTests(unittest.TestCase):
    def test_close_preference_and_simple_advanced_mode_preserve_each_other(self):
        with tempfile.TemporaryDirectory() as folder:
            control=Control(folder)
            self.assertEqual(control.ui_preferences(),{"mode":"Simple","close_action":"exit"})
            control.set_close_action("tray");control.set_mode("Advanced")
            self.assertEqual(Control(folder).ui_preferences(),{"mode":"Advanced","close_action":"tray"})
            control.set_mode("Simple");control.set_close_action("exit")
            self.assertEqual(control.ui_preferences(),{"mode":"Simple","close_action":"exit"})
            self.assertFalse(control.config_path.exists())
            with self.assertRaises(ValueError):control.set_close_action("hide-forever")

    def test_menu_disables_invalid_and_busy_actions_but_keeps_show_available(self):
        def enabled(**state):return {item[0]:item[2] for item in menu_items(**state) if item}
        stopped=enabled();self.assertTrue(stopped[1002]);self.assertFalse(stopped[1003]);self.assertFalse(stopped[1005])
        active=enabled(alive=True,viewer=True)
        self.assertFalse(active[1002]);self.assertTrue(active[1003]);self.assertTrue(active[1005])
        busy=enabled(alive=True,viewer=True,busy=True)
        self.assertTrue(busy[1001]);self.assertFalse(any(value for key,value in busy.items() if key!=1001))


class TrayGuiTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory();self.control=FixtureControl(self.folder.name)
        self.root=tk.Tk();self.root.withdraw()
        self.mock=patch("remmie.tray.TrayIcon",FakeTray);self.mock.start()
        self.app=HostApp(self.root,self.control);self.root.update_idletasks()
    def tearDown(self):
        try:self.root.destroy()
        except tk.TclError:pass
        self.mock.stop();self.folder.cleanup()
    def settle(self):
        deadline=time.monotonic()+2
        while self.app.events.empty() and time.monotonic()<deadline:time.sleep(.01)
        self.assertFalse(self.app.events.empty());self.app.poll()

    def test_x_hides_without_stopping_and_show_restores(self):
        self.app.close_action.set("tray");self.root.deiconify();self.app.close()
        self.assertEqual(self.root.state(),"withdrawn");self.assertEqual(self.control.stop_calls,0)
        self.app.tray_action("show");self.assertEqual(self.root.state(),"normal")
        self.assertTrue(self.control.alive)

    def test_missing_tray_keeps_window_accessible_and_does_not_stop(self):
        self.app.close_action.set("tray");self.app.tray.available=False;self.root.deiconify()
        with patch("remmie.host_app.messagebox.showerror") as error:self.app.close()
        error.assert_called_once();self.assertEqual(self.root.state(),"normal");self.assertEqual(self.control.stop_calls,0)

    def test_tray_exit_stops_before_removing_window_and_icon(self):
        self.app.close_action.set("tray");tray=self.app.tray;self.app.close()
        with patch("remmie.host_app.messagebox.askyesno",return_value=True):self.app.tray_action("exit")
        self.settle();self.assertEqual(self.control.stop_calls,1);self.assertFalse(self.control.alive)
        self.assertTrue(tray.stopped)

    def test_default_x_still_stops_and_cancelled_exit_does_not(self):
        self.assertEqual(self.app.close_action.get(),"exit")
        with patch("remmie.host_app.messagebox.askyesno",return_value=False):self.app.close()
        self.assertEqual(self.control.stop_calls,0);self.assertTrue(self.app.tray.available)
        with patch("remmie.host_app.messagebox.askyesno",return_value=True):self.app.close()
        self.settle();self.assertEqual(self.control.stop_calls,1)

    def test_stop_failure_keeps_window_and_tray_alive(self):
        self.control.stop_error=True;self.app.close_action.set("tray");self.app.close()
        with patch("remmie.host_app.messagebox.askyesno",return_value=True):self.app.exit()
        with patch("remmie.host_app.messagebox.showerror") as error:self.settle()
        error.assert_called_once();self.assertEqual(self.root.state(),"normal")
        self.assertTrue(self.app.tray.available);self.assertTrue(self.control.alive)

    def test_general_preference_saves_immediately_without_media_settings(self):
        before=self.app.collect();self.app.render("Settings")
        self.app.close_choice.set("Minimize to tray");self.app.close_action_changed()
        self.assertEqual(self.control.ui_preferences()["close_action"],"tray")
        self.app.mode.set("Advanced");self.app.mode_changed()
        self.assertEqual(self.control.ui_preferences()["close_action"],"tray")
        self.assertEqual(self.app.collect(),before);self.assertFalse(self.control.config_path.exists())


if __name__=="__main__":unittest.main()
