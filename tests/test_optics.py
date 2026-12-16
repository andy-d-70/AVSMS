"""SFP diagnostics as the switch reports them."""
import unittest

from switch_overview import snmp


class OpticsTest(unittest.TestCase):
    def test_no_reading_is_not_a_temperature(self):
        found = snmp.optics({snmp.SFP_TEMP: {"9": 42949672, "10": 385}, snmp.SFP_VOLT: {"9": 3310, "10": 3300}})
        self.assertNotIn("temp", found[9])
        self.assertEqual(found[9]["volt"], 3.31)
        self.assertEqual(found[10]["temp"], 38.5)


if __name__ == "__main__":
    unittest.main()
