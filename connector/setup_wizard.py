"""
Clearpour connector setup wizard - the easy path for a venue installing this
themselves. Double-click setup.bat (which runs this). It:

  1. asks a few questions (SQL server, login, account key),
  2. writes config.json for them (no hand-editing JSON),
  3. tests the database connection and lists the venues it found,
  4. schedules the daily push with Windows Task Scheduler (no manual setup),
  5. sends the first update.

No command-line knowledge, no JSON, no Task Scheduler needed by the user.
Pure stdlib + the connector's own modules.
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths

BASE = paths.res_dir()                       # bundled code + data (read-only)
CONFIG = paths.app_path("config.json")       # the user's settings (writable)
EXAMPLE = paths.res_path("config.example.json")


# ----------------------------------------------------------------- helpers ----
def ask(label, default=""):
    d = f" [{default}]" if default else ""
    v = input(f"  {label}{d}: ").strip()
    return v or default


def load_base():
    path = CONFIG if os.path.exists(CONFIG) else EXAMPLE
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_config(cfg):
    with open(CONFIG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


def have_driver():
    """Return the best installed SQL Server ODBC driver name, or None."""
    try:
        import pyodbc
    except Exception:
        return None
    drivers = [d for d in pyodbc.drivers() if "SQL Server" in d]
    for pref in ("ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server",
                 "ODBC Driver 13 for SQL Server", "SQL Server Native Client 11.0"):
        if pref in drivers:
            return pref
    return drivers[0] if drivers else None


def test_connection(cfg):
    """(ok, message, venues)."""
    try:
        from db import Db
        import logic
    except Exception as e:
        return False, f"Could not load the connector modules: {e}", []
    try:
        db = Db(cfg["db"])
        chk = db.check()
    except Exception as e:
        return False, f"Could not connect to the database: {e}", []
    try:
        import pos
        mapping, _ = pos.resolve(cfg, paths.res_dir())
        venues = logic.list_venues(db, mapping)
    except Exception as e:
        return True, (f"Connected to {chk.get('ServerName')} / {chk.get('DbName')}, "
                      f"but could not list venues: {e}"), []
    return True, (f"Connected to {chk.get('ServerName')} / {chk.get('DbName')} "
                  f"(Idealpos tables: {chk.get('IdealposTables')})"), venues


def _push_target():
    """The command the daily task should run: the exe with --push when frozen,
    else push.bat beside the scripts."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --push'
    return f'"{paths.app_path("push.bat")}"'


def schedule_daily(time_hhmm="07:30"):
    """Register the daily POS push as a Windows scheduled task. (ok, message)."""
    if os.name != "nt":
        return False, "Automatic scheduling is a Windows feature (skipped here)."
    cmd = ["schtasks", "/Create", "/SC", "DAILY", "/TN", "Clearpour POS push",
           "/TR", _push_target(), "/ST", time_hhmm, "/F"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode == 0:
            return True, f"Scheduled daily at {time_hhmm}."
        return False, (r.stderr or r.stdout or "schtasks failed").strip()
    except Exception as e:
        return False, str(e)


def first_push():
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--push"]
    else:
        cmd = [sys.executable, paths.app_path("pos_push.py")]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=paths.app_dir())
        return r.returncode == 0, (r.stdout + r.stderr).strip()
    except Exception as e:
        return False, str(e)


# -------------------------------------------------------------------- flow ----
def run():
    print("\n==============================================")
    print("   Clearpour connector - setup")
    print("==============================================\n")

    driver = have_driver()
    if not driver:
        print("  The SQL Server database driver isn't installed yet.")
        print("  Please install 'ODBC Driver 17 for SQL Server' (free from Microsoft),")
        print("  then run this setup again.\n")
        input("  Press Enter to close.")
        return 1
    print(f"  Database driver found: {driver}\n")

    cfg = load_base()
    db = cfg.setdefault("db", {})
    db["driver"] = driver

    # Try to find the Idealpos database automatically (like the old discover.bat).
    print("  Searching this PC for your Idealpos database...")
    try:
        import dbfind
        hit = dbfind.autodetect(driver=driver)
    except Exception as e:
        hit = None
        print(f"  (auto-search unavailable: {e})")
    if hit:
        auth = "Windows login" if hit["windowsAuth"] else "a SQL login"
        print(f"  Found it: server '{hit['server']}', database "
              f"'{hit['database']}' (via {auth}).")
        if ask("  Use this database? (Y/n)", "Y").lower().startswith("y"):
            db["server"] = hit["server"]
            db["database"] = hit["database"]
            if hit["windowsAuth"]:
                db["windowsAuth"] = True
                db.pop("user", None)
                db.pop("password", None)
            else:
                db["user"] = ask("SQL username", db.get("user", ""))
                db["password"] = ask("SQL password", db.get("password", ""))
        else:
            hit = None
    else:
        print("  Couldn't find it automatically - please enter it by hand.")

    if not hit:
        print("\n  Your Idealpos database (ask your POS tech if unsure):")
        db["server"] = ask("SQL server name\\instance", db.get("server", ""))
        db["database"] = ask("Database name", db.get("database", "IPSTransaction"))
        db["user"] = ask("SQL username", db.get("user", ""))
        db["password"] = ask("SQL password", db.get("password", ""))
        db.pop("windowsAuth", None)

    cloud = cfg.setdefault("cloud", {})
    cloud.setdefault("pushUrl", "https://clearpour.vercel.app")
    print("\n  Your Clearpour account key (from your welcome email / account page):")
    cloud["ingestToken"] = ask("Account key (cpk_...)", cloud.get("ingestToken", ""))
    save_config(cfg)
    print("\n  Saved your settings. Testing the connection...\n")

    ok, msg, venues = test_connection(cfg)
    print("  " + msg)
    if not ok:
        print("\n  Fix the details above and run setup again.")
        input("  Press Enter to close.")
        return 2
    if venues:
        print(f"  Found {len(venues)} venue(s): {', '.join(venues)}")
    print()

    if ask("Run automatically every morning? (Y/n)", "Y").lower().startswith("y"):
        sok, smsg = schedule_daily()
        print("  " + smsg)
    print("\n  Sending the first update now...")
    pok, pmsg = first_push()
    print("  " + (pmsg.splitlines()[-1] if pmsg else ("done" if pok else "failed")))

    print("\n  All set. Your dashboard will update every morning.\n")
    input("  Press Enter to close.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(run())
    except KeyboardInterrupt:
        pass
