"""First-launch assistant, using the host's existing widgets and explicit save path."""
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from .host_setup import LABELS, analyze, apply_recommendation, recommendations
from .supervisor import read_json, write_json

PURPOSES = {'general':('General','Everyday use, browsing and mixed tasks.'),
            'gaming':('Gaming','Responsiveness and smooth movement.'),
            'media':('Media','Video playback and picture detail.'),
            'office':('Office','Reading, text and document clarity.')}


class SetupFlow:
    def __init__(self,app):
        self.app=app;self.step=0;self.report=None;self.error='';self.running=False
        self.events=queue.Queue();self.cancel_event=threading.Event()
        self.profile=tk.StringVar(value=app.config['general']['profile'])
        self.size=tk.StringVar();self.monitor=tk.StringVar(value=str(app.config['video']['monitor']))
        self.path=app.control.root/'setup.local.json'

    def is_first_launch(self):
        return not self.app.control.observe and not self.app.control.config_path.exists() and read_json(self.path).get('status') not in ('saved','skipped')

    def store(self,value):
        self.app.control.ensure_control()
        self.path.parent.mkdir(parents=True,exist_ok=True)
        write_json(self.path,value)

    def card(self,title,description):
        frame=ttk.Frame(self.app.content,style='Card.TFrame',padding=(18,14));frame.pack(fill='x',pady=(0,12))
        ttk.Label(frame,text=title,style='Card.TLabel',wraplength=710).pack(anchor='w',fill='x')
        ttk.Label(frame,text=description,style='CardMuted.TLabel',wraplength=710,justify='left').pack(anchor='w',fill='x',pady=(6,0))
        self.wrap_card(frame)
        return frame

    @staticmethod
    def wrap_card(frame):
        def resize(event):
            for child in frame.winfo_children():
                if isinstance(child,ttk.Label):child.configure(wraplength=max(160,event.width-36))
        frame.bind('<Configure>',resize)

    def build(self):
        app=self.app
        app.label(('1 · Check this PC','2 · Choose a profile','3 · Review your starting settings')[self.step],'Section.TLabel')
        if self.error and self.step:app.label(self.error,'Muted.TLabel')
        if self.step==0:
            self.card('A starting point that fits this PC',
                'Check the CPU, memory, graphics adapters and active display, then try Remmie’s encoders with generated frames. Usually takes a few seconds; stops after 30 seconds. No screen recording or internet speed test.')
            app.label('Saving is a separate step. Sharing stays under your control.','Muted.TLabel')
            if self.error:app.label(self.error,'Muted.TLabel')
            self.scan_button=app.action('Checking this PC…' if self.running else 'Automatic Setup',self.start)
            if self.running:self.scan_button.state(['disabled']);app.action('Cancel analysis',self.cancel)
            else:app.action('Skip for now',self.skip)
        elif self.step==1:
            hardware=self.report['hardware'];display=self.report['display']
            self.card('Detected hardware',hardware['cpu']+'\n'+
                (f"{hardware['ram_gib']:g} GB RAM · " if hardware.get('ram_gib') else '')+
                f"{hardware['logical_cpus']} logical CPUs\n"+(', '.join(hardware['gpus']) or 'Graphics adapter name unavailable')+
                f"\nDisplay {display['number']} · {display['width']} × {display['height']}")
            choices=recommendations(self.report)
            grid=ttk.Frame(app.content);grid.pack(fill='x')
            grid.columnconfigure(0,weight=1,uniform='profiles');grid.columnconfigure(1,weight=1,uniform='profiles')
            for index,(key,(title,description)) in enumerate(PURPOSES.items()):
                choice=choices.get(key)
                detail=(f"{choice['resolution'].replace('x',' × ')} · {choice['fps']} FPS · starts with {LABELS[choice['route']]}" if choice else 'No usable encoder confirmed for this profile.')
                frame=ttk.Frame(grid,style='Card.TFrame',padding=(16,12))
                frame.grid(row=index//2,column=index%2,sticky='nsew',padx=(0,12) if index%2==0 else 0,pady=(0,12))
                # Use the existing segmented-button style and visible text, not color alone.
                button=ttk.Radiobutton(frame,text=title,variable=self.profile,value=key,style='Mode.TRadiobutton')
                button.pack(anchor='w')
                ttk.Label(frame,text=description+'\n'+detail,style='CardMuted.TLabel',wraplength=320,justify='left').pack(fill='x',pady=(7,0))
                self.wrap_card(frame)
                if not choice:button.state(['disabled'])
            if self.profile.get() not in choices and choices:self.profile.set(next(iter(choices)))
            self.navigation(self.back,self.review,label='Review settings',enabled=bool(choices))
            if not choices:app.label('The quick check could not confirm a usable path. You can retry or configure Video manually.','Muted.TLabel')
        else:self.review_page()

    def navigation(self,back,forward,*,label='Continue',enabled=True):
        frame=ttk.Frame(self.app.content);frame.pack(fill='x',pady=(5,12))
        ttk.Button(frame,text='Back',command=back).pack(side='left')
        button=ttk.Button(frame,text=label,command=forward,style='Accent.TButton');button.pack(side='right')
        if not enabled or self.app.control.observe:button.state(['disabled'])

    def start(self):
        if self.running or self.app.control.observe:return
        self.app.setup_open=True
        try:monitor=int(self.monitor.get())
        except ValueError:monitor=None
        self.running=True;self.error='';self.cancel_event.clear();self.app.render('Settings')
        def worker():
            try:self.events.put((analyze(self.app.control.project,monitor=monitor,cancel=self.cancel_event),None))
            except Exception as error:self.events.put((None,'Analysis cancelled.' if isinstance(error,InterruptedError) else 'Could not complete the local check. You can retry or use Video settings.'))
        threading.Thread(target=worker,daemon=True,name='remmie-setup-analysis').start()

    def cancel(self):
        self.cancel_event.set();self.error='Cancelling after the current short encoder check…'
        self.app.render('Settings')

    def process(self):
        while not self.events.empty():
            report,error=self.events.get_nowait();self.running=False
            if self.cancel_event.is_set():report=None;error='Analysis cancelled. No settings changed.'
            if error:self.error=error;self.step=0
            else:
                self.report=report;self.step=1;self.error=''
                try:self.store({'format':1,'status':'analyzed','report':report})
                except OSError:self.error='Analysis is available for this window; its local report could not be saved.'
            if self.app.page=='Settings' and self.app.setup_open:self.app.render('Settings')

    def back(self):
        self.step=max(0,self.step-1);self.app.render('Settings')

    def review(self):
        choices=recommendations(self.report)
        if self.profile.get() not in choices:return
        self.app.setup_open=True
        self.step=2;self.size.set(choices[self.profile.get()]['resolution']);self.app.render('Settings')

    def selected(self):
        choice=recommendations(self.report)[self.profile.get()]
        option=next(o for o in choice['options'] if o['resolution']==self.size.get())
        return {**choice,**option}

    def review_page(self):
        app=self.app;choice=self.selected();title=PURPOSES[self.profile.get()][0]
        h264='automatic H264 hardware selection' if any(s.get('supported') and s['route']=='h264-hardware' for s in self.report['samples']) else 'software H264'
        self.card(title+' · Automatic codec selection',
            f"Starts with {LABELS[choice['route']]}. The existing profile fallback order remains active. "
            'The connecting browser must still support the selected size, FPS and codec.')
        frame=self.card('Stream resolution','Choose one of the sizes checked on this PC. Frame rate and the encoder ceiling update with it.')
        sizes=[o['resolution'] for o in choice['options']]
        combo=ttk.Combobox(frame,textvariable=self.size,values=sizes,state='readonly',width=24);combo.pack(anchor='w',pady=(8,0))
        combo.bind('<<ComboboxSelected>>',lambda e:app.render('Settings'))
        self.card(f"{choice['fps']} FPS maximum · {choice['bitrate_mbps']} Mbps encoder ceiling",
            f"Display {choice['monitor']} · automatic capture · {h264}. "
            'The ceiling is not measured connection capacity. Browser negotiation and the bandwidth check still apply when connecting.')
        app.label('A short encoder check cannot measure capture delay, sustained performance, picture quality or the viewer’s decoding. You can refine these settings in Video afterward.','Muted.TLabel')
        if self.report.get('warnings'):app.label(' '.join(self.report['warnings']),'Muted.TLabel')
        app.label('Save changes only the default profile and video settings. Then set a local password in Advanced Settings before the first start.','Muted.TLabel')
        self.navigation(self.back,self.save,label='Save this setup')

    def save(self):
        app=self.app
        if app.control.observe or app.busy:return
        try:
            # Do not overwrite unsaved drafts or concurrent settings from another control path.
            current=app.collect()
            if current!=app.config:
                messagebox.showinfo('Unsaved settings','Save or discard your current edits before applying setup recommendations.',parent=app.root);return
            latest=app.control.configuration();value=apply_recommendation(latest,self.selected(),self.report)
            from .host_config import changes
            changed=changes(latest,value)
            if not messagebox.askyesno('Save setup','Save these starting settings?\n\n'+'\n'.join(changed)+'\n\nSharing will not start or restart.',parent=app.root):return
            app.control.save(value);app.config=value
            from .host_app import FIELDS,NETWORK_MODES
            import json
            for module,key,label,kind,choices,advanced,help_text in FIELDS:
                v=value[module][key]
                if kind=='networkmode':v=next(label for label,mode in NETWORK_MODES.items() if mode==v)
                app.vars[module,key].set(json.dumps(v) if kind in ('json','codecs') else v if kind=='bool' else str(v))
            report_saved=True
            try:self.store({'format':1,'status':'saved','report':self.report,'selection':self.selected()})
            except OSError:report_saved=False
            app.setup_open=False;app.render('Settings')
            app.notice.configure(text='Setup saved. Set and save a password in Advanced Settings, then choose Start sharing.' if value['access']['password_verifier'] is None else 'Setup saved. Media changes apply at the next host start; sharing was not restarted.')
            if not report_saved:app.notice.configure(text=app.notice.cget('text')+' The local analysis report could not be saved.')
        except (OSError,ValueError) as error:messagebox.showerror('Setup not saved',str(error),parent=app.root)

    def skip(self):
        if self.app.control.observe:return
        try:self.store({'format':1,'status':'skipped'})
        except OSError:self.app.notice.configure(text='Could not remember Skip. No stream settings changed.')
        self.app.setup_open=False;self.app.render('Settings')

    def close(self):self.cancel_event.set()
