/* Portal behaviours: mobile menu, the "Go to" menu, theme label, remembered sections (opened for a field the
   browser refuses), dismissible banners, resumable archive uploads, the custom domain checklist and an
   account's connected accounts. No inline handlers. */
(function () {
  "use strict";
  var BW = window.BW;

  BW.onReady(function () {
    // Small screens: the top bar links fold into a menu.
    var navToggle = document.querySelector("[data-nav-toggle]");
    var nav = navToggle && document.getElementById(navToggle.getAttribute("aria-controls"));
    if (nav) {
      navToggle.addEventListener("click", function () {
        var open = nav.classList.toggle("is-open");
        navToggle.setAttribute("aria-expanded", open ? "true" : "false");
      });
      document.addEventListener("keydown", function (event) {
        if (event.key === "Escape" && nav.classList.contains("is-open")) {
          nav.classList.remove("is-open");
          navToggle.setAttribute("aria-expanded", "false");
          navToggle.focus();
        }
      });
      document.addEventListener("click", function (event) {
        if (!nav.contains(event.target) && !navToggle.contains(event.target)) {
          nav.classList.remove("is-open");
          navToggle.setAttribute("aria-expanded", "false");
        }
      });
    }

    // The "Go to" menu: a <details> disclosure that works without scripts. Here its toggle says whether it is
    // open (aria-expanded) and which list it controls; Escape closes it and returns to the toggle, a click
    // elsewhere closes it, and the arrow keys move between its links.
    var goto = document.querySelector("details[data-goto-menu]");
    var gotoToggle = goto && goto.querySelector("summary");
    var gotoList = goto && goto.querySelector("ul.goto-menu__list");
    if (gotoToggle && gotoList) {
      var gotoLinks = function () { return Array.prototype.slice.call(gotoList.querySelectorAll("a")); };
      var gotoSync = function () { gotoToggle.setAttribute("aria-expanded", goto.open ? "true" : "false"); };
      gotoToggle.setAttribute("aria-controls", gotoList.id);
      gotoSync();
      goto.addEventListener("toggle", gotoSync);
      goto.addEventListener("keydown", function (event) {
        if (event.key === "Escape" && goto.open) {
          event.preventDefault();
          event.stopPropagation();
          goto.open = false;
          gotoSync();
          gotoToggle.focus();
          return;
        }
        if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
        var links = gotoLinks();
        if (!links.length) return;
        event.preventDefault();
        if (!goto.open) { goto.open = true; gotoSync(); }
        var index = links.indexOf(document.activeElement);
        var next = event.key === "ArrowDown" ? (index + 1) % links.length
          : (index <= 0 ? links.length - 1 : index - 1);
        links[next].focus();
      });
      document.addEventListener("click", function (event) {
        if (goto.open && !goto.contains(event.target)) { goto.open = false; gotoSync(); }
      });
    }

    // Fields that only count while a checkbox is ticked (data-enabled-by="<checkbox name>") or while one choice
    // of a radio group is picked (data-enabled-by="<radio name>=<value>") are disabled until then.
    document.querySelectorAll("[data-enabled-by]").forEach(function (group) {
      var form = group.closest("form");
      var rule = group.getAttribute("data-enabled-by").split("=");
      if (!form) return;
      var sync;
      if (rule.length === 2) {
        var radios = Array.from(form.querySelectorAll('input[type="radio"][name="' + rule[0] + '"]'));
        if (!radios.length) return;
        sync = function () { group.disabled = !radios.some(function (radio) { return radio.checked && radio.value === rule[1]; }); };
        radios.forEach(function (radio) { radio.addEventListener("change", sync); });
      } else {
        var box = form.querySelector('input[type="checkbox"][name="' + rule[0] + '"]');
        if (!box) return;
        sync = function () { group.disabled = !box.checked; };
        box.addEventListener("change", sync);
      }
      sync();
    });

    // Fields that only apply to some choices of a select (data-shown-unless="<select name>=<value>", or
    // data-shown-when for the one choice they belong to).
    document.querySelectorAll("[data-shown-unless], [data-shown-when]").forEach(function (field) {
      var when = field.hasAttribute("data-shown-when");
      var rule = field.getAttribute(when ? "data-shown-when" : "data-shown-unless").split("=");
      var form = field.closest("form");
      var select = form && form.querySelector('select[name="' + rule[0] + '"]');
      if (!select) return;
      function sync() { field.hidden = when ? select.value !== rule[1] : select.value === rule[1]; }
      select.addEventListener("change", sync);
      sync();
    });

    // Signed-out theme button: bananawiki.js flips the theme, this keeps the label in step.
    var themeButton = document.querySelector("[data-theme-toggle][data-label-light]");
    if (themeButton) {
      themeButton.addEventListener("click", function () {
        var light = document.documentElement.getAttribute("data-theme") === "light";
        themeButton.textContent = themeButton.getAttribute(light ? "data-label-dark" : "data-label-light");
      });
    }

    // Collapsible sections with data-remember keep their open state across saves.
    document.querySelectorAll("details[data-remember][id]").forEach(function (details) {
      var key = "bwh-open-" + location.pathname + "-" + details.id;
      try {
        var saved = sessionStorage.getItem(key);
        if (saved === "1") details.open = true;
        else if (saved === "0" && location.hash !== "#" + details.id) details.open = false;
      } catch (e) { /* storage off */ }
      details.addEventListener("toggle", function () {
        try { sessionStorage.setItem(key, details.open ? "1" : "0"); } catch (e) { /* storage off */ }
      });
    });

    // A minimum length counts the text without the spaces at its ends, as the server does (data-min-trimmed,
    // with the message to show in data-min-message): the browser's own minlength counts them.
    document.querySelectorAll("[data-min-trimmed]").forEach(function (field) {
      var minimum = parseInt(field.getAttribute("data-min-trimmed"), 10) || 0;
      var message = field.getAttribute("data-min-message") || "";
      function check() {
        var length = Array.from(field.value.trim()).length;
        field.setCustomValidity(field.value.length > 0 && length < minimum ? message : "");
      }
      field.addEventListener("input", check);
      check();
    });

    // The header's Save checks fields in collapsed sections too: one the browser refuses opens its section,
    // so the browser can point at it.
    document.addEventListener("invalid", function (event) {
      var parent = event.target;
      while (parent) {
        if (parent.tagName === "DETAILS") parent.open = true;
        parent = parent.parentElement;
      }
    }, true);

    // Following a section link also opens a collapsed section containing it.
    function revealSection(hash) {
      hash = typeof hash === "string" ? hash : location.hash;
      if (!hash) return;
      var target;
      try { target = document.getElementById(decodeURIComponent(hash.slice(1))); } catch (e) { return; }
      if (!target) return;
      var parent = target;
      while (parent) {
        if (parent.tagName === "DETAILS") parent.open = true;
        parent = parent.parentElement;
      }
    }
    revealSection();
    window.addEventListener("hashchange", revealSection);
    document.querySelectorAll('.account-index a[href^="#"]').forEach(function (link) {
      link.addEventListener("click", function () {
        revealSection(link.getAttribute("href"));
      });
    });

    document.querySelectorAll("[data-banner-id]").forEach(function (banner) {
      var key = "bwh-banner-" + banner.getAttribute("data-banner-id") + "-" + banner.getAttribute("data-banner-revision");
      try { if (localStorage.getItem(key) === "1") { banner.remove(); return; } } catch (e) { /* storage off */ }
      var close = banner.querySelector("[data-banner-dismiss]");
      if (close) {
        close.addEventListener("click", function () {
          try { localStorage.setItem(key, "1"); } catch (e) { /* storage off */ }
          banner.remove();
        });
      }
    });

    document.querySelectorAll("form[data-chunked-upload]").forEach(function (form) {
      form.addEventListener("submit", function (event) {
        if (event.defaultPrevented) return;
        var input = form.querySelector("input[type=file]");
        if (!input || !input.files || !input.files.length || !window.fetch) return;
        event.preventDefault();
        if (form.getAttribute("aria-busy") === "true") return;
        upload(form, input.files[0]);
      });
    });

    // Custom domain page: look at the DNS records every half minute until the domain is verified; the server
    // verifies it as soon as both records are right, and the page then reloads to show it active.
    document.querySelectorAll("[data-domain-check][data-url]").forEach(watchDomain);

    // An account's page, for administrators: the apps say within seconds which account it has there.
    document.querySelectorAll("[data-connected][data-url]").forEach(watchConnected);
  });

  // Ask for the section again while an app still has something to answer. It is replaced only when it changed and
  // nobody is in the middle of it: an open dialog keeps what was typed there, and the focus stays where it is.
  function watchConnected(box) {
    var url = box.getAttribute("data-url");
    var shown = null;
    var failures = 0;
    function check() {
      if (document.hidden) { window.setTimeout(check, 2000); return; }
      BW.fetchJSON(url, { method: "POST", body: new FormData() }).then(function (data) {
        failures = 0;
        var busy = box.querySelector("dialog[open]") || box.contains(document.activeElement);
        if (typeof data.html === "string" && data.html !== shown && !busy) {
          box.innerHTML = data.html;  // rendered and escaped by the portal
          shown = data.html;
        }
        if (data.poll > 0 || (busy && data.html !== shown)) window.setTimeout(check, Math.max(2, data.poll) * 1000);
      }).catch(function () {
        failures += 1;
        if (failures < 5) window.setTimeout(check, 4000 * failures);
      });
    }
    check();
  }

  function watchDomain(box) {
    var url = box.getAttribute("data-url");
    var every = Math.max(15, parseInt(box.getAttribute("data-poll"), 10) || 30) * 1000;
    var failures = 0;
    var timer = null;
    function later(ms) {
      window.clearTimeout(timer);
      timer = window.setTimeout(check, ms);
    }
    function check() {
      if (document.hidden) { later(every); return; }  // a tab in the background waits
      BW.fetchJSON(url, { method: "POST" }).then(function (data) {
        failures = 0;
        if (typeof data.html === "string") box.innerHTML = data.html;  // rendered and escaped by the portal
        if (data.verified || data.state === "active") { window.location.reload(); return; }
        if (data.poll > 0) later(data.poll * 1000);
      }).catch(function (error) {
        failures += 1;
        var wait = error.data && error.data.poll;
        if (error.status === 409 || failures > 5) return;  // nothing to check any more, or the server keeps failing
        later((wait > 0 ? wait * 1000 : every) * failures);
      });
    }
    document.addEventListener("visibilitychange", function () { if (!document.hidden) later(1000); });
    later(box.children.length ? every : 2000);  // a checklist the page already shows is fresh
  }

  function post(url, data) {
    return BW.fetchJSON(url, { method: "POST", body: data });
  }

  function upload(form, file) {
    var status = form.querySelector("[data-upload-status]");
    var buttons = Array.from(form.querySelectorAll("button[type=submit], button:not([type]), input[type=submit]"));
    var disabled = buttons.map(function (button) { return button.disabled; });
    form.setAttribute("aria-busy", "true");
    buttons.forEach(function (button) { button.disabled = true; });
    var base = form.getAttribute("data-chunked-upload");
    var start = new FormData(form);
    start.delete(form.querySelector("input[type=file]").name);
    start.set("filename", file.name);
    start.set("size", String(file.size));
    function say(text) { if (status) status.textContent = text; }
    post(base + "/start", start).then(function (answer) {
      var id = answer.upload_id, size = answer.chunk_size, offset = 0;
      if (typeof id !== "string" || !id || !Number.isSafeInteger(size) || size <= 0) {
        throw new Error(BW.t("upload_failed"));
      }
      function next() {
        if (offset >= file.size) return post(base + "/" + id + "/complete", new FormData());
        var data = new FormData();
        data.set("offset", String(offset));
        data.set("chunk", file.slice(offset, offset + size), "chunk");
        return post(base + "/" + id, data).then(function (reply) {
          if (!Number.isSafeInteger(reply.received) || reply.received <= offset || reply.received > file.size) {
            throw new Error(BW.t("upload_failed"));
          }
          offset = reply.received;
          say(BW.t("upload_progress", { percent: Math.floor(offset * 100 / file.size) }));
          return next();
        });
      }
      return next();
    }).then(function (done) {
      say(done.message || "");
      if (done.redirect) window.location.assign(done.redirect);
    }).catch(function (error) {
      say(error.message || BW.t("upload_failed"));
    }).finally(function () {
      form.removeAttribute("aria-busy");
      buttons.forEach(function (button, index) { button.disabled = disabled[index]; });
    });
  }
})();
