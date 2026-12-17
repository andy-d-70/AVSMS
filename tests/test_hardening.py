"""Request size limits, webhook targets and the origin check on every writing route (python -m unittest -v)."""
import unittest

from switch_overview import mail, netaccess, routing
from tests import test_routing
from tests.test_routing import PASSWORD

JSON = {"content-type": "application/json"}


class BodyLimitTest(test_routing.Base):
    def test_sign_in_takes_only_a_small_body(self):
        client = self.login("audio")
        r = client.post("/api/login", content=b'{"username":"' + b"x" * 9000 + b'"}', headers=JSON)
        self.assertEqual(r.status_code, 413)
        self.assertEqual(client.post("/api/login", json={"username": "audio", "password": PASSWORD}).status_code, 200)

    def test_reset_is_small_too(self):
        r = self.admin.post("/api/reset/request", content=b" " * 9000, headers=JSON)
        self.assertEqual(r.status_code, 413)

    def test_nothing_is_bigger_than_a_megabyte(self):
        r = self.admin.post("/api/routing", content=b" " * 1_100_000, headers=JSON)
        self.assertEqual(r.status_code, 413)

    def test_a_body_without_a_length_is_refused(self):
        r = self.admin.post("/api/routing", content=iter([b"{}"]), headers=JSON)          # sent in chunks
        self.assertEqual(r.status_code, 411)

    def test_a_normal_request_still_works(self):
        self.post(self.admin, "/api/routing", {"rows": [], "teams_url": "", "own_password": PASSWORD})

    def test_reading_is_not_limited(self):
        self.assertEqual(self.admin.get("/api/routing").status_code, 200)


class WebhookTargetTest(test_routing.Base):
    NO_DNS = False

    def test_internal_addresses_are_refused(self):
        for url in ("https://127.0.0.1/hook", "https://10.1.2.3/x", "https://169.254.169.254/latest",
                    "https://192.168.0.9/x", "https://[::1]/x", "https://localhost/x"):
            r = self.admin.post("/api/routing", json={"rows": [], "teams_url": url, "own_password": PASSWORD})
            self.assertEqual(r.status_code, 422, url)
            self.assertIn("public address", r.text)

    def test_a_public_address_is_saved(self):
        self.grid([], "https://8.8.8.8/hook")                  # a literal: no lookup needed

    def test_the_check_is_made_again_when_sending(self):
        with self.assertRaises(mail.MailError):                # saved long ago, the name points inside now
            routing.post_teams("https://127.0.0.1/hook", "t", ["x"])


class AddressTest(unittest.TestCase):
    def test_public_and_not(self):
        netaccess.ensure_public("8.8.8.8")
        netaccess.ensure_public("2606:4700:4700::1111")
        for host in ("127.0.0.1", "10.0.0.1", "172.16.0.1", "192.168.1.1", "169.254.1.1", "100.64.0.1", "0.0.0.0",
                     "::1", "fe80::1", "fd00::1", "localhost"):
            with self.assertRaises(ValueError, msg=host):
                netaccess.ensure_public(host)

    def test_an_unknown_name_is_refused(self):
        with self.assertRaises(ValueError):
            netaccess.ensure_public("no-such-host.invalid")


class OriginGuardTest(test_routing.Base):
    def test_every_writing_route_checks_the_origin(self):
        """A new route that changes something must have the same_origin dependency (CSRF guard)."""
        missing, seen = [], 0
        for route in self.app.routes:
            methods = set(getattr(route, "methods", None) or ()) & {"POST", "PUT", "PATCH", "DELETE"}
            if not methods:
                continue
            seen += 1
            names = {getattr(d.call, "__name__", "") for d in route.dependant.dependencies}
            if "same_origin" not in names:
                missing.append(f"{sorted(methods)} {route.path}")
        self.assertGreater(seen, 80)
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
