"""Disposable-guest driver; the shipped 1.0.0 updater methods stay unchanged."""
import hashlib,json,os,sys,time,traceback
from pathlib import Path
if os.environ.get('REMMIE_FEEDBACK_UPGRADE_TEST')=='1':
    assert os.environ.get('USERNAME')=='WDAGUtilityAccount' and Path('C:/RemmieTests/sandbox-only.marker').is_file()
    if '-m' in sys.orig_argv and 'remmie.host_app' in sys.orig_argv:
        root=Path('C:/Program Files/RemmieHost')
        assert (root/'VERSION').read_text().strip()=='1.0.0'
        config=json.loads((root/'update-channel.json').read_text('utf-8-sig'))
        config['origin']='https://127.0.0.1'
        (root/'update-channel.json').write_text(json.dumps(config),'utf-8')
        sys.path.insert(0,str(root))
        import remmie.updates_ui as ui
        original=ui.UpdatesFlow.__init__
        def initialize(self,app):
            original(self,app);self.automatic.set(False)
            state={'originalUpdaterMethods':True,'steps':[]}
            def record(step,**values):
                state['steps'].append(step);state.update(values)
                Path('C:/RemmieTests/original-gui-upgrade.json').write_text(json.dumps(state,indent=2),'utf-8')
            def approved(title,*args,**kwargs):record('approved-'+title);return True
            ui.messagebox.askyesno=approved
            phase='check';deadline=time.monotonic()+240
            def advance():
                nonlocal phase
                try:
                    if time.monotonic()>deadline:raise TimeoutError(phase)
                    if phase=='check':app.render('About');self.check();phase='checked'
                    elif phase=='checked' and self.result and not self.running:
                        assert self.result['available'] and self.result['release']['version']=='1.0.1'
                        record('detected',version=self.result['release']['version']);self.download();phase='downloaded'
                    elif phase=='downloaded' and self.package and not self.running:
                        digest=hashlib.sha256(self.package.read_bytes()).hexdigest()
                        assert digest==self.result['release']['sha256']
                        record('download-verified',sha256=digest);self.install();phase='installing'
                        record('original-install-called')
                    app.root.after(250,advance)
                except Exception:record('failed',error=traceback.format_exc())
            record('opened');app.root.after(500,advance)
        ui.UpdatesFlow.__init__=initialize
