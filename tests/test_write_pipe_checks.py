"""Tests of the write pipe as a program of the signed-in user: forged calls to the service's Handler while Anti-Bypass
is locked, the tray app's own operations with loosening arguments, tickets used 2 times, and real pipe instances under
a test-only name (security, remote clients and clients from another session).
Reason: all programs of the user can connect to the write pipe, and the service must judge each call.
Defines: test functions, their fixtures and the pipe wrappers OtherSession and ModeSpy."""
import json
import os
import platform
import random
import secrets
import sys
import threading
import time
from datetime import datetime, timedelta

import pytest

import antibypass as ab
import config_seal
import modes
import pause
from blocker import write_pipe
from gui.draft import RULE_FIELDS
from webapi import guard, service_methods
from webapi.guard import GuardService

NOW = datetime(2026, 12, 23, 15, 42, 17)          # a Wednesday
GAME_PATH = "C:\\Games\\Game\\game.exe"
TEST_PREFIX = r"\\.\pipe\Lockdown.Writes.test."
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="named pipes are Windows only")


class Clock:
    def __init__(self):
        self.now, self.mono = NOW, 1000.0

    def __call__(self, db=None):
        return self.now

    def tick(self):
        return self.mono


@pytest.fixture
def service(tmp_path):
    """The service's Context on a test database, its guard on the test clock, and the Handler the pipe runs."""
    clock = Clock()
    ctx = service_methods.make_service_context(tmp_path / "config.db", clock)
    ctx.guard = GuardService(lambda: ctx.db, clock, monotonic=clock.tick, rng=random.Random(7))
    ctx.clock, ctx.handler = clock, service_methods.Handler(ctx)
    return ctx


@pytest.fixture
def game(service):
    """A saved app with a daily limit of 30 min and the path it was added with."""
    return service.db.add_item("Game", ["game.exe"], "app", "manual",
                               [{"rule_type": "time_limit", "daily_limit_min": 30}], None, "close", GAME_PATH)


def call(service, method, *args):
    """One forged call as it comes off the pipe: JSON in, JSON out."""
    reply, _events = service.handler(method, json.loads(json.dumps(list(args))))
    return json.loads(json.dumps(reply))


def lock(service, **extra):
    """Anti-Bypass on: a phrase of 30 characters, and `extra`."""
    ab.save(service.db, {**ab.settings(service.db), "phrase": True, "length": 30, **extra})


def state(db):
    """What enforcement reads: the sealed settings and tables, and every usage row."""
    usage = [tuple(row) for row in db.conn.execute("SELECT owner, bucket, seconds FROM usage ORDER BY owner, bucket")]
    return config_seal.content(db.conn), usage


def blocked(db, item_id, now=NOW):
    return any(b["item"]["id"] == item_id for b in db.blocks(now))


def batch(mark, spans=(), openings=()):
    return {"mark": mark.timestamp(), "spans": [list(s) for s in spans], "openings": [list(o) for o in openings],
            "activity": [], "switches": []}


def pass_challenge(service, ticket):
    """Begin the challenge of `ticket` and type its phrase at a human pace. -> the answer to the submit."""
    shown = call(service, "challenge_begin", ticket)["data"]
    service.clock.mono += len(shown["phrase"]) * guard.MIN_MS_PER_CHAR / 1000 + 1
    return call(service, "challenge_submit", ticket, shown["phrase"])


# ---------------------------------------------------------------- forged calls while Anti-Bypass is locked

def loosening_calls(game):
    removal = {"seq": "forged", "items": {}, "removed_items": [game], "groups": {}, "removed_groups": [], "settings": {}}
    return [("pause_start", 30), ("lockdown_switch_off",), ("antibypass_save", {"phrase": False}),
            ("blocking_add_time", game, 30), ("protection_set_list_enabled", "scam", False),
            ("emergency_settings_save", {"enabled": True, "tiers": [{"uses": 10, "per": "day", "minutes": 60}]}),
            ("category_assign", "app", "game.exe", "games"), ("mode_stop",), ("draft_apply", removal),
            ("uninstall_challenge", "Uninstall Lockdown")]


def test_every_loosening_call_from_a_forged_tray_gets_a_ticket_and_changes_nothing(service, game):
    lock(service)
    modes.start(service.db, "work", NOW, NOW + timedelta(hours=1), locked=True)
    before = state(service.db)
    for method, *args in loosening_calls(game):
        reply = call(service, method, *args)
        assert reply["ok"] and reply["data"]["needs_challenge"], (method, reply)
        assert service.guard.knows(reply["data"]["ticket"]), method
        assert state(service.db) == before, method
    assert call(service, "uninstall_passed", reply["data"]["ticket"])["data"] is False


def test_outside_the_allowed_hours_a_ticket_opens_nothing(service):
    lock(service, hours=True, windows=[{"days": [6], "start": "18:00", "end": "20:00"}])
    ticket = call(service, "pause_start", 30)["data"]["ticket"]
    assert call(service, "challenge_begin", ticket)["data"]["mode"] == "closed"
    assert call(service, "challenge_submit", ticket, "anything")["ok"] is False
    assert pause.until(service.db, NOW) is None


def test_a_ticket_works_once_and_a_replaced_one_never(service, game):
    lock(service)
    first = call(service, "pause_start", 30)["data"]["ticket"]
    second = call(service, "blocking_add_time", game, 30)["data"]["ticket"]
    assert call(service, "challenge_begin", first)["ok"] is False
    assert call(service, "challenge_submit", first, "anything")["ok"] is False
    assert pass_challenge(service, second)["data"]["passed"] is True
    shown = call(service, "challenge_begin", second)
    assert shown["ok"] is False and call(service, "challenge_submit", second, "anything")["ok"] is False
    grants = service.db.conn.execute("SELECT seconds FROM usage WHERE bucket LIKE 'extra:%'").fetchall()
    assert [tuple(row) for row in grants] == [(30 * 60,)] and pause.until(service.db, NOW) is None


def test_a_supervisor_code_nobody_set_up_opens_nothing(service):
    lock(service)
    ticket = call(service, "pause_start", 30)["data"]["ticket"]
    assert call(service, "challenge_begin", ticket)["ok"]
    assert call(service, "challenge_submit", ticket, {"supervisor": "123456"})["ok"] is False
    assert pause.until(service.db, NOW) is None


def test_a_call_outside_the_listed_ones_runs_nothing(service):
    for method in ("open_url", "antibypass_status", "ui_setting_raw", "set_setting"):
        assert call(service, method, "x") == {"ok": False, "error": "That change is not made through the service."}


# ---------------------------------------------------------------- the tray app's own operations, forged

def test_a_usage_batch_cannot_add_time_to_a_limit(service, game):
    db, owner, day = service.db, f"item:{game}", "day:2026-12-23"
    db.add_usage([(owner, day)], 31 * 60, NOW.date())          # (the 30 min of today are used up)
    assert blocked(db, game)
    grant = f"extra:{day}"
    for forged in (batch(NOW, openings=[(owner, grant, "2026-12-23", 100_000)]),
                   batch(NOW, spans=[(owner, grant, (NOW - timedelta(hours=1)).isoformat(), NOW.isoformat())])):
        assert call(service, "usage_flush", forged)["ok"] is False
    assert db.usage_of([(owner, grant)])[(owner, grant)] == 0 and blocked(db, game)


def test_counted_time_and_openings_still_go_in(service, game):
    owner, lo = f"item:{game}", (NOW - timedelta(seconds=30)).isoformat()
    counted = batch(NOW, spans=[(owner, "day:2026-12-23", lo, NOW.isoformat()), (owner, "week:w2026-12-21", lo, NOW.isoformat())],
                    openings=[(owner, "op:i1switch_limit:2026-12-23", "2026-12-23", 1), (owner, "sw:2026-12-23", "2026-12-23", 2)])
    assert call(service, "usage_flush", counted)["ok"]
    used = service.db.usage_of([(owner, "day:2026-12-23"), (owner, "op:i1switch_limit:2026-12-23"), (owner, "sw:2026-12-23")])
    assert used == {(owner, "day:2026-12-23"): 30, (owner, "op:i1switch_limit:2026-12-23"): 1, (owner, "sw:2026-12-23"): 2}


def test_a_usage_row_made_early_cannot_hide_the_time_counted_into_it_later(service):
    db = service.db
    item = db.add_item("Game", ["game.exe"], "app", "manual", [{"rule_type": "time_limit", "monthly_limit_min": 60}],
                       None, "close", None)
    owner, bucket = f"item:{item}", "month:m2027-02"
    early = batch(NOW, spans=[(owner, bucket, (NOW - timedelta(seconds=1)).isoformat(), NOW.isoformat())])
    assert call(service, "usage_flush", early)["ok"]                    # (February's row, made in December)
    later = service.clock.now = datetime(2027, 2, 25, 12, 0)
    spans = [(owner, bucket, (later - timedelta(minutes=61)).isoformat(), later.isoformat())]
    assert call(service, "usage_flush", batch(later, spans=spans))["ok"]
    assert blocked(db, item, later)


def test_installed_games_never_take_a_blocked_app_out_of_distracting(service):
    db = service.db
    item = db.add_item("Counter-Strike", ["cs2.exe"], "app", "manual", [], None, "close", None)
    modes.start(db, "work", NOW, None)
    assert blocked(db, item)
    assert call(service, "games_seed", ["cs2.exe", "newgame.exe"])["ok"]
    assert ("app", "cs2.exe") not in db.categories() and blocked(db, item)
    assert db.categories()[("app", "newgame.exe")] == "games"


def test_a_draft_cannot_change_the_path_of_a_saved_app(service, game):
    lock(service)
    db = service.db
    saved = next(i for i in db.list_items() if i["id"] == game)
    item = {k: saved[k] for k in ("display_name", "target", "item_type", "source", "notify", "block_type", "disabled")}
    item["rules"] = [{k: v for k, v in r.items() if k in RULE_FIELDS} for r in saved["rules"]]
    for path in ("C:\\Elsewhere\\game.exe", None):
        change = {"seq": "forged", "items": {str(game): {**item, "app_path": path}}, "removed_items": [], "groups": {},
                  "removed_groups": [], "settings": {}}
        reply = call(service, "draft_apply", change)
        assert reply["ok"] and reply["data"] == {"saved": True}, reply
        assert next(i for i in db.list_items() if i["id"] == game)["app_path"] == GAME_PATH
    added = {**item, "display_name": "Tool", "target": "tool.exe", "app_path": "C:\\Tools\\tool.exe",
             "rules": [{"rule_type": "permanent"}]}
    change = {"seq": "new", "items": {"-1": added}, "removed_items": [], "groups": {}, "removed_groups": [], "settings": {}}
    assert call(service, "draft_apply", change)["ok"]
    assert any(i["target"] == "tool.exe" and i["app_path"] == "C:\\Tools\\tool.exe" for i in db.list_items())


# ---------------------------------------------------------------- real pipe instances, under a test-only name

class OtherSession:
    """The real Native, with every client reported as one from the next session."""

    def __init__(self, native):
        self._native = native

    def __getattr__(self, name):
        return getattr(self._native, name)

    def client_session(self, handle):
        return self._native.client_session(handle) + 1


class ModeSpy:
    """The real Native, with the pipe mode of every instance it makes kept in `modes`."""

    def __init__(self, native):
        self._native, self.modes = native, []
        spy, real = self, native.pipe

        class Pipe:
            def __getattr__(self, name):
                return getattr(real, name)

            def CreateNamedPipe(self, name, open_mode, pipe_mode, *rest):
                spy.modes.append(pipe_mode)
                return real.CreateNamedPipe(name, open_mode, pipe_mode, *rest)
        self.pipe = Pipe()

    def __getattr__(self, name):
        return getattr(self._native, name)


@pytest.fixture
def pipes():
    """Starts servers on a fresh test-only name, owned by this test's user, and stops them at the end."""
    from blocker import session_pipes
    native = session_pipes.Native()
    prefix = TEST_PREFIX + secrets.token_hex(8) + "."
    assert not prefix.startswith(write_pipe.PIPE_PREFIX)
    stops = []

    def start(handler, wrapped=None):
        stop = threading.Event()
        server = write_pipe.Server(handler, native.image_of(os.getpid()), native=wrapped or native, stop=stop,
                                   owner=native.user, prefix=prefix)
        server.start()
        stops.append(stop)
        assert server.ready.wait(5), "the test pipe was not made"
        return write_pipe.Client(native=native, trusted_owners={native.user}, timeout=5, prefix=prefix)
    yield start, native, prefix + str(native.session)
    for stop in stops:
        stop.set()


@windows_only
def test_an_instance_admits_system_administrators_and_the_sign_in_only(pipes):
    from blocker import session_pipes
    start, native, name = pipes
    start(lambda method, args: ({"ok": True}, []))
    handle = native.file.CreateFile(name, session_pipes.CLIENT_ACCESS, 0, None, 3, session_pipes.SQOS_IDENTIFICATION, None)
    try:
        sec = native.sec
        sd = sec.GetSecurityInfo(handle, sec.SE_KERNEL_OBJECT,
                                 sec.OWNER_SECURITY_INFORMATION | sec.DACL_SECURITY_INFORMATION)
        dacl = sd.GetSecurityDescriptorDacl()
        aces = [dacl.GetAce(i) for i in range(dacl.GetAceCount())]
    finally:
        handle.Close()
    assert sec.ConvertSidToStringSid(sd.GetSecurityDescriptorOwner()) == native.user
    assert sd.GetSecurityDescriptorControl()[0] & 0x1000           # SE_DACL_PROTECTED: nothing inherited
    assert [(kind, mask, sec.ConvertSidToStringSid(sid)) for kind, mask, sid in aces] == [
        ((0, 0), 0x1F01FF, "S-1-5-18"), ((0, 0), 0x1F01FF, "S-1-5-32-544"),
        ((0, 0), session_pipes.CLIENT_ACCESS, native.own_logon_sid)]
    assert native.own_logon_sid.startswith("S-1-5-5-")             # (a logon SID belongs to one sign-in)


@windows_only
def test_every_instance_turns_remote_clients_away(pipes):
    start, native, name = pipes
    spy, seen = ModeSpy(native), []
    start(lambda method, args: (seen.append(method) or {"ok": True}, []), spy)
    assert len(spy.modes) == write_pipe.INSTANCES and all(mode & 0x8 for mode in spy.modes)   # REJECT_REMOTE_CLIENTS
    from blocker import session_pipes
    for host in ("localhost", "127.0.0.1", platform.node()):
        remote = "\\\\" + host + name[3:]                              # (\\host\pipe\... is a network path)
        with pytest.raises(native.error):
            native.file.CreateFile(remote, session_pipes.CLIENT_ACCESS, 0, None, 3,
                                   session_pipes.SQOS_IDENTIFICATION, None)
    assert seen == []


@windows_only
def test_a_client_in_another_session_is_refused_before_anything_runs(pipes):
    start, native, _name = pipes
    seen = []
    client = start(lambda method, args: (seen.append(method) or {"ok": True}, []), OtherSession(native))
    with pytest.raises(write_pipe.ServiceUnavailable):           # (disconnected unread, with no answer)
        client.call("pause_start", [30])
    assert seen == []


@windows_only
def test_a_refused_client_that_sends_nothing_is_disconnected_at_once(pipes):
    from blocker import session_pipes
    start, native, name = pipes
    start(lambda method, args: ({"ok": True}, []), OtherSession(native))      # (every client is refused)
    native.pipe.WaitNamedPipe(name, 2000)
    handle = native.file.CreateFile(name, session_pipes.CLIENT_ACCESS, 0, None, 3,
                                    session_pipes.SQOS_IDENTIFICATION, None)
    try:
        deadline = time.monotonic() + 2      # (it could hold its instance for READ_REQUEST_SEC, 5 s)
        while True:
            try:
                native.pipe.PeekNamedPipe(handle, 0)
            except native.error:
                break                        # (the service disconnected it)
            assert time.monotonic() < deadline, "the refused client still holds its instance"
            time.sleep(0.02)
    finally:
        handle.Close()


@windows_only
def test_a_forged_call_through_a_real_pipe_still_needs_the_challenge(pipes, service):
    start, _native, _name = pipes
    lock(service)
    client = start(service.handler)
    reply, _events = client.call("lockdown_switch_off", [])
    assert reply["ok"] and reply["data"]["needs_challenge"] and not ab.is_off(service.db)
    reply, _events = client.call("usage_flush", [batch(NOW, openings=[("item:1", "extra:day:2026-12-23", "2026-12-23", 600)])])
    assert reply["ok"] is False
