"""Cheap first look at a member message, before any model call.

Uses the small classifier from Part 3 (classifier/predict.py). It is only
allowed to *skip* the model when it is confident a message is chatter AND no
booking or cancel words appear, because missing a real request is the costly
mistake. Anything uncertain still goes to the model.
"""
from __future__ import annotations

import re

try:
    from classifier.predict import request_probability, threshold as request_threshold
except ImportError:  # classifier not built or not on the path: never skip
    request_probability, request_threshold = None, lambda: 0.5

SKIP_BELOW = 0.30   # P(request) under this counts as confident chatter

ACTION_WORDS = re.compile(
    r"\bbook|\btable\b|reserv|\bcancel|\bchange\b|\bmove\b|\barrange|\bneed\b|\bwant\b|\bget (?:us|me)\b|"
    r"\bcan you\b|\bcould you\b|\bpls\b|\bplease\b|\bkar do\b|\bchahiye\b|\bdinner\b|\blunch\b|\bupdate\b|\?",
    re.I,
)


class Triage:
    def __init__(self, probability=None):
        self._probability = probability or request_probability

    def score(self, text: str) -> float | None:
        if self._probability is None:
            return None
        return float(self._probability([text])[0])

    def is_chatter(self, text: str) -> bool:
        if ACTION_WORDS.search(text):
            return False
        p = self.score(text)
        return p is not None and p < SKIP_BELOW

    def is_request(self, text: str) -> bool:
        p = self.score(text)
        if p is None:
            return bool(ACTION_WORDS.search(text))
        return p >= request_threshold()
