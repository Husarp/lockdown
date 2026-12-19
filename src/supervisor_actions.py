"""Local, replayable actions for request-specific supervisor approvals.

The relay receives a description. Only the requesting PC keeps these action
records. A verified decision selects one record, never a command from the relay.
"""
import hashlib
import json
from datetime import datetime, timedelta

REQUEST_WINDOW = timedelta(hours=2)
MAX_DESCRIPTION_BYTES = 1700


class ApprovalExpired(Exception):
    """A signed approval could no longer apply to its original limit period."""


def fingerprint(state) -> str:
    text = json.dumps(state, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def operation(kind, changes, *, host=None, until=None, **data) -> dict:
    return {"kind": kind, "changes": list(changes), "host": host,
            "until": until.isoformat(timespec="seconds") if until else None, **data}


def describe_request(action, now) -> dict:
    from webapi.core import ApiError

    if not action["changes"] or len(json.dumps(action["changes"], ensure_ascii=False).encode()) > MAX_DESCRIPTION_BYTES:
        raise ApiError("There are too many changes to send together. Try a smaller edit or use a supervisor code.")
    deadline = now + REQUEST_WINDOW
    reason = "The two-hour approval window ended."
    if action["until"]:
        reset = datetime.fromisoformat(action["until"])
        if reset <= deadline:
            deadline, reason = reset, "The original daily limit reset."
    if deadline <= now:
        raise ApiError("The daily limit has reset. Start the change again.")
    return {"changes": action["changes"], "operation": action,
            "expires_at": deadline.isoformat(timespec="seconds"), "host": action["host"],
            "expiry_reason": reason}


def apply(ctx, action):
    from webapi import antibypass_page, blocking, draft, settings
    from webapi.core import ApiError

    if action["until"] and ctx.now() >= datetime.fromisoformat(action["until"]):
        raise ApprovalExpired("The original daily limit reset before the approval arrived.")
    handlers = {"add_time": blocking._approve_add_time, "challenge": antibypass_page._approve_challenge,
                "draft": draft._approve_draft, "emergency": settings._approve_emergency}
    handler = handlers.get(action["kind"])
    if handler is None:
        raise ApiError("This request is from an unsupported version. Start the change again.")
    return handler(ctx, action)


def renew(ctx, action) -> dict:
    from webapi import antibypass_page, blocking, draft, settings
    from webapi.core import ApiError

    handlers = {"add_time": blocking._renew_add_time, "challenge": antibypass_page._check_challenge_request,
                "draft": draft._check_draft_request, "emergency": settings._check_emergency_request}
    handler = handlers.get(action["kind"])
    if handler is None:
        raise ApiError("This request is from an unsupported version. Start the change again.")
    return describe_request(handler(ctx, action), ctx.now())
