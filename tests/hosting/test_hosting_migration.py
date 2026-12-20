"""hosting.db: a new platform starts at the latest schema, a 1.8.0 one (version 11) upgrades in place."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from bananawiki.core.sqlite import DatabaseUnavailable
from bananawiki.hosting.migrations import APPLICATION_ID, BASELINE, LATEST

from .hosting_support import build_portal, portal_environ

FIXTURE = Path(__file__).parent.parent / "fixtures" / "hosting-1.8.0.sqlite3"


def _structure(path) -> dict[str, list[tuple]]:
    conn = sqlite3.connect(path)
    try:
        tables = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        result = {table: sorted(conn.execute(f'PRAGMA table_info("{table}")').fetchall()) for table in tables}
        result["indexes"] = conn.execute("SELECT name, tbl_name FROM sqlite_master WHERE type = 'index' "
                                         "AND sql IS NOT NULL ORDER BY name").fetchall()
        return result
    finally:
        conn.close()


def _without_defaults(structure):
    return {table: [row[:4] + row[5:] for row in rows] if table != "indexes" else rows
            for table, rows in structure.items()}


@pytest.fixture
def upgraded(tmp_path):
    environ = portal_environ(tmp_path)
    path = Path(environ["HOSTING_DATABASE_PATH"])
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FIXTURE, path)
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE hosting_settings SET signup_mode = 'invite' WHERE id = 1")
    conn.close()
    build_portal(tmp_path, environ=environ)
    return path


def test_a_1_8_platform_is_upgraded_and_keeps_its_settings(upgraded):
    conn = sqlite3.connect(upgraded)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == LATEST
    assert conn.execute("PRAGMA application_id").fetchone()[0] == APPLICATION_ID
    assert conn.execute("SELECT signup_mode FROM hosting_settings").fetchone()[0] == "invite"
    assert "easy_wiki" not in {row[1] for row in conn.execute("PRAGMA table_info(instances)")}


def test_fresh_and_upgraded_schemas_match(upgraded, tmp_path):
    fresh = build_portal(tmp_path / "fresh")
    # Column defaults may differ: a new database starts with the values older releases stored in its first row.
    assert _without_defaults(_structure(fresh.config["HOSTING"].database_path)) == \
        _without_defaults(_structure(upgraded))


def test_fresh_database_starts_at_latest_with_settings_row(portal, query):
    assert query("SELECT signup_mode FROM hosting_settings WHERE id = 1", one=True)["signup_mode"] == "open"
    conn = sqlite3.connect(portal.config["HOSTING"].database_path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == LATEST


def test_older_and_foreign_databases_are_refused(tmp_path):
    for case, pragma in (("older", f"PRAGMA user_version = {BASELINE - 1}"), ("foreign", "PRAGMA application_id = 1234")):
        environ = portal_environ(tmp_path / case)
        path = Path(environ["HOSTING_DATABASE_PATH"])
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(FIXTURE, path)
        conn = sqlite3.connect(path)
        conn.execute(pragma)
        conn.close()
        with pytest.raises(DatabaseUnavailable):
            build_portal(tmp_path / case, environ=environ)
