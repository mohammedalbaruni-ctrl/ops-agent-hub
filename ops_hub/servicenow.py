"""Ticketing backed by a real ServiceNow instance (Table API), instead of the SQLite mock.

Switch with OAH_TICKETING=servicenow. The agent and the MCP tools do not change: the same
tool names and arguments, the same business rules, the same normalised ticket shape.

How a demo ticket maps onto a ServiceNow incident:
  ticket_id        -> correlation_id (e.g. TCK-5001), so ids stay stable across backends
  subject / body   -> short_description / description
  account_id       -> u_account_id            (custom field, created by scripts/servicenow_setup.py)
  category         -> u_ai_category + ServiceNow category (inquiry / software)
  priority P1..P4  -> impact + urgency (ServiceNow derives its priority 1-4 from them; read back from the pair)
  draft_reply      -> u_ai_draft_reply         (custom field: drafts are never visible to the caller)
  sent reply       -> comments (caller-visible) + state On Hold / Awaiting Caller
  escalation team  -> assignment_group + a work note with the reason
"""
import httpx

from ops_hub.tools import ESCALATION_TEAMS, PRIORITIES, TICKET_CATEGORIES, ToolError, _check_id

GROUPS = {"support_l2": "Lumora L2 Support", "finance": "Lumora Finance", "product": "Lumora Product"}
# P1..P4 -> (impact, urgency); ServiceNow's default matrix turns these into priority 1..4
IMPACT_URGENCY = {"P1": ("1", "1"), "P2": ("1", "2"), "P3": ("2", "2"), "P4": ("2", "3")}
PRIORITY_OF = {v: k for k, v in IMPACT_URGENCY.items()}
SN_CATEGORY = {"how_to": "inquiry", "billing": "inquiry", "feature_request": "inquiry", "incident": "software"}
FIELDS = ("sys_id,number,correlation_id,u_account_id,short_description,description,state,hold_reason,"
          "impact,urgency,assignment_group,u_ai_category,u_ai_draft_reply,sys_created_on")
STATE_ON_HOLD, HOLD_AWAITING_CALLER = "3", "1"


class ServiceNow:
    def __init__(self, instance: str, user: str, password: str, client: httpx.Client | None = None):
        if not instance.startswith("https://"):
            raise ValueError("ServiceNow instance must be an https:// URL")
        self.http = client or httpx.Client(base_url=instance.rstrip("/"), auth=(user, password), timeout=20,
                                           headers={"Accept": "application/json"})
        self._groups: dict[str, str] = {}

    # ---------- low level ----------
    def _req(self, method: str, path: str, **kw) -> dict:
        r = self.http.request(method, path, **kw)
        if r.status_code == 401:
            try:
                why = r.json()["error"].get("message", "")
            except Exception:
                why = r.text[:120]
            raise ToolError(f"ServiceNow rejected the credentials ({why})")
        if r.status_code >= 400:
            raise ToolError(f"ServiceNow error {r.status_code}")
        return r.json().get("result", {})

    def _incident(self, ticket_id: str) -> dict:
        _check_id(ticket_id, "TCK")
        rows = self._req("GET", "/api/now/table/incident", params={
            "sysparm_query": f"correlation_id={ticket_id}", "sysparm_limit": 1, "sysparm_fields": FIELDS,
            "sysparm_display_value": "false"})
        if not rows:
            raise ToolError(f"Ticket {ticket_id} not found")
        return rows[0]

    def _patch(self, sys_id: str, body: dict) -> None:
        self._req("PATCH", f"/api/now/table/incident/{sys_id}", json=body)

    def group_id(self, team: str) -> str:
        if team not in self._groups:
            rows = self._req("GET", "/api/now/table/sys_user_group",
                             params={"sysparm_query": f"name={GROUPS[team]}", "sysparm_fields": "sys_id"})
            if not rows:
                raise ToolError(f"ServiceNow group '{GROUPS[team]}' is missing; run scripts.servicenow_setup")
            self._groups[team] = rows[0]["sys_id"]
        return self._groups[team]

    def _team_of(self, group_sys_id: str) -> str | None:
        for team in GROUPS:
            if group_sys_id and self.group_id(team) == group_sys_id:
                return team
        return None

    # ---------- normalised view ----------
    def normalise(self, inc: dict) -> dict:
        group = inc.get("assignment_group")
        group = group.get("value") if isinstance(group, dict) else group
        if inc.get("state") == STATE_ON_HOLD and inc.get("hold_reason") == HOLD_AWAITING_CALLER:
            status = "replied"
        elif group:
            status = "escalated"
        elif inc.get("u_ai_category"):
            status = "triaged"
        else:
            status = "open"
        prio = PRIORITY_OF.get((inc.get("impact"), inc.get("urgency"))) if inc.get("u_ai_category") else None
        return {"ticket_id": inc["correlation_id"], "incident": inc.get("number"),
                "account_id": inc.get("u_account_id"), "subject": inc.get("short_description"),
                "body": inc.get("description"), "status": status,
                "category": inc.get("u_ai_category") or None,
                "priority": prio,
                "draft_reply": inc.get("u_ai_draft_reply") or None,
                "assignee": self._team_of(group) if group else None}

    # ---------- the tool operations (same contract as ops_hub/tools.py) ----------
    def ticket_get(self, ticket_id: str) -> dict:
        return self.normalise(self._incident(ticket_id))

    def ticket_classify(self, ticket_id: str, category: str, priority: str) -> dict:
        if category not in TICKET_CATEGORIES:
            raise ToolError(f"category must be one of {sorted(TICKET_CATEGORIES)}")
        if priority not in PRIORITIES:
            raise ToolError(f"priority must be one of {sorted(PRIORITIES)}")
        inc = self._incident(ticket_id)
        impact, urgency = IMPACT_URGENCY[priority]
        self._patch(inc["sys_id"], {"u_ai_category": category, "category": SN_CATEGORY[category],
                                    "impact": impact, "urgency": urgency,
                                    "work_notes": f"AI triage: {category}, {priority}"})
        return {"ticket_id": ticket_id, "category": category, "priority": priority, "status": "triaged"}

    def ticket_draft_reply(self, ticket_id: str, text: str) -> dict:
        if not 20 <= len(text) <= 2000:
            raise ToolError("reply must be between 20 and 2000 characters")
        self._patch(self._incident(ticket_id)["sys_id"], {"u_ai_draft_reply": text})
        return {"ticket_id": ticket_id, "draft_saved": True}

    def ticket_send_reply(self, ticket_id: str) -> dict:
        inc = self._incident(ticket_id)
        t = self.normalise(inc)
        if not t["draft_reply"]:
            raise ToolError("no draft reply to send; call ticket_draft_reply first")
        if t["status"] == "replied":
            raise ToolError("a reply was already sent on this ticket")
        self._patch(inc["sys_id"], {"comments": t["draft_reply"], "state": STATE_ON_HOLD,
                                    "hold_reason": HOLD_AWAITING_CALLER})
        return {"ticket_id": ticket_id, "sent": True, "incident": inc.get("number")}

    def ticket_escalate(self, ticket_id: str, team: str, reason: str) -> dict:
        if team not in ESCALATION_TEAMS:
            raise ToolError(f"team must be one of {sorted(ESCALATION_TEAMS)}")
        if len(reason) < 10:
            raise ToolError("give a reason of at least 10 characters")
        inc = self._incident(ticket_id)
        self._patch(inc["sys_id"], {"assignment_group": self.group_id(team),
                                    "work_notes": f"Escalated by AI triage to {GROUPS[team]}: {reason}"})
        return {"ticket_id": ticket_id, "escalated_to": team, "incident": inc.get("number")}

    def crm_open_tickets(self, account_id: str) -> list[dict]:
        _check_id(account_id, "ACC")
        rows = self._req("GET", "/api/now/table/incident", params={
            "sysparm_query": f"u_account_id={account_id}^stateNOT IN6,7,8^correlation_idSTARTSWITHTCK-",
            "sysparm_fields": FIELDS})
        out = []
        for r in rows:
            t = self.normalise(r)
            if t["status"] != "replied":
                out.append({k: t[k] for k in ("ticket_id", "subject", "body", "status", "category", "priority")})
        return out

    # ---------- demo data (used by the setup script and the evals) ----------
    def reset_demo_tickets(self) -> int:
        """Create the demo tickets as incidents, or put existing ones back to New.

        Lets the evals start every case from the same state, like init_db(reset=True) does for the mock.
        """
        from ops_hub.systems import SEED

        n = 0
        for tid, acc, subject, body, *_ in SEED["tickets"]:
            fields = {"short_description": subject, "description": body, "u_account_id": acc,
                      "state": "1", "hold_reason": "", "assignment_group": "", "impact": "3", "urgency": "3",
                      "category": "inquiry", "u_ai_category": "", "u_ai_draft_reply": ""}
            try:
                inc = self._incident(tid)
                self._patch(inc["sys_id"], fields)
            except ToolError as e:
                if "not found" not in str(e):
                    raise
                self._req("POST", "/api/now/table/incident", json={**fields, "correlation_id": tid})
            n += 1
        return n
