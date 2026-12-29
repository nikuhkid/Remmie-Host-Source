# Remmie Host for Windows

Share a Windows 10 or 11 x64 desktop with the [Remmie browser viewer](https://nikuhkid.github.io/Remmie/). The host streams the screen and desktop audio over WebRTC. The person at the host sets the password, starts sharing and controls which input, clipboard and file operations are allowed.

This tree contains the Windows host source based on version 1.0.1. It includes the bundled viewer, the separate browser viewer and the tools to build a Windows installer. It excludes historical installers, publisher credentials and machine settings.

## Get started

- **Using an installer?** Follow [setup and connection](docs/setup.md) to set a password, choose an address and start sharing.
- **Building from source?** See the [Windows build guide](docs/build.md) and [viewer fallback settings](VIEWER-FALLBACK.md). Without a configured gateway, viewers connect directly.
- **Working on the code?** The [architecture guide](docs/architecture.md) maps host startup, streaming, permissions and updates to their source files.

## Release history

The [changelog](CHANGELOG.md) covers 1.0.0 onward. The [prelaunch history](docs/history/README.md) records earlier releases separately.
