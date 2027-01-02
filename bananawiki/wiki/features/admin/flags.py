"""Internal flags and names of the wiki's accounts (:mod:`bananawiki.core.flags`): **Admin → Internal flags**
and each account's page.

Every administrator sees all of them and may write them for any account, also one they may not change: they are
notes and change nothing about the account (:func:`.service.change_flags`). Whoever is not an administrator
never sees them, nor does an administrator who is viewing the wiki as a member.
"""

from __future__ import annotations

from typing import Any

from ....core.flags import FlagStore
from ...accounts import AccountError
from ...db import db
from ..audit.service import record


def _refuse(reason: str, **values: Any) -> AccountError:
    return AccountError(f"admin.flags.error.{reason}", **values)


store = FlagStore(db, flags="internal_flags", holders="user_internal_flags", names="user_internal_names",
                  holder="user_id", refuse=_refuse)


def _audit(action: str, flag: dict[str, Any], **details: Any) -> None:
    record(action, target_type="flag", target_id=flag["id"], details={"name": flag["name"], **details})


def created(flag: dict[str, Any]) -> None:
    """Record a flag made on its page or from an account's."""
    _audit("flag.created", flag)


def create(form: Any) -> dict[str, Any]:
    flag = store.create(form.get("name"), form.get("description"), form.get("color"))
    created(flag)
    return flag


def update(flag: dict[str, Any], form: Any) -> None:
    after = store.update(flag["id"], form.get("name"), form.get("description"), form.get("color"))
    changed = [key for key in ("name", "description", "color") if after[key] != flag[key]]
    if changed:
        _audit("flag.updated", after, changed=", ".join(changed),
               **({"previous_name": flag["name"]} if "name" in changed else {}))


def delete(flag: dict[str, Any]) -> None:
    store.delete(flag["id"])
    _audit("flag.deleted", flag, holders=flag["holders"])
