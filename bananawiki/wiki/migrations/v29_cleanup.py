"""Version 29: remove what the wiki no longer uses.

* The badges and the contributor leaderboard, with their tables.
* BM mode: its settings and the per-account switches.
* Settings no longer offered (their values are fixed in :data:`bananawiki.wiki.settings.FIXED`)
  and the columns of options folded into others.
* Tables and plugin rows of the BananaWiki 1.4 plugins that were never carried over.
* The 1.4 easter egg columns, imported by version 21.
* The mascot plugin is now called Easter eggs: its switch and audit entries follow.

Everything here was already unused, so nothing a wiki shows changes.
"""

from __future__ import annotations

import sqlite3

from ...core.sqlite import column_names, quote_identifier, table_exists, tuples

TABLES = (
    "badge_notifications", "badge_reading_time", "user_badges", "badge_types", "leaderboard_revisions",
    # 1.4 plugins that were never carried over
    "api_tokens", "userbot_api_tokens", "beta_testers", "beta_tester_invites", "feedback_reports",
    "feedback_banned_users",
)
TABLE_PREFIXES = ("banana_ai__", "meetings__", "bw_oauth_provider__", "oauth_login__", "git_override__", "feedback__")

SETTINGS = frozenset({
    # BM mode and the leaderboard
    "bm_mode", "bm_mode_env", "bm_choices", "bm_self_service", "bm_new_accounts", "contributor_leaderboard_enabled",
    # Options folded into others
    "banana_mode", "devtools_enabled", "favicon_enabled",
    "kanban_access", "kanban_write_access", "kanban_open_access", "kanban_public_access_enabled",
    "canvas_access", "canvas_write_access", "canvas_open_access", "canvas_public_access_enabled",
    "page_builder_access", "chat_dm_enabled", "chat_group_enabled", "chat_allow_dm_creation",
    "chat_allow_group_creation", "chat_attachments_enabled", "api_service_enabled",
    "public_mode_show_message", "tts_enabled_languages", "tts_performance_mode",
    "tts_gpu_enabled", "tts_gpu_timeout", "chat_max_message_length", "chat_cleanup_enabled",
    "chat_cleanup_frequency_days", "chat_cleanup_hour", "chat_dm_auto_clear_messages",
    "chat_dm_auto_clear_attachments", "chat_group_auto_clear_messages", "chat_group_auto_clear_attachments",
    "chat_cleanup_split_configured", "profile_group_badges_enabled",
    # Settings with one value for every wiki (settings.FIXED)
    "approval_pending_timeout_hours", "approval_denied_timeout_hours", "onboarding_replay_disabled",
    "intro_role_switching_enabled", "intro_role_switching_roles", "markdown_export_enabled",
    "profile_contribution_chart_enabled", "quota_request_cooldown_hours", "auto_logout_hour",
    "page_reservation_cooldown_hours", "reservation_quota_auto_approve_max", "contribution_quota_auto_approve_max",
    "interface_language_fallback", "attention_email_interval_minutes", "attention_email_daily_hour",
    "audit_log_retention_days", "api_service_rate_limit", "api_service_admin_rate_limit",
    "api_service_max_tokens_per_user", "api_service_webhook_max_failures",
    # The 1.4 easter egg, imported by version 21
    "easter_egg_keys", "easter_egg_emoji", "easter_egg_count", "easter_egg_speed_min", "easter_egg_speed_max",
    "easter_egg_delay", "easter_egg_unlock_delay",
})
SETTING_PREFIXES = ("telegram_sync_", "feedback_", "beta_")
USER_COLUMNS = ("bm_mode", "bm_self", "easter_egg_found")

PLUGINS = (
    "badges",
    # 1.4 plugins that were never carried over
    "banana_ai", "feedback", "meetings", "beta_testers", "git_override", "oauth_login", "bw_oauth_provider",
    "file_manager", "banana_cad", "ea_mode", "lab_camera", "easter_egg", "chat_cleanup", "groups",
)


def _drop_columns(conn: sqlite3.Connection, table: str, columns: list[str]) -> None:
    for column in columns:
        for (index,) in tuples(conn, "SELECT name FROM pragma_index_list(?) WHERE origin = 'c'", (table,)):
            if column in {row[2] for row in tuples(conn, f"PRAGMA index_info({quote_identifier(index)})")}:
                conn.execute(f"DROP INDEX {quote_identifier(index)}")
        conn.execute(f"ALTER TABLE {quote_identifier(table)} DROP COLUMN {quote_identifier(column)}")


def upgrade(conn: sqlite3.Connection) -> None:
    names = [row[0] for row in tuples(conn, "SELECT name FROM sqlite_master WHERE type = 'table'")]
    for name in names:
        if name in TABLES or name.startswith(TABLE_PREFIXES):
            conn.execute(f"DROP TABLE {quote_identifier(name)}")

    stale = sorted(c for c in column_names(conn, "site_settings") if c in SETTINGS or c.startswith(SETTING_PREFIXES))
    _drop_columns(conn, "site_settings", stale)
    _drop_columns(conn, "users", [c for c in USER_COLUMNS if c in column_names(conn, "users")])

    conn.executemany("DELETE FROM plugins WHERE id = ?", [(plugin,) for plugin in PLUGINS])
    conn.execute("UPDATE plugins SET id = 'easter_eggs', name = 'easter_eggs' WHERE id = 'mascot'")
    if table_exists(conn, "audit_log"):
        conn.execute("UPDATE audit_log SET action = 'easter_eggs.' || substr(action, 8) WHERE action LIKE 'mascot.%'")
