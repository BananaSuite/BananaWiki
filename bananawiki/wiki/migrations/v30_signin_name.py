"""Schema version 30: administrators choose what signing in through the hosting portal is called.

``site_settings.platform_signin_name``: the name on the button and in the messages. Empty, as on every
wiki after the upgrade, it is the one the portal's operator chose, or SSO.

See :mod:`bananawiki.core.signin_name`.

The DDL is frozen here: later schema changes belong in later versions.
"""

from __future__ import annotations

import sqlite3

from ...core.sqlite import add_columns


def upgrade(conn: sqlite3.Connection) -> None:
    add_columns(conn, "site_settings", {"platform_signin_name": "TEXT NOT NULL DEFAULT ''"})
