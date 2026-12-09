# Hardening the installation behind Caddy

Short and in order of effect. Names and addresses are examples (`192.0.2.0/24` = your admin
network, `switches.example.org` = your name). Test every change with `caddy validate`.

## What the app already does

Security headers (CSP, `X-Frame-Options: DENY`, `nosniff`, no referrer, `Cache-Control: no-store`
for `/api/`), HSTS when it is served over HTTPS, a client allowlist, login blocking per client,
no API documentation pages, read-only towards the switches. Do not repeat these in Caddy: two
different CSPs would both apply and the stricter one wins.

Caddy adds what the app cannot: who may connect at all, timeouts, size limits, a quiet banner,
and a log of its own.

## 1. Only Caddy may reach the app

`/etc/switch-overview/config.yaml`:

```yaml
web:
  listen: 127.0.0.1            # Caddy on the same host; otherwise the one address Caddy can reach
  secure_cookies: true
  trusted_proxies: [127.0.0.1] # exactly Caddy, nothing wider
  allowed_clients: [192.0.2.0/24]
tls:
  mode: "off"
```

Firewall: TCP 443 (and 80 for certificate renewal) to Caddy from the networks that need it;
nothing else from outside, in particular not 8080/8443 of the app.

## 2. Caddyfile

```
{
    servers {
        protocols h1 h2                 # no HTTP/3 (UDP 443) unless you want it
        timeouts {
            read_header 10s
            read_body   30s
            write       60s
            idle        2m
        }
    }
}

switches.example.org {
    tls {
        protocols tls1.3
    }

    # who may connect: everybody else gets the connection dropped, before any login page
    @outside not remote_ip 192.0.2.0/24
    abort @outside

    header {
        Strict-Transport-Security "max-age=31536000; includeSubDomains"
        Cross-Origin-Opener-Policy   same-origin
        Cross-Origin-Resource-Policy same-origin
        -Server
        -X-Powered-By
    }

    request_body {
        max_size 2MB                    # colour imports are small; raise it if one is refused
    }

    log {
        output file /var/log/caddy/switches.log {
            roll_size 10MiB
            roll_keep 10
        }
        format json
    }

    reverse_proxy 127.0.0.1:8080 {
        transport http {
            dial_timeout            3s
            response_header_timeout 60s     # a switch that does not answer is slow, not hung
        }
    }
}
```

- `remote_ip` is the address that connects to Caddy. Behind a load balancer or CDN use
  `client_ip` and `servers { trusted_proxies static <their networks> }` instead.
- `includeSubDomains` only if every name under your domain speaks HTTPS.
- Leave `encode` out: compressing pages that carry session data buys little here.
- Caddy sends `X-Forwarded-For` and the browser's `Host` by itself; the app trusts them
  only from `trusted_proxies`.

## 3. Two more doors

- **Admin pages from the management network only** (optional): add a second matcher
  `@admin path /api/users* /api/options* /api/status*` with `not remote_ip <admin network>`
  and `respond @... 403`. The app still demands an admin login; this is a second lock.
- **Brute force:** the app blocks repeated failed logins per client. Caddy has no rate limiter
  in its core; if you want one, build Caddy with a rate-limit module or let `fail2ban` read the
  JSON log of section 2 and ban repeated `401` answers at the firewall.

## 4. The host

- Keep Caddy and the OS updated (`unattended-upgrades`); Caddy renews certificates by itself.
- Use a DNS name that is only public if you need Let's Encrypt over HTTP-01. For an internal
  name use `tls internal` (Caddy's own CA, import its root certificate on the clients) or the
  DNS challenge.
- Never put the SNMP communities, the htpasswd file or `config.yaml` where Caddy can serve
  them: Caddy here only proxies, it has no `file_server`.
- Back up `/var/lib/switch-overview/data.db`; it holds sessions and UI users.

## 5. Check it

```bash
caddy validate --config /etc/caddy/Caddyfile
curl -sI https://switches.example.org | grep -iE 'strict|content-security|server|x-frame'
curl -sv --tlsv1.2 --tls-max 1.2 https://switches.example.org 2>&1 | grep -i 'alert\|handshake'   # must fail
curl -s -o /dev/null -w '%{http_code}\n' https://switches.example.org/api/sites                    # 401
```

From a network that is not allowed, the connection must be closed without any answer.
