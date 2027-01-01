"""An account's accounts in the wikis and apps, made and managed from its page on the portal."""

import base64

import pytest

from .agent_fakes import make_runtime, make_spec, provision
from .hosting_support import csrf_token


@pytest.fixture
def people(make_account):
    return {"admin": make_account("chief", admin=True), "jane": make_account("jane", email="jane@example.org",
                                                                             email_verified_at="2026-01-01 00:00:00")}


@pytest.fixture
def git(people, make_app):
    return make_app(people["admin"], "BananaGit", homepage="https://git.example.org/")


def _auth(app):
    raw = f"{app['client_id']}:{app['secret']}".encode()
    return {"Authorization": "Basic " + base64.b64encode(raw).decode()}


def _poll(web, app, scope=""):
    return web.get("/oauth/accounts/tasks" + (f"?scope={scope}" if scope else ""), headers=_auth(app))


def _answer(web, app, task, **answer):
    return web.post(f"/oauth/accounts/tasks/{task['id']}", json=answer, headers=_auth(app))


def _user(name="jane", **extra):
    return {"id": "7", "username": name, "has_password": False, "is_admin": False, "blocker": "", **extra}


def _page(web, account):
    return web.get(f"/admin/accounts/{account['id']}").get_data(as_text=True)


@pytest.fixture
def app_side(portal):
    """The app's own client: its calls carry credentials, never a portal session."""
    return portal.test_client()


@pytest.fixture
def connected_git(web, login, people, git, app_side):
    """jane has the BananaGit account ``jane``, made from the portal."""
    _poll(app_side, git)
    login(web, people["admin"])
    web.post(f"/admin/accounts/{people['jane']['id']}/connected/apps/{git['id']}", data={"username": "jane"})
    task = _poll(app_side, git).get_json()["tasks"][0]
    assert _answer(app_side, git, task, status="done", user=_user()).status_code == 200
    return git


# Apps


def test_an_administrator_creates_an_account_in_an_app(web, login, people, git, app_side, query):
    jane = people["jane"]
    assert _poll(app_side, git).get_json() == {"tasks": []}
    login(web, people["admin"])
    page = _page(web, jane)
    assert f'data-dialog-open="create-{git["id"]}"' in page and 'name="similar" value="1" checked' in page
    response = web.post(f"/admin/accounts/{jane['id']}/connected/apps/{git['id']}",
                        data={"username": "jane.git", "similar": "1"})
    assert response.status_code == 302 and response.location.endswith("#connected")
    task, = _poll(app_side, git).get_json()["tasks"]
    assert {key: task[key] for key in ("action", "account_id", "portal_username", "username", "similar")} == {
        "action": "create", "account_id": jane["id"], "portal_username": "jane", "username": "jane.git", "similar": True}
    assert "email" not in task, "the app did not ask for addresses"
    assert "Creating jane.git" in _page(web, jane)
    assert _answer(app_side, git, task, status="done", user=_user("jane.git2")).get_json() == {"ok": True}
    page = _page(web, jane)
    assert "jane.git2" in page and "No password" in page and "Creating" not in page
    row = query("SELECT * FROM hosting_events WHERE action = 'connected.created'", one=True)
    assert row["subject_id"] == jane["id"] and row["actor_id"] == people["admin"]["id"]
    assert row["reason"] == "BananaGit: jane.git2"
    assert query("SELECT COUNT(*) AS n FROM hosting_oauth_app_grants", one=True)["n"] == 0, "jane still consents herself"
    assert _poll(app_side, git).get_json() == {"tasks": []}


def test_the_person_is_told_when_asked(web, login, people, git, school, app_side):
    from bananawiki.hosting import email

    _poll(app_side, git)
    login(web, people["admin"])
    jane = people["jane"]
    with email.capture_outbox() as sent:
        web.post(f"/admin/accounts/{jane['id']}/connected/apps/{git['id']}", data={"username": "jane", "notify": "1"})
        assert sent == [], "nothing is made yet"
        task = _poll(app_side, git).get_json()["tasks"][0]
        assert _answer(app_side, git, task, status="done", user=_user("jane.git")).status_code == 200
        _add(web, jane, wiki="school", username="jane_wiki", notify="1")
    assert [(message.to, message.subject) for message in sent] == [
        ("jane@example.org", "You have an account in BananaGit"), ("jane@example.org", "You have an account in school")]
    assert "created the account jane.git for you in BananaGit. Open it with SSO" in sent[0].text
    assert sent[0].action_url == "https://git.example.org/" and "jane_wiki" in sent[1].text


def test_an_answer_may_come_twice(web, people, connected_git, app_side, query):
    task = query("SELECT * FROM hosting_app_account_tasks", one=True)
    assert _answer(app_side, connected_git, task, status="done", user=_user()).status_code == 200
    assert query("SELECT COUNT(*) AS n FROM hosting_events WHERE action = 'connected.created'", one=True)["n"] == 1


def test_the_address_goes_only_to_apps_that_ask(web, login, people, git, app_side):
    _poll(app_side, git, "email")
    login(web, people["admin"])
    web.post(f"/admin/accounts/{people['jane']['id']}/connected/apps/{git['id']}", data={"username": "jane"})
    assert _poll(app_side, git, "profile email").get_json()["tasks"][0]["email"] == "jane@example.org"
    assert "email" not in _poll(app_side, git).get_json()["tasks"][0]


def test_a_taken_name_offers_the_free_one(web, login, people, git, app_side):
    _poll(app_side, git)
    login(web, people["admin"])
    web.post(f"/admin/accounts/{people['jane']['id']}/connected/apps/{git['id']}", data={"username": "jane"})
    task = _poll(app_side, git).get_json()["tasks"][0]
    assert task["similar"] is False
    _answer(app_side, git, task, status="refused", reason="username_taken", suggestion="jane2", user=None)
    page = _page(web, people["jane"])
    assert "jane is taken in BananaGit. jane2 is free." in page and 'value="jane2"' in page


def test_one_account_per_app(web, people, connected_git, app_side):
    jane = people["jane"]
    page = web.post(f"/admin/accounts/{jane['id']}/connected/apps/{connected_git['id']}", data={"username": "second"},
                    follow_redirects=True).get_data(as_text=True)
    assert "It already has the account jane in BananaGit" in page
    assert _poll(app_side, connected_git).get_json()["tasks"] == []


@pytest.mark.parametrize(("then", "action", "event"), [("keep", "unlink", "connected.unlinked"),
                                                       ("delete", "delete", "connected.deleted")])
def test_disconnecting_asks_what_to_do(web, people, connected_git, app_side, query, then, action, event):
    jane = people["jane"]
    page = _page(web, jane)
    assert f'id="disconnect-app-{connected_git["id"]}"' in page and 'name="then" value="delete"' in page
    url = f"/admin/accounts/{jane['id']}/connected/apps/{connected_git['id']}/disconnect"
    web.post(url)
    assert _poll(app_side, connected_git).get_json()["tasks"] == [], "without a choice nothing happens"
    web.post(url, data={"then": then})
    task, = _poll(app_side, connected_git).get_json()["tasks"]
    assert (task["action"], task["user_id"], task["username"]) == (action, "7", "jane")
    _answer(app_side, connected_git, task, status="done", user=None)
    assert query("SELECT COUNT(*) AS n FROM hosting_app_accounts", one=True)["n"] == 0
    assert query("SELECT reason FROM hosting_events WHERE action = ?", (event,), one=True)["reason"] == "BananaGit: jane"
    assert query("SELECT COUNT(*) AS n FROM hosting_oauth_app_signouts", one=True)["n"] == 0


def test_a_refused_deletion_changes_nothing_and_says_why(web, people, connected_git, app_side):
    jane = people["jane"]
    web.post(f"/admin/accounts/{jane['id']}/connected/apps/{connected_git['id']}/disconnect", data={"then": "delete"})
    task, = _poll(app_side, connected_git).get_json()["tasks"]
    _answer(app_side, connected_git, task, status="refused", reason="owns_repositories",
            user=_user(blocker="owns_repositories"))
    page = _page(web, jane)
    assert "jane owns repositories in BananaGit, so it was not deleted" in page
    assert "Not possible: it owns repositories in BananaGit." in page
    assert f'id="delete-app-{connected_git["id"]}"' not in page


def test_the_page_asks_the_apps_until_they_answered(web, login, people, git, app_side):
    jane = people["jane"]
    _poll(app_side, git)
    login(web, people["admin"])
    url = f"/admin/accounts/{jane['id']}/connected/refresh"
    asked = web.post(url, headers={"Accept": "application/json"}).get_json()
    assert asked["poll"] > 0 and "Checking" in asked["html"]
    task, = _poll(app_side, git).get_json()["tasks"]
    assert task["action"] == "check"
    _answer(app_side, git, task, status="done", user=_user("own-name", has_password=True, is_admin=True))
    done = web.post(url, headers={"Accept": "application/json"}).get_json()
    assert done["poll"] == 0 and "own-name" in done["html"] and "Administrator" in done["html"]
    assert _poll(app_side, git).get_json()["tasks"] == [], "a fresh answer is not asked for again"


def test_the_portal_remembers_since_when(people, connected_git, app_side, query, web):
    query("UPDATE hosting_app_accounts SET linked_at = '2026-05-04 10:00:00', checked_at = '2026-05-04 10:00:00'")
    web.post(f"/admin/accounts/{people['jane']['id']}/connected/refresh", data={"force": "1"})
    task, = _poll(app_side, connected_git).get_json()["tasks"]
    _answer(app_side, connected_git, task, status="done", user=_user("renamed"))
    assert "renamed" in _page(web, people["jane"]) and "since 2026-05-04" in _page(web, people["jane"])


def test_an_app_without_an_account_there_is_not_asked_all_the_time(web, login, people, git, app_side):
    _poll(app_side, git)
    login(web, people["admin"])
    url = f"/admin/accounts/{people['jane']['id']}/connected/refresh"
    web.post(url, headers={"Accept": "application/json"})
    _answer(app_side, git, _poll(app_side, git).get_json()["tasks"][0], status="done", user=None)
    assert web.post(url, headers={"Accept": "application/json"}).get_json()["poll"] == 0


def test_an_app_that_does_not_listen_gets_nothing(web, login, people, git, app_side, query):
    login(web, people["admin"])
    page = _page(web, people["jane"])
    assert "BananaGit is not letting the portal manage its accounts" in page and "create-" + git["id"] not in page
    web.post(f"/admin/accounts/{people['jane']['id']}/connected/apps/{git['id']}", data={"username": "jane"})
    assert query("SELECT COUNT(*) AS n FROM hosting_app_account_tasks", one=True)["n"] == 0


def test_times_a_wrong_clock_left_are_replaced(web, login, people, connected_git, app_side, query):
    later = "2099-01-01 00:00:00"
    query("UPDATE hosting_oauth_apps SET accounts_seen_at = ?", (later,))
    query("UPDATE hosting_app_accounts SET checked_at = ?", (later,))
    assert _poll(app_side, connected_git).status_code == 200
    assert query("SELECT accounts_seen_at FROM hosting_oauth_apps", one=True)["accounts_seen_at"] < later
    web.post(f"/admin/accounts/{people['jane']['id']}/connected/refresh", headers={"Accept": "application/json"})
    assert [task["action"] for task in _poll(app_side, connected_git).get_json()["tasks"]] == ["check"]


def test_an_overdue_task_is_never_carried_out(web, login, people, git, app_side, query, ctx):
    from bananawiki.hosting import connected

    _poll(app_side, git)
    login(web, people["admin"])
    web.post(f"/admin/accounts/{people['jane']['id']}/connected/apps/{git['id']}", data={"username": "jane"})
    query("UPDATE hosting_app_account_tasks SET expires_at = '2026-01-01 00:00:00', finished_at = NULL")
    assert _poll(app_side, git).get_json()["tasks"] == []
    assert "BananaGit did not answer in time" in _page(web, people["jane"])
    connected.prune()
    assert query("SELECT state FROM hosting_app_account_tasks", one=True)["state"] == "expired"


def test_an_account_suspended_meanwhile_gets_none(web, login, people, git, app_side, query):
    _poll(app_side, git)
    login(web, people["admin"])
    web.post(f"/admin/accounts/{people['jane']['id']}/connected/apps/{git['id']}", data={"username": "jane"})
    query("UPDATE accounts SET suspended = 1 WHERE username = 'jane'")
    assert _poll(app_side, git).get_json()["tasks"] == []
    assert query("SELECT reason FROM hosting_app_account_tasks", one=True)["reason"] == "account_inactive"


def test_only_a_managed_app_gets_tasks_and_only_its_own(web, login, people, git, make_app, make_account, app_side, query):
    stranger = make_app(make_account(), "Someone's app", status="approved", redirects="https://x.example/cb")
    assert _poll(app_side, stranger).status_code == 403
    assert app_side.get("/oauth/accounts/tasks").status_code == 401
    other = make_app(people["admin"], "BananaChat", redirects="https://chat.example/cb")
    _poll(app_side, git)
    login(web, people["admin"])
    web.post(f"/admin/accounts/{people['jane']['id']}/connected/apps/{git['id']}", data={"username": "jane"})
    task = query("SELECT * FROM hosting_app_account_tasks", one=True)
    assert _poll(app_side, other).get_json()["tasks"] == []
    assert _answer(app_side, other, task, status="done", user=_user()).status_code == 404
    assert query("SELECT state FROM hosting_app_account_tasks", one=True)["state"] == "waiting"


@pytest.mark.parametrize("answer", [{}, {"status": "ok"}, {"status": "done", "user": None},
                                    {"status": "done", "user": {"id": "7"}}, {"status": "done", "user": {"username": "x"}}])
def test_malformed_answers_are_refused(web, login, people, git, app_side, query, answer):
    _poll(app_side, git)
    login(web, people["admin"])
    web.post(f"/admin/accounts/{people['jane']['id']}/connected/apps/{git['id']}", data={"username": "jane"})
    task = query("SELECT * FROM hosting_app_account_tasks", one=True)
    assert _answer(app_side, git, task, **answer).status_code == 400
    assert query("SELECT state FROM hosting_app_account_tasks", one=True)["state"] == "waiting"


def test_the_switch_on_the_app_page(web, login, people, git, app_side):
    login(web, people["admin"])
    page = web.get(f"/admin/apps/{git['id']}").get_data(as_text=True)
    assert "Administrators can create, disconnect and delete accounts in BananaGit" in page
    web.post(f"/admin/apps/{git['id']}/accounts", data={"manages_accounts": "0"})
    assert _poll(app_side, git).status_code == 403
    web.post(f"/admin/apps/{git['id']}/accounts", data={"manages_accounts": "1"})
    assert _poll(app_side, git).status_code == 200


def test_an_app_that_disconnects_an_account_itself_is_believed(people, connected_git, app_side, query):
    app_side.post("/oauth/unlink", data={"account_id": people["jane"]["id"]}, headers=_auth(connected_git))
    assert query("SELECT COUNT(*) AS n FROM hosting_app_accounts", one=True)["n"] == 0


def test_members_never_reach_any_of_it(web, login, people, git):
    login(web, people["jane"])
    base = f"/admin/accounts/{people['jane']['id']}/connected"
    for path in ("/refresh", "/wikis", "/wikis/x/disconnect", f"/apps/{git['id']}", f"/apps/{git['id']}/disconnect"):
        assert web.post(base + path, data={"then": "delete"}).status_code in (403, 404)
    assert web.post(f"/admin/apps/{git['id']}/accounts").status_code in (403, 404)


def test_the_forms_carry_a_csrf_token(tmp_path):
    from bananawiki.hosting.db import connection_scope

    from .hosting_support import PASSWORD, build_portal

    portal = build_portal(tmp_path, csrf=True)
    with portal.app_context(), connection_scope(portal.extensions["bananawiki.hosting.database"]):
        from bananawiki.hosting import accounts

        admin = accounts.create("chief", PASSWORD, is_admin=True)
    web = portal.test_client()
    web.post("/login", data={"username": "chief", "password": PASSWORD, "csrf_token": csrf_token(web)})
    assert web.post(f"/admin/accounts/{admin['id']}/connected/refresh").status_code in (302, 400)
    assert web.post(f"/admin/accounts/{admin['id']}/connected/wikis", data={"wiki": "x"}).status_code in (302, 400)


# Wikis


@pytest.fixture
def school(people, make_wiki, oauth_on, query):
    wiki = make_wiki(people["admin"], "school")
    query("UPDATE instances SET oauth_client_id = 'bw_school' WHERE id = ?", (wiki["id"],))
    return wiki


def _add(web, jane, **data):
    return web.post(f"/admin/accounts/{jane['id']}/connected/wikis", data=data,
                    follow_redirects=True).get_data(as_text=True)


def test_an_administrator_creates_an_account_in_a_wiki(web, login, people, school, runtime, query):
    jane = people["jane"]
    login(web, people["admin"])
    page = _add(web, jane, wiki="school", username="jane", role="editor")
    assert "jane was created in school and connected." in page and 'id="disconnect-wiki-' in page
    tenant = runtime.tenants["school"]
    assert tenant.users["jane"].role == "editor" and "jane" in tenant.passwordless and "jane" not in tenant.passwords
    link = query("SELECT * FROM hosting_oauth_account_links", one=True)
    assert (link["account_id"], link["wiki_user_id"], link["wiki_username"]) == (jane["id"], "jane", "jane")
    assert query("SELECT COUNT(*) AS n FROM hosting_oauth_grants", one=True)["n"] == 0
    assert "It already has the account jane in school" in _add(web, jane, wiki="school", username="other")


def test_a_wiki_is_found_by_its_address(ctx, school, portal, query):
    from bananawiki.hosting import connected, urls
    from bananawiki.hosting.errors import ServiceError

    address = urls.instance_url(school)
    for text in ("school", "SCHOOL", address, address + "/pages/home?x=1", address.split("://", 1)[1]):
        assert connected.find_wiki(text)["id"] == school["id"], text
    query("INSERT INTO instance_custom_domains (instance_id, domain, verification_token, verified_at, created_at) "
          "VALUES (?, 'wiki.school.test', 't', '2026-01-01 00:00:00', '2026-01-01 00:00:00')", (school["id"],))
    assert connected.find_wiki("https://wiki.school.test/")["id"] == school["id"]
    for text in ("", "nowhere", "https://school.evil.test/", "http://[", "school.example.org"):
        with pytest.raises(ServiceError):
            connected.find_wiki(text)


def test_a_taken_wiki_name(web, login, people, school, runtime):
    login(web, people["admin"])
    owner = next(iter(runtime.tenants["school"].users))
    page = _add(web, people["jane"], wiki="school", username=owner)
    assert f"{owner} is taken in school. {owner}2 is free." in page
    page = _add(web, people["jane"], wiki="school", username=owner, similar="1")
    assert f"{owner}2 was created in school" in page


@pytest.mark.parametrize("then", ["keep", "delete"])
def test_disconnecting_from_a_wiki(web, login, people, school, runtime, query, then):
    jane = people["jane"]
    login(web, people["admin"])
    _add(web, jane, wiki="school", username="jane")
    url = f"/admin/accounts/{jane['id']}/connected/wikis/{school['id']}/disconnect"
    page = web.post(url, data={"then": then}, follow_redirects=True).get_data(as_text=True)
    assert ("jane was deleted in school" if then == "delete" else "jane is disconnected and stays in school") in page
    assert ("jane" in runtime.tenants["school"].users) is (then == "keep")
    assert not runtime.tenants["school"].links
    assert query("SELECT COUNT(*) AS n FROM hosting_oauth_account_links", one=True)["n"] == 0


def test_a_wiki_that_fails_changes_nothing(web, login, people, school, runtime, query):
    login(web, people["admin"])
    runtime.fail_next("create_linked_user", "unavailable")
    _add(web, people["jane"], wiki="school", username="jane")
    assert query("SELECT COUNT(*) AS n FROM hosting_oauth_account_links", one=True)["n"] == 0


def test_through_the_runtime_agent(tmp_path):
    """The real tenant task in a wiki's own database."""
    runtime, _agent = make_runtime(tmp_path)
    spec = make_spec()
    provision(runtime, spec)
    wanted = {"username": "jane", "role": "editor", "account_id": "acct-jane", "portal_username": "jane", "actor": "chief"}
    made = runtime.create_linked_user(spec, **wanted, similar=False)
    assert (made.username, made.reason) == ("jane", "")
    account = next(account for account in runtime.list_links(spec)[0] if account.username == "jane")
    assert (account.id, account.role, account.password_set, account.link["account_id"]) == (
        made.user_id, "editor", False, "acct-jane")
    again = runtime.create_linked_user(spec, **{**wanted, "account_id": "acct-2"}, similar=False)
    assert (again.user_id, again.reason, again.suggestion) == ("", "username_taken", "jane2")
    assert runtime.create_linked_user(spec, **{**wanted, "account_id": "acct-2"}, similar=True).username == "jane2"
    assert runtime.delete_linked_user(spec, made.user_id, account_id="acct-2", actor="chief") == "not_linked"
    assert runtime.delete_linked_user(spec, made.user_id, account_id="acct-jane", actor="chief") == ""
    assert {account.username for account in runtime.list_links(spec)[0]} == {"owner1", "jane2"}


# Deleting the hosting account


def test_a_deletion_can_treat_each_account_differently(web, people, connected_git, school, query, app_side):
    jane, admin = people["jane"], people["admin"]
    _add(web, jane, wiki="school", username="jane")
    page = web.get(f"/admin/accounts/{jane['id']}/delete").get_data(as_text=True)
    assert 'value="each"' in page and f'name="linked:app:{connected_git["id"]}"' in page
    assert f'name="linked:wiki:{school["id"]}"' in page and "<strong>jane</strong>" in page
    web.post(f"/admin/accounts/{jane['id']}/delete",
             data={"linked_accounts": "each", f"linked:app:{connected_git['id']}": "keep",
                   f"linked:wiki:{school['id']}": "delete"})
    assert query("SELECT reason FROM hosting_oauth_signouts WHERE account_id = ?", (jane["id"],), one=True)["reason"] \
        == "deleted_everywhere"
    assert query("SELECT reason FROM hosting_oauth_app_signouts WHERE account_id = ?", (jane["id"],), one=True)["reason"] \
        == "deleted", "an account nobody signed in to yet hears about it too"
    event = query("SELECT * FROM hosting_events WHERE action = 'account.deleted'", one=True)
    assert event["reason"] == "Also deleted in: school" and event["actor_id"] == admin["id"]
    assert query("SELECT COUNT(*) AS n FROM hosting_app_accounts", one=True)["n"] == 0


def test_a_scheduled_deletion_keeps_the_choices(web, people, connected_git, school, query, portal):
    from bananawiki.hosting import maintenance
    from bananawiki.hosting.db import connection_scope

    jane = people["jane"]
    _add(web, jane, wiki="school", username="jane")
    web.post(f"/admin/accounts/{jane['id']}/schedule-deletion",
             data={"deletion_hours": "1", "linked_accounts": "each", f"linked:app:{connected_git['id']}": "delete"})
    page = _page(web, jane)
    assert "BananaGit: Delete" in page and "school: Keep, unlinked" in page
    with portal.app_context(), connection_scope(portal.extensions["bananawiki.hosting.database"]):
        maintenance._delete_account(jane["id"])
    reasons = {row["reason"] for row in query("SELECT reason FROM hosting_oauth_app_signouts")}
    assert "deleted_everywhere" in reasons
    assert {row["reason"] for row in query("SELECT reason FROM hosting_oauth_signouts")} >= {"deleted"}


def test_the_upgrade_trusts_only_administrators_apps(tmp_path):
    import sqlite3

    from bananawiki.hosting.migrations import v22_connected_accounts

    conn = sqlite3.connect(":memory:")
    conn.executescript(
        "CREATE TABLE accounts (id TEXT PRIMARY KEY, is_admin INTEGER, deleted_at TEXT);"
        "CREATE TABLE hosting_oauth_apps (id TEXT PRIMARY KEY, account_id TEXT, status TEXT);"
        "INSERT INTO accounts VALUES ('admin', 1, NULL), ('member', 0, NULL);"
        "INSERT INTO hosting_oauth_apps VALUES ('git', 'admin', 'approved'), ('new', 'admin', 'pending'), "
        "('theirs', 'member', 'approved');")
    v22_connected_accounts.upgrade(conn)
    assert dict(conn.execute("SELECT id, manages_accounts FROM hosting_oauth_apps")) == {"git": 1, "new": 0, "theirs": 0}
