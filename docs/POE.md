# How to: restart a device by its PoE port

Administrators can switch PoE off for 5 seconds and on again at one port. It is the only thing the app
writes to a switch, and it is off until you set it up. So far for the **M4250** only.

## 1. On the switch

Web UI, *System > SNMP*, SNMPv3, a **user of its own** (not the polling or trap user):

| Field | Value |
|---|---|
| v3 access mode | read/write |
| Authentication protocol / key | SHA-512 / first password |
| Encryption protocol / key | AES-128 (`AES` in the app) / second password |

Then **save the switch configuration**, or the user is gone after a restart.

## 2. In the app

1. *Settings > Switches > Restart PoE*: enter that user and both passwords, save.
2. On the page of the switch, card *Restart PoE*: **Switch on for this switch**. Repeat per switch.

If the switch's address changes later, switch it on again.

## 3. Use

Click a PoE port and press **Restart PoE**. The app asks first, then shows when the port delivers power again.

- Refused on links to known switches and on link aggregations. A switch the app does not know is not
  recognised: check what the port feeds.
- If "on" cannot be confirmed, the app says so and keeps trying for 10 minutes, also after a restart of the app.
- Every restart is in the journal with user, switch and port. Freezing the configuration blocks it.
