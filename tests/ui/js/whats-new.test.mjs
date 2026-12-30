import assert from "node:assert/strict";
import test from "node:test";
import { ld } from "../../../src/ui/js/bridge.js";

for (const action of ["open", "dismiss", "timeout", "newer offer", "close window"]) {
  test(`the What's new notice clears on ${action}`, async (t) => {
    const { initUpdate } = await import(`../../../src/ui/js/update.js?${action}`);
    const events = new Map(), shown = new Map(), pages = [];
    let visible = false, claims = 0;
    t.mock.method(ld, "on", (event, fn) => events.set(event, fn));
    t.mock.method(ld, "isVisible", () => visible);
    t.mock.method(ld, "call", async (name) => {
      if (name === "update_state") return { current: "1.0.0", found: null, download: {} };
      if (name === "whats_new_claim") { claims++; return "1.0.0"; }
    });
    t.mock.timers.enable({ apis: ["setTimeout"] });
    initUpdate({
      banners: { show: (id, banner) => shown.set(id, banner), hide: (id) => shown.delete(id) },
      go: (id) => pages.push(id),
    });
    await new Promise(setImmediate);
    assert.equal(claims, 0);

    visible = true;
    events.get("visible")({ visible });
    await new Promise(setImmediate);
    const notice = shown.get("whats-new");
    assert.equal(notice.actions[0].label, "Release notes for 1.0.0");
    assert.equal(notice.actions[0].icon, "chev-r");
    if (action === "open") {
      notice.actions[0].onClick();
      assert.deepEqual(pages, ["whatsnew"]);
    } else if (action === "dismiss") {
      notice.onClose();
    } else if (action === "timeout") {
      t.mock.timers.tick(14_999);
      assert.ok(shown.has("whats-new"));
      t.mock.timers.tick(1);
    } else if (action === "newer offer") {
      events.get("update")({ found: { version: "1.1.0" } });
      assert.ok(shown.has("update"));
    } else {
      visible = false;
      events.get("visible")({ visible });
      visible = true;
      events.get("visible")({ visible });
      await new Promise(setImmediate);
      assert.equal(claims, 1);
    }
    assert.equal(shown.has("whats-new"), false);
  });
}
