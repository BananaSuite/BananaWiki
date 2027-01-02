"""The wiki database: a new wiki starts from ``schema.sql``, an existing one runs the migrations it lacks.

``PRAGMA user_version`` holds the schema version. A new database is created
from ``schema.sql`` (version :data:`SCHEMA_VERSION`) followed by any later
migration, so new and upgraded wikis always end up with the same schema.

Migrations upgrade one version each and run in one transaction with foreign
keys checked at the end (:func:`bananawiki.core.sqlite.apply_migrations`).
Add new ones at the end of :data:`MIGRATIONS`; never edit a released one.

=====  =====================================================================
19     BananaWiki 1.8.0, the oldest schema this release upgrades. Older wikis
       (1.4 to 1.7) upgrade to 1.8.0 first.
20     How members sign in (``site_settings.signin_mode``).
21     Easter eggs administrators design, and who found them; the 1.4 eggs
       are imported.
22     The site icon is always the one selected (``favicon_enabled`` retired).
23     One permission model for pages, boards and canvases.
24     Fewer settings: the rest keep a fixed value (``settings.FIXED``).
25     Sign-in through the hosting portal.
26     A person's own permissions are changes to their role's; members ask
       for edit access.
27     Edits by a deleted account say so.
28     No member passwords while a wiki takes hosting accounts only.
29     Unused tables, settings and columns removed (:mod:`.v29_cleanup`).
30     What signing in through the portal is called.
31     Accounts made from the portal, which never use a password.
32     Internal flags on accounts, which only administrators see.
33     An internal name for an account, which only administrators see.
=====  =====================================================================

Each module's docstring has the details.
"""

from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path

from ...core.sqlite import execute_script
from . import (
    search,
    v20_signin_mode,
    v21_easter_egg_configs,
    v22_merged_settings,
    v23_permissions,
    v24_fewer_settings,
    v25_hosting_signin,
    v26_edit_access,
    v27_deleted_authors,
    v28_hosting_only_passwords,
    v29_cleanup,
    v30_signin_name,
    v31_sso_only,
    v32_internal_flags,
    v33_internal_names,
)

APPLICATION_ID = 0x42574B49  # "BWKI"
BASELINE = 19
MIGRATIONS = (
    v20_signin_mode.upgrade,  # 19 -> 20
    v21_easter_egg_configs.upgrade,  # 20 -> 21
    v22_merged_settings.upgrade,  # 21 -> 22
    v23_permissions.upgrade,  # 22 -> 23
    v24_fewer_settings.upgrade,  # 23 -> 24
    v25_hosting_signin.upgrade,  # 24 -> 25
    v26_edit_access.upgrade,  # 25 -> 26
    v27_deleted_authors.upgrade,  # 26 -> 27
    v28_hosting_only_passwords.upgrade,  # 27 -> 28
    v29_cleanup.upgrade,  # 28 -> 29
    v30_signin_name.upgrade,  # 29 -> 30
    v31_sso_only.upgrade,  # 30 -> 31
    v32_internal_flags.upgrade,  # 31 -> 32
    v33_internal_names.upgrade,  # 32 -> 33
)
LATEST = BASELINE + len(MIGRATIONS)
SCHEMA_VERSION = 29  # the version schema.sql describes

DEFAULT_HOME = "# Welcome to your wiki\n\nEdit this page to get started."


def bootstrap(conn: sqlite3.Connection) -> None:
    """Create a brand-new database at :data:`LATEST`."""
    from ..features.chat.groups import GLOBAL_NAME, new_invite_code

    execute_script(conn, Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
    conn.execute("INSERT INTO site_settings (id) VALUES (1)")
    conn.execute("INSERT INTO cleanup_lease (id) VALUES (1)")
    conn.execute("INSERT INTO federation_identity (id, wiki_id) VALUES (1, ?)", (str(uuid.uuid4()),))
    conn.execute("INSERT INTO pages (title, slug, content, is_home) VALUES (?, ?, ?, 1)", ("Home", "home", DEFAULT_HOME))
    conn.execute("INSERT INTO group_chats (name, invite_code, is_global, created_at) "
                 "VALUES (?, ?, 1, strftime('%Y-%m-%d %H:%M:%S', 'now'))", (GLOBAL_NAME, new_invite_code()))
    search.add_page_search(conn)
    for migration in MIGRATIONS[SCHEMA_VERSION - BASELINE:]:
        migration(conn)
