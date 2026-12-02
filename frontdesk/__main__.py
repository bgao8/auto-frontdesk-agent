"""CLI entry point: python -m frontdesk <command>."""

import argparse

from frontdesk import clock, config
from frontdesk.db import connection, seed


def cmd_db_reset(args: argparse.Namespace) -> None:
    connection.delete_db_files()
    conn = connection.connect()
    connection.init_schema(conn)
    seed.seed(conn)
    print(f"Reset {config.DB_PATH} (clock: {clock.to_db(clock.now())})")
    cmd_db_info(args, conn)


def cmd_db_info(args: argparse.Namespace, conn=None) -> None:
    conn = conn or connection.connect()
    for table, count in seed.summary(conn).items():
        print(f"  {table:<20} {count}")


def cmd_chat(args: argparse.Namespace) -> None:
    """Text the agent as a seeded customer. One conversation per session; empty line or Ctrl-D quits."""
    import uuid

    import anthropic

    from frontdesk.agent.loop import run_turn

    conn = connection.connect()
    customer = conn.execute(
        "SELECT id, shop_id, name FROM customers WHERE phone = ?", (args.phone,)
    ).fetchone()
    if customer is None:
        raise SystemExit(f"No customer with phone {args.phone} (try `db reset`).")
    conversation_id = conn.execute(
        "INSERT INTO conversations (shop_id, customer_id, channel, created_at) VALUES (?, ?, 'cli', ?)",
        (customer["shop_id"], customer["id"], clock.to_db(clock.now())),
    ).lastrowid
    client = anthropic.Anthropic()

    print(f"Chatting as {customer['name']} (conversation {conversation_id}, clock {clock.to_db(clock.now())})")
    while True:
        try:
            text = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not text:
            break
        result = run_turn(conn, client, conversation_id, text, client_message_id=str(uuid.uuid4()))
        print(f"\nshop> {result.final_text}")
        print(f"      [turn {result.turn_id} {result.status} | {result.steps} steps | "
              f"{result.input_tokens} in / {result.output_tokens} out]")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="frontdesk", description="Front-desk agent for Main Street Auto.")
    commands = parser.add_subparsers(dest="command", required=True)

    db = commands.add_parser("db", help="manage the local SQLite database")
    db_commands = db.add_subparsers(dest="db_command", required=True)
    db_commands.add_parser("reset", help="delete the DB, recreate the schema, load seed data").set_defaults(func=cmd_db_reset)
    db_commands.add_parser("info", help="show row counts per table").set_defaults(func=cmd_db_info)

    chat = commands.add_parser("chat", help="text the agent as a seeded customer")
    chat.add_argument("--phone", default="+1-555-0103", help="customer phone (default: Tom Reilly, 2017 F-150)")
    chat.set_defaults(func=cmd_chat)

    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
