"""Is this WhatsApp message a real request, or just chatter?

    from classifier.predict import predict
    predict(["book Koen for 8 tonight", "thanks!!"])   # ['request', 'not_request']

Runs on the standard library only: TF-IDF features and logistic-regression
weights are read from model.json (written by train.py) and applied here,
matching scikit-learn's TfidfVectorizer and LogisticRegression exactly.
About 0.05 ms per message on a laptop CPU.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

MODEL_PATH = Path(__file__).resolve().parent / "model.json"
_TOKEN = re.compile(r"(?u)\b\w\w+\b")
_SPACES = re.compile(r"\s\s+")


@lru_cache(maxsize=1)
def _model() -> dict:
    return json.loads(MODEL_PATH.read_text(encoding="utf-8"))


def _word_ngrams(text: str, lo: int, hi: int) -> list[str]:
    tokens = _TOKEN.findall(text)
    out = []
    for n in range(lo, hi + 1):
        out += [" ".join(tokens[i:i + n]) for i in range(len(tokens) - n + 1)]
    return out


def _char_wb_ngrams(text: str, lo: int, hi: int) -> list[str]:
    out = []
    for word in _SPACES.sub(" ", text).split():
        word = f" {word} "
        for n in range(lo, hi + 1):
            offset = 0
            out.append(word[offset:offset + n])
            while offset + n < len(word):
                offset += 1
                out.append(word[offset:offset + n])
            if offset == 0:
                break
    return out


def _score(text: str) -> float:
    model = _model()
    z = model["intercept"]
    text = text.lower()
    for part in model["parts"]:
        lo, hi = part["ngram_range"]
        grams = _word_ngrams(text, lo, hi) if part["analyzer"] == "word" else _char_wb_ngrams(text, lo, hi)
        terms = part["terms"]
        weights = {}
        for gram, count in Counter(grams).items():
            if gram in terms:
                idf, coef = terms[gram]
                weights[gram] = ((1.0 + math.log(count)) * idf, coef)
        norm = math.sqrt(sum(v * v for v, _ in weights.values())) or 1.0
        z += sum(v / norm * coef for v, coef in weights.values())
    return 1.0 / (1.0 + math.exp(-z))


def request_probability(texts: list[str]) -> list[float]:
    return [_score(t or "") for t in texts]


def threshold() -> float:
    """Decision threshold chosen in train.py (below 0.5: missing a request is the costly error)."""
    return _model()["threshold"]


def predict(texts: list[str]) -> list[str]:
    cut = threshold()
    return ["request" if p >= cut else "not_request" for p in request_probability(texts)]
