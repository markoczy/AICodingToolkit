// Polls a fingerprint of the task files. On a change the page fetches itself again and swaps in the new
// content in place. The board keeps the search text and each column's scroll position. A task page fetches
// the task by its id (so a task moved to another state is followed there), swaps the read-only parts and keeps
// every answer or note form that holds text or has the focus as it is (text, cursor, focus), giving it the new
// version hash; a kept form whose question is gone stays with a note and can't be sent. When a page fetch fails,
// the page retries only after a pause instead of on every poll. The keyword search runs on the server: the board
// is fetched with the search text (`q`) a moment after the last keystroke and swapped in like a refresh; every
// word must occur (case-insensitive) in a task's id, title, owner, external ticket or text. The text is kept
// for the browser tab (sessionStorage), not in the address. Enter on a task number (123 or T123) opens that task,
// wherever it is and whatever the filters show. The plan view has nothing to refresh. The header's sun/moon switch changes
// between the dark and the light theme and keeps the choice in localStorage (base.html applies it on load).
// The phone layout (board.css, below 720px) gets its state here: which states of the board are open (the ones
// the user opened, kept in localStorage; while the board is narrowed down by a search or by "Waiting on: me",
// every state that has cards), the list of the tasks that wait on this board's person above the states, the
// "Filters" button, and "Details" on a task page (open or closed, kept in localStorage). At any other width
// none of it shows.
(function () {
  var body = document.body;
  var known = body.dataset.fingerprint;
  var interval = parseInt(body.dataset.refreshMs, 10) || 5000;
  var url = body.dataset.fingerprintUrl;
  var search = document.getElementById("search");
  var notice = document.getElementById("changed");
  var noticeKind = null;
  var SEARCH_KEY = "taskBoardSearch";
  var SEARCH_DELAY_MS = 250;
  var RETRY_MS = 60000;
  var failed = null;
  var retryAt = 0;
  // The number of the latest fetch of the board: the answer to an older one is dropped.
  var fetches = 0;
  var searchTimer = null;

  // The address the board is fetched from: this page with the search text.
  function liveUrl() {
    var address = new URL(window.location.href);
    var query = search ? search.value.trim() : "";
    if (query) { address.searchParams.set("q", query); } else { address.searchParams.delete("q"); }
    return address.toString();
  }

  function remember() {
    try { window.sessionStorage.setItem(SEARCH_KEY, search.value); } catch (e) {}
  }

  // Enter in the search field: a task number, with or without its prefix, opens the task's page. Anything else,
  // and a number no task has, leaves the field as it is (the browser shows "No task ..." at the field).
  function openTask() {
    var query = search.value.trim();
    if (!/^[a-z]*\d+$/i.test(query) || !search.dataset.locateUrl) { return; }
    fetch(search.dataset.locateUrl + "?q=" + encodeURIComponent(query), {cache: "no-store"})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (found) {
        if (search.value.trim() !== query) { return; }
        if (found && found.url) {
          // The number was a jump, not a filter: the board is unfiltered when the user comes back.
          try { window.sessionStorage.removeItem(SEARCH_KEY); } catch (e) {}
          window.location.href = found.url;
          return;
        }
        search.setCustomValidity("No task " + query);
        search.reportValidity();
      })
      .catch(function () {});
  }

  function showNotice(kind, text, linkText, href, after) {
    notice.textContent = text + " ";
    var link = document.createElement("a");
    link.href = href;
    link.textContent = linkText;
    notice.appendChild(link);
    if (after) { notice.appendChild(document.createTextNode(" " + after)); }
    notice.hidden = false;
    noticeKind = kind;
  }

  function showReloadNotice() {
    showNotice("reload", "The task files changed on disk.", "Reload", window.location.href,
               "to see the current version.");
  }

  function boardUrl() {
    var brand = document.querySelector(".tb-brand");
    return brand ? brand.href : "/";
  }

  function parse(html) {
    return new DOMParser().parseFromString(html, "text/html");
  }

  // Fetches the board (with the search text) and swaps it in. Resolves to true when the page is up to date
  // (known too) or a newer fetch took over, and to false when the page could not be fetched. keepScroll: the
  // columns stay where they are scrolled to (a refresh); a new search shows each column from its top.
  function fetchBoard(keepScroll) {
    var mine = ++fetches;
    return fetch(liveUrl(), {cache: "no-store"})
      .then(function (r) { return r.ok ? r.text() : null; })
      .then(function (html) {
        if (mine !== fetches) { return true; }
        if (html === null) { return false; }
        var page = parse(html);
        var fresh = page.getElementById("board-live");
        var live = document.getElementById("board-live");
        if (!fresh || !live) {
          window.location.reload();
          return true;
        }
        var scrolls = {};
        live.querySelectorAll(".column").forEach(function (c) { scrolls[c.dataset.state] = c.scrollTop; });
        var board = live.querySelector(".board");
        var boardLeft = board ? board.scrollLeft : 0;
        var pageLeft = window.scrollX;
        var pageTop = window.scrollY;
        live.innerHTML = fresh.innerHTML;
        dressBoard();
        if (keepScroll) {
          live.querySelectorAll(".column").forEach(function (c) {
            if (scrolls[c.dataset.state]) { c.scrollTop = scrolls[c.dataset.state]; }
          });
          // At phone width the page scrolls, not the columns.
          window.scrollTo(pageLeft, pageTop);
        }
        board = live.querySelector(".board");
        if (board) { board.scrollLeft = boardLeft; }
        known = page.body.dataset.fingerprint || known;
        return true;
      });
  }

  function refreshBoard() {
    return fetchBoard(true);
  }

  // The search: the board as the server filters it. While the answer is on its way the board is dimmed; when
  // the server does not answer, the cards stay as they are and a notice says so.
  function runSearch() {
    var live = document.getElementById("board-live");
    if (!live) { return; }
    window.clearTimeout(searchTimer);
    live.classList.add("pending");
    var mine = fetches + 1;
    fetchBoard(false).catch(function () { return false; }).then(function (ok) {
      if (mine !== fetches) { return; }
      live.classList.remove("pending");
      if (!ok) {
        showNotice("search", "The board did not answer, so the cards are not the ones of this search.", "Reload",
                   window.location.href);
      } else if (noticeKind === "search") {
        notice.hidden = true;
        noticeKind = null;
      }
    });
  }

  function searchSoon() {
    window.clearTimeout(searchTimer);
    searchTimer = window.setTimeout(runSearch, SEARCH_DELAY_MS);
  }

  function formsOf(root) {
    var out = {};
    root.querySelectorAll("form[data-form]").forEach(function (f) { out[f.dataset.form] = f; });
    return out;
  }

  function setFormNote(form, text) {
    var note = form.querySelector(".form-note");
    if (!text) {
      if (note) { note.remove(); }
      return;
    }
    if (!note) {
      note = document.createElement("p");
      note.className = "form-note tb-message tb-message-error";
      form.insertBefore(note, form.firstChild);
    }
    note.textContent = text;
  }

  function setSendable(form, sendable) {
    form.querySelectorAll("button[type=submit]").forEach(function (b) { b.disabled = !sendable; });
  }

  // Forms the user is working in: text in the field, or the focus inside the form.
  function formsInUse(live) {
    var active = document.activeElement;
    return Array.prototype.filter.call(live.querySelectorAll("form[data-form]"), function (form) {
      var field = form.querySelector("textarea");
      return field && (field.value !== "" || form.contains(active));
    });
  }

  // Puts a form the user is working in into the fetched content: in place of the fetched form of the same
  // kind and question (taking over its action, label and hidden version and token fields), or, when the fetched
  // page has no such form any more, next to the other forms with a note and its button disabled.
  function keepForm(form, fresh, freshForms) {
    var match = freshForms[form.dataset.form];
    if (match) {
      match.querySelectorAll("input[type=hidden]").forEach(function (input) {
        var own = form.querySelector('input[type=hidden][name="' + input.name + '"]');
        if (own) { own.value = input.value; }
      });
      form.setAttribute("action", match.getAttribute("action"));
      var label = form.querySelector("label");
      var freshLabel = match.querySelector("label");
      if (label && freshLabel) { label.replaceWith(freshLabel); }
      setFormNote(form, null);
      setSendable(form, true);
      match.replaceWith(form);
      return;
    }
    var isAnswer = form.dataset.form.indexOf("answer:") === 0;
    setFormNote(form, isAnswer
      ? "This question was answered or removed meanwhile. Your text is kept here so you can copy it; it can't be sent."
      : "Notes can't be added to this task now. Your text is kept here so you can copy it.");
    setSendable(form, false);
    var input = fresh.querySelector("section.input") || fresh;
    var noteForm = freshForms.note;
    if (isAnswer && noteForm && noteForm.parentNode === input) {
      input.insertBefore(form, noteForm);
    } else {
      input.appendChild(form);
    }
  }

  function swapTask(page) {
    var live = document.getElementById("task-live");
    var head = document.getElementById("task-head");
    var fresh = page.getElementById("task-live");
    var freshHead = page.getElementById("task-head");
    var active = document.activeElement;
    var caret = null;
    if (active && active.tagName === "TEXTAREA" && live.contains(active)) {
      caret = {field: active, start: active.selectionStart, end: active.selectionEnd,
               direction: active.selectionDirection, scroll: active.scrollTop};
    }
    var scrollX = window.scrollX;
    var scrollY = window.scrollY;
    var freshForms = formsOf(fresh);
    formsInUse(live).forEach(function (form) { keepForm(form, fresh, freshForms); });
    Array.prototype.forEach.call(fresh.attributes, function (a) { live.setAttribute(a.name, a.value); });
    live.replaceChildren.apply(live, Array.prototype.slice.call(fresh.childNodes));
    head.replaceChildren.apply(head, Array.prototype.slice.call(freshHead.childNodes));
    dressTask();
    document.title = page.title;
    if (caret && document.contains(caret.field)) {
      caret.field.focus({preventScroll: true});
      try { caret.field.setSelectionRange(caret.start, caret.end, caret.direction); } catch (e) {}
      caret.field.scrollTop = caret.scroll;
    }
    window.scrollTo(scrollX, scrollY);
  }

  function markGone(live) {
    live.querySelectorAll("form[data-form]").forEach(function (form) {
      setFormNote(form, "The task file is gone. Your text is kept here so you can copy it.");
      setSendable(form, false);
    });
  }

  // The task is fetched by its id, which redirects to wherever its file is now; a 404 means it is gone.
  function refreshTask(seen) {
    var live = document.getElementById("task-live");
    if (!live || !document.getElementById("task-head")) {
      showReloadNotice();
      known = seen;
      return Promise.resolve(true);
    }
    return fetch(live.dataset.locateUrl, {cache: "no-store"}).then(function (r) {
      if (r.status === 404) {
        markGone(live);
        showNotice("gone", "This task's file is no longer on the board (deleted, or renamed to another id).",
                   "Back to the board", boardUrl());
        known = seen;
        return true;
      }
      if (!r.ok && r.status < 500) {
        showReloadNotice();
        known = seen;
        return true;
      }
      if (!r.ok) { return false; }
      return r.text().then(function (html) {
        var page = parse(html);
        if (!page.getElementById("task-live") || !page.getElementById("task-head")) {
          showReloadNotice();
          known = seen;
          return true;
        }
        var oldUrl = live.dataset.taskUrl;
        swapTask(page);
        var newUrl = live.dataset.taskUrl;
        if (newUrl !== oldUrl) {
          try { window.history.replaceState(null, "", newUrl); } catch (e) {}
          showNotice("moved", "This task moved to " + live.dataset.state + "; the page now shows it there.",
                     "Back to the board", boardUrl());
        } else if (noticeKind !== "moved") {
          notice.hidden = true;
          noticeKind = null;
        }
        known = page.body.dataset.fingerprint || seen;
        return true;
      });
    });
  }

  function poll() {
    fetch(url, {cache: "no-store"})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        if (!data || data.fingerprint === known) { return; }
        var seen = data.fingerprint;
        if (seen === failed && Date.now() < retryAt) { return; }
        var refresh = body.dataset.mode === "board" ? refreshBoard : refreshTask;
        return refresh(seen).catch(function () { return false; }).then(function (ok) {
          if (ok) {
            failed = null;
          } else {
            failed = seen;
            retryAt = Date.now() + RETRY_MS;
          }
        });
      })
      .catch(function () {})
      .then(function () { setTimeout(poll, interval); });
  }
  if (body.dataset.mode !== "plan") { setTimeout(poll, interval); }

  var THEME_KEY = "taskBoardTheme";
  var themeToggle = document.getElementById("theme-toggle");
  // The switch is "on" in the dark theme; board.css draws it from aria-checked.
  function showTheme() {
    var light = document.documentElement.dataset.theme === "light";
    themeToggle.setAttribute("aria-checked", light ? "false" : "true");
    themeToggle.title = light ? "Switch to the dark theme" : "Switch to the light theme";
  }
  if (themeToggle) {
    showTheme();
    themeToggle.hidden = false;
    themeToggle.addEventListener("click", function () {
      var light = document.documentElement.dataset.theme !== "light";
      if (light) { document.documentElement.dataset.theme = "light"; }
      else { delete document.documentElement.dataset.theme; }
      try { window.localStorage.setItem(THEME_KEY, light ? "light" : "dark"); } catch (e) {}
      showTheme();
    });
  }

  if (search) {
    // A search in the address (`?q=`, a link someone made) is what the server rendered: it goes into the field.
    // Otherwise the tab's stored search applies, and the board is fetched with it.
    var rendered = new URL(window.location.href).searchParams.get("q") || "";
    var kept = "";
    try { kept = window.sessionStorage.getItem(SEARCH_KEY) || ""; } catch (e) {}
    search.value = rendered || kept;
    search.parentElement.hidden = false;
    search.addEventListener("input", function () {
      search.setCustomValidity("");
      narrowedChoice = {};
      remember();
      searchSoon();
    });
    search.addEventListener("keydown", function (e) {
      if (e.key === "Escape") {
        search.value = "";
        search.setCustomValidity("");
        narrowedChoice = {};
        remember();
        runSearch();
      }
      if (e.key === "Enter") { openTask(); }
    });
    if (rendered) { remember(); } else if (kept) { runSearch(); }
  }

  var filters = document.querySelector("form.filters");
  if (filters) {
    // The "Waiting on" choice is remembered per browser (localStorage) and applied when the page is opened
    // without one in its address.
    var waiting = filters.querySelector("select[name=waiting]");
    var WAITING_KEY = "taskBoardWaiting";
    if (waiting) {
      var stored = "";
      try { stored = window.localStorage.getItem(WAITING_KEY) || ""; } catch (e) {}
      if (stored && !/[?&]waiting=/.test(window.location.search) && waiting.value !== stored) {
        waiting.value = stored;
        if (waiting.value === stored) { filters.submit(); }
      }
    }
    filters.addEventListener("change", function () {
      if (waiting) {
        try { window.localStorage.setItem(WAITING_KEY, waiting.value); } catch (e) {}
      }
      filters.submit();
    });
  }

  // ---- The phone layout's state (see the head of this file) ----

  var OPEN_KEY = "taskBoardOpenStates";
  var FIELDS_KEY = "taskBoardDetails";
  // The states the user opened, and what they opened or closed while the board is narrowed down (kept until
  // the search text changes or the page is left).
  var openStates = {};
  var narrowedChoice = {};
  try {
    JSON.parse(window.localStorage.getItem(OPEN_KEY) || "[]").forEach(function (s) { openStates[s] = true; });
  } catch (e) {}

  function filterValue(name) {
    var field = filters ? filters.querySelector('select[name="' + name + '"]') : null;
    return field ? field.value : "";
  }

  // Narrowed down: a search, or the filter "Waiting on: me". Then every state that has cards is open.
  function narrowed() {
    return (search !== null && search.value.trim() !== "") || filterValue("waiting") === "me";
  }

  function isOpen(column) {
    var state = column.dataset.state;
    if (narrowed()) {
      return state in narrowedChoice ? narrowedChoice[state] : column.querySelector(".card") !== null;
    }
    return openStates[state] === true;
  }

  function showOpen(part, toggle, open) {
    part.classList.toggle("open", open);
    if (toggle) { toggle.setAttribute("aria-expanded", open ? "true" : "false"); }
  }

  // The cards that wait on this board's person, once more above the states, each with its state. Not while the
  // board is narrowed down: then the open states show them.
  function listWaiting(live) {
    var board = live.querySelector(".board");
    if (!board || narrowed()) { return; }
    var cards = live.querySelectorAll(".column .card.waiting-user");
    var list = document.createElement("section");
    list.className = "waiting-list";
    if (cards.length) {
      var head = document.createElement("h2");
      head.textContent = "Waiting on you ";
      var count = document.createElement("span");
      count.className = "count";
      count.textContent = cards.length;
      head.appendChild(count);
      list.appendChild(head);
    } else {
      var none = document.createElement("p");
      none.className = "tb-muted";
      var selection = filters !== null &&
        Array.prototype.some.call(filters.querySelectorAll("select"), function (s) { return s.value !== ""; });
      none.textContent = selection ? "Nothing in this selection waits on you." : "Nothing waits on you.";
      list.appendChild(none);
    }
    cards.forEach(function (card) {
      var copy = card.cloneNode(true);
      var meta = copy.querySelector(".meta");
      var column = card.closest(".column");
      if (meta && column) {
        var state = document.createElement("span");
        state.textContent = column.dataset.state;
        meta.insertBefore(state, meta.firstChild);
      }
      list.appendChild(copy);
    });
    board.parentNode.insertBefore(list, board);
  }

  // After every rendering of the board (the page itself, a refresh, a search): which states are open, and the
  // list of what waits.
  function dressBoard() {
    var live = document.getElementById("board-live");
    if (!live) { return; }
    live.querySelectorAll(".column").forEach(function (column) {
      showOpen(column, column.querySelector(".column-toggle"), isOpen(column));
    });
    listWaiting(live);
  }

  // After every rendering of a task: "Details" open or closed, as it was left.
  function dressTask() {
    var fields = document.querySelector("#task-live .task-fields");
    if (!fields) { return; }
    var open = false;
    try { open = window.localStorage.getItem(FIELDS_KEY) === "open"; } catch (e) {}
    showOpen(fields, fields.querySelector(".fields-toggle"), open);
  }

  // The clicks are taken at #board-live and #task-live, which stay when their content is replaced.
  var boardLive = document.getElementById("board-live");
  if (boardLive) {
    boardLive.addEventListener("click", function (e) {
      var toggle = e.target.closest(".column-toggle");
      var column = toggle ? toggle.closest(".column") : null;
      if (!column) { return; }
      var open = !column.classList.contains("open");
      var state = column.dataset.state;
      if (narrowed()) {
        narrowedChoice[state] = open;
      } else {
        if (open) { openStates[state] = true; } else { delete openStates[state]; }
        try { window.localStorage.setItem(OPEN_KEY, JSON.stringify(Object.keys(openStates))); } catch (err) {}
      }
      showOpen(column, toggle, open);
    });
  }
  var taskLive = document.getElementById("task-live");
  if (taskLive) {
    taskLive.addEventListener("click", function (e) {
      var toggle = e.target.closest(".fields-toggle");
      var fields = toggle ? toggle.closest(".task-fields") : null;
      if (!fields) { return; }
      var open = !fields.classList.contains("open");
      try { window.localStorage.setItem(FIELDS_KEY, open ? "open" : "closed"); } catch (err) {}
      showOpen(fields, toggle, open);
    });
  }
  var filtersToggle = document.getElementById("filters-toggle");
  if (filtersToggle && filters) {
    filtersToggle.addEventListener("click", function () {
      showOpen(filters, filtersToggle, !filters.classList.contains("open"));
    });
  }
  dressBoard();
  dressTask();

  // The header line of the periodic update (only when the board updates): refreshed from /api/update.
  var banner = document.getElementById("update-banner");
  var UPDATE_POLL_MS = 15000;
  function pollUpdate() {
    fetch(banner.dataset.updateUrl, {cache: "no-store"})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (info) {
        if (!info) { return; }
        banner.textContent = info.text || "";
        banner.hidden = !info.text;
        banner.className = "update-banner " + (info.level || "");
      })
      .catch(function () {})
      .then(function () { setTimeout(pollUpdate, UPDATE_POLL_MS); });
  }
  if (banner && banner.dataset.updateUrl) {
    setTimeout(pollUpdate, UPDATE_POLL_MS);
  }
})();
