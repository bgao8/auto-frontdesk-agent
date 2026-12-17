"""Scoring for the LLM zero-shot comparison (#31). No model calls."""

import pytest

zeroshot = pytest.importorskip("frontdesk.triage.zeroshot")


def test_paired_counts_only_messages_where_one_model_is_right():
    labels = ["brakes", "engine", "fuel", "steering"]
    tfidf = ["brakes", "engine", "engine", "brakes"]
    llm = ["brakes", "fuel", "fuel", "engine"]
    assert zeroshot._paired(labels, tfidf, llm) == {"only_tfidf_right": 1, "only_llm_right": 1, "p_value": 1.0}


def test_same_starting_job_counts_as_right_but_a_failed_call_does_not():
    scored = zeroshot._score(["fuel", "engine"], ["engine", None])
    assert scored["metrics"]["accuracy"] == 0
    assert scored["service_accuracy"] == 0.5  # fuel and engine both start with a diagnostic
