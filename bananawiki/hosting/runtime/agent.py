"""The production :class:`~bananawiki.hosting.runtime.Runtime` (``HOSTING_RUNTIME_BACKEND=agent``).

It runs inside the portal and maintenance processes as the unprivileged
service account and splits the work three ways:

* **Docker** (containers, networks, logs, Caddy routes) only through the root
  runtime agent, ``bananawiki.ops.agent_client.connect().call(op, args)``
  (contract: ``bananawiki/ops/RUNTIME_AGENT.md``). The portal never needs
  Docker or root.
* **Tenant databases** only inside the tenant's own sandbox, through the
  agent's ``tenant.task`` operation (:mod:`bananawiki.ops.tenant_task`):
  seeding, migrations, user management, analytics, policy and plugin
  quarantine run as the tenant, never host-side. The database file is
  written by the tenant and its plugins, so opening it in the portal would
  let a tenant attack the portal through SQLite; in the
  sandbox a hostile database can only hurt itself. Running tenants get a
  ``docker exec``, stopped ones a one-shot container, so every tool works in
  both states and never races the wiki's own writes outside SQLite's locking.
* **Files** (data directories, archives, backups, snapshots) directly, as the
  service account that owns them, with the no-follow helpers of
  :mod:`.tenantfs`.

Routing: the agent turns the portal's hostname table into Caddy site blocks
that proxy each wiki's hostnames straight to its container (and refreshes
them whenever a container starts or stops), so tenant traffic does not pass
through the portal. In port mode the agent publishes each wiki on
``127.0.0.1:<port>``.
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import hashlib
import http.client
import ipaddress
import json
import logging
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from flask import current_app

from ...core.env import Env
from ...core.i18n import FALLBACK
from ...core.logformat import one_line
from ...ops.agent_client import AgentError, connect
from ...ops.runtime_agent import HOSTNAME as AGENT_HOSTNAME
from ...ops.runtime_agent import ISOLATED_WIKIS, MAX_HOSTS_PER_TENANT
from ...ops.runtime_agent import TENANT as AGENT_TENANT
from ..config import LEGACY_DATA_DIR, HostingConfig
from . import (
    FAILURE_CODES,
    DomainCheck,
    LogTail,
    MadeAccount,
    RuntimeFailure,
    TenantSpec,
    TenantStatus,
    WikiAccount,
    WikiUser,
    crypto,
    dnscheck,
    gdrive,
    platform_backup,
    tenantfs,
)
from . import archives as tenant_archives
from .plugin_safety import PluginState

log = logging.getLogger("bananawiki.hosting.runtime.agent")

MIB = 1024 * 1024
TASK_TIMEOUT = 140
HEALTH_TTL = 10.0
NEGATIVE_TTL = 3.0
USAGE_TTL = 5.0
CONTAINERS_TTL = 3.0
LOG_LINES = 1000
LEFTOVER_SECONDS = 24 * 3600
LEGACY_LOG_SECONDS = 7 * 24 * 3600
GDRIVE_RETRY_SECONDS = 3600
BACKUP_STATE = "platform-backup.json"
LEGACY_LOGS = ("access.log", "error.log", "bananawiki.log")
_ACCESS_LINE = re.compile(r'^\S+ \S+ \S+ \[[^\]]+\] "')
_SHA256 = re.compile(r"[0-9a-f]{64}")
_AGENT_CODES = {
    "unavailable": "unavailable", "protocol": "unavailable", "forbidden": "unavailable",
    "unsupported_protocol": "unavailable", "unknown_operation": "unavailable", "invalid_tenant": "invalid",
    "invalid_env": "invalid", "invalid_request": "invalid", "invalid_owner": "invalid",
    "unknown_tenant": "not_found", "not_configured": "not_configured", "too_large": "too_large", "timeout": "timeout",
    "quota_unavailable": "not_configured", "no_space": "no_space",
}
STORAGE_TTL = 60.0

Probe = Callable[[str, int], bool]
# A wiki and the agent's answer to preparing its storage, reported by :meth:`AgentRuntime._note_plan`.
PlanReport = tuple[TenantSpec, dict[str, Any]]


class TaskRefusal(RuntimeFailure):
    """The tenant task ran in the wiki's sandbox and answered with a failure: the wiki's verdict on itself,
    unlike a task the runtime could not run (a timeout, the agent or Docker failing)."""


def http_health(address: str, port: int) -> bool:
    """``GET /health`` on the container's bridge address."""
    connection = http.client.HTTPConnection(address, port, timeout=2.0)
    try:
        connection.request("GET", "/health", headers={"Host": "localhost"})
        return connection.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def _started_at(value: str | None) -> float | None:
    """Docker's ``StartedAt`` (``2026-01-01T10:00:00.123456789Z``) as a POSIX time."""
    try:
        return datetime.fromisoformat((value or "")[:19] + "+00:00").timestamp()
    except ValueError:
        return None


def _flag(value: bool) -> str:
    return "1" if value else "0"


def storage_accepted(answer: dict[str, Any]) -> bool:
    """Whether the agent's answer about a wiki's storage lets it run: hard quotas verified, or not in use.

    ``BW_HOSTING_TENANT_QUOTAS`` decides whether wikis get hard XFS project
    quotas (see :mod:`bananawiki.ops.tenant_quotas`); without them the agent
    says ``storage_quota_mode: unenforced`` and verifies nothing. An agent
    older than 1.7.0's quota modes never says so, and always verifies.
    """
    return answer.get("storage_quota_verified") is True or answer.get("storage_quota_mode") == "unenforced"


def sandbox_current(item: dict[str, Any]) -> bool:
    """Whether a running container has the current sandbox and storage policy (else it is started again)."""
    if item.get("storage_quota_verified"):
        return True
    return (item.get("storage_quota_mode") == "unenforced" and bool(item.get("quota_protected"))
            and bool(item.get("ipv6_disabled")))


def tenant_network(cfg: HostingConfig) -> str:
    """The agent network of every wiki: ``isolated`` (an internal bridge, without internet or DNS) or ``outbound``."""
    return cfg.tenant_network if cfg.hosting_mode == "subdomain" else "outbound"


# Places for large responses, one client at most a quarter of them (core.downloads): two each for four clients.
# Each thread counts against the container's address-space limit (BW_MEMORY_LIMIT_MB): 4 + 8 threads with eight
# slow downloads and eight page requests at once peaked at 385 MB of address space, within the default 768 MB.
TENANT_DOWNLOAD_THREADS = 8


def tenant_environment(spec: TenantSpec, cfg: HostingConfig, *, quarantined: bool) -> dict[str, str]:
    """The ``BW_*`` environment of one wiki (the agent adds the paths and managed-mode flags)."""
    policy = spec.policy
    cookie = re.sub(r"[^a-z0-9]+", "_", spec.data_dir_name.lower()).strip("_") or "tenant"
    env = {
        "BW_SOURCE_URL": cfg.source_url,
        "BW_SESSION_COOKIE_NAME": f"bw_session_{cookie}",
        "BW_PREFERRED_URL_SCHEME": "https" if spec.url.startswith("https://") else "http",
        "BW_FORBID_PUBLIC_MODE": _flag(policy.forbid_public_mode),
        "BW_FORBID_PAGE_BUILDER": _flag(policy.forbid_page_builder),
        "BW_FORBID_PUBLIC_BUILDER_PAGES": _flag(policy.forbid_public_builder),
        "BW_STORAGE_LIMIT_BYTES": str(max(0, policy.storage_limit_bytes)),
        "BW_MAX_ATTACHMENT_SIZE_BYTES": str(policy.upload_max_bytes),
        "BW_MAX_CONTENT_LENGTH_BYTES": str(max(policy.max_request_bytes, policy.upload_max_bytes)),
        "BW_PLATFORM_UPLOAD_BLACKLIST": ",".join(policy.blocked_extensions),
        "BW_FEDERATION_ENABLED": _flag(policy.federation_enabled),
        "BW_MEMORY_LIMIT_MB": str(policy.memory_mb),
        "BW_NOFILE_LIMIT": str(policy.nofile_limit),
        "BW_INSTANCE_STARTUP_TIMEOUT_SECONDS": str(cfg.limits.startup_timeout_seconds),
        # Threads for large responses on top of the tenant's own (tenant_entrypoint), as many as a standalone
        # wiki's worker has.
        "BW_DOWNLOAD_THREADS": str(TENANT_DOWNLOAD_THREADS),
        "BW_ALLOW_EXTERNAL_PLUGINS": _flag(cfg.allow_tenant_plugins and not quarantined),
        "BW_PLATFORM_OAUTH_ENABLED": "0",
    }
    if policy.expires_at:
        env["BW_INSTANCE_EXPIRES_AT"] = policy.expires_at
    if policy.tts_disabled:
        env["BW_MANAGED_TTS_DISABLED"] = "1"
    if tenant_network(cfg) == "isolated":
        # A download could only fail and be retried: a voice not in /data/piper-voices is reported missing.
        env["BW_TTS_PIPER_AUTO_DOWNLOAD"] = "0"
    if policy.tts_gpu is not None:
        env.update(BW_TTS_BACKEND="remote-gpu", BW_TTS_REMOTE_GPU_URL=policy.tts_gpu.url,
                   BW_TTS_REMOTE_GPU_AUTH_TOKEN=policy.tts_gpu.token,
                   BW_TTS_REMOTE_GPU_TIMEOUT=str(policy.tts_gpu.timeout))
    if policy.plugin_denylist:
        env["BW_MANAGED_PLUGIN_DENYLIST"] = ",".join(policy.plugin_denylist)
    if policy.oauth is not None:
        urls = policy.oauth.urls()
        env.update({
            "BW_PLATFORM_OAUTH_ENABLED": "1", "BW_PLATFORM_OAUTH_CLIENT_ID": policy.oauth.client_id,
            "BW_PLATFORM_OAUTH_CLIENT_SECRET": policy.oauth.client_secret,
            "BW_PLATFORM_OAUTH_PORTAL_BASE": policy.oauth.portal_base.rstrip("/"),
            "BW_PLATFORM_SERVICE_NAME": cfg.service_name, "BW_PLATFORM_SIGNIN_NAME": cfg.signin_name,
            "BW_PLATFORM_INSTANCE_ID": policy.oauth.instance_id,
            **{f"BW_PLATFORM_OAUTH_{name.upper()}_URL": url for name, url in urls.items()},
        })
        if policy.oauth.signin_mode:
            env["BW_PLATFORM_SIGNIN_MODE"] = policy.oauth.signin_mode
    return env


def _limits(spec: TenantSpec) -> dict[str, Any]:
    try:
        cpus = float(spec.policy.cpu_limit)
    except ValueError:
        cpus = 1.0
    return {"memory_mb": spec.policy.memory_mb, "cpus": cpus, "pids": spec.policy.pids_limit,
            "nofile": spec.policy.nofile_limit, "storage_bytes": max(0, spec.policy.storage_limit_bytes)}


def _upload_request(spec: TenantSpec) -> dict[str, Any]:
    return {"upload_max_mb": max(1, min(2048, spec.policy.upload_max_bytes // MIB)),
            "blocked_extensions": [item for item in spec.policy.blocked_extensions if item.isalnum()]}


def _two_step_off(result: dict[str, Any]) -> list[str]:
    """The account names a ``migrate`` task reports as having lost two-step verification."""
    names = result.get("two_step_off")
    return [str(name)[:200] for name in names if isinstance(name, str)] if isinstance(names, list) else []


def _token() -> str:
    return secrets.token_hex(8)


def routing_table(specs: Sequence[TenantSpec]) -> list[dict[str, Any]]:
    """The ``proxy.routes`` table: only hostnames the agent accepts, each owned by exactly one wiki.

    The agent refuses the whole table when one entry is invalid, so a single
    odd custom domain, or two wikis ending up with the same hostname (a
    changed URL suffix next to an apex wiki), would stop routing every wiki.
    Such hostnames are left out (a shared one for every claimant: routing it
    to either wiki would be a takeover) and logged instead.
    """
    claims: dict[str, list[str]] = {}
    wanted: dict[str, list[str]] = {}
    for spec in specs:
        if not AGENT_TENANT.fullmatch(spec.data_dir_name):
            continue
        hosts = sorted({host.lower().rstrip(".") for host in spec.hostnames})
        wanted[spec.data_dir_name] = hosts
        for host in hosts:
            claims.setdefault(host, []).append(spec.data_dir_name)
    table = []
    for tenant, hosts in wanted.items():
        usable = [host for host in hosts if AGENT_HOSTNAME.fullmatch(host) and len(claims[host]) == 1]
        dropped = sorted(set(hosts) - set(usable))
        if dropped:
            log.warning("Not routing %s for %s: invalid or claimed by several wikis", one_line(", ".join(dropped)[:500]),
                        tenant)
        if usable:
            table.append({"tenant": tenant, "hosts": usable[:MAX_HOSTS_PER_TENANT]})
    return table


class AgentRuntime:
    """See the module docstring. *config* defaults to the current portal's configuration."""

    def __init__(self, config: HostingConfig | None = None, *, client: Any = None, probe: Probe | None = None):
        self._config = config
        self._client = client
        self._probe = probe or http_health
        self._lock = threading.Lock()
        self._status: dict[str, tuple[float, TenantStatus]] = {}
        self._usage: dict[str, tuple[float, int]] = {}  # name -> (measured at, bytes)
        self._containers: tuple[float, dict[str, dict[str, Any]]] | None = None
        self._listing = threading.Lock()
        self._listing_failed: tuple[float, RuntimeFailure] | None = None
        self._routes_warned = False
        self._storage_checked: tuple[float, dict[str, Any]] | None = None

    # Plumbing

    def _cfg(self) -> HostingConfig:
        return self._config or current_app.config["HOSTING"]

    def _call(self, op: str, args: dict[str, Any], failure: str = "failed") -> dict[str, Any]:
        if self._client is None:
            self._client = connect()
        try:
            return self._client.call(op, args)
        except AgentError as error:
            raise RuntimeFailure(_AGENT_CODES.get(error.code, failure), f"{op}: {error.message}") from None

    def _root(self, cfg: HostingConfig, name: str) -> Path:
        return tenantfs.tenant_path(cfg.instances_dir, name)

    def _existing(self, cfg: HostingConfig, name: str) -> Path:
        root = self._root(cfg, name)
        if not tenantfs.is_tenant_dir(root):
            raise RuntimeFailure("not_found", name)
        return root

    def _task(self, name: str, request: dict[str, Any]) -> dict[str, Any]:
        """Run one :mod:`bananawiki.ops.tenant_task` action for tenant directory *name*."""
        answer = self._call("tenant.task", {"tenant": name, "request": request, "timeout": TASK_TIMEOUT})
        result = answer.get("result") if isinstance(answer, dict) else None
        if not isinstance(result, dict):
            raise RuntimeFailure("failed", "the tenant task gave no answer")
        if not result.get("ok"):
            raise TaskRefusal(str(result.get("error") or "failed"), str(result.get("detail") or "")[:300])
        return result

    def _prepare_storage(self, cfg: HostingConfig, spec: TenantSpec, reports: list[PlanReport] | None = None) -> None:
        """Have the agent adopt or verify the wiki's hard storage quota; *reports* collects the plan reports.

        Without *reports* the wiki's plan is reported (:meth:`_note_plan`) at
        once. The recovery's worker threads pass a list instead: they have no
        portal application context, so the recovery reports in its own thread
        once they are done.
        """
        result = self._call("tenant.quota", {"tenant": spec.data_dir_name, "prepare": True,
                                             "limits": _limits(spec)}, "not_configured")
        if not storage_accepted(result):
            raise RuntimeFailure("not_configured", "The runtime did not verify hard tenant storage quotas.")
        if reports is None:
            self._note_plan(cfg, spec, result)
        else:
            reports.append((spec, result))

    def _note_plan(self, cfg: HostingConfig, spec: TenantSpec, result: dict[str, Any]) -> None:
        """Tell the operator and the owner, once, that a wiki holds more than its storage plan.

        The agent adopts such a wiki (one that grew past its plan before it was
        enforced, or whose plan was lowered) at what it holds plus a small headroom rather than
        keeping it down, and says ``over_plan``: it serves, but cannot store
        anything new. A hosting event and an email to the owner say so the
        first time, and again only after it was back within its plan. Best
        effort: nothing here keeps the wiki from starting.
        """
        if "over_plan" not in result:  # an agent older than 1.7 never adopts above the plan
            return
        try:
            marker = self._state(cfg, spec).root / platform_backup.OVER_PLAN_NAME
            if not result["over_plan"]:
                marker.unlink(missing_ok=True)
                return
            if marker.exists():
                return
            held = int((result.get("storage_quota") or {}).get("byte_limit") or 0)
            plan = int((result.get("plan") or {}).get("storage_bytes") or 0)
            reason = (f"Holds more than its storage plan of {plan // MIB} MB: started with a hard limit of "
                      f"{held // MIB} MB, so it cannot store anything new until data is removed or its plan is "
                      "raised.")
            log.warning("Wiki %s: %s", spec.data_dir_name, reason)
            from .. import accounts, events, instances, notifications, urls

            events.record("instance", spec.instance_id, "storage.over_plan", None, reason)
            inst = instances.get(spec.instance_id)
            owner = accounts.get(inst["account_id"]) if inst else None
            if owner and owner.get("email") and not owner.get("deleted_at") and notifications.configured():
                notifications.send(owner["email"], "instance_storage_over_plan", username=owner["username"],
                                   lang=owner.get("language") or FALLBACK,
                                   slug=urls.original_slug(inst["subdomain"]) or inst["subdomain"],
                                   limit=str(plan // MIB))
            marker.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            marker.write_text(json.dumps({"plan_bytes": plan, "byte_limit": held}), encoding="utf-8")
        except Exception:  # noqa: BLE001 - a report must never keep the wiki from starting
            log.exception("Could not report that %s holds more than its storage plan", spec.data_dir_name)

    def _prepare_restored_storage(self, name: str, storage_bytes: int) -> None:
        result = self._call("tenant.quota", {"tenant": name, "prepare": True,
                                             "limits": {"storage_bytes": storage_bytes}}, "not_configured")
        if not storage_accepted(result):
            raise RuntimeFailure("not_configured", "The runtime did not verify restored tenant storage quotas.")

    def _state(self, cfg: HostingConfig, spec: TenantSpec) -> PluginState:
        return PluginState(cfg.platform_state_dir, spec.instance_id)

    def _forget(self, name: str) -> None:
        with self._lock:
            self._status.pop(name, None)
            self._usage.pop(name, None)
            self._containers = None

    def _container_map(self, *, fresh: bool = False) -> dict[str, dict[str, Any]]:
        asked = time.monotonic()
        with self._lock:
            cached = self._containers
        if cached and not fresh and asked - cached[0] < CONTAINERS_TTL:
            return cached[1]
        # One listing at a time: wikis probed side by side share its answer, or its failure, instead of each
        # taking one of the agent's few request slots for the same listing.
        with self._listing:
            with self._lock:
                cached, failed = self._containers, self._listing_failed
            if cached and (cached[0] > asked or not fresh and time.monotonic() - cached[0] < CONTAINERS_TTL):
                return cached[1]
            if failed and failed[0] > asked:
                raise RuntimeFailure(failed[1].code, failed[1].detail)
            now = time.monotonic()
            try:
                listing = self._call("tenant.list", {})
            except RuntimeFailure as error:
                with self._lock:
                    self._listing_failed = (time.monotonic(), error)
                raise
            found = {item["tenant"]: item for item in listing.get("tenants", []) if isinstance(item, dict)}
            with self._lock:
                self._containers = (now, found)
            return found

    def _record_path(self, cfg: HostingConfig, spec: TenantSpec) -> Path:
        return self._state(cfg, spec).root / "runtime.json"

    # Lifecycle

    def provision(self, spec: TenantSpec, *, admin_username: str, admin_password: str,
                  force_password_change: bool) -> None:
        cfg = self._cfg()
        Path(cfg.instances_dir).mkdir(mode=0o700, parents=True, exist_ok=True)
        tenantfs.create(self._root(cfg, spec.data_dir_name), prepare=lambda: self._prepare_storage(cfg, spec))
        try:
            self._task(spec.data_dir_name, {
                "action": "seed", "username": admin_username, "password": admin_password,
                "force_password_change": force_password_change, "onboarding": spec.policy.global_tour,
                **_upload_request(spec),
            })
        except RuntimeFailure as error:
            # The directory is this call's own (created just above): a seed that
            # finds a database in it must not read as "someone else's data",
            # which the portal would leave behind instead of cleaning up.
            if error.code == "data_exists":
                raise RuntimeFailure("failed", f"{spec.data_dir_name}: seed: {error.detail}") from None
            raise
        self._start(cfg, spec)

    def start(self, spec: TenantSpec) -> None:
        self._start(self._cfg(), spec)

    def _isolated(self, cfg: HostingConfig) -> dict[str, str]:
        """The wikis an update stopped because they did not serve under its release (name -> why)."""
        try:
            value = json.loads((Path(cfg.platform_state_dir) / ISOLATED_WIKIS).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as error:
            log.warning("Could not read %s: %s", ISOLATED_WIKIS, error)
            return {}
        tenants = value.get("tenants") if isinstance(value, dict) else None
        return {str(name): str(why) for name, why in tenants.items()} if isinstance(tenants, dict) else {}

    def _lift_isolation(self, cfg: HostingConfig, name: str) -> None:
        """Forget that an update isolated *name*: someone starts it explicitly."""
        isolated = self._isolated(cfg)
        if name not in isolated:
            return
        del isolated[name]
        path = Path(cfg.platform_state_dir) / ISOLATED_WIKIS
        temporary = path.with_name(f".{ISOLATED_WIKIS}.{secrets.token_hex(4)}")
        temporary.write_text(json.dumps({"schema": 1, "tenants": isolated}, indent=2, sort_keys=True) + "\n",
                             encoding="utf-8")
        os.replace(temporary, path)
        log.warning("Wiki %s, isolated by an update, is started explicitly again.", name)

    def _refuse_isolated(self, cfg: HostingConfig, spec: TenantSpec) -> None:
        reason = self._isolated(cfg).get(spec.data_dir_name)
        if reason is not None:
            raise RuntimeFailure("start_failed", "an update stopped this wiki because it did not serve under its "
                                 f"release ({reason[:200]}); start it explicitly once the cause is fixed")

    def _start(self, cfg: HostingConfig, spec: TenantSpec, *, recovering: bool = False,
               reports: list[PlanReport] | None = None) -> None:
        """Start (or restart) one wiki; *recovering*: the maintenance service's recovery, which skips isolated ones.

        Any other start is explicit (the portal, ``restart``, a restore) and
        lifts the isolation an update put on the wiki. The recovery checks
        again right before and right after it starts the container: an update
        may isolate the wiki while this start is in progress (its readiness
        timed out during a slow start), after the update's own stop already
        ran. The wiki is then stopped again, so it never serves under a
        release it was isolated from. *reports*: see :meth:`_prepare_storage`.
        """
        root = self._existing(cfg, spec.data_dir_name)
        if recovering:
            self._refuse_isolated(cfg, spec)
        else:
            self._lift_isolation(cfg, spec.data_dir_name)
        self._prepare_storage(cfg, spec, reports)
        tenantfs.clear_stale_state(root)
        tenantfs.ensure_layout(root)
        args: dict[str, Any] = {
            "tenant": spec.data_dir_name, "limits": _limits(spec), "internal_port": cfg.container_internal_port,
            "env": tenant_environment(spec, cfg, quarantined=self._state(cfg, spec).quarantined()),
        }
        args["network"] = tenant_network(cfg)
        if cfg.hosting_mode != "subdomain" and spec.port:
            args["publish_port"] = spec.port
        digest = hashlib.sha256((json.dumps(args, sort_keys=True) + cfg.container_image).encode()).hexdigest()
        record_path = self._record_path(cfg, spec)
        current = self._call("tenant.status", {"tenant": spec.data_dir_name})
        try:
            record = json.loads(record_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            record = {}
        if (current.get("running") and record.get("digest") == digest
                and record.get("started_at") == current.get("started_at")
                and current.get("image") == cfg.container_image
                and current.get("quota_protected") and current.get("ipv6_disabled")
                and storage_accepted(current)):
            return
        if recovering:
            self._refuse_isolated(cfg, spec)
        status = self._call("tenant.start", args, "start_failed")
        if recovering and spec.data_dir_name in self._isolated(cfg):
            self._stop(cfg, spec)
            self._refuse_isolated(cfg, spec)
        if not status.get("running"):
            raise RuntimeFailure("start_failed", f"{spec.data_dir_name}: the container exited at once")
        record_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        record_path.write_text(json.dumps({"digest": digest, "started_at": status.get("started_at")}),
                               encoding="utf-8")
        self._forget(spec.data_dir_name)

    def stop(self, spec: TenantSpec) -> None:
        self._stop(self._cfg(), spec)

    def _stop(self, cfg: HostingConfig, spec: TenantSpec) -> None:
        self._forget(spec.data_dir_name)
        if not tenantfs.is_tenant_dir(self._root(cfg, spec.data_dir_name)):
            return
        if not AGENT_TENANT.fullmatch(spec.data_dir_name):
            # The agent never runs a container under a name it refuses, such as a long archived name.
            return
        try:
            self._call("tenant.stop", {"tenant": spec.data_dir_name, "timeout": 15}, "stop_failed")
        except RuntimeFailure as error:
            if error.code != "not_found":
                raise
        self._record_path(cfg, spec).unlink(missing_ok=True)

    def restart(self, spec: TenantSpec, *, force: bool = False, policy_change: bool = False) -> None:
        cfg = self._cfg()
        if policy_change and spec.data_dir_name in self._isolated(cfg):
            # An update stopped this wiki; applying a policy is not someone starting it. The limits
            # are already applied, so its next explicit start uses the new policy.
            log.info("Not restarting %s for a policy change: an update isolated it.", spec.data_dir_name)
            return
        self._stop(cfg, spec)
        if force:
            with self._lock:
                self._status.clear()
                self._containers = None
        self._start(cfg, spec)

    def recover(self, specs: Sequence[TenantSpec]) -> int:
        """Start the wikis whose containers are missing or stuck, a few at a time.

        Every wiki is tried on its own: whatever one of them raises is logged
        and the others still start.
        """
        cfg = self._cfg()
        containers = self._container_map(fresh=True)
        isolated = self._isolated(cfg)
        pending = []
        for spec in specs:
            try:
                if not tenantfs.is_tenant_dir(self._root(cfg, spec.data_dir_name)):
                    log.warning("Not recovering %s: its data directory %s is missing", spec.instance_id,
                                spec.data_dir_name)
                    continue
                if spec.data_dir_name in isolated:
                    log.warning("Not recovering %s: an update stopped it because it did not serve under its "
                                "release (%s). Start it from the portal once the cause is fixed.",
                                spec.data_dir_name, isolated[spec.data_dir_name][:200])
                    continue
                item = containers.get(spec.data_dir_name)
                # A container running without verified storage quotas (when they are in use) or with an older
                # sandbox is restarted under them.
                if (item and item.get("running") and sandbox_current(item)
                        and self._judge(cfg, item).state in ("running", "starting")):
                    continue
            except Exception:  # noqa: BLE001 - one wiki must not keep the others down
                log.exception("Could not check %s", spec.data_dir_name)
                continue
            pending.append(spec)

        reports: list[PlanReport] = []

        def attempt(spec: TenantSpec) -> bool:
            try:
                self._stop(cfg, spec)
                self._start(cfg, spec, recovering=True, reports=reports)
                return True
            except RuntimeFailure as error:
                log.error("Could not recover %s: %s", spec.data_dir_name, error)
            except Exception:  # noqa: BLE001 - an exception would cancel the wikis queued after it
                log.exception("Could not recover %s", spec.data_dir_name)
            return False

        # BW_HOSTING_RECOVERY_MAX_WORKERS at once: the updater's readiness timeout counts on it.
        with ThreadPoolExecutor(max_workers=cfg.recovery_max_workers, thread_name_prefix="recover") as pool:
            started = sum(pool.map(attempt, pending))
        # Here, in the caller's thread: it has the portal's application context that the workers lack.
        for spec, result in reports:
            self._note_plan(cfg, spec, result)
        return started

    def relocate(self, instance_id: str, old_dir_name: str, new_dir_name: str) -> None:
        cfg = self._cfg()
        tenantfs.relocate(cfg.instances_dir, old_dir_name, new_dir_name)
        self._forget(old_dir_name)
        self._forget(new_dir_name)

    def destroy(self, spec: TenantSpec) -> None:
        cfg = self._cfg()
        self._stop(cfg, spec)
        tenantfs.remove_tree(self._root(cfg, spec.data_dir_name))
        tenantfs.remove_tree(self._state(cfg, spec).root)

    # Observation

    def _judge(self, cfg: HostingConfig, item: dict[str, Any]) -> TenantStatus:
        address, port = item.get("address"), int(item.get("internal_port") or cfg.container_internal_port)
        if address and self._probe(str(address), port):
            return TenantStatus("running")
        started = _started_at(item.get("started_at"))
        if started is not None and time.time() - started < cfg.limits.startup_timeout_seconds:
            return TenantStatus("starting")
        return TenantStatus("unhealthy", "the wiki does not answer /health")

    def status(self, spec: TenantSpec) -> TenantStatus:
        cfg = self._cfg()
        name = spec.data_dir_name
        now = time.monotonic()
        with self._lock:
            cached = self._status.get(name)
        if cached and cached[0] > now:
            return cached[1]
        if not tenantfs.is_tenant_dir(self._root(cfg, name)):
            result = TenantStatus("missing")
        else:
            try:
                item = self._container_map().get(name)
            except RuntimeFailure as error:
                return TenantStatus("unknown", error.code)
            result = self._judge(cfg, item) if item and item.get("running") else TenantStatus("stopped")
        with self._lock:
            self._status[name] = (now + (HEALTH_TTL if result.healthy else NEGATIVE_TTL), result)
        return result

    def _health(self) -> dict[str, Any]:
        """The agent's ``ping`` answer for the administrators' dashboard, asked at most once a minute per process
        (``{}`` when it does not answer)."""
        now = time.monotonic()
        with self._lock:
            cached = self._storage_checked
        if cached and cached[0] > now:
            return cached[1]
        try:
            answer = self._call("ping", {})
        except Exception:  # noqa: BLE001 - a dashboard must render whatever the agent does
            answer = None
        value = answer if isinstance(answer, dict) else {}
        with self._lock:
            self._storage_checked = (now + STORAGE_TTL, value)
        return value

    def storage_protection(self) -> dict[str, Any]:
        """Whether hosted wikis get hard storage quotas (``{setting, hard_quotas, refused, lost, reason}``; ``{}``:
        unknown).

        An agent from before ``lost`` never says it: as storage that never
        had hard quotas.
        """
        storage = self._health().get("storage")
        return {
            "setting": str(storage.get("setting") or ""), "hard_quotas": storage.get("hard_quotas") is True,
            "refused": storage.get("refused") is True, "lost": storage.get("lost") is True,
            "reason": str(storage.get("reason") or "")[:1000],
        } if isinstance(storage, dict) else {}

    def host_firewall(self) -> dict[str, Any]:
        """The latest check of the host firewall for tenant containers (``{loaded, reason, checked_at}``, ``loaded``
        None when not checked since the host started; ``{}``: an agent that does not say)."""
        found = self._health().get("firewall")
        if not isinstance(found, dict):
            return {}
        loaded = found.get("loaded")
        return {"loaded": loaded if isinstance(loaded, bool) else None, "reason": str(found.get("reason") or "")[:500],
                "checked_at": str(found.get("checked_at") or "")[:40]}

    def upstream(self, spec: TenantSpec) -> tuple[str, int] | None:
        cfg = self._cfg()
        if cfg.hosting_mode != "subdomain":
            return ("127.0.0.1", int(spec.port)) if spec.port else None
        try:
            item = self._container_map().get(spec.data_dir_name)
        except RuntimeFailure:
            return None
        if not item or not item.get("running") or not item.get("address"):
            return None
        try:
            address = ipaddress.ip_address(str(item["address"]))
        except ValueError:
            return None
        # Same rule as the agent's Caddy routes: only a container's bridge address.
        if not address.is_private or address.is_loopback:
            return None
        return str(address), int(item.get("internal_port") or cfg.container_internal_port)

    def usage(self, spec: TenantSpec, *, max_age: float | None = None) -> int:
        cfg = self._cfg()
        name = spec.data_dir_name
        now = time.monotonic()
        with self._lock:
            cached = self._usage.get(name)
        if cached and now - cached[0] < (USAGE_TTL if max_age is None else max_age):
            return cached[1]
        root = self._root(cfg, name)
        total = tenantfs.usage(root) if tenantfs.is_tenant_dir(root) else 0
        with self._lock:
            self._usage[name] = (now, total)
        return total

    def logs(self, spec: TenantSpec, name: str, max_bytes: int = 256 * 1024) -> LogTail:
        """Container output (Docker rotates it): ``access.log`` shows request lines, ``error.log`` the rest."""
        if name not in ("error.log", "access.log"):
            raise RuntimeFailure("invalid", "unknown log")
        cfg = self._cfg()
        self._existing(cfg, spec.data_dir_name)
        lines = self._call("tenant.logs", {"tenant": spec.data_dir_name, "lines": LOG_LINES}).get("lines", [])
        wanted = [str(line) for line in lines if bool(_ACCESS_LINE.match(str(line))) == (name == "access.log")]
        data = ("\n".join(wanted) + ("\n" if wanted else "")).encode("utf-8", "replace")
        tail = data[-max(0, max_bytes):]
        return LogTail(tail.decode("utf-8", "replace"), len(data), len(tail) < len(data))

    def analytics(self, spec: TenantSpec, days: int) -> dict[str, Any]:
        self._existing(self._cfg(), spec.data_dir_name)
        result = self._task(spec.data_dir_name, {"action": "analytics", "days": max(1, min(365, int(days)))})
        return {key: result.get(key) for key in ("window_days", "totals", "daily")}

    # Tenant database operations

    def list_users(self, spec: TenantSpec, *, limit: int = 200, offset: int = 0) -> tuple[list[WikiUser], int]:
        self._existing(self._cfg(), spec.data_dir_name)
        result = self._task(spec.data_dir_name, {"action": "list_users", "limit": max(1, min(1000, limit)),
                                                 "offset": max(0, offset)})
        users = [WikiUser(str(row.get("username", ""))[:200], str(row.get("role", ""))[:200],
                          str(row.get("created_at", ""))[:200])
                 for row in result.get("users", []) if isinstance(row, dict)]
        total = result.get("total")
        return users, total if type(total) is int else len(users)

    def list_links(self, spec: TenantSpec, *, limit: int = 500, offset: int = 0) -> tuple[list[WikiAccount], int]:
        self._existing(self._cfg(), spec.data_dir_name)
        result = self._task(spec.data_dir_name, {"action": "list_links", "limit": max(1, min(1000, limit)),
                                                 "offset": max(0, offset)})
        accounts = []
        for row in result.get("users", []):
            if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]:
                continue
            link = row.get("link")
            link = {key: str(link.get(key) or "")[:200] for key in ("account_id", "portal_username", "linked_at")} \
                if isinstance(link, dict) and link.get("account_id") else None
            accounts.append(WikiAccount(
                id=row["id"][:200], username=str(row.get("username") or "")[:200], role=str(row.get("role") or "")[:20],
                email=str(row.get("email") or "")[:254], status=str(row.get("status") or "")[:20],
                password_set=bool(row.get("password_set", True)), link=link))
        total = result.get("total")
        return accounts, total if type(total) is int else len(accounts)

    def link_users(self, spec: TenantSpec, links: Sequence[tuple[str, str, str]], *, actor: str,
                   rule: str) -> tuple[list[str], dict[str, str]]:
        self._existing(self._cfg(), spec.data_dir_name)
        result = self._task(spec.data_dir_name, {
            "action": "link_users", "actor": actor[:200], "rule": rule[:40],
            "links": [{"user_id": user_id, "account_id": account_id, "portal_username": name[:200]}
                      for user_id, account_id, name in links]})
        asked = {user_id for user_id, _account, _name in links}
        linked = [value for value in result.get("linked", []) if isinstance(value, str) and value in asked]
        refused = {str(item.get("user_id")): str(item.get("reason") or "refused")[:40]
                   for item in result.get("refused", []) if isinstance(item, dict) and item.get("user_id") in asked}
        return linked, refused

    def unlink_user(self, spec: TenantSpec, wiki_user_id: str, *, actor: str) -> str | None:
        self._existing(self._cfg(), spec.data_dir_name)
        result = self._task(spec.data_dir_name, {"action": "unlink_user", "user_id": wiki_user_id, "actor": actor[:200]})
        account_id = result.get("account_id")
        return account_id[:200] if isinstance(account_id, str) and account_id else None

    def create_linked_user(self, spec: TenantSpec, *, username: str, role: str, account_id: str,
                           portal_username: str, similar: bool, actor: str) -> MadeAccount:
        self._existing(self._cfg(), spec.data_dir_name)
        result = self._task(spec.data_dir_name, {
            "action": "create_linked_user", "username": username, "role": role, "account_id": account_id,
            "portal_username": portal_username[:200], "similar": bool(similar), "actor": actor[:200]})
        made = MadeAccount(*(value[:200] if isinstance(value, str) else ""
                             for value in (result.get(key) for key in ("user_id", "username", "reason", "suggestion"))))
        if not made.reason and not (made.user_id and made.username):
            raise RuntimeFailure("failed", "the wiki did not say which account it made")
        return made

    def delete_linked_user(self, spec: TenantSpec, wiki_user_id: str, *, account_id: str, actor: str) -> str:
        self._existing(self._cfg(), spec.data_dir_name)
        result = self._task(spec.data_dir_name, {"action": "delete_linked_user", "user_id": wiki_user_id,
                                                 "account_id": account_id, "actor": actor[:200]})
        return str(result.get("reason") or "")[:40]

    def set_user_password(self, spec: TenantSpec, username: str, password: str, role: str) -> None:
        self._existing(self._cfg(), spec.data_dir_name)
        self._task(spec.data_dir_name, {"action": "set_password", "username": username, "password": password,
                                        "role": role})

    def remove_user(self, spec: TenantSpec, username: str) -> None:
        self._existing(self._cfg(), spec.data_dir_name)
        self._task(spec.data_dir_name, {"action": "remove_user", "username": username})

    def reset_admin_password(self, spec: TenantSpec, admin_username: str, new_password: str) -> str:
        return self.reset_admins(spec, admin_username, new_password)[0]

    def reset_admins(self, spec: TenantSpec, admin_username: str, new_password: str, *,
                     every_admin: bool = False) -> tuple[str, list[str]]:
        cfg = self._cfg()
        self._existing(cfg, spec.data_dir_name)
        request = {"action": "reset_admin", "username": admin_username, "password": new_password,
                   "every_admin": bool(every_admin)}
        if every_admin and self._running(spec):
            # After a change of owner the wiki stops first, so the reset runs in a task container of its own:
            # plugin code the previous owner chose, loaded in the running wiki, could otherwise undo it.
            self._stop(cfg, spec)
            try:
                result = self._task(spec.data_dir_name, request)
            finally:
                self._start(cfg, spec)
        else:
            result = self._task(spec.data_dir_name, request)
        ids = result.get("user_ids")
        user_ids = [value[:200] for value in ids[:500] if isinstance(value, str) and value] \
            if isinstance(ids, list) else []
        return str(result.get("username") or admin_username)[:200], user_ids

    def reset_content(self, spec: TenantSpec, *, admin_username: str, admin_password: str) -> None:
        cfg = self._cfg()
        root = self._existing(cfg, spec.data_dir_name)
        self._prepare_storage(cfg, spec)
        tenantfs.reset_content(root)
        self._task(spec.data_dir_name, {
            "action": "seed", "username": admin_username, "password": admin_password, "force_password_change": True,
            "onboarding": spec.policy.global_tour, **_upload_request(spec),
        })

    def apply_limits(self, spec: TenantSpec) -> None:
        cfg = self._cfg()
        self._existing(cfg, spec.data_dir_name)
        self._prepare_storage(cfg, spec)
        self._task(spec.data_dir_name, {"action": "apply_policy", **_upload_request(spec)})

    # Copies and archives

    def _snapshot(self, name: str, *, portable: bool = False) -> tenant_archives.DatabaseCopy:
        """A fresh database copy inside the tenant directory, with the size and SHA-256 its task reported.

        The wiki can change the copy before the host reads it: archives and
        host copies check it against what the task reported (see
        :func:`.archives.open_copy` and :func:`.archives.save_copy`).
        """
        file_name = f"snap-{_token()}.db"
        relative = f"{tenantfs.EXCHANGE}/{file_name}"
        result = self._task(name, {"action": "snapshot", "name": file_name, "portable": portable})
        size, digest = result.get("size"), result.get("sha256")
        if type(size) is not int or size < 0 or not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            with contextlib.suppress(RuntimeFailure):
                tenantfs.unlink(self._root(self._cfg(), name), relative)
            raise RuntimeFailure("failed", "the tenant task did not report the size and SHA-256 of its database copy")
        return tenant_archives.DatabaseCopy(relative, size, digest)

    @staticmethod
    def _budget(cfg: HostingConfig, spec: TenantSpec) -> int | None:
        """What the wiki's archives may hold, as in a platform backup: from ``spec.policy.storage_limit_bytes``
        (0: none), or the hard limit the agent adopted the wiki at above that plan."""
        return platform_backup.byte_budget(platform_backup.held_limit(
            cfg.platform_state_dir, spec.instance_id, spec.policy.storage_limit_bytes or None))

    def export_archive(self, spec: TenantSpec, destination_dir: Path) -> Path:
        """The wiki's portable archive, bounded like a platform backup bounds the wiki (:meth:`_budget`; exports
        of every wiki share one folder)."""
        cfg = self._cfg()
        root = self._existing(cfg, spec.data_dir_name)
        budget = self._budget(cfg, spec)
        copy = self._snapshot(spec.data_dir_name, portable=True)
        try:
            return tenant_archives.export(root, copy, Path(destination_dir), spec.slug.split("--terminated-")[0],
                                          cfg.archives, budget=budget)
        except OSError as error:
            code = "no_space" if error.errno in (errno.ENOSPC, errno.EDQUOT) else "failed"
            raise RuntimeFailure(code, f"{spec.data_dir_name}: {error.strerror or error}") from None
        finally:
            tenantfs.unlink(root, copy.path)

    def import_archive(self, spec: TenantSpec, archive: Path) -> list[str]:
        cfg = self._cfg()
        root = self._root(cfg, spec.data_dir_name)
        if os.path.lexists(root):
            raise RuntimeFailure("data_exists", spec.data_dir_name)
        base = Path(cfg.instances_dir)
        base.mkdir(mode=0o700, parents=True, exist_ok=True)
        tenantfs.create(root, prepare=lambda: self._prepare_storage(cfg, spec))
        try:
            tenant_archives.unpack(Path(archive), root, cfg.archives)
            tenantfs.ensure_layout(root)
        except BaseException as error:
            # *root* is this call's own: tenantfs.create raises data_exists,
            # before anything is written, for a directory that was already
            # there. The cleanup must not replace the verdict; whatever it
            # leaves behind, the portal's destroy() removes.
            try:
                tenantfs.remove_tree(root)
            except RuntimeFailure as cleanup:
                log.warning("Import folder %s left behind: %s", root.name, cleanup)
            if isinstance(error, OSError):
                code = "no_space" if error.errno in (errno.ENOSPC, errno.EDQUOT) else "failed"
                raise RuntimeFailure(code, f"{spec.data_dir_name}: {error.strerror or error}") from None
            raise
        result = self._task(spec.data_dir_name, {"action": "migrate", "imported": True,
                                                 "policy": _upload_request(spec)})
        self._start(cfg, spec)
        return _two_step_off(result)

    def duplicate(self, source: TenantSpec, target: TenantSpec) -> list[str]:
        cfg = self._cfg()
        # The target first: whatever else fails, the portal then cleans up a
        # directory this call may have made, never one that was already there.
        target_root = self._root(cfg, target.data_dir_name)
        if os.path.lexists(target_root):
            raise RuntimeFailure("data_exists", target.data_dir_name)
        source_root = self._existing(cfg, source.data_dir_name)
        budget = platform_backup.byte_budget(target.policy.storage_limit_bytes or None)
        copy = self._snapshot(source.data_dir_name)
        try:
            tenantfs.create(target_root, prepare=lambda: self._prepare_storage(cfg, target))
            # A copy the source wiki changed, or one over the target's byte
            # budget, is refused and leaves no database behind; the portal
            # then destroys the target.
            tenant_archives.save_copy(source_root, copy, target_root / "bananawiki.db", max_bytes=budget)
        finally:
            tenantfs.unlink(source_root, copy.path)
        # The files get the same budget as the database copy, as in an export.
        files = tenantfs.TreeCopy(budget)
        for folder in tenantfs.ASSET_FOLDERS:
            for origin in (f"storage/{folder}", folder):
                tenantfs.copy_tree(source_root, origin, target_root / "storage" / folder, files)
        for folder in ("favicons", "translations"):
            tenantfs.copy_tree(source_root, folder, target_root / folder, files)
        result = self._task(target.data_dir_name, {"action": "migrate", "revoke_credentials": True,
                                                   "policy": _upload_request(target)})
        self._start(cfg, target)
        return _two_step_off(result)

    # Plugin safety

    def plugins_quarantined(self, spec: TenantSpec) -> bool:
        try:
            return self._state(self._cfg(), spec).quarantined()
        except RuntimeFailure:
            return False

    def _running(self, spec: TenantSpec) -> bool:
        item = self._container_map(fresh=True).get(spec.data_dir_name)
        return bool(item and item.get("running"))

    def _capture(self, cfg: HostingConfig, spec: TenantSpec, label: str) -> str:
        """Keep a database copy in the wiki's plugin safety state. No quota bounds that folder and the wiki (its
        plugins) may be running: the copy goes in only as its task reported it, and within the wiki's byte budget
        as in a platform backup."""
        root = self._existing(cfg, spec.data_dir_name)
        state = self._state(cfg, spec)
        budget = self._budget(cfg, spec)
        copy = self._snapshot(spec.data_dir_name)
        state.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        incoming = state.root / f".incoming-{_token()}.db"
        try:
            tenant_archives.save_copy(root, copy, incoming, max_bytes=budget)
            return state.add(incoming, label)
        finally:
            tenantfs.unlink(root, copy.path)
            incoming.unlink(missing_ok=True)

    def quarantine_plugins(self, spec: TenantSpec) -> str:
        """Kill switch: the marker first (it is what keeps plugin code off), then the database rows."""
        cfg = self._cfg()
        self._existing(cfg, spec.data_dir_name)
        self._state(cfg, spec).set_quarantine(True)
        was_running = self._running(spec)
        self._stop(cfg, spec)
        try:
            self._capture(cfg, spec, "operator-quarantine")
        except (RuntimeFailure, OSError) as error:
            # The forensic copy never holds up the kill switch.
            log.warning("No forensic snapshot for %s: %s", spec.data_dir_name, error)
            kept = "no copy of the database could be kept"
        else:
            kept = "a copy of the database was kept"
        disabled = int(self._task(spec.data_dir_name, {"action": "quarantine"}).get("disabled") or 0)
        if was_running:
            self._start(cfg, spec)
        return f"External plugins quarantined; {disabled} plugin(s) disabled; {kept}."

    def lift_plugin_quarantine(self, spec: TenantSpec) -> str:
        cfg = self._cfg()
        self._state(cfg, spec).set_quarantine(False)
        if self._running(spec):
            self._stop(cfg, spec)
            self._start(cfg, spec)
        return "Plugin quarantine lifted; plugins the quarantine disabled stay off until an administrator enables them."

    def list_plugin_snapshots(self, spec: TenantSpec) -> list[dict[str, Any]]:
        try:
            return self._state(self._cfg(), spec).listing()
        except RuntimeFailure:
            return []

    def capture_plugin_snapshot(self, spec: TenantSpec) -> str:
        return self._capture(self._cfg(), spec, "pre-enable")

    def restore_plugin_snapshot(self, spec: TenantSpec, name: str | None = None) -> str:
        """Roll back to a platform-held ``pre-enable`` copy; plugins stay quarantined afterwards."""
        cfg = self._cfg()
        root = self._existing(cfg, spec.data_dir_name)
        state = self._state(cfg, spec)
        chosen, path = state.restorable(name)
        was_running = self._running(spec)
        self._stop(cfg, spec)
        try:
            self._capture(cfg, spec, "before-restore")
        except (RuntimeFailure, OSError):
            # Nothing was restored: a wiki that was serving serves again.
            if was_running:
                try:
                    self._start(cfg, spec)
                except RuntimeFailure as error:
                    log.warning("%s stays stopped: %s", spec.data_dir_name, error)
            raise
        incoming = f"restore-{_token()}.db"
        tenantfs.ensure_exchange(root)
        tenantfs.write_into(root, tenantfs.EXCHANGE, incoming, path)
        try:
            self._task(spec.data_dir_name, {"action": "restore_db", "name": incoming})
        finally:
            tenantfs.unlink(root, f"{tenantfs.EXCHANGE}/{incoming}")
        state.set_quarantine(True)
        if was_running:
            self._start(cfg, spec)
        return f"Snapshot {chosen} restored; external plugins stay quarantined until the quarantine is lifted."

    # Routing and custom domains

    def check_domain(self, domain: str, token: str) -> DomainCheck:
        cfg = self._cfg()
        return dnscheck.check(domain, token, cfg.custom_domain_target, cfg.custom_domain_ips,
                              allow_proxied=cfg.custom_domain_allow_proxied)

    def inspect_domain(self, domain: str, token: str) -> dict[str, Any]:
        """Record by record, what DNS shows for a claim (the domain page's checklist; see dnscheck.inspect)."""
        cfg = self._cfg()
        return dnscheck.inspect(domain, token, cfg.custom_domain_target, cfg.custom_domain_ips,
                                allow_proxied=cfg.custom_domain_allow_proxied)

    def lookup_addresses(self, name: str) -> tuple[str, ...]:
        """The A/AAAA addresses of *name* (the platform's own, shown to owners of root domains)."""
        return dnscheck.addresses(name)

    def sync_routes(self, specs: Sequence[TenantSpec]) -> dict[str, Any] | None:
        if self._cfg().hosting_mode != "subdomain":
            return None
        routes = routing_table(specs)
        try:
            return self._call("proxy.routes", {"routes": routes})
        except RuntimeFailure as error:
            if error.code != "not_configured":
                raise
            if not self._routes_warned:
                log.warning("The runtime agent cannot publish tenant routes (%s); run 'bananawiki update' so the "
                            "agent and the Caddy configuration are installed.", error.detail)
                self._routes_warned = True
        return None

    # Platform backups

    def backup_key(self) -> bytes:
        return crypto.load_key(os.environ.get("HOSTING_BACKUP_ENCRYPTION_KEY", ""), self._cfg().backup_key_path)

    def _backup_copy(self, tenant: str) -> tenant_archives.DatabaseCopy | None:
        try:
            return self._snapshot(tenant)
        except RuntimeFailure as error:
            # db_unsafe (a database the tenant replaced with a link) is for the
            # backup to report: that wiki is not held in full.
            if error.code == "db_missing":
                log.warning("Backing up %s without its database: %s", tenant, error)
                return None
            if isinstance(error, TaskRefusal):
                # Its sandbox ran and refused (a damaged database): no sign of a platform fault.
                raise platform_backup.WikiFault(error.code, error.detail) from None
            raise

    def export_platform(self, destination_dir: Path) -> Path:
        cfg = self._cfg()
        exported = self._export_platform(cfg, Path(destination_dir))
        self._record_platform_backup(cfg, exported)
        return exported.path

    def _export_platform(self, cfg: HostingConfig, destination_dir: Path) -> platform_backup.Exported:
        return platform_backup.export(cfg, destination_dir, self.backup_key(), self._backup_copy,
                                      lambda tenant, copy: tenantfs.unlink(self._root(cfg, tenant), copy),
                                      self._answers)

    def _answers(self) -> bool:
        """Whether the agent and its Docker daemon answer: a wiki's failure may have been theirs."""
        try:
            answer = self._call("ping", {})
        except Exception:  # noqa: BLE001 - whatever the failure, the runtime is not answering
            return False
        return isinstance(answer, dict) and answer.get("docker") is True

    def _record_platform_backup(self, cfg: HostingConfig, exported: platform_backup.Exported) -> None:
        """Note a backup that now exists (handed out, or uploaded) for :meth:`platform_backup_status`."""
        path = Path(cfg.platform_state_dir) / BACKUP_STATE
        finished = datetime.now(UTC).isoformat(timespec="seconds")
        try:
            size = exported.path.stat().st_size
        except OSError:
            size = None
        if size is not None and size > cfg.archives.import_max_bytes:
            # A restore refuses a part above the upload limit: the operator must know before needing it.
            log.warning("The platform backup %s is %d bytes, more than HOSTING_IMPORT_MAX_BYTES (%d): raise it "
                        "before restoring this backup", exported.path.name, size, cfg.archives.import_max_bytes)
        try:
            with _state_lock(path):
                complete = self.platform_backup_status().get("complete_at") if exported.skipped else finished
                _write_state(path, {"finished_at": finished, "complete_at": complete,
                                    "skipped": list(exported.skipped), "size": size})
        except OSError as error:
            log.warning("The platform backup status was not saved: %s", error)

    def platform_backup_status(self) -> dict[str, Any]:
        try:
            data = json.loads((Path(self._cfg().platform_state_dir) / BACKUP_STATE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        items = data.get("skipped")
        skipped = [{"tenant": item["tenant"], "detail": item["detail"],
                    "code": item["code"] if item["code"] in FAILURE_CODES else "failed"}
                   for item in (items if isinstance(items, list) else ())
                   if isinstance(item, dict) and all(isinstance(item.get(k), str) for k in ("tenant", "code", "detail"))]
        status = {"finished_at": data.get("finished_at") if isinstance(data.get("finished_at"), str) else None,
                  "complete_at": data.get("complete_at") if isinstance(data.get("complete_at"), str) else None,
                  "skipped": skipped}
        if type(data.get("size")) is int:
            status["size"] = data["size"]  # bytes of the latest backup file
        return status

    def restore_platform(self, archives: Sequence[Path]) -> None:
        cfg = self._cfg()
        # Refuse a populated platform before changing its runtime. A rejected
        # backup must never pause every live wiki as a side effect.
        platform_backup.check_restore_target(cfg)
        if self._container_map(fresh=True):
            raise RuntimeFailure("data_exists", "restore onto a fresh installation without tenant containers")
        secret_path = Env().path("HOSTING_SECRET_KEY_PATH", str(LEGACY_DATA_DIR / ".secret_key"))
        platform_backup.restore(cfg, [Path(item) for item in archives], self.backup_key, secret_path,
                                prepare_tenant=self._prepare_restored_storage)

    # Google Drive

    def _drive_settings(self) -> gdrive.DriveSettings:
        from .. import settings

        return gdrive.DriveSettings.from_row(settings.load())

    def _drive_state_path(self, cfg: HostingConfig) -> Path:
        return Path(cfg.platform_state_dir) / "gdrive.json"

    def _drive_state(self, cfg: HostingConfig) -> dict[str, str]:
        try:
            data = json.loads(self._drive_state_path(cfg).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save_drive_state(self, cfg: HostingConfig, **values: str) -> None:
        path = self._drive_state_path(cfg)
        # Retention relies on last_complete: no overlapping backup may drop it, nor a reader see half a file.
        with _state_lock(path):
            _write_state(path, {**self._drive_state(cfg), **values})

    def gdrive_test(self) -> str:
        settings = self._drive_settings()
        return f"Folder: {gdrive.test(gdrive.service(settings), settings)}"

    def gdrive_backup_now(self) -> str:
        cfg = self._cfg()
        settings = self._drive_settings()
        client = gdrive.service(settings)
        self._save_drive_state(cfg, last_attempt=datetime.now().isoformat())
        root = Path(cfg.archives.export_temp_dir)
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix="bwh-gdrive-", dir=root))
        try:
            exported = self._export_platform(cfg, work)
            name = gdrive.upload(client, settings, exported.path)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        # Recorded once uploaded: a backup that never reached Drive exists nowhere.
        self._record_platform_backup(cfg, exported)
        if not exported.skipped:
            # Drive dates the file when it receives it, after the export started
            # (by its own clock, though): the name pins it whatever the clocks say.
            self._save_drive_state(cfg, last_success=datetime.now().isoformat(),
                                   last_complete=exported.started.isoformat(), last_complete_name=name)
            removed = gdrive.prune(client, settings)
            return f"{name} uploaded; {removed} old backup(s) removed."
        self._save_drive_state(cfg, last_success=datetime.now().isoformat())
        # Retention keeps the latest complete backup and everything after it:
        # they may hold the only copy of the wikis this one is missing.
        state = self._drive_state(cfg)
        removed = 0
        try:
            complete = datetime.fromisoformat(state["last_complete"])
        except (KeyError, TypeError, ValueError):
            complete = None
        if complete is not None and complete.tzinfo is not None:
            horizon = min(datetime.now(UTC), complete + timedelta(days=settings.retention_days))
            removed = gdrive.prune(client, settings, now=horizon, keep=(str(state.get("last_complete_name") or ""),))
        missing = [item["tenant"] for item in exported.skipped]
        listed = ", ".join(missing[:10]) + (f" and {len(missing) - 10} more" if len(missing) > 10 else "")
        return (f"{name} uploaded without {listed}; {removed} old backup(s) removed, "
                "the latest complete one is kept.")

    def store_gdrive_credentials(self, content: bytes) -> str:
        path = Path(self._cfg().database_path).parent / ".gdrive_credentials.json"
        return str(gdrive.store_credentials(content, path))

    def _scheduled_drive_backup(self, cfg: HostingConfig) -> None:
        settings = self._drive_settings()
        if not settings.enabled:
            return
        state = self._drive_state(cfg)
        now = datetime.now()

        def moment(key: str) -> datetime | None:
            """When it happened; None for a time still to come, which a wrong clock wrote: waiting for it could
            stop the backups for years. (Local time goes back an hour in autumn: that much is normal.)"""
            try:
                at = datetime.fromisoformat(state[key])
                return at if at - now <= timedelta(hours=2) else None
            except (KeyError, TypeError, ValueError):
                return None

        attempt = moment("last_attempt")
        if not gdrive.due(settings, moment("last_success"), now) or (
                attempt and (now - attempt).total_seconds() < GDRIVE_RETRY_SECONDS):
            return
        try:
            log.info("Scheduled Google Drive backup: %s", self.gdrive_backup_now())
        except RuntimeFailure as error:
            log.error("Scheduled Google Drive backup failed: %s", error)
        except Exception:  # noqa: BLE001 - retried after GDRIVE_RETRY_SECONDS like any failure, never in a loop
            log.exception("Scheduled Google Drive backup failed")

    # Maintenance

    def maintenance_tick(self) -> None:
        """Periodic runtime work: leftovers, legacy 1.4 logs, scheduled Drive backups."""
        cfg = self._cfg()
        self._prune_leftovers(cfg)
        self._scheduled_drive_backup(cfg)

    def _prune_leftovers(self, cfg: HostingConfig) -> None:
        base = Path(cfg.instances_dir)
        if not base.is_dir():
            return
        now = time.time()
        for entry in base.iterdir():
            try:
                if entry.name.startswith(".import-") and now - entry.lstat().st_mtime > LEFTOVER_SECONDS:
                    tenantfs.remove_tree(entry)
                elif tenantfs.DATA_DIR_NAME.fullmatch(entry.name) and tenantfs.is_tenant_dir(entry):
                    self._prune_tenant(entry, now)
            except (OSError, RuntimeFailure) as error:
                log.warning("Could not tidy %s: %s", entry.name, error)

    @staticmethod
    def _prune_tenant(root: Path, now: float) -> None:
        """Remove old log files left by 1.4 (wikis log to Docker) and stale exchange copies."""
        for name in LEGACY_LOGS:
            path = root / name
            if path.is_file() and not path.is_symlink() and now - path.lstat().st_mtime > LEGACY_LOG_SECONDS:
                tenantfs.unlink(root, name)
        exchange = root / tenantfs.EXCHANGE
        if exchange.is_dir() and not exchange.is_symlink():
            for item in exchange.iterdir():
                if now - item.lstat().st_mtime > LEFTOVER_SECONDS:
                    tenantfs.unlink(root, f"{tenantfs.EXCHANGE}/{item.name}")


@contextlib.contextmanager
def _state_lock(path: Path) -> Iterator[None]:
    """Serialise read-modify-writes of a platform state file: the web workers and the maintenance service
    both back up."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = os.open(path.with_name(f".{path.name}.lock"), os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield
    finally:
        os.close(lock)


def _write_state(path: Path, data: dict[str, Any]) -> None:
    """Replace a small platform state file in one step (a reader never sees half of it)."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    pending = path.with_name(f".{path.name}.{_token()}")
    try:
        pending.write_text(json.dumps(data), encoding="utf-8")
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


def create_runtime(config: HostingConfig | None = None) -> AgentRuntime:
    return AgentRuntime(config)
