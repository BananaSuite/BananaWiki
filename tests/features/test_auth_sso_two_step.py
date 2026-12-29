"""Linking a hosting-portal account to a wiki account that uses two-step verification.

The merge at /platform-sso/merge proves ownership of the wiki account. When
that account uses two-step verification, the password alone must not create
the link: someone who holds the portal account and the wiki password, but not
the authenticator, would otherwise attach their portal account to it.
"""

from __future__ import annotations

import pytest
from conftest import PASSWORD

from bananawiki.wiki.features.auth import platform_sso

from .test_auth_sso import SSO_ENV, FakePortal, _callback, _start
from .test_auth_two_step import _next_code, enrol, signed_in


@pytest.fixture
def portal(monkeypatch):
    fake = FakePortal()
    monkeypatch.setattr(platform_sso.http, "request", fake.request)
    monkeypatch.setattr(platform_sso, "portal_is_private", lambda url: False)
    return fake


@pytest.fixture
def sso_app(app_factory):
    return app_factory(environ=SSO_ENV)


@pytest.fixture
def sso_client(sso_app):
    return sso_app.test_client()


@pytest.fixture
def sso_db(sso_app):
    from bananawiki.core.sqlite import Session

    session = Session(sso_app.extensions["bananawiki.database"].connect())
    yield session
    session.conn.close()


def _links(sso_db) -> int:
    return sso_db.scalar("SELECT COUNT(*) FROM platform_oauth_links")


def _local_with_two_step(sso_app, make_user, login):
    local = make_user("portaluser")
    owner_browser = sso_app.test_client()
    login(owner_browser, local)
    secret, codes = enrol(owner_browser)
    return local, secret, codes


def test_the_password_alone_does_not_link_an_account_with_two_step_verification(sso_app, sso_client, sso_db,
                                                                               portal, make_user, login):
    local, secret, _codes = _local_with_two_step(sso_app, make_user, login)
    assert _callback(sso_client, _start(sso_client)).headers["Location"].endswith("/platform-sso/connect")
    response = sso_client.post("/platform-sso/merge", data={"password": PASSWORD})
    assert response.status_code == 302 and response.headers["Location"].endswith("/platform-sso/merge")
    assert _links(sso_db) == 0 and not signed_in(sso_client)
    page = sso_client.get("/platform-sso/merge").get_data(as_text=True)
    assert 'name="code"' in page and 'name="password"' not in page
    assert sso_client.post("/platform-sso/merge", data={"code": "000000"}).status_code == 401
    assert _links(sso_db) == 0 and not signed_in(sso_client)
    response = sso_client.post("/platform-sso/merge", data={"code": _next_code(secret)})
    assert response.status_code == 302 and "/login/two-step" not in response.headers["Location"]
    assert sso_db.scalar("SELECT user_id FROM platform_oauth_links WHERE account_id = 'acct-1'") == local["id"]
    assert signed_in(sso_client), "both steps passed: no second code is asked for"
    methods = sso_db.column("SELECT auth_method FROM user_sessions WHERE user_id = ? AND revoked_at IS NULL",
                              (local["id"],))
    assert sorted(methods) == ["password", "platform_oauth+totp"], "the owner's browser, and this sign-in"


def test_a_recovery_code_also_completes_the_link(sso_app, sso_client, sso_db, portal, make_user, login):
    local, _secret, codes = _local_with_two_step(sso_app, make_user, login)
    _callback(sso_client, _start(sso_client))
    sso_client.post("/platform-sso/merge", data={"password": PASSWORD})
    assert sso_client.post("/platform-sso/merge", data={"code": codes[0]}).status_code == 302
    assert sso_db.scalar("SELECT user_id FROM platform_oauth_links WHERE account_id = 'acct-1'") == local["id"]
    assert signed_in(sso_client)


def test_a_code_without_the_password_step_links_nothing(sso_app, sso_client, sso_db, portal, make_user, login):
    _local, secret, _codes = _local_with_two_step(sso_app, make_user, login)
    _callback(sso_client, _start(sso_client))
    response = sso_client.post("/platform-sso/merge", data={"code": _next_code(secret)})
    assert response.status_code == 401
    assert _links(sso_db) == 0 and not signed_in(sso_client)


def test_the_code_step_lapses_when_the_password_changes(sso_app, sso_client, sso_db, portal, make_user, login,
                                                       db):
    local, secret, _codes = _local_with_two_step(sso_app, make_user, login)
    _callback(sso_client, _start(sso_client))
    sso_client.post("/platform-sso/merge", data={"password": PASSWORD})
    db.execute("UPDATE users SET password = 'changed-elsewhere' WHERE id = ?", (local["id"],))
    response = sso_client.post("/platform-sso/merge", data={"code": _next_code(secret)})
    assert response.status_code == 401, "back at the password step"
    assert _links(sso_db) == 0 and not signed_in(sso_client)


def test_wrong_codes_at_the_merge_count_against_the_two_step_limit(sso_app, sso_client, sso_db, portal,
                                                                  make_user, login):
    from bananawiki.wiki.features.auth import signin

    _local, secret, _codes = _local_with_two_step(sso_app, make_user, login)
    _callback(sso_client, _start(sso_client))
    sso_client.post("/platform-sso/merge", data={"password": PASSWORD})
    for _ in range(signin.TWO_STEP_MAX):
        assert sso_client.post("/platform-sso/merge", data={"code": "000000"}).status_code == 401
    assert sso_client.post("/platform-sso/merge", data={"code": _next_code(secret)}).status_code == 429
    assert _links(sso_db) == 0


def test_the_code_step_is_translated(sso_app, sso_client, portal, make_user, login):
    _local_with_two_step(sso_app, make_user, login)
    _callback(sso_client, _start(sso_client))
    sso_client.post("/platform-sso/merge", data={"password": PASSWORD})
    english = sso_client.get("/platform-sso/merge").get_data(as_text=True)
    italian = sso_client.get("/platform-sso/merge", headers={"Accept-Language": "it"}).get_data(as_text=True)
    assert "two-step verification" in english
    assert "verifica in due passaggi" in italian
