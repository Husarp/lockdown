"""Tests for the backup import in the service (webapi/backup_service.py) and the tray app's part that sends the
backup.
Reason: an import replaces all blocks and settings, and the service must check the content, never a path.
Defines: the env fixture (a tray app whose writes go to its service over Pipe), Clock, Pipe."""
import base64
import json
import random
import zlib
from datetime import datetime
from types import SimpleNamespace

import pytest

import antibypass as ab
import backup
import webapi
from webapi import backup_service, core, draft as drafts, guard, service_methods, settings
from webapi.guard import GuardService

NOW = datetime(2026, 10, 11, 15, 42, 17)


class Clock:
    """Trusted time and the monotonic clock, both set by the test."""

    def __init__(self):
        self.now, self.mono = NOW, 1000.0

    def __call__(self, db=None):
        return self.now

    def tick(self):
        return self.mono


class Pipe:
    """The tray app's write pipe client with the service's Handler at the other end: JSON in both directions, with all
    calls stored in `calls`."""

    def __init__(self, handler):
        self.handler, self.calls = handler, []

    def call(self, name, args):
        self.calls.append((name, list(args)))
        reply, events = self.handler(name, json.loads(json.dumps(args)))
        return json.loads(json.dumps(reply)), [tuple(e) for e in json.loads(json.dumps(events))]


@pytest.fixture
def env(tmp_path, monkeypatch):
    clock = Clock()
    service = service_methods.make_service_context(tmp_path / "config.db", clock)
    service.guard = GuardService(lambda: service.db, clock, monotonic=clock.tick, rng=random.Random(7))
    ctx = webapi.make_context(tmp_path / "config.db", clock=clock)
    ctx.writes = Pipe(service_methods.Handler(service))
    ctx.published, ctx.icons_followed = [], []
    ctx.publish = lambda event, payload=None, key=None: ctx.published.append((event, payload))
    ctx.icon_prefetch = SimpleNamespace(setting_changed=ctx.icons_followed.append)
    ctx.api, ctx.service, ctx.clock = core.build_api(ctx), service, clock
    ctx.db.add_item("Reddit", ["reddit.com"], "site", "manual", [{"rule_type": "permanent"}])
    ctx.file = tmp_path / "b.json"
    monkeypatch.setattr(settings, "_ask_open_path", lambda window: str(ctx.file))
    return ctx


def write_backup(env, items):
    data = backup.export(env.db)
    data["items"] = items
    env.file.write_text(json.dumps(data), encoding="utf-8")


def pick(env, items=()):
    write_backup(env, list(items))
    return env.api.backup_import_pick()["data"]["token"]


def names(env):
    return sorted(i["display_name"] for i in env.service.db.list_items())


def test_the_tray_app_sends_the_content_and_the_service_restores_it(env):
    token = pick(env)
    raw = env.file.read_bytes()
    assert env.api.backup_import_apply(token) == {"ok": True, "data": {"items": 0, "groups": 0}}
    name, (packed, file_name) = env.writes.calls[-1]
    assert name == "backup_import" and file_name == "b.json" and str(env.file.parent) not in packed
    assert zlib.decompress(base64.b64decode(packed)) == raw
    assert names(env) == []


def test_while_locked_the_service_asks_for_the_challenge(env):
    token = pick(env)
    ab.save(env.db, {**ab.settings(env.db), "phrase": True, "length": 30})
    ticket = env.api.backup_import_apply(token)["data"]["ticket"]
    assert env.service.guard.knows(ticket) and not env.guard.knows(ticket) and names(env) == ["Reddit"]
    shown = env.api.challenge_begin(ticket)["data"]
    env.clock.mono += len(shown["phrase"]) * guard.MIN_MS_PER_CHAR / 1000 + 1
    passed = env.api.challenge_submit(ticket, shown["phrase"])
    assert passed["data"]["result"] == {"items": 0, "groups": 0} and names(env) == []


def test_the_draft_the_pages_and_the_icon_service_follow_an_import(env):
    assert env.api.draft_set_autosave(False)["ok"]
    assert env.api.draft_set_setting("notify.enabled.mode", "0")["ok"]          # a pending draft edit
    token = pick(env)
    env.published.clear()
    assert env.api.backup_import_apply(token)["ok"]
    assert not drafts.draft_of(env).dirty
    assert any(event == "draft" and payload["what"] == "discarded" for event, payload in env.published)
    assert {p["page"] for e, p in env.published if e == "dirty"} == set(settings.PAGES)
    assert env.icons_followed


def test_the_service_takes_content_and_never_a_path(env):
    write_backup(env, [])
    for packed, error in ((str(env.file), "Bad request: the backup's content can't be read."),
                          (backup_service.pack(b'{"lockdown": 99, "items": []}'), "That isn't a Lockdown backup file."),
                          (backup_service.pack(b'{"lockdown": 2, "items": [1]}'),
                           "The backup file is damaged and can't be imported."),
                          (backup_service.pack(b"\xff\xfe"), None)):
        reply, events = env.writes.call("backup_import", [packed, "b.json"])
        assert reply["ok"] is False and events == [] and (error is None or reply["error"] == error), reply
    for name in ("", "x" * (backup_service.MAX_NAME + 1), 5):
        reply, _events = env.writes.call("backup_import", [backup_service.pack(env.file.read_bytes()), name])
        assert reply == {"ok": False, "error": "Bad request: a backup expected."}
    assert names(env) == ["Reddit"]


def test_content_that_unpacks_past_the_size_limit_is_refused(env):
    packed = backup_service.pack(b" " * (backup_service.MAX_BACKUP_BYTES + 10))
    assert len(packed) < 100_000
    reply, _events = env.writes.call("backup_import", [packed, "b.json"])
    assert reply == {"ok": False, "error": "That file is too big to be a Lockdown backup."} and names(env) == ["Reddit"]
