"""Built-in HTTPS tests (needs the openssl command)."""
import os
import subprocess
import tempfile
import unittest

from switch_overview import config, tls
from switch_overview.web import WebCfg


class TlsTest(unittest.TestCase):
    def test_self_signed_create_reuse_renew(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = os.path.join(tmp, "tls")
            cert, key = tls.ensure_self_signed(d, ["sw.example.org", "192.0.2.5"])
            self.assertEqual(oct(os.stat(key).st_mode & 0o777), "0o600")
            self.assertEqual(oct(os.stat(d).st_mode & 0o777), "0o700")
            text = subprocess.run(["openssl", "x509", "-in", cert, "-noout", "-text"],
                                  capture_output=True, text=True, check=True).stdout
            self.assertIn("DNS:sw.example.org", text)
            self.assertIn("IP Address:192.0.2.5", text)
            mtime = os.stat(cert).st_mtime_ns
            tls.ensure_self_signed(d, ["sw.example.org", "192.0.2.5"])      # reused
            self.assertEqual(os.stat(cert).st_mtime_ns, mtime)
            tls.ensure_self_signed(d, ["other.example.org"])               # hosts changed
            self.assertNotEqual(os.stat(cert).st_mtime_ns, mtime)
            self.assertEqual(os.listdir(d).count("cert.pem"), 1)
            self.assertFalse([f for f in os.listdir(d) if f.startswith(".new-")])

    def test_bad_hosts_and_files(self):
        for bad in (["-subj"], ["a b"], ["x/CN=y"]):
            with self.subTest(bad=bad), self.assertRaises(config.ConfigError):
                tls.check_hosts(bad)
        with self.assertRaises(config.ConfigError):
            tls.check_files("/nonexistent/cert.pem", "/nonexistent/key.pem")
        with self.assertRaises(config.ConfigError):
            tls.check_files(None, None)

    def test_web_defaults(self):
        self.assertEqual(WebCfg().effective_port, 8080)
        w = WebCfg(tls={"mode": "self-signed"}, secure_cookies=False)
        self.assertEqual((w.effective_port, w.https, w.secure), (8443, True, True))
        self.assertEqual(WebCfg(port=9443, tls={"mode": "files"}).effective_port, 9443)
        with self.assertRaises(Exception):
            WebCfg(port=443)            # privileged ports are refused
        with self.assertRaises(Exception):
            WebCfg(tls={"mode": "on"})
        self.assertFalse(WebCfg(tls={"mode": False}).https)   # YAML `mode: off`


if __name__ == "__main__":
    unittest.main()
