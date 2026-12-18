"""Wiki database schema versions.

Version history
---------------
1-3  BananaWiki 1.4 (legacy import, navigation index, federation tables).
4    BananaWiki 1.6 takeover: repairs 1.4 data, normalises timestamps, adds
     indexes and full-text search. See :mod:`.v4_takeover`.
5    Durable chat upload usage, so deleting messages cannot reset daily quotas.
6    Who imposed a suspension (``suspension_audit.imposed_by_top``) and an
     index for former user names. See :mod:`.v6_account_history`.
7    Read-aloud claims that ended without an answer from their worker
     (``tts_generations.attempts``). See :mod:`.v7_tts_attempts`.
8    Tokens issued by tokens (``api_service__tokens.parent_id``), direct
     conversations cleared per participant and reported chat messages. See
     :mod:`.v8_tokens_and_chat_safety`.
9    Two-step verification for accounts (``auth__two_step``) and the
     setting that requires it of administrators. See :mod:`.v9_two_step`.
10   Members block other members in chats (``chat__blocks``), and direct
     messages withheld from someone who blocked their sender
     (``chat_messages.withheld``). See :mod:`.v10_chat_blocks`.
11   Kanban columns that count as done (``kanban_columns.is_done``): their
     tickets are never overdue. See :mod:`.v11_kanban_done_columns`.
12   ``api_service__idempotency.token_id`` on databases whose version 4 ran
     without it, an index of page history by date, and the new default
     colours for themes that still have the old ones. See
     :mod:`.v12_idempotency_tokens`.
13   Single sign-out from the hosting portal: the last sign-out fetched
     (``platform_oauth_state``). See :mod:`.v13_platform_signouts`.
14   BM mode, which replaced the easy wiki switch: ``site_settings.bm_mode``,
     ``bm_mode_env`` and ``bm_choices``. See :mod:`.v14_bm_mode`.
15   Easter eggs switched off one by one: ``site_settings.easter_eggs``.
     See :mod:`.v15_easter_eggs`.
16   Canvases indexed in the order of the canvas lists
     (``idx_canvas_layouts_updated``). See :mod:`.v16_canvas_list_index`.
17   The pages the documentation installer wrote (``builtin_doc_pages``),
     which alone skip the deletion grace period. See :mod:`.v17_builtin_doc_pages`.
18   The page slugs canvases' wiki-page nodes store (``canvas__page_slugs``),
     so page events read only the canvases that link the page by slug. See
     :mod:`.v18_canvas_page_slugs`.
19   Amounts in the shared rate-limit counters (``rate_limit_hits.amount``),
     for the daily Kanban and canvas storage budgets. See
     :mod:`.v19_stored_amounts`.
20   How members sign in (``site_settings.signin_mode``: the wiki's own
     accounts, the hosting portal's or both). See :mod:`.v20_signin_mode`.
21   Easter eggs administrators design (``site_settings.easter_egg_configs``)
     and who found them (``easter_egg_finds``), with the 1.4 eggs and finds
     imported. See :mod:`.v21_easter_egg_configs`.
22   Options merged into others: the site icon is always the one selected
     (``favicon_enabled`` retired). See :mod:`.v22_merged_settings`.
23   One permission model for pages, boards and canvases: the wiki's own base
     role defaults (``base_role_permissions``), page creators
     (``pages.created_by``), the same visibilities and shares for boards and
     canvases, and the retired per-feature access settings translated. See
     :mod:`.v23_permissions`.
24   Fewer settings: those folded into another are translated, the rest
     keep their stored value unused (``settings.FIXED``). See
     :mod:`.v24_fewer_settings`.
25   Sign-in methods and the hosting portal: accounts without a password of
     their own, confirming with the portal, hosting administrators acting as
     members. See :mod:`.v25_hosting_signin`.
26   A person's own permissions are changes to what their role gives
     (``user_permissions.granted``), and members ask for edit access
     (``access_requests``, ``site_settings.access_requests_enabled``). See
     :mod:`.v26_edit_access`.
27   Edits by a deleted account say so (``page_history.author_deleted``,
     ``pages.last_editor_deleted``). See :mod:`.v27_deleted_authors`.
28   While a wiki takes hosting accounts only, members have no password of
     their own (``site_settings.platform_removes_passwords``), and are asked
     for one when it takes passwords again (``users.password_prompt``). See
     :mod:`.v28_hosting_only_passwords`.

A 1.4 database at version 3 upgrades in place. New databases are created from
``baseline_v3.sql`` followed by every later migration, so fresh and upgraded
installations always end up with the same schema.
"""

from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path

from ...core.sqlite import execute_script
from . import (
    v4_takeover,
    v5_chat_upload_usage,
    v6_account_history,
    v7_tts_attempts,
    v8_tokens_and_chat_safety,
    v9_two_step,
    v10_chat_blocks,
    v11_kanban_done_columns,
    v12_idempotency_tokens,
    v13_platform_signouts,
    v14_bm_mode,
    v15_easter_eggs,
    v16_canvas_list_index,
    v17_builtin_doc_pages,
    v18_canvas_page_slugs,
    v19_stored_amounts,
    v20_signin_mode,
    v21_easter_egg_configs,
    v22_merged_settings,
    v23_permissions,
    v24_fewer_settings,
    v25_hosting_signin,
    v26_edit_access,
    v27_deleted_authors,
    v28_hosting_only_passwords,
)

APPLICATION_ID = 0x42574B49  # "BWKI", unchanged from 1.4
BASELINE = 3
MIGRATIONS = (
    v4_takeover.upgrade,  # 3 -> 4
    v5_chat_upload_usage.upgrade,  # 4 -> 5
    v6_account_history.upgrade,  # 5 -> 6
    v7_tts_attempts.upgrade,  # 6 -> 7
    v8_tokens_and_chat_safety.upgrade,  # 7 -> 8
    v9_two_step.upgrade,  # 8 -> 9
    v10_chat_blocks.upgrade,  # 9 -> 10
    v11_kanban_done_columns.upgrade,  # 10 -> 11
    v12_idempotency_tokens.upgrade,  # 11 -> 12
    v13_platform_signouts.upgrade,  # 12 -> 13
    v14_bm_mode.upgrade,  # 13 -> 14
    v15_easter_eggs.upgrade,  # 14 -> 15
    v16_canvas_list_index.upgrade,  # 15 -> 16
    v17_builtin_doc_pages.upgrade,  # 16 -> 17
    v18_canvas_page_slugs.upgrade,  # 17 -> 18
    v19_stored_amounts.upgrade,  # 18 -> 19
    v20_signin_mode.upgrade,  # 19 -> 20
    v21_easter_egg_configs.upgrade,  # 20 -> 21
    v22_merged_settings.upgrade,  # 21 -> 22
    v23_permissions.upgrade,  # 22 -> 23
    v24_fewer_settings.upgrade,  # 23 -> 24
    v25_hosting_signin.upgrade,  # 24 -> 25
    v26_edit_access.upgrade,  # 25 -> 26
    v27_deleted_authors.upgrade,  # 26 -> 27
    v28_hosting_only_passwords.upgrade,  # 27 -> 28
)
LATEST = BASELINE + len(MIGRATIONS)

_BASELINE_SQL = Path(__file__).with_name("baseline_v3.sql")

DEFAULT_HOME = "# Welcome to your wiki\n\nEdit this page to get started."


def bootstrap(conn: sqlite3.Connection) -> None:
    """Create a brand-new database at the latest version."""
    execute_script(conn, _BASELINE_SQL.read_text(encoding="utf-8"))
    conn.execute("INSERT OR IGNORE INTO site_settings (id) VALUES (1)")
    conn.execute("INSERT OR IGNORE INTO cleanup_lease (id) VALUES (1)")
    conn.execute("INSERT OR IGNORE INTO federation_identity (id, wiki_id) VALUES (1, ?)", (str(uuid.uuid4()),))
    conn.execute(
        "INSERT INTO pages (title, slug, content, is_home) VALUES (?, ?, ?, 1)",
        ("Home", "home", DEFAULT_HOME),
    )
    for migration in MIGRATIONS:
        migration(conn)
    # Version 23 kept older wikis' Kanban and canvas settings; a new wiki starts from the built-in defaults.
    conn.execute("DELETE FROM base_role_permissions")
