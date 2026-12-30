// Enter in a group's member search: adds the typed website address (enterSiteOf), or the top search row like a tick,
// then clears the box.
// Reason: members can be added with the keyboard alone.
// Exports: topMatch(rows), targetOfRow(row), enterChoice(site, rows), onEnter(env).

/** The first search row (a blocklist item, a category, a site or an app), or null. Rows of ticked members are
 *  skipped. */
export function topMatch(rows) {
  return rows.find((row) => row.k === "item" || row.k === "category" || row.k === "site" || row.k === "app") || null;
}

/** A category, site or app search row as a target for memberOfTarget, the same as from a tick. null for a blocklist
 *  item. */
export function targetOfRow(row) {
  if (row.k === "category") return { kind: "category", name: row.cat.key, display: row.cat.name, count: row.cat.count };
  if (row.k === "site") return { kind: "site", name: row.site.host, display: row.site.name || row.site.host, hosts: row.site.hosts };
  if (row.k === "app") return { kind: "app", name: row.app.exe, display: row.app.name, path: row.app.path };
  return null;
}

/** The Enter choice: {site} for a typed website address, else {row} for the top search row, null with no match. */
export function enterChoice(site, rows) {
  if (site) return { site };
  const row = topMatch(rows);
  return row ? { row } : null;
}

/** Enter, with the page's state reached through `env`: {text(), current(), refresh(), site(), rows(), addSite(site),
 *  addRow(row), clear()}. Results older than the typed text are searched again first. True when something was added. */
export async function onEnter(env) {
  if (!env.text()) return false;
  if (!env.current()) await env.refresh();
  const choice = enterChoice(env.site(), env.rows());
  if (!choice) return false;
  const added = choice.site ? env.addSite(choice.site) : env.addRow(choice.row);
  if (added) env.clear();
  return added;
}
