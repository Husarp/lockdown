import { ld } from "../bridge.js";
import { guarded, CANCELLED } from "../challenge.js";
import { openDialog } from "../dialog.js";
import { openRequestComposer, requestChange, requestSentToast, REQUEST_CHANGE_STYLE } from "../request_composer.js";
import { esc, field, ic, kic, sw, toast } from "../ui.js";

const STYLE = `<style>
.sr-panel { display: grid; gap: var(--sp-4); }
.sr-actions, .sr-setup { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-2); }
.sr-setup { justify-content: space-between; }
.sr-setup p { margin: 0; overflow-wrap: anywhere; }
.sr-rows { padding: 0 var(--sp-3); }
.sr-rows > p { margin: var(--sp-3) 0; }
.sr-row + .sr-row { border-top: 1px solid var(--line); }
.sr-row > button { display: flex; width: 100%; justify-content: space-between; gap: var(--sp-3);
  height: auto; min-height: var(--control-h); text-align: left; white-space: normal; padding: var(--sp-3);
  border-color: transparent; background: transparent; }
.sr-row > button:hover, .sr-row > button[aria-expanded="true"] { background: var(--surface-2); }
.sr-row-label { min-width: 0; display: grid; gap: var(--sp-1); overflow-wrap: anywhere; }
.sr-row-title, .sr-status { display: flex; align-items: center; gap: var(--sp-2); }
.sr-status { color: var(--text-2); flex: none; }
.sr-row [data-status="approved"] { color: var(--ok); }
.sr-row [data-status="declined"], .sr-row [data-status="late"], .sr-row [data-status="failed"] { color: var(--k-block); }
@media (max-width: 520px) {
  .sr-row > button { align-items: start; flex-direction: column; gap: var(--sp-1); }
}
.sr-detail { min-width: 0; display: grid; gap: var(--sp-3); align-content: start; padding: var(--sp-3); overflow-wrap: anywhere; }
.sr-detail dl { margin: 0; display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: var(--sp-1) var(--sp-3); }
.sr-detail dd { margin: 0; }
.sr-detail p { margin: 0; }
.sr-detail .sr-comment { white-space: pre-wrap; }
.sr-pair .textarea { width: 100%; }
${REQUEST_CHANGE_STYLE}
.sr-detail [data-status="approved"] { color: var(--ok); }
.sr-detail [data-status="declined"], .sr-detail [data-status="late"], .sr-detail [data-status="failed"], .sr-error { color: var(--k-block); }
.sr-error:empty { display: none; }
.sr-pair label { display: grid; gap: var(--sp-1); margin: var(--sp-2) 0; }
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

function requestSection(key, title, loading = "") {
  return `<section class="card" aria-labelledby="sr-${key}-title">
    <header class="card-h"><h3 id="sr-${key}-title">${title}</h3><i class="unread-dot" aria-hidden="true" hidden></i></header>
    <div class="sr-rows" data-sr-list="${key}">${loading}</div>
  </section>`;
}

export function requestPanel() {
  return `${STYLE}<div class="sr-panel" id="nt-requests" role="tabpanel" aria-labelledby="nt-requests-tab" data-k="requests" hidden>
    <section class="card">
      <header class="card-h">${kic("k-brand", "link")}<h3>Online supervisor setup</h3></header>
      <div class="card-b sr-setup">
        <p data-sr-paired>Use an invitation to connect to your supervisor.</p>
        <div class="sr-actions"><button class="btn" type="button" data-sr="invite">Create invitation</button>
        <button class="btn" type="button" data-sr="pair">Use an invitation</button></div>
      </div>
    </section>
    ${requestSection("pending", "Pending requests", '<p class="muted" role="status">Loading requests…</p>')}
    ${requestSection("history", "Request history")}
  </div>`;
}

function rowKey({ direction, id }) {
  return `${direction}-${id}`;
}

function renderRequest(row, expanded) {
  const key = esc(rowKey(row));
  const incoming = row.direction === "incoming";
  return `<div class="sr-row" data-sr-key="${key}">
    <button class="btn" type="button" data-sr="row" aria-expanded="${expanded}" aria-controls="sr-${key}"
      ${row.unread ? 'aria-description="Unread request update"' : ""}>
      <span class="sr-row-label"><b class="sr-row-title">
        ${row.unread ? '<i class="unread-dot" aria-hidden="true"></i>' : ""}${esc(row.changes?.[0] || "Supervisor request")}</b>
        <small class="muted">${incoming ? "From" : "To"} ${esc(row.peer)} · ${dateText(row.received_at)}</small></span>
      <small class="sr-status" data-status="${esc(row.status)}">${esc(requestStatus(row.status, incoming))}</small>
    </button>
    <div class="sr-detail" id="sr-${key}" ${expanded ? "" : "hidden"}>
      ${expanded ? requestDetail(row, incoming) : ""}
    </div>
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
  let selected = "", state = null, wanted = "";
  let serial = 0, deciding = false, settingsBusy = false;
  let rows = [];

  function showUnread(element, label, unread) {
    element.querySelector(".unread-dot").hidden = !unread;
    (element.querySelector("h3") || element).setAttribute("aria-label", unread ? `${label} (unread)` : label);
  }

  function paint() {
    if (!state) return;
    rows = ["incoming", "outgoing"].flatMap((direction) => state[direction].map((row) => ({ ...row, direction })));
    const focused = root.ownerDocument.activeElement;
    const focusedKey = focused?.closest("[data-sr-key]")?.dataset.srKey;
    showUnread(find("#nt-requests-tab"), "Requests", rows.some((row) => row.unread));

    for (const [view, title, empty] of [["pending", "Pending requests", "No pending requests."],
      ["history", "Request history", "No request history."]]) {
      const list = find(`[data-sr-list="${view}"]`);
      const group = filterRequests(rows, view);
      const activity = (row) => row.decision_received_at || row.decided_at || row.received_at;
      group.sort((a, b) => activity(b).localeCompare(activity(a)));
      showUnread(list.previousElementSibling, title, group.some((row) => row.unread));
      list.innerHTML = group.map((row) => renderRequest(row, rowKey(row) === selected)).join("")
        || `<p class="muted">${empty}</p>`;
    }
    if (focusedKey) {
      const row = Array.from(root.querySelectorAll("[data-sr-key]")).find((item) => item.dataset.srKey === focusedKey);
      const button = row?.querySelector(`[data-sr="${focused.dataset.sr}"]`) || row?.querySelector('[data-sr="row"]');
      (button || find("#nt-requests-tab")).focus({ preventScroll: true });
    }
    find("[data-sr-paired]").textContent = state.paired ? `Supervisor: ${state.paired}` : "Use an invitation to connect to your supervisor.";
    const toggleRequests = control("popup-requests"), toggleResults = control("popup-results");
    toggleRequests.checked = !!state.popup_requests;
    toggleResults.checked = !!state.popup_results;
    toggleRequests.disabled = toggleResults.disabled = settingsBusy;
    if (deciding) root.querySelectorAll(".sr-detail button").forEach((button) => { button.disabled = true; });
  }

  async function markRead(row) {
    if (!row.unread) return;
    try {
      await ld.call("supervisor_request_mark_read", row.direction, row.id);
      refresh();
    } catch (err) {
      toast(err.message || "Couldn't mark this update as read.");
    }
  }

  async function refresh() {
    const current = ++serial;
    try {
      const next = await ld.call("supervisor_requests_get");
      if (current !== serial) return;
      state = next;
      const reveal = wanted && !find("#nt-requests").hidden;
      if (reveal) selected = wanted;
      paint();
      if (reveal) {
        const row = rows.find((entry) => rowKey(entry) === wanted);
        wanted = "";
        if (row) {
          find(`[aria-controls="sr-${CSS.escape(selected)}"]`)?.scrollIntoView({ block: "nearest" });
          markRead(row);
        }
      }
    } catch {
      if (current === serial && !state) find('[data-sr-list="pending"]').innerHTML = '<p class="muted" role="status">Requests could not be loaded.</p><button class="btn" type="button" data-sr="retry">Try again</button>';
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
      case "row": {
        const key = button.closest("[data-sr-key]").dataset.srKey;
        const row = rows.find((entry) => rowKey(entry) === key);
        if (!row) return;
        wanted = "";
        selected = selected === key && !row.unread ? "" : key;
        paint();
        markRead(row);
        return;
      }
      case "invite": case "pair": openPairing(act === "invite", refresh); return;
      default:
    }
    const row = rows.find((entry) => rowKey(entry) === selected);
    if (!row || deciding) return;
    if (act === "resend") {
      const composer = openRequestComposer({
        changes: row.changes, host: row.host, peer: row.peer, comment: row.comment, again: true,
        submit: (comment) => ld.call("supervisor_request_resend", row.id, comment),
      });
      const sent = await composer?.done;
      if (sent) {
        if (sent.id) wanted = `outgoing-${sent.id}`;
        requestSentToast(sent.id);
        refresh();
      }
      return;
    }
    if (act !== "approve" && act !== "decline") return;
    deciding = true;
    root.querySelectorAll(".sr-detail button").forEach((b) => { b.disabled = true; });
    try {
      await ld.call("supervisor_request_decide", row.id, act);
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
      wanted = opts?.request_id && ["incoming", "outgoing"].includes(opts.direction)
        ? `${opts.direction}-${opts.request_id}` : "";
      if (opts?.setup) openPairing(false, refresh);
    },
  };
}
