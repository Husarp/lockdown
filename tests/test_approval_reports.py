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
