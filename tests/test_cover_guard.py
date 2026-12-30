"""Tests for resident/cover_guard.py and the cover lookup in resident/overlay.py and monitor/win.py.
Reason: a test run once showed the installed app's cover through a lookup by title alone.
Defines: test functions only."""
import os
import sys

import pytest

from monitor import win
from resident import cover_guard, overlay


class FakeUser32:
    """FindWindowExW walks `windows` [(hwnd, pid)] in order; GetWindowThreadProcessId writes the owner's pid."""

    def __init__(self, windows):
        self.windows = windows

    def FindWindowExW(self, parent, after, cls, title):
        hwnds = [hwnd for hwnd, _pid in self.windows]
        start = hwnds.index(after) + 1 if after else 0
        return hwnds[start] if start < len(hwnds) else 0

    def GetWindowThreadProcessId(self, hwnd, owner):
        owner.contents.value = dict(self.windows)[hwnd]
        return 1


class Overlay:
    def __init__(self, shown=False, on_screen=False):
        self.shown, self.on_screen = shown, on_screen


class Host:
    def __init__(self):
        self.hidden = 0

    def hide(self):
        self.hidden += 1


def test_own_window_skips_another_processes_window_with_the_same_title():
    user32 = FakeUser32([(10, os.getpid() + 1), (20, os.getpid())])
    assert cover_guard.own_window("Lockdown overlay", user32) == 20


def test_own_window_is_0_when_only_another_process_has_that_title():
    assert cover_guard.own_window("Lockdown overlay", FakeUser32([(10, os.getpid() + 1)])) == 0


def test_a_visible_cover_with_no_screen_up_is_hidden_and_logged():
    host, log = Host(), []
    assert cover_guard.hide_stray(Overlay(), host, lambda: 42, lambda hwnd: True, log.append)
    assert host.hidden == 1 and log == ["overlay: cover hidden (visible with no screen up)"]


def test_a_cover_with_a_screen_up_is_left_alone():
    host, log = Host(), []
    assert not cover_guard.hide_stray(Overlay(shown=True), host, lambda: 42, lambda hwnd: True, log.append)
    assert not cover_guard.hide_stray(Overlay(on_screen=True), host, lambda: 42, lambda hwnd: True, log.append)
    assert host.hidden == 0 and log == []


def test_a_hidden_or_missing_cover_needs_nothing():
    host, log = Host(), []
    assert not cover_guard.hide_stray(Overlay(), host, lambda: 42, lambda hwnd: False, log.append)
    assert not cover_guard.hide_stray(Overlay(), host, lambda: 0, lambda hwnd: True, log.append)
    assert host.hidden == 0 and log == []


def test_a_strict_break_keeps_up_only_this_processes_cover(monkeypatch):
    monkeypatch.setattr(win, "window_title", lambda hwnd: "Lockdown overlay")
    monkeypatch.setattr(win, "window_exe", lambda hwnd: "other.exe")
    monkeypatch.setattr(win, "window_pid", lambda hwnd: os.getpid())
    assert win._keep_up(5, {"lockdown.exe"})
    monkeypatch.setattr(win, "window_pid", lambda hwnd: os.getpid() + 1)
    assert not win._keep_up(5, {"lockdown.exe"})


def test_the_cover_glue_cannot_change_a_real_window_from_a_test():
    with pytest.raises(AssertionError):
        overlay._user32().ShowWindow(1, 0)


@pytest.mark.skipif(sys.platform != "win32", reason="the real FindWindowExW is Windows only")
def test_the_real_lookup_never_returns_another_processes_cover():
    # With Lockdown installed and running, its cover window is on this desktop under the same title.
    assert overlay._hwnd("Lockdown overlay") == 0
