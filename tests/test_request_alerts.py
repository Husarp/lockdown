"""A supervisor request, and the decision about one, stays on the screen until it is answered or closed."""
from datetime import timedelta
import sys
import types

import pytest

import supervisor_requests
import webapi
from gui import toast
from resident.corner import Corner
from resident.request_alerts import RequestAlerts
from supervisor_actions import NO_DEADLINE
from tests.test_game_notices import fake_windows_toasts
from tests.test_supervisor_requests import NOW, deliver_request, desktops  # noqa: F401 (fixture)


class Screen:
    """The real Toaster (fake WinRT), Corner and RequestAlerts of one run of Lockdown."""

    def __init__(self, desk, page_ready=True):
        self.opened, self.balloons, self.lights_out, self.sounds = [], [], [], []
        self.toaster = toast.Toaster(lambda fn: fn(), self.balloons.append, on_click=lambda: self.opened.append("window"))
        self.corner = Corner(spawn=lambda fn: fn(), page_ready=page_ready)
        self.alerts = desk.ctx.approval_alerts = RequestAlerts(
            self.toaster, self.corner, self.opened.append, lambda *decision: desk.inbox.decide(*decision),
            answered=lambda: self.lights_out.append(True), sound=lambda: self.sounds.append(True),
            spawn=lambda fn: fn(), page_wait=0)

    @property
    def shown(self):
        return self.toaster._get().shown

    @property
    def removed(self):
        return self.toaster._get().removed

    def press(self, label):
        card = self.corner.cards()[-1]
        self.corner.answer(card["key"], next(b["action"] for b in card["buttons"] if b["label"] == label))


@pytest.fixture
def waiting(desktops, monkeypatch):  # noqa: F811
    monkeypatch.setitem(sys.modules, "windows_toasts", fake_windows_toasts())
    _, requester, supervisor, _ = desktops
    screen = Screen(supervisor)
    today = requester.request          # (a change of a rule: it never expires)
    requester.request = lambda *args: {**today(*args), "expires_at": NO_DEADLINE.isoformat(), "expiry_reason": None}
    return requester, supervisor, screen, deliver_request(requester, supervisor)


def test_lockdowns_own_card_shows_the_request_and_never_leaves_by_itself(waiting):
    _, supervisor, screen, request_id = waiting
    card, = screen.corner.cards()
    assert card["sticky"] and card["guard"] and card["title"] == "Adam asks for your approval"
    assert card["text"] == "Add 15 minutes to YouTube\n“Please”"
    assert card["since"] == supervisor_requests._as_utc(NOW).isoformat()      # (the time it was sent, in UTC)
    assert [(b["label"], b["style"]) for b in card["buttons"]] == [
        ("Approve", "primary"), ("Decline", "danger"), ("View request", "outline")]
    assert screen.sounds == [True] and not screen.shown           # (no Windows notification besides)
    supervisor.time += timedelta(days=3)
    supervisor.inbox.tick()
    assert screen.corner.cards() == [card]
    screen.corner.answer(card["key"], "close")
    supervisor.inbox.tick()
    assert not screen.corner.cards() and len(supervisor.inbox.waiting()) == 1     # (dismissed: still in Requests)
    assert screen.sounds == [True]


@pytest.mark.parametrize("label, status", [("Approve", "approved"), ("Decline", "declined")])
def test_it_can_be_decided_on_the_card(waiting, label, status):
    requester, supervisor, screen, _ = waiting
    asked = Screen(requester)
    screen.press(label)
    assert supervisor.inbox.get()["incoming"][0]["status"] == status and not screen.corner.cards()
    supervisor.inbox.tick()
    requester.inbox.tick()
    assert requester.inbox.get()["outgoing"][0]["status"] == status
    assert bool(requester.applied) == (status == "approved") and not asked.corner.cards()   # (its notice: agent.py)


def test_a_refused_decision_says_why(waiting):
    _, supervisor, screen, request_id = waiting
    with supervisor.inbox._db(write=True) as db:
        db.execute("DELETE FROM pairs")
    screen.press("Approve")
    card = screen.corner.cards()[-1]
    assert card["text"] == "This supervisor pairing was removed." and card["sticky"]
    screen.press("View request")
    assert screen.opened == [request_id]


def request(**changes):
    return {"id": "a", "peer": "Adam", "changes": ["One"], "comment": "", "asked_at": "2026-12-19T13:00:00+00:00",
            "can_reply": True, **changes}


def test_comment_opens_the_app_when_the_pair_can_reply(desktops):  # noqa: F811
    screen = Screen(desktops[2])
    screen.alerts.sync([request()])
    screen.press("Comment")
    assert screen.opened == ["a"]


def test_a_long_request_is_never_approved_unread(desktops):  # noqa: F811
    screen = Screen(desktops[2])
    screen.alerts.sync([request(changes=[f"Change {n}" for n in range(6)], comment="x\n• y")])
    assert [b["label"] for b in screen.corner.cards()[0]["buttons"]] == ["Approve", "Decline", "Comment"]
    assert screen.corner.cards()[0]["text"].endswith("• Change 5\n“x • y”")
    screen.alerts.sync([request(id="b", changes=[f"Change {n}" for n in range(7)])])
    card, = screen.corner.cards()
    assert [b["label"] for b in card["buttons"]] == ["Comment"] and card["text"].endswith("and 1 more changes")


@pytest.mark.parametrize("status, title, tone", [("approved", "Request approved", "ok"), ("declined", "Request declined", "bad")])
def test_the_decision_stays_on_the_screen_of_the_person_who_asked(desktops, status, title, tone):  # noqa: F811
    screen, seen = Screen(desktops[1]), []
    screen.alerts.decision("Tess answered.", status, "Only today", lambda: seen.append(1), "a")
    card, = screen.corner.cards()
    assert (card["title"], card["tone"], card["sticky"], card["text"]) == (title, tone, True, "Tess answered.\n“Only today”")
    assert screen.sounds == [True]
    screen.alerts.sync([])
    assert screen.corner.cards()
    screen.press("View request")
    assert seen == [1] and not screen.corner.cards()


@pytest.mark.parametrize("end", ["decide", "read", "sent again", "popups off"])
def test_it_is_taken_down_when_it_is_over(waiting, end):
    requester, supervisor, screen, request_id = waiting
    if end == "decide":
        supervisor.inbox.decide(request_id, "decline")
    elif end == "read":
        supervisor.inbox.mark_read("incoming", request_id)
    elif end == "sent again":
        requester.time = supervisor.time = NOW + timedelta(hours=3)
        requester.inbox.resend(request_id, "Again")
        requester.inbox.tick()
        supervisor.inbox.tick()
    else:
        supervisor.inbox.set_popups(False, True)
    cards = screen.corner.cards()
    assert [c["text"].endswith("“Again”") for c in cards] == ([True] if end == "sent again" else [])
    assert bool(screen.lights_out) == (end in ("decide", "popups off"))
    supervisor.inbox.tick()
    assert screen.corner.cards() == cards


def test_it_is_taken_down_when_the_day_it_was_for_ends(desktops):  # noqa: F811
    _, requester, supervisor, _ = desktops
    screen = Screen(supervisor)
    deliver_request(requester, supervisor)
    assert screen.corner.cards()
    supervisor.time += timedelta(minutes=30)
    supervisor.inbox.tick()
    assert not screen.corner.cards() and supervisor.inbox.waiting() == []


def in_the_service(desk):
    """The same approvals inbox as opened by the service for a routed call: without its own cards, and with events
    sent back to the tray app (service_methods._deliver)."""
    ctx = webapi.make_context(desk.ctx.db.path, clock=lambda db: desk.time)
    ctx.sent = []
    ctx.publish = lambda event, payload=None, key=None: ctx.sent.append((event, payload))
    return supervisor_requests.Inbox(ctx, desk.relay), ctx.sent


def test_a_request_read_in_the_service_takes_the_tray_apps_card_down(waiting):
    from webapi import service_methods
    _, supervisor, screen, request_id = waiting
    inbox, sent = in_the_service(supervisor)
    inbox.mark_read("incoming", request_id)
    assert ("supervisor_request_opened", {"id": request_id}) in sent and screen.corner.cards()
    service_methods._deliver(supervisor.ctx, "supervisor_request_opened", {"id": request_id}, None)
    assert not screen.corner.cards() and not screen.lights_out
    assert not any(event == "supervisor_request_opened" for event, _ in supervisor.events)    # (not the page's)


def test_a_request_answered_in_the_service_takes_the_tray_apps_card_down(waiting):
    from webapi import service_methods
    _, supervisor, screen, request_id = waiting
    supervisor.ctx._supervisor_inbox = supervisor.inbox             # (the tray app's inbox: for_context)
    supervisor.ctx.publish = lambda event, payload=None, key=None: supervisor.events.append((event, payload))
    inbox, sent = in_the_service(supervisor)
    inbox.decide(request_id, "decline")
    assert ("supervisor_requests_changed", {}) in sent and screen.corner.cards()
    service_methods._deliver(supervisor.ctx, "supervisor_requests_changed", {}, None)
    assert not screen.corner.cards() and ("supervisor_requests_changed", {}) in supervisor.events


def test_a_restart_shows_an_unanswered_request_once_more(waiting):
    _, supervisor, screen, request_id = waiting
    supervisor.inbox.mark_read("incoming", request_id)
    screen.alerts.stop()
    supervisor.restart()
    again = Screen(supervisor)
    supervisor.inbox.tick()
    supervisor.inbox.tick()
    assert [c["key"] for c in again.corner.cards()] == [f"notice:request-{request_id}"]
    supervisor.inbox.decide(request_id, "approve")
    supervisor.restart()
    last = Screen(supervisor)
    supervisor.inbox.tick()
    assert not last.corner.cards()


def test_closing_lockdown_takes_it_down(waiting):
    _, supervisor, screen, _ = waiting
    screen.alerts.stop()
    assert not screen.corner.cards()
    supervisor.inbox.tick()
    assert not screen.corner.cards()


def test_windows_says_it_while_the_corner_window_does_not_work(desktops, monkeypatch):  # noqa: F811
    _, requester, supervisor, _ = desktops
    monkeypatch.setitem(sys.modules, "windows_toasts", fake_windows_toasts())
    screen = Screen(supervisor, page_ready=False)
    request_id = deliver_request(requester, supervisor)
    notice, = screen.shown
    assert notice.scenario == "Reminder" and [b.content for b in notice.actions] == ["View request"]
    assert notice.text_fields[0] == "Adam asks for your approval" and not screen.corner.cards()
    notice.on_activated(types.SimpleNamespace(arguments=""))
    assert screen.opened == [request_id]
    notice.on_activated(types.SimpleNamespace(arguments=notice.actions[0].arguments))
    assert screen.opened == [request_id] * 2 and len(supervisor.inbox.waiting()) == 1
    supervisor.inbox.decide(request_id, "approve")
    assert screen.removed == [notice]


def test_the_person_who_asked_gets_no_waiting_request(waiting):
    requester, supervisor, _, request_id = waiting
    assert requester.inbox.waiting() == []
    asked, = supervisor.inbox.waiting()
    assert asked.pop("asked_at").startswith(NOW.isoformat()[:10])
    assert asked == {"id": request_id, "peer": "Adam", "comment": "Please", "changes": ["Add 15 minutes to YouTube"]}
    supervisor.time += timedelta(days=30)
    supervisor.inbox.tick()
    assert len(supervisor.inbox.waiting()) == 1
