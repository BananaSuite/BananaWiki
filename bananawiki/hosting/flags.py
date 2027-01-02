"""Internal flags and names of the portal's accounts (:mod:`bananawiki.core.flags`): **Administration → Accounts →
Internal flags** and each account's page.

Only the portal's administrators see them: no page or download of the account, no API answer and no wiki or app
mentions them. They are not the wikis' own, which each wiki's administrators keep for themselves.
Changes are written to the account's moderation log.
"""

from __future__ import annotations

from typing import Any

from ..core.flags import AccountForm, FlagStore
from . import events
from .db import db
from .errors import ServiceError


def _refuse(reason: str, **values: Any) -> ServiceError:
    return ServiceError(f"hosting.flags.error.{reason}", **values)


store = FlagStore(db, flags="hosting_flags", holders="hosting_account_flags", names="hosting_account_names",
                  holder="account_id", refuse=_refuse)


def change(account_id: str, form: AccountForm, *, actor_id: str) -> None:
    """Change an account's flags and internal name (:meth:`bananawiki.core.flags.FlagStore.change`)."""
    with db.transaction():
        changes = store.change(account_id, form)
        for action, names in (("added", changes.added), ("removed", changes.removed)):
            if names:
                events.record("account", account_id, f"account.flags.{action}", actor_id, ", ".join(names))
        if changes.renamed:
            events.record("account", account_id, "account.internal_name.changed", actor_id)


def delete(flag: dict[str, Any], *, actor_id: str) -> None:
    """Delete a flag; the log of every account that had it says that it was removed."""
    with db.transaction():
        for account_id in store.holder_ids(flag["id"]):
            events.record("account", account_id, "account.flags.removed", actor_id, flag["name"])
        store.delete(flag["id"])
