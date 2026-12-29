import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name=='nt','Windows PowerShell fixture')
class FirewallTests(unittest.TestCase):
    def test_owned_mock_rules_are_private_and_failure_restores_without_touching_public_rules(self):
        (ROOT/'network-update-fixtures.local').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/'network-update-fixtures.local') as folder:
            env=dict(os.environ,ProgramFiles=str(Path(folder)/'programs'),ProgramData=str(Path(folder)/'data'))
            result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',
                str(ROOT/'tests/network_firewall_fixture.ps1'),'-Helper',str(ROOT/'installer/Network-Firewall.ps1'),
                '-Fixture',folder],capture_output=True,text=True,env=env,timeout=30)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn('PASS:',result.stdout)


if __name__=='__main__':unittest.main()
