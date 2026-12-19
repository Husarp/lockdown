import { iconImg } from "./appicon.js";
import { openDialog } from "./dialog.js";
import { esc, ic, toast } from "./ui.js";

export const REQUEST_CHANGE_STYLE = `.sr-change { display: flex; align-items: flex-start; gap: var(--sp-2); padding: var(--sp-3);
  border: 1px solid var(--line); border-radius: var(--r-md); background: var(--surface-2); }
.sr-site-icon { width: calc(28px * var(--s)); height: calc(28px * var(--s)); flex-shrink: 0; object-fit: contain; }
.sr-change ul { margin: 0; list-style: none; padding: 0; font-weight: var(--fw-semibold); overflow-wrap: anywhere; }`;

const STYLE = `<style>
.sr-composer { display: grid; gap: var(--sp-3); }
.sr-composer .sr-to { display: flex; justify-content: space-between; gap: var(--sp-2); overflow-wrap: anywhere; }
.sr-composer label { display: grid; gap: var(--sp-1); }
.sr-composer textarea { min-height: calc(78px * var(--s)); }
.sr-error { margin: 0; color: var(--k-block); }
.sr-error:empty { display: none; }
${REQUEST_CHANGE_STYLE}
</style>`;

export function requestChange(changes, host) {
  return `<div class="sr-change">${host ? iconImg("site", host, "sr-site-icon") : ic("lock")}
    <ul>${(changes || []).map((change) => `<li>${esc(change)}</li>`).join("")}</ul></div>`;
}

export function requestSentToast(id) {
  if (document.getElementById("toast")) {
    toast("Request sent", ["View requests", () => {
      import("./router.js").then(({ router }) => router.go("notifications", { tab: "requests", direction: "outgoing", request_id: id }));
    }]);
  }
}

export function openRequestComposer({ changes, host, peer, comment = "", submit, again = false }) {
  let sending = false;
  const h = openDialog({
    key: "supervisor-request-compose", title: again ? "Send again" : "Send request",
    stack: true, dismissable: () => !sending,
    body: `${STYLE}<div class="sr-composer">${requestChange(changes, host)}
      <div class="sr-to"><span class="muted">To</span><b data-peer>${esc(typeof peer === "string" && peer ? peer : "Your supervisor")}</b></div>
      <label><span>Comment <small class="muted">Optional</small></span><textarea class="textarea" rows="3"
        maxlength="240" placeholder="Add a note for your supervisor" data-comment>${esc(comment)}</textarea></label>
      <p class="sr-error" role="alert"></p></div>`,
    buttons: [
      { label: "Cancel", onClick: () => sending ? false : undefined },
      { label: "Send", kind: "primary", onClick: () => { send(); return false; } },
    ],
  });
  if (!h) return null;
  const input = h.body.querySelector("[data-comment]");
  if (peer && typeof peer.then === "function") {
    peer.then((name) => {
      if (h.el.open && name) h.body.querySelector("[data-peer]").textContent = name;
    }).catch(() => {});
  }
  const button = h.el.querySelector("[data-primary]");
  button.insertAdjacentHTML("afterbegin", ic("message"));
  input.focus();

  async function send() {
    if (sending) return;
    sending = true;
    input.disabled = button.disabled = true;
    const err = h.body.querySelector(".sr-error");
    err.textContent = "";
    try {
      const result = await submit(input.value.trim());
      h.close(result || true);
    } catch (e) {
      err.textContent = e.message || "Couldn't send the request.";
      input.disabled = button.disabled = false;
      input.focus();
    } finally {
      sending = false;
    }
  }
  return h;
}
