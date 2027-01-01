"""Clean-up jobs while other processes add and delete files in the same folders."""

import os
import time

import pytest

from bananawiki.wiki import storage
from bananawiki.wiki.db import connection_scope


@pytest.fixture
def vanishing(monkeypatch):
    """Files called ``gone*`` are deleted right after the folder listing names them, before anyone looks at them."""
    real = os.scandir

    class Listing:
        def __init__(self, path="."):
            self.entries = real(path)

        def __enter__(self):
            return self

        def __exit__(self, *_error):
            self.entries.close()

        def __iter__(self):
            for entry in self.entries:
                if entry.name.startswith("gone"):
                    os.unlink(entry.path)
                yield entry

    monkeypatch.setattr(storage.os, "scandir", Listing)


def _old_files(folder, *names):
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / name).write_bytes(b"x")
        os.utime(folder / name, (time.time() - 10 * 86400,) * 2)


def test_a_file_deleted_meanwhile_is_skipped(tmp_path, vanishing):
    _old_files(tmp_path, "a.png", "gone.png", "z.png", ".upload-1")
    (tmp_path / "new.png").write_bytes(b"x")
    (tmp_path / "folder").mkdir()
    assert sorted(storage.older_files(tmp_path, time.time() - 86400)) == ["a.png", "z.png"]
    assert storage.older_files(tmp_path / "missing", time.time()) == []
