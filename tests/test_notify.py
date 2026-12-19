import asyncio
import json

import httpx
from pydantic import SecretStr

from ops_hub.notify import build_message, describe, send_alert
from tests.conftest import ai, call

WAITING = {"status": "awaiting_approval", "agent": "ap-invoice-match", "run_id": "run-1",
           "approval": [{"tool": "erp_post_invoice", "args": {"invoice_id": "INV-9002"}, "reason": "price +3%"}]}


def test_only_runs_that_need_someone_alert():
    assert describe({"status": "completed", "agent": "a", "run_id": "r"}) is None
    assert describe(WAITING)[0].startswith("Approval needed")
    assert "failed" in describe({"status": "failed", "agent": "a", "run_id": "r", "error": "boom"})[0]


def test_teams_gets_an_adaptive_card():
    msg = build_message("teams", "Approval needed", ["line"], link="http://x")
    card = msg["attachments"][0]
    assert card["contentType"] == "application/vnd.microsoft.card.adaptive"
    assert card["content"]["actions"][0]["url"] == "http://x"


def test_slack_gets_text():
    assert "*Approval needed*" in build_message("slack", "Approval needed", ["line"])["text"]


def test_alert_is_posted(settings):
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200)

    settings.alert_webhook_url = SecretStr("https://hooks.example/abc")
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    assert asyncio.run(send_alert(settings, WAITING, client)) == "sent"
    assert "INV-9002" in seen[0]["text"]


def test_a_dead_channel_never_breaks_the_run(settings):
    settings.alert_webhook_url = SecretStr("https://hooks.example/abc")
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    assert asyncio.run(send_alert(settings, WAITING, client)) == "failed"


def test_runtime_records_the_alert(make_runtime, settings):
    settings.alert_webhook_url = SecretStr("http://127.0.0.1:9/unreachable")  # nothing listens here
    rt = make_runtime(ai(call("erp_post_invoice", {"invoice_id": "INV-9002"}, "1")))
    r = asyncio.run(rt.start("ap-invoice-match", {"invoice_id": "INV-9002"}))
    assert r["status"] == "awaiting_approval"
    assert rt.gov.get_run(r["run_id"])["events"][-1]["kind"] == "alert_failed"
