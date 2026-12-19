"""Cross-department analysis: what the data says each team's agents need.

Reads six months of history (tickets, invoices, access requests, agent runs) and turns
patterns into PROPOSALS for the owner of each agent. Nothing changes by itself: a
proposal names the file to edit and the evidence, and the department decides.

    python -m scripts.insights      # writes reports/insights.md and reports/proposals.yaml

Four analyses:
  support   escalated questions with no knowledge-base article  -> new KB articles
  finance   approval rules that reviewers almost always overrule -> policy review
  hr        out-of-profile access that is almost always approved -> role profile update
  ops       cost, latency, errors and human hand-offs per agent  -> where to optimise
"""
import sqlite3
import statistics as st
from dataclasses import asdict, dataclass, field
from pathlib import Path

PRICE_PER_1K_INPUT = 0.0004    # gpt-4.1-mini on Azure, global, Dec 2026 (USD) - for cost estimates
PRICE_PER_1K_OUTPUT = 0.0016


@dataclass
class Proposal:
    team: str
    title: str
    evidence: str
    change: str          # what to change, and where
    owner: str           # who must approve it
    impact: str          # what it saves, in numbers
    details: list = field(default_factory=list)


def _rows(conn: sqlite3.Connection, sql: str, *args) -> list[sqlite3.Row]:
    return conn.execute(sql, args).fetchall()


def support_kb_gaps(conn, min_tickets: int = 20) -> tuple[list[dict], list[Proposal]]:
    """Topics escalated to humans because no knowledge-base article answers them."""
    rows = _rows(conn, """
        SELECT topic, COUNT(*) n, SUM(outcome='escalated') esc, AVG(resolution_hours) hrs,
               MAX(kb_article) kb
        FROM hist_tickets WHERE category='how_to' GROUP BY topic ORDER BY esc DESC""")
    table = [{"topic": r["topic"], "tickets": r["n"], "escalated": r["esc"],
              "escalation_rate": round(r["esc"] / r["n"], 2), "avg_hours": round(r["hrs"], 1),
              "kb_article": r["kb"] or "none"} for r in rows]
    gaps = [t for t in table if t["kb_article"] == "none" and t["tickets"] >= min_tickets]
    proposals = []
    if gaps:
        hours = sum(t["escalated"] * t["avg_hours"] for t in gaps)
        proposals.append(Proposal(
            team="Support", title=f"Write {len(gaps)} knowledge-base articles",
            evidence=(f"{sum(t['escalated'] for t in gaps)} how-to tickets in 6 months were escalated only because "
                      f"no article answers them; they waited {hours:,.0f} hours in total for a human."),
            change="Add the articles to kb_articles; support-triage then answers these topics itself.",
            owner="support-lead@lumora.example",
            impact=f"~{sum(t['escalated'] for t in gaps) / 6:.0f} fewer escalations a month",
            details=[f"{t['topic']} ({t['escalated']} escalations)" for t in gaps]))
    return table, proposals


def finance_policy_review(conn, min_n: int = 15, threshold: float = 0.9) -> tuple[list[dict], list[Proposal]]:
    """Where reviewers approve (or reject) almost everything the policy sends them."""
    rows = _rows(conn, """
        SELECT CASE
                 WHEN issue='none' THEN 'clean, at or above EUR 5,000'
                 WHEN issue='price' AND price_diff_pct <= 3 THEN 'price 2-3% above PO'
                 WHEN issue='price' THEN 'price more than 3% above PO'
                 ELSE 'quantity short of goods receipt' END band,
               COUNT(*) n, SUM(decision='approved') ok, AVG(review_hours) hrs
        FROM hist_invoices WHERE decision != 'auto_posted' GROUP BY band ORDER BY n DESC""")
    table = [{"band": r["band"], "reviewed": r["n"], "approved": r["ok"],
              "approval_rate": round(r["ok"] / r["n"], 2), "avg_hours_waiting": round(r["hrs"], 1), "note": ""}
             for r in rows]
    proposals = []
    setting = {"clean, at or above EUR 5,000": "AUTO_POST_LIMIT_EUR", "price 2-3% above PO": "PRICE_TOLERANCE"}
    for t in table:
        if t["reviewed"] < min_n:
            continue
        if threshold - 0.1 <= t["approval_rate"] < threshold:
            t["note"] = f"close to the line: watch (n={t['reviewed']})"
        if t["approval_rate"] >= threshold:
            proposals.append(Proposal(
                team="Finance", title=f"Review the rule for: {t['band']}",
                evidence=(f"Reviewers approved {t['approved']} of {t['reviewed']} ({t['approval_rate']:.0%}); "
                          f"each waited {t['avg_hours_waiting']} h on average before payment."),
                change=f"Consider auto-posting this band (ops_hub/tools.py: {setting.get(t['band'], 'a new policy')}), "
                       "or a faster single-click review. A Finance decision: the agent must not change it.",
                owner="finance-lead@lumora.example",
                impact=f"~{t['reviewed'] / 6:.0f} fewer reviews a month, invoices paid ~{t['avg_hours_waiting']:.0f} h sooner"))
        elif t["approval_rate"] <= 1 - threshold + 0.1:
            proposals.append(Proposal(
                team="Finance", title=f"Hold automatically: {t['band']}",
                evidence=f"Reviewers rejected {t['reviewed'] - t['approved']} of {t['reviewed']} "
                         f"({1 - t['approval_rate']:.0%}).",
                change="Let ap-invoice-match put these on hold and notify the supplier directly, with review "
                       "only on request (agents/playbooks/ap-invoice-match.md + a policy in ops_hub/policies.py).",
                owner="finance-lead@lumora.example",
                impact=f"~{t['reviewed'] / 6:.0f} fewer reviews a month"))
    return table, proposals


def hr_profile_drift(conn, min_n: int = 10, threshold: float = 0.85) -> tuple[list[dict], list[Proposal]]:
    """Out-of-profile access that managers approve so often it should be standard."""
    rows = _rows(conn, """
        SELECT role, system, level, COUNT(*) n, SUM(decision='approved') ok
        FROM hist_access WHERE standard=0 GROUP BY role, system, level ORDER BY n DESC""")
    table = [{"role": r["role"], "access": f"{r['system']}:{r['level']}", "requests": r["n"],
              "approved": r["ok"], "approval_rate": round(r["ok"] / r["n"], 2)} for r in rows]
    proposals = [Proposal(
        team="HR", title=f"Add {t['access']} to the {t['role']} profile",
        evidence=f"Managers approved {t['approved']} of {t['requests']} requests ({t['approval_rate']:.0%}).",
        change="Update ROLE_PROFILES in ops_hub/tools.py after a security review; admin access stays out.",
        owner="people-ops@lumora.example + IT security",
        impact=f"~{t['requests'] / 6:.0f} fewer manager approvals a month")
        for t in table if t["requests"] >= min_n and t["approval_rate"] >= threshold and ":admin" not in t["access"]]
    return table, proposals


def agent_ops(conn) -> tuple[list[dict], list[Proposal]]:
    """Cost, speed, errors and human hand-offs per agent."""
    table = []
    for agent in [r[0] for r in _rows(conn, "SELECT DISTINCT agent FROM hist_runs ORDER BY agent")]:
        rs = _rows(conn, "SELECT * FROM hist_runs WHERE agent=?", agent)
        cost = sum(r["input_tokens"] / 1000 * PRICE_PER_1K_INPUT + r["output_tokens"] / 1000 * PRICE_PER_1K_OUTPUT
                   for r in rs) / len(rs)
        table.append({"agent": agent, "runs": len(rs),
                      "failed": sum(r["status"] == "failed" for r in rs),
                      "runs_with_tool_errors": sum(r["tool_errors"] > 0 for r in rs),
                      "needed_human": round(sum(r["needed_human"] for r in rs) / len(rs), 2),
                      "median_seconds": round(st.median(r["seconds"] for r in rs), 1),
                      "cost_per_run_usd_if_on_azure": round(cost, 4)})
    worst = max(table, key=lambda t: t["failed"] / t["runs"]) if table else None
    proposals = []
    if worst and worst["failed"] / worst["runs"] >= 0.03:
        proposals.append(Proposal(
            team="AI Operations", title=f"Investigate failures in {worst['agent']}",
            evidence=f"{worst['failed']} of {worst['runs']} runs failed and {worst['runs_with_tool_errors']} hit tool errors.",
            change="Trace the failed runs in the dashboard, add the failing inputs as eval cases, fix, re-run evals.",
            owner="ai-ops", impact="fewer runs needing manual clean-up"))
    return table, proposals


def analyse(db: Path) -> dict:
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    out = {}
    for name, fn in [("support", support_kb_gaps), ("finance", finance_policy_review),
                     ("hr", hr_profile_drift), ("ops", agent_ops)]:
        table, proposals = fn(conn)
        out[name] = {"table": table, "proposals": [asdict(p) for p in proposals]}
    conn.close()
    return out


def _md_table(rows: list[dict]) -> str:
    if not rows:
        return "_no data_\n"
    head = list(rows[0])
    lines = ["| " + " | ".join(h.replace("_", " ") for h in head) + " |", "|" + "---|" * len(head)]
    lines += ["| " + " | ".join(str(r[h]) for h in head) + " |" for r in rows]
    return "\n".join(lines) + "\n"


def render_markdown(result: dict) -> str:
    titles = {"support": "Support: what the knowledge base is missing",
              "finance": "Finance: how reviewers decide what the policy sends them",
              "hr": "HR: access requested outside role profiles",
              "ops": "AI operations: the agents themselves"}
    all_props = [p for sec in result.values() for p in sec["proposals"]]
    parts = ["# Operations insights\n",
             "Six months of **synthetic** history (scripts/generate_history.py). Each proposal goes to the "
             "owner named; nothing is changed automatically.\n",
             f"## {len(all_props)} proposals\n"]
    for i, p in enumerate(all_props, 1):
        parts.append(f"{i}. **{p['team']}: {p['title']}.** {p['evidence']} *Change:* {p['change']} "
                     f"*Owner:* {p['owner']}. *Impact:* {p['impact']}.")
        parts += [f"    - {d}" for d in p["details"]]
    for key, title in titles.items():
        parts += [f"\n## {title}\n", _md_table(result[key]["table"])]
    return "\n".join(parts) + "\n"
