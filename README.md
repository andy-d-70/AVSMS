# Switch Overview

Read-only web overview of NETGEAR AV line switches (M4250, M4350):
which port is patched to which VLAN (untagged and tagged), grouped into sites.

- Configuration in one YAML text file; nothing is configured in the UI
- SNMP v2c, read-only, standard MIBs only (IF-MIB, Q-BRIDGE-MIB, LLDP-MIB)
- Data stored in SQLite, polled every 15 minutes and refreshed when a switch is opened
- No Docker, never runs as root

> Status: early development. Backend (config, SNMP polling, storage) works;
> web UI and login are in progress.

## Requirements

- Linux (developed for Ubuntu Server), Python 3.11+, `python3-venv`
- SNMP v2c read access from the server to the switches

## Quick start with demo data

```bash
python3 -m venv venv
venv/bin/pip install -r requirements.txt
venv/bin/python -m switch_overview --config config.demo.yaml check-config
venv/bin/python -m switch_overview --config config.demo.yaml poll
venv/bin/python -m switch_overview --config config.demo.yaml show stage-left
```

Run these as a normal user; the app refuses to run as root.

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
| Neighbors | `lldpRemSysName`, `lldpRemPortDesc`, `lldpRemPortId` |

## Tests

```bash
venv/bin/python -m unittest -v
```

## License

Apache License 2.0, see [LICENSE](LICENSE).
