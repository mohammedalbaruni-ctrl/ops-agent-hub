"""Generate six months of SYNTHETIC operations history for the insights analysis.

The demo systems hold a handful of rows; spotting patterns needs volume. This writes
data/history.db with tickets, invoices, access requests and agent runs from July to
December 2026. Patterns are planted on purpose (documented below) so the analysis has
something real to find and the tests can check it finds them.

    python -m scripts.generate_history            # seed 7, ~1,900 rows

Planted patterns:
- Support: five recurring topics have no knowledge-base article, so they are escalated.
- Finance: reviewers approve almost every clean invoice above the EUR 5,000 auto-post limit,
  and most price differences between 2% and 3%; they reject most quantity shortfalls.
- HR: Support Engineers keep asking for standard CRM access (approved), admin requests are
  mostly rejected.
"""
import argparse
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from ops_hub.config import ROOT

SCHEMA = """
DROP TABLE IF EXISTS hist_tickets; DROP TABLE IF EXISTS hist_invoices;
DROP TABLE IF EXISTS hist_access; DROP TABLE IF EXISTS hist_runs;
CREATE TABLE hist_tickets (ticket_id TEXT, created TEXT, tier TEXT, category TEXT, topic TEXT,
    priority TEXT, kb_article TEXT, outcome TEXT, resolution_hours REAL);
CREATE TABLE hist_invoices (invoice_id TEXT, received TEXT, vendor TEXT, amount_eur REAL,
    issue TEXT, price_diff_pct REAL, decision TEXT, review_hours REAL);
CREATE TABLE hist_access (request_id TEXT, requested TEXT, role TEXT, system TEXT, level TEXT,
    standard INTEGER, decision TEXT);
CREATE TABLE hist_runs (run_id TEXT, day TEXT, agent TEXT, status TEXT, seconds REAL,
    input_tokens INTEGER, output_tokens INTEGER, tool_errors INTEGER, needed_human INTEGER);
"""

# topic -> (category, KB article that answers it or None, weight)
TOPICS = {
    "export license report": ("how_to", "KB-01", 10),
    "admins locked out after policy change": ("incident", "KB-02", 4),
    "seat count on invoice": ("billing", "KB-03", 6),
    "weekly report schedule": ("feature_request", "KB-04", 5),
    "add a tenant admin": ("how_to", "KB-05", 7),
    "audit log retention": ("how_to", "KB-06", 4),
    "SSO setup": ("how_to", "KB-07", 6),
    "API rate limit 429": ("how_to", "KB-13", 5),
    "restore deleted policy": ("how_to", "KB-16", 5),
    # gaps: asked often, no article
    "PowerShell module install error": ("how_to", None, 9),
    "Intune device not syncing": ("how_to", None, 8),
    "sensitivity labels missing in report": ("how_to", None, 7),
    "bulk license reassignment": ("how_to", None, 6),
    "Teams guest access report": ("how_to", None, 5),
    "mailbox permission report empty": ("how_to", "KB-15", 4),
}


def days(start: date, n: int, rng: random.Random) -> str:
    return (start + timedelta(days=rng.randrange(n))).isoformat()


def generate(path: Path, seed: int = 7) -> dict:
    rng = random.Random(seed)
    start, span = date(2026, 7, 1), 183
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)

    names, weights = list(TOPICS), [TOPICS[t][2] for t in TOPICS]
    tickets = []
    for i in range(900):
        topic = rng.choices(names, weights)[0]
        cat, kb, _ = TOPICS[topic]
        tier = rng.choices(["Enterprise", "Mid-market", "SMB"], [2, 3, 5])[0]
        pr = "P1" if cat == "incident" else ("P4" if cat == "feature_request" else rng.choice(["P3", "P3", "P2"]))
        if cat == "how_to" and kb and rng.random() < 0.88:
            outcome, hours = "answered_by_agent", rng.uniform(0.05, 0.4)
        else:
            outcome, hours = "escalated", rng.uniform(3, 30) if cat == "how_to" else rng.uniform(1, 12)
        tickets.append((f"T-{i:05d}", days(start, span, rng), tier, cat, topic, pr, kb, outcome, round(hours, 2)))
    conn.executemany("INSERT INTO hist_tickets VALUES (?,?,?,?,?,?,?,?,?)", tickets)

    invoices = []
    for i in range(500):
        amount = round(rng.lognormvariate(7.6, 0.9), 2)
        r = rng.random()
        if r < 0.55:
            issue, diff = "none", 0.0
        elif r < 0.75:
            issue, diff = "price", round(rng.uniform(2.01, 6.0), 2)
        else:
            issue, diff = "qty_short", 0.0
        if issue == "none" and amount < 5000:
            decision, hrs = "auto_posted", 0
        elif issue == "none":
            decision, hrs = ("approved" if rng.random() < 0.97 else "rejected"), rng.uniform(4, 48)
        elif issue == "price" and diff <= 3:
            decision, hrs = ("approved" if rng.random() < 0.92 else "rejected"), rng.uniform(4, 48)
        elif issue == "price":
            decision, hrs = ("approved" if rng.random() < 0.25 else "rejected"), rng.uniform(4, 48)
        else:
            decision, hrs = ("approved" if rng.random() < 0.15 else "rejected"), rng.uniform(4, 48)
        invoices.append((f"I-{i:05d}", days(start, span, rng), rng.choice(["VEN-01", "VEN-02", "VEN-03"]),
                         amount, issue, diff, decision, round(hrs, 1)))
    conn.executemany("INSERT INTO hist_invoices VALUES (?,?,?,?,?,?,?,?)", invoices)

    access = []
    combos = [  # (role, system, level, standard, approve probability, weight)
        ("Support Engineer", "ticketing", "standard", 1, 1.0, 10),
        ("Support Engineer", "crm", "read", 1, 1.0, 10),
        ("Support Engineer", "crm", "standard", 0, 0.93, 6),        # drift: should be standard
        ("Support Engineer", "tenant_admin", "admin", 0, 0.1, 3),
        ("Financial Accountant", "erp", "standard", 1, 1.0, 8),
        ("Financial Accountant", "erp", "admin", 0, 0.12, 4),
        ("Financial Accountant", "knowledge_base", "read", 0, 0.9, 1),
    ]
    for i in range(300):
        role, system, level, std, p, _ = rng.choices(combos, [c[5] for c in combos])[0]
        decision = "granted" if std else ("approved" if rng.random() < p else "rejected")
        access.append((f"A-{i:05d}", days(start, span, rng), role, system, level, std, decision))
    conn.executemany("INSERT INTO hist_access VALUES (?,?,?,?,?,?,?)", access)

    runs = []
    profile = {  # agent -> (median seconds, input tokens, output tokens, error rate, human rate)
        "support-triage": (18, 12000, 800, 0.04, 0.45),
        "ap-invoice-match": (12, 4200, 250, 0.01, 0.45),
        "hr-onboarding": (20, 6800, 400, 0.02, 0.25),
        "renewal-risk": (17, 5400, 300, 0.06, 0.0),
    }
    for i in range(200):
        agent = rng.choice(list(profile))
        sec, tin, tout, err, human = profile[agent]
        errors = int(rng.random() < err * 3)
        runs.append((f"R-{i:05d}", days(start, span, rng), agent, "failed" if rng.random() < err else "completed",
                     round(rng.uniform(0.6, 1.6) * sec, 1), int(rng.uniform(0.8, 1.2) * tin),
                     int(rng.uniform(0.8, 1.2) * tout), errors, int(rng.random() < human)))
    conn.executemany("INSERT INTO hist_runs VALUES (?,?,?,?,?,?,?,?,?)", runs)
    conn.commit()
    conn.close()
    return {"tickets": len(tickets), "invoices": len(invoices), "access": len(access), "runs": len(runs)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default=str(ROOT / "data" / "history.db"))
    counts = generate(Path(ap.parse_args().out), ap.parse_args().seed)
    print("synthetic history written:", counts)
