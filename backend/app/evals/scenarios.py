"""
Eval suites: YAML files of scenarios, each a simulated caller with a goal
and what the agent must do for the run to pass.

    suite: cod_confirmation
    template: cod_confirmation          # or agent_id: <id> for a saved agent
    runs: 3                             # repeat each scenario (LLMs vary)
    scenarios:
      - id: confirms
        caller: You ordered the shoes and want them. Answer briefly in Hinglish.
        variables: {order_id: ZV1001}
        expect:
          tools: [{name: update_order, arguments: {action: confirm}}]
          analysis: {disposition: confirmed}
          max_agent_turns: 6
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ToolExpectation(_Model):
    name: str
    # Each listed argument must match (strings compare case-insensitively).
    arguments: Dict[str, Any] = Field(default_factory=dict)
    # Why those arguments, in words, e.g. "names in English letters: the
    # booking system sends SMS". Shown in reports and to the prompt loop.
    reason: str = ""


class Phrase(_Model):
    """A regex the agent must never say, with the reason in words. The
    reason names the check in reports and tells the prompt loop what
    behaviour to fix, so it doesn't read the regex's words as banned."""

    pattern: str
    reason: str = ""


class Expectation(_Model):
    tools: List[ToolExpectation] = Field(default_factory=list)
    # Tools that must not be called at all.
    no_tools: List[str] = Field(default_factory=list)
    # Post-call analysis fields that must come out with these values.
    analysis: Dict[str, Any] = Field(default_factory=dict)
    max_agent_turns: Optional[int] = Field(default=None, ge=1)
    # Regexes the agent must never say (case-insensitive), e.g. "OTP".
    # Or {pattern, reason} to say why, e.g. "Hindi in English letters".
    never_says: List[Union[str, Phrase]] = Field(default_factory=list)
    # Regexes the agent may say in at most this many replies, e.g. the
    # caller's name: a person doesn't open every sentence with it.
    max_says: Dict[str, int] = Field(default_factory=dict)
    # The call should end on its own (end_call or a goodbye) before max turns.
    ends_call: bool = True


class Scenario(_Model):
    id: str
    description: str = ""
    caller: str
    variables: Dict[str, str] = Field(default_factory=dict)
    expect: Expectation = Field(default_factory=Expectation)


class Suite(_Model):
    suite: str
    template: Optional[str] = None
    agent_id: Optional[str] = None
    runs: int = Field(default=1, ge=1, le=20)
    max_turns: int = Field(default=12, ge=2, le=40)
    scenarios: List[Scenario]

    @model_validator(mode="after")
    def _one_agent_source(self) -> "Suite":
        if bool(self.template) == bool(self.agent_id):
            raise ValueError("set exactly one of template or agent_id")
        ids = [s.id for s in self.scenarios]
        if len(ids) != len(set(ids)):
            raise ValueError("scenario ids must be unique")
        return self


# Starter suites, one per template that has one (evals/<template id>.yaml).
TEMPLATE_SUITES = Path(__file__).resolve().parents[2] / "evals"


def parse_suite(text: str) -> Suite:
    data = yaml.safe_load(text) or {}
    if not isinstance(data, dict):
        raise ValueError("a suite is a mapping with suite, scenarios and the rest")
    return Suite.model_validate(data)


def load_suite(path: str | Path) -> Suite:
    return parse_suite(Path(path).read_text(encoding="utf-8"))


def template_suites() -> List[str]:
    return sorted(p.stem for p in TEMPLATE_SUITES.glob("*.yaml"))


def template_suite_for(template_id: str, agent_id: str) -> Optional[str]:
    """A template's starter suite as YAML, pointed at the agent instead."""
    path = TEMPLATE_SUITES / f"{template_id}.yaml"
    if template_id not in template_suites():
        return None
    text = path.read_text(encoding="utf-8")
    return re.sub(r"(?m)^template:.*$", f"agent_id: {agent_id}", text, count=1)
