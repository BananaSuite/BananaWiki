"""Starting the current release on a real 1.8 instance keeps users, sessions, tokens and content."""

import json
import re
import shutil
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from bananawiki.core.sqlite import Session
from bananawiki.wiki.app import create_app
from bananawiki.wiki.config import load_config
from bananawiki.wiki.migrations import LATEST

FIXTURE = Path(__file__).parent / "fixtures" / "v18_instance"


def _boot(tmp_path, prepare=None):
    instance = tmp_path / "instance"
    (instance / "uploads").mkdir(parents=True)
    shutil.copy(FIXTURE / "bananawiki-1.8.0.sqlite3", instance / "bananawiki.db")
    shutil.copy(FIXTURE / "uploads" / "abc123.png", instance / "uploads" / "abc123.png")
    with sqlite3.connect(instance / "bananawiki.db") as conn:
        # Keep the fixture's session current so the suite checks the upgrade rather than the calendar.
        conn.execute("UPDATE user_sessions SET expires_at = ?",
                     ((datetime.now(UTC) + timedelta(days=7)).isoformat(),))
        if prepare is not None:
            prepare(conn)
    conn.close()
    key = (FIXTURE / "secret_key").read_text().strip()
    # The fixture's session was signed in without "Stay signed in" long ago: signing out after inactivity
    # (BW_IDLE_MINUTES) would end it at its first request.
    environ = {"BW_ENV": "test", "BW_INSTANCE_DIR": str(instance), "BW_BACKGROUND_JOBS": "0", "BW_IDLE_MINUTES": "0"}
    app = create_app(load_config(environ, secret_key=key))
    creds = json.loads((FIXTURE / "credentials.json").read_text())
    # The cookie's signature is dated too: re-sign the same payload with the
    # same key and today's date, or Flask's session lifetime would expire it.
    serializer = app.session_interface.get_signing_serializer(app)
    creds["cookie"] = serializer.dumps(serializer.loads(creds["cookie"]))
    return app, instance, creds


@pytest.fixture
def legacy(tmp_path):
    return _boot(tmp_path)


def _db(app):
    return Session(app.extensions["bananawiki.database"].connect())


def test_schema_upgraded_with_backup(legacy):
    app, instance, _ = legacy
    assert _db(app).scalar("PRAGMA user_version") == LATEST
    assert list((instance / "backups").glob("pre-upgrade-v19-*.db"))


def test_unused_tables_and_settings_are_gone(legacy):
    app, _, _ = legacy
    db = _db(app)
    tables = set(db.column("SELECT name FROM sqlite_master WHERE type = 'table'"))
    assert not tables & {"badge_types", "user_badges", "leaderboard_revisions", "feedback_reports", "api_tokens"}
    columns = set(db.column("SELECT name FROM pragma_table_info('site_settings')"))
    assert not columns & {"bm_mode", "favicon_enabled", "audit_log_retention_days", "beta_custom_badge_text"}
    assert "badges" not in db.column("SELECT id FROM plugins")


def test_session_cookie_and_content_survive(legacy):
    app, _, creds = legacy
    _db(app).execute("UPDATE users SET onboarding_required = 0")
    client = app.test_client()
    client.set_cookie("bw_session", creds["cookie"])
    page = client.get("/page/photosynthesis")
    assert page.status_code == 200 and b"light energy" in page.data and b"/users/editor1" in page.data
    assert b"second edit" in client.get("/page/photosynthesis/history").data
    assert client.get("/static/uploads/abc123.png").status_code == 200
    assert b"Photosynthesis" in client.get("/search?q=light").data
    assert b"Team board" in client.get("/kanban").data
    assert b"editor1" in client.get("/chats").data
    assert b"#123456" in client.get("/").data


def test_password_and_api_token_survive(legacy):
    app, _, creds = legacy
    db = _db(app)
    db.execute("UPDATE plugins SET enabled = 1 WHERE id = 'api_service'")
    db.execute("UPDATE users SET api_access_enabled = 1, onboarding_required = 0")
    response = app.test_client().get("/api/v1/pages", headers={"Authorization": "Bearer " + creds["token"]})
    assert response.status_code == 200 and b"photosynthesis" in response.data
    client = app.test_client()
    token = re.search(rb'name="csrf-token" content="([^"]+)"', client.get("/login").data).group(1).decode()
    login = client.post("/login", data={"username": "editor1", "password": "editor-password-1",
                                        "csrf_token": token})
    assert login.status_code == 302



def test_encrypted_setting_still_decrypts(legacy):
    app, _, _ = legacy
    from bananawiki.wiki import settings

    with app.test_request_context():
        from bananawiki.wiki.db import connection_scope

        with connection_scope():
            assert settings.load()["tts_gpu_auth_token"] == "gpu-secret-token"


def test_german_is_enabled_after_the_upgrade(legacy):
    # The wiki saved a switch for English only; built-in languages without one are on.
    app, _, creds = legacy
    from bananawiki.wiki import i18n
    from bananawiki.wiki.db import connection_scope

    with app.test_request_context(), connection_scope():
        assert set(i18n.language_switches()) == {"en"} and "de" in i18n.enabled_languages()
    _db(app).execute("UPDATE users SET onboarding_required = 0")
    client = app.test_client()
    client.set_cookie("bw_session", creds["cookie"])
    assert b'<html lang="de"' in client.get("/page/photosynthesis?lang=de").data
