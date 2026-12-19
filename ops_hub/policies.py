"""Approval policies written in code, not in prompts.

A policy looks at the tool call the model wants to make and returns a reason
string when a human must approve it, or None when it can go ahead. The model
cannot talk its way past these: the runtime checks them before any tool runs.
"""
from collections.abc import Callable

from ops_hub import tools as t


def ap_invoice_post(args: dict, db) -> str | None:
    """Post automatically only on a clean three-way match under the auto-post limit."""
    try:
        m = t.erp_three_way_match(db, args.get("invoice_id", ""))
    except t.ToolError:
        return None  # the tool itself will refuse the bad id
    if not m["matched"]:
        return "Three-way match failed: " + "; ".join(m["issues"])
    if m["above_auto_post_limit"]:
        return f"Amount EUR {m['amount_eur']:,.2f} is at or above the auto-post limit (EUR {t.AUTO_POST_LIMIT_EUR:,.0f})"
    return None


def privileged_access(args: dict, db) -> str | None:
    """Least privilege: only the role's standard access is granted without a manager."""
    try:
        standard = t.is_standard_access(db, args.get("employee_id", ""), args.get("system", ""), args.get("level", ""))
    except t.ToolError:
        return None
    if standard:
        return None
    return f"Access '{args.get('system')}:{args.get('level')}' is outside the role's standard profile"


POLICIES: dict[str, Callable[[dict, object], str | None]] = {
    "ap_invoice_post": ap_invoice_post,
    "privileged_access": privileged_access,
}


def needs_approval(rule, args: dict, db) -> str | None:
    if rule is None:
        return None
    if rule.when == "always":
        return rule.reason
    name = rule.when.split(":", 1)[1]
    if name not in POLICIES:
        raise ValueError(f"unknown approval policy '{name}'")
    return POLICIES[name](args, db)
