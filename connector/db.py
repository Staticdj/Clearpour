"""
SQL Server access for the Idealpos web app. Read-only: every query runs inside a
transaction at READ UNCOMMITTED that is always rolled back, so the app can never
change POS data. Uses pyodbc.
"""
import pyodbc


def connection_string(db):
    """db: dict with server, database, user, password, driver(optional), windowsAuth(optional)."""
    driver = db.get("driver") or "ODBC Driver 17 for SQL Server"
    parts = [f"DRIVER={{{driver}}}", f"SERVER={db['server']}", f"DATABASE={db['database']}"]
    if db.get("windowsAuth"):
        parts.append("Trusted_Connection=yes")
    else:
        parts.append(f"UID={db['user']}")
        parts.append(f"PWD={db['password']}")
    # SQL Server 2008 R2 predates modern TLS; don't force encryption, and trust the cert if used.
    parts.append("Encrypt=no")
    parts.append("TrustServerCertificate=yes")
    parts.append(f"Connection Timeout={int(db.get('connectTimeout', 10))}")
    return ";".join(parts)


class Db:
    def __init__(self, db_cfg):
        self.cfg = db_cfg
        self.cstr = connection_string(db_cfg)
        self.timeout = int(db_cfg.get("queryTimeout", 120))

    def check(self):
        """Quick connectivity + sanity test. Returns a dict, raises on failure."""
        rows, _ = self.query(
            "SELECT CAST(@@SERVERNAME AS nvarchar(200)) AS ServerName, DB_NAME() AS DbName, "
            "(SELECT COUNT(*) FROM sys.tables WHERE name IN ('Transactions','TransactionsLine','FuncSales')) AS IdealposTables, "
            "CAST(SERVERPROPERTY('ProductVersion') AS nvarchar(50)) AS Version")
        return rows[0] if rows else {}

    def query(self, sql, params=None):
        """Run one read-only query. Returns (rows_as_dicts, column_names)."""
        conn = pyodbc.connect(self.cstr, timeout=int(self.cfg.get("connectTimeout", 10)), autocommit=False)
        try:
            try:
                conn.timeout = self.timeout   # query timeout lives on the connection
            except Exception:
                pass
            cur = conn.cursor()
            cur.execute("SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED")
            cur.execute(sql, params or [])
            cols = [c[0] for c in cur.description] if cur.description else []
            rows = []
            for r in cur.fetchall():
                rows.append({cols[i]: _conv(r[i]) for i in range(len(cols))})
            return rows, cols
        finally:
            try:
                conn.rollback()   # never commit anything
            except Exception:
                pass
            conn.close()


def _conv(v):
    """Make values JSON-friendly."""
    import decimal
    import datetime as _dt
    if v is None:
        return None
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (_dt.datetime, _dt.date)):
        return v.isoformat(sep=" ")
    if isinstance(v, (bytes, bytearray)):
        return v.hex()
    return v
