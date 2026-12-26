# Installation (Debian / Ubuntu Server)

Version 0.3.0 beta. **Well tested on Debian 13** (guided install, systemd). **Not yet tested:** Ubuntu, pm2, `--user`, `--uninstall`, LDAP, single sign-on and mail
with a real provider. Newer functions (network scan, autodiscover, map discovery, device search, hardware health,
several sites, change history, live view, the outbound proxy and the installer's newest questions) are tested with demo data and test servers only.
All commands as an admin user with `sudo`. The app itself never runs as root.

## Update (already installed)

```bash
sudo /opt/switch-overview/install.sh
```

The installer first looks for news and writes nothing while it does (the backup comes after). It compares the
installed release with the available ones and lists the newer ones, stable releases first (a release without
`-alpha`/`-beta`/`-rc`). **Enter takes the recommendation**: the newest stable release if it is newer; as long as
no stable release exists, the newest pre-release; if you run the newest stable release already, staying (`0`). `d`
is the development version (commits after the last release, not a release): never recommended. A number picks
another one, `0` stays (use that when you run it only to apply a config change). If there is nothing newer, it
asks whether to run the installation checks anyway; **Enter stops**. It only goes forward. Without questions:
`install.sh --version TAG` (a release tag, e.g. `v0.3.0-beta`).

Coming from 0.1.2 or earlier, once: `sudo git -C /opt/switch-overview pull`, then the installer.

**The project moved to `andy-d-70/av-switch-management`** (2026-12-18, renamed 2026-12-20; newer installations follow by themselves). An older installer cannot find the new address by
itself: it asks the old one, which only holds a link. Installed before that? Once, by hand:

```bash
sudo git -C /opt/switch-overview remote set-url origin https://github.com/andy-d-70/av-switch-management.git
sudo git -C /opt/switch-overview fetch --force --tags origin
sudo git -C /opt/switch-overview reset --hard v0.3.0-beta
sudo /opt/switch-overview/install.sh
```

`reset --hard` replaces the program files and drops changes made to them by hand (check first with
`sudo git -C /opt/switch-overview status --short`). Configuration, users and data stay. The history was rewritten,
so the installer cannot do this step itself. Running the development version? Use `origin/main` instead of
`v0.3.0-beta`. Otherwise `d` in the installer takes the development version.

Installed before 2026-12-17? The project's history was rewritten that day, and the installer of those versions
cannot move to a newer release by itself. Once (needs unchanged files in `/opt/switch-overview`; data and settings are not touched):

```bash
sudo git -C /opt/switch-overview fetch --force --tags origin && sudo git -C /opt/switch-overview reset --hard v0.3.0-beta && sudo /opt/switch-overview/install.sh
```

**`sudo /opt/switch-overview/install.sh` updates all prerequisites** (the Debian packages listed
under *Software* and the Python libraries) **and asks about the latest features** that are not
set up yet. Each question comes once; answer it, or skip it and use `--setup NAME` later.

That is usually all. The installer keeps config, users and data, repairs common mistakes in
the config (asking first), asks once about what is not set up yet (reverse proxy on another
host, outbound proxy, discovery networks, LDAP, single sign-on), restarts and checks that the app answers.

Administrators can click the version number (top left) to look for a newer release. Only
then does the server contact `api.github.com`; nothing is installed by itself.
*GitHub could not be reached:* the server needs HTTPS to `api.github.com`, directly or through a
proxy (`install.sh --setup proxy`). The reason is in `app.log` (`update check failed`).

## Before you start

**Server:** Debian 13 (tested); Debian 12 or Ubuntu Server 24.04+ should work (untested). Python 3.11+, NTP on. **Size:** small; a modest VM is enough.

**Network:** server -> switches UDP 161 (and TCP 4443 if you use the API user); clients -> server TCP 8443; during install and
update, internet access to the package mirrors, github.com and PyPI, directly or through an
HTTP proxy (see *Behind an outbound proxy*).

**Software:**

| Package | Needed for | Installed by |
|---|---|---|
| `sudo`, `git` | running this guide, getting the code | you |
| `python3`, `python3-venv` | the app | `install.sh` |
| `apache2-utils` | `htpasswd` (web users) | `install.sh` |
| `openssl` | built-in HTTPS | `install.sh` |
| `logrotate` | rotating the log files | `install.sh` |
| `ieee-data` | device vendor names in the device search | `install.sh` |
| Python libraries (`requirements.txt`) | the app | `install.sh` (pip, into `venv/`) |
| `snmp` | optional: `snmpwalk` for troubleshooting | you |
| `nodejs`, `npm`, `pm2` | only with pm2 | `install.sh`, after asking |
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
| Web users | user name and password (new ones: at least 14 characters) | `htpasswd` |
| Switch list | per switch: site, display name, management IP | `config.yaml` |
| SNMP v2c | read-only community | `config.yaml` |
| or SNMPv3 | user, auth protocol + key, privacy protocol + key (keys: 8+ characters) | `config.yaml` |
| Switch admin login | to enable SNMP on each switch; the app does not need it | switch web UI |
| Allowed clients | IPs or networks that may open the web UI | `web.allowed_clients` |
| Switch networks | for discovery and scans, e.g. the management network | `discovery.networks` |
| Outbound proxy (if any) | `http://host:port`, user and password | asked by the installer |
| Server name / IP | for the certificate | `web.tls.hostnames` |
| Own certificate (optional) | certificate and key file | `web.tls` |
| LDAP / AD (optional) | server URL, bind account + password, user search base, group | `auth.ldap` |

The repository is public: no GitHub account is needed.

### Behind an outbound proxy

The installer asks for it first and uses it for packages and releases; the app uses it for the
update check, single sign-on and Microsoft 365 mail (not for SNMP, LDAP or SMTP, which connect
directly). It is stored in `/etc/switch-overview/proxy.env` (root only). Only the steps before
the installer need it by hand:

```bash
export http_proxy=http://proxy.example.org:3128 https_proxy=http://proxy.example.org:3128
sudo -E apt update && sudo -E apt install -y git
sudo -E git clone https://github.com/andy-d-70/av-switch-management.git /opt/switch-overview
```

## 1. Install

```bash
sudo apt update && sudo apt install -y git
sudo git clone https://github.com/andy-d-70/av-switch-management.git /opt/switch-overview     # must be this path
sudo /opt/switch-overview/install.sh
```

The installer asks for what is missing and ends with a **running, checked** web
server (`RUNNING ...`), or with an error that says why (`NOT RUNNING: ...`):

1. outbound HTTP proxy, if the server needs one for the internet
2. systemd (recommended) or pm2; a missing pm2 can be installed for you
3. name of the web page; first switch (site, name, IP) or none; SNMP v2c community or SNMPv3
   user and keys; poll interval; the networks your switches are in (needed to find switches)
4. web access: built-in HTTPS on 8443 (self-signed or your certificate), a reverse proxy on
   this server or on another host; allowed clients
5. first web user and password, and who is administrator; days to keep logs
6. optional: LDAP / Active Directory, single sign-on

It installs the packages, **creates a system user and a group** (see below), writes
`/etc/switch-overview/config.yaml`, tests the switch, starts the app and enables it
at boot. A switch that does not answer gives a warning only.

Options: `--systemd` or `--pm2`, `--user NAME`, `--non-interactive` (asks nothing;
needs an existing config).

**Change settings later** (only that line of the config changes, comments stay, a backup is
kept; backups contain the SNMP credentials):

```bash
sudo /opt/switch-overview/install.sh --setup web         # allowed clients, proxy, certificate names
sudo /opt/switch-overview/install.sh --setup snmp        # default SNMP settings
sudo /opt/switch-overview/install.sh --setup discovery   # networks for finding switches
sudo /opt/switch-overview/install.sh --setup proxy       # outbound HTTP proxy
sudo /opt/switch-overview/install.sh --setup ldap        # LDAP / Active Directory
```

Also `--setup sso`, `--setup logs` and `--setup backup`. Users, mail, VLAN colours, sites and
switches are managed in the web page; login lockout, login networks per user and open
sessions on the **Security** page (administrators).

### Service account

By default `install.sh` creates the system user **and** group `switchoverview`
(no password, no login shell). The app runs as this user, never as root.

| Path | Owner : group, mode | The app can |
|---|---|---|
| `/opt/switch-overview` | whoever cloned it (use `sudo`: root) | read |
| `/etc/switch-overview/` | root : service group, 750 | read |
| `config.yaml`, `htpasswd` | root : service group, 640 | read |
| `proxy.env` (only with a proxy) | root, 600 | not read; systemd passes it on |
| `/var/lib/switch-overview/` | service user, 700 | read and write |

To use an **existing user** instead (its primary group is used, nothing is created):

```bash
sudo /opt/switch-overview/install.sh --user NAME      # may be combined with --pm2
```

A dedicated account is safer: the chosen user and every member of its group can read
the SNMP credentials, and a compromised app gets that user's rights. Do not use an
admin account. Then replace `switchoverview` in the commands of this guide with your
user (`-u`) or group (`root:...`). Later runs of `install.sh` keep the user.

Changing the user of an existing install:

```bash
sudo systemctl disable --now switch-overview
sudo chown -R NAME: /var/lib/switch-overview
sudo chgrp "$(id -gn NAME)" /etc/switch-overview/config.yaml /etc/switch-overview/htpasswd
sudo /opt/switch-overview/install.sh --user NAME
sudo systemctl start switch-overview
```

(With pm2, first remove its process and startup unit: `p delete switch-overview`,
`p save --force`, `sudo pm2 unstartup systemd -u OLDUSER --hp /var/lib/switch-overview`.)

## Settings: web UI or config.yaml

At the first start the app copies the file's settings into its database. From then on:

- **In `config.yaml`** (restart after a change): `web`, `database`, `admins`, `auth.htpasswd`,
  `auth.admin_allowed_ips`, `backup.password_file`.
- **On the Settings page** (counts at once): everything else, including sites and switches, SNMP,
  discovery, one-time passwords, password rules, LDAP, single sign-on, backup schedule and
  destinations, who is alerted.
- `install.sh --setup snmp|discovery|ldap|sso|backup` writes the file and takes the answer over.
- Locked out, or a setting broke it (`so` as in section 3): `so settings reset` goes back to the
  file, `so settings show` prints what counts (no secrets). Then restart the service.

Where the text below says to add one of these keys to `config.yaml` of a running install, use the
Settings page, or edit the file and run `so settings import KEY`.

**Alerts** (Admin > Alerting, "Who is alerted"): mail needs Mail set up; Teams needs a webhook from the
Power Automate template "Post to a channel when a webhook request is received".

## 2. Add switches and users

```bash
# more sites and switches: Settings page of the web UI (Admin menu)
sudo /opt/switch-overview/install.sh           # checks the config, restarts, verifies

sudo htpasswd -B -C 12 /etc/switch-overview/htpasswd USERNAME     # add / change a web user
sudo ls -l /etc/switch-overview                # sudo needed to look inside
```

New passwords need **at least 14 characters** (Settings: 12 or more, and an expiry). The installer, the web UI and the `passwd`
command check this; the `htpasswd` tool does not, so keep to it yourself. Existing passwords
keep working. Changing a password ends that user's sessions.

**One-time passwords** (`auth.otp`, default `required`): password users count down 5 logins without one, then set it
up at login with any authenticator app; SSO users use the provider's. Lost phone: an administrator clicks
"Reset OTP" in Users, or on the server `so otp-reset USERNAME [--source local|htpasswd|ldap]` (see `so()` below).
To skip OTP for a service account or a user with an external token, click **Exempt OTP** in Users (the toggle
is per user; the site-wide `auth.otp` setting is unchanged).
Back up `/var/lib/switch-overview/otp.key` together with `data.db`: without it the stored secrets are useless.

## 3. Test switches

```bash
cd /opt/switch-overview
so() { sudo -u switchoverview venv/bin/python -m switch_overview --config /etc/switch-overview/config.yaml "$@"; }
so check-config
so poll
so show SWITCH_ID
so diag SWITCH_ID      # LLDP numbering and spanning tree facts, safe to pass on
```

Or interactive, several switches into one file (numbers only; it checks for addresses and names):

```bash
sudo tools/diag.sh
```

## 4. Status and logs

| Log | Contains | Kept |
|---|---|---|
| `/var/log/switch-overview/app.log` | logins, changes, failed polls, web requests (without query strings) | daily files, 14 days (asked at install) |
| `/var/log/switch-overview-install.log` | output of every `install.sh` run, no typed secrets | monthly, 6 files |

Both are read with `sudo`. The app's lines also go to the journal (pm2: its own logs).
Change how long: `sudo /opt/switch-overview/install.sh --setup logs` (rotation:
`/etc/logrotate.d/switch-overview`).

**systemd:**

```bash
sudo systemctl status switch-overview          # logs: journalctl -u switch-overview -f
sudo systemctl restart switch-overview
```

**pm2** (runs as `switchoverview`, never as root):

```bash
cd /opt/switch-overview
p() { sudo -u switchoverview env HOME=/var/lib/switch-overview PM2_HOME=/var/lib/switch-overview/.pm2 pm2 "$@"; }
p status                                       # logs: p logs switch-overview
p restart switch-overview
```

pm2 does not rotate logs by itself (`p install pm2-logrotate`), and the sandboxing of
the systemd service does not apply.

**Map:** switches are arranged in tiers (core on top); choosing a site puts it in front and the
rest behind. A click opens a switch in a window over the map. **Arrow keys:** one switch in the
centre, **← →** choose a link (port order), **↑** go there, **↓** back, **Enter** look, **Esc** leave.
"Tidy up" returns to the default arrangement on screen; "Reset" (administrators) removes the saved view.

**Several sites:** ☰ on a switch → **Also show in** (administrators). Users of those sites see it
(⇄ mark); disabling, moving and discovery stay with its home site.

**Core and health:** switches with an RSTP bridge priority below 32768 are the core (0 primary,
8192 secondary); without, it is guessed from the links. A site's map shows the core and the way to
it (**Show core**). ⚠ marks a fan, power supply or temperature problem; SFP values are in the port details.
**Which switch?** Click the heartbeat line. Who may disable a switch may **Acknowledge** a harmless
message; it stays quiet until it changes or comes back.

**Subsites** (administrators): "New site" on the Sites page, then "New subsite" or "Move under"
in a site's ☰. One level. Access given for a site includes its subsites.

**Server status** (administrators): *Admin* in the top bar, or click the heartbeat line. Polling,
host, database and log size, logins, certificate date, and a week of CPU, memory and
polling history (one figure every 5 minutes). Nothing is sent anywhere. The line turns **amber**
below 10 % free disk or memory, when a polling round needs over 80 % of the interval, or when the
certificate has under 30 days left. Failed logins and errors are counted since the last start.
*Admin > Network* has what concerns the switches: warnings, spanning tree, IGMP, polling per switch.

## 5. Access and HTTPS

`web.allowed_clients` is empty by default: **nobody** can open the web interface
until you add the client IPs or networks, e.g. `allowed_clients: [192.0.2.0/24]`.
The installer's last check asks from the server itself and so shows `HTTP 403: expected`: the
service runs, and `127.0.0.1` is not on the list (add it only if you want local `curl` checks;
the answer is then 200).

The built-in HTTPS speaks **TLS 1.3 only**. Behind a reverse proxy, the proxy decides what
browsers may use: set TLS 1.3 there too.

**Behind a reverse proxy:** put its IP in `web.trusted_proxies` (otherwise every user looks
like the proxy: allowlist and login blocking no longer work per user), let it pass the `Host`
header unchanged (or send the browser's name in `X-Forwarded-Host`, as Caddy does) and send
`X-Forwarded-For` (Caddy does; nginx: `proxy_set_header Host $host;` and
`proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`), and use its address as base URL
for mail and as SSO redirect URI.

**Proxy answers 502:** on the app server, `sudo ss -ltnp | grep -E '8080|8443'` must show the
service on an address the proxy can reach (`127.0.0.1` only works for a proxy on the same
host; no line: not installed or not running, see section 4). With built-in HTTPS the proxy
must speak `https` and TLS 1.3 to it (nginx: `proxy_pass https://...;` and
`proxy_ssl_protocols TLSv1.3;`) - with `tls.mode: "off"` plain `http`.

Hardening checklist for Caddy (allowlist, timeouts, limits, logs): [docs/CADDY-HARDENING.md](docs/CADDY-HARDENING.md).

Choose one HTTPS variant (users may also use both, see C):

**A) Caddy in front** (config: `listen: 127.0.0.1`, `tls.mode: "off"`). Add to
`/etc/caddy/Caddyfile`, then `sudo systemctl reload caddy`:

```
switches.example.org {
    tls {
        protocols tls1.3
    }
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
    tls {
        protocols tls1.3
    }
    reverse_proxy https://192.0.2.10:8443 {
        transport http {
            tls_trust_pool file /etc/caddy/switch-overview.pem   # before 2.8: tls_trusted_ca_certs FILE
            tls_server_name 192.0.2.10   # a name/IP from web.tls.hostnames
        }
    }
}
```

"cross-origin request refused" at login: the app got neither the browser's name as `Host` nor,
from an address in `trusted_proxies`, as `X-Forwarded-Host`.

The self-signed certificate is renewed after about two years, or when `hostnames` change:
copy it to the proxy again then.

Firewall: only the clients and the proxy need TCP 8443.

## Administrator and users

**Automatic logout** after 30 minutes without activity (`auth.idle_minutes`, `0` = never).
For a wall display add its user to `auth.idle_exempt: [name]`; the login still ends after
`auth.session_hours` (12). After updating from 0.1.3 or earlier everybody logs in once again.

**Viewers see only the sites selected for them** (Users page, *Edit*) - none until then, also
after an update from an earlier version. Administrators see everything. On the map they also see the
core and aggregate switches that join their switches, as dashed boxes with name and links only.

**Roles** (Users page): viewers only look. A role adds rights - *disable and enable switches*,
*discover, add and move switches*, *set VLAN colours* - and is assigned to a user or to a
directory group for chosen sites, which they then also see. LDAP groups: enter the full DN;
only direct memberships count and `auth.ldap.user_base` is needed. `color_editors` and
`discovery.users` in the config still work, on the sites the user sees. Discovery needs
`discovery.networks` in any case.

**Colour tags** (Settings page, administrators): coloured dots on sites and switches, for example *Core* red.
A user or an LDAP/SSO group given a tag sees what carries it, in addition to their sites, to look only.
Everybody can filter the Sites page by tag.

**Disable a switch** that is offline on purpose (☰ on its tile or page): it is not polled
until enabled again, shown greyed, and its ports are left out of VLAN list and search.

**Remove what `config.yaml` lists** (administrators): *Remove from overview* in the ☰ of a
switch, *Remove site from overview* in the ☰ of a site. The file stays as it is; the switch is
not polled, its port data is deleted, and *Restore* under *Removed* (bottom of the Sites page)
brings it back. Its SNMP settings stay in use for switches added with them.

`install.sh` asks which web user is administrator and writes `admins: ["name"]` to
`config.yaml`. An administrator can:

- **Users** (*Admin* in the top bar): add and delete users, reset passwords, set the role
  *admin* or *viewer*. These users are stored in the database. Users in the `htpasswd`
  file stay there (your way in if the database is lost); LDAP users only get a role.
- **Arrange** (Sites page): drag sites and switches into order, for all users.
- **Sort sites** (left pane, administrators): the ⇅ button, then drag or "Sort by floor" and save; same
  order as Arrange. A site's optional floor label ("Rename site" in its ☰) is shown in front of its name.
- Import VLAN colours and use discovery (see below; discovery still needs `networks`).
- **Mail** (Settings page): lets users created here reset a forgotten password by mail, via
  SMTP or Microsoft 365: [docs/MAIL.md](docs/MAIL.md).
- **Login page** (bottom of the Settings page): own heading and subtitle. Everybody who may
  connect sees them before logging in; the heading also replaces the title in the top bar.

**Map** (top bar): switches and their links, from LLDP, for all sites or any selection. *Snapshot* copies
or downloads a part of it (copying needs HTTPS). Highlight a
VLAN, show end devices, link speeds or ⚠ VLAN mismatches (off by default), drag switches or whole sites (by the frame) to arrange;
drag outside the sites, or with Shift, to move the map. *Save view* keeps your own view of a map.
Dashed links are blocked by spanning tree; they are left out of the VLAN highlight.

With discovery rights, discovered switches that are not added appear on the map as dashed
boxes. The **☰ in a box** centres the map there, discovers from it, looks at or adds it.
*Centre on* with **hops** 0-5 shows only what is that near; **+** also offers to ask the
neighbours at that distance that are not known yet. *Discover neighbours* does this for
everything shown. Devices not added are read once for this; their data is kept in memory for
30 minutes at most.

Map, VLANs and search show a viewer only their sites; neighbors pointing to other sites are
removed. VLAN colours and types set for all sites are seen by everybody (numbers and types,
no names); those of a site only by users who see it.
Users created in the UI can change their own password there.
Changes by administrators are not confirmed with a password: close the **lock** in the top bar
(one-time password or password) to stop all configuration changes, and log out when leaving.

## Single sign-on (optional)

**Microsoft Entra ID: [docs/ENTRA-ID.md](docs/ENTRA-ID.md)** (portal steps, rights,
troubleshooting). Short: register an app with the redirect URI
`https://<server>:8443/api/sso/callback`, then run

```bash
sudo /opt/switch-overview/install.sh --setup sso
```

Local and LDAP logins keep working; keep one local administrator. Other OpenID Connect
providers work the same way: give the issuer URL instead of a tenant ID.

## VLANs

**VLANs** (top bar) lists every VLAN with the sites it is on; pick all, one or several sites.
Click a VLAN (or type `vlan 17` in the search box) for every port with it; filter by untagged,
tagged, trunks, link or text. From the stored poll data. Administrators set a VLAN's colour in the list.
The *Trace VLAN* box in the top bar opens a VLAN by number; *Map* in the View switch shows it highlighted on the map of all sites.

**Switch page:** *Connected devices* lists LLDP neighbours and the client devices seen on its ports
(`client_search_days`, see below). A search hit points at its port with an arrow.
*Handout* downloads a one-page sheet (PDF by default, paper size and format set by administrators under Settings > Appearance > General options; everybody can choose differently next to the button). *Live* reads the
switch again every 10-60 s (at most every `live_min_seconds`). *Changes* lists what differed from
the poll before (90 days).

The service is limited to 1 GB of memory and two CPU cores (`deploy/switch-overview.service`).

## Finding things

- The list on the left: click a site to jump to it, a switch to open it; the arrow folds it.
- Double-click the logo (top left) to fold all sites again.
- **Find a device** (top bar, or press `/`): switch, neighbour name, IP or MAC address, vendor
  or port description. Enter opens the switch with that port selected.
- **IP addresses** of client devices come from ARP tables. If your gateways are not switches of
  the overview, add them under **Users → Device search** (inside `discovery.networks`, SNMP read
  access). Dante and other unrouted VLANs often have none: those are found by MAC and vendor.
- **Privacy:** seen addresses are kept `client_search_days` (7; `0` switches it off) and shown
  only to users who see that switch. Check your organisation's rules.
- **DNS names** are looked up with the server's resolver. Missing ones are retried at every
  start, or use *Look up DNS again* in a ☰ menu. Check on the server: `getent hosts <ip>`.
- **Discovered switches:** filter, sort by any column, tick several and use the ☰ above the
  list to add, move or remove them together.

## Get the VLAN colours from a switch

VLAN colours cannot be read by SNMP; they come from the switch's configuration download.
Importing needs an administrator, or a user in `color_editors` (for their own sites only).
Choose *All sites* (administrators) or one site; a site's colours win over those for all
sites, which win over `config.yaml`. Map and VLAN list across all sites use the latter.

1. Log in to the switch's AV UI.
2. Go to *Maintenance* and select *Download Configuration*.
3. The file also contains user data. Before copying it anywhere, keep only the VLAN lines
   (macOS / Linux terminal, `export.txt` = the downloaded file):

   ```bash
   grep -E '^!vlan:[0-9]+\{' export.txt > vlan-colors.txt
   cat vlan-colors.txt
   ```

   Each line looks like `!vlan:10{"vlanId":10,"color":"#0099DB","profileName":"Example",...}`.
   Delete the full download when you no longer need it.
4. In the app: Sites page > *Import VLAN colours* > choose where they apply and
   `vlan-colors.txt`, check the preview, *Import*.

The file is read in your browser; only VLAN IDs, colours and types (e.g. "Audio Dante")
are sent to the server. The types are shown in the VLAN list of the port details.

### Or read them over the switch's web interface (optional)

1. On the switch, create a user of the lowest level (read only).
2. In the app: *Admin > Baseline > SNMP > API user*: enter it, choose a switch, *Test*, then *Save*.
3. Colours and types are then read when an administrator presses *Refresh*; colours picked by hand stay.

The password is stored encrypted and sent only to the switches. Each switch's certificate is
remembered at the first use; after it changes, press *Forget certificates*.

## VLAN colours and neighbour discovery (optional)

Administrators have both already; only `discovery.networks` is needed. For other users,
add to `config.yaml` (web user names), then run `install.sh` again. Users who are not
administrators work only inside their own sites and cannot create sites. **Keep the square
brackets, also for a single entry**; if they are missing, `install.sh` offers to add them
(a backup `config.yaml.bak-<date>` is kept; it contains the SNMP credentials too).

```yaml
color_editors: [admin]
discovery:
  users: [admin]
  networks: [192.0.2.0/24]     # your switch management network
```

- **Colours:** see *Get the VLAN colours from a switch* above.
- **Discovery:** click a port with a neighbour > *Discover this neighbour*. This sends
  the SNMP credentials to the neighbour's reported address, so list only your switch
  management network.
- **All neighbours:** *Discover all neighbours* on a switch page asks them one after the
  other, after you confirm the list of addresses. Every listed device receives the SNMP
  credentials, not only switches.
- **By hand:** *Add switch* on the Sites page takes an IP or host name, looks up the A and
  PTR records, asks the switch (default SNMP settings, or those of a configured switch)
  and then lets you pick the site. The address must be inside `discovery.networks`; the IP
  address is stored, so a later DNS change is not followed.
- **Adding:** results are listed under *Discovered switches* on the Sites page. The *☰*
  menu adds one to any existing site or to a new one, without `config.yaml` editing, and
  moves an added switch to another site. *Remove from <site>* undoes a wrong add (the entry
  stays in the list). Switches from `config.yaml` can be moved too; `config.yaml` stays as it
  is, the new site is kept in the database (move it back to forget that).
- **Autodiscover** (administrators, button on the Sites page):
  - *Follow the neighbours:* from all switches, up to 5 hops, going on through every device
    that turns out to be a switch; at most 300 addresses per run. Keep the window open. It ends
    with why neighbours were not asked (already known, no IPv4 management address, outside
    `discovery.networks`).
  - Devices that answered but are not switches (routers, servers) are greyed and listed last.
    A switch of another make counts only if its SNMP description says "switch".
  - MikroTik RouterOS and pfSense devices count as routers: administrators add them like switches.
  - A scan may name a **new private subnet** (10.x, 172.16-31.x, 192.168.x, at most a /22): it is
    remembered, discovery may then ask devices in it, and it can be removed in the same window.
    So web administrators can widen where the SNMP credentials go. Without
    `discovery.networks` discovery stays off.
  - *Scan a network:* asks **every address** of a range inside `discovery.networks` (at most
    a /22; a /24 takes about 2 minutes), also finding switches no neighbour reports. Every
    device in the range receives the SNMP credentials; with v2c the community is readable on
    the network. It runs on the server and can be stopped. Results are listed as *network
    scan* and are visible to users who see all sites.
  - **Switches behind a router:** a router gives no neighbour data, so following neighbours stops
    there. Add the first switch behind it by hand (its address, the usual SNMP settings); once
    added, it reports its own neighbours and *Discover all neighbours* finds the switches behind it.

  Neither runs by itself, and nothing is added to a site without you.
- **A whole site:** ☰ next to its name > *Discover all neighbours of this site*. It lists what
  it would ask and waits for your yes. One hop; add what you find and run it again.
- **Looking without adding:** *Look at it* (☰ in the list, or after *Add switch*) reads the
  switch once and shows its page. Nothing is saved or polled.
- **Moving:** the ☰ on a switch tile (Sites page) or next to its name on its own page.
  *Added ones last* above the discovered list greys out switches that already have a site.
- **Adding several:** from the ☰ above the list, on a ticked row or on a site name, a dialog
  asks for each new switch's name and shows what worked.
- **Sites:** the ☰ next to a site name renames it, adds several discovered switches at once,
  or deletes it (their added switches stay in the list; for a site of `config.yaml` see
  *Remove what `config.yaml` lists* above). Added switches are kept
  in the database, use the SNMP settings of the switch that saw them, and become inactive
  if that switch leaves `config.yaml` or the address leaves `discovery.networks`.

## Switches

On each switch enable SNMP **read-only** access for the server's IP
(web UI: *System > SNMP*): a v2c community, or better an SNMPv3 user with
authentication and encryption (e.g. SHA + AES). Enter the same values in the config.
SNMP v2c sends the community unencrypted with every read: use it only on a trusted management network, with a
community that is read-only and used nowhere else. Otherwise use SNMPv3.

### Restart PoE, Locate, Dark mode (optional, off by default)

Needs an SNMPv3 read/write user of its own on the switch: [docs/POE.md](docs/POE.md).

### Patching ports (optional, off by default)

Same write user as above: [docs/PATCHING.md](docs/PATCHING.md).

### SNMP traps (optional)

Switch and app settings, test and fault finding: [docs/TRAPS.md](docs/TRAPS.md). In short:
*Admin > Alerting > SNMP traps* in the app, then an SNMPv3 user and a trap receiver on each switch.

- Firewall on the server, if one is active: `sudo ufw allow from <switch network> to any port 162 proto udp`
- The switches must reach the server directly (no NAT: traps are accepted only from their addresses).
- With pm2 the app may not open port 162: choose a port from 1024 on the card and set the same on the
  switch (CLI `snmp-server v3-host ... udpport N`, not yet tried).

## Routers and firewalls (MikroTik, pfSense)

On the map they stand in a row above the cores (tick box **Routers**). A cable is drawn when a switch
hears the device by LLDP and recognises it: by its address or MAC address on any interface, or by a
name no other device has. With VRRP or CARP, add each real address, not the shared one. Add the device
like a switch (*Add switch*), or under `routers:` in `config.yaml`. SNMP is read only; use your own community.

**MikroTik:** *IP > SNMP* enabled, community limited to this server. Discovery: put only the physical ports
to the switches (also the standby ones) into their own interface list, so the router introduces itself with
those ports and not only with its VLAN and VRRP interfaces. Replace the port names with yours:

```
/interface list add name=switch-links
/interface list member add list=switch-links interface=sfp-sfpplus1
/interface list member add list=switch-links interface=sfp-sfpplus2
/ip neighbor discovery-settings set discover-interface-list=switch-links
```

Discovery (also the one WinBox uses) then works on these ports only; add others you still need to the list.

**pfSense** (menu names may differ by version; not yet tested with this app):

1. *Services > SNMP*: enable, set **Read Community String** (not `public`), port 161, module **MibII**
   on, *Bind Interfaces* = the management side only.
2. *Firewall > Rules* on that interface: allow UDP 161 from this server to *This Firewall*.
3. *System > Package Manager*: install **lldpd**; then enable it (*Services > LLDP*) on the interfaces
   to the switches.
4. Check from this server: `snmpwalk -v2c -c COMMUNITY FIREWALL-IP 1.3.6.1.2.1.1.1.0` must answer
   with a text containing `pfSense`.

pfSense speaks SNMP v1/v2c only (built-in service), so keep it on the management network.

## Securing the server

The app protects against network users and other accounts. Whoever has `root`, `sudo` or the
service account can read everything, so:

- Give `root` / `sudo` on this machine to as few people as possible; keep the system updated.
- **What is encrypted:** in the database the web UI's settings (SNMP, LDAP and single sign-on
  secrets), mail password / client secret, Teams webhook and one-time password secrets. The key,
  `otp.key`, lies next to the database: this helps if `data.db` alone leaks, not if the folder does.
- **What is not:** switches, IP and MAC addresses, user names, journal, Intercom messages.
  `config.yaml` keeps the SNMP secrets it started with. Passwords are stored as bcrypt hashes.
- If the hardware could be stolen, use disk encryption.
- Use a mail account made only for this app.
- The journal can be altered by whoever can write the database: send it to a syslog server too
  (`--setup logs`; TLS, or it travels unencrypted).
- Backups: copy them to another machine and keep the backup password in a password manager. The
  server holds that password for scheduled backups, so its `root` can open them.
- Every update checks owner and mode of the secret files and **warns** with the command to fix it.
  It changes nothing there itself; later steps reset the folders and the user file.

## Backups

**Every update makes a backup first** (`/opt/switch-overview/backups/backup-DATE-TIME-pre-upgrade.tar.gz.enc`,
the last 10 are kept). If it fails, nothing is changed and the update stops.

```bash
sudo /opt/switch-overview/install.sh --setup backup            # password, keys, first schedule
sudo /opt/switch-overview/install.sh --restore FILE            # asks before it replaces anything; new server: below
sudo -u switchoverview /opt/switch-overview/venv/bin/python -m switch_overview \
  --config /etc/switch-overview/config.yaml backup verify FILE   # also: run, list
```

- The file holds database, config (SNMP secrets), OTP key and users, encrypted with **your
  password** (at least 14 characters). **Without the password no backup can be opened**: keep
  it in your password manager too. It is stored in `/etc/switch-overview/backup_password`.
- Schedule and destinations: Settings page. The password, SSH keys and SMB credentials stay on the
  server (`--setup backup`). The systemd timer `switch-overview-backup.timer` wakes every 15
  minutes; scheduled backups are opened and checked before they are copied. Result: Security page, Status heartbeat, Journal.
- *Backup now* (same card) makes one at once, to the saved destinations. A "local folder" left empty gets
  `/opt/switch-overview/backups`. After an update to this version run the installer once: it adds `switch-overview-backup.path`.
- Destinations, one or more: local folder; **NFS** (mount it in `/etc/fstab` first; a missing
  mount is an error, never the local disk); **scp** (the installer makes an SSH key on request
  and shows the host key to confirm); **SMB** (install `smbclient` yourself).
- *Admin > Security* (administrators, own password): download the backups that lie on this server, or
  upload one; it is checked and the page shows the restore command to run. The uploaded file is
  deleted after a successful restore, or with *Delete upload*. *Delete* removes one backup, *Delete all
  but the newest* the others; only in folders on this server, never on NFS, scp or SMB.
- The restore keeps the replaced files as `*.pre-restore-DATE`.
- **New server:** copy the backup there (`scp`), clone as for a new installation and run
  `sudo ./install.sh`; answer *Restore from a backup* with `y` (or `sudo ./install.sh --restore FILE`).
  It asks the backup password and skips the setup the backup answers. Not in a backup: your own
  TLS certificate, the SSH key and SMB credentials for backups, firewall rules. New server name or
  address: `--setup web`.

## Uninstall

```bash
sudo /opt/switch-overview/install.sh --uninstall           # asks before each deletion
sudo /opt/switch-overview/install.sh --uninstall --purge   # deletes everything, no questions
```

The service is always removed. Config, users and database, the `switchoverview`
account and the app folder are only deleted if you answer `y` (or use `--purge`).
An account given with `--user` is never deleted; neither is an app folder with local
changes or backups in `backups/`. Packages (and pm2) and firewall rules stay. To keep your settings:
`sudo cp /etc/switch-overview/config.yaml ~/` first (it contains SNMP secrets).

## Remove a web user

```bash
sudo htpasswd -D /etc/switch-overview/htpasswd USERNAME   # sessions end at once
```
