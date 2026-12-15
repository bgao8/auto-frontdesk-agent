"""The committed chat-style test set (#28) keeps its shape: stratified, traceable, short."""

from collections import Counter

import pytest

from frontdesk.triage import chatset
from frontdesk.triage.labels import SYSTEMS

pytestmark = pytest.mark.skipif(not chatset.CHAT_PATH.exists(), reason="chat set not generated")


@pytest.fixture(scope="module")
def rows():
    return chatset.load()


def test_stratified_across_every_system(rows):
    assert Counter(r["label"] for r in rows) == {s: chatset.N_PER_SYSTEM for s in SYSTEMS}


def test_every_message_traces_to_one_source_complaint(rows):
    ids = [r["odino"] for r in rows]
    assert all(ids) and len(set(ids)) == len(ids)
    assert all(r["source_text"] for r in rows)


def test_messages_are_short_and_non_empty(rows):
    assert all(0 < len(r["message"].split()) <= chatset.MAX_MESSAGE_WORDS for r in rows)


def test_sources_are_from_the_test_years(rows):
    # Only test-split complaints (2025-26) are rewritten, so nothing overlaps training or val.
    # The CSV doesn't store the received date, so check via the ODI ids the test split holds.
    from frontdesk.triage.data import OUT_DIR, load_split

    if not (OUT_DIR / "test.csv").exists():
        pytest.skip("processed splits not built")
    test_ids = {r["odino"] for r in load_split("test")}
    assert {r["odino"] for r in rows} <= test_ids
