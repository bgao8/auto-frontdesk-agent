"""Decides which conversation a customer's message belongs in, so an old chat isn't picked up by accident."""

import sqlite3
from datetime import timedelta

from frontdesk import clock
from frontdesk.db.connection import transaction

IDLE_LIMIT = timedelta(hours=6)


def for_message(conn: sqlite3.Connection, conversation_id: int, message_id: str, resume: bool = False) -> int:
    """The conversation this message should run in: usually the same one.

    After IDLE_LIMIT without a message, the old conversation is closed and a new one is started,
    unless the customer chose to `resume` it. The caller must already have checked that the
    conversation exists and belongs to this customer.
    """
    with transaction(conn):
        convo = conn.execute(
            """SELECT c.*, COALESCE(MAX(t.created_at), c.created_at) AS last_active
                FROM conversations c LEFT JOIN turns t ON t.conversation_id = c.id
                WHERE c.id = ?""",
            (conversation_id,),
        ).fetchone()

        # A resent message goes back to the turn it already has, however old, so it never runs twice.
        # Search all of the customer's conversations: if the reply that started a new one was lost,
        # the browser still sends the old id.
        resend = conn.execute(
            """SELECT t.conversation_id
                FROM turns t JOIN conversations c ON c.id = t.conversation_id
                WHERE t.client_message_id = ? AND c.customer_id = ?""",
            (message_id, convo["customer_id"]),
        ).fetchone()
        if resend:
            return resend["conversation_id"]

        now = clock.now()
        idle = now - clock.from_db(convo["last_active"])
        if convo["status"] == "open" and idle < IDLE_LIMIT:
            return conversation_id

        if resume:
            conn.execute("UPDATE conversations SET status = 'open' WHERE id = ?", (conversation_id,))
            return conversation_id

        conn.execute("UPDATE conversations SET status = 'closed' WHERE id = ?", (conversation_id,))
        return conn.execute(
            "INSERT INTO conversations (shop_id, customer_id, channel, created_at) VALUES (?, ?, ?, ?)",
            (convo["shop_id"], convo["customer_id"], convo["channel"], clock.to_db(now)),
        ).lastrowid
