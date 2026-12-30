// Blocking > Groups: the website addresses in a pasted or typed list, read the way Python's hosts.normalize_host reads one.
// Pure functions for site_paste.js, checked in node by tests/ui/js/site_entries.test.mjs.
// Exports: MAX_NEW, splitEntries, hostOf, readSites.

/** Python's webapi/groups.py MAX_PENDING: the new members one save takes. */
export const MAX_NEW = 100;
const HOST = /^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/;

/** The entries of a text: split on new lines, spaces, commas and semicolons, blanks dropped. */
export const splitEntries = (text) => String(text || "").split(/[\s,;]+/).filter(Boolean);

/** "https://www.Reddit.com/r/x" -> "reddit.com", null for an entry that is no website address. */
export function hostOf(entry) {
  const host = String(entry).trim().toLowerCase().replace(/^[a-z]+:\/\//, "").split(/[/?#:]/)[0].replace(/^www\./, "");
  return HOST.test(host) ? host : null;
}

/** The entries of a text without duplicates: {add: hosts to add, have: hosts the group has, bad: entries that are no
 *  address}. `has(host)`: true for a site of the group. */
export function readSites(text, has) {
  const add = [], have = [], bad = [], seen = new Set();
  for (const entry of splitEntries(text)) {
    const host = hostOf(entry), key = host || entry.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    if (!host) bad.push(entry);
    else (has(host) ? have : add).push(host);
  }
  return { add, have, bad };
}
