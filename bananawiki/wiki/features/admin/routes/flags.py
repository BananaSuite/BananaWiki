"""Internal flags: /admin/flags…, and the flags and internal name of one account."""

from __future__ import annotations

from typing import Any

from flask import abort, redirect, render_template, request, url_for

from .....core.flags import COLORS, AccountForm
from .... import auth
from ....accounts import AccountError
from .. import flags, service
from ..blueprint import bp
from .common import actor, back, refuse, target_or_404


def _flag_or_404(flag_id: int) -> dict[str, Any]:
    flag = flags.store.get(flag_id)
    if flag is None:
        abort(404)
    return flag


def _list(form: Any = None):
    """The flags and the form for a new one, with what was typed when it was refused."""
    return render_template("admin/flags.html", flags=flags.store.all(), colors=COLORS, form=form or {})


@bp.get("/admin/flags", endpoint="flags")
@auth.admin_required
def flag_list():
    return _list()


@bp.post("/admin/flags")
@auth.admin_required
def create_flag():
    try:
        flag = flags.create(request.form)
    except AccountError as error:
        refuse(error)
        return _list(request.form), 400
    auth.flash_t("admin.flags.created", "success", name=flag["name"])
    return redirect(url_for("admin.flags"))


@bp.route("/admin/flags/<int:flag_id>", methods=["GET", "POST"])
@auth.admin_required
def edit_flag(flag_id: int):
    flag = _flag_or_404(flag_id)
    if request.method == "POST":
        try:
            flags.update(flag, request.form)
        except AccountError as error:
            refuse(error)
            return render_template("admin/flag_edit.html", flag=flag, values=request.form, colors=COLORS), 400
        auth.flash_t("admin.flags.updated", "success")
        return redirect(url_for("admin.flags"))
    return render_template("admin/flag_edit.html", flag=flag, values=flag, colors=COLORS)


@bp.post("/admin/flags/<int:flag_id>/delete")
@auth.admin_required
def delete_flag(flag_id: int):
    flag = _flag_or_404(flag_id)
    try:
        flags.delete(flag)
    except AccountError as error:
        refuse(error)
    else:
        auth.flash_t("admin.flags.deleted", "success", name=flag["name"])
    return redirect(url_for("admin.flags"))


@bp.post("/admin/users/<string:user_id>/flags")
@auth.admin_required
def user_flags(user_id: str):
    target = target_or_404(user_id)
    try:
        service.change_flags(actor(), target, AccountForm.from_form(request.form))
    except AccountError as error:
        refuse(error)
    else:
        auth.flash_t("admin.flags.user_changed", "success", username=target["username"])
    return back("admin.user_detail", user_id=target["id"])
