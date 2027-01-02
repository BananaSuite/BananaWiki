"""Platform administration: accounts, wikis, apps, settings, banners, merges, archives."""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shutil
import tempfile
from io import BytesIO
from pathlib import Path
from typing import Any

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from markupsafe import Markup

from ...core import downloads, eggs
from ...core import flags as core_flags
from ...core.timeutil import now_sql, sql_in
from ...core.web import one_line
from .. import (
    accounts,
    acting,
    attention,
    auth,
    banners,
    collaborators,
    connected,
    domains,
    easter,
    events,
    features,
    flags,
    instances,
    invites,
    merges,
    notifications,
    oauth,
    oauth_apps,
    settings,
    urls,
)
from ..db import db
from ..errors import ServiceError
from ..i18n import t, tn
from ..limits import confirm_password, rate_limit
from ..runtime import RuntimeFailure
from .common import (
    account,
    admin_back,
    back,
    flash_error,
    int_field,
    seconds_from_form,
    suspension_from_form,
    utc_from_input,
)
from .dashboard import export_instance, stream_file

bp = Blueprint("admin", __name__)
log = logging.getLogger("bananawiki.hosting.routes.admin")
_UPLOAD_ID = re.compile(r"^[A-Za-z0-9_-]{16,96}$")


def _dashboard():
    return redirect(url_for("admin.dashboard"))


def _account_list():
    return redirect(url_for("admin.account_list"))


def _wiki_list():
    return redirect(url_for("admin.wiki_list"))


def _account_or_404(account_id: str) -> dict[str, Any]:
    target = accounts.get(account_id)
    if target is None:
        abort(404)
    return target


def _instance_or_404(instance_id: str) -> dict[str, Any]:
    inst = instances.get(instance_id)
    if inst is None:
        abort(404)
    if (request.method not in ("GET", "HEAD") and request.endpoint != "admin.terminate_instance"
            and inst["status"] != "terminated" and not instances.provisioning_ready(inst)):
        abort(409)
    return inst


def _done(key: str, **values: Any) -> None:
    flash(tn(key, values["count"], **values) if "count" in values else t(key, **values), "success")


TWO_STEP_NAMES_SHOWN = 20  # a flash message lives in the session cookie


def _two_step_off(inst: dict[str, Any]) -> None:
    """Name the accounts whose two-step verification a new wiki made from another one turned off."""
    names = inst.get("two_step_off") or []
    if names:
        listed = ", ".join(names[:TWO_STEP_NAMES_SHOWN]) + (" …" if len(names) > TWO_STEP_NAMES_SHOWN else "")
        flash(tn("hosting.admin.two_step_off", len(names), slug=inst["subdomain"], names=listed), "warning")


# Overview


@bp.get("/admin")
@auth.admin_required
def dashboard():
    wikis = instances.admin_list()
    stats = instances.platform_stats()
    # An expired wiki keeps its container state but is offline: as on the owner's dashboard, it is not
    # counted as running (or stopped).
    for status in ("running", "stopped"):
        stats[status] = sum(1 for inst in wikis if inst["status"] == status and not inst.get("expired"))
    return render_template(
        "hosting/admin/dashboard.html", stats=stats, pending=accounts.pending(),
        feature_queue=features.pending_queue(), main_wikis=[inst for inst in wikis if inst.get("is_main")],
        storage=_storage_protection(), firewall=_host_firewall(),
        attention_entries=attention.items(account(), with_oldest=True),
    )


@bp.get("/admin/accounts")
@auth.admin_required
def account_list():
    """Every account, or those with an internal flag or with neither flag nor internal name (``flag``), with bulk
    deletion, account creation and the invite codes."""
    shown, wanted = flags.store.add_to(accounts.all_accounts()), core_flags.choice(request.args.get("flag"))
    if wanted == core_flags.UNKNOWN:
        shown = [row for row in shown if not (row["flags"] or row["internal_name"])]
    elif wanted:
        shown = [row for row in shown if any(flag["id"] == wanted for flag in row["flags"])]
    return render_template(
        "hosting/admin/accounts.html", accounts=shown, signup_mode=settings.signup_mode(),
        signup_approval=settings.approval_required(), invites=invites.list_all(),
        flags=flags.store.all(), flag_filter=wanted, flags_in_use=flags.store.in_use(),
    )


@bp.get("/admin/wikis")
@auth.admin_required
def wiki_list():
    """Every wiki, with the bulk actions."""
    return render_template("hosting/admin/wikis.html", instances=instances.admin_list())


def _storage_protection() -> dict[str, Any]:
    """Whether wikis get hard per-wiki storage quotas (BW_HOSTING_TENANT_QUOTAS); ``{}`` when the runtime cannot say."""
    try:
        value = instances.runtime().storage_protection()
    except Exception:  # noqa: BLE001 - the dashboard renders whatever the runtime does
        log.warning("The storage protection could not be read", exc_info=True)
        return {}
    return value if isinstance(value, dict) else {}


def _host_firewall() -> dict[str, Any]:
    """The latest check of the host firewall for tenant containers; ``{}`` when the runtime cannot say."""
    try:
        value = instances.runtime().host_firewall()
    except Exception:  # noqa: BLE001 - the dashboard renders whatever the runtime does
        log.warning("The host firewall state could not be read", exc_info=True)
        return {}
    return value if isinstance(value, dict) else {}


@bp.get("/admin/attention", endpoint="attention")
@auth.admin_required
def attention_page():
    """What waits for administrators is listed on the Overview; this address (in emails and docs) leads there."""
    return redirect(url_for("admin.dashboard") + "#attention")


@bp.post("/admin/notifications/test")
@auth.admin_required
@rate_limit(5, 3600)
def send_test_email():
    ok, reason = notifications.send_test(account())
    if ok:
        _done("hosting.attention.test_sent", address=account()["email"])
    else:
        flash(t(f"hosting.attention.test_failed.{reason}", t("hosting.attention.test_failed.other")), "error")
    return redirect(url_for("admin.settings_page", open="notifications") + "#notifications")


@bp.get("/admin/moderation")
@auth.admin_required
def moderation():
    return render_template("hosting/admin/moderation.html",
                           events=events.recent(request.args.get("type"), request.args.get("id")))


# Accounts


@bp.get("/admin/accounts/<account_id>")
@auth.admin_required
def account_page(account_id: str):
    target = _account_or_404(account_id)
    remaining = accounts.deletion_remaining(target)
    owned = [{**inst, "original_slug": urls.original_slug(inst["subdomain"]) or inst["subdomain"]}
             for inst in db.all("SELECT * FROM instances WHERE account_id = ? ORDER BY created_at DESC", (account_id,))]
    return render_template("hosting/admin/account.html", target=target, owned=owned,
                           history=accounts.suspension_history(account_id),
                           events=events.recent("account", account_id, 50),
                           deletion_remaining=remaining,
                           deletion_at=sql_in(seconds=remaining) if remaining is not None else None,
                           domain_policy=settings.custom_domains_policy(), domains_configured=domains.configured(),
                           email_removable=accounts.email_removable(),
                           flags=flags.store.all(), target_flags=flags.store.of(account_id),
                           internal_name=flags.store.name_of(account_id),
                           can_act=not auth.impersonating() and acting.may_act_as(account(), target),
                           act_minutes=acting.minutes(), act_app_signin=acting.app_signin_enabled(),
                           connections=connected.connections(account_id), choices=_planned(target),
                           **connected_context(target))


def _planned(target: dict[str, Any]) -> dict[str, str]:
    """What a scheduled deletion does with single connected accounts, by key."""
    return connected.load_choices(target.get("pending_deletion_choices"))


def connected_context(target: dict[str, Any]) -> dict[str, Any]:
    """What ``hosting/admin/_connected.html`` shows, beside its ``target``."""
    return {"wikis": connected.wikis(target["id"]), "apps": connected.apps(target["id"]),
            "oauth_on": oauth.enabled(), "wiki_roles": connected.WIKI_ROLES}


@bp.post("/admin/accounts/create")
@auth.admin_required
@rate_limit(20)
def create_account():
    try:
        accounts.check_new_password(request.form.get("password") or "", request.form.get("confirm_password") or "")
        created = accounts.create(request.form.get("username") or "", request.form.get("password") or "",
                                  is_admin=bool(request.form.get("is_admin")), email=request.form.get("email") or "")
    except ServiceError as error:
        flash_error(error)
        return _account_list()
    events.record("account", created["id"], "account.created_by_admin", account()["id"])
    _done("hosting.admin.account_created", username=created["username"])
    return _account_list()


def _not_self(target: dict[str, Any]) -> None:
    if target["id"] == account()["id"]:
        raise ServiceError("hosting.admin.not_on_self")


@bp.post("/admin/accounts/<account_id>/toggle-admin")
@auth.admin_required
@rate_limit(20)
def toggle_admin(account_id: str):
    target = _account_or_404(account_id)
    try:
        _not_self(target)
        if target["deleted_at"] or target["approval_status"] != "approved":
            raise ServiceError("hosting.admin.not_approved")
        promote = not target["is_admin"]
        accounts.set_admin(account_id, promote)
        events.record("account", account_id, "account.admin." + ("granted" if promote else "revoked"), account()["id"])
        renamed = instances.apply_owner_role(account_id, promote, actor_id=account()["id"])
    except ServiceError as error:
        flash_error(error)
        return back(url_for("admin.account_page", account_id=account_id))
    _done("hosting.admin.admin_granted" if promote else "hosting.admin.admin_revoked", username=target["username"])
    if renamed:
        flash(tn("hosting.admin.apex_converted", renamed), "info")
    return back(url_for("admin.account_page", account_id=account_id))


@bp.post("/admin/accounts/<account_id>/impersonate")
@auth.admin_required
@rate_limit(10)
def impersonate(account_id: str):
    """Act as an account: the administrator's password (or two-step code) again (see :mod:`..acting`)."""
    target = _account_or_404(account_id)
    if auth.impersonating():
        flash(t("hosting.admin.already_impersonating"), "error")
        return _dashboard()
    admin = account()
    if not acting.may_act_as(admin, target):
        flash(t("hosting.admin.cannot_impersonate"), "error")
        return _dashboard()
    if not acting.confirm(admin, request.form.get("current_password") or "", request.form.get("code") or ""):
        flash(t("hosting.admin.act_confirm_wrong"), "error")
        return redirect(url_for("admin.account_page", account_id=account_id) + "#act")
    auth.start_impersonation(target)
    _done("hosting.admin.impersonating", username=target["username"])
    return redirect(url_for("dashboard.dashboard"))


@bp.post("/admin/stop-impersonating")
@auth.exempt(*auth.GATES)
@rate_limit(10)
def stop_impersonating():
    if not auth.impersonating():
        flash(t("hosting.admin.not_impersonating"), "error")
        return redirect(url_for("dashboard.dashboard"))
    auth.stop_impersonation()
    _done("hosting.admin.impersonation_stopped")
    return _dashboard()


# The activity log says whether the account's accounts in the wikis and apps went with it.
_DELETED_EVENT = {"keep": "account.deleted", "delete": "account.deleted_everywhere"}


def _terminate_or_transfer(target: dict[str, Any], transfer_to: str) -> None:
    accounts.check_deletable(target["id"])
    if transfer_to:
        recipient = accounts.active_by_username(transfer_to)
        if recipient is None or recipient["id"] == target["id"]:
            raise ServiceError("hosting.accounts.not_found")
        for inst in instances.deletable_wikis(target["id"], transfer=True):
            instances.move_to_owner(inst, recipient, actor_id=account()["id"])
        return
    instances.terminate_all(target["id"], actor_id=account()["id"])


@bp.route("/admin/accounts/<account_id>/delete", methods=["GET", "POST"])
@auth.admin_required
@rate_limit(10)
def delete_account(account_id: str):
    """Delete an account. The page asks about its wikis only when it owns some, and about its accounts in
    the wikis and apps only when it has some: an account with neither is just deleted."""
    target = _account_or_404(account_id)
    if request.method == "GET":
        return render_template("hosting/admin/delete_account.html", target=target,
                               owned=instances.owned_by(account_id), connections=connected.connections(account_id))
    try:
        _not_self(target)
        transfer_to = (request.form.get("transfer_username") or "").strip() \
            if request.form.get("instance_action") == "transfer" else ""
        _terminate_or_transfer(target, transfer_to)
        address, username = target["email"], target["username"]
        linked, choices = connected.choices_from_form(request.form, account_id)
        named = ", ".join(item["name"] for item in connected.connections(account_id) if choices.get(item["key"]) == "delete")
        accounts.delete(account_id, linked=linked, choices=choices)
        events.record("account", account_id, _DELETED_EVENT[linked], account()["id"],
                      f"Also deleted in: {named}" if named else "")
    except ServiceError as error:
        flash_error(error)
        return redirect(url_for("admin.delete_account", account_id=account_id))
    # The emptied row goes at once unless a terminated wiki still needs its owner (maintenance does the rest).
    accounts.purge_tombstones()
    if address and request.form.get("notify_user"):
        notifications.send(address, "account_deleted", username=username)
    _done("hosting.admin.account_deleted", username=username)
    return _account_list()


@bp.post("/admin/accounts/bulk-delete")
@auth.admin_required
@rate_limit(5)
def bulk_delete_accounts():
    """Delete every selected account on its own; the ones refused or failing are counted and the rest go on."""
    done = failed = 0
    linked = accounts.linked_choice(request.form.get("linked_accounts"))
    for account_id in request.form.getlist("account_ids")[:200]:
        target = accounts.get(account_id)
        if target is None or target["id"] == account()["id"] or target["deleted_at"]:
            continue
        try:
            _terminate_or_transfer(target, "")
            accounts.delete(account_id, linked=linked)
            events.record("account", account_id, _DELETED_EVENT[linked], account()["id"])
            done += 1
        except ServiceError:
            failed += 1
        except Exception:  # noqa: BLE001 - one account must not abort the others
            log.exception("Bulk deletion of account %s failed", one_line(account_id))
            failed += 1
    accounts.purge_tombstones()
    _done("hosting.admin.accounts_deleted", count=done)
    if failed:
        flash(tn("hosting.admin.accounts_not_deleted", failed), "error")
    return _account_list()


@bp.post("/admin/accounts/<account_id>/schedule-deletion")
@auth.admin_required
@rate_limit(10)
def schedule_deletion(account_id: str):
    target = _account_or_404(account_id)
    try:
        _not_self(target)
        main = instances.owns_main_wiki(account_id)
        if main:  # deleting the account would end that wiki: move it or take the mark away first
            raise ServiceError("hosting.accounts.owns_main_wiki", slug=main)
        seconds = seconds_from_form("deletion") or 86400
        reason = (request.form.get("deletion_reason") or "").strip()
        linked, choices = connected.choices_from_form(request.form, account_id)
        accounts.schedule_deletion(account_id, seconds, reason, account()["id"], linked=linked, choices=choices)
    except ServiceError as error:
        flash_error(error)
        return back(url_for("admin.account_page", account_id=account_id))
    if request.form.get("notify_user"):
        notifications.notify_account(target, "deletion_scheduled", reason=reason, hours=round(seconds / 3600, 1))
    _done("hosting.admin.deletion_scheduled", username=target["username"])
    return back(url_for("admin.account_page", account_id=account_id))


@bp.post("/admin/accounts/<account_id>/cancel-deletion")
@auth.admin_required
@rate_limit(10)
def cancel_deletion(account_id: str):
    target = _account_or_404(account_id)
    accounts.cancel_deletion(account_id, account()["id"])
    _done("hosting.admin.deletion_cancelled", username=target["username"])
    return back(url_for("admin.account_page", account_id=account_id))


@bp.post("/admin/accounts/<account_id>/suspend")
@auth.admin_required
@rate_limit(20)
def suspend_account(account_id: str):
    target = _account_or_404(account_id)
    try:
        _not_self(target)
        if target["is_admin"] and accounts.count_active_admins(exclude=account_id) == 0:
            raise ServiceError("hosting.admin.last_admin")
        until, label = suspension_from_form()
        reason = (request.form.get("suspend_reason") or "").strip()
        reason_visible = request.form.get("suspend_reason_visible") == "1"
        time_visible = request.form.get("suspend_time_visible") == "1"
        accounts.suspend(account_id, until=until, reason=reason, reason_visible=reason_visible,
                         time_visible=time_visible, actor_id=account()["id"], duration_label=label)
        if request.form.get("suspend_instances") == "1":
            instances.suspend_with_account(account_id, actor_id=account()["id"], until=until, reason=reason,
                                           reason_visible=reason_visible, time_visible=time_visible)
    except ServiceError as error:
        flash_error(error)
        return back(url_for("admin.account_page", account_id=account_id))
    # The account's wikis stop being routed now, not at the next maintenance pass.
    instances.sync_routes()
    if request.form.get("notify_user", "1") != "0":
        notifications.notify_account(target, "account_suspended", reason=reason if reason_visible else "",
                                     until=until if time_visible and until else "")
    _done("hosting.admin.account_suspended", username=target["username"])
    return back(url_for("admin.account_page", account_id=account_id))


@bp.post("/admin/accounts/<account_id>/unsuspend")
@auth.admin_required
@rate_limit(20)
def unsuspend_account(account_id: str):
    target = _account_or_404(account_id)
    accounts.unsuspend(account_id, actor_id=account()["id"])
    restored = kept = held = 0
    if request.form.get("unsuspend_instances") == "1":
        restored, kept, held = instances.unsuspend_with_account(account_id, actor_id=account()["id"])
    instances.sync_routes()
    if request.form.get("notify_user", "1") != "0":
        notifications.notify_account(target, "account_restored")
    _done("hosting.admin.account_unsuspended", username=target["username"], count=restored)
    if kept:
        flash(tn("hosting.admin.wikis_stay_suspended", kept), "info")
    if held:
        flash(tn("hosting.admin.wikis_stay_storage_suspended", held), "info")
    return back(url_for("admin.account_page", account_id=account_id))


@bp.post("/admin/accounts/<account_id>/edit")
@auth.admin_required
@rate_limit(30)
def edit_account(account_id: str):
    target = _account_or_404(account_id)
    username = (request.form.get("new_username") or "").strip() or target["username"]
    email = (request.form.get("new_email") or "").strip().lower()
    password = request.form.get("new_password") or ""
    try:
        if target["deleted_at"]:
            raise ServiceError("hosting.accounts.not_found")
        email_changed = False
        if username != target["username"] or (email and email != (target["email"] or "")):
            email_changed = accounts.update_identity(target, username=username, email=email or target["email"],
                                                     email_required=False, by_admin=True)
        if password:
            accounts.check_new_password(password, request.form.get("confirm_password") or "")
            accounts.set_password(account_id, password, actor_id=account()["id"], reason="Password set by an administrator")
        events.record("account", account_id, "account.edited", account()["id"])
    except ServiceError as error:
        flash_error(error)
        return back(url_for("admin.account_page", account_id=account_id))
    if email_changed and notifications.verification_required():
        notifications.send_verification(accounts.get(account_id), ignore_cooldown=True)  # type: ignore[arg-type]
    if email_changed:
        notifications.email_changed(target, target["email"] or "", by_account=False)
    if password:
        notifications.password_changed(account_id, by_account=False)
    _done("hosting.admin.account_edited", username=username)
    return back(url_for("admin.account_page", account_id=account_id))


@bp.post("/admin/accounts/<account_id>/flag-email")
@auth.admin_required
@rate_limit(20)
def flag_email(account_id: str):
    target = _account_or_404(account_id)
    try:
        accounts.flag_email(target, reason=(request.form.get("reason") or "").strip(),
                            reason_visible=request.form.get("reason_visible") == "1",
                            replacement=(request.form.get("new_email") or "").strip(), actor_id=account()["id"])
    except ServiceError as error:
        flash_error(error)
        return back(url_for("admin.account_page", account_id=account_id))
    _done("hosting.admin.email_flagged", username=target["username"])
    return back(url_for("admin.account_page", account_id=account_id))


@bp.post("/admin/accounts/<account_id>/unflag-email")
@auth.admin_required
@rate_limit(20)
def unflag_email(account_id: str):
    target = _account_or_404(account_id)
    accounts.clear_email_flag(account_id)
    _done("hosting.admin.email_unflagged", username=target["username"])
    return back(url_for("admin.account_page", account_id=account_id))


@bp.post("/admin/accounts/<account_id>/remove-email")
@auth.admin_required
@rate_limit(20)
def remove_email(account_id: str):
    """Take the account's address away; it stays without one while Settings → Email does not require one."""
    target = _account_or_404(account_id)
    try:
        if target["deleted_at"]:
            raise ServiceError("hosting.accounts.not_found")
        address = accounts.remove_email(target, actor_id=account()["id"])
    except ServiceError as error:
        flash_error(error)
        return back(url_for("admin.account_page", account_id=account_id))
    notifications.email_changed(target, address, by_account=False)  # only a confirmed address hears of it
    _done("hosting.admin.email_removed", username=target["username"])
    return back(url_for("admin.account_page", account_id=account_id))


@bp.post("/admin/accounts/<account_id>/approve")
@auth.admin_required
@rate_limit(20)
def approve_account(account_id: str):
    target = _account_or_404(account_id)
    reason = request.form.get("decision_reason") or ""
    try:
        if not accounts.approve(account_id, account()["id"], reason):
            raise ServiceError("hosting.admin.not_awaiting")
    except ServiceError as error:
        flash_error(error)
        return back(url_for("admin.dashboard"))
    notifications.notify_account(target, "account_approved", reason=reason.strip())
    _done("hosting.admin.approved", username=target["username"])
    return back(url_for("admin.dashboard"))


@bp.post("/admin/accounts/<account_id>/deny")
@auth.admin_required
@rate_limit(20)
def deny_account(account_id: str):
    target = _account_or_404(account_id)
    reason = request.form.get("decision_reason") or ""
    try:
        if not accounts.deny(account_id, account()["id"], reason):
            raise ServiceError("hosting.admin.not_awaiting")
    except ServiceError as error:
        flash_error(error)
        return back(url_for("admin.dashboard"))
    notifications.notify_account(target, "account_denied", reason=reason.strip())
    _done("hosting.admin.denied", username=target["username"])
    return back(url_for("admin.dashboard"))


# Sign-up gating


@bp.post("/admin/signup-mode")
@auth.admin_required
@rate_limit(20)
def signup_mode():
    """Change the sign-up mode alone (the form before 1.7 and scripts; Settings → Sign-ups has the full form).

    The approval box stays as it is: choosing another mode never ends
    approval behind the administrator's back, nor approves anyone unasked.
    The old mode "approval" turns it on (``settings.parse_signup_mode``).
    """
    parsed = settings.parse_signup_mode(request.form.get("signup_mode") or "")
    if parsed is None:
        flash(t("hosting.admin.invalid_signup_mode"), "error")
        return _account_list()
    mode, forced = parsed
    before = dict(settings.load(fresh=True))
    try:
        _change_signups(mode, 1 if forced or settings.flag("hosting_activation_required") else 0)
    except _ConfirmPending as pending:
        return _confirm_pending(pending.count, url_for("admin.signup_mode"), url_for("admin.account_list"))
    _record_settings_change(before)
    _done("hosting.admin.signup_mode_saved", mode=t(f"hosting.signup_mode.{mode}"))
    return _account_list()


@bp.post("/admin/invites/create")
@auth.admin_required
@rate_limit(20)
def create_invite():
    try:
        expires = utc_from_input((request.form.get("expires_at") or "").strip())
        row = invites.create(account()["id"], note=request.form.get("note") or "",
                             max_uses=int_field("max_uses", 1, minimum=1, maximum=1000),
                             expires_at=expires, code=(request.form.get("custom_code") or "").strip() or None)
    except ServiceError as error:
        flash_error(error)
        return _account_list()
    _done("hosting.admin.invite_created", code=row["code"])
    return _account_list()


@bp.post("/admin/invites/<int:invite_id>/delete")
@auth.admin_required
@rate_limit(20)
def delete_invite(invite_id: int):
    if invites.delete(invite_id):
        _done("hosting.admin.invite_deleted")
    else:
        flash(t("hosting.invites.invalid"), "error")
    return _account_list()


# Wikis


@bp.get("/admin/instances/<instance_id>/manage")
@bp.get("/admin/instances/<instance_id>")
@auth.admin_required
def instance(instance_id: str):
    return _render_instance(_instance_or_404(instance_id))


def _render_instance(inst: dict[str, Any], status: int = 200, settings_form: dict[str, str] | None = None):
    """The wiki's administration page; *settings_form*: what was typed in its settings, shown again after an error."""
    instance_id = inst["id"]
    runtime_spec = instances.spec(inst, with_policy=False)
    users, total, quarantined, snapshots = [], 0, False, []
    try:
        if inst["status"] != "terminated":
            users, total = instances.runtime().list_users(runtime_spec, limit=200)
        quarantined = instances.runtime().plugins_quarantined(runtime_spec)
        snapshots = instances.runtime().list_plugin_snapshots(runtime_spec)
    except (RuntimeFailure, ValueError):
        pass
    return render_template(
        "hosting/admin/instance.html", instance=instances.describe(inst), owner=accounts.get(inst["account_id"]),
        users=users, users_total=total, quarantined=quarantined, snapshots=snapshots,
        history=instances.suspension_history(instance_id), upload_policy=instances.upload_policy(inst),
        feature_history=features.history(instance_id), domain=domains.binding(instance_id),
        domain_reason=domains.permission(inst), domains_configured=domains.configured(),
        events=events.recent("instance", instance_id, 50), collaborators=collaborators.list_for(instance_id),
        settings_form=settings_form, platform_storage_mb=instances.cfg().limits.storage_limit_mb,
        platform_upload_mb=int(settings.get("global_wiki_upload_max_size_mb", 100) or 100),
    ), status


def _instance_action(instance_id: str, action, success_key: str):
    inst = _instance_or_404(instance_id)
    try:
        action(inst)
        _done(success_key, slug=urls.original_slug(inst["subdomain"]) or inst["subdomain"])
    except ServiceError as error:
        flash_error(error)
    return admin_back(instance_id)


def _actor() -> str:
    return account()["id"]


@bp.post("/admin/instances/<instance_id>/stop")
@auth.admin_required
@rate_limit(20)
def stop_instance(instance_id: str):
    return _instance_action(instance_id, lambda i: instances.stop(i, actor_id=_actor(), allow_suspended=True),
                            "hosting.instances.stopped")


@bp.post("/admin/instances/<instance_id>/restart")
@auth.admin_required
@rate_limit(20)
def restart_instance(instance_id: str):
    def act(inst):
        if inst["status"] == "running":
            instances.restart(inst, actor_id=_actor())
        else:
            instances.start(inst, actor_id=_actor(), allow_suspended=True)

    return _instance_action(instance_id, act, "hosting.instances.started")


@bp.post("/admin/instances/<instance_id>/force-restart")
@auth.admin_required
@rate_limit(10)
def force_restart(instance_id: str):
    return _instance_action(instance_id, lambda i: instances.restart(i, actor_id=_actor()), "hosting.instances.started")


@bp.post("/admin/instances/<instance_id>/main")
@auth.admin_required
@rate_limit(10)
def set_main(instance_id: str):
    """Mark a wiki as a main wiki of the platform, or take the mark away."""
    on = request.form.get("main") == "1"
    return _instance_action(instance_id, lambda i: instances.set_main(i, on, actor_id=_actor()),
                            "hosting.main.set_done" if on else "hosting.main.unset_done")


@bp.post("/admin/instances/<instance_id>/extend")
@auth.admin_required
@rate_limit(20)
def extend(instance_id: str):
    def act(inst):
        seconds = seconds_from_form("extra")
        if seconds < 1:
            raise ServiceError("hosting.form.invalid_number")
        instances.shift_expiry(inst, seconds, actor_id=_actor())

    return _instance_action(instance_id, act, "hosting.admin.expiry_changed")


@bp.post("/admin/instances/<instance_id>/shorten-expiry")
@auth.admin_required
@rate_limit(20)
def shorten(instance_id: str):
    def act(inst):
        seconds = seconds_from_form("shorten")
        if seconds < 1:
            raise ServiceError("hosting.form.invalid_number")
        instances.shift_expiry(inst, -seconds, actor_id=_actor())

    return _instance_action(instance_id, act, "hosting.admin.expiry_changed")


@bp.post("/admin/instances/<instance_id>/set-expiry")
@auth.admin_required
@rate_limit(20)
def set_expiry(instance_id: str):
    def act(inst):
        value = utc_from_input((request.form.get("expiry_datetime") or "").strip())
        if not value:
            raise ServiceError("hosting.form.invalid_datetime")
        instances.set_expiry(inst, value, actor_id=_actor())

    return _instance_action(instance_id, act, "hosting.admin.expiry_changed")


@bp.post("/admin/instances/<instance_id>/make-indefinite")
@auth.admin_required
@rate_limit(20)
def make_indefinite(instance_id: str):
    return _instance_action(instance_id, lambda i: instances.set_expiry(
        i, None if (i.get("domain_mode") or "hosting") == "apex" else sql_in(days=instances.ADMIN_EXPIRY_DAYS),
        actor_id=_actor()), "hosting.admin.expiry_changed")


@bp.post("/admin/instances/<instance_id>/terminate")
@auth.admin_required
@rate_limit(20)
def terminate_instance(instance_id: str):
    inst = _instance_or_404(instance_id)
    try:
        instances.terminate(inst, actor_id=_actor(), reason="admin")
    except ServiceError as error:
        flash_error(error)
        return admin_back(instance_id)
    if request.form.get("notify_user"):
        notifications.notify_account(accounts.get(inst["account_id"]), "instance_terminated", slug=inst["subdomain"])
    _done("hosting.instances.terminated_done", slug=inst["subdomain"])
    return admin_back(instance_id)


@bp.post("/admin/instances/<instance_id>/restore")
@auth.admin_required
@rate_limit(10)
def restore_instance(instance_id: str):
    def act(inst):
        days = int_field("extend_days", 0, minimum=0, maximum=36500)
        instances.restore(inst, actor_id=_actor(), extend_days=days or None)

    return _instance_action(instance_id, act, "hosting.admin.restored")


@bp.post("/admin/instances/<instance_id>/delete-terminated")
@auth.admin_required
@rate_limit(10)
def delete_terminated(instance_id: str):
    inst = _instance_or_404(instance_id)
    try:
        instances.hard_delete(inst, actor_id=_actor())
        _done("hosting.admin.instance_deleted")
    except ServiceError as error:
        flash_error(error)
        return admin_back(instance_id)
    return _wiki_list()


@bp.post("/admin/instances/<instance_id>/grace-suspend")
@auth.admin_required
@rate_limit(20)
def grace_suspend(instance_id: str):
    return _grace_action(instance_id, True)


@bp.post("/admin/instances/<instance_id>/grace-unsuspend")
@auth.admin_required
@rate_limit(20)
def grace_unsuspend(instance_id: str):
    return _grace_action(instance_id, False)


def _grace_action(instance_id: str, suspended: bool):
    inst = _instance_or_404(instance_id)
    try:
        changed = instances.set_grace_suspended(inst, suspended, actor_id=_actor())
    except ServiceError as error:
        flash_error(error)
        return admin_back(instance_id)
    if suspended:
        _done("hosting.admin.grace_suspended" if changed else "hosting.admin.grace_already_suspended")
    else:
        _done("hosting.admin.grace_unsuspended" if changed else "hosting.admin.grace_not_suspended")
    return admin_back(instance_id)


@bp.post("/admin/instances/<instance_id>/suspend")
@auth.admin_required
@rate_limit(20)
def suspend_instance(instance_id: str):
    inst = _instance_or_404(instance_id)
    try:
        until, label = suspension_from_form()
        reason = (request.form.get("suspend_reason") or "").strip()
        instances.suspend(inst, actor_id=_actor(), until=until, reason=reason,
                          reason_visible=request.form.get("suspend_reason_visible") == "1",
                          time_visible=request.form.get("suspend_time_visible") == "1", duration_label=label)
    except ServiceError as error:
        flash_error(error)
        return admin_back(instance_id)
    if request.form.get("notify_user"):
        notifications.notify_account(accounts.get(inst["account_id"]), "instance_suspended", slug=inst["subdomain"],
                                     reason=reason if request.form.get("suspend_reason_visible") == "1" else "")
    _done("hosting.admin.instance_suspended", slug=inst["subdomain"])
    return admin_back(instance_id)


@bp.post("/admin/instances/<instance_id>/unsuspend")
@auth.admin_required
@rate_limit(20)
def unsuspend_instance(instance_id: str):
    inst = _instance_or_404(instance_id)
    try:
        instances.unsuspend(inst, actor_id=_actor())
    except ServiceError as error:
        flash_error(error)
        return admin_back(instance_id)
    notifications.notify_account(accounts.get(inst["account_id"]), "instance_unsuspended",
                                 slug=urls.original_slug(inst["subdomain"]) or inst["subdomain"])
    _done("hosting.admin.instance_unsuspended")
    # Maintenance suspends a wiki that is still over its limit again at its next pass: say so now.
    overrun = instances.storage_overrun(instances.get(instance_id) or inst)
    if overrun is not None:
        slug = urls.original_slug(inst["subdomain"]) or inst["subdomain"]
        flash(t("hosting.admin.unsuspended_over_quota", slug=slug, used=f"{overrun[0]:.1f}", limit=overrun[1]),
              "warning")
    return admin_back(instance_id)


@bp.post("/admin/instances/<instance_id>/transfer")
@auth.admin_required
@rate_limit(20)
def transfer_instance(instance_id: str):
    inst = _instance_or_404(instance_id)
    target = accounts.active_by_username((request.form.get("username") or "").strip())
    try:
        if target is None or target["approval_status"] != "approved":
            raise ServiceError("hosting.accounts.not_found")
        if target["id"] == inst["account_id"]:
            raise ServiceError("hosting.transfers.already_owner")
        notes = instances.move_to_owner(inst, target, actor_id=_actor())
    except ServiceError as error:
        flash_error(error)
        return admin_back(instance_id)
    _done("hosting.admin.transferred", username=target["username"])
    if "renamed" in notes:
        flash(tn("hosting.admin.apex_converted", 1), "info")
    return admin_back(instance_id)


@bp.post("/admin/instances/<instance_id>/rename")
@auth.admin_required
@rate_limit(20)
def rename_instance(instance_id: str):
    mode = request.form.get("domain_mode", "hosting")
    return _instance_action(instance_id, lambda i: instances.rename(
        i, request.form.get("subdomain") or "", mode if mode in urls.DOMAIN_MODES else "hosting", actor_id=_actor()),
        "hosting.admin.renamed")


@bp.post("/admin/instances/<instance_id>/duplicate")
@auth.admin_required
@rate_limit(5)
def duplicate_instance(instance_id: str):
    inst = _instance_or_404(instance_id)
    owner_name = (request.form.get("owner_username") or "").strip()
    if owner_name == "__self__":
        owner = account()
    elif owner_name:
        owner = accounts.active_by_username(owner_name)
    else:
        owner = accounts.get(inst["account_id"])
    try:
        if owner is None:
            raise ServiceError("hosting.accounts.not_found")
        mode = request.form.get("domain_mode", "hosting")
        copy = instances.duplicate(inst, owner, request.form.get("subdomain") or "",
                                   mode if mode in urls.DOMAIN_MODES else "hosting", actor_id=_actor())
    except ServiceError as error:
        flash_error(error)
        return admin_back(instance_id)
    _done("hosting.admin.duplicated", slug=copy["subdomain"])
    _two_step_off(copy)
    return redirect(url_for("admin.instance", instance_id=copy["id"]))


def _credentials(inst: dict[str, Any], username: str, password: str, kind: str):
    response = make_response(render_template("hosting/dashboard/credentials.html", instance=inst, username=username,
                                             password=password, kind=kind, url=urls.instance_url(inst)))
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.post("/admin/instances/<instance_id>/reset-password")
@auth.admin_required
@rate_limit(10)
def reset_instance_password(instance_id: str):
    inst = _instance_or_404(instance_id)
    try:
        username, password = instances.reset_admin_password(inst, actor_id=_actor())
    except ServiceError as error:
        flash_error(error)
        return admin_back(instance_id)
    return _credentials(inst, username, password, "password_reset")


@bp.post("/admin/instances/<instance_id>/reset-wiki")
@auth.admin_required
@rate_limit(5, 300)
def reset_wiki(instance_id: str):
    inst = _instance_or_404(instance_id)
    try:
        username, password = instances.reset_content(inst, actor_id=_actor())
    except ServiceError as error:
        flash_error(error)
        return admin_back(instance_id)
    return _credentials(inst, username, password, "reset")


def _storage_choice(form) -> str:
    """``platform``, ``none`` or ``custom``: the one storage-limit control, or what an older form sent (a "No
    storage limit" box and a number field, empty for the platform's limit)."""
    choice = (form.get("storage_limit") or "").strip()
    if choice in ("platform", "none", "custom"):
        return choice
    if form.get("unlimited") == "1":
        return "none"
    return "custom" if (form.get("storage_limit_mb") or "").strip() else "platform"


def _storage_limit_from(form) -> int | None:
    """The stored value: None for the platform's limit, 0 for none, else the megabytes typed."""
    choice = _storage_choice(form)
    if choice == "custom":
        return int_field("storage_limit_mb", minimum=1)
    return 0 if choice == "none" else None


def _upload_choice(form) -> str:
    """``platform`` or ``custom``: the one upload-size control, or an older form's "Use the platform default"."""
    choice = (form.get("upload_size") or "").strip()
    if choice in ("platform", "custom"):
        return choice
    inherit = form.get("inherit_upload_size") == "1" or not (form.get("upload_max_size_mb") or "").strip()
    return "platform" if inherit else "custom"


@bp.post("/admin/instances/<instance_id>/storage-limit")
@auth.admin_required
@rate_limit(20)
def storage_limit(instance_id: str):
    def act(inst):
        limit = 0 if _storage_choice(request.form) == "none" else int_field("storage_limit_mb", minimum=1)
        if not instances.set_storage_limit(inst, limit, actor_id=_actor()):
            raise ServiceError("hosting.instances.restart_failed")

    response = _instance_action(instance_id, act, "hosting.admin.limits_saved")
    _reopen_if_it_fits(instance_id)
    return response


def _reopen_if_it_fits(instance_id: str) -> None:
    """A wiki suspended only for storage that fits within its new limit reopens now, not at the next pass."""
    inst = instances.get(instance_id)
    if inst is not None and inst["status"] == "suspended":
        try:
            if instances.lift_storage_suspension(inst, actor_id=_actor()):
                _done("hosting.admin.storage_reopened")
        except (ServiceError, RuntimeFailure) as error:
            log.warning("Storage suspension of %s not lifted: %s", one_line(instance_id),
                        one_line(getattr(error, "key", error)))


@bp.post("/admin/instances/<instance_id>/upload-policy")
@auth.admin_required
@rate_limit(10)
def upload_policy(instance_id: str):
    def act(inst):
        inherit = _upload_choice(request.form) == "platform"
        size = None if inherit else int_field("upload_max_size_mb", minimum=1, maximum=2048)
        if not instances.set_upload_policy(inst, size, (request.form.get("upload_blocked_extensions") or "")[:2000],
                                           actor_id=_actor()):
            raise ServiceError("hosting.instances.restart_failed")

    return _instance_action(instance_id, act, "hosting.admin.limits_saved")


INSTANCE_SETTINGS_FIELDS = ("mode", "storage_limit", "storage_limit_mb", "unlimited", "upload_size",
                            "upload_max_size_mb", "inherit_upload_size", "upload_blocked_extensions")


@bp.post("/admin/instances/<instance_id>/settings")
@auth.admin_required
@rate_limit(20)
def instance_settings(instance_id: str):
    """The page's one Save: how members sign in, the storage limit and the upload policy.

    Every part is checked before any is stored, so a refused value stores nothing and the page comes back with
    what was typed. Only the parts that changed are stored, each with the event it has when saved on its own
    (``signin-mode``, ``storage-limit`` and ``upload-policy`` still save one part each), and the wiki restarts
    once for all of them. The storage limit and the largest upload are each one choice: the platform's
    default, a custom value, and for storage also no limit (stored as None, the megabytes, and 0).
    """
    inst = _instance_or_404(instance_id)
    form = {key: request.form.get(key) or "" for key in INSTANCE_SETTINGS_FIELDS}
    actor = _actor()
    try:
        if inst["status"] == "terminated":
            raise ServiceError("hosting.instances.terminated")
        mode = form["mode"].strip()
        if mode not in instances.SIGNIN_MODES:
            raise ServiceError("hosting.instances.signin_mode_invalid")
        form["storage_limit"], form["upload_size"] = _storage_choice(form), _upload_choice(form)
        limit = _storage_limit_from(form)
        size = None if form["upload_size"] == "platform" else int_field("upload_max_size_mb", minimum=1, maximum=2048)
        blocked = form["upload_blocked_extensions"][:2000]
        changed = {
            "mode": mode != (inst.get("platform_signin_mode") or ""),
            "limit": limit != inst.get("storage_limit_mb"),
            "upload": size != inst.get("upload_max_size_mb") or (
                instances.blocked_extensions(blocked) != (inst.get("upload_blocked_extensions") or "")),
        }
        if changed["mode"]:  # first: it is the one part that may still refuse ("platform" with nobody linked)
            instances.set_signin_mode(inst, mode, actor_id=actor, apply=False)
        if changed["limit"]:
            instances.set_storage_limit(inst, limit, actor_id=actor, apply=False)
        if changed["upload"]:
            instances.set_upload_policy(inst, size, blocked, actor_id=actor, apply=False)
    except ServiceError as error:
        flash_error(error)
        return _render_instance(inst, 400, settings_form=form)
    if any(changed.values()) and not instances.apply_policy(inst, actor_id=actor):
        flash(t("hosting.admin.instance_settings_restart_failed"), "error")
    else:
        _done("hosting.admin.settings_saved")
    if changed["limit"]:
        _reopen_if_it_fits(instance_id)
    return admin_back(instance_id)


def _runtime_call(instance_id: str, call, success_key: str, event: str | None = None):
    inst = _instance_or_404(instance_id)
    try:
        result = call(instances.runtime(), instances.spec(inst))
    except RuntimeFailure as error:
        flash(t(f"hosting.runtime.{error.code}"), "error")
        if event:
            events.record("instance", instance_id, event + ".failed", _actor(), error.code)
        return admin_back(instance_id)
    if event:
        events.record("instance", instance_id, event, _actor(), str(result or "")[:500])
    _done(success_key)
    return admin_back(instance_id)


@bp.post("/admin/instances/<instance_id>/users/set-password")
@auth.admin_required
@rate_limit(20)
def set_user_password(instance_id: str):
    username = (request.form.get("username") or "").strip()
    password = request.form.get("password") or ""
    role = request.form.get("role", "user")
    if not username or len(password) < 8 or role not in ("user", "editor", "admin", "owner"):
        flash(t("hosting.admin.invalid_wiki_user"), "error")
        return admin_back(instance_id)
    return _runtime_call(instance_id, lambda r, s: r.set_user_password(s, username, password, role),
                         "hosting.admin.wiki_user_saved", "wiki.user_password_set")


@bp.post("/admin/instances/<instance_id>/users/remove")
@auth.admin_required
@rate_limit(20)
def remove_user(instance_id: str):
    username = (request.form.get("username") or "").strip()
    return _runtime_call(instance_id, lambda r, s: r.remove_user(s, username), "hosting.admin.wiki_user_removed",
                         "wiki.user_removed")


@bp.post("/admin/instances/<instance_id>/quarantine-plugins")
@auth.admin_required
@rate_limit(3, 300)
def quarantine_plugins(instance_id: str):
    return _runtime_call(instance_id, lambda r, s: r.quarantine_plugins(s), "hosting.admin.plugins_quarantined",
                         "plugins.quarantined")


@bp.post("/admin/instances/<instance_id>/lift-plugin-quarantine")
@auth.admin_required
@rate_limit(3, 300)
def lift_quarantine(instance_id: str):
    return _runtime_call(instance_id, lambda r, s: r.lift_plugin_quarantine(s), "hosting.admin.quarantine_lifted",
                         "plugins.quarantine_lifted")


@bp.post("/admin/instances/<instance_id>/capture-plugin-snapshot")
@auth.admin_required
@rate_limit(5, 300)
def capture_snapshot(instance_id: str):
    return _runtime_call(instance_id, lambda r, s: r.capture_plugin_snapshot(s), "hosting.admin.snapshot_saved",
                         "plugins.snapshot_saved")


@bp.post("/admin/instances/<instance_id>/restore-plugin-snapshot")
@auth.admin_required
@rate_limit(2, 300)
def restore_snapshot(instance_id: str):
    name = (request.form.get("snapshot") or "").strip() or None
    return _runtime_call(instance_id, lambda r, s: r.restore_plugin_snapshot(s, name), "hosting.admin.snapshot_restored",
                         "plugins.snapshot_restored")


@bp.get("/admin/instances/<instance_id>/logs")
@auth.admin_required
@rate_limit(30)
def instance_logs(instance_id: str):
    inst = _instance_or_404(instance_id)
    name = request.args.get("log", "error.log")
    if name not in instances.LOG_NAMES:
        abort(400)
    try:
        tail = instances.runtime().logs(instances.spec(inst, with_policy=False), name)
    except RuntimeFailure as error:
        flash(t(f"hosting.runtime.{error.code}"), "error")
        return admin_back(instance_id)
    return render_template("hosting/admin/logs.html", instance=inst, name=name, tail=tail)


@bp.get("/admin/instances/<instance_id>/download")
@auth.admin_required
def download_instance_page(instance_id: str):
    """The download builds a whole archive: a link (or a HEAD) only leads to the wiki's page and its button."""
    return redirect(url_for("admin.instance", instance_id=_instance_or_404(instance_id)["id"]))


@bp.post("/admin/instances/<instance_id>/download")
@auth.admin_required
@downloads.place_first
@rate_limit(10)
def download_instance(instance_id: str):
    inst = _instance_or_404(instance_id)
    try:
        return export_instance(inst)
    except ServiceError as error:
        flash_error(error)
        return admin_back(instance_id)


@bp.post("/admin/instances/<instance_id>/features/<feature>/entitlement")
@auth.admin_required
@rate_limit(10)
def set_entitlement(instance_id: str, feature: str):
    if feature not in features.FEATURES or request.form.get("allowed") not in ("0", "1"):
        abort(400)
    allowed = request.form.get("allowed") == "1"

    def act(inst):
        if not features.set_entitlement(inst, feature, allowed, account()):
            raise ServiceError("hosting.instances.restart_failed")

    return _instance_action(instance_id, act, "hosting.admin.entitlement_saved")


@bp.post("/admin/instances/<instance_id>/toggle-public-wiki")
@auth.admin_required
@rate_limit(10)
def toggle_public(instance_id: str):
    def act(inst):
        if not features.set_entitlement(inst, "public_access", not inst.get("public_wiki_allowed"), account()):
            raise ServiceError("hosting.instances.restart_failed")

    return _instance_action(instance_id, act, "hosting.admin.entitlement_saved")


@bp.post("/admin/instances/<instance_id>/domain-permission")
@auth.admin_required
@rate_limit(20)
def domain_permission(instance_id: str):
    """Allow this one wiki a custom domain (approving the owner's request if one waits), or take that away."""
    inst = _instance_or_404(instance_id)
    try:
        features.set_entitlement(inst, "custom_domain", request.form.get("allowed") == "1", account())
        _done("hosting.admin.domain_permission_saved")
    except ServiceError as error:
        flash_error(error)
    return back(url_for("dashboard.instance_domain", instance_id=instance_id))


@bp.post("/admin/accounts/<account_id>/custom-domains")
@auth.admin_required
@rate_limit(20)
def account_custom_domains(account_id: str):
    """Let an account use custom domains while the policy allows selected accounts (or stop it)."""
    target = _account_or_404(account_id)
    if request.form.get("allowed") not in ("0", "1"):
        abort(400)
    if domains.set_account_permission(target, request.form.get("allowed") == "1", _actor()):
        instances.sync_routes()  # its wikis' domains answer, or stop answering, at once
    _done("hosting.admin.account_domains_saved", username=target["username"])
    return redirect(url_for("admin.account_page", account_id=account_id) + "#custom-domains")


@bp.post("/admin/instances/<instance_id>/signin-mode")
@auth.admin_required
@rate_limit(10)
def signin_mode_override(instance_id: str):
    """How members sign in to the wiki, over its administrators' choice (or back to them)."""
    inst = _instance_or_404(instance_id)
    try:
        applied = instances.set_signin_mode(inst, request.form.get("mode") or "", actor_id=_actor())
    except ServiceError as error:
        flash_error(error)
        return admin_back(instance_id)
    if applied:
        _done("hosting.admin.signin_mode_saved")
    else:
        flash(t("hosting.admin.signin_mode_saved_restart_failed"), "error")
    return admin_back(instance_id)


@bp.post("/admin/instances/<instance_id>/rotate-oauth-credentials")
@auth.admin_required
@rate_limit(10)
def rotate_oauth(instance_id: str):
    inst = _instance_or_404(instance_id)
    oauth.rotate_credentials(instance_id)
    events.record("instance", instance_id, "oauth.rotated", _actor())
    instances.apply_policy(inst, actor_id=_actor())
    _done("hosting.admin.oauth_rotated")
    return admin_back(instance_id)


def _admin_bulk(action, allowed: tuple[str, ...], key: str):
    """Apply *action* to every selected wiki on its own.

    A refusal counts as skipped. An unexpected error is logged and reported,
    and the wikis after it are still handled.
    """
    done = skipped = failed = 0
    for instance_id in request.form.getlist("instance_ids")[:500]:
        inst = instances.get(instance_id)
        if inst is None:
            continue
        if inst["status"] not in allowed:
            skipped += 1
            continue
        try:
            action(inst)
            done += 1
        except ServiceError:
            skipped += 1
        except Exception:  # noqa: BLE001 - one wiki must not abort the others
            log.exception("Bulk action on wiki %s failed", one_line(instance_id))
            failed += 1
    flash(t(key, done=done, skipped=skipped), "success")
    if failed:
        flash(tn("hosting.bulk.failed", failed), "error")
    return _wiki_list()


@bp.post("/admin/instances/bulk-stop")
@auth.admin_required
@rate_limit(10)
def bulk_stop():
    return _admin_bulk(lambda i: instances.stop(i, actor_id=_actor()), ("running",), "hosting.bulk.stopped")


@bp.post("/admin/instances/bulk-restart")
@auth.admin_required
@rate_limit(10)
def bulk_restart():
    return _admin_bulk(lambda i: instances.start(i, actor_id=_actor()), ("stopped",), "hosting.bulk.started")


@bp.post("/admin/instances/bulk-suspend")
@auth.admin_required
@rate_limit(10)
def bulk_suspend():
    return _admin_bulk(lambda i: instances.suspend(i, actor_id=_actor()), ("running", "stopped"),
                       "hosting.bulk.suspended")


@bp.post("/admin/instances/bulk-unsuspend")
@auth.admin_required
@rate_limit(10)
def bulk_unsuspend():
    return _admin_bulk(lambda i: instances.unsuspend(i, actor_id=_actor()), ("suspended",), "hosting.bulk.unsuspended")


@bp.post("/admin/instances/bulk-delete")
@auth.admin_required
@rate_limit(5)
def bulk_terminate():
    return _admin_bulk(lambda i: instances.terminate(i, actor_id=_actor(), reason="admin"),
                       ("running", "stopped", "suspended"), "hosting.bulk.terminated")


@bp.post("/admin/instances/bulk-restore-terminated")
@auth.admin_required
@rate_limit(5, 300)
def bulk_restore():
    return _admin_bulk(lambda i: instances.restore(i, actor_id=_actor()), ("terminated",), "hosting.bulk.restored")


@bp.post("/admin/instances/bulk-delete-terminated")
@auth.admin_required
@rate_limit(5, 300)
def bulk_purge():
    return _admin_bulk(lambda i: instances.hard_delete(i, actor_id=_actor()), ("terminated",), "hosting.bulk.deleted")


# Feature requests


def _review(request_id: int, decision: str):
    try:
        row = features.review(request_id, account(), decision, request.form.get("review_note") or "")
    except ServiceError as error:
        flash_error(error)
        return _dashboard()
    _done(f"hosting.features.review_{decision}", feature=t(f"hosting.features.{row['feature']}"))
    return back(url_for("admin.instance", instance_id=row["instance_id"]))


@bp.post("/admin/feature-requests/<int:request_id>/approve")
@auth.admin_required
@rate_limit(20)
def approve_feature(request_id: int):
    return _review(request_id, "approved")


@bp.post("/admin/feature-requests/<int:request_id>/deny")
@auth.admin_required
@rate_limit(20)
def deny_feature(request_id: int):
    return _review(request_id, "denied")


# Banners


def _banner_form() -> tuple[dict[str, Any], list[str]]:
    custom = bool(request.form.get("custom_colors"))
    values = {
        "content": request.form.get("content"), "color": request.form.get("color", "orange"),
        "visibility": request.form.get("visibility", "both"), "audience_mode": request.form.get("audience_mode", "all"),
        "expires_at": utc_from_input((request.form.get("expires_at") or "").strip()),
        "not_removable": request.form.get("not_removable"), "show_countdown": request.form.get("show_countdown"),
        "custom_background": request.form.get("custom_background") if custom else None,
        "custom_text_color": request.form.get("custom_text_color") if custom else None,
    }
    return values, request.form.getlist("audience_account_ids")


def _banner_typed() -> dict[str, Any]:
    """What was typed in a banner's form, as its edit page shows a banner: shown again after a refused Save."""
    form, custom = request.form, bool(request.form.get("custom_colors"))
    return {
        "content": form.get("content") or "", "color": form.get("color"), "visibility": form.get("visibility"),
        "audience_mode": form.get("audience_mode"), "expires_at": (form.get("expires_at") or "").strip(),
        "audience_ids": form.getlist("audience_account_ids"), "not_removable": bool(form.get("not_removable")),
        "show_countdown": bool(form.get("show_countdown")), "is_active": bool(form.get("is_active")),
        "custom_background": form.get("custom_background") if custom else None,
        "custom_text_color": form.get("custom_text_color") if custom else None,
    }


def _banner_choices() -> dict[str, Any]:
    return {"accounts": [a for a in accounts.all_accounts() if not a["deleted_at"]], "colors": banners.COLORS,
            "visibilities": banners.VISIBILITIES, "audiences": banners.AUDIENCES}


@bp.get("/admin/banners")
@auth.admin_required
def banners_page():
    return render_template("hosting/admin/banners.html", all_banners=banners.list_all(), **_banner_choices())


@bp.get("/admin/banners/<int:banner_id>")
@auth.admin_required
def banner_page(banner_id: int):
    """One banner's edit page, with the one Save in its header (the list only links here)."""
    banner = banners.get(banner_id)
    if banner is None:
        abort(404)
    banner["audience_ids"] = banners.audience_of(banner_id)
    return _render_banner(banner_id, banner)


def _render_banner(banner_id: int, shown: dict[str, Any], status: int = 200):
    return render_template("hosting/admin/banner.html", banner_id=banner_id, b=shown, **_banner_choices()), status


@bp.post("/admin/banners/create")
@auth.admin_required
@rate_limit(10)
def create_banner():
    try:
        values, ids = _banner_form()
        banners.create(values, ids, account()["id"])
        _done("hosting.banners.created")
    except ServiceError as error:
        flash_error(error)
    return redirect(url_for("admin.banners_page"))


@bp.post("/admin/banners/<int:banner_id>/edit")
@auth.admin_required
@rate_limit(10)
def edit_banner(banner_id: int):
    if banners.get(banner_id) is None:
        abort(404)
    try:
        values, ids = _banner_form()
        banners.update(banner_id, values, ids, bool(request.form.get("is_active")))
    except ServiceError as error:
        flash_error(error)
        return _render_banner(banner_id, _banner_typed(), 400)
    _done("hosting.banners.updated")
    return redirect(url_for("admin.banners_page"))


@bp.post("/admin/banners/<int:banner_id>/delete")
@auth.admin_required
@rate_limit(10)
def delete_banner(banner_id: int):
    if not banners.delete(banner_id):
        abort(404)
    _done("hosting.banners.deleted")
    return redirect(url_for("admin.banners_page"))


# Merges


@bp.route("/admin/merge-accounts", methods=["GET", "POST"])
@auth.admin_required
@rate_limit(10)
def merge_accounts():
    if request.method == "POST":
        try:
            moved = merges.admin_merge(request.form.get("source_username") or "", request.form.get("target_username") or "",
                                       account())
        except ServiceError as error:
            flash_error(error)
            return render_template("hosting/admin/merge_accounts.html"), 400
        _done("hosting.merges.completed", count=moved)
        return redirect(url_for("admin.merge_requests"))
    return render_template("hosting/admin/merge_accounts.html")


# Apps that sign people in with their hosting account


def _app_or_404(app_id: str) -> dict[str, Any]:
    app = oauth_apps.get(app_id)
    if app is None:
        abort(404)
    return app


@bp.get("/admin/apps")
@auth.admin_required
def apps_page():
    status = request.args.get("status") or ""
    return render_template("hosting/admin/apps.html", apps=oauth_apps.list_all(status or None),
                           status=status if status in oauth_apps.STATUSES else "")


@bp.get("/admin/apps/<app_id>")
@auth.admin_required
def app_page(app_id: str):
    app = _app_or_404(app_id)
    return render_template("hosting/admin/app.html", app=app, owner=accounts.get(app["account_id"]),
                           reviewer=accounts.get(app["reviewed_by"]) if app.get("reviewed_by") else None,
                           app_listening=connected.listening(app))


@bp.post("/admin/apps/<app_id>/review")
@auth.admin_required
@rate_limit(30)
def review_app(app_id: str):
    app = _app_or_404(app_id)
    decision = request.form.get("decision") or ""
    try:
        oauth_apps.review(app, decision, actor_id=_actor(), note=request.form.get("note") or "")
    except ServiceError as error:
        flash_error(error)
        return redirect(url_for("admin.app_page", app_id=app_id))
    _done(f"hosting.admin.apps.{oauth_apps.DECISIONS[decision]}", app=app["name"])
    return redirect(url_for("admin.app_page", app_id=app_id))


@bp.post("/admin/apps/<app_id>/delete")
@auth.admin_required
@rate_limit(20)
def delete_app(app_id: str):
    app = _app_or_404(app_id)
    oauth_apps.delete(app, actor_id=_actor())
    _done("hosting.admin.apps.deleted", app=app["name"])
    return redirect(url_for("admin.apps_page"))


@bp.get("/admin/merge-requests")
@auth.admin_required
def merge_requests():
    return render_template("hosting/admin/merge_requests.html", merges=merges.recent())


def _merge_action(merge_id: int, action, key: str):
    try:
        result = action()
        _done(key, count=result if isinstance(result, int) else 0)
    except ServiceError as error:
        flash_error(error)
    return redirect(url_for("admin.merge_requests"))


@bp.post("/admin/merge-requests/<int:merge_id>/approve")
@auth.admin_required
@rate_limit(20)
def approve_merge(merge_id: int):
    return _merge_action(merge_id, lambda: merges.approve(merge_id, account(), as_admin=True), "hosting.merges.approved")


@bp.post("/admin/merge-requests/<int:merge_id>/deny")
@auth.admin_required
@rate_limit(20)
def deny_merge(merge_id: int):
    return _merge_action(merge_id, lambda: merges.close(merge_id, account(), "denied"), "hosting.merges.denied")


@bp.post("/admin/merge-requests/<int:merge_id>/cancel")
@auth.admin_required
@rate_limit(20)
def cancel_merge(merge_id: int):
    return _merge_action(merge_id, lambda: merges.close(merge_id, account(), "cancelled"), "hosting.merges.cancelled")


@bp.post("/admin/merge-requests/<int:merge_id>/execute")
@auth.admin_required
@rate_limit(10)
def execute_merge(merge_id: int):
    return _merge_action(merge_id, lambda: merges.execute(merge_id, account()), "hosting.merges.completed")


# Settings


def _checked(name: str) -> int:
    return 1 if request.form.get(name) else 0


def _apply_to_all_running() -> int:
    """Restart running wikis so a changed policy reaches them; returns failures."""
    failures = 0
    for inst in db.all("SELECT * FROM instances WHERE status IN ('running', 'stopped') "
                       "AND provisioning_state = 'ready'"):
        if not instances.apply_policy(inst, actor_id=account()["id"]):
            failures += 1
    return failures


# The sections of the settings page, in its order: the page's Save ("save_all") applies them all. Each is
# still accepted as an action of its own (forms and scripts from before the single Save).
SETTINGS_SECTIONS = (
    "save_signups", "save_email", "save_notices", "save_notifications", "save_admin_mfa", "save_acting",
    "save_bot_protection",
    "save_limits", "save_lifetime", "save_expired_wiki_permissions", "save_instance_url_suffix",
    "save_custom_domains", "save_wiki_features", "save_wiki_upload_policy", "save_tour", "save_tts_policy",
    "save_tts_gpu", "save_oauth", "save_api", "save_apps", "gdrive_save", "save_easter_eggs",
)


def _save_settings(action: str) -> str:
    """Apply one settings form; returns the success translation key."""
    if action == "save_limits":
        settings.update(global_limit_enabled=_checked("global_limit_enabled"),
                        global_limit_max_instances=int_field("global_limit_max_instances", 50, minimum=1),
                        global_limit_max_storage_mb=int_field("global_limit_max_storage_mb", 5000, minimum=1))
    elif action == "save_bot_protection":
        settings.update(bot_protection_enabled=_checked("bot_protection_enabled"))
    elif action == "save_email":
        signup, existing = request.form.get("signup_email", ""), request.form.get("existing_email", "")
        if signup not in settings.EMAIL_POLICIES or existing not in settings.EMAIL_POLICIES:
            raise ServiceError("hosting.form.invalid_choice")
        settings.update(
            signup_email=signup, existing_email=existing, **settings.email_policy_columns(signup, existing),
            email_shared=1 if request.form.get("email_shared") == "1" else 0,
            email_verification_required=_checked("email_verification_required"),
            email_verification_cooldown_seconds=int_field("email_verification_cooldown_seconds", 60, minimum=30, maximum=3600),
            email_flag_block_reentry=_checked("email_flag_block_reentry"),
        )
        settings.set_email_paused(bool(_checked("email_paused")))
    elif action == "save_notices":
        settings.update(email_notices=json.dumps(
            {notice.kind: _checked(f"notice_{notice.kind}") for notice in notifications.NOTICES}))
    elif action == "save_wiki_features":
        before = (settings.flag("forbid_non_admin_public_wikis", True), settings.flag("forbid_non_admin_page_builder", True))
        settings.update(**_feature_policy("public_access", "forbid_non_admin_public_wikis",
                                          "auto_approve_public_access_requests"),
                        **_feature_policy("page_builder", "forbid_non_admin_page_builder",
                                          "auto_approve_page_builder_requests"))
        after = (settings.flag("forbid_non_admin_public_wikis", True), settings.flag("forbid_non_admin_page_builder", True))
        if before != after and _apply_to_all_running():
            flash(t("hosting.admin.some_restarts_failed"), "error")
    elif action == "save_custom_domains":
        policy = request.form.get("custom_domains_policy", "")
        if policy not in settings.CUSTOM_DOMAIN_POLICIES:
            raise ServiceError("hosting.form.invalid_choice")
        if policy != settings.custom_domains_policy():
            settings.update(custom_domains_policy=policy)
            instances.sync_routes()  # domains of wikis that gained or lost the permission answer, or stop, at once
    elif action == "save_easter_eggs":
        settings.update(**{column: _checked(f"easter_{egg}") for egg, column in settings.EASTER_EGGS.items()})
        if "easter_egg_configs" in request.form:  # the editor's list (scripts, or the form as rendered)
            _save_egg_list(request.form.get("easter_egg_configs", ""))
    elif action == "save_apps":
        values = {}
        for app, column in settings.GOTO_APPS.items():
            try:
                values[column] = settings.clean_app_url(request.form.get(column, ""))
            except ValueError:
                raise ServiceError("hosting.goto.invalid_url", app=t(f"hosting.goto.{app}")) from None
        settings.update(**values)
    elif action == "save_notifications":
        notify = (request.form.get("approval_notify_email") or "").strip()
        if notify and (len(notify) > 254 or not accounts.EMAIL.match(notify)):
            raise ServiceError("hosting.accounts.invalid_email")
        mode = request.form.get("approval_notify_mode", "digest")
        if mode not in settings.APPROVAL_NOTIFY_MODES:
            raise ServiceError("hosting.form.invalid_choice")
        low, high = settings.NOTIFY_INTERVAL_MINUTES
        settings.update(
            approval_notify_email=notify, approval_notify_mode=mode,
            approval_notify_admins=_checked("approval_notify_admins"),
            approval_notify_interval_minutes=int_field("approval_notify_interval_minutes", 360, minimum=low,
                                                       maximum=high),
            approval_notify_daily_hour=int_field("approval_notify_daily_hour", 8, minimum=0, maximum=23),
            attention_email_sources=json.dumps(
                {source.id: _checked(f"attention_source_{source.id}") for source in attention.SOURCES}),
        )
    elif action == "save_wiki_upload_policy":
        policy = {"global_wiki_upload_max_size_mb": int_field("global_wiki_upload_max_size_mb", 100, minimum=1, maximum=2048),
                  "global_wiki_blocked_extensions": (request.form.get("global_wiki_blocked_extensions") or "").strip()[:2000]}
        # The page's Save sends every section: running wikis restart only when the policy changed.
        changed = any(str(settings.get(key) or "") != str(value or "") for key, value in policy.items())
        settings.update(**policy)
        if changed and _apply_to_all_running():
            flash(t("hosting.admin.some_restarts_failed"), "error")
    elif action == "save_lifetime":
        settings.update(grace_period_days=int_field("grace_period_days", 30, minimum=0, maximum=3650),
                        owner_renewal_enabled=_checked("owner_renewal_enabled"))
    elif action in ("save_signups", "save_activation"):  # save_activation: the form before 1.7
        parsed = settings.parse_signup_mode(request.form.get("signup_mode") or settings.signup_mode())
        if parsed is None:
            raise ServiceError("hosting.form.invalid_choice")
        mode, forced = parsed
        timeout = seconds_from_form("act_timeout") if request.form.get("hosting_activation_denied_deletion_enabled") else -1
        _change_signups(mode, 1 if forced else _checked("hosting_activation_required"),
                        hosting_activation_denied_timeout_seconds=timeout,
                        signup_use_case_required=_checked("signup_use_case_required"))
    elif action == "save_instance_url_suffix":
        suffix = (request.form.get("instance_url_suffix") or "").strip().lower()
        from ..config import valid_suffix

        if suffix and not valid_suffix(suffix):
            raise ServiceError("hosting.admin.invalid_suffix")
        disabled = _checked("instance_suffix_disabled")
        effective = "" if disabled else suffix or "hosting"
        if effective != urls.instance_suffix():
            conflicts = instances.address_conflicts(effective)
            if conflicts:
                raise ServiceError("hosting.admin.suffix_conflict",
                                   wikis=", ".join(sorted(urls.platform_host(row) for row in conflicts)))
        changed = effective != urls.instance_suffix()
        settings.update(instance_url_suffix=suffix or "hosting", instance_suffix_disabled=disabled)
        if changed:
            instances.sync_routes()
    elif action == "save_tour":
        settings.update(global_tour_enabled=_checked("global_tour_enabled"))
    elif action == "save_oauth":
        settings.update(platform_oauth_enabled=_checked("platform_oauth_enabled"),
                        oauth_apps_enabled=_checked("oauth_apps_enabled"),
                        oauth_apps_per_account=int_field("oauth_apps_per_account", 5, minimum=0, maximum=100))
    elif action == "save_api":
        settings.update(api_enabled=_checked("api_enabled"))
    elif action == "save_acting":
        low, high = acting.MINUTES_RANGE
        settings.update(admin_act_minutes=int_field("admin_act_minutes", acting.DEFAULT_MINUTES, minimum=low,
                                                    maximum=high),
                        admin_act_notify=_checked("admin_act_notify"), admin_app_signin=_checked("admin_app_signin"))
    elif action == "save_admin_mfa":
        if request.form.get("admin_mfa_required") and not account().get("totp_enabled"):
            raise ServiceError("hosting.mfa.enable_yours_first")
        settings.update(admin_mfa_required=_checked("admin_mfa_required"))
    elif action == "save_expired_wiki_permissions":
        settings.update(allow_owner_delete_expired=_checked("allow_owner_delete_expired"),
                        allow_owner_download_expired=_checked("allow_owner_download_expired"))
    elif action == "save_tts_policy":
        mode = request.form.get("global_tts_mode", "all")
        settings.update(global_tts_enabled=_checked("global_tts_enabled"),
                        global_tts_mode=mode if mode in settings.TTS_MODES else "all",
                        global_tts_list=(request.form.get("global_tts_list") or "").strip()[:4000])
    elif action == "save_tts_gpu":
        url = (request.form.get("global_tts_gpu_url") or "").strip()
        if url and not url.startswith(("https://", "http://")):
            raise ServiceError("hosting.admin.invalid_url")
        # The address is the switch (schema 16); the old box is kept in step for older readers.
        values: dict[str, Any] = {"global_tts_gpu_enabled": 1 if url else 0,
                                  "global_tts_gpu_url": url,
                                  "global_tts_gpu_timeout": int_field("global_tts_gpu_timeout", 120, minimum=5, maximum=3600)}
        token = request.form.get("global_tts_gpu_auth_token") or ""
        if token or request.form.get("clear_token"):
            values["global_tts_gpu_auth_token"] = token.strip()
        settings.update(**values)
    elif action == "gdrive_save":
        backup_time = (request.form.get("gdrive_backup_time") or "03:00").strip()
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", backup_time):
            backup_time = "03:00"
        settings.update(gdrive_backup_enabled=_checked("gdrive_backup_enabled"),
                        gdrive_folder_id=(request.form.get("gdrive_folder_id") or "").strip()[:200],
                        gdrive_retention_days=int_field("gdrive_retention_days", 7, minimum=1, maximum=365),
                        gdrive_backup_time=backup_time)
    else:
        raise ServiceError("hosting.admin.unknown_action")
    return "hosting.admin.settings_saved"


# Who turns on a restricted wiki feature: every owner, owners who ask and get it at once, or owners who ask
# and wait for an administrator. One choice, stored as the feature's two columns (restricted, auto-approved).
FEATURE_POLICIES = {"owners": (0, 0), "auto": (1, 1), "ask": (1, 0)}


def _feature_policy(feature: str, restricted: str, auto: str) -> dict[str, int]:
    """The two columns of *feature*'s policy from ``<feature>_policy`` (or the two boxes scripts may still send)."""
    choice = request.form.get(f"{feature}_policy")
    if choice is None:
        return {restricted: _checked(restricted), auto: _checked(auto)}
    if choice not in FEATURE_POLICIES:
        raise ServiceError("hosting.form.invalid_choice")
    forbid, approve = FEATURE_POLICIES[choice]
    return {restricted: forbid, auto: approve}


def _save_egg_list(raw: str) -> None:
    """Store the key-sequence eggs, or refuse naming each problem as the editor labels it."""
    try:
        easter.save(raw)
    except eggs.EggError as error:
        problems = []
        for index, field, code in error.errors:
            where = t("hosting.easter.list") if index is None else t("hosting.easter.editor.title", n=index + 1)
            problems.append(t("hosting.easter.error_line", where=where, field=t(f"hosting.easter.field.{field}", field),
                              problem=t(f"hosting.easter.problem.{code}", code)))
        raise ServiceError("hosting.easter.list_invalid", problems="; ".join(problems)) from None


class _ConfirmPending(Exception):
    """Leaving approval while accounts wait: the administrator says what happens to them first."""

    def __init__(self, count: int) -> None:
        super().__init__(count)
        self.count = count


PENDING_CHOICES = ("approve", "keep")


def _change_signups(mode: str, activation: int, **other: Any) -> None:
    """Apply a sign-up mode and the approval box (plus *other* settings of the same form).

    When a change ends approval while accounts still wait, nothing changes
    until the administrator chose (``pending_accounts``) to approve them all
    or to keep them waiting for a decision each (:class:`_ConfirmPending`).
    """
    was = settings.approval_required()
    waiting = len(accounts.pending()) if was and not activation else 0
    choice = request.form.get("pending_accounts", "")
    if waiting and choice not in PENDING_CHOICES:
        raise _ConfirmPending(waiting)
    settings.update(signup_mode=mode, hosting_activation_required=activation, **other)
    if waiting and choice == "approve":
        count = accounts.approve_all_pending(account()["id"])
        if count:
            flash(tn("hosting.admin.auto_approved", count), "info")
    elif waiting:
        flash(tn("hosting.admin.pending_kept", waiting), "info")


def _confirm_pending(count: int, action_url: str, back_url: str):
    """Ask what happens to *count* accounts still waiting, repeating the form that was sent."""
    fields = [(name, value) for name, value in request.form.items(multi=True)
              if name not in ("csrf_token", "pending_accounts")]
    return render_template("hosting/admin/confirm_pending.html", count=count, fields=fields,
                           action_url=action_url, back_url=back_url)


# Settings that never mean an administrator's choice (counters and timestamps the portal keeps).
_NOT_CHOICES = frozenset({"email_paused_held", "email_paused_at", "approval_notify_last_digest_at"})


def _record_settings_change(before: dict[str, Any]) -> None:
    """Log which settings an administrator changed (names only: some values are secrets)."""
    after = settings.load(fresh=True)
    changed = sorted(key for key, value in after.items() if key not in _NOT_CHOICES and before.get(key) != value)
    if changed:
        actor = auth.real_account() or account()
        events.record("account", actor["id"], "settings.changed", actor["id"], ", ".join(changed))


def _settings_context() -> dict[str, Any]:
    current = settings.load()
    groups = {group: [notice for notice in notifications.NOTICES if notice.group == group]
              for group in notifications.NOTICE_GROUPS}
    return {
        "settings": current, "gpu_token_set": bool(settings.get("global_tts_gpu_auth_token")),
        "suffix": urls.instance_suffix(), "email_configured": notifications.configured(),
        "notify_interval": settings.NOTIFY_INTERVAL_MINUTES, "renewal_window": instances.RENEWAL_WINDOW_DAYS,
        "backup_status": instances.runtime().platform_backup_status(),
        "restore_limit": current_app.config["HOSTING"].archives.import_max_bytes,
        "signup_mode": settings.signup_mode(), "email_policies": settings.EMAIL_POLICIES,
        "signup_email": settings.signup_email(), "existing_email": settings.existing_email(),
        "shared_addresses": 0 if settings.email_shared() else accounts.shared_addresses(),
        "notice_groups": groups, "notices_on": {notice.kind: notifications.notice_enabled(notice.kind)
                                                for notice in notifications.NOTICES},
        "always_sent": notifications.ALWAYS_SENT, "attention_sources": attention.SOURCES,
        "attention_emailed": {source.id: notifications.attention_source_emailed(source.id)
                              for source in attention.SOURCES},
        "eggs_on": settings.easter_eggs(),
        "egg_list": eggs.dumps(settings.egg_config()), "egg_editor": _egg_editor_options(),
        "goto_apps": settings.goto_apps(),
        "custom_domains": _custom_domain_readiness(),
    }


# The editor's labels (SPEC.md of banana-eggs/v1), translated as hosting.easter.editor.<name>.
EGG_EDITOR_STRINGS = ("title", "add", "remove", "preview", "reset", "record", "stop", "konami", "keys", "keys_hint",
                      "keys_empty", "key_space", "id", "enabled", "sprite", "sprite_emoji", "sprite_mascot", "emoji",
                      "emoji_pick", "count", "speed_min", "speed_max", "delay", "unlock", "unlock_page",
                      "unlock_toast", "unlock_none", "unlock_delay", "record_find", "badge", "badge_none", "message",
                      "limit")


def _egg_editor_options() -> Markup:
    """The editor's options (no badges on the portal); "Add" starts from a banana shower with a message."""
    new = {**eggs.default_egg(), "keys": [], "sprite": {"type": "emoji", "value": eggs.BANANA}, "count": 30,
           "speed_min": 1.5, "speed_max": 3.5, "unlock": {"action": "toast", "delay": 2500}}
    return Markup(eggs.script_json({
        "strings": {name: t(f"hosting.easter.editor.{name}", n="{n}", s="{s}") for name in EGG_EDITOR_STRINGS},
        "emojis": eggs.EMOJIS, "badges": [], "mascot": True, "egg": new,
        "reset": eggs.default_config()["eggs"], "buttonClass": "btn btn--small",
    }))


def _custom_domain_readiness() -> dict[str, Any]:
    """What the settings page says about custom domains: the policy, whether the server is ready, how many use them."""
    cfg = current_app.config["HOSTING"]
    return {"policy": settings.custom_domains_policy(), "mode": cfg.hosting_mode,
            "target": cfg.custom_domain_target, "ips": cfg.custom_domain_ips,
            "addresses": domains.platform_addresses() if domains.configured() else (),
            "allow_proxied": cfg.custom_domain_allow_proxied, "configured": domains.configured(),
            **domains.policy_counts()}


@bp.route("/global-settings", methods=["GET", "POST"])  # the address before 1.8, still answered
@bp.route("/admin/settings", methods=["GET", "POST"])  # listed last: registered first, so links are built to it
@auth.admin_required
@auth.exempt("contact_email")  # an administrator can always reach the setting that asks everyone for an address
@rate_limit(20)
def settings_page():
    if request.method == "POST":
        action = request.form.get("action", "")
        failed = ""  # save_all: the section being saved when an error stopped it
        before = dict(settings.load(fresh=True))
        try:
            if action in ("gdrive_test", "gdrive_backup_now", "gdrive_upload_credentials"):
                _gdrive(action)
            elif action == "save_all":
                # The page's one Save: every section in the order of the page. One that refuses its
                # values stops there and is opened; the sections before it are saved.
                for section in SETTINGS_SECTIONS:
                    failed = section
                    _save_settings(section)
                failed = ""
                upload = request.files.get("gdrive_credentials_file")
                if upload and upload.filename:
                    _gdrive("gdrive_upload_credentials")
                _done("hosting.admin.settings_saved")
            else:
                _done(_save_settings(action))
        except _ConfirmPending as pending:
            return _confirm_pending(pending.count, url_for("admin.settings_page"),
                                    url_for("admin.settings_page", open="save_signups") + "#save_signups")
        except ServiceError as error:
            flash_error(error)
            if "save_easter_eggs" in (action, failed) and "easter_egg_configs" in request.form:
                # The refused list comes back as typed (as the wiki's editor does), not as stored.
                _record_settings_change(before)
                return render_template("hosting/admin/settings.html", **{
                    **_settings_context(), "open_section": "save_easter_eggs",
                    "egg_list": request.form.get("easter_egg_configs", ""),
                    "eggs_on": {egg: bool(request.form.get(f"easter_{egg}")) for egg in settings.EASTER_EGGS},
                }), 400
        except RuntimeFailure as error:
            flash(t(f"hosting.runtime.{error.code}"), "error")
        _record_settings_change(before)
        section = failed if action == "save_all" else action if re.fullmatch(r"save_[a-z_]+|gdrive_save", action) else ""
        if action == "save_activation":
            section = "save_signups"
        return redirect(url_for("admin.settings_page", open=section) + f"#{section}" if section
                        else url_for("admin.settings_page"))
    return render_template("hosting/admin/settings.html", **_settings_context())


def _gdrive(action: str) -> None:
    runtime = instances.runtime()
    if action == "gdrive_test":
        flash(t("hosting.admin.gdrive_ok", detail=runtime.gdrive_test()), "success")
    elif action == "gdrive_backup_now":
        flash(t("hosting.admin.gdrive_uploaded", detail=runtime.gdrive_backup_now()), "success")
    else:
        upload = request.files.get("gdrive_credentials_file")
        content = upload.read(1024 * 1024) if upload else b""
        try:
            json.loads(content or b"")
        except ValueError as error:
            raise ServiceError("hosting.admin.invalid_json") from error
        settings.update(gdrive_credentials_path=runtime.store_gdrive_credentials(content))
        _done("hosting.admin.gdrive_credentials_saved")


@bp.route("/admin/spawn-demos", methods=["GET", "POST"])
@auth.admin_required
def spawn_demos():
    """Old URL of the removed demo seeding; shows a notice and the dashboard."""
    flash(t("hosting.admin.demos_retired"), "info")
    return _dashboard()


# Archives and platform backups


def _upload_root() -> Path:
    root = Path(current_app.config["HOSTING"].archives.import_temp_dir)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def _upload_dir(upload_id: str, kind: str) -> tuple[Path, dict[str, Any]]:
    if not _UPLOAD_ID.match(upload_id or ""):
        abort(404)
    directory = _upload_root() / upload_id
    try:
        meta = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        abort(404)
    if meta.get("account_id") != account()["id"] or meta.get("kind") != kind:
        abort(404)
    return directory, meta


def _start_upload(kind: str, extra: dict[str, Any]):
    limits = current_app.config["HOSTING"].archives
    filename = os.path.basename((request.form.get("filename") or "").strip())
    try:
        size = int(request.form.get("size") or 0)
    except ValueError:
        size = 0
    suffixes = (".zip",) if kind == "import" else (".zip", ".bwenc")
    if not filename.lower().endswith(suffixes) or not 0 < size <= limits.import_max_bytes:
        return jsonify(ok=False, error=t("hosting.archives.invalid_upload")), 400
    upload_id = secrets.token_urlsafe(24)
    directory = _upload_root() / upload_id
    directory.mkdir(mode=0o700)
    meta = {"account_id": account()["id"], "kind": kind, "size": size, "filename": filename, "created_at": now_sql(),
            **extra}
    (directory / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return jsonify(ok=True, upload_id=upload_id, chunk_size=limits.import_chunk_bytes)


def _append_chunk(upload_id: str, kind: str):
    directory, meta = _upload_dir(upload_id, kind)
    part = directory / "upload.part"
    current = part.stat().st_size if part.exists() else 0
    try:
        offset = int(request.form.get("offset") or 0)
    except ValueError:
        offset = -1
    chunk = request.files.get("chunk")
    if chunk is None or offset != current:
        return jsonify(ok=False, error=t("hosting.archives.bad_chunk"), received=current), 409
    data = chunk.read(current_app.config["HOSTING"].archives.import_chunk_bytes + 1)
    if current + len(data) > meta["size"]:
        return jsonify(ok=False, error=t("hosting.archives.invalid_upload")), 400
    with part.open("ab") as handle:
        handle.write(data)
    return jsonify(ok=True, received=current + len(data))


def _finish_upload(upload_id: str, kind: str, handler):
    directory, meta = _upload_dir(upload_id, kind)
    part = directory / "upload.part"
    try:
        if not part.exists() or part.stat().st_size != meta["size"]:
            return jsonify(ok=False, error=t("hosting.archives.incomplete")), 400
        message = handler(part, meta)
    except ServiceError as error:
        return jsonify(ok=False, error=t(error.key, **error.values)), 400
    except RuntimeFailure as error:
        return jsonify(ok=False, error=t(f"hosting.runtime.{error.code}")), 400
    finally:
        shutil.rmtree(directory, ignore_errors=True)
    return jsonify(ok=True, message=message,
                   redirect=url_for("admin.wiki_list" if kind == "import" else "admin.dashboard"))


def _import(path: Path, meta: dict[str, Any]) -> str:
    archive = path.with_suffix(".zip")
    path.rename(archive)
    inst = instances.import_archive(account(), meta["subdomain"], meta["domain_mode"], archive, actor_id=account()["id"])
    _two_step_off(inst)
    return t("hosting.archives.imported", url=urls.instance_url(inst))


def _restore(path: Path, meta: dict[str, Any]) -> str:
    target = path.with_name(meta["filename"])
    path.rename(target)
    instances.runtime().restore_platform([target])
    events.record("account", account()["id"], "platform.restored", account()["id"])
    return t("hosting.archives.platform_restored")


@bp.route("/admin/instances/import", methods=["GET", "POST"])
@auth.large_body
@auth.admin_required
@rate_limit(5, 300)
def import_instance():
    if request.method == "GET":
        return render_template("hosting/admin/import.html",
                               chunk_size=current_app.config["HOSTING"].archives.import_chunk_bytes)
    upload = request.files.get("archive")
    if upload is None or not (upload.filename or "").lower().endswith(".zip"):
        flash(t("hosting.archives.invalid_upload"), "error")
        return redirect(url_for("admin.import_instance"))
    work = Path(tempfile.mkdtemp(prefix="bwh-import-", dir=_upload_root()))
    try:
        archive = work / "upload.zip"
        upload.save(archive)
        mode = request.form.get("domain_mode", "hosting")
        inst = instances.import_archive(account(), request.form.get("subdomain") or "",
                                        mode if mode in urls.DOMAIN_MODES else "hosting", archive, actor_id=account()["id"])
    except ServiceError as error:
        flash_error(error)
        return redirect(url_for("admin.import_instance"))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    _done("hosting.archives.imported", url=urls.instance_url(inst))
    _two_step_off(inst)
    return _wiki_list()


@bp.post("/admin/instances/import/chunk/start")
@auth.admin_required
@rate_limit(20, 300)
def import_chunk_start():
    mode = request.form.get("domain_mode", "hosting")
    return _start_upload("import", {"subdomain": (request.form.get("subdomain") or "").strip().lower(),
                                    "domain_mode": mode if mode in urls.DOMAIN_MODES else "hosting"})


@bp.post("/admin/instances/import/chunk/<upload_id>")
@auth.large_body
@auth.admin_required
def import_chunk(upload_id: str):
    return _append_chunk(upload_id, "import")


@bp.post("/admin/instances/import/chunk/<upload_id>/complete")
@auth.admin_required
@rate_limit(20, 300)
def import_chunk_complete(upload_id: str):
    return _finish_upload(upload_id, "import", _import)


@bp.get("/admin/instances/import/chunk/<upload_id>/status")
@auth.admin_required
def import_chunk_status(upload_id: str):
    directory, meta = _upload_dir(upload_id, "import")
    part = directory / "upload.part"
    return jsonify(ok=True, received=part.stat().st_size if part.exists() else 0, size=meta["size"])


@bp.post("/admin/export-platform")
@auth.admin_required
@downloads.place_first
@rate_limit(5)
def export_platform():
    root = Path(current_app.config["HOSTING"].archives.export_temp_dir)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="bwh-platform-", dir=root))
    try:
        path = instances.runtime().export_platform(work)
    except RuntimeFailure as error:
        shutil.rmtree(work, ignore_errors=True)
        flash(t(f"hosting.runtime.{error.code}"), "error")
        return redirect(url_for("admin.settings_page"))
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)  # never leave a work folder behind
        raise
    events.record("account", account()["id"], "platform.exported", account()["id"])
    return stream_file(path, path.name, work)


@bp.post("/admin/export-backup-key")
@auth.admin_required
@rate_limit(3, 300)
def export_backup_key():
    if not confirm_password(auth.real_account(), request.form.get("current_password") or ""):
        flash(t("hosting.account.wrong_password"), "error")
        return redirect(url_for("admin.settings_page"))
    try:
        key = instances.runtime().backup_key()
    except RuntimeFailure as error:
        flash(t(f"hosting.runtime.{error.code}"), "error")
        return redirect(url_for("admin.settings_page"))
    events.record("account", account()["id"], "platform.backup_key_exported", account()["id"])
    return send_file(BytesIO(key), as_attachment=True, download_name="bananawiki-backup-encryption.key",
                     mimetype="application/octet-stream")


@bp.post("/admin/restore-platform")
@auth.large_body
@auth.admin_required
@rate_limit(5)
def restore_platform():
    files = [f for f in request.files.getlist("backup_files") if f.filename]
    if not files or not all(f.filename.lower().endswith((".zip", ".bwenc")) for f in files):
        flash(t("hosting.archives.invalid_upload"), "error")
        return redirect(url_for("admin.settings_page"))
    work = Path(tempfile.mkdtemp(prefix="bwh-restore-", dir=_upload_root()))
    try:
        paths = []
        for index, upload in enumerate(files):
            target = work / f"{index}-{os.path.basename(upload.filename)}"
            upload.save(target)
            paths.append(target)
        instances.runtime().restore_platform(paths)
    except RuntimeFailure as error:
        flash(t(f"hosting.runtime.{error.code}"), "error")
        return redirect(url_for("admin.settings_page"))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    _done("hosting.archives.platform_restored")
    return redirect(url_for("admin.settings_page"))


@bp.post("/admin/restore-platform/chunk/start")
@auth.admin_required
@rate_limit(20, 300)
def restore_chunk_start():
    return _start_upload("restore", {})


@bp.post("/admin/restore-platform/chunk/<upload_id>")
@auth.large_body
@auth.admin_required
def restore_chunk(upload_id: str):
    return _append_chunk(upload_id, "restore")


@bp.post("/admin/restore-platform/chunk/<upload_id>/complete")
@auth.admin_required
@rate_limit(20, 300)
def restore_chunk_complete(upload_id: str):
    return _finish_upload(upload_id, "restore", _restore)


@bp.get("/admin/restore-platform/chunk/<upload_id>/status")
@auth.admin_required
def restore_chunk_status(upload_id: str):
    directory, meta = _upload_dir(upload_id, "restore")
    part = directory / "upload.part"
    return jsonify(ok=True, received=part.stat().st_size if part.exists() else 0, size=meta["size"])


__all__ = ["bp"]
