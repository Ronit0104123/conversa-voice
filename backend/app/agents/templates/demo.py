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
    # The same agent a campaign runs, so the demo shows exactly what ships. The
    # browser has no campaign row, so the sample order comes from its variables.
    return cod_confirmation.config()
