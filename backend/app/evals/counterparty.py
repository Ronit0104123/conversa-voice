"""
A scripted other side for a simulated call: a small state machine over the
scenario's `counterparty.steps`, for calls the agent makes (a phone menu, a
hold queue, a rep). Its lines are fixed, so what it said is known exactly,
wrong or contradictory answers included.

    ivr_menu   says its lines, one per turn; if no branch matches the agent's
               reply it starts over (unless it has a `next`)
    hold       says all its lines and moves on without waiting for a reply
    rep        says its lines, one per turn, then goes to the next step

After every menu or rep line the agent's reply is tried against the step's
branches, even if the step has lines left.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from app.evals.scenarios import END, Counterparty, Step


class ScriptedCounterparty:
    def __init__(self, spec: Counterparty) -> None:
        self._spec = spec
        self._steps = {s.id: s for s in spec.steps}
        self._step: Optional[Step] = spec.steps[0]  # None once hung up
        self._line = 0  # the step's next line
        self._listening = False  # has said a line the agent can answer

    @property
    def hung_up(self) -> bool:
        return self._step is None

    def _go(self, target: str) -> None:
        self._step, self._line = self._steps.get(target), 0  # END isn't a step

    def _follow(self, step: Step, reply: str) -> None:
        """Move on from `step`, having heard the agent's reply to its last line."""
        for branch in step.branches:
            if re.search(branch.says, reply, re.I):
                return self._go(branch.goto)
        if self._line < len(step.lines):
            return
        if step.type == "ivr_menu" and step.branches and not step.next:
            return self._go(step.id)
        self._go(self._spec.after(step))

    def _say(self, step: Step) -> Dict[str, str]:
        line = {"step": step.id, "type": step.type, "text": step.lines[self._line].strip()}
        self._line += 1
        return line

    def turn(self, reply: str) -> List[Dict[str, str]]:
        """What it says next, given the agent's reply ("" at the start): each
        line as {step, type, text}. More than one only around a hold. Empty
        when the script ran out, which leaves it hung up."""
        if self._listening and self._step:
            self._follow(self._step, reply)
        self._listening = False
        said: List[Dict[str, str]] = []
        while (step := self._step) and not self._listening:
            said.append(self._say(step))
            done = self._line == len(step.lines)
            if step.type == "hold":
                if done:
                    self._go(self._spec.after(step))
                continue
            self._listening = True
            # Nothing the agent answers can keep it on the line: this was goodbye.
            if done and not step.branches and self._spec.after(step) == END:
                self._step = None
        return said
