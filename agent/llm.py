"""The model loop: call the Messages API, run the tools it asks for, repeat.

Works with `anthropic.Anthropic()` and with `FakeAnthropic` unchanged: both
are driven through `client.messages.create(...)` and both return content
blocks with `.type`, `.text`, `.id`, `.name`, `.input`.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Callable

from world.pricing import PRICES, cost_usd

MAX_STEPS = 8          # tool rounds per event; a booking needs about five
MAX_TOKENS = 1024


@dataclass
class Usage:
    estimated: bool                  # True for the fake model (characters / 4)
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    turns: int = 0                   # events that reached the model

    def add(self, model: str, usage, seconds: float) -> None:
        read = getattr(usage, "cache_read_input_tokens", 0) or 0
        write = getattr(usage, "cache_creation_input_tokens", 0) or 0
        self.calls += 1
        self.input_tokens += usage.input_tokens
        self.output_tokens += usage.output_tokens
        self.cache_read_input_tokens += read
        self.cache_creation_input_tokens += write
        price_in = PRICES.get(model, PRICES["claude-haiku-5-5"])[0]
        # Cache writes are billed at 1.25x the input price.
        self.cost_usd += cost_usd(model, usage.input_tokens, usage.output_tokens, read) + write * price_in * 1.25 / 1e6
        self.seconds += seconds

    def public(self) -> dict:
        return {
            "calls": self.calls, "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
            "cost_usd": round(self.cost_usd, 6), "cache_read_input_tokens": self.cache_read_input_tokens,
            "cache_creation_input_tokens": self.cache_creation_input_tokens,
            "seconds": round(self.seconds, 3), "turns": self.turns, "estimated": self.estimated,
        }


@dataclass
class TurnResult:
    final_text: str = ""
    tool_calls: list[tuple[str, dict, dict]] = field(default_factory=list)
    hit_step_limit: bool = False
    error: str | None = None


def _block_to_dict(block) -> dict | None:
    kind = getattr(block, "type", None) if not isinstance(block, dict) else block.get("type")
    get = (lambda k: block.get(k)) if isinstance(block, dict) else (lambda k: getattr(block, k, None))
    if kind == "text":
        return {"type": "text", "text": get("text") or ""}
    if kind == "tool_use":
        return {"type": "tool_use", "id": get("id"), "name": get("name"), "input": get("input") or {}}
    return None  # anything else (e.g. thinking) is not echoed back


class ModelRunner:
    def __init__(self, client, model: str, system: str, tools: list[dict]):
        self.client = client
        self.model = model
        self.tools = tools
        # Cache the long, unchanging part of every request (tools + system).
        self.system = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
        self.usage = Usage(estimated=type(client).__module__.startswith("world"))

    def run(self, user_text: str, execute: Callable[[str, dict], dict]) -> TurnResult:
        result = TurnResult()
        messages: list[dict] = [{"role": "user", "content": user_text}]
        self.usage.turns += 1
        for _ in range(MAX_STEPS):
            started = time.perf_counter()
            try:
                response = self.client.messages.create(
                    model=self.model, max_tokens=MAX_TOKENS, system=self.system,
                    tools=self.tools, messages=messages,
                )
            except Exception as exc:  # network, rate limit, bad request: a human takes over
                result.error = f"{type(exc).__name__}: {exc}"
                return result
            self.usage.add(self.model, response.usage, time.perf_counter() - started)

            content = [d for d in (_block_to_dict(b) for b in response.content) if d]
            messages.append({"role": "assistant", "content": content})
            result.final_text = " ".join(b["text"] for b in content if b["type"] == "text").strip()
            calls = [b for b in content if b["type"] == "tool_use"]
            if response.stop_reason != "tool_use" or not calls:
                return result

            replies = []
            for call in calls:
                output = execute(call["name"], call["input"])
                result.tool_calls.append((call["name"], call["input"], output))
                reply = {"type": "tool_result", "tool_use_id": call["id"], "content": json.dumps(output, default=str)}
                if "error" in output:
                    reply["is_error"] = True
                replies.append(reply)
            messages.append({"role": "user", "content": replies})
        result.hit_step_limit = True
        return result
