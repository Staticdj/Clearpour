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


def _serve_target():
    """The command the always-on relay task runs."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --serve'
    return f'"{paths.app_path("serve.bat")}"'


CREATE_NO_WINDOW = 0x08000000


def _pythonw():
    """pythonw.exe (no console) beside python.exe, so the relay runs windowless."""
    cand = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return cand if os.path.exists(cand) else sys.executable


def _start_relay_now():
    """Start the relay as a hidden background process (no window) so setup can
    close and the relay keeps running. No admin needed."""
    try:
        if getattr(sys, "frozen", False):
            subprocess.Popen([sys.executable, "--serve"], cwd=paths.app_dir(),
                             creationflags=CREATE_NO_WINDOW, close_fds=True)
        else:
            subprocess.Popen([_pythonw(), paths.app_path("relay.py")], cwd=paths.app_dir(),
                             creationflags=CREATE_NO_WINDOW, close_fds=True)
        return True
    except Exception:
        return False


def _install_autostart():
    """Add a zero-window launcher to the user's Startup folder so the relay
    starts hidden at logon. No administrator rights required."""
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return False
    startup = os.path.join(appdata, "Microsoft", "Windows", "Start Menu",
                           "Programs", "Startup")
    if not os.path.isdir(startup):
        return False
    # remove any older visible-window launcher
    old = os.path.join(startup, "Clearpour relay.bat")
    if os.path.exists(old):
        try:
            os.remove(old)
        except Exception:
            pass
    appdir = paths.app_dir()
    if getattr(sys, "frozen", False):
        run = 'q & "' + sys.executable + '" & q & " --serve"'
    else:
        run = 'q & "' + _pythonw() + '" & q & " " & q & "' + paths.app_path("relay.py") + '" & q'
    # A .vbs in the Startup folder runs with no console window at all.
    vbs = ('Set sh = CreateObject("WScript.Shell")\r\n'
           'q = Chr(34)\r\n'
           'sh.CurrentDirectory = "' + appdir + '"\r\n'
           'sh.Run ' + run + ', 0, False\r\n')
    try:
        with open(os.path.join(startup, "Clearpour relay.vbs"), "w") as f:
            f.write(vbs)
        return True
    except Exception:
        return False


def schedule_relay():
    """Start the live relay now and set it to auto-start at logon. Works without
    administrator rights (uses the Startup folder, not Task Scheduler)."""
    if os.name != "nt":
        return False, "The live relay is a Windows background task (skipped here)."
    started = _start_relay_now()
    auto = _install_autostart()
    if started and auto:
        return True, ("Live relay started in the background (no window) and set to "
                      "start automatically at logon. Use stop-relay.bat to stop it.")
    if started:
        return True, ("Live relay started in the background. (Couldn't set auto-start - "
                      "run serve.bat after a reboot.)")
    return False, "Couldn't start the relay - double-click serve.bat to run it."


def _maxfeed_cmd():
    """(argv, vbs_run) for launching the MAX feed, frozen or from source."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--maxfeed"], 'q & "' + sys.executable + '" & q & " --maxfeed"'
    cp = paths.app_path("clearpour.py")
    return ([_pythonw(), cp, "--maxfeed"],
            'q & "' + _pythonw() + '" & q & " " & q & "' + cp + '" & q & " --maxfeed"')


def _start_maxfeed_now():
    try:
        argv, _ = _maxfeed_cmd()
        subprocess.Popen(argv, cwd=paths.app_dir(),
                         creationflags=CREATE_NO_WINDOW, close_fds=True)
        return True
    except Exception:
        return False


def _install_maxfeed_autostart():
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return False
    startup = os.path.join(appdata, "Microsoft", "Windows", "Start Menu",
                           "Programs", "Startup")
    if not os.path.isdir(startup):
        return False
    _, run = _maxfeed_cmd()
    vbs = ('Set sh = CreateObject("WScript.Shell")\r\n'
           'q = Chr(34)\r\n'
           'sh.CurrentDirectory = "' + paths.app_dir() + '"\r\n'
           'sh.Run ' + run + ', 0, False\r\n')
    try:
        with open(os.path.join(startup, "Clearpour MAX feed.vbs"), "w") as f:
            f.write(vbs)
        return True
    except Exception:
        return False


def remove_maxfeed_autostart():
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return
    p = os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs",
                     "Startup", "Clearpour MAX feed.vbs")
    try:
        if os.path.exists(p):
            os.remove(p)
    except Exception:
        pass


def _maxfeed_enabled():
    try:
        import json
        with open(paths.app_path("config.json"), encoding="utf-8-sig") as f:
            return bool((json.load(f).get("maxApi") or {}).get("enabled"))
    except Exception:
        return False


def schedule_maxfeed(force=False):
    """Start the MAX gaming feed now and auto-start it at logon (windowless, no
    admin). No-op unless maxApi.enabled is true in config.json (so it never runs
    before you're enrolled). Pass force=True to set it up regardless."""
    if os.name != "nt":
        return False, "The MAX feed is a Windows background task (skipped here)."
    if not force and not _maxfeed_enabled():
        return False, ("MAX feed not enabled - set maxApi.enabled to true in "
                       "config.json and enrol first (python -m maxfeed.enrol).")
    started = _start_maxfeed_now()
    auto = _install_maxfeed_autostart()
    if started and auto:
        return True, ("MAX gaming feed started in the background (no window) and set "
                      "to start at logon. Use stop-maxfeed.bat to stop it.")
    if started:
        return True, ("MAX feed started in the background. (Couldn't set auto-start - "
                      "run serve-maxfeed.bat after a reboot.)")
    return False, "Couldn't start the MAX feed - double-click serve-maxfeed.bat to run it."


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
    instances, hit = [], None
    try:
        import dbfind
        instances = dbfind.list_local_instances()
        hit = dbfind.autodetect(driver=driver)          # Windows login first
    except Exception as e:
        print(f"  (auto-search unavailable: {e})")

    # Found via Windows login - nothing to enter.
    if hit and hit.get("windowsAuth"):
        print(f"  Found it: server '{hit['server']}', database '{hit['database']}' "
              f"(Windows login - no password needed).")
        if ask("  Use this database? (Y/n)", "Y").lower().startswith("y"):
            db["server"] = hit["server"]
            db["database"] = hit["database"]
            db["windowsAuth"] = True
            db.pop("user", None)
            db.pop("password", None)
        else:
            hit = None

    # Found a SQL Server but couldn't confirm it silently - ask how to log in.
    # Idealpos is most often set up with a Windows login, so offer that first.
    elif instances:
        srv = instances[0]
        print(f"  Found SQL Server: {', '.join(instances)}")
        if ask("  Does Idealpos use this PC's Windows login? (Y/n)", "Y").lower().startswith("y"):
            db["server"] = srv
            db["windowsAuth"] = True
            db.pop("user", None)
            db.pop("password", None)
            try:
                h = dbfind.autodetect(driver=driver)
            except Exception:
                h = None
            db["database"] = h["database"] if h else "IPSTransaction"
        else:
            print("  Enter the SQL username/password (ask your POS tech if unsure).")
            user = ask("SQL username", "")
            pwd = ask("SQL password", "")
            try:
                h = dbfind.autodetect(user=user, password=pwd, driver=driver)
            except Exception:
                h = None
            db["server"] = h["server"] if h else ask("SQL server name\\instance", srv)
            db["database"] = h["database"] if h else ask("Database name", "IPSTransaction")
            db["user"] = user
            db["password"] = pwd
            db.pop("windowsAuth", None)
        hit = True  # we have what we need

    # Nothing found at all - full manual entry.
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

    if ask("Run the daily summary automatically every morning? (Y/n)", "Y").lower().startswith("y"):
        sok, smsg = schedule_daily()
        print("  " + smsg)
    print("\n  Sending the first update now...")
    pok, pmsg = first_push()
    print("  " + (pmsg.splitlines()[-1] if pmsg else ("done" if pok else "failed")))

    print("\n  The live relay lets managers see live data (Brief, Overview, Flags,")
    print("  Ask) on their phones. It runs quietly in the background on this PC.")
    if ask("  Install and start the live relay now? (Y/n)", "Y").lower().startswith("y"):
        rok, rmsg = schedule_relay()
        print("  " + rmsg)

    print("\n  All set. Your dashboard updates every morning, and the live")
    print("  screens work whenever this PC is on.\n")
    input("  Press Enter to close.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(run())
    except KeyboardInterrupt:
        pass
