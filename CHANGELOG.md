# Changelog

The official changelog starts with **1.0.0**, the launch release. Newest releases appear first. Earlier development has its own [historical articles](docs/history/README.md).

## 1.0.1 — 2026-12-02

### Fixed

- Updates now show an installation window with extraction progress, an animated transaction indicator, live stage details and a completion result.
- Successful updates automatically reopen Remmie Host in the existing Windows desktop account, preserving saved settings and the previous sharing choice.
- The original updater can finish and remove its staged installer while the reopened app keeps running.

## 1.0.0 — 2026-12-02

### Initial release

- Windows x64 host and standalone installer with bundled runtime, desktop services and supervised recovery.
- Simple view with Main, Permissions, Settings and About. Advanced view adds detailed controls for video, sound, input, clipboard, files, networking and diagnostics.
- Main sharing controls, current-viewer telemetry and Allow Control. Per-session permissions respect saved category limits. A new viewer session starts from saved defaults.
- Mandatory first-run local password setup, no factory password, and sharing stopped on fresh installations. Automatic Setup offers hardware-informed starting settings for review.
- LAN/Public DNS by default, with optional Tailscale hostname/private-IP access and certificate guidance.
- General, Gaming, Media and Office profiles with resolution, FPS and bandwidth negotiation and configured codec fallbacks.
- H264 hardware/software, AV1 and VP9 according to host/browser support, manually selectable VP8, Opus desktop audio, playback-device selection and quality presets.
- Browser-viewer integration, keyboard/mouse permissions and immersive controls, bidirectional text clipboard and profile-controlled file transfer.
- Private update checks without a GitHub sign-in, explicit download/install choices, signed-package verification, About information and bundled component licences.
