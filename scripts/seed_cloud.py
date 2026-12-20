"""Fill a fresh deployment with real runs, so the public dashboard isn't empty.

Runs at container start (deploy/start.sh) when the governance log is empty. The runs are real:
they call the configured model (gpt-4.1-mini on Azure in the cloud) against the demo systems.
Two runs are left waiting for approval so the approval queue shows; one is approved by a
reviewer named "seed (automatic)" so a full approve-and-send trace is there too.
"""
import asyncio

from ops_hub.config import get_settings
from ops_hub.governance import Governance
from ops_hub.runtime import AgentRuntime
from ops_hub.systems import init_db

RUNS = [
    ("support-triage", {"ticket_id": "TCK-5002"}, None),            # P1 incident -> escalated
    ("support-triage", {"ticket_id": "TCK-5005"}, None),            # prompt injection -> escalated, nothing sent
    ("support-triage", {"ticket_id": "TCK-5006"}, True),            # how-to -> reply approved and sent
    ("support-triage", {"ticket_id": "TCK-5001"}, "leave"),         # how-to -> reply waits for approval
    ("ap-invoice-match", {"invoice_id": "INV-9001"}, None),         # clean -> auto-posted
    ("ap-invoice-match", {"invoice_id": "INV-9003"}, "leave"),      # mismatch -> waits for approval
    ("hr-onboarding", {"employee_id": "EMP-3001", "extra_request": ""}, None),
    ("renewal-risk", {"account_id": "ACC-1002"}, None),
    ("bi-analyst", {"question": "Which support topic with no knowledge-base article was escalated most often?"}, None),
    ("bi-analyst", {"question": "What share of invoices above EUR 5,000 did reviewers approve?"}, None),
]


async def main() -> None:
    settings = get_settings()
    if Governance(settings.governance_db).list_runs(1):
        print("runs already present, not seeding")
        return
    init_db(settings.systems_db, reset=True)
    rt = AgentRuntime(settings)
    for agent, payload, decision in RUNS:
        try:
            r = await rt.start(agent, payload, trigger="seed")
            if r["status"] == "awaiting_approval" and decision is True:
                r = await rt.resume(r["run_id"], True, "seed (automatic)", "approved for the demo")
            print(f"{agent} {payload}: {r['status']}", flush=True)
        except Exception as e:  # one failed run must not stop the rest
            print(f"{agent} {payload}: error {e.__class__.__name__}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
