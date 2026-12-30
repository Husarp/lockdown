// The suggestions under the Add tab's search box: your earlier sites ("mine"), the popular sites and the installed apps /
// Steam games that match the typed text. Python ranks them and applies the dropdown's cap of Settings > Search
// (Api `suggest_counted`, 0 = all matches).
//   header "SUGGESTIONS · “typed”", rows (icon, name cut at 30 letters, host or "exe · Steam game", a site / app badge;
//   a category of the built-in site list is first, with the number of sites and a category badge),
//   rows past 8 scroll, a line "12 more matches not shown" when the cap left some out (js/searchcap.js),
//   a foot "Steam games sit under Steam" with "Clear my suggestions" while a "mine" row shows.
//   Up / Down choose, Enter or a click picks, Esc hides it, and it hides when the box loses the focus - so no timer watches
//   the window (the old window polled Win32 every 250 ms for that).
// The caller debounces (120 ms) and calls update(text); the dropdown makes its own Api call, drops answers that came too
// late, and paints with row nodes it keeps (never an innerHTML of the whole list).
// `kind: "sites"` is the same dropdown for the boxes that take a site only (Site protection's "Allowed anyway", the list
// dialog): no apps, no "Steam games" foot. attachSiteSuggest() wires one to such a box.
import { ld } from "./bridge.js";
import { iconKey, iconUrl, wireIconReady } from "./appicon.js";
import { moreText } from "./searchcap.js";
import { el, ic, setText } from "./ui.js";

export const MAX_NAME_CHARS = 30;

/** A name cut to 30 letters with an ellipsis. */
export const clip = (name, n = MAX_NAME_CHARS) => (name.length > n ? name.slice(0, n - 1) + "…" : name);
export const headerText = (typed) => (typed ? `SUGGESTIONS · “${typed}”` : "SUGGESTIONS");
/** "55 sites": the size of a category of the built-in site list. */
export const siteCount = (n) => `${n} site${n === 1 ? "" : "s"}`;
export const subText = (m) => (m.kind === "category" ? siteCount(m.count) : m.kind === "app" ? m.exe + (m.steam ? " · Steam game" : "")
  : m.category ? `${m.host} · ${m.category}` : m.host);
const badgeOf = (m) => (m.kind === "category" ? "category" : m.kind === "app" ? "app" : "site");
export const anyMine = (rows) => rows.some((r) => r.mine);

export function createSuggest({ input, onPick, kind = "all" }) {
  const root = el(`<div class="sg" role="listbox" aria-label="Suggestions" hidden>` +
    `<div class="sg-h cap"></div><div class="sg-list"></div><p class="sg-more small muted" role="status" hidden></p>` +
    `<div class="sg-f"><span class="small muted"${kind === "sites" ? " hidden" : ""}>Steam games sit under Steam</span><button class="btn btn-sm btn-ghost" type="button" data-clear hidden>Clear my suggestions</button></div></div>`);
  const head = root.querySelector(".sg-h"), list = root.querySelector(".sg-list"), clear = root.querySelector("[data-clear]");
  const moreEl = root.querySelector(".sg-more");
  const nodes = [];
  let rows = [], active = -1, seq = 0, text = "";
  // The list can have 1,000 rows without a cap. Row icons are loaded when the row is in the list's view.
  const seen = typeof IntersectionObserver === "function"
    ? new IntersectionObserver((entries) => {
      for (const e of entries) { e.target._seen = e.isIntersecting; if (e.isIntersecting) showIcon(e.target); }
    }, { root: list, rootMargin: "64px" })
    : null;

  /** Put the row's wanted icon in its <img> (data-icon names the icon shown). */
  function showIcon(n) {
    if (n._key && n._img.dataset.icon !== n._key) { n._img.dataset.icon = n._key; n._img.src = n._want; }
  }

  function node(i) {
    if (!nodes[i]) {
      const n = el(`<button type="button" class="sg-row" role="option"><span class="aic k-brand"><img alt="" decoding="async" draggable="false">${ic("layers", "sg-tile")}</span>` +
        `<span class="sg-name"><b class="ellip"></b><span class="ellip small muted"></span></span><span class="chip chip-soft"></span></button>`);
      n._aic = n.querySelector(".aic");
      n._img = n.querySelector("img");
      n._b = n.querySelector("b");
      n._sub = n.querySelector(".sg-name span");
      n._badge = n.querySelector(".chip");
      n._i = i;
      list.append(n);
      nodes[i] = n;
      if (seen) seen.observe(n);
    }
    return nodes[i];
  }

  function paint() {
    setText(head, headerText(text));
    rows.forEach((m, i) => {
      const n = node(i);
      n.hidden = false;
      setText(n._b, clip(m.name));
      n.title = m.name;
      setText(n._sub, subText(m));
      setText(n._badge, badgeOf(m));
      n._aic.classList.toggle("tile", m.kind === "category");
      if (m.kind === "category") { n._key = null; delete n._img.dataset.icon; return; }
      n._key = iconKey(m.kind, m.kind === "app" ? m.exe : m.host);
      n._want = iconUrl(m.kind, m.kind === "app" ? m.exe : m.host);
      if (!seen || n._seen) showIcon(n);
    });
    for (let i = rows.length; i < nodes.length; i++) nodes[i].hidden = true;
    clear.hidden = !anyMine(rows);
    mark(-1);
  }

  function mark(i) {
    active = i;
    nodes.forEach((n, k) => { if (k < rows.length) n.setAttribute("aria-selected", String(k === i)); });
    if (i >= 0) nodes[i].scrollIntoView({ block: "nearest" });
  }

  /** Open upwards when the box is too low for the list to fit under it (Site protection's "Allowed anyway" sits at the bottom
   *  of its page): measured against every box that clips it - the page scroller, a dialog, the window. When neither side has
   *  room for all rows, it opens on the roomier side and its rows scroll. */
  function place() {
    root.classList.remove("sg-up");
    list.style.maxHeight = "";
    const anchor = root.parentNode.getBoundingClientRect(), h = root.offsetHeight + 4;
    let lo = 0, hi = window.innerHeight;
    for (let p = root.parentNode; p && p !== document.documentElement; p = p.parentNode) {
      if (p.nodeType !== 1) continue;
      const cs = getComputedStyle(p);
      if (cs.overflowY === "visible") continue;
      const r = p.getBoundingClientRect();
      lo = Math.max(lo, r.top);
      hi = Math.min(hi, r.bottom);
    }
    const below = hi - anchor.bottom, above = anchor.top - lo;
    const up = h > below && above > below, room = up ? above : below;
    if (up) root.classList.add("sg-up");
    if (h > room) list.style.maxHeight = Math.max(nodes[0].offsetHeight, room - 8 - (h - 4 - list.offsetHeight)) + "px";
  }

  const api = {
    el: root,
    /** Is the dropdown showing? */
    get open() { return !root.hidden; },
    hide() { root.hidden = true; seq++; active = -1; },
    /** Ask for what fits `value` and show it (nothing typed: hide). */
    async update(value) {
      text = value.trim();
      const mine = ++seq;
      if (!text) return api.hide();
      let found;
      try { found = await ld.call("suggest_counted", text, kind === "sites" ? "sites" : "all", "dropdown"); } catch (_) { return; }
      if (mine !== seq || document.activeElement !== input) return;       // a later keystroke, or the box lost the focus meanwhile
      rows = found.rows;
      if (!rows.length) return api.hide();
      setText(moreEl, moreText(found.more));
      moreEl.hidden = !moreEl.textContent;
      paint();
      root.hidden = false;
      place();
    },
    destroy() { off(); if (seen) seen.disconnect(); root.remove(); },
  };

  const pick = (i) => { const m = rows[i]; api.hide(); if (m) onPick(m); };
  list.addEventListener("click", (e) => { const n = e.target.closest(".sg-row"); if (n) pick(n._i); });
  root.addEventListener("mousedown", (e) => e.preventDefault());           // (a click keeps the focus in the box, so it isn't hidden by blur first)
  clear.addEventListener("click", async () => {
    try { await ld.call("suggest_clear_history"); } catch (_) { return; }
    api.update(input.value);
  });
  input.addEventListener("keydown", (e) => {
    if (!api.open) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const n = rows.length, i = active < 0 ? (e.key === "ArrowDown" ? 0 : n - 1) : (active + (e.key === "ArrowDown" ? 1 : n - 1)) % n;
      mark(i);
    } else if (e.key === "Enter" && active >= 0) {
      e.preventDefault();
      e.stopImmediatePropagation();                                        // (the box's own Enter - "submit" - must not also run)
      pick(active);
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      api.hide();
    }
  });
  input.addEventListener("blur", () => api.hide());
  const off = wireIconReady(ld.on, root);
  return api;
}

/** The suggestions of sites under a box that takes a site: Python's ranking, a pick calls `onPick(row)` ({name, host, hosts,
 *  category, mine}). The dropdown sits under the box's parent (made a positioning context when it is not one). */
export function attachSiteSuggest(input, onPick, { ms = 120 } = {}) {
  const dd = createSuggest({ input, onPick, kind: "sites" });
  const parent = input.parentNode;
  if (getComputedStyle(parent).position === "static") parent.style.position = "relative";
  parent.append(dd.el);
  let timer = 0;
  input.addEventListener("input", () => {
    clearTimeout(timer);
    if (!input.value.trim()) return dd.hide();
    timer = setTimeout(() => dd.update(input.value), ms);
  });
  if (input.value.trim()) dd.update(input.value);                       // (attached late, while something was typed already)
  const destroy = dd.destroy;
  dd.destroy = () => { clearTimeout(timer); destroy(); };
  return dd;
}
