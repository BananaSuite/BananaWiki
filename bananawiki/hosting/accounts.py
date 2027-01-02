"""Hosting accounts: sign-up, credentials, email, approval, suspension, deletion.

Formats are those of 1.4: 12-character ids, Werkzeug password hashes,
SHA-256 digests of email-verification and password-reset tokens, and the
``session_version`` counter whose increment ends every login session.
"""

from __future__ import annotations

import re
import secrets
import sqlite3
import string
from datetime import timedelta
from typing import Any

from flask import current_app

from ..core import passwords
from ..core.crypto import sha256_hex
from ..core.timeutil import is_past, now_sql, parse, recent, sql_in, utcnow
from . import api_tokens, attention, events, flags, invites, settings, signouts
from .db import db
from .errors import ServiceError

USERNAME = re.compile(r"^[a-zA-Z0-9_-]{3,30}$")
EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
PASSWORD_MAX_LENGTH = 1000
# Addresses an account takes within CLAIM_WINDOW_DAYS (signing up counts) that each hold the new
# address for a verification link's lifetime; later ones count from the first (see email_claim).
CLAIM_WINDOW_DAYS = 30
FRESH_CLAIMS = 3
REASON_MAX_LENGTH = 500
DECISION_MAX_LENGTH = 1000
MAX_SCHEDULE_SECONDS = 10 * 365 * 86400
_ID_ALPHABET = string.ascii_lowercase + string.digits


# Lookups


def get(account_id: str | None) -> dict[str, Any] | None:
    if not account_id:
        return None
    return db.one("SELECT * FROM accounts WHERE id = ?", (str(account_id),))


def by_username(username: str) -> dict[str, Any] | None:
    if not username:
        return None
    return db.one("SELECT * FROM accounts WHERE username = ? COLLATE NOCASE", (username.strip(),))


def active_by_username(username: str) -> dict[str, Any] | None:
    account = by_username(username)
    return account if account and not account["deleted_at"] else None


def by_email(address: str) -> dict[str, Any] | None:
    """The oldest active account using *address* (several may, see :func:`.settings.email_shared`)."""
    found = all_by_email(address, limit=1)
    return found[0] if found else None


def all_by_email(address: str, *, limit: int = 50) -> list[dict[str, Any]]:
    """The active accounts using *address*, oldest first."""
    address = (address or "").strip().lower()
    if not address:
        return []
    return db.all("SELECT * FROM accounts WHERE email = ? COLLATE NOCASE AND deleted_at IS NULL "
                  "ORDER BY created_at, rowid LIMIT ?", (address, limit))


def shared_addresses() -> int:
    """How many addresses more than one active account uses (shown while that is no longer allowed)."""
    return int(db.scalar("SELECT COUNT(*) FROM (SELECT 1 FROM accounts WHERE email <> '' AND deleted_at IS NULL "
                         "GROUP BY email COLLATE NOCASE HAVING COUNT(*) > 1)", default=0))


def address_required(account: dict[str, Any]) -> bool:
    """Whether *account* must keep an address: the account page refuses to clear it.

    Always when every account must have one; when only the sign-up form
    requires one, an account that has an address keeps one (it could
    otherwise sign up with one and drop it at once).
    """
    if settings.existing_email() == "required":
        return True
    return settings.signup_email() == "required" and bool(account.get("email"))


def all_accounts() -> list[dict[str, Any]]:
    return db.all("SELECT * FROM accounts ORDER BY created_at DESC")


def pending() -> list[dict[str, Any]]:
    return db.all("SELECT * FROM accounts WHERE approval_status = 'pending' AND deleted_at IS NULL "
                  "ORDER BY created_at DESC")


def count_active_admins(exclude: str | None = None) -> int:
    return int(db.scalar(
        "SELECT COUNT(*) FROM accounts WHERE is_admin = 1 AND suspended = 0 AND deleted_at IS NULL AND id != ?",
        (exclude or "",), default=0,
    ))


def set_attention_emails(account_id: str, enabled: bool) -> None:
    db.execute("UPDATE accounts SET attention_emails = ? WHERE id = ?", (1 if enabled else 0, account_id))


def set_language(account_id: str, language: str) -> None:
    """Remember the interface language, so emails sent later speak it too."""
    db.execute("UPDATE accounts SET language = ? WHERE id = ? AND language != ?", (language, account_id, language))


# Validation and passwords


def check_username(username: str) -> str:
    username = (username or "").strip()
    if not USERNAME.match(username):
        raise ServiceError("hosting.accounts.invalid_username")
    return username


def check_email(address: str, *, required: bool = False, exclude_id: str | None = None) -> str:
    """Validate *address* for an account (*exclude_id*, None for a new one).

    Unless several accounts may share an address (:func:`.settings.email_shared`),
    one another active account uses is refused. While email verification is
    enforced, an address another account no longer holds unverified
    (:func:`claim_is_stale`, roughly a verification link's lifetime) is
    released to the new claimant (see :func:`release_stale_claim`): nobody
    can reserve someone else's address just by typing it, nor by typing it
    again and again (:func:`email_claim`).

    An account keeping the address it already has is never refused, so
    accounts that came to share one while that was allowed can still change
    everything else. Callers check and write in one transaction
    (``db.transaction()`` takes the write lock first), so two accounts can
    never take the same address at once.
    """
    address = (address or "").strip().lower()
    if not address:
        if required:
            raise ServiceError("hosting.accounts.email_required")
        return ""
    if len(address) > 254 or not EMAIL.match(address):
        raise ServiceError("hosting.accounts.invalid_email")
    if settings.email_shared():
        return address
    if exclude_id and address == (db.scalar("SELECT email FROM accounts WHERE id = ?", (exclude_id,),
                                            default="") or "").lower():
        return address
    for holder in all_by_email(address):
        if holder["id"] != exclude_id and not release_stale_claim(holder):
            raise ServiceError("hosting.accounts.email_taken")
    return address


def claim_is_stale(account: dict[str, Any]) -> bool:
    """The account's address is unverified and no longer held for it (see :func:`email_claim`).

    An address is held for a verification link's lifetime from when it was
    claimed. A link sent later (the first one never arrived, say) keeps it
    while that link is live, but never past twice that lifetime from the
    claim: a new link a day cannot hold an address forever.
    """
    if account.get("email_verified_at") or not account.get("email"):
        return False
    claimed = parse(account.get("email_claimed_at"))
    if claimed is None:
        return True
    ttl = timedelta(seconds=current_app.config["HOSTING"].email.token_ttl_seconds)
    held_until = claimed + ttl
    sent, expires = parse(account.get("email_verification_sent_at")), parse(account.get("email_verification_expires_at"))
    if account.get("email_verification_token_hash") and sent is not None and expires is not None and sent >= claimed:
        held_until = max(held_until, min(expires, claimed + 2 * ttl))
    return utcnow() > held_until


def email_claim(account: dict[str, Any] | None, *, by_admin: bool = False) -> dict[str, Any]:
    """Column values for an address *account* takes now (None: a new account signing up).

    The address is held from now (:func:`claim_is_stale`) for the first
    ``FRESH_CLAIMS`` addresses of a ``CLAIM_WINDOW_DAYS`` series (signing up,
    correcting a typo at once, moving later in the month); later changes in
    the series count from its first change, so changing an address away and
    back again does not hold it any longer. Confirming an address does not
    end the series: otherwise confirming one of one's own between two
    changes would hold someone else's address afresh every time. An
    administrator's change always holds the address from now and leaves the
    series alone.
    """
    now = now_sql()
    if by_admin:
        return {"email_claimed_at": now}
    since = parse(account.get("email_claims_since")) if account else None
    if since is None or utcnow() - since > timedelta(days=CLAIM_WINDOW_DAYS):
        return {"email_claimed_at": now, "email_claims_since": now, "email_claims": 1}
    claims = int(account.get("email_claims") or 0) + 1  # type: ignore[union-attr]
    return {"email_claimed_at": now if claims <= FRESH_CLAIMS else account["email_claims_since"],  # type: ignore[index]
            "email_claims": claims}


def release_stale_claim(account: dict[str, Any]) -> bool:
    """Take a stale, unverified address away from *account*; True when it was released.

    Only while verification is enforced: where confirming is optional, an
    account may leave its address unconfirmed for good, and keeps it.
    """
    from . import notifications

    if not notifications.verification_required() or not claim_is_stale(account):
        return False
    released = db.execute(
        "UPDATE accounts SET email = '', email_claimed_at = NULL, email_verified_at = NULL, "
        "email_verification_token_hash = '', email_verification_sent_at = NULL, "
        "email_verification_expires_at = NULL, password_reset_token_hash = '', password_reset_sent_at = NULL, "
        "password_reset_expires_at = NULL WHERE id = ? AND email = ? AND email_verified_at IS NULL",
        (account["id"], account["email"]),
    ).rowcount
    if released:
        events.record("account", account["id"], "email.released", None, "unverified address claimed by another account")
    return bool(released)


def check_new_password(password: str, confirm: str | None = None) -> str:
    if len(password or "") < passwords.MIN_LENGTH:
        raise ServiceError("hosting.accounts.password_too_short")
    if len(password) > PASSWORD_MAX_LENGTH:
        raise ServiceError("hosting.accounts.password_too_long", max=PASSWORD_MAX_LENGTH)
    if not (re.search(r"[A-Za-z]", password) and re.search(r"\d", password)):
        raise ServiceError("hosting.accounts.password_weak")
    if confirm is not None and password != confirm:
        raise ServiceError("hosting.accounts.password_mismatch")
    return password


def hash_password(password: str) -> str:
    return passwords.hash_password(password, current_app.config["HOSTING"].password_hash_method)


def verify_password(account: dict[str, Any] | None, password: str) -> bool:
    """Constant-effort password check (burns time for unknown accounts)."""
    if not account or len(password or "") > PASSWORD_MAX_LENGTH or account.get("deleted_at"):
        passwords.burn_time(password or "")
        return False
    return passwords.verify_password(account["password"], password)


def _new_id() -> str:
    while True:
        candidate = "".join(secrets.choice(_ID_ALPHABET) for _ in range(12))
        if not db.scalar("SELECT 1 FROM accounts WHERE id = ?", (candidate,)):
            return candidate


# Creation


def create(username: str, password: str, *, is_admin: bool = False, email: str = "") -> dict[str, Any]:
    """Create an approved account directly (administrators, operator tools)."""
    username = check_username(username)
    check_new_password(password)
    password_hash = hash_password(password)
    with db.transaction():
        if by_username(username):
            raise ServiceError("hosting.accounts.username_taken")
        email = check_email(email)
        account_id = _new_id()
        try:
            db.insert("accounts", {"id": account_id, "username": username, "password": password_hash,
                                   "is_admin": 1 if is_admin else 0, "created_at": now_sql(), "email": email,
                                   **(email_claim(None, by_admin=True) if email else {})})
        except sqlite3.IntegrityError as error:
            raise ServiceError("hosting.accounts.username_taken") from error
    return get(account_id)  # type: ignore[return-value]


def signup(username: str, password: str, *, email: str = "", invite_code: str = "", use_case: str = "",
           bootstrap_allowed: bool = False) -> dict[str, Any]:
    """Create an account through the public form under the current sign-up policy.

    The first account on an empty platform becomes the administrator and
    requires the installation token (checked by the caller). Afterwards
    ``closed`` refuses, ``invite`` redeems a code in the same transaction and
    ``approval`` (or ``hosting_activation_required``) leaves the account
    pending.
    """
    username = check_username(username)
    check_new_password(password)
    password_hash = hash_password(password)
    with db.transaction():
        first = not db.scalar("SELECT 1 FROM accounts LIMIT 1")
        mode = "open" if first else settings.signup_mode()
        if first and not bootstrap_allowed:
            raise ServiceError("hosting.signup.bootstrap_required")
        if mode == "closed":
            raise ServiceError("hosting.signup.closed")
        if by_username(username):
            raise ServiceError("hosting.accounts.username_taken")
        email = check_email(email)
        is_pending = not first and settings.approval_required()
        account_id = _new_id()
        try:
            db.insert("accounts", {
                "id": account_id, "username": username, "password": password_hash, "is_admin": 1 if first else 0,
                "created_at": now_sql(), "email": email, **(email_claim(None) if email else {}),
                "terms_accepted_at": now_sql(),
                "terms_version": terms_version(), "signup_use_case": use_case[:2000],
                "approval_status": "pending" if is_pending else "approved",
            })
        except sqlite3.IntegrityError as error:
            raise ServiceError("hosting.accounts.username_taken") from error
        if mode == "invite":
            invites.redeem(invite_code, account_id)
        if is_pending:
            attention.created("accounts.pending", account_id)
    return get(account_id)  # type: ignore[return-value]


# Terms of service


def terms_version() -> str:
    """The version of the terms the operator publishes, which accepting them records (``HOSTING_TERMS_VERSION``).

    "" when the operator names none: then only the date of the acceptance is recorded.
    """
    return current_app.config["HOSTING"].terms_version


def required_terms_version() -> str:
    """The version every account must have accepted (``HOSTING_TERMS_REQUIRED_VERSION``), or "" for none.

    The configuration refuses one later than :func:`terms_version`, which
    nobody could ever accept.
    """
    return current_app.config["HOSTING"].terms_required_version


def terms_outdated(account: dict[str, Any]) -> bool:
    """Whether *account* must accept the current terms before using the portal, the API or wiki sign-in."""
    required = required_terms_version()
    return bool(required) and (account.get("terms_version") or "") < required


def accept_terms(account: dict[str, Any]) -> None:
    """Record that *account* accepted the current terms (:func:`terms_version`), in the moderation log too.

    ``terms_accepted_at`` moves to now only for an account that accepted terms
    on the sign-up form: one an administrator created keeps none, because
    that column is what marks an account from the sign-up form (see
    :func:`.instances.on_probation`); the date of its acceptance is the
    moderation-log entry.
    """
    version = terms_version()
    with db.transaction():
        db.execute("UPDATE accounts SET terms_version = ?, terms_accepted_at = CASE WHEN terms_accepted_at "
                   "IS NULL THEN NULL ELSE ? END WHERE id = ?", (version, now_sql(), account["id"]))
        events.record("account", account["id"], "account.terms_accepted", account["id"], version)


# Identity and credentials


# A reset link sent to the old address must not start working again once a new one is verified.
_RESET_CLEARED = {"password_reset_token_hash": "", "password_reset_sent_at": None, "password_reset_expires_at": None}


def update_identity(account: dict[str, Any], *, username: str, email: str, email_required: bool,
                    by_admin: bool = False) -> bool:
    """Change username/email; returns True when the email changed (verification restarts)."""
    username = check_username(username)
    with db.transaction():
        other = by_username(username)
        if other and other["id"] != account["id"]:
            raise ServiceError("hosting.accounts.username_taken")
        email = check_email(email, required=email_required, exclude_id=account["id"])
        changed_email = email != (account.get("email") or "")
        values: dict[str, Any] = {"username": username, "email": email, "email_prompt_dismissed": 1}
        if changed_email:
            values.update(email_verified_at=None, email_verification_token_hash="", email_verification_sent_at=None,
                          email_verification_expires_at=None, **_RESET_CLEARED,
                          **(email_claim(account, by_admin=by_admin) if email else {"email_claimed_at": None}))
        try:
            db.update("accounts", values, "id = ?", (account["id"],))
        except sqlite3.IntegrityError as error:
            raise ServiceError("hosting.accounts.username_taken") from error
    return changed_email


def set_contact_email(account: dict[str, Any], address: str) -> None:
    with db.transaction():
        address = check_email(address, required=True, exclude_id=account["id"])
        db.update("accounts", {"email": address, "email_prompt_dismissed": 1, "email_verified_at": None,
                               "email_verification_token_hash": "", **email_claim(account), **_RESET_CLEARED},
                  "id = ?", (account["id"],))


def dismiss_email_prompt(account_id: str) -> None:
    """The account was asked for an address it may leave out, and chose to: it is not asked again."""
    db.execute("UPDATE accounts SET email_prompt_dismissed = 1 WHERE id = ?", (account_id,))


def email_removable() -> bool:
    """Whether an administrator may take an account's address away: not while the platform requires an
    address of every account (Settings → Email → existing accounts: ``required``)."""
    return settings.existing_email() != "required"


def remove_email(account: dict[str, Any], *, actor_id: str | None) -> str:
    """An administrator removes *account*'s address; returns the address it had.

    The account keeps signing in with its password, has no address (no reset
    link or notice can reach it) and is not asked for one again, for as long
    as the platform does not require one. Refused while it does, and for an
    account without an address.
    """
    if not email_removable():
        raise ServiceError("hosting.accounts.email_required_by_policy")
    address = account.get("email") or ""
    if not address:
        raise ServiceError("hosting.accounts.no_email")
    with db.transaction():
        db.update("accounts", {"email": "", "email_prompt_dismissed": 1, "email_claimed_at": None,
                               "email_verified_at": None, "email_verification_token_hash": "",
                               "email_verification_sent_at": None, "email_verification_expires_at": None,
                               **_RESET_CLEARED}, "id = ? AND email = ?", (account["id"], address))
        events.record("account", account["id"], "email.removed", actor_id, "address removed by an administrator")
    return address


def set_password(account_id: str, password: str, *, actor_id: str | None, reason: str,
                 keep_session_id: str | None = None) -> int:
    """Replace the password and end sessions, API/OAuth tokens and grants and any pending reset link, on
    the portal and on the wikis the account signed in to. Returns the session version.

    *keep_session_id*: the session that changed its own password stays (the
    caller moves it to the new version with :func:`.auth.keep_current_session`).
    """
    from . import oauth

    password_hash = hash_password(password)
    with db.transaction():
        # A reset link sent before stops working too, like every other credential.
        db.execute("UPDATE accounts SET password = ?, session_version = session_version + 1, "
                   "password_reset_token_hash = '', password_reset_sent_at = NULL, password_reset_expires_at = NULL "
                   "WHERE id = ?", (password_hash, account_id))
        db.execute("UPDATE hosting_account_sessions SET revoked_at = ? WHERE account_id = ? AND revoked_at IS NULL "
                   "AND id != ?", (now_sql(), account_id, keep_session_id or ""))
        api_tokens.revoke_all(account_id, actor_id, reason)
        signouts.queue(account_id, "password_changed")
        oauth.revoke_account_credentials(account_id)
        return int(db.scalar("SELECT session_version FROM accounts WHERE id = ?", (account_id,), default=0))


def bump_session_version(account_id: str) -> int:
    db.execute("UPDATE accounts SET session_version = session_version + 1 WHERE id = ?", (account_id,))
    return int(db.scalar("SELECT session_version FROM accounts WHERE id = ?", (account_id,), default=0))


def set_theme(account_id: str, mode: str) -> None:
    db.execute("UPDATE accounts SET theme_mode = ? WHERE id = ?",
               (mode if mode in ("dark", "light") else "default", account_id))


def set_admin(account_id: str, is_admin: bool) -> None:
    db.execute("UPDATE accounts SET is_admin = ? WHERE id = ?", (1 if is_admin else 0, account_id))


# Email tokens


def cooldown_remaining(account: dict[str, Any]) -> int:
    sent, cooldown = parse(account.get("email_verification_sent_at")), settings.verification_cooldown()
    if sent is None or not recent(sent, cooldown):
        return 0
    return min(cooldown, int(cooldown - (utcnow() - sent).total_seconds()))


def confirmation_state(account: dict[str, Any]) -> str:
    """Where the account is with confirming its address: ``none`` (it has no address), ``confirmed``, ``sent`` (a
    link that still works is on its way), ``expired`` (the last link ran out unused) or ``unsent``."""
    if not account.get("email"):
        return "none"
    if account.get("email_verified_at"):
        return "confirmed"
    if not account.get("email_verification_token_hash"):
        return "unsent"
    expires = parse(account.get("email_verification_expires_at"))
    return "sent" if expires is not None and expires >= utcnow() else "expired"


def issue_verification(account: dict[str, Any]) -> str:
    """Store a new verification token for the account's email and return it ("" when the address changed).

    The token is stored only while the account still has the address it
    will be mailed to: a resend that overlaps an address change must not
    mail a link that confirms the new address to the old one.
    """
    raw = secrets.token_urlsafe(32)
    ttl = current_app.config["HOSTING"].email.token_ttl_seconds
    changed = db.execute(
        "UPDATE accounts SET email_verification_token_hash = ?, email_verification_sent_at = ?, "
        "email_verification_expires_at = ?, email_verified_at = NULL WHERE id = ? AND email = ?",
        (sha256_hex(raw), now_sql(), sql_in(seconds=ttl), account["id"], account.get("email") or ""),
    ).rowcount
    return raw if changed == 1 else ""


def clear_verification(account_id: str) -> None:
    db.update("accounts", {"email_verification_token_hash": "", "email_verification_sent_at": None,
                           "email_verification_expires_at": None}, "id = ?", (account_id,))


def mark_verified(account_id: str) -> None:
    """The address is confirmed: it is never released again. The series of changes goes on (:func:`email_claim`)."""
    db.update("accounts", {"email_verified_at": now_sql(), "email_verification_token_hash": "",
                           "email_verification_expires_at": None}, "id = ?", (account_id,))


def verify_email_token(raw: str) -> dict[str, Any] | None:
    """Consume a verification token; returns the verified account or None."""
    if not raw or len(raw) > 256:
        return None
    with db.transaction():
        row = db.one(
            "SELECT id FROM accounts WHERE email_verification_token_hash = ? AND email != '' "
            "AND email_verification_expires_at >= ? AND deleted_at IS NULL", (sha256_hex(raw), now_sql()),
        )
        if row is None:
            return None
        mark_verified(row["id"])
    return get(row["id"])


def issue_password_reset(account: dict[str, Any]) -> str:
    raw = secrets.token_urlsafe(32)
    db.update("accounts", {"password_reset_token_hash": sha256_hex(raw), "password_reset_sent_at": now_sql(),
                           "password_reset_expires_at": sql_in(hours=1)}, "id = ?", (account["id"],))
    return raw


def consume_password_reset(raw: str, password: str) -> bool:
    """Set a new password from a reset link (single use, verified email only)."""
    check_new_password(password)
    if not raw or len(raw) > 256:
        return False
    digest = sha256_hex(raw)
    row = db.one(
        "SELECT id FROM accounts WHERE password_reset_token_hash = ? AND password_reset_expires_at >= ? "
        "AND email_verified_at IS NOT NULL AND deleted_at IS NULL", (digest, now_sql()),
    )
    if row is None:
        return False
    with db.transaction():
        cleared = db.execute(
            "UPDATE accounts SET password_reset_token_hash = '', password_reset_sent_at = NULL, "
            "password_reset_expires_at = NULL WHERE id = ? AND password_reset_token_hash = ?", (row["id"], digest),
        ).rowcount
        if cleared != 1:
            return False
        set_password(row["id"], password, actor_id=row["id"], reason="Password reset by email")
    return True


# Email flag


def flag_email(account: dict[str, Any], *, reason: str, reason_visible: bool, replacement: str = "",
               actor_id: str) -> None:
    """Ask the user for a new address, or (with *replacement*) set one for them."""
    if replacement:
        with db.transaction():
            replacement = check_email(replacement, required=True, exclude_id=account["id"])
            db.update("accounts", {"email": replacement, "email_verified_at": None,
                                   "email_verification_token_hash": "", **email_claim(account, by_admin=True),
                                   "email_flagged_invalid": 0, "email_flag_reason": "", "email_flagged_previous": "",
                                   "email_flag_reason_visible": 0, **_RESET_CLEARED}, "id = ?", (account["id"],))
            events.record("account", account["id"], "email.replaced", actor_id)
        return
    db.update("accounts", {"email_flagged_invalid": 1, "email_flag_reason": reason[:REASON_MAX_LENGTH],
                           "email_flag_reason_visible": 1 if reason_visible and reason else 0,
                           "email_flagged_previous": (account.get("email") or "").lower(), "email": "",
                           "email_verified_at": None, "email_verification_token_hash": "", **_RESET_CLEARED},
              "id = ?", (account["id"],))
    events.record("account", account["id"], "email.flagged", actor_id, reason)


def clear_email_flag(account_id: str) -> None:
    db.update("accounts", {"email_flagged_invalid": 0, "email_flag_reason": "", "email_flagged_previous": "",
                           "email_flag_reason_visible": 0}, "id = ?", (account_id,))


def replace_flagged_email(account: dict[str, Any], address: str) -> None:
    with db.transaction():
        address = check_email(address, required=True, exclude_id=account["id"])
        if settings.flag("email_flag_block_reentry") and address == (account.get("email_flagged_previous") or ""):
            raise ServiceError("hosting.email_flagged.same_address")
        db.update("accounts", {"email": address, "email_verified_at": None, **email_claim(account),
                               **_RESET_CLEARED}, "id = ?", (account["id"],))
        clear_email_flag(account["id"])


# Approval


def _decision(reason: str) -> str:
    reason = (reason or "").strip()
    if len(reason) > DECISION_MAX_LENGTH:
        raise ServiceError("hosting.accounts.decision_too_long", max=DECISION_MAX_LENGTH)
    return reason


def approve(account_id: str, admin_id: str, reason: str = "") -> bool:
    reason = _decision(reason)
    with db.transaction():
        changed = db.execute(
            "UPDATE accounts SET approval_status = 'approved', approved_by = ?, denied_by = NULL, denied_at = NULL, "
            "denied_notified = 0, approved_denied_at = ?, decision_reason = ?, pending_deletion = 0, "
            "pending_deletion_at = NULL, pending_deletion_reason = '' "
            "WHERE id = ? AND approval_status IN ('pending', 'denied') AND deleted_at IS NULL",
            (admin_id, now_sql(), reason, account_id),
        ).rowcount
        if changed:
            events.record("account", account_id, "account.approved", admin_id, reason)
            attention.decided(account_id, "accounts.pending", "approved", email=False)
    return bool(changed)


def deny(account_id: str, admin_id: str, reason: str = "") -> bool:
    reason = _decision(reason)
    with db.transaction():
        changed = db.execute(
            "UPDATE accounts SET approval_status = 'denied', denied_by = ?, approved_by = NULL, denied_at = ?, "
            "approved_denied_at = ?, denied_notified = 0, decision_reason = ? "
            "WHERE id = ? AND approval_status = 'pending' AND deleted_at IS NULL",
            (admin_id, now_sql(), now_sql(), reason, account_id),
        ).rowcount
        if changed:
            events.record("account", account_id, "account.denied", admin_id, reason)
            attention.decided(account_id, "accounts.pending", "denied", email=False)
    return bool(changed)


def approve_all_pending(admin_id: str) -> int:
    with db.transaction():
        ids = db.column("SELECT id FROM accounts WHERE approval_status = 'pending' AND deleted_at IS NULL")
        for account_id in ids:
            db.execute(
                "UPDATE accounts SET approval_status = 'approved', approved_by = ?, approved_denied_at = ?, "
                "decision_reason = '' WHERE id = ?", (admin_id, now_sql(), account_id),
            )
            events.record("account", account_id, "account.approved", admin_id, "Approval requirement removed.")
    return len(ids)


# Suspension


def _publish_routes() -> None:
    """Publish the wikis' routing table again after a change to whether this account's wikis are served.

    :func:`.domains.may_serve` refuses the wikis of a suspended account or one
    scheduled for deletion, but Caddy keeps the table it was given: without
    this it would go on routing them until the next maintenance pass.
    """
    from . import instances

    instances.sync_routes()


def is_suspended(account: dict[str, Any]) -> bool:
    """True while suspended; a timed suspension that has run out is lifted here."""
    if not account.get("suspended"):
        return False
    until = account.get("suspended_until")
    if until and is_past(until) and not account.get("deleted_at"):
        unsuspend(account["id"], actor_id=None, automatic=True)
        account["suspended"] = 0
        return False
    return True


def suspend(account_id: str, *, until: str | None, reason: str, reason_visible: bool, time_visible: bool,
            actor_id: str, duration_label: str) -> None:
    reason = (reason or "").strip()[:REASON_MAX_LENGTH]
    with db.transaction():
        db.update("accounts", {
            "suspended": 1, "suspended_at": now_sql(), "suspend_reason": reason, "suspended_until": until,
            "suspend_reason_visible": 1 if reason_visible and reason else 0,
            "suspend_time_visible": 1 if time_visible and until else 0,
        }, "id = ?", (account_id,))
        db.execute("UPDATE hosting_account_sessions SET revoked_at = ? WHERE account_id = ? AND revoked_at IS NULL",
                   (now_sql(), account_id))
        signouts.queue(account_id, "suspended")
        cancel_transfers(account_id)
        _audit(account_id, "suspend", actor_id, reason or None, reason_visible and bool(reason),
               time_visible and bool(until), duration_label, until)
    _publish_routes()


def unsuspend(account_id: str, *, actor_id: str | None, automatic: bool = False) -> None:
    """Lift a suspension. The wikis are routed again at once, except when a timed suspension runs out
    (maintenance publishes the routes after lifting those, and :func:`is_suspended` may run anywhere)."""
    with db.transaction():
        db.update("accounts", {"suspended": 0, "suspended_at": None, "suspend_reason": "", "suspended_until": None,
                               "suspend_reason_visible": 0, "suspend_time_visible": 0},
                  "id = ? AND deleted_at IS NULL", (account_id,))
        _audit(account_id, "unsuspend", actor_id, "Timed suspension ended" if automatic else None,
               False, False, None, None)
    if not automatic:
        _publish_routes()


def _audit(account_id: str, action: str, actor_id: str | None, reason: str | None, reason_visible: bool,
           time_visible: bool, duration: str | None, until: str | None) -> None:
    db.insert("account_suspension_audit", {
        "account_id": account_id, "action": action, "reason": reason, "reason_visible": int(reason_visible),
        "time_visible": int(time_visible), "duration": duration, "suspended_until": until,
        "performed_by": actor_id, "created_at": now_sql(),
    })
    events.record("account", account_id, f"account.{action}", actor_id, reason or "")


def suspension_history(account_id: str) -> list[dict[str, Any]]:
    return db.all(
        "SELECT s.*, a.username AS performed_by_name FROM account_suspension_audit s "
        "LEFT JOIN accounts a ON a.id = s.performed_by WHERE s.account_id = ? ORDER BY s.created_at DESC, s.id DESC",
        (account_id,),
    )


def expired_suspensions() -> list[str]:
    return db.column("SELECT id FROM accounts WHERE suspended = 1 AND suspended_until IS NOT NULL "
                     "AND suspended_until <= ? AND deleted_at IS NULL ORDER BY suspended_until, id", (now_sql(),))


def cancel_transfers(account_id: str, *, incoming: bool = False) -> None:
    """Cancel the wiki transfers the account offered (and, with *incoming*, those offered to it).

    A moderated account must not hand its wikis on: an offer accepted after
    a suspension or a scheduled deletion would bring the wiki back online
    under the other account (collaborators.accept_transfer checks this too).
    """
    db.execute("UPDATE instance_ownership_transfers SET status = 'cancelled', resolved_at = ? "
               "WHERE status = 'pending' AND (from_account_id = ? OR (? AND to_account_id = ?))",
               (now_sql(), account_id, int(incoming), account_id))


# Deletion


def tombstone_name(account_id: str) -> str:
    """The username a deleted account keeps: the ``~`` puts it outside what :func:`check_username` accepts."""
    return f"~deleted-{account_id}"


def check_deletable(account_id: str) -> None:
    """Refuse a deletion that :func:`delete` could not finish, before anything irreversible happens.

    Callers check this before they terminate or transfer the account's
    wikis, so a refusal leaves the account and its wikis as they were.
    """
    account = get(account_id)
    if account is None or account["deleted_at"]:
        raise ServiceError("hosting.accounts.not_found")
    holder = by_username(tombstone_name(account_id))
    if holder is not None and holder["id"] != account_id:
        raise ServiceError("hosting.accounts.delete_failed")


# What happens to the accounts linked to a deleted account in the wikis and apps (BananaChat, BananaGit):
# "keep" leaves them there, unlinked; "delete" deletes them too (sign-out reason "deleted_everywhere").
LINKED_CHOICES = ("keep", "delete")


def linked_choice(value: Any) -> str:
    """An administrator's choice from a form or the command line; anything else keeps the accounts."""
    return value if value in LINKED_CHOICES else "keep"


def linked_accounts(account_id: str) -> dict[str, list[str]]:
    """Where *account_id* has accounts it signs in to: ``{"wikis": [addresses], "apps": [names]}``.

    Wikis are the running ones the portal links the account to a wiki account in, apps the ones it
    allowed or that say an account there is connected to it. The bulk pages and the command line use these
    names; the pages of one account ask about each (:func:`.connected.connections`).
    """
    wikis = db.column(
        "SELECT DISTINCT i.subdomain FROM hosting_oauth_account_links l JOIN instances i ON i.id = l.instance_id "
        "WHERE l.account_id = ? AND i.status != 'terminated' ORDER BY i.subdomain", (account_id,))
    apps = db.column(
        "SELECT DISTINCT a.name FROM hosting_oauth_apps a WHERE EXISTS (SELECT 1 FROM hosting_oauth_app_grants g "
        "WHERE g.app_id = a.id AND g.account_id = ?) OR EXISTS (SELECT 1 FROM hosting_app_accounts c "
        "WHERE c.app_id = a.id AND c.account_id = ?) ORDER BY a.name COLLATE NOCASE", (account_id, account_id))
    return {"wikis": [str(w) for w in wikis], "apps": [str(a) for a in apps]}


def delete(account_id: str, *, linked: str = "keep", choices: dict[str, str] | None = None,
           by_holder: bool = False) -> None:
    """Erase an account's personal data and credentials, keeping a tombstone row.

    The tombstone keeps retained (terminated) wikis attributable until their
    grace period ends; :func:`purge_tombstones` removes it afterwards (the
    portal's pages call it right after a deletion, maintenance on every pass). The
    caller checks :func:`check_deletable`, then terminates or transfers the
    account's wikis first. *linked* (:data:`LINKED_CHOICES`) says whether the
    wikis and apps keep the accounts linked to it, unlinked, or delete them;
    *choices* the same for single ones (``{"wiki:<id>" or "app:<id>": choice}``). *by_holder*: the holder
    deletes the account, not an administrator (:data:`.signouts.HOLDER_DELETED`).
    """
    reasons = {"keep": "deleted", "delete": signouts.HOLDER_DELETED if by_holder else "deleted_everywhere"}
    for choice in (linked, *(choices or {}).values()):
        if choice not in reasons:
            raise ValueError(f"Unknown choice for linked accounts: {choice}")
    try:
        with db.transaction():
            db.execute("UPDATE hosting_account_sessions SET revoked_at = ? WHERE account_id = ? "
                       "AND revoked_at IS NULL", (now_sql(), account_id))
            signouts.queue(account_id, reasons[linked],
                           choices={key: reasons[choice] for key, choice in (choices or {}).items()})
            cancel_transfers(account_id, incoming=True)
            db.execute("DELETE FROM hosting_oauth_grants WHERE account_id = ?", (account_id,))
            db.execute("DELETE FROM hosting_api_tokens WHERE account_id = ?", (account_id,))
            db.execute("DELETE FROM hosting_oauth_access_tokens WHERE account_id = ?", (account_id,))
            from . import oauth_apps  # imports this module

            oauth_apps.forget_account(account_id)
            db.execute("DELETE FROM instance_collaborators WHERE account_id = ?", (account_id,))
            flags.store.clear(account_id)
            db.update("accounts", {
                "username": tombstone_name(account_id), "email": "", "password": "!", "suspended": 1,
                "suspend_reason": "", "approval_status": "denied", "decision_reason": "", "pending_deletion": 0,
                "pending_deletion_at": None, "totp_enabled": 0, "totp_secret_encrypted": "",
                "totp_recovery_hashes": "[]", "signup_use_case": "", "email_verification_token_hash": "",
                "password_reset_token_hash": "", "email_flagged_previous": "", "deleted_at": now_sql(),
                "pending_deletion_linked": "keep", "pending_deletion_choices": "",
            }, "id = ?", (account_id,))
            db.execute("UPDATE accounts SET session_version = session_version + 1, mfa_epoch = mfa_epoch + 1 "
                       "WHERE id = ?", (account_id,))
    except sqlite3.IntegrityError as error:
        raise ServiceError("hosting.accounts.delete_failed") from error


def schedule_deletion(account_id: str, seconds: int, reason: str, actor_id: str, *, linked: str = "keep",
                      choices: dict[str, str] | None = None) -> None:
    from .connected import dump_choices  # imports this module

    seconds = max(1, min(int(seconds), MAX_SCHEDULE_SECONDS))
    with db.transaction():
        db.update("accounts", {"pending_deletion": 1, "pending_deletion_at": now_sql(),
                               "pending_deletion_seconds": seconds,
                               "pending_deletion_reason": (reason or "")[:REASON_MAX_LENGTH],
                               "pending_deletion_linked": linked_choice(linked),
                               "pending_deletion_choices": dump_choices(choices or {})}, "id = ?", (account_id,))
        # Platform sign-in refuses the account from now on (oauth.account_may_sign_in): end its wiki sessions too.
        signouts.queue(account_id, "deletion_scheduled")
        cancel_transfers(account_id)
        events.record("account", account_id, "account.deletion_scheduled", actor_id, reason)
    _publish_routes()


def cancel_deletion(account_id: str, actor_id: str) -> None:
    db.update("accounts", {"pending_deletion": 0, "pending_deletion_at": None, "pending_deletion_seconds": 86400,
                           "pending_deletion_reason": "", "pending_deletion_linked": "keep",
                           "pending_deletion_choices": ""}, "id = ?", (account_id,))
    events.record("account", account_id, "account.deletion_cancelled", actor_id)
    _publish_routes()


def deletion_remaining(account: dict[str, Any]) -> int | None:
    started = parse(account.get("pending_deletion_at"))
    if started is None:
        return None
    seconds = int(account.get("pending_deletion_seconds") or 0)
    return max(0, int(seconds - (utcnow() - started).total_seconds()))


def due_deletions() -> list[str]:
    rows = db.all("SELECT * FROM accounts WHERE pending_deletion = 1 AND deleted_at IS NULL "
                  "ORDER BY pending_deletion_at, id")
    return [row["id"] for row in rows if deletion_remaining(row) == 0]


def denied_remaining(account: dict[str, Any]) -> int | None:
    timeout = settings.denied_timeout_seconds()
    denied = parse(account.get("denied_at"))
    if timeout < 0 or denied is None:
        return None
    return max(0, int(timeout - (utcnow() - denied).total_seconds()))


def expired_denials() -> list[str]:
    """Denied accounts past the configured timeout (never tombstones, never admins)."""
    timeout = settings.denied_timeout_seconds()
    if timeout < 0:
        return []
    return db.column(
        "SELECT id FROM accounts WHERE approval_status = 'denied' AND deleted_at IS NULL AND is_admin = 0 "
        "AND denied_at IS NOT NULL AND denied_at <= ? ORDER BY denied_at, id", (sql_in(seconds=-timeout),),
    )


def purge_tombstones() -> int:
    return db.execute(
        "DELETE FROM accounts WHERE deleted_at IS NOT NULL AND NOT EXISTS ("
        "SELECT 1 FROM instances i WHERE i.account_id = accounts.id "
        "AND (i.status != 'terminated' OR i.data_retained_until IS NOT NULL))"
    ).rowcount


# Data export (the impersonation log is kept by :mod:`.acting`)


_PRIVATE = ("password", "email_verification_token_hash", "password_reset_token_hash", "totp_secret_encrypted",
            "totp_recovery_hashes", "totp_last_counter")


def export_data(account: dict[str, Any]) -> dict[str, Any]:
    """What the account may download about itself (no credentials or secrets, and not its internal flags and name)."""
    instances = db.all(
        "SELECT id, subdomain, domain_mode, status, created_at, expires_at, declared_use_case "
        "FROM instances WHERE account_id = ? AND status != 'terminated'", (account["id"],),
    )
    wiki_sign_ins = db.all(
        "SELECT i.subdomain, g.granted_at, g.last_used_at, l.wiki_username, l.linked_at FROM instances i "
        "LEFT JOIN hosting_oauth_grants g ON g.instance_id = i.id AND g.account_id = ? "
        "LEFT JOIN hosting_oauth_account_links l ON l.instance_id = i.id AND l.account_id = ? "
        "WHERE g.account_id IS NOT NULL OR l.id IS NOT NULL ORDER BY i.subdomain", (account["id"], account["id"]),
    )
    return {"exported_at": now_sql(), "account": {k: v for k, v in account.items() if k not in _PRIVATE},
            "instances": instances, "wiki_sign_ins": wiki_sign_ins}
