"""Mascot: who sees it, the sunglasses easter egg, taking them off and the administrator's actions."""

import json
import re
from pathlib import Path

from .pages_support import set_feature


def _prefs(db, user):
    raw = db.scalar("SELECT accessibility FROM users WHERE id = ?", (user["id"],))
    return json.loads(raw or "{}")


LOGO = '<img class="topbar__logo" src="/static/favicons/banana_yellow.png?v='


def _home(client):
    return client.get("/", follow_redirects=True).get_data(as_text=True)


def _section(page, heading_id):
    """The mascot's ``<section>`` of *page*, from its heading to its end."""
    section = page[page.index(f'id="{heading_id}"'):]
    return section[:section.index("</section>")]


def _actions(section):
    return re.findall(r'name="action" value="([^"]+)"', section)


def test_signed_in_people_see_the_mascot_visitors_do_not(app, client, make_user, login):
    assert "data-mascot" not in client.get("/login").get_data(as_text=True)
    login(client, make_user("mascot_viewer"))
    html = _home(client)
    assert "data-mascot" in html and "data-mascot-url" in html
    assert "mascot-sprite--shades" not in html
    # The mascot takes the logo's place.
    assert LOGO not in html
    assert html.index("data-mascot") < html.index('class="topbar__brand"')


def test_switched_off_feature_hides_everything(app, client, make_user, login, db):
    # The plugin switch is the only way to remove the mascot; the logo comes back for everyone.
    user = make_user("mascot_off", role="admin", accessibility='{"mascot_shades": 1}')
    set_feature(app, "easter_eggs", False)
    login(client, user)
    html = _home(client)
    assert "data-mascot" not in html and LOGO in html
    assert client.post("/eggs/shades").status_code == 404
    assert client.post("/settings/mascot", data={"action": "shades_off"}).status_code == 404
    assert client.post("/admin/appearance/mascot", data={"action": "shades_off"}).status_code == 404
    assert 'id="mascot-heading"' not in client.get("/settings/display").get_data(as_text=True)
    assert "mascot-admin-heading" not in client.get("/admin/appearance").get_data(as_text=True)
    # Switched on again, it is back with the sunglasses the account had.
    set_feature(app, "easter_eggs", True)
    html = _home(client)
    assert "data-mascot" in html and "mascot-sprite--shades" in html and LOGO not in html
    assert _prefs(db, user)["mascot_shades"] == 1


def test_eleventh_click_puts_sunglasses_on_until_taken_off(app, client, make_user, login, db):
    user = make_user("mascot_cool")
    login(client, user)
    response = client.post("/eggs/shades", headers={"Accept": "application/json"})
    assert response.status_code == 200 and response.get_json() == {"ok": True}
    assert _prefs(db, user)["mascot_shades"] == 1
    assert "mascot-sprite--shades" in _home(client)
    # Signing out and back in keeps them: they are saved on the account.
    client.post("/logout")
    login(client, user)
    assert "mascot-sprite--shades" in _home(client)
    client.delete("/eggs/shades", headers={"Accept": "application/json"})
    assert _prefs(db, user)["mascot_shades"] == 0
    assert "mascot-sprite--shades" not in _home(client)


def test_mascot_needs_an_account(app, client):
    response = client.post("/eggs/shades")
    assert response.status_code in (302, 401)
    assert client.delete("/eggs/shades").status_code in (302, 401)


def test_as_many_clicks_again_take_the_sunglasses_off(app, client, make_user, login, db):
    user = make_user("mascot_uncool", accessibility='{"theme_mode": "dark"}')
    login(client, user)
    client.post("/eggs/shades", headers={"Accept": "application/json"})
    response = client.delete("/eggs/shades", headers={"Accept": "application/json"})
    assert response.status_code == 200 and response.get_json() == {"ok": True}
    assert _prefs(db, user) == {"theme_mode": "dark", "mascot_shades": 0}
    assert "mascot-sprite--shades" not in _home(client)


def _peek(html):
    card = html[html.index('class="card card--narrow error-page"'):]
    card = card[:card.index("</div>")]
    match = re.search(r'<span class="mascot-peek" aria-hidden="true"><svg class="([^"]+)"', card)
    return match.group(1) if match else None


def test_the_mascot_peeks_into_the_page_not_found_card(app, client, make_user, login, db):
    assert _peek(client.get("/no-such-address").get_data(as_text=True)) is None
    user = make_user("mascot_lost")
    login(client, user)
    page = client.get("/no-such-address")
    assert page.status_code == 404 and _peek(page.get_data(as_text=True)) == "mascot-sprite"
    client.post("/eggs/shades")
    assert _peek(client.get("/no-such-address").get_data(as_text=True)) == "mascot-sprite mascot-sprite--shades"
    # Only on "not found": other errors keep their plain card.
    assert client.get("/admin/appearance").status_code == 403
    assert _peek(client.get("/admin/appearance").get_data(as_text=True)) is None
    # Nor for accounts the wiki does not let in, nor with the feature off.
    db.execute("UPDATE users SET approval_status = 'pending' WHERE id = ?", (user["id"],))
    assert _peek(client.get("/no-such-address").get_data(as_text=True)) is None
    db.execute("UPDATE users SET approval_status = 'approved' WHERE id = ?", (user["id"],))
    set_feature(app, "easter_eggs", False)
    assert _peek(client.get("/no-such-address").get_data(as_text=True)) is None


def test_display_preferences_do_not_touch_the_mascot(app, client, make_user, login, db):
    user = make_user("mascot_prefs")
    login(client, user)
    client.post("/eggs/shades")
    # The 1.4 JSON endpoint cannot set the sunglasses, nor bring back the old switch...
    client.post("/api/accessibility", json={"mascot_shades": 0, "mascot_enabled": 0, "theme_mode": "light"})
    prefs = _prefs(db, user)
    assert prefs["theme_mode"] == "light" and prefs["mascot_shades"] == 1 and "mascot_enabled" not in prefs
    assert "mascot_enabled" not in client.get("/api/accessibility").get_json()
    # ...saving the display form keeps them, and drops the switch 1.7.0 saved...
    db.execute("UPDATE users SET accessibility = json_set(accessibility, '$.mascot_enabled', 0) WHERE id = ?",
               (user["id"],))
    client.post("/settings/display", data={"theme_mode": "dark"})
    prefs = _prefs(db, user)
    assert prefs["theme_mode"] == "dark" and prefs["mascot_shades"] == 1 and "mascot_enabled" not in prefs
    assert "data-mascot" in _home(client)
    # ...and resetting the display settings keeps them too.
    client.post("/settings/display/reset")
    prefs = _prefs(db, user)
    assert prefs["theme_mode"] == "default" and prefs["mascot_shades"] == 1 and "mascot_enabled" not in prefs


# Wording, plurals, audit log, layout, motion and CSRF

PACKAGE = Path(__file__).resolve().parents[2] / "bananawiki"
def _catalogue(lang):
    return json.loads((PACKAGE / "wiki" / "features" / "mascot" / "translations" / f"{lang}.json").read_text(encoding="utf-8"))


def test_mascot_requests_need_the_csrf_token(app, client, make_user, login, db):
    user = make_user("mascot_csrf")
    login(client, user)
    app.config["CSRF_DISABLED"] = False
    assert client.post("/eggs/shades", headers={"Accept": "application/json"}).status_code == 400
    assert client.delete("/eggs/shades", headers={"Accept": "application/json"}).status_code == 400
    assert "mascot_shades" not in _prefs(db, user)
