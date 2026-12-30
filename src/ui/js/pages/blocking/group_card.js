// A group card on Blocking > Groups: the group's icon in white on its color, the name, the member count with the first
// members' icons, the state line, one line per rule led by its kind's tile (webapi/card_rows.py: a schedule as its 7-day
// strip, a limit as a meter per period) and the block method of apps and sites.
// Exports: createCard, paintCard, rulesHtml, waysHtml, iconsHtml.
import { iconImg } from "../../appicon.js";
import { chipHtml, paint, setHue } from "../../groupicons.js";
import { countText, membersLine, stateDot, stateText } from "./group_rows.js";
import { el, esc, ic, kic, KIND, setText } from "../../ui.js";
import { weekStripHtml } from "../../weekstrip.js";

const LOUD = new Set(["blocked", "pending"]);          // states shown in the strong text color
const TONE = { ok: "k-ok", warn: "k-limit", bad: "k-block" };
const WAY_ICON = { app: "app", site: "globe" };

const meterHtml = (m) => `<span class="gp-mt">${esc(m.text)}</span>`
  + `<span class="meter ${TONE[m.tone] || ""}"><i style="width:${Math.round(m.frac * 1000) / 10}%"></i></span>`;

/** One rule line: the kind's tile, then the 7-day strip, the meters or the words, then its notes. `now` is the time of
 *  today's marker on a strip. */
export function ruleHtml(r, now = null) {
  const body = r.week ? weekStripHtml(r.week, { now, title: r.title, axis: true })
    : r.meters && r.meters.length ? `<span class="gp-ms">${r.meters.map(meterHtml).join("")}</span>`
      : r.text ? `<span class="gp-rt">${esc(r.text)}</span>` : "";
  const notes = (r.notes || []).map((n) => `<span class="gp-note">${esc(n)}</span>`).join("");
  return `<div class="gp-rule" title="${esc(r.title || "")}">${kic(KIND[r.kind] ? r.kind : "block")}<span class="gp-rb">${body}${notes}</span></div>`;
}

export const rulesHtml = (rows, now = null) => rows.map((r) => ruleHtml(r, now)).join("");

/** The block method lines: "Apps: closed, internet cut" and "Sites: can't load", each after its small icon. */
export const waysHtml = (ways) => ways.map((w) => `<span class="gp-way">${ic(WAY_ICON[w.kind] || "app")}<span>${esc(w.text)}</span></span>`).join("");

/** The first members' icons (a category as the brand tile), then "+N" for the rest. */
export function iconsHtml(card) {
  const icons = card.icons || [];
  const more = card.count - icons.length;
  return icons.map((i) => (i.k === "category" ? `<span class="aic aic-sm k-brand">${ic("layers")}</span>`
    : `<span class="aic aic-sm">${iconImg(i.k, i.n)}</span>`)).join("") + (more > 0 ? `<span class="gp-plus">+${more}</span>` : "");
}

export function createCard() {
  const node = el(`<div class="card card-click group-card gp-card" role="button" tabindex="0">
    <div class="top">${chipHtml({ icon: "folder", color: "orange" }, "gp-ic")}<div class="grow"><h3 class="ellip"><span class="gp-name"></span></h3><span class="gp-mem"><span class="small muted gp-count"></span><span class="aic-stack gp-icons"></span></span></div></div>
    <p class="gp-state"><i class="dot" hidden></i><span></span></p>
    <div class="gp-rules"></div>
    <div class="gp-ways"></div>
    <button class="icon-btn icon-btn-sm gp-more" type="button" data-act="more" aria-label="More options" title="More options" aria-haspopup="menu" aria-expanded="false">${ic("more")}</button></div>`);
  node._r = { ic: node.querySelector(".gp-ic"), h3: node.querySelector("h3"), name: node.querySelector(".gp-name"),
    mem: node.querySelector(".gp-mem"), count: node.querySelector(".gp-count"), icons: node.querySelector(".gp-icons"),
    state: node.querySelector(".gp-state"), stateDot: node.querySelector(".gp-state .dot"), stateText: node.querySelector(".gp-state span"),
    rules: node.querySelector(".gp-rules"), ways: node.querySelector(".gp-ways"), more: node.querySelector(".gp-more") };
  return node;
}

/** Paint card `node` for group `g` (groups_list). `current`: the group is open in the editor. `now`: the page time
 *  (UTC fields are the wall clock, weekstrip.js). Only changes are written, and the rule lines are redrawn every 5
 *  minutes for today's marker. */
export function paintCard(node, g, current, now = new Date()) {
  const r = node._r, k = g.status.k, dot = stateDot(k);
  node.dataset.id = g.id;
  node.classList.toggle("off", k === "disabled");
  paint(r.ic, g);
  setHue(r.ic, g.color);
  setText(r.name, g.name);
  r.h3.title = g.name;
  setText(r.count, countText(g));
  const isig = JSON.stringify([g.icons || [], g.count]);
  if (r.icons._sig !== isig) { r.icons._sig = isig; r.icons.innerHTML = iconsHtml(g); }
  r.mem.title = membersLine(g);
  r.state.classList.toggle("on", LOUD.has(k));
  r.stateDot.className = `dot ${dot}`.trim();
  r.stateDot.hidden = !dot;
  setText(r.stateText, stateText(g.status));
  r.state.title = g.status.title || g.status.text;
  const sig = JSON.stringify([g.rows || [], now.getUTCDay(), Math.floor((now.getUTCHours() * 60 + now.getUTCMinutes()) / 5)]);
  if (node._sig !== sig) { node._sig = sig; r.rules.innerHTML = rulesHtml(g.rows || [], now); }
  const wsig = JSON.stringify(g.ways_rows || []);
  if (r.ways._sig !== wsig) { r.ways._sig = wsig; r.ways.innerHTML = waysHtml(g.ways_rows || []); }
  node.setAttribute("aria-current", String(!!current));
  node.setAttribute("aria-label", `${g.name}, ${stateText(g.status)}`);
}
