"""Local, replayable actions for request-specific supervisor approvals.

The relay receives a description. Only the requesting PC keeps these action
records. A verified decision selects one record, never a command from the relay.
"""
import hashlib
import json
from datetime import datetime

NO_DEADLINE = datetime(9999, 12, 31)     # a change of a rule or a setting waits as long as it takes
MAX_DESCRIPTION_BYTES = 1700


class ApprovalExpired(Exception):
    """A signed approval could no longer apply to its original limit period."""


def fingerprint(state) -> str:
    text = json.dumps(state, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def operation(kind, changes, *, host=None, until=None, **data) -> dict:
    """`until`: only for something temporary (time for today, a pause, a running mode): the request expires then.
    A change of a rule or a setting has none and never expires."""
    return {"kind": kind, "changes": list(changes), "host": host,
            "until": until.isoformat(timespec="seconds") if until else None, **data}


def describe_request(action, now) -> dict:
    from webapi.core import ApiError

    if not action["changes"] or len(json.dumps(action["changes"], ensure_ascii=False).encode()) > MAX_DESCRIPTION_BYTES:
        raise ApiError("There are too many changes to send together. Try a smaller edit or use a supervisor code.")
    deadline, reason = NO_DEADLINE, None
    if action["until"]:        # (time for today's limit means nothing once that limit has reset)
        deadline = datetime.fromisoformat(action["until"])
        reason = action.get("cutoff_reason", "The original daily limit reset.")
    if deadline <= now:
        raise ApiError(action.get("cutoff_reason", "The daily limit has reset. Start the change again."))
    return {"changes": action["changes"], "operation": action,
            "expires_at": deadline.isoformat(timespec="seconds"), "host": action["host"],
            "app": action.get("app"), "expiry_reason": reason}


def apply(ctx, action):
    from webapi import antibypass_page, blocking, categories, draft_service, modes, protection, reminders, settings
    from webapi.core import ApiError

    if action["until"] and ctx.now() >= datetime.fromisoformat(action["until"]):
        raise ApprovalExpired(action.get("cutoff_reason", "The original daily limit reset before the approval arrived."))
    handlers = {"add_time": blocking._approve_add_time, "challenge": antibypass_page._approve_challenge,
                "draft": draft_service._approve_draft, "emergency": settings._approve_emergency,
                "pause": antibypass_page._approve_pause, "mode_stop": modes._approve_mode_stop,
                "reminder": reminders._approve_reminder, "mode_edit": modes._approve_mode_edit,
                "switch_off": antibypass_page._approve_switch_off, "minimize_interval": settings._approve_minimize_interval,
                "mode_start": modes._approve_mode_start, "reset_day": settings._approve_reset,
                "categories": categories._approve_category, "site_protection": protection._approve_protection,
                "words": protection._approve_words}
    handler = handlers.get(action["kind"])
    if handler is None:
        raise ApiError("This request is from an unsupported version. Start the change again.")
    return handler(ctx, action)


def renew(ctx, action) -> dict:
    from webapi import antibypass_page, blocking, categories, draft_service, modes, protection, reminders, settings
    from webapi.core import ApiError

    handlers = {"add_time": blocking._renew_add_time, "challenge": antibypass_page._check_challenge_request,
                "draft": draft_service._check_draft_request, "emergency": settings._check_emergency_request,
                "pause": antibypass_page._renew_pause, "mode_stop": modes._check_mode_stop,
                "reminder": reminders._check_reminder_request, "mode_edit": modes._check_mode_edit,
                "switch_off": antibypass_page._check_switch_off_request,
                "minimize_interval": settings._check_minimize_interval_request,
                "mode_start": modes._check_mode_start, "reset_day": settings._check_reset_request,
                "categories": categories._check_category_request, "site_protection": protection._check_protection_request,
                "words": protection._check_words_request}
    handler = handlers.get(action["kind"])
    if handler is None:
        raise ApiError("This request is from an unsupported version. Start the change again.")
    try:
        return describe_request(handler(ctx, action), ctx.now())
    except ApprovalExpired as error:
        raise ApiError(str(error)) from None
