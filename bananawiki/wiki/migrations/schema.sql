-- The BananaWiki database at schema version 29. New wikis start from this file;
-- later versions are migrations in this folder. Page search (pages_fts) is added
-- separately when SQLite has FTS5 (see search.py).

CREATE TABLE access_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    scope TEXT NOT NULL CHECK (scope IN ('wiki', 'category')),
    category_id INTEGER REFERENCES categories(id) ON DELETE CASCADE,
    page_id INTEGER REFERENCES pages(id) ON DELETE SET NULL,
    message TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'declined')),
    created_at TEXT NOT NULL,
    decided_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    decided_at TEXT,
    CHECK ((scope = 'category') = (category_id IS NOT NULL))
);

CREATE TABLE account_merge_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source_user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    merged_by TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    data_transferred TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE account_merge_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    target_user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_by TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved_by_both','merged','cancelled','denied')),
    source_approved INTEGER NOT NULL DEFAULT 0,
    target_approved INTEGER NOT NULL DEFAULT 0,
    admin_approved TEXT REFERENCES users(id) ON DELETE SET NULL,
    request_reason TEXT NOT NULL DEFAULT '',
    completed_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    CHECK(source_user_id != target_user_id)
);

CREATE TABLE analytics_daily (
    day TEXT NOT NULL,
    kind TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, kind)
);

CREATE TABLE announcement_audience_users (
    announcement_id INTEGER NOT NULL REFERENCES announcements(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (announcement_id, user_id)
);

CREATE TABLE announcements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content TEXT NOT NULL DEFAULT '',
    color TEXT NOT NULL DEFAULT 'orange' CHECK(color IN ('red','orange','yellow','blue','green')),
    text_size TEXT NOT NULL DEFAULT 'normal' CHECK(text_size IN ('small','normal','large')),
    visibility TEXT NOT NULL DEFAULT 'both' CHECK(visibility IN ('logged_in','logged_out','both')),
    expires_at TEXT,
    is_active INTEGER NOT NULL DEFAULT 1,
    not_removable INTEGER NOT NULL DEFAULT 1,
    show_countdown INTEGER NOT NULL DEFAULT 1,
    audience_mode TEXT NOT NULL DEFAULT 'all' CHECK(audience_mode IN ('all','allowlist','denylist')),
    custom_background TEXT,
    custom_text_color TEXT,
    revision INTEGER NOT NULL DEFAULT 1,
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE api_service__audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_id INTEGER REFERENCES api_service__tokens(id) ON DELETE SET NULL,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    username TEXT NOT NULL DEFAULT '',
    endpoint TEXT NOT NULL,
    method TEXT NOT NULL,
    status_code INTEGER NOT NULL DEFAULT 200,
    ip_address TEXT NOT NULL DEFAULT '',
    request_body TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE api_service__idempotency (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_id INTEGER,
    idempotency_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    status_code INTEGER,
    response_body TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (user_id, idempotency_key)
);

CREATE TABLE api_service__tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL DEFAULT '',
    token_hash TEXT NOT NULL UNIQUE,
    permissions TEXT NOT NULL DEFAULT '{"read":true,"write":false,"scopes":["pages"]}',
    last_used_at TEXT,
    expires_at TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    credential_stamp TEXT,
    parent_id INTEGER
);

CREATE TABLE api_service__webhook_deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    webhook_id INTEGER NOT NULL REFERENCES api_service__webhooks(id) ON DELETE CASCADE,
    delivery_uuid TEXT NOT NULL,
    event TEXT NOT NULL,
    payload TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT,
    response_status INTEGER,
    error TEXT,
    duration_ms INTEGER,
    created_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE TABLE api_service__webhooks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    secret TEXT NOT NULL,
    events TEXT NOT NULL DEFAULT '[]',
    active INTEGER NOT NULL DEFAULT 1,
    allow_private_network INTEGER NOT NULL DEFAULT 0,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_delivery_at TEXT,
    last_status TEXT,
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    failing_since TEXT,
    disabled_reason TEXT,
    disabled_at TEXT
);

CREATE TABLE assessment_answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id INTEGER NOT NULL REFERENCES assessment_attempts(id) ON DELETE CASCADE,
    question_id INTEGER NOT NULL REFERENCES assessment_questions(id) ON DELETE CASCADE,
    answer_json TEXT NOT NULL DEFAULT 'null',
    is_correct INTEGER,
    awarded_points INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE assessment_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    assessment_id INTEGER NOT NULL REFERENCES assessments(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    attempt_number INTEGER NOT NULL DEFAULT 1,
    total_points INTEGER NOT NULL DEFAULT 0,
    max_points INTEGER NOT NULL DEFAULT 0,
    submitted_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(assessment_id, user_id, attempt_number)
);

CREATE TABLE assessment_questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    assessment_id INTEGER NOT NULL REFERENCES assessments(id) ON DELETE CASCADE,
    prompt TEXT NOT NULL,
    question_type TEXT NOT NULL CHECK(question_type IN ('single_choice','multiple_choice','free_text')),
    options_json TEXT NOT NULL DEFAULT '[]',
    correct_answers_json TEXT NOT NULL DEFAULT '[]',
    points_correct INTEGER NOT NULL DEFAULT 1,
    points_incorrect INTEGER NOT NULL DEFAULT 0,
    is_required INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE assessments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id INTEGER NOT NULL UNIQUE REFERENCES pages(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    allow_multiple_attempts INTEGER NOT NULL DEFAULT 0,
    banned_roles_json TEXT NOT NULL DEFAULT '[]',
    banned_users_json TEXT NOT NULL DEFAULT '[]',
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    updated_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE attention_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id TEXT NOT NULL,
    object_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE attention_recipients (
    recipient TEXT PRIMARY KEY,
    last_event_id INTEGER NOT NULL DEFAULT 0,
    counts TEXT NOT NULL DEFAULT '{}',
    last_sent_at TEXT,
    last_daily_on TEXT,
    last_failed_at TEXT
);

CREATE TABLE audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    actor_id TEXT,
    action TEXT NOT NULL,
    target_type TEXT,
    target_id TEXT,
    ip TEXT,
    details TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE auth__two_step (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    secret_encrypted TEXT NOT NULL,
    recovery_hashes TEXT NOT NULL DEFAULT '[]',
    last_counter INTEGER NOT NULL DEFAULT -1,
    enabled_at TEXT NOT NULL
);

CREATE TABLE base_role_permissions (
    role TEXT NOT NULL CHECK (role IN ('user', 'editor')),
    permission_key TEXT NOT NULL,
    granted INTEGER NOT NULL CHECK (granted IN (0, 1)),
    PRIMARY KEY (role, permission_key)
);

CREATE TABLE builtin_doc_pages (
    page_id INTEGER PRIMARY KEY REFERENCES pages(id) ON DELETE CASCADE
);

CREATE TABLE canvas__events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    layout_id INTEGER NOT NULL REFERENCES canvas__layouts(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    op_type TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    by_user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    by_session TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(layout_id, seq)
);

CREATE TABLE canvas__history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    layout_id INTEGER NOT NULL REFERENCES canvas__layouts(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    data TEXT NOT NULL DEFAULT '{}',
    edited_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    edit_message TEXT NOT NULL DEFAULT '',
    is_revert INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE canvas__layouts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    creator_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    is_published INTEGER NOT NULL DEFAULT 1,
    is_archived INTEGER NOT NULL DEFAULT 0,
    visibility TEXT NOT NULL DEFAULT 'private' CHECK(visibility IN ('private','members','public')),
    data TEXT NOT NULL DEFAULT '{"nodes":[],"edges":[],"viewport":{"x":0,"y":0,"zoom":1}}',
    version INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE canvas__page_slugs (
    layout_id INTEGER NOT NULL REFERENCES canvas__layouts(id) ON DELETE CASCADE,
    slug TEXT NOT NULL,
    PRIMARY KEY (slug, layout_id)
);

CREATE TABLE canvas__permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    layout_id INTEGER NOT NULL REFERENCES canvas__layouts(id) ON DELETE CASCADE,
    user_id TEXT REFERENCES users(id) ON DELETE CASCADE,
    role TEXT,
    permission TEXT NOT NULL DEFAULT 'view' CHECK(permission IN ('view','edit')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(layout_id, user_id),
    UNIQUE(layout_id, role)
);

CREATE TABLE canvas_user_layout_order (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT,
    layout_id INTEGER NOT NULL REFERENCES canvas__layouts(id) ON DELETE CASCADE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    UNIQUE(user_id, layout_id)
);

CREATE TABLE categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    parent_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    sequential_nav INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE chat__blocks (
    blocker_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    blocked_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    PRIMARY KEY (blocker_id, blocked_id),
    CHECK (blocker_id != blocked_id)
);

CREATE TABLE chat__reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    parent_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    reporter_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    reported_user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    content TEXT NOT NULL DEFAULT '',
    attachment_names TEXT NOT NULL DEFAULT '',
    message_created_at TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL,
    resolved_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    resolved_at TEXT,
    UNIQUE (kind, message_id, reporter_id)
);

CREATE TABLE chat__upload_usage (
    source TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL
);

CREATE TABLE chat_attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER NOT NULL REFERENCES chat_messages(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    original_name TEXT NOT NULL,
    file_size INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    blob_id INTEGER REFERENCES file_blobs(id) ON DELETE SET NULL
);

CREATE TABLE chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    sender_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    content TEXT NOT NULL DEFAULT '',
    is_deleted INTEGER NOT NULL DEFAULT 0,
    deleted_at TEXT,
    ip_address TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    withheld INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE chats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user1_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    user2_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    unread_count_user1 INTEGER NOT NULL DEFAULT 0,
    unread_count_user2 INTEGER NOT NULL DEFAULT 0,
    cleared_upto_user1 INTEGER NOT NULL DEFAULT 0,
    cleared_upto_user2 INTEGER NOT NULL DEFAULT 0,
    UNIQUE(user1_id, user2_id)
);

CREATE TABLE cleanup_lease (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    held_by TEXT,
    acquired_at TEXT,
    expires_at TEXT
);

CREATE TABLE contribution_quota_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    requested_quota INTEGER NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','denied','cancelled')),
    reviewed_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    review_reason TEXT NOT NULL DEFAULT '',
    reviewed_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    review_source TEXT NOT NULL DEFAULT 'manual' CHECK(review_source IN ('manual','automatic'))
);

CREATE TABLE custom_page_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    custom_page_id INTEGER NOT NULL REFERENCES custom_pages(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    original_name TEXT NOT NULL,
    mime_type TEXT NOT NULL DEFAULT '',
    file_size INTEGER NOT NULL DEFAULT 0,
    uploaded_at TEXT NOT NULL DEFAULT (datetime('now')),
    blob_id INTEGER REFERENCES file_blobs(id) ON DELETE SET NULL
);

CREATE TABLE custom_pages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL DEFAULT '',
    content_type TEXT NOT NULL DEFAULT 'html' CHECK(content_type IN ( 'redirect','html','html_styled','html_full', 'markdown','wiki_page','plain_text', 'json_content','xml_content', 'image','image_page', 'youtube_video','video_hosted', 'file_download','file_listing', 'iframe_embed','page_embed', 'link_list','code_snippet' )),
    content TEXT NOT NULL DEFAULT '',
    css TEXT NOT NULL DEFAULT '',
    js TEXT NOT NULL DEFAULT '',
    redirect_url TEXT NOT NULL DEFAULT '',
    redirect_code INTEGER NOT NULL DEFAULT 302,
    links_json TEXT NOT NULL DEFAULT '[]',
    code_language TEXT NOT NULL DEFAULT 'text',
    iframe_url TEXT NOT NULL DEFAULT '',
    iframe_height TEXT NOT NULL DEFAULT '600px',
    iframe_sandbox TEXT NOT NULL DEFAULT '',
    iframe_allow TEXT NOT NULL DEFAULT '',
    video_url TEXT NOT NULL DEFAULT '',
    video_autoplay INTEGER NOT NULL DEFAULT 0,
    video_controls INTEGER NOT NULL DEFAULT 1,
    video_loop INTEGER NOT NULL DEFAULT 0,
    video_muted INTEGER NOT NULL DEFAULT 0,
    meta_description TEXT NOT NULL DEFAULT '',
    is_published INTEGER NOT NULL DEFAULT 1,
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    builder_json TEXT NOT NULL DEFAULT ''
);

CREATE TABLE custom_role_categories (
    role_id INTEGER NOT NULL REFERENCES custom_roles(id) ON DELETE CASCADE,
    category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    access_type TEXT NOT NULL CHECK(access_type IN ('read','write')),
    UNIQUE(role_id, category_id, access_type)
);

CREATE TABLE custom_role_permissions (
    role_id INTEGER NOT NULL REFERENCES custom_roles(id) ON DELETE CASCADE,
    permission_key TEXT NOT NULL,
    UNIQUE(role_id, permission_key)
);

CREATE TABLE custom_roles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    description TEXT NOT NULL DEFAULT '',
    base_role TEXT NOT NULL DEFAULT 'user' CHECK(base_role IN ('user','editor')),
    read_restricted INTEGER NOT NULL DEFAULT 0,
    write_restricted INTEGER NOT NULL DEFAULT 0,
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE drafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(page_id, user_id)
);

CREATE TABLE easter_egg_finds (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    egg_id TEXT NOT NULL,
    found_at TEXT NOT NULL,
    PRIMARY KEY (user_id, egg_id)
);

CREATE TABLE editing_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    username TEXT NOT NULL,
    last_heartbeat TEXT NOT NULL DEFAULT (datetime('now')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(page_id, user_id)
);

CREATE TABLE editor_allowed_categories (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    UNIQUE(user_id, category_id)
);

CREATE TABLE editor_category_access (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    restricted INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE federation_copies (
    peer_id TEXT NOT NULL REFERENCES federation_peers(wiki_id) ON DELETE CASCADE,
    page_id TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    source_path TEXT NOT NULL,
    revision TEXT NOT NULL,
    PRIMARY KEY (peer_id, page_id)
);

CREATE TABLE federation_identity (
    id INTEGER PRIMARY KEY CHECK (id=1),
    wiki_id TEXT NOT NULL,
    sequence INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE federation_nonces (
    peer_id TEXT NOT NULL REFERENCES federation_peers(wiki_id) ON DELETE CASCADE,
    nonce TEXT NOT NULL,
    expires REAL NOT NULL,
    PRIMARY KEY (peer_id, nonce)
);

CREATE TABLE federation_page_ids (
    page_id INTEGER PRIMARY KEY REFERENCES pages(id) ON DELETE CASCADE,
    public_id TEXT NOT NULL UNIQUE
);

CREATE TABLE federation_peers (
    wiki_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    base_url TEXT NOT NULL,
    secret TEXT NOT NULL,
    audience_category INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    generation TEXT NOT NULL,
    last_sequence INTEGER NOT NULL DEFAULT 0,
    last_success REAL NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    next_attempt REAL NOT NULL DEFAULT 0,
    failures INTEGER NOT NULL DEFAULT 0,
    lease TEXT NOT NULL DEFAULT '',
    lease_until REAL NOT NULL DEFAULT 0,
    last_served REAL NOT NULL DEFAULT 0,
    allow_private_network INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE federation_shares (
    peer_id TEXT NOT NULL REFERENCES federation_peers(wiki_id) ON DELETE CASCADE,
    page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    granted_by TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    category_id INTEGER,
    PRIMARY KEY (peer_id, page_id)
);

CREATE TABLE file_blobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    filename TEXT NOT NULL,
    content BLOB NOT NULL,
    mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
    file_size INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE group_attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER NOT NULL REFERENCES group_messages(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    original_name TEXT NOT NULL,
    file_size INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    blob_id INTEGER REFERENCES file_blobs(id) ON DELETE SET NULL
);

CREATE TABLE group_chats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    creator_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    invite_code TEXT NOT NULL UNIQUE,
    is_global INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    description TEXT NOT NULL DEFAULT ''
);

CREATE TABLE group_members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL REFERENCES group_chats(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL DEFAULT 'member' CHECK(role IN ('member','moderator','owner')),
    timed_out_until TEXT,
    joined_at TEXT NOT NULL DEFAULT (datetime('now')),
    banned INTEGER NOT NULL DEFAULT 0,
    unread_count INTEGER NOT NULL DEFAULT 0,
    UNIQUE(group_id, user_id)
);

CREATE TABLE group_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL REFERENCES group_chats(id) ON DELETE CASCADE,
    sender_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    content TEXT NOT NULL DEFAULT '',
    is_system INTEGER NOT NULL DEFAULT 0,
    is_deleted INTEGER NOT NULL DEFAULT 0,
    deleted_at TEXT,
    ip_address TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE impersonation_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    admin_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    target_user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    started_at TEXT NOT NULL DEFAULT (datetime('now')),
    ended_at TEXT
);

CREATE TABLE invite_code_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invite_code_id INTEGER NOT NULL REFERENCES invite_codes(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    used_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE invite_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    expires_at TEXT,
    max_uses INTEGER NOT NULL DEFAULT 1,
    use_count INTEGER NOT NULL DEFAULT 0,
    deleted INTEGER NOT NULL DEFAULT 0,
    deleted_at TEXT,
    assigned_role TEXT,
    assigned_custom_role_id INTEGER REFERENCES custom_roles(id) ON DELETE SET NULL
);

CREATE TABLE job_runs (
    name TEXT PRIMARY KEY,
    held_by TEXT,
    lease_until TEXT,
    last_run_at TEXT,
    last_status TEXT,
    last_error TEXT
);

CREATE TABLE kanban_activity_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    board_id INTEGER NOT NULL REFERENCES kanban_boards(id) ON DELETE CASCADE,
    user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    action TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE kanban_board_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    board_id INTEGER NOT NULL REFERENCES kanban_boards(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    snapshot TEXT NOT NULL DEFAULT '{}',
    edited_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    edit_message TEXT NOT NULL DEFAULT '',
    is_revert INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE kanban_board_shares (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    board_id INTEGER NOT NULL REFERENCES kanban_boards(id) ON DELETE CASCADE,
    share_type TEXT NOT NULL CHECK(share_type IN ('role','user')),
    target TEXT NOT NULL,
    access_level TEXT NOT NULL DEFAULT 'view' CHECK(access_level IN ('view','edit')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(board_id, share_type, target)
);

CREATE TABLE kanban_boards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    visibility TEXT NOT NULL DEFAULT 'private' CHECK(visibility IN ('private','members','public')),
    archived_at TEXT DEFAULT NULL,
    archived_by TEXT DEFAULT NULL
);

CREATE TABLE kanban_columns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    board_id INTEGER NOT NULL REFERENCES kanban_boards(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    wip_limit INTEGER DEFAULT NULL,
    is_done INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE kanban_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    board_id INTEGER NOT NULL REFERENCES kanban_boards(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    op_type TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    by_user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    by_session TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(board_id, seq)
);

CREATE TABLE kanban_ticket_assignees (
    ticket_id INTEGER NOT NULL REFERENCES kanban_tickets(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    assigned_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (ticket_id, user_id)
);

CREATE TABLE kanban_ticket_attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL REFERENCES kanban_tickets(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    original_name TEXT NOT NULL,
    file_size INTEGER NOT NULL DEFAULT 0,
    uploaded_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    uploaded_at TEXT NOT NULL DEFAULT (datetime('now')),
    blob_id INTEGER REFERENCES file_blobs(id) ON DELETE SET NULL
);

CREATE TABLE kanban_ticket_checklist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL REFERENCES kanban_tickets(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE kanban_ticket_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL REFERENCES kanban_tickets(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    content TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE kanban_ticket_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL REFERENCES kanban_tickets(id) ON DELETE CASCADE,
    old_description TEXT NOT NULL DEFAULT '',
    new_description TEXT NOT NULL DEFAULT '',
    changed_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE kanban_tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    column_id INTEGER NOT NULL REFERENCES kanban_columns(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    priority TEXT NOT NULL DEFAULT 'medium' CHECK(priority IN ('low','medium','high','critical')),
    assigned_to TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_by TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    due_date TEXT DEFAULT NULL,
    color TEXT NOT NULL DEFAULT '',
    labels TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    archived_at TEXT DEFAULT NULL,
    archived_by TEXT DEFAULT NULL
);

CREATE TABLE kanban_user_board_order (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT,
    board_id INTEGER NOT NULL REFERENCES kanban_boards(id) ON DELETE CASCADE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    UNIQUE(user_id, board_id)
);

CREATE TABLE login_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ip TEXT NOT NULL,
    attempted_at TEXT NOT NULL
);

CREATE TABLE page_attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    original_name TEXT NOT NULL,
    file_size INTEGER NOT NULL DEFAULT 0,
    uploaded_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    uploaded_at TEXT NOT NULL DEFAULT (datetime('now')),
    blob_id INTEGER REFERENCES file_blobs(id) ON DELETE SET NULL
);

CREATE TABLE page_builder_drafts (
    page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    builder_json TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    base_revision INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (page_id, user_id)
);

CREATE TABLE page_builder_sections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    builder_json TEXT NOT NULL,
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE page_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    builder_json TEXT NOT NULL DEFAULT '',
    builder_public INTEGER NOT NULL DEFAULT 0,
    edited_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    edit_message TEXT NOT NULL DEFAULT '',
    is_revert INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    author_deleted INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE page_reservations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    reserved_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    released_at TEXT,
    UNIQUE(page_id)
);

CREATE TABLE pages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    slug TEXT NOT NULL UNIQUE,
    content TEXT NOT NULL DEFAULT '',
    builder_json TEXT NOT NULL DEFAULT '',
    builder_public INTEGER NOT NULL DEFAULT 0,
    category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    is_home INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 0,
    protected_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    protected_at TEXT,
    protection_unlock_requested_at TEXT,
    protection_unlock_requested_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    last_edited_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    last_edited_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    difficulty_tag TEXT NOT NULL DEFAULT '',
    tag_custom_label TEXT NOT NULL DEFAULT '',
    tag_custom_color TEXT NOT NULL DEFAULT '',
    is_deindexed INTEGER NOT NULL DEFAULT 0,
    pending_deletion INTEGER NOT NULL DEFAULT 0,
    pending_deletion_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    pending_deletion_at TEXT,
    revision INTEGER NOT NULL DEFAULT 0,
    created_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    last_editor_deleted INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE pending_contributions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','denied','expired','withdrawn')),
    reviewed_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    review_reason TEXT NOT NULL DEFAULT '',
    review_source TEXT NOT NULL DEFAULT 'manual' CHECK(review_source IN ('manual','automatic')),
    reviewed_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    base_revision INTEGER,
    UNIQUE(page_id, user_id)
);

CREATE TABLE platform_oauth_links (
    account_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    portal_username TEXT NOT NULL DEFAULT '',
    linked_at TEXT NOT NULL
);

CREATE TABLE platform_oauth_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    signout_cursor INTEGER NOT NULL DEFAULT 0,
    signouts_checked_at TEXT
);

CREATE TABLE plugins (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    version TEXT NOT NULL,
    author TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    builtin INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 0,
    installed_at TEXT NOT NULL DEFAULT (datetime('now')),
    enabled_at TEXT,
    disabled_at TEXT
);

CREATE TABLE profile_group_badges (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    group_id INTEGER NOT NULL REFERENCES group_chats(id) ON DELETE CASCADE,
    visible INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (user_id, group_id)
);

CREATE TABLE rate_limit_hits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ip TEXT NOT NULL,
    bucket TEXT NOT NULL,
    hit_at TEXT NOT NULL,
    amount INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE reservation_quota_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    requested_quota INTEGER NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','denied','cancelled')),
    reviewed_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    review_reason TEXT NOT NULL DEFAULT '',
    review_source TEXT NOT NULL DEFAULT 'manual' CHECK(review_source IN ('manual','automatic')),
    reviewed_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE role_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    old_role TEXT NOT NULL,
    new_role TEXT NOT NULL,
    changed_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    changed_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE site_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    site_name TEXT NOT NULL DEFAULT 'BananaWiki',
    interface_language TEXT NOT NULL DEFAULT 'en',
    interface_languages_json TEXT NOT NULL DEFAULT '{}',
    primary_color TEXT NOT NULL DEFAULT '#e6be32',
    secondary_color TEXT NOT NULL DEFAULT '#1d1d1d',
    accent_color TEXT NOT NULL DEFAULT '#cda624',
    text_color TEXT NOT NULL DEFAULT '#ededed',
    sidebar_color TEXT NOT NULL DEFAULT '#181818',
    bg_color TEXT NOT NULL DEFAULT '#141414',
    light_primary_color TEXT NOT NULL DEFAULT '#8a6500',
    light_secondary_color TEXT NOT NULL DEFAULT '#ffffff',
    light_accent_color TEXT NOT NULL DEFAULT '#6f5000',
    light_text_color TEXT NOT NULL DEFAULT '#202124',
    light_sidebar_color TEXT NOT NULL DEFAULT '#f4f1e8',
    light_bg_color TEXT NOT NULL DEFAULT '#faf9f5',
    default_theme_mode TEXT NOT NULL DEFAULT 'dark' CHECK(default_theme_mode IN ('dark','light')),
    tts_page_panel_enabled INTEGER NOT NULL DEFAULT 1,
    tts_public_access_enabled INTEGER NOT NULL DEFAULT 1,
    tts_auto_generate_enabled INTEGER NOT NULL DEFAULT 0,
    setup_done INTEGER NOT NULL DEFAULT 0,
    timezone TEXT NOT NULL DEFAULT 'UTC',
    session_limit_enabled INTEGER NOT NULL DEFAULT 0,
    suspended_account_deletion_enabled INTEGER NOT NULL DEFAULT 0,
    page_protection_enabled INTEGER NOT NULL DEFAULT 0,
    page_reservations_enabled INTEGER NOT NULL DEFAULT 0,
    page_reservation_duration_hours INTEGER NOT NULL DEFAULT 48,
    default_reserved_pages_quota INTEGER NOT NULL DEFAULT 5,
    new_user_intro_enabled INTEGER NOT NULL DEFAULT 0,
    assessment_points_badge_enabled INTEGER NOT NULL DEFAULT 0,
    tts_gpu_url TEXT NOT NULL DEFAULT '',
    tts_gpu_auth_token TEXT NOT NULL DEFAULT '',
    login_app_selector INTEGER NOT NULL DEFAULT 0,
    page_builder_enabled INTEGER NOT NULL DEFAULT 0,
    favicon_type TEXT NOT NULL DEFAULT 'yellow',
    favicon_custom TEXT NOT NULL DEFAULT '',
    favicon_order TEXT NOT NULL DEFAULT '[]',
    maintenance_mode INTEGER NOT NULL DEFAULT 0,
    maintenance_message TEXT NOT NULL DEFAULT '',
    last_chat_cleanup_at TEXT,
    last_server_restart_at TEXT,
    chat_attachments_per_day_limit INTEGER NOT NULL DEFAULT 10,
    chat_auto_clear_messages INTEGER NOT NULL DEFAULT 0,
    chat_auto_clear_attachments INTEGER NOT NULL DEFAULT 0,
    chat_message_retention_days INTEGER NOT NULL DEFAULT 0,
    chat_attachment_retention_days INTEGER NOT NULL DEFAULT 7,
    chat_dm_message_retention_days INTEGER NOT NULL DEFAULT 0,
    chat_dm_attachment_retention_days INTEGER NOT NULL DEFAULT 0,
    chat_group_message_retention_days INTEGER NOT NULL DEFAULT 0,
    chat_group_attachment_retention_days INTEGER NOT NULL DEFAULT 0,
    chat_max_attachment_size_mb INTEGER NOT NULL DEFAULT 5,
    custom_pages_max_video_size_mb INTEGER NOT NULL DEFAULT 100,
    auto_logout_enabled INTEGER NOT NULL DEFAULT 0,
    docs_bypass_deletion_slowdown INTEGER NOT NULL DEFAULT 1,
    docs_category_id INTEGER,
    upload_mode TEXT NOT NULL DEFAULT 'allow_all',
    upload_whitelist TEXT NOT NULL DEFAULT '',
    upload_blacklist TEXT NOT NULL DEFAULT 'exe,bat,cmd,com,scr,pif,msi,msp,mst,cpl,hta,inf,ins,isp,jse,lnk,reg,rgs,sct,shb,shs,vbe,vbs,wsc,wsf,wsh,ws,ps1,ps2,psc1,psc2,dll,sys',
    platform_upload_blacklist TEXT NOT NULL DEFAULT '',
    upload_max_size_mb INTEGER NOT NULL DEFAULT 100,
    last_backup_sent_at REAL NOT NULL DEFAULT 0,
    pdf_export_enabled INTEGER NOT NULL DEFAULT 1,
    public_mode INTEGER NOT NULL DEFAULT 0,
    public_mode_until TEXT,
    public_mode_message TEXT NOT NULL DEFAULT '',
    open_signup INTEGER NOT NULL DEFAULT 0,
    open_signup_until TEXT,
    bot_protection_enabled INTEGER NOT NULL DEFAULT 1,
    sidebar_apps_order TEXT NOT NULL DEFAULT '',
    approval_required INTEGER NOT NULL DEFAULT 0,
    upload_quota_per_day_count INTEGER NOT NULL DEFAULT 0,
    upload_quota_per_day_bytes INTEGER NOT NULL DEFAULT 0,
    contribution_approval_enabled INTEGER NOT NULL DEFAULT 0,
    draft_expiration_hours INTEGER NOT NULL DEFAULT 0,
    default_contribution_quota INTEGER NOT NULL DEFAULT 5,
    list_order_version INTEGER NOT NULL DEFAULT 0,
    attention_email_enabled INTEGER NOT NULL DEFAULT 0,
    attention_email_mode TEXT NOT NULL DEFAULT 'digest',
    decision_email_enabled INTEGER NOT NULL DEFAULT 0,
    public_base_url TEXT NOT NULL DEFAULT '',
    mail_provider TEXT NOT NULL DEFAULT '',
    mail_from TEXT NOT NULL DEFAULT '',
    mail_reply_to TEXT NOT NULL DEFAULT '',
    mail_api_key TEXT NOT NULL DEFAULT '',
    mail_smtp_host TEXT NOT NULL DEFAULT '',
    mail_smtp_port INTEGER NOT NULL DEFAULT 587,
    mail_smtp_security TEXT NOT NULL DEFAULT 'starttls',
    mail_smtp_username TEXT NOT NULL DEFAULT '',
    mail_smtp_password TEXT NOT NULL DEFAULT '',
    two_step_required_for_admins INTEGER NOT NULL DEFAULT 0,
    easter_eggs TEXT NOT NULL DEFAULT '{}',
    signin_mode TEXT NOT NULL DEFAULT 'both',
    easter_egg_configs TEXT,
    platform_allow_acting INTEGER NOT NULL DEFAULT 1,
    access_requests_enabled INTEGER NOT NULL DEFAULT 0,
    platform_removes_passwords INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE suspension_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    action TEXT NOT NULL CHECK(action IN ('suspend','unsuspend')),
    reason TEXT,
    reason_visible INTEGER NOT NULL DEFAULT 0,
    time_visible INTEGER NOT NULL DEFAULT 0,
    duration TEXT,
    suspended_until TEXT,
    performed_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    imposed_by_top INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE temp_page_index_state (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id INTEGER NOT NULL UNIQUE REFERENCES pages(id) ON DELETE CASCADE,
    target_state INTEGER NOT NULL,
    restore_state INTEGER NOT NULL,
    expires_at TEXT NOT NULL,
    show_countdown INTEGER NOT NULL DEFAULT 1,
    set_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE temp_pages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id INTEGER NOT NULL UNIQUE REFERENCES pages(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL,
    show_countdown INTEGER NOT NULL DEFAULT 1,
    set_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE temp_roles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    original_role TEXT NOT NULL CHECK(original_role IN ('user','editor','admin','owner')),
    expires_at TEXT NOT NULL,
    show_countdown INTEGER NOT NULL DEFAULT 1,
    set_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE temp_users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL,
    show_countdown INTEGER NOT NULL DEFAULT 1,
    set_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE tts_generations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id INTEGER NOT NULL UNIQUE REFERENCES pages(id) ON DELETE CASCADE,
    language TEXT NOT NULL CHECK(length(language) > 0),
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','processing', 'completed','failed')),
    filename TEXT,
    content_hash TEXT NOT NULL,
    file_size INTEGER NOT NULL DEFAULT 0,
    retry_count INTEGER NOT NULL DEFAULT 0,
    requested_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    requested_at TEXT NOT NULL DEFAULT (datetime('now')),
    started_at TEXT,
    completed_at TEXT,
    error_message TEXT,
    not_before TEXT,
    lease_until TEXT,
    attempts INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE user_allowed_categories (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    access_type TEXT NOT NULL CHECK(access_type IN ('read','write')),
    UNIQUE(user_id, category_id, access_type)
);

CREATE TABLE user_category_access (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    access_type TEXT NOT NULL CHECK(access_type IN ('read','write')),
    restricted INTEGER NOT NULL DEFAULT 0,
    UNIQUE(user_id, access_type)
);

CREATE TABLE user_custom_tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    color TEXT NOT NULL DEFAULT '#9b59b6',
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE user_notices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL,
    outcome TEXT NOT NULL,
    object_id TEXT NOT NULL DEFAULT '',
    endpoint TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    dismissed_at TEXT,
    emailed_at TEXT
);

CREATE TABLE user_page_cooldowns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    cooldown_until TEXT NOT NULL,
    UNIQUE(page_id, user_id)
);

CREATE TABLE user_permissions (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    permission_key TEXT NOT NULL,
    granted INTEGER NOT NULL DEFAULT 1 CHECK (granted IN (0, 1)),
    UNIQUE(user_id, permission_key)
);

CREATE TABLE user_profile_fields__definitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,
    label TEXT NOT NULL,
    field_type TEXT NOT NULL DEFAULT 'text',
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE user_profile_fields__values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    field_id INTEGER NOT NULL,
    value TEXT NOT NULL DEFAULT '',
    visible INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (field_id) REFERENCES user_profile_fields__definitions(id) ON DELETE CASCADE,
    UNIQUE(user_id, field_id)
);

CREATE TABLE user_profiles (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    real_name TEXT NOT NULL DEFAULT '',
    bio TEXT NOT NULL DEFAULT '',
    birth_date TEXT NOT NULL DEFAULT '',
    avatar_filename TEXT NOT NULL DEFAULT '',
    page_published INTEGER NOT NULL DEFAULT 0,
    page_disabled_by_admin INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE user_sessions (
    id TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    remember_me INTEGER NOT NULL DEFAULT 0,
    auth_method TEXT NOT NULL DEFAULT 'password',
    ip_address TEXT NOT NULL DEFAULT '',
    last_ip TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT '',
    revoked_at TEXT,
    revoked_reason TEXT,
    reverified_at TEXT,
    acting_admin_sub TEXT,
    acting_admin_name TEXT,
    acting_expires_at TEXT
);

CREATE TABLE username_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    old_username TEXT NOT NULL,
    new_username TEXT NOT NULL,
    changed_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE users (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user' CHECK(role IN ('user','editor','admin','owner')),
    suspended INTEGER NOT NULL DEFAULT 0,
    userbot_enabled INTEGER NOT NULL DEFAULT 0,
    userbot_mode_lock TEXT NOT NULL DEFAULT 'unlocked' CHECK(userbot_mode_lock IN ('unlocked','force_enabled','force_disabled')),
    userbot_enable_count INTEGER NOT NULL DEFAULT 0,
    userbot_disable_count INTEGER NOT NULL DEFAULT 0,
    reserved_pages_quota INTEGER,
    invite_code TEXT,
    is_superuser INTEGER NOT NULL DEFAULT 0,
    original_password_backup TEXT,
    onboarding_required INTEGER NOT NULL DEFAULT 0,
    onboarding_completed_at TEXT,
    intro_required INTEGER NOT NULL DEFAULT 0,
    intro_completed_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    last_login_at TEXT,
    custom_role_id INTEGER REFERENCES custom_roles(id) ON DELETE SET NULL,
    session_token TEXT,
    accessibility TEXT,
    chat_disabled INTEGER NOT NULL DEFAULT 0,
    suspended_until TEXT,
    suspend_reason TEXT,
    suspend_reason_visible INTEGER NOT NULL DEFAULT 0,
    suspend_time_visible INTEGER NOT NULL DEFAULT 0,
    force_password_change INTEGER NOT NULL DEFAULT 0,
    approval_status TEXT NOT NULL DEFAULT 'approved' CHECK(approval_status IN ('approved','pending','denied')),
    denied_at TEXT,
    denied_notified INTEGER NOT NULL DEFAULT 0,
    approved_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    denied_by TEXT REFERENCES users(id) ON DELETE SET NULL,
    approved_denied_at TEXT,
    quota_request_cooldown_until TEXT,
    upload_window_start TEXT,
    upload_window_count INTEGER NOT NULL DEFAULT 0,
    upload_window_bytes INTEGER NOT NULL DEFAULT 0,
    contribution_quota INTEGER,
    api_access_enabled INTEGER NOT NULL DEFAULT 0,
    pending_merge_source_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    pending_merge_target_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    email TEXT,
    attention_emails INTEGER NOT NULL DEFAULT 1,
    decision_emails INTEGER NOT NULL DEFAULT 1,
    device_epoch TEXT,
    device_epoch_stamp TEXT,
    password_set INTEGER NOT NULL DEFAULT 1,
    password_prompt INTEGER NOT NULL DEFAULT 0
);

CREATE UNIQUE INDEX idx_access_requests_open ON access_requests(user_id, scope, IFNULL(category_id, 0)) WHERE status = 'pending';
CREATE INDEX idx_access_requests_status ON access_requests(status, id);
CREATE INDEX idx_access_requests_user ON access_requests(user_id, created_at);
CREATE INDEX idx_merge_logs_source ON account_merge_logs(source_user_id);
CREATE INDEX idx_merge_logs_target ON account_merge_logs(target_user_id);
CREATE INDEX idx_account_merge_requests_status ON account_merge_requests(status, created_at);
CREATE INDEX idx_merge_requests_source ON account_merge_requests(source_user_id);
CREATE INDEX idx_merge_requests_status ON account_merge_requests(status, created_at DESC);
CREATE INDEX idx_merge_requests_target ON account_merge_requests(target_user_id);
CREATE INDEX idx_analytics_daily_day ON analytics_daily(day);
CREATE INDEX idx_announcement_audience_user ON announcement_audience_users(user_id, announcement_id);
CREATE INDEX idx_api_service_audit_created ON api_service__audit_log(created_at);
CREATE INDEX idx_api_service_audit_user ON api_service__audit_log(user_id);
CREATE INDEX idx_api_service_idempotency_created ON api_service__idempotency(created_at);
CREATE INDEX idx_api_service_tokens_parent ON api_service__tokens(parent_id);
CREATE INDEX idx_api_service_tokens_user ON api_service__tokens(user_id);
CREATE INDEX idx_api_service_deliveries_created ON api_service__webhook_deliveries(created_at);
CREATE INDEX idx_api_service_deliveries_due ON api_service__webhook_deliveries(state, next_attempt_at);
CREATE INDEX idx_api_service_deliveries_webhook ON api_service__webhook_deliveries(webhook_id, id);
CREATE INDEX idx_assessment_answers_attempt ON assessment_answers(attempt_id);
CREATE INDEX idx_assessment_answers_question ON assessment_answers(question_id);
CREATE INDEX idx_assessment_attempts_assessment_user ON assessment_attempts(assessment_id, user_id);
CREATE INDEX idx_assessment_questions_assessment ON assessment_questions(assessment_id);
CREATE INDEX ix_attention_events_created ON attention_events(created_at);
CREATE INDEX idx_audit_log_action ON audit_log(action, created_at);
CREATE INDEX idx_audit_log_actor ON audit_log(actor_id, created_at);
CREATE INDEX idx_audit_log_created ON audit_log(created_at);
CREATE INDEX idx_canvas_events_layout_seq ON canvas__events(layout_id, seq);
CREATE INDEX idx_canvas_history_layout ON canvas__history(layout_id, created_at);
CREATE INDEX idx_canvas_layouts_updated ON canvas__layouts(updated_at, id);
CREATE INDEX idx_canvas_page_slugs_layout ON canvas__page_slugs(layout_id);
CREATE INDEX idx_canvas_perms_layout ON canvas__permissions(layout_id);
CREATE INDEX idx_canvas_user_layout_order_user ON canvas_user_layout_order(user_id, sort_order);
CREATE INDEX idx_categories_parent ON categories(parent_id, sort_order);
CREATE INDEX idx_chat_blocks_blocked ON chat__blocks(blocked_id);
CREATE INDEX idx_chat_reports_status ON chat__reports(status, id);
CREATE INDEX idx_chat_upload_usage_created ON chat__upload_usage(created_at);
CREATE INDEX idx_chat_upload_usage_user_created ON chat__upload_usage(user_id, created_at);
CREATE INDEX idx_chat_attachments_blob_id ON chat_attachments(blob_id);
CREATE INDEX idx_chat_attachments_created ON chat_attachments(created_at);
CREATE INDEX idx_chat_attachments_message ON chat_attachments(message_id);
CREATE INDEX idx_chat_messages_chat ON chat_messages(chat_id, id);
CREATE INDEX idx_chat_messages_chat_id ON chat_messages(chat_id);
CREATE INDEX idx_chat_messages_created ON chat_messages(created_at);
CREATE INDEX idx_chat_messages_sender ON chat_messages(sender_id);
CREATE INDEX idx_chats_user2 ON chats(user2_id);
CREATE UNIQUE INDEX idx_contribution_quota_requests_pending ON contribution_quota_requests(user_id) WHERE status='pending';
CREATE INDEX idx_contribution_quota_requests_status ON contribution_quota_requests(status, created_at);
CREATE INDEX idx_custom_page_files_blob_id ON custom_page_files(blob_id);
CREATE INDEX idx_custom_page_files_page ON custom_page_files(custom_page_id);
CREATE INDEX idx_drafts_user ON drafts(user_id);
CREATE INDEX idx_drafts_user_id ON drafts(user_id);
CREATE INDEX idx_federation_shares_page ON federation_shares(page_id);
CREATE INDEX idx_group_attachments_blob_id ON group_attachments(blob_id);
CREATE INDEX idx_group_attachments_created ON group_attachments(created_at);
CREATE INDEX idx_group_attachments_message ON group_attachments(message_id);
CREATE INDEX idx_group_members_user ON group_members(user_id);
CREATE INDEX idx_group_messages_created ON group_messages(created_at);
CREATE INDEX idx_group_messages_group ON group_messages(group_id, id);
CREATE INDEX idx_group_messages_group_id ON group_messages(group_id);
CREATE INDEX idx_group_messages_sender ON group_messages(sender_id);
CREATE INDEX idx_kanban_activity_log_board ON kanban_activity_log(board_id, created_at DESC);
CREATE INDEX idx_kanban_board_history_board ON kanban_board_history(board_id, created_at);
CREATE INDEX idx_kanban_board_history_board_id ON kanban_board_history(board_id, id);
CREATE INDEX idx_kanban_board_shares_target ON kanban_board_shares(share_type, target);
CREATE INDEX idx_kanban_boards_creator ON kanban_boards(created_by);
CREATE INDEX idx_kanban_columns_board ON kanban_columns(board_id);
CREATE INDEX idx_kanban_events_board_seq ON kanban_events(board_id, seq);
CREATE INDEX idx_kanban_events_created ON kanban_events(created_at);
CREATE INDEX idx_kanban_ticket_assignees_user ON kanban_ticket_assignees(user_id);
CREATE INDEX idx_kanban_ticket_attach_ticket ON kanban_ticket_attachments(ticket_id);
CREATE INDEX idx_kanban_ticket_attachments_blob_id ON kanban_ticket_attachments(blob_id);
CREATE INDEX idx_kanban_ticket_checklist_ticket ON kanban_ticket_checklist(ticket_id, sort_order);
CREATE INDEX idx_kanban_ticket_comments_ticket ON kanban_ticket_comments(ticket_id);
CREATE INDEX idx_kanban_ticket_history_ticket ON kanban_ticket_history(ticket_id);
CREATE INDEX idx_kanban_tickets_column ON kanban_tickets(column_id);
CREATE INDEX idx_kanban_tickets_column_archived ON kanban_tickets(column_id, archived_at);
CREATE INDEX idx_kanban_user_board_order_user ON kanban_user_board_order(user_id, sort_order);
CREATE INDEX idx_login_attempts_ip ON login_attempts(ip);
CREATE INDEX idx_login_attempts_ip_at ON login_attempts (ip, attempted_at);
CREATE INDEX idx_page_attachments_blob_id ON page_attachments(blob_id);
CREATE INDEX idx_page_attachments_page ON page_attachments(page_id);
CREATE INDEX idx_page_history_created ON page_history(created_at);
CREATE INDEX idx_page_history_edited_by ON page_history(edited_by);
CREATE INDEX idx_page_history_editor ON page_history(edited_by);
CREATE INDEX idx_page_history_page ON page_history(page_id, id);
CREATE INDEX idx_page_history_page_id ON page_history(page_id);
CREATE INDEX idx_page_reservations_user ON page_reservations(user_id);
CREATE INDEX idx_pages_category ON pages(category_id, sort_order);
CREATE INDEX idx_pages_category_id ON pages(category_id);
CREATE INDEX idx_pages_last_edited_by ON pages(last_edited_by);
CREATE INDEX idx_pages_navigation ON pages(is_home, category_id, sort_order, title, id);
CREATE INDEX idx_pages_pending_deletion ON pages(pending_deletion_at) WHERE pending_deletion = 1;
CREATE INDEX idx_pages_protected_by ON pages(protected_by);
CREATE UNIQUE INDEX idx_pages_single_home ON pages(is_home) WHERE is_home=1;
CREATE INDEX idx_pages_title ON pages(title COLLATE NOCASE);
CREATE INDEX idx_pages_unlock_requested_at ON pages(protection_unlock_requested_at);
CREATE INDEX idx_pending_contributions_page_user ON pending_contributions(page_id, user_id);
CREATE INDEX idx_pending_contributions_status ON pending_contributions(status);
CREATE INDEX idx_pending_contributions_user ON pending_contributions(user_id);
CREATE INDEX idx_rate_limit_hits_hit_at ON rate_limit_hits(hit_at);
CREATE INDEX idx_rate_limit_hits_ip_bucket ON rate_limit_hits(ip, bucket, hit_at);
CREATE INDEX idx_rate_limit_hits_lookup ON rate_limit_hits(ip, bucket, hit_at);
CREATE INDEX idx_rate_limit_hits_time ON rate_limit_hits(hit_at);
CREATE UNIQUE INDEX idx_reservation_quota_requests_pending ON reservation_quota_requests(user_id) WHERE status='pending';
CREATE INDEX idx_reservation_quota_requests_status ON reservation_quota_requests(status, created_at);
CREATE INDEX idx_tts_generations_queue ON tts_generations(status, requested_at, id);
CREATE INDEX idx_tts_generations_status ON tts_generations(status);
CREATE INDEX idx_user_custom_tags_user ON user_custom_tags(user_id, sort_order);
CREATE INDEX idx_user_notices_email ON user_notices(emailed_at, created_at);
CREATE INDEX idx_user_notices_user ON user_notices(user_id, dismissed_at);
CREATE INDEX idx_user_permissions_user ON user_permissions(user_id);
CREATE INDEX idx_user_profiles_user_id ON user_profiles(user_id);
CREATE INDEX idx_user_sessions_expiry ON user_sessions(expires_at);
CREATE UNIQUE INDEX idx_user_sessions_token_hash ON user_sessions(token_hash);
CREATE INDEX idx_user_sessions_user ON user_sessions(user_id);
CREATE INDEX idx_user_sessions_user_active ON user_sessions(user_id, revoked_at, expires_at);
CREATE INDEX idx_username_history_old ON username_history(old_username COLLATE NOCASE);
CREATE INDEX idx_users_custom_role ON users(custom_role_id);
CREATE INDEX idx_users_pending_approval ON users(created_at) WHERE approval_status = 'pending';

CREATE TRIGGER canvas_page_slugs_delete AFTER DELETE ON canvas__layouts BEGIN DELETE FROM canvas__page_slugs WHERE layout_id = old.id; END;
CREATE TRIGGER canvas_page_slugs_insert AFTER INSERT ON canvas__layouts BEGIN INSERT OR IGNORE INTO canvas__page_slugs (layout_id, slug) SELECT DISTINCT new.id, substr(CAST(json_extract(n.value, '$.page_slug') AS TEXT), 1, 200) FROM json_each(CASE WHEN json_valid(new.data) AND json_type(new.data, '$.nodes') = 'array' THEN new.data ELSE '[]' END, '$.nodes') AS n WHERE n.type = 'object' AND lower(trim(json_extract(n.value, '$.type'))) IN ('wiki_page', 'page') AND json_type(n.value, '$.page_slug') IN ('text', 'integer') AND length(CAST(json_extract(n.value, '$.page_slug') AS TEXT)) > 0; END;
CREATE TRIGGER canvas_page_slugs_update AFTER UPDATE OF data ON canvas__layouts BEGIN DELETE FROM canvas__page_slugs WHERE layout_id = old.id; INSERT OR IGNORE INTO canvas__page_slugs (layout_id, slug) SELECT DISTINCT new.id, substr(CAST(json_extract(n.value, '$.page_slug') AS TEXT), 1, 200) FROM json_each(CASE WHEN json_valid(new.data) AND json_type(new.data, '$.nodes') = 'array' THEN new.data ELSE '[]' END, '$.nodes') AS n WHERE n.type = 'object' AND lower(trim(json_extract(n.value, '$.type'))) IN ('wiki_page', 'page') AND json_type(n.value, '$.page_slug') IN ('text', 'integer') AND length(CAST(json_extract(n.value, '$.page_slug') AS TEXT)) > 0; END;
CREATE TRIGGER user_profile_fields_values_user_deleted AFTER DELETE ON users BEGIN DELETE FROM user_profile_fields__values WHERE user_id = old.id; END;
