"""Prepare the standalone viewer or configure the copy staged by Package-App.ps1."""
import argparse
import json
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MARKER = b"/* release fallback */ {}"


def origin(value):
    """Accept an HTTPS DNS origin, with an optional port and root slash."""
    match = re.fullmatch(r"https://([a-z0-9.-]{1,253})(?::([0-9]{1,5}))?/?",
                         value if isinstance(value, str) else "", re.I | re.ASCII)
    if not match or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                            for label in match[1].lower().split(".")):
        raise ValueError("Expected an HTTPS origin without credentials, path, query or fragment")
    port = int(match[2] or 443)
    if not 1 <= port <= 65535:
        raise ValueError("Invalid HTTPS port")
    return "https://" + match[1].lower() + (f":{port}" if port != 443 else "")


def render(source, fallback):
    if source.count(MARKER) != 1:
        raise ValueError("Expected exactly one viewer fallback marker")
    if fallback is None:
        return source
    settings = json.loads(fallback.read_text(encoding="utf-8-sig"))
    keys = ("homeOrigin", "gatewayOrigin")
    if not isinstance(settings, dict) or set(settings) != set(keys):
        raise ValueError("Specify only homeOrigin and gatewayOrigin")
    pair = {key: origin(settings[key]) for key in keys}
    return source.replace(MARKER, json.dumps(pair, separators=(",", ":")).encode("ascii"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--viewer-fallback", type=Path, help="Local origin pair for this release")
    parser.add_argument("--bundled", action="store_true", help="Used by Package-App.ps1")
    args = parser.parse_args()
    source = ROOT / ("viewer" if args.bundled else "viewer-public")
    target = ROOT / "dist" / ("RemmieHost/viewer" if args.bundled else "viewer-public")
    try:
        app = render((source / "app.js").read_bytes(), args.viewer_fallback)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    if not args.bundled:
        target.mkdir(parents=True, exist_ok=True)
        for name in ("index.html", "style.css"):
            shutil.copyfile(source / name, target / name)
    (target / "app.js").write_bytes(app)


if __name__ == "__main__":
    main()
