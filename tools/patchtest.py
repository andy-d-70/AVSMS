#!/opt/switch-overview/venv/bin/python
"""Prototype: put one port of a pilot switch into another untagged VLAN by SNMPv3. Not part of the app.

Asks for the switch, the v3 write login (SHA512 + AES), a port and a VLAN. Changes nothing before you
answer "yes". After the change it compares all VLANs of the switch with how they were before, offers a
PoE restart and a config save, and at the end an undo. Nothing is stored.
"""
import asyncio
import getpass
import sys
import time

from pysnmp.hlapi.v3arch import asyncio as hl
from pysnmp.proto.api import v2c

NAME = "1.3.6.1.2.1.17.7.1.4.3.1.1"       # dot1qVlanStaticName.<vlan>
EGRESS = "1.3.6.1.2.1.17.7.1.4.3.1.2"     # dot1qVlanStaticEgressPorts.<vlan>: ports in the VLAN
UNTAGGED = "1.3.6.1.2.1.17.7.1.4.3.1.4"   # dot1qVlanStaticUntaggedPorts.<vlan>: of those, the untagged ones
PVID = "1.3.6.1.2.1.17.7.1.4.5.1.1"       # dot1qPvid.<bridge port>
BASE_IFINDEX = "1.3.6.1.2.1.17.1.4.1.2"   # dot1dBasePortIfIndex.<bridge port>
IF_NAME = "1.3.6.1.2.1.31.1.1.1.1"
LLDP_NAME = "1.0.8802.1.1.2.1.4.1.1.9"    # lldpRemSysName.<time>.<local port>.<n>
POE_ADMIN = "1.3.6.1.2.1.105.1.1.1.3.1"
POE_STATE = "1.3.6.1.2.1.105.1.1.1.6.1"
SAVE = "1.3.6.1.4.1.4526.10.1.3.1.0"      # agentSaveConfig, 1 = save. Its neighbour .2.0 CLEARS the config.
SAVE_STATE = "1.3.6.1.4.1.4526.10.1.3.11.0"

conn = {}


async def _ask(command, *binds):
    target = await hl.UdpTransportTarget.create((conn["ip"], 161), timeout=4, retries=1)
    err, status, _, out = await command(hl.SnmpEngine(), conn["user"], target, hl.ContextData(), *binds)
    if err or status:
        raise ConnectionError(str(err or status.prettyPrint()))
    return out


def _value(v):
    if v.__class__.__name__ in ("NoSuchObject", "NoSuchInstance", "EndOfMibView", "Null"):
        return None
    return bytes(v.asOctets()) if hasattr(v, "asOctets") else int(v)


def get(oid):
    out = asyncio.run(_ask(hl.get_cmd, hl.ObjectType(hl.ObjectIdentity(oid))))
    return _value(out[0][1])


def walk(base):
    async def run():
        found = {}
        target = await hl.UdpTransportTarget.create((conn["ip"], 161), timeout=4, retries=1)
        async for err, status, _, binds in hl.walk_cmd(hl.SnmpEngine(), conn["user"], target, hl.ContextData(),
                                                       hl.ObjectType(hl.ObjectIdentity(base)), lexicographicMode=False):
            if err or status:
                raise ConnectionError(str(err or status.prettyPrint()))
            for oid, v in binds:
                if str(oid).startswith(base + ".") and _value(v) is not None:
                    found[str(oid)[len(base) + 1:]] = _value(v)
        return found
    return asyncio.run(run())


def put(*pairs):
    """pairs of (oid, value), sent in one request"""
    asyncio.run(_ask(hl.set_cmd, *[hl.ObjectType(hl.ObjectIdentity(o), v) for o, v in pairs]))


def has(bitmap, port):
    i = port - 1
    return i // 8 < len(bitmap) and bool(bitmap[i // 8] & (0x80 >> i % 8))


def with_bit(bitmap, port, on):
    out, i = bytearray(bitmap), port - 1
    if on:
        out[i // 8] |= 0x80 >> i % 8
    else:
        out[i // 8] &= ~(0x80 >> i % 8) & 0xFF
    return bytes(out)


def tables():
    egress = {int(k): v for k, v in walk(EGRESS).items()}
    untagged = {int(k): v for k, v in walk(UNTAGGED).items()}
    return egress, untagged


def describe(port):
    egress, untagged = tables()
    u = sorted(v for v, b in untagged.items() if has(b, port))
    t = sorted(v for v, b in egress.items() if has(b, port) and v not in u)
    return f"PVID {get(f'{PVID}.{port}')}, untagged in {u or '-'}, tagged in {t or '-'}"


def move(port, to):
    """Makes `to` the one untagged VLAN of the port. Reads first every time, so it also works as undo, or after half a run."""
    egress, untagged = tables()
    if not (has(egress[to], port) and has(untagged[to], port)):
        print(f"  add port {port} to VLAN {to}, untagged")
        put((f"{EGRESS}.{to}", v2c.OctetString(with_bit(egress[to], port, True))),
            (f"{UNTAGGED}.{to}", v2c.OctetString(with_bit(untagged[to], port, True))))
        print(f"    switch says: {describe(port)}")
    if get(f"{PVID}.{port}") != to:
        print(f"  set PVID {to}")
        put((f"{PVID}.{port}", v2c.Gauge32(to)))
        print(f"    switch says: {describe(port)}")
    egress, untagged = tables()
    for vid in sorted(egress):
        if vid != to and has(untagged.get(vid, b""), port):
            print(f"  take port {port} out of VLAN {vid}")
            put((f"{EGRESS}.{vid}", v2c.OctetString(with_bit(egress[vid], port, False))),
                (f"{UNTAGGED}.{vid}", v2c.OctetString(with_bit(untagged[vid], port, False))))
            print(f"    switch says: {describe(port)}")


def differences(before, after, port, old, new):
    """What is different beyond the change that was asked for."""
    found = []
    for label, was, now in (("member", before[0], after[0]), ("untagged", before[1], after[1])):
        for vid in sorted(set(was) | set(now)):
            want = was.get(vid)
            if want is not None and vid in (old, new):
                want = with_bit(want, port, vid == new)
            if want != now.get(vid):
                found.append(f"VLAN {vid}, {label} ports: expected {want.hex() if want else None}, "
                             f"is {now[vid].hex() if vid in now else None}")
    return found


def yes(question):
    return input(f"{question} [y/N]: ").strip().lower() in ("y", "yes", "j", "ja")


def save():
    print("Saving, don't unplug the switch ...")
    start = time.time()
    put((SAVE, v2c.Integer(1)))
    state = None
    while time.time() - start < 30:
        time.sleep(0.5)
        state = get(SAVE_STATE)
        if state in (3, 4):
            break
    if state == 3:
        print(f"Saved, after {time.time() - start:.1f} s.")
    else:
        print(f"!!! NOT confirmed as saved (status {state}). Check in the switch's web UI.")


def poe_restart(port):
    print("PoE off for 5 s ...")
    try:
        put((f"{POE_ADMIN}.{port}", v2c.Integer(2)))
        time.sleep(5)
    finally:
        for attempt in range(5):
            try:
                put((f"{POE_ADMIN}.{port}", v2c.Integer(1)))
                if get(f"{POE_ADMIN}.{port}") == 1:
                    print("PoE is on again.")
                    break
            except ConnectionError as e:
                print(f"  attempt {attempt + 1} to switch on: {e}")
            time.sleep(2)
        else:
            print(f"!!! Could not confirm that PoE on port {port} is ON again. Check it in the switch's web UI.")


def main():
    conn["ip"] = input("Switch IP: ").strip()
    name = input("SNMPv3 write user: ").strip()
    akey = getpass.getpass("Authentication password (SHA512): ")
    pkey = getpass.getpass("Privacy password (AES): ")
    conn["user"] = hl.UsmUserData(name, akey, pkey, authProtocol=hl.usmHMAC384SHA512AuthProtocol,
                                  privProtocol=hl.usmAesCfb128Protocol)
    answer = input("Port: ").strip()
    if not answer.isdigit() or int(answer) < 1:
        sys.exit("The port is a number.")
    port = int(answer)

    try:
        ifindex = get(f"{BASE_IFINDEX}.{port}")
        ifname = get(f"{IF_NAME}.{ifindex}") if ifindex is not None else None
        ifname = ifname.decode(errors="replace") if isinstance(ifname, bytes) else ""
        if ifname != f"0/{port}":
            sys.exit(f"Bridge port {port} is '{ifname}' on this switch, not 0/{port}. Nothing was changed; paste me this line.")
        before = tables()
        names = {int(k): v.decode(errors="replace") for k, v in walk(NAME).items()}
        pvid = get(f"{PVID}.{port}")
        neighbours = [v.decode(errors="replace") for k, v in walk(LLDP_NAME).items() if k.split(".")[1] == str(port)]
        print(f"\nPort {port} now: {describe(port)}")
    except ConnectionError as e:
        sys.exit(f"Reading failed, nothing was changed: {e}")

    untagged = sorted(v for v, b in before[1].items() if has(b, port))
    tagged = sorted(v for v, b in before[0].items() if has(b, port) and v not in untagged)
    if tagged or untagged != [pvid]:
        sys.exit("This is not a simple access port (tagged VLANs, or PVID and untagged VLAN differ). Take another port. Nothing was changed.")
    if neighbours:
        print(f"Careful, LLDP sees something on this port: {', '.join(neighbours)}")
        if not yes("Is it safe to take that off the network?"):
            sys.exit("Nothing was changed.")
    old = pvid

    print("\nVLANs on this switch:")
    for vid in sorted(before[0]):
        print(f"  {vid:>4}  {names.get(vid, '')}{'   <- now' if vid == old else ''}")
    answer = input("New VLAN for the port: ").strip()
    if not answer.isdigit() or int(answer) not in before[0] or int(answer) not in before[1]:
        sys.exit("That VLAN is not on this switch. Nothing was changed.")
    new = int(answer)
    if new == old:
        sys.exit("The port is in that VLAN already. Nothing was changed.")
    if input(f"Put port {port} from VLAN {old} into VLAN {new}? Type yes: ").strip().lower() != "yes":
        sys.exit("Nothing was changed.")

    start = time.time()
    try:
        move(port, new)
        if get(f"{PVID}.{port}") != new or describe(port) != f"PVID {new}, untagged in [{new}], tagged in -":
            raise ConnectionError("the switch does not report the port as asked")
    except (Exception, KeyboardInterrupt) as e:
        print(f"\nFAILED: {e or 'interrupted'}\nPutting the port back ...")
        try:
            move(port, old)
            sys.exit(f"Port {port} now: {describe(port)}")
        except ConnectionError as e2:
            sys.exit(f"!!! Could not put it back: {e2}\n!!! Check port {port} in the switch's web UI, it was in VLAN {old}. Nothing is saved.")

    print(f"\nPatched in {time.time() - start:.1f} s. Port {port} now: {describe(port)}")
    extra = differences(before, tables(), port, old, new)
    print("Nothing else changed on the switch." if not extra else "ALSO DIFFERENT from before:\n  " + "\n  ".join(extra))

    saved = False
    try:
        state = get(f"{POE_STATE}.{port}")
    except ConnectionError:
        state = None
    if state == 3 and yes("A device is powered on this port. Restart it now?"):
        poe_restart(port)
    if yes("Save the switch configuration (everything on the switch)?"):
        save()
        saved = True
    if yes(f"Undo: put port {port} back into VLAN {old}?"):
        move(port, old)
        extra = differences(before, tables(), port, old, old)
        print(f"Port {port} now: {describe(port)}")
        print("Everything is as it was before the test." if not extra else "DIFFERENT from before:\n  " + "\n  ".join(extra))
        if saved and yes("You had saved. Save again, with the old VLAN?"):
            save()


if __name__ == "__main__":
    main()
