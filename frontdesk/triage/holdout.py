"""Score the chosen model on the held-out sets: NHTSA test, test_multi, and the chat-style set.

The model and τ were chosen on val (2024). This is the first time it sees test data (2025-26),
so these are the numbers to report. Owner-written complaints only, like training and selection.

- test:       single-system complaints; accuracy and macro-F1
- test_multi: complaints tagged with several systems; correct if the prediction is any of them
- chat:       short customer-style rewrites (#28); the input the agent actually gets

For each set, also what τ does: coverage (share answered right away) and accuracy on those.
"""

import time

import numpy as np

from frontdesk.triage import chatset, evaluate, tfidf
from frontdesk.triage.data import load_split
from frontdesk.triage.threshold import TAU, _at_cutoff

SOURCE = "owner"


def run() -> str:
    pipe = tfidf.load()
    test = [r for r in load_split("test") if r["source"] == SOURCE]
    multi = [r for r in load_split("test_multi") if r["source"] == SOURCE]
    chat = chatset.load()

    results = {
        "test": _score(pipe, [r["text"] for r in test], [r["label"] for r in test]),
        "chat": _score(pipe, [r["message"] for r in chat], [r["label"] for r in chat]),
        "test_multi": _score_multi(pipe, multi),
    }
    results["chat"]["per_system_f1"] = {s: m["f1"] for s, m in results["chat"]["metrics"]["per_system"].items()}

    evaluate.save("holdout", {"source": SOURCE, "tau": TAU, **results})
    return _report(results)


def _score(pipe, texts: list[str], labels: list[str]) -> dict:
    started = time.perf_counter()
    probs = pipe.predict_proba(texts)
    ms_per_message = (time.perf_counter() - started) * 1000 / len(texts)
    predicted = pipe.classes_[probs.argmax(axis=1)].tolist()
    top = probs.max(axis=1)
    correct = np.array(predicted) == np.array(labels)
    return {
        "n": len(texts),
        "median_words": float(np.median([len(t.split()) for t in texts])),
        "metrics": evaluate.evaluate(labels, predicted),
        "at_tau": _at_cutoff(top, correct, TAU),
        "ms_per_message": ms_per_message,
    }


def _score_multi(pipe, rows: list[dict]) -> dict:
    predicted = pipe.predict([r["text"] for r in rows]).tolist()
    return {"n": len(rows), "any_match": evaluate.any_match([r["label"] for r in rows], predicted)}


def _report(r: dict) -> str:
    out = [f"TF-IDF + logistic regression (C=2, balanced), {SOURCE}-written, τ = {TAU}\n",
           f"{'set':12}{'n':>8}{'words':>8}{'accuracy':>10}{'macro-F1':>10}{'coverage':>10}{'acc@τ':>8}"]
    for name in ("test", "chat"):
        s = r[name]
        out.append(f"{name:12}{s['n']:>8,}{s['median_words']:>8.0f}{s['metrics']['accuracy']:>10.3f}"
                   f"{s['metrics']['macro_f1']:>10.3f}{s['at_tau']['coverage']:>10.1%}"
                   f"{s['at_tau']['accuracy_confident']:>8.1%}")
    m = r["test_multi"]
    out.append(f"{'test_multi':12}{m['n']:>8,}{'':>8}{m['any_match']:>10.3f}   (prediction matches any true system)")

    gap = r["test"]["metrics"]["accuracy"] - r["chat"]["metrics"]["accuracy"]
    out.append(f"\nNHTSA test → chat: accuracy drops {gap:.1%} "
               f"({r['test']['metrics']['accuracy']:.1%} → {r['chat']['metrics']['accuracy']:.1%}).")
    out.append(f"Latency: {r['test']['ms_per_message']:.2f} ms per message on CPU, no API call.")

    out.append(f"\nChat set per system (n = {r['chat']['n'] // 12} each, so ±~15 points of noise):")
    out.append(evaluate.per_system_table(r["chat"]["metrics"]))
    out.append("\nChat set, most common confusions:\n" + evaluate.top_confusions(r["chat"]["metrics"], k=6))
    return "\n".join(out)
