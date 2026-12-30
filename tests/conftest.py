"""Make the test suite importable on a non-Windows machine (Linux CI / dev box).

Lockdown is a Windows app: several modules touch the Windows API the moment they are imported
(`ctypes.WinDLL("kernel32")`, `import winreg`, pywin32, COM/UI Automation, pystray's win32 backend,
pywebview). On Windows the real modules are used, production behavior is unchanged, and only the cover window glue is
blocked from real windows (end of file). Everywhere else this file installs inert fakes *before* any test imports
`src/`, and the logic
tests (rules, anti-bypass, DB, reminders, ...) collect and run. Any fake Windows call just returns 0 /
raises OSError ("not found"), the same as a Windows box where the thing is missing.

Tests that genuinely need the real Win32 API (process list, TCP table, DNS adapter calls) carry an explicit
`skipif(sys.platform != "win32")` with the reason, in their own file - never a blanket skip here.
"""
import ctypes
import importlib.util
import os
import sys
import tempfile
import types

import pytest

# Tests never touch the real data folder (paths.DATA_DIR - C:\ProgramData\Lockdown by default, which on Linux became a
# folder of that name in the current directory): a temporary one, unless the run sets its own.
os.environ.setdefault("LOCKDOWN_DATA_DIR", tempfile.mkdtemp(prefix="lockdown-tests-"))


IS_WINDOWS = sys.platform == "win32"


def _has_module(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


HAS_TKINTER = _has_module("tkinter")   # (only installer/setup.py uses it)


# --------------------------------------------------------------------------- generic inert fakes
class _AnyMeta(type):
    """Class-level attribute access on a fake class returns another fake (pystray.Menu, win32con.WM_USER, ...)."""

    def __getattr__(cls, name):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        return _Any

    def __or__(cls, other):        # flags combined with |
        return 0

    __ror__ = __or__


class _Any(metaclass=_AnyMeta):
    """Subclassable, callable, attribute-tolerant stand-in for anything in a missing GUI/COM module."""

    def __init__(self, *a, **k):
        pass

    def __call__(self, *a, **k):
        return _Any()

    def __getattr__(self, name):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        return _Any()

    def __bool__(self):
        return False

    def __iter__(self):
        return iter(())

    def __int__(self):
        return 0


class _FakeModule(types.ModuleType):
    """A module where every missing attribute is a fake; submodules resolve too (pystray._util.win32)."""

    def __getattr__(self, name):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        return _Any


def _install(name, **attrs):
    if name in sys.modules:
        return sys.modules[name]
    mod = _FakeModule(name)
    mod.__path__ = []          # behave like a package so "import a.b" works
    mod.__dict__.update(attrs)
    sys.modules[name] = mod
    parent, _, child = name.rpartition(".")
    if parent:
        setattr(_install(parent), child, mod)
    return mod


# --------------------------------------------------------------------------- ctypes.WinDLL / windll
class _FakeFunc:
    """A Win32 export: accepts argtypes/restype/errcheck, returns 0 (failure / nothing found)."""

    def __init__(self, name):
        self.__name__ = name
        self.argtypes = None
        self.restype = None
        self.errcheck = None

    def __call__(self, *a, **k):
        return 0


class _FakeDLL:
    def __init__(self, name="", *a, **k):
        self._name = name

    def __getattr__(self, name):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        fn = _FakeFunc(name)
        setattr(self, name, fn)    # same object next time, like a real DLL
        return fn

    __getitem__ = __getattr__


class _FakeLoader:
    def __getattr__(self, name):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        dll = _FakeDLL(name)
        setattr(self, name, dll)
        return dll


def _install_windows_fakes():
    ctypes.WinDLL = _FakeDLL
    ctypes.OleDLL = _FakeDLL
    ctypes.windll = _FakeLoader()
    ctypes.oledll = _FakeLoader()
    if not hasattr(ctypes, "WINFUNCTYPE"):
        ctypes.WINFUNCTYPE = ctypes.CFUNCTYPE
    if not hasattr(ctypes, "get_last_error"):
        ctypes.get_last_error = lambda: 0
        ctypes.set_last_error = lambda value: 0
    if not hasattr(ctypes, "WinError"):
        ctypes.WinError = lambda code=None, descr=None: OSError(code or 0, descr or "Windows error (fake)")
    if not hasattr(ctypes, "FormatError"):
        ctypes.FormatError = lambda code=None: "Windows error (fake)"

    # winreg: an EMPTY registry - keys open but have no subkeys and no values (a value read raises
    # FileNotFoundError, exactly what Windows does for a missing value); writes are swallowed.
    def _missing(*a, **k):
        raise FileNotFoundError(2, "registry value not found (non-Windows test run)")

    class _Key:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def Close(self):
            pass

    def _open(*a, **k):
        return _Key()

    _install("winreg",
             HKEY_CURRENT_USER=0x80000001, HKEY_LOCAL_MACHINE=0x80000002, HKEY_CLASSES_ROOT=0x80000000,
             KEY_READ=0x20019, KEY_WRITE=0x20006, KEY_SET_VALUE=0x0002, KEY_ALL_ACCESS=0xF003F,
             KEY_WOW64_64KEY=0x0100, KEY_WOW64_32KEY=0x0200,
             REG_SZ=1, REG_EXPAND_SZ=2, REG_BINARY=3, REG_DWORD=4, REG_MULTI_SZ=7, REG_QWORD=11,
             OpenKey=_open, OpenKeyEx=_open, CreateKey=_open, CreateKeyEx=_open,
             QueryInfoKey=lambda *a, **k: (0, 0, 0),
             QueryValueEx=_missing, EnumKey=_missing, EnumValue=_missing,
             DeleteValue=_missing, DeleteKey=_missing,
             SetValueEx=lambda *a, **k: None, CloseKey=lambda *a, **k: None)

    # pywin32, COM, UI Automation, tray icon: import-time only, never driven by a logic test
    for name in ("win32service", "win32serviceutil", "win32event", "win32api", "win32con", "win32gui",
                 "win32process", "servicemanager", "pywintypes", "pythoncom",
                 "comtypes", "comtypes.client", "uiautomation",
                 "pystray", "pystray._util", "pystray._util.win32", "webview"):
        if not _has_module(name.split(".")[0]) or name.split(".")[0] in ("pystray",):
            _install(name)


def _install_tk_fakes():
    """No tkinter here: installer/setup.py (the only user left) can still be *imported* by its tests, which test the
    install steps, not the window - the one that needs a real window skips itself when tkinter is missing."""
    for name in ("tkinter", "tkinter.font"):
        _install(name)


if not IS_WINDOWS:
    _install_windows_fakes()
    if not HAS_TKINTER:
        _install_tk_fakes()


# --------------------------------------------------------------------------- the cover window glue, on Windows too
# resident/overlay.py moves and shows its cover window through user32, and with Lockdown installed and running that
# window is on this desktop too. Through this glue a test reaches only user32's read calls.
_COVER_CHANGES = frozenset({
    "SetWindowPos", "ShowWindow", "ShowWindowAsync", "SetForegroundWindow", "BringWindowToTop", "SetWindowLongW",
    "SetWindowLongPtrW", "MoveWindow", "AttachThreadInput", "SetActiveWindow", "SetFocus", "PostMessageW",
    "SendMessageW", "DestroyWindow", "SetWindowRgn", "SetLayeredWindowAttributes", "SetWindowPlacement"})


class _ReadOnlyUser32:
    def __init__(self, real):
        self._real = real

    def __getattr__(self, name):
        if name in _COVER_CHANGES:
            def refuse(*args, **kwargs):
                raise AssertionError(f"a test reached the real user32.{name} through resident/overlay.py")
            return refuse
        return getattr(self._real, name)


# --------------------------------------------------------------------------- the agent's write pipe client in tests
# A write pipe client with the real pipe name is the service's Handler in this process, on the test's data folder.
# Tests never reach the installed service. A client with a test-only prefix (tests/test_write_pipe.py) is the real
# one.
class _ServiceHere:
    def __init__(self):
        from webapi import service_methods
        self._handler = service_methods.Handler(service_methods.make_service_context())

    def call(self, name, args):
        import json
        import applog
        import service_writes
        held = service_writes._client[0], applog._service[0]
        service_writes._client[0] = applog._service[0] = None        # (it runs as the service: its writes are its own)
        try:
            reply, events = self._handler(name, json.loads(json.dumps(args)))
        finally:
            service_writes._client[0], applog._service[0] = held
        return json.loads(json.dumps(reply)), [tuple(e) for e in json.loads(json.dumps(events))]


@pytest.fixture(autouse=True)
def _writes_stay_in_the_test(monkeypatch):
    try:
        import applog
        import service_writes
        from blocker import write_pipe
    except Exception:
        return
    monkeypatch.setattr(service_writes, "_client", [None])
    monkeypatch.setattr(applog, "_service", [None])
    monkeypatch.setattr(applog, "_unsent", [])
    real = write_pipe.Client
    monkeypatch.setattr(write_pipe, "Client",
                        lambda *args, **kwargs: real(*args, **kwargs) if args or "prefix" in kwargs else _ServiceHere())


@pytest.fixture(autouse=True)
def _cover_glue_reads_only(monkeypatch):
    try:
        from resident import overlay
    except Exception:
        return
    real = overlay._user32
    monkeypatch.setattr(overlay, "_user32", lambda: _ReadOnlyUser32(real()))


# --------------------------------------------------------------------------- WFP filters, in memory
@pytest.fixture(autouse=True)
def _wfp_in_memory(request, monkeypatch):
    """No test adds a real WFP filter: firewall.py talks to an in-memory store unless a test is marked `elevated`."""
    if request.node.get_closest_marker("elevated"):
        yield None
        return
    from wfp_fake import FakeWfp
    yield FakeWfp(monkeypatch)


# --------------------------------------------------------------------------- the service's folders, off Windows too
@pytest.fixture
def windows_folders(monkeypatch):
    """blocker/data_acl.py's folder checks run as on Windows: its platform name, and file attributes for os.lstat."""
    from blocker import data_acl

    def lstat(path):
        info = os.lstat(path)
        return types.SimpleNamespace(st_mode=info.st_mode, st_file_attributes=getattr(info, "st_file_attributes", 0))
    monkeypatch.setattr(data_acl, "sys", types.SimpleNamespace(platform="win32"))
    monkeypatch.setattr(data_acl, "os", types.SimpleNamespace(**{**vars(os), "lstat": lstat}))


# --------------------------------------------------------------------------- the window notes, on Windows too
# resident/diag.py writes to %TEMP%\lockdown-newui.log, the file of the installed Lockdown. In tests the notes are
# written to the test data folder.
@pytest.fixture(autouse=True)
def _window_notes_in_test_folder(monkeypatch):
    try:
        from resident import diag
    except Exception:
        return
    folder = os.environ["LOCKDOWN_DATA_DIR"]
    monkeypatch.setattr(diag, "path", lambda: diag.Path(folder) / diag.FILE_NAME)


# --------------------------------------------------------------------------- tray icons, on Windows
# pystray registers a window class with the icon's name and id(). A test icon that never runs leaves the class
# registered, and a later icon at the same address fails with "Class already exists".
@pytest.fixture(autouse=True)
def _tray_classes_released(monkeypatch):
    try:
        from pystray import _win32
    except Exception:
        yield
        return
    if not IS_WINDOWS:
        yield
        return
    made, released = [], set()
    register, unregister = _win32.Icon._register_class, _win32.Icon._unregister_class

    def registered(icon):
        atom = register(icon)
        made.append((icon, atom))
        return atom

    def unregistered(icon, atom):
        unregister(icon, atom)
        released.add(id(icon))

    monkeypatch.setattr(_win32.Icon, "_register_class", registered)
    monkeypatch.setattr(_win32.Icon, "_unregister_class", unregistered)
    yield
    for icon, atom in made:
        if id(icon) not in released and not icon._running:     # (a running icon still has its window)
            unregister(icon, atom)
