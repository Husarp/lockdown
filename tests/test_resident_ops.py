"""Tests for the tray app's own writes made by the service (webapi/resident_ops.py, usage_service.py,
uninstall_service.py) and the tray side that sends them (service_writes.py, applog.use_service, db.Database).
Reason: only the service writes config.db, and each of these writes must be checked there.
Defines: the service fixture, Client (a write pipe client with the service's Handler at the other end)."""
import json
import random
import sqlite3
from datetime import datetime, timedelta

import pytest

import antibypass as ab
import applog
import digest
import emergency
import retention
import service_writes
from blocker.write_pipe import ServiceUnavailable
from db import Database
from webapi import guard, service_methods
from webapi.guard import GuardService

NOW = datetime(2026, 10, 11, 15, 42, 17)


class Clock:
    def __init__(self):
        self.now, self.mono = NOW, 1000.0

    def __call__(self, db=None):
        return self.now

    def tick(self):
        return self.mono


class Client:
    """The agent's write pipe client with the service's Handler at the other end (JSON both ways). The Handler runs as
    the service does, in a process whose own writes are not sent anywhere. `down` fails every call as an unreachable
    service does."""

    def __init__(self, handler):
        self.handler, self.down, self.calls = handler, False, []

    def call(self, name, args):
        self.calls.append(name)
        if self.down:
            raise ServiceUnavailable("The change was not saved. Lockdown's service pipe was not found.")
        agent_client, agent_log = service_writes._client[0], applog._service[0]
        service_writes._client[0] = applog._service[0] = None
        try:
            reply, events = self.handler(name, json.loads(json.dumps(args)))
        finally:
            service_writes._client[0], applog._service[0] = agent_client, agent_log
        return json.loads(json.dumps(reply)), events


@pytest.fixture
def service(tmp_path, monkeypatch):
    clock = Clock()
    ctx = service_methods.make_service_context(tmp_path / "config.db", clock)
    ctx.guard = GuardService(lambda: ctx.db, clock, monotonic=clock.tick, rng=random.Random(7))
    ctx.clock, ctx.client = clock, Client(service_methods.Handler(ctx))
    monkeypatch.setattr(service_writes, "_client", [None])
    monkeypatch.setattr(applog, "_service", [None])
    monkeypatch.setattr(applog, "_unsent", [])
    return ctx


def agent(service, monkeypatch):
    """This process as the agent: its writes go to the service."""
    monkeypatch.setattr(service_writes, "_client", [service.client])
    monkeypatch.setattr(applog, "_service", [service.client])


def call(service, name, *args):
    return service.client.call(name, list(args))[0]


def lines(db):
    return [(row["source"], row["kind"], row["text"]) for row in applog.query(db.conn)]


# ---------------------------------------------------------------- the tray side

def test_a_write_runs_here_without_a_pipe_and_goes_to_the_service_with_one(service, monkeypatch, tmp_path):
    local = Database(tmp_path / "local.db")
    service_writes.write(local, "agent_exited", True)
    assert local.get_setting(ab.EXITED_KEY) == "1" and service.db.get_setting(ab.EXITED_KEY, "") == ""
    agent(service, monkeypatch)
    service_writes.write(local, "agent_exited", True)
    assert service.db.get_setting(ab.EXITED_KEY) == "1" and service.client.calls == ["agent_exited"]
    with pytest.raises(service_writes.Refused, match="on or off"):
        service_writes.write(local, "agent_exited", "yes")
    service.client.down = True
    with pytest.raises(service_writes.Refused, match="pipe was not found"):
        service_writes.write(local, "agent_exited", False)


def test_the_agents_app_log_lines_are_written_by_the_service_and_kept_while_it_cant_be_asked(service, monkeypatch):
    agent(service, monkeypatch)
    assert applog.record("change", "Blocked Reddit", service.db) is True
    service.client.down = True
    assert applog.record("problem", "One kept while the service was away") is False
    service.client.down = False
    applog.record("change", "Blocked Twitch")
    assert [text for _s, _k, text in lines(service.db)][:3] == \
        ["Blocked Twitch", "One kept while the service was away", "Blocked Reddit"]
    assert all(source == "agent" for source, _k, _t in lines(service.db))
    assert call(service, "applog_record", "not-a-kind", "x")["ok"] is False


def test_the_agents_start_and_stop_are_written_by_the_service(service, monkeypatch):
    agent(service, monkeypatch)
    applog.process_started(None, "9.9.9", extra="--tray")
    applog.process_stopped(None)
    kinds = [kind for _s, kind, _t in lines(service.db)]
    assert kinds[:2] == ["stop", "start"] and service.db.get_setting(applog.RUN_KEY + "agent") == ""
    assert call(service, "applog_started", "not a version", "")["ok"] is False


def test_the_agent_never_migrates_config_db_itself(service, monkeypatch, tmp_path):
    behind = tmp_path / "config.db"
    Database(behind).conn.execute("PRAGMA user_version=1")
    agent(service, monkeypatch)
    Database(behind)                                      # (the service brought it up to date)
    assert "database_migrate" in service.client.calls
    service.client.calls.clear()
    Database(behind)
    assert "database_migrate" not in service.client.calls
    raw = sqlite3.connect(behind)
    raw.execute("PRAGMA user_version=1")
    raw.close()
    service.client.down = True
    with pytest.raises(service_writes.Refused):
        Database(behind)


# ---------------------------------------------------------------- the service's checks

def test_each_operation_checks_what_it_writes(service):
    for name, args in (("reminder_logged", ["break", "exploded"]), ("reminder_logged", ["", "taken"]),
                       ("alerts_saved", [{"x": 1}]), ("alerts_saved", [{"5": "soon"}]), ("games_seed", [["C:\\a.exe"]]),
                       ("games_seed", [["notes.txt"]]), ("update_said", ["latest"]),
                       ("update_checked", [{"version": "9.9.9", "url": "http://x", "newer": True}]),
                       ("icons_download", [1]), ("bedtime_emergency", [5])):
        assert call(service, name, *args)["ok"] is False, name
    assert call(service, "reminder_logged", "break", "taken")["ok"]
    assert call(service, "alerts_saved", {"5": 1.5, "null": 2})["ok"]
    assert json.loads(service.db.get_setting("notify.last_alert")) == {"5": 1.5, "null": 2}
    assert call(service, "games_seed", ["hollowgame.exe"])["ok"]
    assert call(service, "update_checked", {"version": "9.9.9", "url": "https://example.com/x", "newer": True})["ok"]
    assert call(service, "update_said", "9.9.9")["ok"] and call(service, "update_snoozed")["ok"]


def test_the_weekly_summary_and_retention_use_the_services_date(service):
    assert call(service, "digest_shown")["ok"] and not digest.due(service.db, NOW.replace(hour=23))
    answer = call(service, "retention_run")["data"]
    assert answer["done"] is True and not retention.due(service.db, NOW.date())


def test_the_bedtime_emergency_spends_a_use_only_when_one_is_left(service):
    service.db.set_setting("emergency.enabled", "0")
    assert call(service, "bedtime_emergency", None)["ok"] is False
    service.db.set_setting("emergency.enabled", "1")
    reply = call(service, "bedtime_emergency", None)
    assert reply["ok"], reply
    assert datetime.fromisoformat(reply["data"]) > NOW and emergency.alerts_paused_until(service.db, NOW)


def test_a_usage_batch_is_checked_before_it_is_written(service):
    mark = NOW.timestamp()
    lo, hi = (NOW - timedelta(seconds=10)).isoformat(), NOW.isoformat()
    good = {"mark": mark, "spans": [["item:1", "day:2026-10-11", lo, hi]], "openings": [],
            "activity": [["2026-10-11 15:42", "game.exe", "", 10, 10]], "switches": [[NOW.strftime("%Y-%m-%d %H:%M:%S"), "game.exe", ""]]}
    for bad in ({**good, "mark": mark + 3600}, {**good, "spans": [["item:1", "day:2026-10-11", hi, lo]]},
                {**good, "activity": [["2026-10-11 15:42", "game.exe", "", 500, 10]]},
                {**good, "activity": [["2026-10-11 15:42", "game.exe", "", 10, 20]]},
                {**good, "openings": [["item:1", "day:2026-10-11", "2026-10-11", -1]]},
                {**good, "mark": None}):
        assert call(service, "usage_flush", bad)["ok"] is False, bad
    assert call(service, "usage_flush", good)["ok"]
    assert service.db.usage_of([("item:1", "day:2026-10-11")])[("item:1", "day:2026-10-11")] >= 9


def test_the_uninstallers_challenge_is_held_by_the_services_guard(service):
    ab.save(service.db, {**ab.settings(service.db), "phrase": True, "length": 30})
    ticket = call(service, "uninstall_challenge", "Uninstall Lockdown")["data"]["ticket"]
    assert service.guard.knows(ticket)
    assert call(service, "uninstall_passed", ticket)["data"] is False
    shown = call(service, "challenge_begin", ticket)["data"]
    service.clock.mono += len(shown["phrase"]) * guard.MIN_MS_PER_CHAR / 1000 + 1
    assert call(service, "challenge_submit", ticket, shown["phrase"])["data"]["passed"] is True
    assert call(service, "uninstall_passed", ticket)["data"] is True
    assert call(service, "uninstall_passed", ticket)["data"] is False          # (valid once)


def test_a_shown_notice_is_kept_in_the_history_by_the_service(service, monkeypatch):
    from webapi import resident_ops
    agent(service, monkeypatch)
    service_writes.write(None, "notification_recorded", 1760190137.5, "Reddit is blocked now")
    assert service.db.notification_history() == [{"timestamp": 1760190137.5, "message": "Reddit is blocked now"}]
    service_writes.write(None, "notification_recorded", 1760190138, "x" * (resident_ops.MAX_NOTICE + 10))
    assert len(service.db.notification_history()[0]["message"]) == resident_ops.MAX_NOTICE
    for args in ((None, "x"), (True, "x"), (-1, "x"), (1e12, "x"), (1760190139, ""), (1760190139, 5)):
        with pytest.raises(service_writes.Refused, match="a time and a notice"):
            service_writes.write(None, "notification_recorded", *args)
    assert len(service.db.notification_history()) == 2


# ---------------------------------------------------------------- config.db, read-only in the tray app

def test_the_agent_opens_config_db_read_only_and_a_write_from_it_fails_loudly(service, monkeypatch):
    service.db.set_setting("ui.theme", "dark")
    agent(service, monkeypatch)
    tray = Database(service.db.path)
    try:
        assert tray.read_only and tray.get_setting("ui.theme") == "dark"
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            tray.set_setting("ui.theme", "light")
        own = Database(service.db.path, service=True)       # (the service's own connection, in this same process)
        assert not own.read_only
        own.set_setting("ui.theme", "light")
        own.close()
        assert tray.get_setting("ui.theme") == "light"
    finally:
        tray.close()


def test_the_agent_reads_config_db_while_the_service_is_stopped(service, monkeypatch, tmp_path):
    path = tmp_path / "stopped.db"
    own = Database(path, service=True)
    own.set_setting("ui.theme", "dark")
    own.close()                                     # (the service's last connection: SQLite deletes the WAL files)
    assert not path.with_name("stopped.db-wal").exists() and not path.with_name("stopped.db-shm").exists()
    agent(service, monkeypatch)
    tray = Database(path)
    try:
        assert tray.read_only and tray.get_setting("ui.theme") == "dark"
    finally:
        tray.close()
