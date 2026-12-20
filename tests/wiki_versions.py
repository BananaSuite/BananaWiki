"""Wiki databases at a chosen schema version, for the tests of each migration.

Every database starts as BananaWiki 1.8.0 created it (``fixtures/bananawiki-1.8.0.sqlite3``, schema 19,
the oldest this release upgrades) and runs the migrations up to the version asked for.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from bananawiki.core.sqlite import Database
from bananawiki.wiki import migrations

RELEASED = Path(__file__).parent / "fixtures" / "bananawiki-1.8.0.sqlite3"


def database(path: Path, upto: int | None = None) -> Database:
    """The wiki database at *path*, upgraded at most to *upto* (the latest when None)."""
    chain = migrations.MIGRATIONS if upto is None else migrations.MIGRATIONS[: upto - migrations.BASELINE]
    return Database(path, application_id=migrations.APPLICATION_ID, migrations=chain,
                    baseline=migrations.BASELINE, bootstrap=migrations.bootstrap)


def released(path: Path) -> Path:
    """A copy of a new 1.8.0 database at *path* (schema 19), never the tracked file itself."""
    shutil.copyfile(RELEASED, path)
    return path


def at(path: Path, version: int) -> Path:
    """A new 1.8.0 database at *path*, upgraded to *version*."""
    released(path)
    database(path, upto=version).initialize()
    return path
