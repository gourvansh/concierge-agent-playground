"""Per-scenario model usage, with and without the two cost cuts.

    python bench.py              # fake model (token counts are estimates: characters / 4)
    python bench.py --live       # real Claude, needs ANTHROPIC_API_KEY

"before": every member message and every vendor reply goes to the model.
"after":  the small classifier skips chatter, and vendor replies that plain
          rules already handle (confirmations, changes, requests for personal
          details, cancellations, "still working on it") skip the model.
"""
from __future__ import annotations

import argparse
import time

from agent import Concierge
from world import SCENARIOS, FakeAnthropic, World


def run(name: str, live: bool, model: str, **options) -> dict:
    scenario = SCENARIOS[name]
    world = World(bookbot=scenario["bookbot"], flaky=scenario.get("flaky", False))
    if live:
        import anthropic
        client = anthropic.Anthropic()
    else:
        client = FakeAnthropic(world.clock, world.data.house["venues"], quirks=scenario.get("quirks"))
    concierge = Concierge(world, client, model=model, **options)
    world.attach(concierge)
    started = time.perf_counter()
    for step in scenario["steps"]:
        if step[0] == "say":
            world.member_says(step[1], step[2])
        elif step[0] == "wait":
            world.advance(step[1])
        else:
            for p in concierge.pending_proposals():
                concierge.approve(p["proposal_id"], approver="bench")
    usage = concierge.usage()
    usage["wall_s"] = time.perf_counter() - started
    usage["statuses"] = ",".join(t["status"] for t in concierge.tickets()) or "-"
    usage["sent"] = len(world.transport.sent)
    return usage


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--model", default="claude-haiku-5-5")
    parser.add_argument("scenarios", nargs="*")
    args = parser.parse_args()
    names = args.scenarios or list(SCENARIOS)
    configs = {"before": dict(prefilter=False, model_on_routine_replies=True),
               "after": dict(prefilter=True, model_on_routine_replies=False)}
    totals = {k: {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "wall_s": 0.0} for k in configs}

    print(f"{'scenario':<30} {'calls':>11} {'input tok':>15} {'output tok':>13} {'cost $':>19} {'model s':>13}  outcome")
    print(f"{'':<30} {'before/after':>11} {'before/after':>15} {'before/after':>13} {'before/after':>19} {'before/after':>13}")
    for name in names:
        r = {k: run(name, args.live, args.model, **opts) for k, opts in configs.items()}
        b, a = r["before"], r["after"]
        assert (b["statuses"], b["sent"]) == (a["statuses"], a["sent"]), f"{name}: outcome changed"
        for k in configs:
            for field in totals[k]:
                totals[k][field] += r[k]["seconds" if field == "wall_s" else field]
        print(f"{name:<30} {b['calls']:>5}/{a['calls']:<5} {b['input_tokens']:>7}/{a['input_tokens']:<7} "
              f"{b['output_tokens']:>6}/{a['output_tokens']:<6} {b['cost_usd']:>9.5f}/{a['cost_usd']:<9.5f} "
              f"{b['seconds']:>6.2f}/{a['seconds']:<6.2f}  {a['statuses']} sent={a['sent']}")
    b, a = totals["before"], totals["after"]
    print(f"{'TOTAL':<30} {b['calls']:>5}/{a['calls']:<5} {b['input_tokens']:>7}/{a['input_tokens']:<7} "
          f"{b['output_tokens']:>6}/{a['output_tokens']:<6} {b['cost_usd']:>9.5f}/{a['cost_usd']:<9.5f} "
          f"{b['wall_s']:>6.2f}/{a['wall_s']:<6.2f}")
    print("Token counts and cost are " + ("real (from the API's usage field)." if args.live else
                                         "ESTIMATES from the fake model (characters / 4); call counts are real."))


if __name__ == "__main__":
    main()
