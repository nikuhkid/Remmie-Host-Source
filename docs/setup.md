# Set up a Windows host

Use a Windows 10 or 11 x64 computer you administer and a trusted Remmie Host installer. The installer includes Python and the desktop services. Setup requires administrator approval. Installing over a recognised installation preserves its settings and sharing choice and can briefly interrupt a session.

## First connection

1. Open Remmie Host and set a local password. Fresh installs have no factory password and start with sharing off. Cancelling leaves sharing stopped.
2. Open **Advanced → Network**. For a first connection on the same LAN, leave the server address blank for automatic LAN HTTPS or select the host's private IPv4 address. For an existing DNS or Tailscale setup, choose the matching mode.
3. Check **Permissions**. Set the limits for keyboard, mouse, clipboard and files. Use **Allow Control** on Main to control input during the session.
4. Choose **Start sharing**. Check the address shown by the host. Both devices need a route to that address.
5. For LAN or numeric private-IP HTTPS, export the public host certificate from Network. Verify it came from this host before trusting it on the viewer device. The installer signing certificate serves a separate purpose.
6. Open the [viewer](https://nikuhkid.github.io/Remmie/), enter the server address and host password, and connect. Use **Stop sharing** on Main when finished.

## If the connection fails

Check that sharing is running, both devices can reach the same network and the certificate matches the chosen address. For Tailscale, check that both devices have access to the tailnet and use the host's full Tailscale name when configured.

An optional [gateway](../VIEWER-FALLBACK.md) works only for the specific host configured in that viewer build. Changing the host's network settings does not change a viewer's gateway.

## Updates

The original Windows releases used a private update channel. A source build needs its own configured channel for in-app updates. A default build includes no channel credential. Use an installer from a trusted source to upgrade such a build.
