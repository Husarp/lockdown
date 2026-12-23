"""Error reports use a bounded, opt-in queue independent of online approvals."""
import pytest

import approval_reports
from approval_reports import RelayError
from supervisor_requests import Inbox
from supervisor_requests import record_app_fault
import webapi
from webapi.core import ApiError


class Relay:
    can_report = True
    offline = False

    def __init__(self):
        self.sent = []

    def send_report(self, report):
        if self.offline:
            raise OSError("offline")
        self.sent.append(report)


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    stamp = [1_800_000_000]
    monkeypatch.setattr(approval_reports, "time", lambda: stamp[0])
    ctx = webapi.make_context(tmp_path / "pilot.db")
    transport = Relay()
    return stamp, ctx, transport, Inbox(ctx, transport)


def test_sees_http_status_and_sends_a_minimal_manual_report(pilot):
    stamp, ctx, transport, inbox = pilot
    events = []
    ctx.publish = lambda event, data: events.append((event, data))
    error = RelayError("poll", "http", 429)
    inbox._record_relay_error(error)
    inbox._record_relay_error(error)
    state = inbox.get()["reports"]
    report = state["latest"]
    assert report["message"].endswith("HTTP 429.")
    assert report["count"] == 2 and not state["automatic"]
    assert report["delivery"] == "available"
    assert not inbox._reports.flush(transport.send_report)
    assert [event for event, _ in events].count("supervisor_relay_error") == 1

    inbox.send_report(report["id"])
    assert inbox.get()["reports"]["latest"]["delivery"] == "queued"
    transport.offline = True
    with pytest.raises(OSError):
        inbox._reports.flush(transport.send_report)
    restarted = Inbox(ctx, transport)
    assert restarted.get()["reports"]["latest"]["delivery"] == "queued"
    transport.offline = False
    assert not restarted._reports.flush(transport.send_report)
    stamp[0] += approval_reports.RETRY_DELAY
    assert restarted._reports.flush(transport.send_report)
    assert transport.sent == [{key: value for key, value in report.items() if key not in ("message", "delivery")}]
    assert restarted.get()["reports"]["latest"]["delivery"] == "sent"
    assert not restarted._reports.flush(transport.send_report)


def test_turning_off_auto_reports_cancels_only_its_queued_reports(pilot):
    _, _, transport, inbox = pilot
    inbox._record_relay_error(RelayError("poll", "http", 429))
    manual = inbox.get()["reports"]["latest"]["id"]
    inbox.send_report(manual)
    inbox.set_report_uploads(True)
    inbox._record_relay_error(RelayError("publish", "network"))
    assert inbox.get()["reports"]["latest"]["delivery"] == "queued"
    inbox.set_report_uploads(False)
    assert inbox.get()["reports"]["latest"]["delivery"] == "available"
    assert inbox._reports.flush(transport.send_report)
    assert transport.sent[0]["id"] == manual
    assert not inbox._reports.flush(transport.send_report)


def test_auto_uploads_and_expires_an_offline_report_after_seven_days(pilot):
    stamp, ctx, transport, inbox = pilot
    inbox.set_report_uploads(True)
    inbox._record_relay_error(RelayError("poll", "http", 503))
    assert inbox._reports.flush(transport.send_report)
    inbox._record_relay_error(RelayError("publish", "network"))
    expired = inbox.get()["reports"]["latest"]["id"]
    stamp[0] += approval_reports.MAX_AGE
    restarted = Inbox(ctx, transport)
    assert restarted.get()["reports"]["latest"] is None
    assert not restarted._reports.flush(transport.send_report)
    assert len(transport.sent) == 1
    with pytest.raises(ApiError, match="expired"):
        restarted.send_report(expired)


def test_startup_faults_use_an_opt_in_queue_with_only_allowlisted_metadata(pilot):
    _, ctx, transport, inbox = pilot
    ctx._supervisor_inbox = inbox
    record_app_fault(ctx, "window_start")
    assert not inbox._reports.flush(None, transport.send_report)
    inbox.set_report_uploads(True)
    record_app_fault(ctx, "C:/private/exception.log")
    record_app_fault(ctx, "window_start")
    record_app_fault(ctx, "window_start")
    restarted = Inbox(ctx, transport)
    assert restarted.get()["reports"]["latest"] is None
    assert restarted._reports.flush(None, transport.send_report)
    assert transport.sent[0]["operation"] == "window_start"
    assert transport.sent[0]["category"] == "application"
    assert transport.sent[0]["status"] is None and transport.sent[0]["count"] == 2
    assert not restarted._reports.flush(None, transport.send_report)


def _said(ctx):
    events = []
    ctx.publish = lambda event, data: events.append((event, data))
    return lambda: [data["message"] for event, data in events if event == "supervisor_relay_error"]


def _queue_request(inbox):
    with inbox._db(write=True) as db:
        db.execute("""INSERT INTO requests (id, direction, pair_id, peer, changes, comment, received_at, expires_at,
                      status, reason, delivery, sent_at) VALUES ('1', 'outgoing', 'p', 'Tess', '["x"]', '', '', '9',
                      'pending', '', 'request', '')""")


def test_one_missed_poll_shows_nothing_and_a_long_outage_goes_with_the_first_good_poll(pilot):
    _, ctx, _, inbox = pilot
    said = _said(ctx)
    lost = RelayError("poll", "network")
    inbox._record_relay_error(lost)
    assert inbox.get()["outage"] is None and not said()
    inbox._connected()
    for _ in range(2):
        inbox._record_relay_error(lost)
    assert inbox.get()["outage"] is None and not said()
    since = inbox._outage["since"]
    for _ in range(3):
        inbox._record_relay_error(lost)
    assert inbox.get()["outage"] == {"message": str(lost), "since": since, "refused": False}
    assert said() == [str(lost)]
    inbox._connected()
    assert inbox.get()["outage"] is None
    assert inbox.get()["reports"]["latest"]["count"] == 6        # (kept for the error report)
    assert Inbox(ctx, inbox._transport).get()["outage"] is None


def test_a_held_up_request_or_a_refusal_by_the_server_is_said_at_once(pilot):
    _, ctx, _, inbox = pilot
    said = _said(ctx)
    refused = RelayError("poll", "http", 503)
    inbox._record_relay_error(refused)
    assert said() == [str(refused)] and inbox.get()["outage"]["refused"]
    inbox._connected()
    inbox._record_relay_error(refused)           # flapping: on the page, not one pop-up after another
    assert len(said()) == 1 and inbox.get()["outage"]
    inbox._connected()
    _queue_request(inbox)
    lost = RelayError("publish", "network")
    inbox._record_relay_error(lost)
    inbox._record_relay_error(lost)
    assert said() == [str(refused), str(lost)] and inbox.get()["outage"]["message"] == str(lost)


def test_the_worker_clears_the_outage_after_a_good_poll(pilot, monkeypatch):
    _, ctx, _, inbox = pilot
    results = [RelayError("poll", "network")] * 3 + [None]
    seen = []

    def tick():
        seen.append(inbox.get()["outage"])
        result = results.pop(0)
        if result:
            raise result

    def wait(_delay):
        if not results:
            inbox._stop.set()

    monkeypatch.setattr(inbox, "tick", tick)
    monkeypatch.setattr(inbox._stop, "wait", wait)
    inbox._run()
    assert [bool(outage) for outage in seen] == [False, False, False, True]
    assert inbox.get()["outage"] is None
