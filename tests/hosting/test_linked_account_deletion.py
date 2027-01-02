"""Deleting a portal account: its accounts in the wikis and apps are kept, unlinked, or deleted too."""

import io
import sys

import pytest

from bananawiki.core.timeutil import now_sql


@pytest.fixture
def cli(portal, capsys, monkeypatch):
    from bananawiki.hosting import admin

    def run(*argv, stdin=None):
        if stdin is not None:
            monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
        code = admin.main(list(argv), app=portal)
        out, err = capsys.readouterr()
        return code, out, err

    return run


@pytest.fixture
def linked(make_account, make_wiki, make_app, query):
    """A member linked to a wiki account in someone else's wiki and allowed into an app."""
    admin, owner, member = make_account(admin=True), make_account(), make_account(email="m@example.org")
    wiki = make_wiki(owner, "school")
    query("INSERT INTO hosting_oauth_account_links (instance_id, account_id, wiki_user_id, wiki_username) "
          "VALUES (?, ?, 'u-member', 'member')", (wiki["id"], member["id"]))
    app = make_app(admin, "BananaChat", status="approved")
    query("INSERT INTO hosting_oauth_app_grants (account_id, app_id, scope, granted_at) VALUES (?, ?, 'profile', ?)",
          (member["id"], app["id"], now_sql()))
    return {"admin": admin, "member": member, "wiki": wiki, "app": app}


def _reasons(query, account_id):
    wikis = {row["reason"] for row in query("SELECT reason FROM hosting_oauth_signouts WHERE account_id = ?",
                                            (account_id,))}
    apps = {row["reason"] for row in query("SELECT reason FROM hosting_oauth_app_signouts WHERE account_id = ?",
                                           (account_id,))}
    return wikis, apps


def test_linked_accounts_names_the_wikis_and_apps(portal, linked):
    from bananawiki.hosting import accounts
    from bananawiki.hosting.db import connection_scope

    with portal.app_context(), connection_scope(portal.extensions["bananawiki.hosting.database"]):
        assert accounts.linked_accounts(linked["member"]["id"]) == {"wikis": ["school"], "apps": ["BananaChat"]}
        assert accounts.linked_accounts(linked["admin"]["id"]) == {"wikis": [], "apps": []}


def test_the_delete_page_asks_only_about_the_linked_accounts(web, login, linked):
    login(web, linked["admin"])
    page = web.get(f"/admin/accounts/{linked['member']['id']}/delete").get_data(as_text=True)
    assert "Its accounts in the wikis and apps" in page and "Wiki school" in page and "BananaChat" in page
    assert 'name="linked_accounts" value="keep" checked' in page and 'value="delete"' in page
    assert "What happens to the wikis" not in page, "the member owns no wiki"
    assert "Send an email" in page or 'name="notify_user"' in page, "the member has an address"


def test_keeping_them_sends_deleted(web, login, linked, query):
    login(web, linked["admin"])
    response = web.post(f"/admin/accounts/{linked['member']['id']}/delete", data={"linked_accounts": "keep"})
    assert response.status_code == 302
    assert _reasons(query, linked["member"]["id"]) == ({"deleted"}, {"deleted"})


def test_deleting_them_too_sends_deleted_everywhere_and_says_so_in_the_log(web, login, linked, query):
    login(web, linked["admin"])
    response = web.post(f"/admin/accounts/{linked['member']['id']}/delete", data={"linked_accounts": "delete"})
    assert response.status_code == 302
    assert _reasons(query, linked["member"]["id"]) == ({"deleted_everywhere"}, {"deleted_everywhere"})
    actions = [row["action"] for row in query("SELECT action FROM hosting_events WHERE subject_id = ?",
                                              (linked["member"]["id"],))]
    assert "account.deleted_everywhere" in actions


def test_an_unknown_choice_keeps_them(web, login, linked, query):
    login(web, linked["admin"])
    web.post(f"/admin/accounts/{linked['member']['id']}/delete", data={"linked_accounts": "everything"})
    assert _reasons(query, linked["member"]["id"]) == ({"deleted"}, {"deleted"})


def test_the_wiki_and_the_app_fetch_the_choice(web, login, linked, portal, query):
    from bananawiki.hosting import signouts
    from bananawiki.hosting.db import connection_scope

    login(web, linked["admin"])
    web.post(f"/admin/accounts/{linked['member']['id']}/delete", data={"linked_accounts": "delete"})
    with portal.app_context(), connection_scope(portal.extensions["bananawiki.hosting.database"]):
        rows, _latest = signouts.pending(linked["wiki"]["id"], 0)
        app_rows, _latest = signouts.pending_for_app(linked["app"]["id"], 0)
    assert [(row["reason"], row["wiki_user_id"]) for row in rows] == [("deleted_everywhere", "u-member")]
    assert [row["reason"] for row in app_rows] == ["deleted_everywhere"]


def test_bulk_deletion_takes_the_choice(web, login, linked, query):
    login(web, linked["admin"])
    web.post("/admin/accounts/bulk-delete", data={"account_ids": [linked["member"]["id"]], "linked_accounts": "delete"})
    assert _reasons(query, linked["member"]["id"]) == ({"deleted_everywhere"}, {"deleted_everywhere"})


def test_bulk_deletion_keeps_them_unless_asked(web, login, linked, query):
    login(web, linked["admin"])
    web.post("/admin/accounts/bulk-delete", data={"account_ids": [linked["member"]["id"]]})
    assert _reasons(query, linked["member"]["id"]) == ({"deleted"}, {"deleted"})


def test_a_scheduled_deletion_remembers_the_choice_until_it_runs(web, login, linked, query, portal):
    from bananawiki.hosting import maintenance
    from bananawiki.hosting.db import connection_scope

    login(web, linked["admin"])
    member = linked["member"]
    page = web.get(f"/admin/accounts/{member['id']}").get_data(as_text=True)
    assert 'name="linked_accounts"' in page
    web.post(f"/admin/accounts/{member['id']}/schedule-deletion",
             data={"deletion_hours": "1", "linked_accounts": "delete"})
    row = query("SELECT pending_deletion, pending_deletion_linked FROM accounts WHERE id = ?", (member["id"],), one=True)
    assert row["pending_deletion"] == 1 and row["pending_deletion_linked"] == "delete"
    page = web.get(f"/admin/accounts/{member['id']}").get_data(as_text=True)
    assert "Delete them too" in page
    with portal.app_context(), connection_scope(portal.extensions["bananawiki.hosting.database"]):
        maintenance._delete_account(member["id"])
    assert _reasons(query, member["id"])[0] >= {"deleted_everywhere"}


def test_cancelling_a_scheduled_deletion_forgets_the_choice(web, login, linked, query):
    login(web, linked["admin"])
    member = linked["member"]
    web.post(f"/admin/accounts/{member['id']}/schedule-deletion",
             data={"deletion_hours": "1", "linked_accounts": "delete"})
    web.post(f"/admin/accounts/{member['id']}/cancel-deletion")
    row = query("SELECT pending_deletion, pending_deletion_linked FROM accounts WHERE id = ?", (member["id"],), one=True)
    assert row["pending_deletion"] == 0 and row["pending_deletion_linked"] == "keep"


def test_the_command_line_takes_the_choice(cli, linked, query):
    code, out, _err = cli("account", "delete", linked["member"]["username"], "--yes", "--linked", "delete")
    assert code == 0 and "deleted too" in out
    assert _reasons(query, linked["member"]["id"]) == ({"deleted_everywhere"}, {"deleted_everywhere"})


def test_the_command_line_keeps_them_by_default(cli, linked, query):
    code, out, _err = cli("account", "delete", linked["member"]["username"], "--yes")
    assert code == 0 and "stay, unlinked" in out
    assert _reasons(query, linked["member"]["id"]) == ({"deleted"}, {"deleted"})


def test_delete_refuses_an_unknown_choice(portal, linked):
    from bananawiki.hosting import accounts
    from bananawiki.hosting.db import connection_scope

    with portal.app_context(), connection_scope(portal.extensions["bananawiki.hosting.database"]), \
            pytest.raises(ValueError):
        accounts.delete(linked["member"]["id"], linked="all")


# The holder deletes their own account


def _delete_own(client, **form):
    from .hosting_support import PASSWORD

    return client.post("/account/delete", data={"current_password": PASSWORD} | form)


def test_the_holder_is_told_what_stays_and_may_choose(web, login, linked, make_wiki, make_account, query):
    own = make_wiki(linked["member"], "mine")
    query("INSERT INTO hosting_oauth_account_links (instance_id, account_id, wiki_user_id, wiki_username) "
          "VALUES (?, ?, 'u-own', 'member')", (own["id"], linked["member"]["id"]))
    login(web, linked["member"])
    page = web.get("/account").get_data(as_text=True)
    form = page[page.index('id="delete-account"'):]
    assert "Your accounts in the wikis and apps" in form and "Wiki school" in form and "BananaChat" in form
    assert "Wiki mine" not in form, "its own wikis are terminated with it: nothing to choose there"
    assert 'name="linked_accounts" value="keep" checked' in form and 'value="delete" checked' not in form


def test_a_holder_without_connected_accounts_is_asked_nothing_more(web, login, make_account):
    login(web, make_account())
    assert 'name="linked_accounts"' not in web.get("/account").get_data(as_text=True)


@pytest.mark.parametrize("form", [{}, {"linked_accounts": "keep"}, {"linked_accounts": "everything"}])
def test_a_holders_connected_accounts_stay_unless_chosen(web, login, linked, query, form):
    login(web, linked["member"])
    assert _delete_own(web, **form).status_code == 302
    assert _reasons(query, linked["member"]["id"]) == ({"deleted"}, {"deleted"})


def test_a_holder_deletes_them_too_and_the_events_say_who_chose(web, login, linked, portal, query):
    from bananawiki.hosting import signouts
    from bananawiki.hosting.db import connection_scope

    login(web, linked["member"])
    _delete_own(web, linked_accounts="delete")
    with portal.app_context(), connection_scope(portal.extensions["bananawiki.hosting.database"]):
        sent = signouts.pending(linked["wiki"]["id"], 0)[0] + signouts.pending_for_app(linked["app"]["id"], 0)[0]
    assert [(row["reason"], row["by_holder"]) for row in sent] == [("deleted_everywhere", True)] * 2


def test_a_holder_chooses_for_each_one(web, login, linked, query):
    login(web, linked["member"])
    _delete_own(web, linked_accounts="each", **{f"linked:app:{linked['app']['id']}": "delete"})
    assert _reasons(query, linked["member"]["id"]) == ({"deleted"}, {"deleted_by_holder"})


def test_a_wrong_password_deletes_nothing(web, login, linked, query):
    login(web, linked["member"])
    _delete_own(web, current_password="wrong", linked_accounts="delete")
    assert _reasons(query, linked["member"]["id"]) == (set(), set())
    assert query("SELECT deleted_at FROM accounts WHERE id = ?", (linked["member"]["id"],), one=True) == {
        "deleted_at": None}
