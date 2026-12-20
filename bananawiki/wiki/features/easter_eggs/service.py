"""Which easter eggs are on, and each account's sunglasses.

Administrators switch each egg under Admin -> Appearance
(``site_settings.easter_eggs``: JSON of egg id -> 0/1; an egg it does not
name is on). ``konami`` is the switch for every key-sequence egg
(:mod:`.easter`).

The sunglasses are a 0/1 key in the account's display preferences
(``users.accessibility``: ``mascot_shades``). Only that key is written here.
"""

from __future__ import annotations

import json
from typing import Any

from ... import settings
from ...db import db
from ..users import preferences

# In the order Appearance lists them: sunglasses after enough clicks on the logo, the key-sequence eggs,
# and the banana peeking into the "page not found" card.
EGGS = ("sunglasses", "konami", "peek")


def _saved_eggs() -> dict[str, Any]:
    try:
        saved = json.loads(settings.get("easter_eggs", "") or "{}")
    except ValueError:
        return {}
    return saved if isinstance(saved, dict) else {}


def eggs() -> dict[str, bool]:
    """Which easter eggs are on, by id (see :data:`EGGS`). Only a stored 0 switches one off."""
    saved = _saved_eggs()
    return {egg: saved.get(egg, 1) != 0 for egg in EGGS}


def save_eggs(chosen: dict[str, bool]) -> dict[str, bool]:
    """Switch the eggs named in *chosen* on or off; returns the ones that changed, with their new state."""
    current = eggs()
    changed = {egg: bool(on) for egg, on in chosen.items() if egg in EGGS and bool(on) != current[egg]}
    if changed:
        stored = {**_saved_eggs(), **{egg: int(on) for egg, on in {**current, **changed}.items()}}
        settings.update({"easter_eggs": json.dumps(stored, sort_keys=True)})
    return changed


def shades_on(user: dict[str, Any] | None) -> bool:
    """Whether *user* has the sunglasses on (never while the egg is switched off)."""
    if user is None or not eggs()["sunglasses"]:
        return False
    return preferences.stored(user).get("mascot_shades") in (1, "1", True)


def set_shades(user: dict[str, Any], on: bool) -> None:
    with db.transaction():
        raw = db.scalar("SELECT accessibility FROM users WHERE id = ?", (user["id"],))
        db.execute("UPDATE users SET accessibility = ? WHERE id = ?",
                   (json.dumps({**preferences.parse(raw), "mascot_shades": 1 if on else 0}), user["id"]))
