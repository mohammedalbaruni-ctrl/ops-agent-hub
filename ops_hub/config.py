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

    # Model provider: "ollama" (local, default) or "azure_openai" (optional)
    provider: str = "ollama"
    ollama_base_url: str = "http://localhost:11434"
    default_model: str = "qwen3.5:4b"
    azure_endpoint: str = ""
    azure_api_key: SecretStr = SecretStr("")
    azure_api_version: str = "2024-10-21"

    systems_db: Path = ROOT / "data" / "systems.db"
    governance_db: Path = ROOT / "data" / "governance.db"
    checkpoint_db: Path = ROOT / "data" / "checkpoints.db"
    agents_dir: Path = ROOT / "agents"

    # Admin endpoints (runs, approvals). Empty = no auth, local dev only.
    api_key: SecretStr = SecretStr("")
    # Webhooks must be signed with HMAC-SHA256 using this secret. Empty = unsigned allowed (dev only).
    webhook_secret: SecretStr = SecretStr("")

    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
