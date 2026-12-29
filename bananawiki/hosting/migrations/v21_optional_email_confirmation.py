"""Version 21: confirming an email address is optional.

Platforms that required it (``email_verification_required``) stop doing so once, here: nobody waits at
"Confirm your email" any more, and members confirm their address from the account page when they like. An
administrator who wants the requirement can switch it on again (Settings > Email); this step does not run twice.
"""

from __future__ import annotations

import sqlite3


def upgrade(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE hosting_settings SET email_verification_required = 0")
