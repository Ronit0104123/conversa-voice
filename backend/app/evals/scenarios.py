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

Voice runs can also script how the caller behaves, to hunt for one bug at a
time (see evals/stress/cod.yaml):

        opens_with: "Hello? Hello?"         # said the moment the call connects
        lines: ["हां", "नहीं"]                # said word for word, one per turn;
                                            # "" = stay silent that turn
        interrupt: {on_turn: 1, after_secs: 2, line: "रुको रुको"}

A " | " inside a caller line is a pause in their speech. Expected tool
arguments can be "~text" (contains) or a date relative to the agent's today:
"@tomorrow", "@+2", "@saturday" (the next one).

When the agent is the one calling, the other side can follow a fixed script
instead of an LLM persona (text runs only, see app/evals/counterparty.py and
evals/outbound/benefits_verification.yaml):

        counterparty:
          kind: scripted                    # default: llm_persona
          steps:
            - id: menu
              type: ivr_menu                # no branch matched: plays again
              lines: ["For claims, say claims. For benefits, say benefits."]
              branches: [{says: benefits, goto: hold}]
            - id: hold
              type: hold                    # moves on without waiting for a reply
              lines: ["Please hold."]
            - id: dana
              type: rep                     # one line per turn
              lines: ["This is Dana. Coverage began March 1st.", "Goodbye."]

A script can also live in its own file, evals/counterparties/<name>.yaml, in
the same shape: `counterparty: {fixture: <name>}`.

What it says is kept word for word as ground truth, next to the transcript.
`expect.rubric` lists things for an LLM judge to mark pass, needs_review or
fail (app/evals/judge.py), on top of the checks above.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Union

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _check_pattern(pattern: str) -> None:
    if not pattern.strip():
        raise ValueError("an empty phrase pattern would match every reply")
    try:
        re.compile(pattern, re.I)
    except (re.error, OverflowError) as exc:
        raise ValueError(f"invalid phrase pattern {pattern!r}: {exc}") from exc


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
    # Tool calls that must not happen with these arguments, e.g. a confirm
    # after the caller said no.
    never_calls: List[ToolExpectation] = Field(default_factory=list)
    # Post-call analysis fields that must come out with these values.
    analysis: Dict[str, Any] = Field(default_factory=dict)
    max_agent_turns: Optional[int] = Field(default=None, ge=1)
    # Each required regex must match at least one agent line.
    must_say: List[str] = Field(default_factory=list)
    # Forbidden patterns may include a reason, e.g. "Hindi in English letters".
    never_says: List[Union[str, Phrase]] = Field(default_factory=list)
    # Regexes the agent may say in at most this many replies, e.g. the
    # caller's name: a person doesn't open every sentence with it.
    max_says: Dict[str, int] = Field(default_factory=dict)
    # The call should end on its own (end_call or a goodbye) before max turns.
    ends_call: bool = True
    # Statements an LLM judge marks pass, needs_review or fail (text runs).
    # Only a pass counts as passed.
    rubric: List[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_patterns(self) -> "Expectation":
        forbidden = [p if isinstance(p, str) else p.pattern for p in self.never_says]
        for pattern in [*self.must_say, *forbidden, *self.max_says]:
            _check_pattern(pattern)
        if any(limit < 0 for limit in self.max_says.values()):
            raise ValueError("max_says limits must be non-negative")
        if any(not item.strip() for item in self.rubric) or len(self.rubric) != len(set(self.rubric)):
            raise ValueError("rubric items must be non-empty and unique")
        return self


class Interrupt(_Model):
    """The caller cuts into one of the agent's replies (voice runs)."""

    on_turn: int = Field(default=1, ge=0)  # the agent's nth reply; 0 = its greeting
    after_secs: float = Field(default=2.0, gt=0, le=30)  # this far into it
    line: str


END = "end"  # as a `next` or `goto`: hang up


class Branch(_Model):
    """Where to go when the agent's reply matches `says`, a case-insensitive
    regex (a plain phrase works as is)."""

    says: str
    goto: str

    @model_validator(mode="after")
    def _check(self) -> "Branch":
        _check_pattern(self.says)
        return self


class Step(_Model):
    id: str
    type: Literal["ivr_menu", "hold", "rep"] = "rep"
    lines: List[str] = Field(min_length=1)
    # Tried in order after each line; the first match wins.
    branches: List[Branch] = Field(default_factory=list)
    # Where to go once the lines run out and no branch matched. Default: the
    # step below, or hang up after the last one. A menu with branches plays again.
    next: Optional[str] = None

    @model_validator(mode="after")
    def _check(self) -> "Step":
        if self.id == END:
            raise ValueError(f"a step can't be called {END!r}: that's how a script hangs up")
        if any(not line.strip() for line in self.lines):
            raise ValueError(f"step {self.id!r} has an empty line")
        if self.type == "hold" and self.branches:
            raise ValueError(f"step {self.id!r}: nobody is listening on hold, so it can't have branches")
        return self


# What a script gets wrong on purpose.
ScriptError = Literal["contradicted_date", "refused_field", "changed_after_hold", "early_hangup"]


class Counterparty(_Model):
    """Who the agent talks to: an LLM playing `caller`, or a fixed script."""

    kind: Literal["llm_persona", "scripted"] = "llm_persona"
    # The name of a script file in evals/counterparties/, instead of `steps`.
    fixture: Optional[str] = None
    # A label for people and reports; it doesn't change what is said.
    errors: List[ScriptError] = Field(default_factory=list)
    steps: List[Step] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _from_fixture(cls, data: Any) -> Any:
        if not isinstance(data, dict) or data.get("fixture") is None:
            return data
        if set(data) - {"kind", "fixture"} or data.get("kind", "scripted") != "scripted":
            raise ValueError("a fixture is the whole script: set nothing else next to it")
        name = str(data["fixture"])
        return {**load_fixture(name).model_dump(), "fixture": name}

    @model_validator(mode="after")
    def _check(self) -> "Counterparty":
        if self.kind != "scripted":
            if self.steps or self.errors:
                raise ValueError("steps and errors need kind: scripted")
            return self
        if not self.steps:
            raise ValueError("a scripted counterparty needs steps")
        steps = {s.id: s for s in self.steps}
        if len(steps) != len(self.steps):
            raise ValueError("step ids must be unique")
        for step in self.steps:
            for target in [b.goto for b in step.branches] + ([step.next] if step.next else []):
                if target != END and target not in steps:
                    raise ValueError(f"step {step.id!r} goes to unknown step {target!r}")
        for step in self.steps:
            # Hold steps don't wait for the agent, so a ring of them never would.
            seen, at = set(), step
            while at is not None and at.type == "hold":
                if at.id in seen:
                    raise ValueError(f"step {at.id!r} holds forever")
                seen.add(at.id)
                at = steps.get(self.after(at))
        return self

    def after(self, step: Step) -> str:
        """The step that follows when no branch matches, or END."""
        if step.next:
            return step.next
        below = self.steps.index(step) + 1
        return self.steps[below].id if below < len(self.steps) else END


# Starter suites, one per template that has one (evals/<template id>.yaml).
TEMPLATE_SUITES = Path(__file__).resolve().parents[2] / "evals"
# Counterparty scripts, one per file. Written by hand or, once, by
# `python -m app.evals.generate_counterparties`; runs only ever read them.
FIXTURES = TEMPLATE_SUITES / "counterparties"


def load_fixture(name: str) -> Counterparty:
    """The script in evals/counterparties/<name>.yaml."""
    # A name, not a path: suites are also edited in the Studio.
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", name):
        raise ValueError(f"invalid fixture name {name!r}: use the file's name without .yaml")
    path = FIXTURES / f"{name}.yaml"
    if not path.is_file():
        raise ValueError(f"no counterparty fixture {path.name} in evals/counterparties")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"{path.name} isn't valid YAML: {exc}") from exc
    if not isinstance(data, dict) or data.get("kind") != "scripted" or "fixture" in data:
        raise ValueError(f"{path.name} must be a counterparty block with kind: scripted and its own steps")
    try:
        return Counterparty.model_validate(data)
    except ValidationError as exc:
        problems = "; ".join(
            ": ".join(filter(None, [".".join(map(str, e["loc"])), e["msg"]]))
            + (f" (got {e['input']!r})" if isinstance(e["input"], str) else "")
            for e in exc.errors()
        )
        raise ValueError(f"{path.name}: {problems}") from exc


class Scenario(_Model):
    id: str
    description: str = ""
    # Who the other side is and what they want. A scripted counterparty isn't
    # played from it, but the prompt loop still reads it.
    caller: str
    counterparty: Counterparty = Field(default_factory=Counterparty)
    variables: Dict[str, str] = Field(default_factory=dict)
    expect: Expectation = Field(default_factory=Expectation)
    # Voice runs only: what the caller does beyond the persona's replies.
    opens_with: str = ""  # said as soon as the call connects, over the greeting
    lines: List[str] = Field(default_factory=list)  # said word for word, one per turn, then the persona takes over
    interrupt: Optional[Interrupt] = None

    @model_validator(mode="after")
    def _one_script(self) -> "Scenario":
        if self.counterparty.kind == "scripted":
            if self.opens_with or self.lines or self.interrupt:
                raise ValueError("opens_with, lines and interrupt script a voice persona: use counterparty steps instead")
            if not self.caller.strip():
                raise ValueError("say in `caller` who the scripted counterparty is")
        return self


def require_voice_support(scenarios: List[Scenario]) -> None:
    """Refuse a voice run that would drop part of a scenario: a persona would
    stand in for the script, and nobody would judge the rubric."""
    text_only = [s.id for s in scenarios if s.counterparty.kind == "scripted" or s.expect.rubric]
    if text_only:
        raise ValueError(f"Scripted counterparties and rubrics run in text only: {', '.join(text_only)}")


class Suite(_Model):
    suite: str
    template: Optional[str] = None
    agent_id: Optional[str] = None
    runs: int = Field(default=1, ge=1, le=20)
    max_turns: int = Field(default=12, ge=2, le=40)
    scenarios: List[Scenario] = Field(min_length=1)

    @model_validator(mode="after")
    def _one_agent_source(self) -> "Suite":
        if bool(self.template) == bool(self.agent_id):
            raise ValueError("set exactly one of template or agent_id")
        ids = [s.id for s in self.scenarios]
        if len(ids) != len(set(ids)):
            raise ValueError("scenario ids must be unique")
        return self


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
