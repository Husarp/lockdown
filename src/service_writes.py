"""The tray app's writes outside the page, each made by the service as its own operation (webapi/service_ops.py).
Reason: only the service writes config.db, and the tray app's workers send their writes over the write pipe.
Defines: use(), through_service(), write(), Refused."""
import json

_client = [None]          # the write pipe client (blocker.write_pipe.Client) once agent.py has called use()


class Refused(Exception):
    """The service did not make the write: its answer, or why it could not be asked."""


def use(client):
    """The agent's write pipe client: from now on write() sends every write to the service."""
    _client[0] = client


def through_service() -> bool:
    """Is this process the agent, whose writes the service makes (use())?"""
    return _client[0] is not None


def write(db, name, *args, now=None):
    """1 write (an operation in service_ops.OPERATIONS) -> the data of the answer, or Refused. In the agent (use()),
    the write is sent to the service and uses the service's trusted time. In other processes (the service, a test),
    the same operation runs here on `db`, at `now` for a caller with a separate clock."""
    from webapi.service_ops import OPERATIONS
    client = _client[0]
    if client is None:
        from webapi import core
        reply = core.dispatch(_Local(db, now), OPERATIONS[name], json.loads(json.dumps(list(args))))
    else:
        from blocker.write_pipe import ServiceUnavailable
        try:
            reply, _events = client.call(name, json.loads(json.dumps(list(args))))
        except ServiceUnavailable as error:
            raise Refused(str(error)) from None
    if not reply.get("ok"):
        raise Refused(reply.get("error") or "Not allowed.")
    return reply.get("data")


class _Local:
    """The Context of an operation in this process on the caller's Database: the database's trusted time, and no event
    receiver (events are for the tray app's window)."""

    def __init__(self, db, now=None):
        self.db, self._now = db, now

    def now(self):
        if self._now is not None:
            return self._now
        from trusted_time import now_from_db
        return now_from_db(self.db)

    def publish(self, name, payload=None, key=None):
        return None
