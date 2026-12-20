"""Servers older than 1.8.0: the preflight refuses them before anything stops, and ``update --release`` steps
them through 1.8.0."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from ops_fakes import FakeSystem, Upstream, git, legacy_install  # type: ignore[import-not-found]

from bananawiki.hosting import migrations as portal_migrations
from bananawiki.ops import preflight
from bananawiki.ops.cli import dispatch, parser
from bananawiki.ops.manager import Manager
from bananawiki.ops.source import GitSource
from bananawiki.wiki import migrations as wiki_migrations


def database(path: Path, version: int, *, instances: list[tuple[str, str, str]] = ()) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    if instances:
        connection.execute("CREATE TABLE instances (subdomain TEXT, domain_mode TEXT, status TEXT)")
        connection.executemany("INSERT INTO instances VALUES (?, ?, ?)", instances)
    connection.execute(f"PRAGMA user_version = {version}")
    connection.commit()
    connection.close()
    return path


def test_the_preflight_knows_the_oldest_schemas_this_release_upgrades():
    # It runs with the system Python and cannot import the migrations: the numbers are copied.
    assert preflight.WIKI_BASELINE == wiki_migrations.BASELINE
    assert preflight.PORTAL_BASELINE == portal_migrations.BASELINE


def test_a_wiki_from_before_1_8_0_is_refused_before_anything_stops(tmp_path):
    environment = {"BW_DATABASE_PATH": str(tmp_path / "data/bananawiki.db")}
    assert preflight.check_databases(tmp_path, "wiki", environment) == []  # no database yet: a new wiki
    database(tmp_path / "data/bananawiki.db", 17)
    with pytest.raises(ValueError, match=r"schema version 17.*update to 1\.8\.0 first.*Nothing was stopped"):
        preflight.check_databases(tmp_path, "wiki", environment)
    database(tmp_path / "data/bananawiki.db", wiki_migrations.BASELINE)
    assert preflight.check_databases(tmp_path, "wiki", environment) == []


def test_a_portal_from_before_1_8_0_is_refused(tmp_path):
    database(tmp_path / "data/hosting.db", 9)
    with pytest.raises(ValueError, match="hosting portal's database has schema version 9"):
        preflight.check_databases(tmp_path, "hosting", {})


def portal(tmp_path: Path, *instances: tuple[str, str, str]) -> Path:
    database(tmp_path / "data/hosting.db", portal_migrations.BASELINE, instances=list(instances))
    return tmp_path / "data/instances"


def test_hosted_wikis_that_never_ran_1_8_0_are_named(tmp_path):
    instances = portal(tmp_path, ("current", "subdomain", "running"), ("asleep", "subdomain", "stopped"),
                       ("shop", "apex", "suspended"), ("gone", "subdomain", "terminated"),
                       ("fresh", "subdomain", "running"))
    database(instances / "current/bananawiki.db", wiki_migrations.BASELINE)
    database(instances / "asleep/bananawiki.db", 16)
    database(instances / "shop__apex/bananawiki.db", 12)
    database(instances / "gone/bananawiki.db", 16)
    with pytest.raises(ValueError, match=r"not run since before 1\.8\.0.*: asleep, shop\. Start each once"):
        preflight.check_databases(tmp_path, "hosting", {})
    database(instances / "asleep/bananawiki.db", wiki_migrations.BASELINE)
    database(instances / "shop__apex/bananawiki.db", wiki_migrations.BASELINE)
    # A deleted wiki whose data is kept: a warning, since nothing can start it anyway.
    [warning] = preflight.check_databases(tmp_path, "hosting", {})
    assert "deleted wikis" in warning and "gone" in warning


def test_running_wikis_from_before_1_8_0_mean_the_server_is_older(tmp_path):
    instances = portal(tmp_path, ("old", "subdomain", "running"))
    database(instances / "old/bananawiki.db", 15)  # a 1.7.3 server: its portal has 1.8.0's schema already
    with pytest.raises(ValueError, match=r"wikis this server runs.*update to 1\.8\.0 first"):
        preflight.check_databases(tmp_path, "hosting", {})


def test_the_tenants_databases_are_read_as_bytes_never_opened(tmp_path, monkeypatch):
    instances = portal(tmp_path, ("busy", "subdomain", "running"), ("crashed", "subdomain", "stopped"),
                       ("odd", "subdomain", "stopped"), ("junk", "subdomain", "stopped"))
    for name in ("busy", "crashed"):
        database(instances / name / "bananawiki.db", 16)
        (instances / name / "bananawiki.db-wal").write_bytes(b"frames")  # the header there may be stale
    elsewhere = database(tmp_path / "elsewhere.db", 3)
    (instances / "odd").mkdir()
    (instances / "odd/bananawiki.db").symlink_to(elsewhere)
    (instances / "junk").mkdir()
    (instances / "junk/bananawiki.db").write_bytes(b"not a database")
    connect = sqlite3.connect
    opened = []
    monkeypatch.setattr(preflight.sqlite3, "connect",
                        lambda target, **options: opened.append(target) or connect(target, **options))
    [warning] = preflight.check_databases(tmp_path, "hosting", {})
    # A running wiki's WAL is normal; the others cannot be told and are listed.
    assert "could not be read" in warning and "crashed, junk, odd" in warning and "busy" not in warning
    assert all("hosting.db" in uri for uri in opened)
    assert not list(instances.glob("*/*-shm")), "nothing was created in a tenant's folder"


@pytest.fixture
def upstream(tmp_path) -> Upstream:
    return Upstream(tmp_path)


def release(upstream: Upstream, name: str) -> str:
    sha = upstream.commit(name)
    git("tag", name, cwd=upstream.work)
    git("push", "--quiet", str(upstream.bare), f"refs/tags/{name}", cwd=upstream.work)
    return sha


def test_a_named_release_is_resolved_whatever_the_source_follows(tmp_path, upstream):
    first = release(upstream, "v1.7.6")
    stepping_stone = release(upstream, "v1.8.0")
    newer = release(upstream, "v1.9.0")
    root = tmp_path / "root"
    (root / "config").mkdir(parents=True)
    for track in ("tags", "branch"):
        source = GitSource(root, {"url": str(upstream.bare), "branch": "main", "track": track})
        assert source.resolve_release(first, "v1.8.0") == (stepping_stone, "v1.8.0", True)
    with pytest.raises(RuntimeError, match="no release v1.8.1"):
        source.resolve_release(first, "v1.8.1")
    with pytest.raises(ValueError, match="vX.Y.Z"):
        source.resolve_release(first, "main")
    assert source.resolve_release(first, "v1.9.0")[0] == newer  # deployed, so in the cache like any installed one
    with pytest.raises(RuntimeError, match="older than the installed revision.*Nothing was deployed"):
        source.resolve_release(newer, "v1.8.0")


def test_update_release_steps_through_one_release_then_follows_the_source(tmp_path, upstream):
    system = FakeSystem(tmp_path / "host")
    root = tmp_path / "opt/bananawiki"
    legacy_install(root, system, upstream, release(upstream, "v1.7.6"))
    manager = Manager(root, system=system)
    manager.configure_source(track="tags")
    stepping_stone = release(upstream, "v1.8.0")
    latest = release(upstream, "v1.9.0")
    result = dispatch(manager, parser().parse_args(["--root", str(root), "update", "--release", "v1.8.0"]))
    assert result["outcome"] == "complete" and result["revision"] == stepping_stone and result["release"] == "v1.8.0"
    result = manager.update()
    assert result["outcome"] == "complete" and result["revision"] == latest and result["release"] == "v1.9.0"
    with pytest.raises(SystemExit, match="operator's choice"):
        dispatch(manager, parser().parse_args(["--root", str(root), "update", "--automatic", "--release", "v1.8.0"]))
