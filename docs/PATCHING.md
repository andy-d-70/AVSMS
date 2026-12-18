# How to: patch ports

Administrators can put access ports into another untagged VLAN and save the switch configuration. Beta, **some switch series** only,
off until set up.

## Set up

The same write user and per-switch switch as for [Restart PoE](POE.md): user in *Settings > Switches > Switch actions*,
then *Enable switch actions* on the page of the switch. Set the VLANs up on the switch first (web UI or Engage),
with their IGMP and QoS settings: the app never creates a VLAN.

## Use

1. **Patch ports** above the front panel. Click the ports, shift-click for a range, choose the VLAN, **Next**.
2. The preview shows every port: VLAN now, VLAN after, and whether the device on it is restarted (PoE). Nothing has
   happened yet.
3. **Patch and save**. The server patches the ports one after the other, restarts the devices, then saves. Wait for
   *Saved. You can unplug the switch.*

While it works, the popup shows each step with its time and the switch's answers, with a **Copy** button for a bug
report. It can be hidden in *Settings > Appearance > General options*.

**Undo** puts the ports of the last patch back. With *Patch only, I'll save later* the switch shows *Not saved* until
somebody presses **Save now**, and whoever patched is reminded.

## Good to know

- Only plain access ports: one untagged VLAN, no tagged ones. Links to known switches and link aggregations are refused,
  and so is a VLAN that is not on the switch or not on its uplink.
- After each port the app compares all VLANs of the switch with before. If anything but that port changed, it stops
  and does not save.
- A port that fails is put back and the rest is left alone. Nothing is saved after a failure, or while PoE of a port
  is not confirmed on again.
- Do not patch the port that the app's server or your own computer hangs on: the app cannot undo what cuts it off.
- **Saving stores the whole running configuration**, also what somebody else has changed and not saved.
- If Engage manages the switch with VLAN optimisation on, it decides which VLANs a switch carries; switch that off.
- Every port is in the journal: who, from which VLAN to which, and the save.
