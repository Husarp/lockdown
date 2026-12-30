// Lockdown top bar mode menu: the mode item in the top bar opens a menu with all modes, Start (Stop for the active
// mode), New mode and Manage modes. Start and Stop use the Modes page's Api calls (mode_start / mode_stop) and the
// same challenge (js/challenge.js guarded). Start here runs a mode until it is stopped. The lengths and the lock are
// on the Modes page (js/pages/modes.js).
// Exports: menuItems(d, icon, stopOf, act) (pure: node tests), wireModeMenu(button, {go, refresh}).
import { ld } from "./bridge.js";
import { CANCELLED, guarded, parseNaive } from "./challenge.js";
import { openMenu } from "./menu.js";
import { toast } from "./ui.js";

const SWALLOW_MS = 500;     // how long the click of a pointerdown that closed the open menu is not a new open
let opening = false;
let closedAt = -Infinity;
let swallowUntil = 0;

/** The items for a modes_get answer `d`: all modes with icon and Start, Stop for the active mode except a mode on by
 *  schedule (the Modes page's rule), then New mode and Manage modes. `icon(id)` is a mode's icon, `stopOf(active)`
 *  the Stop of the active mode ({label} or null), `act` = {start(mode), stop(), create(), manage()}. */
export function menuItems(d, icon, stopOf, act) {
  const items = d.modes.map((m) => {
    if (!d.active || d.active.id !== m.id) return { label: m.name, icon: icon(m.id), end: "Start", aria: `Start ${m.name}`, onClick: () => act.start(m) };
    const stop = stopOf(d.active);
    if (!stop) return { label: m.name, icon: icon(m.id), end: "On by its schedule", aria: `${m.name} is on by its schedule`, disabled: true };
    return { label: m.name, icon: icon(m.id), end: stop.label, aria: stop.label.replace(/^Stop/, `Stop ${m.name}`), onClick: act.stop };
  });
  if (items.length) items.push({ sep: true });
  items.push({ label: "New mode", icon: "plus", onClick: act.create }, { label: "Manage modes", icon: "settings", onClick: act.manage });
  return items;
}

/** Wire the top bar's mode button: a click opens the menu, and a second click closes the menu. `go(id, opts)` opens a
 *  page, and `refresh()` requests the status after a start or a stop (for the mode name in the top bar). */
export function wireModeMenu(button, opts) {
  // menu.js closes the open menu on any pointerdown outside it, this one too: the click that follows is not a new open
  button.addEventListener("pointerdown", () => { swallowUntil = performance.now() - closedAt < 50 ? performance.now() + SWALLOW_MS : 0; });
  button.addEventListener("click", () => {
    if (performance.now() < swallowUntil) { swallowUntil = 0; return; }
    openModeMenu(button, opts);
  });
}

async function openModeMenu(button, { go, refresh }) {
  if (opening) return;
  opening = true;
  let d, page;
  try {
    [page, d] = await Promise.all([import("./pages/modes.js"), ld.call("modes_get")]);
  } catch (e) {
    toast(e.message || "The mode could not be changed.");
    return;
  } finally {
    opening = false;
  }
  if (!button.isConnected) return;
  const closed = () => button.setAttribute("aria-expanded", "false");
  const run = async (call) => {
    closed();
    try {
      const res = await guarded(call);
      if (res !== CANCELLED) {                          // (a canceled challenge changes nothing)
        if (res && res.message) toast(res.message);
        refresh();
      }
    } catch (e) {
      toast(e.message || "The mode could not be changed.");
    }
    if (button.isConnected) button.focus({ preventScroll: true });
  };
  const act = {
    start: (m) => run(() => ld.call("mode_start", m.id, null, false)),
    stop: () => run(() => ld.call("mode_stop")),
    create: () => { closed(); go("modes", { editor: "new" }); },
    manage: () => { closed(); go("modes"); },
  };
  const now = parseNaive(d.now);
  button.setAttribute("aria-expanded", "true");
  openMenu(button, menuItems(d, page.modeIcon, (a) => page.nowView(a, now).stop, act), { onClose: () => { closedAt = performance.now(); closed(); } });
}
