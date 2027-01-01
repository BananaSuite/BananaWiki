"""In-memory :class:`~bananawiki.hosting.runtime.Runtime` for tests and demos.

It keeps a dictionary of tenants keyed by data directory name, records every
call in :attr:`FakeRuntime.calls` and can be told to fail an operation with
:meth:`FakeRuntime.fail_next`. Nothing touches the filesystem except
``export_archive`` and ``export_platform``, which write small files into the
directory they are given.
"""

from __future__ import annotations

import zipfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

from ...core.timeutil import utcnow
from . import (
    DomainCheck,
    LogTail,
    MadeAccount,
    RuntimeFailure,
    TenantSpec,
    TenantStatus,
    WikiAccount,
    WikiUser,
)


@dataclass
class FakeTenant:
    spec: TenantSpec
    running: bool = False
    usage: int = 0
    users: dict[str, WikiUser] = field(default_factory=dict)
    passwords: dict[str, str] = field(default_factory=dict)
    quarantined: bool = False
    snapshots: list[str] = field(default_factory=list)
    two_step: set[str] = field(default_factory=set)  # accounts with two-step verification set up
    # The account links tool: wiki user id (the user name here) -> link / address / state / no password.
    links: dict[str, dict[str, str]] = field(default_factory=dict)
    emails: dict[str, str] = field(default_factory=dict)
    states: dict[str, str] = field(default_factory=dict)
    passwordless: set[str] = field(default_factory=set)


class FakeRuntime:
    def __init__(self) -> None:
        self.tenants: dict[str, FakeTenant] = {}
        self.calls: list[tuple[str, str]] = []
        self.routes: list[TenantSpec] = []
        self.domain_results: dict[str, DomainCheck] = {}
        self.domain_details: dict[str, dict[str, Any]] = {}  # inspect_domain answers, per domain
        self.addresses: dict[str, tuple[str, ...]] = {}  # lookup_addresses answers, per host name
        self.upstreams: dict[str, tuple[str, int]] = {}
        self.backup_status: dict[str, Any] = {}
        self.firewall: dict[str, Any] = {}
        self.storage: dict[str, Any] = {}  # what storage_protection() reports ({} = unknown)
        self.archive_two_step: list[str] = []  # accounts with two-step verification in imported archives
        self._failures: dict[str, RuntimeFailure] = {}

    # Test helpers

    def fail_next(self, method: str, code: str = "failed") -> None:
        self._failures[method] = RuntimeFailure(code, "simulated")

    def _record(self, method: str, target: str = "") -> None:
        self.calls.append((method, target))
        failure = self._failures.pop(method, None)
        if failure is not None:
            raise failure

    def _tenant(self, spec: TenantSpec) -> FakeTenant:
        tenant = self.tenants.get(spec.data_dir_name)
        if tenant is None:
            raise RuntimeFailure("not_found", spec.data_dir_name)
        tenant.spec = spec
        return tenant

    def called(self, method: str) -> list[str]:
        return [target for name, target in self.calls if name == method]

    # Lifecycle

    def provision(self, spec: TenantSpec, *, admin_username: str, admin_password: str,
                  force_password_change: bool) -> None:
        self._record("provision", spec.data_dir_name)
        if spec.data_dir_name in self.tenants:
            raise RuntimeFailure("data_exists", spec.data_dir_name)
        tenant = FakeTenant(spec, running=True)
        tenant.users[admin_username] = WikiUser(admin_username, "owner", "2026-01-01 00:00:00")
        tenant.passwords[admin_username] = admin_password
        self.tenants[spec.data_dir_name] = tenant

    def start(self, spec: TenantSpec) -> None:
        self._record("start", spec.data_dir_name)
        self._tenant(spec).running = True

    def stop(self, spec: TenantSpec) -> None:
        self._record("stop", spec.data_dir_name)
        tenant = self.tenants.get(spec.data_dir_name)
        if tenant:
            tenant.running = False

    def restart(self, spec: TenantSpec, *, force: bool = False, policy_change: bool = False) -> None:
        self._record("restart", spec.data_dir_name)
        self._tenant(spec).running = True

    def recover(self, specs: Sequence[TenantSpec]) -> int:
        self._record("recover")
        started = 0
        for spec in specs:
            tenant = self.tenants.get(spec.data_dir_name)
            if tenant and not tenant.running:
                tenant.running = True
                started += 1
        return started

    def relocate(self, instance_id: str, old_dir_name: str, new_dir_name: str) -> None:
        self._record("relocate", f"{old_dir_name}->{new_dir_name}")
        if old_dir_name == new_dir_name:
            return
        if old_dir_name not in self.tenants:
            raise RuntimeFailure("not_found", old_dir_name)
        if new_dir_name in self.tenants:
            raise RuntimeFailure("data_exists", new_dir_name)
        self.tenants[new_dir_name] = self.tenants.pop(old_dir_name)

    def destroy(self, spec: TenantSpec) -> None:
        self._record("destroy", spec.data_dir_name)
        self.tenants.pop(spec.data_dir_name, None)

    # Observation

    def status(self, spec: TenantSpec) -> TenantStatus:
        tenant = self.tenants.get(spec.data_dir_name)
        if tenant is None:
            return TenantStatus("missing")
        return TenantStatus("running" if tenant.running else "stopped")

    def upstream(self, spec: TenantSpec) -> tuple[str, int] | None:
        tenant = self.tenants.get(spec.data_dir_name)
        return self.upstreams.get(spec.data_dir_name) if tenant and tenant.running else None

    def usage(self, spec: TenantSpec, *, max_age: float | None = None) -> int:
        tenant = self.tenants.get(spec.data_dir_name)
        return tenant.usage if tenant else 0

    def logs(self, spec: TenantSpec, name: str, max_bytes: int = 256 * 1024) -> LogTail:
        self._record("logs", spec.data_dir_name)
        if name not in ("error.log", "access.log"):
            raise RuntimeFailure("invalid", name)
        return LogTail(f"{name} of {spec.slug}\n", 20, False)

    def analytics(self, spec: TenantSpec, days: int) -> dict[str, Any]:
        self._record("analytics", spec.data_dir_name)
        self._tenant(spec)
        # Like a wiki: every day of the window, ending today (UTC), with the traffic on the last day.
        today = utcnow().date()
        daily = [{"day": (today - timedelta(days=ago)).isoformat(), "request": 0, "page_view": 0, "error": 0}
                 for ago in range(max(1, days) - 1, 0, -1)]
        daily.append({"day": today.isoformat(), "request": 10, "page_view": 7, "error": 1})
        return {"window_days": days, "totals": {"request": 10, "page_view": 7, "error": 1}, "daily": daily}

    # Tenant database

    def list_users(self, spec: TenantSpec, *, limit: int = 200, offset: int = 0) -> tuple[list[WikiUser], int]:
        self._record("list_users", spec.data_dir_name)
        tenant = self._tenant(spec)
        users = list(tenant.users.values())
        return users[offset:offset + limit], len(users)

    def list_links(self, spec: TenantSpec, *, limit: int = 500, offset: int = 0) -> tuple[list[WikiAccount], int]:
        """The fake wiki's user ids are its user names."""
        self._record("list_links", spec.data_dir_name)
        tenant = self._tenant(spec)
        accounts = [WikiAccount(id=user.username, username=user.username, role=user.role,
                                email=tenant.emails.get(user.username, ""),
                                status=tenant.states.get(user.username, "active"),
                                password_set=user.username not in tenant.passwordless,
                                link=tenant.links.get(user.username))
                    for user in tenant.users.values()]
        return accounts[offset:offset + limit], len(accounts)

    def link_users(self, spec: TenantSpec, links: Sequence[tuple[str, str, str]], *, actor: str,
                   rule: str) -> tuple[list[str], dict[str, str]]:
        self._record("link_users", f"{rule}:{len(links)}")
        tenant = self._tenant(spec)
        linked, refused = [], {}
        for user_id, account_id, name in links:
            theirs = next((uid for uid, link in tenant.links.items() if link["account_id"] == account_id), None)
            if user_id not in tenant.users:
                refused[user_id] = "user_not_found"
            elif user_id in tenant.links:
                refused[user_id] = "already_linked" if tenant.links[user_id]["account_id"] == account_id \
                    else "user_linked"
            elif theirs is not None:
                refused[user_id] = "account_linked"
            else:
                tenant.links[user_id] = {"account_id": account_id, "portal_username": name,
                                         "linked_at": "2026-01-01 00:00:00"}
                linked.append(user_id)
        return linked, refused

    def unlink_user(self, spec: TenantSpec, wiki_user_id: str, *, actor: str) -> str | None:
        self._record("unlink_user", wiki_user_id)
        tenant = self._tenant(spec)
        if wiki_user_id not in tenant.users:
            raise RuntimeFailure("user_not_found", wiki_user_id)
        link = tenant.links.pop(wiki_user_id, None)
        return link["account_id"] if link else None

    def create_linked_user(self, spec: TenantSpec, *, username: str, role: str, account_id: str,
                           portal_username: str, similar: bool, actor: str) -> MadeAccount:
        self._record("create_linked_user", username)
        tenant = self._tenant(spec)
        theirs = next((uid for uid, link in tenant.links.items() if link["account_id"] == account_id), None)
        if theirs is not None:
            return MadeAccount(theirs, theirs, "already_linked")
        taken = {name.lower() for name in tenant.users}
        free = next(name for name in (username, *(f"{username}{n}" for n in range(2, 100))) if name.lower() not in taken)
        if free != username and not similar:
            return MadeAccount(reason="username_taken", suggestion=free)
        tenant.users[free] = WikiUser(free, role, "2026-01-01 00:00:00")
        tenant.passwordless.add(free)
        tenant.links[free] = {"account_id": account_id, "portal_username": portal_username,
                              "linked_at": "2026-01-01 00:00:00"}
        return MadeAccount(free, free)

    def delete_linked_user(self, spec: TenantSpec, wiki_user_id: str, *, account_id: str, actor: str) -> str:
        self._record("delete_linked_user", wiki_user_id)
        tenant = self._tenant(spec)
        if wiki_user_id not in tenant.users or tenant.links.get(wiki_user_id, {}).get("account_id") != account_id:
            return "not_linked"
        admins = [user.username for user in tenant.users.values() if user.role in ("admin", "owner")]
        if admins == [wiki_user_id]:
            return "last_admin"
        del tenant.users[wiki_user_id], tenant.links[wiki_user_id]
        return ""

    def set_user_password(self, spec: TenantSpec, username: str, password: str, role: str) -> None:
        self._record("set_user_password", username)
        tenant = self._tenant(spec)
        tenant.users[username] = WikiUser(username, role, "2026-01-01 00:00:00")
        tenant.passwords[username] = password

    def remove_user(self, spec: TenantSpec, username: str) -> None:
        self._record("remove_user", username)
        tenant = self._tenant(spec)
        user = tenant.users.get(username)
        if user is None:
            raise RuntimeFailure("user_not_found", username)
        if user.role == "owner":
            raise RuntimeFailure("protected_user", username)
        del tenant.users[username]

    def reset_admin_password(self, spec: TenantSpec, admin_username: str, new_password: str) -> str:
        self._record("reset_admin_password", admin_username)
        tenant = self._tenant(spec)
        tenant.passwords[admin_username] = new_password
        return admin_username

    def reset_admins(self, spec: TenantSpec, admin_username: str, new_password: str, *,
                     every_admin: bool = False) -> tuple[str, list[str]]:
        """The fake wiki's user ids are its user names."""
        name = self.reset_admin_password(spec, admin_username, new_password)
        self._record("reset_admins_every" if every_admin else "reset_admins_named", spec.data_dir_name)
        return name, [admin_username]

    def reset_content(self, spec: TenantSpec, *, admin_username: str, admin_password: str) -> None:
        self._record("reset_content", spec.data_dir_name)
        tenant = self._tenant(spec)
        tenant.users = {admin_username: WikiUser(admin_username, "owner", "2026-01-01 00:00:00")}
        tenant.passwords = {admin_username: admin_password}

    def apply_limits(self, spec: TenantSpec) -> None:
        self._record("apply_limits", spec.data_dir_name)
        self._tenant(spec)

    # Archives

    def export_archive(self, spec: TenantSpec, destination_dir: Path) -> Path:
        self._record("export_archive", spec.data_dir_name)
        self._tenant(spec)
        path = Path(destination_dir) / f"{spec.slug}.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("bananawiki.json", '{"format": "bananawiki-site"}')
        return path

    # Neither an archive nor a copy brings the secret key two-step set-ups are sealed with: the new wiki turns them off.

    def import_archive(self, spec: TenantSpec, archive: Path) -> list[str]:
        self._record("import_archive", spec.data_dir_name)
        if spec.data_dir_name in self.tenants:
            raise RuntimeFailure("data_exists", spec.data_dir_name)
        if not zipfile.is_zipfile(archive):
            raise RuntimeFailure("archive_invalid", str(archive))
        self.tenants[spec.data_dir_name] = FakeTenant(spec, running=True)
        return sorted(self.archive_two_step)

    def duplicate(self, source: TenantSpec, target: TenantSpec) -> list[str]:
        self._record("duplicate", f"{source.data_dir_name}->{target.data_dir_name}")
        if target.data_dir_name in self.tenants:
            raise RuntimeFailure("data_exists", target.data_dir_name)
        original = self._tenant(source)
        self.tenants[target.data_dir_name] = FakeTenant(
            target, running=True, users=dict(original.users), passwords=dict(original.passwords)
        )
        return sorted(original.two_step)

    # Plugin safety

    def plugins_quarantined(self, spec: TenantSpec) -> bool:
        tenant = self.tenants.get(spec.data_dir_name)
        return bool(tenant and tenant.quarantined)

    def quarantine_plugins(self, spec: TenantSpec) -> str:
        self._record("quarantine_plugins", spec.data_dir_name)
        self._tenant(spec).quarantined = True
        return "quarantined"

    def lift_plugin_quarantine(self, spec: TenantSpec) -> str:
        self._record("lift_plugin_quarantine", spec.data_dir_name)
        self._tenant(spec).quarantined = False
        return "lifted"

    def list_plugin_snapshots(self, spec: TenantSpec) -> list[dict[str, Any]]:
        tenant = self.tenants.get(spec.data_dir_name)
        names = list(reversed(tenant.snapshots)) if tenant else []
        return [{"name": n, "label": "manual", "created_at": "2026-01-01 00:00:00", "size_bytes": 1} for n in names]

    def capture_plugin_snapshot(self, spec: TenantSpec) -> str:
        self._record("capture_plugin_snapshot", spec.data_dir_name)
        tenant = self._tenant(spec)
        name = f"snapshot-{len(tenant.snapshots) + 1}"
        tenant.snapshots.append(name)
        return name

    def restore_plugin_snapshot(self, spec: TenantSpec, name: str | None = None) -> str:
        self._record("restore_plugin_snapshot", spec.data_dir_name)
        tenant = self._tenant(spec)
        if not tenant.snapshots or (name and name not in tenant.snapshots):
            raise RuntimeFailure("not_found", name or "")
        return name or tenant.snapshots[-1]

    # Routing

    def check_domain(self, domain: str, token: str) -> DomainCheck:
        self._record("check_domain", domain)
        return self.domain_results.get(domain, DomainCheck(ownership=False, routing=False, dns_error=True))

    def inspect_domain(self, domain: str, token: str) -> dict[str, Any]:
        """``domain_details[domain]`` when a test set it, else the booleans of :meth:`check_domain`."""
        self._record("inspect_domain", domain)
        if domain in self.domain_details:
            return dict(self.domain_details[domain])
        check = self.domain_results.get(domain, DomainCheck(ownership=False, routing=False, dns_error=True))
        return {"txt": [token] if check.ownership else [], "cname": [], "addresses": [], "expected_addresses": [],
                "ownership": check.ownership, "routing": check.routing, "proxied": check.proxied,
                "dns_error": check.dns_error}

    def lookup_addresses(self, name: str) -> tuple[str, ...]:
        self._record("lookup_addresses", name)
        return tuple(self.addresses.get(name, ()))

    def sync_routes(self, specs: Sequence[TenantSpec]) -> None:
        self.calls.append(("sync_routes", str(len(specs))))
        self.routes = list(specs)

    # Platform backups

    def export_platform(self, destination_dir: Path) -> Path:
        self._record("export_platform")
        path = Path(destination_dir) / "bananawiki_hosting_backup.zip.bwenc"
        path.write_bytes(b"encrypted")
        return path

    def restore_platform(self, archives: Sequence[Path]) -> None:
        self._record("restore_platform", str(len(archives)))

    def platform_backup_status(self) -> dict[str, Any]:
        return self.backup_status

    def storage_protection(self) -> dict[str, Any]:
        return dict(self.storage)

    def host_firewall(self) -> dict[str, Any]:
        return dict(self.firewall)

    def backup_key(self) -> bytes:
        return b"k" * 32

    def gdrive_test(self) -> str:
        self._record("gdrive_test")
        return "ok"

    def gdrive_backup_now(self) -> str:
        self._record("gdrive_backup_now")
        return "uploaded"

    def store_gdrive_credentials(self, content: bytes) -> str:
        self._record("store_gdrive_credentials")
        return "/nonexistent/fake-credentials.json"
