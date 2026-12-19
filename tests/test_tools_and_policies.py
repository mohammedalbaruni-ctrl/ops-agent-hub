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
    assert t.kb_search(db, "how to export the license report")[0]["kb_id"] == "KB-01"


def test_role_profile_unknown_role():
    with pytest.raises(t.ToolError):
        t.hr_role_profile("Astronaut")
