"""A wiki's administrators choose what signing in with hosting accounts is called there."""

from __future__ import annotations

import pytest

from tests.features.test_auth_oauth import OAUTH_ENV
from tests.hosting.test_wiki_signin_modes import database, password_sign_in, user_in

SECURITY = "/admin/settings?section=security"


@pytest.fixture
def wiki(app_factory):
    # The portal's operator chose a name of their own (HOSTING_SIGNIN_NAME).
    return app_factory(environ={**OAUTH_ENV, "BW_PLATFORM_SIGNIN_NAME": " Bad\x07ge "})


def _button(wiki) -> str:
    return wiki.test_client().get("/login").get_data(as_text=True).split("Sign in with ", 1)[1].split("<", 1)[0]


def test_an_administrator_can_choose_the_name_and_go_back(wiki):
    assert _button(wiki) == "Badge", "the operator's name, until the wiki has one"
    admin = wiki.test_client()
    password_sign_in(admin, user_in(wiki, "chief", role="admin"))
    assert 'name="platform_signin_name" type="text" value="" maxlength="40"' in admin.get(SECURITY).get_data(as_text=True)

    def save(name: str) -> int:
        return admin.post(SECURITY, data={"section": "security", "signin_mode": "both",
                                          "platform_signin_name": name}).status_code

    assert save("  E-PEEL ") == 302
    assert _button(wiki) == "E-PEEL"
    assert "E-PEEL is the sign-in service of BananaWiki Hosting" in admin.get("/settings/security").get_data(as_text=True)
    assert save("x" * 41) == 400 and _button(wiki) == "E-PEEL"
    assert save("") == 302
    assert _button(wiki) == "Badge"


def test_the_name_is_shown_as_typed(wiki):
    database(wiki).execute("UPDATE site_settings SET platform_signin_name = '<b>{portal}'")
    page = wiki.test_client().get("/login").get_data(as_text=True)
    assert "Sign in with &lt;b&gt;{portal}<" in page


def test_a_form_without_the_field_keeps_the_name(wiki):
    database(wiki).execute("UPDATE site_settings SET platform_signin_name = 'E-PEEL'")
    admin = wiki.test_client()
    password_sign_in(admin, user_in(wiki, "chief", role="admin"))
    admin.post(SECURITY, data={"section": "security", "signin_mode": "both"})
    assert _button(wiki) == "E-PEEL"


def test_the_field_is_hidden_without_hosting_accounts(app_factory):
    wiki = app_factory()
    admin = wiki.test_client()
    password_sign_in(admin, user_in(wiki, "chief", role="admin"))
    assert "platform_signin_name" not in admin.get(SECURITY).get_data(as_text=True)
