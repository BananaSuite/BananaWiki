"""Confirming an email address is optional: nobody waits for it, and the account page offers it.

A member asks for a link on the account page when they like. They can open it later, let it expire and ask
for another one, and the account works the same meanwhile. The upgrade switches the old requirement off once;
an administrator can switch it on again (tests/hosting/test_email_settings.py and test_hosting_gates.py).
"""

from __future__ import annotations

import sqlite3

import pytest

from bananawiki.hosting import accounts, email
from bananawiki.hosting.db import connection_scope
from bananawiki.hosting.migrations import MIGRATIONS, v21_optional_email_confirmation

from .hosting_support import PASSWORD

BUTTON = 'form="confirm-email-form"'


@pytest.fixture
def outbox(portal):
    with email.capture_outbox() as messages:
        yield messages


@pytest.fixture
def member(web, make_account, login):
    account = make_account("member", email="member@example.org")
    login(web, account)
    return account


def _page(client) -> str:
    response = client.get("/account")
    assert response.status_code == 200
    return response.get_data(as_text=True)


def _ask(client):
    response = client.post("/account/resend-verification")
    assert response.status_code == 302
    return response


def _open(client, message):
    return client.get(message.action_url[message.action_url.index("/verify-email"):])


def _verified(query, account):
    return query("SELECT email_verified_at FROM accounts WHERE id = ?", (account["id"],), one=True)["email_verified_at"]


def test_signing_up_with_an_address_sends_nothing_and_holds_nobody(web, make_account, query, outbox):
    make_account("chief", admin=True)  # the first account of a portal signs up with a setup token
    query("UPDATE hosting_settings SET signup_email = 'required' WHERE id = 1")
    response = web.post("/signup", data={"username": "newbie", "password": PASSWORD, "confirm_password": PASSWORD,
                                         "accept_terms": "1", "email": "newbie@example.org"})
    assert response.status_code == 302 and "verify-email" not in response.headers["Location"]
    assert web.get("/dashboard").status_code == 200
    assert outbox == [], "a link is mailed only when the member asks for one"
    page = _page(web)
    assert "Confirming is optional" in page and "Send confirmation link" in page and BUTTON in page


def test_a_member_confirms_from_the_account_page(web, member, query, outbox):
    response = _ask(web)
    assert response.headers["Location"].endswith("/account"), "back to the account, not to a waiting page"
    assert [message.to for message in outbox] == ["member@example.org"]
    page = _page(web)
    assert "We sent a confirmation link to member@example.org. It works until" in page and "Send again" in page
    _open(web, outbox[0])
    assert _verified(query, member)
    page = _page(web)
    assert "This address is confirmed." in page and BUTTON not in page


def test_leaving_it_half_done_blocks_nothing_and_the_link_works_later(web, portal, member, login, query, outbox):
    _ask(web)
    for path in ("/dashboard", "/account", "/account/mfa"):
        assert web.get(path).status_code == 200, path
    web.post("/logout")
    later = portal.test_client()
    login(later, member)
    assert later.get("/dashboard").status_code == 200
    _open(later, outbox[0])
    assert _verified(query, member)


def test_an_expired_link_costs_nothing_and_another_one_can_be_asked_for(web, member, query, outbox):
    _ask(web)
    query("UPDATE accounts SET email_verification_sent_at = '2026-01-01 00:00:00', "
          "email_verification_expires_at = '2026-01-02 00:00:00' WHERE id = ?", (member["id"],))
    response = _open(web, outbox[0])
    assert response.status_code == 302 and not _verified(query, member)
    assert web.get("/dashboard").status_code == 200
    page = _page(web)
    assert "the last link has expired" in page and "Send confirmation link" in page
    assert 'value="member@example.org"' in page, "the account keeps its address"
    _ask(web)
    assert len(outbox) == 2
    _open(web, outbox[1])
    assert _verified(query, member)


def test_a_link_sent_while_the_clock_was_wrong_does_not_block_the_next(web, member, query, outbox):
    _ask(web)
    query("UPDATE accounts SET email_verification_sent_at = '2099-01-01 00:00:00' WHERE id = ?", (member["id"],))
    _ask(web)
    assert len(outbox) == 2, "nobody waits until 2099 for another link"


def test_a_new_address_waits_unconfirmed_and_retires_the_link_to_the_old_one(web, member, query, outbox):
    _ask(web)
    web.post("/account", data={"username": "member", "email": "new@example.org", "current_password": PASSWORD})
    assert len(outbox) == 1, "changing the address mails no link by itself"
    assert web.get("/dashboard").status_code == 200
    _open(web, outbox[0])
    assert not _verified(query, member), "the old address's link must not confirm the new one"
    assert "Confirming is optional" in _page(web)


def test_the_waiting_page_leads_to_the_account_page(web, member):
    response = web.get("/account/verify-email")
    assert response.status_code == 302 and response.headers["Location"].endswith("/account")


def test_no_button_when_nothing_can_be_sent(web, member, query):
    query("UPDATE hosting_settings SET email_paused = 1 WHERE id = 1")
    page = _page(web)
    assert BUTTON not in page and "This address is not confirmed yet." in page


def test_an_address_left_unconfirmed_is_not_given_away(portal, member, query):
    query("UPDATE accounts SET email_claimed_at = '2020-01-01 00:00:00' WHERE id = ?", (member["id"],))
    with portal.test_request_context("/"), connection_scope(portal.extensions["bananawiki.hosting.database"]):
        assert accounts.release_stale_claim(accounts.get(member["id"])) is False


def test_where_it_is_required_the_account_page_does_not_call_it_optional(web, member, query, outbox):
    query("UPDATE hosting_settings SET email_verification_required = 1 WHERE id = 1")
    assert web.get("/dashboard").headers["Location"].endswith("/account/verify-email")
    page = _page(web)
    assert "optional" not in page.split('id="profile"')[1].split("</section>")[0] and BUTTON in page
    assert _ask(web).headers["Location"].endswith("/account/verify-email")


def test_the_upgrade_switches_the_requirement_off():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE hosting_settings (id INTEGER, email_verification_required INTEGER)")
    conn.execute("INSERT INTO hosting_settings VALUES (1, 1)")
    v21_optional_email_confirmation.upgrade(conn)
    assert conn.execute("SELECT email_verification_required FROM hosting_settings").fetchone()[0] == 0
    assert v21_optional_email_confirmation.upgrade in MIGRATIONS
