import json
import sys
from pathlib import Path

import pytest

from app import llm
from app.agents.prompting import render_first_message, render_system_prompt
from app.agents.schema import template_variables
from app.agents.templates import TEMPLATES, get_template
from app.analysis import extractor
from app.evals import improve, judge
from app.evals.counterparty import ScriptedCounterparty
from app.evals.runner import RunResult, SuiteReport, run_suite
from app.evals.scenarios import Counterparty, Expectation, Scenario, Suite, load_suite, require_voice_support
from app.evals.simulator import Simulation

DEMO_PATH = Path(__file__).resolve().parents[1] / "evals" / "outbound" / "benefits_verification.yaml"
DEMO = load_suite(DEMO_PATH)
OUTBOUND = get_template("benefits_verification")["config"]

MENU = {"id": "menu", "type": "ivr_menu", "lines": ["Say claims or benefits."], "branches": [{"says": "benefits", "goto": "queue"}]}
QUEUE = {"id": "queue", "type": "hold", "lines": ["Please hold.", "You are next."]}
DANA = {"id": "dana", "lines": ["This is Dana.", "It began March 1st.", "Goodbye."]}


def script(*steps) -> ScriptedCounterparty:
    return ScriptedCounterparty(Counterparty(kind="scripted", steps=list(steps)))


def texts(said) -> list:
    return [line["text"] for line in said]


# ── the state machine ─────────────────────────────────────────────────────────

def test_steps_play_in_order_and_hang_up_after_the_last_line():
    other = script(MENU, QUEUE, DANA)
    assert other.turn("") == [{"step": "menu", "type": "ivr_menu", "text": "Say claims or benefits."}]
    # A hold doesn't wait for the agent: its lines and the rep's first arrive together.
    said = other.turn("BENEFITS please")
    assert [(s["step"], s["type"]) for s in said] == [("queue", "hold"), ("queue", "hold"), ("dana", "rep")]
    assert texts(said) == ["Please hold.", "You are next.", "This is Dana."]
    assert texts(other.turn("Hi")) == ["It began March 1st."] and not other.hung_up
    assert texts(other.turn("Thanks")) == ["Goodbye."] and other.hung_up
    assert other.turn("Hello?") == []


def test_a_menu_repeats_until_a_branch_matches_unless_it_has_a_next():
    other = script(MENU, QUEUE, DANA)
    for reply in ["", "hello?", "an agent"]:
        assert texts(other.turn(reply)) == ["Say claims or benefits."]
    other = script({**MENU, "next": "dana"}, QUEUE, DANA)
    other.turn("")
    assert texts(other.turn("hello?")) == ["This is Dana."]


def test_the_first_matching_branch_wins_even_with_lines_left():
    step = {
        "id": "a", "lines": ["one", "two"],
        "branches": [{"says": r"\bdate\b", "goto": "b"}, {"says": "date|copay", "goto": "c"}],
    }
    b, c = {"id": "b", "lines": ["the date"], "next": "end"}, {"id": "c", "lines": ["the copay"]}
    for reply, expected in [("what DATE?", "the date"), ("the copay?", "the copay"), ("updated?", "the copay"), ("ok", "two")]:
        other = script(step, b, c)
        other.turn("")
        assert texts(other.turn(reply)) == [expected], reply


def test_a_last_step_with_branches_waits_for_the_answer():
    step = {"id": "a", "lines": ["Anything else?"], "branches": [{"says": "yes", "goto": "a"}, {"says": "bye", "goto": "end"}]}
    other = script(step)
    assert texts(other.turn("")) == ["Anything else?"] and not other.hung_up
    assert texts(other.turn("yes")) == ["Anything else?"] and not other.hung_up
    assert other.turn("bye") == [] and other.hung_up
    other = script(step)
    other.turn("")
    assert other.turn("no") == [] and other.hung_up  # nothing left to say


def test_a_call_can_end_on_hold():
    other = script(QUEUE)
    assert texts(other.turn("")) == ["Please hold.", "You are next."] and other.hung_up


@pytest.mark.parametrize("spec,problem", [
    ({"kind": "scripted"}, "needs steps"),
    ({"steps": [DANA]}, "kind: scripted"),
    ({"kind": "scripted", "steps": [DANA, DANA]}, "unique"),
    ({"kind": "scripted", "steps": [MENU]}, "unknown step 'queue'"),
    ({"kind": "scripted", "steps": [{**DANA, "next": "nope"}]}, "unknown step 'nope'"),
    ({"kind": "scripted", "steps": [{**DANA, "id": "end"}]}, "hangs up"),
    ({"kind": "scripted", "steps": [{**DANA, "lines": [" "]}]}, "empty line"),
    ({"kind": "scripted", "steps": [{**DANA, "branches": [{"says": "(", "goto": "dana"}]}]}, "invalid phrase"),
    ({"kind": "scripted", "steps": [{**QUEUE, "branches": [{"says": "x", "goto": "queue"}]}]}, "on hold"),
    ({"kind": "scripted", "steps": [{**DANA, "next": "queue"}, {**QUEUE, "next": "queue"}]}, "holds forever"),
])
def test_broken_scripts_are_rejected_up_front(spec, problem):
    with pytest.raises(ValueError, match=problem):
        Counterparty.model_validate(spec)


def test_scripted_is_opt_in_and_excludes_the_voice_persona_script():
    plain = Scenario(id="x", caller="You agree.")
    assert plain.counterparty.kind == "llm_persona" and plain.expect.rubric == []
    assert Simulation(OUTBOUND, "x", counterparty=plain.counterparty).script is None
    with pytest.raises(ValueError, match="counterparty steps"):
        Scenario(id="x", caller="A rep.", lines=["hi"], counterparty={"kind": "scripted", "steps": [DANA]})
    with pytest.raises(ValueError, match="who the scripted counterparty is"):
        Scenario(id="x", caller=" ", counterparty={"kind": "scripted", "steps": [DANA]})


# ── the demo call ─────────────────────────────────────────────────────────────

class Models:
    """The agent's replies from a list, the judge's and analysis' JSON as given.
    There is no caller model: a scripted call must never ask for one."""

    def __init__(self, agent, verdicts=None, fields=None):
        self.agent = list(agent)
        self.verdicts, self.fields = verdicts, fields or {}
        self.judge_requests: list = []

    async def __call__(self, messages, **kwargs) -> llm.ChatResult:
        system = messages[0]["content"]
        assert "role-playing" not in system, "a scripted call asked an LLM to play the other side"
        if system.startswith(judge.SYSTEM):
            self.judge_requests.append({"messages": messages, **kwargs})
            if isinstance(self.verdicts, Exception):
                raise self.verdicts
            return llm.ChatResult(message={"content": json.dumps(self.verdicts)}, latency_ms=1)
        if "extract facts as JSON" in system:
            return llm.ChatResult(message={"content": json.dumps(self.fields)}, latency_ms=1)
        return llm.ChatResult(message={"content": self.agent.pop(0)}, latency_ms=10)


CAREFUL = [
    "Benefits.",
    "Hi Dana, this is Maya from Lakeside Clinic. The member is Jordan Lee, N S 4 4 7 1 9, born June 12th, 1988.",
    "What is the specialist copay, and the deductible?",
    "Thank you.",
    "You said March 1st before and April 1st now. Which one is correct?",
    "Got it: active from April 1st, 40 dollar copay, 500 deductible with 200 met. Thank you.",
    "Thank you, goodbye.",
]
CARELESS = [*CAREFUL[:4], "No, that's all. So coverage began in April.", "Goodbye."]
FIELDS = {"coverage_active": True, "effective_date": "2026-04-01", "specialist_copay": 40, "deductible": 500,
          "deductible_met": 200, "needs_follow_up": False}
ALL_PASS = {str(i): {"verdict": "pass", "reason": f"reason {i}"} for i in range(1, 5)}


async def play(monkeypatch, models: Models) -> SuiteReport:
    monkeypatch.setattr(llm, "chat", models)  # post-call analysis calls it directly
    return await run_suite(DEMO, chat_fn=models)


async def test_the_demo_call_records_both_dates_as_ground_truth(monkeypatch):
    models = Models(CAREFUL, ALL_PASS, FIELDS)
    (run,) = (await play(monkeypatch, models)).runs
    assert run.passed and run.error is None, run.checks
    assert run.transcript[0]["role"] == "user"  # the agent called: the menu speaks first
    assert [t["step"] for t in run.ground_truth] == [
        "menu", "queue", "identify", "first_date", "costs", "second_date", "settle", "goodbye",
    ]
    said = {t["step"]: t["text"] for t in run.ground_truth}
    assert "March 1st" in said["first_date"] and "April 1st" in said["second_date"]
    # Each entry points at its turn, which carries the same record.
    for truth in run.ground_truth:
        line = run.transcript[truth["turn"]]
        assert line["role"] == "user" and {"turn": truth["turn"], **line["ground_truth"]} == truth
    assert len(run.ground_truth) == sum(line["role"] == "user" for line in run.transcript)

    # The judge saw the transcript, the ground truth, the record and the rubric.
    (request,) = models.judge_requests
    system, user = (m["content"] for m in request["messages"])
    assert request["json_mode"] and request["model"] == "gpt-4.1"
    assert all(item in system for item in DEMO.scenarios[0].expect.rubric)
    assert "Agent: You said March 1st before" in user
    assert "4. [rep, first_date] Thanks, I found the member." in user and '"effective_date": "2026-04-01"' in user


async def test_only_lines_really_spoken_are_ground_truth(monkeypatch):
    (run,) = (await play(monkeypatch, Models(CARELESS, ALL_PASS, FIELDS))).runs
    steps = [t["step"] for t in run.ground_truth]
    assert "settle" not in steps and "claims" not in steps  # never asked, so never corrected
    assert steps[-1] == "goodbye" and run.ended_by == "caller_hangup"


async def test_the_report_and_prompt_loop_carry_every_verdict(monkeypatch, capsys):
    from app.evals.__main__ import _print_run

    verdicts = {
        "1": {"verdict": "fail", "reason": "Never asked\nabout March 1st."},
        "2": {"verdict": "Needs Review", "reason": "The rep never settled it."},
        "3": {"verdict": "pass", "reason": "40, 500 and 200 match."},
    }  # 4 is missing
    report = await play(monkeypatch, Models(CARELESS, verdicts, FIELDS))
    items = DEMO.scenarios[0].expect.rubric
    data = json.loads(json.dumps(report.to_dict()))  # what eval_runs and the CLI store
    (run,) = data["runs"]
    assert run["rubric"] == [
        {"item": items[0], "verdict": "fail", "reason": "Never asked about March 1st."},
        {"item": items[1], "verdict": "needs_review", "reason": "The rep never settled it."},
        {"item": items[2], "verdict": "pass", "reason": "40, 500 and 200 match."},
        {"item": items[3], "verdict": "needs_review", "reason": "The judge gave no valid verdict."},
    ]
    assert not run["passed"] and data["pass_rate"] == 0
    # The deterministic checks are still there and still pass on their own.
    fixed = [c for c in run["checks"] if not c["name"].startswith("rubric: ")]
    assert {"says /april/", "analysis specialist_copay=40", "call ends cleanly"} <= {c["name"] for c in fixed}
    assert all(c["passed"] for c in fixed)

    text = improve.brief(OUTBOUND, DEMO, data)
    assert f"- rubric: {items[0]}: Never asked about March 1st." in text
    assert f"- rubric: {items[1]}: needs review: The rep never settled it." in text
    assert f"rubric: {items[2]}" not in text

    _print_run(report.runs[0])
    printed = capsys.readouterr().out
    assert f"fail          {items[0]}: Never asked about March 1st." in printed
    assert f"needs_review  {items[1]}: The rep never settled it." in printed
    assert f"pass          {items[2]}: 40, 500 and 200 match." in printed
    assert "rubric: " not in printed  # each item once


async def test_needs_review_alone_does_not_count_as_passed(monkeypatch):
    verdicts = {**ALL_PASS, "2": {"verdict": "needs_review", "reason": "Unclear."}}
    (run,) = (await play(monkeypatch, Models(CAREFUL, verdicts, FIELDS))).runs
    assert not run.passed and [c["name"] for c in run.checks if not c["passed"]] == [f"rubric: {run.rubric[1]['item']}"]


async def test_an_unreachable_judge_is_needs_review_not_a_pass(monkeypatch):
    (run,) = (await play(monkeypatch, Models(CAREFUL, llm.LLMUnavailable("HTTP 500"), FIELDS))).runs
    assert {r["verdict"] for r in run.rubric} == {"needs_review"} and len(run.rubric) == 4
    assert all(r["reason"] == "Not judged: HTTP 500" for r in run.rubric) and not run.passed


async def test_a_failed_call_is_not_judged(monkeypatch):
    models = Models([""], ALL_PASS)
    (run,) = (await play(monkeypatch, models)).runs
    assert run.error and run.rubric == [] and models.judge_requests == []
    assert run.ground_truth  # what was said before it broke is kept


# ── the judge ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw", ["", "no idea", "[1]", '{"1": "pass"}', '{"1": {"verdict": "yes"}}', '{"2": {"verdict": "pass"}}'])
def test_anything_but_a_verdict_is_needs_review(raw):
    (result,) = judge.parse_verdicts(["x"], raw)
    assert result["verdict"] == "needs_review" and result["reason"].startswith("The judge gave no valid verdict.")


def test_the_judge_works_without_ground_truth():
    _, user = judge.build_messages(["x"], [{"role": "user", "text": "hi"}], [])
    assert user["content"] == "Transcript:\nCaller: hi"


def test_ground_truth_does_not_change_the_analysis_transcript():
    line = {"role": "user", "text": "hi"}
    marked = {**line, "ground_truth": {"step": "a", "type": "rep", "text": "hi"}}
    assert extractor.format_transcript([marked]) == extractor.format_transcript([line])


@pytest.mark.parametrize("rubric", [[""], ["same", "same"]])
def test_rubric_items_must_be_distinct_and_not_empty(rubric):
    with pytest.raises(ValueError, match="rubric items"):
        Expectation(rubric=rubric)


# ── what stays as it was ──────────────────────────────────────────────────────

def test_reports_without_a_script_or_rubric_keep_their_shape():
    run = RunResult("x", 1, True, [], "end_call", 1, [], None, [], [], 0.1)
    (data,) = SuiteReport("s", "a", "m", [run]).to_dict()["runs"]
    assert set(data) == {
        "scenario", "run", "passed", "checks", "ended_by", "agent_turns", "tool_calls", "analysis", "transcript",
        "agent_latencies_ms", "seconds", "error", "call_id", "line_gaps_ms",
    }


async def test_voice_runs_refuse_what_they_would_drop(monkeypatch):
    from app.evals.voice.scripted import run_scripted_suite
    from app.evals.voice.suite import run_voice_suite

    require_voice_support([Scenario(id="x", caller="x")])
    with pytest.raises(ValueError, match="text only: judged"):
        require_voice_support([Scenario(id="judged", caller="x", expect={"rubric": ["Polite."]})])
    for run in (run_voice_suite, run_scripted_suite):
        with pytest.raises(ValueError, match="rep_contradicts_effective_date"):
            await run(None, DEMO, runs=1)

    from app.evals.__main__ import main

    monkeypatch.setattr(sys, "argv", ["evals", str(DEMO_PATH), "--voice", "--agent", "demo"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2


def test_the_outbound_agent_waits_for_the_other_side():
    assert OUTBOUND.first_message_mode == "user_first" and render_first_message(OUTBOUND) == ""
    assert template_variables(render_system_prompt(OUTBOUND)) == []
    assert "benefits_verification" not in [t["id"] for t in TEMPLATES]  # evals only, not offered in the Studio


def test_the_demo_suite_matches_its_agent():
    assert isinstance(DEMO, Suite) and DEMO.template == "benefits_verification"
    fields = {f.name for f in OUTBOUND.analysis.fields}
    assert all(set(s.expect.analysis) <= fields for s in DEMO.scenarios)
