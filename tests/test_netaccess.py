import ipaddress
import unittest

from switch_overview import netaccess as na

T = na.parse_networks(["127.0.0.1", "::1", "198.51.100.0/30"], "t")
A = na.parse_networks(["192.0.2.0/24", "2001:db8::/32"], "a")
ip = ipaddress.ip_address


class NetAccessTest(unittest.TestCase):
    def test_client_ip(self):
        self.assertEqual(na.client_ip("192.0.2.9", None, T), ip("192.0.2.9"))
        self.assertEqual(na.client_ip("192.0.2.9", "203.0.113.1", T), ip("192.0.2.9"))
        self.assertEqual(na.client_ip("127.0.0.1", "192.0.2.4", T), ip("192.0.2.4"))
        self.assertEqual(na.client_ip("198.51.100.2", "192.0.2.4, 198.51.100.1", T), ip("192.0.2.4"))
        self.assertEqual(na.client_ip("127.0.0.1", "[2001:db8::5]:443", T), ip("2001:db8::5"))
        self.assertEqual(na.client_ip("127.0.0.1", "192.0.2.4:5000", T), ip("192.0.2.4"))
        self.assertEqual(na.client_ip("::ffff:192.0.2.4", None, T), ip("192.0.2.4"))
        self.assertEqual(na.client_ip("127.0.0.1", "x, 192.0.2.4", T), ip("192.0.2.4"))
        self.assertIsNone(na.client_ip("127.0.0.1", "nonsense", T))
        self.assertIsNone(na.client_ip("testclient", None, T))

    def test_allowed(self):
        self.assertTrue(na.allowed(ip("192.0.2.200"), A))
        self.assertTrue(na.allowed(ip("2001:db8::1"), A))
        self.assertFalse(na.allowed(ip("203.0.113.1"), A))
        self.assertFalse(na.allowed(None, A))
        self.assertFalse(na.allowed(ip("192.0.2.1"), []))      # empty list = nobody

    def test_log_throttle(self):
        lt = na.LogThrottle(interval_s=600, max_keys=3)
        self.assertTrue(lt.should_log("a", 1000))
        self.assertFalse(lt.should_log("a", 1500))
        self.assertTrue(lt.should_log("a", 1700))
        for k in "bcd":
            lt.should_log(k, 2000)
        self.assertLessEqual(len(lt._last), 3)

    def test_parse(self):
        with self.assertRaises(ValueError):
            na.parse_networks(["192.0.2.0/33"], "x")
