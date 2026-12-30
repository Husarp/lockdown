// Groups tab styles: the CSS of the card list, the group editor and the Members box, added at the top of the tab by
// groups.js mount().
// Exports: STYLE.
export const STYLE = `<style>
.gp { display: grid; grid-template-columns: minmax(calc(250px * var(--s)), 1fr) minmax(0, 3fr); gap: var(--sp-4); align-items: start; padding-bottom: var(--sp-4); }
.gp-intro { grid-column: 1 / -1; margin: 0; }
@media (max-width: 900px) { .gp { grid-template-columns: minmax(0, 1fr); } }
.gp-list { display: grid; gap: var(--sp-3); align-content: start; min-width: 0; }
.gp-card { gap: var(--sp-2); position: relative; grid-template-columns: minmax(0, 1fr); }
.gp-card[aria-current="true"] { border-color: var(--brand); box-shadow: inset 0 0 0 1px var(--brand); }
.gp-card h3 { font-size: var(--fs-md, 1em); }
.gp-card .top { min-width: 0; flex-wrap: wrap; row-gap: var(--sp-2); }
.gp-card .top .grow { flex: 1 1 calc(110px * var(--s)); }
.gp-card .top .grow > * { display: block; }
.gp-card .top .chip { max-width: 100%; flex: none; min-width: 0; }
.gp-card .top .chip span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
.gp-card .top { padding-right: calc(var(--control-h-sm) + var(--sp-2)); }   /* room for the More button */
.gp-more { position: absolute; top: calc(var(--sp-4) + (40px * var(--s) - var(--control-h-sm)) / 2); right: var(--sp-4); }
.gp-ic, .gp-look { width: calc(40px * var(--s)); height: calc(40px * var(--s)); border-radius: var(--r-md); }
.gp-ic .ic, .gp-look .ic { width: calc(22px * var(--s)); height: calc(22px * var(--s)); stroke-width: 2; }
.gp-look { border: 0; padding: 0; cursor: pointer; font: inherit; }
.gp-look:hover { box-shadow: 0 0 0 2px var(--line-strong); }
.gp-ways { overflow-wrap: anywhere; }
.gp-chips { display: flex; flex-wrap: wrap; gap: 3px var(--sp-1); min-width: 0; }
.gp-chips:empty { display: none; }
.bchip { display: inline-flex; align-items: center; gap: 4px; height: calc(20px * var(--s)); max-width: 100%; padding: 0 var(--sp-2); border-radius: var(--r-pill);
  background: var(--k-soft); color: var(--text); font-size: var(--fs-sm); line-height: 1; white-space: nowrap; }
.bchip .ic { color: var(--text); width: calc(12px * var(--s)); height: calc(12px * var(--s)); }
.bchip span { overflow: hidden; text-overflow: ellipsis; min-width: 0; }
.gp-chips .bchip { height: auto; min-height: calc(20px * var(--s)); align-items: flex-start; padding: calc(3px * var(--s)) var(--sp-2); border-radius: var(--r-md); white-space: normal; line-height: 1.25; }
.gp-chips .bchip .ic { flex: none; margin-top: calc(1px * var(--s)); }
.gp-chips .bchip span { overflow-wrap: anywhere; text-overflow: clip; }
.gp-new { border-style: dashed; background: transparent; color: var(--text-2); justify-items: center; place-content: center; min-height: calc(64px * var(--s)); text-align: center; }
.gp-none { padding: var(--sp-3) 0; }
.gp-right { min-width: 0; display: grid; gap: var(--sp-4); align-content: start; }
.gp-blank { text-align: center; padding: calc(44px * var(--s)) var(--sp-4); display: grid; gap: var(--sp-2); justify-items: center; }
.gp-blank h3 { margin: 0; }
.gp-blank p { margin: 0; color: var(--text-2); }
.ge { display: grid; gap: var(--sp-4); min-width: 0; }
.ge[hidden], .gp-blank[hidden] { display: none; }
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
.ge-ic.tile { --c: var(--brand); --fg: var(--on-brand); }
.ge-ic.tile img { display: none; }
.ge-ic.tile .ge-tile { display: block; }
.ge-end { display: flex; align-items: center; justify-content: flex-end; gap: var(--sp-2); min-width: 0; }
.ge-sub { max-width: calc(260px * var(--s)); }
.ge-none { padding: var(--sp-4); }
.ge-err { margin: 0; }
.ge-nameerr { flex-basis: 100%; margin: 0; }
</style>`;
