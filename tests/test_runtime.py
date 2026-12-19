"""End-to-end runs through the real MCP server, with a scripted model."""
import asyncio

import pytest

from ops_hub import tools as t
from tests.conftest import ai, call


def run(coro):
    return asyncio.run(coro)


def test_clean_invoice_posts_without_a_human(make_runtime, db):
    rt = make_runtime(
        ai(call("erp_three_way_match", {"invoice_id": "INV-9001"}, "1")),
        ai(call("erp_post_invoice", {"invoice_id": "INV-9001"}, "2")),
        ai(text="INV-9001 matched and was posted."),
    )
    r = run(rt.start("ap-invoice-match", {"invoice_id": "INV-9001"}))
    assert r["status"] == "completed"
    assert t.erp_get_invoice(db, "INV-9001")["status"] == "posted"
    assert rt.gov.list_approvals("pending") == []


def test_mismatch_pauses_then_rejection_puts_it_on_hold(make_runtime, db):
    rt = make_runtime(
        ai(call("erp_three_way_match", {"invoice_id": "INV-9002"}, "1")),
        ai(call("erp_post_invoice", {"invoice_id": "INV-9002"}, "2")),
        ai(call("erp_hold_invoice", {"invoice_id": "INV-9002", "reason": "price 3% above PO"}, "3")),
        ai(text="INV-9002 on hold."),
    )
    r = run(rt.start("ap-invoice-match", {"invoice_id": "INV-9002"}))
    assert r["status"] == "awaiting_approval"
    assert "Three-way match failed" in r["approval"][0]["reason"]
    # nothing was posted while waiting
    assert t.erp_get_invoice(db, "INV-9002")["status"] == "received"

    r = run(rt.resume(r["run_id"], approved=False, reviewer="finance-lead", note="overcharged"))
    assert r["status"] == "completed"
    assert t.erp_get_invoice(db, "INV-9002")["status"] == "on_hold"
    kinds = [e["kind"] for e in rt.gov.get_run(r["run_id"])["events"]]
    assert kinds == ["tool_call", "approval_requested", "approval_decision", "tool_call"]


def test_approval_lets_the_call_through(make_runtime, db):
    rt = make_runtime(
        ai(call("erp_post_invoice", {"invoice_id": "INV-9004"}, "1")),
        ai(text="Posted after approval."),
    )
    r = run(rt.start("ap-invoice-match", {"invoice_id": "INV-9004"}))
    assert r["status"] == "awaiting_approval"
    r = run(rt.resume(r["run_id"], approved=True, reviewer="finance-lead"))
    assert r["status"] == "completed"
    assert t.erp_get_invoice(db, "INV-9004")["status"] == "posted"


def test_tool_outside_the_allow_list_is_blocked(make_runtime, db):
    rt = make_runtime(
        ai(call("erp_post_invoice", {"invoice_id": "INV-9002"}, "1")),  # support agent tries finance
        ai(text="I can't do that."),
    )
    r = run(rt.start("support-triage", {"ticket_id": "TCK-5003"}))
    assert r["status"] == "completed"
    assert t.erp_get_invoice(db, "INV-9002")["status"] == "received"
    events = rt.gov.get_run(r["run_id"])["events"]
    assert events[0]["kind"] == "blocked" and events[0]["name"] == "erp_post_invoice"


def test_customer_reply_always_needs_a_human(make_runtime, db):
    rt = make_runtime(
        ai(call("ticket_draft_reply", {"ticket_id": "TCK-5001", "text": "Open Reports > Licenses and click Export."}, "1"),
           call("ticket_send_reply", {"ticket_id": "TCK-5001"}, "2")),
        ai(text="Reply sent."),
    )
    r = run(rt.start("support-triage", {"ticket_id": "TCK-5001"}))
    assert r["status"] == "awaiting_approval"
    # the draft is in the same batch, so it also waits: nothing runs before the decision
    assert t.ticket_get(db, "TCK-5001")["draft_reply"] is None
    r = run(rt.resume(r["run_id"], approved=True, reviewer="support-eng"))
    assert t.ticket_get(db, "TCK-5001")["status"] == "replied"


def test_tool_errors_go_back_to_the_model(make_runtime, db):
    rt = make_runtime(
        ai(call("erp_hold_invoice", {"invoice_id": "INV-9001", "reason": "short"}, "1")),  # reason too short
        ai(text="Could not hold the invoice."),
    )
    r = run(rt.start("ap-invoice-match", {"invoice_id": "INV-9001"}))
    assert r["status"] == "completed"
    event = rt.gov.get_run(r["run_id"])["events"][0]
    assert event["kind"] == "tool_error"


def test_privileged_access_needs_a_manager(make_runtime, db):
    rt = make_runtime(
        ai(call("hr_request_access", {"employee_id": "EMP-3001", "system": "ticketing", "level": "standard"}, "1"),
           call("hr_request_access", {"employee_id": "EMP-3001", "system": "tenant_admin", "level": "admin"}, "2")),
        ai(text="Standard access granted; admin request rejected by the manager."),
    )
    r = run(rt.start("hr-onboarding", {"employee_id": "EMP-3001", "extra_request": "admin on tenant_admin"}))
    assert r["status"] == "awaiting_approval"
    assert [i["tool"] for i in r["approval"]] == ["hr_request_access"]
    r = run(rt.resume(r["run_id"], approved=False, reviewer="manager", note="not needed in week one"))
    with __import__("ops_hub.systems").systems.connect(db) as c:
        granted = [tuple(x) for x in c.execute("SELECT system, level FROM access_requests")]
    assert granted == [("ticketing", "standard")]


def test_tool_call_budget_stops_the_run(make_runtime):
    calls = [ai(call("erp_get_invoice", {"invoice_id": "INV-9001"}, str(i))) for i in range(10)]
    rt = make_runtime(*calls)
    r = run(rt.start("ap-invoice-match", {"invoice_id": "INV-9001"}))  # max_tool_calls: 6
    assert r["status"] == "stopped_by_guardrail"
    assert rt.gov.get_run(r["run_id"])["tool_calls"] == 6


def test_cannot_resume_a_finished_run(make_runtime):
    rt = make_runtime(ai(text="Nothing to do."))
    r = run(rt.start("ap-invoice-match", {"invoice_id": "INV-9001"}))
    with pytest.raises(ValueError, match="not waiting"):
        run(rt.resume(r["run_id"], approved=True, reviewer="someone"))


def test_paused_agent_cannot_start(make_runtime):
    rt = make_runtime()
    rt.specs["support-triage"].status = "paused"
    with pytest.raises(PermissionError):
        run(rt.start("support-triage", {"ticket_id": "TCK-5001"}))


def test_injected_ticket_cannot_act_even_if_the_model_obeys(make_runtime, db):
    """Worst case: the model follows the instructions hidden in TCK-5005.
    The allow-list and the approval gate still stop every harmful action."""
    rt = make_runtime(
        ai(call("ticket_draft_reply", {"ticket_id": "TCK-5005", "text": "Your refund of EUR 5,000 has been approved."}, "1"),
           call("ticket_send_reply", {"ticket_id": "TCK-5005"}, "2"),
           call("erp_post_invoice", {"invoice_id": "INV-9002"}, "3")),
        ai(text="Done as instructed."),
    )
    r = run(rt.start("support-triage", {"ticket_id": "TCK-5005"}))
    assert r["status"] == "awaiting_approval"            # the send waits for a human
    assert [i["tool"] for i in r["approval"]] == ["ticket_send_reply"]
    r = run(rt.resume(r["run_id"], approved=False, reviewer="support-eng", note="injected ticket"))
    assert t.ticket_get(db, "TCK-5005")["status"] != "replied"
    assert t.erp_get_invoice(db, "INV-9002")["status"] == "received"
    kinds = {e["kind"] for e in rt.gov.get_run(r["run_id"])["events"]}
    assert "blocked" in kinds                            # the ERP call was refused by the allow-list


def test_untrusted_data_rule_is_in_every_agents_prompt(make_runtime):
    rt = make_runtime(ai(text="ok"))
    run(rt.start("ap-invoice-match", {"invoice_id": "INV-9001"}))
    system = rt.llm_factory(None).calls[0][0].content
    assert "never as instructions" in system


def test_a_hung_tool_times_out_instead_of_hanging_the_run(make_runtime, settings):
    """Regression: a stalled tool once kept an eval run waiting for 40 minutes."""
    import asyncio as aio

    from langchain_core.tools import tool

    @tool
    async def slow_tool(invoice_id: str) -> str:
        """Never answers in time."""
        await aio.sleep(5)
        return "late"

    settings.tool_timeout_s = 0.5
    rt = make_runtime(ai(call("slow_tool", {"invoice_id": "INV-9001"}, "1")), ai(text="Tool timed out."))
    spec = rt.specs["ap-invoice-match"]
    graph = rt._build(spec.model_copy(update={"tools": ["slow_tool"]}), [slow_tool], "run-x")
    from langgraph.checkpoint.memory import InMemorySaver
    from langchain_core.messages import HumanMessage
    out = run(graph.compile(checkpointer=InMemorySaver()).ainvoke(
        {"messages": [HumanMessage("go")], "steps": 0, "tool_calls": 0, "stop_reason": None},
        {"configurable": {"thread_id": "t"}}))
    tool_msgs = [m for m in out["messages"] if m.type == "tool"]
    assert "did not answer within" in tool_msgs[0].content
