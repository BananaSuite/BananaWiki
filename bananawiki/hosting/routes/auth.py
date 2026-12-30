"""Sign-in, two-step sign-in, sign-up, account recovery and account-state pages."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import re
import time

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from ...core.web import client_ip, client_network, safe_next
from .. import accounts, auth, mfa, notifications, oauth, settings
from .. import email as hosting_email
from ..db import _session
from ..email import RECOVERY_REQUESTS_PER_IPV6_SITE, RECOVERY_REQUESTS_PER_NETWORK
from ..errors import ServiceError
from ..i18n import t
from ..limits import HostingLimiter, clear, exceeded, hit, rate_limit, record
from .common import flash_error

bp = Blueprint("auth", __name__)

LOGIN_WINDOW = 15 * 60
LOGIN_MAX_PER_IP = 20
LOGIN_MAX_PER_ACCOUNT = 8
LOGIN_MAX_PER_ACCOUNT_TOTAL = 100
# Successful password checks in LOGIN_WINDOW, per account (from every address) and per client
# network: each costs a password hash and opens a session, so they have a budget of their own.
# Plenty for people, and for a class signing in to a shared account or behind one address.
LOGIN_MAX_SIGN_INS_PER_ACCOUNT = 30
LOGIN_MAX_SIGN_INS_PER_IP = 200
MFA_PENDING_KEY = "hosting_mfa_pending_id"
MFA_STARTED_KEY = "hosting_mfa_started_at"
MFA_VERSION_KEY = "hosting_mfa_session_version"
MFA_NEXT_KEY = "hosting_mfa_next"
MFA_KEEP_KEY = "hosting_mfa_keep_signed_in"
MFA_SECONDS = 300
MFA_WINDOW = 300
MFA_LIMIT = 10
MFA_DAILY = 50
# Codes for one account from every browser together: twice what a browser the account does not know
# may try, so someone holding the password cannot use up the owner's share; and a daily ceiling.
MFA_ACCOUNT_LIMIT = 2 * MFA_LIMIT
MFA_ACCOUNT_DAILY = 3 * MFA_DAILY
RECOVERY_DAY = 86400
SIGNUP_DAY = 86400
_MAX_FORM_AGE = 4 * 3600
_FORM_TOKEN = re.compile(r"([0-9]{1,16})\.([0-9a-f]{20})")


# Bot protection (signed form timestamp and honeypot)


def _sign(timestamp: str) -> str:
    key = current_app.config["HOSTING"].secret_key.encode("utf-8")
    return hmac.new(key, b"form-time:" + timestamp.encode("ascii"), hashlib.sha256).hexdigest()[:20]


def form_token() -> str:
    stamp = str(int(time.time()))
    return f"{stamp}.{_sign(stamp)}"


def bot_blocked() -> bool:
    if not settings.flag("bot_protection_enabled", True):
        return False
    if request.form.get("website"):
        return True
    match = _FORM_TOKEN.fullmatch(request.form.get("_form_time") or "")
    if match is None:
        return True
    stamp, signature = match.groups()
    if not hmac.compare_digest(signature, _sign(stamp)):
        return True
    age = time.time() - int(stamp)
    return age < current_app.config["HOSTING"].min_form_seconds or age > _MAX_FORM_AGE


def _login_page(**context):
    """The sign-in form; it links to sign-up while sign-up is not closed (with the same next)."""
    return render_template("hosting/auth/login.html", form_time=form_token(),
                           signup_offered=settings.signup_mode() != "closed", **context)


def _redirect_if_signed_in():
    return redirect(url_for("dashboard.dashboard")) if auth.current_account() else None


# Sign-in


def complete_login(account: dict, next_url: str | None, method: str, *, keep_signed_in: bool = False):
    """Open a session once every factor passed and send the account where it must go."""
    auth.start_session(account, method, keep_signed_in=keep_signed_in)
    # Clear this account-and-source only, preserving failures from other
    # sources and the shared address budget for guessing other accounts.
    clear("login-account-ip", key=f"{account['username'].lower()}\n{client_network()}")
    gate = auth.pending_gate(account, None)
    if gate:
        response = redirect(url_for(gate))
    elif auth.contact_email_suggested(account):
        response = redirect(url_for("account.contact_email", next=safe_next("", next_url) or None))
    else:
        response = redirect(safe_next(url_for("dashboard.dashboard"), next_url))
    auth.set_device_cookie(response, accounts.get(account["id"]) or account)
    return response


@bp.route("/login", methods=["GET", "POST"])
@auth.public
@auth.exempt(*auth.GATES)
def login():
    # "Sign in again" (again=1): a wiki or an app asked for a fresh sign-in (prompt=login, max_age), so the
    # form is shown to a signed-in account too. Its session ends only once the password is right.
    again = request.values.get("again") == "1" and auth.current_account() is not None and not auth.impersonating()
    signed_in = None if again else _redirect_if_signed_in()
    if signed_in:
        return signed_in
    next_url = request.values.get("next") or ""
    if request.method == "GET":
        current = auth.current_account()
        return _login_page(next_url=next_url, again=again, username=current["username"] if again and current else "")
    username = (request.form.get("username") or "").strip()[:60]
    password = request.form.get("password") or ""
    keep_signed_in = request.form.get("keep_signed_in") in ("1", "on", "true")

    def refuse(key: str, status: int):
        flash(t(key), "error")
        return _login_page(next_url=next_url, username=username, again=again, keep_signed_in=keep_signed_in), status

    if bot_blocked():
        return refuse("hosting.form.rejected", 400)
    account = accounts.by_username(username)
    device = auth.device_cookie_nonce(account) if account else None
    # Per client network: an IPv4 address, or an IPv6 address's whole /64.
    network = client_network()
    buckets = [(network, "login-failed", LOGIN_MAX_PER_IP),
               (f"{username.lower()}\n{network}", "login-account-ip", LOGIN_MAX_PER_ACCOUNT)]
    # Failures from a browser that has signed in to this account before are
    # counted apart from everyone else's, so strangers cannot lock it out.
    if account is not None and device:
        buckets.append((f"{account['id']}\n{device}", "login-device", LOGIN_MAX_PER_ACCOUNT))
    else:
        buckets.append((username.lower(), "login-account", LOGIN_MAX_PER_ACCOUNT_TOTAL))
    # Counted only once the password matched, so strangers' failures never use them up. Keyed on
    # the account found (user names never contain ":"), so no spelling of a name has a budget of its own.
    sign_ins = [(network, "login-ok-ip", LOGIN_MAX_SIGN_INS_PER_IP),
                (f"id:{account['id']}" if account is not None else username.lower(), "login-ok-account",
                 LOGIN_MAX_SIGN_INS_PER_ACCOUNT)]
    limiter = HostingLimiter(_session())
    reservations = []
    try:
        with limiter.db.transaction():
            if any(limiter.exceeded(key, bucket, limit, LOGIN_WINDOW) for key, bucket, limit in sign_ins):
                raise ServiceError("hosting.login.too_many")
            for key, bucket, limit in buckets:
                reservation = limiter.reserve(key, bucket, limit, LOGIN_WINDOW)
                if reservation is None:
                    # Roll back reservations in all buckets if any one is full.
                    raise ServiceError("hosting.login.too_many")
                reservations.append(reservation)
    except ServiceError as error:
        return refuse(error.key, 429)
    if not accounts.verify_password(account, password):
        return refuse("hosting.login.invalid", 401)
    with limiter.db.transaction():
        for reservation in reservations:
            limiter.release(reservation)
        for key, bucket, _limit in sign_ins:
            limiter.record(key, bucket)
    if again:
        auth.revoke_current_session()  # replaced by the fresh sign-in (or left behind at the code step)
    # The suspension page shows the reason and end date: with two-step
    # verification on, only after the second factor (login_mfa checks it).
    if account.get("totp_enabled"):  # type: ignore[union-attr]
        session.clear()
        session[MFA_PENDING_KEY] = account["id"]  # type: ignore[index]
        session[MFA_STARTED_KEY] = time.time()
        session[MFA_VERSION_KEY] = int(account.get("session_version") or 0)  # type: ignore[union-attr]
        session[MFA_NEXT_KEY] = next_url
        session[MFA_KEEP_KEY] = keep_signed_in
        return redirect(url_for("auth.login_mfa"))
    if accounts.is_suspended(account):  # type: ignore[arg-type]
        session[auth.SUSPENDED_KEY] = account["id"]  # type: ignore[index]
        return redirect(url_for("auth.account_suspended"))
    return complete_login(account, next_url, "password", keep_signed_in=keep_signed_in)  # type: ignore[arg-type]


@bp.route("/login/mfa", methods=["GET", "POST"])
@auth.public
@auth.exempt(*auth.GATES)
@rate_limit(10)
def login_mfa():
    account = accounts.get(session.get(MFA_PENDING_KEY))
    if (not account or not account.get("totp_enabled") or account["deleted_at"]
            or time.time() - float(session.get(MFA_STARTED_KEY, 0)) > MFA_SECONDS
            or session.get(MFA_VERSION_KEY) != int(account.get("session_version") or 0)):
        session.pop(MFA_PENDING_KEY, None)
        flash(t("hosting.mfa.sign_in_again"), "info")
        return redirect(url_for("auth.login"))
    if request.method == "POST":
        reservations = reserve_code_attempt(account)
        if reservations is None:
            abort(429)
        method = mfa.verify_second_factor(account["id"], request.form.get("code", ""))
        if method:
            release_code_attempt(reservations)
            if accounts.is_suspended(account):
                session[auth.SUSPENDED_KEY] = account["id"]
                return redirect(url_for("auth.account_suspended"))
            return complete_login(account, session.get(MFA_NEXT_KEY), method,
                                  keep_signed_in=bool(session.get(MFA_KEEP_KEY)))
        flash(t("hosting.mfa.invalid_code"), "error")
    return render_template("hosting/auth/login_mfa.html")


@bp.post("/login/mfa/cancel")
@auth.public
@auth.exempt(*auth.GATES)
@rate_limit(30)
def cancel_login_mfa():
    """Leave the second step: the half-finished sign-in is forgotten, so this browser has to give the
    password again before any code is taken (a plain link back would keep the first step passed)."""
    for key in (MFA_PENDING_KEY, MFA_STARTED_KEY, MFA_VERSION_KEY, MFA_NEXT_KEY, MFA_KEEP_KEY):
        session.pop(key, None)
    return redirect(url_for("auth.login"))


def reserve_code_attempt(account: dict) -> list[int] | None:
    """Reserve one second-step attempt in every budget, or None (and nothing reserved) when one is spent.

    A browser that passed both steps for this account before (its device
    cookie, which turning two-step verification on or off retires) has
    budgets of its own, so someone holding the password cannot use up the
    owner's attempts; every other browser shares one. Above both, the
    account has a ceiling for all its browsers together.
    """
    device = auth.device_cookie_nonce(account)
    browser = f"{account['id']}\n{device}" if device else account["id"]
    budgets = ((browser, "mfa-login", MFA_LIMIT, MFA_WINDOW), (browser, "mfa-login-day", MFA_DAILY, 86400),
               (account["id"], "mfa-login-account", MFA_ACCOUNT_LIMIT, MFA_WINDOW),
               (account["id"], "mfa-login-account-day", MFA_ACCOUNT_DAILY, 86400))
    limiter = HostingLimiter(_session())
    reservations = []
    try:
        with limiter.db.transaction():
            for key, bucket, limit, window in budgets:
                reservation = limiter.reserve(key, bucket, limit, window)
                if reservation is None:
                    raise ServiceError("hosting.login.too_many")  # rolls back the other reservations
                reservations.append(reservation)
    except ServiceError:
        return None
    return reservations


def release_code_attempt(reservations: list[int]) -> None:
    """Give back a reserved attempt whose code was right: only wrong codes use up the budgets."""
    limiter = HostingLimiter(_session())
    with limiter.db.transaction():
        for reservation in reservations:
            limiter.release(reservation)


@bp.post("/logout")
@auth.public
@auth.exempt(*auth.GATES)
def logout():
    """Sign out of the portal and, through it, of every wiki and app the account signed in to (they end
    their sessions when they next fetch the portal's sign-outs, within a minute). An administrator acting
    as an account only stops acting."""
    account = auth.current_account()
    if account is not None and not auth.impersonating():
        from ..db import db

        with db.transaction():
            oauth.sign_out_everywhere(account["id"])
            auth.revoke_all(account["id"])
    auth.end_session()
    flash(t("hosting.auth.signed_out"), "info")
    return redirect(url_for("auth.login"))


@bp.post("/session/activity", endpoint="session_activity")
@auth.public
@auth.exempt(*auth.GATES)
def session_activity():
    """Typing, clicking or scrolling on an open page (bananawiki.js): keeps a session that is not kept signed
    in. The activity itself is recorded before the view (auth.load)."""
    if auth.current_account() is None:
        return auth.redirect_to_login()
    return "", 204


@bp.get("/session/idle", endpoint="session_idle")
@auth.public
@auth.exempt(*auth.GATES)
def session_idle():
    """Where an open page goes once nobody used it for HOSTING_IDLE_MINUTES (bananawiki.js): the session ends
    and the sign-in page replaces what was on the screen. A session another tab kept in use goes back."""
    next_url = safe_next(request.args.get("next")) or url_for("dashboard.dashboard")
    if auth.current_account() is not None:
        seconds = auth.idle_seconds()
        if not seconds or auth.idle_for(g.auth_session) < seconds - auth.IDLE_GRACE:
            return redirect(next_url)  # kept signed in, or used in another tab meanwhile
        auth.end_session()
    # The reason travels in the address, not as a flashed message: a request the old page still had under way
    # could answer with the cookie from before and take the message with it.
    return redirect(url_for("auth.login", next=next_url, idle=1))


# Sign-up


def _bootstrap_allowed() -> bool | None:
    """None: first signup is locked (no token configured); False: wrong token."""
    expected = current_app.config["HOSTING"].bootstrap_token
    if not expected:
        return None
    supplied = (request.values.get("bootstrap_token") or "").strip()
    return hmac.compare_digest(expected.encode(), supplied.encode())


@bp.route("/signup", methods=["GET", "POST"])
@auth.public
@auth.exempt(*auth.GATES)
@rate_limit(5)
def signup():
    # A wiki or an app asked for a new account (prompt=create): the request in next continues afterwards.
    next_url = safe_next("", request.values.get("next"))
    if auth.current_account():
        return redirect(next_url or url_for("dashboard.dashboard"))
    from ..db import db

    first = not db.scalar("SELECT 1 FROM accounts LIMIT 1")
    if first:
        allowed = _bootstrap_allowed()
        if allowed is None:
            return render_template("hosting/auth/bootstrap_locked.html"), 503
        if not allowed:
            abort(404)
    mode = "open" if first else settings.signup_mode()
    if mode == "closed" and next_url and request.method == "GET":
        # Sent to sign up from elsewhere: the sign-in form, with a line saying why there is no sign-up form.
        return _login_page(next_url=next_url, again=False, username="", signup_closed=True)
    approval = not first and settings.approval_required()
    context = {
        "next_url": next_url, "continuing": oauth.continuing_client(next_url),
        "first": first, "mode": mode, "approval": approval, "form_time": form_token(),
        "ask_email": settings.signup_email() != "off",
        "email_required": settings.signup_email() == "required",
        "use_case_required": approval and settings.flag("signup_use_case_required"),
        "bootstrap_token": request.values.get("bootstrap_token", "") if first else "", "form": request.form,
    }
    if request.method == "GET" or mode == "closed":
        return render_template("hosting/auth/signup.html", **context), 403 if mode == "closed" and request.method == "POST" else 200
    # Accounts created per client network and day (HOSTING_SIGNUPS_PER_IP_PER_DAY; an IPv6 /64 counts
    # once), on top of the per-minute limit: one client cannot mass-produce accounts to fill the platform.
    daily_signups = current_app.config["HOSTING"].signups_per_ip_per_day
    if not first and daily_signups and exceeded("signup-day", daily_signups, SIGNUP_DAY):
        flash(t("hosting.signup.too_many_today"), "error")
        return render_template("hosting/auth/signup.html", **context), 429
    try:
        if bot_blocked():
            raise ServiceError("hosting.form.rejected")
        if request.form.get("accept_terms") != "1":
            raise ServiceError("hosting.signup.terms_required")
        # A form that does not ask for an address cannot give one (an old page, or a crafted request).
        email = (request.form.get("email") or "") if context["ask_email"] else ""
        if context["email_required"] and not email.strip():
            raise ServiceError("hosting.accounts.email_required")
        use_case = (request.form.get("signup_use_case") or "").strip()
        if context["use_case_required"] and not 20 <= len(use_case) <= 2000:
            raise ServiceError("hosting.signup.use_case_length")
        accounts.check_new_password(request.form.get("password") or "", request.form.get("confirm_password") or "")
        account = accounts.signup(request.form.get("username") or "", request.form.get("password") or "",
                                  email=email, invite_code=request.form.get("invite_code") or "", use_case=use_case,
                                  bootstrap_allowed=first)
    except ServiceError as error:
        flash_error(error)
        return render_template("hosting/auth/signup.html", **context), 400
    if daily_signups:
        record("signup-day")
    auth.start_session(account, "signup")
    if account["email"] and notifications.verification_required():
        ok, key = notifications.send_verification(account, ignore_cooldown=True)
        flash(t(key), "success" if ok else "error")
    if first:
        flash(t("hosting.signup.first_admin"), "success")
    elif account["approval_status"] == "pending":
        flash(t("hosting.signup.pending"), "success")
    else:
        flash(t("hosting.signup.created"), "success")
    gate = auth.pending_gate(account, None)
    if gate:
        # Its pages offer the way back to the wiki or app the sign-up came from.
        oauth.remember_signup_return(next_url)
        return redirect(url_for(gate, next=next_url or None) if gate == "account.contact_email" else url_for(gate))
    return redirect(next_url or url_for("dashboard.dashboard"))


# Recovery


def _ipv6_site() -> str | None:
    """The client's IPv6 /48 (one site's allocation, 65,536 /64 networks), None for IPv4 clients."""
    try:
        parsed = ipaddress.ip_address(client_ip())
    except ValueError:
        return None
    if not isinstance(parsed, ipaddress.IPv6Address) or parsed.ipv4_mapped is not None:
        return None
    return str(ipaddress.IPv6Network((parsed.packed[:6] + bytes(10), 48)))


def _recovery_allowed(kind: str) -> bool:
    """Count a recovery request of this client network for the day; False (and say why) when refused.

    Every request counts, whether or not an account matches, and a spent
    recovery share is told to everyone alike, so the answer reveals nothing
    about accounts (see :mod:`bananawiki.hosting.email` for the budgets).
    """
    contact = current_app.config["HOSTING"].contact_email
    if notifications.configured() and settings.email_paused():
        flash(t("hosting.recovery.email_paused", contact=contact), "error")
        return False
    if notifications.configured() and hosting_email.recovery_paused(current_app.config["HOSTING"].email, kind):
        flash(t("hosting.recovery.paused", contact=contact), "error")
        return False
    site = _ipv6_site()
    if hit("recovery-day", RECOVERY_REQUESTS_PER_NETWORK, RECOVERY_DAY) and (
            site is None or hit("recovery-day-site", RECOVERY_REQUESTS_PER_IPV6_SITE, RECOVERY_DAY, key=site)):
        return True
    flash(t("hosting.recovery.too_many_today", contact=contact), "error")
    return False


@bp.route("/forgot-username", methods=["GET", "POST"])
@auth.public
@auth.exempt(*auth.GATES)
@rate_limit(5)
def forgot_username():
    signed_in = _redirect_if_signed_in()
    if signed_in:
        return signed_in
    if request.method == "POST":
        if not _recovery_allowed("username"):
            return render_template("hosting/auth/forgot_username.html"), 429
        address = (request.form.get("email") or "").strip().lower()
        if not accounts.EMAIL.match(address):
            flash(t("hosting.accounts.invalid_email"), "error")
        else:
            # Several accounts may use one address: one message names them all (only confirmed ones).
            holders = [row for row in accounts.all_by_email(address) if row.get("email_verified_at")]
            if holders and notifications.configured():
                notifications.send(holders[0]["email"], "username",
                                   username=holders[0]["username"] if len(holders) == 1 else "",
                                   detail_value=", ".join(row["username"] for row in holders))
            flash(t("hosting.forgot_username.sent"), "info")
    return render_template("hosting/auth/forgot_username.html")


@bp.route("/forgot-password", methods=["GET", "POST"])
@auth.public
@auth.exempt(*auth.GATES)
@rate_limit(5)
def forgot_password():
    signed_in = _redirect_if_signed_in()
    if signed_in:
        return signed_in
    if request.method == "POST":
        from .. import urls

        if not _recovery_allowed("reset"):
            return render_template("hosting/auth/forgot_password.html"), 429
        account = accounts.by_username((request.form.get("username") or "").strip())
        address = (request.form.get("email") or "").strip().lower()
        if (account and not account["deleted_at"] and (account.get("email") or "").lower() == address
                and account.get("email_verified_at") and notifications.configured()):
            token = accounts.issue_password_reset(account)
            notifications.send(account["email"], "reset", username=account["username"],
                               action_url=urls.external_url("auth.reset_password", token=token))
        flash(t("hosting.forgot_password.sent"), "info")
    return render_template("hosting/auth/forgot_password.html")


@bp.route("/reset-password", methods=["GET", "POST"])
@auth.public
@auth.exempt(*auth.GATES)
@rate_limit(5)
def reset_password():
    signed_in = _redirect_if_signed_in()
    if signed_in:
        return signed_in
    token = (request.values.get("token") or "").strip()
    if not token:
        flash(t("hosting.reset_password.invalid"), "error")
        return redirect(url_for("auth.login"))
    if request.method == "POST":
        try:
            accounts.check_new_password(request.form.get("new_password") or "",
                                        request.form.get("confirm_new_password") or "")
            done = accounts.consume_password_reset(token, request.form.get("new_password") or "")
        except ServiceError as error:
            flash_error(error)
            return render_template("hosting/auth/reset_password.html", token=token), 400
        if done:
            flash(t("hosting.reset_password.done"), "success")
            return redirect(url_for("auth.login"))
        flash(t("hosting.reset_password.invalid"), "error")
        return redirect(url_for("auth.forgot_password"))
    return render_template("hosting/auth/reset_password.html", token=token)


@bp.get("/verify-email")
@auth.public
@auth.exempt(*auth.GATES)
@rate_limit(20)
def verify_email():
    account = accounts.verify_email_token((request.args.get("token") or "").strip())
    if account is None:
        flash(t("hosting.verify.invalid_link"), "error")
        return redirect(url_for("account.verify_email_pending") if auth.current_account() else url_for("auth.login"))
    flash(t("hosting.verify.done"), "success")
    current = auth.current_account()
    if current and current["id"] == account["id"]:
        # A new account from a wiki's or an app's sign-up continues there, if nothing else waits.
        resume = oauth.resume_signup() if not auth.pending_gate(account, None) else None
        return redirect(resume or url_for("dashboard.dashboard"))
    return redirect(url_for("auth.login"))


# Account states


@bp.get("/activation-pending")
@auth.exempt(*auth.GATES)
def activation_pending():
    account = auth.current_account()
    if account["approval_status"] == "approved":  # type: ignore[index]
        return redirect(url_for("dashboard.dashboard"))
    if account["approval_status"] == "denied":  # type: ignore[index]
        return redirect(url_for("auth.activation_denied"))
    return render_template("hosting/auth/activation_pending.html")


@bp.get("/activation-denied")
@auth.exempt(*auth.GATES)
def activation_denied():
    account = auth.current_account()
    if account["approval_status"] != "denied":  # type: ignore[index]
        return redirect(url_for("dashboard.dashboard"))
    return render_template("hosting/auth/activation_denied.html",
                           remaining=accounts.denied_remaining(account))  # type: ignore[arg-type]


@bp.get("/pending-deletion")
@auth.exempt(*auth.GATES)
def pending_deletion():
    account = auth.current_account()
    if not account.get("pending_deletion"):  # type: ignore[union-attr]
        return redirect(url_for("dashboard.dashboard"))
    return render_template("hosting/auth/pending_deletion.html", remaining=accounts.deletion_remaining(account),  # type: ignore[arg-type]
                           reason=account.get("pending_deletion_reason") or "")  # type: ignore[union-attr]


@bp.get("/account-suspended")
@auth.public
@auth.exempt(*auth.GATES)
def account_suspended():
    account = accounts.get(session.get(auth.SUSPENDED_KEY))
    if account is None or not accounts.is_suspended(account):
        session.pop(auth.SUSPENDED_KEY, None)
        return redirect(url_for("auth.login"))
    return render_template(
        "hosting/auth/account_suspended.html",
        reason=account["suspend_reason"] if account["suspend_reason_visible"] else "",
        until=account["suspended_until"] if account["suspend_time_visible"] else None,
        permanent=not account["suspended_until"],
    ), 403
