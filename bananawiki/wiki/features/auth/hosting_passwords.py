"""Passwords while a wiki takes hosting accounts only (sign-in mode ``platform``, :mod:`.signin_modes`).

In that mode nobody signs in with a wiki password, so by default members have none
(``site_settings.platform_removes_passwords``, **Admin → Site settings → Security**):

* a member cannot set one, in the settings, through an administrator or through the API
  (:func:`refusal`);
* a member connected to the portal loses the one it had (:func:`remove`): when the mode is switched on,
  and otherwise at its next sign-in. Its API tokens and device cookies, which are stamped with the
  password they were issued under, carry over. An account that is not connected yet keeps its password
  until it connects: connecting an existing account asks for it once;
* administrators (``admin`` and ``owner``) keep theirs: ``/login/recovery`` is their way in when the
  portal cannot be reached.

When the wiki takes passwords again, the accounts whose password was removed (``users.password_prompt``)
are asked to set one at their next sign-in:

* with both ways in (``both``), right after signing in with SSO: Settings → Security opens with a
  note (:func:`prompt_after_sign_in`). Asked once; setting one stays possible later;
* with wiki accounts only (``local``), the sign-in page links to ``/login/password`` while accounts
  wait (:func:`setup_offered`): the person proves who they are at the portal one more time, for an
  account connected there that has no password, and chooses a password (:mod:`.routes_password_setup`).
  Nobody is signed in by that page, and it never says whether an account exists.

Turning the option off keeps every password and lets members set one, as before version 28.

In every mode, an account the portal's administrators made (``users.sso_only``) has no password and cannot
give itself one while the portal signs in here (:func:`own_refusal`); an administrator of the wiki can.
"""

from __future__ import annotations

import secrets
from typing import Any

from ... import accounts, auth, settings
from ...db import db
from ..audit.service import record
from . import devices, signin_modes
from . import platform_oauth as oauth
from .blueprint import bp


def enabled() -> bool:
    """The administrators' choice: remove members' passwords while only hosting accounts sign in."""
    return bool(settings.get("platform_removes_passwords", 1))


def in_force() -> bool:
    """Whether members have no password of their own right now."""
    return signin_modes.current() == signin_modes.PLATFORM and enabled()


def keeps_password(user: dict[str, Any] | None) -> bool:
    """Administrators keep a password in every mode: the recovery page needs it."""
    return bool(user) and auth.is_admin(user)


def refusal(user: dict[str, Any] | None) -> str | None:
    """Why *user* may not be given a password right now (a translation key), or None."""
    if in_force() and not keeps_password(user):
        return "auth.password.closed"
    return None


def own_refusal(user: dict[str, Any] | None) -> str | None:
    """Why *user* may not give itself a password right now (a translation key), or None: as :func:`refusal`,
    and an account made from the portal opens only through the portal. While the wiki signs in with its own
    accounts alone it may choose one (:mod:`.routes_password_setup`): nothing else would let it in."""
    if user and user.get("sso_only") and signin_modes.platform_allowed() and not keeps_password(user):
        return "auth.password.sso_only"
    return refusal(user)


@bp.app_template_global("password_refusal")
def _template_refusal() -> str | None:
    """For the password form (``users/_password_section.html``): why the signed-in account has none here."""
    return own_refusal(auth.current_user())


def _carry_over_api_tokens(user_id: str, old_hash: str, new_hash: str) -> None:
    """API tokens are stamped with the password they were issued under (as :mod:`.signin` does on a re-hash)."""
    from ..api_service.tokens import credential_stamp

    db.execute("UPDATE api_service__tokens SET credential_stamp = ? WHERE user_id = ? AND credential_stamp = ?",
               (credential_stamp(new_hash), user_id, credential_stamp(old_hash)))


def remove(user: dict[str, Any] | None, *, unusable: str | None = None) -> bool:
    """Take away the password of *user*, a member connected to the portal, while :func:`in_force`.

    The stored hash is replaced by that of a random value nobody knows (*unusable*, so one slow hash
    serves a whole batch), exactly as for an account made by a first portal sign-in.
    """
    if user is None or not in_force() or keeps_password(user) or not user.get("password_set", 1):
        return False
    if oauth.link_of(user["id"]) is None:
        return False
    unusable = unusable or accounts.hash_password(secrets.token_urlsafe(32))
    with db.transaction():
        current = db.one("SELECT password FROM users WHERE id = ? AND password_set = 1", (user["id"],))
        if current is None:
            return False
        db.execute("UPDATE users SET password = ?, password_set = 0, password_prompt = 1, force_password_change = 0, "
                   "original_password_backup = NULL WHERE id = ?", (unusable, user["id"]))
        devices.carry_over(user["id"], current["password"], unusable)
        _carry_over_api_tokens(user["id"], current["password"], unusable)
    record("user.password_removed", actor_id=None, target_type="user", target_id=user["id"],
           details={"username": user["username"], "reason": "hosting accounts only"})
    return True


def remove_connected() -> int:
    """Remove the password of every connected member (the mode, or the option, was just switched on)."""
    if not in_force():
        return 0
    rows = db.all("SELECT u.* FROM users u JOIN platform_oauth_links l ON l.user_id = u.id WHERE u.password_set = 1")
    unusable = accounts.hash_password(secrets.token_urlsafe(32)) if rows else ""
    return sum(1 for row in rows if remove(dict(row), unusable=unusable))


def waiting(user: dict[str, Any] | None) -> bool:
    """Whether *user* is to be asked for a password: the wiki took its own away and takes passwords again."""
    return (bool(user) and bool(user.get("password_prompt")) and not user.get("password_set", 1)  # type: ignore[union-attr]
            and signin_modes.password_allowed())


def clear_prompt(user_id: str) -> None:
    db.execute("UPDATE users SET password_prompt = 0 WHERE id = ? AND password_prompt = 1", (user_id,))


def prompt_after_sign_in(user: dict[str, Any]) -> None:
    """Ask *user*, who is :func:`waiting` and just signed in through the portal, to set a password: once,
    on Settings → Security, where the caller sends it. Called after the session started, since starting it
    clears earlier messages."""
    clear_prompt(user["id"])
    auth.flash_t("auth.password.prompt", "info")


def setup_offered() -> bool:
    """Whether the sign-in page links to ``/login/password``: the wiki signs in with its own accounts only,
    can still reach the portal, and accounts connected there have no password to sign in with."""
    if oauth.config() is None or signin_modes.current() != signin_modes.LOCAL:
        return False
    return bool(db.scalar("SELECT 1 FROM users u JOIN platform_oauth_links l ON l.user_id = u.id "
                          "WHERE u.password_set = 0 LIMIT 1"))


def setup_account(account_id: str) -> dict[str, Any] | None:
    """The wiki account that may choose a password after proving it holds the portal account *account_id*:
    connected to it, still confirmed by the portal, and without a password."""
    user = oauth.linked_user(account_id)
    if user is None or user.get("password_set", 1) or not oauth.confirm_link(account_id, user):
        return None
    return user
