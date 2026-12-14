#!/opt/switch-overview/venv/bin/python
"""Capture SNMPv3 traps of one switch. Throwaway test tool, not part of the app.

Run with sudo on a machine the switch can reach. Asks for the v3 login, reads the
switch's engine ID, listens on UDP 1162 and writes what arrives to the screen and
to /root/trap-capture.txt. Passwords are not stored.
"""
import asyncio
import datetime
import getpass
import os
import sys

from pysnmp.carrier.asyncio.dgram import udp
from pysnmp.entity import config, engine
from pysnmp.entity.rfc3413 import ntfrcv
from pysnmp.hlapi.v3arch import asyncio as hl
from pysnmp.proto.api import v2c

PORT = 1162
OUT = "/root/trap-capture.txt"
AUTH = {"MD5": hl.usmHMACMD5AuthProtocol, "SHA": hl.usmHMACSHAAuthProtocol,
        "SHA256": hl.usmHMAC192SHA256AuthProtocol, "SHA512": hl.usmHMAC384SHA512AuthProtocol}
PRIV = {"DES": hl.usmDESPrivProtocol, "AES": hl.usmAesCfb128Protocol}


def log(text):
    print(text, flush=True)
    fd = os.open(OUT, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a") as f:
        f.write(text + "\n")


def choose(label, table, default):
    while True:
        value = input(f"{label} {'/'.join(table)} [{default}]: ").strip().upper() or default
        if value in table:
            return value


async def engine_id(ip, user):
    err, status, _, binds = await hl.get_cmd(
        hl.SnmpEngine(), user, await hl.UdpTransportTarget.create((ip, 161), timeout=3, retries=1),
        hl.ContextData(), hl.ObjectType(hl.ObjectIdentity("1.3.6.1.6.3.10.2.1.1.0")))
    if err or status:
        sys.exit(f"Switch did not answer the v3 query: {err or status.prettyPrint()}")
    return bytes(binds[0][1].asOctets())


def main():
    ip = input("Switch IP: ").strip()
    name = input("SNMPv3 user: ").strip()
    auth = choose("Authentication", AUTH, "SHA512")
    akey = getpass.getpass("Authentication password: ")
    priv = choose("Privacy", PRIV, "AES")
    pkey = getpass.getpass("Privacy password: ")

    user = hl.UsmUserData(name, akey, pkey, authProtocol=AUTH[auth], privProtocol=PRIV[priv])
    eid = asyncio.run(engine_id(ip, user))
    log(f"Switch answers. Engine ID: {eid.hex()}")

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    eng = engine.SnmpEngine()
    config.add_transport(eng, udp.DOMAIN_NAME,
                         udp.UdpTransport().open_server_mode(("0.0.0.0", PORT)))
    config.add_v3_user(eng, name, AUTH[auth], akey, PRIV[priv], pkey,
                       securityEngineId=v2c.OctetString(eid))

    def received(snmp_engine, ref, context_engine_id, context_name, var_binds, ctx):
        info = snmp_engine.observer.get_execution_context("rfc3412.receiveMessage:request")
        now = datetime.datetime.now().isoformat(timespec="seconds")
        log(f"\n== {now} trap from {info['transportAddress'][0]}, "
            f"level {int(info['securityLevel'])}")
        for oid, value in var_binds:
            log(f"  {oid.prettyPrint()} = {value.__class__.__name__}: {value.prettyPrint()}")

    def rejected(snmp_engine, point, variables, ctx):
        info = variables.get("statusInformation", {})
        log(f"!! a packet arrived but was rejected: {info.get('errorIndication', info)}")

    ntfrcv.NotificationReceiver(eng, received)
    eng.observer.register_observer(rejected, "rfc3412.prepareDataElements:sm-failure")
    eng.transport_dispatcher.job_started(1)
    log(f"Listening on UDP {PORT}. Ctrl+C ends.")
    try:
        eng.transport_dispatcher.run_dispatcher()
    except KeyboardInterrupt:
        log("Stopped.")
    finally:
        eng.transport_dispatcher.close_dispatcher()


if __name__ == "__main__":
    main()
