"""Chat model factory.

Default: a local model through Ollama (no paid API, data stays on the machine).
Optional: any OpenAI-compatible local server (LM Studio, vLLM, llama.cpp server)
with OAH_PROVIDER=openai_compatible and OAH_OPENAI_BASE_URL, or Azure OpenAI with
OAH_PROVIDER=azure_openai, where the spec's model field is the deployment name. Each agent can pick its own
model in its YAML, so a cheap small model can run simple triage while a larger
one handles harder work.

Tests use ScriptedChatModel, so CI needs no model at all.
"""
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult


def get_chat_model(settings, model: str | None = None, reasoning: bool | None = None) -> BaseChatModel:
    name = model or settings.default_model
    think = settings.reasoning if reasoning is None else reasoning
    if settings.provider == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(model=name, base_url=settings.ollama_base_url, temperature=0,
                          reasoning=think, client_kwargs={"timeout": settings.llm_timeout_s})
    if settings.provider == "openai_compatible":
        from langchain_openai import ChatOpenAI  # optional extra: pip install ".[openai]"

        return ChatOpenAI(model=name, base_url=settings.openai_base_url,
                          api_key=settings.openai_api_key.get_secret_value() or "not-needed", temperature=0,
                          timeout=settings.llm_timeout_s)
    if settings.provider == "azure_openai":
        from langchain_openai import AzureChatOpenAI  # optional extra: pip install ".[openai]"

        return AzureChatOpenAI(azure_deployment=name, azure_endpoint=settings.azure_endpoint,
                               api_key=settings.azure_api_key.get_secret_value(),
                               api_version=settings.azure_api_version, temperature=0)
    raise ValueError(f"unknown provider '{settings.provider}'")


class ScriptedChatModel(BaseChatModel):
    """Returns pre-written replies in order, so tests can drive exact tool paths."""

    replies: list[AIMessage]
    calls: list[list[BaseMessage]] = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "ScriptedChatModel":
        return self

    def _generate(self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs) -> ChatResult:
        self.calls.append(list(messages))
        if not self.replies:
            raise RuntimeError("ScriptedChatModel ran out of replies")
        return ChatResult(generations=[ChatGeneration(message=self.replies.pop(0))])
