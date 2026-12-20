"""Full-text page search: an FTS5 index over page titles and Markdown, kept in sync by triggers.

SQLite builds without FTS5 get no index; search then falls back to ``LIKE``
(see :func:`bananawiki.wiki.features.pages.service.fts_available`).
"""

from __future__ import annotations

import sqlite3

from ...core.sqlite import table_exists


def fts5_available(conn: sqlite3.Connection) -> bool:
    try:
        conn.execute("CREATE VIRTUAL TABLE temp._fts5_probe USING fts5(x)")
        conn.execute("DROP TABLE temp._fts5_probe")
        return True
    except sqlite3.OperationalError:
        return False


def add_page_search(conn: sqlite3.Connection) -> None:
    if table_exists(conn, "pages_fts") or not fts5_available(conn):
        return
    conn.execute(
        "CREATE VIRTUAL TABLE pages_fts USING fts5("
        "title, content, content='pages', content_rowid='id', "
        "tokenize='unicode61 remove_diacritics 2', prefix='2 3')"
    )
    conn.execute(
        "CREATE TRIGGER pages_fts_insert AFTER INSERT ON pages BEGIN "
        "INSERT INTO pages_fts (rowid, title, content) VALUES (new.id, new.title, new.content); END"
    )
    conn.execute(
        "CREATE TRIGGER pages_fts_delete AFTER DELETE ON pages BEGIN "
        "INSERT INTO pages_fts (pages_fts, rowid, title, content) VALUES ('delete', old.id, old.title, old.content); "
        "END"
    )
    conn.execute(
        "CREATE TRIGGER pages_fts_update AFTER UPDATE OF title, content ON pages BEGIN "
        "INSERT INTO pages_fts (pages_fts, rowid, title, content) VALUES ('delete', old.id, old.title, old.content); "
        "INSERT INTO pages_fts (rowid, title, content) VALUES (new.id, new.title, new.content); END"
    )
    conn.execute("INSERT INTO pages_fts (pages_fts) VALUES ('rebuild')")
