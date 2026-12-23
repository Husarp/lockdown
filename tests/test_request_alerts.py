"""An incoming supervisor request stays on the screen until it is opened, answered, dismissed or over."""
from datetime import timedelta
import sys
import types

import pytest

from gui import toast
from resident.corner import Corner
from resident.request_alerts import RequestAlerts
from tests.test_game_notices import fake_windows_toasts
from tests.test_supervisor_requests import deliver_request, desktops  # noqa: F401 (fixture)


class Screen:
    """The real Toaster (fake WinRT), Corner and RequestAlerts of one run of Lockdown."""

    def __init__(self, desk):
        self.opened, self.balloons, self.lights_out = [], [], []
        self.toaster = toast.Toaster(lambda fn: fn(), self.balloons.append, on_click=lambda: self.opened.append("window"))
        self.corner = Corner(spawn=lambda fn: fn())
        self.alerts = desk.ctx.approval_alerts = RequestAlerts(
            self.toaster, self.corner, self.opened.append, answered=lambda: self.lights_out.append(True),
            spawn=lambda fn: fn())

    @property
    def shown(self):
        return self.toaster._get().shown

    @property
    def removed(self):
        return self.toaster._get().removed


@pytest.fixture
def waiting(desktops, monkeypatch):  # noqa: F811
    monkeypatch.setitem(sys.modules, "windows_toasts", fake_windows_toasts())
    _, requester, supervisor, _ = desktops
    screen = Screen(supervisor)
    return requester, supervisor, screen, deliver_request(requester, supervisor)


def test_it_stays_until_the_request_expires_and_view_or_the_body_opens_it(waiting):
    _, supervisor, screen, request_id = waiting
    notice, = screen.shown
    assert notice.scenario == "Reminder" and [b.content for b in notice.actions] == ["View request"]
    assert notice.text_fields == ["Supervisor request", "Adam: Add 15 minutes to YouTube"]
    left = notice.expiration_time - toast.datetime.now().astimezone()
    assert timedelta(minutes=29) < left <= timedelta(minutes=30)
    notice.on_activated(types.SimpleNamespace(arguments=notice.actions[0].arguments))
    notice.on_activated(types.SimpleNamespace(arguments=""))
    assert screen.opened == [request_id, request_id]
    supervisor.inbox.tick()
    supervisor.inbox.tick()
    assert len(screen.shown) == 1 and not screen.removed        # (dismissed or not: never a second time in this run)


@pytest.mark.parametrize("end", ["decide", "read", "expire", "popups off"])
def test_it_is_taken_down_when_it_is_over(waiting, end):
    _, supervisor, screen, request_id = waiting
    if end == "decide":
        supervisor.inbox.decide(request_id, "decline")
    elif end == "read":
        supervisor.inbox.mark_read("incoming", request_id)
    elif end == "expire":
        supervisor.time += timedelta(minutes=31)
        supervisor.inbox.tick()
    else:
        supervisor.inbox.set_popups(False, True)
    assert screen.removed == screen.shown and len(screen.shown) == 1
    assert bool(screen.lights_out) == (end != "read")
    supervisor.inbox.tick()
    assert len(screen.shown) == 1


def test_a_restart_shows_an_unanswered_request_once_more_in_the_same_place(waiting):
    _, supervisor, screen, request_id = waiting
    supervisor.inbox.mark_read("incoming", request_id)
    screen.alerts.stop()
    supervisor.restart()
    again = Screen(supervisor)
    supervisor.inbox.tick()
    supervisor.inbox.tick()
    assert [n.tag for n in again.shown] == [screen.shown[0].tag] == [f"lockdown-request-{request_id}"]
    supervisor.inbox.decide(request_id, "approve")
    supervisor.restart()
    last = Screen(supervisor)
    supervisor.inbox.tick()
    assert not last.shown


def test_closing_lockdown_takes_it_down(waiting):
    _, supervisor, screen, _ = waiting
    screen.alerts.stop()
    assert screen.removed == screen.shown
    supervisor.inbox.tick()
    assert len(screen.shown) == 1


@pytest.mark.parametrize("why", ["no toasts", "refused", "switched off in Windows"])
def test_without_windows_notifications_lockdowns_own_card_stays(desktops, monkeypatch, why):  # noqa: F811
    _, requester, supervisor, _ = desktops
    monkeypatch.setitem(sys.modules, "windows_toasts", None if why == "no toasts" else fake_windows_toasts())
    screen = Screen(supervisor)
    if why == "refused":
        screen.toaster._get().show_toast = lambda notice: (_ for _ in ()).throw(OSError("no"))
    elif why != "no toasts":
        screen.toaster._get().toastNotifier = types.SimpleNamespace(setting=1)
    request_id = deliver_request(requester, supervisor)
    card, = screen.corner.cards()
    assert card["sticky"] and "Adam: Add 15 minutes to YouTube" in card["text"]
    assert [b["label"] for b in card["buttons"]] == ["View request"]
    supervisor.inbox.decide(request_id, "approve")
    assert not screen.corner.cards()


def test_the_person_who_asked_gets_no_waiting_request(waiting):
    requester, supervisor, _, request_id = waiting
    assert requester.inbox.waiting() == []
    assert supervisor.inbox.waiting() == [{"id": request_id, "peer": "Adam", "comment": "Please",
                                           "changes": ["Add 15 minutes to YouTube"]}]
    supervisor.time += timedelta(minutes=30)
    assert supervisor.inbox.waiting() == []
