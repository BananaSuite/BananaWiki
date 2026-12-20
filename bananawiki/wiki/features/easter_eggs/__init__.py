"""Easter eggs: hidden surprises an administrator can switch off one by one under Admin -> Appearance.

* **Sunglasses**: clicking the top bar's banana enough times puts sunglasses on it (saved per account),
  as many clicks again take them off.
* **Key sequences**: the Konami code and any sequence administrators design rain bananas or emoji down
  the page (:mod:`.easter`). Everyone sees them, signed in or not.
* **Peek**: the banana peeks into the "page not found" card.

Switching the feature off removes all of them; the logo stays.
"""

from __future__ import annotations

from flask import g, render_template, url_for
from markupsafe import Markup

from ....core import eggs as shared
from ....core import mascot as sprite
from ....core.web import CSRF_HEADERS, csrf_token
from ... import auth
from ...i18n import t
from ...registry import Feature
from ...templating import accessibility_prefs
from . import easter, service
from .routes import bp, save_with_appearance, user_section


def topbar() -> str:
    user = auth.current_user()
    if user is None:
        return ""
    shades = service.shades_on(user)
    clicks = sprite.CLICKS_FOR_SHADES if service.eggs()["sunglasses"] else 0
    return render_template("easter_eggs/_topbar.html", sprite=sprite.svg("shades" if shades else "normal"),
                           shades=shades, clicks=clicks)


def head() -> str:
    """The key-sequence eggs for banana-eggs.js, in <head> before any page content; nothing while they are off."""
    playable = easter.playable()
    if not playable:
        return ""
    user = auth.current_user()
    signed_in = user is not None and not auth.is_impersonating()
    found_url = url_for("easter_eggs.egg_found", egg_id="EGG").replace("/EGG/", "/{id}/")
    config = shared.client_config(
        {"eggs": playable}, found_url=found_url if signed_in else None,
        page_url=url_for("easter_eggs.easter_egg_page"), signed_in=signed_in,
        csrf_header=CSRF_HEADERS[0] if signed_in else None, csrf_token=csrf_token() if signed_in else "",
        reduce_motion=accessibility_prefs().reduce_motion,
        strings={"found": t("easter_eggs.eggs.found"), "open_page": t("easter_eggs.eggs.open_page")})
    # script_json escapes <, > and & so the JSON cannot end the element early.
    return render_template("easter_eggs/_eggs_head.html", config=Markup(shared.script_json(config)))


def error_card(code: int | str = 0) -> str:
    if str(code) != "404" or not service.eggs()["peek"]:
        return ""
    shades = service.shades_on(auth.current_user())
    return render_template("easter_eggs/_peek.html", sprite=sprite.svg("shades" if shades else "normal"))


def admin_section() -> str:
    eggs = service.eggs()
    submitted = g.get("easter_egg_submitted")
    options = {
        "strings": {name: t(f"easter_eggs.eggs.editor.{name}", n="{n}", s="{s}") for name in EDITOR_STRINGS},
        "emojis": shared.EMOJIS, "badges": [], "mascot": True, "egg": NEW_EGG,
        "reset": shared.default_config()["eggs"], "buttonClass": "btn btn--small",
    }
    # After a refused Save the switches and the list show what was sent, not what is stored.
    return render_template("easter_eggs/_admin.html", eggs=eggs, egg_ids=service.EGGS,
                           switches=g.get("easter_egg_switches") or eggs,
                           clicks=sprite.CLICKS_FOR_SHADES, egg_list=submitted or easter.stored_text(),
                           egg_errors=g.get("easter_egg_errors") or [], editor=Markup(shared.script_json(options)))


# The editor's labels (SPEC.md of banana-eggs/v1), translated as easter_eggs.eggs.editor.<name>.
EDITOR_STRINGS = ("title", "add", "remove", "preview", "reset", "record", "stop", "konami", "keys", "keys_hint",
                  "keys_empty", "key_space", "id", "enabled", "sprite", "sprite_emoji", "sprite_mascot", "emoji",
                  "emoji_pick", "count", "speed_min", "speed_max", "delay", "unlock", "unlock_page", "unlock_toast",
                  "unlock_none", "unlock_delay", "record_find", "message", "limit")
# What "Add" starts from: a banana shower that shows a message, keys still to record.
NEW_EGG = {"enabled": True, "keys": [], "sprite": {"type": "emoji", "value": shared.BANANA}, "count": 30,
           "speed_min": 1.5, "speed_max": 3.5, "delay": 80, "unlock": {"action": "toast", "delay": 2500},
           "record": True, "badge": None, "message": ""}


FEATURE = Feature(
    id="easter_eggs",
    name="feature.easter_eggs.name",
    description="feature.easter_eggs.description",
    toggle="plugin",
    blueprints=[bp],
    interceptors={"admin.appearance.save": save_with_appearance},
    slots={
        "topbar.brand": topbar,
        "admin.appearance": admin_section,
        "admin.user_detail": user_section,
        "error.card": error_card,
        "page.head": head,
    },
)
