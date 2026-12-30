"""Tests for the agent's log lines and listeners after a tray Exit, and for the window notes of tests.
Reason: test runs wrote to the user's real lockdown-newui.log, and a tray Exit in a test looked like the end of the
agent's log.
Defines: test functions only."""
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

import agent
from resident import diag


class FakeTray:
    def __init__(self):
        self.started = self.stopped = False
        self.notify = lambda text: None

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True


def publisher_listener(old, new):
    return None


@pytest.fixture
def keeper(tmp_path, monkeypatch):
    import paths
    monkeypatch.setattr(paths, "LOG_PATH", tmp_path / "lockdown.log")
    hub = SimpleNamespace(listeners=[publisher_listener], snapshot=None)
    toaster = SimpleNamespace(fallback=lambda text: None)
    k = agent.TrayKeeper(FakeTray, hub, toaster, lambda tray: (lambda old, new: None), log=lambda text: None)
    k.show()
    return k


def test_the_agent_log_lines_reach_lockdown_log_after_a_tray_exit(keeper, tmp_path):
    keeper.hide()                                    # (like quit_now of agent._tray_exit)
    agent._log("WARNING written after the tray Exit")
    diag.note("noted after the tray Exit", important=True)
    text = (tmp_path / "lockdown.log").read_text(encoding="utf-8")
    assert ",000 WARNING written after the tray Exit" in text
    assert ",000 WARNING Lockdown window: noted after the tray Exit" in text


def test_a_tray_exit_takes_away_only_the_tray_listener(keeper):
    assert len(keeper.hub.listeners) == 2
    keeper.hide()
    assert keeper.hub.listeners == [publisher_listener]


def test_window_notes_from_tests_stay_in_the_test_folder():
    assert diag.path().parent == Path(os.environ["LOCKDOWN_DATA_DIR"])
    assert diag.path() != Path(tempfile.gettempdir()) / diag.FILE_NAME
