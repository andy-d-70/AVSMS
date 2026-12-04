# Installation (Debian / Ubuntu Server)

Tested on: _not yet tested on a real install (update after first test run)_.
All commands as an admin user with `sudo`. The app itself never runs as root.

## Before you start

**Server:** Debian 12/13 or Ubuntu Server 24.04+ (Python 3.11 or newer), 2 vCPU, 2 GB RAM, 20 GB disk (estimate), NTP on.

**Network:** server -> switches UDP 161; clients -> server TCP 8443; during install and
update, internet access to the package mirrors, github.com and PyPI.

**Software:**

| Package | Needed for | Installed by |
|---|---|---|
| `sudo`, `git` | running this guide, getting the code | you |
| `python3`, `python3-venv` | the app | `install.sh` |
| `apache2-utils` | `htpasswd` (web users) | `install.sh` |
| `openssl` | built-in HTTPS | `install.sh` |
| Python libraries (`requirements.txt`) | the app | `install.sh` (pip, into `venv/`) |
| `snmp` | optional: `snmpwalk` for troubleshooting | you |
| `nodejs`, `npm`, `pm2` | only with `--pm2` | you |
| `caddy` | only for HTTPS variants A and C | you |

A minimal Debian often has no `sudo`. As root (`su -`):

```bash
apt update && apt install -y sudo git
usermod -aG sudo YOUR_USER                        # then log in again
```

**Credentials and details to have ready** (keep the values out of the repo):

| What | Details | Used in |
|---|---|---|
| Server admin | root or a `sudo` user | install, update |
| Web users | user name and password, you choose them | `htpasswd` |
| Switch list | per switch: site, display name, management IP | `config.yaml` |
| SNMP v2c | read-only community | `config.yaml` |
| or SNMPv3 | user, auth protocol + key, privacy protocol + key (keys: 8+ characters) | `config.yaml` |
| Switch admin login | to enable SNMP on each switch; the app does not need it | switch web UI |
| Allowed clients | IPs or networks that may open the web UI | `web.allowed_clients` |
| Server name / IP | for the certificate | `web.tls.hostnames` |
| Own certificate (optional) | certificate and key file | `web.tls` |
| LDAP / AD (optional) | server URL, bind account + password, user search base, group | `auth.ldap` |

The repository is public: no GitHub account is needed.

## 1. Install

```bash
sudo apt update && sudo apt install -y git
sudo git clone https://github.com/andy-d-70/netgear-avline-visualizer.git /opt/switch-overview     # must be this path
sudo /opt/switch-overview/install.sh              # systemd (recommended)
```

To run with **pm2** instead, install it first and pass `--pm2`:

```bash
sudo apt install -y nodejs npm
sudo npm install -g pm2
sudo /opt/switch-overview/install.sh --pm2
```

The script installs packages, creates the service user `switchoverview`, the
virtualenv and `/etc/switch-overview/config.yaml`. Without `--pm2` it also installs
the systemd service (enabled at boot, not started yet). Use only one of the two.

## 2. Configure

```bash
sudo nano /etc/switch-overview/config.yaml        # sites, switches, SNMP, web.allowed_clients

sudo htpasswd -B -C 12 -c /etc/switch-overview/htpasswd USERNAME   # -c only for the first user
sudo chown root:switchoverview /etc/switch-overview/htpasswd
sudo chmod 640 /etc/switch-overview/htpasswd
```

## 3. Test

```bash
cd /opt/switch-overview
so() { sudo -u switchoverview venv/bin/python -m switch_overview --config /etc/switch-overview/config.yaml "$@"; }
so check-config
so poll
so show SWITCH_ID
```

## 4. Start

**systemd:**

```bash
sudo systemctl start switch-overview
sudo systemctl status switch-overview          # logs: journalctl -u switch-overview -f
```

**pm2** (runs as `switchoverview`, never as root):

```bash
cd /opt/switch-overview
p() { sudo -u switchoverview env HOME=/var/lib/switch-overview PM2_HOME=/var/lib/switch-overview/.pm2 pm2 "$@"; }
p start deploy/ecosystem.config.js
p save                                         # remember for the next boot
sudo pm2 startup systemd -u switchoverview --hp /var/lib/switch-overview   # start at boot
p status                                       # logs: p logs switch-overview
```

pm2 does not rotate logs by itself (`p install pm2-logrotate`), and the sandboxing of
the systemd service does not apply. Wherever this guide says
`systemctl restart switch-overview`, use `p restart switch-overview`.

## 5. Access and HTTPS

`web.allowed_clients` is empty by default: **nobody** can open the web interface
until you add the client IPs or networks, e.g. `allowed_clients: [192.0.2.0/24]`.

Choose one HTTPS variant (users may also use both, see C):

**A) Caddy in front** (config: `listen: 127.0.0.1`, `tls.mode: "off"`). Add to
`/etc/caddy/Caddyfile`, then `sudo systemctl reload caddy`:

```
switches.example.org {
    reverse_proxy 127.0.0.1:8080
}
```

**B) Built-in HTTPS on port 8443** (config: `listen: 0.0.0.0` and)

- self-signed: `tls: {mode: self-signed, hostnames: [switches.example.org, 192.0.2.10]}`
  (created automatically in `/var/lib/switch-overview/tls/`; browsers warn once)
- own certificate: `tls: {mode: files, cert_file: ..., key_file: ...}`; the key must
  be readable by the service user:
  ```bash
  sudo chgrp switchoverview /path/to/key.pem && sudo chmod 640 /path/to/key.pem
  ```
  Restart the service after renewing the certificate.

```bash
sudo systemctl restart switch-overview
sudo ufw allow 8443/tcp          # only if ufw is active
```

Open `https://switches.example.org:8443`.

**C) Both: direct HTTPS on 8443 and a Caddy on another host.** Use B, then add the proxy's IP
to `web.trusted_proxies` (the proxy is not needed in `allowed_clients`, the real client
is checked). Copy `/var/lib/switch-overview/tls/cert.pem` to the proxy host and use:

```
switches.example.org {
    reverse_proxy https://192.0.2.10:8443 {
        transport http {
            tls_trusted_ca_certs /etc/caddy/switch-overview.pem
            tls_server_name 192.0.2.10   # a name/IP from web.tls.hostnames
        }
    }
}
```

Firewall: only the clients and the proxy need TCP 8443.

## Switches

On each M4250/M4350 enable SNMP **read-only** access for the server's IP
(web UI: *System > SNMP*): a v2c community, or better an SNMPv3 user with
authentication and encryption (e.g. SHA + AES). Enter the same values in the config.

## Update

```bash
sudo git -C /opt/switch-overview pull
sudo /opt/switch-overview/install.sh          # pm2: add --pm2. Keeps config, users, data
```

## Users

```bash
sudo htpasswd -B -C 12 /etc/switch-overview/htpasswd USERNAME   # add / change
sudo htpasswd -D /etc/switch-overview/htpasswd USERNAME   # remove (sessions end at once)
```
