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


def cmd_eval(args: argparse.Namespace) -> None:
    """Run eval scenarios through the real agent and grade them."""
    from frontdesk.evals import runner, scenarios

    picked = scenarios.select(scenarios.load_all(), only=args.only, tags=args.tag)
    if not picked:
        raise SystemExit("No scenarios match.")
    runner.run_suite(picked, k=args.k, workers=args.workers, use_judge=not args.no_judge, label=args.label)


def cmd_triage_data(args: argparse.Namespace) -> None:
    """Download NHTSA complaints and build the classifier's train/val/test splits."""
    from frontdesk.triage import data

    print(data.run())
    print(f"Wrote {data.OUT_DIR}")


def cmd_triage_baselines(args: argparse.Namespace) -> None:
    """Keyword rules + TF-IDF/logistic regression, scored on the validation set."""
    from frontdesk.triage import baselines

    print(baselines.run())


def cmd_triage_threshold(args: argparse.Namespace) -> None:
    """Coverage vs accuracy for the confidence cutoff τ, and a calibration check, on val."""
    from frontdesk.triage import threshold

    print(threshold.run())


def cmd_triage_chatset(args: argparse.Namespace) -> None:
    """Rewrite held-out NHTSA complaints as short customer texts (the chat-style test set)."""
    from frontdesk.triage import chatset

    print(chatset.build(rebuild=args.rebuild))


def cmd_triage_holdout(args: argparse.Namespace) -> None:
    """Score the chosen model on NHTSA test, test_multi, and the chat-style set."""
    from frontdesk.triage import holdout

    print(holdout.run())


def cmd_triage_zeroshot(args: argparse.Namespace) -> None:
    """Compare the LLM zero-shot with the trained model on the same messages."""
    from frontdesk.triage import zeroshot

    print(zeroshot.run(rerun=args.rerun))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="frontdesk", description="Front-desk agent for Zoomies Auto.")
    commands = parser.add_subparsers(dest="command", required=True)

    db = commands.add_parser("db", help="manage the local SQLite database")
    db_commands = db.add_subparsers(dest="db_command", required=True)
    db_commands.add_parser("reset", help="delete the DB, recreate the schema, load seed data").set_defaults(func=cmd_db_reset)
    db_commands.add_parser("info", help="show row counts per table").set_defaults(func=cmd_db_info)

    chat = commands.add_parser("chat", help="text the agent as a seeded customer")
    chat.add_argument("--phone", default="+1-555-0103", help="customer phone (default: Tom Reilly, 2017 F-150)")
    chat.set_defaults(func=cmd_chat)

    ev = commands.add_parser("eval", help="run eval scenarios (evals/scenarios/*.yaml)")
    ev.add_argument("-k", type=int, default=1, help="trials per scenario (default 1)")
    ev.add_argument("--only", nargs="+", metavar="ID", help="run only these scenario ids")
    ev.add_argument("--tag", nargs="+", help="run only scenarios with any of these tags")
    ev.add_argument("--workers", type=int, default=4, help="trials run in parallel (default 4)")
    ev.add_argument("--no-judge", action="store_true", help="skip LLM-judge rubrics (code checks only)")
    ev.add_argument("--label", help="tag this run in runs.jsonl, e.g. 'baseline'")
    ev.set_defaults(func=cmd_eval)

    triage = commands.add_parser("triage", help="symptom classifier (NHTSA complaints)")
    triage_commands = triage.add_subparsers(dest="triage_command", required=True)
    triage_commands.add_parser("data", help="download complaints, build train/val/test splits").set_defaults(func=cmd_triage_data)
    triage_commands.add_parser("baselines", help="train keyword + TF-IDF/logistic regression, score on val").set_defaults(func=cmd_triage_baselines)
    triage_commands.add_parser("threshold", help="confidence cutoff τ: coverage vs accuracy + calibration on val").set_defaults(func=cmd_triage_threshold)
    chat_cmd = triage_commands.add_parser("chatset", help="Claude rewrites held-out complaints as short customer texts (~$1)")
    chat_cmd.add_argument("--rebuild", action="store_true", help="replace an existing chat set")
    chat_cmd.set_defaults(func=cmd_triage_chatset)
    triage_commands.add_parser("holdout", help="score the chosen model on test, test_multi, and the chat set").set_defaults(func=cmd_triage_holdout)
    zero_cmd = triage_commands.add_parser("zeroshot", help="LLM zero-shot vs the trained model (first run calls the API, ~$1)")
    zero_cmd.add_argument("--rerun", action="store_true", help="call the API again instead of using saved predictions")
    zero_cmd.set_defaults(func=cmd_triage_zeroshot)

    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
