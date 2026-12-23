import test from "node:test";
import assert from "node:assert/strict";
import { changeLine, createRequestBar, decisionNotes, requestBar } from "../../../src/ui/js/request_bar.js";

const first = { id: "1", peer: "Home <PC>", comment: "For <school>",
  changes: ["Rule changed: YouTube - time limit 30m per day → 45m per day", "Today’s daily limit only"] };

test("the bar shows who asks, every change with both values, the comment and three buttons", () => {
  const html = requestBar([first]);
  assert.match(html, /Home &lt;PC&gt; asks for your approval/);
  assert.match(html, /Change time limit · YouTube · 30m per day → 45m per day/);
  assert.match(html, /Today’s daily limit only/);
  assert.match(html, /For &lt;school&gt;/);
  assert.deepEqual([...html.matchAll(/data-rb="(\w+)"/g)].map((m) => m[1]), ["approve", "decline", "view"]);
  assert.doesNotMatch(html, /1 of/);
});

test("the oldest request is shown with the count, and nothing when none waits", () => {
  const html = requestBar([first, { ...first, id: "2", peer: "Laptop" }, { ...first, id: "3" }]);
  assert.match(html, /1 of 3/);
  assert.doesNotMatch(html, /Laptop/);
  assert.equal(requestBar([]), "");
});

test("a change that is only a sentence stays as it is", () => {
  assert.equal(changeLine("Switch off the challenge"), "Switch off the challenge");
});

/** Just enough of an element for createRequestBar: it finds the buttons in the HTML it was given. */
function fakeRoot() {
  const listeners = [];
  let html = "", found = [];
  return {
    hidden: true, ownerDocument: { activeElement: null, querySelector: () => null }, contains: () => false,
    addEventListener: (_event, fn) => listeners.push(fn),
    get innerHTML() { return html; },
    set innerHTML(value) {
      html = value;
      found = [...value.matchAll(/data-rb="(\w+)"/g)].map((m) => ({ dataset: { rb: m[1] }, disabled: false }));
      found.error = { textContent: "" };
    },
    querySelector: (selector) => (selector === ".rb-error" ? found.error : null),
    querySelectorAll: () => found.filter((button) => button.dataset.rb !== "view"),
    get error() { return found.error.textContent; },
    press(act) {
      const button = found.find((b) => b.dataset.rb === act);
      if (!button.disabled) for (const fn of listeners) fn({ target: { closest: () => button } });
    },
  };
}
const settled = () => new Promise((resolve) => setImmediate(resolve));

function openBar(rows, decide) {
  const root = fakeRoot(), say = { textContent: "" }, decided = [], toasts = [], opened = [], timers = [];
  const bar = createRequestBar(root, say, (opts) => opened.push(opts), {
    toast: (text) => toasts.push(text), setTimeout: (fn) => timers.push(fn),
    call: async (name, ...args) => {
      if (name === "supervisor_requests_waiting") return [...rows];
      decided.push(args);
      return decide(...args);
    },
  });
  return { root, say, bar, decided, toasts, opened, timers };
}

test("a second click never decides the request that just took the place of the first", async () => {
  const rows = [first, { ...first, id: "2", peer: "Laptop" }];
  const b = openBar(rows, () => { rows.shift(); });
  await b.bar.refresh();
  assert.equal(b.root.hidden, false);
  assert.match(b.say.textContent, /^Home <PC> asks for your approval/);
  decisionNotes.set("incoming-1", "Only today");
  b.root.press("approve");
  b.root.press("approve");
  await settled();
  b.root.press("approve");
  await settled();
  assert.deepEqual(b.decided, [["1", "approve", "Only today"]]);
  assert.equal(decisionNotes.has("incoming-1"), false);
  assert.match(b.root.innerHTML, /Laptop/);
  b.timers.forEach((fn) => fn());
  b.root.press("view");
  assert.deepEqual(b.opened, [{ direction: "incoming", request_id: "2" }]);
  b.root.press("decline");
  await settled();
  assert.deepEqual(b.decided[1], ["2", "decline", ""]);
  assert.equal(b.root.hidden, true);
  assert.equal(b.say.textContent, "");
});

test("a refused decision keeps the bar and says why", async () => {
  const b = openBar([first], () => { throw new Error("This supervisor pairing is no longer available."); });
  await b.bar.refresh();
  b.root.press("approve");
  await settled();
  assert.equal(b.root.hidden, false);
  assert.equal(b.root.error, "This supervisor pairing is no longer available.");
  assert.deepEqual(b.toasts, []);
});
