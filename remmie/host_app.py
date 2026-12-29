"""Windows host application. Opening the app never starts sharing."""
import argparse
import copy
import json
import os
import queue
import subprocess
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import host_config
from .host_control import Control
from .session import Password, RESOLUTIONS
from .tailnet import MODES as NETWORK_MODES
from .host_widgets import ToggleSwitch, MappedChoice, install_switch_style, opus_choices
from .playback_devices import list_playback_devices, playback_choices
from .host_interface import Interface,ADVANCED_PAGES,SAVED_PAGES

BG, PANEL, TEXT, MUTED, ACCENT = "#0e1420", "#192231", "#edf3fa", "#a1aec0", "#72dfc0"
SIDEBAR = "#111a28"
MODULES = list(ADVANCED_PAGES)
PAGE_DETAILS = {
 'Main':'Sharing controls and the current viewer.', 'Permissions':'Temporary permissions for the current connection.',
 'Settings':'Host defaults, Automatic Setup and window behavior.',
 'Video':'Picture and performance defaults.', 'Sound':'Playback sound and audio defaults.',
 'Input':'Saved input defaults and immersive capture.', 'Clipboard':'Saved clipboard defaults.',
 'Files':'Saved transfer defaults and upload destination.', 'Network':'Choose how viewers reach this host.',
 'Diagnostics':'Sanitized host state.', 'About':'Version, author, this machine, licences and updates.'}
# module, key, label, type, choices, advanced, explanation
FIELDS = [
 ("general","name","Host Name","text",None,False,"A local label for this host."),
 ("general","profile","Default Profile","choice",["general","gaming","media","office"],False,"Mode defaults for codec, sound, FPS, receiver buffering and files, within host limits. The viewer can choose another mode."),
 ("general","restart_delay","Watchdog Delay","int",None,True,"5–300 seconds. Takes effect after a full Stop and Start."),
 ("video","monitor","Display number","int",None,False,"One-based Windows display number; availability is checked when capture opens."),
 ("video","resolution","Maximum stream resolution","choice",list(RESOLUTIONS),False,"Host-enforced bounding size. AV1 also respects the receiver's negotiated size and frame-rate limits."),
 ("video","fps","Maximum frame rate","choice",[5,10,15,20,30,60],False,"Viewer requests and mode defaults cannot exceed this cap. Actual delivery depends on the pipeline and connection."),
 ("video","preferred_codec","Preferred video codec","choice",["Auto","VP8","H264","VP9","AV1"],True,"Auto applies mode defaults using mutual support. An explicit host preference overrides them; a manual viewer codec wins for that session."),
 ("video","allowed_codecs","Allowed video codecs","codecs",None,True,"VP8/VP9 use software. H264 can use NVENC with software fallback; AV1 uses NVENC."),
 ("video","capture_backend","Capture backend","choice",["auto","gdi"],True,"Auto tries DXGI on the signed-in desktop, retaining GDI for secure desktops or capture failure. CPU colour conversion remains."),
 ("video","h264_encoder","H264 encoder","choice",["auto","software"],True,"Auto probes NVENC and falls back to software if it fails."),
 ("video","bitrate_mbps","Video encoder ceiling (Mbps)","int",None,True,"1–50 Mbps. Congestion control may request less. Codec and receiver capability limits also apply."),
 ("video","adaptive_fps","Adapt FPS before reducing detail","bool",None,True,"Receiver loss/buffering reports lower or gradually restore FPS. Resolution is not lowered automatically."),
 ("sound","enabled","Share playback sound","bool",None,False,"Shares the selected Windows playback output. Microphone audio is not captured."),
 ("sound","device_id","Playback device","endpoint",None,False,"Choose a connected playback output, or follow the Windows default. Refresh after connecting headphones, a display or another audio device."),
 ("sound","profile_defaults","Use mode audio defaults","bool",None,False,"Gaming uses Opus 192 kbps/10 ms lowdelay; Media 256 kbps/20 ms; General and Office 192 kbps/20 ms. Turn off to use the manual settings below."),
 ("sound","bitrate_kbps","Opus quality","bitrate",None,True,"Quality labels are approximate; every option uses lossy Opus. Higher rates preserve more detail and use more bandwidth."),
 ("sound","packet_ms","Audio packet duration","intchoice",[10,20],True,"Manual override when mode audio defaults are off. Capture, pacing and Opus frame size change together at the next session."),
 ("sound","application","Opus mode","choice",["audio","voip","lowdelay"],True,"Audio suits general playback; VoIP favours speech; Lowdelay reduces encoder lookahead."),
 ("input","keyboard","Allow viewer keyboard input","bool",None,False,"Blocks all viewer key presses, typing and shortcuts when off. Saved and applied immediately; clipboard permission remains separate."),
 ("input","mouse","Allow viewer mouse input","bool",None,False,"Blocks all viewer pointer movement, buttons and scrolling when off. Saved and applied immediately, including during codec changes."),
 ("input","immersive_keyboard","Allow immersive keyboard capture","bool",None,False,"Lets the viewer capture system keys in fullscreen and use the shortcut menu. Turning this off keeps ordinary allowed typing available. Saved and applied immediately."),
 ("input","immersive_mouse","Allow immersive mouse (relative movement)","bool",None,False,"Lets the viewer lock the pointer and send relative movement. Turning this off keeps ordinary allowed pointing/clicking available. Saved and applied immediately."),
 ("clipboard","enabled","Synchronize text in both directions","bool",None,False,"Browser clipboard permission is still required. Images and files are left untouched."),
 ("clipboard","max_bytes","Maximum text size (UTF-8 bytes)","int",None,True,"256–8192 bytes; oversized content is not copied."),
 ("clipboard","interval","Polling interval (seconds)","float",None,True,"0.25–5 seconds. Changes apply at the next host start."),
 ("files","uploads","Allow uploads to this host","bool",None,False,"Checked by the host, independently of downloads."),
 ("files","downloads","Allow downloads from this host","bool",None,False,"Downloads use a file picker in the signed-in user's session."),
 ("files","inbox","Upload folder","folder",None,False,"Files receive a unique name instead of overwriting an existing file."),
 ("files","unlimited","Use largest supported file size","bool",None,False,"General and Office share the same limit. Disk space, filesystem and browser storage limits still apply. Gaming and Media block transfers."),
 ("files","limit_mib","Custom file limit (MiB)","int",None,True,"1–16384 MiB; used only when largest supported file size is off."),
 ("files","transfer_mbps","File transfer ceiling (Mbps)","int",None,True,"1–500 Mbps. Profiles can impose a lower rate to preserve input/media responsiveness."),
 ("network","mode","Connection mode","networkmode",list(NETWORK_MODES),False,"Blank server address starts LAN HTTPS without DNS or router mappings. A public DNS name uses the existing internet/UPnP path. Tailscale modes use your existing tailnet. Stop then Start applies a network change."),
 ("network","hostname","Server DNS name or private IPv4 address (optional)","text",None,False,"Leave blank for automatic LAN access, or enter this PC's private IPv4 address. A public DNS name is optional for internet access. No https://, port or path."),
 ("network","tailscale_hostname","This PC's Tailscale hostname or IPv4","text",None,False,"Use this PC's full .ts.net name or 100.64–100.127 IPv4. Both reach the same private host. IP access requires trusting this host's exported private HTTPS certificate on the viewer device. Account HTTPS and tailnet access remain required."),
 ("network","tailscale_executable","Tailscale executable (blank = installed default)","file",None,True,"Read-only node discovery uses the local CLI. This app does not enable account HTTPS, Serve/Funnel, routes or firewall rules."),
 ("network","caddy","Caddy executable","file",None,True,"Existing Caddy executable. Server/Caddy changes require Stop then Start."),
 ("network","ice_servers","ICE servers (JSON)","json",None,True,"STUN/TURN configuration. Any credentials stay in the ignored local configuration."),
]


class HostApp(Interface):
    def __init__(self, root, control):
        self.root, self.control = root, control
        self.config = control.configuration()
        self.events = queue.Queue()
        self.tray_events = queue.Queue()
        self.tray = None
        self.busy = False
        self.page = "Main"
        self.setup_open = False
        self.vars = {}
        self.advanced_rows = []
        self.field_rows = []
        self.audio_devices = []
        self.audio_events = queue.Queue()
        self.audio_refreshing = False
        self.audio_error = ''
        self.password = tk.StringVar()
        self.confirm = tk.StringVar()
        from .supervisor import read_json
        preferences=control.ui_preferences()
        self.mode = tk.StringVar(value=preferences["mode"])
        self.close_action = tk.StringVar(value=preferences["close_action"])
        if self.mode.get() not in ("Simple","Advanced"):
            self.mode.set("Simple")
        for module,key,label,kind,choices,advanced,help_text in FIELDS:
            value = self.config[module][key]
            if kind=='networkmode':value=next(label for label,mode in NETWORK_MODES.items() if mode==value)
            self.vars[(module,key)] = tk.BooleanVar(value=value) if kind=="bool" else tk.StringVar(value=json.dumps(value) if kind in ("json","codecs") else str(value))
        self.root.title("Remmie Host" + (" — read-only preview" if control.observe else ""))
        icon=control.project/"Remmie.ico"
        if not icon.is_file():icon=control.project/"native"/"Remmie.ico"
        if icon.is_file():self.root.iconbitmap(str(icon))
        self.root.geometry("1120x800")
        self.root.minsize(900,660)
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW",self.close)
        self.root.bind("<Destroy>",self.window_destroyed,add="+")
        self.style()
        self.shell()
        from .setup_ui import SetupFlow
        self.setup_flow=SetupFlow(self)
        from .updates_ui import UpdatesFlow
        self.updates_flow=UpdatesFlow(self)
        self.render('Main')
        if not control.observe:self.root.after(200,self.first_password_prompt)
        if not control.observe:
            try:
                from .tray import TrayIcon
                self.tray=TrayIcon(icon,self.tray_events.put)
            except OSError as error:self.notice.configure(text=f"Tray unavailable: {error}. The window will stay accessible.")
        self.root.after(100,self.poll)

    def style(self):
        s=ttk.Style(self.root)
        s.theme_use("clam")
        s.configure("TFrame",background=BG)
        s.configure("Card.TFrame",background=PANEL,borderwidth=1,relief="solid",bordercolor="#293648")
        s.configure("Sidebar.TFrame",background=SIDEBAR)
        s.configure("TLabel",background=BG,foreground=TEXT,font=("Segoe UI",10))
        s.configure("Muted.TLabel",foreground=MUTED)
        s.configure("Title.TLabel",font=("Segoe UI Semibold",25))
        s.configure("Section.TLabel",font=("Segoe UI Semibold",13))
        s.configure("Card.TLabel",background=PANEL,foreground=TEXT,font=("Segoe UI Semibold",11))
        s.configure("CardMuted.TLabel",background=PANEL,foreground=MUTED,font=("Segoe UI",10))
        s.configure("TButton",font=("Segoe UI",10),padding=(14,9),background="#293c4c",foreground=TEXT,borderwidth=0)
        s.map("TButton",background=[("active","#365268"),("disabled","#202b34")],foreground=[("disabled","#6d7c88")])
        s.configure("Accent.TButton",background=ACCENT,foreground="#10281f")
        s.map("Accent.TButton",background=[("active","#85ebd1")])
        s.configure("Nav.TButton",background=SIDEBAR,anchor="w",padding=(15,11),foreground=MUTED)
        s.map("Nav.TButton",background=[("active","#1d2b3e")],foreground=[("active",TEXT)])
        s.configure("NavSelected.TButton",background="#223c40",foreground=ACCENT,anchor="w",padding=(15,11))
        s.map("NavSelected.TButton",background=[("active","#2b4d4d")])
        s.configure("TEntry",fieldbackground="#243440",foreground=TEXT,padding=7,insertcolor=TEXT)
        s.configure("TCombobox",fieldbackground="#243440",foreground=TEXT,padding=7,
                    background='#243440',arrowcolor=MUTED,bordercolor='#41536a',
                    lightcolor='#41536a',darkcolor='#41536a')
        s.map("TCombobox",fieldbackground=[("readonly","#243440")],foreground=[("readonly",TEXT)])
        s.map("TCombobox",fieldbackground=[("disabled","#1d2938"),("readonly","#243440")],
              foreground=[("disabled","#7f8a9c"),("readonly",TEXT)])
        self.root.option_add('*TCombobox*Listbox.background','#243440')
        self.root.option_add('*TCombobox*Listbox.foreground',TEXT)
        self.root.option_add('*TCombobox*Listbox.selectBackground','#315b5a')
        self.root.option_add('*TCombobox*Listbox.selectForeground',TEXT)
        s.configure('Vertical.TScrollbar',background='#344458',troughcolor=BG,
                    arrowcolor=MUTED,bordercolor=BG,lightcolor=BG,darkcolor=BG)
        s.configure("TCheckbutton",background=BG,foreground=TEXT,font=("Segoe UI",11),padding=4)
        s.map("TCheckbutton",background=[("active",BG)])
        s.configure("TRadiobutton",background=BG,foreground=TEXT,padding=7)
        s.map("TRadiobutton",background=[("active",BG),("selected",BG)],foreground=[("active",TEXT),("selected",TEXT)])
        s.layout('Mode.TRadiobutton', [('Toolbutton.border',{'children':[
            ('Toolbutton.padding',{'children':[('Toolbutton.label',{'sticky':'nswe'})],'sticky':'nswe'})],'sticky':'nswe'})])
        s.configure('Mode.TRadiobutton',padding=(14,8),background=BG,foreground=MUTED)
        s.map('Mode.TRadiobutton',background=[('selected','#223c40'),('active','#223043')],
              foreground=[('selected',ACCENT),('active',TEXT)])
        install_switch_style(self.root,s,PANEL,TEXT,ACCENT)

    def shell(self):
        top=ttk.Frame(self.root,padding=(24,18));top.pack(fill="x")
        ttk.Label(top,text="R",foreground=ACCENT,font=("Segoe UI Semibold",25)).pack(side="left")
        ttk.Label(top,text="  REMMIE  /  HOST",font=("Segoe UI Semibold",13)).pack(side="left")
        for mode in ("Advanced","Simple"):
            ttk.Radiobutton(top,text=mode,value=mode,variable=self.mode,command=self.mode_changed,style='Mode.TRadiobutton').pack(side="right")
        self.state_label=ttk.Label(top,text="Checking status…",style="Muted.TLabel");self.state_label.pack(side="right",padx=24)
        body=ttk.Frame(self.root);body.pack(fill="both",expand=True)
        nav=ttk.Frame(body,padding=(14,14),width=190,style='Sidebar.TFrame');nav.pack(side="left",fill="y");nav.pack_propagate(False)
        self.nav_canvas=tk.Canvas(nav,bg=SIDEBAR,highlightthickness=0);self.nav_canvas.pack(side='left',fill='both',expand=True)
        nav_scroll=ttk.Scrollbar(nav,orient='vertical',command=self.nav_canvas.yview);nav_scroll.pack(side='right',fill='y')
        self.nav_canvas.configure(yscrollcommand=nav_scroll.set)
        nav_body=ttk.Frame(self.nav_canvas,style='Sidebar.TFrame')
        nav_window=self.nav_canvas.create_window((0,0),window=nav_body,anchor='nw')
        nav_body.bind('<Configure>',lambda e:self.nav_canvas.configure(scrollregion=self.nav_canvas.bbox('all')))
        self.nav_canvas.bind('<Configure>',lambda e:self.nav_canvas.itemconfigure(nav_window,width=e.width))
        self.nav_buttons={}
        for page in MODULES:
            b=ttk.Button(nav_body,text=page,style='Nav.TButton',command=lambda p=page:self.render(p));b.pack(fill="x",pady=2)
            self.nav_buttons[page]=b
        self.canvas=tk.Canvas(body,bg=BG,highlightthickness=0)
        self.canvas.pack(side="left",fill="both",expand=True)
        scroll=ttk.Scrollbar(body,orient="vertical",command=self.canvas.yview);scroll.pack(side="right",fill="y")
        self.canvas.configure(yscrollcommand=scroll.set)
        self.content=ttk.Frame(self.canvas,padding=(26,18,32,24))
        self.window=self.canvas.create_window((0,0),window=self.content,anchor="nw")
        self.content.bind("<Configure>",lambda e:self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>",lambda e:self.canvas.itemconfigure(self.window,width=e.width))
        self.root.bind("<MouseWheel>",self.wheel)
        footer=ttk.Frame(self.root,padding=(22,13));footer.pack(fill="x")
        self.notice=ttk.Label(footer,text="Session permissions apply immediately. Opening pages never starts sharing.",style="Muted.TLabel",wraplength=760)
        self.notice.pack(side="left",fill="x",expand=True)
        self.save_button=ttk.Button(footer,text="Save settings",style="Accent.TButton",command=self.save)
        self.save_button.pack(side="right")
        if self.control.observe:
            self.save_button.state(["disabled"])

    def wheel(self,event):
        if self.nav_canvas.winfo_rootx()<=event.x_root<self.nav_canvas.winfo_rootx()+self.nav_canvas.winfo_width():
            self.nav_canvas.yview_scroll(-int(event.delta/120),'units');return
        if event.widget.winfo_class() not in ("TCombobox","Text","TEntry"):
            self.canvas.yview_scroll(-int(event.delta/120),"units")

    def label(self,text,style="TLabel"):
        widget=ttk.Label(self.content,text=text,style=style,wraplength=720,justify="left")
        widget.pack(anchor="w",fill="x",pady=(0,12))
        return widget

    def action(self,label,command):
        button=ttk.Button(self.content,text=label,command=command)
        button.pack(anchor="w",pady=(0,10))
        if self.control.observe:
            button.state(["disabled"])
        return button

    def render(self,page):
        self.update_navigation()
        if page not in self.visible_pages():page='Main'
        self.page=page
        for child in self.content.winfo_children():child.destroy()
        self.advanced_rows=[];self.field_rows=[];self.manual_sound_widgets=[]
        self.canvas.yview_moveto(0)
        for name,b in self.nav_buttons.items():b.configure(style='NavSelected.TButton' if name==page else 'Nav.TButton')
        self.label(page,'Title.TLabel');self.label(PAGE_DETAILS[page],'Muted.TLabel')
        self.save_button.state(['disabled'] if self.control.observe else ['!disabled'])
        if page in SAVED_PAGES and not (page=='Settings' and self.setup_open):self.save_button.pack(side='right')
        else:self.save_button.pack_forget()
        if self.control.observe:self.label('READ-ONLY PREVIEW · Sharing controls and writes are disabled.','Muted.TLabel')
        if page=='Main':self.build_main()
        elif page=='Permissions':self.build_permissions()
        elif page=='Settings':self.build_settings()
        elif page=='About':self.build_about()
        elif page=="Diagnostics":
            self.diagnostics=tk.Text(self.content,bg=PANEL,fg=TEXT,insertbackground=TEXT,font=("Consolas",10),height=24,wrap="word",relief="flat",padx=14,pady=14)
            self.diagnostics.pack(fill="both",expand=True,pady=(0,12))
            ttk.Button(self.content,text="Copy sanitized diagnostics",command=self.copy_diagnostics).pack(anchor="w")
            self.label("Diagnostics exclude credentials, clipboard text and file contents. Listener readiness alone does not prove remote video/input.","Muted.TLabel")
        else:
            self.custom=self.label("","Muted.TLabel")
            self.fields_body=ttk.Frame(self.content);self.fields_body.pack(fill='x')
            for field in FIELDS:
                if field[0]==page.lower(): self.field(field)
            if page=="Video":
                self.label("Automatic capture uses DXGI when available, with the Windows worker as fallback. Colour conversion remains on the CPU. Encoder availability is probed before use.","Muted.TLabel")
            elif page=='Input':
                self.label("Each toggle saves and applies immediately to the running host; no restart or Save click is needed. Input permission blocks the viewer at the host. Immersive options control capture behavior while ordinary input remains allowed. Ctrl+Alt+C still releases immersive mode.","Muted.TLabel")
                self.input_status=self.label('Checking active input policy…','Muted.TLabel')
            elif page=="Sound":
                self.label("Playback endpoint → WASAPI → Opus, 48 kHz stereo. Device and encoder changes apply at the next host start.","Muted.TLabel")
                self.refresh_audio()
            elif page=="Files":
                ttk.Button(self.content,text="Open upload folder",command=self.open_inbox).pack(anchor="w",pady=8)
            elif page=="Network":
                self.label("LAN HTTPS needs no DNS name or router mapping. Public DNS uses the existing owned 30-minute UPnP lease. Tailscale uses this PC's private address and node certificate; its VPN path may still use a relay. Before-sign-in account access needs separate validation.","Muted.TLabel")
                ttk.Button(self.content,text="Copy server address",command=self.copy_server).pack(anchor="w",pady=8)
                ttk.Button(self.content,text="Export private HTTPS certificate",command=self.export_local_certificate).pack(anchor="w",pady=8)
                self.label("LAN and numeric Tailscale IP access use a certificate generated on this PC. Export it after first start and trust it on connecting devices. The .ts.net name keeps its normally trusted certificate. This is separate from installer signing; no trust store is changed automatically.","Muted.TLabel")
                ttk.Button(self.content,text="Detect this PC in Tailscale",command=self.detect_tailnet).pack(anchor="w",pady=8)
                ttk.Button(self.content,text="Copy Tailscale hostname",command=self.copy_tailnet).pack(anchor="w",pady=8)
                ttk.Button(self.content,text="Copy Tailscale IP",command=lambda:self.copy_tailnet(ip=True)).pack(anchor="w",pady=8)
            self.show_advanced()
            self.update_sound_manual()
            if not self.control.observe:ttk.Button(self.content,text="Reset this module to defaults",command=self.reset_module).pack(anchor="w",pady=10)

    def field(self,field):
        module,key,label,kind,choices,advanced,help_text=field
        frame=ttk.Frame(self.fields_body,style='Card.TFrame',padding=(18,14));frame.pack(fill="x",pady=(0,12))
        if module=='input' and key in ('keyboard','immersive_keyboard'):
            ttk.Label(frame,text='Viewer input permissions' if key=='keyboard' else 'Immersive capture behavior',style='Card.TLabel',font=('Segoe UI',12,'bold')).pack(anchor='w',pady=(0,8))
        self.field_rows.append((frame,advanced))
        if advanced:self.advanced_rows.append(frame)
        var=self.vars[(module,key)]
        if kind=="bool":
            ToggleSwitch(frame,text=label,variable=var,command=self.input_changed if module=='input' else self.update_sound_manual).pack(anchor="w")
        else:
            ttk.Label(frame,text=label,style='Card.TLabel').pack(anchor="w",pady=(0,8))
            row=ttk.Frame(frame,style='Card.TFrame');row.pack(fill="x")
            if kind=="codecs":
                selected=json.loads(var.get())
                switches={name:tk.BooleanVar(value=name in selected) for name in ("VP8","H264","VP9","AV1")}
                def update_codecs():
                    var.set(json.dumps([name for name,enabled in switches.items() if enabled.get()]))
                for name,enabled in switches.items():
                    ToggleSwitch(row,text=name,variable=enabled,command=update_codecs).pack(side="left",padx=(0,12))
            elif kind=='endpoint':
                self.endpoint_choice=MappedChoice(row,var,playback_choices(self.audio_devices),
                    lambda value:'Configured device · currently unavailable',width=42)
                self.endpoint_choice.pack(side='left',fill='x',expand=True)
                self.audio_refresh_button=ttk.Button(row,text='Refresh',command=self.refresh_audio)
                self.audio_refresh_button.pack(side='right',padx=(10,0))
                self.audio_device_status=ttk.Label(frame,text='',style='CardMuted.TLabel',wraplength=650)
                self.audio_device_status.pack(anchor='w',pady=(8,0));self.update_audio_choices()
            elif kind=='bitrate':
                self.bitrate_choice=MappedChoice(row,var,opus_choices(),lambda value:f'{value} kbps · Custom',width=36)
                self.bitrate_choice.pack(side='left',fill='x',expand=True)
                self.manual_sound_widgets.append(self.bitrate_choice)
            elif kind in ("choice","intchoice","networkmode"):
                choice=ttk.Combobox(row,textvariable=var,values=choices,state="readonly",width=34)
                choice.pack(side="left",fill="x",expand=True)
                if module=='sound' and key in ('packet_ms','application'):self.manual_sound_widgets.append(choice)
            else:
                ttk.Entry(row,textvariable=var).pack(side="left",fill="x",expand=True)
            if kind in ("file","folder"):
                ttk.Button(row,text="Browse…",command=lambda:self.browse(var,kind)).pack(side="right",padx=(8,0))
        ttk.Label(frame,text=help_text,style="CardMuted.TLabel",wraplength=650).pack(anchor="w",pady=(7,0))
        if (module,key)==('sound','profile_defaults'):
            self.sound_override_status=ttk.Label(frame,text='',style='CardMuted.TLabel',wraplength=650)
            self.sound_override_status.pack(anchor='w',pady=(6,0))

    def browse(self,var,kind):
        value=filedialog.askdirectory(parent=self.root) if kind=="folder" else filedialog.askopenfilename(parent=self.root,filetypes=[("Executable","*.exe"),("All files","*.*")])
        if value:var.set(value)

    def show_advanced(self):
        # Repack in the existing order, preserving every Tk variable.
        for frame,_ in self.field_rows:frame.pack_forget()
        for frame,advanced in self.field_rows:
            if not advanced or self.mode.get()=="Advanced":frame.pack(fill='x',pady=(0,12))
        if hasattr(self,"custom") and self.custom.winfo_exists():
            custom=any(self.vars[(m,k)].get()!=(json.dumps(host_config.DEFAULTS[m][k]) if kind in ("json","codecs") else host_config.DEFAULTS[m][k] if kind=="bool" else str(host_config.DEFAULTS[m][k])) for m,k,_,kind,_,advanced,_ in FIELDS if advanced and m==self.page.lower())
            self.custom.configure(text="Custom advanced settings are preserved." if self.mode.get()=="Simple" and custom else "Advanced settings" if self.mode.get()=="Advanced" else "Essential settings")

    def mode_changed(self):
        self.control.set_mode(self.mode.get())
        self.render(self.page)

    def collect(self):
        result=copy.deepcopy(self.config)
        for module,key,_,kind,_,_,_ in FIELDS:
            value=self.vars[(module,key)].get()
            try:
                if kind in ("int","intchoice","bitrate") or (module,key)==("video","fps"): value=int(value)
                elif kind=="float": value=float(value)
                elif kind in ("json","codecs"): value=json.loads(value)
                elif kind=='networkmode':value=NETWORK_MODES[value]
            except (ValueError,TypeError,KeyError):
                raise ValueError(f"Invalid {module} / {key} value") from None
            result[module][key]=value
        if self.password.get():
            if self.password.get()!=self.confirm.get():raise ValueError("Passwords do not match")
            result["access"]["password_verifier"]=Password(self.password.get()).record()
        return host_config.validate(result)

    def input_changed(self):
        if self.control.observe:return
        if self.busy:
            for key,value in self.config['input'].items():self.vars['input',key].set(value)
            self.notice.configure(text='Wait for the current change to finish, then toggle input again.');return
        values={key:self.vars['input',key].get() for key in host_config.DEFAULTS['input']};result={}
        self.notice.configure(text='Saving and applying input permissions…')
        def apply():result['live']=self.control.set_input_policy(values)
        def done():
            self.config['input']=values.copy()
            for key,value in values.items():self.vars['input',key].set(value)
            self.notice.configure(text='Input settings saved and active on the running host.' if result['live'] else 'Input settings saved. They will apply when sharing starts.')
        self.run(apply,after=done)

    def reset_module(self):
        module=self.page.lower()
        if module not in host_config.DEFAULTS:return
        if not messagebox.askyesno("Reset module","Reset this module's draft settings? Save is still required.",parent=self.root):return
        for m,key,_,kind,_,_,_ in FIELDS:
            if m==module:
                value=host_config.DEFAULTS[m][key]
                if kind=='networkmode':value=next(label for label,mode in NETWORK_MODES.items() if mode==value)
                self.vars[(m,key)].set(json.dumps(value) if kind in ("json","codecs") else value if kind=="bool" else str(value))
        self.render(self.page)

    def update_sound_manual(self):
        if self.page!='Sound':return
        automatic=self.vars[('sound','profile_defaults')].get()
        for widget in self.manual_sound_widgets:
            widget.configure(state='disabled' if automatic else 'readonly')
        if hasattr(self,'sound_override_status') and self.sound_override_status.winfo_exists():
            self.sound_override_status.configure(text='Mode defaults are active. Turn this off to choose your own quality, packet duration and Opus mode.' if automatic else
                'Manual audio settings are active.'+(' Choose a quality preset in Advanced mode.' if self.mode.get()=='Simple' else ''))

    def update_audio_choices(self):
        if self.page!='Sound' or not hasattr(self,'endpoint_choice') or not self.endpoint_choice.winfo_exists():return
        self.endpoint_choice.update_choices(playback_choices(self.audio_devices))
        default=next((d.name for d in self.audio_devices if d.default),None)
        text='Refreshing connected playback devices…' if self.audio_refreshing else self.audio_error or (
            f'{len(self.audio_devices)} connected playback output(s). Windows default: {default or "none"}.' if self.audio_devices else
            'No connected playback outputs found. Connect a device and choose Refresh.')
        self.audio_device_status.configure(text=text)
        self.audio_refresh_button.configure(state='disabled' if self.audio_refreshing else 'normal')

    def refresh_audio(self):
        if self.audio_refreshing:return
        self.audio_refreshing=True;self.audio_error='';self.update_audio_choices()
        def discover():
            try:self.audio_events.put((list_playback_devices(),None))
            except Exception as error:self.audio_events.put((None,str(error)))
        threading.Thread(target=discover,daemon=True,name='remmie-endpoint-discovery').start()

    def process_audio_events(self):
        while not self.audio_events.empty():
            devices,error=self.audio_events.get_nowait();self.audio_refreshing=False
            if error:self.audio_error='Could not refresh playback devices. Existing selection kept. '+error
            else:self.audio_devices=devices;self.audio_error=''
            self.update_audio_choices()

    def save(self):
        if self.busy:return
        try:
            config=self.collect()
            changed=host_config.changes(self.config,config)
            if not changed:
                self.notice.configure(text="No settings changed.");return
            if not messagebox.askyesno("Save host settings", "Save these changes?\n\n"+"\n".join(changed)+"\n\nInput changes apply live; other changes apply at the next host start.",parent=self.root):return
            self.control.save(config)
            self.config=config
            self.password.set("");self.confirm.set("")
            self.notice.configure(text="Saved. Input updates apply live. Restart applies media changes; server/Caddy/recovery-delay changes require Stop then Start.")
        except (ValueError,OSError) as error:messagebox.showerror("Settings not saved",str(error),parent=self.root)

    def lifecycle(self,label,operation):
        if self.busy:return
        if label=="Start sharing" and not self.ensure_password():return
        text=label+"?"
        if label!="Start sharing":text+="\n\nThis can interrupt the connected viewer."
        if messagebox.askyesno(label,text,parent=self.root):self.run(operation)

    def run(self,operation,after=None):
        if self.busy:return
        self.busy=True
        self.notice.configure(text="Working…")
        def worker():
            try:operation();self.events.put((None,after))
            except Exception as error:self.events.put((str(error),None))
        threading.Thread(target=worker,daemon=True).start()

    def close(self):
        if self.control.observe:self.destroy_window();return
        if self.close_action.get()=="tray":
            self.minimize_to_tray();return
        self.exit()

    def close_action_changed(self,event=None):
        action="tray" if self.close_choice.get()=="Minimize to tray" else "exit"
        try:
            self.control.set_close_action(action)
            self.close_action.set(action)
            self.notice.configure(text="Window close preference saved. No host restart is needed.")
        except (ValueError,OSError) as error:
            self.close_choice.set("Minimize to tray" if self.close_action.get()=="tray" else "Stop sharing and exit")
            messagebox.showerror("Preference not saved",str(error),parent=self.root)

    def minimize_to_tray(self):
        if not self.tray or not self.tray.available:
            messagebox.showerror("Tray unavailable","Windows could not provide the tray icon. The window will stay open so you can restore or stop sharing.",parent=self.root)
            return
        self.root.withdraw()

    def show_window(self):
        self.root.deiconify();self.root.lift();self.root.focus_force()

    def tray_action(self,action):
        if action=="show":self.show_window();return
        if action=='updates':self.show_window();self.render('About');return
        if self.control.observe or self.busy:return
        self.show_window()
        if action=="exit":self.exit()
        else:
            operations={"start":("Start sharing",self.control.start),"stop":("Stop sharing",self.control.stop),
                        "restart":("Restart host",self.control.restart),
                        "disconnect":("Disconnect this viewer",lambda:self.control.command("disconnect"))}
            if action in operations:self.lifecycle(*operations[action])

    def window_destroyed(self,event):
        if event.widget is self.root and hasattr(self,'setup_flow'):self.setup_flow.close()
        if event.widget is self.root and hasattr(self,'updates_flow'):self.updates_flow.close()
        if event.widget is self.root and self.tray:
            self.tray.stop();self.tray=None

    def destroy_window(self):
        self.root.destroy()

    def exit(self):
        if self.busy:return
        self.show_window()
        if self.control.status()["alive"] and not messagebox.askyesno("Stop sharing and exit","Stop sharing and exit?\n\nAutomatic recovery will be disabled until you explicitly start sharing again.",parent=self.root):return
        self.run(self.control.stop,after=self.destroy_window)

    def copy_diagnostics(self):
        self.root.clipboard_clear();self.root.clipboard_append(self.control.diagnostics())
        self.notice.configure(text="Sanitized diagnostics copied.")

    def boot(self,enabled):
        from .service_bridge import service_command
        self.run(lambda:service_command("boot-on" if enabled else "boot-off"))

    def copy_server(self):
        from .tailnet import primary_hostname
        network={key:self.vars[("network",key)].get().strip() for key in ('hostname','tailscale_hostname')}
        network['mode']=NETWORK_MODES[self.vars[('network','mode')].get()]
        value=network['tailscale_hostname'] if network['mode']=='tailscale' else primary_hostname({'network':network})
        self.root.clipboard_clear();self.root.clipboard_append(value)
        self.notice.configure(text="Server address copied without credentials.")

    def export_local_certificate(self):
        from .local_network import ca_file,export_certificate
        state=self.control.owner/'direct.local'
        if not ca_file(state).is_file():
            self.notice.configure(text='Start sharing in LAN or Tailscale mode once to generate the private HTTPS certificate.');return
        destination=filedialog.asksaveasfilename(parent=self.root,title='Export private HTTPS public certificate',
            initialfile='Remmie-Private-HTTPS.cer',defaultextension='.cer',filetypes=[('Public certificate','*.cer')])
        if not destination:return
        try:
            fingerprint=export_certificate(state,destination)
            self.notice.configure(text='HTTPS public certificate exported. SHA-256: '+fingerprint)
        except (OSError,ValueError) as error:self.notice.configure(text=str(error))

    def copy_tailnet(self,*,ip=False):
        configured=self.vars[("network","tailscale_executable")].get().strip()
        expected=self.vars[("network","tailscale_hostname")].get().strip()
        def read():
            from .tailnet import discover
            node=discover(configured,expected=expected or None,require_https=False)
            def display():
                self.root.clipboard_clear();self.root.clipboard_append(node.address if ip else node.hostname)
                self.notice.configure(text="Tailscale IP copied. Trust this host's exported private HTTPS certificate on the viewer device first." if ip else "Tailscale hostname copied without credentials.")
            self.events.put((None,display))
        self.run(read)

    def detect_tailnet(self):
        configured=self.vars[("network","tailscale_executable")].get().strip()
        def read():
            from .tailnet import discover
            node=discover(configured,require_https=False)
            def display():
                self.vars[("network","tailscale_hostname")].set(node.hostname)
                self.notice.configure(text="Tailscale node detected. Save is still required. "+
                    ("HTTPS is available." if node.https_enabled else "Enable HTTPS in the Tailscale account before hosting privately."))
            self.events.put((None,display))
        self.run(read)

    def open_inbox(self):
        folder=Path(self.vars[("files","inbox")].get())
        if not folder.is_dir():messagebox.showinfo("Upload folder","The folder will be created by the first successful upload.",parent=self.root);return
        os.startfile(folder)

    def poll(self):
        self.process_audio_events()
        self.setup_flow.process()
        self.updates_flow.process()
        while not self.tray_events.empty():self.tray_action(self.tray_events.get_nowait())
        while not self.events.empty():
            error,after=self.events.get_nowait();self.busy=False
            if error:
                self.show_window();self.notice.configure(text=error);messagebox.showerror("Remmie",error,parent=self.root)
            else:
                self.notice.configure(text="Operation completed.")
                if after:
                    after()
                    try:
                        if not self.root.winfo_exists():return
                    except tk.TclError:return
        status=self.control.status();session=status["session"]
        phase=status["phase"].replace("_"," ").title()
        if phase=="Waiting":phase=f"Recovering · {status['countdown']} seconds"
        if status["ready"]:phase="Viewer connected" if session.get("viewer") else "Host ready"
        if self.tray:
            self.tray.update(alive=status["alive"],viewer=bool(session.get("viewer")),busy=self.busy,tip="Remmie Host · "+phase)
            if not self.tray.available and self.root.state()=="withdrawn":
                self.show_window();self.notice.configure(text="The tray icon is unavailable. The window was restored; sharing was not stopped.")
        self.state_label.configure(text=phase,foreground=ACCENT if status["ready"] else MUTED)
        if self.page=='Settings' and self.mode.get()=='Advanced' and not self.setup_open and self.control.installed:
            service=status.get("windows_service") or {}
            self.boot_status.configure(text="Windows startup: "+("enabled" if service.get("boot_enabled") else "disabled")+" · Host context: "+service.get("mode","unavailable"))
        if self.page=='Main':
            self.overview.configure(text=phase)
            self.details.configure(text=f"Source: {status['mode']}   ·   Restarts: {status['restarts']}\n"+(status["last_error"] or "No current controller error.")+ ("\nSession telemetry is unavailable from this older host." if self.control.observe and not session else ""))
            self.update_main(status)
        elif self.page=='Input':
            if not self.busy:
                current=session.get('input_policy')
                saved=self.control.configuration()['input']
                self.config['input']=saved.copy()
                values=current if status['alive'] and isinstance(current,dict) else saved
                for key,value in values.items():self.vars['input',key].set(value)
                self.input_status.configure(text=('Active input policy confirmed.' if current==saved and status['alive'] else 'Saved input settings are waiting for the running host to confirm them.' if status['alive'] else 'Sharing is stopped; saved input settings apply when it starts.'))
        elif self.page=='Permissions':self.update_permissions(session)
        elif self.page=="Diagnostics":
            value=self.control.diagnostics()
            if self.diagnostics.get("1.0","end-1c")!=value:
                self.diagnostics.configure(state="normal");self.diagnostics.delete("1.0","end");self.diagnostics.insert("1.0",value);self.diagnostics.configure(state="disabled")
        self.root.after(500,self.poll)


def main():
    parser=argparse.ArgumentParser(description="Remmie Windows host app")
    parser.add_argument("--observe",type=Path,help="Read-only preview of an existing host; no sharing controls")
    parser.add_argument('--updated',action='store_true',help='Show successful update completion without changing sharing')
    args=parser.parse_args()
    project=Path(__file__).resolve().parent.parent
    from .supervisor import exclusive
    control=Control(project,observe=args.observe)
    root=tk.Tk();root.withdraw()
    try:
        with exclusive(control.root/"window.lock"):
            app=HostApp(root,control)
            if args.updated:
                app.notice.configure(text='Updated to '+(project/'VERSION').read_text('utf-8-sig').strip()+'. Your saved settings and sharing choice were preserved.')
            root.deiconify()
            root.mainloop()
    except (OSError,ValueError) as error:
        messagebox.showerror("Remmie Host",str(error)+"\n\nIf Remmie Host is already open, use its existing window.",parent=root)
    finally:
        try:root.destroy()
        except tk.TclError:pass


if __name__=="__main__":main()
