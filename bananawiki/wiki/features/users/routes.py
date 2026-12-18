"""Account settings, sessions, display preferences, the member list and profiles."""

from __future__ import annotations

from typing import Any

from flask import (
    Blueprint,
    abort,
    current_app,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from ....core import passwords
from ....core.timeutil import utcnow
from ....core.web import safe_next
from ... import accounts, auth, bm, registry, settings, storage
from ...i18n import enabled_languages, t
from ..audit.service import record as audit_record
from . import preferences, service, sessions

bp = Blueprint("users", __name__, template_folder="templates", static_folder="static",
               static_url_path="/static/users")

_ALL_BUT_SETUP = ("maintenance", "account_steps", "approval")
# Avatars and backgrounds are decoded and re-encoded on upload: this many per
# account in ten minutes is plenty for people and bounds the work of scripts.
IMAGE_UPLOADS = 10
IMAGE_UPLOAD_WINDOW = 600


def _fail(error: Exception, endpoint: str, **values: Any):
    key = getattr(error, "key", "error.generic.body")
    auth.flash_t(key, "error", **getattr(error, "values", {}))
    return redirect(url_for(endpoint, **values))


def _no_impersonation() -> None:
    """The account's own decisions (deleting it, its sessions): never on its behalf (impersonation, or a
    hosting administrator acting as it)."""
    if auth.on_behalf():
        abort(403)


# Account and profile changes made while impersonating are recorded under the administrator's name.
_IMPERSONATION_AUDITED = frozenset({"users", "user_profiles"})
_IMPERSONATION_UNAUDITED = frozenset({  # display, accessibility and language choices only the member sees
    "users.display", "users.display_reset", "users.background_upload", "users.background_remove",
    "users.api_background", "users.api_save_preferences", "users.api_reset_preferences", "users.change_language",
})


@bp.after_app_request
def _audit_impersonated_account_action(response):
    """Record each account or profile change an administrator makes in a member's name while impersonating them.

    The public profile (name, biography, picture, fields), the username,
    account merges, deletion and ownership show the member as their author,
    so each such request gets an audit entry with the administrator as actor
    (refused attempts too, with their status), as chat actions and page
    changes do.
    """
    if request.method in ("GET", "HEAD", "OPTIONS") or request.blueprint not in _IMPERSONATION_AUDITED \
            or request.endpoint in _IMPERSONATION_UNAUDITED or not auth.is_impersonating():
        return response
    as_user = auth.current_user()
    audit_record("user.impersonated_action", target_type="user", target_id=as_user["id"],
                 details={"as_user": as_user["username"], "endpoint": request.endpoint,
                          "status": response.status_code})
    return response


def _image_upload_allowed(user: dict[str, Any], upload: Any) -> bool:
    """Count an avatar or background upload against the account's budget."""
    if upload is None or not upload.filename:
        return True  # nothing to decode; storage reports the missing file
    limiter = current_app.extensions["bananawiki.limiter"]
    return limiter.hit(f"users:image-upload:{user['id']}", IMAGE_UPLOADS, IMAGE_UPLOAD_WINDOW)


# BM mode's short settings (the users.simple_settings simplification)

SIMPLE_SETTINGS = "users.simple_settings"
# Sections other features add to the settings page that stay in the short version: the email address
# and notification choices, and notices about the account itself (a scheduled deletion).
SHORT_SETTINGS_KEEP = frozenset({"attention", "temporary_accounts"})


def short_settings(user: dict[str, Any] | None) -> bool:
    """Whether the settings pages show their short version to *user* in this request.

    Never while something is waiting for them (a step a gate sends them to,
    such as required two-step verification), and never after "All settings"
    (``?all=1``), so everything stays one click away.
    """
    if user is None or request.args.get("all") == "1" or not bm.simplified(SIMPLE_SETTINGS):
        return False
    return auth.pending_account_step(user) is None and not _merge_waiting_for(user)


def _merge_waiting_for(user: dict[str, Any]) -> bool:
    """An account merge waits for *user*'s confirmation: its only way in is the button the short page hides."""
    from ...db import db

    return bool(db.scalar(
        "SELECT 1 FROM account_merge_requests WHERE status = 'pending' AND "
        "((source_user_id = ? AND source_approved = 0) OR (target_user_id = ? AND target_approved = 0)) LIMIT 1",
        (user["id"], user["id"])))


@bp.context_processor
def _settings_context() -> dict[str, Any]:
    return {"short_settings": short_settings(auth.current_user()), "short_settings_keep": SHORT_SETTINGS_KEEP}


# Settings tabs (users/_tabs.html): Account, Security, Notifications, Appearance, Profile and Privacy.
# The sections other features add to the settings (the account.settings_sections slot) go on the tab of
# their feature; any other feature's section (points, account notices, third-party plugins) is on Account.
SECTION_TABS = {
    "auth": "security",  # two-step verification, the hosting-portal account
    "api_service": "security",
    "attention": "notifications",
    "user_profiles": "privacy",  # who can see the profile
    "chat": "privacy",  # groups shown on the profile, blocked people
    "user_data_export": "privacy",
}
RETURN_TABS = {"account": "users.settings", "security": "users.security"}
# The id of the attention feature's settings form, saved from the header of the tab that shows it.
NOTIFICATION_FORM = "notification-prefs-form"


def tab_sections(tab: str, *, short: bool = False) -> list[tuple[str, Any]]:
    """The other features' settings sections on *tab*, as ``(feature id, HTML)`` pairs.

    In BM mode's short settings (*short*) Account is the only tab shown: it also takes the sections
    that stay in the short version (the email address, notices about the account).
    """
    parts = [(feature_id, html) for feature_id, html in registry.slot_parts("account.settings_sections")
             if SECTION_TABS.get(feature_id, "account") == tab
             or (short and tab == "account" and feature_id in SHORT_SETTINGS_KEEP)]
    order = list(SECTION_TABS)  # sorted() keeps the registry order of everything else
    return sorted(parts, key=lambda part: order.index(part[0]) if part[0] in order else len(order))


def _return_endpoint() -> str:
    """The settings tab a form came from (its ``return_to`` field), Account by default."""
    return RETURN_TABS.get(request.form.get("return_to", ""), "users.settings")


# Account


@bp.get("/settings", endpoint="settings")
def settings_page():
    user = auth.current_user()
    sections = tab_sections("account", short=short_settings(user))
    return render_template(
        "users/settings.html", user=user, tab="account", languages=enabled_languages(),
        display_prefs=preferences.current(user), may_become_owner=service.may_become_owner(user),
        sections=sections, tour_available=not settings.get("onboarding_replay_disabled"),
        # BM mode's short version shows the notification settings here: the header's Save saves them.
        save_form=NOTIFICATION_FORM if any(feature_id == "attention" for feature_id, _ in sections) else None,
    )


@bp.get("/settings/security")
def security():
    user = auth.current_user()
    impersonating = auth.is_impersonating()
    return render_template(
        "users/security.html", user=user, tab="security", impersonating_view=impersonating,
        active=[] if impersonating else sessions.active(user["id"], auth.current_session_id()),
        history=[] if impersonating else sessions.history(user["id"]),
        sections=tab_sections("security"),
    )


@bp.get("/settings/notifications")
def notifications():
    return render_template("users/settings_tab.html", tab="notifications", title=t("users.tab.notifications"),
                           save_form=NOTIFICATION_FORM, sections=tab_sections("notifications"))


@bp.get("/settings/privacy")
def privacy():
    return render_template("users/settings_tab.html", tab="privacy", title=t("users.tab.privacy"),
                           sections=tab_sections("privacy"))


@bp.route("/account")
@bp.route("/account/settings")
def legacy_account():
    return redirect(url_for("users.settings"), code=301)


@bp.post("/settings/username")
def change_username():
    user = auth.current_user()
    try:
        service.rename_self(user, request.form.get("new_username", ""), request.form.get("password"))
    except (service.ProfileError, accounts.AccountError) as error:
        return _fail(error, "users.settings")
    auth.flash_t("users.flash.username_changed", "success")
    return redirect(url_for("users.settings"))


@bp.post("/settings/password")
def change_password():
    user = auth.current_user()
    new = request.form.get("new_password", "")
    try:
        from ..auth import hosting_passwords

        closed = hosting_passwords.refusal(user)
        if closed:  # only hosting accounts sign in: members have no password here
            raise service.ProfileError(closed)
        if not service.password_ok(user, request.form.get("current_password")):
            raise service.ProfileError("auth.error.current_password_wrong")
        if new != request.form.get("confirm_password", ""):
            raise service.ProfileError("auth.error.passwords_differ")
        if passwords.verify_password(user["password"], new):
            raise service.ProfileError("auth.error.password_unchanged")
        accounts.set_password(user["id"], new, keep_session_id=auth.current_session_id(),
                              expected_password_hash=user["password"])
    except (service.ProfileError, accounts.AccountError) as error:
        return _fail(error, _return_endpoint())
    auth.flash_t("users.flash.password_changed", "success")
    return redirect(url_for(_return_endpoint()))


@bp.post("/settings/owner")
@auth.admin_required
def toggle_owner():
    try:
        role = service.set_owner_status(auth.current_user(), request.form.get("password"))
    except service.ProfileError as error:
        return _fail(error, "users.settings")
    auth.flash_t("users.flash.owner_on" if role == "owner" else "users.flash.owner_off", "success")
    return redirect(url_for("users.settings"))


@bp.post("/settings/delete")
def delete_account():
    _no_impersonation()
    try:
        service.delete_own_account(auth.current_user(), request.form.get("password"))
    except service.ProfileError as error:
        return _fail(error, "users.settings")
    auth.end_session()
    auth.flash_t("users.flash.account_deleted", "info")
    return redirect(url_for("auth.login"))


@bp.post("/settings/reactivate")
@auth.exempt("approval", "account_steps")
def reactivate():
    try:
        service.reactivate_self(auth.current_user())
    except service.ProfileError:
        abort(403)
    auth.flash_t("users.flash.reactivated", "success")
    return redirect(url_for("users.settings"))


@bp.post("/settings/language")
@bp.post("/account/language")
@auth.public
@auth.exempt(*_ALL_BUT_SETUP)
def change_language():
    user = auth.current_user()
    language = (request.form.get("language") or "default").strip().lower()
    if language not in enabled_languages():
        language = "default"
    response = make_response(redirect(safe_next(url_for("users.settings") if user else "/",
                                                 request.form.get("next"))))
    if language == "default":
        session.pop("interface_language", None)
    else:
        session["interface_language"] = language
    if user is not None:
        preferences.save(user, preferences.clean({"interface_language": language}, preferences.stored(user)),
                         response)
    return response


# Profile editing


def _require_profile_edit() -> dict[str, Any]:
    user = auth.current_user()
    if not service.can_edit_own_profile(user):
        abort(403)
    return user


@bp.route("/settings/profile", methods=["GET", "POST"])
def edit_profile():
    user = _require_profile_edit()
    if request.method == "POST":
        try:
            service.save_basics(user["id"], real_name=request.form.get("real_name"), bio=request.form.get("bio"),
                                birth_date=request.form.get("birth_date"))
            upload = request.files.get("avatar")
            if upload is not None and upload.filename:
                if not _image_upload_allowed(user, upload):
                    raise service.ProfileError("users.error.image_uploads_too_fast")
                service.save_avatar(user["id"], upload)
        except (service.ProfileError, storage.UploadError) as error:
            return _fail(error, "users.edit_profile")
        auth.flash_t("users.flash.profile_saved", "success")
        return redirect(url_for("users.edit_profile"))
    return render_template("users/edit_profile.html", user=user, tab="profile",
                           profile=service.get_profile(user["id"]) or {})


@bp.post("/settings/profile/avatar/remove")
def remove_avatar():
    user = _require_profile_edit()
    service.remove_avatar(user["id"])
    auth.flash_t("users.flash.avatar_removed", "success")
    return redirect(url_for("users.edit_profile"))


# Display preferences


@bp.route("/settings/display", methods=["GET", "POST"])
@auth.public_read
def display():
    user = auth.current_user()
    if request.method == "GET":
        prefs = preferences.current(user)
        return render_template("users/display.html", user=user, tab="display", display_prefs=prefs,
                               languages=enabled_languages(),
                               background_url=service.upload_url(prefs.get("background_image")),
                               max_background_mb=_mib("background_image_max_upload"))
    form = request.form
    data: dict[str, Any] = {key: form.get(key, "") for key in (
        "theme_mode", "font_scale", "contrast", "line_height", "letter_spacing",
        "sidebar_width", "content_max_width", *preferences.SEMANTIC_KEYS)}
    # Only visitors see a language field here (people with an account use the Account tab); a form
    # without it keeps the saved language, and an older form that still sends it is honoured.
    if "interface_language" in form:
        data["interface_language"] = form.get("interface_language", "")
    data["reduce_motion"] = 1 if form.get("reduce_motion") else 0
    data["dyslexic_font"] = 1 if form.get("dyslexic_font") else 0
    for key in preferences.COLOR_KEYS:
        data[key] = form.get(key, "") if form.get(f"{key}_on") else ""
    response = make_response(redirect(url_for("users.display")))
    preferences.save(user, preferences.clean(data, preferences.stored(user)), response)
    auth.flash_t("users.flash.display_saved", "success")
    return response


def _mib(setting: str) -> int:
    return max(1, getattr(current_app.config["BW"], setting) // (1024 * 1024))


@bp.post("/settings/display/reset")
@auth.public_read
def display_reset():
    response = make_response(redirect(url_for("users.display")))
    preferences.reset(auth.current_user(), response)
    auth.flash_t("users.flash.display_reset", "success")
    return response


@bp.post("/settings/display/background")
def background_upload():
    user, upload = auth.current_user(), request.files.get("background")
    try:
        if not _image_upload_allowed(user, upload):
            raise service.ProfileError("users.error.image_uploads_too_fast")
        preferences.save_background(user, upload)
    except (service.ProfileError, storage.UploadError) as error:
        return _fail(error, "users.display")
    auth.flash_t("users.flash.background_saved", "success")
    return redirect(url_for("users.display"))


@bp.post("/settings/display/background/remove")
def background_remove():
    preferences.remove_background(auth.current_user())
    auth.flash_t("users.flash.background_removed", "success")
    return redirect(url_for("users.display"))


# 1.4 JSON endpoints, still used by the theme switch.


@bp.get("/api/accessibility")
@auth.public_read
def api_preferences():
    return jsonify(preferences.current(auth.current_user()))


@bp.post("/api/accessibility")
@auth.public_read
def api_save_preferences():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": t("users.error.invalid_request")}), 400
    user = auth.current_user()
    allowed = {k: v for k, v in data.items()
               if k in preferences.DEFAULTS and k != "background_image" and k not in preferences.OWNED_KEYS}
    prefs = preferences.clean(allowed, preferences.stored(user))
    response = jsonify({"ok": True, "preferences": prefs})
    preferences.save(user, prefs, response)
    return response


@bp.post("/api/accessibility/reset")
@auth.public_read
def api_reset_preferences():
    user = auth.current_user()
    response = jsonify({"ok": True, "defaults": preferences.DEFAULTS})
    preferences.reset(user, response)
    return response


@bp.route("/api/accessibility/background", methods=["POST", "DELETE"])
def api_background():
    user = auth.current_user()
    if request.method == "DELETE":
        preferences.remove_background(user)
        return jsonify({"ok": True, "background_image": "", "url": ""})
    upload = request.files.get("file")
    if not _image_upload_allowed(user, upload):
        return jsonify({"error": t("users.error.image_uploads_too_fast")}), 429
    try:
        name = preferences.save_background(user, upload)
    except (service.ProfileError, storage.UploadError) as error:
        return jsonify({"error": t(error.key, **error.values)}), 400
    return jsonify({"ok": True, "background_image": name, "url": service.upload_url(name)})


# Sessions


@bp.get("/settings/sessions")
def sessions_page():
    """The sessions are on the Security tab."""
    return redirect(url_for("users.security", _anchor="sessions"))


@bp.post("/settings/sessions/<session_id>/revoke")
def revoke_session(session_id: str):
    _no_impersonation()
    user = auth.current_user()
    current = auth.current_session_id()
    if not sessions.revoke(user["id"], session_id):
        abort(404)
    if session_id == current:
        auth.end_session()
        auth.flash_t("users.flash.session_revoked", "info")
        return redirect(url_for("auth.login"))
    auth.flash_t("users.flash.session_revoked", "success")
    return redirect(url_for("users.security", _anchor="sessions"))


@bp.post("/settings/sessions/logout-all")
def logout_everywhere():
    _no_impersonation()
    auth.revoke_sessions(auth.current_user()["id"])
    auth.end_session()
    auth.flash_t("users.flash.signed_out_everywhere", "info")
    return redirect(url_for("auth.login"))


@bp.post("/settings/sessions/history/clear")
def clear_session_history():
    _no_impersonation()
    sessions.clear_history(auth.current_user()["id"])
    auth.flash_t("users.flash.history_cleared", "success")
    return redirect(url_for("users.security", _anchor="sessions"))


# Members and profiles


@bp.get("/users")
@auth.permission_required("search.users")
def members():
    viewer = auth.current_user()
    query = request.args.get("q", "")
    page = request.args.get("page", 1, type=int) or 1
    rows, pages_count = service.members(viewer, query, page)
    return render_template("users/members.html", members=rows, query=query, page=page, pages=pages_count,
                           can_open=auth.is_admin(viewer) or auth.has_permission("profile.view", viewer))


@bp.get("/users/me")
def my_profile():
    return redirect(url_for("users.profile", username=auth.current_user()["username"]))


def _renamed_profile(username: str, viewer: dict[str, Any]):
    """Follow a former name (an old ``@mention``) to the account that gave it up.

    Only for viewers who may open that profile, so the redirect does not reveal
    the new name of an account they cannot see.
    """
    target = accounts.by_id(accounts.former_holder(username))
    if target is None or not service.can_view_profile(target, service.get_profile(target["id"]), viewer):
        abort(404)
    return redirect(url_for("users.profile", username=target["username"]))


@bp.get("/users/<username>")
def profile(username: str):
    viewer = auth.current_user()
    target = accounts.by_username(username)
    if target is None:
        return _renamed_profile(username, viewer)
    record = service.get_profile(target["id"])
    if not service.can_view_profile(target, record, viewer):
        abort(404)
    is_own = viewer["id"] == target["id"]
    privileged = is_own or auth.is_admin(viewer)
    calendar = None
    years: list[int] = []
    if settings.get("profile_contribution_chart_enabled", 1):
        years = service.contribution_years(target["id"], viewer)
        year = request.args.get("year", type=int)
        if year not in years:
            year = utcnow().year
            if year not in years:
                years.insert(0, year)
        calendar = service.contribution_calendar(target["id"], viewer, year)
    return render_template(
        "users/profile.html", target=target, profile=record or {}, is_own=is_own, privileged=privileged,
        avatar_url=service.upload_url((record or {}).get("avatar_filename")),
        birthday=service.is_birthday(record), calendar=calendar, years=years,
        contributions=service.recent_contributions(target["id"], viewer),
        role_history=service.role_history(target["id"]) if privileged else [],
        can_edit=is_own and service.can_edit_own_profile(viewer),
    )
