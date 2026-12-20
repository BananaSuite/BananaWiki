"""Creating or upgrading the database at start-up, with a copy saved first.

Before the schema is migrated, an online copy of the database is written to
``<instance>/backups/pre-upgrade-v<old>-<time>.db``. A wiki of a hosting
platform (``BW_MANAGED_HOSTING``) writes none: its storage counts against its
plan, and the platform keeps a package of every wiki from before the update.

Under Gunicorn this runs in the master process before any worker starts (see
:mod:`bananawiki.ops.gunicorn_conf`): a worker has a timeout, the master has none.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import tempfile
import time
from pathlib import Path

from ..core.sqlite import Database, _fsync_directory, schema_version, tuples
from .config import Config

log = logging.getLogger("bananawiki.upgrade")


def prepare_storage(cfg: Config) -> Database:
    """Create or upgrade the database, copying it aside first."""
    from .app import open_database

    database = open_database(cfg)
    database.initialize(before=lambda conn: backup_before_upgrade(cfg, database, conn))
    return database


def backup_before_upgrade(cfg: Config, database: Database, conn: sqlite3.Connection) -> Path | None:
    """Copy the database aside when it is about to be migrated; return the copy.

    The copy is written to a temporary file and then renamed, so a
    ``pre-upgrade-*.db`` is always complete. An upgrade that failed or was
    interrupted is tried again at the next start: when the database has not
    changed since the newest copy of the same version was written, that copy
    is kept instead of writing another one each time. A hosted wiki writes
    none (see the module docstring). A copy that cannot be written (a full
    disk) refuses the upgrade with a message that says where and why.
    """
    try:
        _app_id, version = schema_version(conn)
    except sqlite3.DatabaseError:
        return None
    if version == 0 or version >= database.latest_version:
        return None
    if getattr(cfg, "managed_hosting", False):
        log.warning("Database schema %s will be upgraded to %s. No copy is saved in the wiki's own storage: the "
                    "hosting platform keeps its package of this wiki from before the update.",
                    version, database.latest_version)
        return None
    backups = Path(cfg.instance_dir) / "backups"
    backups.mkdir(mode=0o700, parents=True, exist_ok=True)
    for leftover in backups.glob(".pre-upgrade-*"):  # an interrupted copy: the schema lock is ours
        leftover.unlink(missing_ok=True)
    unchanged = _unchanged_copy(conn, database.path, backups, version)
    if unchanged is not None:
        log.warning("Database schema %s will be upgraded to %s; the copy %s, saved before an earlier attempt, "
                    "still matches it.", version, database.latest_version, unchanged)
        return unchanged
    target = backups / f"pre-upgrade-v{version}-{time.strftime('%Y%m%d-%H%M%S')}.db"
    fd, temporary = tempfile.mkstemp(prefix=f".pre-upgrade-v{version}-", suffix=".db", dir=backups)
    os.close(fd)
    try:
        destination = sqlite3.connect(temporary)
        try:
            conn.backup(destination)
        finally:
            destination.close()
        if os.name == "posix":
            os.chmod(temporary, 0o600)
        with open(temporary, "rb+") as copy:
            os.fsync(copy.fileno())
        os.replace(temporary, target)
        _fsync_directory(backups)
    except (sqlite3.OperationalError, OSError) as error:
        size = database.path.stat().st_size if database.path.exists() else 0
        raise RuntimeError(f"The copy of the database that is saved before upgrading it from schema {version} could "
                           f"not be saved in {backups} ({error}). Most often there is not enough free space there "
                           f"(it needs about {max(1, size // (1024 * 1024))} MB): free space, then start again. "
                           "Nothing was upgraded.") from error
    finally:
        Path(temporary).unlink(missing_ok=True)
        for journal in backups.glob(Path(temporary).name + "-*"):
            journal.unlink(missing_ok=True)
    log.warning("Database schema %s will be upgraded to %s; a copy was saved to %s.",
                version, database.latest_version, target)
    return target


def _unchanged_copy(conn: sqlite3.Connection, path: Path, backups: Path, version: int) -> Path | None:
    """The newest ``pre-upgrade-v<version>-*.db`` the database has not changed since, if any.

    After a complete WAL checkpoint every committed change is in the database
    file. An upgrade that was rolled back, or killed, never wrote it. So the
    database is unchanged when its file is older than the copy and as large.
    """
    busy = tuples(conn, "PRAGMA wal_checkpoint(TRUNCATE)")[0][0]
    if busy:
        return None  # another process has the database open and may write to it
    copies = [item for item in backups.glob(f"pre-upgrade-v{version}-*.db")
              if item.is_file() and not item.is_symlink() and _complete_copy(item, version)]
    if not copies:
        return None
    newest = max(copies, key=lambda item: item.stat().st_mtime_ns)
    size = tuples(conn, "PRAGMA page_count")[0][0] * tuples(conn, "PRAGMA page_size")[0][0]
    current, copy = path.stat(), newest.stat()
    if current.st_mtime_ns < copy.st_mtime_ns and current.st_size == size == copy.st_size:
        return newest
    return None


def _complete_copy(path: Path, version: int) -> bool:
    """Whether *path* is a whole database of schema *version*, read from its header without opening it.

    Earlier releases wrote the copy under its final name: one interrupted
    meanwhile has a journal beside it, and opening it would roll it back.
    """
    if any(os.path.lexists(f"{path}{suffix}") for suffix in ("-journal", "-wal")):
        return False
    try:
        with open(path, "rb") as handle:
            header = handle.read(100)
    except OSError:  # for example written by root with ``bananawiki migrate``: not one this process can reuse
        return False
    return header[:16] == b"SQLite format 3\x00" and int.from_bytes(header[60:64], "big") == version
