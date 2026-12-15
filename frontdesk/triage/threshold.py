"""Confidence cutoff τ for the triage tool, and a calibration check (owner-written val, 2024).

The agent trusts the classifier only when its top probability is at least τ. Below that, the
triage tool tells the agent to ask one follow-up question instead of suggesting a service.

Raising τ trades coverage (share of customers who get a suggestion right away) for accuracy on
those suggestions. For a cutoff τ, "accuracy when confident" is measured, not derived:

    acc(τ) = (# confident AND correct) / (# confident) = P(correct | top probability >= τ)

TAU is a decision, not something this script picks. It's 0.5 because that's the lowest round
cutoff with acc(τ) >= TARGET_ACCURACY on owner-written val (0.45 gives 89.9%, 0.5 gives 90.8%).
A higher cutoff would only send more customers to a follow-up question. The script reports the
trade-off and checks that TAU still meets the target.

Calibration: when the model says 0.7, is it right about 70% of the time? If it were perfectly
calibrated, acc(τ) would equal the group's average confidence, E[p | p >= τ]; the report shows
both so the gap is visible.
"""

import matplotlib

matplotlib.use("Agg")  # write image files; no window
import matplotlib.pyplot as plt
import numpy as np

from frontdesk.triage import evaluate, tfidf
from frontdesk.triage.data import load_split

TAU = 0.5  # decided: lowest round cutoff with >= 90% accuracy on confident answers (see docstring)
TARGET_ACCURACY = 0.90  # decided: when the tool suggests a service, it's right at least 9 times in 10
SELECT_ON = "owner"  # same val subset used to choose the model
TABLE_TAUS = [0.3, 0.4, 0.45, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95]
CALIBRATION_EDGES = [0.0, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 1.0]
FIGURES_DIR = evaluate.RESULTS_DIR / "figures"


def run() -> str:
    """Score the saved model on val, report coverage vs accuracy and calibration, save figures."""
    top, correct = _confidences()
    table = [_at_cutoff(top, correct, t) for t in TABLE_TAUS]
    chosen = _at_cutoff(top, correct, TAU)
    bins = _calibration(top, correct)
    ece = _expected_calibration_error(bins, len(top))

    curve_path = _plot_coverage_curve(top, correct, TAU)
    reliability_path = _plot_reliability(bins)

    evaluate.save("threshold_val", {
        "split": "val", "selected_on": SELECT_ON, "n": len(top),
        "overall_accuracy": float(correct.mean()),
        "tau": TAU, "target_accuracy": TARGET_ACCURACY,
        "meets_target": chosen["accuracy_confident"] >= TARGET_ACCURACY,
        "at_tau": chosen, "table": table,
        "calibration": bins, "expected_calibration_error": ece,
    })
    return _report(top, correct, TAU, table, chosen, bins, ece, [curve_path, reliability_path])


# --- Data ---------------------------------------------------------------------------------------

def _confidences() -> tuple[np.ndarray, np.ndarray]:
    """For each owner-written val complaint: the model's top probability, and whether that
    top guess was the true system."""
    val = [r for r in load_split("val") if r["source"] == SELECT_ON]
    pipe = tfidf.load()
    probs = pipe.predict_proba([r["text"] for r in val])  # shape (n complaints, 12 systems)
    predicted = pipe.classes_[probs.argmax(axis=1)]
    correct = predicted == np.array([r["label"] for r in val])
    return probs.max(axis=1), correct


# --- Coverage vs accuracy -----------------------------------------------------------------------

def _at_cutoff(top: np.ndarray, correct: np.ndarray, tau: float) -> dict:
    """Split complaints at tau: how many the model answers (coverage), how often it's right on
    each side, and what the confident side's accuracy would be if the model were calibrated."""
    confident = top >= tau
    return {
        "tau": tau,
        "coverage": float(confident.mean()),
        # acc(τ) = P(correct | p >= τ): confident-and-correct / confident
        "accuracy_confident": float(correct[confident].mean()) if confident.any() else None,
        # E[p | p >= τ]: equals accuracy_confident only if the model is perfectly calibrated
        "avg_confidence_confident": float(top[confident].mean()) if confident.any() else None,
        "accuracy_unsure": float(correct[~confident].mean()) if (~confident).any() else None,
    }


# --- Calibration --------------------------------------------------------------------------------

def _calibration(top: np.ndarray, correct: np.ndarray) -> list[dict]:
    """Group complaints by top probability; per group, average confidence vs actual accuracy.
    Perfect calibration: the two match in every group."""
    bins = []
    for lo, hi in zip(CALIBRATION_EDGES, CALIBRATION_EDGES[1:]):
        in_bin = (top >= lo) & ((top < hi) if hi < 1.0 else (top <= hi))
        if in_bin.any():
            bins.append({"low": lo, "high": hi, "n": int(in_bin.sum()),
                         "avg_confidence": float(top[in_bin].mean()), "accuracy": float(correct[in_bin].mean())})
    return bins


def _expected_calibration_error(bins: list[dict], n: int) -> float:
    """Average gap between confidence and accuracy, weighted by how many complaints are in each
    bin. 0 = perfectly calibrated."""
    return sum(b["n"] / n * abs(b["accuracy"] - b["avg_confidence"]) for b in bins)


# --- Figures ------------------------------------------------------------------------------------

def _plot_coverage_curve(top: np.ndarray, correct: np.ndarray, tau: float):
    taus = np.linspace(0.0, 0.99, 100)
    points = [_at_cutoff(top, correct, t) for t in taus]
    coverage = [p["coverage"] for p in points]
    accuracy = [p["accuracy_confident"] for p in points]
    chosen = _at_cutoff(top, correct, tau)

    fig, ax = plt.subplots(figsize=(6, 4.5))
    ax.plot(coverage, accuracy)
    ax.scatter([chosen["coverage"]], [chosen["accuracy_confident"]], zorder=3)
    ax.annotate(f"τ = {tau}: {chosen['coverage']:.0%} answered, {chosen['accuracy_confident']:.1%} right",
                (chosen["coverage"], chosen["accuracy_confident"]), textcoords="offset points", xytext=(-200, 10))
    ax.axhline(TARGET_ACCURACY, linestyle="--", linewidth=1)
    ax.set_xlabel("Coverage (share of customers given a suggestion right away)")
    ax.set_ylabel("Accuracy on those suggestions")
    ax.set_title("Confidence cutoff: accuracy vs coverage (owner-written val)")
    ax.grid(alpha=0.3)
    return _save(fig, "threshold_coverage_curve.png")


def _plot_reliability(bins: list[dict]):
    fig, ax = plt.subplots(figsize=(5, 5))
    ax.plot([0, 1], [0, 1], linestyle="--", linewidth=1, label="perfectly calibrated")
    ax.plot([b["avg_confidence"] for b in bins], [b["accuracy"] for b in bins], marker="o", label="model")
    ax.set_xlabel("Model's top probability (average per bin)")
    ax.set_ylabel("Actual accuracy in that bin")
    ax.set_title("Reliability diagram (owner-written val)")
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.legend()
    ax.grid(alpha=0.3)
    return _save(fig, "threshold_reliability.png")


def _save(fig, name: str):
    FIGURES_DIR.mkdir(parents=True, exist_ok=True)
    path = FIGURES_DIR / name
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return path


# --- Report -------------------------------------------------------------------------------------

def _report(top, correct, tau, table, chosen, bins, ece, figures) -> str:
    out = [f"{SELECT_ON}-written val: {len(top):,} complaints, overall accuracy {correct.mean():.3f}\n",
           "   tau   coverage   acc if confident   (if calibrated)   acc if unsure"]
    for row in table:
        mark = "  ←" if row["tau"] == tau else ""
        out.append(f"  {row['tau']:4.2f}   {row['coverage']:7.1%}   {row['accuracy_confident']:>14.1%}"
                   f"   {row['avg_confidence_confident']:>13.1%}   {row['accuracy_unsure']:>13.1%}{mark}")
    met = "meets" if chosen["accuracy_confident"] >= TARGET_ACCURACY else "DOES NOT meet"
    out.append(f"\nτ = {tau}: {met} the {TARGET_ACCURACY:.0%} target for accuracy if confident.")
    out.append(f"  {chosen['coverage']:.1%} get a suggestion, {chosen['accuracy_confident']:.1%} of those are right; "
               f"{1 - chosen['coverage']:.1%} get a follow-up.")
    out.append(f"  A calibrated model would be right {chosen['avg_confidence_confident']:.1%} of the time on the same "
               "group (its average confidence); the difference is underconfidence.")

    out.append("\nCalibration (top probability vs actual accuracy):\n     bin         n   confidence   accuracy")
    for b in bins:
        out.append(f"  {b['low']:.2f}-{b['high']:.2f}  {b['n']:6d}      {b['avg_confidence']:.3f}      {b['accuracy']:.3f}")
    out.append(f"Expected calibration error: {ece:.3f}  (accuracy above confidence = underconfident)")
    out.append("\nFigures: " + ", ".join(str(p.relative_to(evaluate.ROOT)) for p in figures))
    return "\n".join(out)
