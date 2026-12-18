"""Schema version 27: edits by a deleted account say so.

Deleting an account sets ``page_history.edited_by`` and ``pages.last_edited_by`` to NULL (the foreign
keys), the same value an edit made by the wiki itself has, so the page said "Last edited automatically"
and the history "no author". ``page_history.author_deleted`` and ``pages.last_editor_deleted`` (1) mark
those left by a deleted account, which the pages and the history show as "Deleted account". Edits from
before this version keep 0: nothing tells which of their NULLs were deletions.

The DDL is frozen here: later schema changes belong in later versions.
"""

from __future__ import annotations

import sqlite3

from ...core.sqlite import add_columns


def upgrade(conn: sqlite3.Connection) -> None:
    add_columns(conn, "page_history", {"author_deleted": "INTEGER NOT NULL DEFAULT 0"})
    add_columns(conn, "pages", {"last_editor_deleted": "INTEGER NOT NULL DEFAULT 0"})
