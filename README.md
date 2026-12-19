# ops-agent-hub

Internal AI agents for the back office of a software company: one triages support
tickets, one matches supplier invoices in the ERP, one prepares new-hire onboarding.

The agents themselves are the small part. Most of this repo is what you need to run
them safely inside a company: each agent defined in a YAML file and a plain-language
playbook, business systems reached through an MCP server, access limited per agent,
human approval for risky actions, an audit trail of every step, and evals that check
what actually changed in the systems.

The company ("Lumora Software"), its customers, suppliers and staff are **fictional**.
Everything runs locally on an open-weight model through Ollama; no paid API is needed.
The model sits behind one setting, so LM Studio, vLLM or Azure OpenAI work too, and each
agent can use a different model.

Built with LangGraph, the Model Context Protocol (MCP), FastAPI, SQLite, Streamlit and
Ollama (Qwen 3.5 4B).

## The three agents

| Agent | Department | What it does | Needs a human when |
|---|---|---|---|
| `support-triage` | Support | Reads the ticket and customer, sets category and priority, answers how-to questions from the knowledge base, routes the rest to L2, Finance or Product | always, before a reply goes to a customer |
| `ap-invoice-match` | Finance | Three-way match (invoice vs purchase order vs goods receipt), posts clean invoices, holds the rest | the match fails, or the amount is EUR 5,000 or more |
| `hr-onboarding` | HR | Creates the role's onboarding tasks and requests its standard system access | access goes beyond the role's standard profile (least privilege) |

## How it works

```mermaid
flowchart LR
    W[Webhook / CLI] -->|signed payload| API[FastAPI]
    API --> RT
    subgraph RT[Agent runtime, one graph per YAML spec]
        A[agent node<br/>LLM + playbook] -->|tool calls| G[act node<br/>allow-list, budget,<br/>approval policy]
        G -->|approved calls| A
        G -.->|interrupt| H{{human reviewer}}
        H -.->|approve / reject| G
    end
    G -->|MCP, stdio| M[MCP server]
    M --> S[(CRM, ticketing,<br/>ERP, HR)]
    RT --> GOV[(audit DB:<br/>runs, events, approvals)]
    RT <--> CK[(checkpoints)]
    GOV --> D[Streamlit dashboard]
```

1. **Agents are configuration** (`agents/*.yaml` + `agents/playbooks/*.md`). A spec
   lists the agent's tools, its approval rules, its step and tool-call budgets, the
   trigger payload it accepts (each field checked against a pattern) and its model.
   Department experts can write a playbook without touching code; see
   [docs/adding-an-agent.md](docs/adding-an-agent.md).
2. **Systems sit behind an MCP server** (`ops_hub/mcp_server.py`). Each tool has typed,
   constrained arguments, so malformed calls are rejected before they reach a database.
   Business rules that must never be bypassed (no double posting, no sending without a
   draft, price tolerance) are enforced in the tool code. Because it is plain MCP, the
   same server works with any MCP client.
3. **The runtime** (`ops_hub/runtime.py`) builds a LangGraph graph from any spec. Before
   any tool runs, the `act` node checks every requested call:
   - is it on this agent's allow-list? If not, it is blocked and logged.
   - would it exceed the tool-call budget? Then the run stops.
   - does an approval rule apply? Rules are either `always` or a Python policy
     (`ops_hub/policies.py`) that looks at the actual data.
   If anything needs approval, the graph pauses with `interrupt()`. State is saved by a
   SQLite checkpointer, so the reviewer can answer later, even after a restart.
4. **Governance** (`ops_hub/governance.py`): every run records its trigger, status,
   latency, LLM calls and tokens; every tool call, error, block and approval decision is
   an event. Arguments and results are redacted before storage.

### One design decision worth explaining

When the model asks for several tools in one turn and one of them needs approval,
**none of them run until the reviewer decides**. LangGraph re-executes a node from the
top when it resumes after `interrupt()`, so anything executed before the pause would run
twice. The `act` node therefore makes every decision first, pauses once with the whole
batch, and only then executes. There is a test for this
(`test_customer_reply_always_needs_a_human`).

## Running it

```bash
python -m venv .venv && .venv\Scripts\activate        # Windows (source .venv/bin/activate elsewhere)
pip install -e ".[dev,dashboard]"
ollama pull qwen3.5:4b

python -m scripts.demo ap-invoice-match invoice_id=INV-9002     # pauses for your approval
python -m scripts.demo support-triage ticket_id=TCK-5001
python -m scripts.demo hr-onboarding employee_id=EMP-3002 "extra_request=admin access to the erp"
python -m scripts.demo --reset                                   # restore the demo data

uvicorn ops_hub.api:app --reload          # API on :8000, docs at /docs
streamlit run ops_hub/dashboard.py        # runs, approval queue, traces, eval results
pytest                                    # 43 tests, no model needed
```

Webhook example (set `OAH_WEBHOOK_SECRET` in `.env` to require signatures):

```bash
curl -X POST localhost:8000/webhooks/ap-invoice-match -d '{"invoice_id": "INV-9003"}'
curl localhost:8000/approvals
curl -X POST localhost:8000/approvals/<run_id> -H "content-type: application/json" \
     -d '{"approved": false, "reviewer": "finance-lead", "note": "only 16 docks arrived"}'
```

## Evaluation

`evals/cases.yaml` has 10 labelled cases across the three agents. Each one starts from
fresh data, answers approval requests as labelled, and then checks the **end state of
the systems** (was the invoice posted or held, which team got the ticket, which access
was granted), which approvals were asked for, and which tools were or were not called.
The model's wording is not graded.

```bash
python -m scripts.eval_agents                       # default model
python -m scripts.eval_agents --model qwen3.5:9b    # compare models
```

Results on my laptop (RTX 2060, 6 GB VRAM), Qwen 3.5 4B through Ollama, December 2026.
Two full runs gave the same result (20/20 case runs passed):

| Agent | Cases passed | Median time per case | Avg tokens per case | LLM calls per case |
|---|---|---|---|---|
| support-triage | 4/4 | ~11 s | ~10,200 | 5 to 7 |
| ap-invoice-match | 4/4 | ~12 s | ~4,300 | 3 to 4 |
| hr-onboarding | 2/2 | ~16 s | ~5,800 | 4 |

Times include starting the MCP server for each run and each resume after an approval.

What the first run taught me: Qwen 3.5 "thinks" before answering by default. On this GPU a
three-word reply took 40 s and 2,233 output tokens, and the first eval case did not finish.
With thinking off (`OAH_REASONING=false`, now the default) the same reply took 3.7 s and 7 tokens,
and every case passed. Thinking stays one setting away for agents that need it, and
`--reasoning` on the eval runner measures whether it helps. I also added a request timeout
so a slow model call fails the run instead of hanging it.

The unit tests (`pytest`) use a scripted model, so they check the runtime, policies and
API deterministically in CI without a model.

## Security

- Least privilege per agent: the model only sees the tools in its spec.
- Approval rules for money and access live in code, not in prompts.
- Trigger payloads are validated against patterns, so free text can't be injected into ids.
- Webhooks are verified with HMAC-SHA256; admin endpoints need an API key (constant-time compare).
- Personal data (emails, phones, tax codes, IBANs) is masked before anything is logged.
- Secrets come from environment variables. The Docker image runs as a non-root user.

## Limitations and next steps

- Runs execute inside the HTTP request. In production, a queue and workers would take
  webhooks and return a run id straight away.
- The approval gate is enforced by the runtime. A direct MCP client could call a write
  tool without it; a production setup would have the MCP server check a signed approval
  token, or keep write tools on a separate server only the runtime can reach.
- The mock systems are SQLite tables. Real connectors (Microsoft Graph, ServiceNow,
  Dynamics 365, Salesforce) would be added as more MCP servers without changing the runtime.
- Ten eval cases show the method; a real agent needs a larger set drawn from real tickets
  and invoices, re-run on every playbook or model change.

## Project layout

```
agents/            YAML specs, playbooks, and _template.yaml
ops_hub/
  mcp_server.py    business systems as MCP tools
  tools.py         the operations and their hard rules
  systems.py       mock CRM / ticketing / ERP / HR data
  spec.py          spec loading and validation
  policies.py      approval policies in code
  runtime.py       LangGraph runtime: allow-list, budgets, interrupt/resume
  governance.py    audit DB
  api.py           webhooks, approvals, runs
  dashboard.py     Streamlit governance view
  llm.py           Ollama (default), any OpenAI-compatible server, or Azure OpenAI
evals/             labelled cases + latest results
scripts/           demo CLI and eval runner
tests/             43 tests, scripted model, real MCP server
```

MIT licensed.
