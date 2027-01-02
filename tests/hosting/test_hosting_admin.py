"""Administrator pages: access control, account moderation, impersonation, wiki lifecycle and settings."""

from __future__ import annotations

import pytest

from .hosting_support import PASSWORD

ADMIN_GETS = ["/admin", "/admin/accounts", "/admin/wikis", "/admin/settings", "/global-settings", "/admin/banners",
              "/admin/moderation", "/admin/flags",
              "/admin/merge-requests", "/admin/merge-accounts", "/admin/instances/import"]


@pytest.mark.parametrize("path", ADMIN_GETS)
def test_regular_accounts_are_refused(web, make_account, login, path):
    login(web, make_account())
    assert web.get(path).status_code == 403


def test_admin_actions_refuse_regular_accounts(portal, make_account, make_wiki, login, runtime, query):
    user, victim = make_account(), make_account()
    wiki = make_wiki(victim)
    client = portal.test_client()
    login(client, user)
    assert client.post(f"/admin/instances/{wiki['id']}/terminate").status_code == 403
    assert client.post(f"/admin/accounts/{victim['id']}/toggle-admin").status_code == 403
    assert client.post("/admin/settings", data={"action": "save_api", "api_enabled": "1"}).status_code == 403
    assert query("SELECT is_admin FROM accounts WHERE id = ?", (user["id"],), one=True)["is_admin"] == 0
    assert query("SELECT status FROM instances", one=True)["status"] == "running"


def test_admin_suspends_and_reactivates_an_account(portal, make_account, make_wiki, login, runtime, query):
    admin, user = make_account(admin=True), make_account()
    make_wiki(user, "user-wiki")
    admin_client, user_client = portal.test_client(), portal.test_client()
    login(admin_client, admin)
    login(user_client, user)
    admin_client.post(f"/admin/accounts/{user['id']}/suspend", data={
        "suspend_duration": "permanent", "suspend_reason": "abuse", "suspend_reason_visible": "1",
        "suspend_instances": "1", "notify_user": "0"})
    assert query("SELECT suspended FROM accounts WHERE id = ?", (user["id"],), one=True)["suspended"] == 1
    assert query("SELECT status FROM instances", one=True)["status"] == "suspended"
    assert "/login" in user_client.get("/dashboard").headers["Location"], "suspension ends every session"
    response = user_client.post("/login", data={"username": user["username"], "password": PASSWORD})
    assert response.headers["Location"].endswith("/account-suspended")
    assert "abuse" in user_client.get("/account-suspended").get_data(as_text=True)

    admin_client.post(f"/admin/accounts/{user['id']}/unsuspend")
    assert query("SELECT suspended FROM accounts WHERE id = ?", (user["id"],), one=True)["suspended"] == 0
    assert user_client.post("/login", data={"username": user["username"], "password": PASSWORD}).status_code == 302


def test_wikis_suspended_with_a_timed_account_suspension_reopen_with_it(portal, web, make_account, make_wiki, login,
                                                                         query):
    from bananawiki.hosting import maintenance

    admin, user = make_account(admin=True), make_account()
    wiki = make_wiki(user, "together")
    login(web, admin)
    web.post(f"/admin/accounts/{user['id']}/suspend", data={
        "suspend_duration": "24", "suspend_reason": "spam", "suspend_reason_visible": "1",
        "suspend_time_visible": "1", "suspend_instances": "1", "notify_user": "0"})
    until = query("SELECT suspended_until FROM accounts WHERE id = ?", (user["id"],), one=True)["suspended_until"]
    row = query("SELECT status, suspended_until, suspend_reason_visible, suspend_time_visible FROM instances",
                one=True)
    assert until and row["status"] == "suspended" and row["suspended_until"] == until
    assert row["suspend_reason_visible"] == 1 and row["suspend_time_visible"] == 1

    query("UPDATE accounts SET suspended_until = '2000-01-01 00:00:00' WHERE id = ?", (user["id"],))
    query("UPDATE instances SET suspended_until = '2000-01-01 00:00:00' WHERE id = ?", (wiki["id"],))
    maintenance.run_once(portal)
    assert query("SELECT suspended FROM accounts WHERE id = ?", (user["id"],), one=True)["suspended"] == 0
    assert query("SELECT status FROM instances", one=True)["status"] == "running"


def test_lifting_an_account_reopens_only_the_wikis_suspended_with_it(web, make_account, make_wiki, login, query):
    admin, user = make_account(admin=True), make_account()
    together, abuse, timed = make_wiki(user, "together"), make_wiki(user, "abuse"), make_wiki(user, "timed")
    login(web, admin)
    web.post(f"/admin/instances/{abuse['id']}/suspend", data={"suspend_duration": "permanent",
                                                              "suspend_reason": "abuse"})
    web.post(f"/admin/instances/{timed['id']}/suspend", data={"suspend_duration": "48"})
    timed_until = query("SELECT suspended_until FROM instances WHERE id = ?", (timed["id"],), one=True)
    web.post(f"/admin/accounts/{user['id']}/suspend", data={
        "suspend_duration": "permanent", "suspend_instances": "1", "notify_user": "0"})

    response = web.post(f"/admin/accounts/{user['id']}/unsuspend",
                        data={"unsuspend_instances": "1", "notify_user": "0"}, follow_redirects=True)
    page = response.get_data(as_text=True)
    assert "1 wiki restarted" in page and "2 wikis stay suspended" in page
    status = {row["id"]: row for row in query("SELECT id, status, suspended_until FROM instances")}
    assert status[together["id"]]["status"] == "running"
    assert status[abuse["id"]]["status"] == "suspended"
    assert status[timed["id"]]["status"] == "suspended"
    assert status[timed["id"]]["suspended_until"] == timed_until["suspended_until"]


def test_lifting_an_account_says_its_wikis_held_for_storage_reopen_by_themselves(portal, web, runtime, make_account,
                                                                                  make_wiki, login, query):
    from bananawiki.hosting import instances
    from bananawiki.hosting.db import connection_scope

    admin, user = make_account(admin=True), make_account()
    together, full = make_wiki(user, "together"), make_wiki(user, "full")
    query("UPDATE instances SET storage_limit_mb = 100 WHERE id = ?", (full["id"],))
    runtime.tenants[full["subdomain"]].usage = 130 * 1024 * 1024
    with portal.app_context(), connection_scope(portal.extensions["bananawiki.hosting.database"]):
        assert instances.enforce_storage_quotas() == 1
    login(web, admin)
    web.post(f"/admin/accounts/{user['id']}/suspend", data={
        "suspend_duration": "permanent", "suspend_instances": "1", "notify_user": "0"})

    page = web.post(f"/admin/accounts/{user['id']}/unsuspend", data={"unsuspend_instances": "1", "notify_user": "0"},
                    follow_redirects=True).get_data(as_text=True)
    assert "1 wiki restarted" in page
    assert "1 wiki stays suspended because it is over its storage limit" in page
    assert "suspended on its own" not in page
    status = {row["id"]: row["status"] for row in query("SELECT id, status FROM instances")}
    assert status == {together["id"]: "running", full["id"]: "suspended"}


def test_an_instance_suffix_that_would_merge_two_addresses_is_refused(web, make_account, make_wiki, login, query):
    admin, user = make_account(admin=True), make_account()
    make_wiki(admin, "team", domain_mode="apex")
    make_wiki(user, "team")
    make_wiki(admin, "docs-wiki", domain_mode="apex")
    make_wiki(user, "docs")
    login(web, admin)

    def save(**fields):
        page = web.post("/admin/settings", data={"action": "save_instance_url_suffix", **fields},
                        follow_redirects=True).get_data(as_text=True)
        row = query("SELECT instance_url_suffix, instance_suffix_disabled FROM hosting_settings", one=True)
        return page, (row["instance_url_suffix"], row["instance_suffix_disabled"])

    page, stored = save(instance_url_suffix="hosting", instance_suffix_disabled="1")
    assert "Not saved" in page and "team-hosting.wiki.test, team.wiki.test" in page
    assert stored == (None, 0)
    page, stored = save(instance_url_suffix="wiki")
    assert "docs-hosting.wiki.test, docs-wiki.wiki.test" in page and stored == (None, 0)
    page, stored = save(instance_url_suffix="team")
    assert "Not saved" in page and stored == (None, 0), "a wiki named after the suffix loses its address"
    page, stored = save(instance_url_suffix="sites")
    assert "Not saved" not in page and stored == ("sites", 0)


def test_last_admin_cannot_lose_admin_rights(web, make_account, login, query):
    admin = make_account(admin=True)
    login(web, admin)
    web.post(f"/admin/accounts/{admin['id']}/toggle-admin")
    assert query("SELECT is_admin FROM accounts WHERE id = ?", (admin["id"],), one=True)["is_admin"] == 1


def test_impersonation_acts_as_the_user_and_is_logged(web, make_account, make_wiki, login, query):
    admin, user = make_account(admin=True), make_account()
    wiki = make_wiki(user, "impersonated")
    login(web, admin)
    web.post(f"/admin/accounts/{user['id']}/impersonate", data={"current_password": PASSWORD})
    page = web.get("/dashboard").get_data(as_text=True)
    assert "impersonated" in page and user["username"] in page
    assert web.get("/admin").status_code == 403, "an impersonated session has the user's rights"
    assert web.get(f"/instances/{wiki['id']}").status_code == 200
    web.post("/admin/stop-impersonating")
    assert web.get("/admin").status_code == 200
    log = query("SELECT admin_account_id, target_account_id, ended_at FROM hosting_impersonation_logs", one=True)
    assert log["admin_account_id"] == admin["id"] and log["target_account_id"] == user["id"] and log["ended_at"]


def test_admins_cannot_impersonate_other_admins(web, make_account, login):
    admin, other_admin = make_account(admin=True), make_account(admin=True)
    login(web, admin)
    web.post(f"/admin/accounts/{other_admin['id']}/impersonate", data={"current_password": PASSWORD})
    assert web.get("/admin").status_code == 200


def test_deleting_an_account_terminates_its_wikis(web, make_account, make_wiki, login, query):
    admin, user = make_account(admin=True), make_account()
    make_wiki(user, "doomed")
    login(web, admin)
    assert "This account owns 1 wiki. Choose what happens to it." in \
        web.get(f"/admin/accounts/{user['id']}/delete").get_data(as_text=True)
    web.post(f"/admin/accounts/{user['id']}/delete", data={"instance_action": "terminate"})
    assert query("SELECT deleted_at FROM accounts WHERE id = ?", (user["id"],), one=True)["deleted_at"]
    assert query("SELECT status FROM instances", one=True)["status"] == "terminated"


def test_deleting_an_account_can_transfer_its_wikis(web, make_account, make_wiki, login, query):
    admin, user, heir = make_account(admin=True), make_account(), make_account()
    make_wiki(user, "inherited")
    login(web, admin)
    web.post(f"/admin/accounts/{user['id']}/delete",
             data={"instance_action": "transfer", "transfer_username": heir["username"]})
    row = query("SELECT account_id, status FROM instances", one=True)
    assert row == {"account_id": heir["id"], "status": "running"}


def test_bulk_wiki_actions_report_an_unexpected_error_and_go_on(web, make_account, make_wiki, login, query,
                                                                monkeypatch):
    from bananawiki.hosting import instances

    admin, owner = make_account(admin=True), make_account()
    broken, fine = make_wiki(owner, "broken-one"), make_wiki(owner, "fine-one")
    login(web, admin)
    stop = instances.stop

    def flaky(inst, **kwargs):
        if inst["id"] == broken["id"]:
            raise OSError("container state unreadable")
        return stop(inst, **kwargs)

    monkeypatch.setattr(instances, "stop", flaky)
    response = web.post("/admin/instances/bulk-stop", data={"instance_ids": [broken["id"], fine["id"]]})
    assert response.status_code == 302
    page = web.get(response.headers["Location"]).get_data(as_text=True)
    assert "Stopped 1, skipped 0." in page and "1 wiki could not be handled because of an unexpected error" in page
    statuses = {row["id"]: row["status"] for row in query("SELECT id, status FROM instances")}
    assert statuses == {broken["id"]: "running", fine["id"]: "stopped"}


def test_bulk_account_deletion_reports_failures_and_goes_on(web, make_account, login, query, monkeypatch):
    import sqlite3

    from bananawiki.hosting import accounts

    admin, first, second = make_account(admin=True), make_account(), make_account()
    login(web, admin)
    delete = accounts.delete

    def flaky(account_id, **kwargs):
        if account_id == first["id"]:
            raise sqlite3.OperationalError("disk I/O error")
        delete(account_id, **kwargs)

    monkeypatch.setattr(accounts, "delete", flaky)
    response = web.post("/admin/accounts/bulk-delete", data={"account_ids": [first["id"], second["id"]]})
    assert response.status_code == 302
    page = web.get(response.headers["Location"]).get_data(as_text=True)
    assert "1 account deleted." in page and "1 account could not be deleted. Delete it on its own" in page
    deleted = {row["id"]: row["deleted_at"] for row in query("SELECT id, deleted_at FROM accounts")}
    assert deleted[first["id"]] is None and second["id"] not in deleted  # deleted for good: no wiki kept its row


def test_admin_wiki_lifecycle_and_restore(web, make_account, make_wiki, login, runtime, query):
    admin, user = make_account(admin=True), make_account()
    wiki = make_wiki(user, "managed")
    login(web, admin)
    web.post(f"/admin/instances/{wiki['id']}/stop")
    assert query("SELECT status FROM instances", one=True)["status"] == "stopped"
    web.post(f"/admin/instances/{wiki['id']}/terminate")
    row = query("SELECT status, subdomain, data_retained_until FROM instances", one=True)
    assert row["status"] == "terminated" and row["data_retained_until"]
    web.post(f"/admin/instances/{wiki['id']}/restore", data={"extend_days": "7"})
    row = query("SELECT status, subdomain FROM instances", one=True)
    assert row["subdomain"] == "managed" and row["status"] in ("running", "stopped")


def test_account_page_names_terminated_wikis_by_their_address(web, make_account, make_wiki, login, query, runtime):
    admin, user = make_account(admin=True), make_account()
    wiki = make_wiki(user, "old-intranet")
    login(web, admin)
    web.post(f"/admin/instances/{wiki['id']}/terminate")
    assert "--terminated-" in query("SELECT subdomain FROM instances", one=True)["subdomain"]
    page = web.get(f"/admin/accounts/{user['id']}").get_data(as_text=True)
    assert ">old-intranet</a>" in page and "--terminated-" not in page


def test_paused_deletion_countdown_blocks_owner_downloads_and_says_so(portal, make_account, make_wiki, login, query,
                                                                     runtime):
    admin, owner = make_account(admin=True), make_account()
    wiki = make_wiki(owner, "on-hold")
    query("UPDATE hosting_settings SET allow_owner_download_expired = 1 WHERE id = 1")
    admin_client, owner_client = portal.test_client(), portal.test_client()
    login(admin_client, admin)
    login(owner_client, owner)
    admin_client.post(f"/admin/instances/{wiki['id']}/terminate")
    page = admin_client.get(f"/admin/instances/{wiki['id']}").get_data(as_text=True)
    assert "The owner cannot download it" in page
    admin_client.post(f"/admin/instances/{wiki['id']}/grace-suspend")
    page = admin_client.get(f"/admin/instances/{wiki['id']}").get_data(as_text=True)
    assert "countdown paused" in page and "The owner cannot download the data until you resume it" in page
    assert "countdown paused" in owner_client.get(f"/instances/{wiki['id']}").get_data(as_text=True)
    assert owner_client.post(f"/instances/{wiki['id']}/download").status_code == 302
    assert runtime.called("export_archive") == []
    again = admin_client.post(f"/admin/instances/{wiki['id']}/grace-suspend", follow_redirects=True)
    assert "The deletion countdown was already paused." in again.get_data(as_text=True)
    resumed = admin_client.post(f"/admin/instances/{wiki['id']}/grace-unsuspend", follow_redirects=True)
    assert "The paused time was added" in resumed.get_data(as_text=True)
    assert owner_client.post(f"/instances/{wiki['id']}/download").status_code == 200
    again = admin_client.post(f"/admin/instances/{wiki['id']}/grace-unsuspend", follow_redirects=True)
    assert "The deletion countdown was not paused." in again.get_data(as_text=True)


def test_a_copy_names_the_accounts_whose_two_step_verification_it_turned_off(web, make_account, make_wiki, login,
                                                                           runtime):
    admin, owner = make_account(admin=True), make_account()
    wiki = make_wiki(owner, "source")
    runtime.tenants[wiki["subdomain"]].two_step = {"owner1", "member"}
    login(web, admin)
    page = web.post(f"/admin/instances/{wiki['id']}/duplicate", data={"subdomain": "copied"},
                    follow_redirects=True).get_data(as_text=True)
    assert "Copy copied created." in page
    assert "Two-step verification is off on copied for 2 accounts" in page and "member, owner1" in page

    runtime.tenants[wiki["subdomain"]].two_step = set()
    page = web.post(f"/admin/instances/{wiki['id']}/duplicate", data={"subdomain": "plain"},
                    follow_redirects=True).get_data(as_text=True)
    assert "Copy plain created." in page and "Two-step verification is off" not in page


def test_an_import_names_the_accounts_whose_two_step_verification_it_turned_off(web, make_account, login, runtime):
    import io
    import zipfile

    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("bananawiki.json", '{"format": "bananawiki-site"}')
    archive.seek(0)
    runtime.archive_two_step = [f"user{number:02}" for number in range(25)]
    login(web, make_account(admin=True))
    page = web.post("/admin/instances/import", data={"subdomain": "imported", "archive": (archive, "site.zip")},
                    content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)
    assert "Wiki imported" in page
    assert "Two-step verification is off on imported for 25 accounts" in page
    assert "user00, user01" in page and "user19 …" in page and "user20" not in page, "a long list is cut short"


def test_admin_suspends_a_wiki_with_an_expiry(web, make_account, make_wiki, login, query):
    admin, user = make_account(admin=True), make_account()
    wiki = make_wiki(user, "paused")
    login(web, admin)
    web.post(f"/admin/instances/{wiki['id']}/suspend", data={
        "suspend_duration": "custom_relative", "suspend_rel_days": "0", "suspend_rel_hours": "2",
        "suspend_rel_minutes": "0", "suspend_reason": "check"})
    row = query("SELECT status, suspended_until FROM instances", one=True)
    assert row["status"] == "suspended" and row["suspended_until"]
    web.post(f"/admin/instances/{wiki['id']}/unsuspend")
    assert query("SELECT status FROM instances", one=True)["status"] == "running"


def test_settings_save_and_gpu_token_is_encrypted(web, make_account, login, query, portal):
    admin = make_account(admin=True)
    login(web, admin)
    web.post("/admin/settings", data={"action": "save_tts_gpu", "global_tts_gpu_url": "https://gpu.example.org",
                                      "global_tts_gpu_auth_token": "top-secret-token"})
    row = query("SELECT global_tts_gpu_enabled, global_tts_gpu_auth_token FROM hosting_settings", one=True)
    assert row["global_tts_gpu_enabled"] == 1  # the saved address is the switch
    assert "top-secret-token" not in row["global_tts_gpu_auth_token"]
    page = web.get("/admin/settings").get_data(as_text=True)
    assert "top-secret-token" not in page and 'name="global_tts_gpu_enabled"' not in page
    web.post("/admin/settings", data={"action": "save_tts_gpu", "global_tts_gpu_url": "ftp://nope"})
    assert query("SELECT global_tts_gpu_url FROM hosting_settings", one=True)["global_tts_gpu_url"] == "https://gpu.example.org"
    web.post("/admin/settings", data={"action": "save_tts_gpu", "global_tts_gpu_url": ""})
    assert query("SELECT global_tts_gpu_enabled FROM hosting_settings", one=True)["global_tts_gpu_enabled"] == 0


def test_without_a_gpu_address_hosted_wikis_get_no_gpu(ctx, make_account, make_wiki):
    from bananawiki.hosting import instances, settings

    settings.update(global_tts_gpu_url="", global_tts_gpu_auth_token="t" * 32)
    inst = make_wiki(make_account(), "team")
    assert instances.policy(instances.get(inst["id"])).tts_gpu is None


def test_hosted_wikis_never_receive_the_gpu_master_token(ctx, make_account, make_wiki):
    from bananawiki.hosting import instances, settings

    master = "master-token-" + "x" * 20
    settings.update(global_tts_gpu_url="https://gpu.example.org", global_tts_gpu_auth_token=master)
    inst = make_wiki(make_account(), "team")
    gpu = instances.policy(instances.get(inst["id"])).tts_gpu
    assert gpu is not None and gpu.token != master
    assert gpu.token == instances.tenant_tts_token(master, inst["id"])


def test_admin_mfa_requirement_needs_the_admins_own_mfa(web, make_account, login, query):
    admin = make_account(admin=True)
    login(web, admin)
    web.post("/admin/settings", data={"action": "save_admin_mfa", "admin_mfa_required": "1"})
    assert query("SELECT admin_mfa_required FROM hosting_settings", one=True)["admin_mfa_required"] == 0


def test_signup_mode_and_invites(web, make_account, login, query):
    admin = make_account(admin=True)
    login(web, admin)
    web.post("/admin/signup-mode", data={"signup_mode": "invite"})
    assert query("SELECT signup_mode FROM hosting_settings", one=True)["signup_mode"] == "invite"
    web.post("/admin/invites/create", data={"custom_code": "TEAM2026", "max_uses": "3"})
    assert query("SELECT code, max_uses FROM hosting_invite_codes", one=True) == {"code": "TEAM2026", "max_uses": 3}
    web.post("/admin/signup-mode", data={"signup_mode": "bogus"})
    assert query("SELECT signup_mode FROM hosting_settings", one=True)["signup_mode"] == "invite"


def test_banner_is_shown_to_its_audience(portal, make_account, login):
    admin, user = make_account(admin=True), make_account()
    admin_client, user_client = portal.test_client(), portal.test_client()
    login(admin_client, admin)
    login(user_client, user)
    admin_client.post("/admin/banners/create", data={
        "content": "Planned maintenance tonight", "color": "orange", "visibility": "both", "audience_mode": "all"})
    assert "Planned maintenance tonight" in user_client.get("/dashboard").get_data(as_text=True)
    assert "Planned maintenance tonight" in portal.test_client().get("/login").get_data(as_text=True)


def test_moderation_log_records_admin_actions(web, make_account, login):
    admin, user = make_account(admin=True), make_account()
    login(web, admin)
    web.post(f"/admin/accounts/{user['id']}/suspend", data={"suspend_duration": "permanent", "notify_user": "0"})
    assert "account.suspend" in web.get("/admin/moderation").get_data(as_text=True)


def test_the_settings_page_has_one_save_for_every_section(web, make_account, make_wiki, login, query, runtime):
    from bananawiki.hosting.routes.admin import SETTINGS_SECTIONS

    admin = make_account(admin=True)
    make_wiki(admin, "team")
    login(web, admin)
    page = web.get("/admin/settings").get_data(as_text=True)
    assert page.count('value="save_all"') == 1 and 'form="settings-form"' in page
    assert all(f'id="{section.replace("save_notifications", "notifications")}"' in page for section in SETTINGS_SECTIONS)
    # No section has a Save of its own any more.
    assert not any(f'name="action" value="{section}"' in page for section in SETTINGS_SECTIONS)

    def save(**changed):
        fields = {"action": "save_all", "signup_mode": "open", "signup_email": "optional", "existing_email": "optional",
                  "email_shared": "1", "custom_domains_policy": "admins", "approval_notify_mode": "digest",
                  "global_wiki_upload_max_size_mb": "100", "global_wiki_blocked_extensions": "",
                  "instance_url_suffix": "hosting", "forbid_non_admin_public_wikis": "1",
                  "forbid_non_admin_page_builder": "1", **changed}
        return web.post("/admin/settings", data=fields, follow_redirects=True).get_data(as_text=True)

    restarts = len(runtime.calls)
    assert "Settings saved" in save(api_enabled="1", grace_period_days="12", easter_shades="1")
    row = query("SELECT api_enabled, grace_period_days, global_tour_enabled FROM hosting_settings", one=True)
    assert (row["api_enabled"], row["grace_period_days"], row["global_tour_enabled"]) == (1, 12, 0)
    # Nothing about the wikis changed, so none was restarted and no route was rewritten.
    assert len(runtime.calls) == restarts

    # A section that refuses its values is named; the sections before it are saved.
    page = save(grace_period_days="20", instance_url_suffix="not a suffix!")
    assert "Not saved" in page or "suffix" in page.lower()
    assert query("SELECT grace_period_days FROM hosting_settings", one=True)["grace_period_days"] == 20
    assert query("SELECT api_enabled FROM hosting_settings", one=True)["api_enabled"] == 1


def test_version_16_empties_a_gpu_address_that_was_switched_off():
    import sqlite3

    from bananawiki.hosting.migrations import v16_gpu_address

    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE hosting_settings (id INTEGER PRIMARY KEY, global_tts_gpu_enabled INTEGER, "
                 "global_tts_gpu_url TEXT)")
    conn.execute("INSERT INTO hosting_settings VALUES (1, 0, 'https://gpu.lan')")
    v16_gpu_address.upgrade(conn)
    assert conn.execute("SELECT global_tts_gpu_enabled, global_tts_gpu_url FROM hosting_settings").fetchone() == (0, "")
    conn.execute("UPDATE hosting_settings SET global_tts_gpu_enabled = 1, global_tts_gpu_url = 'https://gpu.lan'")
    v16_gpu_address.upgrade(conn)
    assert conn.execute("SELECT global_tts_gpu_enabled, global_tts_gpu_url FROM hosting_settings").fetchone() == (
        1, "https://gpu.lan")
