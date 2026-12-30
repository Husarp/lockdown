// Blocking > Groups: the Add websites dialog, a box for a list of addresses and what it reads as, then Add in 1 step.
// It opens from "List of websites" on Add member and from pasting 2 or more addresses into the Members search box.
// Exports: openSitePaste.
import { openDialog } from "../../dialog.js";
import { esc } from "../../ui.js";
import { readSites } from "./site_entries.js";

const STYLE = `<style>
.sp-box { width: 100%; height: auto; min-height: calc(120px * var(--s)); padding: var(--sp-2); resize: vertical; font: inherit; line-height: 1.4; }
.sp-read { display: grid; gap: var(--sp-1); margin-top: var(--sp-3); max-height: calc(220px * var(--s)); overflow: auto; }
.sp-read p { margin: 0; overflow-wrap: anywhere; }
</style>`;

const part = (title, list) => (list.length ? `<p class="small"><b>${title} · ${list.length}</b></p><p class="small muted">${list.map(esc).join(", ")}</p>` : "");

/** The dialog with `text` in the box. `has(host)`: true for a site of the group. `room`: the number of new members
 *  this save can take. `onAdd(hosts)`: called with the recognized sites on Add. */
export function openSitePaste(text, { has, room, onAdd }) {
  let read = { add: [], have: [], bad: [] };
  const h = openDialog({ key: "site-paste", title: "Add websites",
    body: `${STYLE}<label class="rule-lbl" for="sp-box">Website addresses, 1 per line or separated by commas or spaces</label>
      <textarea class="input sp-box" id="sp-box" rows="6" spellcheck="false" autocomplete="off" autofocus></textarea><div class="sp-read" aria-live="polite"></div>`,
    buttons: [{ label: "Cancel" }, { label: "Add websites", kind: "primary", disabled: true,
      onClick: () => { if (!read.add.length || read.add.length > room) return false; onAdd(read.add); return true; } }],
  });
  if (!h) return null;
  const box = h.body.querySelector(".sp-box"), out = h.body.querySelector(".sp-read"), add = h.el.querySelector(".dlg-f [data-primary]");
  const paint = () => {
    read = readSites(box.value, has);
    const n = read.add.length, over = n > room, extra = n - room;
    out.innerHTML = part("Recognized", read.add) + part("Already in this group", read.have) + part("Not recognized", read.bad) +
      (over ? `<p class="rule-err" role="alert">1 save adds at most ${room} new members. Remove ${extra} here, then add ${extra === 1 ? "that one" : "those"} after Done.</p>` : "");
    add.disabled = !n || over;
    add.textContent = n ? `Add ${n} ${n === 1 ? "website" : "websites"}` : "Add websites";
  };
  box.value = text;
  box.addEventListener("input", paint);
  paint();
  return h;
}
