"""The hosting maintenance service (``python -m hosting.maintenance --interval 300``).

Runs outside the web workers so reloads never duplicate or skip
retention-critical work. At start it asks the runtime to bring back every
wiki the database says is running (the 1.4 updater removes all tenant
containers and waits for them to return). Then, every *interval* seconds,
:func:`run_once` performs one pass:

* lift timed suspensions of wikis and accounts that have run out;
* warn owners before their wikis expire, terminate expired wikis (they
  enter the grace period, and their owners are told) and delete data whose
  grace period ended;
* suspend non-admin wikis that materially exceed their storage cap, and reopen
  those suspended only for storage once they fit within their limit again
  (their owners are told both times);
* renew custom-domain proofs;
* delete denied accounts past the configured timeout and accounts whose
  scheduled deletion is due (their wikis are terminated first);
* email administrators about requests waiting for them (immediately, as a
  digest or daily, see :mod:`.notifications`) and owners about decisions on
  their own requests; purge deleted-account tombstones and old notices;
* prune expired sessions, rate-limit hits, OAuth grants, the email log and stale uploads,
  and moderation log entries older than ``HOSTING_EVENT_RETENTION_DAYS`` (10 years);
* start again the wikis marked running whose container is gone or stuck (the
  Docker daemon restarted, or the wiki crashed), then publish the routing table.

Each wiki or account is handled on its own: one that fails is logged and
retried on a later pass, and after three failures in a row it waits between
attempts (15 minutes, doubling up to a day; see
:func:`.instances.maintenance_due`).

A runtime may also define ``maintenance_tick()``; it is called at the end of
every pass for runtime-side periodic work (scheduled Google Drive backups,
pruning 1.4 log files and interrupted imports).
"""

from __future__ import annotations

import argparse
import logging
import shutil
import signal
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from flask import Flask

from ..core import logformat
from ..core.timeutil import now_sql, sql_in
from . import (
    accounts,
    api_tokens,
    attention,
    connected,
    domains,
    email,
    events,
    instances,
    notifications,
    signouts,
)
from .db import connection_scope, db

log = logging.getLogger("bananawiki.hosting.maintenance")
_stop = threading.Event()


def _delete_account(account_id: str) -> None:
    accounts.check_deletable(account_id)
    # What the administrator chose when scheduling it, for the account's accounts in the wikis and apps.
    account = accounts.get(account_id) or {}
    linked = accounts.linked_choice(account.get("pending_deletion_linked"))
    instances.terminate_all(account_id, actor_id=None)
    accounts.delete(account_id, linked=linked, choices=connected.load_choices(account.get("pending_deletion_choices")))


def _per_account(name: str, step: str, ids: list[str], action: Callable[[str], Any]) -> int:
    """Run *action* for every account id on its own; returns how many succeeded.

    A failing account is logged and retried on a later pass: one wiki that
    cannot be stopped must not hold up every deletion queued after it. One
    that failed several passes in a row waits between attempts (see
    :func:`instances.maintenance_due`). A stop request ends the step between
    two accounts.
    """
    done = 0
    for item in ids:
        if _stop.is_set():
            break
        failures = instances.maintenance_due("account", item, step)
        if failures is None:
            continue
        try:
            action(item)
        except Exception as error:  # noqa: BLE001 - one account must not block the others
            log.exception("Maintenance step %s failed for %s", name, item)
            instances.maintenance_result("account", item, step, failures, error)
            continue
        done += 1
        instances.maintenance_result("account", item, step, failures)
    return done


def _prune() -> None:
    db.execute("DELETE FROM hosting_rate_limit_hits WHERE hit_at < ?", (sql_in(days=-1),))
    db.execute("DELETE FROM hosting_login_attempts WHERE attempted_at < ?", (sql_in(days=-1),))
    db.execute("DELETE FROM hosting_account_sessions WHERE expires_at < ? OR revoked_at < ?",
               (sql_in(days=-30), sql_in(days=-30)))
    db.execute("DELETE FROM hosting_oauth_authorization_codes WHERE expires_at < ?", (now_sql(),))
    db.execute("DELETE FROM hosting_oauth_access_tokens WHERE expires_at < ?", (now_sql(),))
    api_tokens.prune()
    signouts.prune()
    connected.prune()
    email.prune()


def _prune_uploads(app: Flask) -> None:
    cutoff = time.time() - 24 * 3600
    for root in (app.config["HOSTING"].archives.import_temp_dir, app.config["HOSTING"].archives.export_temp_dir):
        directory = Path(root)
        if not directory.is_dir():
            continue
        for entry in directory.iterdir():
            try:
                if not entry.is_symlink() and entry.stat().st_mtime < cutoff:
                    shutil.rmtree(entry, ignore_errors=True) if entry.is_dir() else entry.unlink()
            except OSError:
                continue


def _steps(app: Flask) -> list[tuple[str, Callable[[], Any]]]:
    return [
        ("instance suspensions", instances.lift_expired_suspensions),
        ("account suspensions", lambda: _per_account(
            "account suspensions", "lift_account_suspension", accounts.expired_suspensions(),
            lambda i: accounts.unsuspend(i, actor_id=None, automatic=True))),
        ("expiry warnings", instances.warn_expiring),
        ("expired wikis", instances.terminate_expired),
        ("grace periods", instances.purge_expired_grace_periods),
        ("storage suspensions", instances.lift_storage_suspensions),
        ("storage quotas", instances.enforce_storage_quotas),
        ("custom domains", domains.refresh),
        ("denied accounts", lambda: _per_account("denied accounts", "delete_account", accounts.expired_denials(),
                                                 _delete_account)),
        ("scheduled deletions", lambda: _per_account("scheduled deletions", "delete_account",
                                                     accounts.due_deletions(), _delete_account)),
        ("attention emails", notifications.send_attention),
        ("decision emails", notifications.send_decisions),
        ("tombstones", accounts.purge_tombstones),
        ("pruning", _prune),
        ("moderation log", lambda: events.prune(app.config["HOSTING"].event_retention_days)),
        ("notices", attention.prune),
        ("uploads", lambda: _prune_uploads(app)),
        ("downed wikis", lambda: _restart_downed(app)),
        ("routes", instances.sync_routes),
    ]


def run_once(app: Flask) -> dict[str, Any]:
    """One maintenance pass; each step is isolated so one failure never stops the rest."""
    results: dict[str, Any] = {}
    with app.test_request_context("/"), connection_scope(app.extensions["bananawiki.hosting.database"]):
        for name, step in _steps(app):
            if _stop.is_set():
                break
            try:
                results[name] = step()
            except Exception as error:  # noqa: BLE001 - keep the service alive
                log.exception("Maintenance step %s failed: %s", name, error)
                results[name] = "failed"
        tick = getattr(app.extensions["bananawiki.hosting.runtime"], "maintenance_tick", None)
        if callable(tick) and not _stop.is_set():
            try:
                tick()
            except Exception:  # noqa: BLE001
                log.exception("Runtime maintenance failed")
    return results


def _start_running(app: Flask) -> int:
    specs, rows = [], []
    # A wiki whose creation never finished is never launched; it waits for cancellation.
    # Main wikis first: after an update or a reboot they are back before the others.
    for row in db.all("SELECT * FROM instances WHERE status = 'running' AND provisioning_state = 'ready' "
                      "ORDER BY is_main DESC, created_at, id"):
        if instances.held(row):  # port and onion mode: not served, so not run (instances.held)
            continue
        try:
            specs.append(instances.spec(row))
            rows.append(row)
        except Exception:  # noqa: BLE001 - one wiki must not keep the others down
            log.exception("Not recovering wiki %s", row["id"])
    started = app.extensions["bananawiki.hosting.runtime"].recover(specs)
    # Recovery takes a while (a stop can take 15 s): a wiki suspended, stopped or terminated meanwhile
    # must not stay up because recovery started it again.
    for row in rows:
        instances._keep_only_if_running(row)
    return started


def _restart_downed(app: Flask) -> int:
    """The recovery of a pass: containers run with ``--restart no``, so nothing else brings a crashed wiki back."""
    started = _start_running(app)
    if started:
        log.info("Started %d wiki(s) that were not running", started)
    return started


def recover(app: Flask) -> int:
    """Start every wiki marked running (after an update or a host reboot), then publish their routes.

    The updater's readiness check waits for both: each running
    wiki healthy on its container address and routed by Caddy, so the routes
    go out now rather than at the end of the first, slower pass.
    """
    with app.test_request_context("/"), connection_scope(app.extensions["bananawiki.hosting.database"]):
        started = _start_running(app)
        instances.sync_routes()
        return started


def _request_stop(_signum: int, _frame: Any) -> None:
    _stop.set()


def run(app: Flask, *, interval: int = 300, once: bool = False) -> int:
    """Recover the running wikis, then one pass every *interval* seconds until SIGTERM/SIGINT.

    A signal ends the current pass after its current step and stops the loop.
    """
    if not once:
        try:
            log.info("Recovered %d wiki(s)", recover(app))
        except Exception:  # noqa: BLE001
            log.exception("Recovering running wikis failed")
    while not _stop.is_set():
        run_once(app)
        if once or _stop.wait(max(30, int(interval))):
            break
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="BananaWiki Hosting maintenance service")
    parser.add_argument("--once", action="store_true", help="run one pass and exit")
    parser.add_argument("--interval", type=int, default=300, help="seconds between passes (minimum 30)")
    args = parser.parse_args(argv)
    handler = logging.StreamHandler()
    handler.setFormatter(logformat.TextFormatter(logformat.TEXT_FORMAT))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)
    from .app import create_app

    return run(create_app(), interval=args.interval, once=args.once)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
