# Password reset by mail

Users **created in the app** can set a new password with a link sent to their mail address.
Not htpasswd users (the app cannot change that file) and not LDAP or SSO users (their
password is at the provider).

> Tested with a local test mail server and automated tests, **not yet with a real mail server
> or a Microsoft 365 tenant**.

## In the app (administrators)

1. **Admin > Alerting > Mail**: choose *SMTP server* or *Microsoft 365*, enter the values,
   **Save**, then **Send test mail**.
2. **Base URL**: the address users open, e.g. `https://switches.example.org` (with a reverse
   proxy: the proxy's address). Reset links are built from it. HTTPS, no path.
3. Give users a mail address: **Users > Edit** (your own: *Mail address*).

The login page then shows **Forgot password?**. A link works once, for 30 minutes, and ends
when the password or mail address changes. Setting a new password logs the user out
everywhere. At most 3 mails per user and hour.

The mail password or client secret is stored unencrypted in the app's database (readable by
the service account and root). It is never shown again; changing the server or application
asks for it again.

## SMTP server

Server, port and encryption: **STARTTLS** (usually 587) or **TLS** (465). Unencrypted SMTP
is not supported, and the server's certificate must be trusted by the app server (own CA:
`sudo cp ca.crt /usr/local/share/ca-certificates/ && sudo update-ca-certificates`). Leave
the user empty for a relay that needs no login. Outbound: the SMTP port.

## Microsoft 365

Uses Microsoft Graph with the app's own sign-in (password SMTP is being switched off in
Microsoft 365). Outbound TCP 443 to `login.microsoftonline.com` and `graph.microsoft.com`.

**Use a separate app registration, not the one for single sign-on.** Do **not** add the
Graph permission `Mail.Send` in Entra ID: it would let the app send as *every* mailbox, and a
limit set in Exchange would have no effect. Give the permission in Exchange, for one mailbox:

1. *Entra ID > App registrations > New registration* (single tenant, no redirect URI). Note
   **Application (client) ID** and **Directory (tenant) ID**.
2. *Certificates & secrets > New client secret*: copy the **Value** (24 months at most).
3. *Entra ID > Enterprise apps >* the app: note its **Object ID**. This is a different one
   than on the *App registrations* page.
4. Exchange Online PowerShell, as member of *Organization Management*:

```powershell
Connect-ExchangeOnline
New-ServicePrincipal -AppId APPLICATION-ID -ObjectId ENTERPRISE-APP-OBJECT-ID -DisplayName "AV Switch mail"
New-ManagementScope -Name "AV Switch sender" -RecipientRestrictionFilter "PrimarySmtpAddress -eq 'overview@example.org'"
New-ManagementRoleAssignment -App ENTERPRISE-APP-OBJECT-ID -Role "Application Mail.Send" -CustomResourceScope "AV Switch sender"
Test-ServicePrincipalAuthorization -Identity ENTERPRISE-APP-OBJECT-ID -Resource overview@example.org   # InScope: True
```

5. In the app: *Microsoft 365*, tenant ID, application ID, secret, and the mailbox as
   **sender**. Permission changes can take 30 minutes to 2 hours to apply.

Commands and behaviour: Microsoft Learn, *Role Based Access Control for Applications in
Exchange Online* (checked December 2026). The single-mailbox filter is not an example from
that page: check that `Test-ServicePrincipalAuthorization` says `False` for another mailbox.

## If it fails

The test button shows the reason; log: `sudo grep -i mail /var/log/switch-overview/app.log`

| Seen | Cause |
|---|---|
| `CERTIFICATE_VERIFY_FAILED` | certificate not trusted, or the server name differs from it |
| `STARTTLS extension not supported` | choose *TLS* and its port, or enable STARTTLS on the server |
| `Microsoft answered 401 invalid_client` | secret wrong or expired |
| `Microsoft answered 403 ErrorAccessDenied` | role assignment missing, other mailbox, or not applied yet |
| No mail, no error | user has no mail address, is not "created here", or asked 3 times within an hour |

## What is mailed

- Requests and bug reports: to the administrators of requests (Alerting, "Who is alerted"; all of them if none is chosen) and to who sent
  them. Each answer goes to both again, with the question, under the same subject.
- Warnings: to an administrator ticked "By mail" in "Who is alerted"; which types are sent is ticked below that grid.
- Own choice: your name (top right) > Message settings, column Email. For local users with a mail address and administrators with one in "Who is alerted"
  (LDAP, single sign-on and htpasswd users without that have no address).
- One look for every mail: heading and subtitle of the login page. Texts in the recipient's language (English, German); password
  reset and test mails are English.
