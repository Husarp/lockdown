// Groups tab styles: the CSS of the card grid, the group editor and the Members box, added at the top of the tab by
// groups.js mount().
// Exports: STYLE.
import { STRIP_STYLE } from "../../weekstrip.js";

export const STYLE = `<style>${STRIP_STYLE}
.gp { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--sp-4); align-items: start; padding-bottom: var(--sp-4); }
.gp.open { grid-template-columns: minmax(calc(230px * var(--s)), calc(290px * var(--s))) minmax(0, 1fr); }
.gp-intro { grid-column: 1 / -1; margin: 0; }
@media (max-width: 900px) { .gp.open { grid-template-columns: minmax(0, 1fr); } }
.gp-list { display: grid; grid-template-columns: repeat(auto-fill, minmax(calc(350px * var(--s)), 1fr)); gap: var(--sp-3); min-width: 0; }
.gp.open .gp-list { grid-template-columns: minmax(0, 1fr); align-content: start; }
.gp-cards { display: contents; }
.gp-none { grid-column: 1 / -1; padding: var(--sp-3) 0; }
.gp-card { position: relative; grid-template-columns: minmax(0, 1fr); align-content: start; gap: var(--sp-3); }
.gp-card[aria-current="true"] { border-color: var(--brand); box-shadow: inset 0 0 0 1px var(--brand); }
.gp-card h3 { font-size: var(--fs-md, 1em); margin: 0; }
.gp-card .top { min-width: 0; padding-right: calc(var(--control-h-sm) + var(--sp-2)); }   /* room for the More button */
.gp-card .top .grow { flex: 1 1 auto; min-width: 0; display: grid; gap: calc(3px * var(--s)); }
.gp-mem { display: flex; align-items: center; gap: var(--sp-2); min-width: 0; }
.gp-icons { flex: none; align-items: center; gap: calc(3px * var(--s)); }
.gp-icons .aic + .aic { margin-left: 0; }        /* side by side (the layout check fails for overlapping boxes) */
.gp-plus { margin-left: var(--sp-1); color: var(--text-2); font-size: var(--fs-cap); font-weight: var(--fw-semibold); }
.gp-more { position: absolute; top: calc(var(--sp-4) + (40px * var(--s) - var(--control-h-sm)) / 2); right: var(--sp-4); }
.gp-ic, .gp-look { width: calc(40px * var(--s)); height: calc(40px * var(--s)); border-radius: var(--r-md); }
.gp-ic .ic, .gp-look .ic { width: calc(22px * var(--s)); height: calc(22px * var(--s)); stroke-width: 2; }
.gp-look { border: 0; padding: 0; cursor: pointer; font: inherit; }
.gp-look:hover { box-shadow: 0 0 0 2px var(--line-strong); }
.gp-state { display: flex; align-items: center; gap: var(--sp-2); margin: 0; min-width: 0; font-size: var(--fs-sm); color: var(--text-2); }
.gp-state span { min-width: 0; }
.gp-state.on { color: var(--text); font-weight: var(--fw-semibold); }
.gp-state .dot[hidden] { display: none; }
.gp-rules { display: grid; gap: var(--sp-3); min-width: 0; }
.gp-rules:empty, .gp-ways:empty { display: none; }
.gp-rule { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: var(--sp-3); align-items: start; min-width: 0; font-size: var(--fs-sm); }
.gp-rule > .kic { width: calc(22px * var(--s)); height: calc(22px * var(--s)); border-radius: calc(6px * var(--s)); }
.gp-rule > .kic .ic { width: calc(13px * var(--s)); height: calc(13px * var(--s)); stroke-width: 2.2; }
.gp-rb { display: grid; gap: calc(5px * var(--s)); min-width: 0; min-height: calc(22px * var(--s)); align-content: center; }
.gp-rt { color: var(--text); }
.gp-note { color: var(--text-2); }
.gp-ms { display: grid; grid-template-columns: minmax(0, 1fr) calc(96px * var(--s)); gap: calc(6px * var(--s)) var(--sp-3); align-items: center; }
.gp-mt { color: var(--text); min-width: 0; }
.gp-rule .ws { padding-block: calc(2px * var(--s)); }
.gp-rule .ws-t { height: calc(6px * var(--s)); }
.gp-ways { display: grid; gap: calc(4px * var(--s)); min-width: 0; font-size: var(--fs-sm); color: var(--text-2); }
.gp-way { display: flex; align-items: center; gap: var(--sp-2); min-width: 0; }
.gp-way .ic { flex: none; width: calc(15px * var(--s)); height: calc(15px * var(--s)); }
.gp-card.off .gp-rules, .gp-card.off .gp-ways { opacity: .55; }
.gp.open .gp-card { gap: var(--sp-2); }
.gp.open .gp-card .gp-rules, .gp.open .gp-card .gp-ways, .gp.open .gp-icons { display: none; }
.gp-new { border-style: dashed; background: transparent; color: var(--text-2); justify-items: center; place-content: center; min-height: calc(64px * var(--s)); text-align: center; }
.gp:not(.open) .gp-new { min-height: calc(120px * var(--s)); }
.gp-right { display: none; min-width: 0; gap: var(--sp-4); align-content: start; }
.gp.open .gp-right { display: grid; }
.ge { display: grid; gap: var(--sp-4); min-width: 0; }
.ge[hidden] { display: none; }
.ge-top .card-h { flex-wrap: wrap; row-gap: var(--sp-2); }
.ge-top .card-h h2 { margin: 0; flex: 1 1 auto; min-width: 0; }
.ge-name { display: flex; align-items: center; gap: var(--sp-3); flex-wrap: wrap; }
.ge-name .input { flex: 1; min-width: calc(180px * var(--s)); max-width: calc(420px * var(--s)); }
.ge-wcols { display: grid; grid-template-columns: repeat(auto-fit, minmax(calc(220px * var(--s)), 1fr)); gap: var(--sp-4); }
.ge-wcols h4 { margin: 0 0 var(--sp-1); font-size: var(--fs-sm); font-weight: var(--fw-semibold); }
.ge-wnote { margin: var(--sp-2) 0 0; }
.ge-mlist { border-top: 1px solid var(--line); margin-top: var(--sp-3); position: relative; }
.ge-mlist .vlist { border-top: 0; }
.ge-mrow { padding: 0 var(--sp-3); }
.ge-ic .ge-tile { display: none; width: 62%; height: 62%; stroke-width: 2; }
.ge-ic.tile { background: var(--k-bg); color: var(--k-on); }
.ge-ic.tile img { display: none; }
.ge-ic.tile .ge-tile { display: block; }
.ge-end { display: flex; align-items: center; justify-content: flex-end; gap: var(--sp-2); min-width: 0; }
.ge-sub { max-width: calc(260px * var(--s)); }
.ge-none { padding: var(--sp-4); }
.ge-err { margin: 0; }
.ge-nameerr { flex-basis: 100%; margin: 0; }
</style>`;
