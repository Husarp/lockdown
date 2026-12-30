import { iconImg } from "./appicon.js";
import { openDialog } from "./dialog.js";
import { esc, ic, toast } from "./ui.js";

export const REQUEST_CHANGE_STYLE = `.sr-change { display: flex; align-items: flex-start; gap: var(--sp-2); padding: var(--sp-3);
  border: 1px solid var(--line); border-radius: var(--r-md); background: var(--surface-2); }
.sr-target-icon { width: calc(32px * var(--s)); height: calc(32px * var(--s)); display: grid; place-items: center;
  flex: none; border-radius: var(--r-sm); background: var(--surface-3); color: var(--brand); }
.sr-target-icon img { width: calc(24px * var(--s)); height: calc(24px * var(--s)); object-fit: contain; }
.sr-target-icon.k-brand { background: var(--k-bg); color: var(--k-on); }
.sr-change ul { display: grid; gap: var(--sp-2); margin: 0; list-style: none; padding: 0; min-width: 0; overflow-wrap: anywhere; }
.sr-change li + li { border-top: 1px solid var(--line); padding-top: var(--sp-2); }
.sr-values { display: flex; flex-wrap: wrap; gap: var(--sp-2); margin-top: var(--sp-1); }
.sr-values > span { display: grid; min-width: 0; gap: 2px; padding: var(--sp-1) var(--sp-2); border-radius: var(--r-sm);
  background: var(--surface-3); }
.sr-values > span:last-child { background: var(--brand-soft); }
.sr-change small { display: block; }`;

const STYLE = `<style>
.sr-composer { display: grid; gap: var(--sp-3); }
.sr-composer .sr-to { display: flex; justify-content: space-between; gap: var(--sp-2); overflow-wrap: anywhere; }
.sr-composer label { display: grid; gap: var(--sp-1); }
.sr-composer textarea { min-height: calc(78px * var(--s)); }
.sr-error { margin: 0; color: var(--text); }
.sr-error:empty { display: none; }
${REQUEST_CHANGE_STYLE}
</style>`;

/** Interpret the stable lines used by saved and incoming requests. Preserve unknown lines verbatim. */
export function describeRequestLine(change) {
  const rule = /^Rule (changed|added|removed): (.+) - (time limit|opening limit|by time|temporary|permanent)(?::\s*|\s+)(.+)$/i.exec(change);
  if (rule) {
    const [, action, subject, name, detail] = rule;
    const label = ({ "by time": "blocked hours", permanent: "always blocked rule" })[name.toLowerCase()] || name.toLowerCase();
    const values = detail.split(/ (?:→|->) /);
    const verb = { changed: "Change", added: "Add", removed: "Remove" }[action.toLowerCase()];
    if (action.toLowerCase() === "changed" && values.length === 2) {
      return { title: `${verb} ${label.toLowerCase()}`, subject, before: values[0], after: values[1] };
    }
    return { title: `${verb} ${label.toLowerCase()}`, subject, detail };
  }
  const grant = /^(.+): add (\d+) min to today’s daily time limit$/i.exec(change.replace("today's", "today’s"));
  if (grant) return { title: `Add ${grant[2]} minutes`, subject: grant[1], detail: "Today’s daily limit" };
  return { title: change };
}

export function requestTargetIcon({ host, app, changes = [] }) {
  const program = typeof app === "string" && /^[^/:\\<>"?*|\x00-\x1f]{1,120}\.exe$/i.test(app);
  const image = program ? iconImg("app", app) : host ? iconImg("site", host)
    : ic(/^(?:app |added app |removed app )/i.test(changes?.[0] || "") ? "gamepad" : "lock");
  return `<span class="sr-target-icon${program || host ? "" : " k-brand"}" aria-hidden="true">${image}</span>`;
}

export function requestChange(changes, host, app) {
  return `<div class="sr-change">${requestTargetIcon({ changes, host, app })}
    <ul>${(changes || []).map((raw) => {
      const { title, subject, detail, before, after } = describeRequestLine(raw);
      return `<li><b>${esc(title)}</b>${subject ? `<small class="muted">${esc(subject)}</small>` : ""}${detail ? `<span>${esc(detail)}</span>` : ""}
        ${before !== undefined ? `<div class="sr-values"><span><small class="muted">Current</small>${esc(before)}</span>
          <span><small>Requested</small>${esc(after)}</span></div>` : ""}</li>`;
    }).join("")}</ul></div>`;
}

export function requestSentToast(id) {
  if (document.getElementById("toast")) {
    toast("Request sent", ["View requests", () => {
      import("./router.js").then(({ router }) => router.go("requests", { direction: "outgoing", request_id: id }));
    }]);
  }
}

export function openRequestComposer({ changes, host, app, peer, comment = "", submit, again = false }) {
  let sending = false;
  const h = openDialog({
    key: "supervisor-request-compose", title: again ? "Send again" : "Send request",
    stack: true, dismissable: () => !sending,
    body: `${STYLE}<div class="sr-composer">${requestChange(changes, host, app)}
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
