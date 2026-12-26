# AV Switch Management System

## ▶ [**Try the live demo**](https://andy-d-70.github.io/av-switch-management/)

Click around in the real web interface on made-up data: nothing to install, nothing is saved. Patching, PoE
restart, Locate and Dark mode are simulated; acknowledge the alarms, write an announcement, add a found switch to a site.

## What and why?

The control desk for NETGEAR AV Line switches: every site, switch and port at hand, and which VLAN is
patched where. In an AV network the question is usually "what is on that port, and why is that camera
dark?" This answers it in the browser, without a login on each switch. Small footprint: a modest VM
is enough. No Docker, never runs as root. English and German.

> **Status: BETA 0.3.0. Well tested on Debian 13.** [What has been verified on real hardware](#tested-on-real-hardware).

Formerly *Switch Overview*; folders, the service and the commands keep the name `switch-overview` for now.

## Quick install

On Debian 13 (details and HTTPS: [INSTALL.md](INSTALL.md)):

```bash
sudo apt update && sudo apt install -y git
sudo git clone https://github.com/andy-d-70/av-switch-management.git /opt/switch-overview
sudo /opt/switch-overview/install.sh
```

The installer asks for what is missing and ends with a running, checked web server.

### Update

```bash
sudo /opt/switch-overview/install.sh     # offers newer releases, backs up first, keeps settings and data
```

From 0.1.2 or earlier, or installed before the project moved: see [INSTALL.md](INSTALL.md#update-already-installed).

## What it can do

- **See:** every site and switch, the front panel with VLAN colours, what is connected to each port
- **Find:** any device by name, IP, MAC address or vendor, down to switch and port; trace a VLAN through the network
- **Map:** topology from LLDP, with routers, blocked and standby links
- **Be told:** switches report a lost link at once (SNMP traps); messages and alerts, also by mail or Teams
- **Act, only if you allow it:** patch a port, restart a camera over PoE, blink a switch's LEDs to find it in the rack
- **Keep order:** racks, inventory, comments, spanning tree advice, switch baseline, export to NetBox
- **Control who sees what:** roles per site, VLANs and ports per user, one-time passwords, LDAP and single sign-on

## Screenshots

The map, with made-up data:

![Map of all sites](docs/screenshots/map-all.png)

| One site, the rest behind it | Walking the links with the arrow keys |
|---|---|
| ![Map of one site](docs/screenshots/map-site.png) | ![Arrow-key view](docs/screenshots/map-walk.png) |

| A switch with a trunk port selected | Inventory with comments and PoE |
|---|---|
| ![Switch page](docs/screenshots/switch-live.png) | ![Inventory page](docs/screenshots/inventory.png) |

### Phone and iPad

The same pages in a narrow window (demo data). The phone and iPad views are getting more attention in the next releases.

| Phone: switch | Phone: map | Phone: VLANs |
|---|---|---|
| ![Switch on a phone](docs/screenshots/mobile-switch.png) | ![Map on a phone](docs/screenshots/mobile-map.png) | ![VLANs on a phone](docs/screenshots/mobile-vlans.png) |

| iPad: switch | iPad: map |
|---|---|
| ![Switch on an iPad](docs/screenshots/ipad-switch.png) | ![Map on an iPad](docs/screenshots/ipad-map.png) |

### Design mockups

Early design drafts: the running UI has more pages and controls.

The UI is laid out for screens of 1920 px and wider. Mockups with sample data:

| Sites | Switch |
|---|---|
| ![Sites](docs/screenshots/sites.png) | ![Switch](docs/screenshots/switch.png) |

Switch view: port colour = untagged VLAN, coloured strip = tagged VLANs, faded = no link,
hatched = tagged only. Sources in [`docs/mockups/`](docs/mockups/).

## Security

The app reads your switches over SNMP. Writing is off by default: an administrator enables it per switch, and it then uses its own encrypted SNMPv3 user.
A login is required, access can be limited to your own networks, and sign-ins and changes are logged. Switch credentials stay on the server.
Only the latest release gets fixes. Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md), not as a public issue.

# Details

## All features

**Overview and search**
- Site list; move any switch to another site from its ☰ menu; a switch can be shown in several sites; racks (Inventory > Racks) with a place per switch and other devices (server, firewall, patch panel …)
- Find any device as you type, by name, IP, MAC address or vendor: switch, port and VLAN
- Colour tags on sites and switches (add, replace or remove a site's tag from its ☰ menu); give a user or an LDAP/SSO group a tag and they see what carries it
- Heartbeat line next to the version: green, red when a switch does not answer, amber for hardware or server problems; click it for the list and acknowledge items
- Light, dark or automatic colour mode; phone-sized layout
- Disable a switch that is offline on purpose: not polled, shown greyed

**Switch page**
- Front panel: port colour = untagged VLAN, strip = tagged VLANs; port details with neighbour, MAC, vendor, PoE, errors, SFP values; arrows mark the uplink and links to other switches (from spanning tree), access points (LLDP) have a symbol
- Hardware health: temperature, fans, power supplies and SFP optics (not on every model)
- Firmware, boot code, CPU and memory load; PoE watts and fault per port (not yet verified on hardware)
- Administrators, where switch actions are enabled: enable or disable ports, restart PoE on several ports, port description, cable test, fan mode; the switch's own event log (of these only the cable test is verified on hardware)
- Hint where a switch has older firmware or boot code than another one of its series; rediscover a switch; SNMP debug view (administrators)
- Link aggregation, port error counters, PoE budget (per switch, per site, in total) and PoE class (0-4); history of VLAN and port changes
- Live view (read again every 10 to 60 seconds); handout of a switch as a one-page PDF (A4/A3/Letter/Legal) or PNG

**VLANs and devices**
- VLAN list and tracer: pick a VLAN and see every switch, port and trunk it is on, untagged or tagged, and where it is missing; jump with `vlan 17` in the search box or "Trace VLAN" in the top bar; filter, sort, PDF; administrators pick VLAN colours; notes on VLANs
- VLAN types and colours imported from a configuration export, or read from a NETGEAR switch's web interface with an optional read-only API user
- Devices by vendor: all devices of a vendor in one VLAN or all, as a list, on the map and as a PDF; vendor patterns, neighbour search, saved lists, tags that follow a vendor; the vendors and neighbours themselves as a list with site filter, columns, PDF and CSV
- Comments on devices (the MAC address is the asset) and on switches, bulk edit; export of selected devices as a FreeRADIUS users file for MAC authentication

**Topology map and discovery**
- Map from LLDP for all sites or any selection, with VLAN highlighting; several neighbours per port; ports blocked by spanning tree are dashed; links SNMP cannot see (a standby uplink) can be declared; VRRP / CARP addresses are not drawn as devices; a declared link also shows on the switch port, and puts a router the switch already sees on its physical port
- Optional LLDP discovery: all neighbours of a site, step by step from the map, hop by hop, or a network range scan; add found switches (or ones entered by IP or host name) to a site; look at a discovered switch without adding it; stop offering an address for discovery (administrators restore it)
- Routers and firewalls (MikroTik RouterOS 7.x; pfSense prepared, untested) as diamond nodes above the cores; polled with the same credentials; their interfaces are shown to administrators only

**Alerts and messages**
- Optional SNMP traps (SNMPv3, encrypted): link and PoE changes at once, alerts for an uplink that stays down or a port that flaps, event log
- Intercom: requests to the administrators, announcements, alerts also by mail or Microsoft Teams webhook; several messages acknowledged or deleted together
- VLAN links (administrators): links whose two ends carry different VLANs. A missing tagged VLAN can be added on a general-mode port of a switch with corrections allowed; nothing is removed, trunk ports (also Auto-Trunks) are advice only. **Writing is not yet verified on hardware**
- Syslog receiver (administrators, menu Admin > Syslog, off by default): the app takes the switches' messages for debugging changes, UDP on port 5514, from known switches only, kept 2 hours; open that port in the firewall
- STP advisor (administrators): each linked network as a tree with core, backup, distribution and access, the priority now and the recommended one, plus spanning tree advice. Which client port settings count is your STP baseline (*Admin > Baseline > STP*): empty until you fill it, with a button for recommended values. A priority recommendation can be ignored, with a note, and shown again. Issues are listed per switch; on a switch with write access and corrections allowed, client ports (and on request bridge priority and BPDU Guard) can be set one at a time, each read back, with a log. Links between switches are only advised, nothing is saved on the switch. **Writing is not yet verified on hardware**
- Device types (administrators): set AP, switch, phone, camera and so on for many devices at once in Inventory > Devices; kept per MAC address and shown on the switch page and in the STP advisor, where a port with a switch or router behind it is advice only
- **Switch baseline** (administrators, menu Admin > Baseline; several named ones with a default, chosen per site or switch): say how switches should be set (syslog, NTP, DNS, time zone,
  location, SSH, Telnet, management network), per site where needed. Switches are read once a day and the differences listed;
  a difference can be accepted with a comment. Where writing is switched on for a switch (SNMPv3 write user) and corrections are
  allowed for it, ticked settings can be corrected; the management address and DNS servers are only compared. **Not yet verified on hardware**, except SSH on/off.
- IGMP snooping advice, switch warnings and polling status on the Network page (administrators)

**Inventory and export**
- Inventory menu: *Switches* (administrators): switches of all or chosen sites with vendor, IP, model, serial number, firmware, MAC, uptime, status; refresh now, group by site; sortable, filter by vendor; PDF handout and CSV. *Vendors*: client devices by vendor. *Devices*: all client devices with comments, sort, PDF, CSV and the FreeRADIUS export for MAC authentication
- NetBox export: CSV files for the bulk import (sites, devices, VLANs, interfaces, cables between known switches); no IP addresses, nothing is sent to NetBox

**Users, rights and security**
- Login required: local users (bcrypt), optional LDAP / Active Directory and single sign-on (OpenID Connect, e.g. Microsoft Entra ID)
- One-time passwords (TOTP, any authenticator app) with backup codes; login lockout; optional admin-login IP restriction; login networks per user; open sessions listed and ended; failed logins with Unlock; warning for the factory SNMP community
- Users only look, and only at their sites. Roles per site for users or directory groups; VLANs per user (e.g. `1, 10-20, 100`) and port restrictions, enforced on the server; users who see only some sites get a connected map with bare nodes for the cores that join them
- Administrators can simulate a local user (see what they see, look only); journal of sign-ins and every change in the web UI; optional syslog export

**Operation**
- Basic configuration in one YAML file; users, sites and VLAN colours are managed in the UI (drag and drop, login page text)
- SNMP v2c or v3 per switch for reading; standard MIBs plus NETGEAR tables for spanning tree and health
- Data in SQLite, polled every 15 minutes and refreshed when a switch is opened; server status page (CPU, memory, disk, certificate, logins, a week of history, what each SNMP table costs in a poll, and a measurement of one switch table by table)
- HTTPS via reverse proxy or built in (self-signed or own certificate); log file with rotation set up by the installer
- Encrypted backups (AES-256-GCM, operator's password) to local, NFS, scp or SMB, each one checked by opening it; every update backs up first and stops if that fails; restore with `install.sh --restore` or during a new installation
- Update check on click only; optional password reset by mail (SMTP or Microsoft 365): [docs/MAIL.md](docs/MAIL.md)

## Tested on real hardware

NETGEAR AV Line switches:

- **Read:** ports, VLANs, neighbours, PoE and link state by SNMP v2c; hardware health
- **API user:** VLAN list with types and colours over the switch's web interface (not every model)
- **Traps:** link and PoE traps of a switch arrive over SNMPv3 and show up as events
- **Write (optional, off by default, SNMPv3 with a write user of its own, enabled per switch):**
  - restart the device on a PoE port (some series): [docs/POE.md](docs/POE.md); on several ports at once (not yet verified on hardware)
  - cable test (same result as the NETGEAR Engage controller)
  - enable or disable ports (never an uplink)
  - set a port's description, fan mode (not yet verified on hardware)
  - patch an access port into another untagged VLAN and save the switch configuration (some series, beta): [docs/PATCHING.md](docs/PATCHING.md)
  - **Locate** (blink a switch's LEDs to find it in the rack) and **Dark mode** (LEDs off), on firmware with LED control
  - correct settings that differ from your **switch baseline** and save the configuration, allowed per switch on its own (not yet verified on hardware)
  - nothing else is written to a switch

## Not yet verified on hardware

- **Models and SNMP:** not every model; polling with SNMPv3; PoE and SFP marking; spanning tree state and several neighbours per port
- **Seen in SNMP answers only, functions not yet on hardware:** device search, hardware health, the core from spanning tree priority, switches in several sites
- **Tested with demo or made-up data only:** link aggregation, error counters, PoE budget, change history, live view, acknowledging hardware messages, PoE class, router interface details, RouterOS router nodes, VLAN-group names in per-user limits, SNMP settings per switch, the NetBox export (no import into a real NetBox yet)
- **Alerts:** the alerts, log and teams are tested with local test traps only; Teams not against a real tenant
- **Windows portable app:** tried on Windows and working; not every function checked there
- **Login and server:** LDAP, single sign-on (made-up provider only), roles, disabled switches, pm2, uninstall, the installer's release choice and log rotation, password reset with a real mail server, network scan, autodiscover, discovery from the map, the outbound proxy, Safari / iPad
- A healthy fan reporting a code NETGEAR's definition does not list (shown as normal); some models list more fans than they have

## Requirements

- Debian 13 (well tested); Debian 12 and Ubuntu Server should work. Python 3.11+, `python3-venv`
- SNMP v2c or v3 read access from the server to the switches
- Optional: TCP 4443 from the server to the switches, for the API user

## Windows portable app (beta)

The same app on one Windows PC (64 bit), without installation, reachable from that PC only. **[Download the Windows zip (0.3.0-beta)](https://github.com/andy-d-70/av-switch-management/releases/download/v0.3.0-beta/AVSwitch-0.3.0-beta-windows-x64.zip)** ([checksum and release notes](https://github.com/andy-d-70/av-switch-management/releases/tag/v0.3.0-beta)), unpack it on the PC and start `AVSwitch.exe` (tray icon). Or build the zip yourself on Linux with `python3 tools/build_windows.py` (needs Go). It offers to install or update in `%LOCALAPPDATA%\AVSwitch` (no administrator rights; data is kept), or runs from the unpacked folder. The program is not signed, so Windows may warn. Its data, including switch credentials, is in the `data` folder next to it; anyone who can copy that folder has them, so use an encrypted disk and delete it when done. It has the switch functions, without the server features (users and roles, mail, syslog and trap receivers, HTTPS, the built-in update) and without the vendor list. *Admin > Backup and import* exports the setup to one encrypted file and imports it into the next installation (a server's backup can be imported too), and keeps backups in a folder.

## Demo

**Live: <https://andy-d-70.github.io/av-switch-management/>** (GitHub Pages, rebuilt from `main` by
`.github/workflows/demo.yml`). To host your own:

A static simulation of the web UI with made-up data: plain files for any web server,
no Python or database there. Clicking around works, nothing is saved.

```bash
python3 -m venv venv
venv/bin/pip install -r requirements-dev.txt
venv/bin/python tools/build_demo.py          # writes dist/demo/
```

Copy the content of `dist/demo/` to the web server (any sub-folder works) and rebuild
after updates. To look locally: `python3 -m http.server -d dist/demo -b 127.0.0.1 8000`.

## Commands

| Command | Purpose |
|---|---|
| `check-config` | validate the config file |
| `poll [SWITCH_ID ...]` | poll now and store the result |
| `show SWITCH_ID` | print stored port/VLAN data |
| `diag SWITCH_ID [--extended]` | LLDP port numbers and spanning tree columns, without addresses or names; `--extended` adds the standard BRIDGE-MIB spanning tree and IGMP tables, `--tree` an overview of the NETGEAR private tree (counts per branch, huge branches cut off) and the per port columns in which only a few ports differ; `--extended` also lists the multicast groups per VLAN and port (Q-BRIDGE) without addresses. `tools/diag.sh` does it interactively for several switches |
| `switches` | the switches of the config (id, site, name, address), for scripts |
| `serve` | web app + background polling |
| `passwd USER [--delete] [--file PATH]` | add, change or remove a local user (bcrypt) |
| `backup run [--if-due]\|verify FILE\|extract FILE DIR\|list\|schedule` | encrypted backup now; check or unpack one (asks for the password, or `--password-file`) |

## Login

A login is always required. New passwords need at least 14 characters (changeable, 12 or more). Users come from

- an htpasswd file with **bcrypt** entries (`htpasswd -B -C 12 FILE USER` or the `passwd`
  command); other hash types are ignored. Removing a user ends their sessions.
- and/or LDAP / Active Directory (LDAPS or StartTLS only), either with a service
  account (search + bind) or direct bind, optionally limited to one group.
- and/or single sign-on with OpenID Connect (code flow with PKCE, signed ID tokens only).
  The provider's password rules and second factor apply. Entra ID: [docs/ENTRA-ID.md](docs/ENTRA-ID.md).
- One-time passwords (TOTP, RFC 6238) for htpasswd, local and LDAP users (`auth.otp: required | optional | off`):
  QR code or key for any authenticator app, 8 backup codes (stored as hashes, each works once), a used code is
  refused again, wrong codes are rate limited; secrets encrypted with `otp.key` next to the database.
  Per-user OTP exempt (admin toggle in Users) for service accounts or users with hardware tokens managed elsewhere.
- Journal page (administrators): sign-ins, sign-outs, failed sign-ins with user name and address, and every change made
  in the web UI; search, CSV, kept 90 days (changeable). Passwords and other secrets of a request are never written.
- Optional syslog export (Security page): the journal and the app's warnings and errors, RFC 5424 over UDP, TCP or TLS
  (certificate checked against the system's trust store).

Sessions are stored server-side (only a hash of the token) and end after 30 minutes without
activity (`auth.idle_minutes`), at the latest after `auth.session_hours`. After 5 failed logins
per client IP or username, logins are blocked for 5 minutes.

## HTTPS

Either behind a reverse proxy such as Caddy (app on `127.0.0.1:8080`), or built in
on port 8443 with a self-signed certificate (created and renewed automatically) or
your own certificate files. Built-in HTTPS: TLS 1.3 only. See [INSTALL.md](INSTALL.md).

Server installation: see [INSTALL.md](INSTALL.md).

## Configuration

**Port restrictions:** on a switch page, an administrator can limit a user or directory group to some
ports (and VLANs there), e.g. ports 1-12 with VLANs 15-18. The server sends nothing about the other
ports; uplinks to other switches stay readable, with the user's VLANs only.

**Intercom** (envelope in the top bar): users ask the administrators for access, VLANs, ports, rights or
anything else. All administrators share one list; approving applies the rights at once and the user is
told without signing in again. Administrators can send one-way announcements. Every user chooses which
message types about their switches appear and which are also mailed (your name, top right > Message settings); messages can be acknowledged, and
deleted by administrators or their author. A grid under Alerting decides who is alerted, also by mail or
to a Microsoft Teams webhook (Teams not yet tried against a real tenant), and which types are sent.
Requests are mailed with their answers. The new mail layout is not yet tried with a real mail server. Users can report bugs and
missing features; an administrator filters them and may open a pre-filled GitHub issue with their
own account.

**SNMP settings per switch** (switch ☰ menu, administrators): typed or copied from another switch, tried
against the switch before they are saved, stored encrypted.

**SNMP traps** (Admin > Alerting, off by default): switches report link and PoE changes at once, and each
trap makes the switch be polled again, so restarts and fan or power supply faults show without waiting.
Only SNMPv3 with authentication and encryption, only from configured switches (optionally also only from
listed networks). Uplinks and trunks alert
the administrators (and the users or **teams** chosen per site or switch), ports marked important also
their users; other ports alert only their users, who must switch events on. An alert needs 30 seconds
down; a flapping port is reported once. **Events** shows the log: everything for administrators, their
own ports and the uplinks for users with assigned ports.

See [`config.example.yaml`](config.example.yaml). The first start copies it into the database; after
that almost everything is changed on the Settings page, and the file only says how to reach the app,
the first administrator and their networks. Keep the real config outside the repository
(e.g. `/etc/switch-overview/config.yaml`, mode 640), it contains SNMP communities.

## SNMP data read

| Data | MIB objects |
|---|---|
| System | `sysName`, `sysDescr`, `sysUpTime`, `sysLocation`, `entPhysicalModelName`; serial number, firmware and MAC address: `entPhysicalSerialNum`, `entPhysicalSoftwareRev` (else the version in `sysDescr`), `entPhysicalClass`, `dot1dBaseBridgeAddress` (not yet checked on real switches) |
| Ports | `ifName`, `ifAlias`, `ifType`, `ifAdminStatus`, `ifOperStatus`, `ifHighSpeed` |
| VLANs | `dot1qPvid`, `dot1qVlanStaticName`, `dot1qVlanCurrentEgressPorts`, `dot1qVlanCurrentUntaggedPorts` (static tables as fallback), `dot1dBasePortIfIndex` |
| PoE | `pethPsePortDetectionStatus`, `pethPsePortPowerClassifications`, `pethMainPsePower`, `pethMainPseConsumptionPower`; NETGEAR `1.3.6.1.4.1.4526.10.15.1.1.1` `.2` (watts) and `.9` (fault) per port |
| Routers and firewalls | MikroTik interface list (`1.3.6.1.4.1.14988.1.1.24.1.1`: name, comment, type); `IF-MIB` names, type, state, speed, alias; `ifMtu`, `ifPhysAddress`; `ipAdEntIfIndex`, `ipAdEntNetMask`; RouterOS version `mtxrLicVersion`; neighbours the router discovered `mtxrNeighborTable` (`1.3.6.1.4.1.14988.1.1.11.1.1`) (not yet verified on a router) |
| Errors, aggregation | `ifInErrors`, `ifOutErrors`, `dot3adAggPortAttachedAggID` |
| Device search | `dot1qTpFdbPort`, `dot1qVlanFdbId`, `ipNetToMediaPhysAddress`, `ipNetToPhysicalPhysAddress` (untested on gateways) |
| Neighbors | `lldpRemSysName`, `lldpRemPortDesc`, `lldpRemPortId`, `lldpRemPortIdSubtype`, `lldpRemChassisId`, `lldpRemManAddrTable` |
| Spanning tree | NETGEAR `1.3.6.1.4.1.4526.10.1.2.15`: `.11.1.1` and `.9.1.5` (port state), `.9.1.12` (path cost), `.9.1.1` and `.9.1.4` (edge port operating, configured), `.9.1.17` Root Guard, `.9.1.18` TCN Guard, `.7.1.2`, `.7.1.4`, `.7.1.6` (MSTP, RSTP, STP BPDUs received, added up), `.9.1.13` BPDU Guard, `.9.1.14` BPDU Filter, `.9.1.16` Auto Edge, `.9.1.19` Loop Guard, `.9.1.9` designated bridge (with `.10.1.3.0`, the own bridge id: inferred root port), `.10.1` (bridge priority). Decoded against a switch configuration; the places and meanings are the same in the MIBs of all series; not yet seen live on every series |
| IGMP snooping | NETGEAR `1.3.6.1.4.1.4526.10.1.2.8` (places from the published NETGEAR MIBs): `.6.1.1.2` global, `.7.1.1.7` router port per interface, `.8.1.1.1` per VLAN, `.20.1.1.1` and `.20.2.1.2` querier; protocol 2 of the same tables is MLD; learnt groups from Q-BRIDGE `dot1qTpGroupEgressPorts` (capped at 4000), standard `dot1qForwardAllPorts`. Router ports learnt from queries have no NETGEAR table. Not yet checked live |
| Traps (received) | `linkDown`, `linkUp` (`ifIndex`, `ifAdminStatus`), `pethPsePortOnOffNotification` (`pethPsePortDetectionStatus`); `snmpEngineID` is read for the keys. Other traps only cause a poll |
| Load and event log | NETGEAR `1.3.6.1.4.1.4526.10.1.1.4` `.1`, `.2` (memory), `.12` (CPU, 60 s); trap log `.10.1.1.2.4.1` `.2`, `.3` (read when opened) |
| Health | NETGEAR box services `1.3.6.1.4.1.4526.10.43.1`: fans, power supplies, temperature, SFP diagnostics (codes as in NETGEAR-BOXSERVICES-PRIVATE-MIB) |

## Tests

```bash
venv/bin/pip install -r requirements-dev.txt
venv/bin/python -m unittest -v
```

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

Apache License 2.0, see [LICENSE](LICENSE).
