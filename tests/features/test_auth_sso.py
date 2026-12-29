"""Sign-in with the hosting portal, and the SSRF-safe HTTP client it uses."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from urllib.parse import parse_qs, urlsplit

import pytest
from conftest import PASSWORD

from bananawiki.core import http, web
from bananawiki.wiki.features.auth import platform_sso

PORTAL = "https://portal.example"
SSO_ENV = {
    "BW_PLATFORM_SSO_ENABLED": "1",
    "BW_PLATFORM_SSO_CLIENT_ID": "bw_client",
    "BW_PLATFORM_SSO_CLIENT_SECRET": "s3cret",
    "BW_PLATFORM_SSO_PORTAL_BASE": PORTAL,
    "BW_PLATFORM_SSO_AUTHORIZE_URL": f"{PORTAL}/sso/authorize",
    "BW_PLATFORM_SSO_TOKEN_URL": f"{PORTAL}/sso/token",
    "BW_PLATFORM_SSO_USERINFO_URL": f"{PORTAL}/sso/userinfo",
    "BW_PLATFORM_SSO_LINK_URL": f"{PORTAL}/sso/link",
    "BW_PLATFORM_SSO_UNLINK_URL": f"{PORTAL}/sso/unlink",
    "BW_PLATFORM_SSO_LINK_STATUS_URL": f"{PORTAL}/sso/link-status",
    "BW_PLATFORM_INSTANCE_ID": "inst-1",
}


def _answer(status, body):
    return http.HttpResponse(status=status, body=body)


class FakePortal:
    """Stands in for the hosting portal's SSO endpoints."""

    def __init__(self):
        self.profile = {"sub": "acct-1", "username": "portaluser"}
        self.links: dict[str, str] = {}  # wiki user id -> account id
        self.calls: list[tuple[str, str, dict]] = []
        self.token_down = False

    def request(self, method, url, *, headers=None, body=None, **kwargs):
        kwargs = {"headers": headers or {}}
        if body and (headers or {}).get("Content-Type") == "application/json":
            kwargs["json_body"] = json.loads(body)
        elif body:
            kwargs["form"] = {key: values[0] for key, values in parse_qs(body.decode()).items()}
        self.calls.append((method, url, kwargs))
        path = urlsplit(url).path
        if path == "/sso/token":
            if self.token_down:
                return _answer(500, b"{}")
            return _answer(200, b'{"access_token": "tok-123", "token_type": "Bearer"}')
        if path == "/sso/userinfo":
            return _answer(200, json.dumps(self.profile).encode())
        if path == "/sso/link-status":
            query = parse_qs(urlsplit(url).query)
            if "account_id" in query:  # which wiki user a portal account is linked to
                linked = [user for user, account in self.links.items() if account == query["account_id"][0]]
                status = {"linked": True, "hosting_account_id": query["account_id"][0],
                          "wiki_user_id": linked[0]} if linked else {"linked": False}
                return _answer(200, json.dumps(status).encode())
            user_id = query["wiki_user_id"][0]
            if user_id in self.links:
                return _answer(200, f'{{"linked": true, "hosting_account_id": "{self.links[user_id]}"}}'.encode())
            return _answer(200, b'{"linked": false}')
        if path == "/sso/link":
            body = kwargs["json_body"]
            self.links[body["wiki_user_id"]] = body["account_id"]
            return _answer(200, b'{"ok": true}')
        if path == "/sso/signout":
            return _answer(200, b'{"ok": true}')
        if path == "/sso/unlink":
            body = kwargs["json_body"]
            self.links = {k: v for k, v in self.links.items() if v != body["account_id"]}
            return _answer(200, b'{"ok": true}')
        return _answer(404, b"{}")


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


def _start(client, path="/platform-sso/login"):
    response = client.get(path)
    assert response.status_code == 302
    query = parse_qs(urlsplit(response.headers["Location"]).query)
    return query


def _callback(client, query, path="/platform-sso/callback"):
    return client.get(f"{path}?code=abc&state={query['state'][0]}")


def test_routes_404_when_not_configured(client):
    assert client.get("/platform-sso/login").status_code == 404
    assert client.get("/platform-sso/callback?code=x&state=y").status_code == 404
    assert b"platform-sso" not in client.get("/login").data


def test_login_page_shows_portal_button(sso_client):
    page = sso_client.get("/login").get_data(as_text=True)
    assert "/platform-sso/login" in page
    # Signing in through the portal is called E-PEEL, as on BananaChat's and BananaGit's buttons, with what the
    # name stands for underneath (in English in every language). The portal itself keeps its name.
    assert "Sign in with E-PEEL" in page and "Sign in with BananaWiki Hosting" not in page
    assert '<p class="auth-platform__long small muted" lang="en">Electronic Pass for Entry, Enrolment and Login</p>' in page
    german = sso_client.get("/login?lang=de").get_data(as_text=True)
    assert "Mit E-PEEL anmelden" in german and "Electronic Pass for Entry, Enrolment and Login" in german


def test_the_portal_button_takes_the_portals_own_name(app_factory):
    client = app_factory(environ={**SSO_ENV, "BW_PLATFORM_SERVICE_NAME": " Officina\x07 Accounts "}).test_client()
    page = client.get("/login").get_data(as_text=True)
    assert "Sign in with Officina Accounts" in page and "BananaWiki Hosting" not in page
    # E-PEEL is the default only: a renamed portal's sign-in takes the portal's name and has no long name.
    assert "E-PEEL" not in page and "Electronic Pass" not in page and "auth-platform__long" not in page


def test_the_portal_name_is_bounded_and_falls_back(tmp_path):
    from bananawiki.wiki.config import PLATFORM_SERVICE_NAME_MAX_LENGTH, load_config

    base = {"BW_INSTANCE_DIR": str(tmp_path), "BW_SECRET_KEY": "x" * 40}
    assert load_config(base).platform_service_name == "BananaWiki Hosting"
    assert load_config({**base, "BW_PLATFORM_SERVICE_NAME": "  "}).platform_service_name == "BananaWiki Hosting"
    long_name = load_config({**base, "BW_PLATFORM_SERVICE_NAME": "N" * 200}).platform_service_name
    assert long_name == "N" * PLATFORM_SERVICE_NAME_MAX_LENGTH


def test_authorize_redirect_uses_state_and_pkce(sso_client, portal):
    query = _start(sso_client)
    assert query["client_id"] == ["bw_client"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"][0].endswith("/platform-sso/callback")
    _callback(sso_client, query)
    token_call = next(call for call in portal.calls if call[1].endswith("/sso/token"))
    verifier = token_call[2]["form"]["code_verifier"]
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert digest == query["code_challenge"][0]


def test_callback_rejects_unknown_or_reused_state(sso_client, portal):
    response = sso_client.get("/platform-sso/callback?code=abc&state=forged")
    assert response.headers["Location"].endswith("/login")
    assert not any(call[1].endswith("/sso/token") for call in portal.calls)


def test_closed_signup_needs_an_invite(sso_client, sso_db, portal, make_user):
    admin = make_user("chief", role="admin")
    response = _callback(sso_client, _start(sso_client))
    assert response.headers["Location"].endswith("/platform-sso/connect")
    page = sso_client.get("/platform-sso/connect").get_data(as_text=True)
    assert 'name="invite_code"' in page and 'value="portaluser"' in page
    assert sso_db.scalar("SELECT COUNT(*) FROM users WHERE username = 'portaluser'") == 0
    response = sso_client.post("/platform-sso/signup", data={"username": "portaluser", "invite_code": "NOPE"})
    assert response.status_code == 400
    sso_db.insert("invite_codes", {"code": "ABCD-1234", "created_by": admin["id"], "max_uses": 1})
    response = sso_client.post("/platform-sso/signup", data={"username": "portaluser", "invite_code": "abcd1234"})
    assert response.status_code == 302
    user = sso_db.one("SELECT * FROM users WHERE username = 'portaluser'")
    assert user["role"] == "user"
    assert sso_db.scalar("SELECT account_id FROM platform_oauth_links WHERE user_id = ?", (user["id"],)) == "acct-1"
    assert portal.links[user["id"]] == "acct-1"


def test_open_signup_provisions_and_respects_approval(sso_client, sso_db, portal):
    sso_db.execute("UPDATE site_settings SET open_signup = 1, approval_required = 1")
    response = _callback(sso_client, _start(sso_client))
    assert response.headers["Location"].endswith("/platform-sso/connect"), "the first sign-in asks once"
    assert sso_db.scalar("SELECT COUNT(*) FROM users WHERE username = 'portaluser'") == 0
    response = sso_client.post("/platform-sso/signup", data={"username": "portaluser"})
    assert response.headers["Location"].endswith("/account-status")
    assert sso_db.scalar("SELECT approval_status FROM users WHERE username = 'portaluser'") == "pending"
    assert sso_client.get("/_probe/private").headers["Location"].endswith("/account-status")


def test_invalid_portal_username_must_be_changed(sso_client, sso_db, portal):
    sso_db.execute("UPDATE site_settings SET open_signup = 1")
    portal.profile = {"sub": "acct-9", "username": "admin"}  # reserved here
    response = _callback(sso_client, _start(sso_client))
    assert response.headers["Location"].endswith("/platform-sso/connect")
    page = sso_client.get("/platform-sso/connect").get_data(as_text=True)
    assert 'value="admin2"' in page, "a free name is suggested"
    response = sso_client.post("/platform-sso/signup", data={"username": "admin"})
    assert response.status_code == 400
    response = sso_client.post("/platform-sso/signup", data={"username": "portal_admin"})
    assert response.status_code == 302
    assert sso_db.scalar("SELECT COUNT(*) FROM users WHERE username = 'portal_admin'") == 1


def test_linked_account_signs_in_by_stable_id(sso_client, sso_db, portal, make_user):
    user = make_user("renamed_locally")
    sso_db.execute("INSERT INTO platform_oauth_links (account_id, user_id, linked_at) VALUES ('acct-1', ?, "
                     "'2026-01-01 00:00:00')", (user["id"],))
    portal.links[user["id"]] = "acct-1"  # made by link(), which tells the portal too
    response = _callback(sso_client, _start(sso_client))
    assert response.status_code == 302
    assert sso_client.get("/_probe/private").data == b"private"
    session_row = sso_db.one("SELECT auth_method FROM user_sessions WHERE user_id = ?", (user["id"],))
    assert session_row["auth_method"] == "platform_oauth"


def _linked(sso_db, portal, user):
    sso_db.execute("INSERT INTO platform_oauth_links (account_id, user_id, linked_at) VALUES ('acct-1', ?, "
                     "'2026-01-01 00:00:00')", (user["id"],))
    portal.links[user["id"]] = "acct-1"


@pytest.mark.parametrize("keep", [True, False])
def test_the_portals_keep_me_signed_in_decides_the_wiki_session(sso_client, sso_db, portal, make_user, keep):
    user = make_user(f"kept{int(keep)}")
    _linked(sso_db, portal, user)
    portal.profile = {**portal.profile, "keep_signed_in": keep}
    response = _callback(sso_client, _start(sso_client))
    row = sso_db.one("SELECT remember_me FROM user_sessions WHERE user_id = ?", (user["id"],))
    assert bool(row["remember_me"]) is keep
    cookie = next(header for header in response.headers.getlist("Set-Cookie")
                  if "session" in header.split("=", 1)[0] and "device" not in header.split("=", 1)[0])
    assert ("Expires=" in cookie) is keep


def test_signing_out_of_the_wiki_signs_the_portal_account_out_everywhere(sso_client, sso_db, portal, make_user):
    user = make_user("leaving")
    _linked(sso_db, portal, user)
    _callback(sso_client, _start(sso_client))
    assert sso_client.post("/logout").status_code == 302
    signouts = [call for call in portal.calls if urlsplit(call[1]).path == "/sso/signout"]
    assert [call[2]["form"] for call in signouts] == [{"account_id": "acct-1"}]
    assert "Authorization" in signouts[0][2]["headers"], "with the wiki's client credentials"


def test_a_failing_portal_does_not_stop_signing_out(sso_client, sso_db, portal, make_user, monkeypatch):
    user = make_user("leaving2")
    _linked(sso_db, portal, user)
    _callback(sso_client, _start(sso_client))

    def down(*args, **kwargs):
        raise http.HttpError("unreachable")

    monkeypatch.setattr(platform_sso.http, "request", down)
    assert sso_client.post("/logout").status_code == 302
    assert sso_client.get("/_probe/private").status_code != 200


def test_access_token_is_never_stored(sso_client, sso_db, portal, make_user):
    user = make_user("tokencheck")
    sso_db.execute("INSERT INTO platform_oauth_links (account_id, user_id, linked_at) VALUES ('acct-1', ?, "
                     "'2026-01-01 00:00:00')", (user["id"],))
    _callback(sso_client, _start(sso_client))
    with sso_client.session_transaction() as cookie:
        assert "tok-123" not in repr(dict(cookie))


def test_merge_requires_local_password(sso_client, sso_db, portal, make_user):
    local = make_user("portaluser")
    response = _callback(sso_client, _start(sso_client))
    assert response.headers["Location"].endswith("/platform-sso/connect")
    response = sso_client.post("/platform-sso/merge", data={"password": "wrong password"})
    assert response.status_code == 401
    assert sso_db.scalar("SELECT COUNT(*) FROM platform_oauth_links") == 0
    response = sso_client.post("/platform-sso/merge", data={"password": PASSWORD})
    assert response.status_code == 302
    assert sso_db.scalar("SELECT user_id FROM platform_oauth_links WHERE account_id = 'acct-1'") == local["id"]


def _https_callback(client):
    """Portal sign-in over HTTPS up to the callback; returns the callback response."""
    started = client.get("/platform-sso/login", base_url="https://localhost")
    state = parse_qs(urlsplit(started.headers["Location"]).query)["state"][0]
    return client.get(f"/platform-sso/callback?code=abc&state={state}", base_url="https://localhost")


def test_merge_over_https_keeps_its_state_in_the_prefixed_cookie(sso_client, sso_db, portal, make_user):
    local = make_user("portaluser")
    response = _https_callback(sso_client)
    assert response.headers["Location"].endswith("/platform-sso/connect")
    assert any(header.startswith("__Host-bw_session=") for header in response.headers.getlist("Set-Cookie"))
    response = sso_client.post("/platform-sso/merge", data={"password": PASSWORD}, base_url="https://localhost")
    assert response.status_code == 302
    assert sso_db.scalar("SELECT user_id FROM platform_oauth_links WHERE account_id = 'acct-1'") == local["id"]
    assert sso_client.get("/_probe/private", base_url="https://localhost").data == b"private"


def test_a_planted_merge_flow_is_ignored_over_https(sso_app, sso_client, sso_db, portal, make_user):
    # Another wiki on the same base domain plants the merge state of its admin's portal account
    # (named like a local account here) for /platform-sso/merge, hoping its owner types the password.
    make_user("portaluser")
    _https_callback(sso_client)
    planted = sso_client.get_cookie("__Host-bw_session") or sso_client.get_cookie("bw_session")
    victim = sso_app.test_client()
    victim.set_cookie("bw_session", planted.value, path="/platform-sso/merge")
    response = victim.post("/platform-sso/merge", data={"password": PASSWORD}, base_url="https://localhost")
    assert response.headers["Location"].endswith("/login")
    assert sso_db.scalar("SELECT COUNT(*) FROM platform_oauth_links") == 0


def test_merge_without_pending_flow_is_refused(sso_client, portal):
    assert sso_client.post("/platform-sso/merge", data={"password": PASSWORD}).headers["Location"].endswith(
        "/login")


def test_1x_portal_link_is_adopted(sso_client, sso_db, portal, make_user):
    local = make_user("portaluser")
    portal.links[local["id"]] = "acct-1"
    response = _callback(sso_client, _start(sso_client))
    assert response.status_code == 302 and "/merge" not in response.headers["Location"]
    assert sso_db.scalar("SELECT user_id FROM platform_oauth_links WHERE account_id = 'acct-1'") == local["id"]


def test_username_linked_to_other_portal_account_is_not_taken_over(sso_client, sso_db, portal, make_user):
    local = make_user("portaluser")
    portal.links[local["id"]] = "acct-other"
    response = _callback(sso_client, _start(sso_client))
    assert response.headers["Location"].endswith("/platform-sso/connect")
    assert sso_db.scalar("SELECT COUNT(*) FROM user_sessions") == 0
    assert sso_db.scalar("SELECT COUNT(*) FROM platform_oauth_links") == 0
    sso_db.execute("UPDATE site_settings SET open_signup = 1")
    page = sso_client.get("/platform-sso/connect").get_data(as_text=True)
    assert 'value="portaluser2"' in page, "the name is taken: another one is suggested"


def test_portal_failure_is_reported_without_details(sso_client, portal):
    portal.token_down = True
    response = _callback(sso_client, _start(sso_client))
    assert response.headers["Location"].endswith("/login")
    page = sso_client.get("/login")
    # The theme's colours are in the page's <style> (#8a6500 has "500" in it) and the easter eggs' settings in
    # a <script> (a delay of 2500): the message is what counts.
    body = re.sub(rb"<(style|script)\b.*?</\1>", b"", page.data, flags=re.DOTALL)
    assert b"500" not in body


def test_link_and_unlink_from_settings(sso_app, sso_client, sso_db, portal, make_user, login):
    user = make_user("bob")
    login(sso_client, user)
    # The old page of its own leads to Settings → Security → Sign-in methods.
    assert sso_client.get("/settings/link-platform-account").headers["Location"].endswith(
        "/settings/security#sign-in-methods")
    page = sso_client.get("/settings/security").get_data(as_text=True)
    assert "Sign-in methods" in page and 'action="/settings/link-platform-account"' in page
    response = sso_client.post("/settings/link-platform-account", data={"password": "wrong password"})
    assert "/settings/security" in response.headers["Location"]
    assert not any(call[1].endswith("/sso/token") for call in portal.calls)
    response = sso_client.post("/settings/link-platform-account", data={"password": PASSWORD})
    query = parse_qs(urlsplit(response.headers["Location"]).query)
    assert query["redirect_uri"][0].endswith("/platform-sso/link-callback")
    _callback(sso_client, query, "/platform-sso/link-callback")
    assert sso_db.scalar("SELECT user_id FROM platform_oauth_links WHERE account_id = 'acct-1'") == user["id"]
    assert "Connected" in sso_client.get("/settings/security").get_data(as_text=True)
    sso_client.post("/settings/unlink-platform-account", data={"password": "wrong password"})
    assert sso_db.scalar("SELECT COUNT(*) FROM platform_oauth_links") == 1
    sso_client.post("/settings/unlink-platform-account", data={"password": PASSWORD})
    assert sso_db.scalar("SELECT COUNT(*) FROM platform_oauth_links") == 0
    assert user["id"] not in portal.links


def _form_action(response):
    """The sources of the response's CSP ``form-action`` directive."""
    for directive in response.headers["Content-Security-Policy"].split(";"):
        name, _, sources = directive.strip().partition(" ")
        if name == "form-action":
            return sources
    return None


def test_link_page_lets_its_form_redirect_to_the_portal_only(sso_client, portal, make_user, login):
    # Chromium checks the redirect that answers the Connect form against this page's form-action.
    login(sso_client, make_user("bob"))
    page = sso_client.get("/settings/security")
    assert page.status_code == 200 and _form_action(page) == f"'self' {PORTAL}"
    assert _form_action(sso_client.get("/settings/profile")) == "'self'"
    assert _form_action(sso_client.get("/login")) == "'self'"
    response = sso_client.post("/settings/link-platform-account", data={"password": PASSWORD})
    _callback(sso_client, parse_qs(urlsplit(response.headers["Location"]).query), "/platform-sso/link-callback")
    linked = sso_client.get("/settings/security")
    # Connected: Disconnect, and "Confirm with E-PEEL" (which redirects to the portal) on its forms.
    assert b"/settings/unlink-platform-account" in linked.data and _form_action(linked) == f"'self' {PORTAL}"


def test_link_page_takes_only_the_origin_of_the_authorize_url(app_factory, make_user, login):
    app = app_factory(environ={**SSO_ENV, "BW_PLATFORM_SSO_AUTHORIZE_URL": "http://Portal.Local:8080/o/authorize?x=1"})
    client = app.test_client()
    login(client, make_user("bob"))
    assert _form_action(client.get("/settings/security")) == "'self' http://portal.local:8080"


@pytest.mark.parametrize(("url", "origin"), [
    ("https://Portal.Example/sso/authorize?next=/x", "https://portal.example"),
    ("http://127.0.0.1:8080/sso/authorize", "http://127.0.0.1:8080"),
    ("", None), ("/sso/authorize", None), ("javascript:alert(1)", None), ("ftp://portal.example/x", None),
    ("https://user:pw@portal.example/", None), ("https://portal.example:99999/", None), ("https://[::1]/", None),
    ("https://portal.example;script-src *", None), ("https://a b.example/", None),
])
def test_only_a_plain_origin_reaches_the_policy(url, origin):
    assert web.csp_origin(url) == origin


def test_link_callback_bound_to_the_user_who_started_it(sso_app, sso_db, portal, make_user, login):
    alice, mallory = make_user("alice"), make_user("mallory")
    client = sso_app.test_client()
    login(client, alice)
    response = client.post("/settings/link-platform-account", data={"password": PASSWORD})
    query = parse_qs(urlsplit(response.headers["Location"]).query)
    client.post("/logout")
    login(client, mallory)
    _callback(client, query, "/platform-sso/link-callback")
    assert sso_db.scalar("SELECT COUNT(*) FROM platform_oauth_links") == 0


def test_link_settings_require_sign_in(sso_client):
    assert "/login" in sso_client.get("/settings/link-platform-account").headers["Location"]


def test_server_calls_stay_on_the_portal_origin(sso_app, portal):
    with sso_app.test_request_context(), pytest.raises(platform_sso.SSOError):
        platform_sso._call("GET", "https://evil.example/sso/userinfo")


def test_private_portal_detection():
    assert platform_sso.portal_is_private("http://127.0.0.1:5000")
    assert not platform_sso.portal_is_private("https://[2001:4860:4860::8888]")
    assert not platform_sso.portal_is_private("ftp://127.0.0.1")
