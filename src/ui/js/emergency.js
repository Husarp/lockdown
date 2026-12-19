// Emergency unlock: choose a configured duration. The backend checks the quota and applies the unlock.
import { ld } from "./bridge.js";
import { openDialog } from "./dialog.js";
import { confirmButton, el, esc, toast } from "./ui.js";

// ---------------------------------------------------------------- plain helpers (tested in node)

/** The kind that is chosen first: the shortest one that still has a use left (the smallest way out), else null. */
export function pickKind(kinds) {
  const spare = kinds.filter((k) => k.left > 0);
  return spare.length ? spare.reduce((a, b) => (b.minutes < a.minutes ? b : a)).id : null;
}

export const unlockLabel = (kind) => `Unlock for ${kind.minutes} min`;

/** "Confirm - uses 1 of 3" (+ "this week" when there are several kinds, so it is clear which one). */
export const confirmLabel = (kind, several) => `Confirm - uses 1 of ${kind.left}${several ? ` ${kind.per_text}` : ""}`;

/** What a kind says about itself: "3 of 3 left this week · resets Mon 12 Oct 00:00" / "none left · resets ...". */
export function kindText(kind) {
  return kind.left > 0 ? `${kind.left} of ${kind.allowed} left ${kind.per_text} · resets ${kind.resets_text}`
    : `none left · resets ${kind.resets_text}`;
}

/** When the next use comes back, when no kind has one: the earliest reset text. */
export function nextUse(kinds) {
  const sorted = kinds.filter((k) => k.resets).sort((a, b) => (a.resets < b.resets ? -1 : 1));
  return sorted.length ? sorted[0].resets_text : "";
}

const STYLE = `<style>
.em-kinds { display: grid; gap: var(--sp-2); }
.em-kind input { position: absolute; opacity: 0; pointer-events: none; }
.em-kind { position: relative; }
.em-kind:has(input:focus-visible) { outline: 2px solid var(--brand); outline-offset: 2px; }
.em-err { color: var(--k-block); font-size: var(--fs-sm); }
.em-err:empty { display: none; }
</style>`;

export async function openEmergency({ onDone } = {}) {
  let cand;
  try {
    cand = await ld.call("emergency_get_candidates");
  } catch (err) {
    toast((err && err.message) || "That didn't work.");
    return null;
  }
  if (!cand.usable) { toast("Emergency unlock is turned off (Settings)."); return null; }
  const kinds = cand.kinds, several = kinds.length > 1;
  let chosen = pickKind(kinds);

  const kindsHtml = kinds.map((k) => `<label class="rcard k-emerg em-kind"><input type="radio" name="em-kind" value="${esc(k.id)}" ${k.id === chosen ? "checked" : ""} ${k.left > 0 ? "" : "disabled"}>` +
    `<span class="grow"><b>${k.minutes} min</b><span class="small muted">${esc(kindText(k))}</span></span>` +
    `<span class="uses" aria-hidden="true">${Array.from({ length: k.allowed }, (_, i) => `<i class="${i < k.allowed - k.left ? "used" : ""}"></i>`).join("")}</span></label>`).join("");
  const body = `${STYLE}<p class="small muted">Lift all personal app and site blocks for the chosen duration. Blocking alerts are silent during the unlock.</p>
    <div class="stack-sm"><span class="cap">How long</span><div class="em-kinds" data-k="kinds">${kindsHtml}</div></div>
    <p class="em-err" data-k="err" role="alert"></p>`;

  const handle = openDialog({ key: "emergency", title: "Emergency unlock", body, buttons: [{ label: "Close", value: "closed" }] });
  if (!handle) return null;
  const root = handle.body;
  const q = (k) => root.querySelector(`[data-k="${k}"]`);
  const err = q("err"), foot = handle.el.querySelector(".dlg-f");

  // the button: "Unlock for N min", then "Confirm - uses 1 of {left}" (a new one whenever the kind changes)
  let button = null;
  const setButton = () => {
    const kind = kinds.find((k) => k.id === chosen);
    const next = kind && kind.left > 0
      ? confirmButton({ label: unlockLabel(kind), confirmLabel: confirmLabel(kind, several), cls: "btn btn-primary", onConfirm: unlock })
      : el(`<span class="small muted grow">${esc(kinds.length ? `No emergency unlocks left - next one ${nextUse(kinds)}` : "No emergency unlock set up.")}</span>`);
    if (button) button.replaceWith(next); else foot.append(next);
    button = next;
  };
  setButton();
  q("kinds").addEventListener("change", (e) => { chosen = e.target.value; err.textContent = ""; setButton(); });

  async function unlock() {
    err.textContent = "";
    try {
      const result = await ld.call("emergency_unlock", chosen);
      handle.close(result);
      if (onDone) onDone(result);
    } catch (e) {
      err.textContent = (e && e.message) || "That didn't work.";
    }
  }
  return handle;
}
