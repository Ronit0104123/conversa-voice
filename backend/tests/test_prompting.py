"""Prompt + first message rendering for one call."""
from datetime import datetime
from zoneinfo import ZoneInfo

from app.agents.prompting import (
    STAY_ON_TASK_RULES,
    VOICE_STYLE_RULES,
    call_variables,
    render_first_message,
    render_system_prompt,
)
from app.agents.schema import AgentConfig, WebhookTool

NOW = datetime(2026, 10, 12, 15, 5, tzinfo=ZoneInfo("Asia/Kolkata"))  # a Monday


def agent(**kw) -> AgentConfig:
    return AgentConfig.model_validate(kw)


def test_variables_precedence():
    cfg = agent(agent_name="Ava", variables={"name": "there", "agent_name": "Custom"})
    values = call_variables(cfg, {"name": "Ronit", "skip": None}, NOW)
    assert values["name"] == "Ronit"  # per-call override wins
    assert values["agent_name"] == "Custom"  # agent default beats the built-in
    assert values["today"] == "Monday, October 12, 2026" and values["now"] == "3:05 PM"
    assert "skip" not in values


def test_system_prompt_sections():
    cfg = agent(
        agent_name="Ava",
        system_prompt="You are {{agent_name}} helping {{name}}. Unknown {{missing}} stays.",
        knowledge="Open {{today}}.",
        tools=[WebhookTool(name="check_order", description="Look up an order", url="https://x.test")],
    )
    prompt = render_system_prompt(cfg, {"name": "Ronit"}, NOW)
    assert prompt.startswith("You are Ava helping Ronit. Unknown {{missing}} stays.")
    assert VOICE_STYLE_RULES in prompt and STAY_ON_TASK_RULES in prompt
    assert prompt.index(VOICE_STYLE_RULES) < prompt.index(STAY_ON_TASK_RULES) < prompt.index("# Date and time")
    assert "Monday October 12 = 2026-10-12 (today, आज)" in prompt and "2026-10-13 (tomorrow, कल)" in prompt and "2026-10-14 (day after tomorrow, परसों)" in prompt
    assert "Open Monday, October 12, 2026." in prompt
    assert "- check_order: Look up an order" in prompt and "- end_call:" in prompt


def test_minimal_prompt_without_rules_or_tools():
    cfg = agent(system_prompt="Hi.", voice_style_rules=False, stay_on_task=False)
    cfg.call.end_call_enabled = False
    prompt = render_system_prompt(cfg, None, NOW)
    assert VOICE_STYLE_RULES not in prompt and STAY_ON_TASK_RULES not in prompt and "# Tools" not in prompt and "# Reference" not in prompt
    disabled = agent(tools=[{"name": "t", "url": "https://x.test", "enabled": False}])
    disabled.call.end_call_enabled = False
    assert "# Tools" not in render_system_prompt(disabled, None, NOW)


def test_first_message():
    cfg = agent(agent_name="Ava", first_message="Hi {{name}}, this is {{agent_name}}.", variables={"name": "there"})
    assert render_first_message(cfg, None, NOW) == "Hi there, this is Ava."
    assert render_first_message(cfg, {"name": "Ronit"}, NOW) == "Hi Ronit, this is Ava."


def test_bad_timezone_falls_back_to_utc():
    cfg = agent(timezone="Not/AZone")
    assert "(Not/AZone)" in render_system_prompt(cfg, None, NOW)


def test_agents_follow_the_callers_language():
    assert "Reply in the language of the caller's latest message" in render_system_prompt(agent())


def test_persona_follows_the_voice():
    female = render_system_prompt(agent(tts={"voice": "hi-IN-AartiNeural"}))
    male = render_system_prompt(agent(tts={"voice": "hi-IN-ArjunNeural"}))
    assert "बोल रही हूँ" in female and "woman's voice" in female
    assert "बोल रहा हूँ" in male and "man's voice" in male
    assert "# Your voice" not in render_system_prompt(agent(tts={"voice": "someone-custom"}))


def test_order_prompt_and_greeting_keep_stored_address_out_of_speech():
    from app.agents.templates import get_template

    config = get_template("cod_confirmation")["config"].model_copy(
        update={"first_message": "Your order goes to {{address}}."}
    )
    override = {"address": "Private flat 24, Test Lane"}
    assert override["address"] not in render_system_prompt(config, override, NOW)
    assert override["address"] not in render_first_message(config, override, NOW)
    assert call_variables(config, override, NOW)["address"] == override["address"]


def test_order_prompt_waits_for_the_result_before_hanging_up():
    from app.agents.templates import demo_agent_config

    config = demo_agent_config()
    assert "Never combine end_call with update_order" in render_system_prompt(config)
    config.call.end_call_enabled = False
    assert "end_call" not in render_system_prompt(config)
    assert "update_order" not in render_system_prompt(agent())


def test_stock_order_calendar_has_one_future_date_per_weekday():
    from app.agents.templates import demo_agent_config

    friday = datetime(2026, 12, 18, 15, tzinfo=ZoneInfo("Asia/Kolkata"))
    prompt = render_system_prompt(demo_agent_config(), now=friday)
    assert "Saturday December 19 = 2026-12-19" in prompt
    assert "Friday December 25 = 2026-12-25" in prompt
    assert "2026-12-26" not in prompt
    assert "2026-12-26" in render_system_prompt(agent(), now=friday)
