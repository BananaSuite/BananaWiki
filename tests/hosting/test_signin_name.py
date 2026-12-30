"""What signing in to a wiki or an app through the platform is called (``bananawiki.core.signin_name``).

The name belongs to that flow: its sign-in, sign-up and permission pages show "SSO" with what it is underneath,
in English in every language. Everything else calls the platform by its own name. The platform's operator can
choose another name, and a renamed platform uses its own unless they did.
"""

from __future__ import annotations

import pytest

from bananawiki.core import signin_name as names
from bananawiki.core.env import ConfigError
from bananawiki.hosting.config import DEFAULT_SERVICE_NAME, load_config
from bananawiki.hosting.db import connection_scope
from bananawiki.wiki.config import PLATFORM_SERVICE_NAME

from .hosting_support import build_portal, portal_environ

LONG = "Single Sign-On"
BRAND = f'<strong class="signin-brand__name">SSO</strong> <span class="signin-brand__long" lang="en">{LONG}</span>'
FLOW = "next=/oauth/authorize%3Fclient_id%3Dx"


def test_a_renamed_platform_uses_its_own_name_unless_somebody_chose_another():
    assert DEFAULT_SERVICE_NAME == PLATFORM_SERVICE_NAME == names.PORTAL_NAME == "BananaWiki Hosting"
    assert (names.signin_name("BananaWiki Hosting"), names.signin_long_name("BananaWiki Hosting")) == ("SSO", LONG)
    assert (names.signin_name(""), names.signin_long_name(None)) == ("SSO", LONG)
    renamed = "Officina Accounts"
    assert (names.signin_name(renamed), names.signin_long_name(renamed)) == (renamed, "")
    for portal in (renamed, "BananaWiki Hosting"):
        assert (names.signin_name(portal, "Badge"), names.signin_long_name(portal, "Badge")) == ("Badge", LONG)
    assert names.signin_long_name(renamed, renamed) == "", "the name of the platform explains itself"


@pytest.mark.parametrize("language", ["de", "en", "it"])
def test_the_sign_in_and_sign_up_pages_of_the_flow_name_it(web, oauth_on, make_account, language):
    make_account()  # the first account of a platform is made another way: /signup is closed until then
    web.post("/language", data={"language": language})
    for path in ("/login", "/signup"):
        page = web.get(f"{path}?{FLOW}").get_data(as_text=True)
        assert BRAND in page, path
        assert page.index(BRAND) < page.index("<h1>"), path
        assert "BananaWiki Hosting" in page, path  # the platform keeps its own name around it
        plain = web.get(path).get_data(as_text=True)
        assert "SSO" not in plain and "Single Sign-On" not in plain, path
    explained = web.get(f"/login?{FLOW}").get_data(as_text=True)
    assert "SSO" in explained.split(BRAND, 1)[1]  # one line under the form says what it is


def test_the_permission_page_names_it_and_says_whose_account_it_uses(web, portal, oauth_on, make_account, make_wiki,
                                                                    login):
    wiki = make_wiki(make_account(), "signin")
    with portal.test_request_context("/"), connection_scope():
        from bananawiki.hosting import oauth, urls

        client_id, _secret = oauth.rotate_credentials(wiki["id"])
        redirect_uri = urls.instance_url(wiki) + "/auth/platform/callback"
    login(web, make_account())
    page = web.get(f"/oauth/authorize?response_type=code&client_id={client_id}&redirect_uri={redirect_uri}&state=s"
                   f"&code_challenge={'c' * 43}&code_challenge_method=S256").get_data(as_text=True)
    assert BRAND in page and page.index(BRAND) < page.index("<h1>")
    assert "SSO is the sign-in service of BananaWiki Hosting." in page
    assert "You sign in with your BananaWiki Hosting account, and the wiki or app never sees your password." in page


def test_the_rest_of_the_portal_never_says_it(web, make_account, login):
    login(web, make_account())
    for path in ("/", "/account", "/help"):
        page = web.get(path, follow_redirects=True).get_data(as_text=True)
        assert "SSO" not in page and "Single Sign-On" not in page, path


def test_the_settings_say_what_it_is_and_that_it_is_optional(web, make_account, login):
    login(web, make_account(admin=True))
    page = web.get("/admin/settings").get_data(as_text=True)
    assert f"This is SSO ({LONG}): the authentication service behind OAuth 2.0 sign-in to wikis and apps." in page
    assert "It is optional: leave it off if you do not want it." in page
    assert "it works with the accounts, passwords, two-step codes and database of this platform." in page


def test_a_renamed_platform_shows_its_own_name(tmp_path):
    portal = build_portal(tmp_path, environ={**portal_environ(tmp_path), "HOSTING_SERVICE_NAME": "Officina Accounts"})
    page = portal.test_client().get(f"/login?{FLOW}").get_data(as_text=True)
    assert "Officina Accounts" in page
    assert "SSO" not in page and "Single Sign-On" not in page and "signin-brand" not in page
    with portal.test_request_context("/"):
        from bananawiki.hosting import i18n

        assert (i18n.signin_name(), i18n.signin_long_name()) == ("Officina Accounts", "")
        assert "Officina Accounts" in i18n.t("hosting.links.hosting_only_on")
        assert i18n.t("hosting.settings.oauth_about_plain").startswith("The authentication service behind OAuth 2.0")


def test_the_operator_can_choose_the_name(tmp_path):
    portal = build_portal(tmp_path, environ={**portal_environ(tmp_path), "HOSTING_SIGNIN_NAME": "E-PEEL"})
    page = portal.test_client().get(f"/login?{FLOW}").get_data(as_text=True)
    assert BRAND.replace("SSO", "E-PEEL") in page and "E-PEEL is the sign-in service of BananaWiki Hosting." in page
    assert "SSO" not in page


@pytest.mark.parametrize("value", ["x" * 41, "Two\nlines", "{signin}"])
def test_the_name_is_a_short_single_line_without_placeholders(tmp_path, value):
    with pytest.raises(ConfigError, match="HOSTING_SIGNIN_NAME"):
        load_config(portal_environ(tmp_path, HOSTING_SIGNIN_NAME=value), secret_key="k" * 40)
