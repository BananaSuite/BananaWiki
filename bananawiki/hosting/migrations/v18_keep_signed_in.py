"""Version 18: "Keep me signed in" and sign-out for apps.

* ``keep_signed_in`` on ``hosting_account_sessions``, ``hosting_oauth_authorization_codes`` and
  ``hosting_oauth_access_tokens``: whether the portal sign-in asked to stay signed in. A session
  without it ends with the browser (and after ``auth.SESSION_DAYS`` at most); codes and tokens carry
  it to the wikis and apps (the ``keep_signed_in`` claim), so one choice on the portal applies to
  every sign-in made through it. Sessions, codes and tokens from before the upgrade keep 1 (they were
  all kept).
* ``hosting_oauth_app_signouts``: the sign-outs apps (BananaChat, BananaGit, ...) fetch from
  ``GET /oauth/signouts`` with their client credentials, as wikis fetch theirs from
  ``hosting_oauth_signouts``: signing out of any of them signs the account out of all.
"""

from __future__ import annotations

import sqlite3

from ...core.sqlite import add_columns

_TABLES = ("hosting_account_sessions", "hosting_oauth_authorization_codes", "hosting_oauth_access_tokens")


def upgrade(conn: sqlite3.Connection) -> None:
    for table in _TABLES:
        add_columns(conn, table, {"keep_signed_in": "INTEGER NOT NULL DEFAULT 1"})
    conn.execute(
        "CREATE TABLE IF NOT EXISTS hosting_oauth_app_signouts ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "app_id TEXT NOT NULL, "
        "account_id TEXT NOT NULL, "
        "reason TEXT NOT NULL, "
        "created_at TEXT NOT NULL)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS ix_oauth_app_signouts_app ON hosting_oauth_app_signouts (app_id, id)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_oauth_app_signouts_created ON hosting_oauth_app_signouts (created_at)")
