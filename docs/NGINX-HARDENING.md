# Hardening the installation behind nginx

Short and in order of effect. Names and addresses are examples (`192.0.2.0/24` = your admin
network, `switches.example.org` = your name, `192.0.2.10` = this server's IP).
Test every change with `nginx -t`.

## What the app already does

Security headers (CSP, `X-Frame-Options: DENY`, `nosniff`, no referrer, `Cache-Control: no-store`
for `/api/`), HSTS when it is served over HTTPS, a client allowlist, login blocking per client,
no API documentation pages, read-only towards the switches. Do not repeat CSP or X-Frame-Options
in nginx: nginx would override them and weaken the app's own policy.

nginx adds what the app cannot: who may connect at all, TLS policy, timeouts, size limits,
rate limiting, a quiet banner, and a log of its own.

## 1. Only nginx may reach the app

`/etc/switch-overview/config.yaml`:

```yaml
web:
  listen: 127.0.0.1            # nginx on the same host; otherwise the one address nginx can reach
  secure_cookies: true
  trusted_proxies: [127.0.0.1] # exactly nginx, nothing wider
  allowed_clients: [192.0.2.0/24]
tls:
  mode: "off"
```

Firewall: TCP 443 to nginx from the networks that need it; nothing else from outside,
in particular not 8080/8443 of the app.

## 2. nginx.conf additions (http block)

Add these once to the `http {}` block of `/etc/nginx/nginx.conf`:

```nginx
# quiet banner
server_tokens off;

# default body size limit (overridable per server block)
client_max_body_size 2m;

# timeouts
client_header_timeout 10s;
client_body_timeout   30s;
send_timeout          60s;
keepalive_timeout     65s;

# rate limiting: 10 requests/s per IP, burst of 20
limit_req_zone $binary_remote_addr zone=switches:10m rate=10r/s;

# structured access log (similar to Caddy's JSON log)
log_format switches_json escape=json
  '{"time":"$time_iso8601",'
  '"remote_addr":"$remote_addr",'
  '"method":"$request_method",'
  '"uri":"$request_uri",'
  '"status":$status,'
  '"body_bytes":$body_bytes_sent,'
  '"request_time":$request_time,'
  '"user_agent":"$http_user_agent"}';
```

## 3. Server block

Create `/etc/nginx/sites-available/switches` (enable with
`sudo ln -s /etc/nginx/sites-available/switches /etc/nginx/sites-enabled/`):

```nginx
# Redirect plain HTTP to HTTPS
server {
    listen 80;
    server_name switches.example.org;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl;
    server_name switches.example.org;

    # --- TLS ------------------------------------------------------------------
    ssl_certificate     /etc/ssl/certs/switches.example.org.crt;
    ssl_certificate_key /etc/ssl/private/switches.example.org.key;

    ssl_protocols       TLSv1.3;
    ssl_prefer_server_ciphers off;      # TLS 1.3 negotiates its own ciphers

    # --- IP allowlist ---------------------------------------------------------
    # Drop the connection before any HTTP is spoken
    allow 192.0.2.0/24;
    deny  all;

    # --- Headers the app does not set -----------------------------------------
    add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
    add_header Cross-Origin-Opener-Policy   "same-origin" always;
    add_header Cross-Origin-Resource-Policy "same-origin" always;

    # --- Size and rate limits --------------------------------------------------
    client_max_body_size 2m;
    limit_req zone=switches burst=20 nodelay;

    # --- Logging --------------------------------------------------------------
    access_log /var/log/nginx/switches.log switches_json;
    error_log  /var/log/nginx/switches-error.log warn;

    # --- Proxy ----------------------------------------------------------------
    location / {
        proxy_pass http://127.0.0.1:8080;

        proxy_set_header Host              $host;
        proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;

        # timeouts: a switch that does not answer is slow, not hung
        proxy_connect_timeout  3s;
        proxy_read_timeout    60s;
        proxy_send_timeout    60s;

        # do not buffer: the app uses streaming responses for the live view
        proxy_buffering off;
    }
}
```

Notes:
- `add_header … always` applies to error responses too. Without `always`, headers are
  missing on 4xx/5xx pages.
- `includeSubDomains` only if every name under your domain speaks HTTPS.
- nginx does not forward `Host` automatically; the two `proxy_set_header` lines are
  required. The app trusts these only from `trusted_proxies`.
- Leave `gzip on` out: compressing pages that carry session data buys little here and
  can interfere with streaming.

## 4. Admin pages from the management network only (optional)

Add before the `location /` block:

```nginx
# Admin API endpoints: only from the management network
location ~ ^/api/(users|options|status|journal) {
    allow 192.0.2.0/24;    # management network
    deny  all;

    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host            $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
}
```

The app still demands an admin login; this is a second lock.

## 5. fail2ban against login brute-force

```bash
sudo apt install fail2ban
```

Create `/etc/fail2ban/filter.d/switch-overview-nginx.conf`:

```ini
[Definition]
# nginx JSON log: {"time":...,"remote_addr":"1.2.3.4",...,"status":401,...}
failregex = ^\{"time":"[^"]+","remote_addr":"<HOST>"[^}]*"status":401[^}]*\}
ignoreregex =
journalmatch =
```

Create `/etc/fail2ban/jail.d/switch-overview-nginx.conf`:

```ini
[switch-overview-nginx]
enabled  = true
filter   = switch-overview-nginx
backend  = auto
logpath  = /var/log/nginx/switches.log

# ban after 10 failed logins within 5 minutes
maxretry = 10
findtime = 300
bantime  = 3600          # 1 hour; use -1 for permanent

# never ban your own management network
ignoreip = 127.0.0.1/8 192.0.2.0/24

action = iptables-multiport[name=switch-overview-nginx, port="http,https", protocol=tcp]
```

```bash
sudo systemctl enable --now fail2ban
sudo fail2ban-client status switch-overview-nginx
```

Note: nginx has a built-in `limit_req` (section 3) that returns `503` after a burst.
fail2ban adds a firewall-level block that survives a restart. Both together: nginx slows
the burst, fail2ban bans the IP entirely after repeated attempts.

## 6. The host

- Keep nginx and the OS updated (`unattended-upgrades`).
- For an internal name without a public CA: use a private CA or a self-signed certificate.
  Distribute the CA root to clients so browsers do not warn.
- Never put the SNMP communities, the htpasswd file or `config.yaml` inside a directory
  that nginx could serve (no `root` directive pointing there).
- Back up `/var/lib/switch-overview/data.db`; it holds sessions and UI users.

## 7. Check it

```bash
nginx -t
curl -sI https://switches.example.org | grep -iE 'strict|cross-origin|server:|x-frame'
curl -sv --tlsv1.2 --tls-max 1.2 https://switches.example.org 2>&1 | grep -i 'alert\|handshake'  # must fail (TLS 1.3 only)
curl -s -o /dev/null -w '%{http_code}\n' https://switches.example.org/api/sites                   # 401
```

From a network that is not in the `allow` list, nginx must return `403` (or drop the
connection if you use `deny all` with no `allow` before it).
