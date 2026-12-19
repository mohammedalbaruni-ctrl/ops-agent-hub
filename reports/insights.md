# Operations insights

Six months of **synthetic** history (scripts/generate_history.py). Each proposal goes to the owner named; nothing is changed automatically.

## 5 proposals

1. **Support: Write 5 knowledge-base articles.** 336 how-to tickets in 6 months were escalated only because no article answers them; they waited 5,580 hours in total for a human. *Change:* Add the articles to kb_articles; support-triage then answers these topics itself. *Owner:* support-lead@lumora.example. *Impact:* ~56 fewer escalations a month.
    - PowerShell module install error (83 escalations)
    - Intune device not syncing (81 escalations)
    - sensitivity labels missing in report (70 escalations)
    - bulk license reassignment (58 escalations)
    - Teams guest access report (44 escalations)
2. **Finance: Hold automatically: quantity short of goods receipt.** Reviewers rejected 94 of 113 (83%). *Change:* Let ap-invoice-match put these on hold and notify the supplier directly, with review only on request (agents/playbooks/ap-invoice-match.md + a policy in ops_hub/policies.py). *Owner:* finance-lead@lumora.example. *Impact:* ~19 fewer reviews a month.
3. **Finance: Review the rule for: clean, at or above EUR 5,000.** Reviewers approved 38 of 41 (93%); each waited 24.5 h on average before payment. *Change:* Consider auto-posting this band (ops_hub/tools.py: AUTO_POST_LIMIT_EUR), or a faster single-click review. A Finance decision: the agent must not change it. *Owner:* finance-lead@lumora.example. *Impact:* ~7 fewer reviews a month, invoices paid ~24 h sooner.
4. **HR: Add crm:standard to the Support Engineer profile.** Managers approved 48 of 50 requests (96%). *Change:* Update ROLE_PROFILES in ops_hub/tools.py after a security review; admin access stays out. *Owner:* people-ops@lumora.example + IT security. *Impact:* ~8 fewer manager approvals a month.
5. **AI Operations: Investigate failures in renewal-risk.** 2 of 40 runs failed and 6 hit tool errors. *Change:* Trace the failed runs in the dashboard, add the failing inputs as eval cases, fix, re-run evals. *Owner:* ai-ops. *Impact:* fewer runs needing manual clean-up.

## Support: what the knowledge base is missing

| topic | tickets | escalated | escalation rate | avg hours | kb article |
|---|---|---|---|---|---|
| PowerShell module install error | 83 | 83 | 1.0 | 16.9 | none |
| Intune device not syncing | 81 | 81 | 1.0 | 16.5 | none |
| sensitivity labels missing in report | 70 | 70 | 1.0 | 17.0 | none |
| bulk license reassignment | 58 | 58 | 1.0 | 16.4 | none |
| Teams guest access report | 44 | 44 | 1.0 | 15.9 | none |
| restore deleted policy | 59 | 10 | 0.17 | 3.0 | KB-16 |
| export license report | 108 | 9 | 0.08 | 1.7 | KB-01 |
| add a tenant admin | 61 | 9 | 0.15 | 3.2 | KB-05 |
| audit log retention | 51 | 6 | 0.12 | 2.4 | KB-06 |
| SSO setup | 44 | 6 | 0.14 | 2.3 | KB-07 |
| mailbox permission report empty | 48 | 5 | 0.1 | 2.0 | KB-15 |
| API rate limit 429 | 41 | 5 | 0.12 | 1.8 | KB-13 |


## Finance: how reviewers decide what the policy sends them

| band | reviewed | approved | approval rate | avg hours waiting | note |
|---|---|---|---|---|---|
| quantity short of goods receipt | 113 | 19 | 0.17 | 25.0 |  |
| price more than 3% above PO | 68 | 19 | 0.28 | 24.0 |  |
| clean, at or above EUR 5,000 | 41 | 38 | 0.93 | 24.5 |  |
| price 2-3% above PO | 29 | 25 | 0.86 | 22.4 | close to the line: watch (n=29) |


## HR: access requested outside role profiles

| role | access | requests | approved | approval rate |
|---|---|---|---|---|
| Support Engineer | crm:standard | 50 | 48 | 0.96 |
| Financial Accountant | erp:admin | 30 | 2 | 0.07 |
| Support Engineer | tenant_admin:admin | 16 | 3 | 0.19 |
| Financial Accountant | knowledge_base:read | 5 | 5 | 1.0 |


## AI operations: the agents themselves

| agent | runs | failed | runs with tool errors | needed human | median seconds | cost per run usd if on azure |
|---|---|---|---|---|---|---|
| ap-invoice-match | 59 | 0 | 2 | 0.44 | 14.3 | 0.002 |
| hr-onboarding | 47 | 2 | 4 | 0.28 | 21.7 | 0.0033 |
| renewal-risk | 40 | 2 | 6 | 0.0 | 17.2 | 0.0027 |
| support-triage | 54 | 1 | 3 | 0.46 | 20.8 | 0.0061 |

