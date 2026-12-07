"""Metrics shared by every model, so all rows of the results table are computed the same way."""

import json
from datetime import datetime
from pathlib import Path

from sklearn.metrics import accuracy_score, confusion_matrix, f1_score, precision_recall_fscore_support

from frontdesk.triage.labels import SYSTEMS

ROOT = Path(__file__).resolve().parents[2]
RESULTS_DIR = ROOT / "results" / "triage"


def evaluate(y_true: list[str], y_pred: list[str]) -> dict:
    """Accuracy, macro-F1, per-system precision/recall/F1, and the confusion matrix (rows = true)."""
    p, r, f, support = precision_recall_fscore_support(y_true, y_pred, labels=SYSTEMS, zero_division=0)
    return {
        "n": len(y_true),
        "accuracy": accuracy_score(y_true, y_pred),
        "macro_f1": f1_score(y_true, y_pred, labels=SYSTEMS, average="macro", zero_division=0),
        "per_system": {
            s: {"precision": p[i], "recall": r[i], "f1": f[i], "support": int(support[i])}
            for i, s in enumerate(SYSTEMS)
        },
        "confusion": {"labels": SYSTEMS, "matrix": confusion_matrix(y_true, y_pred, labels=SYSTEMS).tolist()},
    }


def any_match(true_label_sets: list[str], y_pred: list[str]) -> float:
    """For multi-system complaints ('brakes|steering'): share where the prediction is any true system."""
    hits = sum(pred in labels.split("|") for labels, pred in zip(true_label_sets, y_pred))
    return hits / len(y_pred) if y_pred else 0.0


def save(name: str, payload: dict) -> Path:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    path = RESULTS_DIR / f"{name}.json"
    payload = {"saved_at": datetime.now().isoformat(timespec="seconds"), **payload}
    path.write_text(json.dumps(payload, indent=2))
    return path


def per_system_table(metrics: dict) -> str:
    rows = [f"{'system':16}{'precision':>10}{'recall':>9}{'f1':>7}{'support':>9}"]
    for s, m in sorted(metrics["per_system"].items(), key=lambda kv: -kv[1]["f1"]):
        rows.append(f"{s:16}{m['precision']:>10.3f}{m['recall']:>9.3f}{m['f1']:>7.3f}{m['support']:>9}")
    return "\n".join(rows)


def top_confusions(metrics: dict, k: int = 8) -> str:
    """Largest off-diagonal cells, as a share of the true system's examples."""
    labels, m = metrics["confusion"]["labels"], metrics["confusion"]["matrix"]
    cells = []
    for i, row in enumerate(m):
        total = sum(row) or 1
        cells += [(row[j] / total, row[j], labels[i], labels[j]) for j in range(len(row)) if j != i]
    cells.sort(reverse=True)
    return "\n".join(f"  {t:>14} → {p:<14} {share:6.1%}  ({n})" for share, n, t, p in cells[:k])
