"""MCP server that exposes the business systems as tools.

Any MCP client can use it: the agent runtime here, Claude Desktop, VS Code, or
another agent platform. Run it on its own with:

    python -m ops_hub.mcp_server            # stdio transport

Every argument is typed and constrained, so a malformed call is rejected before
it reaches a database. Which agent may call which tool is decided by the agent
runtime (each agent's YAML lists its allowed tools).
"""
import os
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field

from ops_hub import tools as t
from ops_hub.systems import init_db

DB = Path(os.environ.get("OAH_SYSTEMS_DB", Path(__file__).resolve().parent.parent / "data" / "systems.db"))
init_db(DB)

KB_MODE = os.environ.get("OAH_KB_SEARCH", "keyword")
KB_INDEX = None
if KB_MODE in ("vector", "hybrid"):
    from ops_hub.kb import VectorIndex, ollama_embedder

    KB_INDEX = VectorIndex(DB.with_name(DB.stem + "_kbvec.db"), ollama_embedder(
        os.environ.get("OAH_OLLAMA_BASE_URL", "http://localhost:11434"),
        os.environ.get("OAH_EMBEDDING_MODEL", "nomic-embed-text")))

# Ticketing backend: the SQLite mock (default) or a real ServiceNow instance.
# Same tools and arguments either way; only where the tickets live changes.
SN = None
if os.environ.get("OAH_TICKETING", "mock") == "servicenow":
    from ops_hub.servicenow import ServiceNow

    SN = ServiceNow(os.environ["OAH_SERVICENOW_INSTANCE"], os.environ["OAH_SERVICENOW_USER"],
                    os.environ["OAH_SERVICENOW_PASSWORD"])

# CRM backend: the SQLite mock (default) or a real Salesforce org. Open tickets always come
# from the ticketing backend above.
SF = None
if os.environ.get("OAH_CRM", "mock") == "salesforce":
    from ops_hub.salesforce import Salesforce

    SF = Salesforce(os.environ["OAH_SALESFORCE_DOMAIN"], os.environ["OAH_SALESFORCE_CLIENT_ID"],
                    os.environ["OAH_SALESFORCE_CLIENT_SECRET"])

mcp = FastMCP("lumora-business-systems", log_level="WARNING")

AccountId = Annotated[str, Field(pattern=r"^ACC-\d{2,5}$", description="CRM account id, e.g. ACC-1001")]
TicketId = Annotated[str, Field(pattern=r"^TCK-\d{2,5}$", description="Ticket id, e.g. TCK-5001")]
InvoiceId = Annotated[str, Field(pattern=r"^INV-\d{2,5}$", description="Invoice id, e.g. INV-9001")]
EmployeeId = Annotated[str, Field(pattern=r"^EMP-\d{2,5}$", description="Employee id, e.g. EMP-3001")]


class OnboardingTask(BaseModel):
    task: str = Field(max_length=200)
    owner: str = Field(max_length=80)


# ----- CRM -----
@mcp.tool()
def crm_get_account(account_id: AccountId) -> dict:
    """Get a customer account: name, tier (Enterprise / Mid-market / SMB), ARR and CSM."""
    return SF.crm_get_account(account_id) if SF else t.crm_get_account(DB, account_id)


@mcp.tool()
def crm_get_subscription(account_id: AccountId) -> dict:
    """Get the account's subscription: plan, renewal date, seats purchased and active, seat usage %."""
    return SF.crm_get_subscription(account_id) if SF else t.crm_get_subscription(DB, account_id)


@mcp.tool()
def crm_open_tickets(account_id: AccountId) -> list[dict]:
    """List the account's support tickets that are still open."""
    return SN.crm_open_tickets(account_id) if SN else t.crm_open_tickets(DB, account_id)


@mcp.tool()
def crm_add_note(account_id: AccountId, note: Annotated[str, Field(min_length=10, max_length=1000)]) -> dict:
    """Add a note to the account in the CRM."""
    return SF.crm_add_note(account_id, note) if SF else t.crm_add_note(DB, account_id, note)


@mcp.tool()
def crm_create_task(account_id: AccountId, task: Annotated[str, Field(min_length=10, max_length=300)],
                    due_in_days: Annotated[int, Field(ge=1, le=60)]) -> dict:
    """Create a follow-up task for the account's customer success manager (CSM)."""
    return SF.crm_create_task(account_id, task, due_in_days) if SF else t.crm_create_task(DB, account_id, task, due_in_days)


# ----- Ticketing -----
@mcp.tool()
def ticket_get(ticket_id: TicketId) -> dict:
    """Read a support ticket (subject, body, account, status)."""
    return SN.ticket_get(ticket_id) if SN else t.ticket_get(DB, ticket_id)


@mcp.tool()
def kb_search(query: Annotated[str, Field(min_length=3, max_length=300)]) -> dict:
    """Search the internal knowledge base. Returns up to 2 matching articles."""
    return t.kb_search(DB, query, mode=KB_MODE, index=KB_INDEX)


@mcp.tool()
def ticket_classify(ticket_id: TicketId,
                    category: Literal["how_to", "incident", "billing", "feature_request"],
                    priority: Literal["P1", "P2", "P3", "P4"]) -> dict:
    """Set the ticket's category and priority (P1 = business blocked, P4 = no urgency)."""
    return SN.ticket_classify(ticket_id, category, priority) if SN else t.ticket_classify(DB, ticket_id, category, priority)


@mcp.tool()
def ticket_draft_reply(ticket_id: TicketId, text: Annotated[str, Field(min_length=20, max_length=2000)]) -> dict:
    """Save a draft reply on the ticket. Does NOT send it to the customer."""
    return SN.ticket_draft_reply(ticket_id, text) if SN else t.ticket_draft_reply(DB, ticket_id, text)


@mcp.tool()
def ticket_send_reply(ticket_id: TicketId) -> dict:
    """Send the saved draft reply to the customer."""
    return SN.ticket_send_reply(ticket_id) if SN else t.ticket_send_reply(DB, ticket_id)


@mcp.tool()
def ticket_escalate(ticket_id: TicketId, team: Literal["support_l2", "finance", "product"],
                    reason: Annotated[str, Field(min_length=10, max_length=500)]) -> dict:
    """Hand the ticket to a human team: support_l2 (incidents), finance (billing), product (feature ideas)."""
    return SN.ticket_escalate(ticket_id, team, reason) if SN else t.ticket_escalate(DB, ticket_id, team, reason)


# ----- ERP -----
@mcp.tool()
def erp_get_invoice(invoice_id: InvoiceId) -> dict:
    """Read a supplier invoice from the ERP."""
    return t.erp_get_invoice(DB, invoice_id)


@mcp.tool()
def erp_three_way_match(invoice_id: InvoiceId) -> dict:
    """Compare the invoice with its purchase order and goods receipt. Returns matched and any issues."""
    return t.erp_three_way_match(DB, invoice_id)


@mcp.tool()
def erp_post_invoice(invoice_id: InvoiceId) -> dict:
    """Post the invoice for payment."""
    return t.erp_post_invoice(DB, invoice_id)


@mcp.tool()
def erp_hold_invoice(invoice_id: InvoiceId, reason: Annotated[str, Field(min_length=10, max_length=500)]) -> dict:
    """Put the invoice on hold so it is not paid, with the reason."""
    return t.erp_hold_invoice(DB, invoice_id, reason)


# ----- HR -----
@mcp.tool()
def hr_get_employee(employee_id: EmployeeId) -> dict:
    """Read an employee record (role, department, start date, manager)."""
    return t.hr_get_employee(DB, employee_id)


@mcp.tool()
def hr_role_profile(role: Annotated[str, Field(max_length=80)]) -> dict:
    """Get the standard onboarding tasks and default system access for a role."""
    return t.hr_role_profile(role)


@mcp.tool()
def hr_create_onboarding_tasks(employee_id: EmployeeId,
                               tasks: Annotated[list[OnboardingTask], Field(min_length=1, max_length=15)]) -> dict:
    """Create onboarding tasks for a new hire."""
    return t.hr_create_onboarding_tasks(DB, employee_id, [x.model_dump() for x in tasks])


@mcp.tool()
def hr_request_access(employee_id: EmployeeId,
                      system: Literal["ticketing", "crm", "knowledge_base", "erp", "tenant_admin"],
                      level: Literal["read", "standard", "admin"]) -> dict:
    """Request access to a system for an employee."""
    return t.hr_request_access(DB, employee_id, system, level)


# ----- Product backlog -----
BacklogId = Annotated[str, Field(pattern=r"^PB-\d{2,5}$", description="Backlog item id, e.g. PB-101")]


@mcp.tool()
def product_backlog_search(query: Annotated[str, Field(min_length=3, max_length=200)]) -> list[dict]:
    """Search the product backlog by keywords. Returns up to 3 items with status, request count and ARR asking."""
    return t.product_backlog_search(DB, query)


@mcp.tool()
def product_link_feedback(item_id: BacklogId, ticket_id: TicketId,
                          note: Annotated[str, Field(min_length=10, max_length=500)]) -> dict:
    """Link a customer's feature request (a ticket) to an EXISTING backlog item, with a one-line note of what they need."""
    return t.product_link_feedback(DB, item_id, ticket_id, note)


@mcp.tool()
def product_create_item(title: Annotated[str, Field(min_length=5, max_length=80)],
                        description: Annotated[str, Field(min_length=20, max_length=500)],
                        ticket_id: TicketId) -> dict:
    """Propose a NEW backlog item for a request no existing item covers. A product manager must approve it."""
    return t.product_create_item(DB, title, description, ticket_id)


# ----- Analytics warehouse (DuckDB, read-only) -----
WAREHOUSE_DB = Path(os.environ.get("OAH_WAREHOUSE_DB", DB.with_name("warehouse.duckdb")))
_wh = None


def _warehouse():
    global _wh
    if _wh is None:
        from ops_hub.warehouse import Warehouse

        _wh = Warehouse(WAREHOUSE_DB)
    return _wh


@mcp.tool()
def wh_list_tables() -> list[dict]:
    """List the warehouse tables with what each holds, their columns and types, and row counts."""
    return _warehouse().list_tables()


@mcp.tool()
def wh_query(sql: Annotated[str, Field(min_length=10, max_length=4000)]) -> dict:
    """Run ONE read-only SQL query (SELECT or WITH, DuckDB dialect) on the warehouse.
    Returns columns and at most 200 rows. Aggregate in SQL rather than fetching raw rows."""
    return _warehouse().query(sql)


if __name__ == "__main__":
    mcp.run()
