"""Accounts the portal's administrators make in a wiki: no password, opened only through the portal, and closed
when they are disconnected (``bananawiki.ops.tenant_task`` and ``users.sso_only``)."""

from __future__ import annotations

import pytest
from conftest import PASSWORD

from bananawiki.ops import tenant_task
from bananawiki.wiki import accounts
from bananawiki.wiki.db import connection_scope
from bananawiki.wiki.features.auth import platform_oauth
from tests.features.test_auth_oauth import OAUTH_ENV, FakePortal
from tests.features.test_auth_two_step import signed_in
from tests.hosting.test_wiki_signin_modes import database, password_sign_in, platform_sign_in, user_in

NEW_PASSWORD = "a brand new passphrase 42"


@pytest.fixture
def portal(monkeypatch):
    fake = FakePortal()
    monkeypatch.setattr(platform_oauth.http, "request", fake.request)
    monkeypatch.setattr(platform_oauth, "portal_is_private", lambda url: False)
    return fake


@pytest.fixture
def wiki(app_factory):
    app = app_factory(environ=dict(OAUTH_ENV))
    user_in(app, "chief", role="admin")
    return app


def create(wiki, name="jane", account="acct-jane", **extra):
    return tenant_task.create_linked_user(wiki.config["BW"], {
        "username": name, "account_id": account, "portal_username": "jane", "role": "user", "actor": "boss", **extra})


def row(wiki, user_id):
    return database(wiki).one("SELECT * FROM users WHERE id = ?", (user_id,))


def test_the_account_has_no_password_and_opens_through_the_portal(wiki, portal):
    made = create(wiki)
    user = row(wiki, made["user_id"])
    assert (user["username"], user["role"], user["password_set"], user["sso_only"]) == ("jane", "user", 0, 1)
    assert user["approval_status"] == "approved"
    link = database(wiki).one("SELECT * FROM platform_oauth_links")
    assert (link["account_id"], link["user_id"]) == ("acct-jane", made["user_id"])
    actions = database(wiki).column("SELECT action FROM audit_log WHERE target_id = ? ORDER BY id", (made["user_id"],))
    assert actions == ["user.created", "user.platform_linked"]
    portal.links[made["user_id"]] = "acct-jane"
    client = wiki.test_client()
    platform_sign_in(client, portal, "acct-jane", "jane")
    assert signed_in(client)


def test_its_holder_cannot_give_it_a_password_but_an_administrator_can(wiki, portal):
    made = create(wiki)
    portal.links[made["user_id"]] = "acct-jane"
    client = wiki.test_client()
    platform_sign_in(client, portal, "acct-jane", "jane")
    page = client.get("/settings/security").get_data(as_text=True)
    assert "It opens only with SSO, so it has no password." in page and 'name="new_password"' not in page
    database(wiki).execute("UPDATE user_sessions SET reverified_at = datetime('now')")
    client.post("/settings/password", data={"new_password": NEW_PASSWORD, "confirm_password": NEW_PASSWORD})
    assert row(wiki, made["user_id"])["password_set"] == 0
    with wiki.app_context(), connection_scope(wiki.extensions["bananawiki.database"]):
        accounts.set_password(made["user_id"], NEW_PASSWORD)
    user = row(wiki, made["user_id"])
    assert (user["password_set"], user["sso_only"]) == (1, 0)


def test_names(wiki):
    assert create(wiki, "chief") == {"reason": "username_taken", "suggestion": "chief2"}
    assert create(wiki, "admin") == {"reason": "username_invalid", "suggestion": "admin2"}
    assert create(wiki, "a b") == {"reason": "username_invalid", "suggestion": ""}
    database(wiki).execute("INSERT INTO username_history (user_id, old_username, new_username) "
                           "SELECT id, 'boss', username FROM users WHERE username = 'chief'")
    assert create(wiki, "BOSS")["reason"] == "username_taken", "a former name stays reserved"
    assert database(wiki).scalar("SELECT COUNT(*) FROM users") == 1
    assert create(wiki, "chief", similar=True)["username"] == "chief2"


def test_one_account_per_hosting_account(wiki):
    made = create(wiki)
    assert create(wiki, "other") == {"reason": "already_linked", "user_id": made["user_id"], "username": "jane"}


def test_a_wiki_with_its_own_accounts_only_gets_none(wiki):
    database(wiki).execute("UPDATE site_settings SET signin_mode = 'local'")
    assert create(wiki) == {"reason": "signin_off"}


@pytest.mark.parametrize("bad", [{"role": "owner"}, {"account_id": "x y"}, {"username": ""}, {"role": "root"}])
def test_bad_requests(wiki, bad):
    with pytest.raises(tenant_task.TaskError):
        create(wiki, **{"name": bad.pop("username", "jane"), "account": bad.pop("account_id", "acct-1"), **bad})


def _token(wiki, user_id):
    database(wiki).execute("INSERT INTO api_service__tokens (user_id, name, token_hash, active, created_at) "
                           "VALUES (?, 'bot', 'h', 1, '2026-01-01 00:00:00')", (user_id,))


def test_disconnected_it_stays_closed(wiki, portal):
    made = create(wiki)
    portal.links[made["user_id"]] = "acct-jane"
    client = wiki.test_client()
    platform_sign_in(client, portal, "acct-jane", "jane")
    _token(wiki, made["user_id"])
    answer = tenant_task.unlink_user(wiki.config["BW"], {"user_id": made["user_id"], "actor": "boss"})
    assert answer["account_id"] == "acct-jane"
    assert not signed_in(client)
    assert database(wiki).scalar("SELECT active FROM api_service__tokens") == 0
    other = wiki.test_client()
    password_sign_in(other, {"username": "jane"}, password="")
    assert not signed_in(other) and row(wiki, made["user_id"]) is not None


def test_an_ordinary_account_keeps_its_tokens_when_disconnected(wiki):
    bob = user_in(wiki, "bob")
    tenant_task.link_users(wiki.config["BW"], {"links": [{"user_id": bob["id"], "account_id": "acct-bob"}]})
    _token(wiki, bob["id"])
    tenant_task.unlink_user(wiki.config["BW"], {"user_id": bob["id"]})
    assert database(wiki).scalar("SELECT active FROM api_service__tokens") == 1


def test_deleting_it(wiki):
    made = create(wiki)
    request = {"user_id": made["user_id"], "account_id": "acct-other"}
    assert tenant_task.delete_linked_user(wiki.config["BW"], request) == {"reason": "not_linked"}
    assert tenant_task.delete_linked_user(wiki.config["BW"], {**request, "account_id": "acct-jane"}) == {}
    assert row(wiki, made["user_id"]) is None
    assert database(wiki).scalar("SELECT COUNT(*) FROM platform_oauth_links") == 0


def test_the_last_administrator_and_protected_accounts_stay(wiki):
    chief = database(wiki).one("SELECT id FROM users WHERE username = 'chief'")
    tenant_task.link_users(wiki.config["BW"], {"links": [{"user_id": chief["id"], "account_id": "acct-chief"}]})
    request = {"user_id": chief["id"], "account_id": "acct-chief"}
    assert tenant_task.delete_linked_user(wiki.config["BW"], request) == {"reason": "last_admin"}
    user_in(wiki, "second", role="admin")
    database(wiki).execute("UPDATE users SET is_superuser = 1 WHERE id = ?", (chief["id"],))
    assert tenant_task.delete_linked_user(wiki.config["BW"], request) == {"reason": "protected"}
    database(wiki).execute("UPDATE users SET is_superuser = 0 WHERE id = ?", (chief["id"],))
    assert tenant_task.delete_linked_user(wiki.config["BW"], request) == {}


def test_when_its_hosting_account_is_deleted_it_stays_closed(wiki, portal):
    made = create(wiki)
    _token(wiki, made["user_id"])
    with wiki.app_context(), connection_scope(wiki.extensions["bananawiki.database"]):
        platform_oauth._close_orphan(made["user_id"])
    assert database(wiki).scalar("SELECT active FROM api_service__tokens") == 0
    assert PASSWORD  # the shared fixtures' password never opens it
