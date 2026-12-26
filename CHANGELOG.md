# Changelog

Per version: `+` feature added, `-` bug fixed, `~` change. One line each.

## 0.3.0-beta (2026-12-26)

**New: AV Switch Management System for Windows (beta).** Take the app with you: unzip, start `AVSwitch.exe`, and a
tray icon and a short guide lead to your first switch. No server, no administrator rights. Run it from the folder for
a day, or install it for your user and update it later with your data kept. Export your setup to one encrypted file
and import it into the next installation, a Linux server's backup included.

**Not in the Windows app** (it is made for one person on one PC; use the Linux server for these):

- user accounts, roles, single sign-on and LDAP: there is one local user, `admin`
- mail and Teams notifications, password reset by mail, messages between users, bug and feature reports
- SNMP trap receiver, syslog receiver and syslog forwarding
- access from other computers, HTTPS and the Security page
- scheduled backups to NFS, SCP or SMB destinations (instead: a folder, daily while the app runs)
- the setup check and the built-in update (instead: start the new version and answer *Yes*)
- vendor names, unless you put the IEEE list into `data\oui.txt`
- monitoring while the app is closed

The program is not signed, so Windows may warn at the first start. There is no Mac version yet.

```
+ MikroTik: the router's own neighbour table shows per port on the router page
+ Access point symbol also for a device an administrator typed as AP (administrators)
+ Baseline: several named switch baselines with a default, chosen per site or switch
+ STP advisor: a priority recommendation can be ignored, with a note, and shown again
+ API user (optional, read only): VLAN types and colours are read from a NETGEAR switch on Refresh, with a Test button
+ Windows portable app with tray icon and first-steps guide (beta, unsigned)
+ Windows portable app: export and import of the setup, backups into a folder; server features left out
+ Windows app: install or update into one folder of the user, data kept; or run from the unzipped folder
+ STP baseline for client ports (Admin > Baseline > STP), check only, empty until you fill it
- Discover all neighbours of a switch: Don't ask again was missing
- A saved copy of the old login page subtitle stayed after the update
- SFP: an old receive level was shown next to "signal lost" or after a link change
- A site with no switches said all reachable
~ STP advisor: client port settings are checked only as the STP baseline says (was fixed in the program)
```

## 0.2.9-beta (2026-12-24)

```
+ Discovery: Don't ask again for a neighbour; administrators restore it on the Sites page
+ Front panel: a blue arrow down marks links to other switches
+ Access point symbol on the front panel, in the port table and in the port details
+ A declared standby link shows on the switch port too, marked as declared by hand
+ Declare a link for a router the switch already sees: it then shows as uplink on the router's physical port
- Devices of a switch: the access point symbol was missing
- Switches and access points were not recognised from LLDP where the switch sends the capabilities in two bytes
- Port details: MAC and vendor were blank for a neighbour that writes its MAC as text
- A port that is disabled or has no link still showed the device seen there before
~ Router menu: "Declare standby link" is now "Declare link"
~ Login page and mail subtitle: AV Switch Management System
```

## 0.2.8-beta (2026-12-23)

```
+ Vendor list opened from a port: a yellow arrow points at the device you came from
+ Switch view: a blue arrow marks the current uplink port(s), all members of a link aggregation
+ Security page: download the backups on this server, upload one to restore it; Backup now there too
+ Installer: a new installation can restore a backup, also with --restore
+ An uploaded backup is deleted after its restore, or with Delete upload
+ Security page: delete a backup on this server, or all but the newest
+ Backup now, with the result in a popup; a destination "folder on this server" gets the default folder
+ SNMP traps: the last traps received, and why one was refused
+ Installer: offers to open UDP 162 for SNMP traps from the switch network (ufw)
+ RouterOS version of MikroTik routers, on the tile and the router page (not yet verified on hardware)
+ Screen sizes (debug options): when a size was seen last
+ Port details: Disable port / Enable port
+ Hint where a switch has older firmware or boot code than another one of its series (site list, tile, switch view)
+ Switch ☰ (administrators): Rediscover switch, SNMP debug
+ Switch view: PoE watts and fault per port, CPU and memory
+ Switch ☰ (administrators): restart PoE on several ports, fan mode, event log
+ Port details (administrators, switch actions enabled): set the description, cable test
+ Settings: how long a PoE restart keeps the power off
+ Site ☰ (administrators): add, replace or remove a tag of the site
+ Inventory > Switches: Refresh button (ticked sites, or all) and Group by site
+ Switch view: firmware and boot code next to the SNMP version
+ Switch ☰: Enable or disable ports (administrators): preview first, never an uplink (the whole request is refused), journaled
+ Site ☰: SNMP access of the switches: apply an SNMP profile to all or chosen switches, tested first, only the working ones are changed
+ Network scan and manual add: choose an SNMP profile (a profile in use by an added switch cannot be deleted)
+ Admin > Baseline: SNMP: the default profile can be edited there too (the Settings card points to it)
+ Admin > Baseline: SNMP: named SNMP profiles (the config-file default always listed), copy, rename, delete, "in use" list per profile
+ SNMP settings of a switch: Test button (read, then the location written back unchanged) with ok / not ok per step, no secrets shown
+ Switch view: SNMP version (v2c or v3) shown next to temperature and PoE (administrators)
+ SNMP settings of a switch: use an SNMP profile (or the default), then Test and Save
- Installer: a first installation with nothing newer no longer asks, where Enter stopped it
- After disabling or enabling ports, link, PoE and neighbour are read again for a minute; a disabled port shows neither neighbour nor power
- Router: its uplinks and standby link are coloured in the site list too; the port details no longer jump
- A neighbour's port number is shown rather than the description typed on that port
- A wrong SNMP protocol name in config.yaml is reported as such
- Vendor list: no stray "null" under the table
- Site list: a row could run past the right edge of a smaller window
- After enabling a port the link is read again within seconds, not at the next poll
- A port change no longer waits for a running poll of the switch
- A switch that does not deliver a table is said so; without the interface types the ports are found by their names
- Baseline: NTP and syslog servers can be written on M4250 (address as text, new rows set up and activated step by step)
- Site list: the PoE figures no longer run into the next column when switches are offline or disabled (the text wraps)
~ No PoE restart, cable test or patching on a disabled port; PoE restart only while the port delivers power
~ SNMP settings dialog says when a switch is read with v2c and written with the system-wide v3 user
~ Search: a switch is one result, followed by the ports of other switches where it is seen (LLDP)
~ Site list: the hint about older versions is short: "! Firmware", beside the site name
~ Older firmware or boot code is compared within a series; only a ! after the name on the switch tile
~ Popups for switch actions sit centred right below the switch
~ Enable or disable ports, PoE restart, cable test: read only what is checked, much less to wait for
~ Site list: a site stays one line high; PoE of offline or disabled switches is a short mark (mouse over for the text)
~ Site list: ☰ stands before the site name, at the same place on every site
~ The violet bar at the top stays on while a job runs on the server (refresh, scan, PoE restart, patching, baseline check)
~ SNMP settings of a switch: Save says whether the switch answered with the new settings
~ SNMP settings of a switch: Save does not ask the switch again right after a passed Test (10 minutes, same settings)
~ Trap user: encryption is AES (AES128) only for new settings
~ Admin menu: Baseline is a submenu with Switches (the old Baseline page, the old address #/baseline redirects) and SNMP
~ Moving a switch to SNMP v3 is saved only after a read and a write with the v3 user worked
~ Writes (PoE restart, LEDs, baseline corrections) use the switch's own SNMPv3 user when it has authentication and encryption; the write user in the settings is the fallback
~ Syslog export: the app name in each line is now av-switch (adjust filters on your log server)
```

## 0.2.7-beta (2026-12-20)

```
~ The project moved to github.com/andy-d-70/av-switch-management, the live demo with it
+ Server status: what the app has written to disk, and about how much per day
~ SNMP settings, "Copy from switch": sorted by site, found as you type
- Locate: the button blinks while the switch does; no more status text that pushed the buttons around
+ Switch ☰ menu: SNMP settings for that switch, typed or copied from another one, tried before saving
+ Devices: all of them reachable, 10/25/50/100 per page, and a vendor field that finds while you type
~ Messages window: messages only; new request, report and announce open from buttons, your choices under your name > Message settings
- Messages window: "Select all" no longer floats over the messages
- Factory community warning: once acknowledged, it comes back only for a switch that is newly affected
- Admin menu: no scroll bar while the screen is high enough
- Discovery: a router that announces several VLAN addresses is listed with the one in the management network
~ Baseline: the time zone name is shown only, never compared or written
+ Intercom opens in a window over the page, full screen on phone and iPad
+ Routers: an administrator sets the VRRP backup router; master and backup are labelled where the router is shown
+ The front panel of every switch has the ☰ menu, also in the window over the map
- Discovery: a router announcing a link address is asked at its address in the management network, where the address tables know it
- A VRRP or CARP address is no longer shown as a device of its own
+ Switch baseline: compare switch settings with a baseline, correct them over SNMPv3 (not yet verified on hardware)
+ Baseline: a hint for every entry and a syntax check while typing
- Baseline: mask, gateway and VLAN are read also when the management address is on a VLAN interface; 0.0.0.0 is no value
- Baseline: DNS server addresses were shown with their bytes reversed; DNS is compared only for now
~ Baseline: a switch lists every checked setting, a green mark where it fits
- Racks: the kind of a device can be changed again after one was chosen from the list
+ Racks: copy a device, to a new one, a detected switch or another device of the rack
+ After an update, open tabs load the new pages by themselves at the next change of page
+ STP advisor: issues per switch; resolve client ports one at a time on writable switches, with a log (not yet verified on hardware)
- Baseline page did not load ("Cannot access own before initialization")
+ Switch page: a mark when spanning tree has something to change, opens that switch in the STP advisor
+ STP advisor, switch view: uplinks and downlinks listed (advice only), and a Refresh button
~ Every refresh by hand turns at its button until it is done
+ STP advisor: a switch search on top
+ Router page: port details on mouse-over, detected and declared uplinks (coloured and listed), and its menu on the front panel; Refresh, live view, handout and VLAN list as on a switch
- Buttons on the Baseline, STP advisor, VLAN links and Syslog pages were almost invisible
- Baseline: management mask, address method and VLAN are read from the switch's routing interface table (not yet verified on hardware)
~ A router's interfaces are drawn in one row; the filter of Inventory > Devices sits right above the list
+ Device types (AP, switch, phone ...): set for many at once in Inventory > Devices, shown on the STP view and the switch page; a port with a switch behind it is advice only
+ Debug popup and switch messages: a Copy button
~ Syslog has its own page, Admin > Syslog: the receiver (moved from Baseline) and the messages of any switch
+ A router's own page shows its interfaces as a front panel too
- Baseline: management VLAN read also when the switch gives no address table; the service port's mask is no longer shown as the management mask
+ STP advisor: issues of ports without a link can be acknowledged, until the port gets a link or you take it back
- STP advisor: after a write a slow switch is asked again; without an answer the result is called unconfirmed
+ Routers in Sites look like switches; "Declare standby link" in their menu, not only on the map
+ What's new shows what is not released yet
+ VLAN links: differences between the two ends of a link; missing tagged VLANs can be added on general-mode ports (not yet verified on hardware)
+ Syslog receiver for debugging (off by default): messages of the switches, kept 2 hours; part of the baseline while on
~ Baseline: other syslog servers are removed only when asked for by itself
+ Baseline: a popup shows every value read and written; accept all differences of a switch with one reason
~ A bar at the top shows that something is running
~ Intercom: select all, acknowledge and delete stay on top of the messages
~ Baseline: a switch is shown after you search a switch, none is open by itself
~ Installer: the version menu can be left with q, without running anything
+ Admin > STP advisor: each linked network as a tree with every switch's role, priority and recommended priority; long chains are reported
~ Spanning tree advice moved from the Network page to the STP advisor; suggested priorities are now 0 for the core and 8192 for the backup
```

## 0.2.5-beta (2026-12-18)

```
~ The project moved to github.com/andy-d-70/av-switch-management; existing installations change their address once (INSTALL.md)
+ Map: an administrator can declare a standby link SNMP cannot see (router interface to switch port); red when a port loses link
+ Map: VRRP / CARP addresses are not taken for devices; entries added at such an address are hidden unless ticked
+ Inventory > Vendors: vendors and neighbours as a list with site filter, columns, sorting, hiding, PDF and CSV
+ Intercom: tick several messages to acknowledge or delete them together
+ Large tables: columns narrower than their text, double-click a heading to fold it, "Restore default view"
~ Map: a router that sits between switches is drawn on its own level, below the core
~ VLAN list: only sites with switches are offered
- Changing a VLAN colour (or going back to the default) no longer drops the imported VLAN type
- Sidebar: the fold arrows are centred on the site names again
+ Server status: "Database check" looks for damage and shows sizes and row counts, only when asked
+ Racks: other devices (server, firewall, patch panel …, not polled), "Batch add" for several at once, and repositioning in the same dialog when a rack is made smaller
+ Front panel: hovering over a port shows its main facts
~ Map: shorter help line
+ Racks: a ☰ menu on every rack: edit, add, place and remove device, export CSV of this rack, delete
~ Server status: "Measure one switch" comes first; its list opens from the search field, grouped by site
~ Sites page: the figures of the site lines stand in columns
~ Map: the lasso tooltip and help name the Mac key (Option)
~ Front panel: the PoE percentage is no longer written; hovering over the PoE bar shows % and W
- Racks: the front view drew devices below the rack instead of in their units
~ Server status: polling shows seconds per round (chart "Time for one polling round") instead of a percentage of the interval
+ Map: select several devices with a lasso (Alt-drag, or the Select button; Ctrl-click adds one) and move them together; "All sites" button; tooltips on the buttons
~ Map: more space between devices in the default view; "Reset" is now called "Forget layout"
- Map: a router seen under a shared (VRRP) address was drawn a second time as a switch
~ Login map: only shown once a switch or router has been added
+ Inventory > Racks: administrators define racks (name, site, location, height, note); a switch gets a rack, a place and its units; list with search and CSV, front view per rack; the old rack labels become racks
+ Sites page: "Discovered switches" is a closed folder with the count; a "N new" tag shows switches found since this browser last had it open; administrators get a line in the Intercom (20 an hour at most)
+ Spanning tree: a port that is up but blocked shows a quiet notice (a prohibition sign on the front panel, in the port table and on the switch tile)
+ Site menu: "Refresh site" reads the site and its subsites now, with a circle until done
+ Server status: "Measure one switch" times each SNMP table of one switch
```

## 0.2.4-beta (2026-12-17)

```
+ Server status: "Polling: time per table" shows what each SNMP table costs in a poll (time, rows, share), to decide what can be read less often
```

## 0.2.3-beta (2026-12-17)

```
~ Users page: "Users and roles" is one open folder; Roles, VLANs per user and VLAN groups (now together), Sign-in, Features for users and Login networks per user are closed folders
~ Switch page: folders. Front panel always open; "Ports and devices" open; events, changes, switch details and (admins) port restrictions, switch actions and alerts closed. Each folder remembers its state in this browser
~ Switch page: the connected devices belong to the ports: a Devices column, one search box for both, and the devices of the clicked port below the table (search: every match on the switch)
- Map, Views menu: the saved views could not be recalled (the button was disabled)
- Single sign-on settings: the explanation of a field floats as a bubble (Esc closes it); it no longer changes the size of the field or wraps it
```

## 0.2.2-beta (2026-12-17)

```
+ Installer: the development version (commits after the last release) is offered as an extra choice, never recommended
~ Installer: looks for news before the backup (a look writes nothing); when nothing is newer it asks whether to go on, and Enter stops
+ Map window after sign-in: a tick "Show this map at the next login" next to the close button (per browser and user)
- Map window after sign-in: it no longer opens when you sign in again after an automatic log out (idle or expired session), only after a log out by yourself or a new visit
+ Single sign-on settings: an explanation (tooltip, or a tap on the info mark) on every field, with the Microsoft Entra ID values
+ Map: three saved views per user, each with a name (Views menu): sites, centre switch and hops, VLAN, checkboxes and zoom
+ Switch page: the events of this switch (last 24 hours, 20 at most, link to all of them), and a mark on ports with an event in the last 10 minutes
+ VLAN list: one button per VLAN switches between the default colour and the imported one
+ Open site: switches and routers share one grid with tiles of the same size; both can be arranged, also from the site's menu; a router tile shows its interfaces (administrators)
+ Every user chooses per message type what comes to the Intercom and, with a mail address, what is also mailed
+ Alerting: choose which message types go to Teams and alert mails
+ Requests and reports are mailed to the administrators and to who sent them, question and answer together
~ All mails have one look: logo, heading and subtitle of the login page
+ Intercom: every message can be acknowledged; administrators and the author can delete it, for everyone
+ PoE load as a bar with percent: in each site header and on the front panel of a switch
~ Blocked spanning tree ports: the sign is yellow and centred above or below the port, next to the trunk "T"
~ Administrators are no longer asked for their own password (switch actions, traps, retention, messages, backup, LDAP, SSO); only changing one's own password still asks
+ Devices: its own page in the Inventory menu (Switches, Vendors, Devices); the FreeRADIUS export is always visible there (ticked devices, or all listed)
~ Admin menu: new page Alerting (alerts and messages, SNMP traps); Users now holds Sign-in, VLAN groups, Features for users and Login networks per user; Security and Settings keep the rest
+ Inventory: a Vendor column and filter buttons (All, one per vendor with its count, Other)
~ Map: "Centre on" lists the switches grouped by site
~ Neighbour DNS names: a page never waits for them (an old name shows while a new one is asked for); the poll asks in advance; names are kept 6 hours
~ Locate: the LEDs change every 2 seconds (the switch answers slowly in between; 1 s made the pattern uneven)
~ Locate: progress in a popup (the per-step timing only with the console on); the result says how many times the LEDs changed
- Lists: the hand cursor showed on every row of every table (e.g. the VLAN trace) although the row did nothing; now only rows that can be clicked show it
- Installer: the permission check no longer warns about the public certificate (tls/cert.pem) and the list of asked questions (.asked)
```

## 0.2.1-beta (2026-12-17)

```
+ Installer: the permission check now covers the whole installation (program files, data, backups, config dir, service and log files); warns with the fix command, changes nothing
~ Large installations: the data behind device search is rebuilt at most every few seconds (self-adjusting, never more than 30 s old), not after every single poll
~ Large installations: full reads of all stored snapshots run two at a time at most, so memory stays bounded
~ The polling warning comes at 60 % of the poll interval (was 80 %) and says what to do: raise "Switches read at the same time" or the interval
+ Installer: compares the installed release with the available ones, stable releases first, with a recommendation (newest stable if newer; staying if you have it; the newest pre-release while no stable release exists) and one line per release; you decide
- Installer: moved tags no longer stop the release list, and a release on rewritten history is explained and switched to after asking (never when the checkout has commits of its own)
- Locate on a small switch changed the LEDs only once: every change opened a new SNMPv3 session; now one session is kept (2 minutes, opened when an administrator opens the switch) and the blink lasts 10 seconds, one state per second
+ Timing of every LED change in the job's details (with the patch console switched on)
~ "Switch on / Switch off" on the Switch actions card is "Enable / Disable switch actions", with the explanation that it only stops the app from writing
- Requests are limited in size (1 MB; 8 KB for sign-in and password reset) and a request without a length is refused, so nobody can fill the server's memory before signing in
- The Microsoft Teams webhook must be a public address: loopback, private and link-local targets are refused when it is saved and again when an alert is sent
~ A test fails when a new writing route lacks the origin (CSRF) check
~ "Vendor" everywhere in texts and documents (not "maker"); the search box still accepts `maker acme` as before
```

## 0.2.0-beta (2026-12-16)

```
~ Settings move into the web UI: config.yaml is copied into the database (encrypted) at the first start and then only says how to reach the app, the first administrator and their networks
+ Settings page: polling, SNMP, sites and switches, discovery, one-time passwords and sessions, LDAP, single sign-on; changes count without a restart
+ Command "settings show | import KEY | reset", e.g. when a setting locks you out
+ Port restrictions: on a switch, a user or directory group works with chosen ports and VLANs only; other ports are greyed without details, uplinks stay readable
+ Intercom (envelope in the top bar): users send requests to all administrators, who approve (rights are applied at once), accept or deny; one-way announcements; switch events for those who want them
+ Settings: how long Intercom messages, the journal and the switch change history are kept
+ Who is alerted: a grid of administrators and Microsoft Teams against requests, sites and the server; alerts in Intercom, by mail or to a Teams webhook
+ Report a bug or missing feature (account menu): goes to the administrators, who reject it, handle it or open a pre-filled GitHub issue
+ Setup check (Admin menu): state of DNS, clock, certificate, backups and more; opens by itself at a new installation
+ Settings: shortest new password (12 or more) and password expiry for users created in the app
+ Every update warns when files with secrets are more open than expected
- Mail password and client secret are encrypted in the database (an existing one at the next start)
+ Sites can have a floor label, shown in front of the name
+ Administrators sort the sites in the left pane, by hand or by floor
+ SNMP traps (SNMPv3, encrypted only): link and PoE changes at once; alerts after 30 s down or for a flapping port; event log
+ Port groups decide who is told: uplinks and trunks, ports marked important, a user's own ports
+ Teams of users, for uplink alerts per site or switch and for port restrictions
+ A restarted switch is reported (from the next poll)
~ Settings page grouped into collapsible sections; only "Switches" is open at first
~ The service may listen below port 1024 (CAP_NET_BIND_SERVICE), for traps on UDP 162
- A user limited to some sites can rename one without "there is already a site with this name"
+ Rack label per switch (menu of the switch), shown on its tile and page
+ Spanning tree advice: client ports counted per switch, each port a link to it
~ Spanning tree and IGMP advice and the server warnings are translated to German
~ Quick re-polls no longer rewrite every known client device (fewer disk writes)
~ Changing LDAP or single sign-on settings asks for your password; approving a request no longer does
- An IGMP snooping setting that could not be read was shown as "off"
- The installer counts switches added in the web UI, and its closing text points to the Settings page
~ Backup schedule and destinations are set in the web UI; the timer only wakes the program every 15 minutes (run install.sh once, as every update does)
+ Restart the device on a PoE port (some switch series; administrators, SNMPv3 write user, off until switched on per switch)
+ Locate a switch by blinking its LEDs, and Dark mode to switch them off (firmware with LED control)
+ Boot code version per switch, in the inventory and the switch details
~ On a switch page, Refresh is next to the Live list
+ Port details show the vendor and the DNS name of an LLDP neighbour
- An SFP without a temperature reading was shown as 4294967.2 °C
+ Patch ports (beta, some switch series, administrators): put one or more access ports into another VLAN with a preview, restart their PoE devices and save the switch configuration; undo, and a reminder while patches are not saved
```

## 0.1.12-beta (2026-12-11)

```
+ Inventory: comments on switches (administrators), tick boxes with "Set comment", "Hide" and "Show"; hidden rows are kept per user
+ Map: switches of one site stand together, sites sharing a switch side by side; edges on both cores a bit lower
- A router was linked to one core only when it announced another address there (VRRP, several networks)
- Removing a switch or router from its own page showed "unknown switch": back to its site now
- Routers had no menu on the map
~ Server status: the "Server" section is open when the page is entered
+ PoE budget, use and free power per site and in total (Sites page); Inventory: PoE columns, also in CSV and PDF
+ Port details: PoE class 0-4 of a powered device
+ Open pages redraw themselves within 30 s after somebody changed tags, sites, rights or features
+ After signing in on a computer: the map in a window over the page
+ Site menu: "View on map", also for viewers
+ Users page: one menu per user (edit, simulate, one-time password, features, delete)
+ MikroTik routers: link, speed, IP and MAC addresses and MTU per interface
+ NetBox export: CSV files for its bulk import (Inventory page, administrators)
- Users page: a long list of sites pushed the buttons out of view
~ Top bar: menus "Inventory" (with Vendors), "Admin" and your name; buttons stay in place on every page and on phones
~ "Server status" shows the server only; switch warnings, spanning tree, IGMP and per switch are on the new "Network" page
~ Server status: the app's own memory and disk use are labelled "we"
~ Map: switches linked to both cores stand side by side and show both links apart; the cores sit a bit higher
+ A warning before typed changes (settings, users, security, tags, VLAN note, arranging) are lost without Save
+ Sites page: administrators change the order of the tags by drag and drop (☰ next to "Tags")
+ Map: routers and firewalls in a row above the cores, with a "Routers" tick box; pfSense recognised (untested)
~ Map and heartbeat use much less CPU (cable glow without blur, movement in steps, no floating); still on phones
~ MikroTik interfaces are shown to administrators only
```

## 0.1.11-beta (2026-12-11)

```
+ Device comments (the MAC address is the asset), one or many at once; administrators' comments are locked for users
+ Inventory: device list with filter, sort, CSV and PDF
+ "Export to FreeRADIUS": selected devices as a users file for MAC authentication (administrators)
+ Security page: Vendors and Inventory switched on per user
+ Tables: column widths can be dragged (double-click to reset)
+ Settings, Screen sizes: sortable; CSV with widths and heights in own columns
~ Users page: only user things (the pointer to the Security page is gone)
~ Users no longer see the Vendors pages until an administrator switches them on
+ Users page: "Simulate" shows the overview as a local user sees it (administrators only, look only, bar at the bottom)
+ Connected devices: a neighbouring switch shows its MAC address and vendor, and "trunk (N VLANs)"
+ Vendors page: "All vendors" link
- A vendor link on the switch page also listed other vendors (names with a comma)
- Vendors page: the Vendor / Neighbour choice did nothing; neighbours picked from the list found nothing
- A discovered device that is not added (for example a MikroTik) could not be opened
- Double-click on the logo did not reset the tag filter
- "null" shown under Saved lists
~ Port details box is as high as the fullest port needs (no scrolling inside)
~ Vendors page: the search box stays empty after a name was picked
```

## 0.1.10-beta (2026-12-11)

```
- Switch view: the front panel legend showed as a yellow dot with scrambled text (since 0.1.9)
- Port details jumped from port to port; unused ports had no "Spanning tree" line
```

## 0.1.9-beta (2026-12-11)

```
+ German user interface (language button, remembered per user); texts in static/languages, English is the default
+ Freeze: a lock in the top bar blocks all configuration changes; one-time password (or password) to close and open it
~ Administrators' changes no longer ask for their own password
+ MikroTik RouterOS devices are discovered and added in the web UI like switches
~ Map: "Save view" saves for the user, not for everybody; every user may use it
+ Status page: sections are folders with a warning or failure dot; warnings listed first
+ Site list: dot on a site with a device that does not answer or reports a problem
+ Inventory (top bar, administrators): model, serial, firmware; PDF and CSV; switch details card
+ Status page: disk space used by this software
+ VLAN trace: Vendor column, also in CSV and PDF
+ Colour tags: "All tags" box per user and group
+ Settings: screen and window sizes of the browsers in use, without names or addresses
- VLAN trace showed "Unknown device" where only the MAC or IP address was known
- Routers listed in config.yaml were not polled by the running service
~ Settings page (top bar, administrators): colour tags, VLAN groups, general options, device search, mail, login page text moved there from Users; light/dark button next to Log out
~ New name: AV Switch Management System, formerly Switch Overview; folders, service and commands unchanged
+ Journal: sign-ins, sign-outs, failed sign-ins (user and address) and every change by any user; search, filter, CSV; kept 90 days (changeable)
+ Syslog export (Security page): journal plus app warnings and errors, RFC 5424 over UDP, TCP or TLS, with a test message
+ Heartbeat list: "Acknowledge all", and server warnings can be acknowledged (they return when something new turns up)
- Colour tags card printed "nullnull..." while no tag existed
- Trace VLAN suggestions were hard to read in light mode
- Trace VLAN box: only the number pad on phones, and at most 4 characters, so names could not be typed
- Status page: spanning tree and IGMP cards were red, bold and did not wrap; port lists now one switch per line
- CSV export: a cell starting with = + - @ is no longer read as a formula
+ Security page (administrators): network access, login lockout, login networks per user, open sessions, backup state
+ Login networks per user ("alice only from 192.0.2.0/24"): checked before the one-time password, at the code and at SSO login; saving ends the user's sessions from elsewhere
+ Login lockout (failures, minutes) changeable on the Security page; back to config.yaml with one click
+ Warning (y/n) before a lockout or network change would lock out the administrator making it
+ Open sessions with address, start and last activity; administrators can end any but their own
+ Failed logins on the Security page: what is locked now (Unlock button) and the last 200 failed or refused logins (in memory)
+ Warning (heartbeat, Status page, log) for switches still on the factory SNMP community public/private
+ Encrypted backups: database, config, OTP key, htpasswd; AES-256-GCM in 1 MiB chunks, key from the operator's password (scrypt); a cut or changed file is refused
+ Every update makes a backup first (/opt/switch-overview/backups); no backup = no update
+ Scheduled backups (systemd timer, also for pm2 installs) to local folder, NFS mount, scp, SMB; each one opened and checked before it is copied; result on the Security page, heartbeat and Journal
+ install.sh --setup backup (password with policy, schedule, destinations, SSH key and host key check) and --restore FILE
+ CLI: backup run | verify | extract | list | schedule
+ MikroTik RouterOS routers as nodes (routers: per site): tiles, map nodes, interface table
+ VLAN group names in per-user VLAN limits stay live references (a VLAN added to the group applies at once)
+ Login lockout settings in config.yaml (auth.lockout_failures, lockout_minutes); first lockout goes to the Journal
+ auth.admin_allowed_ips: administrators may log in only from these networks
- admin_allowed_ips was checked after the one-time password step and not at the code or SSO login; now checked first, everywhere, and also for admins by role or SSO group
- Small switches: front panels drawn in one row like the real switch
~ Static files are stamped with the version: browsers load new JS/CSS after an update without a hard reload
~ Network access card moved from the Users page to the Security page
~ Sessions remember the client address
```

## 0.1.8-beta (2026-12-10)

```
Features added:
+ Drag a switch tile from one site to another: grab any tile, drop it on the target site section
+ Right-click on a site section opens a context menu (New site, New subsite, Rename, Discover, Delete/Remove)
+ Switch detail page: "Move to …" dropdown in the breadcrumb for users with discover rights
+ Sidebar: ▼▼ / ▶▶ buttons to expand or collapse all sites at once
+ Sites page: Vendors link → Devices by vendor page
- Clicking a vendor name in the vendor list now shows only that exact vendor, not all substring matches
+ OTP exempt per user: admins can mark individual users as exempt from one-time passwords (service accounts, hardware-token users)
+ Admin journal: append-only log of admin-initiated changes (add/change/delete user, OTP reset/exempt) on the Journal page
~ SNMP GETBULK maxRepetitions raised from 25 to 50 (fewer UDP round trips; faster polls on large IGMP group tables)
~ Device index cache on the store generation counter: DB reads skipped on /api/devices and /api/vendors between polls

Features added (earlier):
+ Tag filter on the Sites page: show only what carries the chosen tags (a site tag covers its switches and subsites)
+ Colour tags can be given to LDAP/SSO groups, not only to users
+ "Trace VLAN" box in the top bar: type a VLAN number, press Enter
+ Trace VLAN page: view "Map" shows all sites with the VLAN highlighted; the map links back to the trace with its filters kept
+ Trace VLAN page: filters for link, ports with/without a client, empty ports, PoE delivered, description, neighbour; sorting; text search also finds vendors and addresses
+ Trace VLAN page and device list: "Handout (PDF)" prints the list as shown (sorted, filters on the sheet, several pages)
+ Devices by vendor: list of all devices of a vendor in one VLAN or all, map view (switches glow) and back link; reachable from Connected devices, the VLANs page and the search ("vendor acme")
+ Port details: neighbour block with eight fixed lines (name, port, address, MAC, vendor, DNS, description, connection); unknown stays blank, no jumping
+ A trunk shows the number of VLANs it carries
+ Map for users who see only some sites: the cores and aggregates needed to join their switches appear as bare nodes (name and links only, not clickable); nothing else of them is sent
+ Devices by vendor: a pattern (several vendors, * and ? wildcards, "-" leaves out, e.g. "acme, axis*, -axis bar") and a second search by LLDP neighbour; neighbour names in the list are links
+ Saved lists: save a vendor or neighbour search (with its VLAN), recall it later (read again, not a stored result); private, administrators can share
+ Colour tags can follow a vendor pattern: matching devices get the tag's dot in the lists and in Connected devices (colour only, no rights)
+ Phone view: top bar, pages, tables and dialogs fit a narrow screen; touch targets, safe areas, 16 px inputs; the map pans with one finger and zooms with two
+ Map: clicking a link opens a glowing box next to the click; it names the switch and port where spanning tree blocks the link and lists the VLANs the two ends carry differently (each VLAN opens its trace)
+ Map of one or several sites: the cores and aggregates of other sites that join the shown switches appear dimmed for everybody (as limited users already had), with "Show core" to hide them
+ Status page (administrators): spanning tree advice from the last polls (root not the best connected switch, equal priorities, no backup root, several roots, blocked links, a faster link blocked); read only, never changes a switch
+ tools/diag.sh: interactive, reads LLDP, spanning tree and IGMP facts from chosen switches into one file safe to pass on (checked for addresses and names)
+ diag --tree: overview of the NETGEAR private tree (values, columns and kinds per branch, no values printed) to find tables such as IGMP snooping; asked by tools/diag.sh
+ diag --extended: also the standard BRIDGE-MIB spanning tree (roles, path cost, edge ports) and IGMP tables; new command "switches" lists the config's switches
+ Devices by vendor: click a column header to sort; Sites and switch page show when an unreachable switch was last checked
+ A switch that stops answering is polled again after 2 minutes (once), not only after the full interval
+ Spanning tree advice for client ports: not acting as edge port, BPDUs received, no Root Guard or TCN Guard, unused ports not shut down (admin only, one baseline)
+ Per port spanning tree values read: path cost (link speed), edge, Root Guard, TCN Guard, a probable BPDU counter
+ diag: multicast groups per VLAN and port (Q-BRIDGE); --tree walks branch by branch and lists per port columns where few ports differ
+ diag output starts with a line "DUMP OF: model ..." (model and program version only) so dumps can be told apart
- diag --tree stopped inside the huge branch 1.2 and never reached the others; it now cuts at three numbers and lists single-value branches as one line
~ diag --tree: branches cut at 5000 values (marked *), spanning tree branch in the per port column report, lists the branches under the NETGEAR enterprise number, port list (bytes) columns
+ diag --extended: the IGMP snooping tables read directly (global, per interface, per VLAN, static router ports, querier), places taken from the published NETGEAR MIBs
+ Spanning tree advice for client ports: BPDUs still arriving (counter rose within a week), edge ports without BPDU Guard, Auto Edge off, BPDU Filter on
+ Per port BPDU Guard, BPDU Filter, Auto Edge and Loop Guard read; BPDUs received now add up MSTP, RSTP and STP (before: RSTP only)
~ Spanning tree port state 6 (not participating) is named; places of the spanning tree columns checked against the NETGEAR MIBs
+ One-time passwords (TOTP, any authenticator app) for password users: required by default, 5 logins counting down to 0, then set up at login (QR code or key); backup codes; Users page shows the state and resets a lost one; command otp-reset on the server; auth.otp required | optional | off
+ Spanning tree advice: Root Guard on the root port (root port inferred: forwarding port whose segment is led by another bridge)
+ IGMP card: MLD (IPv6) snooping on/off and VLANs, MLD router ports, ports the standard forward-all table lists as router ports
+ Status page (administrators): IGMP snooping overview per switch (snooping on/off, VLANs on and off, querier VLANs, static router ports, learnt groups) with advice (no querier, snooping off, switch probably behind a client port)
+ Polls read the NETGEAR IGMP snooping tables and the learnt multicast groups per port (capped at 4000)
+ diag --extended: static multicast router ports read with a higher limit, only enabled entries printed (port: VLANs)
+ The login page heading is also the title of the browser tab on the login page
+ A switch that does not answer pulses red on its tile; "Acknowledge until it answers" (tile, switch page, heartbeat list) quiets it and the top-bar pulse until the switch answers again

Changes:
~ Map: pan, zoom and dragging draw at most once per frame; blur, shadows and endless animations rest while the map moves
~ The heading set for the login page also replaces the title in the top bar and the browser tab
~ "Show on map" on the VLAN page always opens the map of all sites with that VLAN (no earlier highlight or centre)
- Map: a highlighted VLAN was lost when another site was chosen; it now stays until cleared or until the map is left
- Unplugged client devices stayed in the port list, VLAN trace and vendor lists for 7 days; only the device search keeps them now
- Devices by vendor showed "Unknown device" when the name was a MAC address; it shows "<Vendor> device"
~ Spanning tree port states: 4 = disabled, 2 learning, 5 manual forwarding
~ The demo records the lists of devices by vendor
~ INSTALL.md: update hint (install.sh updates the prerequisites and asks about new features), tags, tracer, ieee-data
```

## 0.1.7-beta (2026-12-09)

```
Features added:
+ Notes on VLANs (administrators write them; shown in the VLAN list and on the VLAN page, searchable)
+ VLANs per user: a list like "1, 10-20, 100-120" limits a viewer to those VLANs (removed on the server everywhere)
+ Dates in "What's new"
+ Map: switches, links and end devices of a highlighted VLAN glow in the VLAN colour (dark colours are lightened)

Changes:
~ Connected devices: the MAC addresses of a neighbouring switch are no longer listed as devices
~ Connected devices: what a link to another switch has learned is one line per link ("11 devices behind X", Show/Hide)
~ Connected devices: a device with a known vendor but no name is called "<vendor> device"
~ Handout: a port with an LLDP neighbour (uplinks to other switches) always has its own line, it is never joined with others
```

## 0.1.6-beta (2026-12-09)

```
Features added:
+ Colour mode button cycles automatic (follows the device or browser), light, dark
+ Handout as PDF (default) or PNG; paper size A4, A3, Letter or Legal; admin default, personal choice next to the button
+ General options card (Users page) for the administrators' defaults
+ DNS name column and vendor icons in the connected devices list
+ "What's new" next to the version: short how-to notes of the running release (docs/WHATS-NEW.md)
+ Debug tick on the VLAN page (administrators): where the colour of a VLAN is defined
+ Colour tags on sites and switches; a user with a tag sees what carries it (looking only)
+ Black and white handout; administrators can switch DNS names of client devices off
+ Administrators can fade out devices that are not switches (lists and map)
+ Connected devices list shows the neighbour's own port
+ Guide to harden the installation behind Caddy (docs/CADDY-HARDENING.md)

Bugs fixed:
- Port details jumped in height and moved everything below them

Changes:
~ Handout is one white A4 landscape sheet: front panel, short VLAN legend, up to 48 port lines
~ Handout joins neighbouring ports with the same VLANs into one line ("9-13")
~ Handout file name and sheet carry date and time (2026-12-09-14-35)
~ Installer check says why a 403 is expected (the server's own address is not on the client list)
~ Devices that are not switches are never shown to users who are not administrators
~ The first site starts collapsed after login
```

## 0.1.5-beta (2026-12-07)

```
Features added:
+ Every port of a VLAN with filters; "vlan 17" in the search box
+ A search hit points at its port with an arrow; switch page lists connected devices
+ Heartbeat lists the switches with problems; hardware messages can be acknowledged
+ Handout of a switch and snapshot of the map as pictures
+ Map of any selection of sites
+ Live view and change history of a switch
+ Link aggregation, port errors, PoE budget
+ VLAN colour picker
+ Memory and CPU limits for the service

Bugs fixed:
- Healthy fans and temperature sensors could be reported as hardware problems
- The top bar moved its buttons to a second line on switch pages
- VLAN pages did not list switches shared into a site
- Port numbers covered the text of boxes in the arrow-key view

Changes:
~ Updated libraries: cryptography 51.0.1, fastapi 0.165.1, idna 3.21, bcrypt 5.1.0
```

## 0.1.4-beta (2026-12-07)

```
Features added:
+ Find client devices by MAC, IP, name or vendor: switch, port, VLAN
+ Hardware health (temperature, fans, power, SFP optics)
+ A switch can be shown in several sites
+ Core switches from RSTP priority; "Show core" in site maps; blocked links in the arrow-key view
+ Sites with subsites; "New site" for empty sites
+ Map: tiered layout, depth view for sites, walk the cables with the arrow keys, full screen
+ Autodiscover: follow neighbours or scan a network, add a private subnet
+ Discover neighbours of a whole site or from the map
+ Look at a switch without adding it
+ Remove and restore sites and switches of config.yaml
+ Status page and heartbeat line
+ Password reset by mail (SMTP, Microsoft 365)
+ Installer: outbound proxy, LDAP, own certificate, --setup areas
+ 48-port model: ports 45-48 shown as combo

Bugs fixed:
- Actions refused behind a reverse proxy that rewrites the Host header
- A failed database write could leave a transaction open

Changes:
~ New passwords need at least 14 characters
~ Built-in HTTPS accepts TLS 1.3 only
~ Access to a site includes its subsites
~ A site's map shows all other switches in the background
~ A switch clicked on the map opens in a window; the map stays
~ Devices that are not switches are greyed in discovery results
```
