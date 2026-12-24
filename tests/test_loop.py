"""run_turn: what the model is sent, and what gets saved. A fake client records each request."""
import copy
import json

import pytest
from anthropic.types import Message, TextBlock, ToolUseBlock, Usage

from frontdesk import clock
from frontdesk.agent.loop import run_turn
from frontdesk.db import connection, seed


def _msg(content, stop_reason):
    return Message(id="msg_fake", type="message", role="assistant", model="fake", content=content,
                   stop_reason=stop_reason, stop_sequence=None, usage=Usage(input_tokens=1, output_tokens=1))


def reply(text):
    return _msg([TextBlock(type="text", text=text)], "end_turn")


class FakeClient:
    def __init__(self, *script):
        self.script, self.sent, self.messages = list(script), [], self

    def create(self, **kwargs):
        self.sent.append(copy.deepcopy(kwargs["messages"]))
        return self.script.pop(0)


@pytest.fixture
def conn(tmp_path):
    with clock.frozen("2026-12-03T08:00"):
        db = connection.connect(tmp_path / "test.db")
        connection.init_schema(db)
        seed.seed(db)
        db.execute("INSERT INTO conversations (shop_id, customer_id, created_at) VALUES (1, 1, '2026-12-03T08:00:00')")
        yield db
    db.close()


def say(conn, client, text, at, message_id):
    with clock.frozen(at):
        return run_turn(conn, client, 1, text, message_id)


def stamped(time, text):
    return {"role": "user", "content": [{"type": "text", "text": f"<sent_at>{time}</sent_at>"}, {"type": "text", "text": text}]}


def test_each_message_carries_its_own_time_and_replays_the_same(conn):
    client = FakeClient(reply("Booked."), reply("It has passed."))
    say(conn, client, "Book 10:30", "2026-12-03T08:00", "a")
    say(conn, client, "Still on?", "2026-12-03T12:51", "b")
    first, second = client.sent
    assert first == [stamped("Thu Dec 3, 8:00 AM", "Book 10:30")]
    assert second[0] == first[0]
    assert second[2] == stamped("Thu Dec 3, 12:51 PM", "Still on?")
    assert len(second) == 3


def test_saved_text_is_exactly_what_the_customer_wrote(conn):
    say(conn, FakeClient(reply("Hi")), "Hello", "2026-12-03T08:00", "a")
    rows = conn.execute("SELECT author, content_json FROM messages ORDER BY seq").fetchall()
    assert [r["author"] for r in rows] == ["customer", "agent"]
    assert json.loads(rows[0]["content_json"]) == "Hello"
    assert not any("sent_at" in r["content_json"] for r in rows)


def test_agent_and_tool_messages_are_replayed_unchanged(conn):
    call = _msg([ToolUseBlock(type="tool_use", id="toolu_1", name="list_my_bookings", input={})], "tool_use")
    client = FakeClient(call, reply("One booking."), reply("Yes."))
    say(conn, client, "My bookings?", "2026-12-03T08:00", "a")
    say(conn, client, "Sure?", "2026-12-03T08:01", "b")
    _, step2, turn2 = client.sent
    assert [m["role"] for m in step2] == ["user", "assistant", "user"]
    assert step2[1]["content"][0]["type"] == "tool_use"
    assert step2[2]["content"][0]["type"] == "tool_result"
    assert turn2[:3] == step2


def test_failed_turn_keeps_a_valid_history(conn):
    client = FakeClient(_msg([TextBlock(type="text", text="cut")], "max_tokens"), reply("Back."))
    assert say(conn, client, "Hello", "2026-12-03T08:00", "a").status == "failed"
    say(conn, client, "Again", "2026-12-03T08:05", "b")
    assert [m["role"] for m in client.sent[1]] == ["user", "assistant", "user"]
