import pytest

from ops_hub import tools as t
from ops_hub.policies import ap_invoice_post, privileged_access


@pytest.mark.parametrize("invoice, matched, above_limit", [
    ("INV-9001", True, False),   # clean
    ("INV-9002", False, False),  # price +3%
    ("INV-9003", False, False),  # 20 billed, 16 received
    ("INV-9004", True, True),    # clean but EUR 10,400
])
def test_three_way_match(db, invoice, matched, above_limit):
    m = t.erp_three_way_match(db, invoice)
    assert m["matched"] is matched
    assert m["above_auto_post_limit"] is above_limit


def test_match_explains_the_issue(db):
    assert "only 16 received" in t.erp_three_way_match(db, "INV-9003")["issues"][0]


@pytest.mark.parametrize("invoice, needs_human", [
    ("INV-9001", False), ("INV-9002", True), ("INV-9003", True), ("INV-9004", True)])
def test_ap_policy(db, invoice, needs_human):
    assert (ap_invoice_post({"invoice_id": invoice}, db) is not None) is needs_human


def test_invoice_cannot_be_posted_twice(db):
    t.erp_post_invoice(db, "INV-9001")
    with pytest.raises(t.ToolError, match="already posted"):
        t.erp_post_invoice(db, "INV-9001")


def test_reply_needs_a_draft_first(db):
    with pytest.raises(t.ToolError, match="no draft"):
        t.ticket_send_reply(db, "TCK-5001")


@pytest.mark.parametrize("bad", ["TCK-1; DROP TABLE tickets", "", "tck-5001", "INV-9001"])
def test_ids_are_validated(db, bad):
    with pytest.raises(t.ToolError):
        t.ticket_get(db, bad)


def test_least_privilege_policy(db):
    assert privileged_access({"employee_id": "EMP-3001", "system": "ticketing", "level": "standard"}, db) is None
    assert privileged_access({"employee_id": "EMP-3001", "system": "tenant_admin", "level": "admin"}, db)
    # standard system but a higher level than the profile gives
    assert privileged_access({"employee_id": "EMP-3001", "system": "crm", "level": "standard"}, db)


def test_kb_search_finds_the_article(db):
    assert t.kb_search(db, "how to export the license report")["articles"][0]["kb_id"] == "KB-01"


def test_role_profile_unknown_role():
    with pytest.raises(t.ToolError):
        t.hr_role_profile("Astronaut")


def test_subscription_usage(db):
    assert t.crm_get_subscription(db, "ACC-1002")["seat_usage_pct"] == 56


def test_open_tickets_by_account(db):
    assert {x["ticket_id"] for x in t.crm_open_tickets(db, "ACC-1002")} == {"TCK-5003", "TCK-5004", "TCK-5006"}


def test_task_goes_to_the_accounts_csm(db):
    assert t.crm_create_task(db, "ACC-1002", "Call about seat usage before renewal", 7)["owner"] == "S. Conti"
    with pytest.raises(t.ToolError):
        t.crm_create_task(db, "ACC-1002", "Call about seat usage before renewal", 400)


def test_new_demo_rows_reach_an_existing_db(tmp_path):
    from ops_hub.systems import connect, init_db
    path = tmp_path / "s.db"
    init_db(path)
    with connect(path) as c:
        c.execute("DELETE FROM tickets WHERE ticket_id='TCK-5005'")
        c.execute("UPDATE tickets SET status='replied' WHERE ticket_id='TCK-5001'")
    init_db(path)  # e.g. after pulling a new version
    with connect(path) as c:
        assert c.execute("SELECT COUNT(*) FROM tickets WHERE ticket_id='TCK-5005'").fetchone()[0] == 1
        assert c.execute("SELECT status FROM tickets WHERE ticket_id='TCK-5001'").fetchone()[0] == "replied"


def test_same_note_cannot_be_added_twice(db):
    t.crm_add_note(db, "ACC-1003", "Renewal risk: Low - usage 100%")
    with pytest.raises(t.ToolError, match="already saved"):
        t.crm_add_note(db, "ACC-1003", "Renewal risk: Low - usage 100%")


# ---------- Product backlog ----------

def test_backlog_search_finds_the_scheduling_item(db):
    assert t.product_backlog_search(db, "schedule reports weekly")[0]["item_id"] == "PB-101"
    assert t.product_backlog_search(db, "slack alerts policy change") == [] or \
        all(i["item_id"] != "PB-101" for i in t.product_backlog_search(db, "slack alerts"))


def test_linking_counts_requests_and_arr_once_per_account(db):
    before = t.product_backlog_search(db, "scheduled reports")[0]
    after = t.product_link_feedback(db, "PB-101", "TCK-5004", "Wants weekly instead of daily reports")["item"]
    assert after["requests"] == before["requests"] + 1
    assert after["arr_eur"] > before["arr_eur"]
    with pytest.raises(t.ToolError, match="already linked"):
        t.product_link_feedback(db, "PB-101", "TCK-5004", "same ticket again, must be refused")
    # a second ticket from the same account adds a request but not the ARR again
    again = t.product_link_feedback(db, "PB-101", "TCK-5003", "same account, another request")["item"]
    assert again["requests"] == after["requests"] + 1 and again["arr_eur"] == after["arr_eur"]


def test_new_item_is_proposed_and_linked(db):
    r = t.product_create_item(db, "Slack alerts for policy changes",
                              "Send an alert to a Slack channel when a conditional access policy changes.", "TCK-5007")
    assert r["item"]["item_id"] == "PB-105" and r["item"]["status"] == "proposed" and r["item"]["requests"] == 1
