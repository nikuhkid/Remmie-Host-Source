"""Checks and downloads are background work; installing always requires a click."""
import json
import queue
import threading
import time
from pathlib import Path
from tkinter import messagebox, ttk

from . import updates
from .host_widgets import ToggleSwitch
from .supervisor import read_json,write_json


class UpdatesFlow:
    def __init__(self,app):
        import tkinter as tk
        self.app=app;self.events=queue.Queue();self.running=False;self.result=None;self.package=None
        self.message='Check for new releases. Download and installation require your approval.'
        self.cancel=threading.Event();self.cache=app.control.root/'updates.local'
        self.preferences=app.control.root/'update-preferences.local.json'
        self.automatic=tk.BooleanVar(value=read_json(self.preferences).get('automatic',True))
        self.next_check=time.monotonic()
        self.notified=None
        try:self.current=updates.build(app.control.project)['display_version']
        except (OSError,ValueError):self.current='Version unavailable'
        try:updates.channel(app.control.project);self.configured=True
        except (OSError,ValueError):self.configured=False

    def build(self,*,show_version=True):
        app=self.app
        if show_version:app.label('Version: '+self.current,'Section.TLabel')
        self.status=app.label(self.message,'Muted.TLabel')
        button=app.action('Checking…' if self.running else 'Check for updates',self.check)
        if self.running:button.state(['disabled'])
        if self.result and self.result.get('available'):
            value=self.result['release']
            app.label('Version '+value['version']+' is available','Section.TLabel')
            app.label(f"Download: {value['bytes']/1048576:.1f} MiB",'Muted.TLabel')
            app.label(value['notes'] or 'No release notes supplied.','Muted.TLabel')
            if self.package:
                app.action('Install update…',self.install)
            elif self.running:app.action('Cancel download',self.cancel.set)
            else:app.action('Download update',self.download)
        ToggleSwitch(app.content,text='Check automatically while this app is open',variable=self.automatic,command=self.preference).pack(anchor='w',pady=(12,8))
        app.label('Checks run on app launch and every 24 hours while open or in the tray. Remmie notifies you; it never downloads or installs an update automatically.','Muted.TLabel')
        app.label('Update access comes with the installation. No GitHub login is needed. Installing can interrupt a remote viewer and requires Windows administrator approval.','Muted.TLabel')
        if app.control.observe:
            for child in app.content.winfo_children():
                if isinstance(child,ToggleSwitch):child.state(['disabled'])

    def preference(self):
        if self.app.control.observe:return
        try:
            self.preferences.parent.mkdir(parents=True,exist_ok=True)
            write_json(self.preferences,{'automatic':self.automatic.get()})
        except OSError:self.message='Could not save the update-check preference.'

    def check(self,*,automatic=False):
        if self.running or self.app.control.observe:return
        self.running=True;self.message='Checking for updates…'
        if automatic:self.next_check=time.monotonic()+24*60*60
        def worker():
            try:self.events.put(('check',updates.check(self.app.control.project)))
            except Exception as error:self.events.put(('error',str(error) if isinstance(error,(updates.UpdateError,OSError)) else 'The update check could not complete. Try again later.'))
        threading.Thread(target=worker,daemon=True,name='remmie-update-check').start()
        self.refresh()

    def refresh(self):
        if self.app.page=='About':self.app.render('About')

    def download(self):
        if self.running or not self.result or not self.result.get('available') or self.app.control.observe:return
        if not messagebox.askyesno('Download update','Download Remmie Host '+self.result['release']['version']+'?\n\nInstallation is a separate step.',parent=self.app.root):return
        self.running=True;self.cancel.clear();self.message='Downloading and verifying…';self.refresh()
        def worker():
            try:self.events.put(('download',updates.download(self.app.control.project,self.result,self.cache,cancel=self.cancel,
                progress=lambda done,total:self.events.put(('progress',f'Downloading: {done/1048576:.1f} / {total/1048576:.1f} MiB')))))
            except Exception as error:self.events.put(('error','Download cancelled. Nothing was installed.' if isinstance(error,InterruptedError) else str(error) if isinstance(error,updates.UpdateError) else 'The download failed. Try again later.'))
        threading.Thread(target=worker,daemon=True,name='remmie-update-download').start()

    def install(self):
        app=self.app
        if self.running or app.control.observe or not self.package:return
        if not messagebox.askyesno('Install update','Install the verified update now?\n\nSetup will close this app and may interrupt sharing. It preserves saved settings and the previous sharing state. Windows will ask for administrator approval.',parent=app.root):return
        try:
            updates.launch_install(app.control.project,self.result,self.package,self.cache)
            self.message='Waiting for Windows approval and the update window. Setup will show progress and reopen Remmie Host when complete.'
        except (OSError,ValueError) as error:self.message=str(error)
        self.refresh()

    def process(self):
        dirty=False
        while not self.events.empty():
            kind,value=self.events.get_nowait();dirty=True
            if kind=='progress':
                self.message=value
                if self.app.page=='About' and hasattr(self,'status') and self.status.winfo_exists():self.status.configure(text=value)
                dirty=False;continue
            self.running=False
            if kind=='error':self.message=value
            elif kind=='download':self.package=value;self.message='Download verified. Choose Install update when you are ready.'
            else:
                previous=self.result
                self.result=value
                if not previous or previous.get('release',{}).get('sha256')!=value.get('release',{}).get('sha256'):self.package=None
                if value.get('available'):
                    version=value['release']['version'];self.message='Remmie Host '+version+' is available.'
                    self.app.notice.configure(text=self.message+' Open About to review it.')
                    if self.notified!=version:
                        self.notified=version
                        if self.app.tray and hasattr(self.app.tray,'notify'):self.app.tray.notify('Remmie update available','Version '+version+' is ready. Open Remmie Host → About.')
                else:self.message='No published update is available on this channel yet.' if value.get('empty_channel') else 'This installation is up to date.'
            if 'About' in self.app.nav_buttons:self.app.nav_buttons['About'].configure(text='About (1)' if self.result and self.result.get('available') else 'About')
        if dirty:self.refresh()
        if self.automatic.get() and self.configured and not self.running and not self.app.control.observe and time.monotonic()>=self.next_check:self.check(automatic=True)

    def close(self):self.cancel.set()
