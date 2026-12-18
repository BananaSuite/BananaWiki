#!/usr/bin/env python3
"""Drive the wiki and the hosting portal in Chromium against temporary instances.

Starts a wiki with a few pages and a hosting portal (with the fake container runtime the tests use), signs in
as their owners and opens the pages that matter, in a desktop and in a phone-sized window: every section of
the top bar and of the administration menu, a page with code and a table, its editor and history, search and
the display settings; on the portal its dashboard, account, help and administration.

Any JavaScript error, Content-Security-Policy violation, failed request to our own server or error status fails
the check, and so do:

* a page wider than a phone's screen;
* a monospace label (``font: var(--label)``) that a more specific rule made larger, as ``.card h2`` once did to
  "Listen to this page";
* a code block in page text without its Copy button, or a Copy button that copies something else;
* the theme switch not switching;
* the banana touching the site name in the top bar (the wiki's, the portal's).

Screenshots go to ``.browser-artifacts/``. BananaChat has the same kind of check (its scripts/check_browser.py).

Usage: ``python scripts/check_browser.py`` (needs ``playwright`` and Chromium; set ``BW_CHROMIUM`` to use a
specific browser binary).
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
ARTIFACTS = ROOT / ".browser-artifacts"
OWNER, PASSWORD = "owner", "browser-check-password-1"
CODE = 'pip install bananawiki\nbananawiki serve --port 5001'
PAGE = f"""Welcome to the wiki. This page explains the **basics**.

## Install

```
{CODE}
```

```python
def hello(name):
    return f"Hello {{name}}"
```

| Key | Value |
| --- | --- |
| Port | 5001 |
| Mode | development |

> Tip: use the search box.
"""
VIEWPORTS = (("desktop", {"width": 1280, "height": 860}), ("mobile", {"width": 390, "height": 844}))

# Labels a more specific rule enlarged (visible ones only); the shell's label is 11px at the default text size.
LABEL_SCAN = r"""() => {
  const selectors = [];
  for (const sheet of document.styleSheets) {
    let rules; try { rules = sheet.cssRules; } catch (e) { continue; }
    const walk = list => { for (const rule of list) {
      if (rule.cssRules && !rule.selectorText) walk(rule.cssRules);
      else if (rule.selectorText && /var\(--label\)/.test(rule.style.getPropertyValue('font'))) selectors.push(rule.selectorText);
    } };
    walk(rules);
  }
  const expected = 11 * parseFloat(getComputedStyle(document.documentElement).fontSize) / 16;
  const found = new Set();
  for (const selector of selectors) {
    let elements; try { elements = document.querySelectorAll(selector); } catch (e) { continue; }
    for (const el of elements) {
      if (!el.getClientRects().length) continue;
      const size = parseFloat(getComputedStyle(el).fontSize);
      if (Math.abs(size - expected) > .5) found.add(`${selector} is ${size}px: "${el.textContent.trim().slice(0, 40)}"`);
    }
  }
  return [...found];
}"""
BRAND_GAP = """() => { const mascot = document.querySelector('.mascot'); const name = mascot && mascot.nextElementSibling;
  if (!mascot || !name) return null;
  const art = mascot.querySelector('svg').getBoundingClientRect(), text = (name.querySelector('span') || name).getBoundingClientRect();
  return text.left - art.right; }"""


def build_wiki(instance: Path):
    from bananawiki.wiki import accounts, settings
    from bananawiki.wiki.app import create_app
    from bananawiki.wiki.config import load_config
    from bananawiki.wiki.features.pages import categories, service

    config = load_config({"BW_ENV": "development", "BW_INSTANCE_DIR": str(instance), "BW_BACKGROUND_JOBS": "0",
                          "BW_PASSWORD_HASH_METHOD": "pbkdf2:sha256:1000", "BW_MIN_FORM_SECONDS": "0",
                          "BW_DEFAULT_INTERFACE_LANGUAGE": "en"},
                         secret_key="browser-check-secret-key-" + "x" * 32)
    app = create_app(config)
    with app.test_request_context():
        owner = accounts.create(OWNER, PASSWORD, role="owner")
        settings.update({"setup_done": 1, "site_name": "Browser Check"}, internal=True)
        guides = categories.create("Guides", actor_id=owner["id"])
        reference = categories.create("Reference", actor_id=owner["id"])
        service.create("Home", "# Welcome\n\nStart with [[Getting started]].", author_id=owner["id"])
        service.create("Getting started", PAGE, category_id=guides["id"], author_id=owner["id"])
        service.create("Editing pages", "How to edit a page.", category_id=guides["id"], author_id=owner["id"])
        service.create("API", "The REST API.", category_id=reference["id"], author_id=owner["id"])
    return app


def build_portal(directory: Path):
    from bananawiki.hosting.db import connection_scope
    from tests.hosting.hosting_support import build_portal as portal_for_tests

    app = portal_for_tests(directory, csrf=True)
    with app.test_request_context("/"), connection_scope(app.extensions["bananawiki.hosting.database"]):
        from bananawiki.hosting import accounts, instances

        owner = accounts.get(accounts.create(OWNER, PASSWORD, is_admin=True, email="owner@example.org")["id"])
        for slug in ("school", "team-docs"):
            instances.create(owner, slug)
    return app


def serve(app):
    from werkzeug.serving import make_server

    server = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


def chromium_path() -> str | None:
    if os.environ.get("BW_CHROMIUM"):
        return os.environ["BW_CHROMIUM"]
    for candidate in sorted(Path("/opt/pw-browsers").glob("chromium-*/chrome-linux*/chrome")):
        return str(candidate)
    return None


class Checker:
    """One signed-in browser page, collecting every problem it sees."""

    def __init__(self, browser, base: str, label: str, viewport: dict):
        self.base, self.label, self.viewport = base, label, viewport
        self.context = browser.new_context(viewport=viewport, has_touch=label == "mobile")
        self.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=base)
        self.page = self.context.new_page()
        self.problems: list[str] = []
        self.page.on("console", self._console)
        self.page.on("pageerror", lambda error: self.problems.append(f"{self.label}: page error on {self.page.url}: {error}"))
        self.page.on("requestfailed", self._failed)
        self.page.on("response", self._response)

    def _console(self, message):
        if message.type == "error" and "favicon" not in message.text:
            self.problems.append(f"{self.label}: console error on {self.page.url}: {message.text}")

    def _failed(self, request):
        # A navigation that replaces a page still loading cancels its requests (net::ERR_ABORTED).
        if request.url.startswith(self.base) and request.failure != "net::ERR_ABORTED":
            self.problems.append(f"{self.label}: request failed: {request.url} {request.failure}")

    def _response(self, response):
        if response.url.startswith(self.base) and response.status >= 500:
            self.problems.append(f"{self.label}: HTTP {response.status} for {response.url}")

    def sign_in(self, username: str, password: str) -> None:
        self.page.goto(self.base + "/login")
        self.page.fill("input[name=username]", username)
        self.page.fill("input[name=password]", password)
        self.page.click("form button[type=submit]:not([name=language])")
        self.page.wait_for_load_state("networkidle")
        if "/login" in urlsplit(self.page.url).path:
            raise RuntimeError(f"{self.label}: sign-in failed on {self.base}")

    def visit(self, path: str, name: str) -> bool:
        try:
            response = self.page.goto(self.base + path)
        except Exception as error:  # a download, for instance: not a page to look at
            if "Download is starting" in str(error):
                return False
            raise
        self.page.wait_for_load_state("networkidle")
        if response is None or response.status >= 400:
            self.problems.append(f"{self.label}: {path} answered {response.status if response else 'nothing'}")
            return False
        self.look(name)
        return True

    def look(self, name: str) -> None:
        """The checks every page gets, then a screenshot."""
        where = f"{self.label} {urlsplit(self.page.url).path}"
        for problem in self.page.evaluate(LABEL_SCAN):
            self.problems.append(f"{where}: enlarged label: {problem}")
        if self.label == "mobile":
            width = self.page.evaluate("document.documentElement.scrollWidth")
            if width > self.viewport["width"] + 1:
                self.problems.append(f"{where}: the page is {width}px wide on a {self.viewport['width']}px screen")
        self.page.screenshot(path=str(ARTIFACTS / f"{name}-{self.label}.png"), full_page=True)

    def links(self, selector: str) -> list[str]:
        """Same-site paths of the links matching *selector* (in the order shown, once each)."""
        hrefs = self.page.locator(selector).evaluate_all("els => els.map(e => e.getAttribute('href'))")
        paths: list[str] = []
        for href in hrefs:
            if not href or href.startswith(("#", "mailto:", "javascript:")):
                continue
            parts = urlsplit(href)
            if parts.netloc and f"{parts.scheme}://{parts.netloc}" != self.base:
                continue
            path = parts.path + (f"?{parts.query}" if parts.query else "")
            if path not in paths and "logout" not in path and "signout" not in path:
                paths.append(path)
        return paths

    def brand_gap(self) -> None:
        gap = self.page.evaluate(BRAND_GAP)
        if gap is not None and gap < 4:
            self.problems.append(f"{self.label} {self.base}: the banana and the site name are {gap:.0f}px apart")

    # The wiki's switch saves with a script; the portal's, for a signed-in account, is a small form.
    THEME_SWITCH = "[data-theme-toggle]:visible, form.board-header__theme button:visible"

    def theme_switch(self, name: str) -> None:
        before = self.page.get_attribute("html", "data-theme")
        self.page.locator(self.THEME_SWITCH).first.click()
        self.page.wait_for_load_state("networkidle")
        self.page.wait_for_timeout(300)
        self.page.reload()
        self.page.wait_for_load_state("networkidle")
        after = self.page.get_attribute("html", "data-theme")
        if after == before:
            self.problems.append(f"{self.label}: the theme switch left the theme at {before!r} on {self.base}")
            return
        self.look(f"{name}-{after}")
        self.page.locator(self.THEME_SWITCH).first.click()
        self.page.wait_for_load_state("networkidle")
        self.page.wait_for_timeout(300)
        self.page.reload()
        self.page.wait_for_load_state("networkidle")


def check_code_blocks(checker: Checker) -> None:
    page = checker.page
    blocks = page.locator(".prose pre").count()
    buttons = page.locator(".prose .code-block__copy").count()
    if not blocks or buttons != blocks:
        checker.problems.append(f"{checker.label}: {blocks} code blocks but {buttons} Copy buttons")
        return
    page.locator(".prose .code-block").first.hover()
    page.locator(".prose .code-block__copy").first.click()
    page.wait_for_timeout(300)
    copied = page.evaluate("navigator.clipboard.readText()")
    if copied != CODE:
        checker.problems.append(f"{checker.label}: Copy put {copied!r} on the clipboard")


def check_wiki(browser, base: str) -> list[str]:
    problems: list[str] = []
    paths: list[str] = []
    for label, viewport in VIEWPORTS:
        checker = Checker(browser, base, label, viewport)
        checker.page.goto(base + "/login")
        checker.look("wiki-login")
        checker.sign_in(OWNER, PASSWORD)
        checker.visit("/page/getting-started", "wiki-page")
        check_code_blocks(checker)
        checker.brand_gap()
        checker.theme_switch("wiki-page")
        if not paths:  # the desktop's menus name every section; the phone visits the same ones
            paths = checker.links(".topbar nav a, .sidebar a[href^='/admin']")
            checker.visit("/admin/dashboard", "wiki-admin")
            paths += [path for path in checker.links(".sidebar a[href^='/admin']") if path not in paths]
        fixed = ["/page/getting-started/edit", "/page/getting-started/history", "/search?q=install",
                 "/settings/display", "/settings/profile"]
        for path in fixed + [path for path in paths if path not in fixed]:
            name = "wiki" + (path.split("?")[0].replace("/", "-").rstrip("-") or "-home")
            checker.visit(path, name)
        problems += checker.problems
        checker.context.close()
    if len(paths) < 10:
        problems.append(f"only {len(paths)} sections found in the wiki's menus: the selectors need updating")
    return problems


def check_portal(browser, base: str) -> list[str]:
    problems: list[str] = []
    for label, viewport in VIEWPORTS:
        checker = Checker(browser, base, label, viewport)
        checker.page.goto(base + "/login")
        checker.look("portal-login")
        checker.brand_gap()
        checker.sign_in(OWNER, PASSWORD)
        paths = ["/dashboard", "/account", "/help", "/instances/create", "/admin"]
        checker.visit("/admin", "portal-admin")
        paths += [path for path in checker.links("a[href^='/admin/']") if path not in paths][:25]
        for path in paths:
            checker.visit(path, "portal" + path.split("?")[0].replace("/", "-").rstrip("-"))
        checker.visit("/dashboard", "portal-dashboard")
        checker.theme_switch("portal-dashboard")
        problems += checker.problems
        checker.context.close()
    return problems


def run() -> int:
    from playwright.sync_api import sync_playwright

    shutil.rmtree(ARTIFACTS, ignore_errors=True)
    ARTIFACTS.mkdir()
    work = Path(tempfile.mkdtemp(prefix="bananawiki-browser-"))
    wiki_server, wiki = serve(build_wiki(work / "wiki"))
    portal_server, portal = serve(build_portal(work / "portal"))
    problems: list[str] = []
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=chromium_path())
            problems += check_wiki(browser, wiki)
            problems += check_portal(browser, portal)
            browser.close()
    finally:
        wiki_server.shutdown()
        portal_server.shutdown()
        shutil.rmtree(work, ignore_errors=True)
    (ARTIFACTS / "results.txt").write_text("\n".join(problems) + "\n" if problems else "All checks passed.\n")
    if problems:
        print("Browser check failed:", *problems, sep="\n  ")
        return 1
    print(f"Browser check passed. Screenshots: {ARTIFACTS}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
