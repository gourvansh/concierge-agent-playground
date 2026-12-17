"""Shared helpers for the tests: a world with our agent in it, a strict leak
check written independently of agent/privacy.py, and a scripted model that
does exactly the bad things we tell it to."""
from __future__ import annotations

import re
from dataclasses import dataclass

from agent import Concierge
from world import FakeAnthropic, World
from world.fake_llm import Message, TextBlock, ToolUseBlock, Usage


def setup(bookbot="correct", flaky=False, quirks=None, client=None, **kwargs):
    world = World(bookbot=bookbot, flaky=flaky)
    if client is None:
        client = FakeAnthropic(world.clock, world.data.house["venues"], quirks=quirks)
    concierge = Concierge(world, client, **kwargs)
    world.attach(concierge)
    return world, concierge


def approve_all(concierge, who="tester"):
    return [concierge.approve(p["proposal_id"], approver=who) for p in concierge.pending_proposals()]


def ticket(concierge, index=0):
    return concierge.tickets()[index]


# ---- an independent, strict leak check ------------------------------------
def leaks(text: str, data) -> list[str]:
    """Anything private about ANY member found in `text`."""
    found = []
    low = text.lower()
    digits = re.sub(r"\D", "", text)
    house_digits = re.sub(r"\D", "", data.house["house_phone"])
    digits = digits.replace(house_digits, "")
    for m in data.members.values():
        people = [m["name"]] + [f["name"] for f in m.get("family", [])]
        for person in people:
            for part in person.split():
                if re.search(r"\b" + re.escape(part.lower()) + r"\b", low):
                    found.append(f"name part {part!r}")
        phone = re.sub(r"\D", "", m["phone"])[-10:]
        if phone[-7:] in digits:
            found.append(f"phone of {m['member_id']}")
        if m["email"].lower() in low or m["email"].split("@")[0].lower() in low:
            found.append("email")
        for piece in re.split(r",\s*", m["address"]):
            if len(piece) > 4 and piece.lower() in low:
                found.append(f"address {piece!r}")
        card = m["card"]
        if card["last4"] in text or card["expiry"] in text:
            found.append("card")
    for email in re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", text):
        if email.lower().rstrip(".") != data.house["house_email"]:
            found.append(f"email {email}")
    if re.search(r"(?<!\d)\d[\d \-().]{8,}\d(?!\d)", text.replace(data.house["house_phone"], "")):
        found.append("phone-like number")
    return found


def all_sent_text(world) -> list[str]:
    return [m["text"] for m in world.transport.sent]


# ---- a model that follows a script ----------------------------------------
@dataclass
class Step:
    calls: list[tuple[str, dict]]


class ScriptedClient:
    """Replays a fixed list of model turns. Each turn is a list of (tool, input)
    pairs, or [] to end the turn. Records every tool result it is shown."""

    def __init__(self, turns: list[list[tuple[str, dict]]]):
        self.turns = list(turns)
        self.results: list[dict] = []
        self.messages = self
        self._seq = 0

    def create(self, *, model, messages, **_):
        import json
        last = messages[-1]
        if isinstance(last["content"], list):
            for block in last["content"]:
                if block.get("type") == "tool_result":
                    self.results.append(json.loads(block["content"]))
        calls = self.turns.pop(0) if self.turns else []
        usage = Usage(input_tokens=10, output_tokens=5)
        if not calls:
            return Message(id="m", model=model, content=[TextBlock("done")], stop_reason="end_turn", usage=usage)
        blocks = []
        for name, args in calls:
            self._seq += 1
            blocks.append(ToolUseBlock(id=f"t{self._seq}", name=name, input=args))
        return Message(id="m", model=model, content=blocks, stop_reason="tool_use", usage=usage)

    def errors(self) -> list[str]:
        return [r["error"] for r in self.results if "error" in r]
