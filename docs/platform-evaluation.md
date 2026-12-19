# Choosing an agent platform: build, buy, or both

December 2026. A short evaluation for a mid-sized SaaS company that runs on Microsoft 365
and wants internal agents in Support, Finance, HR and Sales Ops. Product facts were checked
against vendor documentation in December 2026 (sources at the end). I have used LangGraph and
MCP hands-on, and ran this repo's eval set on Azure OpenAI through an Azure AI Foundry resource
(see the README). Copilot Studio, Foundry Agent Service, Microsoft Agent Framework, n8n and Google
ADK are assessed from their documentation, not from production use.

## Recommendation

Keep the **tools layer as MCP servers** no matter what, and pick the agent runtime per use case:

- **Copilot Studio** for simple agents that department staff build and use inside Teams and
  Microsoft 365 (FAQ bots, document lookups, light actions through standard connectors).
- **A code-first runtime** (LangGraph, as in this repo, or Microsoft Agent Framework) for
  agents that move money, change access or need versioned playbooks, code-level policies and
  eval gates in CI. It can be hosted on Foundry Agent Service if Azure hosting and governance
  are wanted.
- **n8n** for deterministic workflows with a small AI step, where a visual flow is easier to
  own than code.

The one decision that matters most is the first one. Microsoft Foundry, Copilot Studio,
Microsoft Agent Framework, n8n, Google ADK and LangGraph can all call MCP servers today.
Business systems wrapped once as MCP tools stay usable whichever runtime wins, so the platform
choice stays reversible.

## What each option is

| Option | What it is | Who builds | Tools / MCP | Human approval | Cost model |
|---|---|---|---|---|---|
| Microsoft Copilot Studio | Low-code agent builder for Microsoft 365 (formerly Power Virtual Agents) | Business users, makers | 1,400+ connectors; can call MCP servers | Through flows and connectors | Copilot Credits, pooled per tenant: USD 200 per 25,000 credits per month, or USD 0.01 per credit pay-as-you-go; internal use is included for users with a Microsoft 365 Copilot licence |
| Microsoft Foundry Agent Service | Managed hosting for agents on Azure | Developers | MCP client with per-server `allowed_tools`; Toolboxes bundle tools behind one MCP endpoint | Microsoft's own guidance: require approval for write tools and log approvals | Azure consumption (models + tools) |
| Microsoft Agent Framework | Open-source SDK (.NET, Python), successor to Semantic Kernel and AutoGen; 1.0 GA April 2026 | Developers | MCP and A2A built in | Approval modes on tools; checkpointing and pause/resume in workflows | Free (pay for models/hosting) |
| LangGraph (this repo) | Open-source graph runtime for agents | Developers | MCP through adapters | `interrupt()` plus a checkpointer | Free (pay for models/hosting) |
| n8n | Visual workflow automation with an AI Agent node | Ops / automation engineers | MCP client and MCP server trigger | Human review on chosen tool calls, answered in Slack, chat or other channels | Self-host free; cloud subscription |
| Google ADK | Open-source agent SDK (Python, Java, Go, Kotlin, TypeScript) | Developers | MCP and A2A | Tool confirmation, then resume | Free (pay for models/hosting); best fit on Google Cloud |

## How they score for this company

1 = poor fit, 5 = strong fit. Weights reflect what this role is accountable for: safe
automation of back-office work that touches money, access and customer data.

| Criterion (weight) | Copilot Studio | Foundry + Agent Framework | LangGraph (self-built) | n8n | Google ADK |
|---|---|---|---|---|---|
| Fit with Microsoft 365 / Entra identity (20%) | 5 | 5 | 3 | 3 | 2 |
| Hard guardrails: policies in code, allow-lists, approvals (20%) | 3 | 4 | 5 | 3 | 4 |
| Evals and CI gates before a change ships (15%) | 2 | 4 | 5 | 2 | 4 |
| Department experts can build or edit agents (15%) | 5 | 2 | 3 (YAML + playbook) | 4 | 2 |
| Observability and audit (10%) | 4 | 5 | 4 | 3 | 4 |
| Vendor lock-in / portability (10%) | 2 | 3 | 5 | 4 | 4 |
| Cost predictability at scale (10%) | 2 (per credit) | 3 | 4 | 4 | 4 |
| **Weighted score** | **3.45** | **3.80** | **4.10** | **3.20** | **3.30** |

Read the scores as a way to show the trade-offs, not as a verdict. The self-built option
scores highest on control but carries a cost the table does not show: someone has to maintain
it. That is why the recommendation splits the work instead of picking one winner.

## Where this repo's design maps onto each platform

| Concern | In this repo | Copilot Studio | Foundry / Agent Framework | n8n | ADK |
|---|---|---|---|---|---|
| Least privilege | `tools:` allow-list per YAML spec | Per-agent connector choice | `allowed_tools` per MCP server | Tools wired to the agent node | Tools passed to the agent |
| Human approval | `interrupt()` + SQLite checkpointer | Approval flows | Tool approval modes, workflow checkpoints | Human review step on a tool | Tool confirmation + resume |
| Policies on data (amounts, access) | `ops_hub/policies.py` | Flow conditions | Middleware / code | IF nodes | Callbacks / code |
| Evals | `scripts/eval_agents.py`, end state of systems | Limited built-in testing | Foundry evaluations | Manual | ADK evaluation, user simulation |
| Audit | `governance.py` events | Tenant logs | Foundry observability | Execution log | Tracing plugins |

## Risks to manage whichever platform is chosen

- **Prompt injection through business data.** Tickets, emails and documents are written by
  outsiders. Allow-lists and approval gates limit what an injected instruction can do, but it
  can still bend judgment (see the README finding on the renewal agent).
- **Credit-based pricing grows with usage, not headcount.** Agents that run in the background
  on every ticket need a cost forecast before rollout.
- **Agent sprawl.** Low-code builders make agents easy to create. An owner, an eval set and a
  status (draft / active / paused) per agent keeps the estate manageable.

## Sources

- Microsoft Copilot Studio licensing guide: https://www.microsoft.com/licensing/guidance/Microsoft-Copilot-Studio
- Copilot Studio pricing explained (CloudZero): https://www.cloudzero.com/blog/copilot-studio-pricing/
- Foundry Agent Service, connect agents to MCP servers: https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/model-context-protocol
- Introducing Toolboxes in Foundry (April 2026): https://devblogs.microsoft.com/foundry/introducing-toolboxes-in-foundry/
- Microsoft Agent Framework 1.0 (April 2026): https://devblogs.microsoft.com/agent-framework/microsoft-agent-framework-version-1-0/
- n8n human-in-the-loop for AI tool calls: https://docs.n8n.io/advanced-ai/human-in-the-loop-tools
- ADK for Java 1.0.0 (human-in-the-loop confirmation): https://developers.googleblog.com/en/announcing-adk-for-java-100-building-the-future-of-ai-agents-in-java/
- google-adk on PyPI (2.15.1, November 2026): https://simple-repository.app.cern.ch/project/google-adk
