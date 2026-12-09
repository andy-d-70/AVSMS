# What's new

Shown in the program (click "What's new" next to the version in the top bar). For users, not
for developers: how to find and use what is new. Per release only things that need an
explanation; bug fixes and small changes are in CHANGELOG.md. Keep the heading of a release
exactly as its version (e.g. `0.1.5-beta`): the program opens the section of the running one.
Under it, a line `Released: 2026-12-09` gives the date shown next to the version.

## 0.1.7-beta
Released: 2026-12-09

### Notes on VLANs
Open a VLAN (VLANs, click one). Administrators write a short note there: what the VLAN is for. Everybody who sees the VLAN reads the note on that page and in the VLAN list, and the VLAN search finds notes too.

### Only some VLANs for a user
Administrators open Users, "VLANs per user", and write the VLANs a viewer may see, for example 1, 10-20, 100-120. That viewer sees nothing else: not on the ports ("+3 hidden"), not in the VLAN list, the map, the colours, the changes or the device list. Empty means all VLANs. Administrators always see everything.

### The VLAN glows on the map
Highlight a VLAN on the map: its switches, links and end devices glow in the VLAN colour, and the others step back.

### Connected devices of a core switch
A link to another switch learns every device behind it. These are now one line per link ("11 devices behind Core2") with Show and Hide. The neighbouring switch's own addresses are not listed as devices any more.

## 0.1.6-beta
Released: 2026-12-09

### Handout as a PDF
The "Handout" button now makes a one-page PDF: the front panel, a short VLAN legend and one line per port. Neighbouring ports with the same VLANs are joined into one line, for example "9-13"; a port with a neighbour on the cable (an uplink to another switch) always keeps its own line. Next to the button you choose, for this browser, the format (PDF in A4, A3, Letter or Legal, or a PNG picture) and the ink (colour or black and white). Administrators set the defaults under Users, General options. File name and sheet carry the date and time.

### Colour tags
Administrators make tags with a colour (Users page, Colour tags), put them on sites and switches, and give them to users. A tag shows as a small coloured dot. A user who has a tag also sees what carries it, in addition to their own sites, and can only look.

### Automatic colour mode
The colour button in the top bar now goes round: automatic (follows your device or browser), light, dark.

### Names and icons of connected devices
The list of connected devices shows the DNS name next to the IP address, an icon with the vendor, and the port on the neighbour's side. Administrators can switch the DNS names off (General options).

### Devices that are not switches
Routers, servers and other devices found by discovery are shown to administrators only. They can fade them out with "Fade other devices" on the map and on the discovered list.

### This window
"What's new" next to the version explains the new parts of the running release. Administrators have a "Debug: colour source" tick on a VLAN page that shows where the colour of that VLAN is defined.

## 0.1.5-beta
Released: 2026-12-07

### Where does a VLAN go?
Open "VLANs" and click a VLAN: you see every switch and port it is on, untagged or tagged, trunks and uplinks included, and the switches it is not on. Narrow it down with the filters (untagged or tagged, trunks, link up, any text). In the search box at the top you can type "vlan 17" to go straight there. "Show on map" draws it on the topology map.

### Find a device
Press / or click the search box and type a name, IP address, MAC address or vendor. Choose a hit and the switch opens with a yellow arrow at the port the device is on.

### Devices connected to a switch
A switch page lists what hangs off it: the neighbours it sees by LLDP and the devices found in its MAC table. Click a line to select its port.

### Handout of a switch
The "Handout" button on a switch page downloads a picture with the front panel, the VLANs and the port descriptions, for people who patch cables.

### Map of several sites, and a picture of the map
On the map, choose which sites to show (one, several or all). "Snapshot" saves the part you see as a picture.

### Live view and change history
On a switch page, "Live" reads the switch again every 10 to 60 seconds, so you see a change at once. The "Changes" list shows what differed since the poll before (VLANs and port settings).

### The pulse in the top bar
Click it to see which switches are offline or report a hardware problem. A hardware message that is known and harmless can be acknowledged, so it stops counting.

### More about each port
The port details show link aggregation (which ports are bundled), error counters and the PoE power budget of the switch.

### VLAN colours
Administrators can click the colour box of a VLAN on the "VLANs" page to choose its colour.

## 0.1.4-beta
Released: 2026-12-07

### Find devices by MAC, IP, name or vendor
The search box also finds client devices, not only switches: it tells you the switch, port and VLAN.

### Hardware health
Temperature, fans, power supplies and SFP light levels of a switch are read and flagged when something is wrong (best tested on M4350).

### One switch in several sites
A switch can be shown in more than one site: use "Also show in" in its menu.

### Sites with subsites
A site can contain subsites. Whoever may see a site also sees its subsites.

### The map in tiers
The map arranges switches in tiers from the core outwards. Click a switch to look at it in a window, or walk along the cables with the arrow keys. "Full screen" gives the whole window to the map.

### Autodiscover
Find switches that are not in the list yet: follow the neighbours hop by hop, or scan a network range. Found devices can be looked at and added to a site.

### Password reset by mail
If an administrator has set up mail (Users page), people with a local login can reset their password by themselves.

## 0.1.3-beta
Released: 2026-12-07

### Roles
Administrators give people more than looking: disable switches, discover and add switches, set VLAN colours, each for chosen sites. Everybody else only sees the sites selected for them.

### Single sign-on and directory login
Log in with your company account (Microsoft Entra ID, or LDAP) when an administrator has set it up.

### Dark mode
The button in the top bar switches between light and dark.

### Disable a switch
A disabled switch is not polled and is greyed out; use it for equipment that is switched off for a while.
