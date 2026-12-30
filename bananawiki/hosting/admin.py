"""Operator command line for the hosting platform.

::

    python -m bananawiki.hosting.admin --help
    sudo bananawiki hosting-admin instance list          # managed servers (runs as the service account)

It uses the same services as the web administration, so lifecycle side
effects (events, suspension audit, runtime calls, routing) are identical.

* Passwords are never taken from the command line (visible in ``ps`` and the
  shell history): they are prompted for, read from ``--password-file`` or
  read from the first line of standard input when it is not a terminal.
* The audit log is written next to ``hosting.db`` (the data directory),
  not into the read-only release tree, and a failure to write it is reported.
* Output never includes password hashes, secrets or tokens, except the client
  secret of an app it registers or rotates (``app create``,
  ``app rotate-secret``), which is shown that once and stored nowhere.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import socket
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from bananawiki.core.numbers import ascii_int

from ..core.logformat import printable
from ..core.timeutil import MAX_YEAR, MIN_YEAR, parse, to_sql
from .errors import ServiceError
from .runtime import RuntimeFailure

AUDIT_FILE = "admin_cli_audit.log"
_PRIVATE_MARKERS = ("password", "secret", "token", "recovery", "totp")


class CliError(Exception):
    """A user-facing failure, printed without a traceback (exit status 1)."""


# Helpers


def _public(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {key: value for key, value in row.items() if not any(marker in key for marker in _PRIVATE_MARKERS)}


def _print(args: argparse.Namespace, data: Any, message: str | None = None) -> None:
    if message is not None and not args.json:
        print(printable(message))  # names an account or a wiki chose
    else:
        print(json.dumps(data, indent=2, sort_keys=True, default=str))


def _read_password(args: argparse.Namespace, prompt: str) -> str:
    path = getattr(args, "password_file", None)
    if path:
        try:
            return Path(path).read_text(encoding="utf-8").splitlines()[0]
        except (OSError, IndexError, UnicodeDecodeError) as error:
            raise CliError(f"Cannot read a password from {path}.") from error
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\r\n")
    first = getpass.getpass(prompt)
    if getpass.getpass("Repeat: ") != first:
        raise CliError("The passwords do not match.")
    return first


def _require_yes(args: argparse.Namespace, action: str) -> None:
    if not args.yes:
        raise CliError(f"{action} is destructive. Re-run with --yes to confirm.")


def _audit(action: str, payload: dict[str, Any]) -> None:
    """Append one line to ``<data dir>/admin_cli_audit.log`` (0600)."""
    from flask import current_app

    path = Path(current_app.config["HOSTING"].database_path).parent / AUDIT_FILE
    record = {"at": datetime.now(UTC).isoformat(), "actor": os.environ.get("SUDO_USER") or getpass.getuser(),
              "host": socket.gethostname(), "action": action, "payload": payload}
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True, default=str) + "\n")
    except OSError as error:
        print(printable(f"Warning: the action was not written to the audit log {path}: {error}"), file=sys.stderr)


def _account(ref: str) -> dict[str, Any]:
    from . import accounts

    found = accounts.get(ref) or accounts.by_username(ref)
    if found is None or found.get("deleted_at"):
        raise CliError(f"Account not found: {ref}")
    return found


def _instance(ref: str, domain_mode: str | None = None) -> dict[str, Any]:
    from . import instances
    from .db import db

    found = instances.get(ref)
    if found is None:
        modes = (domain_mode,) if domain_mode else ("hosting", "apex")
        for mode in modes:
            found = instances.by_slug(ref, mode)
            if found:
                break
    if found is None:
        found = db.one("SELECT * FROM instances WHERE subdomain = ? COLLATE NOCASE", (ref,))
    if found is None:
        raise CliError(f"Wiki not found: {ref}")
    return found


def _moment(value: str, name: str) -> datetime:
    """An ISO date and time (UTC unless it says otherwise) within the years the portal accepts."""
    if parse(value) is None:
        raise CliError(f"{name} must be an ISO date and time.")
    moment = parse(value, bounded=True)
    if moment is None:
        raise CliError(f"{name} must be between the years {MIN_YEAR} and {MAX_YEAR}.")
    return moment.astimezone(UTC)


def _until(args: argparse.Namespace) -> tuple[str | None, str]:
    if args.until:
        moment = _moment(args.until, "--until")
        if moment <= datetime.now(UTC):
            raise CliError("--until must be in the future.")
        return to_sql(moment), moment.strftime("%Y-%m-%d %H:%M UTC")
    if args.hours:
        if args.hours <= 0:
            raise CliError("--hours must be positive.")
        try:
            moment = datetime.now(UTC) + timedelta(hours=args.hours)
        except OverflowError:
            moment = None
        if moment is None or moment.year > MAX_YEAR:
            raise CliError(f"--hours is too large: the suspension would end after the year {MAX_YEAR}.")
        return to_sql(moment), f"{args.hours}h"
    return None, "permanent"


# Commands


def cmd_status(args: argparse.Namespace) -> None:
    from . import instances, settings

    _print(args, {"stats": instances.platform_stats(), "settings": _public(settings.load())})


def cmd_account_list(args: argparse.Namespace) -> None:
    from . import accounts

    _print(args, [_public(row) for row in accounts.all_accounts()])


def cmd_account_show(args: argparse.Namespace) -> None:
    from . import instances

    account = _account(args.account)
    _print(args, {"account": _public(account), "wikis": [_public(row) for row in instances.owned_by(account["id"])]})


def cmd_account_create(args: argparse.Namespace) -> None:
    from . import accounts

    password = _read_password(args, f"Password for {args.username}: ")
    account = accounts.create(args.username, password, is_admin=args.admin)
    _audit("account.create", {"account_id": account["id"], "username": account["username"], "admin": args.admin})
    _print(args, _public(account), f"Created account {account['username']} ({account['id']}).")


def cmd_account_set_password(args: argparse.Namespace) -> None:
    from . import accounts

    account = _account(args.account)
    password = _read_password(args, f"New password for {account['username']}: ")
    accounts.check_new_password(password)
    accounts.set_password(account["id"], password, actor_id=None, reason="admin_cli")
    _audit("account.set_password", {"account_id": account["id"]})
    _print(args, {"ok": True, "account": account["id"]}, f"Password changed for {account['username']}; "
                                                         "their sessions and API tokens were revoked.")


def cmd_account_set_admin(args: argparse.Namespace) -> None:
    from . import accounts, events, instances

    account = _account(args.account)
    accounts.set_admin(account["id"], args.admin)
    events.record("account", account["id"], "account.admin." + ("granted" if args.admin else "revoked"), None)
    renamed = instances.apply_owner_role(account["id"], args.admin, actor_id=None)
    _audit("account.set_admin", {"account_id": account["id"], "admin": args.admin, "renamed": renamed})
    message = f"{account['username']} is {'now' if args.admin else 'no longer'} an administrator."
    if renamed:
        message += f" Apex wikis moved to hosting addresses: {renamed}."
    _print(args, {"ok": True, "is_admin": args.admin, "renamed": renamed}, message)


def cmd_account_suspend(args: argparse.Namespace) -> None:
    from . import accounts, instances

    account = _account(args.account)
    until, label = _until(args)
    accounts.suspend(account["id"], until=until, reason=args.reason or "", reason_visible=args.reason_visible,
                     time_visible=args.time_visible, actor_id=None, duration_label=label)
    if args.also_instances:
        instances.suspend_with_account(account["id"], actor_id=None, until=until, reason=args.reason or "",
                                       reason_visible=args.reason_visible, time_visible=args.time_visible)
    _audit("account.suspend", {"account_id": account["id"], "until": until, "also_instances": args.also_instances})
    _print(args, {"ok": True, "until": until}, f"Suspended {account['username']} ({label}).")


def cmd_account_unsuspend(args: argparse.Namespace) -> None:
    from . import accounts, instances

    account = _account(args.account)
    accounts.unsuspend(account["id"], actor_id=None)
    restarted = kept = held = 0
    if args.also_instances:
        restarted, kept, held = instances.unsuspend_with_account(account["id"], actor_id=None)
    _audit("account.unsuspend", {"account_id": account["id"], "also_instances": args.also_instances})
    message = f"Lifted the suspension of {account['username']}."
    if kept:
        message += f" Wikis that stay suspended because they were suspended on their own: {kept}."
    if held:
        message += f" Wikis held by the storage protection until they fit within their limit: {held}."
    _print(args, {"ok": True, "restarted": restarted, "still_suspended": kept, "storage_held": held}, message)


def cmd_account_delete(args: argparse.Namespace) -> None:
    from . import accounts, instances

    account = _account(args.account)
    _require_yes(args, "Deleting an account")
    linked = accounts.linked_choice(args.linked)
    accounts.check_deletable(account["id"])
    instances.terminate_all(account["id"], actor_id=None)
    accounts.delete(account["id"], linked=linked)
    _audit("account.delete", {"account_id": account["id"], "username": account["username"], "linked": linked})
    then = ("their accounts in the wikis and apps are deleted too" if linked == "delete"
            else "their accounts in the wikis and apps stay, unlinked")
    _print(args, {"ok": True, "linked": linked},
           f"Deleted {account['username']}; their wikis were terminated and {then}.")


def cmd_instance_list(args: argparse.Namespace) -> None:
    from . import instances

    rows = instances.admin_list()
    if args.account:
        owner = _account(args.account)
        rows = [row for row in rows if row["account_id"] == owner["id"]]
    if args.status:
        rows = [row for row in rows if row["status"] == args.status]
    _print(args, [_public(row) for row in rows])


def cmd_instance_show(args: argparse.Namespace) -> None:
    from . import instances

    inst = _instance(args.instance, args.domain_mode)
    _print(args, _public(instances.describe(inst)))


def cmd_instance_create(args: argparse.Namespace) -> None:
    from . import instances

    owner = _account(args.account)
    password = _read_password(args, "Initial administrator password: ") if args.set_password else ""
    inst, username, generated = instances.create(owner, args.subdomain, domain_mode=args.domain_mode,
                                                 admin_username=args.admin_username or "", admin_password=password)
    _audit("instance.create", {"instance_id": inst["id"], "account_id": owner["id"], "slug": inst["subdomain"]})
    result = {"instance": _public(instances.describe(inst, with_status=False)), "admin_username": username}
    if not password:
        result["admin_password"] = generated
    _print(args, result, f"Created {inst['subdomain']} ({inst['id']}); administrator {username}"
                         + ("" if password else f", temporary password {generated}") + ".")


def _simple(action: str, run: Callable[[dict[str, Any]], Any], message: str) -> Callable[[argparse.Namespace], None]:
    def command(args: argparse.Namespace) -> None:
        inst = _instance(args.instance, args.domain_mode)
        if getattr(args, "destructive", False):
            _require_yes(args, message)
        run(inst)
        _audit(f"instance.{action}", {"instance_id": inst["id"], "slug": inst["subdomain"]})
        _print(args, {"ok": True, "instance": inst["id"]}, f"{message}: {inst['subdomain']}.")

    return command


def _instances() -> Any:
    from . import instances

    return instances


def cmd_instance_suspend(args: argparse.Namespace) -> None:
    inst = _instance(args.instance, args.domain_mode)
    until, label = _until(args)
    _instances().suspend(inst, actor_id=None, until=until, reason=args.reason or "",
                         reason_visible=args.reason_visible, time_visible=args.time_visible, duration_label=label)
    _audit("instance.suspend", {"instance_id": inst["id"], "until": until})
    _print(args, {"ok": True, "until": until}, f"Suspended {inst['subdomain']} ({label}).")


def cmd_instance_extend(args: argparse.Namespace) -> None:
    inst = _instance(args.instance, args.domain_mode)
    _instances().shift_expiry(inst, args.days * 86400, actor_id=None)
    _audit("instance.extend", {"instance_id": inst["id"], "days": args.days})
    _print(args, {"ok": True}, f"Extended {inst['subdomain']} by {args.days} day(s).")


def cmd_instance_main(args: argparse.Namespace) -> None:
    inst = _instance(args.instance, args.domain_mode)
    on = args.state == "on"
    changed = _instances().set_main(inst, on, actor_id=None)
    _audit("instance.main", {"instance_id": inst["id"], "main": on})
    state = "a main wiki" if on else "no longer a main wiki"
    _print(args, {"ok": True, "main": on, "changed": changed}, f"{inst['subdomain']} is {state}.")


def cmd_instance_set_expiry(args: argparse.Namespace) -> None:
    inst = _instance(args.instance, args.domain_mode)
    moment = _moment(args.expires_at, "expires_at")
    _instances().set_expiry(inst, to_sql(moment), actor_id=None)
    _audit("instance.set_expiry", {"instance_id": inst["id"], "expires_at": to_sql(moment)})
    _print(args, {"ok": True}, f"{inst['subdomain']} now expires at {to_sql(moment)} UTC.")


def cmd_instance_storage_limit(args: argparse.Namespace) -> None:
    inst = _instance(args.instance, args.domain_mode)
    if args.limit == "unlimited":
        limit = 0
    elif ascii_int(args.limit):
        limit = ascii_int(args.limit)
    else:
        raise CliError("The limit is a number of MB or 'unlimited'.")
    _instances().set_storage_limit(inst, limit, actor_id=None)
    _audit("instance.storage_limit", {"instance_id": inst["id"], "limit_mb": limit})
    _print(args, {"ok": True, "limit_mb": limit}, f"Storage limit of {inst['subdomain']}: {args.limit}.")


def cmd_instance_transfer(args: argparse.Namespace) -> None:
    inst = _instance(args.instance, args.domain_mode)
    target = _account(args.account)
    notes = _instances().move_to_owner(inst, target, actor_id=None)
    _audit("instance.transfer", {"instance_id": inst["id"], "account_id": target["id"], "notes": notes})
    _print(args, {"ok": True, "notes": notes}, f"{inst['subdomain']} now belongs to {target['username']}.")


def cmd_instance_rename(args: argparse.Namespace) -> None:
    inst = _instance(args.instance, args.current_domain_mode)
    renamed = _instances().rename(inst, args.subdomain, args.domain_mode, actor_id=None, auto_suffix=args.auto_suffix)
    _audit("instance.rename", {"instance_id": inst["id"], "from": inst["subdomain"], "to": renamed["subdomain"]})
    _print(args, _public(renamed), f"Renamed {inst['subdomain']} to {renamed['subdomain']}.")


def _two_step_off(inst: dict[str, Any]) -> str:
    names = inst.get("two_step_off") or []
    if not names:
        return ""
    return (f" Two-step verification is off for {len(names)} account(s) that set it up on the original wiki"
            f" (its secret key is not copied); they sign in with their password: {', '.join(names)}.")


def cmd_instance_duplicate(args: argparse.Namespace) -> None:
    inst = _instance(args.instance, args.current_domain_mode)
    owner = _account(args.account) if args.account else _account(inst["account_id"])
    copy = _instances().duplicate(inst, owner, args.subdomain, args.domain_mode, actor_id=None)
    _audit("instance.duplicate", {"instance_id": inst["id"], "copy_id": copy["id"]})
    _print(args, _public(copy), f"Copied {inst['subdomain']} to {copy['subdomain']} ({copy['id']})."
           + _two_step_off(copy))


def cmd_instance_restore(args: argparse.Namespace) -> None:
    inst = _instance(args.instance)
    restored = _instances().restore(inst, actor_id=None, extend_days=args.extend_days)
    _audit("instance.restore", {"instance_id": inst["id"], "slug": restored["subdomain"]})
    _print(args, _public(restored), f"Restored {restored['subdomain']} ({restored['status']}).")


def cmd_instance_import_archive(args: argparse.Namespace) -> None:
    owner = _account(args.account)
    if not owner["is_admin"] and not args.override:
        raise CliError("Imports are for administrator accounts; add --override to import for this account.")
    path = Path(args.archive)
    if not path.is_file():
        raise CliError(f"{path} is not a file.")
    inst = _instances().import_archive(owner, args.subdomain, args.domain_mode, path, actor_id=None)
    _audit("instance.import", {"instance_id": inst["id"], "account_id": owner["id"], "archive": path.name})
    _print(args, _public(inst), f"Imported {inst['subdomain']} ({inst['id']})." + _two_step_off(inst))


def cmd_instance_reset_password(args: argparse.Namespace) -> None:
    inst = _instance(args.instance, args.domain_mode)
    username, password = _instances().reset_admin_password(inst, actor_id=None)
    _audit("instance.reset_password", {"instance_id": inst["id"], "username": username})
    _print(args, {"username": username, "password": password, "two_step_reset": True},
           f"Administrator {username} of {inst['subdomain']}: temporary password {password} "
           "(signed out everywhere; two-step verification turned off)")


def cmd_instance_reset_wiki(args: argparse.Namespace) -> None:
    inst = _instance(args.instance, args.domain_mode)
    _require_yes(args, "Resetting a wiki")
    username, password = _instances().reset_content(inst, actor_id=None)
    _audit("instance.reset_wiki", {"instance_id": inst["id"]})
    _print(args, {"username": username, "password": password},
           f"{inst['subdomain']} was reset; administrator {username}, temporary password {password}")


def cmd_instance_users(args: argparse.Namespace) -> None:
    instances = _instances()
    inst = _instance(args.instance, args.domain_mode)
    users, total = instances.runtime().list_users(instances.spec(inst, with_policy=False), limit=args.limit)
    _print(args, {"total": total, "users": [user.__dict__ for user in users]})


def cmd_instance_set_user_password(args: argparse.Namespace) -> None:
    instances = _instances()
    inst = _instance(args.instance, args.domain_mode)
    password = _read_password(args, f"Password for {args.username}: ")
    instances.runtime().set_user_password(instances.spec(inst, with_policy=False), args.username, password, args.role)
    _audit("instance.set_user_password", {"instance_id": inst["id"], "username": args.username, "role": args.role})
    _print(args, {"ok": True}, f"Password of {args.username} on {inst['subdomain']} set (role {args.role}).")


def cmd_instance_remove_user(args: argparse.Namespace) -> None:
    instances = _instances()
    inst = _instance(args.instance, args.domain_mode)
    _require_yes(args, "Removing a wiki user")
    instances.runtime().remove_user(instances.spec(inst, with_policy=False), args.username)
    _audit("instance.remove_user", {"instance_id": inst["id"], "username": args.username})
    _print(args, {"ok": True}, f"Removed {args.username} from {inst['subdomain']}.")


def cmd_instance_quarantine_plugins(args: argparse.Namespace) -> None:
    """The administration page's plugin quarantine; a wiki marked running is started again whatever its state.

    The updater runs it for a wiki whose own plugins keep it from serving
    under a new release (``bananawiki update``), including one they keep from
    starting at all, which the quarantine alone would leave stopped.
    """
    from . import events

    instances = _instances()
    inst = _instance(args.instance, args.domain_mode)
    runtime, spec = instances.runtime(), instances.spec(inst)
    result = runtime.quarantine_plugins(spec)
    if inst["status"] == "running":
        runtime.start(spec)  # nothing to do for a wiki the quarantine started again
    events.record("instance", inst["id"], "plugins.quarantined", None, str(result or "")[:500])
    _audit("instance.quarantine_plugins", {"instance_id": inst["id"], "slug": inst["subdomain"]})
    _print(args, {"ok": True, "instance": inst["id"], "result": result}, f"{inst['subdomain']}: {result}")


def cmd_settings_signup_mode(args: argparse.Namespace) -> None:
    from . import settings

    mode, forced = settings.parse_signup_mode(args.mode) or ("open", False)
    values: dict[str, Any] = {"signup_mode": mode}
    if forced or args.approval:
        values["hosting_activation_required"] = 1 if forced or args.approval == "on" else 0
    settings.update(**values)
    approval = settings.approval_required()
    _audit("settings.signup_mode", {"mode": mode, "approval": approval})
    _print(args, {"ok": True, "signup_mode": mode, "approval": approval},
           f"Sign-up mode: {mode}; administrator approval {'on' if approval else 'off'}.")


def cmd_settings_email_pause(args: argparse.Namespace) -> None:
    from . import settings

    settings.set_email_paused(args.state == "on")
    _audit("settings.email_paused", {"paused": args.state == "on"})
    _print(args, {"ok": True, "email_paused": args.state == "on"},
           "All email is paused." if args.state == "on" else "Email is sent again.")


def cmd_invite_list(args: argparse.Namespace) -> None:
    from . import invites

    _print(args, invites.list_all())


def cmd_invite_create(args: argparse.Namespace) -> None:
    from . import invites

    invite = invites.create("admin-cli", note=args.note, max_uses=args.max_uses)
    _audit("invite.create", {"id": invite["id"], "max_uses": args.max_uses})
    _print(args, invite, f"Invite code: {invite['code']}")


def cmd_invite_delete(args: argparse.Namespace) -> None:
    from . import invites

    if not invites.delete(args.invite_id):
        raise CliError("Invite code not found.")
    _audit("invite.delete", {"id": args.invite_id})
    _print(args, {"ok": True}, "Invite code revoked.")


def cmd_instance_signin_mode(args: argparse.Namespace) -> None:
    from . import instances

    inst = _instance(args.instance, args.domain_mode)
    if args.mode == "hosting":  # BananaChat's and BananaGit's name for it
        args.mode = "platform"
    mode = "" if args.mode == "wiki" else args.mode
    applied = instances.set_signin_mode(inst, mode, actor_id=None, force=args.force)
    _audit("instance.signin_mode", {"instance_id": inst["id"], "slug": inst["subdomain"], "mode": args.mode})
    message = f"{inst['subdomain']}: sign-in mode {args.mode}" + ("" if applied else " (saved; the restart failed)")
    _print(args, {"ok": applied, "instance": inst["id"], "signin_mode": mode}, message)


def _app(ref: str) -> dict[str, Any]:
    from . import oauth_apps

    found = oauth_apps.get(ref) or oauth_apps.for_client(ref)
    if found is None:
        raise CliError(f"App not found: {ref}")
    return found


def _app_public(app: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in app.items() if key != "client_secret_hash"}


def cmd_app_list(args: argparse.Namespace) -> None:
    from . import oauth_apps

    apps = oauth_apps.list_all(args.status)
    if args.json:
        _print(args, [_app_public(app) for app in apps])
        return
    for app in apps:
        print(printable(f"{app['id']}  {app['status']:<9}  {app['client_id']}  {app['name']}  "
                        f"(owner {app.get('owner_name') or '?'}, {app['users']} users)"))


def cmd_app_show(args: argparse.Namespace) -> None:
    _print(args, _app_public(_app(args.app)))


def cmd_app_create(args: argparse.Namespace) -> None:
    from . import oauth_apps

    owner = _account(args.owner)
    app, secret = oauth_apps.create(owner, args.name, args.description, args.homepage, "\n".join(args.redirect_uri),
                                    actor_id=None, approved=not args.pending)
    _audit("app.create", {"app_id": app["id"], "owner": owner["id"], "status": app["status"]})
    _print(args, {**_app_public(app), "client_secret": secret},
           f"Registered {app['name']} ({app['status']}).\nclient_id:     {app['client_id']}\n"
           f"client_secret: {secret}\nThe secret is shown only now.")


def _review(decision: str) -> Callable[[argparse.Namespace], None]:
    def command(args: argparse.Namespace) -> None:
        from . import oauth_apps

        app = oauth_apps.review(_app(args.app), decision, actor_id=None, note=args.note)
        _audit(f"app.{decision}", {"app_id": app["id"]})
        _print(args, _app_public(app), f"{app['name']}: {app['status']}.")

    return command


def cmd_app_rotate_secret(args: argparse.Namespace) -> None:
    from . import oauth_apps

    app = _app(args.app)
    secret = oauth_apps.rotate_secret(app, actor_id=None)
    _audit("app.rotate_secret", {"app_id": app["id"]})
    _print(args, {"ok": True, "app": app["id"], "client_secret": secret},
           f"New client_secret for {app['name']}: {secret}\nThe secret is shown only now.")


def cmd_app_delete(args: argparse.Namespace) -> None:
    from . import oauth_apps

    _require_yes(args, "Deleting an app")
    app = _app(args.app)
    oauth_apps.delete(app, actor_id=None)
    _audit("app.delete", {"app_id": app["id"], "name": app["name"]})
    _print(args, {"ok": True}, f"Deleted {app['name']}.")


INSTANCE_ACTIONS: dict[str, tuple[str, Callable[[Any, dict[str, Any]], Any], bool]] = {
    "stop": ("Stopped", lambda m, i: m.stop(i, actor_id=None, allow_suspended=True), False),
    "start": ("Started", lambda m, i: m.start(i, actor_id=None, allow_suspended=True), False),
    "restart": ("Restarted", lambda m, i: m.restart(i, actor_id=None), False),
    "force-restart": ("Force-restarted", lambda m, i: m.runtime().restart(m.spec(i), force=True), False),
    "unsuspend": ("Lifted the suspension of", lambda m, i: m.unsuspend(i, actor_id=None), False),
    "terminate": ("Terminated", lambda m, i: m.terminate(i, actor_id=None, reason="admin"), True),
    "hard-delete": ("Deleted", lambda m, i: m.hard_delete(i, actor_id=None), True),
    "indefinite": ("Removed the expiry of", lambda m, i: m.set_expiry(i, None, actor_id=None), False),
}


# Parser


def _instance_parser(sub: Any, name: str, handler: Callable[[argparse.Namespace], None], **kwargs: Any) -> Any:
    parser = sub.add_parser(name, **kwargs)
    parser.add_argument("instance", help="Wiki id or name")
    parser.add_argument("--domain-mode", choices=("hosting", "apex"))
    parser.set_defaults(handler=handler)
    return parser


def _password_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--password-file", help="Read the password from the first line of this file")


def _suspension_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--hours", type=int)
    parser.add_argument("--until", help="ISO date and time")
    parser.add_argument("--reason", default="")
    parser.add_argument("--reason-visible", action="store_true")
    parser.add_argument("--time-visible", action="store_true")


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="bananawiki hosting-admin", description="BananaWiki Hosting administration.")
    root.add_argument("--json", action="store_true", help="Machine-readable output")
    groups = root.add_subparsers(dest="group", required=True)
    groups.add_parser("status", help="Platform statistics and settings").set_defaults(handler=cmd_status)

    account = groups.add_parser("account", help="Hosting accounts").add_subparsers(dest="action", required=True)
    account.add_parser("list").set_defaults(handler=cmd_account_list)
    p = account.add_parser("show")
    p.add_argument("account")
    p.set_defaults(handler=cmd_account_show)
    p = account.add_parser("create")
    p.add_argument("username")
    p.add_argument("--admin", action="store_true")
    _password_option(p)
    p.set_defaults(handler=cmd_account_create)
    p = account.add_parser("set-password")
    p.add_argument("account")
    _password_option(p)
    p.set_defaults(handler=cmd_account_set_password)
    p = account.add_parser("set-admin")
    p.add_argument("account")
    state = p.add_mutually_exclusive_group(required=True)
    state.add_argument("--admin", dest="admin", action="store_true")
    state.add_argument("--no-admin", dest="admin", action="store_false")
    p.set_defaults(handler=cmd_account_set_admin)
    p = account.add_parser("suspend")
    p.add_argument("account")
    _suspension_options(p)
    p.add_argument("--also-instances", action="store_true")
    p.set_defaults(handler=cmd_account_suspend)
    p = account.add_parser("unsuspend")
    p.add_argument("account")
    p.add_argument("--also-instances", action="store_true")
    p.set_defaults(handler=cmd_account_unsuspend)
    p = account.add_parser("delete")
    p.add_argument("account")
    p.add_argument("--yes", action="store_true")
    p.add_argument("--linked", choices=("keep", "delete"), default="keep",
                   help="the account's accounts in the wikis and apps: keep them, unlinked (default), or delete them")
    p.set_defaults(handler=cmd_account_delete)

    inst = groups.add_parser("instance", help="Hosted wikis").add_subparsers(dest="action", required=True)
    p = inst.add_parser("list")
    p.add_argument("--account")
    p.add_argument("--status", choices=("running", "stopped", "suspended", "terminated"))
    p.set_defaults(handler=cmd_instance_list)
    _instance_parser(inst, "show", cmd_instance_show)
    p = inst.add_parser("create")
    p.add_argument("account")
    p.add_argument("subdomain")
    p.add_argument("--domain-mode", choices=("hosting", "apex"), default="hosting")
    p.add_argument("--admin-username")
    p.add_argument("--set-password", action="store_true", help="Choose the administrator password (else generated)")
    _password_option(p)
    p.set_defaults(handler=cmd_instance_create)
    for name, (message, run, destructive) in INSTANCE_ACTIONS.items():
        p = _instance_parser(inst, name, _simple(name.replace("-", "_"), lambda i, run=run: run(_instances(), i),
                                                 message))
        p.set_defaults(destructive=destructive)
        if destructive:
            p.add_argument("--yes", action="store_true")
    _suspension_options(_instance_parser(inst, "suspend", cmd_instance_suspend))
    _instance_parser(inst, "extend", cmd_instance_extend).add_argument("days", type=int)
    _instance_parser(inst, "set-expiry", cmd_instance_set_expiry).add_argument("expires_at")
    _instance_parser(inst, "main", cmd_instance_main,
                     help="Keep a wiki for the platform (on) or end that (off)").add_argument("state",
                                                                                       choices=("on", "off"))
    _instance_parser(inst, "storage-limit", cmd_instance_storage_limit).add_argument("limit", help="MB or 'unlimited'")
    _instance_parser(inst, "transfer", cmd_instance_transfer).add_argument("account")
    for name, handler in (("rename", cmd_instance_rename), ("duplicate", cmd_instance_duplicate)):
        p = inst.add_parser(name)
        p.add_argument("instance")
        p.add_argument("subdomain")
        p.add_argument("--domain-mode", choices=("hosting", "apex"), default="hosting")
        p.add_argument("--current-domain-mode", choices=("hosting", "apex"))
        if name == "rename":
            p.add_argument("--auto-suffix", action="store_true")
        else:
            p.add_argument("--account", help="Owner of the copy (default: the same owner)")
        p.set_defaults(handler=handler)
    p = inst.add_parser("restore")
    p.add_argument("instance")
    p.add_argument("--extend-days", type=int)
    p.set_defaults(handler=cmd_instance_restore)
    p = inst.add_parser("import-archive")
    p.add_argument("account")
    p.add_argument("subdomain")
    p.add_argument("archive", help="A BananaWiki ZIP archive on this server")
    p.add_argument("--domain-mode", choices=("hosting", "apex"), default="hosting")
    p.add_argument("--override", action="store_true", help="Allow an import for a non-administrator account")
    p.set_defaults(handler=cmd_instance_import_archive)
    _instance_parser(inst, "reset-password", cmd_instance_reset_password,
                     help="New temporary password for the wiki's administrator; also ends its sessions and "
                     "turns off its two-step verification")
    _instance_parser(inst, "reset-wiki", cmd_instance_reset_wiki).add_argument("--yes", action="store_true")
    _instance_parser(inst, "users", cmd_instance_users).add_argument("--limit", type=int, default=200)
    p = _instance_parser(inst, "set-user-password", cmd_instance_set_user_password)
    p.add_argument("username")
    p.add_argument("--role", choices=("user", "editor", "admin", "owner"), default="user")
    _password_option(p)
    p = _instance_parser(inst, "remove-user", cmd_instance_remove_user)
    p.add_argument("username")
    p.add_argument("--yes", action="store_true")
    _instance_parser(inst, "quarantine-plugins", cmd_instance_quarantine_plugins)

    p = _instance_parser(inst, "signin-mode", cmd_instance_signin_mode,
                         help="How members sign in (over the wiki's own choice; 'wiki' gives it back)")
    p.add_argument("mode", choices=("wiki", "local", "both", "hosting", "platform"))
    p.add_argument("--force", action="store_true",
                   help="Allow 'hosting' (or 'platform') although no wiki account is linked to a hosting account yet")

    app = groups.add_parser("app", help="Apps that sign people in with their hosting account").add_subparsers(
        dest="action", required=True)
    p = app.add_parser("list")
    p.add_argument("--status", choices=("pending", "approved", "denied", "suspended"))
    p.set_defaults(handler=cmd_app_list)
    p = app.add_parser("show")
    p.add_argument("app", help="App id or client id")
    p.set_defaults(handler=cmd_app_show)
    p = app.add_parser("create", help="Register an app (approved unless --pending); prints its secret once")
    p.add_argument("owner", help="Owner account (id or username)")
    p.add_argument("name")
    p.add_argument("--redirect-uri", action="append", required=True, help="Repeat for several (exact match)")
    p.add_argument("--description", default="")
    p.add_argument("--homepage", default="")
    p.add_argument("--pending", action="store_true", help="Leave it waiting for review")
    p.set_defaults(handler=cmd_app_create)
    for name, decision in (("approve", "approve"), ("deny", "deny"), ("suspend", "suspend")):
        p = app.add_parser(name)
        p.add_argument("app", help="App id or client id")
        p.add_argument("--note", default="", help="Shown to the owner")
        p.set_defaults(handler=_review(decision))
    p = app.add_parser("rotate-secret")
    p.add_argument("app", help="App id or client id")
    p.set_defaults(handler=cmd_app_rotate_secret)
    p = app.add_parser("delete")
    p.add_argument("app", help="App id or client id")
    p.add_argument("--yes", action="store_true")
    p.set_defaults(handler=cmd_app_delete)

    settings = groups.add_parser("settings", help="Platform settings").add_subparsers(dest="action", required=True)
    p = settings.add_parser("signup-mode", help="Who may sign up, and whether new accounts wait for approval")
    p.add_argument("mode", choices=("open", "invite", "closed", "approval"),
                   help='"approval" is the old name of "open --approval on"')
    p.add_argument("--approval", choices=("on", "off"),
                   help="New accounts wait for an administrator (unchanged if left out)")
    p.set_defaults(handler=cmd_settings_signup_mode)
    p = settings.add_parser("email-pause", help="Stop (on) or resume (off) every email the portal sends")
    p.add_argument("state", choices=("on", "off"))
    p.set_defaults(handler=cmd_settings_email_pause)

    invite = groups.add_parser("invite", help="Sign-up invite codes").add_subparsers(dest="action", required=True)
    invite.add_parser("list").set_defaults(handler=cmd_invite_list)
    p = invite.add_parser("create")
    p.add_argument("--note", default="")
    p.add_argument("--max-uses", type=int, default=1)
    p.set_defaults(handler=cmd_invite_create)
    p = invite.add_parser("delete")
    p.add_argument("invite_id", type=int)
    p.set_defaults(handler=cmd_invite_delete)
    return root


@contextmanager
def _portal(app: Any = None) -> Iterator[Any]:
    """A portal application with a database connection bound to this thread."""
    from .app import create_app
    from .db import connection_scope

    app = app or create_app()
    with app.test_request_context("/"), connection_scope(app.extensions["bananawiki.hosting.database"]):
        yield app


def main(argv: list[str] | None = None, *, app: Any = None) -> int:
    args = parser().parse_args(argv)
    try:
        with _portal(app):
            from .i18n import t

            try:
                args.handler(args)
            except ServiceError as error:
                raise CliError(t(error.key, **error.values)) from None
            except RuntimeFailure as error:
                raise CliError(f"{t(f'hosting.runtime.{error.code}')} ({error.detail})") from None
    except CliError as error:
        print(f"hosting-admin: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
