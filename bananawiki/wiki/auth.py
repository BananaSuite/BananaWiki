"""Authentication, login sessions and access control.

Sessions
--------
Every sign-in creates a ``user_sessions`` row holding the SHA-256 of a random
bearer token; the signed Flask cookie carries the raw token (``auth_session_token``)
and the user id. A request is authenticated only when both agree with an
active, unexpired, unrevoked row, so revoking a row (logout elsewhere, password
change, suspension, mass logout) ends that session immediately. Cookies from
1.4 that carry this token keep working after the upgrade; older cookies
without one are discarded.

Access
------
Views are private by default. Mark exceptions with decorators:

* :func:`public` - reachable by anyone (sign-in page, health checks, custom pages).
* :func:`public_read` - reachable anonymously while public mode is on.
* :func:`exempt` - skip one of the global gates (setup, maintenance,
  forced account steps), for the pages that resolve those states.

and require more with :func:`role_required` / :func:`permission_required`.
"""

from __future__ import annotations

import functools
import secrets
from collections.abc import Callable
from typing import Any

from flask import (
    abort,
    current_app,
    flash,
    g,
    has_request_context,
    jsonify,
    redirect,
    request,
    session,
    url_for,
)

from ..core import crypto
from ..core.timeutil import is_past, now_sql, parse, recent, sql_in, utcnow
from ..core.web import client_ip
from . import permissions as perms
from . import settings
from .db import db
from .i18n import t, tn

SESSION_TOKEN_KEY = "auth_session_token"
# A confirmation with the hosting portal (a fresh portal sign-in) stands for the password this long.
REVERIFY_SECONDS = 10 * 60
SESSION_CONFLICT_KEY = "_session_conflict"
IMPERSONATION_LOG_KEY = "impersonation_log_id"
TOUCH_INTERVAL_SECONDS = 300
# A session that ends after some minutes without activity records it more often, so that it ends on time.
IDLE_TOUCH_INTERVAL_SECONDS = 30
# The page reports activity at most once a minute (bananawiki.js), so the recorded activity may be up to that
# much older than the last key press: a page that saw nobody for the whole time ends a session idle this much less.
IDLE_GRACE_SECONDS = 75
ACTIVITY_ENDPOINT = "auth.session_activity"
IDLE_ENDPOINT = "auth.session_idle"

# View attributes set by the decorators below.
_ACCESS_ATTR = "_bw_access"
_EXEMPT_ATTR = "_bw_exempt"

GATES = frozenset({"setup", "maintenance", "account_steps", "approval"})


def public(view: Callable) -> Callable:
    setattr(view, _ACCESS_ATTR, "public")
    return view


def stateless(view: Callable) -> Callable:
    """Public view that needs neither the database nor the session (health checks, robots.txt)."""
    setattr(view, _ACCESS_ATTR, "public")
    view._bw_stateless = True
    return view


def view_stateless(view: Callable | None) -> bool:
    return bool(getattr(view, "_bw_stateless", False))


def public_read(view: Callable) -> Callable:
    setattr(view, _ACCESS_ATTR, "public_read")
    return view


def exempt(*gates: str) -> Callable[[Callable], Callable]:
    unknown = set(gates) - GATES
    if unknown:
        raise ValueError(f"Unknown gates: {unknown}")

    def decorate(view: Callable) -> Callable:
        setattr(view, _EXEMPT_ATTR, frozenset(getattr(view, _EXEMPT_ATTR, frozenset())) | set(gates))
        return view

    return decorate


def large_body(view: Callable | None = None, *, minimum_role: str = "user") -> Any:
    """Upload view that may receive more than ``BW_MAX_CONTENT_LENGTH_BYTES``.

    Only bearer API calls with a valid token and signed-in accounts that pass
    the approval and suspension gates and hold *minimum_role* get the larger
    ceiling (the biggest upload limit); the view still checks its own, smaller
    limit. Every other request body is limited before CSRF parses it.
    """

    def mark(target: Callable) -> Callable:
        target._bw_large_body = minimum_role
        return target

    return mark(view) if view is not None else mark


def view_large_body(view: Callable | None) -> str | None:
    """The weakest role a view marked :func:`large_body` takes large bodies from, or None."""
    return getattr(view, "_bw_large_body", None)


def session_may_send_large_body(minimum_role: str) -> bool:
    """Whether the session cookie holds a sign-in that may send a large body (a cheap check made before
    the pipeline): an active session of an account that is not blocked and holds *minimum_role*."""
    raw = session.get(SESSION_TOKEN_KEY)
    if not raw:
        return False
    row = db.one(
        "SELECT user_id FROM user_sessions WHERE token_hash = ? AND revoked_at IS NULL AND expires_at > ?",
        (crypto.sha256_hex(raw), now_sql()),
    )
    user = _load_user(row["user_id"]) if row else None
    return user is not None and account_block(user) is None and has_role(minimum_role, user)


def view_access(view: Callable | None) -> str:
    return getattr(view, _ACCESS_ATTR, "login") if view else "login"


def view_exempt(view: Callable | None, gate: str) -> bool:
    return bool(view) and gate in getattr(view, _EXEMPT_ATTR, frozenset())


# Current user


def _load_user(user_id: str | None) -> dict[str, Any] | None:
    if not user_id:
        return None
    return db.one("SELECT * FROM users WHERE id = ?", (str(user_id),))


def load_request_user() -> None:
    """Resolve the session cookie into ``g.user`` (called once per request)."""
    g.user = None
    g.real_user = None
    g.auth_session = None
    raw = session.get(SESSION_TOKEN_KEY)
    if not raw:
        if session.get("user_id"):
            session.clear()  # 1.4 cookie without a server-side session
        return
    row = db.one(
        "SELECT * FROM user_sessions WHERE token_hash = ? AND revoked_at IS NULL AND expires_at > ?",
        (crypto.sha256_hex(raw), now_sql()),
    )
    authenticated_id = session.get("impersonator_id") or session.get("user_id")
    if row is None or row["user_id"] != authenticated_id:
        conflict = row is None and _ended_by_session_limit(raw, authenticated_id)
        _end_impersonation_log(_session_ended_at(raw))
        session.clear()
        if conflict:
            # Another sign-in ended this session: explain that instead of "expired".
            session[SESSION_CONFLICT_KEY] = authenticated_id
            g.session_conflict = True
        else:
            g.session_ended = True
        return
    real = _load_user(row["user_id"])
    if real is None or (row.get("acting_admin_sub") and not settings.get("platform_allow_acting")):
        # A hosting administrator's session ends at once when the wiki stops letting them in.
        if real is not None:
            db.execute("UPDATE user_sessions SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                       (now_sql(), row["id"]))
        session.clear()
        g.session_ended = True
        return
    g.auth_session = row
    g.real_user = real
    if session.get("impersonator_id"):
        target = _load_user(session.get("user_id"))
        if not can_impersonate(real, target):
            _end_impersonation_log()
            session.pop(IMPERSONATION_LOG_KEY, None)
            session.pop("impersonator_id", None)
            session["user_id"] = real["id"]
            target = real
        g.user = target
    else:
        g.user = real
    last_seen = parse(row["last_seen_at"])
    idle = idle_seconds()
    if idle and last_seen is not None and not recent(last_seen, idle + 1):
        # Not kept signed in (a shared or public computer) and nobody used it: the session ends here. So does
        # one last used at a time still to come: the clock was wrong then, and how long it was quiet is unknown.
        db.execute("UPDATE user_sessions SET revoked_at = ?, revoked_reason = 'idle' WHERE id = ? AND revoked_at IS NULL",
                   (now_sql(), row["id"]))
        _end_impersonation_log()
        session.clear()
        g.user = g.real_user = g.auth_session = None
        g.session_idle = True
        return
    if idle and not is_activity():
        return
    if not recent(last_seen, IDLE_TOUCH_INTERVAL_SECONDS if idle else TOUCH_INTERVAL_SECONDS):
        db.execute(
            "UPDATE user_sessions SET last_seen_at = ?, last_ip = ? WHERE id = ?",
            (now_sql(), client_ip(), row["id"]),
        )


# Signing out after inactivity: a session without "Stay signed in" ends after BW_IDLE_MINUTES without activity.
# Activity is what a person does: opening a page or sending a form themselves (the browser marks those
# navigations Sec-Fetch-User: ?1), and typing, clicking or scrolling, which bananawiki.js reports at most once a
# minute (POST /session/activity). Requests that pages make by themselves (polling, previews, an automatic
# reload) leave the clock running. A client that sends no Sec-Fetch headers (an old browser) counts every request.


def is_activity() -> bool:
    if request.endpoint == IDLE_ENDPOINT:
        return False
    if request.endpoint == ACTIVITY_ENDPOINT:
        return True
    mode = request.headers.get("Sec-Fetch-Mode")
    if mode is None:
        return True
    return mode == "navigate" and request.headers.get("Sec-Fetch-User") == "?1"


def idle_seconds() -> int:
    """Seconds without activity after which this browser's session ends, or 0 when it stays signed in."""
    row = g.get("auth_session")
    minutes = current_app.config["BW"].idle_minutes
    if row is None or not minutes or row["remember_me"]:
        return 0
    return minutes * 60


def idle_for(row: dict[str, Any]) -> float:
    """Seconds since the activity of session *row* was last recorded."""
    seen = parse(row["last_seen_at"])
    return (utcnow() - seen).total_seconds() if seen is not None else 0.0


def _ended_by_session_limit(raw: str, user_id: str | None) -> bool:
    return bool(user_id) and bool(db.scalar(
        "SELECT 1 FROM user_sessions WHERE token_hash = ? AND user_id = ? AND revoked_reason = 'session_limit'",
        (crypto.sha256_hex(raw), user_id),
    ))


def _session_ended_at(raw: str) -> str:
    """When the session behind the cookie token *raw* was revoked or expired (now if it is unknown)."""
    now = now_sql()
    row = db.one("SELECT revoked_at, expires_at FROM user_sessions WHERE token_hash = ?", (crypto.sha256_hex(raw),))
    if row is None:
        return now
    return row["revoked_at"] or min(row["expires_at"], now)


def current_user() -> dict[str, Any] | None:
    return g.get("user")


def real_user() -> dict[str, Any] | None:
    """The signed-in account even while it impersonates someone else."""
    return g.get("real_user")


def is_impersonating() -> bool:
    return bool(session.get("impersonator_id")) and g.get("real_user") is not None


def acting() -> dict[str, Any] | None:
    """While a hosting administrator is signed in as this account (the portal's ``act``): ``admin`` (their
    portal name), ``sub`` (their portal id) and ``expires_at`` (when the session ends); None otherwise."""
    row = g.get("auth_session") if has_request_context() else None
    if not row or not row.get("acting_admin_sub"):
        return None
    return {"admin": row.get("acting_admin_name") or "", "sub": row["acting_admin_sub"],
            "expires_at": row.get("acting_expires_at")}


def on_behalf() -> bool:
    """Whether this request is someone else's on the account's behalf (impersonation, or a hosting
    administrator acting as it): the account's credentials and its own choices are then out of reach."""
    return is_impersonating() or acting() is not None


def signed_in_through_hosting() -> bool:
    """Whether this session started with a hosting portal sign-in (``auth_method`` ``platform_oauth…``)."""
    row = g.get("auth_session") if has_request_context() else None
    return bool(row) and str(row.get("auth_method") or "").startswith("platform_oauth")


def reverified_recently(user: dict[str, Any] | None) -> bool:
    """Whether this session confirmed *user* with the hosting portal less than :data:`REVERIFY_SECONDS` ago
    (it then stands for the password). Never on someone's behalf."""
    row = g.get("auth_session") if has_request_context() else None
    if not row or not user or str(row["user_id"]) != str(user["id"]) or on_behalf():
        return False
    confirmed = parse(row.get("reverified_at"))
    return confirmed is not None and 0 <= (utcnow() - confirmed).total_seconds() <= REVERIFY_SECONDS


def mark_reverified() -> None:
    """Record that this session confirmed its account with the hosting portal just now."""
    row = g.get("auth_session")
    if row:
        now = now_sql()
        db.execute("UPDATE user_sessions SET reverified_at = ? WHERE id = ?", (now, row["id"]))
        g.auth_session = {**row, "reverified_at": now}


def refresh_current_user() -> None:
    user = g.get("user")
    if user:
        g.user = _load_user(user["id"])
        g.pop("_grants", None)


# Sign-in and sign-out


def start_session(user: dict[str, Any], *, remember: bool = False, method: str = "password",
                  acting: dict[str, Any] | None = None) -> str:
    """Create a login session for *user* and bind it to the cookie.

    *acting* (``sub``, ``admin``, ``expires_at``): a hosting administrator signs in as *user*; the session
    is never remembered and ends at ``expires_at``.
    """
    cfg = current_app.config["BW"]
    raw = secrets.token_urlsafe(32)
    session_id = secrets.token_urlsafe(32)
    now = now_sql()
    remember = remember and acting is None
    days = cfg.remember_me_days if remember else cfg.session_days
    expires = sql_in(days=days)
    if acting is not None:
        expires = min(expires, acting["expires_at"])
    user_agent = (request.headers.get("User-Agent") or "")[:500]
    with db.transaction():
        current = _load_user(user["id"])
        # Hashing happens outside this write lock. A password reset may have
        # revoked every session meanwhile; never recreate one from the old
        # verified credentials after that revocation has committed.
        if current is None or current["password"] != user["password"]:
            abort(401, description=t("auth.error.invalid_credentials"))
        user = current
        if settings.get("session_limit_enabled"):
            # One active session per account: end the others.
            db.execute(
                "UPDATE user_sessions SET revoked_at = ?, revoked_reason = 'session_limit' "
                "WHERE user_id = ? AND revoked_at IS NULL",
                (now, user["id"]),
            )
        db.execute(
            "INSERT INTO user_sessions (id, token_hash, user_id, created_at, last_seen_at, expires_at, remember_me, "
            "auth_method, ip_address, last_ip, user_agent, acting_admin_sub, acting_admin_name, acting_expires_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (session_id, crypto.sha256_hex(raw), user["id"], now, now, expires, 1 if remember else 0,
             method[:40], client_ip(), client_ip(), user_agent, acting["sub"][:200] if acting else None,
             acting["admin"][:200] if acting else None, acting["expires_at"] if acting else None),
        )
        db.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now, user["id"]))
    _end_impersonation_log()
    language = session.get("interface_language")
    session.clear()
    if language:
        session["interface_language"] = language
    session[SESSION_TOKEN_KEY] = raw
    session["user_id"] = user["id"]
    # Without "remember me" the cookie ends with the browser session; the
    # server-side row still expires after session_days either way.
    session.permanent = bool(remember)
    session["_remember_me"] = bool(remember)
    g.user = g.real_user = _load_user(user["id"])
    g.auth_session = db.one("SELECT * FROM user_sessions WHERE id = ?", (session_id,))
    return session_id


def end_session() -> None:
    raw = session.get(SESSION_TOKEN_KEY)
    if raw:
        db.execute(
            "UPDATE user_sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
            (now_sql(), crypto.sha256_hex(raw)),
        )
    _end_impersonation_log()
    language = session.get("interface_language")
    session.clear()
    if language:
        session["interface_language"] = language
    g.user = g.real_user = g.auth_session = None


def revoke_sessions(user_id: str, *, except_session_id: str | None = None) -> int:
    """End every session of *user_id* (password change, suspension, admin action)."""
    params: list[Any] = [now_sql(), user_id]
    extra = ""
    if except_session_id:
        extra = " AND id != ?"
        params.append(except_session_id)
    cursor = db.execute(
        f"UPDATE user_sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL{extra}", params
    )
    return cursor.rowcount


def current_session_id() -> str | None:
    row = g.get("auth_session")
    return row["id"] if row else None


def start_impersonation(target: dict[str, Any], log_id: int) -> None:
    """Act as *target*; *log_id* is the ``impersonation_logs`` row closed when this ends."""
    admin = real_user()
    if admin is None:
        abort(403)
    session["impersonator_id"] = admin["id"]
    session[IMPERSONATION_LOG_KEY] = log_id
    session["user_id"] = target["id"]
    g.user = target
    g.pop("_grants", None)


def stop_impersonation() -> None:
    _end_impersonation_log()
    session.pop(IMPERSONATION_LOG_KEY, None)
    impersonator = session.pop("impersonator_id", None)
    if impersonator:
        session["user_id"] = impersonator
        g.user = g.real_user
        g.pop("_grants", None)


def _end_impersonation_log(ended_at: str | None = None) -> None:
    """Close the log row of the impersonation the cookie carries, if any."""
    admin_id = session.get("impersonator_id")
    if not admin_id:
        return
    log_id = session.get(IMPERSONATION_LOG_KEY)
    if log_id is None:
        # A cookie without the row id: the newest open row of the pair is this impersonation.
        log_id = db.scalar(
            "SELECT MAX(id) FROM impersonation_logs WHERE admin_id = ? AND target_user_id = ? AND ended_at IS NULL",
            (admin_id, session.get("user_id")),
        )
    db.execute(
        "UPDATE impersonation_logs SET ended_at = ? WHERE id = ? AND admin_id = ? AND ended_at IS NULL",
        (ended_at or now_sql(), log_id, admin_id),
    )


# Account state


def account_block(user: dict[str, Any]) -> str | None:
    """Why *user* may not use the wiki right now: 'suspended', 'pending', 'denied' or None."""
    if user.get("suspended"):
        until = user.get("suspended_until")
        if until and is_past(until):
            db.execute(
                "UPDATE users SET suspended = 0, suspended_until = NULL WHERE id = ? AND suspended = 1",
                (user["id"],),
            )
            user["suspended"] = 0
        else:
            return "suspended"
    status = user.get("approval_status") or "approved"
    if status in ("pending", "denied"):
        return status
    return None


def pending_account_step(user: dict[str, Any]) -> str | None:
    """The endpoint of a step *user* must complete before anything else, or None."""
    from .registry import intercept

    if on_behalf():
        return None  # the account's own steps (a new password, onboarding) are the person's to take
    if user.get("force_password_change"):
        return "auth.force_password_change"
    if user.get("onboarding_required"):
        return "auth.onboarding"
    # Steps features add, such as two-step verification required of administrators.
    return intercept("account.pending_step", user=user)


# Permission checks


def role_defaults(role: str) -> frozenset[str]:
    """The defaults of base *role* on this wiki, read once per request."""
    if not has_request_context():
        return perms.role_defaults(db, role)
    cache = g.get("_role_defaults")
    if cache is None:
        cache = g._role_defaults = {}
    if role not in cache:
        cache[role] = perms.role_defaults(db, role)
    return cache[role]


def forget_role_defaults() -> None:
    """After the defaults of a base role changed in this request."""
    if has_request_context():
        g.pop("_role_defaults", None)
        g.pop("_grants", None)


def grants(user: dict[str, Any] | None = None) -> perms.Grants | None:
    user = current_user() if user is None else user
    if not user:
        return None
    role = user.get("role") or "user"
    defaults = role_defaults(role) if role in perms.BASE_ROLES else None
    if user is g.get("user"):
        cached = g.get("_grants")
        if cached is not None:
            return cached
        result = perms.load_grants(db, user, defaults)
        g._grants = result
        return result
    return perms.load_grants(db, user, defaults)


def has_permission(key: str, user: dict[str, Any] | None = None) -> bool:
    from .registry import is_enabled

    resolved = grants(user)
    if resolved is None:
        return False
    return perms.grants_permission(resolved, key, is_enabled)


def holders_of(key: str, users: list[dict[str, Any]]) -> set[str]:
    """Ids of the *users* (rows with ``id``, ``role``, ``custom_role_id``, ``chat_disabled``) who hold *key*.

    The same answer as :func:`has_permission` for each of them, in three queries for the whole list.
    """
    from .registry import is_enabled

    key = perms.canonical(key)
    permission = perms.CATALOGUE.get(key)
    if permission is None or (permission.feature and not is_enabled(permission.feature)):
        return set()
    custom: dict[Any, set[str]] = {role_id: set() for role_id in db.column("SELECT id FROM custom_roles")}
    for row in db.all("SELECT role_id, permission_key FROM custom_role_permissions"):
        custom.setdefault(row["role_id"], set()).add(row["permission_key"])
    # People's own changes, the whole table in one query.
    changes: dict[str, dict[str, bool]] = {}
    for row in db.all("SELECT user_id, permission_key, granted FROM user_permissions"):
        changes.setdefault(row["user_id"], {})[row["permission_key"]] = bool(row["granted"])
    found = set()
    for user in users:
        role = user.get("role") or "user"
        if role in perms.ADMIN_ROLES:
            found.add(user["id"])
            continue
        if key not in perms.assignable(role) or (key.startswith("chat.") and user.get("chat_disabled")):
            continue
        role_id = user.get("custom_role_id")
        start = perms.sanitize(role, custom[role_id]) if role_id and role_id in custom else role_defaults(role)
        own = changes.get(user["id"])
        held = perms.sanitize(role, perms.changed(role, start, own)) if own else start
        if key in held:
            found.add(user["id"])
    return found


def has_role(minimum: str, user: dict[str, Any] | None = None) -> bool:
    user = current_user() if user is None else user
    return bool(user) and perms.role_at_least(user.get("role"), minimum)


def is_admin(user: dict[str, Any] | None = None) -> bool:
    return has_role("admin", user)


def can_impersonate(actor: dict[str, Any], target: dict[str, Any] | None) -> bool:
    """Whether impersonation remains allowed with the accounts' current state.

    Rechecked on every request: promotion of the target or removal of the
    actor's superuser status must not leave an existing privileged session.
    """
    if target is None or actor["id"] == target["id"] or not is_admin(actor) or account_block(actor):
        return False
    if acting() is not None:
        return False  # a hosting administrator acting as an account never takes on a third one
    if (is_admin(target) or target.get("is_superuser")) and not actor.get("is_superuser"):
        return False
    return account_block(target) is None


def can_read_category(category_id: int | None, user: dict[str, Any] | None = None) -> bool:
    resolved = grants(user)
    if resolved is None:
        return settings.public_mode_active()
    return perms.can_read_category(resolved, category_id)


def can_write_category(category_id: int | None, user: dict[str, Any] | None = None) -> bool:
    resolved = grants(user)
    return resolved is not None and perms.can_write_category(resolved, category_id)


# Decorators


def wants_json() -> bool:
    return request.path.startswith("/api/") or (
        request.accept_mimetypes.best == "application/json"
    ) or request.is_json


def deny(status: int = 403, message_key: str = "error.forbidden"):
    """Refuse the request in the right format."""
    if wants_json():
        return jsonify({"error": t(message_key)}), status
    abort(status)


def role_required(minimum: str) -> Callable[[Callable], Callable]:
    def decorate(view: Callable) -> Callable:
        @functools.wraps(view)
        def wrapper(*args: Any, **kwargs: Any):
            if current_user() is None:
                return redirect_to_login()
            if not has_role(minimum):
                return deny()
            return view(*args, **kwargs)

        return wrapper

    return decorate


admin_required = role_required("admin")
editor_required = role_required("editor")


def permission_required(*keys: str) -> Callable[[Callable], Callable]:
    """Require every permission in *keys*."""

    def decorate(view: Callable) -> Callable:
        @functools.wraps(view)
        def wrapper(*args: Any, **kwargs: Any):
            if current_user() is None:
                return redirect_to_login()
            if not all(has_permission(key) for key in keys):
                return deny()
            return view(*args, **kwargs)

        return wrapper

    return decorate


def redirect_to_login():
    if wants_json():
        return jsonify({"error": t("auth.error.login_required")}), 401
    target = request.full_path.rstrip("?") if request.method == "GET" else None
    endpoint = "auth.session_conflict" if g.get("session_conflict") else "auth.login"
    if target in ("/", None):
        return redirect(url_for(endpoint))
    return redirect(url_for(endpoint, next=target))


def flash_t(key: str, category: str = "info", /, **values: Any) -> None:
    """Flash the translation of *key*; a ``count`` value picks the ``<key>_one`` form for 1."""
    flash(tn(key, values["count"], **values) if "count" in values else t(key, **values), category)
