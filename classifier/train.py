"""Train the request / not_request classifier and export it to model.json.

    python classifier/train.py

Steps:
  1. Load data/classifier/train.csv plus classifier/extra_train.csv (a small set
     of hand-written phrasings for services and styles the provided data barely
     covers: spas, doctors, complaints, short-hand, more Hinglish).
  2. Clean labels. The same message often appears many times; a minority label
     inside such a group is almost always a labelling slip, so each group takes
     its majority label. Then drop single examples that a cross-validated model
     contradicts with high confidence.
  3. Fit TF-IDF (word 1-2 grams + character 2-5 grams) and logistic regression.
     Character n-grams carry most of the weight on typos, short-hand and Hinglish.
  4. Pick the decision threshold from grouped cross-validation by cost: a missed
     request counts MISS_COST times as much as a false alarm. The provided data is
     built from templates, so cross-validation overstates how well the classes
     separate on new phrasings; the threshold is therefore capped at MAX_THRESHOLD
     to keep a margin on the side of catching requests.
  5. Export vocabulary, idf and weights to model.json. predict.py runs from that
     file with the standard library only, so it needs nothing installed.

scikit-learn is needed only here, for training.
"""
from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import FeatureUnion, make_pipeline

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MISS_COST = 5
MAX_THRESHOLD = 0.4
C = 4.0
SEED = 7


def load(path: Path) -> list[tuple[str, str]]:
    with path.open(newline="", encoding="utf-8") as f:
        return [(r["text"], r["label"]) for r in csv.DictReader(f)]


def group_key(text: str) -> str:
    """Messages that differ only by filler ('asap', '!!', emoji, case) are one group."""
    t = text.lower()
    t = re.sub(r"\basap\b|!+|\?+|[\U0001F300-\U0001FAFF☀-➿]", " ", t)
    return " ".join(t.split())


def majority_labels(rows):
    votes = defaultdict(Counter)
    for text, label in rows:
        votes[group_key(text)][label] += 1
    fixed, changed = [], 0
    for text, label in rows:
        top, count = votes[group_key(text)].most_common(1)[0]
        clear = count > sum(votes[group_key(text)].values()) / 2
        new = top if clear else label
        changed += new != label
        fixed.append((text, new))
    return fixed, changed


def build_model():
    words = TfidfVectorizer(lowercase=True, ngram_range=(1, 2), sublinear_tf=True, min_df=1)
    chars = TfidfVectorizer(lowercase=True, analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True, min_df=2)
    return make_pipeline(FeatureUnion([("words", words), ("chars", chars)]),
                         LogisticRegression(C=C, class_weight="balanced", max_iter=2000, random_state=SEED))


def out_of_fold(texts, y, groups, folds=5):
    probs = np.zeros(len(texts))
    for train, test in GroupKFold(n_splits=folds).split(texts, y, groups):
        model = build_model().fit([texts[i] for i in train], y[train])
        probs[test] = model.predict_proba([texts[i] for i in test])[:, 1]
    return probs


def report(name, y, probs, threshold):
    pred = probs >= threshold
    tp = int((pred & (y == 1)).sum()); fn = int((~pred & (y == 1)).sum())
    fp = int((pred & (y == 0)).sum()); tn = int((~pred & (y == 0)).sum())
    recall = tp / max(tp + fn, 1); precision = tp / max(tp + fp, 1)
    acc = (tp + tn) / len(y)
    print(f"{name:<28} acc={acc:.3f}  recall={recall:.3f}  precision={precision:.3f}  "
          f"missed_requests={fn}  false_alarms={fp}")
    return {"accuracy": round(acc, 4), "recall": round(recall, 4), "precision": round(precision, 4),
            "missed_requests": fn, "false_alarms": fp, "n": int(len(y))}


def export(model, threshold, path: Path, metrics: dict):
    union, clf = model.steps[0][1], model.steps[1][1]
    coef = clf.coef_[0]
    parts, offset = [], 0
    for name, vec in union.transformer_list:
        vocab = vec.vocabulary_
        size = len(vocab)
        weights = coef[offset:offset + size]
        terms = sorted(vocab, key=vocab.get)
        parts.append({
            "name": name, "analyzer": vec.analyzer, "ngram_range": list(vec.ngram_range),
            "terms": {t: [round(float(vec.idf_[i]), 6), round(float(weights[i]), 6)] for i, t in enumerate(terms)},
        })
        offset += size
    payload = {"intercept": float(clf.intercept_[0]), "threshold": float(threshold),
               "labels": ["not_request", "request"], "parts": parts, "metrics": metrics}
    path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def main():
    raw = load(ROOT / "data" / "classifier" / "train.csv")
    extra = load(HERE / "extra_train.csv")
    rows, changed = majority_labels(raw)
    print(f"loaded {len(raw)} provided + {len(extra)} hand-written examples; "
          f"majority vote fixed {changed} labels in repeated messages")
    rows += extra

    texts = [t for t, _ in rows]
    y = np.array([1 if label == "request" else 0 for _, label in rows])
    groups = [group_key(t) for t in texts]

    probs = out_of_fold(texts, y, groups)
    suspicious = [i for i in range(len(texts)) if abs(probs[i] - y[i]) > 0.9]
    print(f"dropping {len(suspicious)} examples the cross-validated model strongly disagrees with:")
    for i in suspicious[:15]:
        print(f"   labelled {'request' if y[i] else 'not_request':<11} p(request)={probs[i]:.2f}  {texts[i]!r}")
    keep = [i for i in range(len(texts)) if i not in set(suspicious)]
    texts = [texts[i] for i in keep]; y = y[keep]; groups = [groups[i] for i in keep]

    probs = out_of_fold(texts, y, groups)
    def cost(t):
        return MISS_COST * int(((probs < t) & (y == 1)).sum()) + int(((probs >= t) & (y == 0)).sum())
    # Among equally cheap thresholds take the lowest: it leans towards catching requests.
    threshold = min(np.round(np.linspace(0.05, MAX_THRESHOLD, 36), 2), key=lambda t: (cost(t), t))
    metrics = {"threshold": round(float(threshold), 3)}
    metrics["cv_at_0.5"] = report("grouped CV, threshold 0.50", y, probs, 0.5)
    metrics["cv"] = report(f"grouped CV, threshold {threshold:.2f}", y, probs, threshold)

    model = build_model().fit(texts, y)
    unseen = load(HERE / "eval_unseen.csv")
    u_texts = [t for t, _ in unseen]
    u_y = np.array([1 if label == "request" else 0 for _, label in unseen])
    u_probs = model.predict_proba(u_texts)[:, 1]
    metrics["unseen"] = report("hand-written unseen set", u_y, u_probs, threshold)
    for text, p, label in zip(u_texts, u_probs, u_y):
        if (p >= threshold) != bool(label):
            print(f"   wrong: labelled {'request' if label else 'not_request':<11} p={p:.2f}  {text!r}")

    export(model, threshold, HERE / "model.json", metrics)

    # The exported pure-Python predictor must agree with scikit-learn.
    from predict import request_probability
    mine = np.array(request_probability(u_texts + texts[:200]))
    theirs = model.predict_proba(u_texts + texts[:200])[:, 1]
    print(f"export check: max difference vs scikit-learn = {np.abs(mine - theirs).max():.2e}")
    print(f"wrote {HERE / 'model.json'} ({(HERE / 'model.json').stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
