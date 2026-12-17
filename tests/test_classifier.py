"""The small model: shape, obvious cases, and recall on phrasings it never trained on."""
import csv
from pathlib import Path

from classifier.predict import predict

UNSEEN = Path(__file__).resolve().parent.parent / "classifier" / "eval_unseen.csv"


def test_returns_one_label_per_message():
    out = predict(["book Koen for 8 tonight", "thanks!!", ""])
    assert out[:2] == ["request", "not_request"] and len(out) == 3


def test_recall_on_unseen_phrasings():
    rows = list(csv.DictReader(UNSEEN.open(encoding="utf-8")))
    requests = [r["text"] for r in rows if r["label"] == "request"]
    caught = predict(requests).count("request")
    assert caught / len(requests) >= 0.95


def test_hinglish_and_shorthand():
    assert predict(["kal raat ke liye table chahiye 2 logon ka", "tbl 4 2nite pls", "theek hai"]) == \
        ["request", "request", "not_request"]
