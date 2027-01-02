"""Internal flags and names of accounts, which only administrators see (admin/flags.py, core/flags.py)."""

from __future__ import annotations

import io
import json
import re
import zipfile

import pytest

from bananawiki.core.flags import MAX_ACCOUNT_NAME, MAX_DESCRIPTION, MAX_FLAGS, MAX_NAME

from .people_support import publish


def make_flag(client, db, name="Staff", color="info", description="Works with us") -> int:
    response = client.post("/admin/flags", data={"name": name, "color": color, "description": description})
    assert response.status_code == 302, response.get_data(as_text=True)
    return db.scalar("SELECT id FROM internal_flags WHERE name = ?", (name,))


def give(client, user, *flags: int, shown: tuple[int, ...] = (), new: str = ""):
    return client.post(f"/admin/users/{user['id']}/flags", data={
        "flags": [str(flag) for flag in flags], "shown_flags": [str(flag) for flag in {*flags, *shown}], "new_flag": new})


def name(client, user, text: str):
    return client.post(f"/admin/users/{user['id']}/flags", data={"internal_name": text})


def name_of(db, user) -> str | None:
    return db.scalar("SELECT name FROM user_internal_names WHERE user_id = ?", (user["id"],))


def flags_of(db, user) -> list[str]:
    return db.column("SELECT f.name FROM internal_flags f JOIN user_internal_flags h ON h.flag_id = f.id "
                     "WHERE h.user_id = ? ORDER BY f.name", (user["id"],))


def audit(db, action: str) -> list[dict]:
    return [json.loads(row) for row in db.column("SELECT details FROM audit_log WHERE action = ? ORDER BY id", (action,))]


# Who may


def test_only_administrators_reach_the_flags(app, client, admin_client, make_user, login, db):
    bob, flag = make_user("bob", role="editor"), make_flag(admin_client, db)
    member = app.test_client()
    for signed_in in (False, True):
        if signed_in:
            login(member, bob)
        refused = 403 if signed_in else 302  # to the sign-in page
        for path in ("/admin/flags", f"/admin/flags/{flag}"):
            assert member.get(path).status_code == refused, path
        for path in ("/admin/flags", f"/admin/flags/{flag}", f"/admin/flags/{flag}/delete",
                     f"/admin/users/{bob['id']}/flags"):
            response = member.post(path, data={"name": "Mine", "color": "danger", "flags": str(flag), "new_flag": "Mine"})
            assert response.status_code == refused, path
    assert db.column("SELECT name FROM internal_flags") == ["Staff"] and flags_of(db, bob) == []


def test_any_administrator_may_flag_any_account(app, make_user, login, db):
    """A flag changes nothing about an account, so the hierarchy that protects owners does not apply."""
    owner, peer = make_user("the_owner", role="owner"), make_user("peer", role="admin")
    plain = make_user("plain_admin", role="admin")
    client = app.test_client()
    login(client, plain)
    for target in (owner, peer, plain):
        page = client.get(f"/admin/users/{target['id']}").get_data(as_text=True)
        assert 'name="new_flag"' in page
        assert give(client, target, new="Team").status_code == 302
        assert flags_of(db, target) == ["Team"]
    assert db.scalar("SELECT COUNT(*) FROM internal_flags") == 1, "the same name is the same flag"


# The flags


def test_flags_are_created_changed_and_deleted(admin_client, make_user, db):
    bob = make_user("bob")
    response = admin_client.post("/admin/flags", data={"name": "  Internal   member ", "color": "success"})
    assert response.status_code == 302
    flag = db.one("SELECT * FROM internal_flags")
    assert (flag["name"], flag["color"], flag["description"]) == ("Internal member", "success", "")
    give(admin_client, bob, flag["id"])
    admin_client.post(f"/admin/flags/{flag['id']}", data={"name": "Insider", "color": "warning", "description": "Known"})
    assert flags_of(db, bob) == ["Insider"], "a renamed flag stays on its accounts"
    page = admin_client.get("/admin/flags").get_data(as_text=True)
    assert "Insider" in page and "badge--warning" in page and f"/admin/users?flag={flag['id']}" in page
    assert "1 account has this flag" in admin_client.get(f"/admin/flags/{flag['id']}").get_data(as_text=True)
    admin_client.post(f"/admin/flags/{flag['id']}/delete")
    assert db.scalar("SELECT COUNT(*) FROM internal_flags") == 0
    assert db.scalar("SELECT COUNT(*) FROM user_internal_flags") == 0
    assert admin_client.get(f"/admin/flags/{flag['id']}").status_code == 404
    assert admin_client.post(f"/admin/flags/{flag['id']}/delete").status_code == 404
    assert [entry["name"] for entry in audit(db, "flag.created")] == ["Internal member"]
    assert audit(db, "flag.updated") == [{"name": "Insider", "previous_name": "Internal member",
                                          "changed": "name, description, color"}]
    assert audit(db, "flag.deleted") == [{"name": "Insider", "holders": 1}]


@pytest.mark.parametrize("sent", [
    {"name": "  ", "color": "neutral"}, {"name": "x" * (MAX_NAME + 1), "color": "neutral"},
    {"name": "Fine", "color": "purple"}, {"name": "Fine"},
    {"name": "Fine", "color": "neutral", "description": "x" * (MAX_DESCRIPTION + 1)}, {"name": "sTAFF", "color": "neutral"},
])
def test_a_refused_flag_changes_nothing_and_keeps_what_was_typed(admin_client, db, sent):
    make_flag(admin_client, db)
    other = make_flag(admin_client, db, "Partner")
    before = db.all("SELECT * FROM internal_flags ORDER BY id")
    for path in ("/admin/flags", f"/admin/flags/{other}"):
        response = admin_client.post(path, data=sent)
        assert response.status_code == 400, path
        if sent["name"].strip():
            assert f'value="{sent["name"]}"' in response.get_data(as_text=True)
    assert db.all("SELECT * FROM internal_flags ORDER BY id") == before


def test_a_flag_keeps_its_own_name_in_other_capitals(admin_client, db):
    flag = make_flag(admin_client, db)
    assert admin_client.post(f"/admin/flags/{flag}", data={"name": "STAFF", "color": "info"}).status_code == 302
    assert db.scalar("SELECT name FROM internal_flags") == "STAFF"


def test_the_number_of_flags_is_limited(admin_client, make_user, db):
    bob = make_user("bob")
    db.executemany("INSERT INTO internal_flags (name) VALUES (?)", [(f"Flag {n}",) for n in range(MAX_FLAGS)])
    assert admin_client.post("/admin/flags", data={"name": "One more", "color": "neutral"}).status_code == 400
    first = db.scalar("SELECT MIN(id) FROM internal_flags")
    give(admin_client, bob, first, new="One more")
    assert flags_of(db, bob) == [], "a refused new flag leaves the whole form undone"
    assert db.scalar("SELECT COUNT(*) FROM internal_flags") == MAX_FLAGS


# The flags of an account


def test_an_account_has_several_flags(admin_client, make_user, db):
    bob = make_user("bob")
    staff, partner = make_flag(admin_client, db), make_flag(admin_client, db, "Partner", "warning")
    give(admin_client, bob, staff, partner, new="To check")
    assert flags_of(db, bob) == ["Partner", "Staff", "To check"]
    page = admin_client.get(f"/admin/users/{bob['id']}").get_data(as_text=True)
    assert len(re.findall(r'name="flags" value="\d+" checked', page)) == 3
    give(admin_client, bob, partner, shown=(staff,))
    assert flags_of(db, bob) == ["Partner", "To check"], "a flag the form did not show stays"
    assert audit(db, "user.flags_changed") == [
        {"username": "bob", "added": "Partner, Staff, To check"}, {"username": "bob", "removed": "Staff"}]


def test_sending_the_same_or_unknown_flags_changes_nothing(admin_client, make_user, db):
    bob, staff = make_user("bob"), make_flag(admin_client, db)
    give(admin_client, bob, staff)
    give(admin_client, bob, staff, new="staff")
    admin_client.post(f"/admin/users/{bob['id']}/flags", data={"flags": [str(staff), "999", "x", "²", "-1", "9" * 30]})
    assert flags_of(db, bob) == ["Staff"] and len(audit(db, "user.flags_changed")) == 1
    assert db.column("SELECT name FROM internal_flags") == ["Staff"]
    assert admin_client.post("/admin/users/nobody/flags", data={"new_flag": "x"}).status_code == 404


def test_the_list_shows_and_filters_by_flag(admin_client, make_user, db):
    bob, carol, dave = make_user("bob"), make_user("carol"), make_user("dave")
    assert "Internal information</th>" not in admin_client.get("/admin/users").get_data(as_text=True)
    staff, partner = make_flag(admin_client, db), make_flag(admin_client, db, "Partner")
    give(admin_client, bob, staff, partner)
    give(admin_client, carol, partner)

    def listed(query: str) -> set[str]:
        page = admin_client.get(f"/admin/users?{query}").get_data(as_text=True)
        return {name for name in ("bob", "carol", "dave") if f">{name}</a>" in page}

    assert listed("") == listed("flag=bogus") == {"bob", "carol", "dave"}
    assert listed(f"flag={staff}") == {"bob"} and listed(f"flag={partner}") == {"bob", "carol"}
    assert listed("flag=none") == {"dave"} and listed(f"flag={partner}&q=car") == {"carol"}
    page = admin_client.get("/admin/users").get_data(as_text=True)
    assert page.count('title="Works with us">Staff</span>') == 1 and page.count(">Partner</span>") == 2
    assert dave["username"] in page


def test_names_and_descriptions_are_escaped(admin_client, make_user, db):
    bob, nasty = make_user("bob"), '<b>"x"</b>'
    flag = make_flag(admin_client, db, nasty, description=nasty)
    give(admin_client, bob, flag)
    publish(db, bob)
    for path in ("/admin/flags", f"/admin/flags/{flag}", "/admin/users", f"/admin/users/{bob['id']}", "/users/bob"):
        page = admin_client.get(path).get_data(as_text=True)
        assert nasty not in page and "&lt;b&gt;" in page, path


# The internal name


def test_an_account_has_a_name_with_or_without_flags(admin_client, make_user, db):
    bob, carol = make_user("bob"), make_user("carol")
    name(admin_client, bob, "  Luca,  from the school ")
    assert name_of(db, bob) == "Luca, from the school" and flags_of(db, bob) == []
    admin_client.post(f"/admin/users/{carol['id']}/flags", data={"new_flag": "Friends", "internal_name": "Antonio"})
    assert name_of(db, carol) == "Antonio" and flags_of(db, carol) == ["Friends"]
    page = admin_client.get(f"/admin/users/{carol['id']}").get_data(as_text=True)
    assert 'name="internal_name" type="text" value="Antonio"' in page and "Friends</span> Antonio" in page
    give(admin_client, carol)
    assert name_of(db, carol) == "Antonio", "a form without the field leaves the name alone"
    name(admin_client, bob, "Luca R.")
    name(admin_client, bob, "Luca R.")
    name(admin_client, bob, "  ")
    assert name_of(db, bob) is None
    assert audit(db, "user.internal_name_changed") == [{"username": who} for who in ("bob", "carol", "bob", "bob")]
    logged = "".join(db.column("SELECT details FROM audit_log"))
    assert "Luca" not in logged and "Antonio" not in logged, "the log outlives the account: it never has the name"


def test_a_name_that_is_too_long_leaves_the_form_undone(admin_client, make_user, db):
    bob = make_user("bob")
    name(admin_client, bob, "Luca")
    admin_client.post(f"/admin/users/{bob['id']}/flags", data={
        "new_flag": "Friends", "internal_name": "x" * (MAX_ACCOUNT_NAME + 1)})
    assert name_of(db, bob) == "Luca" and flags_of(db, bob) == []
    assert db.scalar("SELECT COUNT(*) FROM internal_flags") == 0


def test_the_list_finds_people_by_their_internal_name(admin_client, make_user, db):
    bob, carol = make_user("bob"), make_user("carol")
    make_user("dave")
    name(admin_client, bob, "Luca 100% <b>")

    def listed(query: str) -> set[str]:
        page = admin_client.get(f"/admin/users?{query}").get_data(as_text=True)
        assert "<b>" not in page
        return {user for user in ("bob", "carol", "dave") if f">{user}</a>" in page}

    assert "Luca 100% &lt;b&gt;" in admin_client.get("/admin/users").get_data(as_text=True)
    assert listed("q=luca") == listed("q=100%25") == listed("q=bob") == {"bob"} and listed("q=_") == set()
    give(admin_client, carol, new="Friends")
    assert listed("flag=none") == {"dave"}, "neither a flag nor a name"


# Nobody else learns of them


def test_members_never_see_flags(app, admin_client, make_user, login, db):
    bob, carol = make_user("bob"), make_user("carol", role="editor")
    give(admin_client, bob, new="Suspicious")
    name(admin_client, bob, "Luca Rossi")
    publish(db, bob)
    for shown in ("Suspicious", "Luca Rossi"):
        assert shown in admin_client.get("/users/bob").get_data(as_text=True)
    for viewer in (bob, carol):
        client = app.test_client()
        login(client, viewer)
        for path in ("/users/bob", "/users", "/settings", "/settings/privacy", "/"):
            page = client.get(path, follow_redirects=True).get_data(as_text=True)
            assert not any(text in page for text in ("Suspicious", "Luca Rossi", "Internal information")), (
                viewer["username"], path)
        assert b"Luca Rossi" not in _export(client)


def test_an_administrator_viewing_as_a_member_sees_what_the_member_sees(app, make_user, login, db):
    boss, bob = make_user("boss", role="admin", is_superuser=1), make_user("bob")
    client = app.test_client()
    login(client, boss)
    give(client, bob, new="Suspicious")
    name(client, bob, "Luca Rossi")
    publish(db, bob)
    client.post(f"/admin/users/{bob['id']}/impersonate")
    page = client.get("/users/bob").get_data(as_text=True)
    assert "Suspicious" not in page and "Luca Rossi" not in page
    assert client.get("/admin/flags").status_code == 403


def _export(client) -> bytes:
    with zipfile.ZipFile(io.BytesIO(client.get("/settings/export").data)) as archive:
        return b"".join(name.encode() + archive.read(name) for name in archive.namelist())


@pytest.mark.parametrize("delete_source", ["1", ""])
def test_a_merge_moves_flags_without_telling_the_account(app, make_user, login, db, delete_source):
    """What a merge moved is in the account's own data export: the flags must not be counted there."""
    from bananawiki.wiki.features.users import merge

    from .people_support import in_app

    boss, old, new = make_user("boss", role="owner"), make_user("old"), make_user("new")
    client = app.test_client()
    login(client, boss)
    give(client, old, new="Suspicious")
    give(client, old, new="Partner")
    give(client, new, new="Partner")
    name(client, old, "Luca Rossi")
    in_app(app, lambda: merge.execute(old, new, boss, delete_source=bool(delete_source)))
    assert flags_of(db, new) == ["Partner", "Suspicious"]
    assert db.scalar("SELECT COUNT(*) FROM user_internal_flags") == 2, "none stays with a locked source"
    assert db.all("SELECT * FROM user_internal_names") == [{"user_id": new["id"], "name": "Luca Rossi"}]
    member = app.test_client()
    login(member, new)
    exported = _export(member)
    assert b"account_merge_logs" in exported
    assert b"Suspicious" not in exported and b"internal_" not in exported and b"Luca" not in exported


def test_a_merged_account_keeps_its_own_name(app, admin_client, make_user, db):
    from bananawiki.wiki.features.admin import flags

    from .people_support import in_app

    old, new = make_user("old"), make_user("new")
    name(admin_client, old, "Luca")
    name(admin_client, new, "Luca Rossi")
    in_app(app, lambda: flags.store.move(old["id"], new["id"]))
    assert name_of(db, new) == "Luca Rossi" and name_of(db, old) is None


def test_deleting_an_account_takes_its_flags_along(admin_client, make_user, db):
    bob = make_user("bob")
    give(admin_client, bob, new="Staff")
    name(admin_client, bob, "Luca")
    admin_client.post(f"/admin/users/{bob['id']}/edit", data={"action": "delete"})
    assert db.scalar("SELECT COUNT(*) FROM user_internal_flags") == 0
    assert db.scalar("SELECT COUNT(*) FROM user_internal_names") == 0
    assert db.column("SELECT name FROM internal_flags") == ["Staff"]
