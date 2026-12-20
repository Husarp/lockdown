// Notifications page (BLUEPRINT 3.9): Blocked Visit Alerts, Upcoming Blocks and the Weekly Summary - the REAL options of
// the old window (the mock's Events / Sound / Position / Quiet hours have no backend here and are left out).
//
// The alert and warning settings are part of the DRAFT: every change goes to Python through `draftSetSetting` (js/draft.js:
// text is sent 400 ms after the last key or when the box is left, switches and menus at once) and shows in the save bar as
// "Notification settings"; with Auto-save off they wait for Save changes. Python validates every value (webapi/draft.py).
// Nothing here reloads the Blocking page. "Remind me again every" is parsed in Python (notify_repeat_set: "30s", "2 min",
// Off), and so are the "minutes before" of the warning for the app in front (notify_front_steps_set: "1", "5, 1").
// The weekly summary has no draft: digest_set saves it at once.
//
// Page contract: mount() builds the static structure once, load() = one Api call (notifications_get) fills it. The seven
// reasons are built on the first load and reused; a box you are typing in is never overwritten by a reload. A Discard
// (the `draft` push says "discarded") reloads the page so the boxes show the saved values again.
import { ld } from "../bridge.js";
import { requestPanel, requestSettings, wireRequests } from "./supervisor_requests.js";
import { applyState, draftSetSetting, flushSettings } from "../draft.js";
import { csec, csecNote, el, esc, field, helpBtn, helpText, ic, kic, seg, stepper, sw, toast, toggleHelp } from "../ui.js";

export const freshMs = 10_000;
export const events = ["draft", "notification_history", "supervisor_requests_changed", "visible"];
const TABS = ["settings", "history", "requests"];

export const PLACEHOLDERS = "{site}  {reason}  {until}";
export const WARN_MIN = 1, WARN_MAX = 60;

// ---------------------------------------------------------------- plain helpers (node tests)

/** The text a message box saves: what is typed, trimmed - an empty box means "the default message" (as in the old window). */
export const messageValue = (text, fallback) => String(text == null ? "" : text).trim() || fallback;

/** "Warn me N min before": a whole number from 1 to 60, or null while the box is empty / not a number. */
export function warnMinutes(text) {
  const n = Number.parseInt(String(text).trim(), 10);
  return Number.isFinite(n) ? Math.min(WARN_MAX, Math.max(WARN_MIN, n)) : null;
}

/** "1" / "0" for a switch. */
export const flagValue = (on) => (on ? "1" : "0");

/** The options of a menu as [value, label] pairs: `values` as they are, labelled by `label(value)`. */
export const menuOptions = (values, label) => values.map((v) => [String(v), label(v)]);

// ---------------------------------------------------------------- structure

const STYLE = `<style>
.nt .nt-cells { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: var(--sp-2); }
.nt .nt-cell { display: flex; border: 1px solid var(--line-strong); border-radius: var(--r-md); padding: var(--sp-3); background: var(--surface); }
.nt .nt-cell:has(input:checked) { border-color: var(--brand); box-shadow: inset 0 0 0 1px var(--brand); }
.nt .nt-cell:has(input:focus-visible) { outline: 2px solid var(--brand); outline-offset: 2px; }
.nt .nt-msgs { display: grid; gap: var(--sp-2); padding: var(--sp-2) var(--sp-5) var(--sp-2); }
.nt .nt-msg { display: grid; grid-template-columns: calc(210px * var(--s)) minmax(0, 1fr) auto; gap: var(--sp-2); align-items: center; }
.nt .nt-msg label { color: var(--text-2); font-size: var(--fs-sm); }
.nt .nt-more { display: flex; align-items: center; gap: var(--sp-2); width: 100%; border: 0; background: none; padding: var(--sp-2) var(--sp-5); text-align: left; color: var(--text); font-weight: var(--fw-semibold); }
.nt .nt-more .ic { transition: transform var(--dur) var(--ease); color: var(--text-2); }
.nt .nt-more[aria-expanded="true"] .ic { transform: rotate(90deg); }
.nt .nt-note { padding: var(--sp-2) var(--sp-4) var(--sp-4); color: var(--text-2); font-size: var(--fs-sm); text-wrap: pretty; }
.nt .nt-digest { display: flex; align-items: center; gap: var(--sp-2); flex-wrap: wrap; padding: var(--sp-3) var(--sp-4); }
.nt .nt-repeat { width: calc(84px * var(--s)); text-align: center; }
.nt .nt-steps { width: calc(110px * var(--s)); text-align: center; }
.nt .nt-err { color: var(--k-block); font-size: var(--fs-sm); padding: 0 var(--sp-4) var(--sp-2); }
.nt .nt-err:empty { display: none; }
.nt .nt-settings { display: grid; gap: var(--sp-4); }
.nt .nt-history-state { padding: var(--sp-4); }
.nt .nt-history-list { list-style: none; margin: 0; padding: 0; }
.nt .nt-history-list li { padding: var(--sp-3) var(--sp-4); border-top: 1px solid var(--line); }
.nt .nt-history-list p { margin: var(--sp-1) 0 0; white-space: pre-wrap; overflow-wrap: anywhere; }
.nt .seg { flex: 0 1 auto; min-width: 0; }
.nt .seg button { white-space: normal; height: auto; min-height: calc(var(--control-h) - 4px); text-align: center; line-height: 1.2; padding: var(--sp-1) var(--sp-3); }
@media (max-width: 860px) { .nt .nt-cells { grid-template-columns: repeat(2, minmax(0, 1fr)); } .nt .nt-msg { grid-template-columns: minmax(0, 1fr) auto; } .nt .nt-msg label { grid-column: 1 / -1; } }
</style>`;

const help = helpBtn;
const HELP = {
  fmt: "While a full-screen app is in front, regular notices use Windows notifications. Windows may hold them in the notification centre during a game.",
  fullscreen: "Advance warnings use a corner card, a taskbar flash and an optional sound. The card stays on the active monitor without taking focus. In exclusive full-screen mode the card and taskbar may be hidden.",
  front: "Pick up to three additional warning times for the app or site you're using. Enter whole minutes from 1 to 30, like 5, 1. These steps follow the full-screen warnings setting in true full screen too.",
  digest: "Screen time compared with the week before, blocked visits, your top app and site, the days within your goal and your streaks.",
};
const helpRow = (key) => helpText(key, HELP[key]);

function alertsCard() {
  const k = "k-block";
  return `<section class="card card-x" data-card="alerts">
    <header class="card-h">${kic("k-block", "ban")}<h3>Blocked Visit Alerts</h3></header>
    <div class="card-b">
      ${csec(k, "bell", "Alert me when I open a site or app that is", `
        <div class="field col"><div class="nt-cells" data-k="cells"></div></div>
        ${csecNote("Per-site override: the Alerts column in Blocking &gt; Overview.")}`)}
      ${csec(k, "settings", "How", `
        ${field("Show as", "", `${seg("nfmt", [], "")}${help("fmt", "Show as")}`)}
        ${helpRow("fmt")}
        ${field("Don't repeat for the same site within", "", `<select class="select select-sm" data-k="cooldown" aria-label="Cooldown"></select>`)}`)}
      ${csec(k, "message", "Messages", `
        <button class="nt-more" type="button" data-act="messages" aria-expanded="false">${ic("chev-r")}<span>Change what each alert says</span></button>
        <div class="nt-msgs" data-k="msgs" hidden></div>`)}
    </div>
  </section>`;
}

function warnCard() {
  return `<section class="card" data-card="warn">
    <header class="card-h">${kic("k-limit", "timer")}<h3>Upcoming Blocks</h3></header>
    <div class="card-b" style="padding:0">
      ${field("Warn me", "before something gets blocked", `${sw(false, 'data-k="warn-on" aria-label="Warn me before something gets blocked"')}${stepper(5, "min before", { min: WARN_MIN, max: WARN_MAX, label: "Minutes before" })}`)}
      ${field("While I'm using it, remind me again every", "until it's blocked (Off, 30s, 2 min)", `<input class="input nt-repeat" data-k="repeat" autocomplete="off" spellcheck="false" aria-label="Remind me again every">`)}
      <p class="nt-err" data-k="repeat-err" role="alert"></p>
      ${field("Show warnings over full-screen apps and games", "", `${sw(true, 'data-k="fullscreen-warnings" aria-label="Show warnings over full-screen apps and games"')}${help("fullscreen", "full-screen warnings")}`)}
      ${helpRow("fullscreen")}
      ${field("Play a short sound", "", sw(true, 'data-k="front-sound" aria-label="Play a short sound for full-screen warnings"'))}
      ${field("Notify me when a block starts", "", sw(false, 'data-k="started" aria-label="Notify me when a block starts"'))}
    </div>
    <p class="nt-note">Blocks from the same group are announced together (&ldquo;Night schedule starts in 5 min: ...&rdquo;).</p>
  </section>`;
}

function frontCard() {
  return `<section class="card" data-card="front">
    <header class="card-h">${kic("k-limit", "bell")}<h3>The app in front</h3></header>
    <div class="card-b" style="padding:0">
      ${field("Warn before the app in front gets blocked - even in games and muting modes when full-screen warnings are on", "", `${sw(true, 'data-k="front-on" aria-label="Warn before the app in front gets blocked"')}${help("front", "the warning for the app in front")}`)}
      ${helpRow("front")}
      ${field("Minutes before", "one or more, like 5, 1", `<input class="input nt-steps" data-k="front-steps" autocomplete="off" spellcheck="false" aria-label="Minutes before">`)}
      <p class="nt-err" data-k="front-steps-err" role="alert"></p>
    </div>
  </section>`;
}

function digestCard() {
  return `<section class="card" data-card="digest">
    <header class="card-h">${kic("k-ok", "chart")}<h3>Weekly Summary</h3></header>
    <div class="card-b" style="padding:0">
      <div class="nt-digest">${sw(false, 'data-k="dg-on" aria-label="Send the weekly summary"')}<b>Every</b><select class="select select-sm" data-k="dg-day" aria-label="Day"></select><span class="muted">at</span><select class="select select-sm" data-k="dg-time" aria-label="Time"></select>${help("digest", "the weekly summary")}</div>
      ${helpRow("digest")}
    </div>
  </section>`;
}

// ---------------------------------------------------------------- the page

let root = null, page = null, requests = null;
let data = null, built = false, pending = false;     // pending: the draft has unsaved edits
let historyRequest = 0;
const historyDate = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
const textBoxes = {       // the boxes whose words Python parses: the newest answer only may change the box (answers can overtake each other)
  "repeat": { method: "notify_repeat_set", fallback: "Write a time like 30s or 2 min, or Off.", last: "Off", seq: 0, done: 0, failed: 0 },
  "front-steps": { method: "notify_front_steps_set", fallback: "Write up to 3 times from 1 to 30 minutes, like 1 or 5, 1.", last: "1", seq: 0, done: 0, failed: 0 },
};
const q = (k) => root.querySelector(`[data-k="${k}"]`);
const focused = (node) => node === document.activeElement;

export function mount(host, p) {
  page = p;
  host.innerHTML = `${STYLE}<div class="page nt"><div class="page-h"><h1>Notifications</h1><button class="btn" type="button" data-act="test">${ic("bell")}Send a test</button></div>
    <div class="tabs" role="tablist" aria-label="Notifications">
      <button type="button" role="tab" id="nt-settings-tab" aria-controls="nt-settings" aria-selected="true" data-act="settings">Settings</button>
      <button type="button" role="tab" id="nt-history-tab" aria-controls="nt-history" aria-selected="false" tabindex="-1" data-act="history">History</button>
      <button type="button" role="tab" id="nt-requests-tab" aria-controls="nt-requests" aria-selected="false" tabindex="-1" data-act="requests">Requests <i class="unread-dot" aria-hidden="true" hidden></i></button>
    </div>
    <div class="nt-settings" id="nt-settings" role="tabpanel" aria-labelledby="nt-settings-tab" data-k="settings">
      ${alertsCard()}
      <div class="grid-2">${warnCard()}${digestCard()}</div>
      ${frontCard()}
      ${requestSettings()}
    </div>
    <section class="card" id="nt-history" role="tabpanel" aria-labelledby="nt-history-tab" data-k="history" tabindex="0" hidden>
      <p class="nt-history-state muted" data-k="history-state" role="status">Loading history…</p>
      <ol class="nt-history-list" aria-label="Recent notifications on this device" data-k="history-list"></ol>
    </section>
    ${requestPanel()}
  </div>`;
  root = host;
  requests = wireRequests(root);
  root.addEventListener("change", onChange);
  root.addEventListener("input", onInput);
  root.addEventListener("focusout", onFocusOut);
  root.addEventListener("click", onClick);
  root.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.matches('[data-k="repeat"], [data-k="front-steps"]')) e.target.blur();
    if (e.target.matches('[role="tab"]') && ["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) {
      e.preventDefault();
      const index = TABS.indexOf(e.target.dataset.act);
      const step = e.key === "ArrowRight" ? 1 : -1;
      const tab = e.key === "Home" ? TABS[0] : e.key === "End" ? TABS.at(-1) : TABS[(index + step + TABS.length) % TABS.length];
      selectTab(tab);
      root.querySelector(`#nt-${tab}-tab`).focus();
    }
  });
  root.addEventListener("seg", (e) => { if (e.detail.name === "nfmt") draftSetSetting("notify.format", e.detail.value, 0); });
}

/** The seven reason cells and message rows, from the reasons Python sent - once. */
function build(d) {
  q("cells").innerHTML = d.reasons.map((r) => `<label class="check nt-cell"><input type="checkbox" data-reason="${esc(r.key)}"><span class="ellip">${esc(r.label)}</span></label>`).join("");
  q("msgs").innerHTML = d.reasons.map((r) => `<div class="nt-msg"><label for="nt-m-${esc(r.key)}">${esc(r.label)}</label><input class="input" id="nt-m-${esc(r.key)}" data-msg="${esc(r.key)}" maxlength="500" autocomplete="off"><button class="btn btn-sm" type="button" data-act="reset-msg" data-reason="${esc(r.key)}">Reset</button></div>`).join("")
    + `<p class="muted small">Placeholders: ${esc(PLACEHOLDERS)}</p>`;
  built = true;
}

function setOptions(select, options, value) {
  const sig = JSON.stringify(options);
  if (select.dataset.sig !== sig) {
    select.dataset.sig = sig;
    select.replaceChildren(...options.map(([v, label]) => { const o = document.createElement("option"); o.value = v; o.textContent = label; return o; }));
  }
  if (select.value !== value) select.value = value;
}

function fill(d) {
  data = d;
  pending = !!d.draft.dirty;
  if (!built) build(d);
  for (const r of d.reasons) {
    const box = root.querySelector(`[data-reason="${r.key}"]:not(button)`);
    if (box.checked !== !!d.enabled[r.key]) box.checked = !!d.enabled[r.key];
    const msg = root.querySelector(`[data-msg="${r.key}"]`);
    if (!focused(msg) && msg.value !== d.messages[r.key]) msg.value = d.messages[r.key];
  }
  setOptions(q("cooldown"), menuOptions(d.cooldown_options, (m) => `${m} min`), String(d.cooldown));
  const fmt = q("cooldown").closest(".card").querySelector('[data-seg="nfmt"]');
  fmt.replaceChildren(...d.formats.map((f) => { const b = document.createElement("button"); b.type = "button"; b.dataset.act = "seg"; b.dataset.v = f.key; b.textContent = f.label; b.setAttribute("aria-pressed", String(f.key === d.format)); return b; }));
  const w = d.warn;
  if (q("warn-on").checked !== w.enabled) q("warn-on").checked = w.enabled;
  const mins = root.querySelector('[data-card="warn"] .stepper input');
  if (!focused(mins) && mins.value !== String(w.minutes)) mins.value = String(w.minutes);
  const rep = q("repeat");
  textBoxes.repeat.last = w.repeat_text;
  if (!focused(rep) && rep.value !== w.repeat_text) rep.value = w.repeat_text;
  q("repeat-err").textContent = "";
  q("fullscreen-warnings").checked = d.fullscreen_warnings ?? true;
  const f = d.front, steps = q("front-steps");
  if (q("front-on").checked !== f.enabled) q("front-on").checked = f.enabled;
  if (q("front-sound").checked !== f.sound) q("front-sound").checked = f.sound;
  textBoxes["front-steps"].last = f.steps_text;
  if (!focused(steps) && steps.value !== f.steps_text) steps.value = f.steps_text;
  q("front-steps-err").textContent = "";
  if (q("started").checked !== d.started) q("started").checked = d.started;
  const g = d.digest;
  if (q("dg-on").checked !== g.enabled) q("dg-on").checked = g.enabled;
  setOptions(q("dg-day"), g.days.map((name, i) => [String(i), name]), String(g.day));
  setOptions(q("dg-time"), g.times.map((t) => [t, t]), g.time);
}

export async function load() {
  await Promise.all([ld.call("notifications_get").then(fill), requests.refresh()]);
}

function selectTab(selected) {
  for (const tab of TABS) {
    const active = tab === selected;
    const button = root.querySelector(`#nt-${tab}-tab`);
    button.setAttribute("aria-selected", String(active));
    button.tabIndex = active ? 0 : -1;
    q(tab).hidden = !active;
  }
  if (selected === "history") refreshHistory();
  if (selected === "requests") requests.refresh();
}

async function refreshHistory() {
  if (q("history").hidden) return;
  const request = ++historyRequest;
  const state = q("history-state"), list = q("history-list");
  try {
    const entries = await ld.call("notifications_history_get");
    if (request !== historyRequest) return;
    list.innerHTML = entries.map(({ timestamp, message }) => {
      const date = new Date(timestamp * 1000);
      return `<li><time class="muted small" datetime="${date.toISOString()}">${historyDate.format(date)}</time><p>${esc(message)}</p></li>`;
    }).join("");
    state.hidden = entries.length > 0;
    state.textContent = "No notifications yet. Notices sent on this device will appear here.";
  } catch {
    if (request !== historyRequest) return;
    state.hidden = false;
    state.textContent = "History could not be loaded.";
  }
}

export function show(opts) {
  if (opts?.tab === "requests") {
    selectTab("requests");
    requests.open(opts);
  }
  if (data) page.reload();                      // (another page may have changed the draft meanwhile)
  refreshHistory();
}

export function hide() {
  flushSettings();                              // a setting still waiting for its 400 ms goes now: leaving must not lose it
}

export function patch(delta) {
  const p = delta.payload;
  if (delta.event === "supervisor_requests_changed" || (delta.event === "visible" && p?.visible)) requests.refresh();
  if (delta.event === "notification_history" || (delta.event === "visible" && p?.visible)) {
    refreshHistory();
    return;
  }
  if (delta.event !== "draft" || !p) return;
  const was = pending;
  pending = !!p.dirty;
  if (p.what === "discarded" || (was && !pending)) page.reload();      // Discard (or Save): the boxes show what is saved
}

// ---------------------------------------------------------------- what you do

async function saveDigest() {
  try {
    const r = await ld.call("digest_set", q("dg-on").checked, +q("dg-day").value, q("dg-time").value);
    data.digest = { ...data.digest, ...r };
  } catch (err) {
    toast((err && err.message) || "That didn't work.");
    page.reload();
  }
}

async function commitText(k) {
  const b = textBoxes[k], box = q(k), err = q(`${k}-err`);
  const text = box.value;
  if (text.trim() === b.last) { box.value = b.last; return; }
  const mine = ++b.seq;
  try {
    const r = await ld.call(b.method, text);
    applyState(r);
    if (mine > b.done) { b.done = mine; b.last = r.text; }                   // (an older answer still says what is saved)
    if (mine !== b.seq) {
      if (b.failed === b.seq && !focused(box)) box.value = b.last;           // (the newer one failed before this answer came)
      return;
    }
    if (!focused(box)) box.value = r.text;                                   // (never over something being typed right now)
    err.textContent = "";
  } catch (e) {
    if (mine !== b.seq) return;
    b.failed = mine;
    err.textContent = (e && e.message) || b.fallback;
    if (!focused(box)) box.value = b.last;
  }
}

function onChange(e) {
  const t = e.target;
  const reason = t.dataset.reason;
  if (reason && t.matches("input")) return draftSetSetting(`notify.enabled.${reason}`, flagValue(t.checked), 0);
  switch (t.dataset.k) {
    case "cooldown": return draftSetSetting("notify.cooldown_min", t.value, 0);
    case "warn-on": return draftSetSetting("notify.warn.enabled", flagValue(t.checked), 0);
    case "started": return draftSetSetting("notify.started.enabled", flagValue(t.checked), 0);
    case "repeat": case "front-steps": return commitText(t.dataset.k);
    case "fullscreen-warnings": return draftSetSetting("notify.warn.fullscreen", flagValue(t.checked), 0);
    case "front-on": return draftSetSetting("notify.front.enabled", flagValue(t.checked), 0);
    case "front-sound": return draftSetSetting("notify.front.sound", flagValue(t.checked), 0);
    case "dg-on": case "dg-day": case "dg-time": return saveDigest();
    default:
  }
}

function onInput(e) {
  const t = e.target;
  if (t.dataset.msg) {                                                  // a message box: 400 ms after the last key
    const r = data.reasons.find((x) => x.key === t.dataset.msg);
    draftSetSetting(`notify.msg.${t.dataset.msg}`, messageValue(t.value, r.default));
  } else if (t.closest('[data-card="warn"] .stepper')) {                // the minutes before
    const n = warnMinutes(t.value);
    if (n !== null) draftSetSetting("notify.warn.minutes", String(n));
  }
}

function onFocusOut(e) {
  const t = e.target;
  if (t.dataset && t.dataset.msg) {
    const r = data.reasons.find((x) => x.key === t.dataset.msg);
    if (!t.value.trim()) t.value = r.default;                           // an empty box means the default message
    flushSettings();
  } else if (t.closest && t.closest('[data-card="warn"] .stepper')) {
    const n = warnMinutes(t.value);
    t.value = String(n === null ? data.warn.minutes : n);
    flushSettings();
  }
}

async function onClick(e) {
  const b = e.target.closest("[data-act]");
  if (!b || b.dataset.act === "seg" || b.dataset.act === "step" || b.dataset.act === "toggle-press") return;
  switch (b.dataset.act) {
    case "settings": case "history": case "requests": selectTab(b.dataset.act); break;
    case "messages": {
      const open = b.getAttribute("aria-expanded") !== "true";
      b.setAttribute("aria-expanded", String(open));
      q("msgs").hidden = !open;
      break;
    }
    case "reset-msg": {
      const r = data.reasons.find((x) => x.key === b.dataset.reason);
      root.querySelector(`[data-msg="${r.key}"]`).value = r.default;
      draftSetSetting(`notify.msg.${r.key}`, r.default, 0);
      break;
    }
    case "help": toggleHelp(root, b); break;
    case "test": {
      b.disabled = true;
      try {
        const r = await ld.call("notify_test");
        toast(r.sent ? "Test notice sent - look in the corner or in Windows' notifications." : "Held back: a mode that mutes notifications is on, or your blocks are paused with silence.");
        if (r.sent) refreshHistory();
      } catch (err) {
        toast((err && err.message) || "That didn't work.");
      } finally {
        b.disabled = false;
      }
      break;
    }
    default:
  }
}
