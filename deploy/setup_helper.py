"""Helper for install.sh: write the first config, read web settings, probe the server.

Secrets are passed in environment variables, never as command line arguments.
"""
import ipaddress
import json
import os
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request

import yaml


def write(path):
    """Write a first config (one site, one switch) to an existing file."""
    env = os.environ
    if env["SO_SNMP_VERSION"] == "3":
        snmp = {"version": 3, "user": env["SO_V3_USER"]}
        for kind in ("auth", "priv"):
            proto = env.get(f"SO_V3_{kind.upper()}_PROTO", "none")
            if proto.lower() != "none":
                snmp[f"{kind}_protocol"] = proto
                snmp[f"{kind}_key"] = env.get(f"SO_V3_{kind.upper()}_KEY", "")
    else:
        snmp = {"version": "2c", "community": env["SO_COMMUNITY"]}

    if env["SO_PROXY"] == "1":
        web = {"listen": "127.0.0.1", "tls": {"mode": "off"}}
    else:
        names = env["SO_HOSTNAMES"].replace(",", " ").split()
        web = {"listen": "0.0.0.0", "tls": {"mode": "self-signed", "hostnames": names}}
    web["allowed_clients"] = env["SO_CLIENTS"].replace(",", " ").split()

    cfg = {
        "title": "AV Switch Overview",
        "database": env["SO_DATABASE"],
        "snmp_defaults": snmp,
        "web": web,
        "auth": {"htpasswd": env["SO_HTPASSWD"]},
        "sites": [{"name": env["SO_SITE"],
                   "switches": [{"name": env["SO_SWITCH_NAME"], "host": env["SO_SWITCH_HOST"]}]}],
    }
    with open(path, "w", encoding="utf-8") as f:
        f.write("# Created by install.sh. All options: config.example.yaml\n")
        yaml.safe_dump(cfg, f, sort_keys=False, allow_unicode=True)


# settings that are lists; a single value without [ ] is a common mistake
LIST_KEYS = (("admins",), ("color_editors",), ("discovery", "users"), ("discovery", "networks"),
             ("web", "allowed_clients"), ("web", "trusted_proxies"), ("web", "tls", "hostnames"))


def add_brackets(text):
    """-> (repaired text, [changed line numbers]). Only touches LIST_KEYS that hold a
    single value; "a, b" becomes two entries. Everything else, comments too, is kept."""
    try:
        root = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError:
        return text, []
    found = []
    for keys in LIST_KEYS:
        node = root
        for key in keys:
            pairs = node.value if isinstance(node, yaml.MappingNode) else []
            node = next((v for k, v in pairs if k.value == key), None)
        if (isinstance(node, yaml.ScalarNode) and node.tag == "tag:yaml.org,2002:str"
                and node.value.strip() and node.start_mark.line == node.end_mark.line):
            found.append(node)
    for node in sorted(found, key=lambda n: n.start_mark.index, reverse=True):
        items = [x.strip() for x in node.value.split(",") if x.strip()]
        new = yaml.safe_dump(items, default_flow_style=True, allow_unicode=True, width=10**6).strip()
        text = text[:node.start_mark.index] + new + text[node.end_mark.index:]
    return text, sorted(n.start_mark.line for n in found)


def brackets(path, out):
    """Write a repaired copy to the existing file 'out' and show the changes.
    Exit status 1: nothing to repair."""
    with open(path, encoding="utf-8", newline="") as f:
        old = f.read()
    new, lines = add_brackets(old)
    if not lines:
        sys.exit(1)
    for n in lines:
        print(f"  line {n + 1}:  {old.splitlines()[n].strip()}\n      ->  {new.splitlines()[n].strip()}")
    with open(out, "w", encoding="utf-8", newline="") as f:
        f.write(new)


def issuer_of(text):
    """A Microsoft Entra tenant ID, or the provider's issuer URL as it is."""
    text = text.strip()
    if re.fullmatch(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", text):
        return f"https://login.microsoftonline.com/{text.lower()}/v2.0"
    return text


def sso(path, out):
    """Write a copy of the config with auth.oidc added to the existing file 'out'.
    Everything else, comments too, is kept."""
    env = os.environ
    with open(path, encoding="utf-8", newline="") as f:
        lines = f.read().splitlines(keepends=True)
    auth = (yaml.safe_load("".join(lines)) or {}).get("auth") or {}
    start = next((n for n, line in enumerate(lines) if re.match(r"auth:\s*(#.*)?$", line.rstrip("\r\n"))), None)
    if "oidc" in auth or start is None:
        sys.exit("auth.oidc is there already, or 'auth:' is written in one line: "
                 "edit the file by hand (see config.example.yaml)")
    inner = next((line for line in lines[start + 1:] if line.strip() and not line.lstrip().startswith("#")), "")
    pad = inner[:len(inner) - len(inner.lstrip(" "))] or "  "
    issuer = issuer_of(env["SO_SSO_ISSUER"])
    values = {"issuer": issuer, "client_id": env["SO_SSO_CLIENT_ID"].strip(),
              "client_secret": env["SO_SSO_SECRET"],
              "redirect_uri": env["SO_SSO_BASE"].strip().rstrip("/") + "/api/sso/callback",
              "button": "Sign in with Microsoft" if "login.microsoftonline.com" in issuer else "Sign in with SSO"}
    if env.get("SO_SSO_ADMIN_GROUP", "").strip():
        values["admin_groups"] = [env["SO_SSO_ADMIN_GROUP"].strip()]
    block = [f"{pad}oidc:\n"] + [f"{pad}{pad}{k}: {json.dumps(v)}\n" for k, v in values.items()]
    lines[start + 1:start + 1] = block
    with open(out, "w", encoding="utf-8", newline="") as f:
        f.write("".join(lines))


def has_sso(path):
    with open(path, encoding="utf-8") as f:
        sys.exit(0 if "oidc" in ((yaml.safe_load(f) or {}).get("auth") or {}) else 1)


def sso_check(path):
    """Can this server reach the provider, and is the issuer right? Prints the answer."""
    with open(path, encoding="utf-8") as f:
        oidc = yaml.safe_load(f)["auth"]["oidc"]
    url = oidc["issuer"].rstrip("/") + "/.well-known/openid-configuration"
    try:
        with urllib.request.urlopen(url, timeout=10) as reply:
            found = json.loads(reply.read(1_000_000)).get("issuer")
    except (OSError, ValueError) as exc:
        sys.exit(f"cannot read {url}: {exc}")
    if found != oidc["issuer"]:
        sys.exit(f"the provider calls itself {found}, not {oidc['issuer']}")
    print(f"the provider answers: {found}")


def web(path):
    """Print: scheme, address to probe, port, listens-on-loopback (0/1), has-clients (0/1)."""
    with open(path, encoding="utf-8") as f:
        w = (yaml.safe_load(f) or {}).get("web") or {}
    tls = str((w.get("tls") or {}).get("mode") or "off").lower() not in ("off", "false")
    listen = str(w.get("listen") or "127.0.0.1")
    host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(listen, listen)
    loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
    loopback = loopback and listen not in ("0.0.0.0", "::")
    print("https" if tls else "http", host, int(w.get("port") or (8443 if tls else 8080)),
          int(loopback), int(bool(w.get("allowed_clients"))))


def portfree(host, port):
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family) as s:
        s.settimeout(2)
        sys.exit(1 if s.connect_ex((host, int(port))) == 0 else 0)


def probe(scheme, host, port):
    """Succeed as soon as the server sends any HTTP answer (403 counts: allowlist)."""
    url = f"{scheme}://{f'[{host}]' if ':' in host else host}:{port}/"
    ctx = ssl.create_default_context()
    # local liveness check of our own server, possibly with a self-signed certificate
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                         urllib.request.HTTPSHandler(context=ctx))
    error = None
    for _ in range(30):
        try:
            with opener.open(url, timeout=3) as r:
                print(f"{url} answers (HTTP {r.status})")
                return
        except urllib.error.HTTPError as e:
            print(f"{url} answers (HTTP {e.code})")
            return
        except OSError as e:
            error = e
            time.sleep(1)
    sys.exit(f"no answer from {url}: {error}")


def network(cidr):
    print(ipaddress.ip_interface(cidr).network)


if __name__ == "__main__":
    commands = {"write": write, "web": web, "portfree": portfree, "probe": probe, "network": network,
                "brackets": brackets, "sso": sso, "has_sso": has_sso, "sso_check": sso_check}
    commands[sys.argv[1]](*sys.argv[2:])
