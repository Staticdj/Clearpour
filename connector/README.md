# Idealpos Inquiry — phone web app

A mobile web version of the Idealpos Inquiry tool. Managers open it in a phone
browser and see the **Manager's Brief**, the **Overview**, the **Flags to
review**, and **Ask a question**. It is **read-only** and uses the same
`idealpos-map.json` as the desktop tool, so the figures match.

### Sign-up & billing (the hosted SaaS product)
Off by default — a single-venue/internal install (like Golden Crown's own) runs
with `billing.enabled: false` and behaves exactly as before, no Stripe involved.
Turn it on for the hosted product that other venues subscribe to.

**How it works.** A prospect hits `/signup`, enters their venue + email + venue
count, and is sent to **Stripe Checkout** (Clearpour never sees card details).
The subscription starts with a free trial (`billing.trialDays`, default 14). A
**webhook** (`/api/stripe/webhook`) keeps each account's status in step:
trialing → active → past_due/canceled. The entitlement gate blocks the app when
a subscription isn't trialing/active/comped.

**Setup.**
1. In Stripe: create a recurring **per-venue price**, copy its `price_...` id; get
   your secret key `sk_...`; add a webhook endpoint pointing at
   `https://<your-app>/api/stripe/webhook` and copy its `whsec_...` secret.
2. In `config.json` → `billing`: set `enabled: true`, `secretKey`, `priceId`,
   `webhookSecret`, `trialDays`; set `appBaseUrl` to your public URL.
3. `pip install -r requirements.txt` (adds the `stripe` library).

**Comped accounts** (Golden Crown, internal, free) skip Stripe entirely and always
have access:
```
python server.py comp owner@goldencrown.com.au   # comp an account
python server.py accounts                         # list accounts + status
```

Accounts live in a local SQLite file (`billing.dbPath`, default `clearpour.db`) —
Clearpour's own data, separate from the read-only POS database.

> Note: this layer handles acquisition + money + entitlement. Turning a paid
> account into a fully provisioned tenant (its own login and POS connection) is
> the onboarding step after payment — wire that to your hosting when ready.

### Licence check (on-site connector ↔ cloud)
When `license.enabled` is true, this connector periodically asks the Clearpour
cloud "is this install still paid?" using its licence key, and **disables the app
and prompts the customer** if the subscription has lapsed.

- Set `license.cloudUrl` (your hosted cloud layer) and `license.key` (the
  account's key — the cloud shows it at `/api/account`).
- It checks at most once per `checkEveryHours` (default 6) and caches the result.
- **Offline grace:** a dropped internet connection does *not* lock out a paying
  venue — the last verified "entitled" answer is honoured for `graceHours`
  (default 72). A definite "canceled" from the cloud blocks immediately; only a
  genuine, prolonged inability to verify eventually blocks.
- Leave `enabled: false` for an internal/comped install (no phone-home).

Honest limit: this is a soft deterrent — someone running the connector on their
own PC could block the check or tamper with it. The hard kill switch remains the
**read-only SQL login you control** (disable it and the app has nothing to read)
and the cloud-issued **AI key**. Use the licence check for honest-customer
lifecycle (trials ending, cards failing), not as unbreakable DRM.

### POS profiles (works beyond Idealpos)
Clearpour reads a *mapping*, not a specific POS. A **POS profile** (in
`pos/profiles.json`) ties a mapping file to a POS. Pick the active one with
`posProfile` in `config.json` (`idealpos`, `swiftpos`, ...). An old config with
only `mappingPath` still works and means Idealpos.

- **idealpos** — fully mapped, reconciled to the cent.
- **swiftpos** — a *stub* (`pos/swiftpos.json`) showing how a second SQL Server
  POS slots in; every table/column name is a placeholder to verify against a real
  SwiftPOS database before trusting figures.
- **hl** — planned; SQL-backed, mappable the same way (add a mapping file).
- **square** — cloud/API POS; needs an API connector, not a DB mapping (refused
  with a clear message until built).

Add a POS = add a profile + a mapping file. Nothing else in the app changes.
`GET /api/pos` lists the profiles and which one is active (for a setup selector).

### Manager's Brief
The Brief tab gives a plain-English read on the business plus what to prepare for
the week ahead. It folds in:
- how trade is tracking vs the previous period **and the same week last year**;
- the **weather** for each venue (free, no API key — via Open-Meteo; set each
  venue's lat/lon in `config.json` → `venueMeta`);
- upcoming **NSW public holidays and hospitality trade days** (Christmas, NYE,
  Melbourne Cup, Mother's Day, Halloween, school holidays — computed, no upkeep);
- any **staff exceptions** flagged for review;
- and, if a rostering system is connected, a **staffing suggestion** comparing
  what's already rostered against the busy days ahead.

If a Claude/local AI key is set (`ai`), the Brief is written by the AI; with no
key it still produces a solid rule-based summary from the same data.

**Rostering — Roubler (what Golden Crown uses).** Roubler's API is GraphQL secured
with OAuth 2.0, and it only supports the authorization-code flow, so you connect it
once by a human approving access:

1. Ask Roubler to register an API app for you — you'll get a `client_id`,
   `client_secret`, and your callback URL registered (default
   `http://localhost/callback`).
2. Double-click **`roubler-connect.bat`** (or run `python roubler_connect.py`), open the URL it prints, log in as a Roubler
   admin and approve. Paste back the `code` from the redirect. It saves a refresh
   token to `roubler_token.json` and prints your company ID(s).
3. In `config.json` → `rostering`: set `provider` to `"roubler"`, fill in
   `clientId`, `clientSecret`, `companyId`, `env` (`prod`), `region` (`au`), and
   `venueMap` (each venue name → its Roubler **location id**).

From then on the app swaps the refresh token for a 1-hour access token on each run
and reads the roster via Roubler's `shifts` GraphQL query. Refresh tokens are
single-use and rotate, so the app keeps `roubler_token.json` up to date itself —
**keep that file safe and don't overwrite it.** Read-only: planned hours and cost
per venue only; the tool never writes shifts.

Tanda is also supported (`provider: "tanda"`, OAuth2 bearer token) if you ever
need it.

It runs as a small web service on your head-office PC, bound to that PC only
(`localhost`). To reach it from phones over the internet you put a **Cloudflare
Tunnel with Access (a login)** in front — you never open SQL Server or this app
to the internet directly.

> **Not yet tested on a live server.** This was built from the mapping and rules
> of the working desktop tool, but it has not been run against your SQL Server.
> Follow the test steps below and expect to fix a thing or two on first run.

---

## What you need on the head-office PC
- **Python 3.10+**. `run.bat` offers to download and install it (per-user, no
  admin) if it's missing. To install it yourself, tick "Add Python to PATH".
- **Microsoft ODBC Driver for SQL Server** (17 or 18). Most PCs with SQL tools
  already have it; otherwise search "Download ODBC Driver for SQL Server" on
  microsoft.com. Set the exact name in `config.json` (`db.driver`).
- The PC must stay **on and awake**, and be able to reach the Idealpos SQL Server
  (the same connection the desktop tool uses).

## 1. Set it up
1. Copy this whole folder onto the head-office PC.
2. Copy `config.example.json` to **`config.json`** and fill it in:
   - `db` — the same server, database and **read-only** SQL login the desktop tool uses.
     Use the SQL login, not Windows auth, and keep it read-only.
   - `businessName`, `dayStartHour` (your trading-day start, e.g. 4).
   - `sessionSecret` — paste a long random string (any 40+ random characters).
   - `ai.key` — a Claude API key from console.anthropic.com if you want the Ask page
     (leave blank to hide it).
3. Double-click **`run.bat`**. The first run creates a Python environment and
   installs the packages, then starts the app. Leave the window open.
4. Test the database connection first:
   open a command prompt in this folder and run `python server.py check`.
   It should print the server name and database. Fix `config.json` if it fails.
5. Add at least one login:
   `python server.py adduser` — it asks for a username and password and prints a
   block of text. Paste that block into the `"users": []` list in `config.json`
   (so it becomes `"users": [ { ... } ]`). Repeat for each manager. Restart `run.bat`.

## 2. Check it on the same PC
In a browser on the head-office PC go to `http://127.0.0.1:8080`, sign in, and
confirm the Overview loads with real numbers. Compare the Sales figure with the
desktop tool / Idealpos Financial Summary for the same day — they should match.

> For local `http://` testing the login cookie needs `"httpsOnly": false` in
> `config.json`. **Set it back to `true`** before you expose it to the internet
> (the tunnel below is HTTPS).

## 3. Make it reachable from phones (securely)
Use a **Cloudflare Tunnel** — it needs no port forwarding, gives you HTTPS, and
lets you require a login before anyone even reaches the app. You need a domain on
a free Cloudflare account.

1. Install `cloudflared` on the head-office PC (Cloudflare's "Tunnels" guide).
2. Create a tunnel and point a hostname (e.g. `reports.yourpub.com.au`) at
   `http://localhost:8080`.
3. In **Cloudflare Zero Trust → Access**, add an application for that hostname
   with a login policy (email one-time code, or Google, limited to your managers'
   emails). This is a second gate in front of the app's own login.
4. Run the tunnel as a service so it stays up.

Managers then open `https://reports.yourpub.com.au` on their phones.

**Do not** instead port-forward 8080 on your router, and **do not** expose SQL
Server's port to the internet. If you can't use Cloudflare, a VPN into the office
network (then browse to the PC's local address) is the other safe option.

## Security notes
- The app is **read-only**: every query runs in a transaction that is rolled back,
  and the Ask page's SQL goes through the same read-only check as the desktop tool.
- `config.json` holds the DB password and the Claude key in plain text — restrict
  the file (right-click → Properties → Security) to the Windows accounts that need
  it, and don't put it in any shared folder or cloud sync. It is already in
  `.gitignore`.
- Logins are stored only as PBKDF2 hashes, never the actual passwords.
- Keep the SQL login read-only — that is your backstop if anything else fails.

## Tuning the flags
The flag limits live under `"flags"` in `config.json` (same meaning as the desktop
page): `VoidSale` and `Refund` are per single transaction / per period in dollars,
`ItemVoid` and `Discount` are period dollar totals, `NoSale` is a count, `OutlierX`
is the "times the venue average" multiple. Edit and restart.

## What's included vs the desktop tool
- **Included:** Overview dashboard, Flags to review, Ask a question, period and
  venue filters.
- **Not yet:** Find a transaction, Activity log, Sales explorer, the full reports
  library, and multiple separate venue databases (this version expects one central
  Idealpos database). These can be added later.
