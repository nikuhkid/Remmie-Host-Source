"""Main, session permissions and consolidated host settings."""
import copy
import tkinter as tk
from tkinter import messagebox,ttk
from . import host_config
from .session import Password
from .host_widgets import ToggleSwitch

SIMPLE_PAGES=('Main','Permissions','Settings','About')
ADVANCED_PAGES=('Main','Permissions','Settings','Video','Sound','Input','Clipboard','Files','Network','Diagnostics','About')
SAVED_PAGES=frozenset(('Settings','Video','Sound','Clipboard','Files','Network'))


class PasswordDialog:
    def __init__(self,parent):
        self.value=None;self.window=tk.Toplevel(parent);self.window.title('Set local host password')
        self.window.transient(parent);self.window.resizable(False,False)
        self.password=tk.StringVar();self.confirm=tk.StringVar()
        frame=ttk.Frame(self.window,padding=24);frame.pack(fill='both',expand=True)
        ttk.Label(frame,text='Set your local host password',style='Section.TLabel').pack(anchor='w',pady=(0,12))
        ttk.Label(frame,text='At least 8 characters. Sharing stays stopped until you choose Start.',wraplength=390).pack(anchor='w',pady=(0,12))
        self.entries=[]
        for label,var in (('Password',self.password),('Confirm password',self.confirm)):
            ttk.Label(frame,text=label).pack(anchor='w')
            entry=ttk.Entry(frame,textvariable=var,show='•',width=38);entry.pack(fill='x',pady=(4,12));self.entries.append(entry)
        buttons=ttk.Frame(frame);buttons.pack(fill='x')
        ttk.Button(buttons,text='Cancel',command=self.window.destroy).pack(side='left')
        ttk.Button(buttons,text='Save password',command=self.accept,style='Accent.TButton').pack(side='right')
        self.window.bind('<Return>',lambda e:self.accept());self.window.bind('<Escape>',lambda e:self.window.destroy())
        self.window.grab_set();self.entries[0].focus_set()
        parent.wait_window(self.window)

    def accept(self):
        try:
            if self.password.get()!=self.confirm.get():raise ValueError('Passwords do not match')
            self.value=Password(self.password.get()).record()
        except ValueError as error:
            messagebox.showerror('Password not saved',str(error),parent=self.window);return
        self.password.set('');self.confirm.set('');self.window.destroy()


class Interface:
    def visible_pages(self):return ADVANCED_PAGES if self.mode.get()=='Advanced' else SIMPLE_PAGES

    def update_navigation(self):
        for button in self.nav_buttons.values():button.pack_forget()
        for page in self.visible_pages():self.nav_buttons[page].pack(fill='x',pady=2)

    def first_password_prompt(self):
        if not self.control.observe and self.root.winfo_viewable():self.ensure_password()

    def ensure_password(self):
        if self.control.observe:return False
        if getattr(self,'password_dialog_open',False):return False
        latest=self.control.configuration()
        if latest['access']['password_verifier'] is not None:return True
        self.password_dialog_open=True
        try:dialog=PasswordDialog(self.root)
        finally:self.password_dialog_open=False
        if dialog.value is None:
            self.notice.configure(text='Set a local host password before Start. It is also available in Advanced Settings.');return False
        try:
            latest['access']['password_verifier']=dialog.value
            self.control.save(latest)
            self.config['access']=copy.deepcopy(latest['access'])
            self.notice.configure(text='Local host password saved. Sharing is still stopped.')
            return True
        except (OSError,ValueError) as error:
            messagebox.showerror('Password not saved',str(error),parent=self.root);return False

    def build_main(self):
        self.overview=self.label('Checking the managed host…','Section.TLabel')
        self.details=self.label('','Muted.TLabel')
        self.action('Start',lambda:self.lifecycle('Start sharing',self.control.start))
        self.action('Restart',lambda:self.lifecycle('Restart host',self.control.restart))
        self.action('Stop',lambda:self.lifecycle('Stop sharing',self.control.stop))
        self.connection=self.label('Current viewer','Section.TLabel')
        self.connection_details=self.label('','Muted.TLabel')
        self.disconnect_button=self.action('Disconnect Viewer',lambda:self.lifecycle('Disconnect this viewer',lambda:self.control.command('disconnect')))
        status=self.control.status().get('session',{})
        self.control_viewer_id=status.get('viewer_id')
        self.allow_control=tk.BooleanVar(value=bool(status.get('viewer') and status.get('allow_control',True)))
        self.control_switch=ToggleSwitch(self.content,text='Allow Control',variable=self.allow_control,command=self.control_changed)
        self.control_switch.pack(anchor='w',pady=(4,12))
        self.label('Off keeps video and permitted sound while blocking input, clipboard and files for this viewer. On reapplies saved permission defaults.','Muted.TLabel')
        self.update_main(self.control.status())

    def update_main(self,status):
        session=status.get('session',{});connected=bool(session.get('viewer'))
        self.control_viewer_id=session.get('viewer_id')
        if not self.busy:self.allow_control.set(bool(connected and session.get('allow_control',True)))
        disabled=not connected or self.busy or bool(self.control.observe)
        self.control_switch.state(['disabled'] if disabled else ['!disabled'])
        self.disconnect_button.state(['disabled'] if disabled else ['!disabled'])
        self.connection.configure(text=('Authenticated viewer · '+session.get('connection_method','direct')) if connected else 'No viewer connected')
        text=(f"Duration: {session.get('connected_seconds',0)} s\nCodec: {session.get('codec') or '—'} / {session.get('backend') or '—'}\n"
              f"Resolution: {session.get('resolution') or '—'} · Target FPS: {session.get('target_fps') or '—'}\nActive file operations: {session.get('transfers',0)}\nTarget FPS is not measured receiver FPS.") if connected else 'Viewer information appears here after authentication.'
        if session.get('connection_attempts'):
            from .connection_methods import format_attempts
            text+='\n\nConnection attempts\n'+format_attempts(session['connection_attempts'])
        self.connection_details.configure(text=text)

    def control_changed(self):
        if self.busy:return
        viewer=self.control_viewer_id;enabled=self.allow_control.get()
        if not viewer:self.notice.configure(text='No authenticated viewer is connected.');return
        self.run(lambda:self.control.command({'action':'allow-control','enabled':enabled,'viewer_id':viewer}))

    def build_permissions(self):
        session=self.control.status().get('session',{})
        self.permission_viewer_id=session.get('viewer_id')
        current=session.get('permissions') or {}
        keys=('keyboard','mouse','clipboard','sound','uploads','downloads')
        self.session_permissions={key:tk.BooleanVar(value=bool(current.get(key))) for key in keys}
        self.permission_groups=[];self.session_input_widgets={}
        groups=[(('keyboard','mouse'),'Allow Input'),(('uploads','downloads'),'Allow File Transfers'),(('clipboard',),'Allow Clipboard'),(('sound',),'Allow Sound')]
        if self.mode.get()=='Advanced':groups=[(('keyboard',),'Allow Keyboard Input'),(('mouse',),'Allow Mouse Input'),(('uploads',),'Allow Uploads'),(('downloads',),'Allow Downloads'),(('clipboard',),'Allow Clipboard'),(('sound',),'Allow Sound')]
        for members,label in groups:
            card=ttk.Frame(self.content,style='Card.TFrame',padding=(16,9));card.pack(fill='x',pady=(0,8))
            var=tk.BooleanVar(value=any(current.get(k,False) for k in members))
            switch=ToggleSwitch(card,text=label,variable=var,command=lambda ks=members,v=var:self.permission_changed(ks,v.get()))
            switch.pack(anchor='w');self.permission_groups.append((members,var,switch))
            if len(members)==1:self.session_input_widgets[members[0]]=switch
        self.label('Changes apply immediately to this connection only. A new viewer session starts from saved category defaults. Allow Control on Main must be enabled for input, clipboard or files. Stream-profile restrictions still apply.','Muted.TLabel')
        if self.mode.get()=='Advanced':self.action('Release remote keys and buttons',lambda:self.run(lambda:self.control.command('release-input')))
        self.update_permissions(session)

    def permission_changed(self,keys,enabled):
        if self.busy:return
        session=self.control.status().get('session',{})
        if not self.permission_viewer_id or session.get('viewer_id')!=self.permission_viewer_id:
            self.notice.configure(text='The viewer changed. Review the current connection before changing permissions.');return
        viewer=self.permission_viewer_id
        values=session.get('permissions',{}).copy();limits=session.get('permission_limits',{})
        for key in keys:values[key]=bool(enabled and limits.get(key,False))
        self.run(lambda:self.control.command({'action':'permissions','permissions':values,'viewer_id':viewer}))

    def update_permissions(self,session):
        values=session.get('permissions') or {};limits=session.get('permission_limits') or {}
        self.permission_viewer_id=session.get('viewer_id')
        control=session.get('allow_control',True)
        for keys,var,switch in self.permission_groups:
            if not self.busy:var.set(any(values.get(key,False) for key in keys))
            available=session.get('viewer') and any(limits.get(k,False) for k in keys) and (keys==('sound',) or control)
            switch.state(['!disabled'] if available and not self.busy and not self.control.observe else ['disabled'])
        for key,var in self.session_permissions.items():
            if not self.busy:var.set(bool(values.get(key,False)))

    def build_settings(self):
        if self.setup_open:
            self.notice.configure(text='Automatic Setup offers starting settings. Sharing stays under your control.')
            self.setup_flow.build();return
        from .host_app import FIELDS
        self.custom=self.label('','Muted.TLabel')
        self.fields_body=ttk.Frame(self.content);self.fields_body.pack(fill='x')
        for field in FIELDS:
            if field[0]=='general' and (not field[5] or self.mode.get()=='Advanced'):self.field(field)
        self.action('Automatic Setup',self.begin_setup)
        self.label('Close Behavior','Section.TLabel')
        self.close_choice=ttk.Combobox(self.content,state='readonly',width=32,values=['Stop sharing and exit','Minimize to tray'])
        self.close_choice.set('Minimize to tray' if self.close_action.get()=='tray' else 'Stop sharing and exit')
        self.close_choice.pack(anchor='w',pady=(0,10));self.close_choice.bind('<<ComboboxSelected>>',self.close_action_changed)
        if self.control.observe:self.close_choice.state(['disabled'])
        self.label('Applies immediately. Tray → Exit always stops sharing and exits.','Muted.TLabel')
        if self.mode.get()=='Advanced':
            self.label('Startup Behavior','Section.TLabel')
            if self.control.installed:
                self.boot_status=self.label('Checking Windows startup…','Muted.TLabel')
                self.action('Enable startup before sign-in',lambda:self.boot(True))
                self.action('Disable Windows startup',lambda:self.boot(False))
                self.label('Stop or Exit stays stopped across reboot until you explicitly choose Start.','Muted.TLabel')
            else:self.label('Windows startup and sign-in control require the installed service edition.','Muted.TLabel')
            self.label('Local Host Password','Section.TLabel')
            self.label('Password configured' if self.config['access']['password_verifier'] else 'No password configured yet','Muted.TLabel')
            for label,var in (('New password',self.password),('Confirm password',self.confirm)):
                ttk.Label(self.content,text=label).pack(anchor='w')
                ttk.Entry(self.content,textvariable=var,show='•',width=40).pack(anchor='w',pady=(4,12))
            self.label('At least 8 characters. Leave blank to retain the current password. Save changes it; sharing is not started.','Muted.TLabel')
        self.show_advanced()

    def begin_setup(self):
        if self.control.observe:return
        self.setup_open=True;self.setup_flow.start()

    def build_about(self):
        from .about import information,open_licenses
        info=information(self.control.project)
        self.label('Version: '+info['version'],'Section.TLabel')
        self.label('Author: '+info['author']+'\nMachine: '+info['machine'],'Muted.TLabel')
        self.label('Licences and third-party notices','Section.TLabel')
        self.label(info['license_summary'],'Muted.TLabel')
        self.action('View Licences',lambda:open_licenses(self.root,self.control.project))
        self.label('Updates','Section.TLabel')
        self.updates_flow.build(show_version=False)
