# Clearpour connector — head office install (POS → cloud dashboard)

This runs on a Windows PC at head office that can reach the Idealpos SQL Server.
It reads every venue from the database and pushes a daily POS summary up to the
Clearpour dashboard, so managers see sales + gaming for each venue on their
phones. The connector **auto-discovers the sites** — no per-venue setup.

## 1. Prerequisites
- Windows PC at head office with network access to the Idealpos SQL Server.
- **Python 3.10+**. `setup.bat` and `run.bat` offer to download and install it
  (per-user, no admin) if it's missing. To install it yourself: python.org →
  tick "Add Python to PATH" during install.
- **Microsoft ODBC Driver 17 for SQL Server** (free from Microsoft).

## 2. Set up
1. Unzip this folder somewhere permanent, e.g. `C:\Clearpour\`.
2. Open **Command Prompt** in that folder and run:
   ```
   pip install -r requirements.txt
   ```
3. Copy `config.example.json` to **`config.json`** and fill in:
   - `db`: `server` (e.g. `HEADOFFICE\IDEALSQL`), `database` (usually
     `IPSTransaction`), and a **read-only** `user` / `password`.
   - `cloud.ingestToken`: your Clearpour ingest token (the `cpk_…` value).
   - `cloud.pushUrl`: leave as the Clearpour URL unless told otherwise.
   - `dayStartHour`: the trading-day rollover hour (default 4 = 4am).

   A read-only SQL login is safest — the connector only ever reads, but a
   read-only account guarantees it. (See README for the exact GRANT, or ask.)

## 3. Test it
Run these in order — each should succeed before the next:
```
python pos_push.py --discover     # connects and lists the sites it can see
python pos_push.py --dry-run      # computes each venue's day, prints it (no send)
python pos_push.py                # pushes to the cloud
```
After the last one, open the dashboard — each venue now shows a **Point of sale**
panel. If `--discover` lists your venues, you're done; the rest just works.

## 4. Schedule it (daily, automatic)
Windows **Task Scheduler** → Create Basic Task → Daily, ~7:30am → Action:
*Start a program* → browse to **`push.bat`** in this folder. That's it — every
morning it reads yesterday's trading day for every venue and updates the
dashboard. Output is logged to `pos_push.log`.

## Notes
- One connector covers **all venues** in the head-office database.
- It compares each day against the **same weekday last week** for the ▲/▼ change.
- Nothing is written back to Idealpos — every query is read-only.
- The local Manager's Brief web app (`server.py`) is still here if you want the
  full on-site dashboard too; this install guide is just for the cloud push.
