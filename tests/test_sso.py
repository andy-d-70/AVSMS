"""Single sign-on against a made-up provider with a real RSA key (no network)."""
import importlib.util
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import jwt
import yaml
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from switch_overview import auth, config, demo, sso
from switch_overview.web import create_app

from .test_web import make_cfg

ISSUER = "https://login.example.org/tenant/v2.0"
OIDC = {"issuer": ISSUER, "client_id": "app-1", "client_secret": "s3cret",
        "redirect_uri": "https://overview.example.org/api/sso/callback", "button": "Sign in with Example",
        "admin_groups": ["G-Admins"]}
KEY, OTHER_KEY = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))


class Provider:
    """Answers what the app asks a provider; 'claims' and 'key' can be tampered with."""

    def __init__(self):
        self.claims, self.key, self.algorithm, self.sent = {}, KEY, "RS256", []
        self.nonce = ""

    def fetch(self, url, data=None):
        if url == ISSUER + "/.well-known/openid-configuration":
            return {"issuer": ISSUER, "authorization_endpoint": "https://login.example.org/authorize",
                    "token_endpoint": "https://login.example.org/token", "jwks_uri": "https://login.example.org/keys"}
        if url.endswith("/keys"):
            public = jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key(), as_dict=True)
            return {"keys": [{**public, "kid": "k1"}]}
        self.sent.append(data)
        now = int(time.time())
        claims = {"iss": ISSUER, "aud": "app-1", "sub": "subject-1", "iat": now, "exp": now + 600,
                  "nonce": self.nonce, "preferred_username": "Alex@Example.org", **self.claims}
        claims = {k: v for k, v in claims.items() if v is not None}
        key = "x" * 64 if self.algorithm == "HS256" else self.key
        return {"id_token": jwt.encode(claims, key, algorithm=self.algorithm, headers={"kid": "k1"})}


class ConfigTest(unittest.TestCase):
    def test_options(self):
        self.assertEqual(sso.parse(OIDC).admin_groups, ("g-admins",))
        self.assertIsNone(sso.parse({"enabled": False}))
        self.assertNotIn("s3cret", repr(sso.parse(OIDC)))
        for bad in ({"issuer": "http://login.example.org"}, {"redirect_uri": "http://x/api/sso/callback"},
                    {"redirect_uri": "https://x/elsewhere"}, {"client_secret": ""}, {"admin_groups": "g"},
                    {"typo": 1}):
            with self.subTest(bad=bad), self.assertRaises(config.ConfigError):
                sso.parse({**OIDC, **bad})
        self.assertIsNotNone(auth.parse({"oidc": OIDC}).oidc)            # SSO alone is a login

    def test_idle_exempt_needs_the_prefix(self):
        for names, free in ((["alex"], False), (["sso:Alex"], True)):
            cfg = auth.parse({"oidc": OIDC, "idle_exempt": names})
            limit = auth.Authenticator(cfg, None, None, None).idle_limit({"source": "oidc", "username": "alex"})
            self.assertEqual(limit == 0, free, names)

    def test_installer_adds_sso_to_a_config(self):
        path = Path(__file__).resolve().parents[1] / "deploy" / "setup_helper.py"
        spec = importlib.util.spec_from_file_location("setup_helper", path)
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)
        tenant = "00000000-0000-0000-0000-00000000ABCD"
        env = {"SO_SSO_ISSUER": tenant, "SO_SSO_CLIENT_ID": "app", "SO_SSO_SECRET": 'a"#: b',
               "SO_SSO_BASE": "https://overview.example.org:8443/", "SO_SSO_ADMIN_GROUP": ""}
        old = "title: x  # keep me\nauth:\n    # a comment\n    htpasswd: /h\nsites: []\n"
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, env):
            source, out = Path(tmp, "c.yaml"), Path(tmp, "o.yaml")
            source.write_text(old)
            helper.sso(str(source), str(out))
            new = out.read_text()
            with self.assertRaises(SystemExit):
                helper.sso(str(out), str(source))                   # there already
        self.assertIn("title: x  # keep me\n", new)
        added = yaml.safe_load(new)["auth"]["oidc"]
        self.assertEqual(added["issuer"], f"https://login.microsoftonline.com/{tenant.lower()}/v2.0")
        self.assertEqual((added["client_secret"], added["redirect_uri"], added["button"]),
                         ('a"#: b', "https://overview.example.org:8443/api/sso/callback", "Sign in with Microsoft"))
        self.assertIsNotNone(sso.parse(added))

    def test_wrong_issuer_of_provider(self):
        provider = sso.Oidc(sso.parse({**OIDC, "issuer": "https://login.example.org/common/v2.0"}),
                            lambda url, data=None: {"issuer": ISSUER})
        with self.assertRaises(ConnectionError):
            provider.start()


class SsoTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg, _ = make_cfg(tmp.name, oidc=OIDC)
        self.provider = Provider()
        app = create_app(self.cfg, poll_fn=demo.poll_switch,
                         sso=sso.Oidc(sso.parse(OIDC), self.provider.fetch))
        self.app = app
        self.client = self.browser()
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def browser(self):
        return TestClient(self.app, base_url="http://testserver", client=("192.0.2.50", 1),
                          follow_redirects=False)

    def start(self, client, query=""):
        reply = client.get("/api/sso/login" + query)
        self.assertEqual(reply.status_code, 303)
        asked = {k: v[0] for k, v in parse_qs(urlsplit(reply.headers["location"]).query).items()}
        self.provider.nonce = asked["nonce"]
        return asked

    def sign_in(self, client=None, query="", **claims):
        client = client or self.client
        asked = self.start(client, query)
        self.provider.claims = claims
        return client.get(f"/api/sso/callback?code=abc&state={asked['state']}")

    def test_sign_in(self):
        self.assertEqual(self.client.get("/api/login-page").json()["sso"], "Sign in with Example")
        asked = self.start(self.client)
        self.assertEqual((asked["client_id"], asked["code_challenge_method"], "prompt" in asked), ("app-1", "S256", False))
        reply = self.client.get(f"/api/sso/callback?code=abc&state={asked['state']}")
        self.assertEqual((reply.status_code, reply.headers["location"]), (303, "/#/welcome"))
        self.assertIn("samesite=strict", reply.headers["set-cookie"].lower())
        self.assertEqual((self.provider.sent[0]["client_secret"], "code_verifier" in self.provider.sent[0]), ("s3cret", True))
        me = self.client.get("/api/me").json()
        self.assertEqual((me["user"], me["admin"], me["sso"], me["can_change_password"]),
                         ("alex@example.org", False, True, False))
        self.assertEqual(self.client.get("/api/sites").json()["sites"], [])           # nothing until granted

    def test_forged_tokens_are_refused(self):
        now = int(time.time())
        cases = [{"aud": "another-app"}, {"iss": "https://evil.example"}, {"exp": now - 3600}, {"exp": None},
                 {"nonce": "other"}, {"preferred_username": None}, {"preferred_username": "a/b"},
                 {"aud": ["app-1", "another-app"]}]
        for claims in cases:
            with self.subTest(claims=claims):
                self.assertEqual(self.sign_in(**claims).headers["location"], "/?sso=failed")
                self.assertEqual(self.client.get("/api/me").status_code, 401)
        for key, algorithm in ((OTHER_KEY, "RS256"), (KEY, "HS256")):
            self.provider.key, self.provider.algorithm = key, algorithm
            self.assertEqual(self.sign_in().headers["location"], "/?sso=failed", algorithm)
        self.assertEqual(self.client.get("/api/me").status_code, 401)

    def test_answer_belongs_to_one_browser_and_works_once(self):
        asked = self.start(self.client)
        other = self.browser()                       # someone else's link: no cookie
        url = f"/api/sso/callback?code=abc&state={asked['state']}"
        self.assertEqual(other.get(url).headers["location"], "/?sso=failed")
        self.assertEqual(self.client.get(url).headers["location"], "/?sso=failed")      # used up
        asked = self.start(self.client)
        url = f"/api/sso/callback?code=abc&state={asked['state']}"
        self.assertEqual(self.client.get(url).headers["location"], "/#/welcome")
        self.assertEqual(self.client.get(url).headers["location"], "/?sso=failed")
        self.assertEqual(self.client.get("/api/sso/callback?error=access_denied").headers["location"], "/?sso=failed")

    def test_admin_by_group_and_by_config(self):
        self.sign_in(groups=["g-admins"])
        self.assertTrue(self.client.get("/api/me").json()["admin"])
        self.sign_in(sub="subject-2", preferred_username="alice")
        self.cfg.admins = ("alice",)                 # meant for the local alice, not this one
        self.assertFalse(self.client.get("/api/me").json()["admin"])
        self.cfg.admins = ("sso:alice",)
        self.assertTrue(self.client.get("/api/me").json()["admin"])

    def test_name_does_not_pass_to_another_account(self):
        self.assertEqual(self.sign_in().headers["location"], "/#/welcome")
        self.assertEqual(self.sign_in(self.browser(), sub="newcomer").headers["location"], "/?sso=denied")

    def test_role_for_a_group_and_for_a_user(self):
        boss = self.browser()
        self.sign_in(boss, "?confirm=1", groups=["g-admins"], preferred_username="boss", sub="b",
                     auth_time=int(time.time()))
        post = lambda url, **body: boss.post(url, json=body)
        self.assertEqual(post("/api/roles", name="Operator", rights=["switches"]).status_code, 200)
        self.assertEqual(post("/api/grants", kind="group", source="oidc", name="G-Tech", role="Operator",
                              sites=["site-a"]).status_code, 200)
        self.sign_in(groups=["g-tech"])
        site = self.client.get("/api/sites").json()["sites"][0]
        self.assertEqual((site["id"], site["can"]), ("site-a", ["switches"]))
        self.assertEqual(self.client.post("/api/switches/sw-1/enabled", json={"enabled": False}).status_code, 200)
        self.sign_in()                                       # no longer in the group
        self.assertEqual(self.client.get("/api/sites").json()["sites"], [])
        post("/api/grants", kind="user", source="oidc", name="Alex@example.org", role="Operator", sites=["site-a"])
        self.assertEqual(len(self.client.get("/api/sites").json()["sites"]), 1)

    def test_freezing_needs_a_fresh_sign_in(self):
        freeze = {"frozen": True}
        self.sign_in(groups=["g-admins"], auth_time=int(time.time()))     # not asked to confirm
        self.assertEqual(self.client.post("/api/freeze", json=freeze).status_code, 403)
        self.assertEqual(self.start(self.client, "?confirm=1")["prompt"], "login")
        self.sign_in(None, "?confirm=1", groups=["g-admins"], auth_time=int(time.time()) - 3600)
        self.assertEqual(self.client.post("/api/freeze", json=freeze).status_code, 403)    # old sign-in
        self.sign_in(None, "?confirm=1", groups=["g-admins"])                           # no auth_time
        self.assertEqual(self.client.post("/api/freeze", json=freeze).status_code, 403)
        self.sign_in(None, "?confirm=1", groups=["g-admins"], auth_time=int(time.time()))
        self.assertEqual(self.client.post("/api/freeze", json=freeze).status_code, 200)

    def test_allowed_groups(self):
        provider = sso.Oidc(sso.parse({**OIDC, "allowed_groups": ["g-net"]}), self.provider.fetch)
        for groups, allowed in ((["other"], False), (["G-Net"], True)):
            url, cookie = provider.start()
            asked = parse_qs(urlsplit(url).query)
            self.provider.nonce, self.provider.claims = asked["nonce"][0], {"groups": groups}
            if allowed:
                self.assertEqual(provider.finish(asked["state"][0], "c", cookie)["groups"], ["g-net"])
            else:
                with self.assertRaises(sso.Denied):
                    provider.finish(asked["state"][0], "c", cookie)


if __name__ == "__main__":
    unittest.main()
