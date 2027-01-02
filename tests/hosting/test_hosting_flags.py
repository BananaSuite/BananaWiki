"""Internal flags and names of the portal's accounts, which only its administrators see (hosting/flags.py)."""

from __future__ import annotations

import re

import pytest

from .hosting_support import PASSWORD


@pytest.fixture
def boss(web, make_account, login):
    """An administrator signed in on *web*."""
    admin = make_account("boss", admin=True)
    login(web, admin)
    return admin


def make_flag(web, query, name="Staff", color="info", description="Works with us") -> int:
    response = web.post("/admin/flags/create", data={"name": name, "color": color, "description": description})
    assert response.status_code == 302, response.get_data(as_text=True)
    return query("SELECT id FROM hosting_flags WHERE name = ?", (name,), one=True)["id"]


def give(web, account, *flags: int, shown: tuple[int, ...] = (), new: str = ""):
    return web.post(f"/admin/accounts/{account['id']}/flags", data={
        "flags": [str(flag) for flag in flags], "shown_flags": [str(flag) for flag in {*flags, *shown}], "new_flag": new})


def name(web, account, text: str):
    return web.post(f"/admin/accounts/{account['id']}/flags", data={"internal_name": text})


def name_of(query, account) -> str | None:
    row = query("SELECT name FROM hosting_account_names WHERE account_id = ?", (account["id"],), one=True)
    return row and row["name"]


def flags_of(query, account) -> list[str]:
    return [row["name"] for row in query(
        "SELECT f.name FROM hosting_flags f JOIN hosting_account_flags h ON h.flag_id = f.id WHERE h.account_id = ? "
        "ORDER BY f.name", (account["id"],))]


def test_only_administrators_reach_the_flags(portal, web, boss, make_account, login, query):
    user, flag = make_account(), make_flag(web, query)
    member = portal.test_client()
    login(member, user)
    for path in ("/admin/flags", f"/admin/flags/{flag}", f"/admin/accounts?flag={flag}"):
        assert member.get(path).status_code == 403, path
        assert "/login" in portal.test_client().get(path).headers["Location"], path
    for path in ("/admin/flags/create", f"/admin/flags/{flag}/edit", f"/admin/flags/{flag}/delete",
                 f"/admin/accounts/{user['id']}/flags"):
        response = member.post(path, data={"name": "Mine", "color": "danger", "flags": str(flag), "new_flag": "Mine"})
        assert response.status_code == 403, path
    assert [row["name"] for row in query("SELECT name FROM hosting_flags")] == ["Staff"] and not flags_of(query, user)


def test_flags_are_created_changed_and_deleted(web, boss, make_account, query):
    user, flag = make_account("user_one"), make_flag(web, query)
    give(web, user, flag)
    assert web.post("/admin/flags/create", data={"name": "staff", "color": "neutral"}).status_code == 400
    refused = web.post(f"/admin/flags/{flag}/edit", data={"name": "Insider", "color": "purple"})
    assert refused.status_code == 400 and 'value="Insider"' in refused.get_data(as_text=True)
    web.post(f"/admin/flags/{flag}/edit", data={"name": "Insider", "color": "warning", "description": "Known"})
    assert flags_of(query, user) == ["Insider"]
    page = web.get("/admin/flags").get_data(as_text=True)
    assert "Insider" in page and "badge--warning" in page and f"/admin/accounts?flag={flag}" in page
    assert "1 account has this flag" in web.get(f"/admin/flags/{flag}").get_data(as_text=True)
    web.post(f"/admin/flags/{flag}/delete")
    assert query("SELECT * FROM hosting_flags") == query("SELECT * FROM hosting_account_flags") == []
    assert query("SELECT reason, subject_id FROM hosting_events WHERE action = 'account.flags.removed'", one=True) == {
        "reason": "Insider", "subject_id": user["id"]}
    assert web.get(f"/admin/flags/{flag}").status_code == web.post(f"/admin/flags/{flag}/edit").status_code == 404


def test_an_account_has_several_flags_and_its_log_says_who_gave_them(web, boss, make_account, query):
    user = make_account("user_one")
    staff, partner = make_flag(web, query), make_flag(web, query, "Partner", "warning")
    give(web, user, staff, partner, new="To check")
    assert flags_of(query, user) == ["Partner", "Staff", "To check"]
    give(web, user, partner, shown=(staff,))
    assert flags_of(query, user) == ["Partner", "To check"], "a flag the form did not show stays"
    give(web, user, partner)
    log = query("SELECT action, reason, actor_id FROM hosting_events WHERE action LIKE 'account.flags.%' ORDER BY id")
    assert [tuple(row.values()) for row in log] == [
        ("account.flags.added", "Partner, Staff, To check", boss["id"]), ("account.flags.removed", "Staff", boss["id"])]
    page = web.get(f"/admin/accounts/{user['id']}").get_data(as_text=True)
    assert len(re.findall(r'name="flags" value="\d+" checked', page)) == 2
    assert "Internal flags added" in page and "Internal flags removed" in page


def test_the_list_shows_and_filters_by_flag(web, boss, make_account, query):
    users = [make_account(name) for name in ("user_one", "user_two", "user_three")]
    assert 'name="flag"' not in web.get("/admin/accounts").get_data(as_text=True)
    staff, partner = make_flag(web, query), make_flag(web, query, "Partner")
    give(web, users[0], staff, partner)
    give(web, users[1], partner)

    def listed(filter_: str) -> set[str]:
        page = web.get(f"/admin/accounts{filter_}").get_data(as_text=True)
        return set(re.findall(r'/admin/accounts/[a-z0-9]+">(\w+)</a>', page))

    everyone = {"boss", "user_one", "user_two", "user_three"}
    assert listed("") == listed("?flag=bogus") == everyone
    assert listed(f"?flag={staff}") == {"user_one"} and listed(f"?flag={partner}") == {"user_one", "user_two"}
    assert listed("?flag=none") == {"boss", "user_three"} and listed("?flag=999") == set()
    page = web.get("/admin/accounts").get_data(as_text=True)
    assert page.count('title="Works with us">Staff</span>') == 1


def test_an_account_has_a_name_with_or_without_flags(web, boss, make_account, query):
    user, other = make_account("user_one"), make_account("user_two")
    make_account("user_three")
    name(web, user, " Luca  Rossi ")
    assert name_of(query, user) == "Luca Rossi" and flags_of(query, user) == []
    web.post(f"/admin/accounts/{other['id']}/flags", data={"new_flag": "Friends", "internal_name": "Antonio"})
    assert name_of(query, other) == "Antonio" and flags_of(query, other) == ["Friends"]
    give(web, other)
    assert name_of(query, other) == "Antonio", "a form without the field leaves the name alone"
    page = web.get("/admin/accounts").get_data(as_text=True)
    assert "Luca Rossi" in page and "Antonio" in page
    unknown = web.get("/admin/accounts?flag=none").get_data(as_text=True)
    assert "user_three" in unknown and "user_one" not in unknown and "user_two" not in unknown
    web.post(f"/admin/accounts/{user['id']}/flags", data={"new_flag": "Staff", "internal_name": "x" * 101})
    assert name_of(query, user) == "Luca Rossi" and flags_of(query, user) == []
    name(web, user, "")
    assert name_of(query, user) is None
    log = query("SELECT subject_id, reason FROM hosting_events WHERE action = 'account.internal_name.changed'")
    assert [row["subject_id"] for row in log] == [user["id"], other["id"], user["id"]]
    assert {row["reason"] for row in log} == {""}, "the log outlives the account: it never has the name"


def test_the_account_never_learns_of_its_flags(portal, web, boss, make_account, login, query):
    user = make_account("user_one")
    give(web, user, new="<i>Suspicious</i>")
    name(web, user, "<i>Luca Rossi</i>")
    for path in ("/admin/accounts", f"/admin/accounts/{user['id']}"):
        page = web.get(path).get_data(as_text=True)
        assert "&lt;i&gt;Luca Rossi" in page and "<i>Luca" not in page, path
    for path in ("/admin/flags", "/admin/accounts", f"/admin/accounts/{user['id']}"):
        page = web.get(path).get_data(as_text=True)
        assert "&lt;i&gt;Suspicious" in page and "<i>Suspicious" not in page, path
    member = portal.test_client()
    login(member, user)
    exported = member.post("/account/export", data={"current_password": PASSWORD})
    assert exported.status_code == 200 and b"user_one" in exported.data
    for body in (exported.data, *(member.get(path).data for path in ("/account", "/dashboard", "/account/wikis"))):
        assert not any(text in body for text in (b"Suspicious", b"Luca Rossi", b"Internal information"))


def test_a_merge_moves_the_flags_and_a_deletion_drops_them(portal, web, boss, make_account, query):
    old, new, gone = make_account("old_one"), make_account("new_one"), make_account("gone_one")
    for account, flags in ((old, ("Staff", "Partner")), (new, ("Partner",)), (gone, ("Staff",))):
        for flag in flags:
            give(web, account, new=flag)
    name(web, old, "Luca")
    name(web, gone, "Antonio")
    web.post("/admin/merge-accounts", data={"source_username": "old_one", "target_username": "new_one"})
    assert flags_of(query, new) == ["Partner", "Staff"] and flags_of(query, old) == []
    assert name_of(query, new) == "Luca" and name_of(query, old) is None
    with portal.test_request_context("/"):
        from bananawiki.hosting import accounts

        accounts.delete(gone["id"])
    assert query("SELECT deleted_at FROM accounts WHERE id = ?", (gone["id"],), one=True)["deleted_at"]
    assert flags_of(query, gone) == [], "the row kept for a deleted account has none"
    assert name_of(query, gone) is None
    assert web.post(f"/admin/accounts/{gone['id']}/flags", data={"new_flag": "x"}).status_code == 404
    assert 'name="new_flag"' not in web.get(f"/admin/accounts/{gone['id']}").get_data(as_text=True)
