"""Single sign-on with the hosting portal (OAuth 2.0 authorization code + PKCE).

Configured by ``BW_PLATFORM_OAUTH_*`` (see ``config.platform_oauth``). The rules:

* Wiki accounts are found through ``platform_oauth_links`` (the portal's
  stable account id), not by matching usernames. Links made by 1.4, which
  only the portal knows, are adopted on first use through its link-status
  endpoint.
* New accounts are created under the wiki's sign-up policy (closed sign-up
  needs an invite code, ``approval_required`` makes them pending, usernames
  follow the wiki's rules) by :func:`signup.register`.
* Access tokens are used once to read the profile and then dropped: they are
  never stored, neither in the database nor in the cookie session.
* Server-to-server calls authenticate with HTTP Basic
  ``client_id:client_secret`` (the portal requires it on ``link-status``;
  the secret is never sent in a form or JSON body) and go through
  :mod:`bananawiki.core.http` (timeouts, no redirects, bounded bodies) to
  the portal's origin only; private addresses (and plain HTTP) are allowed
  only when the configured portal itself is on a private network.
* Errors shown to people are translated messages; details go to the log.
* The first platform sign-in on this wiki asks what to do (``/platform-oauth/connect``):
  create a new wiki account (a free name is suggested when the portal name is
  taken, reserved or invalid here) or connect an account the person already
  has here, proven with its password and two-step code. Nothing is matched by
  user name alone.
* Single sign-out: the ``auth.platform_signouts`` job fetches the portal's
  sign-outs (``/oauth/signouts``) and ends the sessions of the linked wiki
  account that started before each sign-out, whether the portal or the wiki's
  own password started them. A sign-out because the portal account no
  longer owns this wiki (``owner_changed``) also drops its link here, unless
  the link was made after it, and then ends every platform session of the
  linked account up to the time it is applied (they all came through it).
  A deleted portal account (``deleted``) has its link dropped the same way:
  the wiki account stays, as an ordinary account of this wiki (one without a
  password stays closed until an administrator here gives it one:
  :func:`_close_orphan`). When the
  portal's administrator chose to delete the accounts linked to it too
  (``deleted_everywhere``), the wiki account is deleted as well, as an
  administrator here would delete it: what it wrote stays, credited to a
  deleted account. The last administrator, the last owner and a protected
  account are kept, unlinked. So is a suspended one when the person deleted
  the portal account themselves (``by_holder``), unless this wiki lets
  suspended members delete their account.
* Platform sign-in confirms a local link with the portal before trusting it
  (:func:`confirm_link`): the portal drops its links at once, the wiki only
  when the sign-out job runs.
* The portal tells when its sign-in happened (``auth_time``) and what it used
  (``amr``). Confirming a sensitive change with the portal (:mod:`.reauth`)
  asks for a fresh sign-in (``prompt=login``, ``max_age=0``) and accepts only
  an ``auth_time`` from after the confirmation started (60 seconds of clock
  difference allowed); a portal that does not send it never confirms.
* Sign-up from the wiki (``authorize_url(create=True)``, hosting-only mode): the portal's
  ``prompt=create`` opens its sign-up form, and the state remembers that the
  account was created for this wiki, so the first sign-in creates the wiki
  account at once, named like the portal account, under the same sign-up
  policy (the connect page takes over when that is not possible). No page
  links to it: the sign-in page's portal button is the way in for everyone.
* "Keep me signed in" is chosen once, on the portal: its ``keep_signed_in``
  claim makes a platform sign-in here as long as the portal's (30 days, or
  until the browser closes), like the wiki's own "Stay signed in" box.
* Signing out here signs the portal account out of the whole suite
  (:func:`sign_out_everywhere`, the portal's ``POST /oauth/signout``): the
  portal and every wiki and app it signed in to, which end their sessions
  when they next fetch the portal's sign-outs.
* A hosting administrator acting as a portal account (the portal's ``act``)
  signs in to the wiki account linked to it, never links or creates one, and
  only while the wiki allows it (``platform_allow_acting``): see
  :func:`acting_from`.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import logging
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode, urlsplit

from flask import current_app, g, session, url_for

from ....core import crypto, http
from ....core.timeutil import now_sql, parse, sql_in, to_sql
from ... import accounts, auth, settings
from ...db import db
from ...registry import emit

log = logging.getLogger("bananawiki.platform_oauth")

STATE_KEY = "_platform_oauth_states"
PENDING_KEY = "_platform_oauth_pending"
# An invite code from a /signup link while new accounts come through the portal: the connect page offers it.
INVITE_KEY = "_platform_oauth_invite"
STATE_TTL_SECONDS = 600
MAX_STATES = 5
MAX_RESPONSE_BYTES = 256 * 1024
REQUIRED = ("client_id", "client_secret", "authorize_url", "token_url", "userinfo_url", "portal_base")


class OAuthError(Exception):
    """A failed sign-on step; ``key`` is the translation key shown to the person."""

    def __init__(self, key: str, detail: str = ""):
        super().__init__(detail or key)
        self.key = key


def config() -> dict[str, str] | None:
    """The OAuth settings, or None when single sign-on is off or incomplete."""
    values = current_app.config["BW"].platform_oauth
    if not values or not all(values.get(key) for key in REQUIRED):
        return None
    return values


def instance_id() -> str:
    return current_app.config["BW"].platform_instance_id


# State and PKCE


def _verifier(state: str) -> str:
    """PKCE code verifier, derived from the state so nothing secret is stored in the cookie."""
    return crypto.derive(current_app.config["BW"].secret_key, "platform-oauth-pkce:" + state)


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


_CALLBACKS = {"link": "auth.platform_oauth_link_callback", "confirm": "auth.platform_oauth_confirm_callback",
              "password": "auth.password_setup_callback"}


def redirect_uri(purpose: str) -> str:
    return url_for(_CALLBACKS.get(purpose, "auth.platform_oauth_callback"), _external=True)


def authorize_url(purpose: str, *, next_url: str = "", user_id: str | None = None, fresh: bool = False,
                  create: bool = False, bound: dict[str, Any] | None = None) -> str:
    """Remember a new state in the session and build the portal's authorize URL.

    *fresh* asks the portal for a new sign-in (``prompt=login``, ``max_age=0``); *create* for its sign-up
    form (``prompt=create``), and the state remembers it; *bound* adds what the callback must find
    unchanged (the session, the pending change).
    """
    cfg = config()
    assert cfg is not None
    now = time.time()
    states = {key: value for key, value in (session.get(STATE_KEY) or {}).items()
              if now - value.get("at", 0) < STATE_TTL_SECONDS}
    while len(states) >= MAX_STATES:
        states.pop(min(states, key=lambda key: states[key]["at"]))
    state = secrets.token_urlsafe(24)
    states[state] = {"purpose": purpose, "next": next_url, "uid": user_id, "at": now, **(bound or {}),
                     **({"create": True} if create else {})}
    session[STATE_KEY] = states
    query = urlencode({
        "response_type": "code",
        "client_id": cfg["client_id"],
        "redirect_uri": redirect_uri(purpose),
        "state": state,
        "code_challenge": _challenge(_verifier(state)),
        "code_challenge_method": "S256",
        **({"prompt": "login", "max_age": "0"} if fresh else {}),
        **({"prompt": "create"} if create and not fresh else {}),
    })
    separator = "&" if "?" in cfg["authorize_url"] else "?"
    return f"{cfg['authorize_url']}{separator}{query}"


def consume_state(state: str, purpose: str) -> dict[str, Any]:
    states = dict(session.get(STATE_KEY) or {})
    entry = states.pop(state, None) if state else None
    session[STATE_KEY] = states
    if not entry or entry.get("purpose") != purpose or time.time() - entry.get("at", 0) > STATE_TTL_SECONDS:
        raise OAuthError("auth.oauth.error.expired")
    return entry


# Talking to the portal


def _origin(url: str) -> tuple[str, str, int | None]:
    parts = urlsplit(url)
    return parts.scheme, (parts.hostname or "").lower(), parts.port


def _schemes(portal_base: str) -> tuple[str, ...]:
    # A portal on plain HTTP is only possible on a private network (checked below).
    return ("https", "http") if urlsplit(portal_base).scheme == "http" else ("https",)


def portal_is_private(portal_base: str) -> bool:
    """True when the configured portal host resolves only to local-network addresses."""
    try:
        _scheme, host, port = http.check_url(portal_base, schemes=("https", "http"))
        infos = http.resolve(host, port, allow_private=True)
    except http.HttpError:
        return False
    return not any(ipaddress.ip_address(str(info[4][0]).split("%", 1)[0]).is_global for info in infos)


def _client_auth(cfg: dict[str, str]) -> dict[str, str]:
    """HTTP Basic ``client_id:client_secret``, which the portal requires on its server-to-server endpoints."""
    raw = f"{cfg['client_id']}:{cfg['client_secret']}".encode()
    return {"Authorization": "Basic " + base64.b64encode(raw).decode("ascii")}


def _call(method: str, url: str, *, form: dict[str, Any] | None = None, json_body: Any = None,
          headers: dict[str, str] | None = None, client_auth: bool = False) -> tuple[int, Any]:
    """One server-to-server call to the portal; returns (status, parsed JSON or None)."""
    cfg = config()
    assert cfg is not None
    if not url or _origin(url) != _origin(cfg["portal_base"]):
        raise OAuthError("auth.oauth.error.portal", f"{url!r} is not on the portal's origin")
    sent = {"Accept": "application/json", **(headers or {}), **(_client_auth(cfg) if client_auth else {})}
    body = None
    if form is not None:
        body = urlencode(form).encode("utf-8")
        sent["Content-Type"] = "application/x-www-form-urlencoded"
    elif json_body is not None:
        body = json.dumps(json_body).encode("utf-8")
        sent["Content-Type"] = "application/json"
    private = portal_is_private(cfg["portal_base"])
    schemes = _schemes(cfg["portal_base"]) if private else ("https",)
    try:
        response = http.request(method, url, headers=sent, body=body, max_bytes=MAX_RESPONSE_BYTES,
                                allow_private=private, schemes=schemes)
    except http.HttpError as error:
        raise OAuthError("auth.oauth.error.portal", str(error)) from error
    try:
        data = json.loads(response.body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        data = None
    return response.status, data


def exchange_code(code: str, state: str, purpose: str) -> str:
    """Trade an authorization code for an access token (kept in memory only)."""
    cfg = config()
    assert cfg is not None
    status, data = _call("POST", cfg["token_url"], form={
        "grant_type": "authorization_code",
        "code": code,
        "client_id": cfg["client_id"],
        "redirect_uri": redirect_uri(purpose),
        "code_verifier": _verifier(state),
    }, client_auth=True)
    token = data.get("access_token") if status == 200 and isinstance(data, dict) else None
    if not token or not isinstance(token, str):
        raise OAuthError("auth.oauth.error.portal", f"token endpoint answered {status}")
    return token


@dataclass(frozen=True)
class Identity:
    """Who the portal signed in: ``sub`` and ``username``; ``auth_time`` (Unix seconds of the portal sign-in,
    None when the portal does not say), ``amr``; ``act`` (``{"sub", "admin", "expires_at"}``) when a hosting
    administrator acting as the account signed in."""

    sub: str
    username: str
    auth_time: int | None = None
    amr: tuple[str, ...] = ()
    act: dict[str, Any] | None = None
    keep_signed_in: bool = False


def _acting(data: dict[str, Any]) -> dict[str, Any] | None:
    """The ``act`` and ``act_expires_at`` of a userinfo answer, checked; None without them."""
    act, expires = data.get("act"), data.get("act_expires_at")
    if act is None and expires is None:
        return None
    sub = act.get("sub") if isinstance(act, dict) else None
    name = act.get("preferred_username", "") if isinstance(act, dict) else None
    now = time.time()
    if (not isinstance(sub, str) or not sub.strip() or len(sub) > 200 or not isinstance(name, str)
            or type(expires) is not int or not now < expires <= now + 86400):
        raise OAuthError("auth.oauth.error.portal", "userinfo with an invalid act")
    return {"sub": sub.strip(), "admin": name.strip()[:200] or sub.strip(),
            "expires_at": to_sql(datetime.fromtimestamp(expires, UTC))}


def fetch_identity(token: str) -> Identity:
    """Who an access token signed in, with the facts of the portal sign-in (see :class:`Identity`)."""
    cfg = config()
    assert cfg is not None
    status, data = _call("GET", cfg["userinfo_url"], headers={"Authorization": f"Bearer {token}"})
    if status != 200 or not isinstance(data, dict):
        raise OAuthError("auth.oauth.error.portal", f"userinfo answered {status}")
    account_id = str(data.get("sub") or "").strip()
    username = str(data.get("username") or data.get("preferred_username") or "").strip()
    if not account_id or not username:
        raise OAuthError("auth.oauth.error.portal", "userinfo without sub/username")
    auth_time = data.get("auth_time")
    amr = data.get("amr")
    return Identity(account_id[:200], username[:200], auth_time if type(auth_time) is int else None,
                    tuple(str(item)[:20] for item in amr[:5]) if isinstance(amr, list) else (), _acting(data),
                    data.get("keep_signed_in") is True)


def fetch_profile(token: str) -> tuple[str, str]:
    """(portal account id, portal username) for an access token."""
    identity = fetch_identity(token)
    return identity.sub, identity.username


def acting_refusal(identity: Identity) -> str | None:
    """Why a hosting administrator acting as a portal account may not sign in here (a translation key), or
    None (also when nobody acts)."""
    if identity.act is None:
        return None
    if not settings.get("platform_allow_acting"):
        return "auth.acting.error.not_allowed"
    if identity.act["sub"] == identity.sub:
        return "auth.oauth.error.portal"
    return None


def _portal_link_status(user_id: str = "", *, account_id: str = "") -> dict[str, Any]:
    """The portal's link of a wiki account (or, by *account_id*, of a portal account) on this wiki."""
    cfg = config()
    assert cfg is not None
    if not cfg.get("link_status_url"):
        return {}
    key = {"wiki_user_id": user_id} if user_id else {"account_id": account_id}
    url = f"{cfg['link_status_url']}?{urlencode({'instance_id': instance_id(), **key})}"
    _status, data = _call("GET", url, client_auth=True)
    return data if isinstance(data, dict) and data.get("linked") else {}


def _portal_post(key: str, payload: dict[str, Any]) -> None:
    cfg = config()
    assert cfg is not None
    if not cfg.get(key):
        return
    status, data = _call("POST", cfg[key], json_body={**payload, "instance_id": instance_id()}, client_auth=True)
    if status != 200 or not (isinstance(data, dict) and data.get("ok")):
        raise OAuthError("auth.oauth.error.account_taken" if status == 409 else "auth.oauth.error.portal",
                         f"{key} answered {status}")


# Links


def sign_out_everywhere(user_id: str) -> bool:
    """Ask the portal to sign the portal account linked to *user_id* out of the whole suite (the portal, its
    wikis and apps); True when it took the request. Best effort: signing out here never waits on it."""
    cfg = config()
    link = link_of(user_id) if cfg is not None else None
    if link is None:
        return False
    url = cfg.get("signout_url") or cfg["portal_base"].rstrip("/") + "/oauth/signout"  # type: ignore[union-attr]
    try:
        status, _data = _call("POST", url, form={"account_id": link["account_id"]}, client_auth=True)
    except OAuthError as error:
        log.warning("Signing out of the portal failed: %s", error)
        return False
    if status != 200:
        log.warning("Signing out of the portal failed: the portal answered %s", status)
    return status == 200


def link_of(user_id: str) -> dict[str, Any] | None:
    return db.one("SELECT * FROM platform_oauth_links WHERE user_id = ?", (user_id,))


def linked_user(account_id: str) -> dict[str, Any] | None:
    return db.one(
        "SELECT u.* FROM platform_oauth_links l JOIN users u ON u.id = l.user_id WHERE l.account_id = ?",
        (account_id,),
    )


def _store_link(user: dict[str, Any], account_id: str, portal_username: str) -> None:
    db.execute(
        "INSERT INTO platform_oauth_links (account_id, user_id, portal_username, linked_at) VALUES (?, ?, ?, ?)",
        (account_id, user["id"], portal_username, now_sql()),
    )


def adopt_portal_link(user: dict[str, Any], account_id: str, portal_username: str) -> bool | None:
    """For an account without a local link: True if the portal already links it to *account_id*
    (a 1.4 link, which is then stored locally), False if the portal links it to someone else, None if unlinked."""
    status = _portal_link_status(user["id"])
    if not status:
        return None
    if str(status.get("hosting_account_id") or "") != account_id:
        return False
    _store_link(user, account_id, portal_username)
    return True


def realign_portal_link(account_id: str, portal_username: str) -> dict[str, Any] | None:
    """The wiki account the portal links *account_id* to, its local link made to match; None without one.

    Merging two portal accounts moves the source's links to the target on the
    portal only: the row here still names the source, so the target would be
    refused or handed a second account. The portal is the authority on which
    portal account a wiki account belongs to, unless it still links the
    account named here too (a stale link): then nothing changes. A portal
    without this lookup answers no link, and nothing changes either.
    """
    status = _portal_link_status(account_id=account_id)
    user_id = str(status.get("wiki_user_id") or "")
    if not user_id or str(status.get("hosting_account_id") or "") != account_id:
        return None
    user = db.one("SELECT * FROM users WHERE id = ?", (user_id,))
    if user is None:
        return None
    current = link_of(user_id)
    if current is not None and _portal_link_status(account_id=current["account_id"]):
        return None
    with db.transaction():
        db.execute("DELETE FROM platform_oauth_links WHERE user_id = ? OR account_id = ?", (user_id, account_id))
        _store_link(user, account_id, portal_username)
    log.info("Platform link of wiki account %s realigned to portal account %s", user_id, account_id)
    return user


def confirm_link(account_id: str, user: dict[str, Any]) -> bool:
    """Whether the portal still links *account_id* to *user* here; a local link it no longer knows is dropped.

    The portal drops its link first (a change of owner, an administrator
    password reset, an unlink) and the wiki hears of it only when the sign-out
    job runs. Platform sign-in asks before trusting the local link, so the
    previous owner of a wiki cannot sign in as its administrator in between.
    The sessions that link opened end with it. A portal without this lookup
    is not asked: the sign-out job alone keeps the links in step.
    """
    cfg = config()
    assert cfg is not None
    if not cfg.get("link_status_url"):
        return True
    url = f"{cfg['link_status_url']}?{urlencode({'instance_id': instance_id(), 'account_id': account_id})}"
    code, status = _call("GET", url, client_auth=True)
    if code != 200 or not isinstance(status, dict) or not isinstance(status.get("linked"), bool):
        # Only the portal's answer drops a link: a busy or failing portal (429, 5xx) fails this sign-in.
        raise OAuthError("auth.oauth.error.portal", f"link status answered {code}")
    if (status["linked"] and str(status.get("hosting_account_id") or "") == account_id
            and str(status.get("wiki_user_id") or "") == str(user["id"])):
        return True
    with db.transaction():
        db.execute("DELETE FROM platform_oauth_links WHERE account_id = ? AND user_id = ?", (account_id, user["id"]))
        end_sessions(user["id"], now_sql())
    log.info("Platform link of portal account %s to wiki account %s dropped: the portal no longer has it",
             account_id, user["id"])
    return False


def link(user: dict[str, Any], account_id: str, portal_username: str) -> None:
    """Link *user* to a portal account, on the portal and locally."""
    if linked_user(account_id) is not None or link_of(user["id"]) is not None:
        raise OAuthError("auth.oauth.error.account_taken")
    _portal_post("link_url", {"account_id": account_id, "wiki_user_id": user["id"],
                              "wiki_username": user["username"]})
    _store_link(user, account_id, portal_username)


def portal_unlink(account_id: str, user_id: str) -> None:
    """Ask the portal to drop its link of *account_id* to wiki account *user_id* (the local row is the caller's)."""
    # The wiki account too: after a merge on the portal its link there names another account.
    _portal_post("unlink_url", {"account_id": account_id, "wiki_user_id": user_id})


def unlink(user: dict[str, Any]) -> None:
    existing = link_of(user["id"])
    if existing is None:
        return
    portal_unlink(existing["account_id"], user["id"])
    db.execute("DELETE FROM platform_oauth_links WHERE user_id = ?", (user["id"],))
    # What the portal opened on other devices ends with the connection; the person stays signed in here.
    db.execute("UPDATE user_sessions SET revoked_at = ?, revoked_reason = ? WHERE user_id = ? AND revoked_at IS NULL "
               "AND auth_method LIKE 'platform_oauth%' AND id != ?",
               (now_sql(), SIGNOUT_REASON, user["id"], (g.get("auth_session") or {}).get("id") or ""))


# Choosing a wiki user name


def name_problem(username: str) -> str | None:
    """Why *username* cannot be used for a new account here (a translation key), or None."""
    try:
        accounts.validate_username(username)
    except accounts.AccountError as error:
        return error.key
    return "auth.error.username_taken" if accounts.username_taken(username) else None


def suggest_username(portal_username: str) -> str:
    """A name a new wiki account can take: the portal's when it is free, else the closest free one."""
    base = "".join(char if char.isascii() and (char.isalnum() or char in "_-") else "_"
                   for char in (portal_username or "").strip())[:44].strip("_-") or "member"
    if len(base) < 3:
        base = (base + "_member")[:44]
    if name_problem(base) is None:
        return base
    for number in range(2, 100):
        candidate = f"{base}{number}"
        if name_problem(candidate) is None:
            return candidate
    while True:
        candidate = f"{base[:40]}_{secrets.token_hex(3)}"
        if name_problem(candidate) is None:
            return candidate


# Single sign-out

SIGNOUT_PAGES_PER_RUN = 10
ACTIVE_MINUTES = 15
SIGNOUT_REASON = "platform_signout"
# Portal sign-out reasons after which the portal account may no longer use its link to a wiki account.
UNLINKING_REASONS = frozenset({"owner_changed", "deleted", "deleted_everywhere"})
# ...and after which the wiki account it linked is deleted too: the portal's administrator deleted the
# portal account and chose to delete its accounts in the wikis and apps with it.
DELETING_REASONS = frozenset({"deleted_everywhere"})


def signouts_url(cfg: dict[str, str]) -> str:
    return cfg.get("signouts_url") or cfg["portal_base"].rstrip("/") + "/oauth/signouts"


def _signout_cursor() -> int:
    value = db.scalar("SELECT signout_cursor FROM platform_oauth_state WHERE id = 1")
    return int(value or 0)


def _save_signout_cursor(cursor: int) -> None:
    db.execute(
        "INSERT INTO platform_oauth_state (id, signout_cursor, signouts_checked_at) VALUES (1, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET signout_cursor = excluded.signout_cursor, "
        "signouts_checked_at = excluded.signouts_checked_at",
        (cursor, now_sql()),
    )


def end_sessions(user_id: str, started_before: str) -> int:
    """End *user_id*'s sessions that began at or before *started_before*.

    The ones that began with the wiki's password too: the account is connected, and signing out of it here
    signs the person out of the portal and of every other tool as well.
    """
    return db.execute(
        "UPDATE user_sessions SET revoked_at = ?, revoked_reason = ? WHERE user_id = ? AND revoked_at IS NULL "
        "AND created_at <= ?", (now_sql(), SIGNOUT_REASON, user_id, started_before),
    ).rowcount


def linked_account_active() -> bool:
    """Whether somebody with a connected account used the wiki lately: then the portal's sign-outs are read every
    few seconds, so that leaving one tool ends the session here before the next page."""
    return bool(config() is not None and db.scalar(
        "SELECT 1 FROM user_sessions s JOIN platform_oauth_links l ON l.user_id = s.user_id "
        "WHERE s.revoked_at IS NULL AND s.last_seen_at >= ? LIMIT 1", (sql_in(minutes=-ACTIVE_MINUTES),)))


def drop_link(account_id: str, linked_before: str) -> str | None:
    """Drop portal account *account_id*'s link here if it was made at or before *linked_before*.

    Returns the wiki account it linked, or None when nothing was dropped.
    """
    row = db.one("SELECT user_id FROM platform_oauth_links WHERE account_id = ? AND linked_at <= ?",
                 (account_id, linked_before))
    if row is None:
        return None
    db.execute("DELETE FROM platform_oauth_links WHERE account_id = ?", (account_id,))
    return str(row["user_id"])


def _signed_out_user(account_id: str, wiki_user_id: str) -> str | None:
    """The wiki account a sign-out of portal account *account_id* is about, or None.

    The link stored here decides. The portal's ``wiki_user_id`` is used only
    for an account without a link here (a link made by 1.4, which only the
    portal knows): never to sign out an account linked to someone else.
    """
    user = linked_user(account_id)
    if user is not None:
        return user["id"]
    if wiki_user_id and link_of(wiki_user_id) is None and db.scalar("SELECT 1 FROM users WHERE id = ?",
                                                                      (wiki_user_id,)):
        return wiki_user_id
    return None


def _valid_event(event: Any, cursor: int) -> tuple[int, str, str, str, str, bool] | None:
    if not isinstance(event, dict):
        return None
    event_id, account_id = event.get("id"), event.get("account_id")
    raw_at, reason = event.get("at"), event.get("reason")
    wiki_user_id, at = event.get("wiki_user_id") or "", parse(raw_at, bounded=True) if isinstance(raw_at, str) else None
    if (type(event_id) is not int or not cursor < event_id < 2**63 or not isinstance(account_id, str)
            or not account_id or len(account_id) > 200 or not isinstance(wiki_user_id, str)
            or len(wiki_user_id) > 128 or at is None):
        return None
    # Never later than now: a sign-out cannot reach sessions that start after it is applied.
    return (event_id, account_id, wiki_user_id, min(to_sql(at), now_sql()), reason if isinstance(reason, str) else "",
            event.get("by_holder") is True)


def _delete_linked_user(user_id: str, *, by_holder: bool) -> dict[str, Any] | None:
    """Delete the wiki account a deleted portal account was linked to; returns it, or None when it stays.

    Inside the job's transaction (a savepoint: a refusal changes nothing); the caller announces
    ``user.deleted`` once that has committed. The last owner or administrator and a protected account
    stay, unlinked: an administrator here decides about them. So does a suspended one *by_holder*, when
    this wiki does not let suspended members delete their account: the portal is no way around that.
    """
    user = accounts.by_id(user_id)
    if user is None:
        return None
    if by_holder and auth.account_block(user) == "suspended" and not settings.get("suspended_account_deletion_enabled"):
        log.info("Suspended wiki account %s kept, unlinked, after its holder deleted the portal account", user_id)
        return None
    try:
        accounts.delete(user, deleted_by=None, protect_last_admin=True, protect_superuser=True, emit_event=False)
    except accounts.AccountError as error:
        log.info("Wiki account %s kept, unlinked, after its portal account was deleted (%s)", user_id, error.key)
        return None
    log.info("Wiki account %s deleted with its portal account", user_id)
    return user


def _close_orphan(user_id: str) -> None:
    """An account without a password that lost its portal account: nobody may open it until an administrator here
    gives it one, so its API tokens stop too, as when it is disconnected from the portal."""
    from ..api_service.tokens import revoke_all_for_user

    if db.scalar("SELECT 1 FROM users WHERE id = ? AND password_set = 0", (user_id,)):
        revoke_all_for_user(user_id)


def apply_signouts() -> int:
    """Job: carry out the portal's sign-outs for this wiki; returns how many sessions ended.

    Does nothing without platform sign-in. A portal without this endpoint
    (404) is left alone; other failures are logged without what the portal
    sent and retried on the next run, from the same cursor.
    """
    cfg = config()
    if cfg is None:
        return 0
    url, cursor, ended = signouts_url(cfg), _signout_cursor(), 0
    for _page in range(SIGNOUT_PAGES_PER_RUN):
        query = {"after": cursor, **({"instance_id": instance_id()} if instance_id() else {})}
        try:
            status, data = _call("GET", f"{url}?{urlencode(query)}", client_auth=True)
        except OAuthError as error:
            log.warning("Platform sign-outs could not be fetched: %s", error)
            return ended
        if status == 404:
            return ended
        if status != 200 or not isinstance(data, dict) or not isinstance(data.get("events"), list):
            log.warning("Platform sign-outs could not be fetched: the portal answered %s", status)
            return ended
        latest = data.get("latest")
        if type(latest) is int and 0 <= latest < cursor:
            # The portal was restored from an older backup: its ids start over. Fetching sign-outs
            # again is harmless (they only reach sessions that started before them).
            log.info("Platform sign-out cursor %s is beyond the portal's latest %s; starting again", cursor, latest)
            cursor = 0
            _save_signout_cursor(cursor)
            continue
        events = [_valid_event(event, cursor) for event in data["events"]]
        if any(event is None for event in events):
            log.warning("Platform sign-outs refused: the portal sent an invalid event")
            return ended
        deleted: list[dict[str, Any]] = []
        with db.transaction():
            for event_id, account_id, wiki_user_id, at, reason, by_holder in sorted(events):  # type: ignore[type-var]
                user_id = _signed_out_user(account_id, wiki_user_id)
                if user_id is not None:
                    ended += end_sessions(user_id, at)
                dropped = drop_link(account_id, at) if reason in UNLINKING_REASONS else None
                if dropped is not None:
                    # Every platform session of that account up to now came through the dropped link,
                    # including one started after the event and before this run.
                    ended += end_sessions(dropped, now_sql())
                    log.info("Platform link of portal account %s dropped (%s)", account_id, reason)
                    # Only an account this wiki links (and linked before the event) is ever deleted: never
                    # one named by the portal alone, nor one linked again after a restored portal's replay.
                    gone = (_delete_linked_user(dropped, by_holder=by_holder) if reason in DELETING_REASONS
                            else None)
                    if gone is not None:
                        deleted.append(gone)
                    else:
                        _close_orphan(dropped)
                cursor = max(cursor, event_id)
            _save_signout_cursor(cursor)
        for user in deleted:
            emit("user.deleted", user=user, deleted_by=None)
        if not data.get("more") or not events:
            break
    if ended:
        log.info("Platform sign-out ended %s session(s)", ended)
    return ended
