"""Train and score the two baselines on the validation set (2024).

The test set (2025-26) is not touched here: it's scored once, at the end, for the chosen model.
"""

import time

from joblib import Parallel, delayed
from sklearn.base import clone
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline

from frontdesk.triage import evaluate, tfidf
from frontdesk.triage.data import load_split
from frontdesk.triage.keywords import KeywordClassifier

GRID_C = [0.5, 2.0, 8.0]
GRID_WEIGHT = [None, "balanced"]


def _fit_lr(X, y, C, weight):
    t = time.time()
    lr = clone(tfidf.build(C, weight).named_steps["lr"]).fit(X, y)
    return C, weight, lr, time.time() - t


def run() -> str:
    train, val = load_split("train"), load_split("val")
    Xtr_text, ytr = [r["text"] for r in train], [r["label"] for r in train]
    Xva_text, yva = [r["text"] for r in val], [r["label"] for r in val]
    out = [f"train {len(train):,} / val {len(val):,} complaints\n"]

    # 1. Keyword rules
    kw = KeywordClassifier().fit(Xtr_text, ytr)
    kw_metrics = evaluate.evaluate(yva, kw.predict(Xva_text))
    kw_metrics["coverage"] = kw.coverage
    out.append(f"Keyword rules: accuracy {kw_metrics['accuracy']:.3f}, macro-F1 {kw_metrics['macro_f1']:.3f} "
               f"(a keyword matched in {kw.coverage:.1%} of messages)\n")

    # 2. TF-IDF + logistic regression: fit the vectorizer once, then a small grid on C x class weight.
    t = time.time()
    vec = tfidf.build().named_steps["tfidf"].fit(Xtr_text)
    Xtr, Xva = vec.transform(Xtr_text), vec.transform(Xva_text)
    out.append(f"TF-IDF: {Xtr.shape[1]:,} features, {time.time() - t:.0f}s\n")

    fits = Parallel(n_jobs=3)(delayed(_fit_lr)(Xtr, ytr, C, w) for C in GRID_C for w in GRID_WEIGHT)
    grid = []
    out.append(f"{'C':>5} {'class weight':>13} {'accuracy':>9} {'macro-F1':>9} {'fit s':>6}")
    for C, w, lr, secs in fits:
        m = evaluate.evaluate(yva, lr.predict(Xva).tolist())
        grid.append({"C": C, "class_weight": w or "none", "accuracy": m["accuracy"], "macro_f1": m["macro_f1"],
                     "fit_seconds": round(secs, 1), "metrics": m, "model": lr})
        out.append(f"{C:>5} {w or 'none':>13} {m['accuracy']:>9.3f} {m['macro_f1']:>9.3f} {secs:>6.0f}")

    best = max(grid, key=lambda g: g["macro_f1"])  # selection metric: macro-F1 (pending final call)
    pipe = Pipeline([("tfidf", vec), ("lr", best["model"])])
    path = tfidf.save(pipe)
    out.append(f"\nBest by val macro-F1: C={best['C']}, class weight={best['class_weight']} → saved {path.name}")

    out.append("\nPer system (best model, val):\n" + evaluate.per_system_table(best["metrics"]))
    out.append("\nMost common confusions (true → predicted, share of true system):\n"
               + evaluate.top_confusions(best["metrics"]))
    top = tfidf.top_features(pipe)
    out.append("\nTop phrases per system:")
    out += [f"  {s:14} {', '.join(words)}" for s, words in sorted(top.items())]

    evaluate.save("baselines_val", {
        "split": "val",
        "keyword": kw_metrics,
        "tfidf_lr_grid": [{k: v for k, v in g.items() if k != "model"} for g in grid],
        "tfidf_lr_best": {"C": best["C"], "class_weight": best["class_weight"], "n_features": Xtr.shape[1]},
        "top_features": top,
    })
    return "\n".join(out)
