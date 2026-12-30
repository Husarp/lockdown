// Lockdown top bar pause button: the pause icon in the top bar pauses the blocks on any page, for the length saved on
// the Anti-Bypass page (js/pages/pause_length.js).
// Reason: a pause takes 1 step. The text beside the icon opens the Anti-Bypass page with the lengths (js/shell.js).
// Exports: pauseBlocks(refresh), wirePauseButton(button, resume, refresh).
import { ld } from "./bridge.js";
import { CANCELLED, guarded } from "./challenge.js";
import { toast } from "./ui.js";

/** Start a pause with the saved length, after the challenge while Anti-Bypass is locked (js/challenge.js guarded).
 *  `refresh()` requests the status for the top bar. Returns true after a start, and false after a canceled challenge
 *  or an error. */
export async function pauseBlocks(refresh) {
  try {
    if ((await guarded(ld.call("pause_start"))) === CANCELLED) return false;
    await refresh();
    return true;
  } catch (e) {
    toast(e.message || "Blocks could not be paused.");
    return false;
  }
}

/** Wire the pause icon. After a start the focus moves to `resume`, the button shown during a pause. */
export function wirePauseButton(button, resume, refresh) {
  let busy = false;                       // (a second click during the call or the challenge starts nothing)
  button.addEventListener("click", async () => {
    if (busy) return;
    busy = true;
    const started = await pauseBlocks(refresh);
    busy = false;
    if (started && [button, document.body].includes(document.activeElement)) resume.focus({ preventScroll: true });
  });
}
