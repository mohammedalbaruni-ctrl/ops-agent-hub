"""A small analytics warehouse (DuckDB) and the read-only access the BI agent gets.

DuckDB is one file with the SQL dialect of a column store, so the same star schema and the
same queries would move to Snowflake, BigQuery or Microsoft Fabric with little change.

Build it from the operations history:

    python -m scripts.build_warehouse

Star schema:
  dim_date            one row per day: date, year_month, iso_week, weekday
  dim_vendor          vendor_id, vendor_name
  fact_tickets        support tickets: tier, category, topic, priority, has_kb_article, outcome, resolution_hours
  fact_invoices       supplier invoices: vendor_id, amount_eur, issue, price_diff_pct, decision, review_hours
  fact_access_requests  role, system, level, is_standard, decision
  fact_agent_runs     agent, status, seconds, tokens, tool_errors, needed_human

Safety for the agent's SQL, in layers:
  - the file is opened read_only, so nothing can be changed even by a valid statement
  - external access is off: no reading local files or URLs (read_csv('/etc/...') fails)
  - one statement, and it must be a SELECT or WITH query
  - results are capped at MAX_ROWS and every query has a time limit
"""
import re
import sqlite3
import threading
from pathlib import Path

import duckdb

from ops_hub.tools import ToolError

MAX_ROWS = 200
TIMEOUT_S = 10.0

DESCRIPTIONS = {
    "dim_date": "Calendar: one row per day (date, year_month like 2026-09, iso_week, weekday).",
    "dim_vendor": "Suppliers: vendor_id, vendor_name.",
    "fact_tickets": "Support tickets Jul-Dec 2026. outcome = answered_by_agent | escalated. "
                    "has_kb_article = a knowledge-base article answers this topic. resolution_hours = time to resolve.",
    "fact_invoices": "Supplier invoices. issue = none | price | qty_short. decision = auto_posted | approved | rejected "
                     "(approved/rejected = a human reviewer decided). price_diff_pct = invoice vs PO price, in %.",
    "fact_access_requests": "System access requests for employees. is_standard = included in the role profile. "
                            "decision = granted (automatic) | approved | rejected (by a manager).",
    "fact_agent_runs": "Runs of the AI agents: status, seconds, input/output tokens, tool_errors, needed_human.",
}


def build(history_db: Path, systems_db: Path, out: Path) -> dict[str, int]:
    """(Re)build the warehouse from the operational history. Returns row counts per table."""
    out.unlink(missing_ok=True)
    con = duckdb.connect(str(out))
    src = sqlite3.connect(history_db)
    sysdb = sqlite3.connect(systems_db)
    try:
        def load(name: str, sql: str, rows) -> None:
            con.execute(sql)
            if rows:
                marks = ",".join("?" * len(rows[0]))
                con.executemany(f"INSERT INTO {name} VALUES ({marks})", rows)

        load("dim_vendor", "CREATE TABLE dim_vendor (vendor_id VARCHAR PRIMARY KEY, vendor_name VARCHAR)",
             sysdb.execute("SELECT vendor_id, name FROM vendors").fetchall())
        load("fact_tickets", """CREATE TABLE fact_tickets (ticket_id VARCHAR PRIMARY KEY, date DATE, tier VARCHAR,
             category VARCHAR, topic VARCHAR, priority VARCHAR, has_kb_article BOOLEAN, outcome VARCHAR,
             resolution_hours DOUBLE)""",
             [(t, d, tier, cat, topic, pr, kb is not None, out_, h) for t, d, tier, cat, topic, pr, kb, out_, h in
              src.execute("SELECT * FROM hist_tickets").fetchall()])
        load("fact_invoices", """CREATE TABLE fact_invoices (invoice_id VARCHAR PRIMARY KEY, date DATE,
             vendor_id VARCHAR, amount_eur DOUBLE, issue VARCHAR, price_diff_pct DOUBLE, decision VARCHAR,
             review_hours DOUBLE)""", src.execute("SELECT * FROM hist_invoices").fetchall())
        load("fact_access_requests", """CREATE TABLE fact_access_requests (request_id VARCHAR PRIMARY KEY,
             date DATE, role VARCHAR, system VARCHAR, level VARCHAR, is_standard BOOLEAN, decision VARCHAR)""",
             [(r, d, role, s, lvl, bool(std), dec) for r, d, role, s, lvl, std, dec in
              src.execute("SELECT * FROM hist_access").fetchall()])
        load("fact_agent_runs", """CREATE TABLE fact_agent_runs (run_id VARCHAR PRIMARY KEY, date DATE,
             agent VARCHAR, status VARCHAR, seconds DOUBLE, input_tokens INTEGER, output_tokens INTEGER,
             tool_errors INTEGER, needed_human BOOLEAN)""",
             [(*r[:8], bool(r[8])) for r in src.execute("SELECT * FROM hist_runs").fetchall()])
        con.execute("""CREATE TABLE dim_date AS
            SELECT d::DATE AS date, strftime(d, '%Y-%m') AS year_month, weekofyear(d) AS iso_week,
                   dayname(d) AS weekday
            FROM range(DATE '2026-07-01', DATE '2027-01-01', INTERVAL 1 DAY) t(d)""")
        return {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in DESCRIPTIONS}
    finally:
        con.close()
        src.close()
        sysdb.close()


_ALLOWED_START = re.compile(r"^\s*(select|with)\b", re.I)


class Warehouse:
    def __init__(self, path: Path):
        if not Path(path).exists():
            raise FileNotFoundError(f"{path} not found; run python -m scripts.build_warehouse")
        self.path = Path(path)

    def _connect(self):
        return duckdb.connect(str(self.path), read_only=True, config={"enable_external_access": False})

    def list_tables(self) -> list[dict]:
        con = self._connect()
        try:
            out = []
            for table, desc in DESCRIPTIONS.items():
                cols = con.execute("SELECT column_name, data_type FROM information_schema.columns "
                                   "WHERE table_name = ? ORDER BY ordinal_position", [table]).fetchall()
                rows = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                out.append({"table": table, "description": desc, "rows": rows,
                            "columns": {c: t for c, t in cols}})
            return out
        finally:
            con.close()

    def query(self, sql: str) -> dict:
        sql = sql.strip().rstrip(";").strip()
        if not _ALLOWED_START.match(sql):
            raise ToolError("only SELECT (or WITH ... SELECT) queries are allowed")
        if ";" in sql:
            raise ToolError("one statement per query")
        con = self._connect()
        timer = threading.Timer(TIMEOUT_S, con.interrupt)
        timer.start()
        try:
            cur = con.execute(f"SELECT * FROM ({sql}) AS q LIMIT {MAX_ROWS + 1}")
            cols = [d[0] for d in cur.description]
            rows = cur.fetchall()
        except duckdb.InterruptException:
            raise ToolError(f"query took longer than {TIMEOUT_S:.0f}s; aggregate more or filter")
        except duckdb.Error as e:
            # the agent sees the database's message so it can fix its SQL, never a stack trace
            raise ToolError(f"SQL error: {str(e).splitlines()[0][:300]}")
        finally:
            timer.cancel()
            con.close()
        truncated = len(rows) > MAX_ROWS
        rows = rows[:MAX_ROWS]
        return {"columns": cols, "rows": [[_plain(v) for v in r] for r in rows],
                "row_count": len(rows), "truncated": truncated}


def _plain(v):
    if isinstance(v, float):
        return round(v, 4)
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v
