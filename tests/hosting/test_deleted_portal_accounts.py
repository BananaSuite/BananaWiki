"""A deleted portal account's wiki account: kept and unlinked, or deleted with its edits credited to a deleted account.

End to end: a wiki talking to the real portal (the fixtures of :mod:`.test_cross_wiki_sign_in`).
"""

from __future__ import annotations

from urllib.parse import urlsplit

import pytest

from bananawiki.hosting.db import connection_scope

from .test_cross_wiki_sign_in import (  # noqa: F401 - the fixture
    _open_wiki,
    _run_signouts,
    _signed_in,
    _wiki_sql,
    platform,
)


def _member_on_wiki(platform, make_account, login, name="alex"):  # noqa: F811
    """A portal account that signed up on the wiki through the portal: (portal account, wiki client, wiki user)."""
    member = make_account(name)
    browser, wiki = platform["portal"].test_client(), platform["wiki"].test_client()
    login(browser, member)
    _open_wiki(platform, browser, wiki)
    authorize = urlsplit(wiki.get("/platform-oauth/login", base_url=platform["url"]).headers["Location"])
    allowed = urlsplit(browser.post(f"{authorize.path}?{authorize.query}", data={"action": "allow"})
                       .headers["Location"])
    wiki.get(f"{allowed.path}?{allowed.query}", base_url=platform["url"])
    assert wiki.post("/platform-oauth/signup", data={"username": name}, base_url=platform["url"]).status_code == 302
    assert _signed_in(platform, wiki)
    user = _wiki_sql(platform, "SELECT id, role FROM users WHERE username = ?", (name,))[0]
    return member, wiki, user


def _edit_page(env, user_id):
    """The member writes a page on the wiki; returns its slug."""
    from bananawiki.wiki.db import connection_scope as wiki_scope
    from bananawiki.wiki.features.pages import service

    with env["wiki"].test_request_context("/"), wiki_scope():
        page = service.create("Field notes", "Written by the member.", author_id=user_id)
    return page["slug"]


def _delete_portal_account(env, account, linked, by_holder=False):
    from bananawiki.hosting import accounts

    with env["portal"].app_context(), connection_scope(env["portal"].extensions["bananawiki.hosting.database"]):
        accounts.check_deletable(account["id"])
        accounts.delete(account["id"], linked=linked, by_holder=by_holder)


def _links(env, account_id):
    return _wiki_sql(env, "SELECT user_id FROM platform_oauth_links WHERE account_id = ?", (account_id,))


def test_keeping_them_leaves_the_wiki_account_unlinked(platform, make_account, login):  # noqa: F811
    member, wiki, user = _member_on_wiki(platform, make_account, login)
    _delete_portal_account(platform, member, "keep")
    _run_signouts(platform)
    assert not _signed_in(platform, wiki), "its platform sessions end"
    assert _wiki_sql(platform, "SELECT id FROM users WHERE id = ?", (user["id"],)), "the account stays"
    assert _links(platform, member["id"]) == [], "as an ordinary account of the wiki"


def test_deleting_them_too_deletes_the_wiki_account_and_keeps_its_edits(platform, make_account, login):  # noqa: F811
    member, wiki, user = _member_on_wiki(platform, make_account, login)
    slug = _edit_page(platform, user["id"])
    _delete_portal_account(platform, member, "delete")
    _run_signouts(platform)
    assert not _signed_in(platform, wiki)
    assert _wiki_sql(platform, "SELECT id FROM users WHERE id = ?", (user["id"],)) == []
    assert _links(platform, member["id"]) == []
    page = _wiki_sql(platform, "SELECT content, last_edited_by, last_editor_deleted FROM pages WHERE slug = ?",
                     (slug,))[0]
    assert page == {"content": "Written by the member.", "last_edited_by": None, "last_editor_deleted": 1}
    history = _wiki_sql(platform, "SELECT edited_by, author_deleted FROM page_history h JOIN pages p "
                                  "ON p.id = h.page_id WHERE p.slug = ?", (slug,))
    assert history == [{"edited_by": None, "author_deleted": 1}]
    audit = _wiki_sql(platform, "SELECT action FROM audit_log WHERE action = 'user.deleted'")
    assert audit, "the wiki's audit log says the account was deleted"


def test_the_last_owner_is_kept_unlinked(platform, make_account, login):  # noqa: F811
    member, _wiki, user = _member_on_wiki(platform, make_account, login)
    _wiki_sql(platform, "UPDATE users SET role = 'user' WHERE id != ?", (user["id"],))
    _wiki_sql(platform, "UPDATE users SET role = 'owner' WHERE id = ?", (user["id"],))
    _delete_portal_account(platform, member, "delete")
    _run_signouts(platform)
    assert _wiki_sql(platform, "SELECT id FROM users WHERE id = ?", (user["id"],)), "the wiki keeps its owner"
    assert _links(platform, member["id"]) == []


def test_fetching_the_events_again_deletes_nothing_more(platform, make_account, login):  # noqa: F811
    member, _wiki, user = _member_on_wiki(platform, make_account, login)
    _delete_portal_account(platform, member, "delete")
    _run_signouts(platform)
    users_before = _wiki_sql(platform, "SELECT id FROM users ORDER BY id")
    # A portal restored from an older backup: the wiki reads every event again from the start.
    _wiki_sql(platform, "UPDATE platform_oauth_state SET signout_cursor = 0")
    _run_signouts(platform)
    assert _wiki_sql(platform, "SELECT id FROM users ORDER BY id") == users_before


def test_a_holder_deletes_the_wiki_account_too(platform, make_account, login):  # noqa: F811
    member, wiki, user = _member_on_wiki(platform, make_account, login)
    _delete_portal_account(platform, member, "delete", by_holder=True)
    _run_signouts(platform)
    assert not _signed_in(platform, wiki)
    assert _wiki_sql(platform, "SELECT id FROM users WHERE id = ?", (user["id"],)) == []


@pytest.mark.parametrize(("by_holder", "allowed", "stays"), [
    (True, 0, True),  # the wiki does not let suspended members delete their account: the portal is no way around it
    (True, 1, False),
    (False, 0, False),  # the portal's administrator decided
])
def test_a_suspended_member_cannot_erase_the_suspension_through_the_portal(
        platform, make_account, login, by_holder, allowed, stays):  # noqa: F811
    member, _wiki, user = _member_on_wiki(platform, make_account, login)
    _wiki_sql(platform, "UPDATE users SET suspended = 1, suspend_reason = 'Spam' WHERE id = ?", (user["id"],))
    _wiki_sql(platform, "UPDATE site_settings SET suspended_account_deletion_enabled = ?", (allowed,))
    _delete_portal_account(platform, member, "delete", by_holder=by_holder)
    _run_signouts(platform)
    left = _wiki_sql(platform, "SELECT suspended, suspend_reason FROM users WHERE id = ?", (user["id"],))
    assert left == ([{"suspended": 1, "suspend_reason": "Spam"}] if stays else [])
    assert _links(platform, member["id"]) == [], "unlinked either way"
