// Settings > Appearance > Accent color: the 8 preset swatches, Custom (the native color picker) and a hex box for the
// accent as text. A choice applies through settings.js `lookChange`, and a refusal by Python restores the old look.
// Exports: ACCENT_STYLE, accentIsPreset, normHex, accentControl, fillAccent, paintAccent, wireAccent.
import { el, esc, ic } from "../ui.js";

export const ACCENT_STYLE = `<style>
.set .field-c:has(.swatches) { flex-basis: 100%; margin-left: 0; justify-content: flex-start; flex-wrap: wrap; gap: var(--sp-3); }
.set .set-pick { display: inline-flex; align-items: center; gap: var(--sp-2); }
.set .set-custom { position: relative; }
.set .set-custom[aria-pressed="true"] { box-shadow: 0 0 0 2px var(--surface), 0 0 0 4px var(--text); }
.set .set-custom input { position: absolute; inset: 0; width: 100%; height: 100%; opacity: 0; pointer-events: none; border: 0; padding: 0; }
.set .set-hex { display: inline-flex; align-items: center; gap: var(--sp-2); }
.set .set-hex i { flex: none; width: calc(14px * var(--s)); height: calc(14px * var(--s)); border-radius: 50%; background: var(--g); box-shadow: inset 0 0 0 1px rgb(0 0 0 / .18); }
.set .set-hex input { width: calc(92px * var(--s)); height: var(--control-h-sm); font-size: var(--fs-sm); font-variant-numeric: tabular-nums; letter-spacing: .02em; }
.set .field-c .set-err[data-k="accent-err"] { flex-basis: 100%; padding: 0; margin: 0; }
</style>`;

const BAD_HEX = "Type a color as 6 hex digits, like #2F6FEB.";

/** True when `accent` is 1 of the 8 swatches (other colors are the Custom color). */
export const accentIsPreset = (accent, accents) => Object.values(accents || {}).some((c) => String(c).toUpperCase() === String(accent).toUpperCase());

/** "#7c4ddb", "7C4DDB" or " #7c4ddb " -> "#7C4DDB", null for any other text. */
export function normHex(text) {
  const m = /^#?([0-9a-f]{6})$/i.exec(String(text == null ? "" : text).trim());
  return m ? `#${m[1].toUpperCase()}` : null;
}

/** The Accent color field's control: the swatches (fillAccent adds them), Custom and the hex box. */
export const accentControl = () => `<span class="swatches" data-k="swatches"></span>` +
  `<span class="set-pick"><button type="button" class="btn btn-sm set-custom" aria-pressed="false" title="Pick any color">${ic("palette")}Custom` +
  `<input type="color" data-k="accent-input" tabindex="-1" aria-hidden="true"></button>` +
  `<label class="set-hex"><i></i><input class="input" data-k="accent-hex" maxlength="7" spellcheck="false" autocomplete="off" aria-label="Accent color as a hex value"></label></span>` +
  `<p class="set-err" data-k="accent-err" role="alert"></p>`;

const get = (root, k) => root.querySelector(`[data-k="${k}"]`);

/** Paint the ring on the chosen swatch, or on Custom for any other accent, and the hex box with the dot. */
export function paintAccent(root, accent, accents) {
  root._accent = accent;
  for (const b of get(root, "swatches").querySelectorAll("[data-color]")) b.setAttribute("aria-pressed", String(b.dataset.color.toUpperCase() === accent.toUpperCase()));
  root.querySelector(".set-custom").setAttribute("aria-pressed", String(!accentIsPreset(accent, accents)));
  const picker = get(root, "accent-input");
  if (picker.value.toLowerCase() !== accent.toLowerCase()) picker.value = accent.toLowerCase();
  const hex = get(root, "accent-hex");
  if (hex !== document.activeElement) hex.value = accent.toUpperCase();
  root.querySelector(".set-hex i").style.setProperty("--g", accent);
}

/** The 8 swatches (made once), then paintAccent. `look` is {accent, accents} from settings_get. */
export function fillAccent(root, look) {
  const box = get(root, "swatches");
  if (!box.children.length) {
    box.replaceChildren(...Object.entries(look.accents).map(([name, hex]) => {
      const b = el(`<button type="button" data-color="${esc(hex)}" aria-label="${esc(name)}" title="${esc(name)}"></button>`);
      b.style.setProperty("--g", hex);
      return b;
    }));
  }
  paintAccent(root, look.accent, look.accents);
}

/** A swatch, the picker and the hex box call `apply(hex)` (settings.js lookChange). A hex box without a valid color
 *  shows a message and the current accent. */
export function wireAccent(root, apply) {
  const err = get(root, "accent-err"), hex = get(root, "accent-hex");
  get(root, "swatches").addEventListener("click", (e) => {
    const b = e.target.closest("[data-color]");
    if (b) { err.textContent = ""; apply(b.dataset.color); }
  });
  root.querySelector(".set-custom").addEventListener("click", () => {
    const picker = get(root, "accent-input");
    try { picker.showPicker(); } catch (_) { picker.click(); }
  });
  get(root, "accent-input").addEventListener("change", (e) => { e.stopPropagation(); err.textContent = ""; apply(e.target.value); });
  hex.addEventListener("change", (e) => {
    e.stopPropagation();
    const v = normHex(hex.value);
    if (!v) {
      err.textContent = BAD_HEX;
      hex.value = String(root._accent || "").toUpperCase();
      return;
    }
    err.textContent = "";
    hex.value = v;
    if (v !== String(root._accent || "").toUpperCase()) apply(v);
  });
}
