"""Kanban boards: access per visibility and share, CRUD flows, validation and IDOR checks."""

from __future__ import annotations

import io
import time

import pytest

from bananawiki.wiki import registry
from bananawiki.wiki.db import connection_scope

from .access_support import only_stored_permissions


def board_id_from(response) -> int:
    assert response.status_code == 302, response.data[:300]
    return int(response.headers["Location"].rstrip("/").rsplit("/", 1)[1])


@pytest.fixture
def board(admin_client):
    """A board the administrator created (private, three default columns)."""
    return board_id_from(admin_client.post("/kanban/create", data={"title": "Roadmap", "description": "Plans"}))


def columns(client, board_id):
    return client.get(f"/api/kanban/{board_id}/state").get_json()["columns"]


def new_ticket(client, column_id, title="Task", **extra):
    response = client.post(f"/api/kanban/columns/{column_id}/tickets", json={"title": title, **extra})
    assert response.status_code == 201, response.get_json()
    return response.get_json()


def as_client(app, login, user):
    other = app.test_client()
    login(other, user)
    return other


def set_settings(db, **values):
    for name, value in values.items():
        db.execute(f"UPDATE site_settings SET {name} = ? WHERE id = 1", (value,))


def share(client, board_id, **data):
    return client.post(f"/kanban/{board_id}/share", data=data)


def restrict(db, user, keys):
    """Individual permissions for *user*: exactly *keys* (and what they imply)."""
    from bananawiki.wiki import permissions

    for key in permissions.sanitize(user["role"], keys):
        db.execute("INSERT INTO user_permissions (user_id, permission_key) VALUES (?, ?)", (user["id"], key))
    db.execute("INSERT INTO user_category_access (user_id, access_type, restricted) VALUES (?, 'read', 0)",
               (user["id"],))
    only_stored_permissions(db, user["id"])


# Who sees and changes a board


def test_new_boards_are_private_to_their_creator(app, admin_client, board, make_user, login):
    assert admin_client.get("/kanban").status_code == 200
    editor = as_client(app, login, make_user("eddie", role="editor"))
    assert editor.get("/kanban").status_code == 200  # members open the list (kanban.view)
    assert editor.get(f"/kanban/{board}").status_code == 404
    assert b"Roadmap" not in editor.get("/kanban").data


def test_members_visibility_opens_a_board_to_every_member(app, admin_client, board, make_user, login):
    editor = as_client(app, login, make_user("eddie", role="editor"))
    user = as_client(app, login, make_user("usr"))
    share(admin_client, board, action="set_visibility", visibility="members")
    assert editor.get(f"/kanban/{board}").status_code == 200 and user.get(f"/kanban/{board}").status_code == 200
    assert b"Roadmap" in user.get("/kanban").data
    share(admin_client, board, action="set_visibility", visibility="private")
    assert user.get(f"/kanban/{board}").status_code == 404


def test_viewers_need_an_edit_share_or_edit_all_to_change_a_board(app, admin_client, db, board, make_user, login):
    share(admin_client, board, action="set_visibility", visibility="members")
    user = as_client(app, login, make_user("usr"))
    editor = as_client(app, login, make_user("eddie", role="editor"))
    column_id = columns(user, board)[0]["id"]
    assert user.post(f"/api/kanban/columns/{column_id}/tickets", json={"title": "x"}).status_code == 403
    # Editors hold kanban.edit_all by default: they change every board they can open.
    assert editor.post(f"/api/kanban/columns/{column_id}/tickets", json={"title": "x"}).status_code == 201


def test_members_create_and_manage_their_own_boards(app, db, make_user, login):
    alice_user = make_user("alice")
    alice = as_client(app, login, alice_user)
    mine = board_id_from(alice.post("/kanban/create", data={"title": "Mine"}))
    assert new_ticket(alice, columns(alice, mine)[0]["id"])["title"] == "Task"
    assert share(alice, mine, action="set_visibility", visibility="members").status_code == 302
    assert db.scalar("SELECT visibility FROM kanban_boards WHERE id = ?", (mine,)) == "members"
    assert alice.post(f"/kanban/{mine}/archive").status_code == 302
    assert alice.post(f"/kanban/{mine}/delete").status_code == 302
    assert db.scalar("SELECT COUNT(*) FROM kanban_boards WHERE id = ?", (mine,)) == 0


def test_create_needs_the_create_permission(app, db, make_user, login):
    user_row = make_user("usr")
    restrict(db, user_row, {"kanban.view"})
    user = as_client(app, login, user_row)
    assert user.get("/kanban").status_code == 200
    assert user.post("/kanban/create", data={"title": "U"}).status_code == 403


def test_own_verbs_can_be_taken_away(app, db, make_user, login):
    owner_row = make_user("owner1")
    owner = as_client(app, login, owner_row)
    mine = board_id_from(owner.post("/kanban/create", data={"title": "Mine"}))
    restrict(db, owner_row, {"kanban.view", "kanban.create"})  # no edit_own, delete_own, share_own
    assert owner.get(f"/kanban/{mine}").status_code == 200
    column_id = columns(owner, mine)[0]["id"]
    assert owner.post(f"/api/kanban/columns/{column_id}/tickets", json={"title": "x"}).status_code == 403
    assert share(owner, mine, action="set_visibility", visibility="members").status_code == 403
    assert owner.post(f"/kanban/{mine}/delete").status_code == 403


def test_delete_all_reaches_boards_one_can_open(app, admin_client, db, board, make_user, login):
    editor_row = make_user("eddie", role="editor")
    restrict(db, editor_row, {"kanban.view", "kanban.delete_all"})
    editor = as_client(app, login, editor_row)
    assert editor.post(f"/kanban/{board}/delete").status_code == 404  # private: not even visible
    share(admin_client, board, action="set_visibility", visibility="members")
    assert editor.post(f"/kanban/{board}/archive").status_code == 302
    assert editor.post(f"/kanban/{board}/delete").status_code == 302


def test_private_board_and_shares(app, admin_client, db, board, make_user, login):
    bob_user = make_user("bob")
    bob = as_client(app, login, bob_user)
    carol = as_client(app, login, make_user("carol"))
    assert bob.get(f"/kanban/{board}").status_code == 404
    share(admin_client, board, action="add_user", user_id=bob_user["id"], access_level="view")
    assert bob.get(f"/kanban/{board}").status_code == 200
    assert carol.get(f"/kanban/{board}").status_code == 404
    column_id = columns(bob, board)[0]["id"]
    assert bob.post(f"/api/kanban/columns/{column_id}/tickets", json={"title": "x"}).status_code == 403
    share(admin_client, board, action="add_user", user_id=bob_user["id"], access_level="edit")
    assert bob.post(f"/api/kanban/columns/{column_id}/tickets", json={"title": "x"}).status_code == 201
    assert db.scalar("SELECT access_level FROM kanban_board_shares WHERE target = ?", (bob_user["id"],)) == "edit"
    share(admin_client, board, action="add_user", user_id=bob_user["id"], access_level="write")  # older name
    assert db.scalar("SELECT access_level FROM kanban_board_shares WHERE target = ?", (bob_user["id"],)) == "edit"
    share(admin_client, board, action="add_role", role="user", access_level="view")
    assert carol.get(f"/kanban/{board}").status_code == 200
    # Only the creator and administrators manage sharing.
    assert share(bob, board, action="set_visibility", visibility="public").status_code == 403


def test_a_personal_share_lists_only_that_board(app, admin_client, board, make_user, login):
    bob_user = make_user("bob")
    bob = as_client(app, login, bob_user)
    other = admin_client.post("/kanban/create", data={"title": "Hidden"})
    share(admin_client, board, action="add_user", user_id=bob_user["id"])
    listing = bob.get("/kanban")
    assert listing.status_code == 200 and b"Roadmap" in listing.data and b"Hidden" not in listing.data
    assert bob.get(f"/kanban/{board_id_from(other)}").status_code == 404


def test_boards_are_shared_with_member_and_editor_roles_only(admin_client, board):
    share(admin_client, board, action="add_role", role="admin")
    share(admin_client, board, action="add_role", role="editor")
    settings = admin_client.get(f"/api/kanban/{board}/settings").get_json()
    assert [s["target"] for s in settings["shares"]] == ["editor"]
    assert settings["shareable_roles"] == ["user", "editor"]


def test_removing_a_role_share_unassigns_those_who_lost_access(app, admin_client, db, board, make_user, login):
    editor = make_user("eddie", role="editor")
    share(admin_client, board, action="add_role", role="editor")
    column_id = columns(admin_client, board)[0]["id"]
    ticket = new_ticket(admin_client, column_id, assignees=[editor["id"]])
    assert [a["id"] for a in ticket["assignees"]] == [editor["id"]]
    share(admin_client, board, action="remove_role", role="editor")
    assert db.scalar("SELECT COUNT(*) FROM kanban_board_shares WHERE board_id = ?", (board,)) == 0
    assert db.scalar("SELECT COUNT(*) FROM kanban_ticket_assignees WHERE ticket_id = ?", (ticket["id"],)) == 0


def test_revert_drops_assignees_who_lost_access(app, admin_client, db, board, make_user, login):
    bob = make_user("bob")
    admin_client.post(f"/kanban/{board}/share", data={"action": "set_visibility", "visibility": "private"})
    admin_client.post(f"/kanban/{board}/share", data={"action": "add_user", "user_id": bob["id"],
                                                        "access_level": "write"})
    ticket = new_ticket(admin_client, columns(admin_client, board)[0]["id"], assignees=[bob["id"]])
    assert [a["id"] for a in ticket["assignees"]] == [bob["id"]]
    target = db.scalar("SELECT MAX(id) FROM kanban_board_history WHERE board_id = ?", (board,))
    admin_client.post(f"/kanban/{board}/share", data={"action": "remove_user", "user_id": bob["id"]})
    assert admin_client.post(f"/kanban/{board}/revert/{target}").status_code == 302
    assert as_client(app, login, bob).get(f"/kanban/{board}").status_code == 404
    assert db.scalar("SELECT COUNT(*) FROM kanban_ticket_assignees WHERE ticket_id = ?", (ticket["id"],)) == 0
    assert db.scalar("SELECT assigned_to FROM kanban_tickets WHERE id = ?", (ticket["id"],)) is None


def test_transfer_unassigns_a_former_owner_who_lost_access(app, db, make_user, login):
    alice_user = make_user("alice", role="editor")
    carol = make_user("carol", role="editor")
    alice = as_client(app, login, alice_user)
    kept = board_id_from(alice.post("/kanban/create", data={"title": "Public"}))
    hidden = board_id_from(alice.post("/kanban/create", data={"title": "Private"}))
    share(alice, kept, action="set_visibility", visibility="members")
    tickets = {board_id: new_ticket(alice, columns(alice, board_id)[0]["id"], assignees=[alice_user["id"]])
               for board_id in (kept, hidden)}
    for board_id in (kept, hidden):
        share(alice, board_id, action="transfer_ownership", user_id=carol["id"])
    assert alice.get(f"/kanban/{hidden}").status_code == 404
    assigned = {board_id: db.column("SELECT user_id FROM kanban_ticket_assignees WHERE ticket_id = ?",
                                    (ticket["id"],)) for board_id, ticket in tickets.items()}
    assert assigned == {kept: [alice_user["id"]], hidden: []}


def test_feature_switch_hides_everything(app, admin_client, board):
    with app.test_request_context(), connection_scope():
        registry.set_enabled("kanban", False)
    assert admin_client.get("/kanban").status_code == 404
    assert admin_client.get(f"/api/kanban/{board}/state").status_code == 404


def test_public_mode_visitors_read_public_boards(app, admin_client, db, board):
    visitor = app.test_client()
    set_settings(db, public_mode=1)
    share(admin_client, board, action="set_visibility", visibility="members")
    assert visitor.get(f"/kanban/{board}").status_code == 302  # members only
    share(admin_client, board, action="set_visibility", visibility="public")
    assert visitor.get(f"/kanban/{board}").status_code == 200
    column_id = columns(visitor, board)[0]["id"]
    ticket = new_ticket(admin_client, column_id)
    assert visitor.get(f"/api/kanban/tickets/{ticket['id']}").status_code == 200
    assert visitor.get(f"/api/kanban/{board}/sync?since=0").status_code == 200
    assert visitor.post(f"/api/kanban/tickets/{ticket['id']}/comments", json={"content": "hi"}).status_code == 401
    set_settings(db, public_mode=0)
    assert visitor.get(f"/kanban/{board}").status_code == 302
    set_settings(db, public_mode=1)
    share(admin_client, board, action="set_visibility", visibility="private")
    assert visitor.get(f"/kanban/{board}").status_code == 302


# Boards, columns, tickets


def test_board_crud_and_validation(admin_client, board, db):
    assert [c["title"] for c in columns(admin_client, board)] == ["To do", "In progress", "Done"]
    assert admin_client.get(f"/kanban/{board}").status_code == 200
    admin_client.post(f"/kanban/{board}/edit", data={"title": "Renamed", "description": "x"})
    assert db.scalar("SELECT title FROM kanban_boards WHERE id = ?", (board,)) == "Renamed"
    admin_client.post(f"/kanban/{board}/edit", data={"title": "x" * 500})
    assert db.scalar("SELECT title FROM kanban_boards WHERE id = ?", (board,)) == "Renamed"
    assert admin_client.post("/kanban/create", data={"title": "  "}).status_code == 302
    assert db.scalar("SELECT COUNT(*) FROM kanban_boards") == 1
    admin_client.post(f"/kanban/{board}/delete")
    assert db.scalar("SELECT COUNT(*) FROM kanban_boards") == 0


def test_columns_and_tickets(admin_client, board, db):
    created = admin_client.post(f"/api/kanban/{board}/columns", json={"title": "Review"})
    assert created.status_code == 201
    review = created.get_json()["id"]
    assert admin_client.post(f"/api/kanban/{board}/columns", json={"title": ""}).status_code == 400
    admin_client.put(f"/api/kanban/columns/{review}", json={"title": "QA"})
    ids = [c["id"] for c in columns(admin_client, board)]
    admin_client.post(f"/api/kanban/{board}/columns/reorder", json={"order": [review, *ids[:-1]]})
    assert [c["title"] for c in columns(admin_client, board)][0] == "QA"

    first = new_ticket(admin_client, review, "One @admin_user +ui !high due:2030-01-02 color:red")
    assert first["title"] == "One" and first["priority"] == "high" and first["labels"] == ["ui"]
    assert first["due_date"] == "2030-01-02" and first["color"] == "#e91e63"
    assert first["assignees"][0]["username"] == "admin_user"
    second = new_ticket(admin_client, review, "Two")
    update = admin_client.put(f"/api/kanban/tickets/{second['id']}",
                              json={"description": "**bold**", "priority": "critical", "labels": "+a b"})
    assert update.status_code == 200 and "<strong>bold</strong>" in update.get_json()["description_html"]
    assert admin_client.put(f"/api/kanban/tickets/{second['id']}", json={"priority": "urgent"}).status_code == 400
    assert admin_client.put(f"/api/kanban/tickets/{second['id']}", json={"color": "red;x"}).status_code == 400
    assert admin_client.put(f"/api/kanban/tickets/{second['id']}", json={"due_date": "soon"}).status_code == 400

    done = ids[2]
    moved = admin_client.post(f"/api/kanban/tickets/{first['id']}/move", json={"column_id": done, "position": 0})
    assert moved.get_json()["columns"] == {str(done): [first["id"]], str(review): [second["id"]]}
    admin_client.post(f"/api/kanban/columns/{review}/tickets/reorder", json={"order": [first["id"], second["id"]]})
    assert db.scalar("SELECT column_id FROM kanban_tickets WHERE id = ?", (first["id"],)) == done
    assert admin_client.delete(f"/api/kanban/tickets/{second['id']}").status_code == 200
    history = admin_client.get(f"/api/kanban/tickets/{first['id']}/history").get_json()
    assert history == []


def test_description_history_and_diff(admin_client, board):
    column_id = columns(admin_client, board)[0]["id"]
    ticket = new_ticket(admin_client, column_id)
    admin_client.put(f"/api/kanban/tickets/{ticket['id']}", json={"description": "<script>x</script> old"})
    admin_client.put(f"/api/kanban/tickets/{ticket['id']}", json={"description": "new"})
    entries = admin_client.get(f"/api/kanban/tickets/{ticket['id']}/history").get_json()
    assert len(entries) == 2
    detail = admin_client.get(f"/api/kanban/history/{entries[0]['id']}").get_json()
    assert "&lt;script&gt;" in detail["diff_html"] and "<script>" not in detail["diff_html"]


def test_description_diff_is_bounded(admin_client, board):
    """A description of one line repeated diffs within the work budget."""
    column_id = columns(admin_client, board)[0]["id"]
    ticket = new_ticket(admin_client, column_id)
    admin_client.put(f"/api/kanban/tickets/{ticket['id']}", json={"description": "ab\n" * 3333})
    admin_client.put(f"/api/kanban/tickets/{ticket['id']}", json={"description": "x\n" + "ab\n" * 3331 + "y"})
    newest = admin_client.get(f"/api/kanban/tickets/{ticket['id']}/history").get_json()[0]
    started = time.monotonic()
    detail = admin_client.get(f"/api/kanban/history/{newest['id']}").get_json()
    assert time.monotonic() - started < 30  # generous: well under a second
    assert "differ too much for a line-by-line comparison" in detail["diff_html"]
    assert '<ins class="diff-add">x</ins>' in detail["diff_html"]
    small = admin_client.put(f"/api/kanban/tickets/{ticket['id']}", json={"description": "x\nab\ny"})
    assert small.status_code == 200
    newest = admin_client.get(f"/api/kanban/tickets/{ticket['id']}/history").get_json()[0]
    detail = admin_client.get(f"/api/kanban/history/{newest['id']}").get_json()
    assert detail["diff_html"].startswith("<span>x</span>\n<span>ab</span>\n<del")


def test_assignees_must_reach_board(app, admin_client, db, board, make_user):
    outsider = make_user("outsider")
    column_id = columns(admin_client, board)[0]["id"]
    ticket = new_ticket(admin_client, column_id, assignees=[outsider["id"]])
    assert ticket["assignees"] == []
    response = admin_client.put(f"/api/kanban/tickets/{ticket['id']}", json={"assignees": [outsider["id"]]})
    assert response.status_code == 400
    admin_client.post(f"/kanban/{board}/share", data={"action": "add_user", "user_id": outsider["id"]})
    response = admin_client.put(f"/api/kanban/tickets/{ticket['id']}", json={"assignees": [outsider["id"]]})
    assert response.status_code == 200
    assert db.scalar("SELECT assigned_to FROM kanban_tickets WHERE id = ?", (ticket["id"],)) == outsider["id"]
    admin_client.post(f"/kanban/{board}/share", data={"action": "remove_user", "user_id": outsider["id"]})
    assert db.scalar("SELECT COUNT(*) FROM kanban_ticket_assignees WHERE ticket_id = ?", (ticket["id"],)) == 0


def test_legacy_single_assignee_is_readable(admin_client, db, board, admin):
    column_id = columns(admin_client, board)[0]["id"]
    ticket = new_ticket(admin_client, column_id)
    db.execute("UPDATE kanban_tickets SET assigned_to = ?, labels = 'a,b' WHERE id = ?", (admin["id"], ticket["id"]))
    card = admin_client.get(f"/api/kanban/{board}/state").get_json()["tickets"][str(ticket["id"])]
    assert card["assignees"] == [{"id": admin["id"], "username": admin["username"]}]
    assert card["labels"] == ["a", "b"]


def test_bulk_actions(admin_client, board, db):
    cols = columns(admin_client, board)
    one = new_ticket(admin_client, cols[0]["id"], "A")
    two = new_ticket(admin_client, cols[0]["id"], "B")
    ids = [one["id"], two["id"]]
    url = f"/api/kanban/{board}/tickets/bulk"
    assert admin_client.post(url, json={"ticket_ids": ids, "action": "priority", "priority": "low"}).get_json() == {"updated": 2}
    admin_client.post(url, json={"ticket_ids": ids, "action": "move", "column_id": cols[2]["id"]})
    assert db.column("SELECT id FROM kanban_tickets WHERE column_id = ? ORDER BY sort_order", (cols[2]["id"],)) == ids
    admin_client.post(url, json={"ticket_ids": ids, "action": "delete"})
    assert db.scalar("SELECT COUNT(*) FROM kanban_tickets") == 0
    response = admin_client.post(f"/api/kanban/{board}/columns/bulk", json={"action": "delete", "column_ids": [cols[1]["id"]]})
    assert response.get_json() == {"updated": 1}


def test_board_order_is_per_user_and_validated(app, admin_client, db, board):
    second = board_id_from(admin_client.post("/kanban/create", data={"title": "Second"}))
    admin_client.post("/api/kanban/board-order", json={"board_ids": [board, 99999, second]})
    rows = db.all("SELECT user_id, board_id FROM kanban_user_board_order ORDER BY sort_order")
    assert [r["board_id"] for r in rows] == [board, second] and all(r["user_id"] for r in rows)
    page = admin_client.get("/kanban").data
    assert page.index(b"Roadmap") < page.index(b"Second")
    assert db.scalar("SELECT list_order_version FROM site_settings") == 0  # not shared with canvas


def test_the_order_shared_under_open_access_is_kept_until_someone_arranges_their_own(app, admin_client, db, board,
                                                                                    make_user, login):
    second = board_id_from(admin_client.post("/kanban/create", data={"title": "Second"}))
    db.execute("UPDATE kanban_boards SET visibility = 'members'")
    db.executemany("INSERT INTO kanban_user_board_order (user_id, board_id, sort_order) VALUES (NULL, ?, ?)",
                   [(second, 0), (board, 1)])
    user_row = make_user("usr")
    user = as_client(app, login, user_row)
    page = user.get("/kanban").data
    assert page.index(b"Second") < page.index(b"Roadmap")
    user.post("/api/kanban/board-order", json={"board_ids": [board, second]})
    page = user.get("/kanban").data
    assert page.index(b"Roadmap") < page.index(b"Second")
    assert db.scalar("SELECT COUNT(*) FROM kanban_user_board_order WHERE user_id IS NULL") == 2  # left as it was
    assert db.scalar("SELECT COUNT(*) FROM kanban_user_board_order WHERE user_id = ?", (user_row["id"],)) == 2


# IDOR


def test_objects_of_hidden_boards_are_unreachable(app, admin_client, db, make_user, login):
    editor_user = make_user("eddie", role="editor")
    editor = as_client(app, login, editor_user)
    private = board_id_from(admin_client.post("/kanban/create", data={"title": "Secret"}))
    admin_client.post(f"/kanban/{private}/share", data={"action": "set_visibility", "visibility": "private"})
    mine = board_id_from(editor.post("/kanban/create", data={"title": "Mine"}))
    secret_column = columns(admin_client, private)[0]["id"]
    ticket = new_ticket(admin_client, secret_column)
    comment = admin_client.post(f"/api/kanban/tickets/{ticket['id']}/comments", json={"content": "psst"}).get_json()
    upload = admin_client.post(f"/api/kanban/tickets/{ticket['id']}/attachments",
                               data={"file": (io.BytesIO(b"hello"), "a.txt")},
                               content_type="multipart/form-data")
    attachment = upload.get_json()["id"]
    history_id = db.scalar("SELECT id FROM kanban_board_history WHERE board_id = ? LIMIT 1", (private,))
    checks = [
        ("get", f"/api/kanban/tickets/{ticket['id']}"),
        ("put", f"/api/kanban/tickets/{ticket['id']}"),
        ("delete", f"/api/kanban/tickets/{ticket['id']}"),
        ("get", f"/api/kanban/tickets/{ticket['id']}/comments"),
        ("get", f"/api/kanban/tickets/{ticket['id']}/attachments"),
        ("get", f"/api/kanban/attachments/{attachment}/download"),
        ("delete", f"/api/kanban/attachments/{attachment}"),
        ("put", f"/api/kanban/comments/{comment['id']}"),
        ("delete", f"/api/kanban/comments/{comment['id']}"),
        ("put", f"/api/kanban/columns/{secret_column}"),
        ("delete", f"/api/kanban/columns/{secret_column}"),
        ("post", f"/api/kanban/columns/{secret_column}/tickets"),
        ("get", f"/api/kanban/{private}/sync"),
        ("get", f"/api/kanban/{private}/activity"),
        ("get", f"/api/embed/kanban/{private}"),
        ("get", f"/kanban/{private}/history"),
        ("get", f"/kanban/{private}/export"),
        ("post", f"/kanban/{private}/revert/{history_id}"),
    ]
    for method, url in checks:
        response = getattr(editor, method)(url, json={"title": "x", "content": "x"})
        assert response.status_code == 404, (method, url, response.status_code)
    # Moving a ticket of the editor's own board into a hidden board's column is refused.
    own_ticket = new_ticket(editor, columns(editor, mine)[0]["id"])
    response = editor.post(f"/api/kanban/tickets/{own_ticket['id']}/move", json={"column_id": secret_column})
    assert response.status_code == 404
    response = editor.post(f"/api/kanban/{mine}/tickets/bulk", json={"ticket_ids": [ticket["id"]], "action": "delete"})
    assert response.status_code == 404
    assert db.scalar("SELECT COUNT(*) FROM kanban_tickets WHERE id = ?", (ticket["id"],)) == 1


def test_comment_permissions(app, admin_client, db, board, make_user, login):
    share(admin_client, board, action="set_visibility", visibility="members")
    reader = as_client(app, login, make_user("reader"))
    column_id = columns(admin_client, board)[0]["id"]
    ticket = new_ticket(admin_client, column_id)
    own = reader.post(f"/api/kanban/tickets/{ticket['id']}/comments", json={"content": "mine"})
    assert own.status_code == 201
    theirs = admin_client.post(f"/api/kanban/tickets/{ticket['id']}/comments", json={"content": "admin"}).get_json()
    assert reader.put(f"/api/kanban/comments/{theirs['id']}", json={"content": "x"}).status_code == 403
    assert reader.put(f"/api/kanban/comments/{own.get_json()['id']}", json={"content": "edited"}).status_code == 200
    assert reader.post(f"/api/kanban/tickets/{ticket['id']}/comments", json={"content": "x" * 2001}).status_code == 400
    assert admin_client.delete(f"/api/kanban/comments/{own.get_json()['id']}").status_code == 200


def test_due_today_is_today_where_the_site_is(app, db, monkeypatch):
    """Just after midnight in Rome it is still yesterday in UTC: ``due:today`` made a ticket that was overdue at once."""
    from datetime import UTC, datetime

    from bananawiki.wiki.features.kanban import fields

    db.execute("UPDATE site_settings SET timezone = 'Europe/Rome' WHERE id = 1")
    monkeypatch.setattr(fields, "utcnow", lambda: datetime(2027, 1, 1, 23, 30, tzinfo=UTC))
    with app.test_request_context(), connection_scope():
        assert fields.parse_shorthand("Pay due:today").due_date == "2027-01-02"
        assert fields.parse_shorthand("Pay due:tomorrow").due_date == "2027-01-03"
