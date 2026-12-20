"""Settings, read from environment variables (prefix OAH_) or a .env file.

Secrets (API key, webhook secret, Azure key) never live in code. See .env.example.
"""
from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="OAH_", extra="ignore")

    # Model provider: "ollama" (local, default), "openai_compatible" (LM Studio, vLLM,
    # llama.cpp server) or "azure_openai"
    provider: str = "ollama"
    ollama_base_url: str = "http://localhost:11434"
    default_model: str = "qwen3.5:4b"
    # Qwen 3.5 "thinks" before answering by default: ~2,000 extra tokens per call on
    # a 6 GB GPU. Off unless the evals show a task needs it.
    reasoning: bool = False
    llm_timeout_s: float = 120.0
    tool_timeout_s: float = 60.0         # a hung tool fails the call instead of the whole run
    openai_base_url: str = "http://localhost:1234/v1"   # LM Studio's default
    openai_api_key: SecretStr = SecretStr("")
    azure_endpoint: str = ""
    azure_api_key: SecretStr = SecretStr("")
    azure_api_version: str = "2024-10-21"

    # Knowledge-base search: keyword (no model needed), vector or hybrid (Ollama embeddings + sqlite-vec)
    kb_search: str = "vector"
    embedding_model: str = "nomic-embed-text"

    # Ticketing backend: "mock" (SQLite) or "servicenow" (real instance, Table API).
    # The MCP server reads these from the environment; set them up with scripts/servicenow_setup.py.
    ticketing: str = "mock"
    servicenow_instance: str = ""        # e.g. https://dev123456.service-now.com
    servicenow_user: str = ""
    servicenow_password: SecretStr = SecretStr("")

    # CRM backend: "mock" (SQLite) or "salesforce" (OAuth client credentials). Set up with
    # scripts/salesforce_setup.py.
    crm: str = "mock"
    salesforce_domain: str = ""          # e.g. https://orgfarm-xxxx-dev-ed.develop.my.salesforce.com
    salesforce_client_id: str = ""
    salesforce_client_secret: SecretStr = SecretStr("")

    systems_db: Path = ROOT / "data" / "systems.db"
    warehouse_db: Path = ROOT / "data" / "warehouse.duckdb"
    governance_db: Path = ROOT / "data" / "governance.db"
    checkpoint_db: Path = ROOT / "data" / "checkpoints.db"
    agents_dir: Path = ROOT / "agents"

    # Admin endpoints (runs, approvals). Empty = no auth, local dev only.
    api_key: SecretStr = SecretStr("")
    # Webhooks must be signed with HMAC-SHA256 using this secret. Empty = unsigned allowed (dev only).
    webhook_secret: SecretStr = SecretStr("")

    # Alerts to Teams / Slack when a run waits for approval or fails. Empty = off.
    alert_webhook_url: SecretStr = SecretStr("")
    alert_format: str = "slack"          # slack | teams | generic
    dashboard_url: str = ""
    # Public demo: the dashboard shows everything but has no approve/reject controls.
    dashboard_readonly: bool = False              # link put in the alert, e.g. http://localhost:8501

    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
