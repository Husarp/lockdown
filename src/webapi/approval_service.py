"""A supervisor's decision, applied by the service: the tray app's inbox passes the received message on, and the
service opens the message with the pairing's keys, checks it and applies the request's action from the sealed record.
Reason: an approved action writes config.db, and only the service can check the supervisor's signature for that write.
Defines: SEALS_KEY, MAX_SEALS, decide(), read_decision(), seal()."""
import hashlib
import json
import threading
from datetime import datetime, timedelta

import approval_fields
import approval_worker
import supervisor_requests as inbox_module
from supervisor_actions import ApprovalExpired

from .core import ApiError

SEALS_KEY = "approval.seals"      # {request id: SHA-256 of its action record} for the requests the service sent
MAX_SEALS = 500                   # the oldest seals (requests nobody answered) drop off past this many
_SEAL_LOCK = threading.Lock()


def decide(ctx, pair_id, message):
    """approval_decision: a decision for a request the service sent, as the tray app's inbox received it from the relay
    for the pairing `pair_id`. The service opens it with that pairing's keys itself (read_decision) and settles the
    request: declined, late, or approved with its action applied (supervisor_actions.apply) when the action record is
    the one the service sealed. -> {id, status, peer, host, note} for the inbox's notice, or None when no request of this
    pairing waits for that decision."""
    if not isinstance(pair_id, str) or not isinstance(message, str):
        raise ApiError("Bad request: a pairing and a message expected.")
    inbox = inbox_module.for_context(ctx)
    with inbox._db() as db:
        pair = db.execute("SELECT profile FROM pairs WHERE id=? AND role='requester'", (pair_id,)).fetchone()
    if pair is None:
        raise ApiError("This supervisor pairing was removed.")
    try:
        decision = read_decision(json.loads(pair["profile"]), message, ctx.now())
    except ValueError:
        raise ApiError("The supervisor's decision could not be verified.") from None
    return _settle(ctx, inbox, pair_id, decision)


def read_decision(profile, message, now) -> dict:
    """The decision in a relay message, opened with the pairing's keys (the supervisor's signature) and checked as the
    inbox checks one: {id, decision, decided_at (UTC), note}, or ValueError."""
    packet = approval_worker._relay_module().open_message(profile, "decision", message)
    allowed = {"note"} if "relay_access" in profile else set()
    if (type(packet.get("v")) is not int or packet["v"] != 1 or packet.keys() - allowed != {"v", "id", "decision", "decided_at"}
            or packet["decision"] not in ("approved", "declined") or not approval_worker._valid_id(packet["id"])):
        raise ValueError("Invalid approval decision.")
    try:
        note = approval_fields._text(packet.get("note", ""), "Reply note", approval_fields.MAX_COMMENT)
        decided_at = approval_worker._parse_utc(packet["decided_at"])
    except (ApiError, TypeError, OverflowError):
        raise ValueError("Invalid approval decision.") from None
    utc_now = approval_fields._as_utc(now)
    if not utc_now - timedelta(days=approval_worker.HISTORY_DAYS) <= decided_at <= utc_now + approval_worker.FUTURE_TOLERANCE:
        raise ValueError("Invalid approval decision.")
    return {"id": packet["id"], "decision": packet["decision"], "decided_at": decided_at, "note": note}


def _settle(ctx, inbox, pair_id, decision):
    request_id = decision["id"]
    with inbox._db(write=True) as db:
        row = db.execute("""SELECT requests.* FROM requests JOIN pairs ON pairs.id=requests.pair_id
                            WHERE requests.direction='outgoing' AND requests.pair_id=? AND requests.id=?
                            AND pairs.role='requester'""", (pair_id, request_id)).fetchone()
        if row is None or row["status"] not in ("pending", "expired"):
            return None
        now = ctx.now()
        status, reason = decision["decision"], ""
        if status == "approved":
            if row["status"] == "expired" or datetime.fromisoformat(row["expires_at"]) <= now:
                status, reason = "late", row["expiry_reason"] or approval_worker.LATE
            else:
                status = "applying"
        db.execute("""UPDATE requests SET decided_at=?, decision_received_at=?, decision_note=?
                      WHERE direction='outgoing' AND pair_id=? AND id=?""",
                   (approval_worker._local_iso(decision["decided_at"]), now.isoformat(), decision["note"], pair_id,
                    request_id))
        inbox._finish(db, row, status, reason)
    # The committed claim survives a crash after the protected action starts.
    if status == "applying":
        status, reason = _apply(ctx, row)
        with inbox._db(write=True) as db:
            inbox._finish(db, row, status, reason)
    _unseal(ctx.db, request_id)
    return {"id": request_id, "status": status, "peer": row["peer"], "host": row["host"], "note": decision["note"]}


def _apply(ctx, row):
    """(status, reason) of an approved request once its action has run, or why it didn't."""
    try:
        if datetime.fromisoformat(row["expires_at"]) <= ctx.now():
            return "late", row["expiry_reason"] or approval_worker.LATE
        if not _sealed(ctx.db, row["id"], row["operation"]):
            return "failed", "Lockdown has no record of a request with this change. Send the request again."
        inbox_module._actions_module().apply(ctx, json.loads(row["operation"]))     # (supervisor_actions.apply)
        return "approved", ""
    except ApprovalExpired as exc:
        return "late", str(exc)
    except ApiError as exc:
        if datetime.fromisoformat(row["expires_at"]) <= ctx.now():
            return "late", row["expiry_reason"] or approval_worker.LATE
        return "failed", str(exc)
    except Exception:
        return "failed", "The approved change could not be applied."


# ---------------------------------------------------------------- the seals of the requests the service sent

def seal(db, request_id, record):
    """Notes in config.db that the service sent request `request_id` with this action record (the text stored in the
    approvals database): an approval applies only an action whose record still matches."""
    with _SEAL_LOCK:
        seals = _seals(db)
        seals[request_id] = _digest(record)
        db.set_setting(SEALS_KEY, json.dumps(dict(list(seals.items())[-MAX_SEALS:])))


def _sealed(db, request_id, record) -> bool:
    return isinstance(record, str) and _seals(db).get(request_id) == _digest(record)


def _unseal(db, request_id):
    with _SEAL_LOCK:
        seals = _seals(db)
        if seals.pop(request_id, None) is not None:
            db.set_setting(SEALS_KEY, json.dumps(seals))


def _seals(db) -> dict:
    try:
        seals = json.loads(db.get_setting(SEALS_KEY, "{}") or "{}")
    except ValueError:
        return {}
    return seals if isinstance(seals, dict) else {}


def _digest(record) -> str:
    return hashlib.sha256(record.encode("utf-8")).hexdigest()
