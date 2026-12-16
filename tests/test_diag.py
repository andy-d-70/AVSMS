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

    def test_standard_tables_print_numbers_only(self):
        std = {"2.0": 32768, "6.0": 0, "7.0": 0, "5.0": b"\xaa\xbb\xcc\xdd\xee\xff", "1.0": 3, "9.0": b"192.0.2.9", "8.0": "secretname",
               **{f"19.1.4.{p}": (1 if p < 5 else 2) for p in range(1, 11)}, **{f"15.1.5.{p}": 20000 for p in range(1, 11)}}
        igmp = {"1.1.5.1": 2, "1.1.5.2": 1, "1.1.6.1": b"192.0.2.77"}
        lines = diag.standard_report(std, igmp)
        text = "\n".join(lines)
        self.assertIn("scalars 1=3, 2=32768, 6=0, 7=0", text)
        self.assertIn("column 19.1.4  ->  1: ports [1, 2, 3, 4] | 2: ports [5, 6, 7, 8, 9, 10]", text)
        self.assertIn("IGMP (standard IGMP-STD-MIB): 3 value(s) read", text)
        for secret in ("192.0.2", "secret", "aa:bb", "aabb"):
            self.assertNotIn(secret, text)
        self.assertEqual(diag.scalar_report({}, "X"), ["X: scalars none answered"])

    def test_tree_overview_counts_only(self):
        table = {"1.2.15.7.1.1.3": 3, "1.2.15.7.1.1.4": 5, "1.2.15.7.1.2.3": 2, "1.2.15.9.1.1.1": 1,
                 "3.4.1.1.1.1": b"192.0.2.9", "3.4.1.1.2.1": "secretname"}
        text = "\n".join(diag.tree_report(table))
        self.assertIn("1.2.15", text)
        self.assertIn("4 values", text)
        self.assertIn("3.4.1", text)
        for secret in ("192.0.2", "secret"):
            self.assertNotIn(secret, text)
        self.assertEqual(diag.tree_report({}), ["NETGEAR private tree: nothing answered"])
        self.assertIn("stopped at the limit", "\n".join(diag.tree_report({str(i): 1 for i in range(diag.TREE_ROWS)})))

    def test_columns_that_differ(self):
        table = {f"7.1.5.{p}": (2 if p == 11 else 5) for p in range(1, 41)}
        table.update({f"7.1.1.{p}": 1 for p in range(1, 41)})                 # all alike: left out
        table.update({f"7.1.9.{p}": p for p in range(1, 41)})                 # a counter: left out
        self.assertEqual(diag.column_report(table)[1:], ["  column 7.1.5  ->  2: ports [11] | 5: 39 ports"])

    def test_private_columns_find_a_setting_on_one_port(self):
        table = {f"1.2.30.1.4.{p}": (1 if p == 17 else 2) for p in range(1, 49)}
        table.update({f"1.2.30.1.5.{p}": 7 for p in range(1, 49)})                 # alike: left out
        table.update({f"1.2.31.1.1.{p}": (p % 2) for p in range(1, 41)})           # half and half: no port stands out
        self.assertEqual(diag.private_columns_report(table)[1:], ["  column 1.2.30.1.4  ->  1: ports [17] | 2: 47 ports"])

    def test_port_list_columns(self):
        table = {"13.4.1.1.1": b"\x00\x00\x80\x00\x00\x00", "13.4.1.1.2": b"\x00\x00\x80\x00\x00\x00",    # port 17 set twice
                 "13.5.1.1.1": b"\xff\xff\xff\xff\xff\xff", "14.1.1.1.1": b"192.0.2.9"[:0] or 5}             # all set / not bytes
        text = "\n".join(diag.bitmap_columns_report(table))
        self.assertIn("column 13.4.1.1  ->  2 row(s), ports set: 17 x2", text)
        self.assertNotIn("13.5.1", text)

    def test_snooping_table_names_the_router_port(self):
        table = {f"1.1.1.{port}.101.1": (1 if port == 17 else 0) for port in range(1, 49)}
        text = "\n".join(diag.snooping_report("static router ports", table))
        self.assertIn("column 1.1.1  ->  0: 47 entries | 1: [17]", text)

    def test_multicast_groups_per_vlan_and_port(self):
        group = {"1.3.101.1.0.94.0.1.1": b"\xff",                              # column 3 (learnt ports) is not counted
                 "1.2.101.1.0.94.0.1.1": b"\xa0\x00", "1.2.101.1.0.94.0.1.2": b"\x80\x00", "1.2.102.1.0.94.0.1.3": b"\x20\x00"}
        text = "\n".join(diag.multicast_report(group, {"1.2.101": b"\x01"}, {}, {1: 11, 3: 13, 8: 18}))
        self.assertIn("3 group(s) in 2 VLAN(s)", text)
        self.assertIn("per VLAN: 101: 2, 102: 1", text)
        self.assertIn("groups reaching each port: 11: 2, 13: 2", text)
        self.assertIn("VLAN 101: [18]", text)
        self.assertNotIn("0.94", text)


class DiagnoseTest(unittest.TestCase):
    def test_runs_against_a_fake_switch(self):
        import asyncio
        from unittest import mock

        class Fake:
            def __init__(self, sw): pass
            async def open(self): pass
            async def get(self, oids): return {oids[0]: b"M4250-26G4XF-PoE+ 24x1G, 1.2.3.4 host=core.example 192.0.2.5"}
            async def walk(self, base, limit=None):
                if base == diag.NETGEAR_PRIVATE + ".1.2.30":
                    return {f"1.4.{p}": (1 if p == 17 else 2) for p in range(1, 49)}
                if base == diag.Q_TP_GROUP:
                    return {"1.2.101.1.0.94.0.1.1": b"\x80"}
                return {}
            async def after(self, oid):
                if oid == "1.3.6.1.4.1.4526": return "1.3.6.1.4.1.4526.10.1"
                if oid == "1.3.6.1.4.1.4526.10.4294967295": return None
                return {diag.NETGEAR_PRIVATE: diag.NETGEAR_PRIVATE + ".1.2.30.1.4.1"}.get(oid)

        with mock.patch.object(diag.snmp, "Session", Fake):
            lines = asyncio.run(diag.diagnose(object(), extended=True, tree=True))
        text = "\n".join(lines)
        self.assertEqual(text.splitlines()[0].split(" | ")[0], "DUMP OF: model M4250-26G4XF-PoE+")
        self.assertNotIn("example", text.splitlines()[0])
        self.assertNotIn("=", text.splitlines()[0])
        self.assertIn("NETGEAR enterprise 4526: branches present: 10", text)
        self.assertIn("1 group(s) in 1 VLAN(s)", text)
        self.assertIn("column 1.2.30.1.4  ->  1: ports [17] | 2: 47 ports", text)


class SwitchesCommandTest(unittest.TestCase):
    def test_the_list_includes_switches_added_in_the_web_ui(self):
        import io
        import types
        from contextlib import redirect_stdout
        from unittest import mock

        from switch_overview import __main__ as cli, config

        cfg = config.parse({"sites": [{"name": "A", "switches": [{"name": "one", "host": "192.0.2.1"}]}]})

        def added(c):                          # what _open_store does: the switches of the database join the config
            c.sites[0].switches.append(types.SimpleNamespace(id="two", name="two", host="192.0.2.2"))
            return mock.Mock()

        out = io.StringIO()
        with mock.patch.object(cli, "_open_store", side_effect=added) as opened, redirect_stdout(out):
            self.assertEqual(cli.cmd_switches(cfg, None), 0)
        opened.assert_called_once()
        self.assertEqual([line.split("\t")[2] for line in out.getvalue().splitlines()], ["one", "two"])
