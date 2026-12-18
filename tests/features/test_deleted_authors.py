"""Edits by a deleted account stay, credited to a deleted account rather than to the wiki itself."""

from bananawiki.wiki import accounts
from bananawiki.wiki.db import connection_scope
from bananawiki.wiki.features.pages import service


def _page_by(app, user, title="Field notes"):
    with app.test_request_context("/"), connection_scope():
        return service.create(title, "Written by a member.", author_id=user["id"])


def _delete(app, user):
    with app.test_request_context("/"), connection_scope():
        accounts.delete(user)


def test_a_deleted_authors_page_and_history_name_a_deleted_account(app, admin_client, make_user):
    member = make_user("member1")
    page = _page_by(app, member)
    _delete(app, member)
    view = admin_client.get(f"/page/{page['slug']}").get_data(as_text=True)
    assert "Last edited by <strong>Deleted account</strong>" in view
    assert "Last edited automatically" not in view
    history = admin_client.get(f"/page/{page['slug']}/history").get_data(as_text=True)
    assert "Deleted account" in history
    with app.test_request_context("/"), connection_scope():
        entry_id = service.history(page["id"])[0]["id"]
    entry = admin_client.get(f"/page/{page['slug']}/history/{entry_id}").get_data(as_text=True)
    assert "Saved by <strong>Deleted account</strong>" in entry
    dashboard = admin_client.get("/admin/dashboard").get_data(as_text=True)
    assert "· Deleted account</span>" in dashboard


def test_an_edit_by_the_wiki_itself_is_still_automatic(app, admin_client):
    with app.test_request_context("/"), connection_scope():
        page = service.create("Made by the wiki", "Imported.", author_id=None)
    view = admin_client.get(f"/page/{page['slug']}").get_data(as_text=True)
    assert "Last edited automatically" in view and "Deleted account" not in view


def test_a_later_edit_names_its_own_author(app, admin_client, admin, make_user):
    member = make_user("member2")
    page = _page_by(app, member, "Shared notes")
    _delete(app, member)
    with app.test_request_context("/"), connection_scope():
        service.update(service.get_by_slug(page["slug"]), content="Updated by the admin.", author_id=admin["id"])
    view = admin_client.get(f"/page/{page['slug']}").get_data(as_text=True)
    assert "admin_user" in view and "Last edited by <strong>Deleted account</strong>" not in view
