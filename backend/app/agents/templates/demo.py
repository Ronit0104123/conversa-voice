"""The public demo agent the landing page talks to: the COD confirmation agent,
with the visitor playing the customer."""
from __future__ import annotations

from app.agents.schema import AgentConfig
from app.agents.templates import cod_confirmation

AGENT_ID = "demo"
NAME = "Conversa demo"
DESCRIPTION = (
    "The public agent on the landing page: Riya confirms a sample cash-on-delivery order with the visitor, "
    "who plays the customer."
)


def config() -> AgentConfig:
    # The COD agent itself, so the demo shows exactly what ships; the sample
    # order comes from its default variables.
    return cod_confirmation.config()
