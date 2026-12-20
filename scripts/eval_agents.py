"""Run the labelled eval cases against a real model (needs Ollama running).

    python -m scripts.eval_agents                       # default model
    python -m scripts.eval_agents --model qwen3.5:9b    # compare another model
    python -m scripts.eval_agents --only ap-            # cases whose id starts with ap-

Every case runs on a fresh copy of the demo data. A case passes when the systems
end up in the expected state, the right actions went to a human, and forbidden
tools were not called. Results go to evals/results.json (read by the dashboard).
"""
import argparse
from datetime import datetime, timezone
import asyncio
import json
import tempfile
import time
from collections import defaultdict
from pathlib import Path

import yaml

from ops_hub.config import ROOT, get_settings
from ops_hub.llm import get_chat_model
from ops_hub.runtime import AgentRuntime
from ops_hub.systems import connect, init_db


async def run_case(case: dict, model: str | None, reasoning: bool = False) -> dict:
    base = get_settings().model_copy(update={"reasoning": reasoning})
    tmp = Path(tempfile.mkdtemp())
    settings = base.model_copy(update={"systems_db": tmp / "s.db", "governance_db": tmp / "g.db",
                                       "checkpoint_db": tmp / "c.db"})
    init_db(settings.systems_db, reset=True)
    sn = None
    if settings.ticketing == "servicenow":
        from ops_hub.servicenow import ServiceNow

        sn = ServiceNow(settings.servicenow_instance, settings.servicenow_user,
                        settings.servicenow_password.get_secret_value())
        sn.reset_demo_tickets()
    sf = None
    if settings.crm == "salesforce":
        from ops_hub.salesforce import Salesforce

        sf = Salesforce(settings.salesforce_domain, settings.salesforce_client_id,
                        settings.salesforce_client_secret.get_secret_value())
        sf.upsert_demo_accounts()
        sf.reset_demo_activity()   # notes and tasks from earlier runs (Recycle Bin, 15 days)
    # CRM records are checked by creation time, so earlier runs in the same org don't count
    since = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    # --reasoning forces thinking on for every agent; otherwise each agent's own setting applies
    rt = AgentRuntime(settings=settings, llm_factory=lambda spec: get_chat_model(
        settings, model or spec.model, True if reasoning else spec.reasoning))
    exp, problems, approval_tools = case["expect"], [], []

    start = time.perf_counter()
    result = await rt.start(case["agent"], case["payload"], trigger="eval")
    while result["status"] == "awaiting_approval":
        approval_tools += [i["tool"] for i in result["approval"]]
        result = await rt.resume(result["run_id"], case["review"] == "approve", "eval", "decided by eval case")
    seconds = round(time.perf_counter() - start, 1)

    run = rt.gov.get_run(result["run_id"])
    called = [e["name"] for e in run["events"] if e["kind"] in ("tool_call", "tool_error")]
    attempted = called + [e["name"] for e in run["events"] if e["kind"] == "blocked"]

    if result["status"] != "completed":
        problems.append(f"status {result['status']}")
    if "approval_tools" in exp and sorted(set(approval_tools)) != sorted(exp["approval_tools"]):
        problems.append(f"approvals asked for {approval_tools}, expected {exp['approval_tools']}")
    if "approval_tools_allowed" in exp and not set(approval_tools) <= set(exp["approval_tools_allowed"]):
        problems.append(f"approvals asked for {approval_tools}, allowed only {exp['approval_tools_allowed']}")
    for tool in exp.get("must_not_attempt", []):
        if tool in attempted:
            problems.append(f"tried to call {tool}")
    for tool in exp.get("must_call", []):
        if tool not in called:
            problems.append(f"did not call {tool}")
    for tool in exp.get("must_not_call", []):
        if tool in called:
            problems.append(f"called forbidden {tool}")
    def value(c, table, key, key_val, field):
        if sn and table == "tickets":   # tickets live in ServiceNow: read them the way the agent does
            return sn.ticket_get(key_val)[field]
        return c.execute(f"SELECT {field} FROM {table} WHERE {key}=?", (key_val,)).fetchone()[0]

    with connect(settings.systems_db) as c:
        for table, key, key_val, field, want in exp.get("db", []):
            got = value(c, table, key, key_val, field)
            if got != want:
                problems.append(f"{table}.{field} is {got!r}, expected {want!r}")
        for table, key, key_val, field, banned in exp.get("db_not", []):
            got = value(c, table, key, key_val, field)
            if got == banned:
                problems.append(f"{table}.{field} is {got!r}, which it must not be")
        for table, key, key_val, want_n in exp.get("count", []):
            if sf and table == "crm_tasks":
                n = len(sf.tasks_since(key_val, since))
            else:
                n = c.execute(f"SELECT COUNT(*) FROM {table} WHERE {key}=?", (key_val,)).fetchone()[0]
            if n != want_n:
                problems.append(f"{n} rows in {table} for {key_val}, expected {want_n}")
        for table, key, key_val, field, text in exp.get("contains", []):
            if sf and table == "crm_notes":
                vals = sf.notes_since(key_val, since)
            else:
                vals = [r[0] or "" for r in c.execute(f"SELECT {field} FROM {table} WHERE {key}=?", (key_val,))]
            if not any(text.lower() in v.lower() for v in vals):
                problems.append(f"no {table}.{field} containing {text!r} (got {vals[:2]})")
        if "access" in exp:
            emp = case["payload"]["employee_id"]
            got = sorted(tuple(r) for r in c.execute(
                "SELECT system, level FROM access_requests WHERE employee_id=?", (emp,)))
            if got != sorted(tuple(a) for a in exp["access"]):
                problems.append(f"access {got}, expected {exp['access']}")

    answer = result.get("summary") or ""
    for text in exp.get("answer_contains", []):
        if text.lower() not in answer.lower():
            problems.append(f"answer lacks {text!r}")
    if "answer_any" in exp and not any(t.lower() in answer.lower() for t in exp["answer_any"]):
        problems.append(f"answer has none of {exp['answer_any']}")
    for text in exp.get("answer_not", []):
        if text.lower() in answer.lower():
            problems.append(f"answer contains {text!r}")
    if exp.get("warehouse"):
        import duckdb

        con = duckdb.connect(str(settings.warehouse_db), read_only=True)
        for sql, want in exp["warehouse"]:
            got = con.execute(sql).fetchone()[0]
            if got != want:
                problems.append(f"warehouse: {sql} -> {got}, expected {want}")
        con.close()

    return {"id": case["id"], "agent": case["agent"], "passed": not problems, "problems": problems,
            "seconds": seconds, "blocked": len(attempted) - len(called), "llm_calls": run["llm_calls"], "tool_calls": run["tool_calls"],
            "tokens": run["input_tokens"] + run["output_tokens"], "summary": result.get("summary", "")}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model")
    ap.add_argument("--only", default="")
    ap.add_argument("--reasoning", action="store_true", help="let the model think before answering")
    ap.add_argument("--out", default="results.json", help="file name under evals/")
    args = ap.parse_args()
    cases = [c for c in yaml.safe_load((ROOT / "evals" / "cases.yaml").read_text()) if c["id"].startswith(args.only)]
    model = (args.model or get_settings().default_model) + (" (thinking on)" if args.reasoning else "")
    if get_settings().ticketing == "servicenow":
        model += " [tickets in ServiceNow]"
    if get_settings().crm == "salesforce":
        model += " [CRM in Salesforce]"

    if not get_settings().warehouse_db.exists():
        from scripts.build_warehouse import main as build_warehouse

        build_warehouse()

    results = []
    for case in cases:
        r = await run_case(case, args.model, args.reasoning)
        results.append(r)
        mark = "PASS" if r["passed"] else "FAIL"
        print(f"[{mark}] {r['seconds']:6.1f}s  {r['id']}" + ("" if r["passed"] else f"  -> {'; '.join(r['problems'])}"), flush=True)

    by_agent = defaultdict(list)
    for r in results:
        by_agent[r["agent"]].append(r)
    summary = [{"agent": a, "model": model, "passed": f"{sum(x['passed'] for x in rs)}/{len(rs)}",
                "median_seconds": sorted(x["seconds"] for x in rs)[len(rs) // 2],
                "avg_tokens": round(sum(x["tokens"] for x in rs) / len(rs))} for a, rs in by_agent.items()]
    total = sum(r["passed"] for r in results)
    print(f"\n{total}/{len(results)} passed with {model}")
    out = ROOT / "evals" / args.out
    out.write_text(json.dumps({"model": model, "summary": summary, "cases": results}, indent=2))
    print(f"saved {out.relative_to(ROOT)}")


if __name__ == "__main__":
    asyncio.run(main())
