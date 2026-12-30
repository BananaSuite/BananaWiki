"""OAuth 2.0 provider for platform sign-in on hosted wikis.

Each wiki is a confidential client. Its secret is stored twice: as the 1.4
salted digest ``<salt>$sha256(salt + secret)`` (used to authenticate the wiki)
and encrypted with the platform key (so the runtime can hand it to the wiki
on every start). A wiki whose secret is unknown (rows written by 1.4) gets a
new one on its next start.

Authorisation codes live five minutes, are single use, are stored as SHA-256
digests and carry a PKCE S256 challenge, which the token request must
then satisfy. Access tokens are opaque, stored as SHA-256 digests, live one
hour and are checked against the database on every use, so revoking them and
suspending or deleting the account take effect at once.

Apps other than wikis (:mod:`.oauth_apps`) share the codes and tokens tables
(their codes carry the scopes they were allowed) and these functions.

Each code and token remembers the portal sign-in it came from: ``auth_time``
(Unix seconds of that sign-in) and ``amr`` (``pwd``, plus ``otp`` after a
two-step code), which the token response and userinfo return, for wikis and
apps that ask for a fresh sign-in (``prompt=login``, ``max_age``) before a
sensitive change. A code issued to an administrator acting as an account
(:mod:`.acting`) also carries the acting, returned as ``act`` and
``act_expires_at``.

Sign-up from an app (``prompt=create``): without a portal session the
authorize request shows the portal's sign-up form, which follows every rule
of ``/signup`` and then continues the request. :func:`continuing_client`
names the wiki or app it continues to, from the client's registration only,
and :func:`signup_state` is what the metadata tells clients about sign-up.

Consent is asked once per wiki and remembered in ``hosting_oauth_grants``
(the owner's own wikis never ask): later sign-ins go straight back to the
wiki. An account sees and withdraws its grants on **Account → Wikis**, which
also signs it out of wikis through :mod:`.signouts`.
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
import string
import time
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from flask import current_app, session

from ..core import crypto
from ..core.crypto import sha256_hex
from ..core.timeutil import now_sql, sql_in
from . import accounts, auth, settings, signouts, urls
from .db import db
from .runtime import OAuthClient

CODE_SECONDS = 300
TOKEN_SECONDS = 3600
SCOPE = "openid profile"
MAX_AGE_LIMIT = 86400
# What a portal session's sign-in used (hosting_account_sessions.auth_method), as RFC 8176 values.
_AMR = {"totp": ("pwd", "otp"), "recovery_code": ("pwd", "otp")}


def sign_in_facts(session_row: dict[str, Any] | None) -> tuple[int | None, str]:
    """``(auth_time, amr)`` of the interactive portal sign-in behind *session_row*: when it started (Unix
    seconds) and what it used (space-separated)."""
    from .acting import unix

    if not session_row:
        return None, ""
    return unix(session_row.get("created_at")), " ".join(_AMR.get(str(session_row.get("auth_method")), ("pwd",)))


def keeps_signed_in(session_row: dict[str, Any] | None) -> bool:
    """Whether the portal sign-in behind *session_row* asked to stay signed in ("Keep me signed in")."""
    return bool(session_row and session_row.get("keep_signed_in", 1))


def sign_in_claims(row: dict[str, Any]) -> dict[str, Any]:
    """``auth_time``, ``amr``, ``keep_signed_in`` and, while acting, ``act`` and ``act_expires_at`` of a token row.

    ``keep_signed_in`` passes the portal sign-in's "Keep me signed in" on: a wiki or app signing the person
    in through the portal keeps its own session as long (or ends it with the browser), so the choice is
    made once for the whole suite.
    """
    from . import acting

    claims: dict[str, Any] = {"keep_signed_in": bool(row.get("keep_signed_in", 1))}
    if row.get("auth_time") is not None:
        claims["auth_time"] = int(row["auth_time"])
    if row.get("amr"):
        claims["amr"] = str(row["amr"]).split()
    return {**claims, **acting.claims(row)}


def enabled() -> bool:
    return settings.flag("platform_oauth_enabled")


def _key() -> str:
    return current_app.config["HOSTING"].secret_key


def hash_secret(secret: str) -> str:
    salt = secrets.token_hex(16)
    return f"{salt}${hashlib.sha256((salt + secret).encode('utf-8')).hexdigest()}"


def check_secret(stored: str | None, candidate: str) -> bool:
    if not stored or "$" not in stored or not candidate:
        return False
    salt, expected = stored.split("$", 1)
    actual = hashlib.sha256((salt + candidate).encode("utf-8")).hexdigest()
    return crypto.constant_time_equals(actual, expected)


def _new_client_id() -> str:
    return "bw_" + "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(28))


def rotate_credentials(instance_id: str) -> tuple[str, str]:
    """Issue a new client id and secret for a wiki; returns them."""
    client_id, secret = _new_client_id(), secrets.token_urlsafe(48)
    with db.transaction():
        db.execute("DELETE FROM hosting_oauth_access_tokens WHERE client_id IN (SELECT oauth_client_id FROM instances "
                   "WHERE id = ?)", (instance_id,))
        db.update("instances", {"oauth_client_id": client_id, "oauth_client_secret_hash": hash_secret(secret),
                                "oauth_client_secret_encrypted": crypto.encrypt(_key(), secret)},
                  "id = ?", (instance_id,))
    return client_id, secret


def client_for(inst: dict[str, Any]) -> OAuthClient | None:
    """The credentials to give a wiki, creating or re-issuing them when needed."""
    if not enabled() or inst["status"] == "terminated":
        return None
    secret = crypto.decrypt(_key(), inst.get("oauth_client_secret_encrypted"))
    client_id = inst.get("oauth_client_id")
    if not client_id or not secret or not check_secret(inst.get("oauth_client_secret_hash"), secret):
        client_id, secret = rotate_credentials(inst["id"])
    return OAuthClient(client_id=client_id, client_secret=secret, portal_base=urls.portal_base_url(),
                       instance_id=inst["id"], signin_mode=inst.get("platform_signin_mode") or "")


def instance_for_client(client_id: str) -> dict[str, Any] | None:
    if not client_id:
        return None
    return db.one("SELECT * FROM instances WHERE oauth_client_id = ? AND status != 'terminated'", (client_id,))


def authenticate_client(client_id: str, secret: str) -> dict[str, Any] | None:
    inst = instance_for_client(client_id)
    if inst is None or not check_secret(inst.get("oauth_client_secret_hash"), secret):
        return None
    return inst


def _origin(url: str) -> str | None:
    # urlsplit drops tabs and line breaks, so such a URI would pass the check and break the Location header.
    if not url or len(url) > 2048 or any(ord(char) < 32 or ord(char) == 127 for char in url):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc or parts.username or parts.password:
        return None
    return f"{parts.scheme}://{parts.netloc}".lower()


def redirect_allowed(inst: dict[str, Any], redirect_uri: str) -> bool:
    """A code may only be delivered to the wiki's own platform URL or verified domain."""
    origin = _origin(redirect_uri)
    if not origin:
        return False
    allowed = set()
    platform = _origin(urls.instance_url(inst))
    if platform:
        allowed.add(platform)
    from . import domains

    domain = domains.active_domain(inst["id"])
    if domain:
        allowed.add(f"https://{domain.lower()}")
    return origin in allowed


def issue_code(client_id: str, account_id: str, redirect_uri: str, challenge: str, method: str,
               scope: str = "", *, auth_time: int | None = None, amr: str = "",
               act: dict[str, Any] | None = None, keep_signed_in: bool = True) -> str:
    """A new authorization code; *scope* is an app's (:mod:`.oauth_apps`), empty for a wiki.

    *auth_time* and *amr* describe the portal sign-in behind it (:func:`sign_in_facts`); *act* is the
    ``hosting_impersonation_logs`` row when an administrator acting as the account signs in.
    """
    code = secrets.token_urlsafe(32)
    db.execute("DELETE FROM hosting_oauth_authorization_codes WHERE expires_at < ?", (now_sql(),))
    db.insert("hosting_oauth_authorization_codes", {
        "code": sha256_hex(code), "client_id": client_id, "account_id": account_id, "redirect_uri": redirect_uri,
        "expires_at": sql_in(seconds=CODE_SECONDS), "created_at": now_sql(), "code_challenge": challenge,
        "code_challenge_method": method, "scope": scope, "auth_time": auth_time, "amr": amr,
        "keep_signed_in": 1 if keep_signed_in and not act else 0,
        "act_account_id": act["admin_account_id"] if act else None,
        "act_expires_at": act["expires_at"] if act else None, "act_log_id": act["id"] if act else None,
    })
    return code


def valid_pkce_challenge(challenge: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_-]{43}", challenge))


def pkce_matches(challenge: str, verifier: str) -> bool:
    if not valid_pkce_challenge(challenge) or not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", verifier):
        return False
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
    return crypto.constant_time_equals(digest.decode("ascii").rstrip("="), challenge)


def redeem_code(code: str, client_id: str, redirect_uri: str, verifier: str) -> str | None:
    """Exchange a code for an access token (with the code's scopes); returns the raw token or None.

    A code presented a second time was intercepted (or replayed): the tokens
    this wiki holds for that account are revoked (RFC 6749 section 4.1.2).
    """
    if not code:
        return None
    # A refused code costs reads only: the portal-wide write lock is taken for a code that would be exchanged, or
    # a replay that has tokens to revoke (one per sign-in since the last replay). Re-checked under the lock.
    row = _code_row(code, client_id)
    if row is None or _refused(row, redirect_uri, verifier):
        return None
    with db.transaction():
        row = _code_row(code, client_id)
        if row is None or _refused(row, redirect_uri, verifier):
            return None
        if row["used"]:
            db.execute("DELETE FROM hosting_oauth_access_tokens WHERE client_id = ? AND account_id = ?",
                       (client_id, row["account_id"]))
            return None
        if db.execute("UPDATE hosting_oauth_authorization_codes SET used = 1 WHERE id = ? AND used = 0",
                      (row["id"],)).rowcount != 1:
            return None
        token = secrets.token_urlsafe(32)
        db.execute("DELETE FROM hosting_oauth_access_tokens WHERE expires_at < ?", (now_sql(),))
        expires = sql_in(seconds=TOKEN_SECONDS)
        if row.get("act_expires_at"):
            expires = min(expires, row["act_expires_at"])  # never outlives the acting it was issued in
        db.insert("hosting_oauth_access_tokens", {
            "token_hash": sha256_hex(token), "client_id": client_id, "account_id": row["account_id"],
            "scope": row.get("scope") or SCOPE, "expires_at": expires, "created_at": now_sql(),
            "auth_time": row.get("auth_time"), "amr": row.get("amr") or "",
            "keep_signed_in": 1 if row.get("keep_signed_in", 1) else 0,
            "act_account_id": row.get("act_account_id"), "act_expires_at": row.get("act_expires_at"),
            "act_log_id": row.get("act_log_id"),
        })
        db.execute("UPDATE hosting_oauth_grants SET last_used_at = ? WHERE account_id = ? AND instance_id = "
                   "(SELECT id FROM instances WHERE oauth_client_id = ?)", (now_sql(), row["account_id"], client_id))
        db.execute("UPDATE hosting_oauth_app_grants SET last_used_at = ? WHERE account_id = ? AND app_id = "
                   "(SELECT id FROM hosting_oauth_apps WHERE client_id = ?)", (now_sql(), row["account_id"], client_id))
        db.execute("UPDATE hosting_oauth_apps SET last_used_at = ? WHERE client_id = ?", (now_sql(), client_id))
    return token


def _code_row(code: str, client_id: str) -> dict[str, Any] | None:
    return db.one("SELECT * FROM hosting_oauth_authorization_codes WHERE code = ? AND client_id = ? AND expires_at > ?",
                  (sha256_hex(code), client_id, now_sql()))


def _refused(row: dict[str, Any], redirect_uri: str, verifier: str) -> bool:
    """Whether :func:`redeem_code` refuses *row* without writing: a replayed code whose tokens are already
    revoked, or an unused one sent with the wrong redirect URI or verifier, or for an account shut out."""
    if row["used"]:
        return db.one("SELECT 1 FROM hosting_oauth_access_tokens WHERE client_id = ? AND account_id = ? LIMIT 1",
                      (row["client_id"], row["account_id"])) is None
    if not crypto.constant_time_equals(str(row["redirect_uri"] or ""), redirect_uri):
        return True
    if not account_may_sign_in(accounts.get(row["account_id"])):
        return True
    from . import acting

    if not acting.sign_in_valid(row):
        return True  # issued while acting, which has ended (or may no longer reach wikis and apps)
    return not pkce_matches(str(row["code_challenge"] or ""), verifier)


def token_row(raw: str) -> dict[str, Any] | None:
    if not raw or len(raw) > 256:
        return None
    return db.one("SELECT * FROM hosting_oauth_access_tokens WHERE token_hash = ? AND expires_at > ?",
                  (sha256_hex(raw), now_sql()))


def _shut_out(account: dict[str, Any] | None) -> bool:
    return bool(not account or account["deleted_at"] or account["suspended"]
                or account["approval_status"] != "approved" or account["pending_deletion"])


def account_may_sign_in(account: dict[str, Any] | None) -> bool:
    """Whether *account* may sign in to wikis, or keep using a token it holds for one.

    Not while it must accept new terms of service first (``HOSTING_TERMS_REQUIRED_VERSION``).
    """
    return not _shut_out(account) and not accounts.terms_outdated(account)  # type: ignore[arg-type]


def refusal(account: dict[str, Any]) -> str:
    """The error a wiki is told when :func:`account_may_sign_in` refuses *account*."""
    return "account_suspended" if _shut_out(account) else "terms_not_accepted"


def revoke_account_tokens(account_id: str) -> int:
    return db.execute("DELETE FROM hosting_oauth_access_tokens WHERE account_id = ?", (account_id,)).rowcount


def sign_out_everywhere(account_id: str) -> int:
    """End the account's sessions on every wiki and app and drop its access tokens and unused sign-in codes;
    returns how many wikis."""
    with db.transaction():
        asked = signouts.queue(account_id, "signed_out")
        revoke_account_credentials(account_id)
    return asked


def sign_out_of_suite(account_id: str) -> None:
    """One sign-out for everything: every wiki and app, and the portal on every device."""
    with db.transaction():
        sign_out_everywhere(account_id)
        auth.revoke_all(account_id)


def revoke_account_credentials(account_id: str) -> None:
    """Retire access tokens and unused grants when the account's password changes."""
    db.execute("DELETE FROM hosting_oauth_authorization_codes WHERE account_id = ?", (account_id,))
    revoke_account_tokens(account_id)


def account_authorized_client(account_id: str, client_id: str) -> bool:
    """True while the account holds a live access token for this wiki."""
    if not account_may_sign_in(accounts.get(account_id)):
        return False
    # A token an acting administrator holds never lets a wiki link the account: links are the person's own.
    return bool(db.scalar("SELECT 1 FROM hosting_oauth_access_tokens WHERE account_id = ? AND client_id = ? "
                          "AND expires_at > ? AND act_account_id IS NULL", (account_id, client_id, now_sql())))


# Remembered consent and connected wikis


def consent_remembered(account: dict[str, Any], inst: dict[str, Any]) -> bool:
    """Whether *account* already allowed *inst* to know who it is (always for the wiki's owner)."""
    if inst.get("account_id") == account["id"]:
        return True
    return bool(db.scalar("SELECT 1 FROM hosting_oauth_grants WHERE account_id = ? AND instance_id = ?",
                          (account["id"], inst["id"])))


def remember_consent(account_id: str, instance_id: str) -> None:
    db.execute("INSERT OR IGNORE INTO hosting_oauth_grants (account_id, instance_id, granted_at) VALUES (?, ?, ?)",
               (account_id, instance_id, now_sql()))


def _end_wiki_access(account_id: str, inst: dict[str, Any], reason: str) -> int:
    db.execute("DELETE FROM hosting_oauth_authorization_codes WHERE account_id = ? AND client_id = ?",
               (account_id, inst.get("oauth_client_id") or ""))
    asked = signouts.queue(account_id, reason, instance_id=inst["id"])
    db.execute("DELETE FROM hosting_oauth_access_tokens WHERE account_id = ? AND client_id = ?",
               (account_id, inst.get("oauth_client_id") or ""))
    return asked


def sign_out_of(account_id: str, instance_id: str) -> bool:
    """Sign *account_id* out of one wiki (its consent stays); False when the account is unknown there."""
    with db.transaction():
        inst = db.one("SELECT * FROM instances WHERE id = ?", (instance_id,))
        return inst is not None and _end_wiki_access(account_id, inst, "signed_out") > 0


def forget_consent(account_id: str, inst: dict[str, Any]) -> None:
    """The person disconnected the account in the wiki itself: its consent and tokens go, no sign-out is queued."""
    with db.transaction():
        for table, column, value in (("hosting_oauth_grants", "instance_id", inst["id"]),
                                     ("hosting_oauth_access_tokens", "client_id", inst.get("oauth_client_id") or ""),
                                     ("hosting_oauth_authorization_codes", "client_id", inst.get("oauth_client_id") or "")):
            db.execute(f"DELETE FROM {table} WHERE account_id = ? AND {column} = ?", (account_id, value))


def remove_access(account_id: str, instance_id: str) -> bool:
    """Withdraw consent for one wiki and sign out of it; the next sign-in asks again.

    The link between the portal account and the wiki account stays, so signing
    in again later reaches the same wiki account. False when there was nothing to remove.
    """
    with db.transaction():
        inst = db.one("SELECT * FROM instances WHERE id = ?", (instance_id,))
        if inst is None:
            return False
        asked = _end_wiki_access(account_id, inst, "access_removed")  # while the grant still names the wiki
        removed = db.execute("DELETE FROM hosting_oauth_grants WHERE account_id = ? AND instance_id = ?",
                             (account_id, instance_id)).rowcount
    return bool(removed or asked)


def end_former_owner_access(account_id: str, inst: dict[str, Any]) -> int:
    """After *account_id* stopped owning *inst*: sign it out there and drop its consent, access tokens and
    the link to a wiki account, on the portal and (through the sign-out) on the wiki.

    An owner usually connects the wiki's administrator account to their portal
    account; kept, that link would sign them in as the administrator after the
    wiki changed hands. Their next platform sign-in asks for consent and starts
    over at the connect page. Run in the transaction that changes the owner.
    """
    asked = _end_wiki_access(account_id, inst, "owner_changed")  # while the link and grant still name the wiki
    db.execute("DELETE FROM hosting_oauth_grants WHERE account_id = ? AND instance_id = ?", (account_id, inst["id"]))
    db.execute("DELETE FROM hosting_oauth_account_links WHERE account_id = ? AND instance_id = ?",
               (account_id, inst["id"]))
    return asked


def forget_wiki_users(instance_id: str, wiki_user_ids: list[str]) -> int:
    """Drop the portal's links to these wiki accounts of one wiki (their password was reset for a new
    owner, and the wiki dropped its own links); returns how many."""
    return sum(db.execute("DELETE FROM hosting_oauth_account_links WHERE instance_id = ? AND wiki_user_id = ?",
                          (instance_id, user_id)).rowcount for user_id in wiki_user_ids)


def connected_wikis(account_id: str) -> list[dict[str, Any]]:
    """The wikis *account_id* signed in to or is linked to, newest sign-in first (terminated ones left out)."""
    rows = db.all(
        "SELECT i.*, g.granted_at, g.last_used_at, l.wiki_username, l.linked_at, "
        "(i.account_id = ?) AS is_owner FROM instances i "
        "LEFT JOIN hosting_oauth_grants g ON g.instance_id = i.id AND g.account_id = ? "
        "LEFT JOIN hosting_oauth_account_links l ON l.instance_id = i.id AND l.account_id = ? "
        "WHERE i.status != 'terminated' AND (g.account_id IS NOT NULL OR l.id IS NOT NULL) "
        "ORDER BY COALESCE(g.last_used_at, l.linked_at, g.granted_at) DESC, i.subdomain",
        (account_id, account_id, account_id),
    )
    return [{**row, "name": urls.original_slug(row["subdomain"]) or row["subdomain"], "url": urls.instance_url(row),
             "signin_url": signin_url(row)} for row in rows]


def signin_url(inst: dict[str, Any], base: str | None = None) -> str:
    """The address that opens the wiki signed in through the portal ("" when the wiki has no address).

    Plain *base* (default: the wiki's platform address) while platform sign-in
    is off, or before the wiki received credentials: a wiki gets them when it
    starts, so one that was running when an administrator turned platform
    sign-in on has no sign-in page yet.
    """
    base = urls.instance_url(inst) if base is None else base
    if not base or not enabled() or not inst.get("oauth_client_id") or inst.get("status") == "terminated":
        return base
    return base.rstrip("/") + "/platform-oauth/login"


# Sign-up from an app (prompt=create)

# The authorize request a sign-up continues, kept while the new account waits (email, approval).
SIGNUP_RETURN_KEY = "hosting_signup_return"
# A resumed request is useful while the client still knows its state (wikis and apps keep it 10 minutes).
SIGNUP_RESUME_SECONDS = 600


def signup_state() -> str:
    """What sign-up is, for clients: ``open`` (approval or not), ``invite`` or ``closed``."""
    return settings.signup_mode()


def continuing_client(next_url: str | None) -> dict[str, str] | None:
    """The wiki or app the authorize request *next_url* (a path on the portal) continues to:
    ``{"client_id", "name", "url"}``, where ``url`` opens its sign-in. None for any other path, and for a
    client nobody may sign in to.

    The name and the address come from the client's registration, never from the request.
    """
    from . import oauth_apps

    if not next_url or not next_url.startswith("/oauth/authorize?") or len(next_url) > 4096:
        return None
    client_id = dict(parse_qsl(urlsplit(next_url).query)).get("client_id", "").strip()
    inst = instance_for_client(client_id)
    if inst is not None:
        address = signin_url(inst)
        return {"client_id": client_id, "name": inst["subdomain"], "url": address} if address else None
    app = oauth_apps.for_client(client_id)
    if app is None or app["status"] != "approved":
        return None
    address = app["homepage_url"] or next(
        (f"{origin}/" for origin in map(_origin, app["redirect_uris"]) if origin), "")
    return {"client_id": client_id, "name": app["name"], "url": address} if address else None


def remember_signup_return(next_url: str) -> None:
    """Keep the authorize request a sign-up continues, for the pages a new account may have to pass first."""
    if continuing_client(next_url) is not None:
        session[SIGNUP_RETURN_KEY] = {"next": next_url, "at": time.time()}


def signup_return() -> dict[str, str] | None:
    """The wiki or app this browser's new account came from (see :func:`continuing_client`), or None."""
    kept = session.get(SIGNUP_RETURN_KEY)
    return continuing_client(kept.get("next")) if isinstance(kept, dict) else None


def resume_signup() -> str | None:
    """The authorize request to go back to now (and forget), while the client still knows it; else None."""
    kept = session.pop(SIGNUP_RETURN_KEY, None)
    if not isinstance(kept, dict) or not isinstance(kept.get("at"), (int, float)):
        return None
    if not 0 <= time.time() - kept["at"] <= SIGNUP_RESUME_SECONDS or continuing_client(kept.get("next")) is None:
        return None
    return str(kept["next"])
