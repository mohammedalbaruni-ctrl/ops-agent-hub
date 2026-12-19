"""Start agent runs without waiting for approvals (for demos): the runs that pause stay
in the approval queue, where the dashboard or the API can decide them.

    python -m scripts.start_runs ap-invoice-match invoice_id=INV-9003
"""
import asyncio
import sys

from ops_hub.runtime import AgentRuntime


async def main(argv: list[str]) -> None:
    agent, payload = argv[0], dict(a.split("=", 1) for a in argv[1:])
    if agent == "hr-onboarding":
        payload.setdefault("extra_request", "")
    r = await AgentRuntime().start(agent, payload, trigger="demo")
    print(f"[{r['status']}] {r['run_id']} {r.get('summary') or ''}")
    for item in r.get("approval", []):
        print(f"  waiting: {item['tool']} {item['args']} - {item['reason']}")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
