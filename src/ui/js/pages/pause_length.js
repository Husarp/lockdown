// Anti-Bypass page, Pause blocks card: the length of the next pause (10 min to 4 h, the rest of the day or an own time)
// and the silent option.
// Reason: 1 saved length for all pause buttons (Api pause_choose, src/pause.py next_length).
// Exports: LENGTH_CSS, lengthHtml, createPauseLength(root, onSaved).
import { ld } from "../bridge.js";
import { seg, setText } from "../ui.js";

const OWN = "own";

export const LENGTH_CSS = `
.ab .ab-pause .seg { flex: 0 1 auto; flex-wrap: wrap; }
.ab .ab-pause .ab-err { padding: 0; }`;

export const lengthHtml = () => `<div class="stack-sm" data-k="p-form"><div data-k="p-seg"></div>
    <div class="hstack" data-k="p-ownrow" hidden><input class="input ab-box" data-k="p-own" autocomplete="off" spellcheck="false" aria-label="Own time">
      <span class="small muted">1 min to 24 h, for example 45 or 1h30</span></div>
    <p class="ab-err" data-k="p-err" role="alert"></p>
    <label class="check"><input type="checkbox" data-k="p-silent"><span>Silence all notifications (warnings, reminders, bedtime and break alerts, pop-ups)</span></label></div>`;

/** The length controls in `root` (with lengthHtml). `onSaved(pause)` is called with the pause part of the page data
 *  after a save. paint(pause) shows the saved length. settled() saves a typed own time, waits for the last save, and
 *  resolves to false for an own time Python refused. */
export function createPauseLength(root, onSaved) {
  const q = (k) => root.querySelector(`[data-k="${k}"]`);
  let length = null;                      // the saved length from Python: {pick, own, own_text, silent, minutes}
  let saving = Promise.resolve(true);

  function mark() {
    for (const b of q("p-seg").querySelectorAll("[data-v]")) b.setAttribute("aria-pressed", String(b.dataset.v === length.pick));
    q("p-ownrow").hidden = length.pick !== OWN;
    q("p-silent").checked = length.silent;
  }

  function save(change) {
    saving = ld.call("pause_choose", change).then((p) => {
      setText(q("p-err"), "");
      onSaved(p);
      if ("own" in change) q("p-own").value = length.own_text;
      return true;
    }, (err) => {
      setText(q("p-err"), err.message || "The length could not be saved.");
      if ("own" in change) return false;    // (the typed text is left in the box for a correction)
      mark();
      return true;
    });
    return saving;
  }

  const typed = () => q("p-own").value.trim();
  function saveOwn() {
    if (length && length.pick === OWN && typed() !== length.own_text) save({ own: typed() });
  }

  function paint(p) {
    const holder = q("p-seg"), box = q("p-own"), before = length;
    const opts = [...p.options.map((o) => [o.minutes == null ? "day" : String(o.minutes), o.label]), [OWN, "Own time"]];
    length = p.length;
    if (holder.dataset.labels !== opts.join("|")) {          // built once, from what Python offers
      holder.dataset.labels = opts.join("|");
      holder.innerHTML = seg("pause", opts, length.pick);
    }
    mark();
    if (!before || before.own_text !== length.own_text || document.activeElement !== box) {   // (never under a cursor that is typing)
      box.value = length.own_text;
      setText(q("p-err"), "");
    }
  }

  root.addEventListener("seg", (e) => {
    if (e.detail.name !== "pause") return;
    save({ pick: e.detail.value }).then(() => { if (length.pick === OWN) { q("p-own").focus(); q("p-own").select(); } });
  });
  root.addEventListener("change", (e) => {
    if (e.target === q("p-own")) saveOwn();
    else if (e.target === q("p-silent")) save({ silent: e.target.checked });
  });
  root.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target === q("p-own")) { e.preventDefault(); saveOwn(); }
  });
  return { paint, settled: () => { saveOwn(); return saving; } };
}
