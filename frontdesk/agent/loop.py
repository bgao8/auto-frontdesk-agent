import json
import logging
import sqlite3
import time
from dataclasses import dataclass

import anthropic

from frontdesk import clock, config
from frontdesk.agent.prompt import build_system_prompt
from frontdesk.db.connection import transaction
from frontdesk.tools import registry
from frontdesk.tools.context import ToolContext

logger = logging.getLogger(__name__)

MAX_STEPS = 8
MAX_TOKENS = 16000
EFFORT = "medium"
FALLBACK_TEXT = "Sorry, I'm having trouble right now. Someone from the shop will follow up shortly."


@dataclass
class TurnResult:
    turn_id: int
    status: str
    final_text: str | None
    steps: int
    input_tokens: int
    output_tokens: int


class TurnFailed(Exception):
    """Something went wrong that the model can't fix. The turn ends with 
    FALLBACK_TEXT."""


def _start_turn(conn, conversation_id: int, client_message_id: str) -> tuple[int, bool]:
    """Create the turn. If this message was already sent, return the existing turn instead.
    Returns (turn_id, is_duplicate)."""
    now = clock.to_db(clock.now())
    try:
        turn_id = conn.execute(
            """INSERT INTO turns (conversation_id, client_message_id, status, created_at, started_at)
            VALUES (?, ?, 'running', ?, ?)""", (conversation_id, client_message_id, now, now),
        ).lastrowid
        return turn_id, False
    except sqlite3.IntegrityError:
        row = conn.execute(
            "SELECT id FROM turns WHERE conversation_id = ? AND client_message_id = ?",
            (conversation_id, client_message_id),
        ).fetchone()
        return row["id"], True

def _turn_from_db(conn, turn_id: int) -> TurnResult:
    row = conn.execute("SELECT * FROM turns WHERE id = ?", (turn_id,)).fetchone()
    return TurnResult(turn_id, row["status"], row["final_text"], row["steps"],
                      row["input_tokens"], row["output_tokens"])

def _with_sent_at(text: str, sent_at: str) -> dict:
    """The customer's message as the model sees it: when it was sent, then their exact words.

    Without times, the model assumes the whole chat is happening now, and calls a booking made
    hours ago a mistake because its time has passed. The time is its own block, so it stays apart
    from what the customer typed. It's added when sending and never saved.
    """
    return {"role": "user", "content": [
        {"type": "text", "text": f"<sent_at>{clock.from_db(sent_at):%a %b %-d, %-I:%M %p}</sent_at>"},
        {"type": "text", "text": text},
    ]}

def _load_history(conn, conversation_id: int) -> list[dict]:
    # turns.created_at is when the message arrived; messages.created_at is when the turn finished.
    rows = conn.execute(
        """SELECT m.role, m.author, m.content_json, COALESCE(t.created_at, m.created_at) AS sent_at
           FROM messages m LEFT JOIN turns t ON t.id = m.turn_id
           WHERE m.conversation_id = ? ORDER BY m.seq""",
        (conversation_id,),
    ).fetchall()
    return [
        _with_sent_at(json.loads(r["content_json"]), r["sent_at"]) if r["author"] == "customer"
        else {"role": r["role"], "content": json.loads(r["content_json"])}
        for r in rows
    ]

def _save_messages(conn, conversation_id: int, turn_id: int, new: list[tuple[str, dict]]) -> None:
    """new = [(author, message)], appended after the conversation's last seq."""
    next_seq = conn.execute("SELECT COALESCE(MAX(seq), -1) + 1 FROM messages WHERE conversation_id = ?", 
                            (conversation_id,)).fetchone()[0]
    now = clock.to_db(clock.now())
    conn.executemany(
          """INSERT INTO messages (conversation_id, turn_id, seq, role, author,
    content_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)""", 
    [(conversation_id, turn_id, next_seq + i, msg["role"], author,
    json.dumps(msg["content"]), now)
        for i, (author, msg) in enumerate(new)],
    )

def _call_model(conn, client, turn_id: int, step: int, system: list[dict], messages: list[dict]):
    started = time.monotonic()
    try:
        response = client.messages.create(
            model=config.AGENT_MODEL,
            max_tokens=MAX_TOKENS,
            system=system,
            tools=registry.tool_schemas(),
            messages=messages,
            output_config={"effort": EFFORT},
        )
    except anthropic.APIError as e:
        _log_model_call(conn, turn_id, step, None, started, error=str(e))
        raise TurnFailed(f"model call failed: {e}") from e 
    _log_model_call(conn, turn_id, step, response, started)
    return response

def _input_tokens(usage) -> int:
    return usage.input_tokens + (usage.cache_read_input_tokens or 0) + (usage.cache_creation_input_tokens or 0)

def _log_model_call(conn, turn_id, step, response, started, error=None) -> None:
    conn.execute(
        """INSERT INTO model_calls (turn_id, step, model, stop_reason, input_tokens, 
            output_tokens, latency_ms, response_json, error, created_at) 
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (turn_id, step, config.AGENT_MODEL,
        response.stop_reason if response else None,
        _input_tokens(response.usage) if response else None,
        response.usage.output_tokens if response else None,
        int((time.monotonic() - started) * 1000),
        response.to_json() if response else None,
        error, clock.to_db(clock.now())),
    )

def _run_tools(conn, ctx: ToolContext, response, step: int) -> tuple[list[dict], bool]:
    """Run every tool_use block. Returns (tool_result blocks, whether any tool had a bug)."""
    results = []
    had_bug = False
    for block in response.content:
        if block.type != "tool_use":
            continue
        outcome = registry.execute(conn, ctx, block.name, block.input, block.id, step)
        results.append({
            "type": "tool_result",
            "tool_use_id": block.id,
            "content": outcome.content,
            "is_error": outcome.is_error,
        })
        had_bug = had_bug or outcome.error_kind == "bug"
    return (results, had_bug)

def _assistant_message(response) -> dict:
    return {"role": "assistant", "content": [b.to_dict(mode="json") for b in response.content]}

def _fallback_message() -> dict:
    return {"role": "assistant", "content": [{"type": "text", "text": FALLBACK_TEXT}]}

def _add_fallback(new: list[tuple[str, dict]]) -> None:
    """Make sure the saved history ends with the fallback the customer actually saw."""
    if new[-1][1]["role"] == "assistant":
        new[-1] = ("agent", _fallback_message())
    else:
        new.append(("agent", _fallback_message()))

def run_turn(conn, client, conversation_id: int, customer_text: str, client_message_id: str) -> TurnResult:
    convo = conn.execute(
        "SELECT shop_id, customer_id FROM conversations WHERE id = ?", (conversation_id,)
    ).fetchone()

    if convo is None:
        raise ValueError(f"No conversation {conversation_id}")

    turn_id, duplicate = _start_turn(conn, conversation_id, client_message_id)
    if duplicate:
        return _turn_from_db(conn, turn_id)

    ctx = ToolContext(shop_id=convo["shop_id"], customer_id=convo["customer_id"], turn_id=turn_id)
    history = _load_history(conn, conversation_id)
    new = [("customer", {"role": "user", "content": customer_text})]  # saved as the customer wrote it
    sent_at = conn.execute("SELECT created_at FROM turns WHERE id = ?", (turn_id,)).fetchone()["created_at"]
    history.append(_with_sent_at(customer_text, sent_at))
    steps = input_tokens = output_tokens = 0
    final_text, error, status = None, None, "running"

    try:
        system = build_system_prompt(conn, ctx)
        for step in range(1, MAX_STEPS + 1):
            steps = step
            response = _call_model(conn, client, turn_id, step, system, history + [m for _, m in new[1:]])
            input_tokens += _input_tokens(response.usage)
            output_tokens += response.usage.output_tokens

            if response.stop_reason == "tool_use":
                new.append(("agent", _assistant_message(response)))
                results, had_bug = _run_tools(conn, ctx, response, step)   
                new.append(("tool", {"role": "user", "content": results}))
                if had_bug:
                    raise TurnFailed("A tool crashed")
                
            elif response.stop_reason == "end_turn":
                new.append(("agent", _assistant_message(response)))
                final_text = "".join(b.text for b in response.content if b.type == "text").strip()
                if not final_text:
                    raise TurnFailed("Model ended turn with no text")
                status = "done"
                break
            
            else:
                raise TurnFailed(f"Unexpected stop_reason {response.stop_reason!r}")

        else:
            raise TurnFailed(f"No final answer after {MAX_STEPS} steps")

    except TurnFailed as e:
        logger.warning("turn %s failed: %s", turn_id, e)
        final_text, error, status = FALLBACK_TEXT, str(e), "failed"
        _add_fallback(new)

    except Exception as e:
        logger.exception("turn %s crashed", turn_id)
        status, error, final_text = "failed", f"{type(e).__name__}: {e}", FALLBACK_TEXT
        _add_fallback(new)

    with transaction(conn):
        _save_messages(conn, conversation_id, turn_id, new)
        conn.execute(
            """UPDATE turns SET status = ?, steps = ?, input_tokens = ?, output_tokens = ?,
            final_text = ?, error = ?, finished_at = ?
            WHERE id = ?""", (status, steps, input_tokens, output_tokens, final_text, error, clock.to_db(clock.now()), turn_id,)
        )
        return _turn_from_db(conn, turn_id)