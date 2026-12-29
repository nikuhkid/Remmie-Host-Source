import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from remmie.updates import channel,manifest

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('update_publisher_tools',ROOT/'installer/Prepare-UpdateChannel.py')
publisher=importlib.util.module_from_spec(spec);spec.loader.exec_module(publisher)


class PublisherTests(unittest.TestCase):
    def test_owner_protected_material_roundtrip_without_exposing_account_tokens(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);owner=root/'publisher';client=root/'client';client.mkdir()
            publisher.initialize(owner,'https://updates.example.test')
            publisher.export_channel(owner,client/'update-channel.json')
            config=channel(client)
            self.assertEqual(config['origin'],'https://updates.example.test')
            self.assertFalse((owner/'signing-key.dpapi').read_bytes().startswith(b'-----'))
            self.assertNotIn(config['credential'].encode(),(owner/'application-key.dpapi').read_bytes())
            setup=root/'Remmie-Host-0.4.2-windows-x64-setup.exe';setup.write_bytes(b'MZ owned generated fixture')
            publisher.sign_release(owner,setup,'0.4.2',2026120201,123,'Test only',root/'manifest.json')
            value=manifest(json.loads((root/'manifest.json').read_text()),config['public_key'])
            self.assertEqual(value['asset_id'],123)
            self.assertNotIn(config['credential'],(root/'manifest.json').read_text())

    def test_reinitializing_a_publisher_never_overwrites_existing_keys(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/'publisher';publisher.initialize(root,'https://updates.example.test')
            before=(root/'signing-key.dpapi').read_bytes()
            with self.assertRaises(ValueError):publisher.initialize(root,'https://updates.example.test')
            self.assertEqual(before,(root/'signing-key.dpapi').read_bytes())

    def test_release_metadata_carries_only_update_channel_and_monotonic_build(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);bundle=root/'bundle';(bundle/'installer').mkdir(parents=True);(bundle/'remmie').mkdir()
            for name in ('profiles.py','updates.py'):
                shutil.copy2(ROOT/'remmie'/name,bundle/'remmie'/name)
            (bundle/'remmie/__init__.py').write_text('')
            shutil.copy2(ROOT/'installer/Write-ReleaseMetadata.py',bundle/'installer/Write-ReleaseMetadata.py')
            owner=root/'owner';publisher.initialize(owner,'https://updates.example.test');publisher.export_channel(owner,bundle/'update-channel.json')
            (bundle/'release.json').write_text(json.dumps({'version':'0.4.2','sourceCommit':'fixture','builtAt':'2026-12-02T13:14:15Z'}))
            subprocess.run([sys.executable,'-B',str(bundle/'installer/Write-ReleaseMetadata.py')],check=True,capture_output=True)
            build=json.loads((bundle/'update-build.json').read_text());metadata=json.loads((bundle/'runtime-update.json').read_text())
            self.assertEqual(build['sequence'],20261202131415);self.assertEqual(build['display_version'],'0.4.2')
            self.assertTrue(metadata['features']['privateUpdates']);self.assertFalse(metadata['configurationIncluded'])
            self.assertFalse(any(bundle.rglob('*.dpapi')))


if __name__=='__main__':unittest.main()
