A small BananaWiki 1.8.0 instance (schema version 19). It started as a 1.4 wiki and was
upgraded by BananaWiki 1.8, so it carries the leftovers a long-lived wiki has: tables of
retired 1.4 plugins and settings no longer offered. It holds an owner (`owner` /
`owner-password-1`), an editor (`editor1` / `editor-password-1`), a reader, two
categories, pages with history, an inline image, a direct chat, a kanban board, an API
token and an encrypted settings value. `credentials.json` holds a session cookie and the
raw API token, signed with `secret_key`. `tests/test_upgrade_from_1_8.py` boots the
current release on a copy of it. These credentials exist only for this fixture.
