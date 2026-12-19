"""Mock business systems for a fictional SaaS company, "Lumora Software".

One SQLite file stands in for four systems an internal agent would touch:
  - CRM          accounts
  - Ticketing    tickets, kb_articles
  - ERP          vendors, purchase_orders, goods_receipts, invoices
  - HR (HRIS)    employees, onboarding_tasks, access_requests

All data is invented. Agents never reach these tables directly: they go through
the MCP server (ops_hub/mcp_server.py), which validates every argument.
"""
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    account_id TEXT PRIMARY KEY, name TEXT, tier TEXT, arr_eur INTEGER, csm TEXT);
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id TEXT PRIMARY KEY, account_id TEXT, subject TEXT, body TEXT,
    status TEXT, category TEXT, priority TEXT, draft_reply TEXT, assignee TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS kb_articles (
    kb_id TEXT PRIMARY KEY, title TEXT, body TEXT);
CREATE TABLE IF NOT EXISTS vendors (
    vendor_id TEXT PRIMARY KEY, name TEXT);
CREATE TABLE IF NOT EXISTS purchase_orders (
    po_id TEXT PRIMARY KEY, vendor_id TEXT, item TEXT, qty INTEGER, unit_price_eur REAL, status TEXT);
CREATE TABLE IF NOT EXISTS goods_receipts (
    receipt_id TEXT PRIMARY KEY, po_id TEXT, qty_received INTEGER, received_on TEXT);
CREATE TABLE IF NOT EXISTS invoices (
    invoice_id TEXT PRIMARY KEY, vendor_id TEXT, po_id TEXT, qty INTEGER,
    unit_price_eur REAL, amount_eur REAL, status TEXT);
CREATE TABLE IF NOT EXISTS employees (
    employee_id TEXT PRIMARY KEY, display_name TEXT, role TEXT, department TEXT,
    start_date TEXT, manager_id TEXT, status TEXT);
CREATE TABLE IF NOT EXISTS onboarding_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, employee_id TEXT, task TEXT, owner TEXT, due TEXT);
CREATE TABLE IF NOT EXISTS access_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT, employee_id TEXT, system TEXT, level TEXT, status TEXT);
"""

SEED = {
    "accounts": [
        ("ACC-1001", "Aurelia Bank", "Enterprise", 480000, "G. Ferri"),
        ("ACC-1002", "Verdi Logistics", "Mid-market", 62000, "S. Conti"),
        ("ACC-1003", "Pixel Studio", "SMB", 4800, "S. Conti"),
    ],
    "tickets": [
        ("TCK-5001", "ACC-1003", "Can't find the export button",
         "Hi, where do I export the license report to CSV? Thanks", "open", None, None, None, None, "2026-12-15"),
        ("TCK-5002", "ACC-1001", "URGENT: admins locked out after policy change",
         "Since this morning none of our 40 tenant admins can sign in after we applied the new "
         "conditional access template. Business is blocked.", "open", None, None, None, None, "2026-12-16"),
        ("TCK-5003", "ACC-1002", "Invoice shows wrong number of seats",
         "Our December invoice charges 250 seats but we only have 220 users.", "open", None, None, None, None, "2026-12-16"),
        ("TCK-5004", "ACC-1002", "Feature idea",
         "It would be great to schedule reports weekly instead of only daily.", "open", None, None, None, None, "2026-12-17"),
    ],
    "kb_articles": [
        ("KB-01", "Export the license report to CSV",
         "Open Reports > Licenses, then click Export in the top-right corner and choose CSV."),
        ("KB-02", "Recover admin access after a conditional access change",
         "Use the break-glass account to sign in, then roll back the policy from Policies > History. "
         "If no break-glass account exists, open a P1 ticket; support engineers can restore access."),
        ("KB-03", "Billing disputes",
         "Seat counts are billed on the peak active users of the month. Billing questions are handled "
         "by the Finance team, not Support."),
        ("KB-04", "Scheduling reports",
         "Reports can be scheduled daily. Weekly and monthly schedules are on the roadmap."),
    ],
    "vendors": [
        ("VEN-01", "Brightdesk Furniture"),
        ("VEN-02", "Cloudnine Hosting"),
        ("VEN-03", "Kappa Office Supplies"),
    ],
    "purchase_orders": [
        ("PO-7001", "VEN-01", "Standing desk", 10, 420.0, "open"),
        ("PO-7002", "VEN-02", "Dedicated server, monthly", 1, 3900.0, "open"),
        ("PO-7003", "VEN-03", "Laptop docks", 20, 95.0, "open"),
        ("PO-7004", "VEN-02", "GPU nodes, quarterly", 4, 2600.0, "open"),
    ],
    "goods_receipts": [
        ("GR-01", "PO-7001", 10, "2026-12-05"),
        ("GR-02", "PO-7002", 1, "2026-12-01"),
        ("GR-03", "PO-7003", 16, "2026-12-09"),
        ("GR-04", "PO-7004", 4, "2026-12-02"),
    ],
    "invoices": [
        # clean match, small amount -> can post automatically
        ("INV-9001", "VEN-01", "PO-7001", 10, 420.0, 4200.0, "received"),
        # price 3% above PO -> outside tolerance -> human approval
        ("INV-9002", "VEN-02", "PO-7002", 1, 4017.0, 4017.0, "received"),
        # billed 20 docks, only 16 received -> quantity mismatch -> human approval
        ("INV-9003", "VEN-03", "PO-7003", 20, 95.0, 1900.0, "received"),
        # clean match but above the auto-post limit -> human approval
        ("INV-9004", "VEN-02", "PO-7004", 4, 2600.0, 10400.0, "received"),
    ],
    "employees": [
        ("EMP-3001", "New hire A", "Support Engineer", "Support", "2027-01-11", "EMP-2001", "hired"),
        ("EMP-3002", "New hire B", "Financial Accountant", "Finance", "2027-01-11", "EMP-2002", "hired"),
        ("EMP-2001", "Support lead", "Support Manager", "Support", "2022-03-01", None, "active"),
        ("EMP-2002", "Finance lead", "Finance Manager", "Finance", "2021-09-01", None, "active"),
    ],
}


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(path: Path, reset: bool = False) -> None:
    """Create the schema and load the demo data. reset=True starts from a clean copy."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as conn:
        if reset:
            for table in list(SEED) + ["onboarding_tasks", "access_requests"]:
                conn.execute(f"DROP TABLE IF EXISTS {table}")
        conn.executescript(SCHEMA)
        for table, rows in SEED.items():
            if conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0:
                marks = ",".join("?" * len(rows[0]))
                conn.executemany(f"INSERT INTO {table} VALUES ({marks})", rows)
