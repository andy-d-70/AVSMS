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


CREDENTIALS = ("version", "community", "user", "auth_protocol", "auth_key", "priv_protocol", "priv_key")


def snmp_settings():
    env = os.environ
    if env["SO_SNMP_VERSION"] != "3":
        return {"version": "2c", "community": env["SO_COMMUNITY"]}
    snmp = {"version": 3, "user": env["SO_V3_USER"]}
    for kind in ("auth", "priv"):
        proto = env.get(f"SO_V3_{kind.upper()}_PROTO", "none")
        if proto.lower() != "none":
            snmp[f"{kind}_protocol"] = proto
            snmp[f"{kind}_key"] = env.get(f"SO_V3_{kind.upper()}_KEY", "")
    return snmp


def words(text):
    """"a, b c" -> a list; "none" empties it."""
    return [] if text.strip().lower() == "none" else text.replace(",", " ").split()


def write(path):
    """Write a first config to an existing file: with one site and switch, or without any
    and then with the networks in which switches are added in the web UI."""
    env = os.environ
    snmp = snmp_settings()

    if env["SO_PROXY"] == "1":
        web = {"listen": "127.0.0.1", "tls": {"mode": "off"}}
    elif env.get("SO_CERT"):
        web = {"listen": "0.0.0.0", "tls": {"mode": "files", "cert_file": env["SO_CERT"], "key_file": env["SO_KEY"]}}
    else:
        names = env["SO_HOSTNAMES"].replace(",", " ").split()
        web = {"listen": "0.0.0.0", "tls": {"mode": "self-signed", "hostnames": names}}
    web["allowed_clients"] = words(env["SO_CLIENTS"])
    if env.get("SO_PROXIES"):
        web["trusted_proxies"] = words(env["SO_PROXIES"])

    cfg = {
        "title": env.get("SO_TITLE") or "AV Switch Management System",
        "poll_interval_minutes": int(env.get("SO_POLL_MINUTES") or 15),
        "database": env["SO_DATABASE"],
        "snmp_defaults": snmp,
        "web": web,
        "auth": {"htpasswd": env["SO_HTPASSWD"]},
    }
    if env.get("SO_SWITCH_HOST"):
        cfg["sites"] = [{"name": env["SO_SITE"],
                         "switches": [{"name": env["SO_SWITCH_NAME"], "host": env["SO_SWITCH_HOST"]}]}]
    if env.get("SO_NETWORKS"):
        cfg["discovery"] = {"networks": words(env["SO_NETWORKS"])}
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


def _pair(node, key):
    return next(((k, v) for k, v in node.value if k.value == key), None) \
        if isinstance(node, yaml.MappingNode) else None


def _block_end(lines, start, column):
    """First line after the block of the key on line 'start' (blank and comment lines at
    its end stay outside)."""
    end = start + 1
    for n in range(start + 1, len(lines)):
        bare = lines[n].strip()
        if not bare or bare.startswith("#"):
            continue
        indent = len(lines[n]) - len(lines[n].lstrip(" "))
        if indent > column or (indent == column and bare.startswith("- ")):
            end = n + 1
        else:
            break
    return end


def _dump(key, value, column):
    text = yaml.safe_dump({key: value}, default_flow_style=False, sort_keys=False, allow_unicode=True)
    return [f"{' ' * column}{line}\n" for line in text.splitlines()]


def set_value(text, keys, value):
    """The config with one setting changed or added; comments elsewhere stay. ValueError if
    the file is written in a way this cannot change safely."""
    wanted = yaml.safe_load(text) or {}
    node = wanted
    for key in keys[:-1]:
        if not isinstance(node.get(key), dict):
            node[key] = {}
        node = node[key]
    node[keys[-1]] = value
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    node, parent = yaml.compose(text, Loader=yaml.SafeLoader), None
    for depth, key in enumerate(keys):
        pair = _pair(node, key)
        if not pair:
            break
        parent, node = pair[0], pair[1]
    else:
        depth = len(keys) - 1
        start, column = parent.start_mark.line, parent.start_mark.column
        lines[start:_block_end(lines, start, column)] = _dump(keys[-1], value, column)
        pair = True
    if pair is not True:
        nested = value
        for key in reversed(keys[depth + 1:]):
            nested = {key: nested}
        if depth == 0:
            lines += _dump(keys[0], nested, 0)
        else:
            column = node.value[0][0].start_mark.column if isinstance(node, yaml.MappingNode) and node.value \
                else parent.start_mark.column + 2
            lines[parent.start_mark.line + 1:parent.start_mark.line + 1] = _dump(keys[depth], nested, column)
    new = "".join(lines)
    try:
        if yaml.safe_load(new) != wanted:
            raise ValueError
    except (yaml.YAMLError, ValueError):
        raise ValueError(f"cannot change {'.'.join(keys)} in this file: edit it by hand") from None
    return new


def get(path, key):
    """Print one setting, lists separated by spaces; nothing if it is not there."""
    with open(path, encoding="utf-8") as f:
        node = yaml.safe_load(f) or {}
    for part in key.split("."):
        node = node.get(part) if isinstance(node, dict) else None
    if node is not None:
        print(" ".join(map(str, node)) if isinstance(node, list) else node)


def change(path, out):
    """Write a copy of the config to the existing file 'out' with what the environment
    gives: SO_CLIENTS, SO_PROXIES, SO_HOSTNAMES, SO_NETWORKS, SO_SNMP_VERSION (+ keys)."""
    env = os.environ
    with open(path, encoding="utf-8", newline="") as f:
        text = f.read()
    changes = [(keys, words(env[name])) for name, keys in (
        ("SO_CLIENTS", ("web", "allowed_clients")), ("SO_PROXIES", ("web", "trusted_proxies")),
        ("SO_HOSTNAMES", ("web", "tls", "hostnames")), ("SO_NETWORKS", ("discovery", "networks")))
        if env.get(name)]
    if env.get("SO_SNMP_VERSION"):
        old = (yaml.safe_load(text) or {}).get("snmp_defaults") or {}
        keep = {k: v for k, v in old.items() if k not in CREDENTIALS}
        changes.append((("snmp_defaults",), {**snmp_settings(), **keep}))
    if env.get("SO_LDAP_URL"):
        url = env["SO_LDAP_URL"].strip()
        ldap = {"url": url}
        if url.startswith("ldap://"):
            ldap["start_tls"] = True
        for name, key in (("SO_LDAP_CA", "ca_file"), ("SO_LDAP_BIND_DN", "bind_dn"),
                          ("SO_LDAP_BIND_PASSWORD", "bind_password"), ("SO_LDAP_BASE", "user_base"),
                          ("SO_LDAP_TEMPLATE", "user_template"), ("SO_LDAP_GROUP", "required_group")):
            if env.get(name):
                ldap[key] = env[name]
        changes.append((("auth", "ldap"), ldap))
    if env.get("SO_BACKUP"):                 # the whole backup section, as JSON (backup_section below)
        changes.append((("backup",), json.loads(env["SO_BACKUP"])))
    try:
        for keys, value in changes:
            text = set_value(text, keys, value)
    except ValueError as exc:
        sys.exit(str(exc))
    with open(out, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def backup_section(path):
    """Print the backup section as JSON: schedule and keep from SO_BK_SCHEDULE / SO_BK_KEEP, the
    destinations kept (SO_BK_KEEP_DESTS=1) plus the JSON objects in SO_BK_ADD, one per line."""
    env = os.environ
    with open(path, encoding="utf-8") as f:
        old = (yaml.safe_load(f) or {}).get("backup") or {}
    dests = list(old.get("destinations") or []) if env.get("SO_BK_KEEP_DESTS") == "1" else []
    dests += [json.loads(line) for line in env.get("SO_BK_ADD", "").splitlines() if line.strip()]
    out = {k: v for k, v in old.items() if k not in ("schedule", "keep", "destinations")}
    out.update(schedule=env.get("SO_BK_SCHEDULE") or "off", keep=int(env.get("SO_BK_KEEP") or 7), destinations=dests)
    print(json.dumps(out))


def backup_dest():
    """Print one destination as JSON from SO_D_* (values never pass through the shell's quoting)."""
    env = os.environ
    d = {"type": env["SO_D_TYPE"], "path": env["SO_D_PATH"]}
    for name, key in (("SO_D_HOST", "host"), ("SO_D_USER", "user"), ("SO_D_KEY", "key"),
                      ("SO_D_KNOWN_HOSTS", "known_hosts"), ("SO_D_SHARE", "share"), ("SO_D_CRED", "credentials_file")):
        if env.get(name):
            d[key] = env[name]
    if env.get("SO_D_PORT") and env["SO_D_PORT"] != "22":
        d["port"] = int(env["SO_D_PORT"])
    print(json.dumps(d))


def backup_list(path):
    """Print the configured destinations, one per line, for the questions in install.sh."""
    with open(path, encoding="utf-8") as f:
        b = (yaml.safe_load(f) or {}).get("backup") or {}
    for d in b.get("destinations") or []:
        where = f"{d.get('user')}@{d.get('host')}:{d.get('path')}" if d.get("type") == "scp" else \
            f"{d.get('share')}/{d.get('path')}" if d.get("type") == "smb" else d.get("path")
        print(f"  {d.get('type')}: {where}")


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
            # 403 is the allowlist refusing this installer's own address: the server is up
            note = f": expected, {host} is not in web.allowed_clients" if e.code == 403 else ""
            print(f"{url} answers (HTTP {e.code}{note})")
            return
        except OSError as e:
            error = e
            time.sleep(1)
    sys.exit(f"no answer from {url}: {error}")


def network(cidr):
    print(ipaddress.ip_interface(cidr).network)


if __name__ == "__main__":
    commands = {"write": write, "web": web, "portfree": portfree, "probe": probe, "network": network,
                "brackets": brackets, "get": get, "change": change, "sso": sso, "has_sso": has_sso, "sso_check": sso_check,
                "backup_section": backup_section, "backup_dest": backup_dest, "backup_list": backup_list}
    commands[sys.argv[1]](*sys.argv[2:])
