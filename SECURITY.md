# Security policy

## Reporting a vulnerability

Please **do not open a public issue**. Use GitHub's private reporting instead:
[Security > Report a vulnerability](https://github.com/andy-d-70/av-switch-management/security/advisories/new).

Describe what you did, what happened and what you expected. Do not include real
passwords, SNMP communities, IP addresses or names; use placeholders.

This is a spare-time project in beta: reports are handled as soon as possible, without
a guaranteed response time.

## Supported versions

Only the latest release gets fixes.

## What the app is meant to protect

- It reads switches over SNMP. The only writes, off by default: PoE off and on at ports, the LED modes of a switch,
  the untagged VLAN of an access port, a port's description and its enabled/disabled state (never disabling an uplink),
  the cable test, the fan mode (never off), the baseline settings an
  administrator ticks for correction (allowed per switch on its own), and "save the configuration". Administrators only, switched on per switch,
  SNMPv3 with encryption and a write user of its own (docs/POE.md, docs/PATCHING.md).
- Optional SNMP traps (off by default): the one port open to the network besides the web UI. Only SNMPv3 with
  authentication and encryption, only from the addresses of configured switches (optionally narrowed to
  listed networks), rate limited.
- A login is required; viewers see only the sites selected for them.
- SNMP credentials and other secrets stay on the server (config file, and encrypted in its database) and are
  not sent to browsers.
- Messages leave the server only where an administrator set it up: mail, and a Microsoft Teams webhook for alerts (a public address only: the server cannot be made to call an internal one).
- Logins are refused from outside the allowed networks: globally, for administrators, and per user.
- Backups cannot be opened or changed unnoticed without the operator's backup password.
- Sign-ins and changes are recorded in a journal that only administrators read. It holds user names and
  addresses, also the names typed at failed sign-ins; the optional syslog export sends them on, unencrypted
  unless TLS is chosen.

Reports about any way around these are especially welcome.
