import test from "node:test";
import assert from "node:assert/strict";
import { filterRequests, outageText, renderRequest, renderReview, requestDetail, requestPanel, requestSettings } from "../../../src/ui/js/pages/supervisor_requests.js";

const pending = {
  status: "pending", peer: "Home PC <1>", comment: "Finish <tutorial>", host: "YouTube.com",
  changes: ["Add 15 minutes to YouTube", "Today’s daily limit only"],
  received_at: "2026-12-19T17:42:00Z", asked_at: new Date().toISOString(),
};

test("the pending inbox shows every exact change and only the incoming request permits a decision", () => {
  const incoming = requestDetail(pending, true);
  assert.match(incoming, /Add 15 minutes to YouTube/);
  assert.match(incoming, /Today’s daily limit only/);
  assert.match(incoming, /Home PC &lt;1&gt;/);
  assert.match(incoming, /Finish &lt;tutorial&gt;/);
  assert.match(incoming, /src="\/icon\/site\/youtube\.com\.png"/);
  assert.doesNotMatch(incoming, /Expires|hours old/);
  const row = { ...pending, id: "request-1", direction: "incoming", can_reply: true };
  const card = renderReview(row);
  assert.match(card, /Finish &lt;tutorial&gt;/);
  assert.match(card, /data-sr="approve"/);
  assert.match(card, /data-sr="decline"/);
  assert.match(card, /data-sr="decision-note"/);
  assert.doesNotMatch(renderReview({ ...row, can_reply: false }), /data-sr="decision-note"/);
  assert.deepEqual(filterRequests([row], "review"), [row]);
  assert.deepEqual(filterRequests([row], "pending"), []);
  assert.doesNotMatch(requestDetail(pending, false), /data-sr="(?:approve|decline|resend)"/);
});

test("a request older than 3 hours says so, and the person who asked can send it again", () => {
  const old = { ...pending, id: "request-1", asked_at: new Date(Date.now() - 3 * 3600_000 - 1000).toISOString() };
  const badge = /class="old-badge">3 hours old</;
  assert.match(renderReview({ ...old, direction: "incoming" }), badge);
  assert.match(renderRequest({ ...old, direction: "outgoing" }), badge);
  assert.match(requestDetail(old, false), badge);
  assert.match(requestDetail(old, false), /data-sr="resend"/);
  assert.doesNotMatch(requestDetail(old, true), /data-sr="resend"/);
  assert.doesNotMatch(renderRequest({ ...old, direction: "outgoing", status: "approved" }), badge);
  assert.match(renderRequest({ ...old, direction: "outgoing", status: "replaced" }), /Sent again/);
});

test("the reply note stays in the detail view rather than expanding history", () => {
  const row = { ...pending, id: "request-1", direction: "outgoing", status: "declined",
    decision_note: "Try again <tomorrow>" };
  assert.doesNotMatch(renderRequest(row), /Try again|textarea|data-sr="decline"/);
  assert.match(requestDetail(row, false), /Reply note[\s\S]*Try again &lt;tomorrow&gt;/);
});

test("late approval moves to history with the exact reason and may be sent again", () => {
  const late = { ...pending, status: "late", reason: "The daily limit reset.",
    decided_at: "2026-12-19T19:41:00Z", decision_received_at: "2026-12-19T19:43:00Z" };
  assert.deepEqual(filterRequests([pending, late], "pending"), [pending]);
  assert.deepEqual(filterRequests([pending, late], "history"), [late]);
  const outgoing = requestDetail(late, false);
  assert.match(outgoing, /Approved too late/);
  assert.match(outgoing, /The daily limit reset\./);
  assert.match(outgoing, /Decided.*2026-12-19T19:41:00.000Z/);
  assert.match(outgoing, /Decision received.*2026-12-19T19:43:00.000Z/);
  assert.match(outgoing, /data-sr="resend"/);
  assert.doesNotMatch(requestDetail(late, true), /data-sr="(?:approve|decline|resend)"/);
});

test("the Requests page has setup for both peers and separate popup controls", () => {
  assert.match(requestPanel(), /Create invitation/);
  assert.match(requestPanel(), /Use an invitation/);
  assert.match(requestPanel(), /Online supervisor setup[\s\S]*Pending requests[\s\S]*Request history/);
  assert.doesNotMatch(requestPanel(), /aria-label="Request (?:direction|status)"/);
  assert.match(requestSettings(), /data-sr="popup-requests"/);
  assert.match(requestSettings(), /data-sr="popup-results"/);
});

test("the Requests page has a status and separate manual and automatic report controls", () => {
  const panel = requestPanel();
  assert.match(panel, /data-sr-error[^>]*role="status"/);
  assert.match(panel, /data-sr="report-send">Send error report/);
  assert.match(panel, /data-sr="report-auto"/);
});

test("an outage says since when, and nothing is said once the server answers", () => {
  const now = new Date("2026-12-23T15:00:00");
  const lost = { message: "Lockdown could not reach the approval server.", since: "2026-12-23T14:05:00", refused: false };
  assert.match(outageText(lost, now), /could not reach the approval server\. No connection since .*05.*\. Lockdown keeps trying\./);
  assert.match(outageText({ ...lost, since: "2026-12-22T14:05:00" }, now), /22/);
  assert.doesNotMatch(outageText({ ...lost, refused: true }, now), /No connection/);
  assert.equal(outageText(null), "");
});

test("unread rows identify the individual update and rule details show both exact values", () => {
  const row = { ...pending, id: "request-1", direction: "outgoing", app: "game.exe", host: undefined, unread: true,
    changes: ["Rule changed: My game - time limit 30m per day → 45m per day"] };
  assert.match(renderRequest(row), /data-unread[\s\S]*Change time limit[\s\S]*New[\s\S]*My game/);
  assert.match(renderRequest(row), /src="\/icon\/app\/game\.exe\.png"/);
  assert.match(renderRequest(row), /aria-haspopup="dialog"/);
  assert.doesNotMatch(renderRequest({ ...row, unread: false }), /data-unread|>New</);
  assert.match(requestDetail(row, false), /Current<\/small>30m per day[\s\S]*Requested<\/small>45m per day/);
});

test("a legacy toast can select the inbox while Requests is loading", async () => {
  const { createRouter } = await import("../../../src/ui/js/router.js");
  let finishImport;
  const showOptions = [];
  const loading = new Promise((resolve) => { finishImport = resolve; });
  const view = { append() {}, scrollTop: 0 };
  const doc = {
    createElement() { return { dataset: {}, style: {} }; },
    getElementById(id) { return id === "view" ? view : null; },
    querySelectorAll() { return []; },
  };
  const router = createRouter({ document: doc, pages: { requests: () => loading } });
  router.go("requests");
  router.go("notifications", { tab: "requests", direction: "incoming" });
  finishImport({ mount() {}, load() {}, show: (opts) => showOptions.push(opts) });
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(showOptions, [{ direction: "incoming" }]);
});
