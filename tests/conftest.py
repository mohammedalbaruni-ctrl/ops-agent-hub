import pytest
from langchain_core.messages import AIMessage

from ops_hub.config import Settings
from ops_hub.governance import Governance
from ops_hub.llm import ScriptedChatModel
from ops_hub.runtime import AgentRuntime
from ops_hub.systems import init_db


@pytest.fixture
def settings(tmp_path):
    # _env_file=None: tests never read the developer's .env (real webhook URLs, keys)
    s = Settings(_env_file=None, systems_db=tmp_path / "systems.db", governance_db=tmp_path / "gov.db",
                 checkpoint_db=tmp_path / "ckpt.db", api_key="", webhook_secret="", kb_search="keyword")
    init_db(s.systems_db)
    return s


@pytest.fixture
def db(settings):
    return settings.systems_db


def call(name: str, args: dict, call_id: str) -> dict:
    return {"name": name, "args": args, "id": call_id, "type": "tool_call"}


def ai(*calls, text: str = "") -> AIMessage:
    return AIMessage(text, tool_calls=list(calls))


@pytest.fixture
def make_runtime(settings):
    """Runtime whose model plays back the given replies, in order."""
    def _make(*replies: AIMessage) -> AgentRuntime:
        model = ScriptedChatModel(replies=list(replies))
        return AgentRuntime(settings=settings, llm_factory=lambda spec: model,
                            governance=Governance(settings.governance_db))
    return _make
