"""Chat model factory.

Default: a local model through Ollama (no paid API, data stays on the machine).
Optional: Azure OpenAI, switched on with OAH_PROVIDER=azure_openai, where the
spec's model field is the Azure deployment name. Each agent can pick its own
model in its YAML, so a cheap small model can run simple triage while a larger
one handles harder work.

Tests use ScriptedChatModel, so CI needs no model at all.
"""
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult


def get_chat_model(settings, model: str | None = None) -> BaseChatModel:
    name = model or settings.default_model
    if settings.provider == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(model=name, base_url=settings.ollama_base_url, temperature=0)
    if settings.provider == "azure_openai":
        from langchain_openai import AzureChatOpenAI  # optional extra: pip install ".[azure]"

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
