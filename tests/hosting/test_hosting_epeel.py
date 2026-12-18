"""E-PEEL: what signing in to a wiki or an app through the platform is called (``bananawiki.core.epeel``).

The name belongs to that flow: its sign-in, sign-up and permission pages show "E-PEEL" with what the name stands
for underneath, in English in every language. Everything else calls the platform by its own name, the settings
say what E-PEEL is and whose accounts it uses, and a renamed platform has no "E-PEEL" at all.
"""

from __future__ import annotations

import pytest

from bananawiki.core import epeel
from bananawiki.hosting.config import DEFAULT_SERVICE_NAME
from bananawiki.hosting.db import connection_scope
from bananawiki.wiki.config import PLATFORM_SERVICE_NAME

from .hosting_support import build_portal, portal_environ

LONG = "Electronic Pass for Entry, Enrolment and Login"
BRAND = f'<strong class="signin-brand__name">E-PEEL</strong> <span class="signin-brand__long" lang="en">{LONG}</span>'
FLOW = "next=/oauth/authorize%3Fclient_id%3Dx"


def test_the_capitals_of_the_long_name_spell_the_short_one():
    assert epeel.LONG_NAME == LONG
    capitals = "".join(letter for letter in LONG if letter.isupper())
    assert capitals == "EPEEL" == epeel.NAME.replace("-", "")


def test_only_the_platform_s_default_name_gets_it():
    assert DEFAULT_SERVICE_NAME == PLATFORM_SERVICE_NAME == epeel.PORTAL_NAME == "BananaWiki Hosting"
    assert (epeel.signin_name("BananaWiki Hosting"), epeel.signin_long_name("BananaWiki Hosting")) == ("E-PEEL", LONG)
    assert (epeel.signin_name(""), epeel.signin_long_name(None)) == ("E-PEEL", LONG)
    renamed = "Officina Accounts"
    assert (epeel.signin_name(renamed), epeel.signin_long_name(renamed)) == (renamed, "")


@pytest.mark.parametrize("language", ["de", "en", "it"])
def test_the_sign_in_and_sign_up_pages_of_the_flow_name_it(web, oauth_on, make_account, language):
    make_account()  # the first account of a platform is made another way: /signup is closed until then
    web.post("/language", data={"language": language})
    for path in ("/login", "/signup"):
        page = web.get(f"{path}?{FLOW}").get_data(as_text=True)
        assert BRAND in page, path  # not translated: the capitals spell the name
        assert page.index(BRAND) < page.index("<h1>"), path
        assert "BananaWiki Hosting" in page, path  # the platform keeps its own name around it
        plain = web.get(path).get_data(as_text=True)
        assert "E-PEEL" not in plain and "Electronic Pass" not in plain, path
    explained = web.get(f"/login?{FLOW}").get_data(as_text=True)
    assert "E-PEEL" in explained.split(BRAND, 1)[1]  # one line under the form says what it is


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
    assert "E-PEEL is the sign-in service of BananaWiki Hosting." in page
    assert "You sign in with your BananaWiki Hosting account, and the wiki or app never sees your password." in page


def test_the_rest_of_the_portal_never_says_it(web, make_account, login):
    login(web, make_account())
    for path in ("/", "/account", "/help"):
        page = web.get(path, follow_redirects=True).get_data(as_text=True)
        assert "E-PEEL" not in page and "Electronic Pass" not in page, path


def test_the_settings_say_what_it_is_and_that_it_is_optional(web, make_account, login):
    login(web, make_account(admin=True))
    page = web.get("/admin/settings").get_data(as_text=True)
    assert f"This is E-PEEL ({LONG}): the authentication service behind OAuth 2.0 sign-in to wikis and apps." in page
    assert "It is optional: leave it off if you do not want it." in page
    assert "it works with the accounts, passwords, two-step codes and database of this platform." in page


def test_a_renamed_platform_has_no_e_peel(tmp_path):
    portal = build_portal(tmp_path, environ={**portal_environ(tmp_path), "HOSTING_SERVICE_NAME": "Officina Accounts"})
    page = portal.test_client().get(f"/login?{FLOW}").get_data(as_text=True)
    assert "Officina Accounts" in page
    assert "E-PEEL" not in page and "Electronic Pass" not in page and "signin-brand" not in page
    with portal.test_request_context("/"):
        from bananawiki.hosting import i18n

        assert (i18n.signin_name(), i18n.signin_long_name()) == ("Officina Accounts", "")
        assert "Officina Accounts" in i18n.t("hosting.links.hosting_only_on")
        assert i18n.t("hosting.settings.oauth_about_plain").startswith("The authentication service behind OAuth 2.0")
