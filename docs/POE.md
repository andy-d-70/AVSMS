# How to: restart a device by its PoE port, find a switch by its LEDs

Administrators can
- **Restart PoE**: switch PoE off for 5 seconds and on again at one port. So far for **some switch series** only.
- **Locate**: blink the LEDs of a switch for 10 seconds. Afterwards they are as before.
- **Dark mode**: switch the system, port and PoE LEDs off, and on again.

Locate and Dark mode appear on switches whose firmware has LED control; the app asks
the switch at every poll. They have not been watched on real hardware yet.

They are off until you set them up. The same setup also allows [patching ports](PATCHING.md).

## 1. On the switch

Web UI, *System > SNMP*, SNMPv3, a **user of its own** (not the polling or trap user):

| Field | Value |
|---|---|
| v3 access mode | read/write |
| Authentication protocol / key | SHA-512 / first password |
| Encryption protocol / key | AES-128 (`AES` in the app) / second password |

Then **save the switch configuration**, or the user is gone after a restart.

## 2. In the app

1. *Settings > Switches > Switch actions*: enter that user and both passwords, save.
2. On the page of the switch, card *Switch actions*: **Enable switch actions**. Repeat per switch. (**Disable switch actions** only stops this app from sending changes to the switch; the switch itself is not changed.)

If the switch's address changes later, enable the actions again.

## 3. Use

**Locate** and **Dark mode** are above the front panel. For a restart, click a PoE port and press **Restart PoE**. The app asks first, then shows when the port delivers power again.

**Several ports:** switch ☰ > *Restart PoE on ports*: tick, preview, confirm; one port after the other, with the progress
shown. Uplinks, link aggregations and ports without PoE are left out. How long the power stays off: *Settings > Switches*.

- Refused on links to known switches and on link aggregations. A switch the app does not know is not
  recognised: check what the port feeds.
- If "on" cannot be confirmed, the app says so and keeps trying for 10 minutes, also after a restart of the app.
- Every restart is in the journal with user, switch and port. Freezing the configuration blocks it.
