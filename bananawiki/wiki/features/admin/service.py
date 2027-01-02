"""Account administration: who may change whom, and the changes themselves.

Hierarchy
---------
* Nobody changes their own role, suspends or deletes themselves here, except
  that an owner may step down while another owner remains.
* Superusers (``users.is_superuser``) are protected: only they change their
  own account. Only superusers grant or revoke superuser status.
* Owners are changed only by themselves. Only owners and superusers make
  someone an owner.
* Administrators are changed only by owners and superusers, so one
  administrator cannot take over another by resetting their password,
  demoting or suspending them.
* The last owner can never be demoted or deleted.

Every function takes the acting user and raises :class:`AccountError` with a
translation key when the change is refused. Changes are written to the audit
log once they have committed (directly, or through the ``user.*`` events).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from flask import has_request_context

from bananawiki.core.numbers import ascii_int

from ....core import flags as core_flags
from ....core.timeutil import now_sql, to_sql, utcnow
from ... import accounts, attention, auth
from ... import permissions as perms
from ...accounts import AccountError
from ...db import db
from ...registry import emit
from ..audit.service import record
from . import flags

MAX_SUSPEND_REASON = 500
USERS_PER_PAGE = 50
SUSPENSION_PRESETS = {"1": 1, "8": 8, "24": 24, "72": 72, "168": 168, "720": 720}


# Rules


def is_superuser(user: dict[str, Any] | None) -> bool:
    return bool(user and user.get("is_superuser"))


def is_top(user: dict[str, Any] | None) -> bool:
    """Owners and superusers: the accounts above plain administrators."""
    return bool(user) and (user.get("role") == "owner" or is_superuser(user))  # type: ignore[union-attr]


def protection_error(actor: dict[str, Any], target: dict[str, Any]) -> str | None:
    """Why *actor* may not change *target*'s account, or None."""
    if actor["id"] == target["id"]:
        return None
    if is_superuser(target):
        return "admin.users.error.protected"
    if target["role"] == "owner":
        return "admin.users.error.owner_only_self"
    if target["role"] == "admin" and not is_top(actor):
        return "admin.users.error.admin_needs_owner"
    return None


def require_manageable(actor: dict[str, Any], target: dict[str, Any]) -> None:
    error = protection_error(actor, target)
    if error:
        raise AccountError(error)


def _impersonating() -> bool:
    return has_request_context() and auth.is_impersonating()


def _acting_id(actor: dict[str, Any]) -> str:
    """Who to record as having done an action: the real administrator while impersonating *actor*."""
    real = auth.real_user() if _impersonating() else None
    return real["id"] if real else actor["id"]


def _current_accounts(actor: dict[str, Any], target: dict[str, Any], *, manageable: bool = True
                      ) -> tuple[dict[str, Any], dict[str, Any]]:
    """Reload account authority inside the caller's write transaction.

    A request's snapshots may precede a promotion, suspension or password
    reset. Check those changes before changing another account.

    While impersonating, an administrator never acts on the impersonated
    account itself: what that account may do to itself (an owner stepping
    down, renaming itself, signing everyone out) is for its owner alone,
    and the protection of owners would otherwise be one impersonation away.
    """
    if _impersonating() and actor["id"] == target["id"]:
        raise AccountError("admin.users.error.impersonating")
    current_actor = accounts.by_id(actor["id"])
    current_target = accounts.by_id(target["id"])
    if current_actor is None or current_target is None or not auth.is_admin(current_actor) \
            or auth.account_block(current_actor) or current_actor["password"] != actor["password"]:
        raise AccountError("error.forbidden")
    if manageable:
        require_manageable(current_actor, current_target)
    return current_actor, current_target


def _audit(action: str, actor: dict[str, Any], target: dict[str, Any], **details: Any) -> None:
    if _impersonating() and auth.current_user():
        details = {**details, "acting_as": auth.current_user()["username"]}  # type: ignore[index]
    record(action, actor_id=_acting_id(actor), target_type="user", target_id=target["id"],
           details={"username": target["username"], **details})


def _require_other(actor: dict[str, Any], target: dict[str, Any], key: str) -> None:
    if actor["id"] == target["id"]:
        raise AccountError(key)


def impersonation_error(actor: dict[str, Any], target: dict[str, Any]) -> str | None:
    if actor["id"] == target["id"]:
        return "admin.impersonate.error.self"
    if (target["role"] in perms.ADMIN_ROLES or is_superuser(target)) and not is_superuser(actor):
        return "admin.impersonate.error.superuser_only"
    if auth.account_block(target):
        return "admin.impersonate.error.blocked"
    return None


# Queries


def get_user(user_id: str) -> dict[str, Any] | None:
    return accounts.by_id(user_id)


def pending_count() -> int:
    return int(db.scalar("SELECT COUNT(*) FROM users WHERE approval_status = 'pending'", default=0))


def pending_oldest() -> str | None:
    return db.scalar("SELECT MIN(created_at) FROM users WHERE approval_status = 'pending'")


def _like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


@dataclass
class UserFilter:
    query: str = ""
    role: str = ""
    status: str = ""
    approval: str = ""
    custom_role: int | None = None
    flag: int | str = ""

    @classmethod
    def from_args(cls, args: Any) -> UserFilter:
        role = args.get("role", "")
        status = args.get("status", "")
        approval = args.get("approval", "")
        custom = args.get("custom_role", "")
        return cls(
            query=(args.get("q") or "").strip()[:50],
            role=role if role in perms.ROLES else "",
            status=status if status in ("active", "suspended") else "",
            approval=approval if approval in ("pending", "approved", "denied") else "",
            custom_role=ascii_int(custom),
            flag=core_flags.choice(args.get("flag")),
        )

    def as_args(self) -> dict[str, Any]:
        values = {"q": self.query, "role": self.role, "status": self.status, "approval": self.approval,
                  "custom_role": self.custom_role or "", "flag": self.flag}
        return {key: value for key, value in values.items() if value}

    def where(self) -> tuple[str, list[Any]]:
        clauses, params = ["1 = 1"], []
        if self.query:
            clauses.append("(u.username LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM user_internal_names n "
                           "WHERE n.user_id = u.id AND n.name LIKE ? ESCAPE '\\'))")
            params += [_like(self.query)] * 2
        if self.role:
            clauses.append("u.role = ?")
            params.append(self.role)
        if self.status == "suspended":
            clauses.append("u.suspended = 1")
        elif self.status == "active":
            clauses.append("u.suspended = 0")
        if self.approval:
            clauses.append("u.approval_status = ?")
            params.append(self.approval)
        if self.custom_role:
            clauses.append("u.custom_role_id = ?")
            params.append(self.custom_role)
        if self.flag == core_flags.UNKNOWN:
            clauses.append("NOT EXISTS (SELECT 1 FROM user_internal_flags f WHERE f.user_id = u.id) "
                           "AND NOT EXISTS (SELECT 1 FROM user_internal_names n WHERE n.user_id = u.id)")
        elif self.flag:
            clauses.append("EXISTS (SELECT 1 FROM user_internal_flags f WHERE f.user_id = u.id AND f.flag_id = ?)")
            params.append(self.flag)
        return " AND ".join(clauses), params


def list_users(flt: UserFilter, page: int = 1, per_page: int = USERS_PER_PAGE) -> tuple[list[dict[str, Any]], int]:
    where, params = flt.where()
    total = int(db.scalar(f"SELECT COUNT(*) FROM users u WHERE {where}", params, default=0))
    rows = db.all(
        "SELECT u.id, u.username, u.role, u.is_superuser, u.suspended, u.suspended_until, u.approval_status, "
        "u.created_at, u.last_login_at, u.chat_disabled, u.custom_role_id, cr.name AS custom_role_name "
        f"FROM users u LEFT JOIN custom_roles cr ON cr.id = u.custom_role_id WHERE {where} "
        "ORDER BY u.username COLLATE NOCASE LIMIT ? OFFSET ?",
        [*params, per_page, (max(page, 1) - 1) * per_page],
    )
    return flags.store.add_to(rows), total


_SESSION_COLUMNS = ("s.id, s.user_id, s.created_at, s.last_seen_at, s.expires_at, s.remember_me, s.auth_method, "
                    "s.ip_address, s.last_ip, s.user_agent, u.username, u.role, u.is_superuser")


def active_sessions(user_id: str | None = None, *, limit: int = 200) -> list[dict[str, Any]]:
    """Active sign-in sessions, newest activity first (one user's, or everyone's)."""
    where, params = "s.revoked_at IS NULL AND s.expires_at > ?", [now_sql()]
    if user_id:
        where += " AND s.user_id = ?"
        params.append(user_id)
    return db.all(
        f"SELECT {_SESSION_COLUMNS} FROM user_sessions s JOIN users u ON u.id = s.user_id "
        f"WHERE {where} ORDER BY s.last_seen_at DESC LIMIT ?",
        [*params, limit],
    )


def active_session(session_id: str) -> dict[str, Any] | None:
    """One active session by id, however many others there are."""
    return db.one(
        f"SELECT {_SESSION_COLUMNS} FROM user_sessions s JOIN users u ON u.id = s.user_id "
        "WHERE s.id = ? AND s.revoked_at IS NULL AND s.expires_at > ?",
        (session_id, now_sql()),
    )


def sessions_for(actor: dict[str, Any], sessions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """*sessions* as *actor* may see them.

    The addresses of accounts the actor may not change (other administrators
    for a plain administrator, owners, superusers) are hidden, and those
    sessions are marked ``locked``: the hierarchy covers sign-in data too.
    """
    shown = []
    for row in sessions:
        target = {"id": row["user_id"], "role": row["role"], "is_superuser": row["is_superuser"]}
        locked = protection_error(actor, target) is not None
        shown.append(dict(row, locked=locked, ip_address=None if locked else row["ip_address"],
                          last_ip=None if locked else row["last_ip"]))
    return shown


def audit_trail(user_id: str) -> dict[str, list[dict[str, Any]]]:
    """Everything the database records about changes to one account."""
    return {
        "usernames": db.all(
            "SELECT * FROM username_history WHERE user_id = ? ORDER BY changed_at DESC, id DESC", (user_id,)
        ),
        "roles": db.all(
            "SELECT rh.*, u.username AS changed_by_username FROM role_history rh "
            "LEFT JOIN users u ON u.id = rh.changed_by WHERE rh.user_id = ? ORDER BY rh.changed_at DESC, rh.id DESC",
            (user_id,),
        ),
        "suspensions": db.all(
            "SELECT sa.*, u.username AS performed_by_username FROM suspension_audit sa "
            "LEFT JOIN users u ON u.id = sa.performed_by WHERE sa.user_id = ? "
            "ORDER BY sa.created_at DESC, sa.id DESC",
            (user_id,),
        ),
        "impersonated": db.all(
            "SELECT l.*, u.username AS other_username FROM impersonation_logs l "
            "LEFT JOIN users u ON u.id = l.admin_id WHERE l.target_user_id = ? ORDER BY l.started_at DESC LIMIT 100",
            (user_id,),
        ),
        "impersonating": db.all(
            "SELECT l.*, u.username AS other_username FROM impersonation_logs l "
            "LEFT JOIN users u ON u.id = l.target_user_id WHERE l.admin_id = ? ORDER BY l.started_at DESC LIMIT 100",
            (user_id,),
        ),
        "invites": db.all(
            "SELECT ic.code, icu.used_at FROM invite_code_usage icu JOIN invite_codes ic ON ic.id = icu.invite_code_id "
            "WHERE icu.user_id = ? ORDER BY icu.used_at DESC",
            (user_id,),
        ),
    }


def contribution_count(user_id: str) -> int:
    return int(db.scalar("SELECT COUNT(*) FROM page_history WHERE edited_by = ?", (user_id,), default=0))


# Account changes


def _name_error(error: AccountError, username: str) -> AccountError:
    """Name the account a refused former name is reserved for: its History page can release it."""
    if error.key == "auth.error.username_taken" and accounts.by_username(username) is None:
        holder = accounts.by_id(accounts.former_holder(username))
        if holder is not None:
            return AccountError("admin.users.error.name_reserved", username=username.strip(),
                                holder=holder["username"])
    return error


def create_user(username: str, password: str, role: str, *, force_password_change: bool) -> dict[str, Any]:
    """Create an account from the admin form (owners are only ever promoted, never created)."""
    if role not in ("user", "editor", "admin"):
        raise AccountError("auth.error.invalid_role")
    try:
        return accounts.create(username, password, role=role, force_password_change=force_password_change)
    except AccountError as error:
        raise _name_error(error, username) from None


def rename(actor: dict[str, Any], target: dict[str, Any], new_username: str) -> dict[str, Any]:
    try:
        with db.transaction():
            actor, target = _current_accounts(actor, target)
            return accounts.rename(target, new_username, changed_by=_acting_id(actor))
    except AccountError as error:
        raise _name_error(error, new_username) from None


def clear_overrides(user_id: str) -> None:
    """Drop a person's own permission changes and category lists, so their role alone applies again."""
    db.execute("DELETE FROM user_permissions WHERE user_id = ?", (user_id,))
    db.execute("DELETE FROM user_category_access WHERE user_id = ?", (user_id,))
    db.execute("DELETE FROM user_allowed_categories WHERE user_id = ?", (user_id,))


def record_role_change(user_id: str, old_role: str, new_role: str, changed_by: str | None) -> None:
    db.execute(
        "INSERT INTO role_history (user_id, old_role, new_role, changed_by, changed_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, old_role, new_role, changed_by, now_sql()),
    )


def change_role(actor: dict[str, Any], target: dict[str, Any], new_role: str) -> dict[str, Any]:
    """Set a base role (dropping any custom role and per-user overrides)."""
    if new_role not in perms.ROLES:
        raise AccountError("auth.error.invalid_role")
    with db.transaction():
        actor, target = _current_accounts(actor, target)
        if actor["id"] == target["id"] and not (target["role"] == "owner" and new_role != "owner"):
            raise AccountError("admin.users.error.own_role")
        if new_role == "owner" and not is_top(actor):
            raise AccountError("admin.users.error.owner_grant")
        if target["role"] == "owner" and new_role != "owner" and accounts.owners_count() <= 1:
            raise AccountError("admin.users.error.last_owner")
        if new_role == target["role"] and not target.get("custom_role_id"):
            return target
        db.execute("UPDATE users SET role = ?, custom_role_id = NULL WHERE id = ?", (new_role, target["id"]))
        clear_overrides(target["id"])
        if new_role != target["role"]:
            record_role_change(target["id"], target["role"], new_role, _acting_id(actor))
    updated = get_user(target["id"])
    if new_role != target["role"]:
        emit("user.role_changed", user=updated, old_role=target["role"], new_role=new_role,
             changed_by=_acting_id(actor))
    return updated  # type: ignore[return-value]


def assign_custom_role(actor: dict[str, Any], target: dict[str, Any], role: dict[str, Any]) -> dict[str, Any]:
    """Give *target* a custom role; its base role becomes the role's base role."""
    with db.transaction():
        actor, target = _current_accounts(actor, target)
        if target["role"] in perms.ADMIN_ROLES:
            raise AccountError("admin.roles.error.admin_target")
        db.execute("UPDATE users SET custom_role_id = ?, role = ? WHERE id = ?",
                   (role["id"], role["base_role"], target["id"]))
        clear_overrides(target["id"])
        if role["base_role"] != target["role"]:
            record_role_change(target["id"], target["role"], role["base_role"], _acting_id(actor))
    _audit("user.custom_role_assigned", actor, target, custom_role=role["name"], custom_role_id=role["id"])
    updated = get_user(target["id"])
    if role["base_role"] != target["role"]:
        emit("user.role_changed", user=updated, old_role=target["role"], new_role=role["base_role"],
             changed_by=_acting_id(actor))
    return updated  # type: ignore[return-value]


def remove_custom_role(actor: dict[str, Any], target: dict[str, Any]) -> None:
    with db.transaction():
        actor, target = _current_accounts(actor, target)
        if not target.get("custom_role_id"):
            raise AccountError("admin.roles.error.not_assigned")
        db.execute("UPDATE users SET custom_role_id = NULL WHERE id = ?", (target["id"],))
        clear_overrides(target["id"])
    _audit("user.custom_role_removed", actor, target, custom_role_id=target["custom_role_id"])


def suspension_end(duration: str, custom_datetime: datetime | None, rel_hours: str,
                   rel_minutes: str) -> tuple[str | None, str]:
    """Resolve the suspension form into (UTC end or None for permanent, label for the audit)."""
    if duration in ("", "permanent"):
        return None, "permanent"
    if duration in SUSPENSION_PRESETS:
        hours = SUSPENSION_PRESETS[duration]
        return to_sql(utcnow() + timedelta(hours=hours)), f"{hours}h"
    if duration == "custom_datetime":
        if custom_datetime is None:
            raise AccountError("admin.suspend.error.datetime_required")
        if custom_datetime <= utcnow():
            raise AccountError("admin.suspend.error.past")
        return to_sql(custom_datetime), "until " + to_sql(custom_datetime)  # type: ignore[operator]
    if duration == "custom_relative":
        try:
            hours, minutes = int(rel_hours or 0), int(rel_minutes or 0)
        except ValueError:
            raise AccountError("admin.suspend.error.invalid_duration") from None
        total = hours * 60 + minutes
        if hours < 0 or minutes < 0 or total <= 0:
            raise AccountError("admin.suspend.error.invalid_duration")
        if total > 60 * 24 * 3650:
            raise AccountError("admin.suspend.error.invalid_duration")
        return to_sql(utcnow() + timedelta(minutes=total)), f"{hours}h {minutes}m"
    raise AccountError("admin.suspend.error.invalid_duration")


def suspend(actor: dict[str, Any], target: dict[str, Any], *, until: str | None, label: str, reason: str,
            reason_visible: bool, time_visible: bool) -> None:
    """Suspend an account and end all of its sessions at once."""
    reason = (reason or "").strip()[:MAX_SUSPEND_REASON]
    reason_visible = reason_visible and bool(reason)
    time_visible = time_visible and until is not None
    with db.transaction():
        actor, target = _current_accounts(actor, target)
        _require_other(actor, target, "admin.users.error.self_suspend")
        db.update("users", {
            "suspended": 1, "suspended_until": until, "suspend_reason": reason or None,
            "suspend_reason_visible": int(reason_visible), "suspend_time_visible": int(time_visible),
        }, "id = ?", (target["id"],))
        db.insert("suspension_audit", {
            "user_id": target["id"], "action": "suspend", "reason": reason or None,
            "reason_visible": int(reason_visible), "time_visible": int(time_visible), "duration": label,
            "suspended_until": until, "performed_by": _acting_id(actor), "imposed_by_top": int(is_top(actor)),
            "created_at": now_sql(),
        })
        auth.revoke_sessions(target["id"])
    emit("user.suspended", user=get_user(target["id"]), until=until, actor_id=_acting_id(actor))


def unsuspend(actor: dict[str, Any], target: dict[str, Any]) -> None:
    with db.transaction():
        actor, target = _current_accounts(actor, target)
        db.update("users", {
            "suspended": 0, "suspended_until": None, "suspend_reason": None,
            "suspend_reason_visible": 0, "suspend_time_visible": 0,
        }, "id = ?", (target["id"],))
        db.insert("suspension_audit", {
            "user_id": target["id"], "action": "unsuspend", "performed_by": _acting_id(actor), "created_at": now_sql(),
        })
    _audit("user.unsuspended", actor, target)


def expire_suspensions() -> int:
    """Lift timed suspensions that have run out."""
    return db.execute(
        "UPDATE users SET suspended = 0, suspended_until = NULL, suspend_reason = NULL, "
        "suspend_reason_visible = 0, suspend_time_visible = 0 "
        "WHERE suspended = 1 AND suspended_until IS NOT NULL AND suspended_until <= ?",
        (now_sql(),),
    ).rowcount


def approve(actor: dict[str, Any], target: dict[str, Any]) -> None:
    with db.transaction():
        actor, target = _current_accounts(actor, target)
        changed = db.execute(
            "UPDATE users SET approval_status = 'approved', approved_by = ?, approved_denied_at = ? "
            "WHERE id = ? AND approval_status = 'pending'",
            (_acting_id(actor), now_sql(), target["id"]),
        ).rowcount
        if not changed:
            raise AccountError("admin.approval.error.not_pending")
    _audit("user.approved", actor, target)
    attention.decided(target["id"], "admin.signups", "approved")


def deny(actor: dict[str, Any], target: dict[str, Any]) -> None:
    now = now_sql()
    with db.transaction():
        actor, target = _current_accounts(actor, target)
        changed = db.execute(
            "UPDATE users SET approval_status = 'denied', denied_by = ?, denied_at = ?, approved_denied_at = ?, "
            "denied_notified = 0 WHERE id = ? AND approval_status = 'pending'",
            (_acting_id(actor), now, now, target["id"]),
        ).rowcount
        if not changed:
            raise AccountError("admin.approval.error.not_pending")
        auth.revoke_sessions(target["id"])
    _audit("user.denied", actor, target)
    attention.decided(target["id"], "admin.signups", "denied")


def reset_password(actor: dict[str, Any], target: dict[str, Any], password: str, *, require_change: bool,
                   keep_original: bool) -> None:
    """Set a new password, signing the account out everywhere.

    One's own password is changed in the account settings, which ask for the current one.
    """
    # Hashed before the write lock is taken: it is the slow part.
    hashed = accounts.hash_new_password(password, username=target.get("username"), email=target.get("email"))
    with db.transaction():
        actor, target = _current_accounts(actor, target)
        _require_other(actor, target, "admin.password.error.use_settings")
        from ..auth import hosting_passwords

        closed = hosting_passwords.refusal(target)
        if closed:  # only hosting accounts sign in: members have no password here
            raise AccountError(closed)
        if keep_original and not target.get("original_password_backup"):
            db.execute("UPDATE users SET original_password_backup = ? WHERE id = ?",
                       (target["password"], target["id"]))
        accounts.set_password(target["id"], password, require_change=require_change, keep_backup=keep_original,
                              password_hash=hashed)
    emit("user.password_reset", user=get_user(target["id"]), actor_id=_acting_id(actor))


def restore_password(actor: dict[str, Any], target: dict[str, Any]) -> None:
    """Put back the password saved before a temporary password was set."""
    with db.transaction():
        actor, target = _current_accounts(actor, target)
        _require_other(actor, target, "admin.password.error.use_settings")
        if not target.get("original_password_backup"):
            raise AccountError("admin.password.error.no_backup")
        db.execute(
            "UPDATE users SET password = original_password_backup, original_password_backup = NULL, "
            "force_password_change = 0 WHERE id = ?",
            (target["id"],),
        )
        auth.revoke_sessions(target["id"])
    emit("user.password_reset", user=get_user(target["id"]), actor_id=_acting_id(actor))


def delete_user(actor: dict[str, Any], target: dict[str, Any]) -> None:
    with db.transaction():
        actor, target = _current_accounts(actor, target)
        _require_other(actor, target, "admin.users.error.self_delete")
        accounts.delete(target, deleted_by=_acting_id(actor))


def toggle_chat(actor: dict[str, Any], target: dict[str, Any]) -> bool:
    """Flip chat access; returns True when chat is now disabled."""
    with db.transaction():
        actor, target = _current_accounts(actor, target)
        disabled = not target.get("chat_disabled")
        db.execute("UPDATE users SET chat_disabled = ? WHERE id = ?", (int(disabled), target["id"]))
    _audit("user.chat_disabled" if disabled else "user.chat_enabled", actor, target)
    return disabled


def change_flags(actor: dict[str, Any], target: dict[str, Any], form: core_flags.AccountForm) -> None:
    """Change an account's internal flags and name.

    Any administrator, for any account: they change nothing about the account, so the hierarchy that
    protects owners and other administrators does not apply.
    """
    with db.transaction():
        actor, target = _current_accounts(actor, target, manageable=False)
        changes = flags.store.change(target["id"], form)
    if changes.made:
        flags.created(changes.made)
    if changes.added or changes.removed:
        _audit("user.flags_changed", actor, target, **{
            key: ", ".join(names) for key, names in (("added", changes.added), ("removed", changes.removed)) if names})
    if changes.renamed:
        _audit("user.internal_name_changed", actor, target)


def toggle_superuser(actor: dict[str, Any], target: dict[str, Any]) -> bool:
    """Grant or revoke superuser status; returns the new state."""
    with db.transaction():
        actor, target = _current_accounts(actor, target, manageable=False)
        if not is_superuser(actor):
            raise AccountError("admin.users.error.superuser_only")
        _require_other(actor, target, "admin.users.error.own_superuser")
        enabled = not is_superuser(target)
        db.execute("UPDATE users SET is_superuser = ? WHERE id = ?", (int(enabled), target["id"]))
    _audit("user.superuser_granted" if enabled else "user.superuser_revoked", actor, target)
    return enabled


def revoke_session(actor: dict[str, Any], target: dict[str, Any], session_id: str | None = None) -> int:
    """End one session of *target*, or all of them."""
    with db.transaction():
        actor, target = _current_accounts(actor, target)
        if session_id is None:
            own = actor["id"] == target["id"]
            count = auth.revoke_sessions(target["id"], except_session_id=auth.current_session_id() if own else None)
        else:
            count = db.execute(
                "UPDATE user_sessions SET revoked_at = ? WHERE id = ? AND user_id = ? AND revoked_at IS NULL",
                (now_sql(), session_id, target["id"]),
            ).rowcount
    if count:
        _audit("user.sessions_revoked", actor, target, sessions=count)
    return count


# SQL condition on ``users``: the accounts every administrator may manage (users and editors).
BELOW_ADMINISTRATORS_SQL = "(is_superuser = 0 AND role IN ('user', 'editor'))"


def _manageable_sql(actor: dict[str, Any]) -> tuple[str, list[Any]]:
    """SQL condition on ``users`` matching the accounts :func:`protection_error` lets *actor* change."""
    if not is_top(actor):
        return f"(id = ? OR {BELOW_ADMINISTRATORS_SQL})", [actor["id"]]
    return "(id = ? OR (is_superuser = 0 AND role IN ('user', 'editor', 'admin')))", [actor["id"]]


def mass_logout(actor: dict[str, Any]) -> int:
    """Sign out everyone the administrator may manage, except the administrator's current session.

    Owners, superusers and (for a plain administrator) other administrators
    are left alone: the same hierarchy as every other account action.
    """
    session_id = auth.current_session_id()
    with db.transaction():
        actor, _ = _current_accounts(actor, actor, manageable=False)
        condition, manageable = _manageable_sql(actor)
        params: list[Any] = [now_sql()]
        extra = ""
        if session_id:
            extra = " AND id != ?"
            params.append(session_id)
        count = db.execute(
            f"UPDATE user_sessions SET revoked_at = ? WHERE revoked_at IS NULL{extra} "
            f"AND user_id IN (SELECT id FROM users WHERE {condition})",
            [*params, *manageable],
        ).rowcount
    record("sessions.mass_logout", actor_id=_acting_id(actor), details={"sessions": count})
    return count


def start_impersonation(actor: dict[str, Any], target: dict[str, Any]) -> None:
    if auth.is_impersonating():
        raise AccountError("admin.impersonate.error.nested")
    with db.transaction():
        actor, target = _current_accounts(actor, target, manageable=False)
        error = impersonation_error(actor, target)
        if error:
            raise AccountError(error)
        log_id = db.insert("impersonation_logs",
                           {"admin_id": actor["id"], "target_user_id": target["id"], "started_at": now_sql()})
        auth.start_impersonation(target, log_id)
    _audit("user.impersonation_started", actor, target, role=target["role"])


# Attribution and history clean-up


def deattribute_all(actor: dict[str, Any], target: dict[str, Any]) -> int:
    with db.transaction():
        actor, target = _current_accounts(actor, target)
        count = db.execute("UPDATE page_history SET edited_by = NULL WHERE edited_by = ?", (target["id"],)).rowcount
        db.execute("UPDATE pages SET last_edited_by = NULL WHERE last_edited_by = ?", (target["id"],))
    _audit("user.attributions_removed", actor, target, edits=count)
    return count


def reattribute_all(actor: dict[str, Any], target: dict[str, Any], recipient: dict[str, Any]) -> int:
    if recipient["id"] == target["id"]:
        raise AccountError("admin.attributions.error.same_user")
    with db.transaction():
        actor, target = _current_accounts(actor, target)
        actor, recipient = _current_accounts(actor, recipient)
        count = db.execute("UPDATE page_history SET edited_by = ? WHERE edited_by = ?",
                           (recipient["id"], target["id"])).rowcount
        db.execute("UPDATE pages SET last_edited_by = ? WHERE last_edited_by = ?", (recipient["id"], target["id"]))
    _audit("user.attributions_moved", actor, target, edits=count, to=recipient["username"])
    return count


def delete_role_history(actor: dict[str, Any], target: dict[str, Any], entry_id: int | None = None) -> int:
    # Not one's own: the history is how others see who promoted themselves.
    _require_other(actor, target, "admin.attributions.error.own_history")
    with db.transaction():
        actor, target = _current_accounts(actor, target)
        if entry_id is None:
            count = db.execute("DELETE FROM role_history WHERE user_id = ?", (target["id"],)).rowcount
        else:
            count = db.execute("DELETE FROM role_history WHERE id = ? AND user_id = ?",
                               (entry_id, target["id"])).rowcount
            if not count:
                raise AccountError("admin.attributions.error.entry_not_found")
    # The role history is gone; this entry keeps the fact that it was removed.
    _audit("user.role_history_deleted", actor, target, entries=count)
    return count


def release_name(actor: dict[str, Any], target: dict[str, Any],
                 username: str) -> tuple[str, dict[str, Any] | None]:
    """Release a former name reserved for *target* (:func:`accounts.release_name`)."""
    with db.transaction():
        actor, target = _current_accounts(actor, target)
        return accounts.release_name(target, username, released_by=_acting_id(actor))


# A person's own permissions: changes to what their role gives


@dataclass
class Access:
    """A person's own permissions as the admin form shows them."""

    customized: bool  # the person has changes of their own (keys or category lists)
    keys: frozenset[str]  # what they hold, their own changes included
    start: frozenset[str]  # what their role (custom role or base role defaults) gives
    read_restricted: bool  # their own category settings
    read_ids: frozenset[int]
    write_restricted: bool
    write_ids: frozenset[int]

    @property
    def changed(self) -> frozenset[str]:
        """Keys where the person differs from their role."""
        return self.keys ^ self.start


def _grants(user: dict[str, Any]) -> perms.Grants:
    role = user.get("role") or "user"
    return perms.load_grants(db, user, auth.role_defaults(role) if role in perms.BASE_ROLES else None)


def user_access(user: dict[str, Any]) -> Access:
    grants = _grants(user)
    rows = db.all("SELECT access_type, restricted FROM user_category_access WHERE user_id = ?", (user["id"],))
    restricted = {row["access_type"]: bool(row["restricted"]) for row in rows}
    cats = db.all("SELECT category_id, access_type FROM user_allowed_categories WHERE user_id = ?", (user["id"],))
    own_keys = bool(db.scalar("SELECT 1 FROM user_permissions WHERE user_id = ? LIMIT 1", (user["id"],)))

    def listed(access_type: str) -> frozenset[int]:
        if not restricted.get(access_type):
            return frozenset()
        return frozenset(c["category_id"] for c in cats if c["access_type"] == access_type)

    return Access(own_keys or any(restricted.values()), grants.keys, grants.start,
                  restricted.get("read", False), listed("read"), restricted.get("write", False), listed("write"))


#: What the summary of a person's access lists for each kind of content, in this order.
SUMMARY_VERBS = {
    "pages": ("page.create", "page.edit_own", "page.edit_all", "page.delete_own", "page.delete_all"),
    "kanban": ("kanban.create", "kanban.edit_own", "kanban.edit_all", "kanban.delete_all"),
    "canvas": ("canvas.create", "canvas.edit_own", "canvas.edit_all", "canvas.delete_all"),
}


def access_summary(user: dict[str, Any]) -> dict[str, Any]:
    """What *user* can do, in a few plain lines for their admin page (from :func:`permissions.load_grants`).

    ``read`` and ``write`` are None for every category, else the names of the
    categories; ``content`` lists, per kind of content, the keys of
    :data:`SUMMARY_VERBS` the person holds (pages always, boards and canvases
    while their feature is on and the person may open them); ``added`` and
    ``removed`` are their own changes to what their role gives.
    """
    from ...registry import is_enabled
    from ..pages import categories

    grants = _grants(user)
    if grants.is_admin:
        return {"admin": True}

    def holds(key: str) -> bool:
        return perms.grants_permission(grants, key, is_enabled)

    names = {c["id"]: c["name"] for c in categories.all_categories()}

    def listed(ids: Any) -> list[str]:
        return sorted((names[i] for i in ids if i in names), key=str.casefold)

    readable = perms.readable_category_ids(grants)
    content = {"pages": [key for key in SUMMARY_VERBS["pages"] if holds(key)]}
    for kind in ("kanban", "canvas"):
        if holds(f"{kind}.view"):
            content[kind] = [key for key in SUMMARY_VERBS[kind] if holds(key)]
    return {
        "admin": False,
        "custom_role": grants.source == "custom_role",
        "personal": grants.personal,
        "reads_pages": holds("page.view_all"),
        "read": None if readable is None else listed(readable),
        "write": listed(grants.write.allowed) if grants.write.restricted else None,
        "content": content,
        "added": sorted(grants.keys - grants.start),
        "removed": sorted(grants.start - grants.keys),
        "chat_disabled": grants.chat_disabled,
    }


def existing_category_ids(values: list[str]) -> list[int]:
    wanted = {number for number in map(ascii_int, values) if number is not None}
    if not wanted:
        return []
    known = set(db.column("SELECT id FROM categories"))
    return sorted(wanted & known)


def _require_overridable(actor: dict[str, Any], target: dict[str, Any]) -> None:
    require_manageable(actor, target)
    if target["role"] not in perms.BASE_ROLES:
        raise AccountError("admin.permissions.error.admin_target")


def _write_access(user_id: str, access_type: str, restricted: bool, category_ids: list[int]) -> None:
    """A person's own category list for *access_type* (none when *restricted* is false)."""
    db.execute("DELETE FROM user_allowed_categories WHERE user_id = ? AND access_type = ?", (user_id, access_type))
    if not restricted:
        db.execute("DELETE FROM user_category_access WHERE user_id = ? AND access_type = ?", (user_id, access_type))
        return
    db.execute(
        "INSERT INTO user_category_access (user_id, access_type, restricted) VALUES (?, ?, 1) "
        "ON CONFLICT(user_id, access_type) DO UPDATE SET restricted = 1",
        (user_id, access_type),
    )
    db.executemany(
        "INSERT OR IGNORE INTO user_allowed_categories (user_id, category_id, access_type) VALUES (?, ?, ?)",
        [(user_id, category_id, access_type) for category_id in category_ids],
    )


def store_key_changes(user_id: str, changes: dict[str, bool]) -> None:
    """Replace a person's own permission changes (``{key: granted}``)."""
    db.execute("DELETE FROM user_permissions WHERE user_id = ?", (user_id,))
    db.executemany("INSERT INTO user_permissions (user_id, permission_key, granted) VALUES (?, ?, ?)",
                   [(user_id, key, int(granted)) for key, granted in sorted(changes.items())])


def describe_changes(changes: dict[str, bool]) -> str:
    """``+page.edit_all -chat.dm``: a person's own changes for the audit log."""
    return " ".join(("+" if granted else "-") + key for key, granted in sorted(changes.items()))


def save_overrides(actor: dict[str, Any], target: dict[str, Any], *, keys: list[str], read_restricted: bool,
                   read_ids: list[int], write_restricted: bool, write_ids: list[int]) -> None:
    with db.transaction():
        actor, target = _current_accounts(actor, target)
        _require_overridable(actor, target)
        granted = perms.sanitize(target["role"], keys)
        changes = perms.changes_for(target["role"], granted, _grants(target).start)
        store_key_changes(target["id"], changes)
        _write_access(target["id"], "read", read_restricted, read_ids)
        _write_access(target["id"], "write", write_restricted, write_ids)
    _audit("user.permissions_changed", actor, target, permissions=" ".join(sorted(granted)),
           changes=describe_changes(changes),
           read_categories=sorted(read_ids) if read_restricted else "all",
           write_categories=sorted(write_ids) if write_restricted else "all")


def grant(actor: dict[str, Any], target: dict[str, Any], *, keys: Iterable[str] = (),
          categories: Iterable[int] = ()) -> dict[str, list[Any]]:
    """Add *keys* (with the keys they need) and writing in *categories* to *target*'s own changes.

    Nothing else about the person changes: the rest keeps following their
    role (base role defaults or custom role). A category is added to their
    own write list, which adds to a custom role's limit. Runs in the caller's
    transaction when there is one; returns what was added.
    """
    keys, categories = sorted(keys), sorted(categories)
    with db.transaction():
        actor, target = _current_accounts(actor, target)
        _require_overridable(actor, target)
        start = _grants(target).start
        changes = {row["permission_key"]: bool(row["granted"]) for row in db.all(
            "SELECT permission_key, granted FROM user_permissions WHERE user_id = ?", (target["id"],))}
        for key in perms.with_implications(keys):
            if key in start:
                if changes.get(key) is False:
                    del changes[key]
            else:
                changes[key] = True
        store_key_changes(target["id"], changes)
        if categories:
            db.execute("INSERT INTO user_category_access (user_id, access_type, restricted) VALUES (?, 'write', 1) "
                       "ON CONFLICT(user_id, access_type) DO UPDATE SET restricted = 1", (target["id"],))
            db.executemany("INSERT OR IGNORE INTO user_allowed_categories (user_id, category_id, access_type) "
                           "VALUES (?, ?, 'write')", [(target["id"], category_id) for category_id in categories])
    return {"keys": keys, "categories": categories}


def reset_overrides(actor: dict[str, Any], target: dict[str, Any]) -> None:
    with db.transaction():
        actor, target = _current_accounts(actor, target)
        _require_overridable(actor, target)
        clear_overrides(target["id"])
    _audit("user.permissions_reset", actor, target)


# Automatic clean-up


def delete_expired_signups(denied_hours: int, pending_hours: int) -> int:
    """Delete denied accounts after *denied_hours* and unreviewed ones after *pending_hours* (0: never).

    Each account is checked again inside the transaction that deletes it, so
    one approved (or denied later) since the candidates were listed is kept.
    """
    clauses = ["(approval_status = 'denied' AND denied_at IS NOT NULL AND denied_at <= ?)"]
    params: list[Any] = [to_sql(utcnow() - timedelta(hours=max(denied_hours, 0)))]
    if pending_hours > 0:
        clauses.append("(approval_status = 'pending' AND created_at <= ?)")
        params.append(to_sql(utcnow() - timedelta(hours=pending_hours)))
    expired = " OR ".join(clauses)
    deleted = 0
    for user_id in db.column(f"SELECT id FROM users WHERE {expired}", params):
        with db.transaction():
            user = db.one(f"SELECT * FROM users WHERE id = ? AND ({expired})", [user_id, *params])
            if user is None:
                continue
            accounts.delete(user, emit_event=False)
        emit("user.deleted", user=user, deleted_by=None)
        deleted += 1
    return deleted
