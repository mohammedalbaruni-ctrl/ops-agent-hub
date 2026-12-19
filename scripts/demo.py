"""Run an agent from the terminal and answer approval requests by hand.

    python -m scripts.demo ap-invoice-match invoice_id=INV-9002
    python -m scripts.demo support-triage ticket_id=TCK-5001
    python -m scripts.demo hr-onboarding employee_id=EMP-3001 "extra_request=admin on tenant_admin"
    python -m scripts.demo --reset     # restore the demo data
"""
import asyncio
import json
import sys

from ops_hub.config import get_settings
from ops_hub.runtime import AgentRuntime
from ops_hub.systems import init_db


async def main(argv: list[str]) -> None:
    if argv and argv[0] == "--reset":
        init_db(get_settings().systems_db, reset=True)
        print("demo data restored")
        return
    if not argv:
        print(__doc__)
        return
    agent, payload = argv[0], dict(a.split("=", 1) for a in argv[1:])
    if agent == "hr-onboarding":
        payload.setdefault("extra_request", "")
    rt = AgentRuntime()
    result = await rt.start(agent, payload, trigger="cli")
    while result["status"] == "awaiting_approval":
        print("\nAPPROVAL NEEDED")
        for item in result["approval"]:
            print(f"  {item['tool']} {json.dumps(item['args'])}\n  why: {item['reason']}")
        answer = input("Approve? [y/n] ").strip().lower()
        note = input("Note for the agent: ").strip()
        result = await rt.resume(result["run_id"], answer == "y", "cli-reviewer", note)
    print(f"\n[{result['status']}] {result.get('summary') or result.get('error', '')}")
    print(f"run id: {result['run_id']}  (see the full trace in the dashboard)")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
