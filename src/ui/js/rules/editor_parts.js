// Small pieces shared by the blocker editors (rules/editors.js and rules/hours_editor.js): element lookups, the value of
// a segmented control, the error line under a field and a hint line.
// Exports: $, $$, setSeg, getSeg, errP, hint.
export const $ = (root, sel) => root.querySelector(sel);
export const $$ = (root, sel) => [...root.querySelectorAll(sel)];
export const setSeg = (g, v) => { for (const b of g.children) b.setAttribute("aria-pressed", String(b.dataset.v === v)); };
export const getSeg = (g) => { const b = [...g.children].find((x) => x.getAttribute("aria-pressed") === "true"); return b ? b.dataset.v : ""; };
export const errP = (zone) => `<p class="rule-err" data-zone="${zone}" role="alert" hidden></p>`;
export const hint = (t) => `<p class="rule-hint">${t}</p>`;
