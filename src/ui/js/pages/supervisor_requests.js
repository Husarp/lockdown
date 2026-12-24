import { age, oldBadge } from "../age.js";
import { wireIconReady } from "../appicon.js";
import { ld } from "../bridge.js";
import { guarded, CANCELLED } from "../challenge.js";
import { openDialog } from "../dialog.js";
import { describeRequestLine, openRequestComposer, requestChange, requestSentToast, requestTargetIcon, REQUEST_CHANGE_STYLE } from "../request_composer.js";
import { decisionNotes } from "../request_bar.js";
import { esc, field, ic, kic, sw, toast } from "../ui.js";

const STYLE = `<style>
.sr-panel { display: grid; gap: var(--sp-4); }
.sr-actions, .sr-setup { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-2); }
.sr-setup { justify-content: space-between; }
.sr-setup p { margin: 0; overflow-wrap: anywhere; }
.sr-settings summary { cursor: pointer; color: var(--text-2); padding: var(--sp-3) var(--sp-4); border-top: 1px solid var(--line); }
.sr-settings[open] summary { color: var(--text); }
.sr-panel > .sr-section-review, .sr-panel > .sr-section-pending { border-top: 2px solid var(--brand); }
.sr-rows { padding: var(--sp-2) var(--sp-3) var(--sp-3); }
.sr-rows > p { margin: var(--sp-3) 0; }
.sr-row + .sr-row { margin-top: var(--sp-1); }
.sr-row > button { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: center;
  width: 100%; gap: var(--sp-3); min-height: calc(60px * var(--s)); height: auto; text-align: left; white-space: normal;
  padding: var(--sp-2) var(--sp-3); border-color: transparent; background: var(--surface-2); }
.sr-row > button:hover { border-color: var(--brand); }
.sr-row[data-unread] > button { border-inline-start: 3px solid var(--brand); background: var(--brand-soft); }
.sr-review { display: grid; gap: var(--sp-3); padding: var(--sp-3); border: 1px solid var(--line); border-radius: var(--r-md); overflow-wrap: anywhere; }
.sr-review[data-unread] { border-inline-start: 3px solid var(--brand); }
.sr-review + .sr-review { margin-top: var(--sp-2); }
.sr-review p { margin: 0; white-space: pre-wrap; }
.sr-review label { display: grid; gap: var(--sp-1); }
.sr-review .textarea { width: 100%; }
.sr-row-label { min-width: 0; display: grid; gap: 2px; overflow-wrap: anywhere; }
.sr-row-title, .sr-row-state { display: flex; align-items: center; gap: var(--sp-2); flex-wrap: wrap; }
.sr-new { display: inline-flex; align-items: center; gap: var(--sp-1); color: var(--text); font-weight: var(--fw-semibold); }
.sr-status { color: var(--text-2); }
.sr-row [data-status="approved"] { color: var(--ok); }
.sr-row [data-status="declined"], .sr-row [data-status="late"], .sr-row [data-status="failed"] { color: var(--k-block); }
@media (max-width: 540px) {
  .sr-row > button { grid-template-columns: auto minmax(0, 1fr); gap: var(--sp-2); }
  .sr-row-state { grid-column: 2; }
}
.sr-detail { min-width: 0; display: grid; gap: var(--sp-4); align-content: start; overflow-wrap: anywhere; }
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
  late: "Approved too late", failed: "Couldn't apply", replaced: "Sent again",
};
const timestamp = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });

const clockTime = new Intl.DateTimeFormat(undefined, { timeStyle: "short" });

/** What the page says while the approval server can't be used ("" once it can). */
export function outageText(outage, now = new Date()) {
  if (!outage) return "";
  const since = new Date(outage.since);
  const when = (since.toDateString() === now.toDateString() ? clockTime : timestamp).format(since);
  return `${outage.message} ${outage.refused ? "This started at" : "No connection since"} ${when}. Lockdown keeps trying.`;
}

function dateText(value) {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "" : `<time datetime="${date.toISOString()}">${esc(timestamp.format(date))}</time>`;
}

export function requestStatus(status, incoming) {
  return status === "late" && incoming ? "Expired" : (Object.hasOwn(STATUS, status) ? STATUS[status] : "");
}

export function filterRequests(rows, view) {
  if (view === "history") return rows.filter((row) => row.status !== "pending");
  return rows.filter((row) => row.status === "pending" && (row.direction === "incoming") === (view === "review"));
}

export function requestDetail(row, incoming) {
  const { host, app, changes, status, comment, peer, received_at, asked_at, reason, decided_at, decision_received_at,
    decision_note } = row;
  const received = dateText(received_at), decided = dateText(decided_at);
  const decisionReceived = dateText(decision_received_at);
  return `${requestChange(changes, host, app)}
    ${comment ? `<div><small class="muted">Comment</small><p class="sr-comment">${esc(comment)}</p></div>` : ""}
    ${decision_note ? `<div><small class="muted">Reply note</small><p class="sr-comment">${esc(decision_note)}</p></div>` : ""}
    <dl><dt class="muted">${incoming ? "From" : "To"}</dt><dd>${esc(peer)}</dd>
      ${received ? `<dt class="muted">${incoming ? "Received" : "Sent"}</dt><dd>${received}</dd>` : ""}
      ${decided ? `<dt class="muted">Decided</dt><dd>${decided}</dd>` : ""}
      ${decisionReceived ? `<dt class="muted">Decision received</dt><dd>${decisionReceived}</dd>` : ""}</dl>
    <div><b data-status="${esc(status)}">${esc(requestStatus(status, incoming))}</b> ${status === "pending" ? oldBadge(asked_at) : ""}
      ${reason && status !== "pending" ? `<p>${esc(reason)}</p>` : !incoming && status === "approved" ? "<p>Change applied.</p>" : ""}</div>
    ${!incoming && (["late", "expired", "failed"].includes(status) || status === "pending" && age(asked_at).old) ?
      `<div class="sr-actions"><button class="btn" type="button" data-sr="resend">${ic("message")}Send again</button></div>` : ""}`;
}

export function requestSettings() {
  return `<details class="sr-settings" data-sr-settings>
    <summary>Notifications and error reporting</summary>
    <div class="card-b" style="padding:0">
      ${field("New requests", "Notification that stays until you answer or close it", sw(false, 'data-sr="popup-requests" aria-label="Show a notification when a supervisor request arrives" disabled'))}
      ${field("Decisions", "Notification that stays until you close it", sw(false, 'data-sr="popup-results" aria-label="Show a notification after a decision" disabled'))}
      <div data-sr-report-settings hidden>
        ${field("Send error reports automatically", "Sends the error code, operation, time, app version and repeat count.",
          sw(false, 'data-sr="report-auto" aria-label="Send error reports automatically"'))}
      </div>
    </div></details>`;
}

function requestSection(key, title, loading = "") {
  const pending = key !== "history";
  return `<section class="card sr-section-${key}" aria-labelledby="sr-${key}-title"${key === "review" ? " hidden" : ""}>
    <header class="card-h">${kic(pending ? "k-brand" : "k-grey", pending ? "clock" : "history")}
      <h3 id="sr-${key}-title">${title}</h3><i class="unread-dot" aria-hidden="true" hidden></i></header>
    <div class="sr-rows" data-sr-list="${key}">${loading}</div>
  </section>`;
}

export function requestPanel() {
  return `${STYLE}<div class="page sr-panel" data-k="requests">
    <header class="page-h"><h1>Requests</h1></header>
    ${requestSection("review", "Needs your decision")}
    <section class="card">
      <header class="card-h">${kic("k-brand", "link")}<h3>Online supervisor setup</h3></header>
      <div class="card-b sr-setup">
        <p data-sr-paired>Use an invitation to connect to your supervisor.</p>
        <div class="sr-actions"><button class="btn" type="button" data-sr="invite">Create invitation</button>
        <button class="btn" type="button" data-sr="pair">Use an invitation</button></div>
      </div>
      ${requestSettings()}
    </section>
    <section class="card" data-sr-reports hidden>
      <header class="card-h">${kic("k-brand", "alert")}<h3>Approval server</h3></header>
      <div class="card-b">
        <p data-sr-error class="sr-error" role="status"></p>
        <div class="sr-actions" data-sr-report-action hidden>
          <button class="btn" type="button" data-sr="report-send">Send error report</button>
          <span class="muted" data-sr-report-state role="status"></span>
        </div>
      </div>
    </section>
    ${requestSection("pending", "Pending requests", '<p class="muted" role="status">Loading requests…</p>')}
    ${requestSection("history", "Request history")}
  </div>`;
}

function rowKey({ direction, id }) {
  return `${direction}-${id}`;
}

export function renderRequest(row) {
  const key = esc(rowKey(row));
  const incoming = row.direction === "incoming";
  const { title, subject } = describeRequestLine(row.changes?.[0] || "Supervisor request");
  const latest = row.decision_received_at || row.decided_at || row.received_at;
  return `<div class="sr-row" data-sr-key="${key}" ${row.unread ? "data-unread" : ""}>
    <button class="btn" type="button" data-sr="row" aria-haspopup="dialog">
      ${requestTargetIcon(row)}
      <span class="sr-row-label"><b class="sr-row-title">${esc(title)}
        ${row.unread ? '<small class="sr-new"><i class="unread-dot" aria-hidden="true"></i>New</small>' : ""}</b>
        ${subject ? `<span>${esc(subject)}</span>` : ""}
        <small class="muted">${incoming ? "From" : "To"} ${esc(row.peer)} · ${dateText(latest)}</small></span>
      <span class="sr-row-state">${row.status === "pending" ? oldBadge(row.asked_at) : ""}<small class="sr-status" data-status="${esc(row.status)}">${esc(requestStatus(row.status, incoming))}</small>${ic("chev-r")}</span>
    </button>
  </div>`;
}

export function renderReview(row) {
  const key = esc(rowKey(row));
  return `<article class="sr-review" data-sr-key="${key}" ${row.unread ? "data-unread" : ""}>
    <div class="sr-row-title"><strong>From ${esc(row.peer)}</strong><small class="muted">${dateText(row.received_at)}</small>
      ${oldBadge(row.asked_at)}
      ${row.unread ? '<small class="sr-new"><i class="unread-dot" aria-hidden="true"></i>New</small>' : ""}</div>
    ${requestChange(row.changes, row.host, row.app)}
    ${row.comment ? `<div><small class="muted">Comment</small><p>${esc(row.comment)}</p></div>` : ""}
    <div class="sr-actions">
      <button class="btn btn-primary" type="button" data-sr="approve">Approve</button>
      <button class="btn btn-danger" type="button" data-sr="decline">Decline</button>
    </div>
    ${row.can_reply ? `<label><span>Reply note <small class="muted">Optional</small></span><textarea class="textarea"
      rows="2" maxlength="240" data-sr="decision-note" placeholder="Add a reason or a short reply"></textarea></label>` : ""}
    <p class="sr-error" role="alert"></p>
  </article>`;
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
    body: `<div class="sr-pair"><p>Share this invitation privately. The other person can paste it in Lockdown under Requests.</p>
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

function wireRequests(root) {
  const find = (selector) => root.querySelector(selector);
  const control = (key) => find(`[data-sr="${key}"]`);
  const lists = new Map();
  const notes = decisionNotes, errors = new Map();
  let selected = "", state = null, wanted = "", active = false;
  let serial = 0, deciding = false, settingsBusy = false, reportBusy = false;
  let drawer = null, lastDetail = "", detailError = "";
  let rows = [], ageing = 0;

  const rowButton = (key) => find(`[data-sr-key="${CSS.escape(key)}"] [data-sr="row"]`);

  function paint() {
    if (!state) return;
    rows = ["incoming", "outgoing"].flatMap((direction) => state[direction].map((row) => ({ ...row, direction })));
    const activeElement = root.ownerDocument.activeElement;
    const focusedKey = activeElement?.closest("[data-sr-key]")?.dataset.srKey;
    const focusedControl = activeElement?.dataset.sr;
    for (const [view, title, empty] of [["review", "Needs your decision", ""], ["pending", "Pending requests", "No pending requests."],
      ["history", "Request history", "No request history."]]) {
      const list = find(`[data-sr-list="${view}"]`);
      const group = filterRequests(rows, view);
      const activity = (row) => row.decision_received_at || row.decided_at || row.received_at;
      group.sort((a, b) => activity(b).localeCompare(activity(a)));
      const unread = group.some((row) => row.unread);
      list.previousElementSibling.querySelector(".unread-dot").hidden = !unread;
      list.previousElementSibling.querySelector("h3").setAttribute("aria-label", unread ? `${title} (unread)` : title);
      if (view === "review") list.parentElement.hidden = group.length === 0;
      const html = group.map(view === "review" ? renderReview : renderRequest).join("")
        || (empty ? `<p class="muted">${empty}</p>` : "");
      if (lists.get(view) !== html) {
        lists.set(view, html);
        list.innerHTML = html;
      }
    }
    const review = find('[data-sr-list="review"]');
    const reviewKeys = new Set();
    for (const card of review.querySelectorAll("[data-sr-key]")) {
      const key = card.dataset.srKey;
      reviewKeys.add(key);
      const field = card.querySelector('[data-sr="decision-note"]');
      if (field && field.value !== (notes.get(key) || "")) field.value = notes.get(key) || "";
      card.querySelector(".sr-error").textContent = errors.get(key) || "";
      card.querySelectorAll("button, textarea").forEach((input) => { input.disabled = deciding; });
    }
    for (const key of notes.keys()) if (!reviewKeys.has(key)) notes.delete(key);
    for (const key of errors.keys()) if (!reviewKeys.has(key)) errors.delete(key);
    if (focusedKey && focusedControl && !activeElement.isConnected) {
      const field = find(`[data-sr-key="${CSS.escape(focusedKey)}"] [data-sr="${CSS.escape(focusedControl)}"]`);
      if (field) {
        field.focus({ preventScroll: true });
        if (focusedControl === "decision-note") field.setSelectionRange(activeElement.selectionStart, activeElement.selectionEnd);
      } else {
        rowButton(focusedKey)?.focus({ preventScroll: true });
      }
    }
    find("[data-sr-paired]").textContent = state.paired ? `Supervisor: ${state.paired}` : "Use an invitation to connect to your supervisor.";
    const toggleRequests = control("popup-requests"), toggleResults = control("popup-results");
    toggleRequests.checked = !!state.popup_requests;
    toggleResults.checked = !!state.popup_results;
    toggleRequests.disabled = toggleResults.disabled = settingsBusy;
    const report = state.reports?.latest;
    const canSend = !!state.reports?.can_send;
    find("[data-sr-reports]").hidden = !state.outage;
    find("[data-sr-error]").textContent = outageText(state.outage);
    find("[data-sr-report-action]").hidden = !canSend || !report;
    find("[data-sr-report-settings]").hidden = !canSend && !state.reports?.can_collect_app;
    control("report-auto").checked = !!state.reports?.automatic;
    control("report-auto").disabled = reportBusy;
    control("report-send").hidden = report?.delivery !== "available";
    control("report-send").disabled = reportBusy;
    find("[data-sr-report-state]").textContent = {
      sent: "Report sent.", queued: "Queued. Lockdown will retry for up to 7 days after the error.",
    }[report?.delivery] || "";
    paintDetail();
  }

  function paintDetail() {
    if (!drawer?.el.open) return;
    const row = rows.find((entry) => rowKey(entry) === selected);
    const markup = row ? requestDetail(row, row.direction === "incoming") : '<p class="muted">This request is no longer available.</p>';
    if (markup !== lastDetail) {
      drawer.body.innerHTML = `<article class="sr-detail">${markup}<p class="sr-error" role="alert"></p></article>`;
      lastDetail = markup;
    }
    drawer.body.querySelector(".sr-error").textContent = detailError;
    drawer.body.querySelectorAll("button").forEach((button) => { button.disabled = deciding; });
  }

  function openDetail(row) {
    const key = rowKey(row);
    if (drawer?.el.open && selected === key) return;
    const h = openDialog({
      key: `supervisor-request-detail-${key}`, side: true, title: "Request details",
      dismissable: () => !deciding,
      onClose: () => {
        if (drawer === h) {
          drawer = null;
          selected = "";
        }
        if (active) rowButton(key)?.focus({ preventScroll: true });
      },
    });
    if (!h) return;
    drawer = h;
    selected = key;
    lastDetail = "";
    detailError = "";
    h.body.addEventListener("click", (event) => {
      const act = event.target.closest("button[data-sr]")?.dataset.sr;
      if (act) actOnRequest(act);
    });
    paintDetail();
    markRead(row);
  }

  async function actOnRequest(act) {
    const row = rows.find((entry) => rowKey(entry) === selected);
    if (!row || deciding) return;
    if (act === "resend") {
      const composer = openRequestComposer({
        changes: row.changes, host: row.host, app: row.app, peer: row.peer, comment: row.comment, again: true,
        submit: (comment) => ld.call("supervisor_request_resend", row.id, comment),
      });
      const sent = await composer?.done;
      if (sent) {
        drawer?.close();
        if (sent.id) wanted = `outgoing-${sent.id}`;
        requestSentToast(sent.id);
        refresh();
      }
      return;
    }
  }

  async function submitDecision(row, act) {
    if (!row || deciding) return;
    const key = rowKey(row);
    deciding = true;
    errors.delete(key);
    paint();
    try {
      await ld.call("supervisor_request_decide", row.id, act, notes.get(key) || "");
      notes.delete(key);
      toast(act === "approve" ? "Request approved" : "Request declined");
    } catch (err) {
      errors.set(key, err.message || "Couldn't send your decision.");
    } finally {
      deciding = false;
      await refresh();
      paint();
    }
  }

  async function reportAction(method, value) {
    if (reportBusy) return;
    reportBusy = true;
    control("report-auto").disabled = control("report-send").disabled = true;
    try { await ld.call(method, value); }
    catch (err) { toast(err.message || "Couldn't update error reporting."); }
    finally {
      reportBusy = false;
      paint();
      refresh();
    }
  }

  async function markRead(row) {
    if (!row.unread) return;
    try {
      await ld.call("supervisor_request_mark_read", row.direction, row.id);
      refresh();
    } catch (err) {
      if (drawer?.el.open && selected === rowKey(row)) {
        detailError = err.message || "Couldn't mark this update as read.";
        paintDetail();
      }
    }
  }

  async function refresh() {
    const current = ++serial;
    try {
      const next = await ld.call("supervisor_requests_get");
      if (current !== serial) return;
      state = next;
      paint();
      if (active && wanted) {
        const row = rows.find((entry) => rowKey(entry) === wanted);
        wanted = "";
        if (row) {
          const item = find(`[data-sr-key="${CSS.escape(rowKey(row))}"]`);
          item?.scrollIntoView({ block: "nearest" });
          (item?.querySelector('[data-sr="decision-note"]') || item?.querySelector("button"))?.focus({ preventScroll: true });
          markRead(row);
        }
      }
    } catch {
      if (current === serial && !state) find('[data-sr-list="pending"]').innerHTML = '<p class="muted" role="status">Requests could not be loaded.</p><button class="btn" type="button" data-sr="retry">Try again</button>';
    }
  }

  root.addEventListener("change", async (e) => {
    if (e.target === control("report-auto")) {
      reportAction("supervisor_requests_auto_reports_set", e.target.checked);
      return;
    }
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

  root.addEventListener("input", (event) => {
    if (event.target.dataset.sr === "decision-note") {
      notes.set(event.target.closest("[data-sr-key]").dataset.srKey, event.target.value);
    }
  });

  root.addEventListener("click", (e) => {
    const button = e.target.closest("button[data-sr]");
    if (!button) return;
    const act = button.dataset.sr;
    switch (act) {
      case "retry": refresh(); break;
      case "report-send": {
        const id = state?.reports?.latest?.id;
        if (id) reportAction("supervisor_request_report_send", id);
        break;
      }
      case "row": {
        const key = button.closest("[data-sr-key]").dataset.srKey;
        const row = rows.find((entry) => rowKey(entry) === key);
        wanted = "";
        if (row) openDetail(row);
        break;
      }
      case "approve": case "decline": {
        const key = button.closest("[data-sr-key]").dataset.srKey;
        const row = rows.find((entry) => rowKey(entry) === key);
        if (row?.direction === "incoming" && row.status === "pending") submitDecision(row, act);
        break;
      }
      case "invite": case "pair": openPairing(act === "invite", refresh); break;
    }
  });

  return {
    refresh,
    show(opts) {
      active = true;
      clearInterval(ageing);
      ageing = setInterval(paint, 60_000);        // (how old the waiting requests are)
      wanted = opts?.request_id && ["incoming", "outgoing"].includes(opts.direction)
        ? `${opts.direction}-${opts.request_id}` : "";
      if (opts?.setup) openPairing(false, refresh);
      if (serial) refresh();
    },
    hide() {
      active = false;
      clearInterval(ageing);
      wanted = "";
      if (drawer) drawer.close();
    },
  };
}

let requests;
export const freshMs = Infinity;
export const events = ["supervisor_requests_changed", "visible"];

export function mount(host) {
  host.innerHTML = requestPanel();
  requests = wireRequests(host);
  wireIconReady(ld.on);
}

export const load = () => requests.refresh();
export const show = (opts) => requests.show(opts);
export const hide = () => requests.hide();
export function patch(delta) {
  if (delta.event !== "visible" || delta.payload?.visible) requests.refresh();
}
