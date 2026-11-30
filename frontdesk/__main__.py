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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="frontdesk", description="Front-desk agent for Main Street Auto.")
    commands = parser.add_subparsers(dest="command", required=True)

    db = commands.add_parser("db", help="manage the local SQLite database")
    db_commands = db.add_subparsers(dest="db_command", required=True)
    db_commands.add_parser("reset", help="delete the DB, recreate the schema, load seed data").set_defaults(func=cmd_db_reset)
    db_commands.add_parser("info", help="show row counts per table").set_defaults(func=cmd_db_info)

    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
