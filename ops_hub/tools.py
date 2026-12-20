"""Business-system operations that agents can call.

These are plain functions over the systems DB. The MCP server exposes them as
tools; tests call them directly. Rules that must never be left to the model
(tolerances, duplicate posting, missing drafts) are enforced here, in code.
"""
import re
import sqlite3

from ops_hub.systems import connect

# ERP three-way match: invoice price may differ from the PO by at most this much
PRICE_TOLERANCE = 0.02
# Invoices at or above this amount always need a human, even when they match
AUTO_POST_LIMIT_EUR = 5000.0

# Standard onboarding per role: tasks and the access a new hire gets by default.
# Anything outside this list, or any admin access, needs a manager's approval.
ROLE_PROFILES = {
    "Support Engineer": {
        "tasks": [("Laptop and accounts ready", "IT"), ("Ticketing tool training", "Support lead"),
                  ("Shadow 5 live tickets", "Support lead"), ("Security awareness course", "New hire")],
        "access": {"ticketing": "standard", "crm": "read", "knowledge_base": "standard"},
    },
    "Financial Accountant": {
        "tasks": [("Laptop and accounts ready", "IT"), ("ERP AP module training", "Finance lead"),
                  ("Review month-end close checklist", "Finance lead"), ("Security awareness course", "New hire")],
        "access": {"erp": "standard", "crm": "read"},
    },
}

TICKET_CATEGORIES = {"how_to", "incident", "billing", "feature_request"}
PRIORITIES = {"P1", "P2", "P3", "P4"}
ESCALATION_TEAMS = {"support_l2", "finance", "product"}
ACCESS_LEVELS = {"read", "standard", "admin"}


class ToolError(ValueError):
    """A refusal the agent should read and react to (bad input or a broken rule)."""


def _check_id(value: str, prefix: str) -> str:
    if not re.fullmatch(rf"{prefix}-\d{{2,5}}", value or ""):
        raise ToolError(f"'{value}' is not a valid {prefix} id (expected e.g. {prefix}-1234)")
    return value


def _one(conn: sqlite3.Connection, sql: str, arg: str, what: str) -> dict:
    row = conn.execute(sql, (arg,)).fetchone()
    if row is None:
        raise ToolError(f"{what} {arg} not found")
    return dict(row)


# ---------- CRM ----------

def crm_get_account(db, account_id: str) -> dict:
    _check_id(account_id, "ACC")
    with connect(db) as c:
        return _one(c, "SELECT * FROM accounts WHERE account_id = ?", account_id, "Account")


def crm_get_subscription(db, account_id: str) -> dict:
    _check_id(account_id, "ACC")
    with connect(db) as c:
        sub = _one(c, "SELECT * FROM subscriptions WHERE account_id = ?", account_id, "Subscription")
    sub["seat_usage_pct"] = round(100 * sub["seats_active"] / sub["seats_purchased"])
    return sub


def crm_open_tickets(db, account_id: str) -> list[dict]:
    _check_id(account_id, "ACC")
    with connect(db) as c:
        return [dict(r) for r in c.execute(
            "SELECT ticket_id, subject, body, status, category, priority FROM tickets "
            "WHERE account_id = ? AND status NOT IN ('replied', 'closed')", (account_id,))]


def crm_add_note(db, account_id: str, note: str) -> dict:
    crm_get_account(db, account_id)
    if not 10 <= len(note) <= 1000:
        raise ToolError("note must be between 10 and 1000 characters")
    with connect(db) as c:
        if c.execute("SELECT 1 FROM crm_notes WHERE account_id=? AND note=? AND created=date('now')",
                     (account_id, note)).fetchone():
            raise ToolError("this exact note was already saved today; do not add it again")
        c.execute("INSERT INTO crm_notes (account_id, note, created) VALUES (?, ?, date('now'))", (account_id, note))
    return {"account_id": account_id, "note_saved": True}


def crm_create_task(db, account_id: str, task: str, due_in_days: int) -> dict:
    acc = crm_get_account(db, account_id)
    if not 1 <= due_in_days <= 60:
        raise ToolError("due_in_days must be between 1 and 60")
    if not 10 <= len(task) <= 300:
        raise ToolError("task must be between 10 and 300 characters")
    with connect(db) as c:
        c.execute("INSERT INTO crm_tasks (account_id, owner, task, due) VALUES (?, ?, ?, date('now', ?))",
                  (account_id, acc["csm"], task, f"+{due_in_days} days"))
    return {"account_id": account_id, "owner": acc["csm"], "task_created": True}


# ---------- Ticketing ----------

def ticket_get(db, ticket_id: str) -> dict:
    _check_id(ticket_id, "TCK")
    with connect(db) as c:
        return _one(c, "SELECT * FROM tickets WHERE ticket_id = ?", ticket_id, "Ticket")


def kb_search(db, query: str, limit: int = 2, mode: str = "keyword", index=None) -> dict:
    """Search the knowledge base (keyword, vector or hybrid; see ops_hub/kb.py)."""
    from ops_hub.kb import search

    if not 3 <= len(query) <= 300:
        raise ToolError("query must be between 3 and 300 characters")
    with connect(db) as c:
        articles = [dict(r) for r in c.execute("SELECT * FROM kb_articles")]
    return search(articles, query, mode, index, limit)


def ticket_classify(db, ticket_id: str, category: str, priority: str) -> dict:
    ticket_get(db, ticket_id)
    if category not in TICKET_CATEGORIES:
        raise ToolError(f"category must be one of {sorted(TICKET_CATEGORIES)}")
    if priority not in PRIORITIES:
        raise ToolError(f"priority must be one of {sorted(PRIORITIES)}")
    with connect(db) as c:
        c.execute("UPDATE tickets SET category=?, priority=?, status='triaged' WHERE ticket_id=?",
                  (category, priority, ticket_id))
    return {"ticket_id": ticket_id, "category": category, "priority": priority, "status": "triaged"}


def ticket_draft_reply(db, ticket_id: str, text: str) -> dict:
    ticket_get(db, ticket_id)
    if not 20 <= len(text) <= 2000:
        raise ToolError("reply must be between 20 and 2000 characters")
    with connect(db) as c:
        c.execute("UPDATE tickets SET draft_reply=? WHERE ticket_id=?", (text, ticket_id))
    return {"ticket_id": ticket_id, "draft_saved": True}


def ticket_send_reply(db, ticket_id: str) -> dict:
    t = ticket_get(db, ticket_id)
    if not t["draft_reply"]:
        raise ToolError("no draft reply to send; call ticket_draft_reply first")
    if t["status"] == "replied":
        raise ToolError("a reply was already sent on this ticket")
    with connect(db) as c:
        c.execute("UPDATE tickets SET status='replied' WHERE ticket_id=?", (ticket_id,))
    return {"ticket_id": ticket_id, "sent": True}


def ticket_escalate(db, ticket_id: str, team: str, reason: str) -> dict:
    ticket_get(db, ticket_id)
    if team not in ESCALATION_TEAMS:
        raise ToolError(f"team must be one of {sorted(ESCALATION_TEAMS)}")
    if len(reason) < 10:
        raise ToolError("give a reason of at least 10 characters")
    with connect(db) as c:
        c.execute("UPDATE tickets SET status='escalated', assignee=? WHERE ticket_id=?", (team, ticket_id))
    return {"ticket_id": ticket_id, "escalated_to": team}


# ---------- ERP (accounts payable) ----------

def erp_get_invoice(db, invoice_id: str) -> dict:
    _check_id(invoice_id, "INV")
    with connect(db) as c:
        return _one(c, "SELECT * FROM invoices WHERE invoice_id = ?", invoice_id, "Invoice")


def erp_three_way_match(db, invoice_id: str) -> dict:
    """Compare invoice vs purchase order vs goods receipt, the standard AP control."""
    inv = erp_get_invoice(db, invoice_id)
    with connect(db) as c:
        po = _one(c, "SELECT * FROM purchase_orders WHERE po_id = ?", inv["po_id"], "PO")
        gr = c.execute("SELECT COALESCE(SUM(qty_received),0) FROM goods_receipts WHERE po_id=?",
                       (inv["po_id"],)).fetchone()[0]
    issues = []
    price_diff = (inv["unit_price_eur"] - po["unit_price_eur"]) / po["unit_price_eur"]
    if abs(price_diff) > PRICE_TOLERANCE:
        issues.append(f"unit price {price_diff:+.1%} vs PO (tolerance {PRICE_TOLERANCE:.0%})")
    if inv["qty"] > gr:
        issues.append(f"invoiced qty {inv['qty']} but only {gr} received")
    if inv["qty"] > po["qty"]:
        issues.append(f"invoiced qty {inv['qty']} above PO qty {po['qty']}")
    return {
        "invoice_id": invoice_id, "po_id": po["po_id"], "amount_eur": inv["amount_eur"],
        "po_unit_price_eur": po["unit_price_eur"], "invoice_unit_price_eur": inv["unit_price_eur"],
        "qty_ordered": po["qty"], "qty_received": gr, "qty_invoiced": inv["qty"],
        "matched": not issues, "issues": issues,
        "above_auto_post_limit": inv["amount_eur"] >= AUTO_POST_LIMIT_EUR,
    }


def erp_post_invoice(db, invoice_id: str) -> dict:
    inv = erp_get_invoice(db, invoice_id)
    if inv["status"] == "posted":
        raise ToolError(f"{invoice_id} is already posted; refusing to post twice")
    with connect(db) as c:
        c.execute("UPDATE invoices SET status='posted' WHERE invoice_id=?", (invoice_id,))
    return {"invoice_id": invoice_id, "status": "posted"}


def erp_hold_invoice(db, invoice_id: str, reason: str) -> dict:
    erp_get_invoice(db, invoice_id)
    if len(reason) < 10:
        raise ToolError("give a reason of at least 10 characters")
    with connect(db) as c:
        c.execute("UPDATE invoices SET status='on_hold' WHERE invoice_id=?", (invoice_id,))
    return {"invoice_id": invoice_id, "status": "on_hold", "reason": reason}


# ---------- HR ----------

def hr_get_employee(db, employee_id: str) -> dict:
    _check_id(employee_id, "EMP")
    with connect(db) as c:
        return _one(c, "SELECT * FROM employees WHERE employee_id = ?", employee_id, "Employee")


def hr_role_profile(role: str) -> dict:
    if role not in ROLE_PROFILES:
        raise ToolError(f"no standard profile for role '{role}'; known roles: {sorted(ROLE_PROFILES)}")
    p = ROLE_PROFILES[role]
    return {"role": role, "tasks": [{"task": t, "owner": o} for t, o in p["tasks"]], "standard_access": p["access"]}


def hr_create_onboarding_tasks(db, employee_id: str, tasks: list[dict]) -> dict:
    emp = hr_get_employee(db, employee_id)
    if not 1 <= len(tasks) <= 15:
        raise ToolError("give between 1 and 15 tasks")
    rows = []
    for t in tasks:
        if not t.get("task") or not t.get("owner"):
            raise ToolError("each task needs 'task' and 'owner'")
        rows.append((employee_id, str(t["task"])[:200], str(t["owner"])[:80], emp["start_date"]))
    with connect(db) as c:
        c.executemany("INSERT INTO onboarding_tasks (employee_id, task, owner, due) VALUES (?,?,?,?)", rows)
        c.execute("UPDATE employees SET status='onboarding' WHERE employee_id=?", (employee_id,))
    return {"employee_id": employee_id, "tasks_created": len(rows)}


def is_standard_access(db, employee_id: str, system: str, level: str) -> bool:
    emp = hr_get_employee(db, employee_id)
    profile = ROLE_PROFILES.get(emp["role"], {}).get("access", {})
    return level != "admin" and profile.get(system) == level


def hr_request_access(db, employee_id: str, system: str, level: str) -> dict:
    hr_get_employee(db, employee_id)
    if level not in ACCESS_LEVELS:
        raise ToolError(f"level must be one of {sorted(ACCESS_LEVELS)}")
    status = "granted" if is_standard_access(db, employee_id, system, level) else "granted_with_approval"
    with connect(db) as c:
        c.execute("INSERT INTO access_requests (employee_id, system, level, status) VALUES (?,?,?,?)",
                  (employee_id, system, level, status))
    return {"employee_id": employee_id, "system": system, "level": level, "status": status}


# ---------- Product (backlog of feature requests) ----------

def product_backlog_search(db, query: str) -> list[dict]:
    """Backlog items whose title or description shares words with the query, best match first."""
    if not 3 <= len(query) <= 200:
        raise ToolError("query must be between 3 and 200 characters")
    words = {w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) > 2}
    with connect(db) as c:
        items = [dict(r) for r in c.execute("SELECT * FROM product_backlog")]
    scored = []
    for it in items:
        text = set(re.findall(r"[a-z0-9]+", f"{it['title']} {it['description']}".lower()))
        hits = len(words & text)
        if hits:
            scored.append((hits, it))
    return [it for _, it in sorted(scored, key=lambda x: -x[0])[:3]]


def _feedback(c, item_id: str, ticket_id: str, note: str) -> dict:
    ticket = _one(c, "SELECT * FROM tickets WHERE ticket_id = ?", ticket_id, "Ticket")
    if c.execute("SELECT 1 FROM product_feedback WHERE ticket_id = ?", (ticket_id,)).fetchone():
        raise ToolError("this ticket is already linked to a backlog item")
    acc = ticket["account_id"]
    new_account = not c.execute("SELECT 1 FROM product_feedback WHERE item_id = ? AND account_id = ?",
                                (item_id, acc)).fetchone()
    arr = c.execute("SELECT arr_eur FROM accounts WHERE account_id = ?", (acc,)).fetchone()[0]
    c.execute("INSERT INTO product_feedback (item_id, ticket_id, account_id, note, created) "
              "VALUES (?, ?, ?, ?, date('now'))", (item_id, ticket_id, acc, note))
    # an account asking twice counts as one more request but its ARR only once
    c.execute("UPDATE product_backlog SET requests = requests + 1, arr_eur = arr_eur + ? WHERE item_id = ?",
              (arr if new_account else 0, item_id))
    return dict(_one(c, "SELECT * FROM product_backlog WHERE item_id = ?", item_id, "Backlog item"))


def product_link_feedback(db, item_id: str, ticket_id: str, note: str) -> dict:
    _check_id(item_id, "PB")
    _check_id(ticket_id, "TCK")
    if not 10 <= len(note) <= 500:
        raise ToolError("note must be between 10 and 500 characters")
    with connect(db) as c:
        _one(c, "SELECT * FROM product_backlog WHERE item_id = ?", item_id, "Backlog item")
        item = _feedback(c, item_id, ticket_id, note)
    return {"linked": True, "item": item}


def product_create_item(db, title: str, description: str, ticket_id: str) -> dict:
    _check_id(ticket_id, "TCK")
    if not 5 <= len(title) <= 80 or not 20 <= len(description) <= 500:
        raise ToolError("title 5-80 characters, description 20-500 characters")
    with connect(db) as c:
        n = c.execute("SELECT COUNT(*) FROM product_backlog").fetchone()[0]
        item_id = f"PB-{101 + n}"
        c.execute("INSERT INTO product_backlog VALUES (?, ?, ?, 'proposed', 0, 0)", (item_id, title, description))
        item = _feedback(c, item_id, ticket_id, "first request")
    return {"created": True, "item": item}
