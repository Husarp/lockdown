// Blocking > Overview rows: one row of the virtual list for a group (its arrow, its tile, the member count with the
// first members' icons, its rule lines and one status for all of it), a member (a status only when it differs from
// its group's), a loose item, the Disabled heading and a disabled row. Each row starts with its pick box (./batch.js
// paints it). overview.js sorts, filters and wires clicks.
// Exports: createRow, renderRow, chipsHtml, statusParts, commonStatus, paintStatus.
import { iconKey, iconUrl } from "../../appicon.js";
import { paint, setHue } from "../../groupicons.js";
import { el, esc, ic, setText } from "../../ui.js";

const RULE_KIND = { permanent: ["k-block", "ban"], scheduled: ["k-sched", "clock"], temporary: ["k-temp", "hourglass"],
  time_limit: ["k-limit", "timer"], switch_limit: ["k-limit", "touch"], allowance: ["k-mode", "clock"], group: ["k-grey", "layers"] };
const DAYS = /\b(Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day\b/g;            // "Monday to Friday" -> "Mon to Fri" (full names in the tooltip)
const SAID = /^(?:Blocked|Temporary): /;                                   // words the kind's tile already shows
const NAMED = /^(Allowed only|Limit|Openings|Switches)( \((?:group|own)\))?: /;   // in front of the words, in semibold
const STATUS_DOT = { blocked: "k-block", pending: "k-block", allowed: "k-ok", allowance: "k-mode", paused: "k-limit",
  unlocked: "k-emerg", unsaved: "k-limit" };
const MEMBER_ICONS = 5;

/** The words of a rule: short day names, no label for a kind the tile shows, other labels in semibold. "Limit
 *  (group)" is "Limit" on a group's own row. */
function ruleWords(text, groupRow) {
  const t = text.replace(/^\u2192 /, "").replace(DAYS, (day) => day.slice(0, 3)).replace(SAID, "");
  const m = NAMED.exec(t);
  if (!m) return esc(t);
  const tag = groupRow && m[2] === " (group)" ? "" : m[2] || "";
  return `<b>${esc(m[1] + tag)}</b> ${esc(t.slice(m[0].length))}`;
}

/** The rule lines as a string, set only after a change of the chips: a small tile for the kind, the rule in words and
 *  the full rule as the tooltip. An allowance is in the secondary color on the line of its hours or limit. A red dot
 *  marks a rule that is blocking now. `groupRow`: the chips of a group's own row. */
export function chipsHtml(chips, { groupRow = false } = {}) {
  const rows = [];
  for (const chip of chips) {
    const previous = rows.at(-1);
    if (chip.r === "allowance" && (previous?.r === "scheduled" || previous?.r === "time_limit") && !previous.extra) {
      previous.extra = chip.t.replace(/^\+\s+/, "+").replace(" allowed during blocked hours", " during blocked hours");
    } else {
      const t = chip.r === "time_limit" ? chip.t.replace(
        / \+ ([\dhm ]+) extra today(?: \(([^)]+)\))?/,
        (_, extra, period = "today") => ` ${period} (+${extra})`,
      ) : chip.t;
      rows.push({ ...chip, t });
    }
  }
  return rows.map((c) => {
    const [kind, icon] = RULE_KIND[c.r] || ["k-grey", "clock"];
    const dot = c.state === "blocked" ? '<i class="dot k-block"></i>' : "";
    const extra = c.extra ? ` <span class="bo-x">(${esc(c.extra)})</span>` : "";
    const title = c.extra ? `${c.t} (${c.extra})` : c.t;
    return `<span class="bchip" title="${esc(title)}"><span class="kic ${kind}">${ic(icon)}</span>${dot}<span class="bo-w">${ruleWords(c.t, groupRow)}${extra}</span></span>`;
  }).join("");
}

/** A status's words as [main, under]: "Blocked (until 18:00)" -> ["Blocked", "until 18:00"], "Unlocked \u00b7 12m left" ->
 *  ["Unlocked", "12m left"], "Allowed now" -> ["Allowed now", ""]. */
export function statusParts(text) {
  const until = /^(.*?) \((until [^)]*)\)$/.exec(text || "");
  if (until) return [until[1], until[2]];
  const left = /^(.*?) \u00b7 (.+)$/.exec(text || "");
  return left ? [left[1], left[2]] : [text || "", ""];
}

/** The status words most members of a group share ("" for none): a member with these shows no status of its own. */
export function commonStatus(members) {
  const seen = new Map();
  let best = "", most = 0;
  for (const m of members) {
    const n = (seen.get(m.status.text) || 0) + 1;
    seen.set(m.status.text, n);
    if (n > most) { best = m.status.text; most = n; }
  }
  return best;
}

/** "until Mon 00:00" when all blocked members of group `g` have the same end time, else "". */
function groupUntil(g) {
  const untils = new Set(g.members.filter((m) => m.status.k === "blocked").map((m) => statusParts(m.status.text)[1]));
  return untils.size === 1 ? [...untils][0] : "";
}

// The queue below sets the src of member icons (data-src until then). data-icon is for the icon_ready swap.
const memberIcon = (icon) => (!icon || icon.k === "category" ? `<span class="aic aic-sm k-brand">${ic("layers")}</span>`
  : `<span class="aic aic-sm"><img data-icon="${esc(iconKey(icon.k, icon.n))}" data-src="${esc(iconUrl(icon.k, icon.n))}" alt="" loading="lazy" decoding="async" draggable="false"></span>`);

/** Load the member icons of 1 row per frame. Missing icons are SVG letter tiles, and many new SVG images in 1 frame
 *  stall the scroll (up to MEMBER_ICONS per group row). */
const iconQueue = new Set();
let iconPump = 0;

function pumpIcons() {
  iconPump = 0;
  let started = 0;
  for (const img of iconQueue) {
    if (started === MEMBER_ICONS) break;
    iconQueue.delete(img);
    if (!img.isConnected || img.getAttribute("src") || img.closest(".vl-row")?.hidden) continue;   // (repainted, set by icon_ready, or scrolled away)
    img.src = img.dataset.src;
    started++;
  }
  if (iconQueue.size) iconPump = requestAnimationFrame(pumpIcons);
}

function queueIcons(box) {
  for (const img of box.querySelectorAll("img[data-src]:not([src])")) iconQueue.add(img);
  if (iconQueue.size && !iconPump) iconPump = requestAnimationFrame(pumpIcons);
}

/** "5 members" with the first members' icons and "+N" for the rest. */
function membersHtml(g) {
  const shown = g.members.slice(0, MEMBER_ICONS), more = g.count - shown.length;
  const words = esc(g.count ? `${g.count} member${g.count === 1 ? "" : "s"}` : "no members");
  return `${words}${shown.length ? `<span class="aic-stack">${shown.map((m) => memberIcon(m.icon)).join("")}</span>` : ""}${more > 0 ? `<span class="bo-plus">+${more}</span>` : ""}`;
}

const ROW_HTML = `<span class="bo-pick" role="checkbox" aria-checked="false" aria-label="Select">${ic("check")}</span>
  <button class="bo-tog" type="button" data-act="toggle" tabindex="-1" aria-hidden="true">${ic("chev-r")}</button>
  <span class="bo-ic"><span class="aic"><img alt="" loading="lazy" decoding="async" draggable="false">${ic("layers", "bo-tile")}</span></span>
  <div class="name"><b></b><span></span></div>
  <div class="bo-chips"></div>
  <div class="bo-st"><span class="bo-stm"><i class="dot"></i><span></span></span><span class="bo-sts"></span></div>
  <div class="acts bo-acts"><button class="icon-btn icon-btn-sm" type="button" data-act="more" aria-label="More options" title="More options" aria-haspopup="menu" aria-expanded="false">${ic("more")}</button></div>`;

export function createRow() {
  const node = el(`<div class="row bo-row bo-grid">${ROW_HTML}</div>`);
  node._refs = { pick: node.querySelector(".bo-pick"), ic: node.querySelector(".bo-ic"), tile: node.querySelector(".bo-ic .aic"), img: node.querySelector("img"),
    use: node.querySelector(".bo-tile use"), b: node.querySelector(".name b"), sub: node.querySelector(".name > span"),
    chips: node.querySelector(".bo-chips"), st: node.querySelector(".bo-st"), stDot: node.querySelector(".bo-stm .dot"),
    stText: node.querySelector(".bo-stm span"), stSub: node.querySelector(".bo-sts") };
  return node;
}

function setIcon(r, e, group) {
  r.tile.classList.toggle("k-brand", !group);
  setHue(r.tile, group ? e.color : null);
  if (group) { r.ic.classList.add("tile", "bo-grp"); paint(r.ic, e); return; }       // (the group's own icon in white on its color)
  r.ic.classList.remove("bo-grp");
  const icon = e.icon;
  if (!icon || icon.k === "category") { r.ic.classList.add("tile"); r.use.setAttribute("href", "#i-folder"); return; }
  r.ic.classList.remove("tile");
  const key = iconKey(icon.k, icon.n);
  if (r.img.dataset.icon !== key) { r.img.dataset.icon = key; r.img.src = iconUrl(icon.k, icon.n); }
}

function setSub(r, text, html = null) {
  const sig = html == null ? `t:${text}` : `h:${html}`;
  if (r.sub._sig === sig) return;
  r.sub._sig = sig;
  if (html == null) r.sub.textContent = text; else r.sub.innerHTML = html;
}

function setChips(node, chips, groupRow = false) {
  const sig = `${groupRow}|${JSON.stringify(chips)}`;
  if (node._chipSig !== sig) { node._chipSig = sig; node._refs.chips.innerHTML = chipsHtml(chips, { groupRow }); }
}

/** The status column: the state's dot and its words, until when (or what is left) under them. `text` null: empty. */
export function paintStatus(r, status, text, under = null) {
  const [main, below] = statusParts(text);
  const cls = `dot ${(status && STATUS_DOT[status.k]) || ""}`.trim();
  if (r.stDot.className !== cls) r.stDot.className = cls;
  r.stDot.hidden = !main;
  setText(r.stText, main);
  setText(r.stSub, under ?? below);
  r.st.title = text || "";
}

/** Paint `node` for `row`. `statusNow(status)`: the words of a status at this moment (countdowns tick). */
export function renderRow(node, row, statusNow) {
  const r = node._refs, e = row.e;
  node._row = row;
  node.dataset.t = row.k;
  if (["member", "ghead", "dhead"].includes(row.k)) node.tabIndex = 0; else node.removeAttribute("tabindex");
  if (row.k === "ghead" || row.k === "dhead") node.setAttribute("aria-expanded", String(!!row.open)); else node.removeAttribute("aria-expanded");
  if (row.k === "dhead") {
    setChips(node, []);
    setText(r.b, `Disabled (${row.n})`);
    setSub(r, "Blockers are saved, and nothing is enforced. Edit an item to turn blocking back on.");
    paintStatus(r, null, null);
    return;
  }
  setIcon(r, e, row.k === "ghead" || (row.k === "drow" && e.t === "group"));
  if (row.k === "drow") {
    setChips(node, []);
    setText(r.b, e.t === "group" ? `${e.name} (group)` : e.name);
    setSub(r, "");
    paintStatus(r, null, null);
    return;
  }
  setText(r.b, e.name);
  if (row.k === "ghead") { setSub(r, "", membersHtml(e)); queueIcons(r.sub); }
  else setSub(r, row.k === "member" ? e.note || "" : e.sub);
  setChips(node, e.chips, row.k === "ghead");
  if (row.k === "member" && row.same) paintStatus(r, null, null);
  else paintStatus(r, e.status, statusNow(e.status), row.k === "ghead" ? groupUntil(e) : null);
}
