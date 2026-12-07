# Sign-in with Microsoft Entra ID

OpenID Connect, authorization code flow with PKCE. Local and LDAP logins keep working: **keep
one local administrator** in case Microsoft cannot be reached.

> Portal names checked against Microsoft Learn in December 2026. The app's side is tested
> against a made-up provider, **not yet against a real tenant**.

## Needed

- The right to register apps (role *Application Developer* or higher) and, for steps 4 and 5,
  to manage enterprise apps and grant consent (e.g. *Cloud Application Administrator*).
- The address users type, e.g. `https://overview.example.org:8443`, with **HTTPS**. An internal
  name is enough: only the browser is redirected there, Microsoft never connects to it.
- Outbound TCP 443 from the server to `login.microsoftonline.com`.

## In the Entra admin center (entra.microsoft.com)

**1. Register.** *Entra ID > App registrations > New registration.* Name, *Supported account
types*: **Single tenant only**, *Register*. On *Overview* note **Application (client) ID** and
**Directory (tenant) ID**.

**2. Redirect URI.** *Authentication > Redirect URI configuration > Add Redirect URI > Web*:

```
https://overview.example.org:8443/api/sso/callback
```

Same name, port and upper/lower case as users type. Platform *Web*, not *Single-page
application*. No implicit grant boxes are needed.

**3. Secret.** *Certificates & secrets > Client secrets > New client secret.* Copy the
**Value** (not the Secret ID) now: it is shown once. It lasts 24 months at most; note the date.

**4. Claims.** *Token configuration*:
- *Add optional claim* > **ID** > `auth_time` > *Add*. Without it, SSO administrators can look
  but cannot change users or roles.
- Groups: choose **one** of the three below (or none, if you only assign single users).

| Way | Set up | In the app |
|---|---|---|
| A. Assigned groups (recommended, needs Entra ID P1/P2) | *Add groups claim* > **Groups assigned to the application**; assign the groups in step 5 | group **Object ID** |
| B. All security groups (no P1/P2) | *Add groups claim* > **Security groups**. Users in more than 200 groups count as in none | group **Object ID** |
| C. App roles | *App roles > Create app role* (member type *Users/Groups*), assign in step 5; set `groups_claim: roles` | the role's **Value** |

Nested groups do not count with A, nor when a group is assigned to an app role.

**5. Who may sign in.** *Entra ID > Enterprise apps > All applications >* your app:
- *Properties > Assignment required?* **Yes** > *Save*.
- *Users and groups > Add user/group*: assign them (assigning groups needs P1/P2).
- Then, in *App registrations >* your app *> API permissions*: **Grant admin consent** for the
  tenant. Users cannot consent themselves once assignment is required.

## On the server

```bash
sudo /opt/switch-overview/install.sh --setup sso
```

It asks for tenant ID, client ID, secret value, the address users type and the administrator
group, writes this to `/etc/switch-overview/config.yaml` (keeping a backup) and restarts:

```yaml
auth:
  oidc:
    issuer: "https://login.microsoftonline.com/TENANT-ID/v2.0"   # tenant ID, never "common"
    client_id: "APPLICATION-ID"
    client_secret: "SECRET-VALUE"
    redirect_uri: "https://overview.example.org:8443/api/sso/callback"
    button: "Sign in with Microsoft"
    admin_groups: ["GROUP-OBJECT-ID"]      # members are administrators
    # allowed_groups: ["GROUP-OBJECT-ID"]  # only members may sign in; empty = all Entra lets in
    # groups_claim: roles                  # way C
```

After editing by hand, run `sudo /opt/switch-overview/install.sh` (checks, then restarts).
If the server needs a proxy: `sudo systemctl edit switch-overview` and add
`[Service]` / `Environment=HTTPS_PROXY=http://proxy.example.org:3128`.

## Rights in the app

- Open the app by **exactly the name in the redirect URI** and click *Sign in with Microsoft*.
- A new SSO user **sees nothing** until an administrator selects sites for them or assigns a
  role to them or their group (Users page, *Group, single sign-on*: Object ID or role value).
- Single users as administrator: `admins: ["sso:first.last@example.org"]` (the sign-in name
  with `sso:`; the same in `color_editors`, `discovery.users`, `auth.idle_exempt`).
- Changing users or roles: click **Sign in again** when asked; this counts for 10 minutes.

## Good to know

- Groups are read at sign-in. A user removed or disabled in Entra keeps an open session until
  30 minutes idle or 12 hours (`auth.idle_minutes`, `auth.session_hours`). To end it at once,
  delete the user on the app's Users page.
- *Log out* ends the app's session only, not the Microsoft session.
- A sign-in name is tied to the account that used it first. If it passes to another person,
  delete the user on the Users page.
- New secret before the old one expires: create it (step 3), replace `client_secret`, run
  `install.sh`.

## If it fails

Log: `sudo grep -i sso /var/log/switch-overview/app.log | tail`

| Seen | Cause |
|---|---|
| Microsoft page: `AADSTS50011` | redirect URI in Entra and in the config differ |
| Microsoft page: `AADSTS50105` | user not assigned (step 5) |
| Microsoft asks for admin approval | admin consent missing (step 5) |
| Log: `invalid_client` | secret wrong or expired, or the Secret ID instead of the Value |
| Log: `cannot reach the provider` | DNS, firewall or proxy |
| Log: `the provider calls itself ...` | `issuer` wrong: tenant ID, ending `/v2.0` |
| Log: `does not belong to a sign-in started in this browser` | app opened under another name than the redirect URI, more than 10 minutes at Microsoft, or a restart meanwhile |
| Log: `no recent 'auth_time'` | optional claim missing (step 4) |
| Log: `too many groups` | use way A or C |
| Login page: "you may not use this application" | not in `allowed_groups`, or the name belongs to another account |
