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
CLASS_WEIGHT = "balanced"  # decided: errors on smaller systems cost more (~+0.001 on owner-written val at C=2)


def run() -> str:
    """Train both baselines, score them on val, save the chosen TF-IDF model, return a text report."""
    train, val, n_all_train = _load_data()
    out = _header(train, val, n_all_train)

    # 1. Keyword rules
    kw_metrics, kw_coverage = _keyword_baseline(train, val)
    out.append(_line("Keyword rules", kw_metrics))
    out.append(f"{'':>22}  (a keyword matched in {kw_coverage:.1%} of val messages)\n")

    # 2. TF-IDF + logistic regression: fit the vectorizer once, then a small grid on C x class weight.
    vec, Xtr, Xva, vec_seconds = _fit_vectorizer(train, val)
    out.append(f"TF-IDF: {Xtr.shape[1]:,} features, {vec_seconds:.0f}s\n")

    fits = _fit_grid(Xtr, [r["label"] for r in train])
    grid = _score_grid(fits, Xva, val)
    out += [_grid_line(g) for g in grid]

    # 3. Pick and save the final model
    best = _select_best(grid)
    pipe = Pipeline([("tfidf", vec), ("lr", best["model"])])
    path = tfidf.save(pipe)
    out.append(f"\nBest {CLASS_WEIGHT} model by {SELECT_ON}-written val macro-F1: C={best['C']} → saved {path.name}")

    # 4. Explain the chosen model, and save every number for later
    top = tfidf.top_features(pipe)
    out += _best_model_report(best, top)
    _save_results(len(train), kw_metrics, kw_coverage, grid, best, Xtr.shape[1], top)
    return "\n".join(out)


# --- Data --------------------------------------------------------------------------------------

def _load_data() -> tuple[list[dict], list[dict], int]:
    """Training complaints (TRAIN_SOURCES only), all of val, and the full training split's size."""
    all_train, val = load_split("train"), load_split("val")
    train = [r for r in all_train if r["source"] in TRAIN_SOURCES]
    return train, val, len(all_train)


def _header(train: list[dict], val: list[dict], n_all_train: int) -> list[str]:
    n_owner = sum(r["source"] == "owner" for r in val)
    return [f"train {len(train):,} ({'+'.join(sorted(TRAIN_SOURCES))}-written, of {n_all_train:,}) / "
            f"val {len(val):,} ({n_owner:,} owner-written, {len(val) - n_owner:,} staff-written)",
            "Scores below are accuracy / macro-F1 on owner-written, staff-written, and all of val.\n"]


# --- 1. Keyword rules --------------------------------------------------------------------------

def _keyword_baseline(train: list[dict], val: list[dict]) -> tuple[dict[str, dict], float]:
    """Fit the keyword rules on train and score them on val. Also returns the share of val
    messages in which any keyword matched."""
    kw = KeywordClassifier().fit([r["text"] for r in train], [r["label"] for r in train])
    metrics = _by_source(val, kw.predict([r["text"] for r in val]))
    return metrics, kw.coverage


# --- 2. TF-IDF + logistic regression -----------------------------------------------------------

def _fit_vectorizer(train: list[dict], val: list[dict]):
    """Learn the vocabulary and IDF from training text only, then turn train and val into
    TF-IDF matrices. Returns the fitted vectorizer, both matrices, and the seconds it took."""
    t = time.time()
    train_texts = [r["text"] for r in train]
    vec = tfidf.build().named_steps["tfidf"].fit(train_texts)
    Xtr, Xva = vec.transform(train_texts), vec.transform([r["text"] for r in val])
    return vec, Xtr, Xva, time.time() - t


def _fit_grid(Xtr, ytr) -> list[tuple]:
    """Train one logistic regression per (C, class weight) pair, three at a time."""
    return Parallel(n_jobs=3)(delayed(_fit_lr)(Xtr, ytr, C, w) for C in GRID_C for w in GRID_WEIGHT)


def _fit_lr(X, y, C, weight):
    t = time.time()
    # clone make a new, untrained copy of the model with the same settings
    lr = clone(tfidf.build(C, weight).named_steps["lr"]).fit(X, y)
    return C, weight, lr, time.time() - t


def _score_grid(fits: list[tuple], Xva, val: list[dict]) -> list[dict]:
    """Score each trained model on val: all of it, owner-written, and staff-written."""
    grid = []
    for C, w, lr, secs in fits:
        m = _by_source(val, lr.predict(Xva).tolist())
        grid.append({"C": C, "class_weight": w or "none", "fit_seconds": round(secs, 1), "metrics": m, "model": lr})
    return grid


def _grid_line(g: dict) -> str:
    weight = "no weight" if g["class_weight"] == "none" else g["class_weight"]
    return _line(f"C={g['C']} {weight}", g["metrics"]) + f"  ({g['fit_seconds']:.0f}s)"


# --- 3. Model selection ------------------------------------------------------------------------

def _select_best(grid: list[dict]) -> dict:
    """Among models with the decided class weight, the one with the best macro-F1 on the
    SELECT_ON part of val."""
    weighted = [g for g in grid if g["class_weight"] == CLASS_WEIGHT]
    return max(weighted, key=lambda g: g["metrics"][SELECT_ON]["macro_f1"])


# --- 4. Report and save ------------------------------------------------------------------------

def _best_model_report(best: dict, top: dict[str, list[str]]) -> list[str]:
    """Per-system scores, most common confusions, and top phrases for the chosen model."""
    headline = best["metrics"][SELECT_ON]
    return [f"\nPer system (best model, {SELECT_ON}-written val):\n" + evaluate.per_system_table(headline),
            "\nMost common confusions (true → predicted, share of true system):\n"
            + evaluate.top_confusions(headline),
            "\nTop phrases per system:",
            *[f"  {s:14} {', '.join(words)}" for s, words in sorted(top.items())]]


def _save_results(n_train: int, kw_metrics: dict, kw_coverage: float, grid: list[dict], best: dict,
                  n_features: int, top: dict[str, list[str]]) -> None:
    evaluate.save("baselines_val", {
        "split": "val",
        "train_sources": sorted(TRAIN_SOURCES),
        "n_train": n_train,
        "selected_on": SELECT_ON,
        "keyword": {**kw_metrics, "coverage": kw_coverage},
        "tfidf_lr_grid": [{k: v for k, v in g.items() if k != "model"} for g in grid],
        "tfidf_lr_best": {"C": best["C"], "class_weight": best["class_weight"], "n_features": n_features},
        "top_features": top,
    })


# --- Formatting helpers ------------------------------------------------------------------------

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
