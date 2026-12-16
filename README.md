# AV Switch Management System (AVSMS)

Formerly *Switch Overview*; folders, the service and the commands keep the name `switch-overview` for now.
The interface is available in English and German.

The control desk for NETGEAR AV Line switches (M4250, M4350; M4300 partly): every site,
switch and port at hand, and which VLAN is patched where. Switches report a lost link at once
(SNMP traps), and if you allow it you can patch a port, restart a camera over PoE, or blink a
switch's LEDs to find it in the rack.

Small footprint: a modest VM is enough.

- Basic configuration in one YAML text file; in the UI admins manage users and sites,
  arrange them by drag and drop, import VLAN colours (per site or for all) and set the login
  page text
- Optional LLDP neighbour discovery on request; found switches, or ones entered by IP or
  host name, can be added to a site in the UI (restricted to listed users and networks)
- SNMP v2c or v3 (per switch, with or without auth/encryption), read-only; standard MIBs, plus one
  NETGEAR table for spanning tree
- Optional, off by default (SNMPv3 with a write user of its own, switched on per switch): administrators restart the
  device on a PoE port (M4250), and on firmware with LED control blink a switch's LEDs to find it or switch them off
  (dark mode, not yet seen on hardware): [docs/POE.md](docs/POE.md). They can also patch access ports into another
  untagged VLAN and save the switch configuration (M4250, beta): [docs/PATCHING.md](docs/PATCHING.md). Nothing else is
  written to a switch
- Optional SNMP traps (SNMPv3, encrypted): link and PoE changes at once, alerts for an uplink that stays down or a
  port that flaps, event log
- Data stored in SQLite, polled every 15 minutes and refreshed when a switch is opened
- No Docker, never runs as root
- Update check on click only (asks GitHub for the release list)
- Site list on the left; move any switch to another site from its ☰ menu; a rack label per switch (same menu)
- HTTPS via reverse proxy or built in (self-signed or own certificate)
- Topology map from LLDP, for all sites or any selection of them, with VLAN highlighting
- VLAN list and tracer: pick a VLAN and see every switch, port and trunk it is on, untagged or
  tagged, and where it is missing; filter by trunk, link or text, jump there with `vlan 17` in
  the search box or the "Trace VLAN" box in the top bar, or switch the view to "Map": all sites, the VLAN highlighted; filter by client, empty, PoE, link, description or neighbour, sort, and print the list as a PDF; administrators can pick VLAN colours there
- Devices by maker (the vendor icon): all devices of a maker in one VLAN or all, as a list, on the map and as a PDF
- Users who see only some sites get a connected map: the cores and aggregates that join their switches appear as bare nodes (name and links only)
- Several LLDP neighbours per port; ports blocked by spanning tree are marked (dashed on the map)
- Find any device as you type, by name, IP, MAC address or vendor: switch, port and VLAN
- Hardware health: temperature, fans, power supplies and SFP optics (M4350; others untested)
- A switch can be shown in several sites
- Device search by maker pattern or neighbour, saved lists, tags that follow a maker; phone-sized layout
- Colour tags (coloured dots) on sites and switches; give a user or an LDAP/SSO group a tag and they see what carries it, to look only; filter the Sites page by tag
- Notes on VLANs, and a list of VLANs per user (e.g. `1, 10-20, 100`): a viewer sees only those, enforced on the server
- Link aggregation, port error counters and the PoE budget; history of VLAN and port changes
- Live view of a switch (read again every 10 to 60 seconds)
- PoE budget, use and free power per site and in total; PoE class (0-4) of a powered device in the port details
- NetBox export (administrators, Inventory page): CSV files for NetBox's bulk import with sites, devices, VLANs, interfaces and the cables between known switches; no IP addresses, nothing is sent to NetBox
- Inventory list (administrators, Sites page): switches of all or chosen sites with IP, model, serial number, firmware, MAC, uptime, status; sortable, rows and columns can be left out; PDF handout and CSV. The same details are on every switch page for everybody who may see the switch
- Handout of a switch as a one-page PDF (A4/A3/Letter/Legal, landscape) or PNG: front panel, VLANs, port lines; cut-out of the map to
  copy or download
- Disable a switch that is offline on purpose: it is not polled and shown greyed
- Routers and firewalls (MikroTik RouterOS 7.x; pfSense prepared, untested) alongside switches in a site: shown on the Sites page and as diamond nodes in a row above the cores on the topology map (can be hidden); polled via SNMP with the same credentials as switches; their interfaces (type, link, IP and MAC address, comment; the VLAN number is guessed from the name) are shown to administrators only
- Discover all neighbours of a site, or step by step from the map: found devices are drawn
  around the switch that sees them, hop by hop
- Autodiscover on click: follow neighbours hop by hop, or scan a network range
- Look at a discovered switch without adding it; remove sites and switches of the config file
  from the overview (and restore them) without editing the file
- Heartbeat line next to the version: green, red when a switch does not answer, amber for
  hardware or server problems; click it for the list, and acknowledge single items or all
  of them. Administrators (also **Admin** in the top bar) have the Server status page (CPU,
  memory, disk, certificate and login figures with a week of history, kept locally) and the Network
  page: switch warnings, spanning tree and IGMP snooping advice, polling per switch (read only)
- Light, dark or automatic colour mode (follows the device); log file with rotation set up by the installer
- Optional password reset by mail (SMTP or Microsoft 365) for users created in the app:
  [docs/MAIL.md](docs/MAIL.md)
- Login required: local users (bcrypt), optional LDAP / Active Directory and single sign-on; one-time passwords (TOTP, any authenticator app) for password users, required by default after 5 logins, with backup codes and reset by an administrator or on the server; login lockout (N failures → X minutes, changeable on the Security page); optional admin-login IP restriction; login networks per user (e.g. "alice only from 192.0.2.0/24"); open sessions listed and ended by administrators; failed logins and current lockouts with Unlock; warning for the factory SNMP community; administrators can simulate a local user (Users page: see what that user sees, look only); comments on devices (the MAC address is the asset) and on switches, with bulk edit and hiding of rows per user, device list on the Inventory page and export of selected devices as a FreeRADIUS users file for MAC authentication; Vendors and Inventory switched on per user on the Security or Users page (off by default); a warning before unsaved changes on a page are lost
  (OpenID Connect, e.g. Microsoft Entra ID)
- Encrypted backups (AES-256-GCM, operator's password), scheduled to local, NFS, scp or SMB, each one checked
  by opening it; every update backs up first and stops if that fails; restore with `install.sh --restore`
- Users only look, and only at their sites. Admins can define roles and assign them per site
  to users or directory groups

> **Status: BETA 0.2.0. Well tested on Debian 13.** Verified on real hardware: NETGEAR M4250 (M4250-10G2XF-PoE+,
> port, VLAN and neighbor data with SNMP v2c; traps, Restart PoE and patching an access port with saving over SNMPv3)
> and an M4350. Locate and Dark mode are not yet verified on hardware. M4300-48X: model and ports checked from
> its SNMP answers; VLANs, neighbours and spanning tree not yet. Not yet
> verified: other models, polling with SNMPv3, PoE and SFP marking, LDAP, pm2, uninstall, Safari / iPad,
> spanning tree state and several neighbours per port, single sign-on (tested against a
> made-up provider only), roles, disabled switches, the installer's release choice and log
> rotation (not yet run on a real server), password reset with a real mail server, network scan,
> autodiscover, discovery from the map and the outbound proxy (demo data and test servers only).
> Device search, hardware health, the core from spanning tree priority and switches in several
> sites are new: their SNMP tables were seen on M4350 answers, the functions not yet on hardware.
> RouterOS router nodes and VLAN-group names in per-user VLAN limits: not yet tested on hardware.
> Link aggregation, error counters, PoE budget, change history, live view and the acknowledging of
> hardware messages are tested with demo and made-up data only. Seen on an M4250-8G2XF-PoE+: a
> healthy fan reporting a code NETGEAR's definition does not list (shown as normal); that model also
> lists more fans than it has. PoE class, router interface details and the NetBox export are tested
> with made-up data only (no import into a real NetBox yet). Traps: link and PoE traps of an M4250
> were captured and decoded; the alerts, log and teams are tested with local test traps only.

## Install and update

New installation: [INSTALL.md](INSTALL.md). Update of an installed one:

```bash
sudo /opt/switch-overview/install.sh     # offers newer releases, keeps settings and data, checks
```

From 0.1.2 or earlier, run `sudo git -C /opt/switch-overview pull` once before it.

## Screenshots

The map, with made-up data:

![Map of all sites](docs/screenshots/map-all.png)

| One site, the rest behind it | Walking the links with the arrow keys |
|---|---|
| ![Map of one site](docs/screenshots/map-site.png) | ![Arrow-key view](docs/screenshots/map-walk.png) |

| A switch with a trunk port selected | Inventory with comments and PoE |
|---|---|
| ![Switch page](docs/screenshots/switch-live.png) | ![Inventory page](docs/screenshots/inventory.png) |

### Design mockups

Early design drafts: the running UI has more pages and controls.

The UI is laid out for screens of 1920 px and wider. Mockups with sample data:

| Sites | Switch |
|---|---|
| ![Sites](docs/screenshots/sites.png) | ![Switch](docs/screenshots/switch.png) |

Switch view: port colour = untagged VLAN, coloured strip = tagged VLANs, faded = no link,
hatched = tagged only. Sources in [`docs/mockups/`](docs/mockups/).

## Requirements

- Debian 13 (well tested); Debian 12 and Ubuntu Server should work. Python 3.11+, `python3-venv`
- SNMP v2c or v3 read access from the server to the switches

## Demo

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
told without signing in again. Administrators can send one-way announcements, and everybody can switch
on messages about their switches. A grid on the Settings page decides who is alerted, also by mail or
to a Microsoft Teams webhook (Teams not yet tried against a real tenant). Users can report bugs and
missing features; an administrator filters them and may open a pre-filled GitHub issue with their
own account.

**SNMP traps** (Settings page, off by default): switches report link and PoE changes at once, and each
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
| PoE | `pethPsePortDetectionStatus`, `pethPsePortPowerClassifications`, `pethMainPsePower`, `pethMainPseConsumptionPower` |
| Routers and firewalls | MikroTik interface list (`1.3.6.1.4.1.14988.1.1.24.1.1`: name, comment, type); `IF-MIB` names, type, state, speed, alias; `ifMtu`, `ifPhysAddress`; `ipAdEntIfIndex`, `ipAdEntNetMask` |
| Errors, aggregation | `ifInErrors`, `ifOutErrors`, `dot3adAggPortAttachedAggID` |
| Device search | `dot1qTpFdbPort`, `dot1qVlanFdbId`, `ipNetToMediaPhysAddress`, `ipNetToPhysicalPhysAddress` (untested on gateways) |
| Neighbors | `lldpRemSysName`, `lldpRemPortDesc`, `lldpRemPortId`, `lldpRemPortIdSubtype`, `lldpRemChassisId`, `lldpRemManAddrTable` |
| Spanning tree | NETGEAR `1.3.6.1.4.1.4526.10.1.2.15`: `.11.1.1` and `.9.1.5` (port state), `.9.1.12` (path cost), `.9.1.1` and `.9.1.4` (edge port operating, configured), `.9.1.17` Root Guard, `.9.1.18` TCN Guard, `.7.1.2`, `.7.1.4`, `.7.1.6` (MSTP, RSTP, STP BPDUs received, added up), `.9.1.13` BPDU Guard, `.9.1.14` BPDU Filter, `.9.1.16` Auto Edge, `.9.1.19` Loop Guard, `.9.1.9` designated bridge (with `.10.1.3.0`, the own bridge id: inferred root port), `.10.1` (bridge priority). Decoded on an M4250 against its configuration; the places and meanings are the same in the M4250, M4350 and M4300 MIBs; not yet seen live on an M4350 |
| IGMP snooping | NETGEAR `1.3.6.1.4.1.4526.10.1.2.8` (places from the published M4250, M4350 and M4300 MIBs, identical on all three): `.6.1.1.2` global, `.7.1.1.7` router port per interface, `.8.1.1.1` per VLAN, `.20.1.1.1` and `.20.2.1.2` querier; protocol 2 of the same tables is MLD; learnt groups from Q-BRIDGE `dot1qTpGroupEgressPorts` (capped at 4000), standard `dot1qForwardAllPorts`. Router ports learnt from queries have no NETGEAR table. Not yet checked live |
| Traps (received) | `linkDown`, `linkUp` (`ifIndex`, `ifAdminStatus`), `pethPsePortOnOffNotification` (`pethPsePortDetectionStatus`), seen from an M4250; `snmpEngineID` is read for the keys. Other traps only cause a poll |
| Health | NETGEAR box services `1.3.6.1.4.1.4526.10.43.1`: fans, power supplies, temperature, SFP diagnostics (codes as in NETGEAR-BOXSERVICES-PRIVATE-MIB) |

## Tests

```bash
venv/bin/pip install -r requirements-dev.txt
venv/bin/python -m unittest -v
```

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

## License

Apache License 2.0, see [LICENSE](LICENSE).
