"""Train and score the two baselines on the validation set (2024).

Training uses owner-written complaints only (TRAIN_SOURCES): staff-written ones contain NHTSA
category names and dealer diagnoses a chat customer wouldn't write. Validation keeps both and
reports them separately; models are chosen on owner-written val, the closest proxy for chat.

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
GRID_WEIGHT = [None, "balanced"]  # both are run and reported; the saved model always uses CLASS_WEIGHT
TRAIN_SOURCES = {"owner"}  # decided: train on owner-written complaints only
SELECT_ON = "owner"  # val subset used to pick the model and as the headline number
CLASS_WEIGHT = "balanced"  # decided: errors on smaller systems cost more (made <=0.003 difference on val)


def _fit_lr(X, y, C, weight):
    t = time.time()
    lr = clone(tfidf.build(C, weight).named_steps["lr"]).fit(X, y)
    return C, weight, lr, time.time() - t


def _by_source(val: list[dict], preds: list[str]) -> dict[str, dict]:
    """Metrics on all of val, and on the owner- and staff-written parts separately."""
    out = {"all": evaluate.evaluate([r["label"] for r in val], preds)}
    for source in ("owner", "staff"):
        idx = [i for i, r in enumerate(val) if r["source"] == source]
        out[source] = evaluate.evaluate([val[i]["label"] for i in idx], [preds[i] for i in idx])
    return out


def _line(name: str, m: dict[str, dict]) -> str:
    return (f"{name:>22}  " + "  ".join(f"{s} {m[s]['accuracy']:.3f} / {m[s]['macro_f1']:.3f}"
                                        for s in ("owner", "staff", "all")))


def run() -> str:
    all_train, val = load_split("train"), load_split("val")
    train = [r for r in all_train if r["source"] in TRAIN_SOURCES]
    Xtr_text, ytr = [r["text"] for r in train], [r["label"] for r in train]
    Xva_text = [r["text"] for r in val]
    n_owner = sum(r["source"] == "owner" for r in val)
    out = [f"train {len(train):,} ({'+'.join(sorted(TRAIN_SOURCES))}-written, of {len(all_train):,}) / "
           f"val {len(val):,} ({n_owner:,} owner-written, {len(val) - n_owner:,} staff-written)",
           "Scores below are accuracy / macro-F1 on owner-written, staff-written, and all of val.\n"]

    # 1. Keyword rules
    kw = KeywordClassifier().fit(Xtr_text, ytr)
    kw_metrics = _by_source(val, kw.predict(Xva_text))
    out.append(_line("Keyword rules", kw_metrics))
    out.append(f"{'':>22}  (a keyword matched in {kw.coverage:.1%} of val messages)\n")

    # 2. TF-IDF + logistic regression: fit the vectorizer once, then a small grid on C x class weight.
    t = time.time()
    vec = tfidf.build().named_steps["tfidf"].fit(Xtr_text)
    Xtr, Xva = vec.transform(Xtr_text), vec.transform(Xva_text)
    out.append(f"TF-IDF: {Xtr.shape[1]:,} features, {time.time() - t:.0f}s\n")

    fits = Parallel(n_jobs=3)(delayed(_fit_lr)(Xtr, ytr, C, w) for C in GRID_C for w in GRID_WEIGHT)
    grid = []
    for C, w, lr, secs in fits:
        m = _by_source(val, lr.predict(Xva).tolist())
        grid.append({"C": C, "class_weight": w or "none", "fit_seconds": round(secs, 1), "metrics": m, "model": lr})
        out.append(_line(f"C={C} {w or 'no weight'}", m) + f"  ({secs:.0f}s)")

    weighted = [g for g in grid if g["class_weight"] == CLASS_WEIGHT]
    best = max(weighted, key=lambda g: g["metrics"][SELECT_ON]["macro_f1"])  # selection: owner-written macro-F1
    pipe = Pipeline([("tfidf", vec), ("lr", best["model"])])
    path = tfidf.save(pipe)
    out.append(f"\nBest {CLASS_WEIGHT} model by {SELECT_ON}-written val macro-F1: C={best['C']} → saved {path.name}")

    headline = best["metrics"][SELECT_ON]
    out.append(f"\nPer system (best model, {SELECT_ON}-written val):\n" + evaluate.per_system_table(headline))
    out.append("\nMost common confusions (true → predicted, share of true system):\n"
               + evaluate.top_confusions(headline))
    top = tfidf.top_features(pipe)
    out.append("\nTop phrases per system:")
    out += [f"  {s:14} {', '.join(words)}" for s, words in sorted(top.items())]

    evaluate.save("baselines_val", {
        "split": "val",
        "train_sources": sorted(TRAIN_SOURCES),
        "n_train": len(train),
        "selected_on": SELECT_ON,
        "keyword": {**kw_metrics, "coverage": kw.coverage},
        "tfidf_lr_grid": [{k: v for k, v in g.items() if k != "model"} for g in grid],
        "tfidf_lr_best": {"C": best["C"], "class_weight": best["class_weight"], "n_features": Xtr.shape[1]},
        "top_features": top,
    })
    return "\n".join(out)
