# Viewer fallback

Each viewer tries direct HTTPS first. A release can also offer TURN over TCP through a configured gateway for **one specific host**. With no settings file, the viewer makes direct connections only. The Windows update channel has its own configuration.

## Build a configured release

Copy [viewer-fallback.example.json](viewer-fallback.example.json) outside the checkout. Use a file such as `viewer-fallback.local.json`. Set `homeOrigin` to the host's HTTPS origin and `gatewayOrigin` to the HTTPS origin of a gateway you operate for that host. Supply DNS names with an optional port. Leave out paths, credentials, query strings and fragments.

Both origins appear in the generated JavaScript. Anyone loading that viewer can read them. Never put secrets in this file. The gateway must already exist and serve the matching host.

- For the Windows installer, add `-ViewerFallback <file>` to the existing `Build-Installer.ps1` or `Package-App.ps1` command, including on refresh. Supply the same file to `tests/audit_release_bundle.py` with `--viewer-fallback <file>`.
- For the separate browser viewer, run `python build_viewer.py --viewer-fallback <file>`. The output is `dist/viewer-public/`. Only distribute the generated `index.html`, `app.js` and `style.css` after a successful build.

Omit the option for a direct-only build. The host's own network settings remain separate. The supervisor uses the configured host name or an explicit `--hostname` when started manually.
