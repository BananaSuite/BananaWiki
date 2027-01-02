"""Version 23: internal flags, labels on accounts that only the portal's administrators see.

``hosting_flags`` are the flags (a name, a description and a badge colour), ``hosting_account_flags`` which
account has which. See :mod:`bananawiki.core.flags`.

The DDL is frozen here: later schema changes belong in later versions.
"""

from __future__ import annotations

import sqlite3


def upgrade(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS hosting_flags ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "name TEXT NOT NULL COLLATE NOCASE UNIQUE, "
        "description TEXT NOT NULL DEFAULT '', "
        "color TEXT NOT NULL DEFAULT 'neutral')"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS hosting_account_flags ("
        "account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE, "
        "flag_id INTEGER NOT NULL REFERENCES hosting_flags(id) ON DELETE CASCADE, "
        "PRIMARY KEY (account_id, flag_id))"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS ix_account_flags_flag ON hosting_account_flags (flag_id)")
