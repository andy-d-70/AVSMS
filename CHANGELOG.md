# Changelog

Per version: `+` feature added, `-` bug fixed, `~` change. One line each.

## 0.1.7-beta (2026-12-09)

```
Features added:
+ Notes on VLANs (administrators write them; shown in the VLAN list and on the VLAN page, searchable)
+ VLANs per user: a list like "1, 10-20, 100-120" limits a viewer to those VLANs (removed on the server everywhere)
+ Dates in "What's new"
+ Map: switches, links and end devices of a highlighted VLAN glow in the VLAN colour (dark colours are lightened)

Changes:
~ Connected devices: the MAC addresses of a neighbouring switch are no longer listed as devices
~ Connected devices: what a link to another switch has learned is one line per link ("11 devices behind X", Show/Hide)
~ Connected devices: a device with a known maker but no name is called "<maker> device"
~ Handout: a port with an LLDP neighbour (uplinks to other switches) always has its own line, it is never joined with others
```

## 0.1.6-beta (2026-12-09)

```
Features added:
+ Colour mode button cycles automatic (follows the device or browser), light, dark
+ Handout as PDF (default) or PNG; paper size A4, A3, Letter or Legal; admin default, personal choice next to the button
+ General options card (Users page) for the administrators' defaults
+ DNS name column and vendor icons in the connected devices list
+ "What's new" next to the version: short how-to notes of the running release (docs/WHATS-NEW.md)
+ Debug tick on the VLAN page (administrators): where the colour of a VLAN is defined
+ Colour tags on sites and switches; a user with a tag sees what carries it (looking only)
+ Black and white handout; administrators can switch DNS names of client devices off
+ Administrators can fade out devices that are not switches (lists and map)
+ Connected devices list shows the neighbour's own port
+ Guide to harden the installation behind Caddy (docs/CADDY-HARDENING.md)

Bugs fixed:
- Port details jumped in height and moved everything below them

Changes:
~ Handout is one white A4 landscape sheet: front panel, short VLAN legend, up to 48 port lines
~ Handout joins neighbouring ports with the same VLANs into one line ("9-13")
~ Handout file name and sheet carry date and time (2026-12-09-14-35)
~ Installer check says why a 403 is expected (the server's own address is not on the client list)
~ Devices that are not switches are never shown to users who are not administrators
~ The first site starts collapsed after login
```

## 0.1.5-beta (2026-12-07)

```
Features added:
+ Every port of a VLAN with filters; "vlan 17" in the search box
+ A search hit points at its port with an arrow; switch page lists connected devices
+ Heartbeat lists the switches with problems; hardware messages can be acknowledged
+ Handout of a switch and snapshot of the map as pictures
+ Map of any selection of sites
+ Live view and change history of a switch
+ Link aggregation, port errors, PoE budget
+ VLAN colour picker
+ Memory and CPU limits for the service

Bugs fixed:
- Healthy fans (M4250) and temperature sensors could be reported as hardware problems
- The top bar moved its buttons to a second line on switch pages
- VLAN pages did not list switches shared into a site
- Port numbers covered the text of boxes in the arrow-key view

Changes:
~ Updated libraries: cryptography 51.0.1, fastapi 0.165.1, idna 3.21, bcrypt 5.1.0
```

## 0.1.4-beta (2026-12-07)

```
Features added:
+ Find client devices by MAC, IP, name or vendor: switch, port, VLAN
+ Hardware health (temperature, fans, power, SFP optics)
+ A switch can be shown in several sites
+ Core switches from RSTP priority; "Show core" in site maps; blocked links in the arrow-key view
+ Sites with subsites; "New site" for empty sites
+ Map: tiered layout, depth view for sites, walk the cables with the arrow keys, full screen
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
~ A switch clicked on the map opens in a window; the map stays
~ Devices that are not switches are greyed in discovery results
```
