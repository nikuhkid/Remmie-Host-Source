import hashlib,importlib.util,json,tempfile,time,unittest
from pathlib import Path
path=Path(__file__).resolve().parents[1]/'tests/fixtures/Apply-ProfileUpdate.py'
spec=importlib.util.spec_from_file_location('online_update',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

class OnlineAcceptanceTests(unittest.TestCase):
    def case(self,root):
        (root/'remmie').mkdir();p=root/'remmie/profiles.py';p.write_bytes(b'fixture only')
        entry={'path':'remmie/profiles.py','sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
        (root/'bundle-manifest.json').write_text(json.dumps({'files':[entry]}))
        return ({'instance':'new','ready':True,'phase':'running'},
            {'instance':'new','updated':time.time(),'local_relay_ready':True,'viewer_presented':False},
            {'instance':'old'},[entry])
    def fetch(self,path):
        return {'instance':'new','signaling':'ready'} if path=='health' else {
            'profileRoutes':{'office':['vp9'],'general':['h264-software','vp9'],
                'media':['av1','h264-software','vp9'],
                'gaming':['h264-hardware','av1','h264-software','vp9']},'automaticBandwidthBudget':True}
    def test_explicit_online_acceptance_does_not_require_or_fabricate_a_viewer(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d);args=self.case(r)
            self.assertTrue(module.online_ready(r,*args,fetch=self.fetch));self.assertFalse(args[1]['viewer_presented'])
    def test_stale_old_unready_or_missing_relay_is_refused(self):
        for kind in ('stale','old','unready','relay','wrong-instance'):
            with self.subTest(kind=kind),tempfile.TemporaryDirectory() as d:
                r=Path(d);status,telemetry,before,entries=self.case(r)
                if kind=='stale':telemetry['updated']-=10
                if kind=='old':status['instance']='old'
                if kind=='unready':status['ready']=False
                if kind=='relay':telemetry['local_relay_ready']=False
                if kind=='wrong-instance':telemetry['instance']='old'
                self.assertFalse(module.online_ready(r,status,telemetry,before,entries,fetch=self.fetch))
    def test_public_instance_and_exact_profile_features_are_required(self):
        for kind in ('instance','routes','budget'):
            with self.subTest(kind=kind),tempfile.TemporaryDirectory() as d:
                r=Path(d);args=self.case(r)
                def wrong(path):
                    result=self.fetch(path)
                    if kind=='instance' and path=='health':result['instance']='old'
                    if kind=='routes' and path=='ice':result['profileRoutes']['office']=['VP8']
                    if kind=='budget' and path=='ice':result['automaticBandwidthBudget']=False
                    return result
                self.assertFalse(module.online_ready(r,*args,fetch=wrong))
    def test_tampered_installed_file_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d);args=self.case(r);(r/'remmie/profiles.py').write_bytes(b'changed')
            with self.assertRaises(ValueError):module.online_ready(r,*args,fetch=self.fetch)

if __name__=='__main__':unittest.main(verbosity=2)
