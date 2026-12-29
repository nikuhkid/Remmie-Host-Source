"""Offline release checks with the reserved example origins only."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ViewerReleaseTests(unittest.TestCase):
    def test_release_outputs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            script = shutil.copy(ROOT / "build_viewer.py", root)
            config = root / "viewer-fallback.local.json"
            example = (ROOT / "viewer-fallback.example.json").read_bytes()
            config.write_bytes(example)
            settings = json.loads(example)
            for name, output, flags in (
                ("viewer", "RemmieHost/viewer", ["--bundled"]),
                ("viewer-public", "viewer-public", []),
            ):
                shutil.copytree(ROOT / name, root / name)
                source = root / name / "app.js"
                original = source.read_bytes()
                target = root / "dist" / output
                if flags:
                    target.mkdir(parents=True)
                command = [sys.executable, "-I", "-B", script, *flags]
                subprocess.run([*command, "--viewer-fallback", config], check=True)
                expected = json.dumps(settings, separators=(",", ":")).encode()
                self.assertEqual((target / "app.js").read_bytes(),
                                 original.replace(b"/* release fallback */ {}", expected))
                self.assertFalse((target / config.name).exists())
                self.assertEqual(source.read_bytes(), original)
                subprocess.run(command, check=True)
                self.assertEqual((target / "app.js").read_bytes(), original)
            for invalid in (
                {"gatewayOrigin": settings["gatewayOrigin"]},
                {**settings, "password": "forbidden"},
                {**settings, "homeOrigin": "https://host.example.invalid/api/"},
                {**settings, "gatewayOrigin": "http://gateway.example.invalid"},
                {**settings, "gatewayOrigin": "https://user@gateway.example.invalid"},
            ):
                config.write_text(json.dumps(invalid), encoding="utf-8")
                result = subprocess.run([*command, "--viewer-fallback", config], capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual((target / "app.js").read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
