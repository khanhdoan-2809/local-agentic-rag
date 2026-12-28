"""local-rag-admin: commands that need the rag_admin database user."""

from __future__ import annotations

import argparse

from sqlalchemy.exc import DBAPIError

from rag_shared.auth.service import delete_ended_sessions
from rag_shared.db import create_db_engine

from .config import Settings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="local-rag-admin", description="Admin commands for the accounts database"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    auth = commands.add_parser(
        "auth", help="Look after the logins in PostgreSQL (needs DATABASE_URL)"
    )
    auth_commands = auth.add_subparsers(dest="auth_command", required=True)
    auth_commands.add_parser(
        "cleanup",
        help="Delete logins that ended more than a day ago, with their refresh tokens",
    )

    return parser


def main() -> None:
    build_parser().parse_args()  # `auth cleanup` is the only command so far
    _clean_up_logins()


def _clean_up_logins() -> None:
    """Only saves space. An expired login is refused anyway."""

    engine = create_db_engine(Settings.from_env().database_url)

    if engine is None:
        raise SystemExit(
            "`local-rag-admin auth` works on the accounts database: set DATABASE_URL."
        )

    try:
        deleted = delete_ended_sessions(engine)
    except DBAPIError as exc:
        raise SystemExit(
            f"PostgreSQL: {exc.orig}\n"
            "If this is about permissions: rag_admin may delete logins, rag_chat may not."
        ) from None

    print(f"Deleted {deleted} ended logins.")


if __name__ == "__main__":
    main()
