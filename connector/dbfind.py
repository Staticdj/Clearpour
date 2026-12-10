"""
Auto-discovery of the Idealpos SQL Server database, so the user doesn't have to
know the server\\instance name. It:

  1. enumerates the SQL Server instances installed on THIS PC (Windows registry),
  2. tries each one (Windows login first, then a supplied SQL login),
  3. looks for the database that has the Idealpos tables,
  4. returns {server, database, windowsAuth} ready to drop into config.json.

Works when SQL Server is on this PC (the usual on-site case). If the database is
on a different server, auto-find can't see it and the user enters it manually.
"""
import os


def list_local_instances():
    """SQL Server instances installed on this machine, as server strings."""
    servers = []
    try:
        import winreg
    except Exception:
        return servers  # not Windows
    sub = r"SOFTWARE\Microsoft\Microsoft SQL Server\Instance Names\SQL"
    for view in (getattr(winreg, "KEY_WOW64_64KEY", 0), getattr(winreg, "KEY_WOW64_32KEY", 0)):
        try:
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, sub, 0,
                                 winreg.KEY_READ | view)
        except Exception:
            continue
        try:
            i = 0
            while True:
                try:
                    name, _val, _t = winreg.EnumValue(key, i)
                except OSError:
                    break
                i += 1
                srv = "localhost" if name.upper() == "MSSQLSERVER" else f"localhost\\{name}"
                if srv not in servers:
                    servers.append(srv)
        finally:
            winreg.CloseKey(key)
    return servers


def _cfg(server, database, user, password, driver):
    c = {"server": server, "database": database,
         "driver": driver or "ODBC Driver 17 for SQL Server", "connectTimeout": 4}
    if user:
        c["user"] = user
        c["password"] = password
    else:
        c["windowsAuth"] = True
    return c


# Database names Idealpos commonly uses, tried directly first. A POS login is
# often scoped to just this database and cannot read master, so we must NOT
# depend on enumerating sys.databases.
KNOWN_DB_NAMES = ("IPSTransaction", "Idealpos", "IdealPOS", "IPS")


def _accept(server, dbname, user, driver, chk):
    return {"server": server, "database": dbname, "windowsAuth": not user,
            "version": chk.get("Version") if chk else None}


def probe_server(server, user=None, password=None, driver=None):
    """Find an Idealpos database on `server`. Returns a dict or None.

    Tries the well-known Idealpos database names directly first (the usual case,
    and the only one that works for a login scoped to that database). Only if
    none connect does it fall back to listing databases from master.
    """
    try:
        from db import Db
    except Exception:
        return None

    # 1) direct connect to a well-known Idealpos database name
    for dbname in KNOWN_DB_NAMES:
        try:
            chk = Db(_cfg(server, dbname, user, password, driver)).check()
        except Exception:
            continue
        # connecting to a DB literally named IPSTransaction is proof enough;
        # for other names require at least one Idealpos table.
        if dbname.lower() == "ipstransaction" or (chk.get("IdealposTables") or 0) >= 1:
            return _accept(server, dbname, user, driver, chk)

    # 2) fall back to enumerating databases via master (needs master access)
    try:
        rows, _ = Db(_cfg(server, "master", user, password, driver)).query(
            "SELECT name FROM sys.databases WHERE database_id > 4 "
            "ORDER BY CASE WHEN name = 'IPSTransaction' THEN 0 ELSE 1 END, name")
    except Exception:
        rows = []
    for r in rows:
        dbname = r["name"]
        if dbname in KNOWN_DB_NAMES:
            continue  # already tried
        try:
            chk = Db(_cfg(server, dbname, user, password, driver)).check()
            if (chk.get("IdealposTables") or 0) >= 2:
                return _accept(server, dbname, user, driver, chk)
        except Exception:
            continue
    return None


def autodetect(user=None, password=None, driver=None):
    """Scan local instances (Windows login, then supplied SQL login) for Idealpos.
    Returns the first match dict, or None."""
    instances = list_local_instances() or ["localhost"]
    # try Windows auth first (no creds), then the supplied SQL login
    cred_sets = [(None, None)]
    if user:
        cred_sets.append((user, password))
    for u, p in cred_sets:
        for srv in instances:
            hit = probe_server(srv, u, p, driver)
            if hit:
                return hit
    return None


def describe():
    """Human-readable scan summary for discover.bat."""
    lines = []
    inst = list_local_instances()
    if inst:
        lines.append("SQL Server instances on this PC: " + ", ".join(inst))
    else:
        lines.append("No local SQL Server instances found in the registry "
                     "(the database may be on another PC).")
    hit = autodetect()
    if hit:
        auth = "Windows login" if hit["windowsAuth"] else "SQL login"
        lines.append(f"Found Idealpos: server '{hit['server']}', database "
                     f"'{hit['database']}' (via {auth}).")
    elif inst:
        lines.append("A SQL login (username/password) is needed to read it - "
                     "run setup.bat and it will ask for that, then connect.")
    else:
        lines.append("No Idealpos database reachable from this PC - the database "
                     "may be on another server.")
    return "\n".join(lines), hit
