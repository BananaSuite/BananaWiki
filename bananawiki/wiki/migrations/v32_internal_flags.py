"""Schema version 32: internal flags, labels on accounts that only administrators see.

``internal_flags`` are the flags (a name, a description and a badge colour), ``user_internal_flags`` which
account has which. See :mod:`bananawiki.core.flags`.

The DDL is frozen here: later schema changes belong in later versions.
"""

from __future__ import annotations

import sqlite3


def upgrade(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS internal_flags ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "name TEXT NOT NULL COLLATE NOCASE UNIQUE, "
        "description TEXT NOT NULL DEFAULT '', "
        "color TEXT NOT NULL DEFAULT 'neutral')"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS user_internal_flags ("
        "user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
        "flag_id INTEGER NOT NULL REFERENCES internal_flags(id) ON DELETE CASCADE, "
        "PRIMARY KEY (user_id, flag_id))"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_user_internal_flags_flag ON user_internal_flags(flag_id)")
