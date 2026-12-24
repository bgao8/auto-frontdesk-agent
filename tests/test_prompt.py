"""The per-turn context block: does the model get told when time has passed?"""
import pytest

from frontdesk import clock
from frontdesk.agent.prompt import build_system_prompt
from frontdesk.db import connection, seed
from frontdesk.tools.context import ToolContext

START = "2026-12-03T08:00"


@pytest.fixture
def conn(tmp_path):
    with clock.frozen(START):
        db = connection.connect(tmp_path / "test.db")
        connection.init_schema(db)
        seed.seed(db)
        for _ in range(2):  # two conversations
            db.execute("INSERT INTO conversations (shop_id, customer_id, created_at) VALUES (1, 1, ?)", (clock.to_db(clock.now()),))
        yield db
    db.close()


def context(conn, conversation_id, at):
    """Start a turn at `at` and return its context block."""
    with clock.frozen(at):
        n = conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0]
        turn_id = conn.execute(
            "INSERT INTO turns (conversation_id, client_message_id, status, created_at) VALUES (?, ?, 'running', ?)",
            (conversation_id, f"m{n}", clock.to_db(clock.now()))).lastrowid
        return build_system_prompt(conn, ToolContext(1, 1, turn_id))[1]["text"]


def test_long_gap_is_stated(conn):
    assert "Previous message" not in context(conn, 1, "2026-12-03T08:00")  # first message
    assert "Previous message" not in context(conn, 1, "2026-12-03T08:29")
    assert "Previous message: Thursday 2026-12-03 08:29" in context(conn, 1, "2026-12-03T12:51")
    assert "Previous message" not in context(conn, 1, "2026-12-03T12:52")  # back to a normal pace


def test_gap_ignores_other_conversations(conn):
    context(conn, 1, "2026-12-03T08:00")
    assert "Previous message" not in context(conn, 2, "2026-12-03T12:51")


def test_no_turn_yet(conn):
    assert "Previous message" not in build_system_prompt(conn, ToolContext(1, 1))[1]["text"]
