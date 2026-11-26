"""Built-in HTTPS: own certificate files or an automatically created self-signed one.

The self-signed certificate is created with the `openssl` command line tool (no
extra Python dependency). It is renewed at startup when it expires within 30 days
or when the configured hostnames change.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import shutil
import socket
import stat
import subprocess
import tempfile

from .config import ConfigError, _valid_host

log = logging.getLogger("switch_overview.tls")

VALID_DAYS = 825          # max. lifetime browsers accept for server certificates
RENEW_BEFORE_S = 30 * 86400


def _san(hosts: list[str]) -> str:
    parts = []
    for h in hosts:
        try:
            ipaddress.ip_address(h)
            parts.append(f"IP:{h}")
        except ValueError:
            parts.append(f"DNS:{h}")
    return ",".join(parts)


def default_hosts() -> list[str]:
    hosts = []
    for h in (socket.getfqdn(), socket.gethostname(), "localhost"):
        if h and h not in hosts and _valid_host(h):
            hosts.append(h)
    return hosts


def check_hosts(hosts: list[str]) -> list[str]:
    for h in hosts:
        if not isinstance(h, str) or not _valid_host(h):
            raise ConfigError(f"web.tls.hostnames: invalid host '{h}'")
    return hosts


def _openssl() -> str:
    path = shutil.which("openssl")
    if not path:
        raise ConfigError("web.tls.mode self-signed needs the 'openssl' command (apt install openssl)")
    return path


def _needs_renewal(cert: str, key: str, hosts_file: str, hosts: list[str]) -> bool:
    if not (os.path.exists(cert) and os.path.exists(key) and os.path.exists(hosts_file)):
        return True
    with open(hosts_file, encoding="utf-8") as fh:
        if fh.read().split() != hosts:
            log.info("TLS hostnames changed, creating a new self-signed certificate")
            return True
    r = subprocess.run([_openssl(), "x509", "-checkend", str(RENEW_BEFORE_S), "-noout", "-in", cert],
                       capture_output=True, timeout=30)
    if r.returncode != 0:
        log.info("self-signed certificate expires soon, renewing")
        return True
    return False


def ensure_self_signed(directory: str, hosts: list[str]) -> tuple[str, str]:
    """Returns (cert_file, key_file), creating them if needed."""
    os.makedirs(directory, mode=0o700, exist_ok=True)
    cert, key = os.path.join(directory, "cert.pem"), os.path.join(directory, "key.pem")
    hosts_file = os.path.join(directory, "hostnames")
    if not _needs_renewal(cert, key, hosts_file, hosts):
        return cert, key
    tmp = tempfile.mkdtemp(dir=directory, prefix=".new-")
    try:
        tcert, tkey = os.path.join(tmp, "cert.pem"), os.path.join(tmp, "key.pem")
        old_umask = os.umask(0o077)
        try:
            # list arguments, no shell; hosts are validated by check_hosts()
            subprocess.run([
                _openssl(), "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                "-nodes", "-keyout", tkey, "-out", tcert, "-days", str(VALID_DAYS), "-sha256",
                "-subj", f"/CN={hosts[0][:64]}",
                "-addext", f"subjectAltName={_san(hosts)}",
                "-addext", "basicConstraints=critical,CA:FALSE",
                "-addext", "keyUsage=critical,digitalSignature",
                "-addext", "extendedKeyUsage=serverAuth",
            ], check=True, capture_output=True, timeout=60)
        finally:
            os.umask(old_umask)
        os.chmod(tkey, 0o600)
        os.chmod(tcert, 0o644)
        os.replace(tkey, key)
        os.replace(tcert, cert)
        with open(hosts_file, "w", encoding="utf-8") as fh:
            fh.write(" ".join(hosts))
    except subprocess.CalledProcessError as exc:
        raise ConfigError(f"openssl failed: {exc.stderr.decode(errors='replace').strip()[:300]}") from None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    log.warning("created self-signed certificate for %s (valid %d days) in %s",
                ", ".join(hosts), VALID_DAYS, directory)
    return cert, key


def check_files(cert: str | None, key: str | None) -> tuple[str, str]:
    if not cert or not key:
        raise ConfigError("web.tls.mode files needs cert_file and key_file")
    for f in (cert, key):
        if not os.access(f, os.R_OK):
            raise ConfigError(f"web.tls: cannot read {f} (permissions for the service user?)")
    if os.stat(key).st_mode & stat.S_IROTH:
        log.warning("TLS key %s is world-readable; use chmod 640 (group = service user)", key)
    return cert, key
