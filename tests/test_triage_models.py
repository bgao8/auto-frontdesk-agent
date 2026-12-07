import pytest

from frontdesk.triage.evaluate import any_match, evaluate
from frontdesk.triage.keywords import KeywordClassifier


def test_keyword_rules_pick_the_highest_scoring_system():
    kw = KeywordClassifier().fit(["x"] * 3, ["engine", "engine", "brakes"])
    assert kw.predict(["my brakes grind when braking", "the headlights flicker",
                       "the transmission slips when it shifts"]) == ["brakes", "lighting", "powertrain"]


def test_keyword_ties_and_misses_fall_back_to_the_most_common_system():
    kw = KeywordClassifier().fit(["x"] * 3, ["engine", "engine", "brakes"])
    assert kw.predict(["it makes a weird noise sometimes"]) == ["engine"]
    assert kw.coverage == 0.0


def test_keyword_matches_whole_words_only():
    kw = KeywordClassifier().fit(["x"], ["engine"])
    assert kw.scores("the seatbelt latch")["body_safety"] == 2
    assert kw.scores("absolutely fine")["brakes"] == 0  # "abs" inside a word doesn't count


def test_evaluate_reports_accuracy_macro_f1_and_confusion():
    m = evaluate(["brakes", "brakes", "engine", "steering"], ["brakes", "engine", "engine", "steering"])
    assert m["accuracy"] == 0.75
    assert m["per_system"]["brakes"]["recall"] == 0.5
    i, j = m["confusion"]["labels"].index("brakes"), m["confusion"]["labels"].index("engine")
    assert m["confusion"]["matrix"][i][j] == 1
    # macro-F1 averages only over systems, each counted equally (absent systems score 0 here)
    assert 0 < m["macro_f1"] < m["accuracy"]


def test_any_match_counts_a_prediction_matching_any_true_system():
    assert any_match(["brakes|steering", "engine|fuel"], ["steering", "powertrain"]) == pytest.approx(0.5)
