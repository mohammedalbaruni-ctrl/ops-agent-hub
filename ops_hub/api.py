"""HTTP API: webhook triggers, the approval queue, and run history.

    POST /webhooks/{agent}        start a run (signed with HMAC-SHA256)
    GET  /agents                  registered agents and their permissions
    GET  /runs, /runs/{run_id}    run history with every tool call
    GET  /approvals               runs waiting for a human
    POST /approvals/{run_id}      approve or reject

Run with:  uvicorn ops_hub.api:app --reload
"""
import hashlib
import hmac
import json
import logging
import secrets
from functools import lru_cache

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field

from ops_hub.config import get_settings
from ops_hub.runtime import AgentRuntime

log = logging.getLogger(__name__)
app = FastAPI(title="Lumora ops-agent-hub", version="0.1.0")


@lru_cache
def get_runtime() -> AgentRuntime:
    return AgentRuntime()


def require_api_key(x_api_key: str = Header(default="")) -> None:
    expected = get_settings().api_key.get_secret_value()
    if not expected:
        return  # local dev mode
    if not secrets.compare_digest(x_api_key, expected):
        raise HTTPException(401, "invalid API key")


def verify_signature(body: bytes, signature: str) -> None:
    secret = get_settings().webhook_secret.get_secret_value()
    if not secret:
        return  # local dev mode
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not secrets.compare_digest(signature, expected):
        raise HTTPException(401, "bad webhook signature")


class Decision(BaseModel):
    approved: bool
    reviewer: str = Field(min_length=2, max_length=80)
    note: str = Field(default="", max_length=500)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/agents", dependencies=[Depends(require_api_key)])
def agents(rt: AgentRuntime = Depends(get_runtime)):
    return [{"name": s.name, "department": s.department, "owner": s.owner, "status": s.status,
             "tools": s.tools, "approvals": [r.model_dump() for r in s.approvals],
             "guardrails": s.guardrails.model_dump()} for s in rt.specs.values()]


@app.post("/webhooks/{agent}")
async def webhook(agent: str, request: Request, x_signature: str = Header(default=""),
                  rt: AgentRuntime = Depends(get_runtime)):
    body = await request.body()
    verify_signature(body, x_signature)
    try:
        payload = json.loads(body or b"{}")
        return await rt.start(agent, payload, trigger="webhook")
    except json.JSONDecodeError:
        raise HTTPException(400, "body must be JSON")
    except KeyError as e:
        raise HTTPException(404, str(e))
    except PermissionError as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/runs", dependencies=[Depends(require_api_key)])
def runs(limit: int = 50, rt: AgentRuntime = Depends(get_runtime)):
    return rt.gov.list_runs(min(limit, 500))


@app.get("/runs/{run_id}", dependencies=[Depends(require_api_key)])
def run(run_id: str, rt: AgentRuntime = Depends(get_runtime)):
    found = rt.gov.get_run(run_id)
    if not found:
        raise HTTPException(404, "run not found")
    return found


@app.get("/approvals", dependencies=[Depends(require_api_key)])
def approvals(rt: AgentRuntime = Depends(get_runtime)):
    return rt.gov.list_approvals("pending")


@app.post("/approvals/{run_id}", dependencies=[Depends(require_api_key)])
async def decide(run_id: str, d: Decision, rt: AgentRuntime = Depends(get_runtime)):
    try:
        return await rt.resume(run_id, d.approved, d.reviewer, d.note)
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(409, str(e))
