"""Login sessions, the current account and access decorators.

Sessions
--------
A sign-in creates a ``hosting_account_sessions`` row holding the SHA-256 of a
random token; the signed ``bwh_session`` cookie carries the raw token
(``hosting_auth_session_token``) and the account id, under the same keys as
1.4, so portal sessions survive the upgrade. A request is authenticated only
when the row is active, unexpired and unrevoked, belongs to the (real)
account and carries the account's current ``session_version``: bumping that
counter (password change, two-step change, "sign out everywhere", merges)
ends every session at once.

Access
------
Views need a signed-in account unless marked :func:`public`. Administrator
views use :func:`admin_required`. Account states (scheduled deletion, flagged
email, missing contact email, unverified email, pending or denied approval,
an administrator without the required two-step verification, terms not yet
accepted) redirect to the page that resolves the first of them in
:data:`GATES` order; views that must stay reachable in a state are marked
with :func:`exempt` (see :func:`pending_gate`).
"""

from __future__ import annotations

import functools
import hashlib
import hmac
import secrets
from collections.abc import Callable
from typing import Any

from flask import abort, current_app, flash, g, jsonify, redirect, request, session, url_for

from ..core.crypto import sha256_hex
from ..core.timeutil import now_sql, parse, recent, sql_in, utcnow
from ..core.web import client_ip
from . import accounts, settings
from .db import db
from .i18n import current_language, t, tn

TOKEN_KEY = "hosting_auth_session_token"
ACCOUNT_KEY = "hosting_account_id"
VERSION_KEY = "hosting_session_version"
IMPERSONATOR_KEY = "hosting_impersonator_account_id"
IMPERSONATION_LOG_KEY = "hosting_impersonation_log_id"
SUSPENDED_KEY = "hosting_suspended_account_id"
LOGIN_BANNER_KEY = "hosting_attention_after_login"
# A session ends with the browser and after SESSION_DAYS at most; "Keep me signed in" keeps it KEEP_DAYS,
# across browser restarts. Wikis and apps signed in through the portal follow the same choice.
SESSION_DAYS = 7
KEEP_DAYS = 30
TOUCH_INTERVAL = 300
# Signing out after inactivity: a session without "Keep me signed in" ends after HOSTING_IDLE_MINUTES without
# activity. Activity is what a person does: opening a page or sending a form themselves (the browser marks those
# navigations Sec-Fetch-User: ?1), and typing, clicking or scrolling, which bananawiki.js reports at most once a
# minute (POST /session/activity). Requests pages make by themselves (an automatic reload of a wiki's status,
# polling) leave the clock running; a client without Sec-Fetch headers (an old browser) counts every request.
# Such a session records its activity every IDLE_TOUCH_INTERVAL seconds, so that it ends on time; a page that saw
# nobody for the whole time ends a session idle IDLE_GRACE seconds less (its reports come once a minute).
IDLE_TOUCH_INTERVAL = 30
IDLE_GRACE = 75
ACTIVITY_ENDPOINT = "auth.session_activity"
IDLE_ENDPOINT = "auth.session_idle"
DEVICE_COOKIE = "bwh_device"
DEVICE_COOKIE_DAYS = 365
_KEEP = ("interface_language", "_csrf")

GATES = ("deletion", "email_flag", "contact_email", "verification", "approval", "admin_mfa", "terms")


def public(view: Callable) -> Callable:
    view._hosting_public = True
    return view


def is_public(view: Callable | None) -> bool:
    return bool(getattr(view, "_hosting_public", False))


def exempt(*gates: str) -> Callable[[Callable], Callable]:
    unknown = set(gates) - set(GATES)
    if unknown:
        raise ValueError(f"Unknown gates: {unknown}")

    def decorate(view: Callable) -> Callable:
        view._hosting_exempt = frozenset(getattr(view, "_hosting_exempt", frozenset())) | set(gates)
        return view

    return decorate


def is_exempt(view: Callable | None, gate: str) -> bool:
    return gate in getattr(view, "_hosting_exempt", frozenset())


def large_body(view: Callable) -> Callable:
    """Administrator upload view (archives, backups) that may receive more than the small body limit.

    Only a session for which :func:`session_may_send_large_body` holds gets the
    larger ceiling; every other request body is limited before CSRF parses it.
    """
    view._hosting_large_body = True
    return view


def view_large_body(view: Callable | None) -> bool:
    return bool(getattr(view, "_hosting_large_body", False))


def session_may_send_large_body() -> bool:
    """Whether the cookie holds an administrator's own active session (a cheap check made before CSRF and
    the pipeline, with the same conditions as :func:`load` and :func:`admin_required`)."""
    raw = session.get(TOKEN_KEY)
    if not raw or session.get(IMPERSONATOR_KEY):
        return False
    row = db.one(
        "SELECT account_id, session_version FROM hosting_account_sessions"
        " WHERE token_hash = ? AND revoked_at IS NULL AND expires_at > ?",
        (sha256_hex(str(raw)[:256]), now_sql()),
    )
    account = accounts.get(row["account_id"]) if row else None
    return (account is not None and account["id"] == session.get(ACCOUNT_KEY) and not account["deleted_at"]
            and int(row["session_version"]) == int(account["session_version"] or 0)
            and not accounts.is_suspended(account) and bool(account["is_admin"]) and not admin_mfa_missing(account))


# Current account


def current_account() -> dict[str, Any] | None:
    return g.get("account")


def real_account() -> dict[str, Any] | None:
    """The signed-in account, even while it impersonates someone."""
    return g.get("real_account")


def impersonating() -> bool:
    return bool(session.get(IMPERSONATOR_KEY)) and g.get("real_account") is not None


def _clear(keep_language: bool = True) -> None:
    kept = {key: session[key] for key in _KEEP if keep_language and key in session}
    session.clear()
    session.update(kept)


def load() -> None:
    """Resolve the cookie into ``g.account`` / ``g.real_account`` (once per request)."""
    g.account = g.real_account = g.auth_session = None
    raw = session.get(TOKEN_KEY)
    if not raw:
        if session.get(ACCOUNT_KEY):
            _clear()
        return
    row = db.one(
        "SELECT * FROM hosting_account_sessions WHERE token_hash = ? AND revoked_at IS NULL AND expires_at > ?",
        (sha256_hex(str(raw)[:256]), now_sql()),
    )
    real_id = session.get(IMPERSONATOR_KEY) or session.get(ACCOUNT_KEY)
    real = accounts.get(row["account_id"]) if row else None
    if (row is None or real is None or row["account_id"] != real_id or real["deleted_at"]
            or int(row["session_version"]) != int(real["session_version"] or 0)):
        _clear()
        g.session_ended = True
        return
    if accounts.is_suspended(real):
        end_session()
        session[SUSPENDED_KEY] = real["id"]
        g.suspended_redirect = True
        return
    g.auth_session = row
    g.real_account = real
    if session.get(IMPERSONATOR_KEY):
        from . import acting

        target = accounts.get(session.get(ACCOUNT_KEY))
        log_row = acting.log_row(session.get(IMPERSONATION_LOG_KEY))
        if (target is None or not real["is_admin"] or target["deleted_at"] or target["is_admin"]
                or not acting.live(log_row)):
            # Acting ends by itself after admin_act_minutes, and whenever its conditions no longer hold.
            expired = log_row is not None and not acting.live(log_row)
            acting.end(session.pop(IMPERSONATION_LOG_KEY, None), "expired" if expired else "stopped")
            session.pop(IMPERSONATOR_KEY, None)
            session[ACCOUNT_KEY] = real["id"]
            target = real
            if expired:
                flash(t("hosting.admin.acting_expired"), "info")
        else:
            g.acting = log_row
        g.account = target
    else:
        g.account = real
    seen = parse(row["last_seen_at"])
    idle = idle_seconds()
    if idle and seen is not None and not recent(seen, idle + 1):
        # Not kept signed in (a shared or public computer) and nobody used it: the session ends here. So does
        # one last used at a time still to come: the clock was wrong then, and how long it was quiet is unknown.
        end_session()
        g.session_idle = True
        return
    if idle and not is_activity():
        return
    if not recent(seen, IDLE_TOUCH_INTERVAL if idle else TOUCH_INTERVAL):
        db.execute("UPDATE hosting_account_sessions SET last_seen_at = ?, last_ip = ? WHERE id = ?",
                   (now_sql(), client_ip()[:45], row["id"]))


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
    """Seconds without activity after which this browser's session ends, or 0 when it is kept signed in."""
    row = g.get("auth_session")
    minutes = current_app.config["HOSTING"].idle_minutes
    if row is None or not minutes or row["keep_signed_in"]:
        return 0
    return minutes * 60


def idle_for(row: dict[str, Any]) -> float:
    """Seconds since the activity of session *row* was last recorded."""
    seen = parse(row["last_seen_at"])
    return (utcnow() - seen).total_seconds() if seen is not None else 0.0


def refresh() -> None:
    account = g.get("account")
    if account:
        g.account = accounts.get(account["id"])
    real = g.get("real_account")
    if real:
        g.real_account = accounts.get(real["id"])


# Sessions


def start_session(account: dict[str, Any], method: str = "password", *, keep_signed_in: bool = False) -> str:
    """Create a login session, bind it to the cookie and return its row id.

    *keep_signed_in* ("Keep me signed in"): the cookie outlives the browser and the session lasts
    KEEP_DAYS; otherwise the cookie ends with the browser and the session after SESSION_DAYS.
    """
    raw = secrets.token_urlsafe(32)
    row_id = secrets.token_urlsafe(32)
    now = now_sql()
    address = client_ip()[:45]
    with db.transaction():
        db.execute("DELETE FROM hosting_account_sessions WHERE expires_at < ? OR revoked_at < ?",
                   (sql_in(days=-30), sql_in(days=-30)))
        db.insert("hosting_account_sessions", {
            "id": row_id, "token_hash": sha256_hex(raw), "account_id": account["id"],
            "session_version": int(account.get("session_version") or 0), "created_at": now, "last_seen_at": now,
            "expires_at": sql_in(days=KEEP_DAYS if keep_signed_in else SESSION_DAYS), "auth_method": method[:64],
            "ip_address": address, "last_ip": address, "user_agent": (request.headers.get("User-Agent") or "")[:512],
            "keep_signed_in": 1 if keep_signed_in else 0,
        })
    _clear()
    session.permanent = bool(keep_signed_in)
    session[TOKEN_KEY] = raw
    session[ACCOUNT_KEY] = account["id"]
    session[VERSION_KEY] = int(account.get("session_version") or 0)
    # The first page after signing in summarises what waits for an administrator.
    session[LOGIN_BANNER_KEY] = True
    accounts.set_language(account["id"], current_language())
    g.account = g.real_account = accounts.get(account["id"])
    g.auth_session = db.one("SELECT * FROM hosting_account_sessions WHERE id = ?", (row_id,))
    return row_id


def end_session() -> None:
    raw = session.get(TOKEN_KEY)
    if raw:
        db.execute("UPDATE hosting_account_sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
                   (now_sql(), sha256_hex(str(raw)[:256])))
    if session.get(IMPERSONATION_LOG_KEY):
        from . import acting

        acting.end(session.get(IMPERSONATION_LOG_KEY), "signed_out")
    _clear()
    g.account = g.real_account = g.auth_session = None


def revoke_current_session() -> None:
    """Revoke the session row behind this cookie, keeping the cookie as it is (a fresh sign-in follows)."""
    raw = session.get(TOKEN_KEY)
    if raw:
        db.execute("UPDATE hosting_account_sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
                   (now_sql(), sha256_hex(str(raw)[:256])))


def current_session_id() -> str | None:
    row = g.get("auth_session")
    return row["id"] if row else None


def keep_current_session(account_id: str, version: int) -> None:
    """After a password change: move this session to the new version, revoke the rest.

    A session revoked meanwhile (signed out from another device, or ended by
    a concurrent password change) stays revoked: this never brings one back.
    """
    current = current_session_id()
    db.execute("UPDATE hosting_account_sessions SET revoked_at = ? WHERE account_id = ? AND revoked_at IS NULL "
               "AND id != ?", (now_sql(), account_id, current or ""))
    if current:
        db.execute("UPDATE hosting_account_sessions SET session_version = ? WHERE id = ? AND account_id = ? "
                   "AND revoked_at IS NULL", (version, current, account_id))
    session[VERSION_KEY] = version


def active_sessions(account_id: str) -> list[dict[str, Any]]:
    return db.all(
        "SELECT * FROM hosting_account_sessions WHERE account_id = ? AND revoked_at IS NULL AND expires_at > ? "
        "ORDER BY last_seen_at DESC", (account_id, now_sql()),
    )


def session_history(account_id: str) -> list[dict[str, Any]]:
    return db.all(
        "SELECT * FROM hosting_account_sessions WHERE account_id = ? AND (revoked_at IS NOT NULL OR expires_at <= ?) "
        "ORDER BY COALESCE(revoked_at, expires_at) DESC LIMIT 50", (account_id, now_sql()),
    )


def revoke_session(account_id: str, row_id: str) -> bool:
    return db.execute("UPDATE hosting_account_sessions SET revoked_at = ? WHERE account_id = ? AND id = ? "
                      "AND revoked_at IS NULL", (now_sql(), account_id, row_id)).rowcount == 1


def revoke_all(account_id: str) -> None:
    db.execute("UPDATE hosting_account_sessions SET revoked_at = ? WHERE account_id = ? AND revoked_at IS NULL",
               (now_sql(), account_id))


def clear_history(account_id: str) -> int:
    return db.execute("DELETE FROM hosting_account_sessions WHERE account_id = ? AND (revoked_at IS NOT NULL "
                      "OR expires_at <= ?)", (account_id, now_sql())).rowcount


# Impersonation


def start_impersonation(target: dict[str, Any]) -> None:
    """Act as *target* (see :mod:`.acting`: the caller checked the confirmation)."""
    from . import acting

    admin = real_account()
    if admin is None:
        abort(403)
    log_id = acting.start(admin, target)
    session[IMPERSONATOR_KEY] = admin["id"]
    session[IMPERSONATION_LOG_KEY] = log_id
    session[ACCOUNT_KEY] = target["id"]
    g.account = target
    g.acting = acting.log_row(log_id)


def acting_log() -> dict[str, Any] | None:
    """The ``hosting_impersonation_logs`` row of the acting going on in this request (reason, end), or None."""
    return g.get("acting") if impersonating() else None


def stop_impersonation() -> None:
    from . import acting

    admin_id = session.pop(IMPERSONATOR_KEY, None)
    acting.end(session.pop(IMPERSONATION_LOG_KEY, None), "stopped")
    g.pop("acting", None)
    if admin_id:
        session[ACCOUNT_KEY] = admin_id
        g.account = g.real_account


# Gates and decorators


def wants_json() -> bool:
    return request.path.startswith("/api/") or request.accept_mimetypes.best == "application/json"


def contact_email_required(account: dict[str, Any]) -> bool:
    """Whether *account* must add an address before anything else (``existing_email`` is ``required``)."""
    return bool(not account.get("email") and not account.get("email_flagged_invalid")
                and settings.existing_email() == "required")


def contact_email_suggested(account: dict[str, Any]) -> bool:
    """Whether *account* is asked once for an address it may leave out (``existing_email`` is ``optional``)."""
    return bool(not account.get("email") and not account.get("email_flagged_invalid")
                and not account.get("email_prompt_dismissed") and settings.existing_email() == "optional")


def pending_gate(account: dict[str, Any], view: Callable | None) -> str | None:
    """The endpoint an account in a blocking state must go to, or None.

    Only the first blocking state in :data:`GATES` order counts: the account
    is sent to the page that resolves it, and a view exempt from that state
    is let through even while later states block too. Each state's page is
    exempt from its own state, so it is always shown, and no two pages can
    send an account back and forth, whatever combination of states it is in.
    Once the first state is resolved, the next one takes over.
    """
    from . import notifications

    checks = (
        ("deletion", bool(account.get("pending_deletion")), "auth.pending_deletion"),
        ("email_flag", bool(account.get("email_flagged_invalid")), "account.email_flagged"),
        ("contact_email", contact_email_required(account), "account.contact_email"),
        ("verification", bool(account.get("email") and not account.get("email_verified_at")
                              and notifications.verification_required()), "account.verify_email_pending"),
        ("approval", account.get("approval_status") in ("pending", "denied"),
         "auth.activation_denied" if account.get("approval_status") == "denied" else "auth.activation_pending"),
        # Administrator rights reach every tenant's wiki, not only /admin: until an administrator who
        # must use two-step verification turns it on, the portal only offers to do that.
        ("admin_mfa", admin_mfa_missing(account), "account.mfa"),
        # New terms the operator requires everyone to accept (HOSTING_TERMS_REQUIRED_VERSION).
        ("terms", accounts.terms_outdated(account), "account.terms"),
    )
    if impersonating():
        return None
    for gate, blocked, endpoint in checks:
        if blocked:
            return None if is_exempt(view, gate) else endpoint
    return None


def redirect_to_login():
    if wants_json():
        return jsonify({"error": t("hosting.auth.login_required")}), 401
    if g.get("session_ended"):
        flash(t("hosting.auth.session_ended"), "info")
    if g.get("session_idle"):
        flash(t("hosting.auth.idle_signed_out", minutes=current_app.config["HOSTING"].idle_minutes), "info")
    target = request.full_path.rstrip("?") if request.method == "GET" else None
    if target in (None, "/"):
        return redirect(url_for("auth.login"))
    return redirect(url_for("auth.login", next=target))


# Device cookies for sign-in throttling
# A browser that has signed in to an account gets its own failure count for
# that account, so failed attempts by anyone else cannot lock the owner out.
# The cookie carries the account's ``mfa_epoch``, which turning two-step
# verification on or off bumps: a browser that signed in with the password
# alone before then gets no second-step budget of its own afterwards.


def _device_cookie_name() -> str:
    # ``__Host-`` over HTTPS for the reason given in the session interface.
    return ("__Host-" if request.is_secure else "") + DEVICE_COOKIE


def _device_signature(account: dict[str, Any], nonce: str) -> str:
    # The password hash is signed so that a password change retires every
    # device cookie, and the two-step epoch so that turning two-step
    # verification on or off does. Not the session version: "sign out
    # everywhere" bumps it.
    message = f"device:{account['id']}:{account['password']}:{int(account.get('mfa_epoch') or 0)}:{nonce}".encode()
    return hmac.new(current_app.config["SECRET_KEY"].encode(), message, hashlib.sha256).hexdigest()[:32]


def device_cookie_nonce(account: dict[str, Any]) -> str | None:
    """The nonce of this browser's device cookie when it is valid for *account*."""
    owner, _, rest = (request.cookies.get(_device_cookie_name()) or "").partition(".")
    nonce, _, signature = rest.partition(".")
    if (owner != str(account["id"]) or len(nonce) != 22 or len(signature) != 32
            or not nonce.isascii() or not signature.isascii()):
        return None
    return nonce if hmac.compare_digest(signature, _device_signature(account, nonce)) else None


def set_device_cookie(response: Any, account: dict[str, Any]) -> None:
    """A fresh device cookie on every sign-in."""
    nonce = secrets.token_urlsafe(16)
    response.set_cookie(_device_cookie_name(), f"{account['id']}.{nonce}.{_device_signature(account, nonce)}",
                        max_age=DEVICE_COOKIE_DAYS * 86400, path="/", httponly=True, secure=request.is_secure,
                        samesite="Lax")


def admin_mfa_missing(account: dict[str, Any]) -> bool:
    """True while *account* may not act as an administrator until it turns on two-step verification.

    Every way into administrator rights checks this (the portal, API tokens,
    the ``is_admin`` claim hosted wikis receive), not only the portal pages.
    """
    return bool(account["is_admin"]) and settings.flag("admin_mfa_required") and not account.get("totp_enabled")


def admin_required(view: Callable) -> Callable:
    @functools.wraps(view)
    def wrapper(*args: Any, **kwargs: Any):
        account = current_account()
        if account is None:
            return redirect_to_login()
        if not account["is_admin"]:
            abort(403)
        if admin_mfa_missing(account) and not is_exempt(wrapper, "admin_mfa"):
            flash(t("hosting.mfa.required_for_admins"), "warning")
            return redirect(url_for("account.mfa"))
        return view(*args, **kwargs)

    return wrapper


def flash_t(key: str, category: str = "info", **values: Any) -> None:
    """Flash the translation of *key*; a ``count`` value picks the ``<key>_one`` form for 1."""
    flash(tn(key, values["count"], **values) if "count" in values else t(key, **values), category)
