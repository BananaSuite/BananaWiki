"""Schema version 31: accounts the hosting portal's administrators made, which never use a password.

``users.sso_only``: 1 for an account created from the portal (**Portal admin → an account → Connected
accounts**). It has no password and opens only through the portal's sign-in; its holder cannot give it
one while the portal signs in here, so a borrowed session or a guessed password never becomes a second way
in around the portal. An administrator of this wiki who sets a password makes it an ordinary account (0).

The DDL is frozen here: later schema changes belong in later versions.
"""

from __future__ import annotations

import sqlite3

from ...core.sqlite import add_columns


def upgrade(conn: sqlite3.Connection) -> None:
    add_columns(conn, "users", {"sso_only": "INTEGER NOT NULL DEFAULT 0"})
