"""``banana preflight``: whether this release can run on this server, checked before an update stops anything.

An update (by a 1.7 or later controller) runs the *new* release's own copy of this command
once it has prepared that release and before it stops anything, because the
installed controller cannot know what a newer release refuses once it runs:
storage without the quotas it needs, a setting it no longer accepts. It runs
as root with the system Python and changes nothing. Its answer is one JSON
line: exit 0 with ``{"ok": true, "protocol": 1, "warnings": [...], "notes":
[...]}`` when this release can run here (``notes``: what an operator should
know about a supported configuration, such as wiki storage without hard
quotas; a controller that does not know the key ignores it), exit 3 with
``{"ok": false, "protocol": 1, "reason":
...}`` when it cannot (the update then stops nothing and records the revision
as failed, so automatic updates do not try it again every hour). A refusal
caused by the host for now (Docker did not answer) adds ``"retryable": true``:
the update stops nothing and records nothing, so the next run asks again.
Operators can run it too: ``sudo /path/to/checkout/banana --root /opt/bananawiki preflight``.

Keep this protocol stable: controllers of earlier releases run it in newer ones.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .files import Refused, open_directory, open_regular, read_environment
from .manager import Manager
from .profile import ReleaseFeatures
from .system import DockerUnavailable

PROTOCOL = 1
REFUSED = 3
# The schemas of BananaWiki 1.8.0, the oldest this release upgrades: bananawiki.wiki.migrations.BASELINE and
# bananawiki.hosting.migrations.BASELINE (this check runs with the system Python, without the release's packages).
WIKI_BASELINE = 19
PORTAL_BASELINE = 11
FIRST_UPGRADE = ("This release upgrades databases from BananaWiki 1.8.0 on: update to 1.8.0 first, then to this "
                 "release (UPGRADING.md, \"Starting from a release before 1.8.0\"). Nothing was stopped.")
LISTED = 10  # wikis named in a message
IPV6_SYSCTLS = Path("/proc/sys/net/ipv6")  # missing when the kernel was booted with ipv6.disable=1
_IP_ADDRESS = re.compile(r"^(?:(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\.){3}(?:25[0-5]|2[0-4]\d|[01]?\d\d?)$"  # as hosting.config
                         r"|^\[?[0-9a-fA-F:]+\]?$")


def hosting_mode(environment: Mapping[str, str]) -> str:
    """The portal's hosting mode for *environment* (``config/app.env``), decided as ``bananawiki.hosting.config``
    decides it: that module needs the release's own dependencies, and this check runs with the system Python."""
    explicit = (environment.get("HOSTING_MODE") or "").strip().lower()
    if explicit:
        return explicit
    base = (environment.get("BASE_DOMAIN") or "").strip().lower()
    if not base or _IP_ADDRESS.match(base) or base in ("localhost", "0.0.0.0"):  # noqa: S104  # nosec B104 - a value, not a bind
        return "port"
    return "subdomain" if "." in base else "port"


def check_hosting_host(environment: Mapping[str, str]) -> None:
    """What would keep this release's portal or every wiki from starting on this host (ValueError)."""
    if ((environment.get("HOSTING_ALLOW_TENANT_PLUGINS") or "").strip().lower() in {"1", "true", "yes", "on"}
            and (mode := hosting_mode(environment)) in ("port", "onion")):
        raise ValueError(f"HOSTING_ALLOW_TENANT_PLUGINS=1 requires subdomain hosting, and this platform runs in {mode} "
                         "mode: this release's portal would refuse to start. Set HOSTING_ALLOW_TENANT_PLUGINS=0 in "
                         "config/app.env (or configure a domain for subdomain mode), then retry.")
    if not IPV6_SYSCTLS.is_dir():
        raise ValueError("This host's kernel has no IPv6 (it was booted with ipv6.disable=1), and every wiki "
                         "container of this release switches IPv6 off with sysctls Docker cannot set then: no wiki "
                         "would start. Remove ipv6.disable=1 from the kernel command line and reboot (to keep IPv6 "
                         "off on the host, set the sysctl net.ipv6.conf.all.disable_ipv6=1 instead), then retry.")


def schema_version(folder: Path, name: str) -> int | None:
    """The schema version (``user_version``) in the header of the database *name* in *folder*.

    0 when there is no database yet; None when the header cannot tell: the
    file is not a database, or a WAL next to it may hold a newer header. The
    header is read as bytes, never with SQLite: a hosted wiki's database is
    the tenant's, and the root controller does not parse it (``snapshot``).
    Neither the folder nor the file is reached through a link.
    """
    try:
        directory = open_directory(folder)
    except FileNotFoundError:
        return 0
    try:
        try:
            fd = open_regular(name, directory)
        except FileNotFoundError:
            return 0
        try:
            header = os.read(fd, 100)
        finally:
            os.close(fd)
        try:
            wal = os.stat(name + "-wal", dir_fd=directory, follow_symlinks=False).st_size
        except FileNotFoundError:
            wal = 0
    finally:
        os.close(directory)
    if len(header) < 100 or not header.startswith(b"SQLite format 3\0") or wal:
        return None if header else 0
    return int.from_bytes(header[60:64], "big")


def check_databases(root: Path, mode: str, environment: Mapping[str, str]) -> list[str]:
    """Refuse (ValueError) when a database is older than this release upgrades; return warnings.

    A wiki of the hosting portal that stayed stopped while the server ran
    1.8.0 still has an older database, which this release could never
    start: it is named while the release that can upgrade it still runs.
    The kept data of deleted wikis, and databases whose version cannot be
    told, are warnings.
    """
    if mode != "hosting":
        database = Path(environment.get("BW_DATABASE_PATH") or root / "data/bananawiki.db")
        version = schema_version(database.parent, database.name)
        if version and version < WIKI_BASELINE:
            raise ValueError(f"The wiki's database has schema version {version}, from a release before 1.8.0. "
                             + FIRST_UPGRADE)
        return []
    portal = Path(environment.get("HOSTING_DATABASE_PATH") or root / "data/hosting.db")
    version = schema_version(portal.parent, portal.name)
    if version and version < PORTAL_BASELINE:
        raise ValueError(f"The hosting portal's database has schema version {version}, from a release before "
                         "1.8.0. " + FIRST_UPGRADE)
    if not portal.is_file():
        return []
    connection = sqlite3.connect(portal.absolute().as_uri() + "?mode=ro", uri=True, timeout=10)
    try:
        rows = connection.execute("SELECT subdomain, domain_mode, status FROM instances ORDER BY subdomain").fetchall()
    finally:
        connection.close()
    base = Path(environment.get("INSTANCES_DIR") or root / "data/instances")
    running, stopped, deleted, unknown = [], [], [], []
    for subdomain, domain_mode, status in rows:
        name = str(subdomain)
        try:
            version = schema_version(base / (name + ("__apex" if domain_mode == "apex" else "")), "bananawiki.db")
        except (OSError, ValueError):  # a link or something else where the folder or database should be
            version = None
        if version is None:
            if status != "running":  # a running wiki writes its WAL all the time: its version is the server's
                unknown.append(name)
        elif 0 < version < WIKI_BASELINE:
            {"running": running, "terminated": deleted}.get(str(status), stopped).append(name)
    if running:
        raise ValueError(f"The wikis this server runs have databases from a release before 1.8.0 ({listed(running)}). "
                         + FIRST_UPGRADE)
    if stopped:
        raise ValueError(f"These wikis have not run since before 1.8.0, so this release could not start them: "
                         f"{listed(stopped)}. Start each once with the release this server runs now (stop it again "
                         "afterwards if you like), then update. Nothing was stopped.")
    warnings = []
    if deleted:
        warnings.append(f"The kept data of these deleted wikis is from before 1.8.0, so this release cannot "
                        f"restore them: {listed(deleted)}. Restore any you need before updating.")
    if unknown:
        warnings.append(f"The database version of these wikis could not be read (stopped while writing, or not "
                        f"a database): {listed(unknown)}. One from before 1.8.0 will not start after this update.")
    return warnings


def listed(names: list[str]) -> str:
    return ", ".join(names[:LISTED]) + (f" and {len(names) - LISTED} more" if len(names) > LISTED else "")


def check(manager: Manager, release: Path | None = None) -> dict[str, Any]:
    """This release's verdict on the server *manager* manages; raises (:class:`Refused`, ValueError) to refuse."""
    features = ReleaseFeatures.of(release or Path(__file__).resolve().parents[2])
    settings = manager.settings()
    manager.package_limit()
    environment = read_environment(manager.config_dir / "app.env")
    warnings: list[str] = check_databases(manager.root, settings["mode"], environment)
    notes: list[str] = []
    if settings["mode"] == "hosting":
        manager.unready_policy()
        check_hosting_host(environment)
        manager.system.check_docker(settings)
        manager.system.tenant_quota_setting(settings)
        if features.project_quotas:
            # The wikis running now must start again under this release's runtime agent.
            policy = (manager.system.check_tenant_storage(settings, required=not features.quota_modes)
                      or manager.system.tenant_storage(settings,
                                                       configured=None if features.quota_modes else "required"))
            message = policy.warning()
            if message:  # storage that never had hard quotas, or off, is supported: a note
                (warnings if policy.severity in ("warning", "error") else notes).append(message)
    return {"ok": True, "protocol": PROTOCOL, "warnings": warnings, "notes": notes}


def run(manager: Manager) -> int:
    """Print the verdict as one JSON line; 0 when this release can run here, :data:`REFUSED` otherwise."""
    try:
        answer, code = check(manager), 0
    except DockerUnavailable as error:  # the host, for now: the controller asks again at its next run
        answer, code = {"ok": False, "protocol": PROTOCOL, "retryable": True, "reason": str(error)}, REFUSED
    except (Refused, ValueError) as error:
        answer, code = {"ok": False, "protocol": PROTOCOL, "reason": str(error)}, REFUSED
    except Exception as error:  # noqa: BLE001 - a release that cannot check this server must not be deployed on it
        answer, code = {"ok": False, "protocol": PROTOCOL,
                        "reason": f"The preflight check failed: {type(error).__name__}: {error}"}, REFUSED
    print(json.dumps(answer), flush=True)
    return code
