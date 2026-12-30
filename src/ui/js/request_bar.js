// The bar above every page while someone's supervisor request waits for this person's decision: who asks, every change,
// their comment, Approve / Decline / View request. The oldest request comes first; the bar goes when none is left.
import { oldBadge } from "./age.js";
import { ld } from "./bridge.js";
import { describeRequestLine } from "./request_composer.js";
import { esc, ic, toast } from "./ui.js";

/** Reply notes being typed on the Requests page ("incoming-<id>" -> text): a decision made in the bar sends them too. */
export const decisionNotes = new Map();

const SETTLE_MS = 800;      // another request just took this place: a second click must not decide it unseen

export function changeLine(raw) {
  const { title, subject, detail, before, after } = describeRequestLine(raw);
  return [title, subject, detail, before === undefined ? "" : `${before} → ${after}`].filter(Boolean).join(" · ");
}

export function requestBar(rows) {
  const [row] = rows;
  if (!row) return "";
  return `<span class="rb-icon k-brand">${ic("message")}</span>
    <div class="rb-text" tabindex="0" role="group" aria-label="Request details">
      <b>${esc(row.peer)} asks for your approval</b> ${oldBadge(row.asked_at)}${rows.length > 1 ? ` <small class="muted">1 of ${rows.length}</small>` : ""}
      <ul>${row.changes.map((change) => `<li>${esc(changeLine(change))}</li>`).join("")}</ul>
      ${row.comment ? `<p class="muted">“${esc(row.comment)}”</p>` : ""}
      <p class="rb-error" role="alert"></p>
    </div>
    <div class="rb-actions">
      <button class="btn btn-sm btn-primary" type="button" data-rb="approve">Approve</button>
      <button class="btn btn-sm btn-danger" type="button" data-rb="decline">Decline</button>
      <button class="btn btn-sm" type="button" data-rb="view">View request</button>
    </div>`;
}

export function createRequestBar(root, say, open, env = {}) {
  const call = env.call || ld.call, wait = env.setTimeout || ((fn, ms) => setTimeout(fn, ms)), tell = env.toast || toast;
  let rows = [], drawn = "", serial = 0, busy = false, settling = 0, held = false;

  const buttons = () => [...root.querySelectorAll('[data-rb="approve"], [data-rb="decline"]')];
  const lock = () => buttons().forEach((button) => { button.disabled = busy || settling > 0; });

  function paint(next) {
    const before = rows[0]?.id;
    rows = next;
    const html = requestBar(rows);
    if (html !== drawn) {
      const doc = root.ownerDocument, at = root.contains(doc.activeElement) ? doc.activeElement.dataset.rb || "view" : "";
      drawn = html;
      root.innerHTML = html;
      root.hidden = !html;
      if (at || held) {        // (the keyboard stays here: never on Approve of a request that only just came up)
        const same = at && rows[0]?.id === before;
        (root.querySelector(`[data-rb="${same ? at : "view"}"]`) || doc.querySelector('#nav [aria-current="page"]'))?.focus();
      }
    }
    const id = rows[0]?.id;
    if (id !== before) {
      say.textContent = id ? `${rows[0].peer} asks for your approval: ${rows[0].changes.map(changeLine).join("; ")}` : "";
      if (id && before) {
        settling += 1;
        wait(() => { settling -= 1; lock(); }, SETTLE_MS);
      }
    }
    lock();
  }

  async function refresh() {
    const current = ++serial;
    try {
      const next = await call("supervisor_requests_waiting");
      if (current === serial) paint(next);
    } catch { /* The rest of the shell works if the inbox is unavailable. */ }
  }

  async function decide(act) {
    const row = rows[0];
    if (!row || busy || settling) return;
    busy = true;
    held = root.contains(root.ownerDocument.activeElement);     // (a disabled button loses the focus)
    lock();
    let failed = "";
    try {
      await call("supervisor_request_decide", row.id, act, decisionNotes.get(`incoming-${row.id}`) || "");
      decisionNotes.delete(`incoming-${row.id}`);
      tell(act === "approve" ? "Request approved" : "Request declined");
    } catch (err) {
      failed = err.message || "Couldn't send your decision.";
    }
    await refresh();
    busy = held = false;
    lock();
    if (!failed) return;
    if (rows[0]?.id === row.id) root.querySelector(".rb-error").textContent = failed;
    else tell(failed);
  }

  root.addEventListener("click", (event) => {
    const act = event.target.closest("[data-rb]")?.dataset.rb;
    if (act === "view") open({ direction: "incoming", request_id: rows[0].id });
    else if (act) decide(act);
  });

  return { refresh };
}
