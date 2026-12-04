import unittest

from switch_overview import diag


class DiagTest(unittest.TestCase):
    def test_lldp_numbering(self):
        lines = diag.lldp_report({"11": b"0/11", "12": b"0/12"}, {"11": b"0/11", "12": b"0/13"},
                                 {"0.11.1": 5, "0.12.1": 5, "0.12.2": 3})
        self.assertNotIn("DIFFERENT", lines[1])
        self.assertIn("2 neighbour(s)", lines[2])
        self.assertIn("DIFFERENT", lines[2])
        self.assertEqual(diag.lldp_report({}, {}, {}), ["LLDP: no neighbours"])

    def test_nothing_private_is_printed(self):
        out = "\n".join(diag.lldp_report({"1": b"core-room-secret"}, {"1": b"\xaa\xbb\xcc\xdd\xee\xff"}, {"0.1.1": 5})
                        + diag.column_report({"7.1.1.1": b"192.0.2.9", "7.1.1.2": b"secret", "3.0": 7}))
        for secret in ("secret", "192.0.2", "aa:bb"):
            self.assertNotIn(secret, out)

    def test_columns_that_differ(self):
        table = {f"7.1.5.{p}": (2 if p == 11 else 5) for p in range(1, 41)}
        table.update({f"7.1.1.{p}": 1 for p in range(1, 41)})                 # all alike: left out
        table.update({f"7.1.9.{p}": p for p in range(1, 41)})                 # a counter: left out
        self.assertEqual(diag.column_report(table)[1:], ["  column 7.1.5  ->  2: ports [11] | 5: 39 ports"])
