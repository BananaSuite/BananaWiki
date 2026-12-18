"""Schema version 28: passwords while a wiki takes hosting accounts only.

* ``site_settings.platform_removes_passwords`` (1 unless an administrator turns it off): while only the
  portal signs in (sign-in mode ``platform``), members have no password of their own. None can be set,
  and an account connected to the portal loses the one it had. Administrators keep theirs: the recovery
  page is their way in when the portal cannot be reached. With 0, passwords stay as they were.
* ``users.password_prompt``: 1 for an account whose password was removed that way. Once the wiki takes
  passwords again, the account is asked to set one at its next sign-in (and the flag is cleared when it
  does, or declines).

See :mod:`bananawiki.wiki.features.auth.hosting_passwords`.

The DDL is frozen here: later schema changes belong in later versions.
"""

from __future__ import annotations

import sqlite3

from ...core.sqlite import add_columns


def upgrade(conn: sqlite3.Connection) -> None:
    add_columns(conn, "site_settings", {"platform_removes_passwords": "INTEGER NOT NULL DEFAULT 1"})
    add_columns(conn, "users", {"password_prompt": "INTEGER NOT NULL DEFAULT 0"})
