"""OAuth became SSO: the new names are the ones in use, and what was set up with the former ones keeps working.

Apps and wikis in the field hold ``/oauth/…`` addresses and ``BW_PLATFORM_OAUTH_*`` variables, and uploaded
language files hold ``auth.oauth.*`` keys. None of them can be changed from here.
"""

from __future__ import annotations

import base64
import hashlib
import json
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from bananawiki.core.i18n import Catalog
from bananawiki.hosting.config import load_config as load_hosting_config
from bananawiki.wiki.config import load_config as load_wiki_config

from .hosting_support import REDIRECT, portal_environ

VERIFIER = "v" * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
PREFIXES = ["/sso", "/oauth"]


def _rules(app, prefix: str) -> dict[tuple[str, frozenset], str]:
    return {(rule.rule.removeprefix(prefix), frozenset(rule.methods)): rule.endpoint
            for rule in app.url_map.iter_rules() if rule.rule.startswith(prefix + "/")}


def _authorize_query(app, **extra) -> str:
    return urlencode({"response_type": "code", "client_id": app["client_id"], "redirect_uri": REDIRECT, "state": "xyz",
                      "code_challenge": CHALLENGE, "code_challenge_method": "S256", **extra})


def _exchange(web, app, code: str, prefix: str):
    return web.post(f"{prefix}/token", auth=(app["client_id"], app["secret"]), data={
        "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT, "code_verifier": VERIFIER})


def test_every_portal_endpoint_answers_at_both_addresses(portal):
    now, before = _rules(portal, "/sso"), _rules(portal, "/oauth")
    assert now == before
    assert {path for path, _methods in now} == {"/authorize", "/token", "/userinfo", "/me", "/verify", "/link-status",
                                                "/link", "/unlink", "/signouts", "/signout", "/revoke"}
    with portal.test_request_context("/"):
        from flask import url_for

        for endpoint in set(now.values()):
            assert url_for(endpoint).startswith("/sso/"), endpoint


def test_every_wiki_page_answers_at_both_addresses(app):
    now, before = _rules(app, "/platform-sso"), _rules(app, "/platform-oauth")
    assert now == before
    assert {path for path, _methods in now} == {"/login", "/callback", "/connect", "/signup", "/merge",
                                                "/link-callback", "/confirm-callback", "/password-callback"}
    with app.test_request_context("/"):
        from flask import url_for

        for endpoint in set(now.values()):
            assert url_for(endpoint).startswith("/platform-sso/"), endpoint


@pytest.mark.parametrize("start", PREFIXES)
@pytest.mark.parametrize("finish", PREFIXES)
def test_an_app_signs_in_through_either_address(web, make_account, login, make_app, start, finish):
    app = make_app(make_account(admin=True), status="approved")
    person = make_account("person")
    sent = web.get(f"{start}/authorize?{_authorize_query(app)}")
    page = web.get(sent.headers["Location"]).get_data(as_text=True)
    assert "signin-brand" in page, "the sign-in page says which service the person signs in with"
    login(web, person)
    assert web.get(f"{start}/authorize?{_authorize_query(app)}").status_code == 200
    answer = web.post(f"{start}/authorize?{_authorize_query(app)}", data={"action": "allow"})
    code = parse_qs(urlsplit(answer.headers["Location"]).query)["code"][0]
    token = _exchange(web, app, code, finish)
    assert token.status_code == 200, token.get_json()
    bearer = {"Authorization": f"Bearer {token.get_json()['access_token']}"}
    assert web.get(f"{finish}/userinfo", headers=bearer).get_json()["username"] == "person"
    assert web.post(f"{finish}/signout", auth=(app["client_id"], app["secret"]),
                    data={"account_id": person["id"]}).get_json() == {"ok": True}
    events = web.get(f"{start}/signouts?after=0", auth=(app["client_id"], app["secret"])).get_json()["events"]
    assert [event["account_id"] for event in events] == [person["id"]]


def test_a_code_is_single_use_across_both_addresses(web, make_account, login, make_app):
    app = make_app(make_account(admin=True), status="approved")
    login(web, make_account())
    answer = web.post(f"/sso/authorize?{_authorize_query(app)}", data={"action": "allow"})
    code = parse_qs(urlsplit(answer.headers["Location"]).query)["code"][0]
    assert _exchange(web, app, code, "/oauth").status_code == 200
    assert _exchange(web, app, code, "/sso").get_json() == {"error": "invalid_grant"}


def test_wrong_credentials_share_one_budget(web, make_account, make_app):
    app = {**make_app(make_account(admin=True), status="approved"), "secret": "wrong"}
    answers = [_exchange(web, app, "x", PREFIXES[n % 2]).status_code for n in range(32)]
    assert answers[:30] == [401] * 30 and answers[30:] == [429, 429]


def test_both_addresses_are_hidden_while_sso_is_off(web):
    for prefix in PREFIXES:
        assert web.get(f"{prefix}/authorize").status_code == 404
        assert web.post(f"{prefix}/token").status_code == 404


def test_the_metadata_names_the_new_endpoints_at_the_standard_address(web, sso_on):
    data = web.get("/.well-known/oauth-authorization-server").get_json()
    for name in ("authorization_endpoint", "token_endpoint", "userinfo_endpoint"):
        assert urlsplit(data[name]).path.startswith("/sso/"), name


@pytest.mark.parametrize("prefix", PREFIXES)
def test_a_sign_up_continues_the_request_that_started_it(portal, web, make_account, make_app, prefix):
    app = make_app(make_account(admin=True), "Forum", status="approved", homepage="https://forum.example.org/")
    path = f"{prefix}/authorize?{_authorize_query(app, prompt='create')}"
    assert urlsplit(web.get(path).headers["Location"]).path == "/signup"
    with portal.test_request_context("/"):
        from bananawiki.hosting import sso
        from bananawiki.hosting.db import connection_scope

        with connection_scope(portal.extensions["bananawiki.hosting.database"]):
            assert sso.continuing_client(path)["name"] == "Forum"
            assert sso.continuing_client("/elsewhere?" + _authorize_query(app)) is None


def _wiki_environ(tmp_path, prefix: str, **extra: str) -> dict[str, str]:
    return {"BW_ENV": "test", "BW_INSTANCE_DIR": str(tmp_path / "wiki"), f"{prefix}ENABLED": "1",
            f"{prefix}CLIENT_ID": "bw_client", f"{prefix}CLIENT_SECRET": "s3cret",
            f"{prefix}TOKEN_URL": "https://portal.example/oauth/token", **extra}


def test_a_wiki_reads_the_former_variables(tmp_path):
    new = load_wiki_config(_wiki_environ(tmp_path, "BW_PLATFORM_SSO_"))
    old = load_wiki_config(_wiki_environ(tmp_path, "BW_PLATFORM_OAUTH_"))
    assert old.platform_sso == new.platform_sso
    assert old.platform_sso["client_secret"] == "s3cret"
    both = load_wiki_config({**_wiki_environ(tmp_path, "BW_PLATFORM_OAUTH_"), "BW_PLATFORM_SSO_CLIENT_ID": "bw_new"})
    assert both.platform_sso["client_id"] == "bw_new"
    off = load_wiki_config({**_wiki_environ(tmp_path, "BW_PLATFORM_OAUTH_"), "BW_PLATFORM_SSO_ENABLED": "0"})
    assert off.platform_sso == {}


def test_the_portal_reads_the_former_call_limit(tmp_path):
    def rate(**extra: str) -> int:
        return load_hosting_config(portal_environ(tmp_path, **extra), secret_key="k" * 40).sso_client_rate

    assert rate() == 600
    assert rate(HOSTING_OAUTH_CLIENT_RATE="120") == 120
    assert rate(HOSTING_OAUTH_CLIENT_RATE="120", HOSTING_SSO_CLIENT_RATE="90") == 90


def test_uploaded_languages_keep_their_texts(tmp_path):
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    (bundled / "en.json").write_text(json.dumps({"auth.sso.linked": "Linked.", "auth.sso.unlinked": "Unlinked."}))
    catalog = Catalog([bundled], custom_dir=str(tmp_path / "custom"))
    catalog.write_custom("fr", {"auth.oauth.linked": "Lié.", "auth.oauth.unlinked": "ancien",
                                "auth.sso.unlinked": "Délié."})
    assert catalog.translate("fr", "auth.sso.linked") == "Lié."
    assert catalog.translate("fr", "auth.sso.unlinked") == "Délié.", "a text under the present name wins"


def test_a_language_file_made_before_the_rename_can_be_uploaded(app):
    from bananawiki.wiki.features.site_admin import languages

    with app.app_context():
        code, data, ignored = languages.validate_pack({"_meta": {"code": "fr", "name": "Français"},
                                                       "auth.oauth.linked": "Lié.", "auth.nothing": "x"})
    assert (code, ignored) == ("fr", 1)
    assert data["auth.sso.linked"] == "Lié."


@pytest.mark.parametrize("prefix", PREFIXES)
def test_a_wiki_signs_out_where_its_portal_has_the_endpoint(prefix):
    """A portal from before the rename has no ``/sso``: the endpoints it does not name are next to its token one."""
    from bananawiki.wiki.features.auth import platform_sso

    cfg = {"portal_base": "https://portal.example", "token_url": f"https://portal.example{prefix}/token"}
    assert platform_sso.signouts_url(cfg) == f"https://portal.example{prefix}/signouts"
    assert platform_sso._beside_token(cfg, "signout") == f"https://portal.example{prefix}/signout"
