// R07: how a popup's text is cut into blocks (js/corner.js). The DOM side is tested in tests/ui/test_corner.py.
import test from "node:test";
import assert from "node:assert/strict";
import { bodyBlocks, createCorner, sameCard } from "../../../src/ui/js/corner.js";

test("a plain reminder is one paragraph", () => {
  assert.deepEqual(bodyBlocks("Drink some water."), [{ type: "p", text: "Drink some water." }]);
});

test("a quote under the text is a second paragraph", () => {
  assert.deepEqual(bodyBlocks("Stretch\n\nThe journey of a thousand miles."),
    [{ type: "p", text: "Stretch" }, { type: 'p', text: "The journey of a thousand miles." }]);
});

test("bullet lines become one list, a lead line introduces it", () => {
  const blocks = bodyBlocks("Take 5 min away.\n\nWhile you're up:\n• Rest your eyes\n• Drink water");
  assert.deepEqual(blocks, [
    { type: "p", text: "Take 5 min away." },
    { type: "lead", text: "While you're up:" },
    { type: "ul", items: ["Rest your eyes", "Drink water"] },
  ]);
});

test("a grouped popup is only bullets", () => {
  assert.deepEqual(bodyBlocks("• Water\n• Stretch"), [{ type: "ul", items: ["Water", "Stretch"] }]);
});

test("a long line that ends with a colon is still a paragraph", () => {
  const long = "Remember to do the thing that you promised you would do today at lunch:";
  assert.equal(bodyBlocks(long)[0].type, "p");
});

test("empty and missing text give no blocks", () => {
  assert.deepEqual(bodyBlocks(""), []);
  assert.deepEqual(bodyBlocks(null), []);
});

test("a card is the same card only while its id is", () => {
  assert.ok(sameCard({ id: 3 }, { id: 3 }));
  assert.ok(!sameCard({ id: 3 }, { id: 4 }));
});

test("the hidden WebView reports its measured region without an animation frame", async (t) => {
  globalThis.window = { devicePixelRatio: 1.25 };
  globalThis.getComputedStyle = () => ({ borderTopLeftRadius: "8px" });
  globalThis.requestAnimationFrame = () => 0;
  t.after(() => {
    delete globalThis.window;
    delete globalThis.getComputedStyle;
    delete globalThis.requestAnimationFrame;
  });
  const root = {
    childElementCount: 1,
    children: [{ getBoundingClientRect: () => ({ left: 8, top: 8, right: 352, bottom: 112 }) }],
    getBoundingClientRect: () => ({ height: 120 }),
  };
  const calls = [];
  const corner = createCorner({ document: {}, root, call: (...args) => calls.push(args) });
  corner.sizeSoon();
  await new Promise(setImmediate);
  assert.deepEqual(calls, [["corner_size", 120, 1.25, [[8, 8, 352, 112, 8]], -1]]);
});
