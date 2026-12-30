// Blocking > Groups: the menu of a group card, opened by its More button, a right-click, the Menu key or Shift+F10.
// Removing a group takes 2 clicks, Remove group and then Confirm remove, as in the editor.
// Exports: openCardMenu.
import { openMenu } from "../../menu.js";

/** The card's menu at `at`: its More button `btn` or the pointer of a right-click. Pressing Esc puts the focus back on `from`.
 *  `actions`: {edit, duplicate, duplicateRules, blockNow, remove}, each called with no arguments. */
export function openCardMenu(btn, from, at, actions) {
  show(btn, from, at, [
    { label: "Edit", icon: "pencil", onClick: actions.edit },
    { label: "Duplicate", icon: "copy", onClick: actions.duplicate },
    { label: "Duplicate rules only", icon: "copy", onClick: actions.duplicateRules },
    { label: "Block now", icon: "ban", onClick: actions.blockNow },
    { label: "Remove group", icon: "trash", danger: true, onClick: () => show(btn, from, at,
      [{ label: "Confirm remove", icon: "trash", danger: true, onClick: actions.remove }]) },
  ]);
}

/** One menu, with the More button's aria-expanded set while it is open. */
function show(btn, from, at, items) {
  const close = () => btn.setAttribute("aria-expanded", "false");
  from.focus({ preventScroll: true });
  openMenu(at, items.map((it) => ({ ...it, onClick: () => { close(); it.onClick(); } })), { onClose: close });
  btn.setAttribute("aria-expanded", "true");
}
