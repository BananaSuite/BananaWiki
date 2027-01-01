"""Version 22: an account's accounts in the wikis and apps, made and managed from the portal.

* ``hosting_oauth_apps.manages_accounts``: the portal's administrators may create, disconnect and delete
  accounts in the app. An administrator switches it on per app, because it tells the app about people who
  never signed in to it; approved apps an administrator registered (BananaChat, BananaGit) start with it on.
  ``accounts_seen_at`` and ``accounts_scope`` are when the app last asked for its tasks, which it does only
  once its own administrators allow it, and whether it also asks for addresses.
* ``hosting_app_accounts``: the account of the app each portal account is connected to, as the app last
  said. The app's own link decides; this copy is what the portal shows and whom it sends a sign-out to.
* ``hosting_app_account_tasks``: what an app is asked to do (``check``, ``create``, ``unlink``,
  ``delete``), until it answers or the task expires. Apps fetch them (``GET /oauth/accounts/tasks``) as
  they fetch sign-outs: the portal never opens a connection to an app.
* ``accounts.pending_deletion_choices``: the connected accounts a scheduled deletion treats differently
  from ``pending_deletion_linked``, as JSON (``{"wiki:<id>": "delete", "app:<id>": "keep"}``).

The DDL is frozen here: later schema changes belong in later versions.
"""

from __future__ import annotations

import sqlite3

from ...core.sqlite import add_columns


def upgrade(conn: sqlite3.Connection) -> None:
    add_columns(conn, "hosting_oauth_apps", {
        "manages_accounts": "INTEGER NOT NULL DEFAULT 0", "accounts_seen_at": "TEXT",
        "accounts_scope": "TEXT NOT NULL DEFAULT ''",
    })
    conn.execute("UPDATE hosting_oauth_apps SET manages_accounts = 1 WHERE status = 'approved' AND account_id IN "
                 "(SELECT id FROM accounts WHERE is_admin = 1 AND deleted_at IS NULL)")
    add_columns(conn, "accounts", {"pending_deletion_choices": "TEXT NOT NULL DEFAULT ''"})
    conn.execute(
        "CREATE TABLE IF NOT EXISTS hosting_app_accounts ("
        "app_id TEXT NOT NULL REFERENCES hosting_oauth_apps(id) ON DELETE CASCADE, "
        "account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE, "
        "user_id TEXT NOT NULL, "
        "username TEXT NOT NULL, "
        "has_password INTEGER NOT NULL DEFAULT 0, "
        "is_admin INTEGER NOT NULL DEFAULT 0, "
        "blocker TEXT NOT NULL DEFAULT '', "
        "linked_at TEXT, "
        "checked_at TEXT NOT NULL, "
        "PRIMARY KEY (app_id, account_id))"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS ix_app_accounts_account ON hosting_app_accounts (account_id)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS hosting_app_account_tasks ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "app_id TEXT NOT NULL REFERENCES hosting_oauth_apps(id) ON DELETE CASCADE, "
        "account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE, "
        "action TEXT NOT NULL CHECK(action IN ('check', 'create', 'unlink', 'delete')), "
        "username TEXT NOT NULL DEFAULT '', "
        "similar INTEGER NOT NULL DEFAULT 0, "
        "user_id TEXT NOT NULL DEFAULT '', "
        "notify INTEGER NOT NULL DEFAULT 0, "
        "state TEXT NOT NULL DEFAULT 'waiting' CHECK(state IN ('waiting', 'done', 'refused', 'expired')), "
        "reason TEXT NOT NULL DEFAULT '', "
        "suggestion TEXT NOT NULL DEFAULT '', "
        "actor_id TEXT, "
        "created_at TEXT NOT NULL, "
        "expires_at TEXT NOT NULL, "
        "finished_at TEXT)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS ix_app_account_tasks_app ON hosting_app_account_tasks (app_id, state, id)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_app_account_tasks_account "
                 "ON hosting_app_account_tasks (account_id, app_id, id)")
