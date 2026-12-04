# Switch Overview

Read-only web overview of NETGEAR AV line switches (M4250, M4350):
which port is patched to which VLAN (untagged and tagged), grouped into sites.

- Basic configuration in one YAML text file; in the UI admins manage users and sites,
  arrange them by drag and drop and import VLAN colours
- Optional LLDP neighbour discovery on request; found switches, or ones entered by IP or
  host name, can be added to a site in the UI (restricted to listed users and networks)
- SNMP v2c or v3 (per switch, with or without auth/encryption), read-only, standard MIBs only
- Data stored in SQLite, polled every 15 minutes and refreshed when a switch is opened
- No Docker, never runs as root
- Update check on click only (asks GitHub for the release list)
- Site list on the left; move any switch to another site from its ☰ menu
- HTTPS via reverse proxy or built in (self-signed or own certificate)
- Topology map from LLDP, per site or all switches, with VLAN highlighting
- VLAN list and tracer: which sites, switches and ports a VLAN is on
- Find a device by name, IP address or port description as you type
- Login required (htpasswd or UI-managed users with bcrypt, optional LDAP / Active
  Directory), roles admin and viewer; viewers see only the sites selected for them

> **Status: BETA 0.1.2.** Verified on real hardware: NETGEAR M4250 (M4250-10G2XF-PoE+,
> port, VLAN and neighbor data, SNMP v2c, server on Debian 13) and an M4350. Not yet
> verified: other models, SNMPv3, PoE and SFP marking, LDAP, pm2, uninstall, Safari / iPad.

## Screenshots (design mockups)

Early design drafts: the running UI has more pages and controls.

The UI is laid out for screens of 1920 px and wider. Mockups with sample data:

| Sites | Switch |
|---|---|
| ![Sites](docs/screenshots/sites.png) | ![Switch](docs/screenshots/switch.png) |

Switch view: port colour = untagged VLAN, coloured strip = tagged VLANs, faded = no link,
hatched = tagged only. Sources in [`docs/mockups/`](docs/mockups/).

## Requirements

- Linux (Debian / Ubuntu Server), Python 3.11+, `python3-venv`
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
| `diag SWITCH_ID` | LLDP port numbers and spanning tree columns, without addresses or names |
| `serve` | web app + background polling |
| `passwd USER [--delete] [--file PATH]` | add, change or remove a local user (bcrypt) |

## Login

A login is always required. Users come from

- an htpasswd file with **bcrypt** entries (`htpasswd -B -C 12 FILE USER` or the `passwd`
  command); other hash types are ignored. Removing a user ends their sessions.
- and/or LDAP / Active Directory (LDAPS or StartTLS only), either with a service
  account (search + bind) or direct bind, optionally limited to one group.

Sessions are stored server-side (only a hash of the token) and end after 30 minutes without
activity (`auth.idle_minutes`), at the latest after `auth.session_hours`. After 5 failed logins
per client IP or username, logins are blocked for 5 minutes.

## HTTPS

Either behind a reverse proxy such as Caddy (app on `127.0.0.1:8080`), or built in
on port 8443 with a self-signed certificate (created and renewed automatically) or
your own certificate files. TLS 1.2+ only. See [INSTALL.md](INSTALL.md).

Server installation: see [INSTALL.md](INSTALL.md).

## Configuration

See [`config.example.yaml`](config.example.yaml). Keep the real config outside the
repository (e.g. `/etc/switch-overview/config.yaml`, mode 640), it contains SNMP
communities.

## SNMP data read

| Data | MIB objects |
|---|---|
| System | `sysName`, `sysDescr`, `sysUpTime`, `sysLocation`, `entPhysicalModelName` |
| Ports | `ifName`, `ifAlias`, `ifType`, `ifAdminStatus`, `ifOperStatus`, `ifHighSpeed` |
| VLANs | `dot1qPvid`, `dot1qVlanStaticName`, `dot1qVlanCurrentEgressPorts`, `dot1qVlanCurrentUntaggedPorts` (static tables as fallback), `dot1dBasePortIfIndex` |
| PoE | `pethPsePortDetectionStatus` |
| Neighbors | `lldpRemSysName`, `lldpRemPortDesc`, `lldpRemPortId`, `lldpRemPortIdSubtype`, `lldpRemManAddrTable` |

## Tests

```bash
venv/bin/pip install -r requirements-dev.txt
venv/bin/python -m unittest -v
```

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

## License

Apache License 2.0, see [LICENSE](LICENSE).
