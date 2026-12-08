import pytest

from app.agents.prompting import render_first_message, render_system_prompt
from app.agents.schema import template_variables
from app.agents.templates import TEMPLATES, demo_agent_config, get_template


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda t: t["id"])
def test_every_placeholder_has_a_value(template):
    config = template["config"]
    rendered = render_system_prompt(config) + render_first_message(config)
    assert template_variables(rendered) == [], f"unfilled in {template['id']}"


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda t: t["id"])
def test_tools_point_at_demo_endpoints(template):
    for tool in template["config"].tools:
        assert tool.url.endswith(f"/api/demo-tools/{tool.name}")


def test_template_ids_are_unique_and_copies_are_private():
    ids = [t["id"] for t in TEMPLATES]
    assert len(ids) == len(set(ids))
    copy = get_template("cod_confirmation")
    copy["config"].variables["store"] = "Changed"
    assert get_template("cod_confirmation")["config"].variables["store"] == "Zivo"
    assert get_template("missing") is None


def test_cod_template():
    config = get_template("cod_confirmation")["config"]
    assert [t.name for t in config.tools] == ["update_order"]
    assert config.stt.provider == "sarvam" and config.stt.mode == "codemix" and config.tts.language == "hi-IN"
    assert config.analysis.enabled and config.analysis.outcome_field == "disposition"
    assert {"customer_name", "order_id", "items", "amount", "delivery_date", "address"} <= set(config.variables)
    first = render_first_message(config, {"customer_name": "Meena"})
    assert "Meena जी" in first and "Zivo" in first


def test_lead_qualification_template():
    config = get_template("lead_qualification")["config"]
    assert [t.name for t in config.tools] == ["check_availability", "book_appointment", "save_lead"]
    assert config.analysis.outcome_field == "next_step"
    save_lead = config.tools[2].parameters["properties"]
    assert save_lead["interest"]["enum"] == ["hot", "warm", "cold"]


def test_demo_agent_unchanged():
    config = demo_agent_config()
    assert config.agent_name == "Ava" and [t.name for t in config.tools] == ["check_availability", "book_appointment"]
