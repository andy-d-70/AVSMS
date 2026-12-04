"""Helper for install.sh: write the first config, read web settings, probe the server.

Secrets are passed in environment variables, never as command line arguments.
"""
import ipaddress
import os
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
                "brackets": brackets}
    commands[sys.argv[1]](*sys.argv[2:])
