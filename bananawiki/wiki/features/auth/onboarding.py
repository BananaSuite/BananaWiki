"""The administrator's first-run wizard: basics, features and the built-in user guide."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from flask import current_app

from ....core.timeutil import now_sql
from ... import accounts, i18n, migrations, settings
from ...db import db
from ...registry import Feature, is_enabled, registry, set_enabled, switch_refusal
from ..audit.service import record_settings
from . import docs

MAX_SITE_NAME = 100


@dataclass
class Choices:
    site_name: str
    language: str
    theme: str
    mode: str
    features: set[str]
    new_user_intro: bool
    docs_language: str | None


def switchable_features() -> list[Feature]:
    """Features the wizard may switch: not core, not hidden by the operator, and not refused to the
    person at the keyboard (only owners and superusers may switch the audit log off)."""
    cfg = current_app.config["BW"]
    return [
        feature for feature in registry().ordered()
        if feature.toggle != "always"
        and feature.id not in cfg.managed_plugin_denylist
        and switch_refusal(feature.id, not is_enabled(feature.id)) is None
    ]


def feature_options() -> list[dict[str, Any]]:
    return [{"id": f.id, "name": f.name, "description": f.description, "enabled": is_enabled(f.id),
             "default": f.default_enabled}
            for f in switchable_features()]



def parse(form: Any) -> Choices:
    """Read and validate the wizard form; raises :class:`accounts.AccountError`."""
    site_name = " ".join((form.get("site_name") or "").split()) or "BananaWiki"
    if len(site_name) > MAX_SITE_NAME:
        raise accounts.AccountError("auth.onboarding.error.site_name_too_long", limit=MAX_SITE_NAME)
    language = form.get("language") or ""
    if language not in i18n.enabled_languages():
        language = settings.get("interface_language") or "en"
    theme = form.get("default_theme_mode") if form.get("default_theme_mode") in ("dark", "light") else "dark"
    mode = "advanced" if form.get("mode") == "advanced" else "easy"
    # The guide is written in the wiki's language when there is one in it, else in English.
    docs_language = (language if language in docs.LANGUAGES else "en") if form.get("spawn_docs") else None
    return Choices(
        site_name=site_name, language=language, theme=theme, mode=mode,
        features=set(form.getlist("features")), new_user_intro=bool(form.get("new_user_intro_enabled")),
        docs_language=docs_language,
    )


def apply(choices: Choices, admin: dict[str, Any]) -> None:
    """Save the wizard's choices."""
    with db.transaction():
        values = {
            "site_name": choices.site_name,
            "interface_language": choices.language,
            "default_theme_mode": choices.theme,
            "new_user_intro_enabled": 1 if choices.new_user_intro else 0,
        }
        previous = settings.load()
        settings.update(values)
        # Before the feature switches below, which may turn the audit log off.
        record_settings(previous, values, via="onboarding")
        for feature in switchable_features():
            wanted = feature.default_enabled if choices.mode == "easy" else feature.id in choices.features
            if wanted != is_enabled(feature.id):
                set_enabled(feature.id, wanted)
        now = now_sql()
        db.execute(
            "UPDATE users SET onboarding_required = 0, onboarding_completed_at = ?, intro_required = 1 WHERE id = ?",
            (now, admin["id"]),
        )
        _translate_home_page(choices.language)
    if choices.docs_language:
        docs.spawn(variant="full", language=choices.docs_language, actor_id=admin["id"])


def _translate_home_page(language: str) -> None:
    """Put the page a new database starts with into the wiki's language, unless it was edited."""
    db.execute(
        "UPDATE pages SET title = ?, content = ? WHERE is_home = 1 AND content = ? "
        "AND NOT EXISTS (SELECT 1 FROM page_history h WHERE h.page_id = pages.id)",
        (i18n.t_lang(language, "auth.onboarding.home_title"), i18n.t_lang(language, "auth.onboarding.home_body"),
         migrations.DEFAULT_HOME),
    )


def mark_intro_for_new_user(user: dict[str, Any]) -> None:
    """``user.created`` handler: new accounts see the introduction when the site asks for it."""
    if settings.get("new_user_intro_enabled") and not user.get("intro_required"):
        db.execute("UPDATE users SET intro_required = 1 WHERE id = ?", (user["id"],))
