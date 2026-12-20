"""Version 20: wikis no longer have an easy mode (BM mode was removed from the wiki)."""

from __future__ import annotations

import sqlite3

from ...core.sqlite import column_names


def upgrade(conn: sqlite3.Connection) -> None:
    if "easy_wiki" in column_names(conn, "instances"):
        conn.execute("ALTER TABLE instances DROP COLUMN easy_wiki")
