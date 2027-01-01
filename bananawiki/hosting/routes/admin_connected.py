"""Portal admin → an account → **Connected accounts** (:mod:`..connected`): its accounts in the wikis and apps,
creating one without a password, disconnecting and deleting. Apps answer within seconds: the page asks for the
section again (:func:`connected_refresh`) until nothing waits."""

from __future__ import annotations

from typing import Any

from flask import abort, flash, jsonify, redirect, render_template, request, url_for

from .. import auth, connected, oauth_apps
from ..errors import ServiceError
from ..i18n import t
from ..limits import rate_limit
from ..runtime import RuntimeFailure
from .admin import _account_or_404, bp, connected_context
from .common import account, flash_error


def _target(account_id: str) -> dict[str, Any]:
    target = _account_or_404(account_id)
    if target["deleted_at"]:
        abort(404)
    return target


def _back(account_id: str):
    return redirect(url_for("admin.account_page", account_id=account_id) + "#connected")


def _try(account_id: str, action):
    """Run *action*, which returns the message to show; say why when it was refused."""
    try:
        flash(action(), "success")
    except ServiceError as error:
        flash_error(error)
    except RuntimeFailure as error:
        flash(t(f"hosting.runtime.{error.code}"), "error")
    return _back(account_id)


@bp.post("/admin/accounts/<account_id>/connected/refresh")
@auth.admin_required
@rate_limit(90)
def connected_refresh(account_id: str):
    """Ask the apps which account this one has there, where the answer is old, and return the section; with
    ``poll``, in how many seconds to ask again (0: nothing is waiting). Without scripts, back to the page."""
    target = _target(account_id)
    waiting = connected.refresh(target, force=request.form.get("force") == "1")
    if "application/json" not in (request.headers.get("Accept") or ""):
        return _back(account_id)
    html = render_template("hosting/admin/_connected.html", target=target, **connected_context(target))
    return jsonify({"html": html, "poll": connected.POLL_SECONDS if waiting else 0})


@bp.post("/admin/accounts/<account_id>/connected/wikis")
@auth.admin_required
@rate_limit(20)
def connected_wiki_create(account_id: str):
    target, form = _target(account_id), request.form

    def create() -> str:
        inst, name = connected.create_in_wiki(
            target, form.get("wiki") or "", form.get("username") or "", role=form.get("role") or "user",
            similar=form.get("similar") == "1", notify=form.get("notify") == "1", actor=account())
        return t("hosting.connected.created", username=name, name=inst["subdomain"])

    return _try(account_id, create)


@bp.post("/admin/accounts/<account_id>/connected/wikis/<instance_id>/disconnect")
@auth.admin_required
@rate_limit(20)
def connected_wiki_disconnect(account_id: str, instance_id: str):
    target, delete = _target(account_id), _deletes()

    def disconnect() -> str:
        name, username = connected.disconnect_wiki(target, instance_id, delete=delete, actor=account())
        return t("hosting.connected.deleted" if delete else "hosting.connected.unlinked", username=username, name=name)

    return _try(account_id, disconnect)


@bp.post("/admin/accounts/<account_id>/connected/apps/<app_id>")
@auth.admin_required
@rate_limit(20)
def connected_app_create(account_id: str, app_id: str):
    target, form = _target(account_id), request.form

    def create() -> str:
        app = connected.create_in_app(target, app_id, form.get("username") or "", similar=form.get("similar") == "1",
                                      notify=form.get("notify") == "1", actor=account())
        return t("hosting.connected.asked_create", name=app["name"])

    return _try(account_id, create)


@bp.post("/admin/accounts/<account_id>/connected/apps/<app_id>/disconnect")
@auth.admin_required
@rate_limit(20)
def connected_app_disconnect(account_id: str, app_id: str):
    target, delete = _target(account_id), _deletes()

    def disconnect() -> str:
        name, username = connected.disconnect_app(target, app_id, delete=delete, actor=account())
        return t("hosting.connected.asked_delete" if delete else "hosting.connected.asked_unlink",
                 username=username, name=name)

    return _try(account_id, disconnect)


def _deletes() -> bool:
    """The dialog's choice: ``keep`` (the account stays there, disconnected) or ``delete``. Nothing else will do."""
    choice = request.form.get("then")
    if choice not in ("keep", "delete"):
        abort(400)
    return choice == "delete"


@bp.post("/admin/apps/<app_id>/accounts")
@auth.admin_required
@rate_limit(20)
def app_manage_accounts(app_id: str):
    app = oauth_apps.get(app_id)
    if app is None:
        abort(404)
    on = request.form.get("manages_accounts") == "1"
    connected.set_managed(app, on, actor_id=account()["id"])
    flash(t("hosting.admin.apps.accounts_on" if on else "hosting.admin.apps.accounts_off", app=app["name"]), "success")
    return redirect(url_for("admin.app_page", app_id=app_id))


__all__: list[str] = []
