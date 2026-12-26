import json
import ssl
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from switch_overview.models import has_av_api
from switch_overview import apivlans
from switch_overview.store import Store

ROWS = [{"vlanId": 1, "profileType": "Default", "color": "#000000"},
        {"vlanId": 30, "profileType": "Video", "color": "#AA0000"},
        {"vlanId": 31, "profileType": "Audio", "color": "nonsense"}]


class FakeSwitch(BaseHTTPRequestHandler):
    calls: list = []

    def answer(self, body):
        raw = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        self.calls.append(self.path)
        self.answer({"user": {"session": "s"}})

    def do_GET(self):
        self.calls.append(self.path)
        self.answer({"profileList": ROWS})

    def log_message(self, *args):
        pass


class ReadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        cert, key = Path(self.tmp.name, "c"), Path(self.tmp.name, "k")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=test", "-days", "1",
                        "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
        server = HTTPServer(("127.0.0.1", 0), FakeSwitch)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.port = server.server_port
        FakeSwitch.calls = []

    def test_sign_in_read_sign_out_and_the_certificate_is_pinned(self):
        rows, seen = apivlans.read("127.0.0.1", "viewer", "secret", None, self.port)
        self.assertEqual(rows, ROWS)
        self.assertEqual(FakeSwitch.calls, ["/api/v1/login", "/api/v1/profile/list_ex", "/api/v1/logout"])
        apivlans.read("127.0.0.1", "viewer", "secret", seen, self.port)
        FakeSwitch.calls = []
        with self.assertRaises(apivlans.ApiError):
            apivlans.read("127.0.0.1", "viewer", "secret", "0" * 64, self.port)
        self.assertEqual(FakeSwitch.calls, [])                    # the password was not sent


class ListTest(unittest.TestCase):
    def test_what_the_test_button_shows(self):
        self.assertEqual(apivlans.listed([{"vlanId": 30, "name": "a\x1b", "profileType": "Video", "color": "<b>"}, "x"]),
                         [{"id": 30, "name": "a", "type": "Video", "color": ""}])


class ModelTest(unittest.TestCase):
    def test_the_password_goes_only_to_models_with_the_interface(self):
        self.assertTrue(has_av_api("M4250-10G2F-PoE+", ""))
        self.assertFalse(has_av_api("", "Some other vendor's managed switch"))


class ColourTest(unittest.TestCase):
    def test_a_colour_chosen_by_hand_stays(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(str(Path(tmp, "d.db")))
            self.addCleanup(store.close)
            found, kinds = apivlans.colours(ROWS)
            self.assertEqual((found, kinds), ({30: "#aa0000"}, {30: "Video"}))
            self.assertEqual(apivlans.apply(store, "hall", found, kinds), 1)
            self.assertEqual(apivlans.apply(store, "hall", found, kinds), 0)          # nothing to write
            store.colors_set({30: "#00bb00"}, {}, "", manual=True)
            self.assertEqual(apivlans.apply(store, "hall", found, kinds), 0)
            self.assertEqual(store.colors_get("hall"), {})
