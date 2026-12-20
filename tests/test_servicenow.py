"""ServiceNow backend against an in-memory fake of the Table API (no network)."""
import json
import uuid

import httpx
import pytest

from ops_hub.servicenow import GROUPS, ServiceNow
from ops_hub.tools import ToolError


class FakeTableAPI:
    """Just enough of /api/now/table: GET with simple ^-joined queries, POST, PATCH."""

    def __init__(self):
        self.tables = {"incident": {}, "sys_user_group": {}}
        for name in GROUPS.values():
            self._insert("sys_user_group", {"name": name})
        self.calls = []

    def _insert(self, table, row):
        sid = uuid.uuid4().hex
        self.tables[table][sid] = {"sys_id": sid, **row}
        if table == "incident":
            self.tables[table][sid].setdefault("number", f"INC{len(self.tables[table]):07d}")
        return self.tables[table][sid]

    @staticmethod
    def _match(row, query):
        for cond in filter(None, query.split("^")):
            if "STARTSWITH" in cond:
                f, v = cond.split("STARTSWITH")
                if not str(row.get(f, "")).startswith(v):
                    return False
            elif "NOT IN" in cond:
                f, v = cond.split("NOT IN")
                if str(row.get(f, "")) in v.split(","):
                    return False
            else:
                f, v = cond.split("=", 1)
                if str(row.get(f, "")) != v:
                    return False
        return True

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization") != httpx.BasicAuth("bot", "pw")._auth_header:
            return httpx.Response(401, json={"error": {}})
        parts = request.url.path.split("/")      # /api/now/table/<table>[/<sys_id>]
        table, sid = parts[4], (parts[5] if len(parts) > 5 else None)
        self.calls.append((request.method, table))
        if request.method == "GET":
            q = request.url.params.get("sysparm_query", "")
            return httpx.Response(200, json={"result": [r for r in self.tables[table].values() if self._match(r, q)]})
        body = json.loads(request.content)
        if request.method == "POST":
            return httpx.Response(201, json={"result": self._insert(table, body)})
        row = self.tables[table][sid]
        for k, v in body.items():
            if k in ("work_notes", "comments"):
                row.setdefault(k + "_log", []).append(v)
            else:
                row[k] = v
        return httpx.Response(200, json={"result": row})


@pytest.fixture
def sn():
    fake = FakeTableAPI()
    client = httpx.Client(base_url="https://dev0.service-now.com", auth=("bot", "pw"),
                          transport=httpx.MockTransport(fake))
    s = ServiceNow("https://dev0.service-now.com", "bot", "pw", client=client)
    s.reset_demo_tickets()
    s.fake = fake
    return s


def test_demo_tickets_load_and_read_back(sn):
    t = sn.ticket_get("TCK-5002")
    assert t["status"] == "open" and t["account_id"] == "ACC-1001" and t["incident"].startswith("INC")
    assert sn.reset_demo_tickets() == 6
    assert len(sn.fake.tables["incident"]) == 6          # reset reuses the incidents, no duplicates


def test_classify_maps_priority_both_ways(sn):
    sn.ticket_classify("TCK-5002", "incident", "P1")
    t = sn.ticket_get("TCK-5002")
    assert (t["category"], t["priority"], t["status"]) == ("incident", "P1", "triaged")
    row = next(r for r in sn.fake.tables["incident"].values() if r["correlation_id"] == "TCK-5002")
    assert (row["impact"], row["urgency"], row["category"]) == ("1", "1", "software")


def test_send_needs_a_draft_and_only_once(sn):
    with pytest.raises(ToolError, match="no draft"):
        sn.ticket_send_reply("TCK-5001")
    sn.ticket_draft_reply("TCK-5001", "Open Reports > Licenses and click Export, then choose CSV.")
    sn.ticket_send_reply("TCK-5001")
    assert sn.ticket_get("TCK-5001")["status"] == "replied"
    with pytest.raises(ToolError, match="already sent"):
        sn.ticket_send_reply("TCK-5001")
    row = next(r for r in sn.fake.tables["incident"].values() if r["correlation_id"] == "TCK-5001")
    assert row["comments_log"] == [row["u_ai_draft_reply"]]   # the customer sees exactly the approved draft


def test_escalate_sets_group_and_work_note(sn):
    sn.ticket_escalate("TCK-5003", "finance", "Invoice seat count disputed by the customer")
    t = sn.ticket_get("TCK-5003")
    assert (t["status"], t["assignee"]) == ("escalated", "finance")
    with pytest.raises(ToolError):
        sn.ticket_escalate("TCK-5003", "legal", "not a team we have")


def test_open_tickets_for_account_skip_replied(sn):
    sn.ticket_draft_reply("TCK-5004", "Thanks, we have passed weekly scheduling to the product team.")
    sn.ticket_send_reply("TCK-5004")
    ids = {t["ticket_id"] for t in sn.crm_open_tickets("ACC-1002")}
    assert ids == {"TCK-5003", "TCK-5006"}


def test_bad_ids_and_credentials(sn):
    with pytest.raises(ToolError):
        sn.ticket_get("TCK-9999")
    with pytest.raises(ValueError):
        sn.ticket_get("not-an-id")
    bad = ServiceNow("https://dev0.service-now.com", "x", "y", client=httpx.Client(
        base_url="https://dev0.service-now.com", auth=("x", "y"), transport=httpx.MockTransport(FakeTableAPI())))
    with pytest.raises(ToolError, match="credentials"):
        bad.ticket_get("TCK-5001")
    with pytest.raises(ValueError):
        ServiceNow("http://insecure.example", "a", "b")
