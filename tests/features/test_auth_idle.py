"""Signing out after inactivity: a session without "Stay signed in" (a shared or public computer) ends after
BW_IDLE_MINUTES nobody used it; one that stays signed in does not. Requests pages make by themselves do not
count as use."""

from __future__ import annotations

import re
from datetime import timedelta

import pytest

from bananawiki.core.timeutil import utcnow

NAVIGATION = {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-User": "?1", "Sec-Fetch-Dest": "document"}
BACKGROUND = {"Sec-Fetch-Mode": "cors", "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Dest": "empty"}


def _age(db, user, minutes):
    """Pretend the session's last recorded activity was *minutes* ago."""
    seen = (utcnow() - timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")
    db.execute("UPDATE user_sessions SET last_seen_at = ? WHERE user_id = ? AND revoked_at IS NULL", (seen, user["id"]))


def _last_seen(db, user):
    return db.scalar("SELECT last_seen_at FROM user_sessions WHERE user_id = ? AND revoked_at IS NULL", (user["id"],))


def _signed_in(client, make_user, login, *, remember=False):
    user = make_user("walker")
    login(client, user, remember=remember)
    return user


def test_a_session_not_kept_ends_after_ten_minutes_without_activity(client, make_user, login, db):
    user = _signed_in(client, make_user, login)
    _age(db, user, 9)
    assert client.get("/_probe/private").data == b"private"
    _age(db, user, 11)
    response = client.get("/_probe/private", headers=NAVIGATION)
    assert response.status_code == 302 and "/login" in response.headers["Location"]
    assert "You were signed out after 10 minutes without activity." in client.get("/login").get_data(as_text=True)
    reason = db.scalar("SELECT revoked_reason FROM user_sessions WHERE user_id = ?", (user["id"],))
    assert reason == "idle"


def test_a_session_last_used_in_the_future_ends_too(client, make_user, login, db):
    """Recorded while the server's clock was wrong: it would otherwise stay open until that day."""
    user = _signed_in(client, make_user, login)
    _age(db, user, -1)  # another server's clock a little ahead is fine
    assert client.get("/_probe/private").data == b"private"
    _age(db, user, -60 * 24 * 365)
    assert client.get("/_probe/private", headers=NAVIGATION).status_code == 302
    assert db.scalar("SELECT revoked_reason FROM user_sessions WHERE user_id = ?", (user["id"],)) == "idle"


def test_a_session_that_stays_signed_in_is_not_affected(client, make_user, login, db):
    user = _signed_in(client, make_user, login, remember=True)
    _age(db, user, 600)
    assert client.get("/_probe/private").data == b"private"
    assert "data-idle-seconds" not in client.get("/settings").get_data(as_text=True)


def test_zero_minutes_switches_it_off(app_factory, make_user, login, db):
    app = app_factory(environ={"BW_IDLE_MINUTES": "0"})
    client = app.test_client()
    user = make_user("walker")
    login(client, user)
    _age(db, user, 600)
    assert client.get("/_probe/private").data == b"private"


def test_requests_a_page_makes_by_itself_do_not_count(client, make_user, login, db):
    user = _signed_in(client, make_user, login)
    _age(db, user, 8)
    before = _last_seen(db, user)
    client.get("/_probe/private", headers=BACKGROUND)
    client.get("/_probe/private", headers={**NAVIGATION, "Sec-Fetch-User": ""})  # a reload the page started
    assert _last_seen(db, user) == before
    client.get("/_probe/private", headers=NAVIGATION)
    assert _last_seen(db, user) != before


def test_typing_or_scrolling_reported_by_the_page_counts(client, make_user, login, db):
    user = _signed_in(client, make_user, login)
    page = client.get("/settings").get_data(as_text=True)
    assert re.search(r'data-idle-seconds="600" data-idle-activity="/session/activity" data-idle-url="/session/idle"',
                     page)
    _age(db, user, 8)
    before = _last_seen(db, user)
    assert client.post("/session/activity", headers={**BACKGROUND, "Accept": "application/json"}).status_code == 204
    assert _last_seen(db, user) != before


def test_the_report_needs_a_session(client):
    response = client.post("/session/activity", headers={"Accept": "application/json"})
    assert response.status_code == 401


def test_the_report_needs_the_csrf_token(csrf_client, make_user, db):
    user = make_user("walker")
    page = csrf_client.get("/login").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
    from conftest import PASSWORD

    csrf_client.post("/login", data={"username": "walker", "password": PASSWORD, "csrf_token": token})
    assert csrf_client.post("/session/activity", headers=BACKGROUND).status_code == 400
    assert _last_seen(db, user) is not None


@pytest.mark.parametrize(("idle", "ends"), [(9, True), (3, False)])
def test_the_page_that_saw_nobody_signs_out_unless_another_tab_kept_it(client, make_user, login, db, idle, ends):
    user = _signed_in(client, make_user, login)
    _age(db, user, idle)
    response = client.get("/session/idle?next=/settings")
    if ends:
        assert response.headers["Location"] == "/login?next=/settings&idle=1"
        page = client.get(response.headers["Location"]).get_data(as_text=True)
        assert page.count("signed out after 10 minutes") == 1 and "Sign in to continue." not in page
        assert client.get("/_probe/private").status_code == 302
    else:
        assert response.headers["Location"] == "/settings"
        assert client.get("/_probe/private").data == b"private"


def test_the_idle_page_never_ends_a_session_that_stays_signed_in(client, make_user, login, db):
    user = _signed_in(client, make_user, login, remember=True)
    _age(db, user, 60)
    assert client.get("/session/idle?next=/settings").headers["Location"] == "/settings"
    assert client.get("/_probe/private").data == b"private"


def test_the_sign_in_page_says_what_leaving_the_box_unticked_means(client, app_factory):
    page = client.get("/login").get_data(as_text=True)
    assert "Leave this unticked on a shared or public computer." in page
    page = app_factory(environ={"BW_IDLE_MINUTES": "0"}).test_client().get("/login").get_data(as_text=True)
    assert 'id="remember-hint"' not in page


@pytest.mark.parametrize("target", ["https://evil.example/", "//evil.example", "/\\evil.example", "http://[::1", "\n\n"])
def test_the_idle_page_never_leaves_the_wiki(client, make_user, login, target):
    """The address came from the query unchecked: a link to the wiki could send its members anywhere."""
    from urllib.parse import quote

    login(client, make_user("marta"))
    assert client.get("/session/idle?next=" + quote(target)).headers["Location"] == "/"
