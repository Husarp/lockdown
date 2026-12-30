"""The checks and limits of an approval request's fields.
Reason: supervisor_requests.py writes a request's fields, approval_worker.py reads them, and both need the same
checks.
Defines: MAX_ROWS, MAX_CHANGES, MAX_COMMENT, WIRE_WINDOW, _text(), _changes(), _app_icon(), _as_utc(), _wire_expiry(),
_wire_deadline()."""
from datetime import timedelta, timezone

from resident.icons import clean_exe
from webapi.core import ApiError

MAX_ROWS = 1000
MAX_CHANGES = 100
MAX_COMMENT = 240
WIRE_WINDOW = timedelta(hours=2)        # the longest expires_at that versions up to 0.100.1 accept


def _text(value, label, limit, required=False):
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ApiError(f"{label} must be text of {'1 to' if required else 'up to'} {limit} characters.")
    return value.strip()


def _changes(value):
    if (not isinstance(value, list) or not 1 <= len(value) <= MAX_CHANGES
            or any(not isinstance(change, str) or not 1 <= len(change) <= 500 for change in value)):
        raise ValueError("Invalid change descriptions.")
    return value


def _app_icon(value):
    if isinstance(value, str) and value.lower().endswith(".exe"):
        return clean_exe(value)
    return None


def _as_utc(stamp):
    return stamp.astimezone(timezone.utc)


def _wire_expiry(sent_at, deadline):
    """expires_at for the packet. A deadline beyond WIRE_WINDOW is encoded in the microseconds missing from the whole
    window, 1 per minute until the deadline. Without a deadline, expires_at is exactly the whole window."""
    if deadline is None:
        return sent_at + WIRE_WINDOW
    if deadline - sent_at <= WIRE_WINDOW - timedelta(seconds=1):
        return deadline
    minutes = -((sent_at - deadline) // timedelta(minutes=1))
    return sent_at + WIRE_WINDOW - timedelta(microseconds=min(minutes, 999_999))


def _wire_deadline(sent_at, expires_at):
    """The deadline _wire_expiry wrote (to the minute when it is far ahead), or None."""
    short = WIRE_WINDOW - (expires_at - sent_at)
    if not short:
        return None
    if short >= timedelta(seconds=1):
        return expires_at
    return (sent_at + timedelta(minutes=short.microseconds)).replace(second=0, microsecond=0)
