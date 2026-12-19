import hashlib
import hmac
import json

import pytest
from pydantic import SecretStr
from fastapi.testclient import TestClient

from ops_hub import api
from tests.conftest import ai, call

SECRET, KEY = "whsec-test", "admin-test"


@pytest.fixture
def client(settings, make_runtime, monkeypatch):
    settings.webhook_secret = SecretStr(SECRET)
    settings.api_key = SecretStr(KEY)
    monkeypatch.setattr(api, "get_settings", lambda: settings)
    rt = make_runtime(
        ai(call("erp_post_invoice", {"invoice_id": "INV-9003"}, "1")),
        ai(text="Posted after review."),
    )
    api.app.dependency_overrides[api.get_runtime] = lambda: rt
    yield TestClient(api.app)
    api.app.dependency_overrides.clear()


def sign(body: bytes) -> str:
    return "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()


def test_unsigned_webhook_is_rejected(client):
    r = client.post("/webhooks/ap-invoice-match", content=b'{"invoice_id": "INV-9003"}')
    assert r.status_code == 401


def test_admin_endpoints_need_the_key(client):
    assert client.get("/runs").status_code == 401
    assert client.get("/runs", headers={"x-api-key": KEY}).status_code == 200


def test_webhook_to_approval_round_trip(client):
    body = json.dumps({"invoice_id": "INV-9003"}).encode()
    r = client.post("/webhooks/ap-invoice-match", content=body, headers={"x-signature": sign(body)})
    assert r.status_code == 200 and r.json()["status"] == "awaiting_approval"
    run_id = r.json()["run_id"]

    queue = client.get("/approvals", headers={"x-api-key": KEY}).json()
    assert [a["run_id"] for a in queue] == [run_id]

    r = client.post(f"/approvals/{run_id}", headers={"x-api-key": KEY},
                    json={"approved": True, "reviewer": "finance-lead", "note": "supplier credit note agreed"})
    assert r.json()["status"] == "completed"
    assert client.get(f"/runs/{run_id}", headers={"x-api-key": KEY}).json()["status"] == "completed"


def test_bad_payload_is_422(client):
    body = b'{"invoice_id": "DROP TABLE"}'
    r = client.post("/webhooks/ap-invoice-match", content=body, headers={"x-signature": sign(body)})
    assert r.status_code == 422


def test_unknown_agent_is_404(client):
    body = b"{}"
    assert client.post("/webhooks/nope", content=body, headers={"x-signature": sign(body)}).status_code == 404
