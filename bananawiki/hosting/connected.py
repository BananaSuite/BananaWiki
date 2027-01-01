"""An account's accounts in the wikis and apps: **Portal admin → Accounts → an account → Connected accounts**.

An administrator sees which account of each wiki and app (BananaChat, BananaGit) a hosting account is
connected to, creates one there and connects it in one step, and disconnects or deletes it. A hosting
account has at most one account in each wiki and each app, and the reverse.

What is created has **no password**: it opens only through the portal's sign-in, so it is as safe as the
hosting account (its password, its two-step code, its suspension). The person is still asked for their
consent the first time they sign in there. Disconnecting one offers two ends: it stays in the wiki or app
without an owner (*orphan*: nobody can open it until an administrator there gives it a password or
connects it again), or it is deleted.

**Wikis** answer at once: the portal asks the wiki through the runtime, as **Account links** does
(:mod:`.wiki_links`), and both keep the link.

**Apps** are asked through a list of tasks (``hosting_app_account_tasks``) that they fetch every few
seconds with their own client credentials, like the sign-outs (:mod:`.signouts`), and answer when done:

* ``GET /oauth/accounts/tasks`` lists the waiting tasks: ``check`` (say which account the hosting account
  is connected to), ``create``, ``unlink`` and ``delete``;
* ``POST /oauth/accounts/tasks/<id>`` carries the answer (:func:`finish`): ``done`` or ``refused`` with a
  reason, and the account as it is now.

So the portal never opens a connection to an app and holds no credentials for it. Both sides have to agree
first: an administrator of the portal switches it on for the app (``manages_accounts``: the app is told
about people who never signed in to it), and the app's own administrators let the portal do it (an app that
does not fetches no tasks, and the page says so). A task nobody carried out expires after
:data:`TASK_SECONDS`, so an app that was down for a day does not create or delete an account on yesterday's
request. The app's own link decides: ``hosting_app_accounts`` is a copy of what it last said, and a task
names the account it is about, so a link that changed meanwhile is refused there.
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlsplit

from ..core.timeutil import is_past, now_sql, parse, sql_in, utcnow
from . import accounts, events, instances, notifications, oauth, oauth_apps, urls, wiki_links
from .db import db
from .errors import ServiceError

ACTIONS = ("check", "create", "unlink", "delete")
TASK_SECONDS = 600
TASK_PAGE = 50
RETENTION_DAYS = 30
# An app asks for its tasks every few seconds; one not heard from for this long is not listening.
LISTENING_SECONDS = 90
# How often "the app asked" is written down, not at every request of it.
SEEN_EVERY_SECONDS = 30
# The page asks an app again only when its last answer is older than this.
FRESH_SECONDS = 45
# A refusal stays on the page this long.
SHOWN_SECONDS = 900
POLL_SECONDS = 2
USERNAME_MAX = 64
WIKI_ROLES = ("user", "editor", "admin")
_WIKI_USERNAME = re.compile(r"[A-Za-z0-9_-]{3,50}")
# What a wiki or an app may answer when it refuses; anything else reads "failed".
REASONS = frozenset({
    "username_taken", "username_invalid", "already_linked", "account_linked", "not_linked", "signin_off",
    "account_inactive", "last_admin", "protected", "owns_repositories", "in_organizations", "owns_packages", "failed",
})
# Why an account there cannot be deleted from here (said by a check before anybody tries).
BLOCKERS = frozenset({"last_admin", "protected", "owns_repositories", "in_organizations", "owns_packages"})


# Reading


def wikis(account_id: str) -> list[dict[str, Any]]:
    """The wikis *account_id* is connected to an account in, by address."""
    rows = db.all(
        "SELECT i.*, l.wiki_user_id, l.wiki_username, l.linked_at FROM hosting_oauth_account_links l "
        "JOIN instances i ON i.id = l.instance_id WHERE l.account_id = ? AND i.status != 'terminated' "
        "ORDER BY i.subdomain", (account_id,))
    return [{"key": f"wiki:{row['id']}", "kind": "wiki", "id": row["id"], "name": row["subdomain"],
             "url": urls.instance_url(row), "username": row["wiki_username"], "user_id": row["wiki_user_id"],
             "linked_at": row["linked_at"], "blocker": ""} for row in rows]


def managed(app: dict[str, Any] | None) -> bool:
    """Whether the portal may create and remove accounts in *app* (the app must agree too: :func:`listening`)."""
    return bool(app and app["status"] == "approved" and app.get("manages_accounts") and oauth_apps.owner_active(app))


def listening(app: dict[str, Any]) -> bool:
    """Whether *app* asked for its tasks lately: its administrators allow it, and it is running."""
    seen = parse(app.get("accounts_seen_at"))
    return seen is not None and (utcnow() - seen).total_seconds() <= LISTENING_SECONDS


def app_url(app: dict[str, Any]) -> str:
    """Where people open *app*: its home page, or the site its sign-ins return to."""
    if app["homepage_url"]:
        return str(app["homepage_url"])
    parts = urlsplit(app["redirect_uris"][0]) if app["redirect_uris"] else None
    return f"{parts.scheme}://{parts.netloc}/" if parts else ""


def _older(moment: str | None, seconds: int) -> bool:
    at = parse(moment)
    return at is None or (utcnow() - at).total_seconds() > seconds


def apps(account_id: str) -> list[dict[str, Any]]:
    """Every app that is managed from here, and the others *account_id* signs in to, by name.

    Each with the account it has there (``username`` is None without one), the task under way
    (``waiting``) and the last refusal still worth showing (``problem``).
    """
    found = []
    for row in db.all(
        "SELECT a.*, c.user_id, c.username, c.has_password, c.is_admin, c.blocker, c.linked_at, "
        "c.checked_at, g.granted_at FROM hosting_oauth_apps a "
        "LEFT JOIN hosting_app_accounts c ON c.app_id = a.id AND c.account_id = ? "
        "LEFT JOIN hosting_oauth_app_grants g ON g.app_id = a.id AND g.account_id = ? "
        "WHERE a.status = 'approved' AND (a.manages_accounts = 1 OR g.account_id IS NOT NULL OR c.account_id IS NOT NULL) "
        "ORDER BY a.name COLLATE NOCASE, a.id", (account_id, account_id)):
        app = oauth_apps.get(row["id"])
        is_managed = managed(app)
        if not is_managed and row["granted_at"] is None and row["username"] is None:
            continue
        task = latest(row["id"], account_id)
        waiting = task if task and task["state"] == "waiting" else None
        problem = None
        if task and waiting is None and task["state"] in ("refused", "expired") and task["action"] != "check" \
                and not _older(task["finished_at"] or task["created_at"], SHOWN_SECONDS):
            problem = task
        found.append({
            "key": f"app:{row['id']}", "kind": "app", "id": row["id"], "name": row["name"], "app": app,
            "url": app_url(app), "managed": is_managed, "listening": listening(app),  # type: ignore[arg-type]
            "scope": row["accounts_scope"], "username": row["username"], "user_id": row["user_id"],
            "has_password": bool(row["has_password"]), "is_admin": bool(row["is_admin"]),
            "blocker": row["blocker"] or "", "linked_at": row["linked_at"], "checked_at": row["checked_at"],
            "signs_in": row["granted_at"] is not None, "waiting": waiting, "problem": problem,
        })
    return found


def connections(account_id: str) -> list[dict[str, Any]]:
    """What a deletion asks about: the accounts *account_id* has in wikis and apps. An app it only signs in to,
    that never said which account that is, is listed without a user name."""
    return wikis(account_id) + [item for item in apps(account_id) if item["username"] or item["signs_in"]]


def latest(app_id: str, account_id: str) -> dict[str, Any] | None:
    """The newest task about *account_id* in the app; an overdue one is marked expired first."""
    row = db.one("SELECT * FROM hosting_app_account_tasks WHERE app_id = ? AND account_id = ? ORDER BY id DESC LIMIT 1",
                 (app_id, account_id))
    if row and row["state"] == "waiting" and is_past(row["expires_at"]):
        return {**row, "state": "expired"}
    return row


# Wikis


def find_wiki(text: str) -> dict[str, Any]:
    """The wiki an administrator means: its address, with or without ``https://`` and a page, or its name."""
    value = (text or "").strip()
    if not value:
        raise ServiceError("hosting.connected.error.wiki_required")
    try:
        parts = urlsplit(value if "://" in value else f"//{value}")
        host, port = (parts.hostname or "").lower().rstrip("."), parts.port
    except ValueError:
        raise ServiceError("hosting.connected.error.wiki_not_found", wiki=value[:80]) from None
    if "." not in host and port is None:
        # A name alone: a hosting wiki and one on an apex address may share it, so it has to be unambiguous.
        named = db.all("SELECT * FROM instances WHERE subdomain = ? COLLATE NOCASE AND status != 'terminated'", (host,))
        if len(named) > 1:
            raise ServiceError("hosting.connected.error.wiki_ambiguous", wiki=value[:80])
        if named:
            return named[0]
    domain = db.one("SELECT instance_id FROM instance_custom_domains WHERE domain = ? AND verified_at IS NOT NULL", (host,))
    if domain:
        inst = instances.get(domain["instance_id"])
        if inst is not None and inst["status"] != "terminated":
            return inst
    if port is not None:
        for inst in db.all("SELECT * FROM instances WHERE port = ? AND status != 'terminated'", (port,)):
            if urlsplit(urls.instance_url(inst)).netloc.lower() == (parts.netloc or "").lower():
                return inst
    label = host.split(".", 1)[0]
    suffix = urls.instance_suffix()
    names = {label, label.removesuffix(f"-{suffix}") if suffix else label}
    marks = ",".join("?" * len(names))
    for inst in db.all(f"SELECT * FROM instances WHERE subdomain COLLATE NOCASE IN ({marks}) "  # noqa: S608
                       "AND status != 'terminated'", sorted(names)):
        if urls.platform_host(inst) == host:
            return inst
    raise ServiceError("hosting.connected.error.wiki_not_found", wiki=value[:80])


def _usable(target: dict[str, Any]) -> None:
    """Only an account that can sign in gets one elsewhere: it would be the only way into it."""
    if target["deleted_at"] or target["approval_status"] != "approved" or accounts.is_suspended(target) \
            or target["pending_deletion"]:
        raise ServiceError("hosting.connected.error.account_inactive", username=target["username"])


def create_in_wiki(target: dict[str, Any], address: str, username: str, *, role: str = "user", similar: bool = True,
                   notify: bool = False, actor: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Create an account without a password in the wiki at *address* and connect it; returns (wiki, its name)."""
    _usable(target)
    inst = find_wiki(address)
    instances.require_ready(inst)
    if inst["status"] == "suspended":
        raise ServiceError("hosting.connected.error.wiki_suspended", wiki=inst["subdomain"])
    if not oauth.enabled() or not inst.get("oauth_client_id"):
        raise ServiceError("hosting.links.oauth_off")
    username = (username or "").strip() or target["username"]
    if not _WIKI_USERNAME.fullmatch(username):
        raise ServiceError("hosting.connected.error.wiki_username")
    if role not in WIKI_ROLES:
        raise ServiceError("hosting.connected.error.role")
    linked = db.scalar("SELECT wiki_username FROM hosting_oauth_account_links WHERE instance_id = ? AND account_id = ?",
                       (inst["id"], target["id"]))
    if linked:
        raise ServiceError("hosting.connected.error.already", name=inst["subdomain"], username=linked)
    made = instances.runtime().create_linked_user(
        instances.spec(inst, with_policy=False), username=username, role=role, account_id=target["id"],
        portal_username=target["username"], similar=similar, actor=actor["username"])
    if made.reason:
        raise refusal(made.reason, inst["subdomain"], username, made.suggestion)
    with db.transaction():
        db.execute("DELETE FROM hosting_oauth_account_links WHERE instance_id = ? AND (wiki_user_id = ? OR account_id = ?)",
                   (inst["id"], made.user_id, target["id"]))
        db.insert("hosting_oauth_account_links", {"instance_id": inst["id"], "account_id": target["id"],
                                                  "wiki_user_id": made.user_id, "wiki_username": made.username})
        events.record("account", target["id"], "connected.created", actor["id"], f"{inst['subdomain']}: {made.username}")
        events.record("instance", inst["id"], "oauth.admin_created", actor["id"],
                      f"{made.username} -> {target['username']} ({role})")
    if notify:
        _tell(target, inst["subdomain"], made.username, oauth.signin_url(inst))
    return inst, made.username


def disconnect_wiki(target: dict[str, Any], instance_id: str, *, delete: bool, actor: dict[str, Any]) -> tuple[str, str]:
    """Disconnect *target* from its account in a wiki, or delete that account; returns (wiki, its name there)."""
    inst = instances.get(instance_id)
    link = db.one("SELECT * FROM hosting_oauth_account_links WHERE instance_id = ? AND account_id = ?",
                  (instance_id, target["id"]))
    if inst is None or inst["status"] == "terminated" or link is None:
        raise ServiceError("hosting.connected.error.not_connected")
    if not delete:
        wiki_links.unlink(inst, link["wiki_user_id"], actor=actor)  # with its entries in the moderation log
        return inst["subdomain"], link["wiki_username"]
    instances.require_ready(inst)
    reason = instances.runtime().delete_linked_user(instances.spec(inst, with_policy=False), link["wiki_user_id"],
                                                    account_id=target["id"], actor=actor["username"])
    if reason and reason != "not_linked":
        raise refusal(reason, inst["subdomain"], link["wiki_username"])
    with db.transaction():
        db.execute("DELETE FROM hosting_oauth_account_links WHERE id = ?", (link["id"],))
        oauth.forget_consent(target["id"], inst)
        if not reason:
            events.record("account", target["id"], "connected.deleted", actor["id"],
                          f"{inst['subdomain']}: {link['wiki_username']}")
            events.record("instance", inst["id"], "oauth.admin_deleted", actor["id"],
                          f"{link['wiki_username']} -> {target['username']}")
    if reason:  # the wiki had already dropped the link: the account there is somebody else's business now
        raise ServiceError("hosting.connected.error.not_connected")
    return inst["subdomain"], link["wiki_username"]


def refusal(reason: str, name: str, username: str, suggestion: str = "") -> ServiceError:
    """What to tell the administrator when a wiki or an app refused."""
    reason = reason if reason in REASONS else "failed"
    key = f"hosting.connected.reason.{reason}"
    if reason == "username_taken" and suggestion:
        key += "_suggestion"
    return ServiceError(key, name=name, username=username, suggestion=suggestion)


def _tell(target: dict[str, Any], place: str, username: str, url: str) -> None:
    notifications.notify_account(target, "account_connected", place=place, made=username, action_url=url)


# Apps: asking


def _app(app_id: str) -> dict[str, Any]:
    app = oauth_apps.get(app_id)
    if not managed(app) or not oauth.enabled():
        raise ServiceError("hosting.connected.error.app_not_managed")
    return app  # type: ignore[return-value]


def _ask(app: dict[str, Any], account_id: str, action: str, actor_id: str | None, **values: Any) -> int:
    """Queue a task. At most one waits per app and account: a check gives way to anything, nothing else does."""
    with db.transaction():
        waiting = latest(app["id"], account_id)
        if waiting and waiting["state"] == "waiting":
            if waiting["action"] != "check":
                raise ServiceError("hosting.connected.error.busy", name=app["name"])
            if action == "check":
                return int(waiting["id"])
            db.execute("DELETE FROM hosting_app_account_tasks WHERE id = ?", (waiting["id"],))
        return int(db.insert("hosting_app_account_tasks", {
            "app_id": app["id"], "account_id": account_id, "action": action, "actor_id": actor_id,
            "created_at": now_sql(), "expires_at": sql_in(seconds=TASK_SECONDS), **values}) or 0)


def create_in_app(target: dict[str, Any], app_id: str, username: str, *, similar: bool = True, notify: bool = False,
                  actor: dict[str, Any]) -> dict[str, Any]:
    """Ask an app to create an account without a password for *target* and connect it; returns the app."""
    _usable(target)
    app = _app(app_id)
    _require_listening(app)
    linked = db.scalar("SELECT username FROM hosting_app_accounts WHERE app_id = ? AND account_id = ?",
                       (app["id"], target["id"]))
    if linked:
        raise ServiceError("hosting.connected.error.already", name=app["name"], username=linked)
    username = (username or "").strip() or target["username"]
    if len(username) > USERNAME_MAX or any(char.isspace() or not char.isprintable() for char in username):
        raise ServiceError("hosting.connected.error.username", max=USERNAME_MAX)
    _ask(app, target["id"], "create", actor["id"], username=username, similar=int(similar), notify=int(notify))
    return app


def disconnect_app(target: dict[str, Any], app_id: str, *, delete: bool, actor: dict[str, Any]) -> tuple[str, str]:
    """Ask an app to disconnect *target*'s account there, or to delete it; returns (app, its name there)."""
    app = _app(app_id)
    _require_listening(app)
    link = db.one("SELECT * FROM hosting_app_accounts WHERE app_id = ? AND account_id = ?", (app["id"], target["id"]))
    if link is None:
        raise ServiceError("hosting.connected.error.not_connected")
    _ask(app, target["id"], "delete" if delete else "unlink", actor["id"], username=link["username"],
         user_id=link["user_id"])
    return app["name"], link["username"]


def _require_listening(app: dict[str, Any]) -> None:
    if not listening(app):
        raise ServiceError("hosting.connected.error.app_not_listening", name=app["name"])


def refresh(target: dict[str, Any], *, force: bool = False) -> int:
    """Ask the managed apps which account *target* has there, where the last answer is not fresh; returns how
    many tasks are waiting for an answer."""
    waiting = 0
    for item in apps(target["id"]):
        if not item["managed"] or not item["listening"]:
            continue
        if item["waiting"] is None and not target["deleted_at"]:
            # An app that answered "no account" has no row: its last check says when that was.
            last = item["checked_at"] or db.scalar(
                "SELECT finished_at FROM hosting_app_account_tasks WHERE app_id = ? AND account_id = ? "
                "AND state = 'done' ORDER BY id DESC LIMIT 1", (item["id"], target["id"]))
            if force or _older(last, FRESH_SECONDS):
                _ask(item["app"], target["id"], "check", None)
                waiting += 1
        elif item["waiting"] is not None:
            waiting += 1
    return waiting


def set_managed(app: dict[str, Any], on: bool, *, actor_id: str) -> None:
    """Whether administrators may manage accounts in *app*; off also drops what was waiting."""
    with db.transaction():
        db.update("hosting_oauth_apps", {"manages_accounts": int(on), "updated_at": now_sql()}, "id = ?", (app["id"],))
        if not on:
            db.execute("UPDATE hosting_app_account_tasks SET state = 'expired', finished_at = ? WHERE app_id = ? "
                       "AND state = 'waiting'", (now_sql(), app["id"]))
        events.record("account", app["account_id"], "oauth.app.accounts_" + ("on" if on else "off"), actor_id,
                      f"{app['name']} ({app['id']})")


# Apps: answering


def seen(app: dict[str, Any], scope: str) -> None:
    """The app asked for its tasks: it is running and its administrators allow it."""
    if app.get("accounts_scope") != scope or _older(app.get("accounts_seen_at"), SEEN_EVERY_SECONDS):
        db.execute("UPDATE hosting_oauth_apps SET accounts_seen_at = ?, accounts_scope = ? WHERE id = ?",
                   (now_sql(), scope, app["id"]))


def tasks_for(app: dict[str, Any], scope: str) -> list[dict[str, Any]]:
    """What the app has to do now, oldest first. A person's confirmed address is included only for an account
    to create, and only for an app that asks for addresses (*scope* ``email``), as its sign-ins do."""
    listed = []
    for row in db.all("SELECT * FROM hosting_app_account_tasks WHERE app_id = ? AND state = 'waiting' AND expires_at > ? "
                      "ORDER BY id LIMIT ?", (app["id"], now_sql(), TASK_PAGE)):
        account = accounts.get(row["account_id"])
        if account is None or account["deleted_at"]:
            continue
        if row["action"] == "create":
            try:
                _usable(account)
            except ServiceError:  # suspended or scheduled for deletion since the administrator asked
                _close(row, "refused", "account_inactive")
                continue
        task = {"id": row["id"], "action": row["action"], "account_id": row["account_id"],
                "portal_username": account["username"], "username": row["username"], "similar": bool(row["similar"]),
                "user_id": row["user_id"], "created_at": row["created_at"], "expires_at": row["expires_at"]}
        if row["action"] == "create" and "email" in scope.split():
            task["email"] = oauth_apps.verified_email(account)
        listed.append(task)
    return listed


def _text(value: Any, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) and value.isprintable() else ""


def _user(answer: dict[str, Any]) -> dict[str, Any] | None:
    """The account an app says the hosting account is connected to now, or None when it is to none."""
    user = answer.get("user")
    if not isinstance(user, dict):
        return None
    user_id, username = _text(str(user.get("id") or ""), 128), _text(user.get("username"), USERNAME_MAX)
    if not user_id or not username:
        raise ValueError("user")
    blocker = user.get("blocker")
    linked_at = parse(user.get("linked_at"), bounded=True) if isinstance(user.get("linked_at"), str) else None
    return {"user_id": user_id, "username": username, "has_password": int(bool(user.get("has_password"))),
            "is_admin": int(bool(user.get("is_admin"))), "blocker": blocker if blocker in BLOCKERS else "",
            "linked_at": linked_at.strftime("%Y-%m-%d %H:%M:%S") if linked_at else None}


def _close(row: dict[str, Any], state: str, reason: str = "", suggestion: str = "") -> None:
    db.execute("UPDATE hosting_app_account_tasks SET state = ?, reason = ?, suggestion = ?, finished_at = ? WHERE id = ?",
               (state, reason, suggestion, now_sql(), row["id"]))


def finish(app: dict[str, Any], task_id: int, answer: dict[str, Any]) -> bool:
    """Record an app's answer to one of its own tasks; False for a task it does not have.

    ``status`` is ``done`` or ``refused`` (with ``reason`` and, for a name that is taken, ``suggestion``) and
    ``user`` the account the hosting account is connected to there now (null: none), which the portal's copy
    follows whatever the status. An answer may come twice, or after the task expired: the app did it, so it
    counts. Raises ``ValueError`` when the answer is malformed.
    """
    status = answer.get("status")
    if status not in ("done", "refused"):
        raise ValueError("status")
    user = _user(answer)
    told = None
    with db.transaction():
        row = db.one("SELECT * FROM hosting_app_account_tasks WHERE id = ? AND app_id = ?", (task_id, app["id"]))
        if row is None:
            return False
        if row["state"] in ("done", "refused"):
            return True
        if status == "done" and row["action"] == "create" and user is None:
            raise ValueError("user")
        if status == "done" and row["action"] in ("unlink", "delete") and user is not None:
            raise ValueError("user")
        account = accounts.get(row["account_id"])
        if account is None or account["deleted_at"]:
            _close(row, "expired")
            return True
        made = status == "done" and row["action"] == "create" and not answer.get("existing")
        _remember(app, account, user)
        reason = answer.get("reason") if status == "refused" else ""
        _close(row, status, reason if reason in REASONS or not reason else "failed",
               _text(answer.get("suggestion"), USERNAME_MAX) if status == "refused" else "")
        if made:
            events.record("account", account["id"], "connected.created", row["actor_id"],
                          f"{app['name']}: {user['username']}")  # type: ignore[index]
            told = user if row["notify"] else None
        elif status == "done" and row["action"] in ("unlink", "delete"):
            events.record("account", account["id"], "connected." + ("deleted" if row["action"] == "delete" else "unlinked"),
                          row["actor_id"], f"{app['name']}: {row['username']}")
            # The app ended its sessions itself: only what the portal holds for it is left.
            oauth_apps.remove_access(account["id"], app["id"], sign_out=False)
    if told:
        _tell(account, app["name"], told["username"], app_url(app))
    return True


def _remember(app: dict[str, Any], account: dict[str, Any], user: dict[str, Any] | None) -> None:
    before = db.one("SELECT user_id, linked_at FROM hosting_app_accounts WHERE app_id = ? AND account_id = ?",
                    (app["id"], account["id"]))
    db.execute("DELETE FROM hosting_app_accounts WHERE app_id = ? AND account_id = ?", (app["id"], account["id"]))
    if user is not None:
        if user["linked_at"] is None and before and before["user_id"] == user["user_id"]:
            user = {**user, "linked_at": before["linked_at"]}  # an app may forget when it was
        db.insert("hosting_app_accounts", {"app_id": app["id"], "account_id": account["id"], **user,
                                           "checked_at": now_sql()})


def prune() -> int:
    """Close the tasks nobody carried out, and forget old ones."""
    db.execute("UPDATE hosting_app_account_tasks SET state = 'expired', finished_at = ? WHERE state = 'waiting' "
               "AND expires_at <= ?", (now_sql(), now_sql()))
    return db.execute("DELETE FROM hosting_app_account_tasks WHERE created_at < ?",
                      (sql_in(days=-RETENTION_DAYS),)).rowcount


# Deleting the hosting account itself: what becomes of each connected account

EACH = "each"


def choices_from_form(form: Any, account_id: str) -> tuple[str, dict[str, str]]:
    """``(keep or delete, the accounts treated differently)`` from a deletion form.

    ``linked_accounts`` is ``keep``, ``delete`` or ``each``, then with one ``linked:<key>`` field per account
    (:func:`connections`). What the form does not name is kept.
    """
    if form.get("linked_accounts") != EACH:
        return accounts.linked_choice(form.get("linked_accounts")), {}
    chosen = {item["key"]: accounts.linked_choice(form.get(f"linked:{item['key']}")) for item in connections(account_id)}
    if chosen and all(value == "delete" for value in chosen.values()):
        return "delete", {}
    return "keep", {key: value for key, value in chosen.items() if value == "delete"}


def dump_choices(choices: dict[str, str]) -> str:
    return json.dumps(choices, sort_keys=True) if choices else ""


def load_choices(stored: str | None) -> dict[str, str]:
    try:
        values = json.loads(stored or "{}")
    except ValueError:
        return {}
    return {str(key): value for key, value in values.items() if value in accounts.LINKED_CHOICES} \
        if isinstance(values, dict) else {}
