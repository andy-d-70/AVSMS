"""Older firmware or boot code than another switch of the same model; tables a switch does not deliver."""
import unittest

from switch_overview import snmp, versions


def said(model, firmware="", boot=""):
    return {"summary": {"model": model, "firmware": firmware, "boot": boot}}


class OlderTest(unittest.TestCase):
    def test_only_the_same_model_is_compared_number_by_number(self):
        status = {"a": said("X", "1.0.9", "1.0.0"), "b": said("X", "1.0.10", "1.0.0"), "c": said("Y", "0.1"),
                  "d": said("X", "1.0.10", "0.9"), "e": said("X"), "f": {"summary": None}}
        self.assertEqual(versions.older(status), {"a", "d"})


    def test_a_series_is_compared_and_never_two_series(self):
        status = {"a": said("M4250-26G4XF-PoE+", "1.0"), "b": said("M4250-10G2F-PoE+", "2.0"),
                  "c": said("M4300-8X8F", "3.0"), "d": said("M4350-24G4XF", "4.0")}
        self.assertEqual(versions.older(status), {"a"})


class MissingTableTest(unittest.TestCase):
    def test_without_types_the_names_tell_the_ports(self):
        w = {column: {} for column in snmp.COLUMNS}
        w[snmp.IF_NAME] = {"1": b"0/1", "2": b"0/2", "9": b"vlan 1"}
        w[snmp.IF_OPER] = w[snmp.IF_ADMIN] = {"1": 1, "2": 2}

        class Sw:
            id, host, model, sfp_ports = "one", "192.0.2.1", "M4250-10G2XF-PoE+", ()
            fiber_ports = ()

        found = snmp.build_snapshot(Sw(), {}, w, 1)
        self.assertEqual([p["port"] for p in found["ports"]], [1, 2])
        self.assertEqual(found["missing"], ["interface types"])


if __name__ == "__main__":
    unittest.main()


class PatchTest(unittest.TestCase):
    def test_a_disabled_port_has_no_link(self):
        import tempfile
        from switch_overview.store import Store
        with tempfile.TemporaryDirectory() as folder:
            store = Store(f"{folder}/data.db")
            store.save_ok("one", 1, {"ports": [{"port": 1, "admin": "up", "oper": "up"},
                                               {"port": 2, "admin": "up", "oper": "up"}]}, 0.1)
            store.ports_patch("one", {1: {"admin": "down"}})
            self.assertEqual([(p["admin"], p["oper"]) for p in store.get("one")["snapshot"]["ports"]],
                             [("down", "down"), ("up", "up")])
