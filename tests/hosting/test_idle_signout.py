"""Signing out of the portal after inactivity: a session without "Keep me signed in" (a shared or public
computer) ends after HOSTING_IDLE_MINUTES nobody used it; one kept signed in does not."""

from __future__ import annotations

from datetime import timedelta

import pytest

from bananawiki.core.timeutil import utcnow

from .hosting_support import PASSWORD, build_portal

NAVIGATION = {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-User": "?1", "Sec-Fetch-Dest": "document"}
BACKGROUND = {"Sec-Fetch-Mode": "cors", "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Dest": "empty"}


def _sign_in(web, account, *, keep=False):
    data = {"username": account["username"], "password": PASSWORD}
    if keep:
        data["keep_signed_in"] = "1"
    assert web.post("/login", data=data).status_code == 302


def _age(query, account, minutes):
    seen = (utcnow() - timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")
    query("UPDATE hosting_account_sessions SET last_seen_at = ? WHERE account_id = ? AND revoked_at IS NULL",
          (seen, account["id"]))


def _last_seen(query, account):
    row = query("SELECT last_seen_at FROM hosting_account_sessions WHERE account_id = ? AND revoked_at IS NULL",
                (account["id"],), one=True)
    return row["last_seen_at"] if row else None


def test_a_session_not_kept_ends_after_ten_minutes_without_activity(web, make_account, query):
    member = make_account()
    _sign_in(web, member)
    _age(query, member, 9)
    assert web.get("/account").status_code == 200
    _age(query, member, 11)
    response = web.get("/account", headers=NAVIGATION)
    assert response.status_code == 302 and "/login" in response.headers["Location"]
    page = web.get(response.headers["Location"]).get_data(as_text=True)
    assert "You were signed out after 10 minutes without activity." in page
    assert _last_seen(query, member) is None


def test_a_session_last_used_in_the_future_ends_too(web, make_account, query):
    """Recorded while the server's clock was wrong: it would otherwise stay open until that day."""
    member = make_account()
    _sign_in(web, member)
    _age(query, member, -60 * 24 * 365)
    assert web.get("/account", headers=NAVIGATION).status_code == 302
    assert _last_seen(query, member) is None


def test_a_session_kept_signed_in_is_not_affected(web, make_account, query):
    member = make_account()
    _sign_in(web, member, keep=True)
    _age(query, member, 600)
    page = web.get("/account").get_data(as_text=True)
    assert "data-idle-seconds" not in page


def test_zero_minutes_switches_it_off(tmp_path):
    portal = build_portal(tmp_path / "off", idle_minutes=0)
    web = portal.test_client()
    with portal.app_context():
        from bananawiki.hosting import accounts
        from bananawiki.hosting.db import connection_scope, db

        with connection_scope(portal.extensions["bananawiki.hosting.database"]):
            account = accounts.create("quiet", PASSWORD)
            _sign_in(web, account)
            seen = (utcnow() - timedelta(minutes=600)).strftime("%Y-%m-%d %H:%M:%S")
            db.execute("UPDATE hosting_account_sessions SET last_seen_at = ?", (seen,))
    assert web.get("/account").status_code == 200


def test_requests_a_page_makes_by_itself_do_not_count(web, make_account, query):
    member = make_account()
    _sign_in(web, member)
    _age(query, member, 8)
    before = _last_seen(query, member)
    web.get("/account", headers=BACKGROUND)
    web.get("/account", headers={**NAVIGATION, "Sec-Fetch-User": ""})
    assert _last_seen(query, member) == before
    web.get("/account", headers=NAVIGATION)
    assert _last_seen(query, member) != before


def test_typing_or_scrolling_reported_by_the_page_counts(web, make_account, query):
    member = make_account()
    _sign_in(web, member)
    page = web.get("/account").get_data(as_text=True)
    assert 'data-idle-seconds="600" data-idle-activity="/session/activity" data-idle-url="/session/idle"' in page
    _age(query, member, 8)
    before = _last_seen(query, member)
    assert web.post("/session/activity", headers=BACKGROUND).status_code == 204
    assert _last_seen(query, member) != before


@pytest.mark.parametrize(("idle", "ends"), [(9, True), (3, False)])
def test_the_page_that_saw_nobody_signs_out_unless_another_tab_kept_it(web, make_account, query, idle, ends):
    member = make_account()
    _sign_in(web, member)
    _age(query, member, idle)
    response = web.get("/session/idle?next=/account")
    if ends:
        assert response.headers["Location"] == "/login?next=/account&idle=1"
        page = web.get(response.headers["Location"]).get_data(as_text=True)
        assert page.count("after 10 minutes without activity") == 1 and "Sign in to continue." not in page
        assert web.get("/account").status_code == 302
    else:
        assert response.headers["Location"] == "/account"
        assert web.get("/account").status_code == 200


def test_the_sign_in_page_says_what_leaving_the_box_unticked_means(web):
    page = web.get("/login").get_data(as_text=True)
    assert "Leave this unticked on a shared or public computer." in page


@pytest.mark.parametrize("target", ["https://evil.example/", "//evil.example", "/\\evil.example", "http://[::1", "\n\n"])
def test_the_idle_page_never_leaves_the_portal(web, make_account, target):
    """The address came from the query unchecked: a link to the portal could send people to a copy of its sign-in."""
    from urllib.parse import quote

    _sign_in(web, make_account())
    assert web.get("/session/idle?next=" + quote(target)).headers["Location"] == "/dashboard"
