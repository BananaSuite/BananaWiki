"""Schema version 33: an internal name for an account, which only administrators see.

``user_internal_names``: who the person is, in administrators' words ("Luca, from the school"), for an account
with or without internal flags. See :mod:`bananawiki.core.flags`.

The DDL is frozen here: later schema changes belong in later versions.
"""

from __future__ import annotations

import sqlite3


def upgrade(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS user_internal_names ("
        "user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, "
        "name TEXT NOT NULL)"
    )
