// Keys stay in Python; the page receives only current codes and labels.
import { ld } from "../bridge.js";
import { openDialog, confirmDialog } from "../dialog.js";
import { esc, ic, kic, toast } from "../ui.js";

const STYLE = `<style>
.supervised-keys .supervised-summary { margin: 0 0 var(--sp-3); color: var(--text-2); }
.supervised-keys .supervised-code { color: var(--text); font: var(--fw-semibold) var(--fs-num)/1.2 ui-monospace, Consolas, monospace;
  letter-spacing: .12em; font-variant-numeric: tabular-nums; }
.supervised-keys .supervised-timing { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--sp-2);
  max-width: calc(240px * var(--s)); margin-top: var(--sp-2); }
.supervised-keys .supervised-timing > div { display: grid; gap: 2px; }
.supervised-keys .supervised-timing strong { font-variant-numeric: tabular-nums; font-weight: var(--fw-semibold); }
.supervised-keys .supervised-actions { display: flex; flex-wrap: wrap; gap: var(--sp-1); }
</style>`;

export function supervisedSection() {
  return `${STYLE}<section class="card supervised-keys"><header class="card-h">${kic("k-brand", "lock")}<h3>Codes I supervise</h3>
    <button class="btn btn-sm" type="button" data-sc="add">${ic("plus")}Add a key</button></header>
    <div class="card-b"><p class="supervised-summary">Share a code when you approve a change. Keys stay on this PC and are excluded from backups.</p>
    <div data-sc-list></div></div></section>`;
}

export function codeRows(data) {
  return data.entries.map((r) => `<div class="field"><div class="field-l"><b>${esc(r.name)}</b>
    <div class="supervised-code">${esc(r.code)}</div>
    <div class="supervised-timing small">
      <div><span>Changes in</span><strong>${r.remaining}s</strong></div>
      <div><span>Expires in</span><strong>${r.expires_in}s</strong></div>
    </div>
    ${r.period === 30 ? '<small class="muted">Re-pair for 40-second codes</small>' : ""}</div>
    <div class="supervised-actions">${["copy", "rename", "delete"].map((act) => `<button class="btn btn-sm" type="button" data-sc="${act}" data-id="${esc(r.id)}">${act[0].toUpperCase() + act.slice(1)}</button>`).join("")}</div></div>`).join("") || '<p class="muted">No supervised keys yet.</p>';
}

export function wireSupervised(root, page) {
  let busy = false, loading = false;
  const list = root.querySelector('[data-sc-list]');
  const paint = (data) => { list.innerHTML = codeRows(data); };
  async function refresh() {
    if (loading) return;
    loading = true;
    try { paint(await ld.call("supervised_codes_get")); }
    catch (_) { list.textContent = "Couldn't load codes. Retrying…"; }
    finally { loading = false; }
  }
  root.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-sc]");
    if (!b || busy) return;
    busy = true;
    try {
      const act = b.dataset.sc, id = b.dataset.id || "";
      if (act === "copy") {
        const fresh = await ld.call("supervised_codes_get");
        paint(fresh);
        const row = fresh.entries.find((r) => r.id === id);
        if (!row) throw new Error("That supervised key is unavailable.");
        await navigator.clipboard.writeText(row.code);
        toast("Copied");
      } else if (act === "delete") {
        if (await confirmDialog({ key: "sc-delete", title: "Delete supervised key?", text: "You will need their key again to generate more codes.", ok: "Delete", danger: true }))
          paint(await ld.call("supervised_codes_change", "delete", "", "", id));
      } else {
        const row = (await ld.call("supervised_codes_get")).entries.find((r) => r.id === id);
        let sending = false;
        const h = openDialog({ key: "sc-edit", title: act === "add" ? "Add someone else's supervisor key" : "Rename supervised key",
          body: `<label class="sx-l">Name<input class="input" data-name maxlength="100" value="${esc(row ? row.name : "")}" autocomplete="off"></label>
            ${act === "add" ? '<label class="sx-l">Base32 key or otpauth:// URI<input class="input" data-key autocomplete="off" spellcheck="false"></label><label class="sx-l">Period for a base32 key<select class="input" data-period><option value="40">40 seconds</option><option value="30">30 seconds (legacy)</option></select></label>' : ""}
            <p class="sx-err" data-error role="alert"></p>`,
          buttons: [{ label: "Cancel", value: false }, { label: "Save", kind: "primary", onClick: () => { save(); return false; } }],
        });
        if (!h) return;
        h.body.querySelector("[data-name]").focus();
        async function save() {
          if (sending) return;
          sending = true;
          try {
            const name = h.body.querySelector("[data-name]").value;
            const key = h.body.querySelector("[data-key]");
            const args = [act, name, key ? key.value : "", id];
            if (key) args.push(Number(h.body.querySelector("[data-period]").value));
            paint(await ld.call("supervised_codes_change", ...args));
            if (key) key.value = "";
            h.close(true);
          } catch (err) { h.body.querySelector("[data-error]").textContent = err.message || "Couldn't save key."; }
          finally { sending = false; }
        }
        await h.done;
      }
    } catch (err) { toast(err.message || "Couldn't copy the code."); }
    finally { busy = false; }
  });
  page.every(refresh);
  refresh();
}
