import { ld } from "../bridge.js";
import { guarded, CANCELLED } from "../challenge.js";
import { openDialog } from "../dialog.js";
import { openRequestComposer, requestChange, requestSentToast, REQUEST_CHANGE_STYLE } from "../request_composer.js";
import { esc, field, ic, kic, sw, toast } from "../ui.js";

const STYLE = `<style>
.sr-panel { display: grid; gap: var(--sp-4); }
.sr-tabs, .sr-actions { display: flex; flex-wrap: wrap; gap: var(--sp-2); }
.sr-tabs .btn[aria-pressed="true"], .sr-rows .btn[aria-pressed="true"] { border-color: var(--brand); background: var(--brand-soft); }
.sr-views { display: flex; align-items: center; flex-wrap: wrap; justify-content: space-between; gap: var(--sp-2); padding: var(--sp-3); }
.sr-inbox { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.65fr); border-top: 1px solid var(--line); }
.sr-rows { display: grid; align-content: start; gap: var(--sp-2); padding: var(--sp-3); border-right: 1px solid var(--line); }
.sr-rows .btn { display: grid; gap: var(--sp-1); height: auto; min-height: var(--control-h); text-align: left;
  white-space: normal; overflow-wrap: anywhere; padding: var(--sp-2); }
.sr-detail { min-width: 0; display: grid; gap: var(--sp-3); align-content: start; padding: var(--sp-3); overflow-wrap: anywhere; }
.sr-detail dl { margin: 0; display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: var(--sp-1) var(--sp-3); }
.sr-detail dd { margin: 0; }
.sr-detail p { margin: 0; }
.sr-detail .sr-comment { white-space: pre-wrap; }
.sr-pair .textarea { width: 100%; }
${REQUEST_CHANGE_STYLE}
.sr-detail [data-status="approved"] { color: var(--k-ok); }
.sr-detail [data-status="declined"], .sr-detail [data-status="late"], .sr-detail [data-status="failed"], .sr-error { color: var(--k-block); }
.sr-error:empty { display: none; }
.sr-pair label { display: grid; gap: var(--sp-1); margin: var(--sp-2) 0; }
@media (max-width: 700px) {
  .sr-inbox { grid-template-columns: 1fr; }
  .sr-rows { border-right: 0; border-bottom: 1px solid var(--line); }
}
</style>`;

const STATUS = {
  pending: "Pending", approved: "Approved", declined: "Declined", expired: "Expired",
  late: "Approved too late", failed: "Couldn't apply",
};
const timestamp = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });

function dateText(value) {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "" : `<time datetime="${date.toISOString()}">${esc(timestamp.format(date))}</time>`;
}

export function requestStatus(status, incoming) {
  return status === "late" && incoming ? "Expired" : (Object.hasOwn(STATUS, status) ? STATUS[status] : "");
}

export function filterRequests(rows, view) {
  return rows.filter((row) => (row.status === "pending") === (view === "pending"));
}

export function requestDetail(row, incoming) {
  const { host, changes, status, comment, peer, received_at, expires_at, reason, decided_at, decision_received_at } = row;
  const received = dateText(received_at), expires = dateText(expires_at), decided = dateText(decided_at);
  const decisionReceived = dateText(decision_received_at);
  return `${requestChange(changes, host)}
    ${comment ? `<div><small class="muted">Comment</small><p class="sr-comment">${esc(comment)}</p></div>` : ""}
    <dl><dt class="muted">${incoming ? "From" : "To"}</dt><dd>${esc(peer)}</dd>
      ${received ? `<dt class="muted">${incoming ? "Received" : "Sent"}</dt><dd>${received}</dd>` : ""}
      ${decided ? `<dt class="muted">Decided</dt><dd>${decided}</dd>` : ""}
      ${decisionReceived ? `<dt class="muted">Decision received</dt><dd>${decisionReceived}</dd>` : ""}
      ${expires ? `<dt class="muted">${status === "late" || status === "expired" ? "Expired" : "Expires"}</dt><dd>${expires}</dd>` : ""}</dl>
    <div><b data-status="${esc(status)}">${esc(requestStatus(status, incoming))}</b>
      ${reason && status !== "pending" ? `<p>${esc(reason)}</p>` : !incoming && status === "approved" ? "<p>Change applied.</p>" : ""}</div>
    ${incoming && status === "pending" ? `<div class="sr-actions"><button class="btn btn-primary" type="button" data-sr="approve">Approve</button>
       <button class="btn btn-danger" type="button" data-sr="decline">Decline</button></div>` : ""}
    ${!incoming && ["late", "expired", "failed"].includes(status) ?
      `<div class="sr-actions"><button class="btn" type="button" data-sr="resend">${ic("message")}Send again</button></div>` : ""}`;
}

export function requestSettings() {
  return `<section class="card" data-sr-settings>
    <header class="card-h">${kic("k-brand", "message")}<h3>Supervisor requests</h3></header>
    <div class="card-b" style="padding:0">
      ${field("Supervisor requests", "Windows popup when a request arrives", sw(false, 'data-sr="popup-requests" aria-label="Show a Windows popup when a supervisor request arrives" disabled'))}
      ${field("Request results", "Windows popup after a decision", sw(false, 'data-sr="popup-results" aria-label="Show a Windows popup after a decision" disabled'))}
    </div></section>`;
}

export function requestPanel() {
  return `${STYLE}<div class="sr-panel" id="nt-requests" role="tabpanel" aria-labelledby="nt-requests-tab" data-k="requests" hidden>
    <section class="card">
      <div class="sr-views"><div class="sr-tabs" role="group" aria-label="Request direction">
        <button class="btn btn-sm" type="button" data-sr="incoming" aria-pressed="true">Inbox</button>
        <button class="btn btn-sm" type="button" data-sr="outgoing" aria-pressed="false">My requests</button>
      </div><div class="sr-tabs" role="group" aria-label="Request status">
        <button class="btn btn-sm" type="button" data-sr="pending" aria-pressed="true">Pending <span data-sr-count></span></button>
        <button class="btn btn-sm" type="button" data-sr="history" aria-pressed="false">History</button>
      </div></div>
      <div class="sr-inbox"><div class="sr-rows" data-sr-rows><p class="muted" role="status">Loading requests…</p></div>
        <div class="sr-detail" data-sr-detail></div></div>
    </section>
    <section class="card" data-sr-pairing hidden>
      <header class="card-h">${kic("k-brand", "link")}<h3>Online supervisor setup</h3></header>
      <div class="card-b">
        <p data-sr-paired></p>
        <div class="sr-actions"><button class="btn" type="button" data-sr="invite">Create invitation</button>
        <button class="btn" type="button" data-sr="pair">Use an invitation</button></div>
      </div>
    </section>
  </div>`;
}

function openPairing(create, refresh) {
  let busy = false;
  const h = openDialog({
    key: "supervisor-request-pairing", title: create ? "Create an invitation" : "Connect to your supervisor",
    dismissable: () => !busy,
    body: `<div class="sr-pair"><p>${create ? "Create an invitation and share it with the person you supervise." : "Paste the invitation your supervisor created for you."}</p>
      <label>${create ? "Name of the person you supervise" : "Supervisor's name"}<input class="input" data-name maxlength="80" autocomplete="off"></label>
      ${create ? "" : '<label>Invitation<textarea class="textarea" data-invitation rows="3" maxlength="4096" autocomplete="off" spellcheck="false"></textarea></label>'}
      <p class="sr-error" role="alert"></p></div>`,
    buttons: [
      { label: "Cancel", onClick: () => busy ? false : undefined },
      { label: create ? "Create invitation" : "Connect", kind: "primary", onClick: () => { save(); return false; } },
    ],
  });
  if (!h) return;
  const name = h.body.querySelector("[data-name]");
  const input = h.body.querySelector("[data-invitation]");
  const primary = h.el.querySelector("[data-primary]");
  const err = h.body.querySelector(".sr-error");
  name.focus();

  async function save() {
    if (busy) return;
    if (!name.value.trim() || (input && !input.value.trim())) {
      err.textContent = create ? "Enter the person's name." : "Enter your supervisor's name and invitation.";
      return;
    }
    busy = primary.disabled = name.disabled = true;
    if (input) input.disabled = true;
    err.textContent = "";
    try {
      if (create) {
        const { invitation } = await ld.call("supervisor_pairing_create", name.value.trim());
        h.close();
        await h.done;
        showInvitation(invitation);
      } else {
        const result = await guarded(ld.call("supervisor_pairing_save", name.value.trim(), input.value.trim()));
        if (result === CANCELLED) return;
        input.value = "";
        h.close();
        toast("Supervisor connected");
      }
      refresh();
    } catch (e) {
      err.textContent = e.message || (create ? "Couldn't create the invitation." : "Couldn't connect to your supervisor.");
    } finally {
      busy = primary.disabled = name.disabled = false;
      if (input) input.disabled = false;
    }
  }
}

function showInvitation(invitation) {
  const h = openDialog({
    key: "supervisor-request-invitation", title: "Share this invitation",
    body: `<div class="sr-pair"><p>Share this invitation privately. The other person can paste it in Lockdown under Notifications → Requests.</p>
      <label>Invitation<textarea class="textarea" rows="3" readonly spellcheck="false">${esc(invitation)}</textarea></label>
      <p class="small" role="status"></p></div>`,
    buttons: [
      { label: "Done" },
      { label: "Copy invitation", kind: "primary", onClick: () => { copy(); return false; } },
    ],
  });
  async function copy() {
    const status = h.body.querySelector("[role=status]");
    try {
      await navigator.clipboard.writeText(invitation);
      status.textContent = "Invitation copied.";
    } catch {
      const field = h.body.querySelector("textarea");
      field.focus();
      field.select();
      status.textContent = "Copy the selected invitation with Ctrl+C.";
    }
  }
}

export function wireRequests(root) {
  const find = (selector) => root.querySelector(selector);
  const control = (key) => find(`[data-sr="${key}"]`);
  let direction = "incoming", view = "pending", selected = "", state = null, wanted = "";
  let serial = 0, deciding = false, settingsBusy = false;
  let rows = [];

  function paint(fresh = false) {
    if (!state) return;
    const incoming = direction === "incoming";
    const source = state[direction];
    if (wanted) {
      const row = source.find(({ id }) => id === wanted);
      if (row) {
        view = row.status === "pending" ? "pending" : "history";
        selected = row.id;
      }
      if (row && fresh) wanted = "";
    }
    rows = filterRequests(source, view);
    const row = rows.find(({ id }) => id === selected) || rows[0];
    selected = row?.id || "";
    const list = find("[data-sr-rows]"), detail = find("[data-sr-detail]");
    const focused = root.ownerDocument.activeElement;
    const preserveRowFocus = focused?.matches('[data-sr="row"]');
    const preserveDetailFocus = focused?.matches('[data-sr="approve"], [data-sr="decline"], [data-sr="resend"]');
    for (const [value, keys] of [[direction, ["incoming", "outgoing"]], [view, ["pending", "history"]]]) {
      for (const key of keys) control(key).setAttribute("aria-pressed", String(key === value));
    }
    find("[data-sr-count]").textContent = source.filter((entry) => entry.status === "pending").length;
    list.innerHTML = rows.map((entry, index) => `<button class="btn" type="button" data-sr="row" data-index="${index}" aria-pressed="${entry === row}">
      <b>${esc(entry.changes?.[0] || "Supervisor request")}</b>
      <small class="muted">${esc(entry.peer)} ${dateText(entry.received_at)}</small>
      ${view === "history" ? `<small>${esc(requestStatus(entry.status, incoming))}</small>` : ""}</button>`).join("")
      || `<p class="muted">${view === "pending" ? "No pending requests." : "No request history."}</p>`;
    detail.innerHTML = row ? requestDetail(row, incoming) : "";
    if (preserveRowFocus || preserveDetailFocus) {
      const sameControl = preserveDetailFocus && detail.querySelector(`[data-sr="${focused.dataset.sr}"]`);
      (sameControl || list.querySelector('[aria-pressed="true"]') || control(view)).focus();
    }
    find("[data-sr-pairing]").hidden = false;
    find("[data-sr-paired]").textContent = state.paired ? `Supervisor: ${state.paired}` : "Use an invitation from your supervisor to send online requests.";
    const toggleRequests = control("popup-requests"), toggleResults = control("popup-results");
    toggleRequests.checked = !!state.popup_requests;
    toggleResults.checked = !!state.popup_results;
    toggleRequests.disabled = toggleResults.disabled = settingsBusy;
    if (deciding) detail.querySelectorAll("button").forEach((button) => { button.disabled = true; });
  }

  async function refresh() {
    const current = ++serial;
    try {
      const next = await ld.call("supervisor_requests_get");
      if (current !== serial) return;
      state = next;
      paint(true);
    } catch {
      if (current === serial && !state) find("[data-sr-rows]").innerHTML = '<p class="muted" role="status">Requests could not be loaded.</p><button class="btn" type="button" data-sr="retry">Try again</button>';
    }
  }

  root.addEventListener("change", async (e) => {
    if (!e.target.matches('[data-sr^="popup-"]') || settingsBusy) return;
    const requests = control("popup-requests"), results = control("popup-results");
    settingsBusy = requests.disabled = results.disabled = true;
    try { await ld.call("supervisor_requests_set_popups", requests.checked, results.checked); }
    catch (err) { toast(err.message || "Couldn't save request notifications."); }
    finally {
      settingsBusy = requests.disabled = results.disabled = false;
      refresh();
    }
  });

  root.addEventListener("click", async (e) => {
    const button = e.target.closest("button[data-sr]");
    if (!button) return;
    const act = button.dataset.sr;
    switch (act) {
      case "retry": refresh(); return;
      case "incoming": case "outgoing": direction = act; selected = wanted = ""; paint(); return;
      case "pending": case "history": view = act; selected = wanted = ""; paint(); return;
      case "row": selected = rows[Number(button.dataset.index)].id; paint(); return;
      case "invite": case "pair": openPairing(act === "invite", refresh); return;
      default:
    }
    const row = rows.find(({ id }) => id === selected);
    if (!row || deciding) return;
    if (act === "resend") {
      const composer = openRequestComposer({
        changes: row.changes, host: row.host, peer: row.peer, comment: row.comment, again: true,
        submit: (comment) => ld.call("supervisor_request_resend", row.id, comment),
      });
      const sent = await composer?.done;
      if (sent) {
        view = "pending";
        wanted = sent.id || "";
        requestSentToast(sent.id);
        refresh();
      }
      return;
    }
    if (act !== "approve" && act !== "decline") return;
    deciding = true;
    find("[data-sr-detail]").querySelectorAll("button").forEach((b) => { b.disabled = true; });
    try {
      await ld.call("supervisor_request_decide", row.id, act);
      if (direction === "incoming" && selected === row.id) wanted = row.id;
      toast(act === "approve" ? "Request approved" : "Request declined");
    } catch (err) {
      toast(err.message || "Couldn't send your decision.");
    } finally {
      deciding = false;
      paint();
      refresh();
    }
  });

  return {
    refresh,
    open(opts) {
      if (opts?.direction === "incoming" || opts?.direction === "outgoing") {
        direction = opts.direction;
        view = opts.view === "history" ? "history" : "pending";
        selected = wanted = "";
      }
      if (opts?.request_id) wanted = opts.request_id;
      paint();
      if (opts?.setup) openPairing(false, refresh);
    },
  };
}
