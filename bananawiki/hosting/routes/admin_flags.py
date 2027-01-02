"""Portal admin → Accounts → **Internal flags** (:mod:`..flags`): the flags, and the flags and
internal name of one account."""

from __future__ import annotations

from typing import Any

from flask import abort, redirect, render_template, request, url_for

from ...core.flags import COLORS, AccountForm
from .. import auth, flags
from ..errors import ServiceError
from ..limits import rate_limit
from .admin import _account_or_404, _done, bp
from .common import account, flash_error


def _flag_or_404(flag_id: int) -> dict[str, Any]:
    flag = flags.store.get(flag_id)
    if flag is None:
        abort(404)
    return flag


def _sent() -> tuple[str | None, str | None, str | None]:
    return request.form.get("name"), request.form.get("description"), request.form.get("color")


def _list(form: Any = None):
    """The flags and the form for a new one, with what was typed when it was refused."""
    return render_template("hosting/admin/flags.html", flags=flags.store.all(), colors=COLORS, form=form or {})


@bp.get("/admin/flags")
@auth.admin_required
def flags_page():
    return _list()


@bp.post("/admin/flags/create")
@auth.admin_required
@rate_limit(30)
def create_flag():
    try:
        flag = flags.store.create(*_sent())
    except ServiceError as error:
        flash_error(error)
        return _list(request.form), 400
    _done("hosting.flags.created", name=flag["name"])
    return redirect(url_for("admin.flags_page"))


def _edit(flag: dict[str, Any], values: Any):
    return render_template("hosting/admin/flag.html", flag=flag, values=values, colors=COLORS)


@bp.get("/admin/flags/<int:flag_id>")
@auth.admin_required
def flag_page(flag_id: int):
    flag = _flag_or_404(flag_id)
    return _edit(flag, flag)


@bp.post("/admin/flags/<int:flag_id>/edit")
@auth.admin_required
@rate_limit(30)
def edit_flag(flag_id: int):
    flag = _flag_or_404(flag_id)
    try:
        flags.store.update(flag_id, *_sent())
    except ServiceError as error:
        flash_error(error)
        return _edit(flag, request.form), 400
    _done("hosting.flags.updated")
    return redirect(url_for("admin.flags_page"))


@bp.post("/admin/flags/<int:flag_id>/delete")
@auth.admin_required
@rate_limit(30)
def delete_flag(flag_id: int):
    flag = _flag_or_404(flag_id)
    try:
        flags.delete(flag, actor_id=account()["id"])
    except ServiceError as error:
        flash_error(error)
    else:
        _done("hosting.flags.deleted", name=flag["name"])
    return redirect(url_for("admin.flags_page"))


@bp.post("/admin/accounts/<account_id>/flags")
@auth.admin_required
@rate_limit(60)
def account_flags(account_id: str):
    target = _account_or_404(account_id)
    if target["deleted_at"]:
        abort(404)
    try:
        flags.change(account_id, AccountForm.from_form(request.form), actor_id=account()["id"])
    except ServiceError as error:
        flash_error(error)
    else:
        _done("hosting.flags.account_changed", username=target["username"])
    return redirect(url_for("admin.account_page", account_id=account_id) + "#internal-flags")
