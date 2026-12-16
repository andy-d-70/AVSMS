#!/opt/switch-overview/venv/bin/python
"""Switch PoE off and on again at one port by SNMPv3. Throwaway test tool, not part of the app.

Asks for the switch, the v3 write login and the port, shows the port and changes nothing
before you answer "yes". Writes only pethPsePortAdminEnable. Nothing is stored.
"""
import asyncio
import getpass
import sys
import time

from pysnmp.hlapi.v3arch import asyncio as hl
from pysnmp.proto.api import v2c

ADMIN = "1.3.6.1.2.1.105.1.1.1.3.1."   # pethPsePortAdminEnable, 1 = on, 2 = off
STATE = "1.3.6.1.2.1.105.1.1.1.6.1."   # pethPsePortDetectionStatus
STATES = {1: "disabled", 2: "searching", 3: "delivering power", 4: "fault", 5: "test", 6: "other fault"}
OFF_SECONDS = 5
AUTH = {"SHA": hl.usmHMACSHAAuthProtocol, "SHA256": hl.usmHMAC192SHA256AuthProtocol,
        "SHA512": hl.usmHMAC384SHA512AuthProtocol}


def choose(label, table, default):
    while True:
        value = input(f"{label} {'/'.join(table)} [{default}]: ").strip().upper() or default
        if value in table:
            return value


async def request(cmd, ip, user, *binds):
    err, status, _, out = await cmd(
        hl.SnmpEngine(), user, await hl.UdpTransportTarget.create((ip, 161), timeout=3, retries=1),
        hl.ContextData(), *binds)
    if err or status:
        raise ConnectionError(str(err or status.prettyPrint()))
    return out


def read(ip, user, port):
    out = asyncio.run(request(hl.get_cmd, ip, user,
                              hl.ObjectType(hl.ObjectIdentity(f"{ADMIN}{port}")),
                              hl.ObjectType(hl.ObjectIdentity(f"{STATE}{port}"))))
    try:
        return int(out[0][1]), int(out[1][1])
    except Exception:
        raise ConnectionError(f"no PoE values for port {port}: {out[0][1].prettyPrint()}")


def write(ip, user, port, value):
    asyncio.run(request(hl.set_cmd, ip, user,
                        hl.ObjectType(hl.ObjectIdentity(f"{ADMIN}{port}"), v2c.Integer(value))))


def show(ip, user, port, label):
    admin, state = read(ip, user, port)
    print(f"{label}: PoE {'on' if admin == 1 else 'off'}, {STATES.get(state, state)}", flush=True)
    return admin


def switch_on(ip, user, port):
    for attempt in range(1, 6):
        try:
            write(ip, user, port, 1)
            if read(ip, user, port)[0] == 1:
                return True
        except ConnectionError as e:
            print(f"  attempt {attempt} to switch on: {e}")
        time.sleep(2)
    return False


def main():
    ip = input("Switch IP: ").strip()
    name = input("SNMPv3 write user: ").strip()
    auth = choose("Authentication", AUTH, "SHA512")
    akey = getpass.getpass("Authentication password: ")
    pkey = getpass.getpass("Privacy password (AES): ")
    port = input("Port [1]: ").strip() or "1"
    if not port.isdigit():
        sys.exit("The port is a number.")
    user = hl.UsmUserData(name, akey, pkey, authProtocol=AUTH[auth], privProtocol=hl.usmAesCfb128Protocol)

    try:
        admin = show(ip, user, port, f"Port {port} now")
    except ConnectionError as e:
        sys.exit(f"Reading failed, nothing was changed: {e}")
    if admin != 1:
        sys.exit("PoE is already off on this port. Nothing was changed.")
    if input(f"Switch PoE on port {port} off for {OFF_SECONDS} s? Type yes: ").strip().lower() != "yes":
        sys.exit("Nothing was changed.")

    try:
        write(ip, user, port, 2)
        show(ip, user, port, "After off")
        time.sleep(OFF_SECONDS)
    except ConnectionError as e:
        print(f"FAILED: {e}")
    except KeyboardInterrupt:
        print("Interrupted, switching on again.")
    finally:
        # also after an error: an unanswered "off" may still have reached the switch
        if not switch_on(ip, user, port):
            sys.exit(f"!!! Could not confirm that PoE on port {port} is ON again. Check it in the switch's web UI.")
    time.sleep(3)
    try:
        show(ip, user, port, "After on")
    except ConnectionError as e:
        print(f"PoE is on, but the last read failed: {e}")


if __name__ == "__main__":
    main()
