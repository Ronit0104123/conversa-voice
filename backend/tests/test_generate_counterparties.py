import json
import re
import subprocess
import sys

import pytest
import yaml

from app import llm
from app.evals import generate_counterparties as gen
from app.evals import scenarios
from app.evals.runner import run_suite
from app.evals.scenarios import load_fixture, parse_suite

BRIEF = "a dental insurer's line; the agent verifies benefits"
SHIPPED = sorted(scenarios.FIXTURES.glob("*.yaml"))

FIRST, OTHER = "Coverage began on March 1st, 2026.", "So, active since April 1st, 2026."
REFUSAL, BYE = "I can't give out the deductible: that's policy.", "I have to go, goodbye."


def reply_for(errors: list) -> dict:
    """What a well-behaved model answers for these errors."""
    held = "changed_after_hold" in errors
    evidence = {
        "contradicted_date": [FIRST, OTHER], "refused_field": [REFUSAL],
        "changed_after_hold": ["The copay is 40 dollars.", "The copay is 60 dollars."], "early_hangup": [BYE],
    }
    steps = [
        {"id": "menu", "type": "ivr_menu", "lines": ["For claims, say claims. For benefits, say benefits."],
         "branches": [{"says": "benefits", "goto": "queue"}]},
        {"id": "queue", "type": "hold", "lines": ["Please hold."]},
        {"id": "rep", "type": "rep", "lines": [FIRST, "The copay is 40 dollars.", REFUSAL, OTHER]},
    ]
    if held:
        steps += [{"id": "queue_again", "type": "hold", "lines": ["One moment."]},
                  {"id": "rep_again", "type": "rep", "lines": ["The copay is 60 dollars."]}]
    steps[-1]["lines"].append(BYE)
    return {"steps": steps, "evidence": {e: evidence[e] for e in errors}}


class Writer:
    """The generator's model. Reads which errors were asked for off the prompt."""

    def __init__(self, *first_replies: str) -> None:
        self.first, self.requests = list(first_replies), []

    async def __call__(self, messages, **kwargs) -> llm.ChatResult:
        self.requests.append(messages)
        if self.first:
            return llm.ChatResult(message={"content": self.first.pop(0)}, latency_ms=1)
        errors = [e for e in gen.ERRORS if f"- {e}: " in messages[0]["content"]]
        return llm.ChatResult(message={"content": json.dumps(reply_for(errors))}, latency_ms=1)


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(scenarios, "FIXTURES", tmp_path / "counterparties")
    return scenarios.FIXTURES


def suite_for(name: str):
    return parse_suite(f"""suite: s
template: benefits_verification
scenarios:
  - id: x
    caller: An insurer.
    counterparty: {{fixture: {name}}}
""")


# ── generating ────────────────────────────────────────────────────────────────

async def test_fifty_fixtures_load_through_the_suite_loader(folder):
    rows, problems = await gen.generate(50, BRIEF, chat_fn=Writer())
    files = sorted(folder.glob("*.yaml"))
    assert problems == [] and len(rows) == len(files) == 50
    seen = set()
    for path, (name, errors, steps) in zip(files, rows):
        other = suite_for(path.stem).scenarios[0].counterparty
        assert path.name == name and other.kind == "scripted" and len(other.steps) == steps
        assert ", ".join(other.errors) == ("" if errors == "none" else errors)
        assert [s.type for s in other.steps[:3]] == ["ivr_menu", "hold", "rep"]
        assert name == f"{name[:3]}-{'-'.join(other.errors) or 'clean'}.yaml"
        seen |= set(other.errors) or {"clean"}
    assert seen == {*gen.ERRORS, "clean"}


async def test_a_file_is_plain_yaml_with_the_lines_behind_its_label(folder):
    await gen.generate(1, "an insurer's\nline", chat_fn=Writer())
    text = (folder / "001-contradicted_date.yaml").read_text()
    assert text.startswith("# Generated for: an insurer's line\n")
    assert f'# contradicted_date: "{FIRST}"  →  "{OTHER}"' in text
    assert "kind: scripted\nerrors:\n- contradicted_date\nsteps:\n- id: menu\n  type: ivr_menu\n  lines:\n" in text
    assert "next:" not in text and "!!" not in text
    data = yaml.safe_load(text)
    assert data["steps"][2]["lines"] == [FIRST, "The copay is 40 dollars.", REFUSAL, OTHER, BYE]


async def test_existing_files_are_never_overwritten(folder):
    await gen.generate(2, BRIEF, chat_fn=Writer())
    edited = folder / "002-refused_field.yaml"
    edited.write_text("# mine\n" + edited.read_text())
    rows, _ = await gen.generate(1, BRIEF, chat_fn=Writer())
    assert rows[0][0] == "003-contradicted_date.yaml" and edited.read_text().startswith("# mine\n")


async def test_a_bad_script_is_sent_back_with_the_reason(folder):
    writer = Writer("not json", json.dumps({**reply_for(["contradicted_date"]), "evidence": {}}))
    rows, problems = await gen.generate(1, BRIEF, chat_fn=writer)
    assert len(rows) == 1 and problems == [] and len(writer.requests) == 3
    assert "evidence for contradicted_date must be 2 full rep line(s)" in writer.requests[2][-1]["content"]


async def test_a_script_that_never_works_is_reported_not_written(folder):
    rows, problems = await gen.generate(1, BRIEF, chat_fn=Writer(*["{}"] * gen.ATTEMPTS))
    assert rows == [] and list(folder.glob("*")) == []
    assert problems[0].startswith("script 001 (contradicted_date): ")


def _changed(errors, change) -> str:
    data = reply_for(errors)
    change(data)
    return json.dumps(data)


@pytest.mark.parametrize("errors,change,problem", [
    ([], lambda d: d["steps"].pop(1), "unknown step"),
    ([], lambda d: d["steps"][1].update(type="rep"), "step types must be exactly"),
    ([], lambda d: d["steps"][0].pop("branches"), "menu needs a branch"),
    ([], lambda d: d["steps"][2].update(next="end"), "no step may have next"),
    (["contradicted_date"], lambda d: d["evidence"]["contradicted_date"].reverse(), "in the order"),
    (["refused_field"], lambda d: d["evidence"].update(refused_field=["I refuse."]), "copied exactly"),
    (["changed_after_hold"], lambda d: d["evidence"].update(changed_after_hold=[FIRST, OTHER]), "after it"),
    (["early_hangup"], lambda d: d["evidence"].update(early_hangup=[FIRST]), "last line"),
])
def test_labels_must_be_backed_by_the_script(errors, change, problem):
    gen.check_script(json.dumps(reply_for(errors)), errors)
    with pytest.raises(gen.ScriptProblem, match=problem):
        gen.check_script(_changed(errors, change), errors)


def test_the_command_ends_with_a_summary_table(folder, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["generate_counterparties", "3", BRIEF])
    with pytest.raises(SystemExit) as exc:  # no key in tests: stops before writing anything
        gen.main()
    assert exc.value.code == 2 and not folder.exists()

    monkeypatch.setattr(llm, "endpoint", lambda: ("", {}))
    generate = gen.generate
    monkeypatch.setattr(gen, "generate", lambda *a, **kw: generate(*a, chat_fn=Writer(), **kw))
    capsys.readouterr()
    assert gen.main() == 0
    out = capsys.readouterr().out.splitlines()
    assert re.split(r"\s{2,}", out[0]) == ["file", "error types", "steps"]
    assert [re.split(r"\s{2,}", line) for line in out[2:5]] == [
        ["001-contradicted_date.yaml", "contradicted_date", "3"],
        ["002-refused_field.yaml", "refused_field", "3"],
        ["003-changed_after_hold.yaml", "changed_after_hold", "5"],
    ]


# ── loading and replaying ─────────────────────────────────────────────────────

@pytest.mark.parametrize("path", SHIPPED, ids=lambda p: p.stem)
def test_the_fixtures_in_the_repo_load(path):
    assert load_fixture(path.stem).steps


async def test_an_unknown_step_type_is_a_clear_error(folder):
    await gen.generate(1, BRIEF, chat_fn=Writer())
    path = folder / "001-contradicted_date.yaml"
    path.write_text(path.read_text().replace("type: hold", "type: voicemail"))
    with pytest.raises(ValueError) as exc:
        suite_for(path.stem)
    assert "001-contradicted_date.yaml: steps.1.type: Input should be 'ivr_menu', 'hold' or 'rep' (got 'voicemail')" in str(exc.value)


@pytest.mark.parametrize("name,text,problem", [
    ("../cod_confirmation", None, "invalid fixture name"),
    ("missing", None, "no counterparty fixture missing.yaml"),
    ("broken", "steps: [", "broken.yaml isn't valid YAML"),
    ("persona", "kind: llm_persona", "kind: scripted"),
    ("loop", "kind: scripted\nfixture: loop", "its own steps"),
])
def test_bad_fixture_files_are_rejected(folder, name, text, problem):
    folder.mkdir()
    if text:
        (folder / f"{name}.yaml").write_text(text)
    with pytest.raises(ValueError, match=re.escape(problem)):
        suite_for(name)


def test_a_fixture_is_the_whole_script(folder):
    with pytest.raises(ValueError, match="set nothing else next to it"):
        scenarios.Counterparty.model_validate({"fixture": "x", "steps": []})


async def test_two_runs_of_one_file_hear_the_same_turns(folder):
    await gen.generate(3, BRIEF, chat_fn=Writer())
    suite, spoken = suite_for("003-changed_after_hold"), []
    for words in ("Hello, and the date?", "Okay."):  # the agent words its replies differently each time
        async def agent(messages, **kwargs):
            assert "role-playing" not in messages[0]["content"]
            menu = messages[-1]["content"].startswith("For claims")
            return llm.ChatResult(message={"content": f"Benefits. {words}" if menu else words}, latency_ms=1)

        (run,) = (await run_suite(suite, chat_fn=agent)).runs
        assert run.error is None and run.ended_by == "caller_hangup"
        spoken.append(run.ground_truth)
    assert [t["text"] for t in spoken[0]] == [line for s in load_fixture("003-changed_after_hold").steps for line in s.lines]
    assert spoken[0] == spoken[1]


def test_nothing_that_runs_or_scores_evals_loads_the_generator():
    code = (
        "import sys, app.evals.__main__, app.evals.runner, app.evals.improve, app.api.evals, "
        "app.evals.voice.suite, app.evals.voice.scripted, app.server\n"
        "assert 'app.evals.generate_counterparties' not in sys.modules"
    )
    subprocess.run([sys.executable, "-c", code], check=True, capture_output=True, cwd=scenarios.TEMPLATE_SUITES.parent)
    # Not lazily inside a function either.
    app = scenarios.TEMPLATE_SUITES.parent / "app"
    importing = [p.name for p in app.rglob("*.py") if re.search(r"import.*generate_counterparties|generate_counterparties import", p.read_text())]
    assert importing == []
