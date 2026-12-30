// Groups tab row helpers: the text of group cards and member rows, and the member records of the group editor.
// Plain functions with no DOM, shared by groups.js and group_members.js and tested in node.
// Exports: membersLine, countText, stateDot, stateText, wayLabel, extrasLabel, isHosted, donePayload, memberOfItem, categorySub,
// memberOfTarget, duplicateOf, memberRows, siteSub, enterSiteOf.
import { isListCategory, wayText } from "../../ways.js";
import * as S from "../../rules/summary.js";
import { siteCount } from "../../suggest.js";

/** "3 members · a, b, c" / "no members" (the gray line of a group card). */
export function membersLine(card) {
  if (!card.count) return "no members";
  const more = card.count - card.names.length;
  return `${card.count} member${card.count === 1 ? "" : "s"} · ${card.names.join(", ")}${more > 0 ? ` and ${more} more` : ""}`;
}

/** "3 members" / "1 member" / "no members": the count beside a group card's member icons. */
export const countText = (card) => (card.count ? `${card.count} member${card.count === 1 ? "" : "s"}` : "no members");

/** The state dot of a group card: red for blocked and pending, green for allowed, amber for unsaved, "" for none. */
export const stateDot = (k) => ({ blocked: "k-block", pending: "k-block", allowed: "k-ok", unsaved: "k-limit" })[k] || "";

/** A group card's state line: "5 of 5 blocked now · until Mon 00:00" (the until part while its own rules block). */
export const stateText = (status) => (status.until_text ? `${status.text} · ${status.until_text}` : status.text);

/** The text of a member's "way" button. */
export function wayLabel(member) {
  if (!member.way) return "Group's way";
  const text = wayText(member.kind, member.way);
  return `Its own way${text ? ": " + text : ""}`;
}

/** The text of the "Extra limits" button: "Extra limits" / "Extra limits · 2". */
export function extrasLabel(member) {
  const n = Object.keys(member.overrides || {}).length;
  return n ? `Extra limits · ${n}` : "Extra limits";
}

const HOSTED = /\.(jar|class|py|pyw|bat|cmd|ps1|vbs|vbe|js|jse|wsf)$/i;
/** True for the exe name of a program file (a Java game, a script). Display only, checked again in Python. */
export const isHosted = (exe) => HOSTED.test(String(exe || ""));

/** The members of the editor -> the arguments of `draft_set_group`: {members: [{id, overrides, way}], pending: [{kind, name,
 *  display, path, overrides, way}]}. Extra rules are sent as FORMS, and Python reads them again. */
export function donePayload(members) {
  const out = [], pending = [];
  for (const m of members.values()) {
    const overrides = {};
    for (const [t, rule] of Object.entries(m.overrides || {})) overrides[t] = S.formFromRule(rule, false, t);
    const way = m.way || null;
    if (m.id != null) out.push({ id: m.id, overrides, way });
    else pending.push({ kind: m.target.kind, name: m.target.name, display: m.target.display, path: m.target.path || null, overrides, way });
  }
  return { members: out, pending };
}

/** The member a search row (a blocklist item) becomes. */
export function memberOfItem(item) {
  return { key: `i:${item.id}`, id: item.id, name: item.name, kind: item.kind, type: item.type, icon: item.icon, sub: item.sub,
    targets: item.targets || [], hosted: !!item.hosted, itemWay: item.item_way || null, way: null, overrides: {}, target: null };
}

/** The gray line of a category of the built-in site list: "category · 55 sites". */
export const categorySub = (c) => `category · ${siteCount(c.count || 0)}`;

/** The member for a new target: {kind: "app"|"site"|"category", name (exe / host / category key), display, path,
 *  count}. A Screen Time category is blocked like an app (`kind` "app"), a category of the built-in site list like a
 *  site. `type` is the kind of target. */
export function memberOfTarget(t) {
  const site = t.kind === "site", category = t.kind === "category", listed = isListCategory({ kind: t.kind, target: t.name });
  return { key: `n:${t.kind}:${t.name}`, id: null, name: t.display || t.name, kind: category ? (listed ? "site" : "app") : t.kind, type: t.kind, icon: { k: t.kind, n: t.name },
    sub: listed ? categorySub(t) : category ? "category · all apps and sites" : `${t.kind} · ${t.name}`, targets: t.hosts && t.hosts.length ? t.hosts : [t.name], hosted: !site && !category && isHosted(t.name), itemWay: null, way: null, overrides: {},
    target: { kind: t.kind, name: t.name, display: t.display || t.name, path: t.path || null } };
}

/** The member already in the group for one of these names (exe / host), or null: a second one is refused. */
export function duplicateOf(members, names) {
  const wanted = (Array.isArray(names) ? names : [names]).map((n) => String(n).toLowerCase());
  for (const m of members.values()) if (m.targets.some((t) => wanted.includes(t))) return m;
  return null;
}

/** The rows of the Members list. No search text: the ticked members, by name. With text: the search results. */
export function memberRows(members, query, found) {
  if (!query) {
    return [...members.values()].sort((a, b) => a.name.localeCompare(b.name)).map((m) => ({ key: `m:${m.key}`, k: "member", m }));
  }
  if (!found) return [];
  const rows = found.items.map((item) => ({ key: `c:i:${item.id}`, k: "item", item }));
  for (const cat of found.categories || []) rows.push({ key: `c:n:category:${cat.key}`, k: "category", cat });    // (a category of the site list leads its sites)
  if (found.site) rows.push({ key: `c:n:site:${found.site.host}`, k: "site", site: found.site });
  for (const site of found.sites || []) rows.push({ key: `c:n:site:${site.host}`, k: "site", site });       // (popular sites of the bundled list: friendly name, all host names)
  for (const app of found.apps) rows.push({ key: `c:n:app:${app.exe}`, k: "app", app });
  return rows;
}

/** The gray line of a suggested site: the address, and the kind of site if the list has it. */
export const siteSub = (site) => (site.category ? `${site.host} · ${site.category}` : site.host);

/** The member that Enter in the search box adds: the typed website address, as a site of the bundled list (friendly
 *  name, all host names) when listed, else the address itself. null for any other text. */
export function enterSiteOf(found, text) {
  if (!found) return null;
  if (found.site) return { kind: "site", name: found.site.host, display: found.site.host };
  const first = found.sites && found.sites[0];
  const typed = text.trim().toLowerCase().replace(/^[a-z]+:\/\//, "").replace(/^www\./, "").split(/[/?#:]/)[0];
  if (first && first.hosts.includes(typed)) return { kind: "site", name: first.host, display: first.name, hosts: first.hosts };
  return null;
}
