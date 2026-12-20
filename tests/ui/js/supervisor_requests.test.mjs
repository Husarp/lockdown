import test from "node:test";
import assert from "node:assert/strict";
import { filterRequests, requestDetail, requestPanel, requestSettings } from "../../../src/ui/js/pages/supervisor_requests.js";

const pending = {
  status: "pending", peer: "Home PC <1>", comment: "Finish <tutorial>", host: "YouTube.com",
  changes: ["Add 15 minutes to YouTube", "Today’s daily limit only"],
  received_at: "2026-12-19T17:42:00Z", expires_at: "2026-12-19T19:42:00Z",
};

test("the pending inbox shows every exact change and only the incoming request permits a decision", () => {
  const incoming = requestDetail(pending, true);
  assert.match(incoming, /Add 15 minutes to YouTube/);
  assert.match(incoming, /Today’s daily limit only/);
  assert.match(incoming, /Home PC &lt;1&gt;/);
  assert.match(incoming, /Finish &lt;tutorial&gt;/);
  assert.match(incoming, /src="\/icon\/site\/youtube\.com\.png"/);
  assert.match(incoming, /datetime="2026-12-19T19:42:00.000Z"/);
  assert.match(incoming, /data-sr="approve"/);
  assert.match(incoming, /data-sr="decline"/);
  assert.doesNotMatch(requestDetail(pending, false), /data-sr="(?:approve|decline|resend)"/);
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

test("the Requests tab has setup for both peers and separate popup controls", () => {
  assert.match(requestPanel(), /Create invitation/);
  assert.match(requestPanel(), /Use an invitation/);
  assert.match(requestPanel(), /Online supervisor setup[\s\S]*Pending requests[\s\S]*Request history/);
  assert.doesNotMatch(requestPanel(), /aria-label="Request (?:direction|status)"/);
  assert.match(requestSettings(), /data-sr="popup-requests"/);
  assert.match(requestSettings(), /data-sr="popup-results"/);
});

test("a request toast can select the inbox while Notifications is loading", async () => {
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
  const router = createRouter({ document: doc, pages: { notifications: () => loading } });
  router.go("notifications");
  router.go("notifications", { tab: "requests", direction: "incoming" });
  finishImport({ mount() {}, load() {}, show: (opts) => showOptions.push(opts) });
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(showOptions, [{ tab: "requests", direction: "incoming" }]);
});
