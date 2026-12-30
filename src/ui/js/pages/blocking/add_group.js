// The Add tab's "Group" field: a menu with the group for new items, or none.
// Reason: adding an app or a site to the list and to a group is 1 step.
// Exports: groupLabel(pick), createGroupField({onChange}).
import { ld } from "../../bridge.js";
import { openMenu } from "../../menu.js";
import { el, toast } from "../../ui.js";

/** The button's text: the picked group's name, or "No group". Plain, tested in node. */
export const groupLabel = (pick) => (pick ? pick.name : "No group");

/** The field: {el, value() -> {id, name} | null, reset()}. The groups are read fresh each time the menu opens. */
export function createGroupField({ onChange } = {}) {
  let pick = null;
  const node = el(`<div class="ad-group"><span class="cap">Group</span><button class="btn" type="button" data-k="ad-group" aria-haspopup="menu">No group</button></div>`);
  const btn = node.querySelector("button");
  const set = (next) => {
    pick = next;
    btn.textContent = groupLabel(pick);
    if (onChange) onChange(pick);
  };
  btn.addEventListener("click", async () => {
    let r;
    try { r = await ld.call("groups_list"); } catch (err) { toast((err && err.message) || "The groups aren't available."); return; }
    const groups = (r.groups || []).map((g) => ({ id: g.id, name: g.name }));
    openMenu(btn, [
      { label: "No group", checked: !pick, onClick: () => set(null) },
      ...groups.map((g) => ({ label: g.name, checked: !!pick && pick.id === g.id, onClick: () => set(g) })),
    ]);
  });
  return { el: node, value: () => pick, reset: () => set(null) };
}
