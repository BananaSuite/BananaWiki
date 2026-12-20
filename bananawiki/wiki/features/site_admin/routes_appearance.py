"""Appearance views: colours, themes and the site icon. Icon actions answer JSON to scripts."""

from __future__ import annotations

import io
import json
from typing import Any

from flask import jsonify, redirect, render_template, request, send_file, url_for

from ... import auth, registry, settings
from ...i18n import t
from ...templating import FAVICON_PRESETS, THEME_DEFAULTS
from ..audit import record
from . import appearance
from .appearance import AppearanceError
from .blueprint import bp


def _page():
    return redirect(url_for("site_admin.appearance"))


def _answer(error: AppearanceError | None = None, message: str = "common.saved", **payload: Any):
    """JSON for scripts, a flash and a redirect for forms."""
    if auth.wants_json():
        if error:
            return jsonify({"ok": False, "error": t(error.key, **error.values)}), 400
        return jsonify({"ok": True, **payload})
    if error:
        auth.flash_t(error.key, "error", **error.values)
    else:
        auth.flash_t(message, "success")
    return _page()


@bp.get("/admin/appearance", endpoint="appearance")
@auth.admin_required
def appearance_page():
    kind, custom = appearance.selection()
    # Shown again after a refused Save (a section of another feature refused it): the colours as sent.
    sent = request.form if request.method == "POST" else None
    return render_template(
        "site_admin/appearance.html", palettes=appearance.palettes(sent), editable_colors=appearance.EDITABLE_COLORS,
        default_mode=appearance.default_mode(sent),
        defaults=THEME_DEFAULTS, presets=FAVICON_PRESETS, customs=appearance.custom_icons(),
        selected_type=kind, selected_custom=custom,
        column=appearance.color_column,
    )


@bp.post("/admin/appearance/colors")
@auth.admin_required
def save_colors():
    """The page's one Save: the colours, and the fields other features' sections add to the form (the
    admin.appearance slot), which they store through the ``admin.appearance.save`` interceptor point. A
    section that refuses its fields answers with the page again; then the colours are not stored either."""
    try:
        values = appearance.parse_colors(request.form)
    except AppearanceError as error:
        return _answer(error)
    refused = registry.intercept("admin.appearance.save", form=request.form)
    if refused is not None:
        return refused
    settings.update(values)
    record("appearance.updated")
    return _answer()


@bp.post("/admin/appearance/reset")
@auth.admin_required
def reset_colors():
    settings.update(appearance.default_colors())
    record("appearance.theme_reset")
    return _answer(message="site_admin.appearance.reset_done")


@bp.get("/admin/appearance/theme/export")
@auth.admin_required
def theme_export():
    body = json.dumps(appearance.theme_payload(), ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
    return send_file(io.BytesIO(body), mimetype="application/json", as_attachment=True,
                     download_name=appearance.theme_filename())


@bp.post("/admin/appearance/theme/import")
@auth.admin_required
def theme_import():
    try:
        values = appearance.parse_theme_file(request.files.get("theme_file"))
    except AppearanceError as error:
        return _answer(error)
    settings.update(values)
    record("appearance.theme_imported")
    return _answer(message="site_admin.appearance.theme_imported")


# Site icon


def _favicon_route(rule: str, name: str):
    def decorate(view):
        bp.add_url_rule(f"/admin/appearance/favicon/{rule}", name, view, methods=["POST"])
        return view

    return decorate


def _data() -> dict[str, Any]:
    if request.is_json:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}
    return request.form.to_dict()


@auth.admin_required
def favicon_select():
    data = _data()
    kind = str(data.get("favicon_type") or "").strip()
    custom = str(data.get("favicon_custom") or "").strip()
    try:
        appearance.select(kind, custom)
    except AppearanceError as error:
        return _answer(error)
    record("favicon.selected", target_type="favicon", target_id=custom or kind)
    return _answer(message="site_admin.favicon.selected", type=kind, filename=custom)


@auth.admin_required
def favicon_upload():
    try:
        name = appearance.upload_icon(request.files.get("file"))
    except AppearanceError as error:
        return _answer(error)
    record("favicon.uploaded", target_type="favicon", target_id=name)
    return _answer(message="site_admin.favicon.uploaded", filename=name, type="custom", selected=True)


@auth.admin_required
def favicon_delete():
    name = str(_data().get("filename") or "").strip()
    try:
        was_selected = appearance.delete_icon(name)
    except AppearanceError as error:
        return _answer(error)
    record("favicon.deleted", target_type="favicon", target_id=name)
    return _answer(message="site_admin.favicon.deleted", deleted=name,
                   fallback_type="yellow" if was_selected else None)


@auth.admin_required
def favicon_reorder():
    data = _data()
    try:
        if "order" in data:
            if not isinstance(data["order"], list):
                raise AppearanceError("site_admin.favicon.error.order")
            appearance.reorder(data["order"])
        else:
            appearance.move(str(data.get("filename") or ""), -1 if data.get("direction") == "up" else 1)
    except AppearanceError as error:
        return _answer(error)
    return _answer(message="site_admin.favicon.reordered")


_favicon_route("select", "favicon_select")(favicon_select)
_favicon_route("upload", "favicon_upload")(favicon_upload)
_favicon_route("delete", "favicon_delete")(favicon_delete)
_favicon_route("reorder", "favicon_reorder")(favicon_reorder)


