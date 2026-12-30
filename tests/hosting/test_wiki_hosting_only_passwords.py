"""Passwords on a wiki that takes hosting accounts only (``bananawiki.wiki.features.auth.hosting_passwords``).

By default members then have no password: none can be set (in the settings, by an administrator, through the
API) and a connected account loses the one it had, at the switch or at its next sign-in. Administrators keep
theirs for the recovery page. When the wiki takes passwords again, those members are asked to set one at their
next sign-in: after signing in with E-PEEL when both ways are open, through ``/login/password`` when the wiki
signs in with its own accounts only. The option can be turned off.
"""

from __future__ import annotations

import pytest
from conftest import PASSWORD

from bananawiki.wiki import accounts
from bananawiki.wiki.db import connection_scope
from bananawiki.wiki.features.auth import hosting_passwords, platform_oauth
from tests.features.test_auth_oauth import OAUTH_ENV, FakePortal, _callback, _start
from tests.features.test_auth_two_step import signed_in
from tests.hosting.test_wiki_signin_modes import (
    audit_rows,
    database,
    link,
    password_sign_in,
    platform_sign_in,
    user_in,
)

NEW_PASSWORD = "a brand new passphrase 42"
CLOSED = "This wiki only takes E-PEEL sign-ins, so accounts have no password here."
REFUSED = "No account here is waiting for a password with that BananaWiki Hosting account."
SETUP = "/platform-oauth/password-callback"


@pytest.fixture
def portal(monkeypatch):
    fake = FakePortal()
    monkeypatch.setattr(platform_oauth.http, "request", fake.request)
    monkeypatch.setattr(platform_oauth, "portal_is_private", lambda url: False)
    return fake


@pytest.fixture
def build(app_factory):
    def make(stored: str = "both", *, remove: bool = True):
        wiki = app_factory(environ=dict(OAUTH_ENV))
        database(wiki).execute("UPDATE site_settings SET signin_mode = ?, platform_removes_passwords = ?",
                               (stored, 1 if remove else 0))
        return wiki

    return make


def switch(wiki, mode):
    database(wiki).execute("UPDATE site_settings SET signin_mode = ?", (mode,))


def row(wiki, user):
    return database(wiki).one("SELECT * FROM users WHERE id = ?", (user["id"],))


def member(wiki, portal, name="bob", account="acct-bob"):
    user = user_in(wiki, name)
    link(wiki, portal, user, account)
    return user


def removed(wiki, portal, name="bob", account="acct-bob"):
    """A connected member whose password a hosting-only wiki took away at its sign-in."""
    user = member(wiki, portal, name, account)
    client = wiki.test_client()
    platform_sign_in(client, portal, account, name)
    assert signed_in(client)
    assert (row(wiki, user)["password_set"], row(wiki, user)["password_prompt"]) == (0, 1)
    return user


# Hosting accounts only


def test_the_option_is_on_by_default_and_administrators_see_it(app_factory, portal):
    wiki = app_factory(environ=dict(OAUTH_ENV))
    assert database(wiki).scalar("SELECT platform_removes_passwords FROM site_settings") == 1
    chief = user_in(wiki, "chief", role="admin")
    client = wiki.test_client()
    password_sign_in(client, chief)
    page = client.get("/admin/settings?section=security").get_data(as_text=True)
    assert 'name="platform_removes_passwords" value="1" checked' in page
    assert "No passwords while only hosting accounts sign in" in page
    assert "Administrators keep theirs, to sign in when the portal cannot be reached." in page
    unconfigured = app_factory()
    boss = user_in(unconfigured, "boss", role="admin")
    client = unconfigured.test_client()
    password_sign_in(client, boss)
    assert "platform_removes_passwords" not in client.get("/admin/settings?section=security").get_data(as_text=True)


def test_a_connected_member_loses_its_password_at_its_next_sign_in(build, portal):
    wiki = build("platform")
    bob = member(wiki, portal)
    before = row(wiki, bob)["password"]
    client = wiki.test_client()
    platform_sign_in(client, portal, "acct-bob", "bob")
    assert signed_in(client)
    after = row(wiki, bob)
    assert (after["password_set"], after["password_prompt"]) == (0, 1) and after["password"] != before
    [entry] = audit_rows(wiki, "user.password_removed")
    assert entry["target_id"] == bob["id"] and entry["actor_id"] is None
    # Gone for good: the old password opens nothing once the wiki takes passwords again.
    switch(wiki, "local")
    assert password_sign_in(wiki.test_client(), bob).status_code == 401
    # A second sign-in changes nothing more.
    switch(wiki, "platform")
    platform_sign_in(wiki.test_client(), portal, "acct-bob", "bob")
    assert len(audit_rows(wiki, "user.password_removed")) == 1


def test_a_member_cannot_set_a_password(build, portal):
    wiki = build("platform")
    bob = member(wiki, portal)
    client = wiki.test_client()
    platform_sign_in(client, portal, "acct-bob", "bob")
    page = client.get("/settings/security").get_data(as_text=True)
    assert CLOSED in page and 'action="/settings/password"' not in page
    assert "Set a password to sign in with your username too" not in page
    refused = client.post("/settings/password", data={"new_password": NEW_PASSWORD, "confirm_password": NEW_PASSWORD,
                                                      "return_to": "security"}, follow_redirects=True)
    assert CLOSED in refused.get_data(as_text=True)
    assert row(wiki, bob)["password_set"] == 0
    with wiki.test_request_context(), connection_scope():
        assert hosting_passwords.refusal(accounts.by_id(bob["id"])) == "auth.password.closed"
        with pytest.raises(accounts.AccountError) as caught:
            from bananawiki.wiki.features.admin import service as admin_service

            chief = accounts.create("chief", PASSWORD, role="admin", emit_event=False)
            admin_service.reset_password(chief, accounts.by_id(bob["id"]), NEW_PASSWORD, require_change=False,
                                         keep_original=False)
        assert caught.value.key == "auth.password.closed"
    assert row(wiki, bob)["password_set"] == 0


def test_switching_to_hosting_accounts_only_removes_connected_passwords_at_once(build, portal):
    from tests.features.api_support import call, enable_api, issue

    wiki = build("both")
    chief = user_in(wiki, "chief", role="admin")
    link(wiki, portal, chief, "acct-chief")
    bob, carol = member(wiki, portal), user_in(wiki, "carol")
    enable_api(wiki, database(wiki))
    database(wiki).execute("UPDATE users SET api_access_enabled = 1 WHERE id = ?", (bob["id"],))
    token = issue(wiki, bob)
    client = wiki.test_client()
    password_sign_in(client, chief)
    saved = client.post("/admin/settings?section=security", data={"section": "security", "signin_mode": "platform",
                                                                  "platform_removes_passwords": "1"})
    assert saved.status_code == 302
    assert row(wiki, bob)["password_set"] == 0 and row(wiki, bob)["password_prompt"] == 1
    assert row(wiki, carol)["password_set"] == 1, "not connected yet: connecting asks for the password once"
    assert row(wiki, chief)["password_set"] == 1, "administrators keep theirs for the recovery page"
    assert [entry["target_id"] for entry in audit_rows(wiki, "user.password_removed")] == [bob["id"]]
    # What was issued under the password carries over: the member's API token still works.
    assert call(wiki.test_client(), "GET", "/pages", token).status_code == 200


def test_an_account_that_connects_with_its_password_loses_it_then(build, portal):
    wiki = build("platform")
    carol = user_in(wiki, "carol")
    client = wiki.test_client()
    platform_sign_in(client, portal, "acct-carol", "carolina")
    connected = client.post("/platform-oauth/merge", data={"username": "carol", "password": PASSWORD})
    assert connected.status_code == 302 and signed_in(client)
    assert row(wiki, carol)["password_set"] == 0 and row(wiki, carol)["password_prompt"] == 1


def test_administrators_keep_their_password_and_may_change_it(build, portal):
    wiki = build("platform")
    chief = user_in(wiki, "chief", role="admin")
    link(wiki, portal, chief, "acct-chief")
    client = wiki.test_client()
    platform_sign_in(client, portal, "acct-chief", "chief")
    assert row(wiki, chief)["password_set"] == 1 and audit_rows(wiki, "user.password_removed") == []
    page = client.get("/settings/security").get_data(as_text=True)
    assert 'action="/settings/password"' in page and CLOSED not in page
    recovery = wiki.test_client()
    assert password_sign_in(recovery, chief, path="/login/recovery").status_code == 302
    changed = recovery.post("/settings/password", data={"current_password": PASSWORD, "new_password": NEW_PASSWORD,
                                                        "confirm_password": NEW_PASSWORD, "return_to": "security"})
    assert changed.status_code == 302
    assert password_sign_in(wiki.test_client(), chief, NEW_PASSWORD, path="/login/recovery").status_code == 302


def test_with_the_option_off_passwords_stay_as_before(build, portal):
    wiki = build("platform", remove=False)
    bob = member(wiki, portal)
    client = wiki.test_client()
    platform_sign_in(client, portal, "acct-bob", "bob")
    assert row(wiki, bob)["password_set"] == 1 and row(wiki, bob)["password_prompt"] == 0
    page = client.get("/settings/security").get_data(as_text=True)
    assert 'action="/settings/password"' in page and CLOSED not in page
    # Turning it on in a wiki that already takes hosting accounts only removes them at once.
    chief = user_in(wiki, "chief", role="admin")
    admin = wiki.test_client()
    password_sign_in(admin, chief, path="/login/recovery")
    admin.post("/admin/settings?section=security", data={"section": "security", "signin_mode": "platform",
                                                         "platform_removes_passwords": "1"})
    assert row(wiki, bob)["password_set"] == 0


# Passwords are taken again


def test_with_both_ways_open_the_member_is_asked_once_after_signing_in(build, portal):
    wiki = build("platform")
    bob = removed(wiki, portal)
    switch(wiki, "both")
    client = wiki.test_client()
    response = platform_sign_in(client, portal, "acct-bob", "bob")
    assert response.headers["Location"].split("#")[0].endswith("/settings/security")
    page = client.get("/settings/security").get_data(as_text=True)
    assert "This wiki takes passwords again. Set one below to sign in with your username too." in page
    assert 'action="/settings/password"' in page
    assert row(wiki, bob)["password_prompt"] == 0
    again = platform_sign_in(wiki.test_client(), portal, "acct-bob", "bob")
    assert not again.headers["Location"].split("#")[0].endswith("/settings/security"), "asked once"


def test_an_account_made_by_a_first_sign_in_is_not_asked(build, portal):
    wiki = build("both")
    database(wiki).execute("UPDATE site_settings SET open_signup = 1")
    client = wiki.test_client()
    platform_sign_in(client, portal, "acct-new", "newbie")
    client.post("/platform-oauth/signup", data={"username": "newbie"})
    newbie = database(wiki).one("SELECT * FROM users WHERE username = 'newbie'")
    assert (newbie["password_set"], newbie["password_prompt"]) == (0, 0)
    again = platform_sign_in(wiki.test_client(), portal, "acct-new", "newbie")
    assert not again.headers["Location"].split("#")[0].endswith("/settings/security")


def test_with_wiki_accounts_only_the_member_sets_a_password_through_the_portal(build, portal):
    wiki = build("platform")
    bob = removed(wiki, portal)
    switch(wiki, "local")
    client = wiki.test_client()
    page = client.get("/login").get_data(as_text=True)
    assert 'href="/login/password"' in page and "Set one with E-PEEL" in page
    assert "/platform-oauth/login" not in page, "the portal's sign-in itself stays closed"
    portal.profile = {"sub": "acct-bob", "username": "bob"}
    query = _start(client, "/login/password")
    assert query["redirect_uri"][0].endswith(SETUP) and "code_challenge" in query
    proven = _callback(client, query, SETUP)
    assert proven.headers["Location"].endswith("/login/password/new")
    assert not signed_in(client), "nobody is signed in by this page"
    form = client.get("/login/password/new").get_data(as_text=True)
    assert "You are bob." in form and 'name="new_password"' in form
    differ = client.post("/login/password/new", data={"new_password": NEW_PASSWORD, "confirm_password": "other"})
    assert differ.status_code == 400 and row(wiki, bob)["password_set"] == 0
    weak = client.post("/login/password/new", data={"new_password": "short", "confirm_password": "short"})
    assert weak.status_code == 400 and row(wiki, bob)["password_set"] == 0
    done = client.post("/login/password/new", data={"new_password": NEW_PASSWORD, "confirm_password": NEW_PASSWORD})
    assert done.headers["Location"].endswith("/login") and not signed_in(client)
    after = client.get("/login").get_data(as_text=True)
    assert "Password set. Sign in with it." in after
    assert 'href="/login/password"' not in after, "nobody waits any more"
    assert (row(wiki, bob)["password_set"], row(wiki, bob)["password_prompt"]) == (1, 0)
    [entry] = audit_rows(wiki, "user.password_set_up")
    assert entry["target_id"] == bob["id"] == entry["actor_id"]
    assert password_sign_in(client, bob, NEW_PASSWORD).status_code == 302 and signed_in(client)
    # The proof was used: the form does not open again.
    assert wiki.test_client().get("/login/password/new").headers["Location"].endswith("/login")
    assert client.get("/login/password", follow_redirects=False).status_code == 302


def test_the_set_up_refuses_everyone_else_in_the_same_words(build, portal):
    wiki = build("platform")
    removed(wiki, portal)
    carol = member(wiki, portal, "carol", "acct-carol")  # connected, but never signed in: it has its password
    switch(wiki, "local")
    for sub, name in (("acct-nobody", "nobody"), ("acct-carol", "carol")):
        client = wiki.test_client()
        portal.profile = {"sub": sub, "username": name}
        refused = _callback(client, _start(client, "/login/password"), SETUP)
        assert refused.headers["Location"].endswith("/login"), sub
        assert REFUSED in client.get("/login").get_data(as_text=True), sub
        assert client.get("/login/password/new").headers["Location"].endswith("/login"), sub
    assert row(wiki, carol)["password_set"] == 1
    # A state of another flow, or none, opens nothing.
    client = wiki.test_client()
    login_state = {"state": ["not-a-state"]}
    assert _callback(client, login_state, SETUP).headers["Location"].endswith("/login")
    posted = client.post("/login/password/new", data={"new_password": NEW_PASSWORD, "confirm_password": NEW_PASSWORD})
    assert posted.headers["Location"].endswith("/login")
    # A link the portal no longer confirms opens nothing either.
    portal.links.clear()
    portal.profile = {"sub": "acct-bob", "username": "bob"}
    client = wiki.test_client()
    assert _callback(client, _start(client, "/login/password"), SETUP).headers["Location"].endswith("/login")
    assert REFUSED in client.get("/login").get_data(as_text=True)


@pytest.mark.parametrize("mode", ["both", "platform"])
def test_the_set_up_exists_only_with_wiki_accounts_only(build, portal, mode):
    wiki = build("platform")
    removed(wiki, portal)
    switch(wiki, mode)
    client = wiki.test_client()
    assert 'href="/login/password"' not in client.get("/login").get_data(as_text=True)
    assert client.get("/login/password").headers["Location"].endswith("/login")
    assert client.get(f"{SETUP}?code=abc&state=x").status_code == 404
    assert client.get("/login/password/new").headers["Location"].endswith("/login")


def test_the_link_shows_only_while_accounts_wait(build, portal):
    wiki = build("local")
    member(wiki, portal)  # connected, with its password
    client = wiki.test_client()
    assert 'href="/login/password"' not in client.get("/login").get_data(as_text=True)
    assert client.get("/login/password").headers["Location"].endswith("/login")
    unconfigured_free = wiki.test_client().get("/login/password/new")
    assert unconfigured_free.headers["Location"].endswith("/login")
