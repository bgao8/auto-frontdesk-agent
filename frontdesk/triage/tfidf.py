"""TF-IDF + logistic regression: the main model.

TF-IDF turns each message into a long sparse vector: one entry per word or two-word phrase,
weighted up when it's frequent in this message and down when it's common across all messages
("the", "car"). Word order beyond two-word phrases is ignored (bag of words).
Logistic regression (multinomial / softmax) learns one weight per (phrase, system); a message's
score for a system is the sum of its phrases' weights, turned into probabilities by softmax.
"""

from pathlib import Path

import joblib
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline

ROOT = Path(__file__).resolve().parents[2]
MODEL_PATH = ROOT / "models" / "triage" / "tfidf_lr.joblib"


def build(C: float = 1.0, class_weight: str | None = "balanced") -> Pipeline:
    return Pipeline([
        ("tfidf", TfidfVectorizer(
            lowercase=True,
            ngram_range=(1, 2),    # single words and two-word phrases ("grinding noise")
            min_df=5,              # ignore phrases seen in fewer than 5 training complaints
            max_features=200_000,
            sublinear_tf=True,     # 10 mentions of "brake" ≠ 10× the evidence of one
            strip_accents="unicode",
        )),
        ("lr", LogisticRegression(
            C=C,                   # inverse regularization strength: smaller = simpler model
            class_weight=class_weight,  # "balanced": errors on rare systems cost more
            max_iter=2000,
        )),
    ])


def top_features(pipe: Pipeline, k: int = 12) -> dict[str, list[str]]:
    """Phrases with the largest positive weight for each system: what the model relies on."""
    vocab = np.array(pipe.named_steps["tfidf"].get_feature_names_out())
    lr = pipe.named_steps["lr"]
    return {cls: vocab[np.argsort(lr.coef_[i])[::-1][:k]].tolist() for i, cls in enumerate(lr.classes_)}


def save(pipe: Pipeline, path: Path = MODEL_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(pipe, path)
    return path


def load(path: Path = MODEL_PATH) -> Pipeline:
    return joblib.load(path)
