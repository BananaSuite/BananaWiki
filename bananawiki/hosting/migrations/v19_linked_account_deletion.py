"""Version 19: what happens to an account's accounts in the wikis and apps when it is deleted.

* ``accounts.pending_deletion_linked``: ``keep`` or ``delete``, the choice an administrator made when
  scheduling the deletion, applied when maintenance carries it out. ``keep`` (the default, and what
  every deletion did before) leaves the accounts linked to it in the wikis, BananaChat and BananaGit
  in place, unlinked; ``delete`` has them deleted too (sign-out reason ``deleted_everywhere``).

The DDL is frozen here: later schema changes belong in later versions.
"""

from __future__ import annotations

import sqlite3

from ...core.sqlite import add_columns


def upgrade(conn: sqlite3.Connection) -> None:
    add_columns(conn, "accounts", {
        "pending_deletion_linked": "TEXT NOT NULL DEFAULT 'keep' CHECK(pending_deletion_linked IN ('keep', 'delete'))",
    })
