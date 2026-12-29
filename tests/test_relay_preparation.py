import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

path=Path(__file__).resolve().parents[1]/'installer/Prepare-Relay.py'
spec=importlib.util.spec_from_file_location('prepare_relay',path)
prepare=importlib.util.module_from_spec(spec);spec.loader.exec_module(prepare)


class PreparationTests(unittest.TestCase):
    def test_creates_separate_server_host_and_browser_pairing_material_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            target=Path(folder)/'new'
            args=(target,'https://relay.example','turns:tls.example:443?transport=tcp','turn:tcp.example:443?transport=tcp','test','test')
            prepare.prepare(*args)
            server=json.loads((target/'relay-server.local.json').read_text())
            host=json.loads((target/'relay.local.json').read_text())
            link=(target/'viewer-relay-link.local.txt').read_text()
            self.assertNotEqual(server['host_key'],server['viewer_key'])
            self.assertNotIn(server['viewer_key'],json.dumps(host))
            self.assertNotIn(server['host_key'],link)
            self.assertIn('#'+server['viewer_key'],link)
            with self.assertRaises(FileExistsError):prepare.prepare(*args)
    def test_invalid_configuration_has_no_filesystem_side_effects(self):
        with tempfile.TemporaryDirectory() as folder:
            target=Path(folder)/'new'
            with self.assertRaises(ValueError):
                prepare.prepare(target,'https://relay.example','stun:invalid','turn:invalid?transport=udp','test','test')
            self.assertFalse(target.exists())
