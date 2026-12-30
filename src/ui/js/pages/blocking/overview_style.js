// Blocking > Overview styles: the toolbar, the list card and the rows (groups with the arrow for members, loose
// items, Disabled items), the pick boxes, the rule lines with kind tiles and the status column.
// Exports: STYLE.

export const STYLE = `<style>
.bo { display: flex; flex-direction: column; gap: var(--sp-3); flex: 1; min-height: 0; min-width: 0; }
.bo .list-card { container-type: inline-size; min-width: 0; }
#bo-list { overflow-anchor: none; }
.bo .toolbar .search { width: min(260px, 100%); }
.bo-h { padding-bottom: var(--sp-2); flex-wrap: wrap; }
.bo-h h3 { flex: none; }
.bo-grid { --bo-name: minmax(calc(170px * var(--s)), 1.1fr); --bo-rules: minmax(0, 2fr); --bo-status: calc(200px * var(--s));
  grid-template-columns: calc(16px * var(--s)) calc(20px * var(--s)) var(--app-icon) var(--bo-name) var(--bo-rules) var(--bo-status) calc(36px * var(--s)); column-gap: var(--sp-3); }
.bo-head { display: grid; align-items: center; height: calc(34px * var(--s)); padding: 0 var(--sp-3); background: var(--surface-2); border-bottom: 1px solid var(--line); }
.bo-row { height: auto; min-height: var(--row-h); padding: var(--sp-2) var(--sp-3); align-items: center; }
/* the pick box of a row and Select all in the heading: an empty box, filled with the accent under a white check */
.bo-pick { display: inline-grid; place-items: center; width: calc(16px * var(--s)); height: calc(16px * var(--s)); box-sizing: border-box;
  border: 1.5px solid var(--line-strong); border-radius: calc(4px * var(--s)); background: var(--surface); color: var(--on-brand); cursor: pointer; }
.bo-pick > * { grid-area: 1 / 1; }
.bo-pick .ic { width: calc(12px * var(--s)); height: calc(12px * var(--s)); stroke-width: 3; visibility: hidden; }
.bo-pick[aria-checked="true"], .bo-pick[aria-checked="mixed"] { background: var(--brand); border-color: var(--brand); }
.bo-pick[aria-checked="true"] .ic { visibility: visible; }
.bo-pick[aria-checked="mixed"]::after { content: ""; grid-area: 1 / 1; width: calc(8px * var(--s)); height: 2px; border-radius: 1px; background: var(--on-brand); }
.bo-pick:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
/* the arrow of a group and of the Disabled heading */
.bo-tog { display: grid; place-items: center; width: calc(20px * var(--s)); height: calc(20px * var(--s)); padding: 0; border: 0; border-radius: var(--r-sm);
  background: transparent; color: var(--text-2); cursor: pointer; }
.bo-tog:hover { background: var(--surface-3); color: var(--text); }
.bo-tog .ic { width: calc(14px * var(--s)); height: calc(14px * var(--s)); transition: transform var(--dur) var(--ease); }
.bo-row[aria-expanded="true"] .bo-tog .ic { transform: rotate(90deg); }
.bo-row:not([data-t="ghead"]):not([data-t="dhead"]) .bo-tog { visibility: hidden; }
.bo-row .name { display: grid; gap: 2px; min-width: 0; }
.bo-row .name b { font-weight: var(--fw-semibold); min-width: 0; overflow-wrap: anywhere; }
.bo-row .name > span { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-1) var(--sp-2); min-width: 0; color: var(--text-2); font-size: var(--fs-sm); overflow-wrap: anywhere; }
.bo-row .name > span:empty { display: none; }
.bo-row .name .aic-stack { flex: none; display: inline-flex; align-items: center; gap: calc(3px * var(--s)); }
.bo-row .name .aic-stack .aic + .aic { margin-left: 0; }   /* side by side (the layout check fails for overlapping boxes) */
.bo-row .name .aic-stack .aic { width: calc(16px * var(--s)); height: calc(16px * var(--s)); }
.bo-plus { color: var(--text-2); font-size: var(--fs-cap); font-weight: var(--fw-semibold); margin-left: var(--sp-1); }
/* rule lines: the kind's small tile (its color under a white glyph), then the rule in words */
.bo-chips { display: grid; gap: calc(6px * var(--s)); min-width: 0; }
.bchip { display: flex; align-items: flex-start; gap: var(--sp-2); min-width: 0; font-size: var(--fs-sm); line-height: 1.35; color: var(--text); }
.bchip > .kic { flex: none; width: calc(18px * var(--s)); height: calc(18px * var(--s)); border-radius: var(--r-sm); }
.bchip > .kic .ic { width: calc(12px * var(--s)); height: calc(12px * var(--s)); }
.bchip > .dot { flex: none; margin-top: calc(6px * var(--s)); }
.bo-w { min-width: 0; padding-top: calc(1px * var(--s)); overflow-wrap: anywhere; }
.bo-w b { font-weight: var(--fw-semibold); }
.bo-x { color: var(--text-2); }
/* status: the state's dot and words, then until when under them */
.bo-st { display: grid; gap: 1px; min-width: 0; font-size: var(--fs-sm); }
.bo-stm { display: flex; align-items: center; gap: var(--sp-2); min-width: 0; color: var(--text); font-weight: var(--fw-semibold); }
.bo-stm span { min-width: 0; }
.bo-sts { color: var(--text-2); padding-left: calc(8px + var(--sp-2)); min-width: 0; }
.bo-sts:empty { display: none; }
.bo-acts { display: flex; justify-content: flex-end; }
.bo-ic .aic { position: relative; }
.bo-ic .aic .bo-tile { width: 62%; height: 62%; stroke-width: 2; }
.bo-ic.tile .aic { background: var(--k-bg); color: var(--k-on); }
.bo-ic.tile img, .bo-ic:not(.tile) .bo-tile { display: none; }
.bo-row[data-t="ghead"], .bo-row[data-t="dhead"] { cursor: pointer; }
.bo-row[data-t="ghead"]:hover, .bo-row[data-t="dhead"]:hover { background: var(--surface-2); }
.bo-row[data-t="member"] { cursor: pointer; background: var(--surface-2); min-height: calc(44px * var(--s)); }
.bo-row[data-t="member"] > .bo-ic, .bo-row[data-t="member"] > .name { padding-left: var(--sp-2); }
.bo-row[data-t="member"]:hover { background: var(--surface-3); }
.bo-row[data-t="member"] .name b { font-weight: var(--fw-regular); }
.bo-row[data-t="dhead"] { min-height: calc(40px * var(--s)); }
.bo-row[data-t="dhead"] > :not(.name):not(.bo-tog) { visibility: hidden; }
.bo-row[data-t="dhead"] .name { grid-column: 4 / -1; }
.bo-row[data-t="dhead"] .name b { font-size: var(--fs-cap); letter-spacing: .04em; text-transform: uppercase; color: var(--text-2); }
.bo-row[data-t="drow"] > .bo-chips, .bo-row[data-t="drow"] > .bo-st { visibility: hidden; }
.bo-row[data-t="drow"] .name b { color: var(--text-2); }
.bo-empty { flex: 1; display: grid; align-content: center; }
.bo-empty[hidden] { display: none; }
@container (max-width: 900px) {
  .bo-grid { --bo-name: minmax(calc(130px * var(--s)), 1fr); --bo-rules: minmax(0, 1.5fr); --bo-status: calc(150px * var(--s)); }
}
@container (max-width: 730px) {
  .bo-grid { grid-template-columns: calc(16px * var(--s)) calc(20px * var(--s)) var(--app-icon) minmax(0, 1fr) minmax(0, calc(130px * var(--s))) auto; }
  .bo-head .h-chips { display: none; }
  .bo-row { row-gap: var(--sp-2); }
  .bo-row > .bo-pick { grid-column: 1; grid-row: 1; }
  .bo-row > .bo-tog { grid-column: 2; grid-row: 1; }
  .bo-row > .bo-ic { grid-column: 3; grid-row: 1; }
  .bo-row > .name { grid-column: 4; grid-row: 1; }
  .bo-row > .bo-st { grid-column: 5; grid-row: 1; }
  .bo-row > .bo-acts { grid-column: 6; grid-row: 1; }
  .bo-row > .bo-chips { grid-column: 4 / -1; grid-row: 2; }
  .bo-row > .bo-chips:empty { display: none; }
  .bo-row[data-t="dhead"] > .name { grid-column: 4 / -1; }
}
</style>`;
