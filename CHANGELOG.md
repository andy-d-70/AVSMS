# Changelog

Per version: `+` feature added, `-` bug fixed, `~` change. One line each.

## Unreleased

```
Features added:
+ Sites with subsites; "New site" for empty sites
+ Map: tiered layout, depth view for sites, arrow-key navigation, full screen
+ Autodiscover: follow neighbours or scan a network, add a private subnet
+ Discover neighbours of a whole site or from the map
+ Look at a switch without adding it
+ Remove and restore sites and switches of config.yaml
+ Status page and heartbeat line
+ Password reset by mail (SMTP, Microsoft 365)
+ Installer: outbound proxy, LDAP, own certificate, --setup areas
+ M4300-48X, ports 45-48 shown as combo

Bugs fixed:
- Actions refused behind a reverse proxy that rewrites the Host header
- A failed database write could leave a transaction open

Changes:
~ New passwords need at least 14 characters
~ Built-in HTTPS accepts TLS 1.3 only
~ Access to a site includes its subsites
~ A site's map shows all other switches in the background
~ Devices that are not switches are greyed in discovery results
```
