"""Version 24: an internal name for an account, which only the portal's administrators see.

``hosting_account_names``: who the person is, in administrators' words ("Luca, from the school"), for an account
with or without internal flags. See :mod:`bananawiki.core.flags`. Not a column of ``accounts``, whose rows the
account can download.

The DDL is frozen here: later schema changes belong in later versions.
"""

from __future__ import annotations

import sqlite3


def upgrade(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS hosting_account_names ("
        "account_id TEXT PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE, "
        "name TEXT NOT NULL)"
    )
