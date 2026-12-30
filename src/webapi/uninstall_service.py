"""The uninstaller's challenge in the service: `Lockdown.exe --challenge TEXT` shows the window, and the service's
guard has the ticket, the uninstaller's own wait and the single free uninstall in config.db.
Reason: those marks are config.db writes, and the service's guard decides about the challenge.
Defines: MAX_TEXT, MAX_PASSED, uninstall_challenge(), uninstall_passed()."""
import threading

from .core import ApiError

MAX_TEXT = 200                    # characters of what the challenge is for
MAX_PASSED = 64                   # passed tickets for the challenge window (oldest dropped first)
_passed: dict[str, bool] = {}
_lock = threading.Lock()


def uninstall_challenge(ctx, text):
    """uninstall_challenge: the guard's request for the uninstaller (uninstall=True: without the password and
    authenticator steps, and a pass starts only the uninstaller's own wait when one is set). -> the guard's answer:
    passed directly (nothing to pass, or the wait is over), or {needs_challenge, ticket} for the window."""
    if not isinstance(text, str) or not 0 < len(text) <= MAX_TEXT:
        raise ApiError("Bad request: a challenge purpose expected.")
    box = {}

    def passed():
        with _lock:
            if box.get("ticket"):
                _passed[box["ticket"]] = True
                while len(_passed) > MAX_PASSED:
                    del _passed[next(iter(_passed))]
        return True
    reply = ctx.guard.request([text], passed, uninstall=True)
    data = reply.get("data") if reply.get("ok") else None
    if isinstance(data, dict) and data.get("needs_challenge"):
        box["ticket"] = data["ticket"]
    return reply


def uninstall_passed(ctx, ticket):
    """uninstall_passed: did the challenge under `ticket` pass? Asked once, when its window closed."""
    if not isinstance(ticket, str):
        raise ApiError("Bad request: a ticket expected.")
    with _lock:
        return _passed.pop(ticket, False)
