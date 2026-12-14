# How to: traps on the switches

With traps a switch reports a change within seconds instead of at the next poll.
Tried with an M4250 (web UI).

## 1. In the app (once)

*Settings > Switches > SNMP traps*: tick *Receive traps*, enter a user name and two passwords
(8 characters or more), keep SHA512 and AES, save.

Traps are accepted only from the addresses of the switches in the app. To narrow this further, list
allowed addresses or networks on the card (e.g. the switches' management network); empty = no
further limit.

## 2. On each switch

Web UI, *System > SNMP*, SNMPv3:

**User**

| Field | Value |
|---|---|
| User name | as in the app |
| v3 access mode | read only |
| Authentication protocol / key | SHA-512 / first password |
| Encryption protocol / key | AES-128 (`AES` in the app) / second password |

**Trap receiver**

| Field | Value |
|---|---|
| User name | as above |
| Protocol | IPv4 |
| Address | the IP of the app's server |
| Security level | auth priv |

Then **save the switch configuration**, or both are gone after a restart.

## 3. Test

Unplug an unused port and plug it back in. Within seconds both show under **Events**.

Nothing there? The *SNMP traps* card says why:

| It says | Meaning |
|---|---|
| Not ready: a switch | the app cannot reach it with its polling login |
| from unknown addresses | the trap comes from another IP than the switch's in the app |
| outside the allowed addresses | the switch is not in the list on the card |
| with a wrong login | name, password or protocol differ |
| not encrypted | the receiver on the switch is not set to *auth priv* |
| nothing is counted | firewall (UDP 162), or the receiver is missing on the switch |
