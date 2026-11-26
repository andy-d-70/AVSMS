# Installation (Ubuntu Server)

Tested on: _not yet tested on a real install (update after first test run)_.
All commands as an admin user with `sudo`. The app itself never runs as root.

## 1. Packages and service user

```bash
sudo apt install -y git python3-venv apache2-utils openssl
sudo useradd --system --home-dir /var/lib/switch-overview --shell /usr/sbin/nologin switchoverview
```

## 2. App

```bash
sudo git clone <REPO_URL> /opt/switch-overview
sudo python3 -m venv /opt/switch-overview/venv
sudo /opt/switch-overview/venv/bin/pip install -r /opt/switch-overview/requirements.txt
```

## 3. Config, users, data directory

```bash
sudo install -d -m 750 -o root -g switchoverview /etc/switch-overview
sudo install -m 640 -o root -g switchoverview /opt/switch-overview/config.example.yaml /etc/switch-overview/config.yaml
sudo nano /etc/switch-overview/config.yaml        # sites, switches, SNMP, web.allowed_clients

sudo htpasswd -B -C 12 -c /etc/switch-overview/htpasswd USERNAME   # -c only for the first user
sudo chown root:switchoverview /etc/switch-overview/htpasswd
sudo chmod 640 /etc/switch-overview/htpasswd

sudo install -d -m 700 -o switchoverview -g switchoverview /var/lib/switch-overview
```

## 4. Test

```bash
cd /opt/switch-overview
sudo -u switchoverview venv/bin/python -m switch_overview check-config
sudo -u switchoverview venv/bin/python -m switch_overview poll
sudo -u switchoverview venv/bin/python -m switch_overview show SWITCH_ID
```

## 5. Service

```bash
sudo cp /opt/switch-overview/deploy/switch-overview.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now switch-overview
sudo systemctl status switch-overview          # logs: journalctl -u switch-overview -f
```

## 6. Access and HTTPS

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
cd /opt/switch-overview
sudo git pull
sudo venv/bin/pip install -r requirements.txt
sudo systemctl restart switch-overview
```

## Users

```bash
sudo htpasswd -B -C 12 /etc/switch-overview/htpasswd USERNAME   # add / change
sudo htpasswd -D /etc/switch-overview/htpasswd USERNAME   # remove (sessions end at once)
```
