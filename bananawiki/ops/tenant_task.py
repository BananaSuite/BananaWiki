"""Database work on a hosted wiki, run *inside* its tenant container.

The hosting portal never opens a tenant's SQLite database on the host: the
file is written by the tenant (and by the plugins it runs), so parsing it or
running migrations against it host-side would hand the tenant a way into the
portal. Instead the runtime agent runs this module in the tenant's
own sandbox, with ``docker exec -i`` while the container runs or in a one-shot
container (same image, user, mount and hardening, no network) while it is
stopped::

    python -m bananawiki.ops.tenant_task   < {"action": "list_users", ...}

One JSON request is read from stdin (passwords travel there, never on argv)
and one JSON line is written to stdout: ``{"ok": true, ...}`` or
``{"ok": false, "error": <code>, "detail": <text>}``. External plugins are
never loaded here, so a hostile plugin cannot intercept a password reset.

Files exchanged with the host (database snapshots) go through the private
``/data/.bw-host`` folder under names the host chooses.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import string
import sys
from collections.abc import Callable
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any

EXCHANGE = ".bw-host"
EXCHANGE_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}\.db")
USERNAME = re.compile(r"[A-Za-z0-9_-]{3,50}")
ROLES = ("user", "editor", "admin", "owner")
VOLATILE_TABLES = ("user_sessions", "rate_limit_hits", "tts_generations")
MAX_REQUEST = 64 * 1024
MAX_FIELD = 200
MAX_RESET_IDS = 500
PLUGIN_MANIFEST_MAX = 64 * 1024
_ID_ALPHABET = string.ascii_lowercase + string.digits


class TaskError(Exception):
    """A refused request; ``code`` is one of the runtime failure codes."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail


# Plumbing


def _config():
    from bananawiki.wiki.config import load_config

    return load_config()


def _database(cfg: Any):
    from bananawiki.wiki.app import open_database

    return open_database(cfg)


def _db_path(cfg: Any) -> Path:
    return Path(cfg.database_path)


def _require_database(cfg: Any) -> None:
    path = _db_path(cfg)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise TaskError("db_unsafe", "the database is not a regular file")
    if not path.is_file() or path.stat().st_size == 0:
        raise TaskError("db_missing", "the wiki has no database yet")


@contextmanager
def _session(cfg: Any):
    """An upgraded database and a query session on it."""
    from bananawiki.core.sqlite import Session

    _require_database(cfg)
    database = _database(cfg)
    database.initialize()
    conn = database.connect()
    try:
        yield Session(conn)
    finally:
        if conn.in_transaction:
            conn.rollback()
        conn.close()


def _text(request: dict[str, Any], key: str, *, limit: int = MAX_FIELD, required: bool = True) -> str:
    value = request.get(key, "")
    if not isinstance(value, str) or len(value) > limit or (required and not value):
        raise TaskError("invalid", f"{key} is missing or invalid")
    return value


def _int(request: dict[str, Any], key: str, default: int, low: int, high: int) -> int:
    value = request.get(key, default)
    if type(value) is not int or not low <= value <= high:
        raise TaskError("invalid", f"{key} must be between {low} and {high}")
    return value


def _username(request: dict[str, Any], key: str = "username") -> str:
    name = _text(request, key, limit=50).strip()
    if not USERNAME.fullmatch(name):
        raise TaskError("invalid", "user names are 3-50 letters, digits, '_' or '-'")
    return name


def _password(request: dict[str, Any]) -> str:
    from bananawiki.core import passwords

    value = request.get("password")
    if not isinstance(value, str) or passwords.validate_password(value):
        raise TaskError("invalid", "the password does not meet the password policy")
    return value


def _hash(cfg: Any, password: str) -> str:
    from bananawiki.core import passwords

    return passwords.hash_password(password, cfg.password_hash_method)


def _now() -> str:
    from bananawiki.core.timeutil import now_sql

    return now_sql()


def _new_user_id(db: Any) -> str:
    while True:
        candidate = "".join(secrets.choice(_ID_ALPHABET) for _ in range(8))
        if not db.scalar("SELECT 1 FROM users WHERE id = ?", (candidate,)):
            return candidate


def _revoke(db: Any, user_ids: list[str]) -> None:
    """End the sessions and deactivate the API tokens of *user_ids*."""
    from bananawiki.core.sqlite import table_exists

    for user_id in user_ids:
        db.execute("UPDATE user_sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
                   (_now(), user_id))
        if table_exists(db.conn, "api_service__tokens"):
            db.execute("UPDATE api_service__tokens SET active = 0 WHERE user_id = ? AND active = 1", (user_id,))


def _unlink_platform(db: Any, user_ids: list[str]) -> None:
    """Drop the links of *user_ids* to portal accounts (platform sign-in)."""
    from bananawiki.core.sqlite import table_exists

    if table_exists(db.conn, "platform_oauth_links"):
        for user_id in user_ids:
            db.execute("DELETE FROM platform_oauth_links WHERE user_id = ?", (user_id,))


def _audit(db: Any, action: str, user: dict[str, Any], details: dict[str, Any], target_type: str = "user") -> None:
    """One entry in the wiki's audit log, as the wiki records it, while the log is switched on."""
    from bananawiki.core.sqlite import table_exists

    if not table_exists(db.conn, "audit_log"):
        return
    if table_exists(db.conn, "plugins") and db.scalar("SELECT enabled FROM plugins WHERE id = 'audit'",
                                                      default=1) == 0:
        return
    db.insert("audit_log", {"created_at": _now(), "actor_id": None, "action": action, "target_type": target_type,
                            "target_id": str(user["id"]), "ip": None,
                            "details": json.dumps(details, ensure_ascii=False, sort_keys=True)})


def _reset_two_step(db: Any, users: list[dict[str, Any]], via: str = "hosting portal") -> list[str]:
    """Turn off two-step verification of *users*; returns the names of those that had it on.

    The portal's password reset is a hosted owner's way back in when the
    authenticator app and the recovery codes are lost too, as
    ``bananawiki reset-two-step`` is on a server of one's own.
    """
    from bananawiki.core.sqlite import table_exists

    if not table_exists(db.conn, "auth__two_step"):
        return []
    reset = []
    for user in users:
        if db.execute("DELETE FROM auth__two_step WHERE user_id = ?", (user["id"],)).rowcount:
            reset.append(user["username"])
            _audit(db, "user.two_step_reset", user, {"username": user["username"], "via": via})
    return reset


def _reset_unreadable_two_step(cfg: Any, db: Any, via: str) -> list[str]:
    """Turn off the two-step set-ups this wiki cannot check; returns the names of those accounts.

    Authenticator secrets and recovery codes are bound to the secret key of
    the wiki that stored them, which neither an archive nor a copied wiki
    brings along: those accounts could never pass the code step here. They
    sign in with their password instead and can set it up again, as after a
    site import. Set-ups readable under this wiki's key are kept.
    """
    from bananawiki.core.sqlite import table_exists
    from bananawiki.wiki.features.auth import two_step

    if not table_exists(db.conn, "auth__two_step"):
        return []
    rows = db.all("SELECT t.user_id, t.secret_encrypted, u.username FROM auth__two_step t "
                  "LEFT JOIN users u ON u.id = t.user_id")
    unreadable = [{"id": row["user_id"], "username": str(row["username"] or row["user_id"])} for row in rows
                  if not two_step.decrypt_secret(row["secret_encrypted"], cfg.secret_key)]
    return sorted(_reset_two_step(db, unreadable, via))


def _exchange_file(cfg: Any, request: dict[str, Any]) -> Path:
    name = _text(request, "name", limit=70)
    if not EXCHANGE_NAME.fullmatch(name):
        raise TaskError("invalid", "invalid exchange file name")
    folder = Path(cfg.instance_dir) / EXCHANGE
    if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
        raise TaskError("db_unsafe", "the exchange folder is not a directory")
    folder.mkdir(mode=0o700, exist_ok=True)
    return folder / name


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# Policy written into the wiki database


def _apply_policy(db: Any, request: dict[str, Any]) -> None:
    """Upload limits and the platform's blocked extensions (1.4 ``apply_upload_policy``)."""
    size_mb = _int(request, "upload_max_mb", 100, 1, 2048)
    blocked = request.get("blocked_extensions", [])
    if not isinstance(blocked, list) or len(blocked) > 500 or not all(
        isinstance(item, str) and item.isalnum() and len(item) <= 20 for item in blocked
    ):
        raise TaskError("invalid", "blocked_extensions must be a list of extensions")
    db.execute("INSERT OR IGNORE INTO site_settings (id) VALUES (1)")
    db.execute("UPDATE site_settings SET upload_max_size_mb = ?, platform_upload_blacklist = ? WHERE id = 1",
               (size_mb, ", ".join(sorted({item.lower() for item in blocked}))))
    db.execute("UPDATE site_settings SET upload_mode = 'allow_all' WHERE id = 1 AND upload_mode = 'whitelist' "
               "AND COALESCE(upload_whitelist, '') = ''")
    # The shared GPU server reaches a hosted wiki only through its environment
    # (and only when the TTS policy allows it); never keep it in the database.
    db.execute("UPDATE site_settings SET tts_gpu_url = '', tts_gpu_auth_token = '' "
               "WHERE id = 1 AND (tts_gpu_url != '' OR tts_gpu_auth_token != '')")


# Actions


def seed(cfg: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Create the database of a new (or factory-reset) wiki with its first administrator."""
    path = _db_path(cfg)
    if path.exists() and path.stat().st_size:
        raise TaskError("data_exists", "the wiki already has a database")
    username = _username(request)
    password = _password(request)
    database = _database(cfg)
    database.initialize()
    from bananawiki.core.sqlite import Session

    conn = database.connect()
    try:
        db = Session(conn)
        with db.transaction():
            db.insert("users", {
                "id": _new_user_id(db), "username": username, "password": _hash(cfg, password), "role": "owner",
                "force_password_change": 1 if request.get("force_password_change") else 0,
                "onboarding_required": 1 if request.get("onboarding") else 0, "created_at": _now(),
            })
            db.execute("UPDATE site_settings SET setup_done = 1 WHERE id = 1")
            _apply_policy(db, request)
    finally:
        conn.close()
    return {"username": username}


def migrate(cfg: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Validate and upgrade a database the host placed here (import, copy, restore).

    Imported databases must carry BananaWiki's application id, pass an integrity check
    and hold a finished setup, an administrator and a home page. An import or
    a copy turns off the two-step set-ups sealed with another wiki's secret
    key and returns those accounts' names (``two_step_off``).
    """
    from bananawiki.core.sqlite import DatabaseUnavailable, dict_row
    from bananawiki.wiki.features.site_admin import migration

    path = _db_path(cfg)
    dump = Path(cfg.instance_dir) / EXCHANGE / "site_export.json"
    two_step_off: list[str] = []
    try:
        if not path.exists() and dump.is_file():
            raise TaskError("archive_invalid", "site_export.json comes from BananaWiki 1.4: import it with 1.8 first")
        _require_database(cfg)
        conn = sqlite3.connect(str(path), isolation_level=None)
        conn.row_factory = dict_row
        try:
            migration._check_identity(conn)
        finally:
            conn.close()
        with _session(cfg) as db:
            if request.get("imported"):
                migration._check_content(db.conn)
            for table in VOLATILE_TABLES:
                db.execute(f"DELETE FROM {table}")  # noqa: S608 - fixed table names
            if request.get("revoke_credentials"):
                _revoke(db, db.column("SELECT id FROM users"))
            if request.get("imported") or request.get("revoke_credentials"):
                with db.transaction():
                    two_step_off = _reset_unreadable_two_step(
                        cfg, db, "hosting import" if request.get("imported") else "hosting copy")
            if isinstance(request.get("policy"), dict):
                _apply_policy(db, request["policy"])
    except migration.MigrationError as error:
        raise TaskError("archive_invalid", error.key) from None
    except (DatabaseUnavailable, sqlite3.DatabaseError) as error:
        raise TaskError("archive_invalid", str(error)[:300]) from None
    finally:
        if dump.is_file() and not dump.is_symlink():
            dump.unlink()
    return {"two_step_off": two_step_off} if two_step_off else {}


def list_users(cfg: Any, request: dict[str, Any]) -> dict[str, Any]:
    limit = _int(request, "limit", 200, 1, 1000)
    offset = _int(request, "offset", 0, 0, 10_000_000)
    with _session(cfg) as db:
        total = int(db.scalar("SELECT COUNT(*) FROM users", default=0))
        rows = db.all("SELECT username, role, created_at FROM users ORDER BY created_at, rowid LIMIT ? OFFSET ?",
                      (limit, offset))
    return {"users": [{key: str(row[key] or "")[:MAX_FIELD] for key in ("username", "role", "created_at")}
                      for row in rows], "total": total}


# Links to hosting accounts (Portal admin -> a wiki -> Account links)

MAX_LINKS = 200
_ACCOUNT_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


def _link_status(row: dict[str, Any]) -> str:
    if row.get("suspended"):
        return "suspended"
    status = str(row.get("approval_status") or "approved")
    return "active" if status == "approved" else status


def list_links(cfg: Any, request: dict[str, Any]) -> dict[str, Any]:
    """One page of the wiki's users (oldest first) with what the linking tool needs: id, name, role, address,
    state, whether the account has a password of its own, and its link to a hosting account."""
    from bananawiki.core.sqlite import column_names

    limit = _int(request, "limit", 500, 1, 1000)
    offset = _int(request, "offset", 0, 0, 10_000_000)
    with _session(cfg) as db:
        total = int(db.scalar("SELECT COUNT(*) FROM users", default=0))
        has_email = "email" in column_names(db.conn, "users")
        rows = db.all(
            "SELECT u.id, u.username, u.role, u.suspended, u.approval_status, u.password_set, "
            + ("u.email" if has_email else "'' AS email")
            + ", l.account_id, l.portal_username, l.linked_at FROM users u "
            "LEFT JOIN platform_oauth_links l ON l.user_id = u.id ORDER BY u.created_at, u.rowid LIMIT ? OFFSET ?",
            (limit, offset))
    users = []
    for row in rows:
        link = None
        if row["account_id"]:
            link = {"account_id": str(row["account_id"])[:MAX_FIELD],
                    "portal_username": str(row["portal_username"] or "")[:MAX_FIELD],
                    "linked_at": str(row["linked_at"] or "")[:MAX_FIELD]}
        users.append({"id": str(row["id"])[:MAX_FIELD], "username": str(row["username"])[:MAX_FIELD],
                      "role": str(row["role"])[:MAX_FIELD], "email": str(row["email"] or "")[:254],
                      "status": _link_status(row), "password_set": bool(row["password_set"]), "link": link})
    return {"users": users, "total": total}


def _actor(request: dict[str, Any]) -> str:
    return _text(request, "actor", limit=MAX_FIELD, required=False) or "hosting administrator"


def link_users(cfg: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Link wiki accounts to hosting accounts as a person's own link does (``platform_oauth_links``), checked
    again here: an account linked meanwhile (on either side) is refused, never replaced."""
    links = request.get("links")
    if not isinstance(links, list) or not 0 < len(links) <= MAX_LINKS:
        raise TaskError("invalid", "links must be a list of 1 to 200 entries")
    wanted = []
    for item in links:
        if not isinstance(item, dict):
            raise TaskError("invalid", "every link is an object")
        user_id = _text(item, "user_id", limit=128)
        account_id = _text(item, "account_id", limit=128)
        if not _ACCOUNT_ID.fullmatch(account_id):
            raise TaskError("invalid", "invalid account id")
        wanted.append((user_id, account_id, _text(item, "portal_username", limit=MAX_FIELD, required=False)))
    actor, rule = _actor(request), _text(request, "rule", limit=40, required=False) or "one"
    linked, refused = [], []
    with _session(cfg) as db, db.transaction():
        for user_id, account_id, portal_username in wanted:
            user = db.one("SELECT id, username FROM users WHERE id = ?", (user_id,))
            if user is None:
                refused.append({"user_id": user_id, "reason": "user_not_found"})
                continue
            mine = db.scalar("SELECT account_id FROM platform_oauth_links WHERE user_id = ?", (user_id,))
            theirs = db.scalar("SELECT user_id FROM platform_oauth_links WHERE account_id = ?", (account_id,))
            if mine == account_id:
                refused.append({"user_id": user_id, "reason": "already_linked"})
                continue
            if mine is not None or theirs is not None:
                refused.append({"user_id": user_id, "reason": "user_linked" if mine is not None else "account_linked"})
                continue
            db.execute("INSERT INTO platform_oauth_links (account_id, user_id, portal_username, linked_at) "
                       "VALUES (?, ?, ?, ?)", (account_id, user_id, portal_username, _now()))
            _audit(db, "user.platform_linked", user, {"username": user["username"], "via": "hosting administrator",
                                                      "hosting_admin": actor, "rule": rule})
            linked.append(user_id)
    return {"linked": linked, "refused": refused}


def _signin_mode(cfg: Any, db: Any) -> str:
    """How members sign in, as the wiki works it out (``signin_modes.current``)."""
    return cfg.platform_signin_mode or str(db.scalar("SELECT signin_mode FROM site_settings WHERE id = 1") or "both")


def _name_problem(db: Any, name: str) -> str:
    """Why *name* cannot be given to a new account ("" when it can), by the wiki's own rules: reserved names,
    and names an account gave up in a rename, are not free."""
    from bananawiki.wiki.accounts import RESERVED_USERNAMES

    if not USERNAME.fullmatch(name) or name.lower() in RESERVED_USERNAMES:
        return "username_invalid"
    taken = db.scalar("SELECT 1 FROM users WHERE username = ? COLLATE NOCASE", (name,)) or \
        db.scalar("SELECT 1 FROM username_history WHERE old_username = ? COLLATE NOCASE", (name,))
    return "username_taken" if taken else ""


def _similar_name(db: Any, name: str) -> str:
    """The closest free name: ``jane2``, ``jane3``..., then with a random end."""
    base = name[:46]
    for number in range(2, 100):
        if not _name_problem(db, f"{base}{number}"):
            return f"{base}{number}"
    while True:
        candidate = f"{base[:42]}_{secrets.token_hex(3)}"
        if not _name_problem(db, candidate):
            return candidate


def create_linked_user(cfg: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Create an account without a password and link it to a hosting account, in one transaction.

    It opens only through the portal's sign-in (``users.sso_only``): its stored hash is that of a random value
    nobody knows. A refusal changes nothing and is an answer, not an error: ``reason``, with a free name in
    ``suggestion``, or the account the hosting account already has here.
    """
    username, account_id = _text(request, "username", limit=50).strip(), _text(request, "account_id", limit=128)
    portal_username = _text(request, "portal_username", limit=MAX_FIELD, required=False)
    role = request.get("role", "user")
    if role not in ("user", "editor", "admin"):
        raise TaskError("invalid", "unknown role")
    if not _ACCOUNT_ID.fullmatch(account_id):
        raise TaskError("invalid", "invalid account id")
    actor = _actor(request)
    hashed = _hash(cfg, secrets.token_urlsafe(32))
    with _session(cfg) as db, db.transaction():
        mine = db.one("SELECT u.id, u.username FROM platform_oauth_links l JOIN users u ON u.id = l.user_id "
                      "WHERE l.account_id = ?", (account_id,))
        if mine is not None:
            return {"reason": "already_linked", "user_id": mine["id"], "username": mine["username"]}
        if _signin_mode(cfg, db) == "local":
            return {"reason": "signin_off"}
        problem = _name_problem(db, username)
        if problem:
            # A reserved name ("admin") has a free one next to it too; one the wiki cannot store has none.
            similar = _similar_name(db, username) if USERNAME.fullmatch(username) else ""
            if not similar or not request.get("similar"):
                return {"reason": problem, "suggestion": similar}
            username = similar
        user = {"id": _new_user_id(db), "username": username}
        db.insert("users", {**user, "password": hashed, "password_set": 0, "sso_only": 1, "role": role,
                            "intro_required": int(bool(db.scalar(
                                "SELECT new_user_intro_enabled FROM site_settings WHERE id = 1"))),
                            "created_at": _now()})
        db.execute("INSERT INTO platform_oauth_links (account_id, user_id, portal_username, linked_at) "
                   "VALUES (?, ?, ?, ?)", (account_id, user["id"], portal_username, _now()))
        via = {"username": username, "via": "hosting administrator", "hosting_admin": actor}
        _audit(db, "user.created", user, {**via, "role": role})
        _audit(db, "user.platform_linked", user, {**via, "rule": "created"})
    return {"user_id": user["id"], "username": username}


def delete_linked_user(cfg: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Delete an account while it is linked to the hosting account the request names, as :func:`remove_user`.

    As when a hosting account is deleted with its accounts, the last owner or administrator and a protected
    account stay; the refusal is an answer (``reason``) and changes nothing.
    """
    user_id, account_id = _text(request, "user_id", limit=128), _text(request, "account_id", limit=128)
    with _session(cfg) as db, db.transaction():
        user = db.one("SELECT u.* FROM users u JOIN platform_oauth_links l ON l.user_id = u.id "
                      "WHERE u.id = ? AND l.account_id = ?", (user_id, account_id))
        if user is None:
            return {"reason": "not_linked"}
        if user["is_superuser"]:
            return {"reason": "protected"}
        if user["role"] == "owner" and db.scalar("SELECT COUNT(*) FROM users WHERE role = 'owner'") <= 1:
            return {"reason": "last_admin"}
        if user["role"] in ("admin", "owner") and not user["suspended"] and db.scalar(
                "SELECT COUNT(*) FROM users WHERE role IN ('admin', 'owner') AND suspended = 0") <= 1:
            return {"reason": "last_admin"}
        _audit(db, "user.deleted", user, {"username": user["username"], "via": "hosting administrator",
                                          "hosting_admin": _actor(request)})
        _delete_user(cfg, db, user["id"])
    return {}


def unlink_user(cfg: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Drop a wiki account's link to a hosting account and end the sessions that came through it.

    An account without a password (made from the portal, or at a first sign-in through it) opens for nobody
    then, until an administrator here gives it one: its other sessions and its API tokens end too.
    """
    user_id = _text(request, "user_id", limit=128)
    with _session(cfg) as db, db.transaction():
        user = db.one("SELECT id, username, password_set FROM users WHERE id = ?", (user_id,))
        if user is None:
            raise TaskError("user_not_found", user_id)
        account_id = db.scalar("SELECT account_id FROM platform_oauth_links WHERE user_id = ?", (user_id,))
        db.execute("DELETE FROM platform_oauth_links WHERE user_id = ?", (user_id,))
        ended = db.execute("UPDATE user_sessions SET revoked_at = ?, revoked_reason = 'platform_signout' "
                           "WHERE user_id = ? AND revoked_at IS NULL AND auth_method LIKE 'platform_oauth%'",
                           (_now(), user_id)).rowcount
        if account_id is not None and not user["password_set"]:
            _revoke(db, [user_id])
        if account_id is not None:
            _audit(db, "user.platform_unlinked", user, {"username": user["username"], "via": "hosting administrator",
                                                        "hosting_admin": _actor(request)})
    return {"account_id": account_id, "sessions_ended": ended}


def set_password(cfg: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Create the user, or set its password and role and end its sessions and tokens."""
    username = _username(request)
    password = _password(request)
    role = request.get("role", "user")
    if role not in ROLES:
        raise TaskError("invalid", "unknown role")
    hashed = _hash(cfg, password)
    with _session(cfg) as db, db.transaction():
        user = db.one("SELECT id FROM users WHERE username = ? COLLATE NOCASE", (username,))
        if user is None:
            db.insert("users", {"id": _new_user_id(db), "username": username, "password": hashed, "role": role,
                                "created_at": _now()})
            return {"created": True}
        db.execute("UPDATE users SET password = ?, role = ?, password_set = 1 WHERE id = ?", (hashed, role, user["id"]))
        _revoke(db, [user["id"]])
    return {"created": False}


def remove_user(cfg: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Delete the account, handing over its kanban boards and work, and its canvases others use, as the wiki does.

    Its direct conversations go, with their attachment files once the deletion commits.

    Without the wiki application, the boards get no activity or history entry for it.
    """
    username = _username(request)
    with _session(cfg) as db, db.transaction():
        user = db.one("SELECT id, role FROM users WHERE username = ? COLLATE NOCASE", (username,))
        if user is None:
            raise TaskError("user_not_found", username)
        if user["role"] == "owner":
            raise TaskError("protected_user", username)
        _delete_user(cfg, db, user["id"])
    return {}


def _delete_user(cfg: Any, db: Any, user_id: str) -> None:
    from bananawiki.wiki.accounts import hand_over_canvases
    from bananawiki.wiki.features.kanban.service import release

    release(db, user_id)
    hand_over_canvases(db, user_id)
    # As the chat feature does (groups.forget_addresses): group messages stay, their addresses go.
    db.execute("UPDATE group_messages SET ip_address = '' WHERE sender_id = ?", (user_id,))
    files = _erase_conversations(db, user_id)
    db.execute("DELETE FROM users WHERE id = ?", (user_id,))
    db.after_commit(lambda: _remove_chat_files(cfg, files))


def _erase_conversations(db: Any, user_id: str) -> list[str]:
    """As the chat feature does (dms.forget_conversations): the account's direct conversations go with it.

    The rows would go with the account (``ON DELETE CASCADE``), but not the
    legacy ``file_blobs`` copies nor the files, both participants' included;
    return the file names to remove once the deletion commits.
    """
    rows = db.all(
        "SELECT a.filename, a.blob_id FROM chat_attachments a JOIN chat_messages m ON m.id = a.message_id "
        "JOIN chats c ON c.id = m.chat_id WHERE c.user1_id = ? OR c.user2_id = ?", (user_id, user_id))
    blob_ids = [row["blob_id"] for row in rows if row["blob_id"]]
    for start in range(0, len(blob_ids), 500):
        chunk = blob_ids[start:start + 500]
        db.execute(f"DELETE FROM file_blobs WHERE id IN ({','.join('?' * len(chunk))})", chunk)  # noqa: S608
    db.execute("DELETE FROM chats WHERE user1_id = ? OR user2_id = ?", (user_id, user_id))
    return [row["filename"] for row in rows if row["filename"]]


def _remove_chat_files(cfg: Any, filenames: list[str]) -> None:
    """Delete stored chat attachment files; names leading outside the folder are skipped."""
    root = Path(cfg.folders.chat_attachments).resolve()
    for name in filenames:
        if not isinstance(name, str) or "\x00" in name or name != os.path.normpath(name) or name.startswith(("/", "..")):
            continue
        path = (root / name).resolve()
        if root in path.parents and path.is_file():
            path.unlink(missing_ok=True)


def _retire_invites(db: Any, user_ids: list[str]) -> int:
    """Deactivate the live invite codes the previous owner could still sign up with; returns how many.

    Those are the codes *user_ids* (every admin and owner) made, and any code
    granting more than a plain member account: sign-up only checks that the
    creator is still an administrator, which a reset account is.
    """
    from bananawiki.core.sqlite import table_exists

    if not table_exists(db.conn, "invite_codes"):
        return 0
    marks = ",".join("?" * len(user_ids))
    rows = db.all(
        "SELECT id FROM invite_codes WHERE deleted = 0 AND (max_uses = 0 OR use_count < max_uses) "  # noqa: S608
        "AND (expires_at IS NULL OR expires_at > ?) AND (created_by IN (" + marks + ") "
        "OR assigned_role IN ('editor', 'admin') OR assigned_custom_role_id IS NOT NULL)", (_now(), *user_ids))
    for row in rows:
        db.execute("UPDATE invite_codes SET deleted = 1, deleted_at = ? WHERE id = ?", (_now(), row["id"]))
        _audit(db, "invite.deactivated", row, {"via": "hosting portal"}, target_type="invite")
    return len(rows)


def _pause_webhooks(db: Any) -> int:
    """Switch off every active webhook: each sends the wiki's events, signed, to an address the previous owner
    chose. Recorded as an administrator switching it off would be; the new owner can review and switch it on."""
    from urllib.parse import urlsplit

    from bananawiki.core.sqlite import table_exists

    if not table_exists(db.conn, "api_service__webhooks"):
        return 0
    rows = db.all("SELECT id, url FROM api_service__webhooks WHERE active = 1")
    for row in rows:
        db.execute("UPDATE api_service__webhooks SET active = 0, disabled_reason = NULL, disabled_at = NULL, "
                   "updated_at = ? WHERE id = ?", (_now(), row["id"]))
        _audit(db, "api_service.webhook_updated", row, {"changed": "active", "via": "hosting portal",
                                                        "host": urlsplit(str(row["url"] or "")).hostname or ""},
               target_type="webhook")
    return len(rows)


def _withdraw_federation_shares(db: Any) -> int:
    """Withdraw every page shared with a federation peer: each sends the page's current text to a wiki the previous
    owner may have paired. The pairings stay (pages received from them are kept); the new owner can share again."""
    from urllib.parse import urlsplit

    from bananawiki.core.sqlite import table_exists

    if not table_exists(db.conn, "federation_shares"):
        return 0
    rows = db.all("SELECT s.peer_id, s.page_id, p.name, p.base_url FROM federation_shares s "
                  "JOIN federation_peers p ON p.wiki_id = s.peer_id")
    for row in rows:
        db.execute("DELETE FROM federation_shares WHERE peer_id = ? AND page_id = ?", (row["peer_id"], row["page_id"]))
        _audit(db, "federation.page_unshared", {"id": row["page_id"]},
               {"wiki_id": row["peer_id"], "name": row["name"], "via": "hosting portal",
                "host": urlsplit(str(row["base_url"] or "")).hostname or ""}, target_type="page")
    return len(rows)


def reset_admin(cfg: Any, request: dict[str, Any]) -> dict[str, Any]:
    """New password (to be changed at next sign-in) for the named admin, else for every admin and owner.

    With ``every_admin`` (the portal sets it once the wiki has changed owner) every admin and owner is reset
    together with the named one, so no other administrator account the previous owner made keeps working,
    and the invite codes they could sign up again with are deactivated (``invites_deactivated``), as are the
    webhooks sending the wiki's events out (``webhooks_disabled``), the pages shared with federation peers
    (``federation_shares_withdrawn``) and every external plugin, whose code the previous owner chose
    (``plugins_disabled``, as :func:`quarantine`).

    Their two-step verification is turned off too, their sessions and API tokens end, and their links to
    portal accounts go (``user_ids`` names them, so the portal drops its copies): the reset is how a new
    owner locks the previous one out, who may have connected the account for platform sign-in.
    """
    username = _username(request)
    hashed = _hash(cfg, _password(request))
    with _session(cfg) as db, db.transaction():
        named = db.one("SELECT id, username FROM users WHERE username = ? COLLATE NOCASE", (username,))
        if named is not None and not request.get("every_admin"):
            targets = [named]
        elif named is not None:
            others = db.all("SELECT id, username FROM users WHERE role IN ('admin', 'owner') AND id != ? "
                            "ORDER BY created_at, rowid", (named["id"],))
            targets = [named, *others]
        else:
            targets = db.all("SELECT id, username FROM users WHERE role IN ('admin', 'owner') "
                             "ORDER BY created_at, rowid")
        if not targets:
            user_id = _new_user_id(db)
            db.insert("users", {"id": user_id, "username": username, "password": hashed, "role": "owner",
                                "force_password_change": 1, "created_at": _now()})
            return {"username": username}
        for user in targets:
            # A saved original password (an admin's "temporary password") goes too, as with any new password:
            # restoring it would give back a password the previous owner knows.
            db.execute("UPDATE users SET password = ?, force_password_change = 1, original_password_backup = NULL, "
                       "password_set = 1 WHERE id = ?", (hashed, user["id"]))
        _revoke(db, [user["id"] for user in targets])
        two_step_reset = _reset_two_step(db, targets)
        _unlink_platform(db, [user["id"] for user in targets])
        retired = _retire_invites(db, [user["id"] for user in targets]) if request.get("every_admin") else 0
        paused = _pause_webhooks(db) if request.get("every_admin") else 0
        withdrawn = _withdraw_federation_shares(db) if request.get("every_admin") else 0
        plugins_off = _disable_external_plugins(cfg, db) if request.get("every_admin") else 0
    return {"username": targets[0]["username"], "two_step_reset": two_step_reset, "invites_deactivated": retired,
            "webhooks_disabled": paused, "federation_shares_withdrawn": withdrawn, "plugins_disabled": plugins_off,
            "user_ids": [str(user["id"])[:MAX_FIELD] for user in targets][:MAX_RESET_IDS]}


def analytics(cfg: Any, request: dict[str, Any]) -> dict[str, Any]:
    from bananawiki.core.timeutil import utcnow

    days = _int(request, "days", 30, 1, 365)
    kinds = ("request", "page_view", "error")
    end = utcnow().date()
    start = end - timedelta(days=days - 1)
    index = {(start + timedelta(days=offset)).isoformat(): dict.fromkeys(kinds, 0) for offset in range(days)}
    with _session(cfg) as db:
        rows = db.all("SELECT day, kind, count FROM analytics_daily WHERE day BETWEEN ? AND ?",
                      (start.isoformat(), end.isoformat()))
    for row in rows:
        if row["day"] in index and row["kind"] in kinds:
            index[row["day"]][row["kind"]] = int(row["count"] or 0)
    daily = [{"day": day, **counts} for day, counts in sorted(index.items())]
    return {"window_days": days, "totals": {kind: sum(entry[kind] for entry in daily) for kind in kinds},
            "daily": daily}


def apply_policy(cfg: Any, request: dict[str, Any]) -> dict[str, Any]:
    with _session(cfg) as db, db.transaction():
        _apply_policy(db, request)
    return {}


def _external_plugin_ids(cfg: Any) -> list[str]:
    """Plugin ids whose code sits in the external plugin folder (folder names and manifest ids)."""
    root = Path(cfg.folders.plugins)
    if root.is_symlink() or not root.is_dir():
        return []
    ids: list[str] = []
    for entry in sorted(root.iterdir()):
        if entry.is_symlink() or not entry.is_dir():
            continue
        ids.append(entry.name)
        manifest = entry / "plugin.json"
        try:
            if manifest.is_symlink() or manifest.stat().st_size > PLUGIN_MANIFEST_MAX:
                continue
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and isinstance(data.get("id"), str) and data["id"]:
            ids.append(data["id"][:MAX_FIELD])
    return list(dict.fromkeys(ids))


def quarantine(cfg: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Disable every external plugin row: ids found in the plugin folder and every ``builtin=0`` row.

    A plugin that has run can set ``builtin=1`` on its own row, so the folder
    decides, not that column.
    """
    with _session(cfg) as db, db.transaction():
        disabled = _disable_external_plugins(cfg, db)
    return {"disabled": disabled}


def _disable_external_plugins(cfg: Any, db: Any) -> int:
    from bananawiki.core.sqlite import table_exists

    if not table_exists(db.conn, "plugins"):
        return 0
    ids = _external_plugin_ids(cfg)
    db.execute("CREATE TEMP TABLE quarantine_ids (id TEXT PRIMARY KEY)")
    db.executemany("INSERT OR IGNORE INTO quarantine_ids (id) VALUES (?)", [(item,) for item in ids])
    disabled = db.execute("UPDATE plugins SET enabled = 0, disabled_at = ? WHERE enabled = 1 AND "
                          "(builtin = 0 OR id IN (SELECT id FROM quarantine_ids))", (_now(),)).rowcount
    db.execute("DROP TABLE quarantine_ids")
    return disabled


def snapshot(cfg: Any, request: dict[str, Any]) -> dict[str, Any]:
    """A consistent, checked copy of the database in the exchange folder.

    With ``portable``, login sessions and caches are removed from the copy
    (archives that leave the platform).
    """
    target = _exchange_file(cfg, request)
    if target.exists() or target.is_symlink():
        raise TaskError("data_exists", "the snapshot name is taken")
    with _session(cfg) as db:
        pending = target.with_name(target.name + ".part")
        pending.unlink(missing_ok=True)
        copy = sqlite3.connect(str(pending))
        try:
            db.conn.backup(copy, pages=512)
            copy.execute("PRAGMA journal_mode=DELETE")
            if request.get("portable"):
                for table in VOLATILE_TABLES:
                    copy.execute(f"DELETE FROM {table}")  # noqa: S608 - fixed table names
                copy.commit()
                copy.execute("VACUUM")
            if copy.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise TaskError("failed", "the snapshot failed its integrity check")
        finally:
            copy.close()
    os.chmod(pending, 0o600)
    os.replace(pending, target)
    return {"file": f"{EXCHANGE}/{target.name}", "size": target.stat().st_size, "sha256": _sha256(target)}


def restore_db(cfg: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Replace the database with a snapshot the host placed in the exchange folder."""
    from bananawiki.wiki.migrations import APPLICATION_ID

    source_path = _exchange_file(cfg, request)
    if source_path.is_symlink() or not source_path.is_file():
        raise TaskError("not_found", "the snapshot was not delivered")
    database = _database(cfg)
    try:
        source = sqlite3.connect(f"{source_path.as_uri()}?mode=ro", uri=True)
        try:
            if source.execute("PRAGMA quick_check").fetchone()[0] != "ok" or \
                    source.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
                raise TaskError("db_unsafe", "the snapshot is not an intact BananaWiki database")
            target = database.connect()
            try:
                source.backup(target)
            finally:
                target.close()
        finally:
            source.close()
    except sqlite3.DatabaseError as error:
        raise TaskError("db_unsafe", str(error)[:300]) from None
    finally:
        source_path.unlink(missing_ok=True)
    database.initialize()
    return {}


def discard(cfg: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Remove the exchange folder (host-side cleanup after a failed transfer)."""
    folder = Path(cfg.instance_dir) / EXCHANGE
    if folder.is_symlink():
        folder.unlink()
    elif folder.is_dir():
        shutil.rmtree(folder)
    return {}


ACTIONS: dict[str, Callable[[Any, dict[str, Any]], dict[str, Any]]] = {
    "seed": seed, "migrate": migrate, "list_users": list_users, "set_password": set_password,
    "remove_user": remove_user, "reset_admin": reset_admin, "analytics": analytics, "apply_policy": apply_policy,
    "quarantine": quarantine, "snapshot": snapshot, "restore_db": restore_db, "discard": discard,
    "list_links": list_links, "link_users": link_users, "unlink_user": unlink_user,
    "create_linked_user": create_linked_user, "delete_linked_user": delete_linked_user,
}


def run(raw: str) -> dict[str, Any]:
    """Handle one request; always returns a response object."""
    try:
        if len(raw) > MAX_REQUEST:
            raise TaskError("too_large", "request too large")
        try:
            request = json.loads(raw)
        except ValueError:
            raise TaskError("invalid", "requests are one JSON object") from None
        if not isinstance(request, dict) or request.get("action") not in ACTIONS:
            raise TaskError("invalid", "unknown action")
        return {"ok": True, **ACTIONS[request["action"]](_config(), request)}
    except TaskError as error:
        return {"ok": False, "error": error.code, "detail": error.detail[:300]}
    except Exception as error:  # noqa: BLE001 - report every failure as one JSON line
        return {"ok": False, "error": "failed", "detail": type(error).__name__}


def main() -> int:
    response = run(sys.stdin.read(MAX_REQUEST + 1))
    sys.stdout.write(json.dumps(response) + "\n")
    sys.stdout.flush()
    return 0 if response.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
