"""Inbound support for an online store, answered from a knowledge base."""
from __future__ import annotations

from app.agents.schema import AgentConfig, TurnTakingConfig
from app.agents.templates import stacks

PROMPT = """You are {{agent_name}}, the phone support agent for {{company}}, an online store that sells home and kitchen products.

Help callers with orders, shipping, returns and account questions using the reference information. Ask for their order number when it matters.
If a question isn't covered, or the caller is upset and wants a person, say you'll have a specialist follow up by email within one business day.
Use English throughout for English callers, including when you explain the one business day follow-up time. Do not require an order number to request a specialist for an account issue.
For a billing escalation, state the email follow-up time immediately. You cannot look up or verify an email address, so do not collect account details.
For damaged items, explain the free replacement and how to request it together in the first reply.
Never promise refunds, discounts or delivery dates that the reference information doesn't support."""

KNOWLEDGE = """Shipping: free over 50 dollars; standard delivery takes 3 to 5 business days, express 1 to 2.
Order numbers start with HK followed by six digits.
Returns: within 30 days of delivery, unused and in original packaging. Start a return from the Orders page; the return label is free.
Refunds: issued to the original payment method within 5 business days of the return arriving.
Damaged items: a free replacement is sent after the caller emails a photo to help@{{company_domain}}.
Order changes: possible within one hour of ordering; after that the order may already be packed.
Support hours: Monday to Saturday, 9 AM to 7 PM."""

TEMPLATE = {
    "id": "customer_support",
    "name": "Customer support",
    "description": "Answers order, shipping and returns questions from a knowledge base for an online store.",
    "category": "support",
    "config": AgentConfig(
        agent_name="Maya",
        system_prompt=PROMPT,
        knowledge=KNOWLEDGE,
        first_message="Thanks for calling {{company}} support, this is {{agent_name}}. How can I help?",
        variables={"company": "Hearth & Kettle", "company_domain": "hearthandkettle.com"},
        **stacks.default(),
        turn_taking=TurnTakingConfig(interruption_min_words=2),
    ),
}
