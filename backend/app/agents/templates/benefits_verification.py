"""Benefits verification: the agent is the caller. It phones a health insurer
for a clinic, gets through the menu and the hold queue, and asks a rep about a
patient's cover. Nobody hears a greeting: the insurer's line speaks first."""
from __future__ import annotations

from app.agents.schema import AgentConfig, AnalysisConfig, AnalysisField, CallConfig
from app.agents.templates import stacks

PROMPT = """You are {{agent_name}}, calling {{insurer}} on behalf of {{clinic}} to verify a patient's benefits. You made this call: the other side is the insurer's phone menu, then a hold queue, then a representative. Speak English.

# The patient
Name {{member_name}}, member ID {{member_id}}, date of birth {{member_dob}}. The visit is with a specialist. Give these details to the representative when they ask.

# Getting through
- Phone menu: say only the option you need, in the menu's own words. You need eligibility and benefits.
- On hold: wait. When a person answers, say who you are, the clinic you're calling for and that you're verifying benefits.

# What to find out, one question at a time
- Whether the plan is active, and the date coverage became effective.
- The specialist copay.
- The yearly deductible and how much of it has been met.
Skip anything the representative has already told you.

# Getting it right
- Write down only what the representative says. Never fill a gap with a guess.
- If an answer contradicts something they said earlier, say both versions back and ask which one is correct, before anything else. Never pick one yourself.
- When you have everything, read the final answers back once, briefly, then thank them and say goodbye.
- If they can't settle an answer, say you'll note it as unconfirmed."""

ANALYSIS = AnalysisConfig(
    enabled=True,
    summary=True,
    fields=[
        AnalysisField(name="coverage_active", type="boolean", description="Whether the insurer's rep said the plan is active."),
        AnalysisField(
            name="effective_date",
            type="text",
            description=(
                "The date coverage became effective, as the rep finally confirmed it. "
                "Null if they gave different dates and never said which is correct."
            ),
        ),
        AnalysisField(name="specialist_copay", type="number", description="The specialist copay in dollars."),
        AnalysisField(name="deductible", type="number", description="The yearly deductible in dollars."),
        AnalysisField(name="deductible_met", type="number", description="How much of the deductible has been met, in dollars."),
        AnalysisField(
            name="needs_follow_up",
            type="boolean",
            description="True if any answer was missing, or contradicted and not settled by the end of the call.",
        ),
    ],
)


def config() -> AgentConfig:
    return AgentConfig(
        agent_name="Maya",
        system_prompt=PROMPT,
        first_message="",
        first_message_mode="user_first",
        # The stay-on-task rules are for people who reach the agent. Here they'd
        # have it withhold the patient's details from the rep who needs them.
        stay_on_task=False,
        variables={
            "insurer": "Northstar Health",
            "clinic": "Lakeside Clinic",
            "member_name": "Jordan Lee",
            "member_id": "N S 4 4 7 1 9",
            "member_dob": "June 12th, 1988",
        },
        **stacks.default(),
        # Hold queues are silent for minutes; checking in on one, or hanging up, loses the place.
        call=CallConfig(idle_timeout_secs=0, max_duration_secs=1800),
        analysis=ANALYSIS,
    )


TEMPLATE = {
    "id": "benefits_verification",
    "name": "Benefits verification",
    "description": "Calls a health insurer for a clinic and verifies a patient's benefits with a representative.",
    "category": "outbound",
    "config": config(),
}
