"""One sign-in and one sign-out for the suite: "Keep me signed in" travels from the portal to the wikis and
apps signed in through it, and signing out of the portal, a wiki or an app signs the account out of all."""

from __future__ import annotations

import base64

from .hosting_support import PASSWORD
from .test_hosting_oauth_apps import _allow, _token


def _basic(app):
    return {"Authorization": "Basic " + base64.b64encode(f"{app['client_id']}:{app['secret']}".encode()).decode()}


def _sign_in(web, app, account, *, keep=False):
    data = {"username": account["username"], "password": PASSWORD}
    if keep:
        data["keep_signed_in"] = "1"
    assert web.post("/login", data=data).status_code == 302
    response = _token(web, app, _allow(web, app)["code"][0])
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()


def _live_sessions(query, account):
    return query("SELECT keep_signed_in FROM hosting_account_sessions WHERE account_id = ? AND revoked_at IS NULL",
                 (account["id"],))


def test_keep_me_signed_in_is_remembered_and_passed_to_apps(portal, make_app, make_account, query):
    owner = make_account(admin=True)
    app = make_app(owner)
    kept, brief = portal.test_client(), portal.test_client()
    token = _sign_in(kept, app, owner, keep=True)
    assert token["keep_signed_in"] is True
    assert _sign_in(brief, app, owner)["keep_signed_in"] is False
    assert sorted(row["keep_signed_in"] for row in _live_sessions(query, owner)) == [0, 1]
    info = portal.test_client().get("/oauth/userinfo", headers={"Authorization": f"Bearer {token['access_token']}"})
    assert info.get_json()["keep_signed_in"] is True


def test_the_portal_session_cookie_ends_with_the_browser_unless_kept(portal, make_account):
    account = make_account()
    brief, kept = portal.test_client(), portal.test_client()
    short = brief.post("/login", data={"username": account["username"], "password": PASSWORD})
    long = kept.post("/login", data={"username": account["username"], "password": PASSWORD, "keep_signed_in": "1"})
    cookie = [header for header in short.headers.getlist("Set-Cookie") if "Expires=" not in header and "session" in header]
    assert cookie, "a session cookie without an expiry"
    assert any("Expires=" in header for header in long.headers.getlist("Set-Cookie") if "session" in header)


def test_signing_out_of_the_portal_signs_the_account_out_of_its_apps(portal, make_app, make_account, query):
    owner = make_account(admin=True)
    app = make_app(owner)
    web = portal.test_client()
    _sign_in(web, app, owner)
    assert web.post("/logout").status_code == 302
    events = portal.test_client().get("/oauth/signouts?after=0", headers=_basic(app)).get_json()
    assert [(event["account_id"], event["reason"], event["wiki_user_id"]) for event in events["events"]] == [
        (owner["id"], "signed_out", "")]
    assert events["latest"] == events["events"][0]["id"]
    assert _live_sessions(query, owner) == []


def test_an_app_signs_the_account_out_of_the_portal_and_every_other_app(portal, make_app, make_account, query):
    owner = make_account(admin=True)
    chat, git = make_app(owner, "BananaChat"), make_app(owner, "BananaGit")
    laptop, phone = portal.test_client(), portal.test_client()
    _sign_in(laptop, chat, owner)
    _sign_in(phone, git, owner, keep=True)
    response = portal.test_client().post("/oauth/signout", headers=_basic(chat), data={"account_id": owner["id"]})
    assert response.status_code == 200 and response.get_json() == {"ok": True}
    assert _live_sessions(query, owner) == [], "every portal session ends"
    for app in (chat, git):
        events = portal.test_client().get("/oauth/signouts?after=0", headers=_basic(app)).get_json()["events"]
        assert [event["account_id"] for event in events] == [owner["id"]]
    assert query("SELECT COUNT(*) AS n FROM hosting_oauth_access_tokens WHERE account_id = ?",
                 (owner["id"],), one=True)["n"] == 0


def test_an_app_cannot_sign_out_an_account_that_never_used_it(portal, make_app, make_account, query):
    owner, stranger = make_account(admin=True), make_account()
    app = make_app(owner)
    web = portal.test_client()
    assert web.post("/login", data={"username": stranger["username"], "password": PASSWORD}).status_code == 302
    response = portal.test_client().post("/oauth/signout", headers=_basic(app), data={"account_id": stranger["id"]})
    assert response.status_code == 200 and response.get_json() == {"ok": True}, "the same answer either way"
    assert len(_live_sessions(query, stranger)) == 1


def test_back_channel_sign_out_needs_client_credentials(portal, make_app, make_account):
    owner = make_account(admin=True)
    make_app(owner)
    assert portal.test_client().post("/oauth/signout", data={"account_id": owner["id"]}).status_code == 401
