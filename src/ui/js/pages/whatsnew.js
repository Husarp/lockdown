import { ld } from "../bridge.js";
import { esc } from "../ui.js";

let notes;

export function mount(el, page) {
  el.innerHTML = `<div class="page" style="max-width:760px">
    <div class="page-h"><div class="grow"><h1>Release notes</h1></div>
      <button class="btn btn-sm" type="button">About</button></div>
    <div class="stack" data-release-notes></div>
  </div>`;
  el.querySelector("button").addEventListener("click", () => page.go("about"));
  notes = el.querySelector("[data-release-notes]");
}

export async function load() {
  const releases = await ld.call("whats_new_notes");
  notes.innerHTML = releases.map(({ version, date, items }) => `<section class="card">
    <header class="card-h hstack"><h2 class="grow">Lockdown ${esc(version)}</h2>
      ${date ? `<time class="small muted" datetime="${esc(date)}">${esc(date)}</time>` : ""}</header>
    <div class="card-b"><ul class="changelog">${items.map((item) => `<li>${esc(item)}</li>`).join("")}</ul></div>
  </section>`).join("") || '<p class="muted">No release notes are available.</p>';
}
