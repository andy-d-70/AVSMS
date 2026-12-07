# Contributing

Bug reports are very welcome, above all from switch models and firmware that are listed
as not yet verified in the [README](README.md). For code changes, please open an issue
first so we can agree on the approach.

**Never post private data** - here, in issues or in commits: SNMP communities or keys,
IP addresses, host, site or user names, serial numbers, MAC addresses or a switch
configuration export. Use placeholders (e.g. `192.0.2.10`).

## Rules for code

- Switches stay read-only: no SNMP SET.
- Treat everything a device reports as untrusted.
- No new dependency without a good reason; versions are pinned.
- The app never runs as root.

## Check your change

```bash
python3 -m venv venv
venv/bin/pip install -r requirements-dev.txt
venv/bin/python -m unittest -v
for f in switch_overview/static/*.js tools/*.js; do node --check "$f"; done
bash -n install.sh
```

Contributions are accepted under the [Apache License 2.0](LICENSE).
Security problems: see [SECURITY.md](SECURITY.md).
Behaviour: see the [Code of Conduct](CODE_OF_CONDUCT.md).
