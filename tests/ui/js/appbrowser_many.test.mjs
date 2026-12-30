// Node tests for the App browser's multi-pick helpers in js/appbrowser.js.
// Reason: the confirm button's text and the check for the same program are plain logic.
// Exports: none (node:test cases).
import test from "node:test";
import assert from "node:assert/strict";

const { addManyText, tickKey } = await import("../../../src/ui/js/appbrowser.js");

test("the confirm button says how many apps it adds", () => {
  assert.equal(addManyText(0), "Add apps");
  assert.equal(addManyText(1), "Add 1 app");
  assert.equal(addManyText(3), "Add 3 apps");
});

test("one tick per program: its path when it has one, else its exe name, in any case", () => {
  assert.equal(tickKey({ exe: "Notepad.exe", path: "C:\\Windows\\Notepad.exe" }), "c:\\windows\\notepad.exe");
  assert.equal(tickKey({ exe: "Game.EXE", path: null }), "game.exe");
  assert.equal(tickKey({ exe: "a.exe", path: "D:\\A\\a.exe" }) === tickKey({ exe: "a.exe", path: "d:\\a\\A.EXE" }), true);
});
