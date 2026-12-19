# Adding an agent (for department experts)

You don't need to write Python to propose a new agent. You need three things:
what the agent should do, which systems it may touch, and which actions a person
must check first.

## 1. Copy the template

Copy `agents/_template.yaml` to `agents/<name>.yaml`, for example
`agents/renewal-reminder.yaml`. Keep `status: draft` for now.

## 2. Write the playbook

Create `agents/playbooks/<name>.md`. Write it the way you would brief a new
colleague on their first day:

- the steps, in order, naming the tool for each step
- what to do in each case ("if the customer is Enterprise, ...")
- what it must never do

The playbook is loaded into the agent's instructions as written. Short and
specific works better than long and general.

## 3. Choose the tools

List only the tools the agent needs under `tools:`. The agent cannot see or call
anything else, even if a user or a document tells it to. The available tools are
in `ops_hub/mcp_server.py` (each has a one-line description).

## 4. Decide what needs a human

Under `approvals:`, add every action that should wait for a person:

```yaml
approvals:
  - tool: ticket_send_reply
    when: always
    reason: Every reply to a customer is checked before it is sent.
```

`when: always` means every call waits. If the rule depends on the data (an amount,
a match, a role), ask the AI Operations team to add a policy in
`ops_hub/policies.py` and reference it as `when: policy:<name>`. Rules that move
money or grant access belong in code, not in the playbook, so the model cannot be
talked out of them.

## 5. Add eval cases and switch it on

Add 3 to 10 cases to `evals/cases.yaml` with the end state you expect in the
systems. Run `python -m scripts.eval_agents --only <name>`. When the cases pass
reliably, change `status` to `active`. Set `status: paused` to stop an agent at
any time without deleting it.
