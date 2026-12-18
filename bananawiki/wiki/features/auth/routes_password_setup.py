"""Routes: /login/password, choosing a password for an account that has none.

A wiki that takes hosting accounts only removes its members' passwords
(:mod:`.hosting_passwords`). When it goes back to its own accounts (sign-in
mode ``local``) those members have nothing to sign in with, and the portal's
sign-in is closed. While such accounts exist the sign-in page links here:

* ``/login/password`` sends the person to the portal to prove who they are,
  with a state of its own purpose (``password``);
* ``/platform-oauth/password-callback`` accepts the answer only for a wiki
  account connected to that portal account (and still confirmed by the
  portal) that has no password, never from a hosting administrator acting as
  someone, and remembers it in the session for ``PENDING_SECONDS``;
* ``/login/password/new`` takes the new password, sets it and sends the
  person to the sign-in page. Nobody is signed in here: the password sign-in
  that follows asks for the two-step code when the account uses one.

Every refusal of the callback reads the same, so the pages tell nobody which
accounts exist or which of them have a password. Attempts are limited per
client network, and a password set here is written to the audit log.

In the other sign-in modes the pages send visitors to the ordinary sign-in.
"""

from __future__ import annotations

import time
from typing import Any

from flask import abort, redirect, render_template, request, session, url_for

from ....core.ratelimit import SqlLimiter
from ....core.web import client_network
from ... import accounts, auth
from ...db import db
from ...i18n import t
from ..audit.service import record
from . import hosting_passwords, signin_modes
from . import platform_oauth as oauth
from .blueprint import SIGN_IN_GATES, bp

PENDING_KEY = "_password_setup"
PENDING_SECONDS = 900
WINDOW_SECONDS = 600
MAX_PER_IP = 20
REFUSED = "auth.password.setup.error.no_account"


def _open() -> bool:
    """The pages exist only while the wiki signs in with its own accounts and can reach the portal."""
    return oauth.config() is not None and signin_modes.current() == signin_modes.LOCAL


def _within_limit() -> bool:
    return SqlLimiter(db.session).hit(client_network(), "password_setup:ip", MAX_PER_IP, WINDOW_SECONDS)


def _to_sign_in(key: str | None = None, category: str = "error"):
    session.pop(PENDING_KEY, None)
    if key:
        auth.flash_t(key, category)
    return redirect(url_for("auth.login"))


def _pending() -> tuple[dict[str, Any], dict[str, Any]] | None:
    """The account this browser proved it holds, while the proof lasts and still applies."""
    pending = session.get(PENDING_KEY)
    if not isinstance(pending, dict):
        return None
    try:
        fresh = 0 <= time.time() - float(pending.get("at", 0)) <= PENDING_SECONDS
    except (TypeError, ValueError):
        fresh = False
    user = accounts.by_id(pending.get("uid")) if fresh else None
    if user is None or user.get("password_set", 1):
        return None
    link = oauth.link_of(user["id"])
    if link is None or link["account_id"] != pending.get("sub"):
        return None
    return pending, user


@bp.get("/login/password")
@auth.public
@auth.exempt(*SIGN_IN_GATES)
def password_setup():
    if auth.current_user() is not None:
        return redirect("/")
    if not _open() or not hosting_passwords.setup_offered():
        return _to_sign_in()
    if not _within_limit():
        abort(429)
    return redirect(oauth.authorize_url("password"))


@bp.get("/platform-oauth/password-callback")
@auth.public
@auth.exempt(*SIGN_IN_GATES)
def password_setup_callback():
    if not _open():
        abort(404)
    if not _within_limit():
        abort(429)
    state = request.args.get("state", "")
    try:
        oauth.consume_state(state, "password")
        if request.args.get("error"):
            raise oauth.OAuthError("auth.oauth.error.cancelled")
        code = request.args.get("code", "")
        if not code:
            raise oauth.OAuthError("auth.oauth.error.portal", "callback without a code")
        identity = oauth.fetch_identity(oauth.exchange_code(code, state, "password"))
        # Passwords are chosen by the people themselves, never by someone acting as them.
        user = None if identity.act is not None else hosting_passwords.setup_account(identity.sub)
        if user is None:
            raise oauth.OAuthError(REFUSED, "no connected account without a password")
    except oauth.OAuthError as error:
        oauth.log.warning("Password set-up refused: %s", error)
        return _to_sign_in(error.key)
    session[PENDING_KEY] = {"uid": user["id"], "sub": identity.sub, "at": time.time()}
    return redirect(url_for("auth.password_setup_new"))


@bp.route("/login/password/new", methods=["GET", "POST"])
@auth.public
@auth.exempt(*SIGN_IN_GATES)
def password_setup_new():
    found = _pending() if _open() else None
    if found is None:
        return _to_sign_in("auth.oauth.error.expired")
    _pending_state, user = found
    error = ""
    if request.method == "POST":
        if not _within_limit():
            abort(429)
        new = request.form.get("new_password", "")
        if new != request.form.get("confirm_password", ""):
            error = t("auth.error.passwords_differ")
        else:
            try:
                accounts.set_password(user["id"], new)
            except accounts.AccountError as exc:
                error = t(exc.key, **exc.values)
            else:
                record("user.password_set_up", actor_id=user["id"], target_type="user", target_id=user["id"],
                       details={"username": user["username"]})
                return _to_sign_in("auth.password.setup.done", "success")
    return render_template("auth/password_setup.html", user=user, error=error), 400 if error else 200
