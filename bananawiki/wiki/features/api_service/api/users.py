"""Accounts (administrators, ``users`` scope).

Usernames and passwords follow the account forms (``accounts.py``). Changes
go through the administration service (``features/admin/service.py``), so
the web interface's hierarchy applies: superusers and owners are changed only
by themselves, other administrators only by an owner or a superuser. Role
changes and suspensions are recorded (``role_history``, ``suspension_audit``)
and announced (``user.role_changed``, ``user.suspended``) as in the web
interface. The last administrator cannot be demoted, suspended or deleted,
and a password change signs the account out everywhere and revokes its API
tokens. Changing the caller's own password needs its current password
(``current_password``), as on the account page and counted against the same
attempt limit: a token must not become the account's password. No call
creates an owner or a superuser.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from flask import g, request

from .....core.json import loads as safe_json_loads
from .... import accounts, settings
from ....db import db
from ...access_requests import service as access_requests
from ...admin import service as admin_service
from ...users import service as users_service
from .. import serialize, tokens
from ..errors import ApiError, flag, from_service, invalid, items, json_body, page_window, window_fields
from . import bp, caller, ok, require_admin, requires

MAX_BULK_USERS = 20
NEW_USER_ROLES = ("user", "editor", "admin")
PROTECTION_ERRORS = frozenset({"admin.users.error.protected", "admin.users.error.owner_only_self",
                               "admin.users.error.admin_needs_owner"})


def _target(user_id: str) -> dict[str, Any]:
    target = accounts.by_id(user_id)
    if target is None:
        raise ApiError(404, "user_not_found")
    return target


def _admins() -> int:
    return int(db.scalar("SELECT COUNT(*) FROM users WHERE role IN ('admin', 'owner')", default=0))


def _check_modifiable(target: dict[str, Any]) -> None:
    """The administrators' hierarchy of the web interface (``admin.service.protection_error``)."""
    if admin_service.protection_error(caller(), target):
        raise ApiError(403, "protected_account")


def _service(action: Callable[..., Any], target: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
    """Run an administration service call as the caller; a refusal becomes an API error."""
    try:
        return action(caller(), target, *args, **kwargs)
    except accounts.AccountError as error:
        if error.key in PROTECTION_ERRORS:
            raise ApiError(403, "protected_account") from None
        raise from_service(error) from None


def _password(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise invalid("password", "required")
    return value


def _check_current_password(value: Any) -> None:
    """The caller's own password, counted against the same budget as on the account page (429 when used up)."""
    if not isinstance(value, str) or not value:
        raise ApiError(403, "current_password_required")
    try:
        right = users_service.password_ok(caller(), value)
    except users_service.ProfileError as error:
        raise from_service(error, 429) from None
    if not right:
        raise ApiError(403, "current_password_wrong")


def prehash_passwords(body: bytes) -> dict[tuple[str, str], str]:
    """Hashes of the new accounts' passwords in a request body, computed before the request takes the
    database's write lock (an ``Idempotency-Key`` request holds it for the whole view).

    Entries whose password the policy refuses are left out: the view then
    refuses them as it would anyway.
    """
    try:
        # As every other API body: bounded depth, so a deeply nested one is refused (400) by the view.
        data = safe_json_loads(body or b"{}")
    except (TypeError, ValueError):
        return {}
    entries = data.get("users") if isinstance(data, dict) and isinstance(data.get("users"), list) else [data]
    hashes: dict[tuple[str, str], str] = {}
    for item in entries[:MAX_BULK_USERS]:
        if not isinstance(item, dict):
            continue
        username, password = item.get("username"), item.get("password")
        if isinstance(username, str) and isinstance(password, str) and password.strip():
            try:
                hashes[(username, password)] = accounts.hash_new_password(password, username=username.strip())
            except accounts.AccountError:
                continue
    return hashes


def _create(item: dict[str, Any]) -> dict[str, Any]:
    role = item.get("role") or "user"
    if role not in NEW_USER_ROLES:
        raise invalid("role", "choice", options=", ".join(NEW_USER_ROLES))
    if not isinstance(item.get("username"), str):
        raise invalid("username", "required")
    extra = {"intro_required": 1} if settings.get("new_user_intro_enabled") else None
    password = _password(item.get("password"))
    ready = (g.get("api_password_hashes") or {}).get((item["username"], password))
    try:
        return accounts.create(item["username"], password, role=role, extra=extra, password_hash=ready,
                               force_password_change=bool(item.get("force_password_change")))
    except accounts.AccountError as error:
        raise from_service(error, 409 if error.key == "auth.error.username_taken" else 400) from None


@bp.get("/users")
@requires("users")
def list_users():
    require_admin()
    limit, offset = page_window()
    rows = db.all("SELECT * FROM users ORDER BY username COLLATE NOCASE, id LIMIT ? OFFSET ?", (limit + 1, offset))
    return ok(users=[serialize.user(row) for row in rows[:limit]], **window_fields(limit, offset, len(rows)))


@bp.get("/users/<user_id>")
@requires("users")
def get_user(user_id: str):
    require_admin()
    return ok(user=serialize.user(_target(user_id)))


@bp.post("/users")
@requires("users", write=True)
def create_user():
    require_admin()
    return ok(201, user=serialize.user(_create(json_body())))


create_user._api_prehash_passwords = prehash_passwords  # type: ignore[attr-defined]


@bp.post("/users/bulk")
@requires("users", write=True)
def bulk_create_users():
    """At most 20 accounts per request: each password hash costs noticeable CPU."""
    require_admin()
    entries = items(json_body(), "users", MAX_BULK_USERS)
    if not entries:
        raise invalid("users", "required")
    if not all(isinstance(item, dict) for item in entries):
        raise invalid("users", "object")
    created, errors = [], []
    for item in entries:
        try:
            created.append(serialize.user(_create(item)))
        except ApiError as error:
            payload = error.payload()
            name = item.get("username") if isinstance(item.get("username"), str) else ""
            errors.append({"username": name, "error": payload["error"], "code": payload["code"]})
    return ok(201 if created else 200, created=created, errors=errors)


bulk_create_users._api_prehash_passwords = prehash_passwords  # type: ignore[attr-defined]


@bp.put("/users/<user_id>")
@requires("users", write=True)
def update_user(user_id: str):
    """Everything is checked before anything changes; each change then runs as in the web interface."""
    require_admin()
    target = _target(user_id)
    _check_modifiable(target)
    data = json_body()
    own = target["id"] == caller()["id"]
    last_admin = target["role"] in ("admin", "owner") and _admins() <= 1
    role = None
    if "role" in data:
        role = data["role"]
        if role == "owner":
            raise ApiError(403, "cannot_assign_owner")
        if role not in NEW_USER_ROLES:
            raise invalid("role", "choice", options=", ".join(NEW_USER_ROLES))
        if target["role"] == "owner" and role != "owner":
            raise ApiError(403, "protected_account")
        if last_admin and role not in ("admin", "owner"):
            raise ApiError(400, "last_admin")
        if role == target["role"]:
            role = None
        elif own:
            raise ApiError(400, "cannot_change_own_role")
    suspended = None
    if "suspended" in data:
        suspended = flag(data["suspended"], "suspended")
        if suspended and (last_admin or own):
            raise ApiError(400, "last_admin" if last_admin else "cannot_suspend_self")
        if suspended == bool(target["suspended"]):
            suspended = None
    api_access = None
    if "api_access_enabled" in data:
        api_access = flag(data["api_access_enabled"], "api_access_enabled")
    new_password = None
    if "password" in data and not (isinstance(data["password"], str) and not data["password"].strip()):
        new_password = _password(data["password"])
        if own:
            _check_current_password(data.get("current_password"))
        try:
            accounts.validate_password(new_password, username=target["username"], email=target.get("email"))
        except accounts.AccountError as error:
            raise from_service(error) from None
    payload: dict[str, Any] = {}
    if role is not None:
        target = _service(admin_service.change_role, target, role)
    if suspended:
        _service(admin_service.suspend, target, until=None, label="permanent", reason="", reason_visible=False,
                 time_visible=False)
    elif suspended is False:
        _service(admin_service.unsuspend, target)
    if api_access is not None:
        tokens.set_api_access(target, api_access)
    if new_password is not None:
        payload["api_tokens_revoked"] = tokens.revoke_all_for_user(target["id"])
        if own:
            # The administration service leaves one's own password to the account settings.
            try:
                from ...auth import hosting_passwords

                closed = hosting_passwords.own_refusal(target)
                if closed:
                    raise accounts.AccountError(closed)
                accounts.set_password(target["id"], new_password, expected_password_hash=caller()["password"])
            except accounts.AccountError as error:
                raise from_service(error) from None
        else:
            _service(admin_service.reset_password, _target(user_id), new_password, require_change=False,
                     keep_original=False)
    return ok(user=serialize.user(_target(user_id)), **payload)


@bp.delete("/users/<user_id>")
@requires("users", write=True)
def delete_user(user_id: str):
    require_admin()
    target = _target(user_id)
    if target.get("is_superuser") or target["role"] == "owner":
        raise ApiError(403, "protected_account")
    if target["id"] == caller()["id"]:
        raise ApiError(400, "cannot_delete_self")
    _check_modifiable(target)
    if target["role"] == "admin" and _admins() <= 1:
        raise ApiError(400, "last_admin")
    _service(admin_service.delete_user, target)
    return ok(deleted=True, id=target["id"])


# Requests for edit access (see features/access_requests): listed, approved and declined as on
# Admin → People → Access requests, with the same rules.

ACCESS_REQUEST_STATUSES = ("pending", "approved", "declined", "all")


def _access_request(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"], "user_id": row["user_id"], "username": row["username"], "scope": row["scope"],
        "category_id": row["category_id"], "category_name": row.get("category_name"),
        "page_slug": row.get("page_slug"), "message": row["message"], "status": row["status"],
        "created_at": serialize.iso(row["created_at"]), "decided_by": row.get("decided_by"),
        "decided_at": serialize.iso(row.get("decided_at")),
    }


def _decide(request_id: int, decide: Callable[..., Any]) -> Any:
    row = access_requests.get(request_id)
    if row is None:
        raise ApiError(404, "access_request_not_found")
    if row["status"] != "pending":
        raise ApiError(409, "already_decided")
    target = _target(row["user_id"])
    _check_modifiable(target)
    try:
        return decide(caller(), request_id)
    except access_requests.RequestError as error:
        raise from_service(error) from None


@bp.get("/access-requests")
@requires("users")
def list_access_requests():
    require_admin()
    status = request.args.get("status", "pending")
    if status not in ACCESS_REQUEST_STATUSES:
        raise invalid("status", "choice", options=", ".join(ACCESS_REQUEST_STATUSES))
    limit, offset = page_window()
    where = "" if status == "all" else "WHERE r.status = ?"
    rows = db.all(f"{access_requests.SELECT} {where} ORDER BY r.id DESC LIMIT ? OFFSET ?",
                  ([] if status == "all" else [status]) + [limit + 1, offset])
    return ok(access_requests=[_access_request(row) for row in rows[:limit]],
              **window_fields(limit, offset, len(rows)))


@bp.post("/access-requests/<int:request_id>/approve")
@requires("users", write=True)
def approve_access_request(request_id: int):
    require_admin()
    granted = _decide(request_id, access_requests.approve)
    return ok(access_request=_access_request(access_requests.get(request_id)),
              granted={"permissions": granted["keys"], "write_categories": granted["categories"]})


@bp.post("/access-requests/<int:request_id>/decline")
@requires("users", write=True)
def decline_access_request(request_id: int):
    require_admin()
    _decide(request_id, access_requests.decline)
    return ok(access_request=_access_request(access_requests.get(request_id)))
