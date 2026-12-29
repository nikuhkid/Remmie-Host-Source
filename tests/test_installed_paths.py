import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from remmie.host_control import Control


class InstalledPathTests(unittest.TestCase):
    def setUp(self):
        parent = Path(__file__).resolve().parent.parent / 'tests.local'
        parent.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.program, self.state = root / 'program', root / 'state'
        self.program.mkdir()
        (self.program / 'installed.marker').write_text('RemmieHost-v2')
        (self.program / 'caddy.exe').write_bytes(b'fixture')
        self.environment = patch.dict(os.environ, {'REMMIE_STATE_ROOT': str(self.state)})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.control = Control(self.program)

    def test_first_run_uses_installed_caddy_without_development_layout(self):
        self.assertTrue(self.control.installed)
        config = self.control.configuration()
        self.assertEqual(Path(config['network']['caddy']), self.program / 'caddy.exe')
        self.assertEqual(config['network']['hostname'], '')
        self.assertIsNone(config['access']['password_verifier'])

    def test_connection_commands_go_to_writable_state(self):
        with patch.object(self.control, 'status', return_value={'alive': True, 'instance': 'test-instance'}):
            self.control.command('release-input')
        commands = list((self.state / 'direct.local/commands.local').glob('*.json'))
        self.assertEqual(len(commands), 1)
        self.assertEqual(json.loads(commands[0].read_text())['instance'], 'test-instance')
        self.assertFalse((self.program / 'direct.local').exists())


if __name__ == '__main__':
    unittest.main()
