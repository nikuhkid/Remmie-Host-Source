"""Guest-only driver of the original installed updater; never shipped in the app."""
import json,os,sys,time,traceback
from pathlib import Path

if os.environ.get('REMMIE_MAJOR_UPGRADE_TEST')=='1':
    assert os.environ.get('USERNAME')=='WDAGUtilityAccount' and Path('C:/RemmieTests/sandbox-only.marker').is_file()
    if '-m' in sys.orig_argv and 'remmie.host_app' in sys.orig_argv:
        root=Path('C:/Program Files/RemmieHost')
        version=(root/'VERSION').read_text().strip()
        channel=json.loads((root/'update-channel.json').read_text('utf-8-sig'))
        # Preserve the shipped credential and pinned publisher key. Redirect only
        # the disposable guest's endpoint to its own HTTPS fixture.
        channel['origin']='https://127.0.0.1'
        (root/'update-channel.json').write_text(json.dumps(channel),'utf-8')
        sys.path.insert(0,str(root))
        import remmie.updates_ui as ui
        original=ui.UpdatesFlow.__init__
        receipt=Path('C:/RemmieTests/upgrade-'+version+'.json')
        def initialize(self,app):
            original(self,app)
            state={'version':version,'originalUpdaterMethods':True,'publicKeyChanged':False,'credentialChanged':False,'steps':[]}
            def record(step,**values):
                state['steps'].append(step);state.update(values);receipt.write_text(json.dumps(state,indent=2),'utf-8')
            record('gui-opened')
            self.automatic.set(False)
            def approved(title,*args,**kwargs):
                record('guest-approved-'+title.lower().replace(' ','-'));return True
            ui.messagebox.askyesno=approved
            phase='check';deadline=time.monotonic()+240
            def advance():
                nonlocal phase
                try:
                    if time.monotonic()>deadline:raise TimeoutError('Guest updater phase timed out: '+phase)
                    if phase=='check':
                        app.render('Updates' if version=='0.9.0' else 'About')
                        self.check();phase='checked'
                    elif phase=='checked' and self.result and not self.running:
                        record('check-completed',available=self.result['available'],offered=self.result.get('release',{}).get('version'),notified=self.notified)
                        if version!='0.9.0':
                            assert not self.result['available'];record('updated-gui-up-to-date');return
                        assert self.result['available'] and self.result['release']['version']=='1.0.0'
                        assert self.package is None
                        phase='download';app.root.after(500,advance);return
                    elif phase=='download':
                        self.download();phase='downloaded'
                    elif phase=='downloaded' and self.package and not self.running:
                        import hashlib
                        digest=hashlib.sha256(self.package.read_bytes()).hexdigest()
                        assert digest==self.result['release']['sha256']
                        record('download-verified',sha256=digest,bytes=self.package.stat().st_size)
                        phase='install';app.root.after(500,advance);return
                    elif phase=='install':
                        record('calling-original-install-handoff');self.install();phase='installer-started'
                        app.root.after(500,advance);return
                    elif phase=='installer-started':
                        if 'Waiting for Windows approval' not in self.message:raise AssertionError(self.message)
                    elif self.message and not self.running and ('failed' in self.message.lower() or 'could not' in self.message.lower()):
                        raise AssertionError(self.message)
                    app.root.after(250,advance)
                except Exception:
                    record('failed',error=traceback.format_exc())
            app.root.after(500,advance)
        ui.UpdatesFlow.__init__=initialize
