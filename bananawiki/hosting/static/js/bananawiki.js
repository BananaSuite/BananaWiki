/* The portal's copy of the wiki's core behaviours (bananawiki/wiki/static/js/bananawiki.js),
 * without the parts only wiki pages use (move buttons, scroll cues, table fitting).
 * Loaded on every page; no inline handlers anywhere.
 *
 * Exposes window.BW with:
 *   BW.t(key, vars)          translated string from the js.* catalogue
 *   BW.csrf()                the CSRF token
 *   BW.fetchJSON(url, opts)  fetch with CSRF header and JSON handling
 *   BW.toast(message, kind)  transient notification
 *   BW.onReady(fn)
 *
 * Declarative hooks:
 *   data-confirm="message"        on a form or button: ask before submitting
 *   data-autosubmit               on an input/select: submit its form on change
 *   data-copy="text"              on a button: copy to clipboard
 *   data-dialog-open="id"         open <dialog id=...>; data-dialog-close closes the enclosing dialog
 *   data-dismiss                  inside .alert: remove it
 *   data-toggle-target="selector" toggle the hidden attribute of matching elements
 */
(function () {
  "use strict";

  var BW = window.BW = window.BW || {};
  var strings = {};
  try {
    var node = document.getElementById("bw-strings");
    if (node) strings = JSON.parse(node.textContent || "{}");
  } catch (e) { strings = {}; }

  BW.t = function (key, vars) {
    var text = Object.prototype.hasOwnProperty.call(strings, key) ? strings[key] : key;
    if (vars) {
      Object.keys(vars).forEach(function (name) {
        text = text.split("{" + name + "}").join(String(vars[name]));
      });
    }
    return text;
  };

  BW.csrf = function () {
    var meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute("content") : "";
  };

  BW.fetchJSON = function (url, options) {
    options = options || {};
    var headers = new Headers(options.headers || {});
    headers.set("Accept", "application/json");
    headers.set("X-CSRF-Token", BW.csrf());
    var body = options.body;
    if (body && !(body instanceof FormData) && typeof body !== "string") {
      headers.set("Content-Type", "application/json");
      body = JSON.stringify(body);
    }
    return fetch(url, {
      method: options.method || (body ? "POST" : "GET"),
      headers: headers,
      body: body,
      credentials: "same-origin",
      signal: options.signal
    }).then(function (response) {
      var type = response.headers.get("Content-Type") || "";
      var parse = type.indexOf("application/json") !== -1 ? response.json() : response.text();
      return parse.then(function (data) {
        if (!response.ok) {
          var error = new Error((data && data.error) || response.statusText || "Request failed");
          error.status = response.status;
          error.data = data;
          throw error;
        }
        return data;
      });
    });
  };

  BW.onReady = function (fn) {
    if (document.readyState !== "loading") fn();
    else document.addEventListener("DOMContentLoaded", fn);
  };

  BW.toast = function (message, kind) {
    var stack = document.querySelector(".flash-stack");
    if (!stack) {
      stack = document.createElement("div");
      stack.className = "flash-stack";
      stack.setAttribute("role", "status");
      stack.setAttribute("aria-live", "polite");
      document.body.appendChild(stack);
    }
    var alert = document.createElement("div");
    alert.className = "alert alert--" + (kind || "info");
    var body = document.createElement("div");
    body.className = "alert__body";
    body.textContent = message;
    var close = document.createElement("button");
    close.type = "button";
    close.className = "alert__close";
    close.setAttribute("data-dismiss", "");
    close.setAttribute("aria-label", BW.t("close"));
    close.textContent = "×";
    alert.appendChild(body);
    alert.appendChild(close);
    stack.appendChild(alert);
    setTimeout(function () { alert.remove(); }, 6000);
  };

  function closest(el, selector) {
    return el && el.closest ? el.closest(selector) : null;
  }

  // The Clipboard API exists only in secure contexts: over plain HTTP the text is copied from a selection.
  function copyText(text) {
    var copySelection = function () {
      var focused = document.activeElement;
      var area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.top = "0";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.focus();
      area.select();
      var copied = false;
      try { copied = document.execCommand("copy"); } catch (e) { copied = false; }
      area.remove();
      if (focused && focused.focus) focused.focus();
      return copied;
    };
    var report = function (copied) {
      BW.toast(BW.t(copied ? "copied" : "copy_failed"), copied ? "success" : "error");
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { report(true); }, function () { report(copySelection()); });
    } else {
      report(copySelection());
    }
  }

  // Confirmation prompts
  document.addEventListener("submit", function (event) {
    var form = event.target;
    var submitter = event.submitter;
    var message = (submitter && submitter.getAttribute("data-confirm")) || form.getAttribute("data-confirm");
    if (message && !window.confirm(message)) {
      event.preventDefault();
      return;
    }
    // Avoid double submissions.
    if (!form.hasAttribute("data-allow-resubmit")) {
      if (form.dataset.submitting === "1") { event.preventDefault(); return; }
      form.dataset.submitting = "1";
      setTimeout(function () { form.dataset.submitting = ""; }, 4000);
    }
  }, true);

  document.addEventListener("click", function (event) {
    var target = event.target;

    var link = closest(target, "a[data-confirm]");
    if (link && !window.confirm(link.getAttribute("data-confirm"))) {
      event.preventDefault();
      return;
    }

    var dismiss = closest(target, "[data-dismiss]");
    if (dismiss) {
      var alert = closest(dismiss, ".alert, .banner");
      if (alert) alert.remove();
      return;
    }

    var copy = closest(target, "[data-copy]");
    if (copy) {
      copyText(copy.getAttribute("data-copy"));
      return;
    }

    var opener = closest(target, "[data-dialog-open]");
    if (opener) {
      var dialog = document.getElementById(opener.getAttribute("data-dialog-open"));
      if (dialog && dialog.showModal) { event.preventDefault(); dialog.showModal(); }
      return;
    }

    var closer = closest(target, "[data-dialog-close]");
    if (closer) {
      var parentDialog = closest(closer, "dialog");
      if (parentDialog) { event.preventDefault(); parentDialog.close(); }
      return;
    }

    var toggle = closest(target, "[data-toggle-target]");
    if (toggle) {
      event.preventDefault();
      document.querySelectorAll(toggle.getAttribute("data-toggle-target")).forEach(function (el) {
        el.hidden = !el.hidden;
      });
      toggle.setAttribute("aria-expanded", toggle.getAttribute("aria-expanded") === "true" ? "false" : "true");
      return;
    }

    var print = closest(target, "[data-print]");
    if (print) { event.preventDefault(); window.print(); return; }

    // Close open <details class="menu"> when clicking elsewhere.
    document.querySelectorAll("details.menu[open]").forEach(function (menu) {
      if (!menu.contains(target)) menu.removeAttribute("open");
    });
  });

  document.addEventListener("change", function (event) {
    var el = event.target;
    if (el && el.hasAttribute && el.hasAttribute("data-autosubmit") && el.form) {
      if (el.form.requestSubmit) el.form.requestSubmit(); else el.form.submit();
    }
  });

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      document.body.classList.remove("sidebar-open");
      document.querySelectorAll("details.menu[open]").forEach(function (menu) { menu.removeAttribute("open"); });
    }
  });

  // Signing out after inactivity. A session that does not stay signed in (a shared or public computer) ends
  // after some minutes nobody uses it: <body data-idle-seconds>. Typing, clicking, touching or scrolling here
  // counts; it is reported at most once a minute, with a last report for the end of a burst, and shared with
  // this site's other tabs. Once nobody used any of them for the whole time, the page gives way to the sign-in
  // page (data-idle-url), so what was on the screen is gone too.
  BW.onReady(function () {
    var body = document.body;
    var seconds = Number(body.getAttribute("data-idle-seconds")) || 0;
    var activityUrl = body.getAttribute("data-idle-activity");
    var idleUrl = body.getAttribute("data-idle-url");
    if (!seconds || !activityUrl || !idleUrl) return;
    var KEY = "bw-last-activity";
    var REPORT_EVERY = 60000;
    var last = Date.now();
    var reported = Date.now();
    var stored = 0;
    var pending = null;
    function shared() {
      try { return Number(localStorage.getItem(KEY)) || 0; } catch (e) { return 0; }
    }
    function report() {
      pending = null;
      reported = Date.now();
      fetch(activityUrl, {
        method: "POST", credentials: "same-origin", keepalive: true,
        headers: { "X-CSRF-Token": BW.csrf(), "Accept": "application/json" }
      }).catch(function () { /* offline: the next report says it */ });
    }
    function activity() {
      last = Date.now();
      if (last - stored > 5000) {
        stored = last;
        try { localStorage.setItem(KEY, String(last)); } catch (e) { /* storage off: this tab keeps its own time */ }
      }
      var wait = reported + REPORT_EVERY - last;
      if (wait <= 0) report();
      else if (!pending) pending = setTimeout(report, wait);
    }
    ["pointerdown", "keydown", "wheel", "touchstart", "scroll"].forEach(function (type) {
      window.addEventListener(type, activity, { capture: true, passive: true });
    });
    function check() {
      if (Date.now() - Math.max(last, shared()) < seconds * 1000) return;
      location.replace(idleUrl + "?next=" + encodeURIComponent(location.pathname + location.search));
    }
    setInterval(check, 15000);
    document.addEventListener("visibilitychange", function () { if (!document.hidden) check(); });
  });

  // Sidebar (mobile drawer) and theme
  BW.onReady(function () {
    var toggle = document.querySelector("[data-sidebar-toggle]");
    if (toggle) {
      toggle.addEventListener("click", function () {
        var open = document.body.classList.toggle("sidebar-open");
        toggle.setAttribute("aria-expanded", open ? "true" : "false");
      });
    }

    var themeButton = document.querySelector("[data-theme-toggle]");
    if (themeButton) {
      themeButton.addEventListener("click", function () {
        var root = document.documentElement;
        var next = root.getAttribute("data-theme") === "light" ? "dark" : "light";
        root.setAttribute("data-theme", next);
        try { localStorage.setItem("bw-theme", next); } catch (e) { /* storage disabled */ }
        document.cookie = "bw_theme=" + next + ";path=/;max-age=31536000;samesite=lax";
      });
    }

    // Remember which sidebar tree nodes are open.
    var tree = document.querySelector("[data-nav-tree]");
    if (tree) {
      var saved = {};
      try { saved = JSON.parse(localStorage.getItem("bw-nav-open") || "{}"); } catch (e) { saved = {}; }
      tree.querySelectorAll("details[data-node]").forEach(function (details) {
        var id = details.getAttribute("data-node");
        if (saved[id] === true) details.open = true;
        if (saved[id] === false && !details.hasAttribute("data-current")) details.open = false;
        details.addEventListener("toggle", function () {
          saved[id] = details.open;
          try { localStorage.setItem("bw-nav-open", JSON.stringify(saved)); } catch (e) { /* ignore */ }
        });
      });
    }

    // A code block or table that scrolls sideways must be reachable with the keyboard.
    var scrollBlocks = document.querySelectorAll("pre, .table-wrap");
    var focusScrollingBlocks = function () {
      scrollBlocks.forEach(function (block) {
        if (block.scrollWidth > block.clientWidth) block.setAttribute("tabindex", "0");
        else block.removeAttribute("tabindex");
      });
    };
    focusScrollingBlocks();
    window.addEventListener("resize", focusScrollingBlocks);

    // Flash messages fade out on their own.
    document.querySelectorAll(".flash-stack .alert[data-autohide]").forEach(function (alert) {
      setTimeout(function () { alert.remove(); }, 7000);
    });
  });
})();
