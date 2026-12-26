# What's new

Shown in the program (click "What's new" next to the version in the top bar). For users, not
for developers: how to find and use what is new. Per release only things that need an
explanation; bug fixes and small changes are in CHANGELOG.md. Keep the heading of a release
exactly as its version (e.g. `0.1.5-beta`): the program opens the section of the running one.
Under it, a line `Released: 2026-12-09` gives the date shown next to the version.
Notes for what is not released yet go under `Unreleased`; rename it to the version at the release.

## 0.3.0-beta
Released: 2026-12-26

### Windows portable app (beta)
The same switch functions on one Windows PC, without installation. A tray icon starts and stops it, a short guide
leads to the first switch, and *Admin > Backup and import* takes the setup to the next installation. To update,
start the new version's `AVSwitch.exe` and answer *Yes*: it replaces the installed program and keeps the data.

Not in the Windows app: other users and roles, mail and Teams, messages, trap and syslog receivers, access from
other computers, HTTPS, scheduled backups to servers or shares, and the built-in update. Nothing is monitored while
it is closed.

### VLAN types and colours from the switch
Optional: enter a read-only user under *Admin > Baseline > SNMP*, *API user*, and try it with *Test*. An
administrator's *Refresh* then reads types and colours of NETGEAR AV Line switches.

### STP baseline
*Admin > Baseline > STP* says which client port settings the STP advisor checks. **It is empty at first**, so the
advisor no longer reports Root Guard, TCN Guard or unused ports until you tick them.

### Baselines and routers
Several named switch baselines, chosen per site or switch. The router page shows the neighbour table of a
MikroTik router.

## 0.2.9-beta
Released: 2026-12-24

### On the front panel
A blue arrow up marks the way to the network, a blue arrow down a link to another switch. Both follow
spanning tree: without a direction there is no arrow. An access point that says so over LLDP has its own
symbol at the port, in the port table and in the port details.

### Routers
*Declare link* in the router's menu (administrators) ties a physical router port to a switch port. Where the
switch hears the router on that port, it shows as uplink; where not, as standby link, also on the switch port.
RouterOS often names only its virtual interfaces, so declare the physical one.

### Discovery
*Don't ask again* stops offering a neighbour you will not add. Administrators restore it on the Sites page.

## 0.2.8-beta
Released: 2026-12-23

### On the switch
The switch ☰ now has *Enable or disable ports*, *Restart PoE on ports*, *Fan mode* and *Event log*; a port's details have
*Description*, *Cable test* (the link is down during the test) and
*Disable port* / *Enable port* (never an uplink). They need switch actions enabled for that switch.

### Sites and inventory
The site ☰ adds, replaces or removes a tag. Inventory > Switches has *Refresh* and *Group by site*.

### Backups
*Admin > Security* has *Backup now*, *Download*, *Upload and check* (the page then shows the restore
command), *Delete* and *Delete all but the newest*. A new installation asks whether to restore a backup:
copy the file to the new server first.

## 0.2.7-beta
Released: 2026-12-20

### New address
The project is now at **github.com/andy-d-70/av-switch-management**.

### Routers, menus and messages
The envelope opens Intercom in a window over the page you are on. Routers with VRRP: open the
router, ☰, VRRP backup router. The ☰ menu is now on the front panel of every switch. The messages window lists messages only:
write with its buttons, and choose what you get under your name (top right) > Message settings.

### SNMP settings per switch
A switch's ☰ menu, "SNMP settings" (administrators): type them or copy them from another switch.
They are tried against the switch before they are saved, so one switch after the other can be
moved to a new community or to SNMPv3.

### Device list
Inventory, Devices: every device is reachable, 10 to 100 per page. Type in "Vendor" to see one
vendor's devices; the box beside it searches everything.

### Switch baseline
Admin, Baseline: say what every switch should be set to (NTP, syslog, time zone, contact and so
on), then search a switch and compare. With SNMPv3 write access and "Allow corrections" the
differences can be written; they can also be accepted with a reason. New and not yet verified on
all hardware: look at the popup that shows every value read and written.

### STP advisor
Admin, STP advisor: each linked network as a tree with recommended priorities, and the issues of
every switch. Search a switch on top, or click the amber STP mark next to a switch's name. On a
switch you may write to, client ports can be set one at a time. Links between switches are shown
as advice only. Ports without a link, such as spares, can be acknowledged with a reason: they stop
counting until a link comes up or you take it back. Nothing is saved on the switch until you save.

### VLAN links
Admin, VLAN links: where the two ends of a link carry different VLANs. Missing tagged VLANs can be
added on ports in general mode.

### Device types
Administrators, Inventory, Devices: filter by vendor, check the number, select them and set a type,
for example AP. The type stays with the device when it moves and is shown on the switch page and in
the STP advisor.

### Syslog for debugging
Admin, Syslog: off by default. The program receives the messages of your switches and keeps the
last 2 hours; search a switch there to read and copy what it sent.
While it is on it is part of the baseline, next to your other syslog servers.

### Routers and racks
A router looks like a switch, in Sites and on its own page: one port per interface, green where
the link is up. On its page, point at a port for its details; uplinks are blue, standby links amber,
and both are listed below. The router's menu is on the front panel. Its
menu offers "Declare standby link" (administrators), for a link SNMP cannot see. In a rack, a
device can be copied.

## 0.2.5-beta
Released: 2026-12-18

### The project has a new address
It is now at **github.com/andy-d-70/av-switch-management**. The update check of this version asks there.

### Map: standby links and shared addresses
A link that SNMP cannot see, such as a standby uplink, can be declared by an administrator: menu of the router, **Declare standby link …**. It is dashed, and red when one of its two ports has no link. A shared VRRP or CARP address is no longer taken for a device of its own. A router that sits between switches is drawn on its own level, below the core.

### Lists and tables
**Inventory > Vendors** shows vendors and neighbours as a list with site filter, columns, sorting, PDF and CSV. In large tables a column can be narrower than its text; double-click a heading to fold it, **Restore default view** brings everything back.

### Racks
A rack can also hold devices that are not polled (server, firewall, patch panel …). **Batch add** puts several in at once, and a rack made smaller lets you move what no longer fits in the same step. Every rack has a ☰ menu.

### Intercom
Tick several messages to acknowledge or delete them together.

## 0.2.4-beta
Released: 2026-12-17

### What each poll costs
**Admin > Server status** has a new folder, **Polling: time per table**. It shows how long each SNMP table takes in a poll (average and slowest, rows, and the share of all), from the last poll of every switch. It fills with the first poll after the program starts and keeps nothing on disk. This is the first step towards reading rarely changing data less often: the numbers show where the time goes.

## 0.2.3-beta
Released: 2026-12-17

### Folders on the switch page
The page of a switch is shorter now. The front panel is always open; **Ports and devices** is open; **Events of this switch**, **Changes**, **Switch details** and, for administrators, **Port restrictions, switch actions and alerts** are closed folders. A folder stays as you left it in this browser. The connected devices moved into the ports: the table has a **Devices** column, one search box filters ports and devices, and a click on a port shows its devices below the table.

### Folders on the Users page
**Users and roles** is one open folder. Roles, **VLANs per user and VLAN groups**, Sign-in, Features for users and Login networks per user are closed folders.

### Fixes
Saved map views can be recalled again by clicking their name. The explanation of a single sign-on field floats as a bubble and no longer changes the size of the field.

## 0.2.2-beta
Released: 2026-12-17

### New menus
**Admin** has a new page, **Alerting**: alerts, messages and the SNMP traps. **Users** now holds everything about who may sign in and do what: sign-in (LDAP, single sign-on), VLAN groups, features for users, login networks per user. **Security** keeps lockout, failed logins, open sessions, network access, syslog and backups. The **Inventory** menu reads *Switches*, *Vendors* and *Devices*; the switch list has a vendor column and one button per vendor, and *Devices* lists all client devices with the FreeRADIUS export always at hand.

### Saved map views
On the map, **Views** keeps up to three views with a name of your choice: the sites, the centre switch with its hops, the highlighted VLAN, the checkboxes and the zoom. **Save here** stores what you see now, the name recalls it.

### Events on the switch page
The page of a switch shows what happened to it in the last 24 hours, and marks ports with an event in the last 10 minutes. **All events of this switch** opens the Events page for that switch.

### VLAN colours and the map window
A colour you changed by hand can go back to the imported one (the arrow next to the default one). The map window after signing in has a tick **Show this map at the next login**, and it no longer opens when you sign in again after an automatic log out.

### Fewer questions, more help
Administrators are no longer asked for their own password. The single sign-on settings explain every field (hover over, or tap the info mark), with the values for Microsoft Entra ID.

### Updating the program
The installer looks for news first and writes nothing while it does. If nothing is newer it asks whether to go on, and Enter stops. The development version (commits after the last release) is a separate choice, never recommended.

## 0.2.1-beta
Released: 2026-12-17

### Updating the program
The installer compares the installed release with the available ones and recommends one: the newest stable release, or the newest pre-release while no stable one exists. If you already run the newest stable release, it recommends staying. You decide. It also checks the permissions of the whole installation and warns, without changing anything.

### Locate
**Locate** now blinks the LEDs every 2 seconds for 10 seconds and shows its progress in a window. The LEDs are set back afterwards.

### Large installations
Device search and the neighbour names no longer slow a page down. The warning that polling takes too long comes earlier and says what to do.

## 0.2.0-beta
Released: 2026-12-16

### Patch ports
Administrators put ports into another VLAN: **Patch ports** above the front panel of a switch, click the ports, pick the VLAN, **Next**, **Patch and save**. You see before and after first, devices on PoE ports are restarted so they come up quickly, and **Undo** puts it back. Beta, some switch series only, and off until it is set up: *Settings > Switches > Switch actions*, then switch it on per switch.

### Restart a device over PoE
A camera or access point hangs? Click its port, **Restart PoE**. Same setup as patching.

### Blink some lights
**Locate** blinks the LEDs of a switch for 10 seconds so you find it in the rack, **Dark mode** switches them off. Needs a firmware with LED control. Not on every model.

### Switches tell you at once
With SNMP traps a lost link or PoE change arrives in seconds instead of at the next poll. You can be alerted about uplinks that stay down, ports that flap, or your own ports.

### Intercom
The envelope in the top bar: users ask the administrators for access or report a problem, administrators answer or announce something to everybody.

### Settings are in the browser
Sites, switches, SNMP, LDAP, single sign-on, backups and more are on the **Settings** page. `config.yaml` is copied over once at the first start.

## 0.1.12-beta
Released: 2026-12-11

### New top bar
**Inventory** (with Vendors), **Admin** and your name are menus now. The buttons stay in the same place on every page and on phones.

### Network page
**Server status** shows the server only. Switch warnings, spanning tree, IGMP and the figures per switch are on **Network**.

### Map
Switches of one site stand together; sites that share a switch sit side by side. A switch linked to two cores shows both cables. Routers and firewalls are in a row above the cores (**Routers** tick box). A saved arrangement keeps your positions until you press **Tidy up**.

### Routers (MikroTik, pfSense)
Add them like a switch. With VRRP or CARP, add each router's own address, not the shared one. pfSense is not tested yet.

### Inventory
Comments on switches (written by administrators). Tick rows to comment, **Hide** or **Show** several; what you hide stays hidden for you only. New: PoE columns, and **NetBox export** for its bulk import (administrators).

### PoE
The Sites page shows PoE budget, use and free power per site and in total.

### Tag order
Administrators: **☰** next to **Tags** on the Sites page, then drag.

### Unsaved changes
Leaving a page with typed but unsaved changes asks first.

## 0.1.11-beta
Released: 2026-12-11

### Vendors and Inventory per user
Users no longer see the Vendors pages by themselves: an administrator ticks **Vendors** or **Inventory** per user on the **Security** page. Users see only their sites and VLANs.

### Comments on devices
The lists of devices (Vendors, Inventory) have a **Comment** column. Tick several devices to give them all the same comment. You can change your own comments; an administrator's comment is read only for users. A comment stays with the MAC address.

### Export to FreeRADIUS
Administrators tick devices, choose how the MAC address is written (as the switches send it) and optionally a VLAN, and get a users file for MAC authentication. Check the selection: MAC addresses are easy to copy.

### Simulate a user
**Users** → **Simulate** shows everything as that local user sees it. The orange bar says who you are looking as; **Stop** ends it. Nothing can be changed meanwhile.

### Column widths
Drag the line at the right of a column heading; double-click it to go back.

## 0.1.10-beta
Released: 2026-12-11

### Port details
Every port of a switch now shows the same lines, with "–" where there is nothing. Point at a long value to read all of it.

## 0.1.9-beta
Released: 2026-12-11

### German
The button **EN** next to light/dark switches the language. It is remembered for you. Texts the server writes about your network (spanning tree and IGMP advice, hardware problems), PDF/CSV exports and the logs are still English.

### Freeze the configuration
Administrators have a **lock** in the top bar. Closed, nobody can add, move or change anything; looking, acknowledging and ending sessions keep working. Closing and opening it asks for your one-time password, or your password if you have none. In return, other administrator changes no longer ask for your password.

### MikroTik routers
Routers are found and added like switches (**Add switch** or **Discover**, administrators): no editing of config.yaml. Click a router tile to see its interfaces. Any MikroTik running RouterOS is shown this way.

### Your own map view
**Save view** on the map now saves for you only, and everybody can use it. A view an administrator saved earlier stays the starting point until you save your own.

### Status page
The sections are folders, closed at first. A dot says that something inside needs a look: yellow for a warning, red for a failure. The site list on the left has the same dots.

### Inventory
**Inventory** in the top bar (administrators): model, serial number and firmware of all switches, as a list, PDF or CSV.

### Screen sizes
**Settings** shows which screen and window sizes are used here and how tall the pages get, without names or addresses.

### New name
Switch Overview is now the **AV Switch Management System**. A title you chose yourself stays.

### Settings
Administrators find **Settings** in the top bar: colour tags, VLAN groups, general options, device search, mail and the login page text moved there from **Users**. The light/dark button is now next to **Log out**.

### Journal
**Journal** (administrators) now records who signed in and out, failed sign-ins with the address, and every change. Search by user or address, filter by action, download as CSV. Entries are kept for 90 days; you can change that on the same page.

### Syslog export
On the **Security** page, give your syslog server, port and transport (UDP, TCP or TLS) and use **Send test message**.

### Acknowledge all
Click the heartbeat line in the top bar, then **Acknowledge all**: what is listed stays quiet until something new turns up. Server warnings can also be acknowledged one by one.

### Security page
Administrators find **Security** in the top bar. It shows from where logins are allowed, the login lockout, login networks per user, all open sessions and the state of the backups. If a change would lock you out (for example your own address is not in the list), the page asks before it saves.

### Login networks per user
On the Security page, limit a user to addresses or networks, e.g. **alice** only from 192.0.2.0/24. A login from anywhere else is refused like a wrong password. Saving ends the user's sessions from other addresses at once. Users without a list may log in from all allowed clients as before.

### Login lockout, failed logins and open sessions
The number of wrong passwords before a lockout and its duration can be changed on the Security page; "Back to config.yaml" restores the server's setting. "Failed logins" shows which user names and addresses are locked right now — "Unlock" lets a colleague in again at once — and the latest failed or refused logins. The list of open sessions shows who is logged in from where; "End" logs a session out.

### Factory SNMP community
The heartbeat warns when switches still use the community `public` or `private`: anyone on the network can read them. Set your own on the switch and in config.yaml, or use SNMPv3.

### Encrypted backups
Every update now makes a backup first; if that fails, nothing is changed. Scheduled backups go to a local folder, an NFS mount, a server by scp or an SMB share. They are encrypted with a password you choose on the server (`install.sh --setup backup`); **without it no backup can be opened**, so keep it safe. Each backup is opened and checked before it is copied. Restore with `install.sh --restore FILE`; a new installation can start from a backup.

### Routers on the map
MikroTik RouterOS routers appear as tiles and on the map.

## 0.1.8-beta
Released: 2026-12-10

### VLAN groups
Administrators can define named sets of VLANs on the Users page — for example **audio-vlans = 10, 11, 12, 50** or **lighting-vlans = 20, 21**. Use a group name instead of typing individual IDs in the "VLANs per user" table. As you type in the picker, matching group names and VLAN names appear in a dropdown — click one to append its IDs. Add a new VLAN to a group and every user who references that group picks it up automatically.

### Move switches between sites by dragging
On the Sites page, grab any switch tile and drop it onto another site's title row. A confirmation dialog appears before the move. Requires discover rights on both sites. Config.yaml-only switches cannot be moved this way.

### Right-click on a site
Right-clicking anywhere on a site row opens a context menu with the same options as the ☰ site menu: New site, New subsite, Rename, Discover, Delete/Remove.

### Sidebar: expand or collapse all sites
Two small buttons next to "Sites" in the left sidebar expand all sites at once (▼▼) or collapse them all (▶▶).

### Move a switch from the switch page
On a switch's own page, a "Move to …" dropdown appears in the breadcrumb for users with discover rights, listing all other sites they can move to.

### Vendors link on the Sites page
A "Vendors" button in the Sites toolbar goes straight to the Devices by vendor page.

### OTP exempt for selected users
Administrators can exempt individual users from the one-time-password requirement — useful for service accounts and users whose hardware tokens are managed elsewhere. The toggle is on the Users page next to "Reset OTP"; the site-wide `auth.otp` setting is unchanged for everyone else.

### Admin journal
A new **Journal** page (top bar, admins only) shows an append-only log of admin actions: who added, changed or deleted a user, and who reset or changed the OTP exemption of a user, and when. The log cannot be edited or deleted.

### Search devices by vendor pattern or neighbour
On "Devices by vendor" (VLANs page, or type `vendor acme` in the search box) the box takes a pattern: several vendors with `,` or `|`, `*` and `?` as wildcards, and a leading `-` to leave one out, for example `acme, axis*, -axis bar`. Switch the box to "Neighbour" (or type `neighbour core*`) to list the devices behind an LLDP neighbour; neighbour names in the list are links to that search.

### Unplugged devices leave the lists
Devices that are no longer on a switch (about 40 minutes without a sighting) no longer show in a switch's device list, the VLAN trace or the vendor lists. The device search still finds them, with where they were last seen, for the usual 7 days. In "Devices by vendor" a click on a column header sorts the list, and a device without a name shows as "<Vendor> device".

### IGMP snooping on the Status page
Administrators see, per switch, whether snooping is on, in how many VLANs, which VLANs have a querier, which ports are static multicast router ports and how many groups were learnt, plus advice: no querier anywhere, snooping off, VLANs without snooping, a switch probably behind a client port. Read only.

### More spanning tree advice for client ports
The advice now also says where BPDUs keep arriving (a small switch or a device with its own spanning tree behind a client port), edge ports without BPDU Guard, ports with Auto Edge off and ports with BPDU Filter on (a loop behind them would go unseen). BPDUs are counted for MSTP, RSTP and STP, not only RSTP. Still read only, administrators only.

### One-time passwords
Password users now need a one-time password from an authenticator app of their choice (Microsoft Authenticator, Google Authenticator, Aegis, 1Password …). A yellow note counts down 5 logins without one; after that it is set up at login: scan the QR code, enter the code, keep the backup codes. "One-time password" in the top bar sets it up earlier or makes new backup codes. Lost phone: an administrator resets it under Users. Single sign-on users keep the provider's second factor. The setting is `auth.otp` (required, optional or off).

### Root Guard on the root port, MLD
The spanning tree advice warns when Root Guard is set on the port that leads to the root. The IGMP card also shows MLD (IPv6) snooping and, where the switch reports them, router ports from the standard table. Router ports learnt from queries have no table in the NETGEAR MIBs.

### Offline switches
A switch that stops answering is asked again after 2 minutes, then at the normal interval. Its tile and page say when it was last checked.

### Acknowledge a switch that is offline
A switch that does not answer pulses red on the Sites page. Planned outage? Click "Acknowledge until it answers" on its tile, on its page, or in the list behind the pulse in the top bar: it stays red but stops pulsing and no longer turns the top-bar pulse red. When the switch answers again the acknowledgement ends by itself.

### Spanning tree advice for client ports
The advice on the Status page now also looks at the ports devices are plugged into: ports that do not act as edge ports (a switch or a loop behind them, or Auto Edge off), ports that received spanning tree messages, ports without Root Guard or TCN Guard, and unused ports that are not shut down. The last three follow one baseline (Root Guard and TCN Guard on every client port, unused ports shut down). The meaning of the columns is inferred; check an advice before acting on it.

### Saved lists
"Save this search" under the list keeps the search and its VLAN under a name. Recalling it runs the search again, so the result is always current. Lists are private; administrators can share one with everybody.

### Tags that follow a vendor
Next to each colour tag (Users, Colour tags) administrators can enter a vendor pattern. Devices of matching vendors show the tag's dot in the device lists and in Connected devices. It only colours; it gives nobody more rights.

### Click a link on the map
The box of a clicked link now stands next to the click. If spanning tree blocks the link, it says at which switch and port (click it to open the switch). If the two ends carry different VLANs (the ⚠ mark), it lists those VLANs with how each end has them: untagged, tagged or not on the port. Click a VLAN to trace it. Users with a VLAN list only see the VLANs they are allowed to.

### Cores on a site's map
When the map shows one or a few sites, the cores and aggregates of other sites that join your switches into one network now appear dimmed, so the map is not a heap of islands. "Show core" hides them.

### Spanning tree advice
Administrators find "Spanning tree advice" on the Status page. It reads what the switches reported (bridge priority, root, blocked ports) and the links between them, and suggests what to improve: make the best connected switch the root, set a backup root, break ties between equal priorities, and use the faster link instead of a blocked one. It only advises; nothing is changed on a switch. The NETGEAR table behind it is not verified on every model, so check an advice before acting on it.

### On a phone
The pages, tables and dialogs fit a narrow screen. On the map one finger moves it and two fingers zoom. Not yet tried on every phone: tell us what looks wrong.

### Filter the Sites page by tag
If sites or switches carry colour tags, a row of tags appears above the list. Click one or more: only what carries them is shown (a tag on a site covers its switches and subsites). "Show all" clears the choice.

### Tags for groups
Administrators can give a colour tag to an LDAP or SSO group (Users, Colour tags, "Members of a directory group"). Its members see what carries the tag, in addition to their own sites, and can only look.

### Trace a VLAN from the top bar
Type a VLAN number into "Trace VLAN" in the top bar and press Enter. On the trace page, "Map" in the View switch shows the map of all sites with the VLAN highlighted; "← VLAN N" on the map leads back with your filters still set.

### Devices by vendor
Every device the switches have seen has a vendor (from its MAC address), shown as an icon. Click the vendor name in "Connected devices", or type `vendor acme` in the search box, or open "Devices by vendor" on the VLANs page. You get a list of all devices of that vendor: switch, port, VLAN, name, address. Pick one VLAN or all of them, filter by text and sort the list. "Map" shows the switches that have such devices; "← Devices: …" on the map leads back with your choices still set.

### More filters in the VLAN list
On the page of a VLAN you can now also filter by link (up or down), ports with a client, without a client, or empty (no link, no client), ports that deliver PoE, with or without a description and with or without an LLDP neighbour. Type a vendor or an address in the text field to find its ports. Sort by description, device, neighbour, link speed or number of VLANs. A trunk shows how many VLANs it carries.

### Lists as a handout
"Handout (PDF)" on the page of a VLAN and on the device list prints exactly what you see, in the order you chose, with the filters written on the sheet. Long lists run over several pages with the column heads on each page. Paper size and colour are the ones you chose for the switch handout.

### The neighbour of a port, always in the same place
The details next to the front panel always show the same eight lines for the neighbour: name, its port, address, MAC address, vendor, DNS name, its description and the connection (trunk with the number of VLANs). What is not known stays blank, so the panel does not jump from port to port. If there is no LLDP neighbour but the address table has seen one device on the port, that device is shown.

### A sensible map for users who see only some sites
If someone may not see all sites, the map still shows the core and aggregate switches that join the switches they do see, so it is not a heap of separate islands. Those switches are drawn dashed with their name and their links only: no model, address, VLANs, ports or state, and they cannot be opened. Only the cores that are really needed to join the visible switches are shown, not every neighbour. The server leaves out everything else: nothing more of them is sent to the browser.

### Your own heading in the top bar
The heading administrators set for the login page (Users, Login page) now also replaces the title in the top bar. Without a heading the normal title stays.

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
Temperature, fans, power supplies and SFP light levels of a switch are read and flagged when something is wrong.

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
