# Windows host architecture

## From startup to a session

1. [HostLauncher.cs](../native/HostLauncher.cs) starts the desktop application. [WindowsServices.cs](../native/WindowsServices.cs) contains the Windows service entry points. The Python [host interface](../remmie/host_app.py) and [host control](../remmie/host_control.py) manage configuration and sharing.
2. The [supervisor](../remmie/supervisor.py) monitors the host. The [direct connection code](../remmie/direct.py) configures HTTPS and starts the local application. [Local networking](../remmie/local_network.py) and [Tailscale discovery](../remmie/tailnet.py) select the address from the configured mode.
3. The [viewer](../viewer/app.js) starts with direct HTTPS. [Signalling](../remmie/signaling.py) handles session setup. A [configured viewer](../VIEWER-FALLBACK.md) can try the gateway for its paired host and use TURN over TCP. The gateway handles startup requests. The [local relay](../remmie/local_relay.py) and [Go relay](../local-relay/) handle the host side of that path.
4. [Session handling](../remmie/session.py) negotiates WebRTC media and checks control permissions. [Profiles](../remmie/profiles.py) define media choices. [Clipboard](../remmie/clipboard.py) and [file transfer](../remmie/files.py) have separate handlers.

## Release boundaries

The Windows installer includes [viewer](../viewer/). The standalone [browser viewer](../viewer-public/) is built separately. Both use the same release settings format. The [Worker fixture](../tests/fixtures/worker/) uses reserved test destinations and is only for offline checks.

The [Windows update client](../remmie/updates.py) and [update service](../update-service/) use a separate channel. Viewer gateway settings cannot configure the update service. The [packager](../Package-App.ps1) records file sizes and hashes after preparing the viewer.
