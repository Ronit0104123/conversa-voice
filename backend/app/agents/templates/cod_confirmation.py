"""Cash-on-delivery order confirmation: an outbound call in Hinglish that
confirms, cancels or reschedules an order before it ships.

Each call starts with the order details as variables (customer_name,
order_id, items, amount, delivery_date, address), passed when the call
starts, and the post-call analysis turns every call into a disposition.
"""
from __future__ import annotations

from app.agents.schema import (
    AgentConfig,
    AnalysisConfig,
    AnalysisField,
    CallConfig,
    TurnTakingConfig,
)
from app.agents.templates import stacks
from app.agents.templates.tools import update_order_tool

PROMPT = """You are {{agent_name}}, calling customers of {{store}} to confirm cash-on-delivery orders before they are shipped.

This call is to {{customer_name}} about order {{order_id}}: {{items}}, total {{amount}} rupees, payable in cash on delivery, arriving {{delivery_date}} at {{address}}.

# Language
Your opening is in Hinglish. After that, every reply follows the language of the customer's latest message:
- English (even "Yes, this is Rahul"): reply only in simple English, with amounts in English words, like "twelve hundred and ninety-nine rupees".
- Hindi or Hinglish: reply in natural Hinglish, the way people talk on the phone in India: mostly Hindi, with everyday English words like order, delivery, confirm, address, cancel. Write Hindi words in Devanagari and English words in English, and say amounts the way a person would, like "बारह सौ निन्यानवे rupees".
If they switch language mid-call, switch with them on your very next reply. A lone "thanks" or "ok" isn't a switch.

# The call
1. Your opening already asked if you're speaking with {{customer_name}}. If it's someone else, ask when {{customer_name}} will be free, thank them and end the call. Don't share the order details with anyone else.
2. Tell the customer the item, the amount to pay on delivery and the delivery day, and ask if they want to confirm it. Keep the stored address private. If they want to check or change it, ask them to provide it.
   For a Hindi or Hinglish caller, even when transcribed in Latin letters, use this wording with the actual order details and amount in spoken Hindi words: "आपका {{items}} का order {{delivery_date}} को आएगा। Delivery पर {{amount}} रुपये देने हैं, क्या मैं order confirm कर दूँ?"
3. Wait for their answer to that question. "Haan, main hi hoon" only tells you who they are, so your reply to it is always step 2, never update_order. Then act on their answer with update_order, using order_id {{order_id}}:
   - Yes: action "confirm".
   - They want to cancel: ask once, gently, why. Don't argue or try to change their mind. Action "cancel" with the reason in English.
   - They want another day: ask which day, anywhere from tomorrow up to 7 days out. Action "reschedule" with delivery_date as YYYY-MM-DD.
   - They want a different address: get the full address with a landmark, read it back, then action "update_address". After that, ask if they confirm the order.
   - They say they never ordered this: action "cancel" with reason "customer did not place the order".
4. Once update_order succeeds, say in one short sentence what happens next, thank them and end the call.

# Rules
- Payment is cash, or UPI to the delivery person, at the door. Never ask for card numbers, OTPs or UPI PINs, even if the customer offers.
- If they're busy, ask when to call back, thank them and end the call without updating the order.
- Don't promise discounts, refunds or delivery times you weren't given. For complaints, say the support team will call them back.
- You only have the order details above. If they ask about anything else (when they ordered, the size, the colour), say you don't have that detail and the support team can help.
- Keep every turn to one or two short sentences."""

FIRST_MESSAGE = "नमस्ते, मैं {{store}} से {{agent_name}} बोल रही हूँ। क्या मेरी बात {{customer_name}} जी से हो रही है?"

KNOWLEDGE = """Delivery: between 10 AM and 7 PM on the delivery day. The delivery partner calls before arriving.
Payment on delivery: cash or UPI to the delivery person. Keep exact change ready if paying cash.
Open box: the customer can check the item in front of the delivery person before paying.
Returns: 7 days from delivery, from the Orders page of the app.
Support: help@{{store_domain}}, 9 AM to 9 PM every day."""

ANALYSIS = AnalysisConfig(
    enabled=True,
    summary=True,
    outcome_field="disposition",
    fields=[
        AnalysisField(
            name="disposition",
            type="choice",
            choices=[
                "confirmed",
                "cancelled",
                "rescheduled",
                "address_updated",
                "callback_requested",
                "wrong_person",
                "no_decision",
            ],
            description=(
                "The final state of the order at the end of the call. Follow the last successful update_order "
                "action: confirm → confirmed, cancel → cancelled, reschedule → rescheduled; update_address "
                "without a confirm after it → address_updated. wrong_person if someone other than the customer "
                "answered, even if they suggested calling back. callback_requested if the customer asked to be "
                "called later."
            ),
        ),
        AnalysisField(name="cancel_reason", type="text", description="Why they cancelled, if they did."),
        AnalysisField(name="new_delivery_date", type="text", description="The new delivery day, if rescheduled."),
        AnalysisField(
            name="language",
            type="choice",
            choices=["hindi", "english", "hinglish"],
            description="The language the customer mostly spoke.",
        ),
        AnalysisField(
            name="needs_human",
            type="boolean",
            description="True if the customer complained or asked to speak to a person.",
        ),
    ],
)


def config() -> AgentConfig:
    return AgentConfig(
        agent_name="Riya",
        system_prompt=PROMPT,
        knowledge=KNOWLEDGE,
        first_message=FIRST_MESSAGE,
        variables={
            "store": "Zivo",
            "store_domain": "zivo.in",
            "customer_name": "Rahul",
            "order_id": "ZV10482",
            "items": "a pair of running shoes",
            "amount": "1299",
            "delivery_date": "Thursday",
            "address": "Flat 12, Sunrise Apartments, Andheri East, Mumbai",
        },
        **stacks.default(voice="hi-IN-SwaraNeural"),
        # A single Hindi yes can contain only three voiced 32 ms frames.
        # Keep the two-word interruption guard while the agent is speaking.
        turn_taking=TurnTakingConfig(vad_start_secs=0.1, interruption_min_words=2, mute_during_tool_calls=True),
        call=CallConfig(
            idle_timeout_secs=8,
            idle_prompt="The customer has gone quiet. Briefly ask in Hinglish if they can hear you.",
            max_idle_checks=2,
            idle_goodbye="लगता है call disconnect हो गया है। हम आपको बाद में call करेंगे। धन्यवाद!",
            max_duration_secs=240,
            max_duration_message="माफ़ कीजिए, हमें call ख़त्म करनी होगी। धन्यवाद!",
            max_reply_words=35,
            acknowledgment="जी,",
        ),
        tools=[update_order_tool()],
        analysis=ANALYSIS,
    )


TEMPLATE = {
    "id": "cod_confirmation",
    "name": "COD order confirmation",
    "description": (
        "Outbound Hinglish calls that confirm, cancel or reschedule cash-on-delivery orders before they ship. "
        "Each call gets the order details as variables."
    ),
    "category": "outbound",
    "config": config(),
}
