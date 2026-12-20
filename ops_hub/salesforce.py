"""CRM backed by a real Salesforce org instead of the SQLite mock.

Switch with OAH_CRM=salesforce. The four CRM tools keep their names, arguments and rules;
only where the data lives changes. Open tickets still come from the ticketing system.

Sign-in is OAuth 2.0 client credentials (server to server, no user password): an External
Client App gives a consumer key and secret, and Salesforce runs the calls as the app's
"Run As" user. Tokens are fetched on start and again when one expires.

How the demo CRM maps onto Salesforce:
  account            -> Account, found by the external id field Lumora_Account_Id__c (ACC-1001)
  name / ARR         -> Name / AnnualRevenue (standard fields)
  tier / CSM         -> Tier__c / CSM__c
  subscription       -> Plan__c, Renewal_Date__c, Seats_Purchased__c, Seats_Active__c on the Account
  crm_add_note       -> Note (ParentId = the Account)
  crm_create_task    -> Task (WhatId = the Account), due date = ActivityDate
The fields, a permission set for them and the demo accounts are created by
scripts/salesforce_setup.py.
"""
from datetime import date, timedelta

import httpx

from ops_hub.tools import ToolError, _check_id

API = "/services/data/v62.0"
ACCOUNT_FIELDS = ("Id, Name, AnnualRevenue, Tier__c, CSM__c, Plan__c, Renewal_Date__c, "
                  "Seats_Purchased__c, Seats_Active__c")
CUSTOM_FIELDS = [  # (api name, label, metadata) - used by the setup script
    ("Lumora_Account_Id__c", "Lumora Account Id", {"type": "Text", "length": 20, "externalId": True, "unique": True}),
    ("Tier__c", "Tier", {"type": "Text", "length": 20}),
    ("CSM__c", "Customer Success Manager", {"type": "Text", "length": 80}),
    ("Plan__c", "Plan", {"type": "Text", "length": 40}),
    ("Renewal_Date__c", "Renewal Date", {"type": "Date"}),
    ("Seats_Purchased__c", "Seats Purchased", {"type": "Number", "precision": 9, "scale": 0}),
    ("Seats_Active__c", "Seats Active", {"type": "Number", "precision": 9, "scale": 0}),
]


def _soql_str(value: str) -> str:
    """Quote a value for SOQL. Ids are validated before they get here; this escapes the rest."""
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


class Salesforce:
    def __init__(self, domain: str, client_id: str, client_secret: str, client: httpx.Client | None = None):
        if not domain.startswith("https://"):
            raise ValueError("Salesforce domain must be an https:// URL")
        self.domain = domain.rstrip("/")
        self._creds = {"grant_type": "client_credentials", "client_id": client_id, "client_secret": client_secret}
        self.http = client or httpx.Client(timeout=20)
        self._token = None
        self._base = None

    # ---------- low level ----------
    def _sign_in(self) -> None:
        r = self.http.post(f"{self.domain}/services/oauth2/token", data=self._creds)
        if r.status_code != 200:
            err = r.json().get("error_description", "") if "json" in r.headers.get("content-type", "") else ""
            raise ToolError(f"Salesforce sign-in failed ({err or r.status_code})")
        body = r.json()
        self._token, self._base = body["access_token"], body.get("instance_url", self.domain)

    def _req(self, method: str, path: str, **kw) -> dict | list | None:
        if not self._token:
            self._sign_in()
        for attempt in (1, 2):
            r = self.http.request(method, self._base + path,
                                  headers={"Authorization": f"Bearer {self._token}"}, **kw)
            if r.status_code == 401 and attempt == 1:   # token expired: sign in again once
                self._sign_in()
                continue
            break
        if r.status_code >= 400:
            try:
                msg = r.json()[0].get("message", "")[:200]
            except Exception:
                msg = ""
            raise ToolError(f"Salesforce error {r.status_code}" + (f": {msg}" if msg else ""))
        return r.json() if r.content else None

    def query(self, soql: str) -> list[dict]:
        return self._req("GET", f"{API}/query", params={"q": soql})["records"]

    def _account(self, account_id: str) -> dict:
        _check_id(account_id, "ACC")
        rows = self.query(f"SELECT {ACCOUNT_FIELDS} FROM Account "
                          f"WHERE Lumora_Account_Id__c = {_soql_str(account_id)} LIMIT 1")
        if not rows:
            raise ToolError(f"Account {account_id} not found")
        return rows[0]

    # ---------- the tool operations (same contract as ops_hub/tools.py) ----------
    def crm_get_account(self, account_id: str) -> dict:
        a = self._account(account_id)
        return {"account_id": account_id, "name": a["Name"], "tier": a["Tier__c"],
                "arr_eur": int(a["AnnualRevenue"] or 0), "csm": a["CSM__c"]}

    def crm_get_subscription(self, account_id: str) -> dict:
        a = self._account(account_id)
        bought, active = int(a["Seats_Purchased__c"] or 0), int(a["Seats_Active__c"] or 0)
        return {"account_id": account_id, "plan": a["Plan__c"], "renewal_date": a["Renewal_Date__c"],
                "seats_purchased": bought, "seats_active": active,
                "seat_usage_pct": round(100 * active / bought) if bought else None}

    def crm_add_note(self, account_id: str, note: str) -> dict:
        if not 10 <= len(note) <= 1000:
            raise ToolError("note must be between 10 and 1000 characters")
        a = self._account(account_id)
        title = note[:80]
        same = self.query(f"SELECT Id, Body FROM Note WHERE ParentId = {_soql_str(a['Id'])} "
                          f"AND CreatedDate = TODAY AND Title = {_soql_str(title)}")
        if any(n["Body"] == note for n in same):
            raise ToolError("this exact note was already saved today; do not add it again")
        self._req("POST", f"{API}/sobjects/Note", json={"ParentId": a["Id"], "Title": title, "Body": note})
        return {"account_id": account_id, "note_saved": True}

    def crm_create_task(self, account_id: str, task: str, due_in_days: int) -> dict:
        if not 1 <= due_in_days <= 60:
            raise ToolError("due_in_days must be between 1 and 60")
        if not 10 <= len(task) <= 300:
            raise ToolError("task must be between 10 and 300 characters")
        a = self._account(account_id)
        self._req("POST", f"{API}/sobjects/Task", json={
            "WhatId": a["Id"], "Subject": task[:255], "Description": f"For the CSM: {a['CSM__c']}. {task}",
            "ActivityDate": (date.today() + timedelta(days=due_in_days)).isoformat(),
            "Status": "Not Started", "Priority": "High"})
        return {"account_id": account_id, "owner": a["CSM__c"], "task_created": True}

    # ---------- for the evals: what an agent wrote since a point in time ----------
    def notes_since(self, account_id: str, since_iso: str) -> list[str]:
        a = self._account(account_id)
        return [n["Body"] or "" for n in self.query(
            f"SELECT Body FROM Note WHERE ParentId = {_soql_str(a['Id'])} AND CreatedDate >= {since_iso}")]

    def tasks_since(self, account_id: str, since_iso: str) -> list[str]:
        a = self._account(account_id)
        return [t["Subject"] for t in self.query(
            f"SELECT Subject FROM Task WHERE WhatId = {_soql_str(a['Id'])} AND CreatedDate >= {since_iso}")]

    # ---------- demo data ----------
    def reset_demo_activity(self) -> int:
        """Delete the notes and tasks on the three demo accounts, so each eval case starts clean
        (like init_db(reset=True) for the mock). Only those accounts are touched, and deleted
        records stay in Salesforce's Recycle Bin for 15 days."""
        from ops_hub.systems import SEED

        ids = ", ".join(_soql_str(a[0]) for a in SEED["accounts"])
        acc = [r["Id"] for r in self.query(f"SELECT Id FROM Account WHERE Lumora_Account_Id__c IN ({ids})")]
        if not acc:
            return 0
        parents = ", ".join(_soql_str(i) for i in acc)
        doomed = [r["Id"] for r in self.query(f"SELECT Id FROM Note WHERE ParentId IN ({parents})")]
        doomed += [r["Id"] for r in self.query(f"SELECT Id FROM Task WHERE WhatId IN ({parents})")]
        for i in range(0, len(doomed), 200):   # the composite API takes up to 200 ids per call
            self._req("DELETE", f"{API}/composite/sobjects",
                      params={"ids": ",".join(doomed[i:i + 200]), "allOrNone": "false"})
        return len(doomed)

    def upsert_demo_accounts(self) -> int:
        from ops_hub.systems import SEED

        subs = {s[0]: s for s in SEED["subscriptions"]}
        for acc_id, name, tier, arr, csm in SEED["accounts"]:
            _, plan, renewal, bought, active = subs[acc_id]
            self._req("PATCH", f"{API}/sobjects/Account/Lumora_Account_Id__c/{acc_id}", json={
                "Name": name, "AnnualRevenue": arr, "Tier__c": tier, "CSM__c": csm, "Plan__c": plan,
                "Renewal_Date__c": renewal, "Seats_Purchased__c": bought, "Seats_Active__c": active})
        return len(SEED["accounts"])
