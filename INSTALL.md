# Installation (Ubuntu Server)

Tested on: _not yet tested on a real install (update after first test run)_.
All commands as an admin user with `sudo`. The app itself never runs as root.

## 1. Packages and service user

```bash
sudo apt install -y git python3-venv apache2-utils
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
sudo nano /etc/switch-overview/config.yaml        # sites, switches, SNMP community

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

## 6. Caddy (HTTPS)

Add to `/etc/caddy/Caddyfile`, then `sudo systemctl reload caddy`:

```
switches.example.org {
    reverse_proxy 127.0.0.1:8080
}
```

## Switches

On each M4250/M4350 enable SNMP v2c with a **read-only** community, limited to the
server's IP (web UI: *System > SNMP*).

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
