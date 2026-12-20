"""Governance dashboard: what the agents did, what waits for a human, and eval results.

    streamlit run ops_hub/dashboard.py
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from ops_hub.config import ROOT, get_settings  # noqa: E402
from ops_hub.governance import Governance  # noqa: E402

st.set_page_config(page_title="Ops agents", layout="wide")
settings = get_settings()
gov = Governance(settings.governance_db)
runs = pd.DataFrame(gov.list_runs(500))

st.title("Ops agent hub")
if settings.dashboard_readonly:
    st.caption("Public demo, read-only. Agents run on gpt-4.1-mini (Azure OpenAI) against fictional "
               "demo systems. Approvals are made by a reviewer through the authenticated API. "
               "Code: https://github.com/mohammedalbaruni-ctrl/ops-agent-hub")

if runs.empty:
    st.info("No runs yet. Start one with `python -m scripts.demo` or a webhook.")
    st.stop()

done = runs[runs.status.isin(["completed", "stopped_by_guardrail", "failed"])]
with gov._conn() as c:
    approvals = pd.DataFrame([dict(r) for r in c.execute("SELECT * FROM approvals")])

c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Runs", len(runs))
c2.metric("Completed", f"{(done.status == 'completed').mean():.0%}" if len(done) else "-")
c3.metric("Needed a human", f"{runs.run_id.isin(approvals.run_id).mean():.0%}" if not approvals.empty else "0%")
c4.metric("Median run time", f"{done.latency_ms.median() / 1000:.1f} s" if len(done) else "-")
c5.metric("Tokens used", f"{int(runs.input_tokens.sum() + runs.output_tokens.sum()):,}")

st.subheader("By agent")
by_agent = runs.groupby("agent").agg(
    runs=("run_id", "count"),
    completed=("status", lambda s: (s == "completed").sum()),
    awaiting=("status", lambda s: (s == "awaiting_approval").sum()),
    failed=("status", lambda s: s.isin(["failed", "stopped_by_guardrail"]).sum()),
    avg_tool_calls=("tool_calls", "mean"),
    median_seconds=("latency_ms", lambda s: s.median() / 1000),
).round(1)
st.dataframe(by_agent, width="stretch")

st.subheader("Waiting for approval")
pending = gov.list_approvals("pending")
if not pending:
    st.caption("Nothing waiting.")
for a in pending:
    with st.container(border=True):
        st.markdown(f"**{a['agent']}** · `{a['run_id']}` · requested {a['requested_at']}")
        for item in json.loads(a["items"]):
            st.write(f"`{item['tool']}` {item['args']} — {item['reason']}")
        if settings.dashboard_readonly:
            st.caption("Waiting for a reviewer (decisions are made through the authenticated API).")
            continue
        reviewer = st.text_input("Reviewer", key=f"r{a['id']}")
        note = st.text_input("Note", key=f"n{a['id']}")
        col_a, col_b = st.columns(2)
        for col, ok, label in ((col_a, True, "Approve"), (col_b, False, "Reject")):
            if col.button(label, key=f"{label}{a['id']}", disabled=len(reviewer) < 2):
                from ops_hub.runtime import AgentRuntime

                result = asyncio.run(AgentRuntime(settings).resume(a["run_id"], ok, reviewer, note))
                st.success(f"{result['status']}: {result.get('summary', '')}")
                st.rerun()

st.subheader("Recent runs")
st.dataframe(runs[["run_id", "agent", "trigger", "status", "started_at", "latency_ms", "llm_calls",
                   "tool_calls", "summary"]].head(50), width="stretch")

run_id = st.selectbox("Trace a run", runs.run_id)
if run_id:
    events = pd.DataFrame(gov.get_run(run_id)["events"])
    if not events.empty:
        st.dataframe(events[["ts", "kind", "name", "ms", "detail"]], width="stretch")

results = ROOT / "evals" / "results.json"
if results.exists():
    st.subheader("Latest eval results")
    st.dataframe(pd.DataFrame(json.loads(results.read_text())["summary"]), width="stretch")
