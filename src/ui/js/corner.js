// The corner window: reminder popups and in-app notices as a stack of cards (newest lowest).
// Python owns the list and pushes it whole (`corner` event, {cards}); this file only reconciles the DOM with it (keyed:
// a card that is still there is not rebuilt), times notices out (8 s, held while the mouse is over one), tells Python what
// was pressed (`corner_answer`) and the card outlines (`corner_size`, so the window can be cut to fit).
// A hidden WebView can suspend animation frames, so measure the layout in a microtask.
import { age } from "./age.js";
import { ld } from "./bridge.js";
import { symbol } from "./icons.js";
import { applyLook } from "./theme.js";

/** A popup's text as blocks: paragraphs, "• " lines grouped into one list, and "While you're up:"-style lead lines. */
export function bodyBlocks(text) {
  const blocks = [];
  let list = null;
  for (const raw of String(text == null ? "" : text).split("\n")) {
    const line = raw.trimEnd();
    if (line.startsWith("• ")) {
      if (!list) blocks.push((list = { type: "ul", items: [] }));
      list.items.push(line.slice(2));
      continue;
    }
    list = null;
    if (!line.trim()) continue;
    blocks.push({ type: /:$/.test(line) && line.length < 40 ? "lead" : "p", text: line });
  }
  return blocks;
}

const GUARD_MS = 800;           // a card that came up under the mouse: a click meant for something else decides nothing
const TONE_KIND = { ok: "k-ok", bad: "k-block" };       // a notice's tone colors the tile of its icon (css/status.css)

/** Does the card on screen need rebuilding for this new version of it? */
export const sameCard = (a, b) => a.id === b.id;

const SVG = "http://www.w3.org/2000/svg";
function icon(name) {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("class", "ic");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(SVG, "use");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}

function h(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
}

export function createCorner(env = {}) {
  const doc = env.document || document;
  const root = env.root || doc.getElementById("stack");
  const call = env.call || ((...a) => ld.call(...a));
  const setT = env.setTimeout || ((f, ms) => setTimeout(f, ms));
  const clearT = env.clearTimeout || ((t) => clearTimeout(t));
  const clock = env.now || (() => Date.now());

  const cards = new Map();        // key -> {data, el, timer, busy, leaving}
  const closed = new Map();       // key -> id of the card the user closed here (a stale push must not bring it back)
  let reported = "";
  let seq = -1;                   // the newest list seen: an older one (corner_ready answering late) is ignored
  let sizePending = false;
  let reporting = false;

  // ------------------------------------------------------------ talking to Python
  function answer(card, action) {
    if (card.busy) return;
    card.busy = true;
    closed.set(card.data.key, card.data.id);
    leave(card);
    Promise.resolve(call("corner_answer", card.data.key, action)).catch(() => {});   // (gone already / refused: nothing to show)
  }

  async function reportSize() {
    sizePending = false;
    const height = root.childElementCount ? Math.ceil(root.getBoundingClientRect().height) : 0;
    const dpr = window.devicePixelRatio || 1;
    const outlines = [...root.children].map((el) => {
      const { left, top, right, bottom } = el.getBoundingClientRect();
      return [left, top, right, bottom, parseFloat(getComputedStyle(el).borderTopLeftRadius)];
    });
    const layout = JSON.stringify([height, dpr, outlines, seq]);
    if (!height || layout === reported) return;
    reporting = true;
    try {
      await call("corner_size", height, dpr, outlines, seq);
      reported = layout;
    } catch { /* Python logs a native placement failure. The next layout report can try again. */ }
    finally {
      reporting = false;
      if (sizePending) queueMicrotask(reportSize);
    }
  }
  function sizeSoon() {
    if (sizePending) return;
    sizePending = true;
    if (!reporting) queueMicrotask(reportSize);
  }

  // ------------------------------------------------------------ building a card
  function body(data) {
    const box = h("div", "cc-body");
    for (const block of bodyBlocks(data.text)) {
      if (block.type === "ul") {
        const ul = h("ul");
        for (const item of block.items) ul.append(h("li", "", item));
        box.append(ul);
      } else {
        box.append(h("p", block.type === "lead" ? "lead" : "", block.text));
      }
    }
    return box;
  }

  function buttons(card) {
    const row = h("div", "cc-btns");
    for (const b of card.data.buttons) {
      const dismiss = b.style === "dismiss";
      const btn = h("button", "btn btn-sm " + ({ dismiss: "btn-dismiss", primary: "btn-primary", danger: "btn-danger" }[b.style] || ""));
      btn.type = "button";
      btn.dataset.action = b.action;
      if (dismiss) {
        btn.setAttribute("aria-label", "Dismiss");
        btn.title = "Dismiss";
        btn.append(icon("x"));
      } else {
        btn.textContent = b.label;
      }
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        if (!card.data.guard || clock() - card.shown >= GUARD_MS) answer(card, b.action);
      });
      row.append(btn);
    }
    return row;
  }

  function popupEl(card) {
    const el = h("section", "cc cc-popup");
    const head = h("div", "cc-h k-brand");
    head.append(icon("alarm"), h("b", "", card.data.title));
    el.append(head, body(card.data));
    if (card.data.buttons.length) el.append(buttons(card));
    return el;
  }

  function noticeEl(card) {
    const { title, tone, since } = card.data;
    const clickDismiss = !card.data.sticky || card.data.buttons.length === 0;
    const el = h("section", "cc cc-notice" + (clickDismiss ? " cc-click-dismiss" : ""));
    const head = h("div", "cc-h " + (TONE_KIND[tone] || "k-brand"));
    const x = h("button", "cc-close");
    x.type = "button";
    x.setAttribute("aria-label", "Close");
    x.append(icon("x"));
    x.addEventListener("click", (e) => { e.stopPropagation(); answer(card, "close"); });
    const when = h("span", "cc-when", title && !since ? "" : "now");      // (a card that stays is not "now" for long)
    head.append(icon("shield"), h("b", "", title || "Lockdown"), when, x);
    el.append(head, title ? body(card.data) : h("p", "cc-msg", card.data.text));
    if (since) showAge(card, when);
    if (card.data.buttons.length) el.append(buttons(card));
    if (clickDismiss) el.addEventListener("click", () => answer(card, "close"));
    if (!card.data.sticky) {
      el.addEventListener("mouseenter", () => { clearT(card.timer); card.timer = 0; });
      el.addEventListener("mouseleave", () => arm(card));
      arm(card);
    }
    return el;
  }

  function showAge(card, when) {
    const { text, old } = age(card.data.since, clock());
    when.textContent = text;
    when.classList.toggle("old-badge", old);
    card.ageTimer = setT(() => { if (!card.leaving) showAge(card, when); }, 60_000);
  }

  function arm(card) {
    clearT(card.timer);
    card.timer = setT(() => { if (!card.leaving) answer(card, "close"); }, card.data.ms || 8000);
  }

  function make(data) {
    const card = { data, el: null, timer: 0, ageTimer: 0, shown: clock(), busy: false, leaving: false };
    card.el = data.kind === "notice" ? noticeEl(card) : popupEl(card);
    card.el.dataset.key = data.key;
    card.el.classList.add("enter");
    card.el.addEventListener("animationend", () => card.el.classList.remove("enter"), { once: true });
    return card;
  }

  function leave(card) {
    if (card.leaving) return;
    card.leaving = true;
    clearT(card.timer);
    clearT(card.ageTimer);
    card.el.classList.add("leaving");
    const finish = () => {
      if (cards.get(card.data.key) === card) cards.delete(card.data.key);
      card.el.remove();
      sizeSoon();
    };
    card.el.addEventListener("transitionend", finish, { once: true });
    setT(finish, 200);          // (reduced motion / no transition: still gone)
  }

  // ------------------------------------------------------------ the list from Python
  function render(payload) {
    if (payload && typeof payload.seq === "number") {
      if (payload.seq < seq) return;
      seq = payload.seq;
    }
    const list = (payload && payload.cards) || [];
    const keys = new Set(list.map((c) => c.key));
    for (const key of [...closed.keys()]) if (!keys.has(key)) closed.delete(key);
    if (!list.length) {           // nothing left: Python hides the window, so there is nothing to animate (and a hidden page may not run it)
      for (const card of cards.values()) { clearT(card.timer); clearT(card.ageTimer); card.el.remove(); }
      cards.clear();
      sizeSoon();
      return;
    }
    for (const [key, card] of cards) if (!keys.has(key) && !card.leaving) leave(card);
    let prev = null;
    for (const data of list) {
      if (closed.get(data.key) === data.id) continue;
      let card = cards.get(data.key);
      if (card && (card.leaving || !sameCard(card.data, data))) {
        clearT(card.ageTimer);
        clearT(card.timer);                // a new version under the same key replaces it (a leaving one goes at once)
        card.el.remove();
        card = null;
      }
      if (!card) {
        card = make(data);
        cards.set(data.key, card);
      }
      const want = prev ? prev.el.nextSibling : root.firstChild;
      if (card.el.parentNode !== root || card.el !== want) root.insertBefore(card.el, want);
      prev = card;
    }
    sizeSoon();
  }

  return { render, cards, closed, sizeSoon, answer };
}

// ---------------------------------------------------------------- boot (only in the real page)
if (typeof document !== "undefined" && document.getElementById("stack")) {
  document.getElementById("sprite").innerHTML = ["alarm", "shield", "x"].map(symbol).join("");   // (the three icons used here)
  const corner = createCorner();
  const lookNow = () => ld.call("get_theme").then((look) => {
    applyLook(look);
    corner.sizeSoon();
  }).catch(() => {});
  ld.on("corner", (payload) => {
    const wasEmpty = !corner.cards.size;
    corner.render(payload);
    if (wasEmpty) lookNow();          // the look may have changed since the last card (cosmetic, after the paint)
  });
  ld.call("corner_ready").then((state) => {
    if (state.look) applyLook(state.look);
    corner.render(state);
    return ld.call("page_ready", "corner");    // only now may Python show the window: the cards are drawn
  }).catch(() => {});
  window.addEventListener("resize", corner.sizeSoon);
  window.addEventListener("scroll", corner.sizeSoon, { passive: true });
  document.documentElement.dataset.ready = "1";
}
