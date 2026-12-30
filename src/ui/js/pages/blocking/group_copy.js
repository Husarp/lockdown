// Blocking > Groups: the starting values of a duplicated group, for Duplicate and Duplicate rules only on a card's menu.
// Pure functions, used by groups.js and checked in node by tests/ui/js/group_copy.test.mjs.
// Exports: copyName, copyOfGroup, copiedRules.

/** "<name> copy", else "<name> copy 2", "<name> copy 3" and so on past the taken names (any case), cut to `max` letters
 *  (Python's MAX_NAME). */
export function copyName(name, taken, max = 100) {
  const used = new Set([...taken].map((n) => String(n).replace(/\s+/g, " ").trim().toLowerCase()));
  for (let n = 1; ; n++) {
    const suffix = n === 1 ? " copy" : ` copy ${n}`;
    const out = [...String(name)].slice(0, max - suffix.length).join("").trimEnd() + suffix;
    if (!used.has(out.toLowerCase())) return out;
  }
}

/** A temporary block that already started: its "Keep" applies only in the group it was saved in. */
const started = (rule) => !!rule && rule.rule_type === "temporary" && !!rule.temp_until;

/** The editor's values for a copy of `src` (group_get) on top of `fresh` (group_get of a new group): {g, dropped}.
 *  `taken`: the group names in use. `dropped` is true when a started temporary block is left out. */
export function copyOfGroup(src, fresh, taken, withMembers) {
  const picked = copiedRules(src), rules = picked.rules;
  let dropped = picked.dropped;
  const members = !withMembers ? [] : src.members.map((m) => {
    const own = Object.entries(m.overrides || {}), kept = own.filter(([, r]) => !started(r));
    if (kept.length < own.length) dropped = true;
    return { ...m, overrides: Object.fromEntries(kept) };
  });
  // An automatic hue is derived from the group's id. Picking the shown hue gives the copy the same look under its new id.
  const look = { icon: src.icon, icon_picked: src.icon_picked, color: src.color, color_picked: true };
  return { g: { ...fresh, ...look, name: copyName(src.name, taken), rules, members, ways: { ...src.ways } }, dropped };
}

/** The rules of `src` (group_get) for another group's editor: {rules, dropped}, a started temporary block left out.
 *  Used by Duplicate and by Copy rules from. */
export function copiedRules(src) {
  const rules = src.rules.filter((r) => !started(r));
  return { rules, dropped: rules.length < src.rules.length };
}
