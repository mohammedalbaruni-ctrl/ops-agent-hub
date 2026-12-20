"""Salesforce CRM backend against an in-memory fake of the REST API (no network)."""
import json
import re
import uuid
from datetime import date, timedelta

import httpx
import pytest

from ops_hub.salesforce import Salesforce
from ops_hub.tools import ToolError

DOMAIN = "https://acme-dev-ed.develop.my.salesforce.com"


class FakeSalesforce:
    """Token endpoint, the few SOQL shapes the backend sends, POST and upsert by external id."""

    def __init__(self):
        self.objects = {"Account": {}, "Note": {}, "Task": {}}
        self.tokens_issued = 0
        self.expire_next = False

    def _new(self, kind, row):
        sid = uuid.uuid4().hex[:18]
        self.objects[kind][sid] = {"Id": sid, "CreatedDate": "TODAY", **row}
        return sid

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path == "/services/oauth2/token":
            form = dict(x.split("=") for x in req.content.decode().split("&"))
            if form.get("client_secret") != "s3cret" or form.get("grant_type") != "client_credentials":
                return httpx.Response(400, json={"error": "invalid_client", "error_description": "invalid client credentials"})
            self.tokens_issued += 1
            return httpx.Response(200, json={"access_token": f"tok{self.tokens_issued}", "instance_url": DOMAIN})
        if self.expire_next:
            self.expire_next = False
            return httpx.Response(401, json=[{"message": "Session expired", "errorCode": "INVALID_SESSION_ID"}])
        if path.endswith("/query"):
            q = req.url.params["q"]
            kind = re.search(r"FROM (\w+)", q).group(1)
            rows = list(self.objects[kind].values())
            for field, value in re.findall(r"(\w+) = '((?:[^'\\]|\\.)*)'", q):
                rows = [r for r in rows if str(r.get(field)) == value.replace("\\'", "'")]
            for field, values in re.findall(r"(\w+) IN \(([^)]*)\)", q):
                wanted = {v.strip().strip("'") for v in values.split(",")}
                rows = [r for r in rows if str(r.get(field)) in wanted]
            return httpx.Response(200, json={"records": rows})
        if path.endswith("/composite/sobjects") and req.method == "DELETE":
            ids = req.url.params["ids"].split(",")
            for kind in ("Note", "Task"):
                for i in ids:
                    self.objects[kind].pop(i, None)
            return httpx.Response(200, json=[{"id": i, "success": True} for i in ids])
        m = re.match(r".*/sobjects/Account/Lumora_Account_Id__c/(.+)$", path)
        if m and req.method == "PATCH":
            body = json.loads(req.content)
            hit = [r for r in self.objects["Account"].values() if r["Lumora_Account_Id__c"] == m.group(1)]
            if hit:
                hit[0].update(body)
            else:
                self._new("Account", {"Lumora_Account_Id__c": m.group(1), **body})
            return httpx.Response(204)
        m = re.match(r".*/sobjects/(\w+)$", path)
        if m and req.method == "POST":
            return httpx.Response(201, json={"id": self._new(m.group(1), json.loads(req.content)), "success": True})
        return httpx.Response(404, json=[{"message": "not handled by the fake"}])


@pytest.fixture
def sf():
    fake = FakeSalesforce()
    s = Salesforce(DOMAIN, "key", "s3cret", client=httpx.Client(transport=httpx.MockTransport(fake)))
    s.upsert_demo_accounts()
    s.fake = fake
    return s


def test_account_and_subscription_read_back(sf):
    acc = sf.crm_get_account("ACC-1002")
    assert acc["account_id"] == "ACC-1002" and acc["arr_eur"] > 0 and acc["csm"]
    sub = sf.crm_get_subscription("ACC-1002")
    assert sub["seat_usage_pct"] == 56
    assert sf.upsert_demo_accounts() == 3 and len(sf.fake.objects["Account"]) == 3   # upsert, no duplicates


def test_note_rules_same_as_mock(sf):
    sf.crm_add_note("ACC-1002", "Renewal risk: High. Seat usage 56%, billing dispute open.")
    with pytest.raises(ToolError, match="already saved today"):
        sf.crm_add_note("ACC-1002", "Renewal risk: High. Seat usage 56%, billing dispute open.")
    with pytest.raises(ToolError):
        sf.crm_add_note("ACC-1002", "short")
    note = next(iter(sf.fake.objects["Note"].values()))
    assert note["ParentId"] == sf._account("ACC-1002")["Id"]


def test_task_has_due_date_and_csm(sf):
    r = sf.crm_create_task("ACC-1002", "Call about seat usage and the invoice dispute", 7)
    task = next(iter(sf.fake.objects["Task"].values()))
    assert r["owner"] == sf.crm_get_account("ACC-1002")["csm"] and r["owner"] in task["Description"]
    assert task["ActivityDate"] == (date.today() + timedelta(days=7)).isoformat()
    with pytest.raises(ToolError):
        sf.crm_create_task("ACC-1002", "Call about seat usage", 90)


def test_expired_token_is_renewed_once(sf):
    sf.fake.expire_next = True
    assert sf.crm_get_account("ACC-1001")["account_id"] == "ACC-1001"
    assert sf.fake.tokens_issued == 2


def test_bad_secret_and_bad_ids(sf):
    bad = Salesforce(DOMAIN, "key", "wrong", client=httpx.Client(transport=httpx.MockTransport(FakeSalesforce())))
    with pytest.raises(ToolError, match="sign-in failed"):
        bad.crm_get_account("ACC-1001")
    with pytest.raises(ValueError):
        sf.crm_get_account("ACC-1' OR Name != '")     # never reaches SOQL
    with pytest.raises(ToolError, match="not found"):
        sf.crm_get_account("ACC-9999")
    with pytest.raises(ValueError):
        Salesforce("http://insecure.example", "a", "b")


def test_reset_removes_only_demo_account_activity(sf):
    sf.crm_add_note("ACC-1002", "Renewal risk: High. Seat usage 56%, billing dispute open.")
    sf.crm_create_task("ACC-1002", "Call about seat usage and the invoice dispute", 7)
    other = sf.fake._new("Account", {"Lumora_Account_Id__c": "ACC-OTHER", "Name": "Not a demo account"})
    sf.fake._new("Note", {"ParentId": other, "Title": "keep me", "Body": "keep me"})
    assert sf.reset_demo_activity() == 2
    assert [n["Title"] for n in sf.fake.objects["Note"].values()] == ["keep me"]
    assert sf.fake.objects["Task"] == {}
    # and the same note can be written again after a reset
    sf.crm_add_note("ACC-1002", "Renewal risk: High. Seat usage 56%, billing dispute open.")
