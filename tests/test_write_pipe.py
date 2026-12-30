"""Tests for blocker/write_pipe.py and webapi/service_methods.py: the protocol, the tray app's routing, the service's
handler and build, the pipe instances per session, and real pipe round trips on Windows under a test-only pipe name.
Reason: the write pipe has the tray app's changes for the service, and a test must never reach the real pipe.
Defines: test functions and their fakes only."""
import ast
import inspect
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from blocker import write_pipe
from webapi import core, service_methods, service_ops

ID = "0123456789abcdef0123456789abcdef"
ROOT = Path(__file__).resolve().parents[1]
TEST_PREFIX = r"\\.\pipe\Lockdown.Writes.test."
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="named pipes are Windows only")


def wait_for(condition, seconds=5.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return False


# ---------------------------------------------------------------- the protocol

def test_a_request_round_trips_and_malformed_ones_are_refused():
    assert write_pipe.decode_request(write_pipe.encode_request(ID, "antibypass_lock", [1, "a"])) == \
        (ID, "antibypass_lock", [1, "a"])
    for raw in (b"not json", b"[]", b'{"id": "x", "method": "a", "args": []}',
                write_pipe.encode_request(ID.upper(), "a", []), write_pipe.encode_request(ID, "_private", []),
                write_pipe.encode_request(ID, "Upper", []), write_pipe.encode_request(ID, "a\n", []),
                write_pipe.encode_request(ID, "a", {"x": 1})):
        assert write_pipe.decode_request(raw) is None


def test_an_answer_is_read_only_for_its_own_call():
    event = ("dirty", {"page": "dashboard"}, "dashboard")
    raw = write_pipe.encode_reply(ID, {"ok": True, "data": 3}, [event])
    assert write_pipe.decode_reply(raw, ID) == ({"ok": True, "data": 3}, [event])
    assert write_pipe.decode_reply(raw, "f" * 32) is None
    assert write_pipe.decode_reply(write_pipe.encode_reply(ID, [1]), ID) is None
    for bad in (("Bad name", {}, None), ("dirty", {}, 5), ("dirty", {})):
        assert write_pipe.decode_reply(write_pipe.encode_reply(ID, {"ok": True}, [bad]), ID) is None
    assert write_pipe.decode_reply(b"{broken", ID) is None


def test_the_allowed_program_is_lockdown_exe_next_to_the_frozen_service(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", os.path.join("C:\\Program Files\\Lockdown", "LockdownService.exe"))
    assert write_pipe.agent_program() == os.path.join("C:\\Program Files\\Lockdown", "Lockdown.exe")
    assert not write_pipe.same_program(None, "C:\\A\\Lockdown.exe")


@windows_only
def test_a_source_run_allows_the_interpreter_this_process_runs_in():
    from blocker import session_pipes
    assert write_pipe.same_program(write_pipe.agent_program(), session_pipes.Native().image_of(os.getpid()))
    assert write_pipe.same_program("C:\\A\\Lockdown.exe", "c:\\a\\LOCKDOWN.EXE")
    assert not write_pipe.same_program("C:\\A\\Lockdown.exe", "C:\\B\\Lockdown.exe")


# ---------------------------------------------------------------- the tray app's routing

class Writes:
    """The tray app's write pipe client, faked: records each call and answers with `reply` and `events`."""

    def __init__(self, reply=None, events=(), error=None):
        self.calls, self.error = [], error
        self.reply, self.events = reply or {"ok": True, "data": "from the service"}, list(events)

    def call(self, name, args):
        self.calls.append((name, args))
        if self.error:
            raise self.error
        return self.reply, self.events


def ctx_with(writes, known_ticket=None):
    worker = SimpleNamespace(pokes=0)
    worker.poke = lambda: setattr(worker, "pokes", worker.pokes + 1)
    published = []
    ctx = SimpleNamespace(writes=writes, guard=SimpleNamespace(knows=lambda ticket: ticket == known_ticket),
                          hub=SimpleNamespace(status_worker=worker),
                          publish=lambda name, payload, key: published.append((name, payload, key)))
    return ctx, worker, published


def local(ctx, *args):
    return ["ran here", list(args)]


def test_a_service_method_runs_in_the_service_and_its_events_are_published_here():
    writes = Writes(events=[("supervisor_requests_changed", {}, None), ("dirty", {"page": "blocking"}, "blocking")])
    ctx, worker, published = ctx_with(writes)
    assert service_methods.route(ctx, "antibypass_lock", local, ()) == {"ok": True, "data": "from the service"}
    assert writes.calls == [("antibypass_lock", [])] and worker.pokes == 1
    assert published == [("supervisor_requests_changed", {}, "service"), ("dirty", {"page": "blocking"}, "blocking")]


def test_any_other_method_runs_here():
    writes = Writes()
    ctx, _worker, _published = ctx_with(writes)
    assert service_methods.route(ctx, "antibypass_status", local, (1,)) == {"ok": True, "data": ["ran here", [1]]}
    assert writes.calls == []
    assert service_methods.route(SimpleNamespace(), "antibypass_lock", local, ()) == \
        {"ok": True, "data": ["ran here", []]}


def test_a_ticket_call_runs_where_its_ticket_was_issued():
    writes = Writes()
    ctx, _worker, _published = ctx_with(writes, known_ticket="mine")
    for name in service_methods.TICKET_METHODS:
        assert service_methods.route(ctx, name, local, ("mine", "x"))["data"] == ["ran here", ["mine", "x"]]
        assert service_methods.route(ctx, name, local, ("theirs", "x"))["data"] == "from the service"
    assert sorted(writes.calls) == sorted((name, ["theirs", "x"]) for name in service_methods.TICKET_METHODS)


def test_an_unreachable_service_is_reported_and_bad_arguments_never_leave():
    ctx, worker, _published = ctx_with(Writes(error=write_pipe.ServiceUnavailable(
        "The change was not saved. Lockdown's service pipe was not found.")))
    assert service_methods.route(ctx, "pause_start", local, (5,)) == \
        {"ok": False, "error": "The change was not saved. Lockdown's service pipe was not found."}
    assert worker.pokes == 0
    writes = Writes()
    ctx, _worker, _published = ctx_with(writes)
    assert service_methods.route(ctx, "pause_start", local, ({1, 2},))["ok"] is False and writes.calls == []


# ---------------------------------------------------------------- the service's handler

@pytest.fixture
def service_ctx(tmp_path):
    return service_methods.make_service_context(tmp_path / "config.db")


def test_the_handler_runs_only_listed_methods(service_ctx):
    handler = service_methods.Handler(service_ctx)
    assert handler("open_url", ["https://example.com"]) == \
        ({"ok": False, "error": "That change is not made through the service."}, [])
    reply, events = handler("antibypass_lock", [])
    assert reply["ok"] is True and events == []


def test_a_challenge_issued_in_the_service_is_begun_and_ended_there(service_ctx):
    handler = service_methods.Handler(service_ctx)
    asked, _events = handler("antibypass_try", [])
    ticket = asked["data"]["ticket"]
    assert asked["ok"] and asked["data"]["needs_challenge"] and service_ctx.guard.knows(ticket)
    assert handler("challenge_begin", [ticket])[0]["ok"] is True
    assert handler("challenge_cancel", [ticket])[0]["ok"] is True
    assert handler("challenge_submit", [ticket, "x"])[0] == \
        {"ok": False, "error": "This challenge was canceled. Start the change again."}
    assert service_ctx.guard.knows(ticket) and not service_ctx.guard.knows("another")


def test_what_a_method_publishes_in_the_service_comes_back_with_its_answer(service_ctx, monkeypatch):
    def lock(ctx):
        ctx.publish("blocks_changed", {"why": "a test"})
        return 5
    handler = service_methods.Handler(service_ctx)
    assert handler("set_goal", [2]) == ({"ok": True, "data": {"goal": 2}},
                                        [("dirty", {"page": "dashboard"}, "dashboard"),
                                         ("dirty", {"page": "screentime"}, "screentime")])
    monkeypatch.setattr(core.registry, "get", lambda name: (lock, "tighten"))
    assert handler("antibypass_lock", []) == ({"ok": True, "data": 5}, [("blocks_changed", {"why": "a test"}, None)])
    service_ctx.publish("blocks_changed", {})               # (outside a call, with no receiver)
    with service_ctx.collecting() as events:
        pass
    assert events == []


def test_every_listed_method_is_a_registered_write():
    kinds = dict(core.api_methods())
    for name in service_methods.SERVICE_METHODS | service_methods.TICKET_METHODS:
        assert kinds.get(name) in ("tighten", "loosen", "ui"), name


SERVICE_CTX = {"db", "guard", "now", "publish", "hub", "_supervisor_inbox"}     # the parts of the service's Context


def approval_handlers():
    """The functions supervisor_actions.apply runs for an approved request (its `handlers` dict): the service runs them
    now (webapi/approval_service.py)."""
    import importlib
    import supervisor_actions
    found = {}
    for node in ast.walk(ast.parse(inspect.getsource(supervisor_actions.apply))):
        if isinstance(node, ast.Dict):
            for value in node.values:
                found[f"{value.value.id}.{value.attr}"] = getattr(importlib.import_module(f"webapi.{value.value.id}"),
                                                                  value.attr)
    return found


def test_no_moved_method_uses_state_only_the_tray_app_has():
    """Reads each moved method and service operation and the src functions it calls by name: a ctx attribute outside
    SERVICE_CTX (the window, the draft, the catalog ...) is only set in the tray app. A getattr with a computed name is
    not followed."""
    used_re = re.compile(r"\bctx\.([a-z_]\w*)|getattr\(\s*ctx\s*,\s*[\"']([a-z_]\w*)[\"']")
    call_re = re.compile(r"(?<![\w.])(?:([A-Za-z_]\w*)\.)?([A-Za-z_]\w*)\(")
    starts = {name: core.registry.get(name)[0] for name in service_methods.SERVICE_METHODS | service_methods.TICKET_METHODS}
    starts.update(service_ops.OPERATIONS)
    starts.update(approval_handlers())
    for name, start in starts.items():
        todo, seen, used = [start], set(), set()
        while todo:
            fn = todo.pop()
            if fn in seen:
                continue
            seen.add(fn)
            source = inspect.getsource(fn)
            used |= {a or b for a, b in used_re.findall(source)}
            for owner, called in call_re.findall(source):
                target = getattr(fn.__globals__.get(owner), called, None) if owner else fn.__globals__.get(called)
                if inspect.isfunction(target) and \
                        Path(target.__code__.co_filename).resolve().is_relative_to(ROOT / "src"):
                    todo.append(target)
        assert used <= SERVICE_CTX, (name, sorted(used - SERVICE_CTX))


# ---------------------------------------------------------------- the contents of LockdownService.exe

def service_build_excludes():
    """The modules installer/lockdown.spec leaves out of LockdownService.exe (the `svc` Analysis)."""
    tree = ast.parse((ROOT / "installer" / "lockdown.spec").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(getattr(target, "id", None) == "svc" for target in node.targets):
            return next(ast.literal_eval(k.value) for k in node.value.keywords if k.arg == "excludes")
    raise AssertionError("installer/lockdown.spec has no svc Analysis")


class LeftOut:
    """An import hook refusing the modules the service's build leaves out, as LockdownService.exe would."""

    def __init__(self, names):
        self.names = frozenset(names)

    def find_spec(self, name, path=None, target=None):
        if name.partition(".")[0] in self.names:
            raise ImportError(f"{name} is left out of LockdownService.exe")
        return None


def test_the_service_imports_the_webapi_package_with_only_what_its_build_carries():
    left_out = sorted(set(service_build_excludes()) - {"pytest"})
    fakes = ("" if sys.platform == "win32" else                    # (off Windows: the suite's stand-ins for the Win32 API)
             f"sys.path.insert(0, {str(ROOT / 'tests')!r})\n"
             "import conftest\n"
             f"for name in [n for n in sys.modules if n.partition('.')[0] in {left_out!r}]:\n"
             "    del sys.modules[name]\n")
    code = (f"import sys\n{fakes}"
            "class LeftOut:\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            f"        if name.partition('.')[0] in {left_out!r}:\n"
            "            raise ImportError(name + ' is left out of LockdownService.exe')\n"
            "sys.meta_path.insert(0, LeftOut())\n"
            "import webapi.service_methods\n")
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT / "src", capture_output=True, text=True,
                            timeout=120)
    assert result.returncode == 0, result.stderr[-2000:]


def test_the_service_runs_the_anti_bypass_page_with_only_what_its_build_carries(service_ctx, monkeypatch):
    left_out = set(service_build_excludes()) - {"pytest"}          # (this test runs in pytest)
    for name in [name for name in sys.modules if name.partition(".")[0] in left_out]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setattr(sys, "meta_path", [LeftOut(left_out), *sys.meta_path])
    handler = service_methods.Handler(service_ctx)
    captcha = [{"id": "s0", "kind": "captcha", "level": 0, "times": 1}]
    for method, args in (("antibypass_lock", []), ("antibypass_password_set", ["four words", "four words"]),
                         ("supervised_codes_change", ["add", "A friend", "JBSWY3DPEHPK3PXP"]),
                         ("antibypass_recovery_new", []), ("antibypass_recovery_remove", []),
                         ("antibypass_secret_remove", ["password"]), ("antibypass_unlock_to_edit", []),
                         ("pause_start", [30]), ("lockdown_switch_off", []), ("set_goal", [2]),
                         ("category_add", ["A test category", "#3366ff"]), ("manual_create", ["My list"]),
                         ("protection_set_updates", [True, 24]), ("protection_update_now", []),
                         ("break_allow_add", ["notepad.exe"]), ("mode_stop", []), ("display_set", [[], []]),
                         ("digest_set", [True, 0, "19:00"]), ("ui_setting", ["dash.test", "x"]),
                         ("suggest_clear_history", []),
                         ("antibypass_save", [{"phrase": True, "steps": captcha}, True])):
        reply, _events = handler(method, args)
        assert reply["ok"], (method, reply)
    begun, _events = handler("antibypass_totp_begin", [])
    assert begun["ok"] and begun["data"]["qr"].startswith("<svg")
    asked, _events = handler("antibypass_try", [])
    shown, _events = handler("challenge_begin", [asked["data"]["ticket"]])
    assert shown["ok"] and shown["data"]["mode"] == "captcha" and shown["data"]["captcha_image"]
    assert handler("challenge_cancel", [asked["data"]["ticket"]])[0]["ok"] is True


# ---------------------------------------------------------------- the per-session keeper (no Windows pipe)

class FakeError(Exception):
    """pywintypes.error's fields: winerror, funcname, strerror."""

    def __init__(self, winerror, funcname, strerror):
        super().__init__(winerror, funcname, strerror)
        self.winerror, self.funcname, self.strerror = winerror, funcname, strerror


class FakeHandle:
    def __init__(self, first, sid):
        self.first, self.sid, self.closed = first, sid, False

    def Close(self):
        self.closed = True


class FakeNative:
    """Sessions, sign-ins and pipe instances for the keeper; `refuse` instances fail with access denied."""
    error = FakeError

    def __init__(self, sids):
        self.sids, self.handles, self.refuse = dict(sids), [], 0
        self.pipe = SimpleNamespace(CreateNamedPipe=self._create, ConnectNamedPipe=self._listen,
                                    DisconnectNamedPipe=lambda handle: None)

    def sessions(self):
        return list(self.sids)

    def session_sid(self, session):
        if self.sids.get(session) is None:
            raise FakeError(1008, "WTSQueryUserToken", "An attempt was made to reference a token that does not exist.")
        return self.sids[session]

    def security(self, sid, owner=None):
        return sid

    def _create(self, name, open_mode, pipe_mode, instances, out_size, in_size, timeout, security):
        assert name.startswith(TEST_PREFIX)
        if self.refuse:
            self.refuse -= 1
            raise FakeError(5, "CreateNamedPipe", "Access is denied.")
        handle = FakeHandle(bool(open_mode & 0x00080000), security)
        self.handles.append(handle)
        return handle

    def _listen(self, handle, overlapped):
        raise FakeError(536, "ConnectNamedPipe", "Waiting for a process to open the other end of the pipe.")

    def open_for(self, sid):
        return [handle for handle in self.handles if handle.sid == sid and not handle.closed]


def test_each_sign_in_gets_its_own_instances_and_a_refused_one_is_made_again(monkeypatch):
    monkeypatch.setattr(write_pipe, "WATCH_SEC", 0.02)
    native, lines, stop = FakeNative({1: "S-1-5-5-0-111"}), [], threading.Event()
    native.refuse = 1
    server = write_pipe.Server(lambda method, args: ({"ok": True}, []), "C:\\Lockdown\\Lockdown.exe", native=native,
                               log=lines.append, stop=stop, prefix=TEST_PREFIX + secrets.token_hex(8) + ".")
    server.start()
    try:
        assert wait_for(lambda: len(native.open_for("S-1-5-5-0-111")) == write_pipe.INSTANCES)
        assert [h.first for h in native.open_for("S-1-5-5-0-111")] == [True] + [False] * (write_pipe.INSTANCES - 1)
        assert server.ready.is_set()
        assert lines == ["Write pipe: no instance for session 1 (Access is denied.)", "Write pipe: serving session 1"]
        native.sids[1] = "S-1-5-5-0-222"                     # signed out and in again: a new logon SID
        assert wait_for(lambda: not native.open_for("S-1-5-5-0-111")
                        and len(native.open_for("S-1-5-5-0-222")) == write_pipe.INSTANCES)
        native.sids[1] = None                                # nobody signed in
        assert wait_for(lambda: not native.open_for("S-1-5-5-0-222"))
        native.sids[1] = "S-1-5-5-0-333"
        assert wait_for(lambda: len(native.open_for("S-1-5-5-0-333")) == write_pipe.INSTANCES)
        del native.sids[1]                                   # the session ended
        assert wait_for(lambda: not native.open_for("S-1-5-5-0-333"))
    finally:
        stop.set()


# ---------------------------------------------------------------- real pipes (Windows), under a test-only name

@pytest.fixture
def pipe_server():
    """Starts servers on a fresh test-only pipe name, owned by this test's user, and stops them at the end."""
    from blocker import session_pipes
    native = session_pipes.Native()
    prefix = TEST_PREFIX + secrets.token_hex(8) + "."
    assert not prefix.startswith(write_pipe.PIPE_PREFIX)
    stops = []

    def start(handler, program=None):
        stop = threading.Event()
        server = write_pipe.Server(handler, program or native.image_of(os.getpid()), native=native, stop=stop,
                                   owner=native.user, prefix=prefix)
        server.start()
        stops.append(stop)
        assert server.ready.wait(5), "the test pipe was not made"
        return write_pipe.Client(native=native, trusted_owners={native.user}, timeout=5, prefix=prefix)
    yield start, native, prefix
    for stop in stops:
        stop.set()


@windows_only
def test_a_call_reaches_the_handler_and_its_answer_comes_back(pipe_server):
    start, _native, _prefix = pipe_server
    seen = []
    client = start(lambda method, args: (seen.append((method, args)) or {"ok": True, "data": len(args)},
                                         [("dirty", {"page": "blocking"}, "blocking")]))
    assert client.call("antibypass_lock", [1, "two"]) == \
        ({"ok": True, "data": 2}, [("dirty", {"page": "blocking"}, "blocking")])
    assert seen == [("antibypass_lock", [1, "two"])]


@windows_only
def test_a_call_from_another_program_is_refused_before_anything_runs(pipe_server):
    start, _native, _prefix = pipe_server
    seen = []
    client = start(lambda method, args: (seen.append(method) or {"ok": True}, []), program="C:\\Nowhere\\Lockdown.exe")
    with pytest.raises(write_pipe.ServiceUnavailable):           # (disconnected unread, with no answer)
        client.call("antibypass_lock", [])
    assert seen == []


@windows_only
def test_a_pipe_owned_by_anyone_but_the_service_is_not_used(pipe_server):
    start, native, prefix = pipe_server
    seen = []
    start(lambda method, args: (seen.append(method) or {"ok": True}, []))
    client = write_pipe.Client(native=native, timeout=5, prefix=prefix)        # (trusts SYSTEM and Administrators)
    with pytest.raises(write_pipe.ServiceUnavailable, match="owner of the write pipe is not Lockdown's service"):
        client.call("antibypass_lock", [])
    assert seen == []


@windows_only
def test_a_missing_pipe_is_reported_as_missing():
    from blocker import session_pipes
    client = write_pipe.Client(native=session_pipes.Native(), timeout=2,
                               prefix=TEST_PREFIX + "none." + secrets.token_hex(8) + ".")
    with pytest.raises(write_pipe.ServiceUnavailable, match="pipe was not found"):
        client.call("antibypass_lock", [])


@windows_only
def test_the_service_runs_a_guarded_call_that_came_through_a_real_pipe(pipe_server, tmp_path):
    start, _native, _prefix = pipe_server
    ctx = service_methods.make_service_context(tmp_path / "config.db")
    client = start(service_methods.Handler(ctx))
    reply, events = client.call("antibypass_try", [])
    assert reply["ok"] and reply["data"]["needs_challenge"] and ctx.guard.knows(reply["data"]["ticket"])
    assert events == []
    assert client.call("open_url", ["https://example.com"]) == \
        ({"ok": False, "error": "That change is not made through the service."}, [])
