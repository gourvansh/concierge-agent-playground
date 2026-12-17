"""Compare the small classifier with Claude on 100 labelled messages.

    export ANTHROPIC_API_KEY=...
    python classifier/compare_llm.py [--model claude-haiku-5-5]

The 100 messages are the 80 in eval_unseen.csv (never used for training) plus
20 drawn from the provided training file. Without an API key it reports the
small model only and prints the estimate used in NOTES.md.
"""
from __future__ import annotations

import argparse
import csv
import os
import random
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from classifier.predict import predict  # noqa: E402
from world.pricing import cost_usd  # noqa: E402

PROMPT = ("You label WhatsApp messages sent by members of a luxury concierge service. Answer with exactly one "
          "word: request (the member wants us to do, change, cancel, check or chase something) or not_request "
          "(thanks, greetings, chatter, photos, updates about themselves).")


def sample() -> list[tuple[str, str]]:
    def load(path):
        with path.open(newline="", encoding="utf-8") as f:
            return [(r["text"], r["label"]) for r in csv.DictReader(f)]
    rows = load(HERE / "eval_unseen.csv")
    rows += random.Random(3).sample(load(HERE.parent / "data" / "classifier" / "train.csv"), 100 - len(rows))
    return rows


def score(name, labels, preds, seconds, cost):
    tp = sum(p == l == "request" for p, l in zip(preds, labels))
    fn = sum(p != l and l == "request" for p, l in zip(preds, labels))
    acc = sum(p == l for p, l in zip(preds, labels)) / len(labels)
    print(f"{name:<22} accuracy={acc:.2f}  recall={tp / max(tp + fn, 1):.2f}  missed={fn}  "
          f"ms/message={seconds / len(labels) * 1000:.2f}  cost/1000 messages=${cost / len(labels) * 1000:.4f}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="claude-haiku-5-5")
    args = parser.parse_args()
    rows = sample()
    texts, labels = [t for t, _ in rows], [l for _, l in rows]

    started = time.perf_counter()
    small = predict(texts)
    score("small model", labels, small, time.perf_counter() - started, 0.0)

    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("No ANTHROPIC_API_KEY: skipping Claude. Estimate for claude-haiku-5-5 at ~180 input and "
              "~3 output tokens per message: about $0.02 per 1,000 messages and 0.4-1.0 s each (one call per message).")
        return

    import anthropic
    client = anthropic.Anthropic()
    preds, seconds, cost = [], 0.0, 0.0
    for text in texts:
        t0 = time.perf_counter()
        response = client.messages.create(model=args.model, max_tokens=5, system=PROMPT,
                                          messages=[{"role": "user", "content": text}])
        seconds += time.perf_counter() - t0
        cost += cost_usd(args.model, response.usage.input_tokens, response.usage.output_tokens)
        answer = "".join(b.text for b in response.content if b.type == "text").strip().lower()
        preds.append("not_request" if answer.startswith("not") else "request")
    score(args.model, labels, preds, seconds, cost)
    for text, label, a, b in zip(texts, labels, small, preds):
        if a != b:
            print(f"   disagree: label={label:<11} small={a:<11} claude={b:<11} {text!r}")


if __name__ == "__main__":
    main()
