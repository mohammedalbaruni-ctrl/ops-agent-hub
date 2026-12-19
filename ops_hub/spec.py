"""Agent specs: each agent is a YAML file plus a markdown playbook.

A department expert can propose a new agent by copying agents/_template.yaml,
writing the playbook in plain language and listing which tools it may use.
No Python needed unless the agent needs a new approval policy.
"""
import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator


class ApprovalRule(BaseModel):
    tool: str
    # "always", or "policy:<name>" for a rule written in ops_hub/policies.py
    when: str = "always"
    reason: str = "This action needs a human reviewer."

    @field_validator("when")
    @classmethod
    def _when(cls, v: str) -> str:
        if v != "always" and not v.startswith("policy:"):
            raise ValueError("when must be 'always' or 'policy:<name>'")
        return v


class Guardrails(BaseModel):
    max_steps: int = Field(10, ge=1, le=30)        # LLM turns per run
    max_tool_calls: int = Field(12, ge=1, le=50)   # tool calls per run


class AgentSpec(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{2,40}$")
    department: str
    owner: str
    description: str
    status: Literal["draft", "active", "paused"] = "active"
    model: str | None = None
    # Let the model think before answering. None = the global default (OAH_REASONING).
    reasoning: bool | None = None
    playbook: str
    tools: list[str] = Field(min_length=1)
    approvals: list[ApprovalRule] = []
    guardrails: Guardrails = Guardrails()
    # Trigger payload: field name -> regex the value must match
    input: dict[str, str]
    task: str  # task text with {field} placeholders filled from the payload

    playbook_text: str = ""

    def approval_for(self, tool: str) -> ApprovalRule | None:
        return next((r for r in self.approvals if r.tool == tool), None)

    def validate_payload(self, payload: dict) -> dict:
        clean = {}
        for field, pattern in self.input.items():
            value = str(payload.get(field, ""))
            if not re.fullmatch(pattern, value):
                raise ValueError(f"payload field '{field}' is missing or invalid")
            clean[field] = value
        return clean


def load_spec(path: Path) -> AgentSpec:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    spec = AgentSpec(**data)
    spec.playbook_text = (path.parent / spec.playbook).read_text(encoding="utf-8")
    for rule in spec.approvals:
        if rule.tool not in spec.tools:
            raise ValueError(f"{spec.name}: approval rule for '{rule.tool}', which is not in its tools")
    return spec


def load_all(agents_dir: Path) -> dict[str, AgentSpec]:
    specs = {}
    for path in sorted(agents_dir.glob("*.yaml")):
        if path.name.startswith("_"):
            continue  # templates
        spec = load_spec(path)
        specs[spec.name] = spec
    return specs
