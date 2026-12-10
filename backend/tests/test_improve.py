import json

import pytest

from app import llm
from app.agents.templates import get_template
from app.evals.improve import ProposalError, brief, check_draft, compare, failed_calls, propose, rejudge, to_recheck, transcript_text
from app.evals.scenarios import parse_suite

COD = get_template("cod_confirmation")["config"]
SUITE = parse_suite(
    """suite: s
template: cod_confirmation
scenarios:
  - id: confirms
    caller: You are Rahul and you want the order.
  - id: cancels
    caller: You are Priya and you want to cancel.
    expect: {tools: [{name: update_order, arguments: {action: cancel}}]}
"""
)


def call(scenario, run, passed, checks=(), transcript=()):
    return {"scenario": scenario, "run": run, "passed": passed, "checks": list(checks), "transcript": list(transcript)}


REPORT = {
    "pass_rate": 0.5,
    "scenarios": {"confirms": {"passed": 2, "runs": 2}, "cancels": {"passed": 0, "runs": 2}},
    "runs": [
        call("confirms", 1, True),
        call("cancels", 1, False, [{"name": "calls update_order", "passed": False, "detail": "saw: no call"}],
             [{"role": "user", "text": "cancel kar do"}, {"role": "assistant", "text": "Theek hai."},
              {"role": "tool", "text": "end_call", "data": {"tool": "end_call", "ok": True, "arguments": {}}}]),
        call("cancels", 2, False, [{"name": "calls update_order", "passed": False, "detail": "saw: no call"}]),
        call("confirms", 2, True),
    ],
}


def test_failed_calls_cover_each_failing_scenario_first():
    report = {"runs": [call("a", 1, False), call("a", 2, False), call("b", 1, False), call("c", 1, True)]}
    assert [(r["scenario"], r["run"]) for r in failed_calls(report)] == [("a", 1), ("b", 1), ("a", 2)]


def test_the_brief_has_the_prompt_failures_and_what_passes():
    text = brief(COD, SUITE, REPORT)
    assert f"<<<\n{COD.system_prompt}\n>>>" in text
    assert "You are Priya and you want to cancel." in text and "- calls update_order: saw: no call" in text
    assert '"action": "cancel"' in text
    assert "Caller: cancel kar do\nAgent: Theek hai.\n[tool] end_call({}) ok" in text
    assert "# Scenarios it passes (keep them passing)\n- You are Rahul and you want the order." in text
    assert "- update_order:" in text  # the tools, so the draft can refer to them


def test_long_transcripts_are_cut():
    assert transcript_text([{"role": "user", "text": "x" * 5000}]).endswith("…")


def test_drafts_must_change_the_prompt_and_keep_its_placeholders():
    old = "Hi {{name}}, order {{order_id}}."
    with pytest.raises(ProposalError, match="no prompt"):
        check_draft(old, {"system_prompt": " "})
    with pytest.raises(ProposalError, match="No prompt change"):
        check_draft(old, {"system_prompt": old, "diagnosis": "The test is wrong."})
    with pytest.raises(ProposalError, match=r"\{\{order_id\}\}"):
        check_draft(old, {"system_prompt": "Hi {{name}}."})
    p = check_draft(old, {"system_prompt": old + " Be brief.", "diagnosis": "Too long.", "changes": ["Be brief", ""]})
    assert p.system_prompt.endswith("Be brief.") and p.changes == ["Be brief"]


async def test_propose_asks_for_json_with_the_configured_model():
    seen = {}

    async def model(messages, **kwargs):
        seen.update(kwargs, messages=messages)
        return llm.ChatResult(message={"content": json.dumps({"diagnosis": "d", "changes": [], "system_prompt": COD.system_prompt + "\nX"})}, latency_ms=1)

    proposal = await propose(COD, SUITE, REPORT, chat_fn=model)
    assert proposal.system_prompt.endswith("\nX") and seen["json_mode"] and seen["model"] == "gpt-4.1"
    assert seen["messages"][0]["content"].startswith("You improve the system prompt")

    async def prose(messages, **kwargs):
        return llm.ChatResult(message={"content": "Sure! Here is a better prompt"}, latency_ms=1)

    with pytest.raises(ProposalError, match="JSON"):
        await propose(COD, SUITE, REPORT, chat_fn=prose)
    with pytest.raises(ProposalError, match="Nothing failed"):
        await propose(COD, SUITE, {"runs": [call("a", 1, True)]}, chat_fn=model)


def test_the_gate():
    def report(**rates):
        return {"pass_rate": None, "scenarios": {k: {"passed": p, "runs": 2} for k, p in rates.items()}}

    assert compare(report(a=2, b=0), report(a=2, b=1))["verdict"] == "better"
    assert compare(report(a=2, b=0), report(a=2, b=0))["verdict"] == "same"
    worse = compare(report(a=2, b=0), report(a=1, b=2))  # more passes overall, but a got worse
    assert worse["verdict"] == "worse" and worse["worse"] == ["a"]
    new = compare(report(a=2), report(a=2, c=1))  # a scenario added since the baseline
    assert new["verdict"] == "better" and {"scenario": "c", "before": None, "after": 0.5} in new["scenarios"]


def test_a_dip_must_happen_again_to_count():
    def report(**rates):
        return {"pass_rate": None, "scenarios": {k: {"passed": p, "runs": 2} for k, p in rates.items()}}

    dipped = compare(report(a=2, b=0, c=0), report(a=1, b=2, c=2))  # a dipped, the rest got much better
    assert dipped["verdict"] == "worse" and to_recheck(dipped) == ["a"]
    traded = compare(report(a=2, b=0), report(a=0, b=2))  # no gain overall: nothing to give the benefit of the doubt
    assert to_recheck(traded) == []
    assert to_recheck(compare(report(a=0), report(a=2))) == []

    chance = rejudge(dipped, report(a=1), report(a=2))  # run again, the draft did as well
    assert chance["verdict"] == "better" and chance["worse"] == []
    assert chance["rechecked"] == {"a": {"before": 0.5, "after": 1.0}} and chance["scenarios"] == dipped["scenarios"]
    real = rejudge(dipped, report(a=2), report(a=1))
    assert real["verdict"] == "worse" and real["worse"] == ["a"]
    assert rejudge(dipped, report(a=2), report())["verdict"] == "worse"  # no result again is no evidence
