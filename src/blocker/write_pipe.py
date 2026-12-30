"""The write pipe: the tray app sends 1 Api call per connection to the service, and the service runs the call and
answers.
Reason: only the service writes config.db. Changes from the tray app are accepted only from the installed Lockdown.exe
in the signed-in user's own session.
Defines: PIPE_PREFIX, MAX_MESSAGE, CALL_TIMEOUT_SEC, ServiceUnavailable, encode_request, decode_request,
encode_reply, decode_reply, agent_program, same_program, Server, Client."""
import json
import os
import re
import secrets
import sys
import threading
import time

from blocker import session_pipes

PIPE_PREFIX = r"\\.\pipe\Lockdown.Writes.v1."
MAX_MESSAGE = 4 * 1024 * 1024
CALL_TIMEOUT_SEC = 30.0       # an answer to the challenge checks a password hash on the way
READ_REQUEST_SEC = 5.0        # a connected client sends its request within this, and reads the answer within it too
POLL_SEC = 0.005              # while a call is under way
IDLE_SEC = 0.05               # while an instance waits for a client
WATCH_SEC = 5.0               # interval for checking the sessions and their signed-in users
INSTANCES = 2                 # per session: a second call doesn't wait for the first one
_NAME = re.compile(r"[a-z][a-z0-9_]*")       # a method or event name
_HEX = frozenset("0123456789abcdef")
# The Windows error numbers this file reacts to
FILE_NOT_FOUND, BROKEN_PIPE, PIPE_BUSY, NO_DATA, PIPE_CONNECTED = 2, 109, 231, 232, 535


class ServiceUnavailable(Exception):
    """The service's write pipe isn't there, isn't the service's, or didn't answer."""


def encode_request(call_id, method, args) -> bytes:
    return json.dumps({"id": call_id, "method": method, "args": args}, separators=(",", ":")).encode("utf-8")


def decode_request(raw):
    """(id, method, args) of a request, or None for anything malformed."""
    try:
        value = json.loads(raw)
        call_id, method, args = value["id"], value["method"], value["args"]
    except (ValueError, UnicodeError, RecursionError, KeyError, TypeError):
        return None
    if not (isinstance(call_id, str) and len(call_id) == 32 and set(call_id) <= _HEX):
        return None
    if not (isinstance(method, str) and _NAME.fullmatch(method) and isinstance(args, list)):
        return None
    return call_id, method, args


def encode_reply(call_id, reply, events=()) -> bytes:
    """The answer to call `call_id`: the method's reply, and the events it published for the page as
    [name, payload, key] (the arguments of the window's Publisher.publish)."""
    return json.dumps({"id": call_id, "reply": reply, "events": [list(event) for event in events]},
                      separators=(",", ":")).encode("utf-8")


def decode_reply(raw, call_id):
    """(reply, events) of the answer to `call_id`, or None when the answer is for another call or malformed."""
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError, RecursionError):
        return None
    if not isinstance(value, dict) or value.get("id") != call_id or not isinstance(value.get("reply"), dict):
        return None
    events = value.get("events")
    if not isinstance(events, list) or not all(
            isinstance(event, list) and len(event) == 3 and isinstance(event[0], str) and _NAME.fullmatch(event[0])
            and (event[2] is None or isinstance(event[2], str)) for event in events):
        return None
    return value["reply"], [tuple(event) for event in events]


def agent_program() -> str:
    """The program allowed to send writes: Lockdown.exe next to the frozen service, else the Python interpreter a
    source run's tray app runs in (a venv's python.exe starts that interpreter)."""
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(sys.executable), "Lockdown.exe")
    return getattr(sys, "_base_executable", None) or sys.executable


def same_program(a, b) -> bool:
    return bool(a and b) and os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


class Server:
    """Answers write calls. User sessions have INSTANCES pipe instances that admit only the logon SID of the signed-in
    user. A client from another session, or any program except `program`, is disconnected at the connection, unread
    and unanswered.
    `handler(method, args)` -> (reply, events)."""

    def __init__(self, handler, program, native=None, log=None, stop=None, owner=None, prefix=PIPE_PREFIX):
        self.handler, self.program, self.native, self.prefix = handler, program, native, prefix
        self.log = log or (lambda text: None)
        self.stop = stop or threading.Event()
        self.owner = owner                  # the owner SID in a test run (None: SYSTEM / Administrators)
        self.ready = threading.Event()      # set once a session has an instance
        self._sessions: dict = {}           # session -> Event set when that session ended

    def start(self) -> threading.Thread:
        thread = threading.Thread(target=self._watch, name="lockdown-write-pipe", daemon=True)
        thread.start()
        return thread

    def _watch(self):
        """A keeper for each user session that appears; a session that ended takes its keeper with it."""
        try:
            self.native = self.native or session_pipes.Native()
        except Exception as error:
            self.log(f"Write pipe: not started ({error})")
            return
        while not self.stop.is_set():
            try:
                live = set(self.native.sessions())
            except self.native.error as error:
                self.log(f"Write pipe: the session list could not be read ({error.strerror})")
                live = set(self._sessions)
            for session in set(self._sessions) - live:
                self._sessions.pop(session).set()
            for session in live - set(self._sessions):
                gone = self._sessions[session] = threading.Event()
                threading.Thread(target=self._keep, args=(session, gone), daemon=True,
                                 name=f"lockdown-write-pipe-{session}").start()
            self.stop.wait(WATCH_SEC)
        for gone in self._sessions.values():
            gone.set()

    def _keep(self, session, gone):
        """The session's instances for the user signed in there now: a sign-in with another logon SID (the next user,
        or the same one signed in again) gets new instances, nobody signed in gets none, and a refused one is made
        again."""
        sid, ended, threads, failed = None, threading.Event(), [], False
        while not (self.stop.is_set() or gone.is_set()):
            try:
                signed_in = self.native.session_sid(session)
            except self.native.error:
                signed_in = None
            if signed_in != sid or (sid and not threads):
                ended.set()
                for thread in threads:
                    thread.join(CALL_TIMEOUT_SEC)
                sid, ended, threads = signed_in, threading.Event(), []
                if sid:
                    threads, error = self._open(session, sid, ended)
                    if threads:
                        self.ready.set()
                        self.log(f"Write pipe: serving session {session}" + (
                            f" with {len(threads)} of {INSTANCES} instances ({error.strerror})" if error else ""))
                        failed = False
                    elif not failed:
                        failed = True
                        self.log(f"Write pipe: no instance for session {session} ({error.strerror})")
            gone.wait(WATCH_SEC)
        ended.set()

    def _open(self, session, sid, ended):
        """Makes the instances one after another, the first with FIRST_PIPE_INSTANCE (a pipe of this name that another
        program made first is never joined), and a thread for each. -> (threads, the error that stopped it or None)."""
        native, threads = self.native, []
        for index in range(INSTANCES):
            try:
                handle = native.pipe.CreateNamedPipe(
                    # PIPE_ACCESS_DUPLEX (+ FILE_FLAG_FIRST_PIPE_INSTANCE)
                    self.prefix + str(session), 0x00000003 | (0x00080000 if index == 0 else 0),
                    0x0000000F,  # REJECT_REMOTE_CLIENTS | TYPE_MESSAGE | READMODE_MESSAGE | NOWAIT
                    INSTANCES, MAX_MESSAGE, MAX_MESSAGE, 0, native.security(sid, self.owner))
            except native.error as error:
                return threads, error
            thread = threading.Thread(target=self._serve, args=(handle, session, ended), daemon=True,
                                      name=f"lockdown-write-pipe-{session}-{index}")
            thread.start()
            threads.append(thread)
        return threads, None

    def _serve(self, handle, session, ended):
        native = self.native
        try:
            while not (self.stop.is_set() or ended.is_set()):
                if not self._connected(handle, ended):
                    continue
                try:
                    self._answer(handle, session)
                except Exception as error:
                    self.log(f"Write pipe: a call could not be answered ({error!r})")
                finally:
                    try:
                        native.pipe.DisconnectNamedPipe(handle)
                    except native.error:
                        pass
        finally:
            handle.Close()

    def _connected(self, handle, ended) -> bool:
        native = self.native
        try:
            result = native.pipe.ConnectNamedPipe(handle, None)
        except native.error as error:
            result = error.winerror
        if result in (0, PIPE_CONNECTED):
            return True
        if result == NO_DATA:                    # a client that connected and closed: reset the instance
            try:
                native.pipe.DisconnectNamedPipe(handle)
            except native.error:
                pass
        ended.wait(IDLE_SEC)
        return False

    def _answer(self, handle, session):
        native = self.native
        # A refused client is disconnected before its request is read.
        client_session, image = native.client_session(handle), native.client_image(handle)
        if client_session != session:
            self.log(f"Write pipe: refused a client of session {client_session} on the pipe of session {session}")
            return
        if not same_program(image, self.program):
            self.log(f"Write pipe: refused {image or 'a program whose path Windows did not report'}")
            return
        raw = self._read(handle, time.monotonic() + READ_REQUEST_SEC)
        request = decode_request(raw) if raw is not None else None
        if request is None:
            return
        call_id, method, args = request
        try:
            reply, events = self.handler(method, args)
        except Exception as error:
            self.log(f"Write pipe: {method} raised {error!r} in the service")
            reply, events = {"ok": False, "error": f"The service could not run {method}."}, []
        try:
            payload = encode_reply(call_id, reply, events)
        except (TypeError, ValueError) as error:
            self.log(f"Write pipe: the answer to {method} could not be encoded ({error})")
            payload = encode_reply(call_id, {"ok": False,
                                             "error": f"The service could not send the answer to {method}."})
        if len(payload) > MAX_MESSAGE:
            payload = encode_reply(call_id, {"ok": False, "error": "The answer was too large to send."})
        try:
            native.file.WriteFile(handle, payload)
        except native.error:
            return
        self._until_closed(handle, time.monotonic() + READ_REQUEST_SEC)

    def _read(self, handle, deadline):
        native = self.native
        while time.monotonic() < deadline and not self.stop.is_set():
            try:
                _data, _total, left = native.pipe.PeekNamedPipe(handle, 0)
            except native.error:
                return None
            if left:
                if left > MAX_MESSAGE:
                    return None
                try:
                    status, data = native.file.ReadFile(handle, left)
                except native.error:
                    return None
                return data if status == 0 else None
            time.sleep(POLL_SEC)
        return None

    def _until_closed(self, handle, deadline):
        """Disconnecting throws away an answer the client hasn't read: wait until the client closes its end."""
        native = self.native
        while time.monotonic() < deadline and not self.stop.is_set():
            try:
                native.pipe.PeekNamedPipe(handle, 0)
            except native.error:
                return
            time.sleep(POLL_SEC)


class Client:
    """The tray app's end: one connection per call to its own session's write pipe, used only when the pipe's owner is
    SYSTEM or Administrators (the service). call() -> (reply, events)."""

    def __init__(self, native=None, trusted_owners=(session_pipes.SYSTEM_SID, session_pipes.ADMINS_SID),
                 timeout=CALL_TIMEOUT_SEC, prefix=PIPE_PREFIX):
        self._native, self.trusted_owners, self.timeout = native, frozenset(trusted_owners), timeout
        self.prefix = prefix
        self._lock = threading.Lock()

    def _get_native(self):
        with self._lock:
            if self._native is None:
                self._native = session_pipes.Native()
            return self._native

    def call(self, method, args):
        native = self._get_native()
        call_id = secrets.token_hex(16)
        payload = encode_request(call_id, method, list(args))
        if len(payload) > MAX_MESSAGE:
            raise ServiceUnavailable("That change is too large to send to Lockdown's service.")
        name = self.prefix + str(native.session)
        deadline = time.monotonic() + self.timeout
        handle = self._open(native, name, deadline)
        try:
            if native.pipe_owner(handle) not in self.trusted_owners:
                raise ServiceUnavailable("Nothing was sent. The owner of the write pipe is not Lockdown's service.")
            try:
                # Message read mode is set before the request. A mode change fails (ERROR_PIPE_BUSY) while the request
                # is unread in the pipe. _read polls PeekNamedPipe to end at the deadline.
                native.pipe.SetNamedPipeHandleState(handle, 0x00000002, None, None)
                native.file.WriteFile(handle, payload)
            except native.error as error:
                raise ServiceUnavailable(f"Sending the change to Lockdown's service failed ({error.strerror}).")
            raw = self._read(native, handle, deadline)
        finally:
            handle.Close()
        answer = decode_reply(raw, call_id)
        if answer is None:
            raise ServiceUnavailable("Lockdown's service sent an answer that could not be read.")
        return answer

    def _open(self, native, name, deadline):
        while True:
            try:
                return native.file.CreateFile(name, session_pipes.CLIENT_ACCESS, 0, None, 3,  # OPEN_EXISTING
                                              session_pipes.SQOS_IDENTIFICATION, None)
            except native.error as error:
                if error.winerror == PIPE_BUSY and time.monotonic() < deadline:
                    try:
                        native.pipe.WaitNamedPipe(name, 200)
                    except native.error:
                        time.sleep(POLL_SEC)
                    continue
                if error.winerror == FILE_NOT_FOUND:
                    raise ServiceUnavailable("The change was not saved. Lockdown's service pipe was not found.")
                raise ServiceUnavailable(f"Lockdown's service could not be reached ({error.strerror}).")

    def _read(self, native, handle, deadline):
        while time.monotonic() < deadline:
            try:
                _data, _total, left = native.pipe.PeekNamedPipe(handle, 0)
            except native.error as error:
                if error.winerror == BROKEN_PIPE:
                    raise ServiceUnavailable("Lockdown's service closed the connection without an answer.")
                raise ServiceUnavailable(f"Reading the answer from Lockdown's service failed ({error.strerror}).")
            if left:
                if left > MAX_MESSAGE:
                    raise ServiceUnavailable("Lockdown's service sent an answer that is too large.")
                try:
                    _status, data = native.file.ReadFile(handle, left)
                except native.error as error:
                    raise ServiceUnavailable(f"Reading the answer from Lockdown's service failed ({error.strerror}).")
                return data
            time.sleep(POLL_SEC)
        raise ServiceUnavailable(f"Lockdown's service did not answer within {int(self.timeout)} s.")
