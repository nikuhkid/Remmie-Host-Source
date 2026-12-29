# Build the Windows host

Use a clean Git checkout on Windows x64. The packager reads the commit ID and working tree status. The release audit expects a clean checkout. An exported source folder without Git metadata can still run the viewer and fixture checks.

## Dependencies

- PowerShell, Git, the .NET Framework 4 C# compiler under `Framework64`, and NSIS with `makensis.exe`.
- A full standalone Python 3.12 x64 runtime with Tk, its standard library and the packages pinned in [requirements.txt](../requirements.txt). The runtime must contain its own site-packages. A virtual environment pointing to a separate interpreter is insufficient.
- Go matching [go.mod](../local-relay/go.mod), a Python interpreter for collecting relay notices, and a Windows x64 Caddy executable. The build scripts use Caddy 2.11.9 by default.

## Make an installer

Run these commands from the repository root in PowerShell. Adjust the tool paths to your build machine. Use a dedicated Python runtime for the package.

```powershell
$runtime = 'C:\BuildTools\Python312'
$python = Join-Path $runtime 'python.exe'
& $python -m pip install -r .\requirements.txt
.\Build-Relay.ps1 -Go 'C:\BuildTools\Go\bin\go.exe' -Python $python
.\Build-Installer.ps1 -Makensis 'C:\BuildTools\NSIS\makensis.exe' -Runtime $runtime -Caddy 'C:\BuildTools\Caddy\caddy.exe'
```

[Build-Relay.ps1](../Build-Relay.ps1) creates the relay executable and dependency notices. [Build-Installer.ps1](../Build-Installer.ps1) builds the launchers, stages the runtime and viewer, checks the pinned dependencies and creates a versioned installer in `dist`. The unsigned example includes no update channel or viewer gateway. Add [viewer fallback settings](../VIEWER-FALLBACK.md) explicitly to enable a paired gateway.

For an existing bundle, use `-Refresh` only when reusing its verified runtime. Supply any required channel and viewer settings again. Keep publisher credentials, private keys, local reports and generated installers outside source control. The original Windows update channel is private.

## Checks

From the repository root, use Python and Node.js with built-in Fetch and Web Crypto support. These checks use synthetic data.

```powershell
python tests/test_viewer_release.py
python tests/test_profile_online_acceptance.py
node --test tests/fixtures/worker/gateway.test.mjs
node tests/connection_methods_test.mjs
node tests/connection_controller_test.mjs
node tests/connection_recovery_test.mjs
python -m unittest discover -s tests -p test_local_relay.py -k LocalClientTests
```

The last command needs the host Python dependencies. It runs the relay startup and cancellation checks on loopback. Windows installer, service and real desktop checks need their own disposable environment.

For a staged Windows bundle, use [audit_release_bundle.py](../tests/audit_release_bundle.py) with `--bundle dist/RemmieHost --output build/audit.json`. Pass the same viewer settings used at build time. The audit runs the bundled Python interpreter and checks the manifest, dependency versions, notices and viewer bytes.

The historical report generators require a prepared local evidence set and an explicit `REMMIE_REVIEW_VAULT` directory. They write to that directory. The optional browser board fixture uses `REMMIE_BOARD_FIXTURE`. Neither is needed for the checks above.
