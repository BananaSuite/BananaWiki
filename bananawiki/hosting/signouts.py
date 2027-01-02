"""Single sign-out: the portal tells its wikis to end an account's platform sessions.

Wikis keep their own sessions, so a portal account that changes its password,
is suspended, deleted, scheduled for deletion or merged away, or that signs
out of a wiki from its account page, would otherwise stay signed in to every
wiki it reached through platform sign-in. Each of those queues one row per
wiki the account is known to (a link to a wiki account, a remembered consent
or a live access token) in ``hosting_oauth_signouts``. A repeated event
replaces the identical older one, so the queue holds at most one event per
wiki, account, wiki account and reason, however often an account signs out.

Apps (BananaChat, BananaGit, anything registered under **Developer apps**) get
the same events in ``hosting_oauth_app_signouts``, one row per app the account
allowed or holds a token for, and fetch them from the same endpoint with their
own client credentials (without ``wiki_user_id``: an app keeps its own link to
the portal account). Signing out of any wiki or app asks the portal to sign the
account out of all of them (``POST /oauth/signout``), and signing out of the
portal does too: one sign-out ends the account's sessions across the suite.

Wikis fetch their rows with their client credentials
(``GET /oauth/signouts?after=<id>``, see :mod:`.routes.oauth`), every few
seconds while a linked account uses the wiki and every minute otherwise, and
end the sessions that the linked wiki account started *before* the row was
written, with whatever it signed in. Fetching a row twice, or every row
again after the portal was restored from a backup, therefore never ends a
session that started later. For ``owner_changed`` (the account no longer owns
the wiki) the wiki also drops its own link to the wiki account when that link
is no newer than the row, as the portal drops its copy: a former owner who
had connected the wiki's administrator account must not keep signing in as it. Nothing is pushed to the wikis: the portal never
opens connections to tenant containers.

A deleted account sends ``deleted`` or ``deleted_everywhere``, as the administrator chose
(:data:`bananawiki.hosting.accounts.LINKED_CHOICES`). After ``deleted`` each wiki and app drops its link
and keeps the account it linked, as an ordinary account of its own; after ``deleted_everywhere`` it
deletes that account too (its contributions stay, credited to a deleted account), unless it is the
last administrator there, which keeps it unlinked. Both only reach a link made at or before the event.
The administrator may choose per wiki and app, so one deletion can send either to each of them (*choices*).
So may the holder who deletes their own account: that is stored as ``deleted_by_holder`` and sent as
``deleted_everywhere`` with ``by_holder``, so a wiki can refuse what its own rules do not let the holder do
(a suspended member deleting their account).
Wikis and apps from before this release only end the sessions.
"""

from __future__ import annotations

from typing import Any

from ..core.timeutil import now_sql, sql_in
from .db import db

RETENTION_DAYS = 30
PAGE_SIZE = 200
HOLDER_DELETED = "deleted_by_holder"  # sent as "deleted_everywhere" with by_holder (see above)
REASONS = frozenset({
    "signed_out", "access_removed", "password_changed", "suspended", "deleted", "deleted_everywhere",
    HOLDER_DELETED, "deletion_scheduled", "merged", "owner_changed",
})


def _wikis_of(account_id: str, instance_id: str | None) -> list[dict[str, Any]]:
    """The wikis that may hold sessions of *account_id*, with the wiki account the portal links it to there."""
    where = " AND i.id = ?" if instance_id else ""
    params: list[Any] = [account_id, account_id, account_id]
    if instance_id:
        params.append(instance_id)
    return db.all(
        "SELECT i.id AS instance_id, COALESCE(l.wiki_user_id, '') AS wiki_user_id FROM instances i "
        "LEFT JOIN hosting_oauth_account_links l ON l.instance_id = i.id AND l.account_id = ? "
        "WHERE (l.id IS NOT NULL "
        "OR EXISTS (SELECT 1 FROM hosting_oauth_grants g WHERE g.instance_id = i.id AND g.account_id = ?) "
        "OR EXISTS (SELECT 1 FROM hosting_oauth_access_tokens t WHERE t.client_id = i.oauth_client_id "
        "AND t.account_id = ?))" + where,
        params,
    )


def _apps_of(account_id: str) -> list[str]:
    """The apps that may hold sessions of *account_id*: allowed by it, holding one of its tokens, or saying that
    an account there is connected to it (one made from the portal that nobody opened yet)."""
    return [row["id"] for row in db.all(
        "SELECT a.id FROM hosting_oauth_apps a WHERE "
        "EXISTS (SELECT 1 FROM hosting_oauth_app_grants g WHERE g.app_id = a.id AND g.account_id = ?) "
        "OR EXISTS (SELECT 1 FROM hosting_oauth_access_tokens t WHERE t.client_id = a.client_id AND t.account_id = ?) "
        "OR EXISTS (SELECT 1 FROM hosting_app_accounts c WHERE c.app_id = a.id AND c.account_id = ?)",
        (account_id, account_id, account_id))]


def known_to(client: dict[str, Any], account_id: str) -> bool:
    """Whether the wiki or app *client* may hold sessions of *account_id* (so it may sign the account out)."""
    if not account_id:
        return False
    if str(client.get("client_id") or "").startswith("bwa_"):
        return client["id"] in _apps_of(account_id)
    return bool(_wikis_of(account_id, client["id"]))


def queue(account_id: str, reason: str, *, instance_id: str | None = None,
          choices: dict[str, str] | None = None) -> int:
    """Ask every wiki and app of *account_id* (or only the wiki *instance_id*) to sign it out; returns how many
    wikis were asked (apps are not counted: the portal's messages speak of wikis). *choices* gives some of
    them another reason, by ``wiki:<id>`` or ``app:<id>``."""
    choices = choices or {}
    for given in (reason, *choices.values()):
        if given not in REASONS:
            raise ValueError(f"Unknown sign-out reason: {given}")
    if not account_id:
        return 0
    now = now_sql()
    rows = _wikis_of(account_id, instance_id)
    with db.transaction():
        for row in rows:
            wiki_user_id, why = str(row["wiki_user_id"])[:128], choices.get(f"wiki:{row['instance_id']}", reason)
            # A newer event reaches every session and link an identical older one does, so repeated
            # sign-outs replace it: an account keeps at most one event per wiki, wiki account and reason.
            # Ids are AUTOINCREMENT, so the new event's id is always beyond the wiki's cursor.
            db.execute("DELETE FROM hosting_oauth_signouts WHERE instance_id = ? AND account_id = ? "
                       "AND wiki_user_id = ? AND reason = ?", (row["instance_id"], account_id, wiki_user_id, why))
            db.insert("hosting_oauth_signouts", {"instance_id": row["instance_id"], "account_id": account_id,
                                                 "wiki_user_id": wiki_user_id, "reason": why, "created_at": now})
        for app_id in [] if instance_id else _apps_of(account_id):
            queue_for_app(account_id, app_id, choices.get(f"app:{app_id}", reason))
    return len(rows)


def queue_for_app(account_id: str, app_id: str, reason: str) -> None:
    """Ask the app *app_id* to sign *account_id* out."""
    with db.transaction():
        db.execute("DELETE FROM hosting_oauth_app_signouts WHERE app_id = ? AND account_id = ? AND reason = ?",
                   (app_id, account_id, reason))
        db.insert("hosting_oauth_app_signouts", {"app_id": app_id, "account_id": account_id, "reason": reason,
                                                 "created_at": now_sql()})


def _sent(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """*rows* as wikis and apps get them, which know ``deleted_everywhere`` and may not know ``by_holder``."""
    for row in rows:
        row["by_holder"] = row["reason"] == HOLDER_DELETED
        if row["by_holder"]:
            row["reason"] = "deleted_everywhere"
    return rows


def pending(instance_id: str, after: int, limit: int = PAGE_SIZE) -> tuple[list[dict[str, Any]], int]:
    """``(events after *after*, the latest event id of the wiki)`` for one wiki, oldest first.

    A wiki whose cursor is beyond the latest id (the portal was restored
    from an older backup) starts again from 0.
    """
    limit = max(1, min(int(limit), PAGE_SIZE))
    rows = db.all(
        "SELECT id, account_id, wiki_user_id, reason, created_at FROM hosting_oauth_signouts "
        "WHERE instance_id = ? AND id > ? ORDER BY id LIMIT ?", (instance_id, max(0, int(after)), limit),
    )
    latest = int(db.scalar("SELECT MAX(id) FROM hosting_oauth_signouts WHERE instance_id = ?", (instance_id,),
                           default=0) or 0)
    return _sent(rows), latest


def pending_for_app(app_id: str, after: int, limit: int = PAGE_SIZE) -> tuple[list[dict[str, Any]], int]:
    """:func:`pending` for an app: ``(events after *after*, the latest event id of the app)``."""
    limit = max(1, min(int(limit), PAGE_SIZE))
    rows = db.all(
        "SELECT id, account_id, '' AS wiki_user_id, reason, created_at FROM hosting_oauth_app_signouts "
        "WHERE app_id = ? AND id > ? ORDER BY id LIMIT ?", (app_id, max(0, int(after)), limit),
    )
    latest = int(db.scalar("SELECT MAX(id) FROM hosting_oauth_app_signouts WHERE app_id = ?", (app_id,),
                           default=0) or 0)
    return _sent(rows), latest


def prune(retention_days: int = RETENTION_DAYS) -> int:
    cutoff = sql_in(days=-retention_days)
    pruned = db.execute("DELETE FROM hosting_oauth_signouts WHERE created_at < ?", (cutoff,)).rowcount
    return pruned + db.execute("DELETE FROM hosting_oauth_app_signouts WHERE created_at < ?", (cutoff,)).rowcount
