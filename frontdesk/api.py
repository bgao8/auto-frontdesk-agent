"""HTTP API for the web demo: chat with the agent, read the shop calendar.

Run: uvicorn frontdesk.api:app --reload   (the React dev server proxies /api here)

Demo only, so there is no login: every request acts as one seeded customer, and the calendar
shows the whole shop. Keep it on localhost. The customer still comes from our code, never from
the request, so adding real auth later only means replacing _demo_customer().

Routes are plain `def`, so FastAPI runs each in a worker thread and a slow agent turn doesn't
block the others. Each request opens its own SQLite connection.
"""

import os
from contextlib import closing
from datetime import date
from functools import lru_cache
from typing import Annotated

import anthropic
from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from frontdesk import clock
from frontdesk.agent.loop import run_turn
from frontdesk.db import connection

DEMO_PHONE = os.environ.get("FRONTDESK_DEMO_PHONE", "+1-555-0101")  # Maria Lopez, 2020 Camry

app = FastAPI(title="Front Desk Agent")


@lru_cache
def get_client() -> anthropic.Anthropic:
    return anthropic.Anthropic()


class MessageIn(BaseModel):
    message_id: str = Field(min_length=1, max_length=100)  # made by the client; a resend reuses it
    text: str = Field(min_length=1, max_length=2000)


def _demo_customer(conn):
    row = conn.execute("SELECT id, shop_id, name FROM customers WHERE phone = ?", (DEMO_PHONE,)).fetchone()
    if row is None:
        raise HTTPException(500, f"No customer with phone {DEMO_PHONE}. Run: python -m frontdesk db reset")
    return row


@app.get("/api/me")
def get_profile() -> dict:
    with closing(connection.connect()) as conn:
        customer = _demo_customer(conn)
        vehicles = conn.execute(
            "SELECT id, year, make, model, trim FROM vehicles WHERE customer_id = ? ORDER BY id", (customer["id"],)
        ).fetchall()
        return {"name": customer["name"], "vehicles": [dict(v) for v in vehicles]}


@app.post("/api/conversations", status_code=201)
def create_conversation() -> dict:
    with closing(connection.connect()) as conn:
        customer = _demo_customer(conn)
        conversation_id = conn.execute(
            "INSERT INTO conversations (shop_id, customer_id, channel, created_at) VALUES (?, ?, 'web', ?)",
            (customer["shop_id"], customer["id"], clock.to_db(clock.now())),
        ).lastrowid
        return {"id": conversation_id}


@app.post("/api/conversations/{conversation_id}/messages")
def send_message(
    conversation_id: int, body: MessageIn, client: Annotated[anthropic.Anthropic, Depends(get_client)]
) -> dict:
    """Run one agent turn and return its reply. Waits for the whole turn (no polling)."""
    with closing(connection.connect()) as conn:
        customer = _demo_customer(conn)
        owned = conn.execute(
            "SELECT 1 FROM conversations WHERE id = ? AND customer_id = ? AND channel = 'web'",
            (conversation_id, customer["id"]),
        ).fetchone()
        if owned is None:
            raise HTTPException(404, "No such conversation.")

        turn = run_turn(conn, client, conversation_id, body.text, client_message_id=body.message_id)
        if turn.final_text is None:  # a resend of a message whose first run hasn't finished
            raise HTTPException(409, "Still working on that message.")
        return {"turn_id": turn.turn_id, "status": turn.status, "reply": turn.final_text}


@app.get("/api/appointments")
def list_appointments(
    from_day: Annotated[date, Query(alias="from")], to_day: Annotated[date, Query(alias="to")]
) -> list[dict]:
    """The shop's appointments that start in [from, to)."""
    with closing(connection.connect()) as conn:
        rows = conn.execute(
            """SELECT a.id, a.start_at, a.end_at, a.status, a.total_cents, c.name AS customer,
                      v.year || ' ' || v.make || ' ' || v.model AS vehicle
               FROM appointments a
               JOIN customers c ON c.id = a.customer_id
               LEFT JOIN vehicles v ON v.id = a.vehicle_id
               WHERE a.shop_id = ? AND a.start_at >= ? AND a.start_at < ?
               ORDER BY a.start_at, a.id""",
            (_demo_customer(conn)["shop_id"], from_day.isoformat(), to_day.isoformat()),
        ).fetchall()
        return [{**dict(row), "services": _service_names(conn, row["id"])} for row in rows]


def _service_names(conn, appointment_id: int) -> list[str]:
    return [r["name"] for r in conn.execute(
        """SELECT s.name FROM appointment_items ai JOIN services s ON s.id = ai.service_id
           WHERE ai.appointment_id = ? ORDER BY ai.start_at""",
        (appointment_id,),
    )]
