"""Train the topic model and write app/triage_model.json. Needs scikit-learn, which the app does not.

    python -m pip install scikit-learn==1.10.0   # Python 3.12 or newer
    python -m eval.train_triage

It learns from the synthetic tickets in data/ only. The two thresholds are chosen on eval/triage/dev_set.jsonl.
The frozen test set is never read here.
"""
import base64
import json
from pathlib import Path

import numpy as np
from sklearn.feature_extraction import DictVectorizer
from sklearn.feature_extraction.text import TfidfTransformer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score
from sklearn.model_selection import GroupKFold

from app import triage
from data.tickets import PHRASES, handwritten, tickets

ROOT = Path(__file__).resolve().parents[1]
FEATURES = 6000
HANDWRITTEN_WEIGHT = 4  # natural wording counts for more than the generated phrases
PENALTY = 1 / 30
REVIEW_ACCURACY = 0.95  # tickets sorted without a person should be right at least this often on the dev set


def examples():
    """Generated tickets, plus the topic definitions and keywords, so that wording outside the phrases counts too."""
    rows = [(triage.redact(t["text"]), t["topic"], t["phrase"]) for t in tickets()]
    rows += [(triage.redact(text), topic, text) for text, topic in handwritten()] * HANDWRITTEN_WEIGHT
    for category in triage.taxonomy()["categories"]:
        for topic in category["topics"]:
            rows += [(text, topic["id"], topic["id"]) for text in [topic["definition"], *topic["keywords"]]]
    return rows


def fit(texts, topics):
    names = DictVectorizer(dtype=np.float64)
    counts = names.fit_transform([triage.features(t) for t in texts])
    seen = np.asarray((counts > 0).sum(axis=0)).ravel()
    keep = np.sort(np.argsort(-seen, kind="stable")[:FEATURES])
    weigh = TfidfTransformer(sublinear_tf=True)
    model = LogisticRegression(alpha=PENALTY, max_iter=3000, class_weight="balanced")
    model.fit(weigh.fit_transform(counts[:, keep]), topics)
    return names, keep, weigh, model


def export(names, keep, weigh, model, thresholds):
    scale = float(np.abs(model.coef_).max()) / 127
    weights = np.round(model.coef_.T / scale).astype(np.int8)
    body = {"version": triage.taxonomy()["version"], "topics": list(model.classes_), "thresholds": thresholds,
            "features": [names.feature_names_[i] for i in keep], "idf": [round(float(v), 4) for v in weigh.idf_],
            "bias": [round(float(v), 4) for v in model.intercept_], "scale": scale,
            "weights": base64.b85encode(weights.tobytes()).decode()}
    (ROOT / "app" / "triage_model.json").write_text(json.dumps(body, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")
    triage.topic_model.cache_clear()


def choose_thresholds():
    """Lowest review threshold that keeps sorted tickets accurate, and an emergency threshold with few false alarms."""
    dev = [json.loads(line) for line in (ROOT / "eval/triage/dev_set.jsonl").read_text(encoding="utf-8").splitlines()]
    views = [(t, triage._model_view(triage.redact(t["text"]))) for t in dev if not triage.hazards(triage.redact(t["text"]))]
    urgent = 0.9
    for limit in [x / 100 for x in range(90, 19, -5)]:
        alarms = sum(sum(v[3].values()) >= limit and not t["emergency"] for t, v in views)
        if alarms > 0.05 * len(dev):
            break
        urgent = limit
    review = 0.95
    for limit in [x / 100 for x in range(95, 49, -5)]:  # never below 50%: a coin flip is for a person
        kept = [(t, v) for t, v in views if v[2] >= limit and v[1] != "unclear" and sum(v[3].values()) < urgent]
        if kept and sum(t["category"] == v[0] for t, v in kept) / len(kept) < REVIEW_ACCURACY:
            break
        review = limit
    return {"urgent": urgent, "review": review}


def main():
    rows = examples()
    texts, topics, groups = map(list, zip(*rows))
    scores = []
    for train, test in GroupKFold(5).split(texts, topics, groups):  # a phrase is never in both halves
        names, keep, weigh, model = fit([texts[i] for i in train], [topics[i] for i in train])
        counts = names.transform([triage.features(texts[i]) for i in test])[:, keep]
        guess = model.predict(weigh.transform(counts))
        truth = [triage.topic_category()[topics[i]] for i in test]
        scores.append(f1_score(truth, [triage.topic_category()[g] for g in guess], average="macro"))
    print(f"unseen phrases, category macro F1: {np.mean(scores):.3f} ({len(PHRASES)} topics)")
    fitted = fit(texts, topics)
    export(*fitted, {"urgent": 0.5, "review": 0.5})
    thresholds = choose_thresholds()
    export(*fitted, thresholds)
    print("thresholds from the dev set:", thresholds)


if __name__ == "__main__":
    main()
