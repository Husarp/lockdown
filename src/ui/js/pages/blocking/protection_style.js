// Site protection tab styles: the CSS of the lists card, your lists, blocked words, allowed sites and Check a site,
// added at the top of the tab by protection.js mount().
// Exports: STYLE.
export const STYLE = `<style>
.pl { gap: var(--sp-3); }
.pl-intro { max-width: 90ch; }
.pl-cols { display: grid; grid-template-columns: minmax(0, 4fr) minmax(0, 3fr); gap: var(--sp-4); align-items: start; }
@media (max-width: 900px) { .pl-cols { grid-template-columns: minmax(0, 1fr); } }
.pl-h { flex-wrap: wrap; row-gap: var(--sp-2); }
.pl-h h3 { flex: 1 1 auto; }
.pl-tools { display: inline-flex; align-items: center; gap: var(--sp-2); flex-wrap: wrap; margin-left: auto; }
.pl-row { display: grid; grid-template-columns: auto minmax(0, 1fr) minmax(0, auto) auto; align-items: center; gap: var(--sp-1) var(--sp-3);
  padding: var(--sp-3) var(--sp-4); border-top: 1px solid var(--line); }
.pl-row:first-child { border-top: 0; }
.pl-main { display: grid; min-width: 0; line-height: 1.3; }
.pl-main b { font-weight: var(--fw-semibold); }
.pl-main span { color: var(--text-2); font-size: var(--fs-sm); text-wrap: pretty; }
.pl-stat { display: grid; justify-items: end; text-align: right; line-height: 1.3; min-width: calc(110px * var(--s)); max-width: calc(240px * var(--s)); }
.pl-stat b { font-weight: var(--fw-semibold); font-variant-numeric: tabular-nums; }
.pl-stat b:empty { display: none; }
.pl-stat span { max-width: 100%; color: var(--text-2); font-size: var(--fs-sm); text-wrap: pretty; }
.pl-meter { grid-column: 2 / -1; }
.pl-meter i { transition: width .3s linear; }
.pl-sub { padding: var(--sp-3) var(--sp-4) var(--sp-4); border-top: 1px solid var(--line); display: grid; gap: var(--sp-2); }
.pl-sub > .hstack { gap: var(--sp-1); }
.pl-line { display: flex; gap: var(--sp-2); align-items: center; flex-wrap: wrap; }
.pl-line .input { flex: 1 1 calc(150px * var(--s)); }
.pl-line .input.narrow { flex: 0 1 calc(150px * var(--s)); }
.pl-msg { font-size: var(--fs-sm); margin: 0; overflow-wrap: anywhere; }
.pl-msg[hidden] { display: none; }
.pl-bad { color: var(--text); }
.pl-good { color: var(--text); }
.pl-empty { padding: var(--sp-3) var(--sp-4); }
.pl-mine { display: grid; grid-template-columns: auto minmax(0, 1fr) auto auto auto; align-items: center; gap: var(--sp-3); padding: var(--sp-2) var(--sp-4); min-height: calc(44px * var(--s)); border-top: 1px solid var(--line); }
.pl-mine:first-child { border-top: 0; }
.pl-mine .count { color: var(--text-2); font-size: var(--fs-sm); }
.pl-wrow { display: grid; grid-template-columns: auto minmax(0, 1fr) auto auto; align-items: center; gap: var(--sp-3); padding: var(--sp-1) 0; min-height: calc(40px * var(--s)); }
.pl-wrow .info { color: var(--text-2); font-size: var(--fs-sm); }
.pl-card-b { padding: 0 0 var(--sp-3); }
.pl-pad { padding: var(--sp-3) var(--sp-4); display: grid; gap: var(--sp-2); }
.pl-chips { display: grid; gap: var(--sp-1); }
.pl-chip { display: grid; grid-template-columns: auto minmax(0, 1fr) auto auto; align-items: center; gap: var(--sp-2); padding: var(--sp-1) 0; }
.pl-chip .aic { background: transparent; }
.pl-chip .ellip { font-weight: var(--fw-semibold); }
.pl-chip .x { color: var(--text-2); }
.pl-chip .pl-wordsopt, .pl-newopt { display: inline-flex; align-items: center; gap: var(--sp-2); font-size: var(--fs-sm); color: var(--text-2); }
.pl-cap { padding: var(--sp-2) var(--sp-4) 0; }
</style>`;
