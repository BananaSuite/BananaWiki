"""Internal flags and names: what administrators note down about accounts, which nobody else sees.

An operator who lets anyone sign up marks the accounts they know ("Internal", "Friends", "To check") without
giving them a role, and writes down who the person is ("Luca, from the school"). An account has any number of
flags and one name; either works without the other. They grant nothing and take nothing away, and the account
itself is never told.

The wiki (:mod:`bananawiki.wiki.features.admin.flags`) and the hosting portal (:mod:`bananawiki.hosting.flags`)
each keep their own, in their own three tables: the flags, which account has which, and the names. All are left
out of everything an account may read or download about itself. Logs say that a name changed, never the name: they
outlive the account.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from .numbers import ascii_int
from .sqlite import Session

# The colours of the design system's badges: each theme gives them enough contrast.
COLORS = ("neutral", "info", "success", "warning", "danger")
MAX_NAME = 40
MAX_DESCRIPTION = 200
MAX_FLAGS = 100
MAX_ACCOUNT_NAME = 100
UNKNOWN = "none"  # the filter for accounts with neither a flag nor a name


def ids(values: Iterable[Any]) -> set[int]:
    """The flag ids among *values* (a form's list); anything else is left out."""
    return {number for value in values if (number := ascii_int(value, 15)) is not None}


def choice(value: Any) -> int | str:
    """A list's filter: a flag's id, :data:`UNKNOWN`, or ``""`` for every account."""
    return UNKNOWN if value == UNKNOWN else ascii_int(value, 15) or ""


def _line(text: str | None) -> str:
    return " ".join((text or "").split())


@dataclass
class AccountForm:
    """The internal information of one account as its page sends it (:meth:`FlagStore.change`).

    *shown* are the flags the page listed and *checked* the ticked ones; *new_flag* is the name of one more.
    *name* is the account's internal name, None when the form does not have it.
    """

    checked: set[int] = field(default_factory=set)
    shown: set[int] = field(default_factory=set)
    new_flag: str = ""
    name: str | None = None

    @classmethod
    def from_form(cls, form: Any) -> AccountForm:
        """Fields ``flags`` and ``shown_flags`` (ids), ``new_flag`` and ``internal_name``."""
        return cls(checked=ids(form.getlist("flags")), shown=ids(form.getlist("shown_flags")),
                   new_flag=_line(form.get("new_flag")),
                   name=_line(form.get("internal_name")) if "internal_name" in form else None)


@dataclass
class Changes:
    """What a form changed: the flags put on and taken off (their names), the flag made for it, if any, and
    whether the account's internal name changed."""

    added: list[str]
    removed: list[str]
    made: dict[str, Any] | None
    renamed: bool


class FlagStore:
    """The flags of one application.

    *flags*, *holders* and *names* name its tables and *holder* the account column of the last two (names written
    in the code, never input). *refuse* makes the application's own error from a reason (``name_required``…) and its
    values.
    """

    def __init__(self, db: Session, *, flags: str, holders: str, names: str, holder: str,
                 refuse: Callable[..., Exception]) -> None:
        self.db = db
        self.refuse = refuse
        self._flags, self._holders, self._names, self._holder = flags, holders, names, holder

    # The flags

    def all(self) -> list[dict[str, Any]]:
        """Every flag by name, with how many accounts have it (``holders``)."""
        return self.db.all(
            f"SELECT f.*, (SELECT COUNT(*) FROM {self._holders} h WHERE h.flag_id = f.id) AS holders "
            f"FROM {self._flags} f ORDER BY f.name COLLATE NOCASE"
        )

    def get(self, flag_id: int) -> dict[str, Any] | None:
        return self.db.one(
            f"SELECT f.*, (SELECT COUNT(*) FROM {self._holders} h WHERE h.flag_id = f.id) AS holders "
            f"FROM {self._flags} f WHERE f.id = ?", (flag_id,)
        )

    def by_name(self, name: str) -> dict[str, Any] | None:
        return self.db.one(f"SELECT * FROM {self._flags} WHERE name = ? COLLATE NOCASE", (_line(name),))

    def _clean(self, name: str | None, description: str | None, color: str | None) -> dict[str, str]:
        name, description = _line(name), _line(description)
        if not name:
            raise self.refuse("name_required")
        if len(name) > MAX_NAME:
            raise self.refuse("name_too_long", maximum=MAX_NAME)
        if len(description) > MAX_DESCRIPTION:
            raise self.refuse("description_too_long", maximum=MAX_DESCRIPTION)
        if color not in COLORS:
            raise self.refuse("invalid_color")
        return {"name": name, "description": description, "color": color}

    def create(self, name: str | None, description: str | None = "", color: str | None = "neutral") -> dict[str, Any]:
        values = self._clean(name, description, color)
        with self.db.transaction():
            if self.by_name(values["name"]):
                raise self.refuse("name_taken")
            if int(self.db.scalar(f"SELECT COUNT(*) FROM {self._flags}", default=0)) >= MAX_FLAGS:
                raise self.refuse("too_many", maximum=MAX_FLAGS)
            return {"id": self.db.insert(self._flags, values), **values}

    def update(self, flag_id: int, name: str | None, description: str | None, color: str | None) -> dict[str, Any]:
        values = self._clean(name, description, color)
        with self.db.transaction():
            namesake = self.by_name(values["name"])
            if namesake is not None and namesake["id"] != flag_id:
                raise self.refuse("name_taken")
            if not self.db.update(self._flags, values, "id = ?", (flag_id,)):
                raise self.refuse("not_found")
        return {"id": flag_id, **values}

    def delete(self, flag_id: int) -> None:
        """Delete a flag and take it off every account that has it."""
        with self.db.transaction():
            self.db.execute(f"DELETE FROM {self._holders} WHERE flag_id = ?", (flag_id,))
            if not self.db.execute(f"DELETE FROM {self._flags} WHERE id = ?", (flag_id,)).rowcount:
                raise self.refuse("not_found")

    # The accounts

    def in_use(self) -> bool:
        """Whether there is any flag or name: lists show nothing about them until then."""
        return bool(self.db.scalar(f"SELECT EXISTS (SELECT 1 FROM {self._flags}) OR EXISTS (SELECT 1 FROM {self._names})"))

    def name_of(self, account_id: str) -> str:
        """The internal name of one account, or ``""``."""
        return self.db.scalar(f"SELECT name FROM {self._names} WHERE {self._holder} = ?", (account_id,), default="")

    def of(self, account_id: str) -> list[dict[str, Any]]:
        """The flags of one account, by name."""
        return self.db.all(
            f"SELECT f.* FROM {self._flags} f JOIN {self._holders} h ON h.flag_id = f.id "
            f"WHERE h.{self._holder} = ? ORDER BY f.name COLLATE NOCASE", (account_id,)
        )

    def holder_ids(self, flag_id: int) -> list[str]:
        """The accounts that have a flag."""
        return self.db.column(f"SELECT {self._holder} FROM {self._holders} WHERE flag_id = ?", (flag_id,))

    def add_to(self, accounts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Give each of *accounts* (rows with ``id``) its ``flags`` and ``internal_name``; returns them."""
        held: dict[str, list[dict[str, Any]]] = {account["id"]: [] for account in accounts}
        among = f"h.{self._holder} IN (SELECT value FROM json_each(?))"
        wanted = (json.dumps(list(held)),)
        for row in self.db.all(
            f"SELECT h.{self._holder} AS holder_id, f.* FROM {self._holders} h JOIN {self._flags} f ON f.id = h.flag_id "
            f"WHERE {among} ORDER BY f.name COLLATE NOCASE", wanted
        ):
            held[row["holder_id"]].append(row)
        names = {row["holder_id"]: row["name"] for row in self.db.all(
            f"SELECT h.{self._holder} AS holder_id, h.name FROM {self._names} h WHERE {among}", wanted)}
        for account in accounts:
            account["flags"], account["internal_name"] = held[account["id"]], names.get(account["id"], "")
        return accounts

    def change(self, account_id: str, form: AccountForm) -> Changes:
        """Apply an account's form.

        A flag the form did not show (made, or given by someone else, after the page was opened) stays as it
        is. The new flag is made when none has that name yet; otherwise the account gets the one that has it.
        """
        if len(form.name or "") > MAX_ACCOUNT_NAME:
            raise self.refuse("account_name_too_long", maximum=MAX_ACCOUNT_NAME)
        with self.db.transaction():
            made, checked = None, form.checked
            if form.new_flag:
                named = self.by_name(form.new_flag)
                if named is None:
                    named = made = self.create(form.new_flag)
                checked = checked | {named["id"]}
            before = {flag["id"]: flag["name"] for flag in self.of(account_id)}
            added = {flag["id"]: flag["name"] for flag in self.all() if flag["id"] in checked - set(before)}
            removed = {flag_id: name for flag_id, name in before.items() if flag_id in form.shown - checked}
            self.db.executemany(f"INSERT INTO {self._holders} ({self._holder}, flag_id) VALUES (?, ?)",
                                [(account_id, flag_id) for flag_id in added])
            self.db.executemany(f"DELETE FROM {self._holders} WHERE {self._holder} = ? AND flag_id = ?",
                                [(account_id, flag_id) for flag_id in removed])
            renamed = form.name is not None and form.name != self.name_of(account_id)
            if renamed:
                self.db.execute(f"DELETE FROM {self._names} WHERE {self._holder} = ?", (account_id,))
                if form.name:
                    self.db.insert(self._names, {self._holder: account_id, "name": form.name})
        return Changes(list(added.values()), list(removed.values()), made, renamed)

    def move(self, source_id: str, target_id: str) -> None:
        """Account *source_id* was merged into *target_id*, which gets its flags, and its name unless it has one."""
        self.db.execute(f"INSERT OR IGNORE INTO {self._holders} ({self._holder}, flag_id) "
                        f"SELECT ?, flag_id FROM {self._holders} WHERE {self._holder} = ?", (target_id, source_id))
        self.db.execute(f"INSERT OR IGNORE INTO {self._names} ({self._holder}, name) "
                        f"SELECT ?, name FROM {self._names} WHERE {self._holder} = ?", (target_id, source_id))
        self.clear(source_id)

    def clear(self, account_id: str) -> None:
        for table in (self._holders, self._names):
            self.db.execute(f"DELETE FROM {table} WHERE {self._holder} = ?", (account_id,))
