"""Outbound alerts: tell a channel when a run needs a human or went wrong.

Set OAH_ALERT_WEBHOOK_URL to a Slack incoming webhook or a Microsoft Teams
"Workflows" webhook, and OAH_ALERT_FORMAT to slack, teams or generic (plain JSON
for anything else, e.g. n8n or Power Automate).

An alert never breaks a run: if the channel is down, the failure is logged as an
event and the run carries on.
"""
import logging

import httpx

log = logging.getLogger(__name__)


def build_message(fmt: str, title: str, lines: list[str], link: str | None = None) -> dict:
    if fmt == "slack":
        text = f"*{title}*\n" + "\n".join(f"• {line}" for line in lines)
        return {"text": text + (f"\n<{link}|Open the approval queue>" if link else "")}
    if fmt == "teams":
        body = [{"type": "TextBlock", "text": title, "weight": "Bolder", "size": "Medium", "wrap": True}]
        body += [{"type": "TextBlock", "text": line, "wrap": True, "spacing": "Small"} for line in lines]
        card = {"type": "AdaptiveCard", "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                "version": "1.4", "body": body}
        if link:
            card["actions"] = [{"type": "Action.OpenUrl", "title": "Open the approval queue", "url": link}]
        return {"type": "message", "attachments": [
            {"contentType": "application/vnd.microsoft.card.adaptive", "contentUrl": None, "content": card}]}
    return {"title": title, "lines": lines, "link": link}


def describe(result: dict) -> tuple[str, list[str]] | None:
    """Turn a run result into an alert, or None when nobody needs to know."""
    status, agent, run_id = result["status"], result["agent"], result["run_id"]
    if status == "awaiting_approval":
        lines = [f"{i['tool']} {i['args']}: {i['reason']}" for i in result["approval"]]
        return f"Approval needed: {agent} ({run_id})", lines
    if status in ("failed", "stopped_by_guardrail"):
        detail = result.get("error") or result.get("summary") or ""
        return f"Run {status.replace('_', ' ')}: {agent} ({run_id})", [detail[:300]]
    return None


async def send_alert(settings, result: dict, client: httpx.AsyncClient | None = None) -> str | None:
    """Post the alert if one is configured and needed. Returns 'sent', 'failed' or None."""
    url = settings.alert_webhook_url.get_secret_value()
    alert = describe(result)
    if not url or alert is None:
        return None
    payload = build_message(settings.alert_format, *alert, link=settings.dashboard_url or None)
    try:
        if client is None:
            async with httpx.AsyncClient(timeout=5) as c:
                r = await c.post(url, json=payload)
        else:
            r = await client.post(url, json=payload)
        r.raise_for_status()
        return "sent"
    except Exception as e:
        log.warning("alert failed: %s", type(e).__name__)
        return "failed"
