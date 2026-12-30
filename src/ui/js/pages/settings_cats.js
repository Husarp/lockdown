// Settings > Categories: the categories with color and meaning, Manage categories (the category editor, opened by
// settings.js) and a note on setting the category of apps and sites.
// Exports: CATS_STYLE, categoriesCard, renderCats.
import { colorOf } from "../categories.js";
import { el, esc, kic } from "../ui.js";

const NOTE = "Screen time charts use the colors of these categories, and modes can block a whole category. The chips on Screen Time > Apps and Websites set the category of apps and sites. The legends on the Dashboard and Screen Time open lists of apps and sites by category.";

export const CATS_STYLE = `<style>
.set .set-cats { display: grid; gap: var(--sp-3); }
.set .set-cat { display: grid; grid-template-columns: auto minmax(0, 1fr); column-gap: var(--sp-3); align-items: baseline; }
.set .set-cat i { width: calc(12px * var(--s)); height: calc(12px * var(--s)); border-radius: 3px; background: var(--c); align-self: center; }
.set .set-cat b { font-weight: var(--fw-semibold); }
.set .set-cat span { grid-column: 2; color: var(--text-2); font-size: var(--fs-sm); text-wrap: pretty; }
</style>`;

export function categoriesCard() {
  return `<section class="card" data-card="cats">
    <header class="card-h">${kic("k-protect", "layers")}<h3>Categories</h3><button class="btn btn-sm" type="button" data-act="cats">Manage categories…</button></header>
    <div class="card-b"><div class="set-cats" data-k="cats"></div></div>
    <p class="set-note">${esc(NOTE)}</p>
  </section>`;
}

/** One row per category: its color, its name, and the line saying what it is for (none for your own). */
export function renderCats(box, cats) {
  box.replaceChildren(...cats.map((c) => {
    const n = el(`<div class="set-cat" data-key="${esc(c.key)}"><i></i><b></b>${c.about ? "<span></span>" : ""}</div>`);
    n.querySelector("i").style.setProperty("--c", colorOf(c));
    n.querySelector("b").textContent = c.name;
    if (c.about) n.querySelector("span").textContent = c.about;
    return n;
  }));
}
