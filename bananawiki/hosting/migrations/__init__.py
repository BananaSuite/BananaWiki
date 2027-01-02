"""The hosting platform's database (``hosting.db``): new platforms start from ``schema.sql``.

As for the wiki (:mod:`bananawiki.wiki.migrations`): ``PRAGMA user_version``
holds the schema version, a new database is ``schema.sql`` (version
:data:`SCHEMA_VERSION`) followed by any later migration, and migrations are
appended, never edited.

=====  =====================================================================
11     BananaWiki 1.8.0, the oldest schema this release upgrades. Older
       platforms (1.4 to 1.7) upgrade to 1.8.0 first.
12     Signing in to other apps with a hosting account, and how members sign
       in to each wiki.
13     Easter eggs, and the addresses of BananaChat and BananaGit for the
       "Go to" menu.
14     Approval is a switch that combines with the "open" and "invite"
       sign-up modes.
15     Fresh sign-in on request, administrators acting as an account in
       wikis and apps, account links made by administrators.
16     A saved read-aloud GPU address is the GPU switch.
17     Administrators acting as an account can sign in to its wikis and apps.
18     "Keep me signed in" on sessions, codes and tokens.
19     A scheduled deletion remembers what happens to the account's accounts
       in the wikis and apps.
20     Wikis no longer have an easy mode (:mod:`.v20_no_easy_mode`).
21     Confirming an email address is optional: platforms that required it stop.
22     An account's accounts in the wikis and apps, made and managed from the
       portal (:mod:`.v22_connected_accounts`).
23     Internal flags on accounts, which only administrators see.
24     An internal name for an account, which only administrators see.
=====  =====================================================================

Each module's docstring has the details.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

from ...core.sqlite import execute_script
from . import (
    v12_oauth_apps,
    v13_eggs_and_apps,
    v14_signup_approval,
    v15_signin_round3,
    v16_gpu_address,
    v17_acting_app_signin,
    v18_keep_signed_in,
    v19_linked_account_deletion,
    v20_no_easy_mode,
    v21_optional_email_confirmation,
    v22_connected_accounts,
    v23_internal_flags,
    v24_internal_names,
)

APPLICATION_ID = 0x42574850  # "BWHP"
BASELINE = 11
MIGRATIONS = (
    v12_oauth_apps.upgrade,  # 11 -> 12
    v13_eggs_and_apps.upgrade,  # 12 -> 13
    v14_signup_approval.upgrade,  # 13 -> 14
    v15_signin_round3.upgrade,  # 14 -> 15
    v16_gpu_address.upgrade,  # 15 -> 16
    v17_acting_app_signin.upgrade,  # 16 -> 17
    v18_keep_signed_in.upgrade,  # 17 -> 18
    v19_linked_account_deletion.upgrade,  # 18 -> 19
    v20_no_easy_mode.upgrade,  # 19 -> 20
    v21_optional_email_confirmation.upgrade,  # 20 -> 21
    v22_connected_accounts.upgrade,  # 21 -> 22
    v23_internal_flags.upgrade,  # 22 -> 23
    v24_internal_names.upgrade,  # 23 -> 24
)
LATEST = BASELINE + len(MIGRATIONS)
SCHEMA_VERSION = 20  # the version schema.sql describes

SIGNUP_MODES = ("open", "invite", "closed")


def bootstrap_for(default_signup_mode: str = "open") -> Callable[[sqlite3.Connection], None]:
    """The function that creates a brand-new database, with ``HOSTING_DEFAULT_SIGNUP_MODE``.

    "approval" means "open" with approval required.
    """
    approval = default_signup_mode == "approval"
    mode = default_signup_mode if default_signup_mode in SIGNUP_MODES else "open"

    def bootstrap(conn: sqlite3.Connection) -> None:
        execute_script(conn, Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
        conn.execute("INSERT INTO hosting_settings (id, signup_mode, hosting_activation_required) VALUES (1, ?, ?)",
                     (mode, 1 if approval else 0))
        for migration in MIGRATIONS[SCHEMA_VERSION - BASELINE:]:
            migration(conn)

    return bootstrap
