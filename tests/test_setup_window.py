"""LockdownSetup.exe (installer/setup.py), 0.84.6: the window like Handy's installer - welcome, "Lockdown is running,
OK to close it?", a progress bar driven by the real steps, finish - and the in-app update (--update) that asks
nothing, starts Lockdown again and closes by itself. The Windows actions are faked; the order of the install
steps and "never leave Lockdown off" are what matter."""
import importlib.util
import subprocess
import sys
import threading
import time
import zipfile
from contextlib import nullcontext
from itertools import count
from pathlib import Path

import pytest

SETUP_PY = Path(__file__).resolve().parents[1] / "installer" / "setup.py"


@pytest.fixture
def setup(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("lockdown_setup", SETUP_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(module, "INSTALL_DIR", tmp_path / "Lockdown")
    heartbeats = count()
    monkeypatch.setattr(module, "service_heartbeat", lambda: str(next(heartbeats)))
    monkeypatch.setattr(module, "installed_version", lambda: None)   # (not the version of the Lockdown installed on this PC)
    return module


def events_of(setup, mode, **kw):
    seen = []
    setup.work(mode, lambda kind, value: seen.append((kind, value)), **kw)
    return seen


# ---------- arguments and pages ----------

def test_update_argument_means_an_in_app_update(setup):
    assert setup.mode_of(["LockdownSetup.exe"]) == "install"
    assert setup.mode_of(["LockdownSetup.exe", "--update"]) == "update"
    assert setup.mode_of(["LockdownSetup.exe", "--UPDATE"]) == "update"
    assert setup.mode_of(["Uninstall Lockdown.exe", "--uninstall"]) == "uninstall"
    assert setup.mode_of(["x", "--update", "--uninstall"]) == "uninstall"   # (uninstall never turns into an install)


def test_page_flow_asks_only_when_you_started_it(setup):
    nxt = setup.next_page
    assert nxt(None, "install") == "welcome"
    assert nxt("welcome", "install") == "progress"
    assert nxt("welcome", "install", running=True) == "running"
    assert nxt("running", "install", running=True) == "progress"
    assert nxt("welcome", "install", same=True, running=True) == "same"
    assert nxt("same", "install", same=True, running=True) == "running"
    assert nxt("same", "install", same=True) == "progress"
    assert nxt("progress", "install") == "finish"
    # An in-app update goes straight to staging.
    assert nxt(None, "update") == "progress"
    # uninstall: the Anti-Bypass challenge comes first, inside the progress page
    assert nxt(None, "uninstall") == "welcome"
    assert nxt("welcome", "uninstall", same=True, running=True) == "progress"


def test_headings(setup):
    assert setup.headings("install", None)[0] == f"Lockdown {setup.VERSION} Setup"
    assert setup.headings("install", "0.1.0") == (f"Update to Lockdown {setup.VERSION}", "You have 0.1.0")
    assert setup.headings("update", "0.1.0")[0] == f"Update to Lockdown {setup.VERSION}"
    assert setup.headings("uninstall", "0.1.0")[0] == "Uninstall Lockdown"


# ---------- the bar ----------

def test_progress_follows_the_weighted_steps(setup):
    w = setup.INSTALL_WEIGHTS
    assert setup.overall(w, 0) == 0
    assert setup.overall(w, len(w)) == 1
    assert setup.overall(w, 1, 0.5) == pytest.approx((w[0] + w[1] / 2) / sum(w))
    assert setup.overall(w, 1, 1.0) == pytest.approx(setup.overall(w, 2))
    assert setup.overall(w, 1, 7) == setup.overall(w, 2)    # (clamped)
    values = [setup.overall(w, step, f / 10) for step in range(len(w) + 1) for f in range(11)]
    assert values == sorted(values)
    assert sum(setup.UNINSTALL_WEIGHTS) and setup.overall(setup.UNINSTALL_WEIGHTS, 5) == 1


def test_bar_glides_to_the_value_and_never_past_the_step(setup):
    shown = 0.0
    for _ in range(200):
        shown = setup.ease(shown, 0.4, 0.6)
    assert shown >= 0.4
    for _ in range(5000):   # a step that reports nothing creeps, but never reaches its end
        before = shown
        shown = setup.ease(shown, 0.4, 0.6)
        assert before <= shown < 0.6
    assert setup.ease(0.5, 0.3, 0.3) == 0.5   # never goes back


def test_fast_bar_drawing_matches_the_full_picture(setup):
    for w, h in ((544, 10), (816, 15)):
        for filled in (0, 10, 13, 200, w - 4, w):
            layers = [(setup.TRACK, setup.rrect(0, 0, w, h, h / 2))]
            if filled:
                layers.append((setup.ORANGE, setup.rrect(0, 0, filled, h, h / 2)))
            assert setup.bar_rows(w, h, filled, setup.ORANGE, setup.TRACK, setup.BG) == \
                setup.raster(w, h, setup.BG, [(c.lower(), d) for c, d in layers])


@pytest.mark.parametrize("upgrade", [False, True])
def test_copy_publishes_a_complete_verified_folder(setup, tmp_path, monkeypatch, upgrade):
    payload = tmp_path / "payload.zip"
    with zipfile.ZipFile(payload, "w") as z:
        z.writestr("Lockdown.exe", b"x" * 100)
        z.writestr("LockdownService.exe", b"s" * 200)
        z.writestr("_internal/a.dll", b"y" * 300)
    monkeypatch.setattr(setup, "INSTALL_DIR", tmp_path / "Lockdown")
    monkeypatch.setattr(setup, "payload", lambda: payload)
    if upgrade:
        setup.INSTALL_DIR.mkdir()
        (setup.INSTALL_DIR / "Lockdown.exe").write_bytes(b"old")
        monkeypatch.setattr(setup, "installed_version", lambda: "0.1.0")
    seen = []
    with setup.prepared_files(lambda text: None) as (staged, backup):
        setup.copy_files(lambda text: None, lambda fraction, name: seen.append((fraction, name)), staged, backup, [])
    assert seen == [(1.0, "Program files verified")]
    assert (tmp_path / "Lockdown" / "_internal" / "a.dll").read_bytes() == b"y" * 300
    assert (setup.INSTALL_DIR / setup.WHATS_NEW_MARKER).read_text(encoding="utf-8") == (setup.VERSION if upgrade else "")


def test_install_steps_keep_their_order(setup, monkeypatch, tmp_path):
    done = []
    for name in ("stop_everything", "copy_files", "data_folder", "register_service", "shortcuts",
                 "uninstall_entry", "start", "webview2_step"):
        monkeypatch.setattr(setup, name, lambda *a, _n=name: done.append(_n))
    staged = tmp_path / "staged"
    staged.mkdir()
    monkeypatch.setattr(setup, "prepared_files", lambda log: nullcontext((staged, tmp_path / "backup")))
    monkeypatch.setattr(setup, "verify_files", lambda: done.append("verify"))
    monkeypatch.setattr(setup, "current_service_state", lambda: 4)
    steps = []
    setup.install(lambda text: None, lambda step, fraction=0.0, name=None: steps.append(step))
    assert done == ["webview2_step", "stop_everything", "copy_files", "data_folder", "register_service",
                    "start", "shortcuts", "verify", "uninstall_entry"]
    assert steps == list(range(len(setup.INSTALL_WEIGHTS) + 1))


# ---------- never leave Lockdown off ----------

@pytest.fixture
def windows(setup, monkeypatch, tmp_path):
    """Records the Windows commands and app launches instead of running them."""
    calls = []
    def run(*a, **kwargs):
        calls.append(a)
        state = "4 RUNNING" if ("sc", "start", setup.SERVICE) in calls else "1 STOPPED"
        return subprocess.CompletedProcess(a, 0, f"TYPE : 10 WIN32_OWN_PROCESS\nSTATE : {state}", "")
    monkeypatch.setattr(setup, "run", run)
    monkeypatch.setattr(setup, "launch_app", lambda: calls.append(("launch",)))
    monkeypatch.setattr(setup, "INSTALL_DIR", tmp_path)
    (tmp_path / "Lockdown.exe").write_bytes(b"app")
    (tmp_path / "LockdownService.exe").write_bytes(b"service")
    return calls


def test_update_mode_starts_lockdown_again(setup, windows, monkeypatch):
    monkeypatch.setattr(setup, "install", lambda log, at, relaunch=False: setup.launch_app() if relaunch else None)
    seen = events_of(setup, "update")
    assert windows == [("launch",)]
    assert seen[-1] == ("done", "installed")
    windows.clear()
    assert events_of(setup, "install")[-1] == ("done", "installed")
    assert windows == []   # (an install you started: the "Run Lockdown now" tick on the finish page)


def test_a_failed_update_starts_the_service_again(setup, windows, monkeypatch):
    def copy_fails(log, each=None, *prepared):
        raise PermissionError("tk86t.dll is in use")
    monkeypatch.setattr(setup, "stop_everything", lambda log: None)
    monkeypatch.setattr(setup, "copy_files", copy_fails)
    staged = setup.INSTALL_DIR / "staged"
    staged.mkdir()
    backup = setup.INSTALL_DIR / "backup"
    backup.mkdir()
    monkeypatch.setattr(setup, "prepared_files", lambda log: nullcontext((staged, backup)))
    monkeypatch.setattr(setup, "webview2_step", lambda log: None)
    seen = events_of(setup, "update")
    assert ("schtasks", "/Change", "/TN", setup.WATCHDOG, "/ENABLE") in windows
    assert ("sc", "start", setup.SERVICE) in windows
    assert ("launch",) in windows
    assert seen[-1][0] == "failed" and seen[-1][1].startswith("tk86t.dll is in use\nLog:")
    assert ("log", setup.RECOVERING) in seen


def test_a_failed_uninstall_starts_the_service_again(setup, windows, monkeypatch):
    monkeypatch.setattr(setup, "challenge_passed", lambda: True)
    monkeypatch.setattr(setup, "stop_everything", lambda log, **kwargs: None)
    monkeypatch.setattr(setup.winreg, "OpenKey", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    seen = events_of(setup, "uninstall")
    assert ("sc", "start", setup.SERVICE) in windows
    assert seen[-1][0] == "failed"


def test_uninstall_still_needs_the_challenge(setup, windows, monkeypatch):
    monkeypatch.setattr(setup, "challenge_passed", lambda: False)
    monkeypatch.setattr(setup, "uninstall", lambda *a: pytest.fail("uninstalled without the challenge"))
    seen = events_of(setup, "uninstall")
    assert seen[-1] == ("done", "refused")
    assert windows == []   # nothing stopped, nothing to start again


def test_the_interactive_uninstall_challenge_uses_its_own_timeout(setup, windows, monkeypatch):
    def run(*args, timeout):
        assert args[1:] == ("--challenge", "Uninstall Lockdown")
        assert timeout is None
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(setup, "run", run)
    assert setup.challenge_passed()


# ---------- uninstalling keeps your data; a new install picks it up ----------

@pytest.fixture
def data_dir(setup, monkeypatch, tmp_path):
    """A data folder with a real config.db holding settings, a block and Anti-Bypass secrets."""
    import challenge_secrets as cs
    from db import Database
    folder = tmp_path / "ProgramData" / "Lockdown"
    folder.mkdir(parents=True)
    monkeypatch.setattr(setup, "DATA_DIR", folder)
    monkeypatch.setattr(setup, "START_MENU", tmp_path / "start")
    monkeypatch.setattr(setup, "DESKTOP", tmp_path / "desktop")
    monkeypatch.setattr(cs, "SCRYPT", {"n": 2 ** 8, "r": 8, "p": 1})
    db = Database(folder / "config.db")
    db.set_setting("antibypass", '{"phrase": true, "length": 45}')
    db.add_item("YouTube", ["youtube.com"])
    cs.set_password(db, "correct horse", __import__("datetime").datetime(2026, 10, 13, 10, 0))
    db.conn.close()
    (folder / "lockdown.log").write_text("a log line\n")
    return folder


def test_uninstalling_never_deletes_the_data_folder(setup, windows, data_dir, monkeypatch):
    before = {p.name: p.read_bytes() for p in data_dir.iterdir()}
    monkeypatch.setattr(setup, "challenge_passed", lambda: True)
    monkeypatch.setattr(setup, "stop_everything", lambda log, **kwargs: None)
    removed = []
    monkeypatch.setattr(setup.shutil, "rmtree", lambda *a, **k: removed.append(a))
    seen = events_of(setup, "uninstall")
    assert seen[-1] == ("done", "uninstalled")
    assert removed == []                                                     # nothing deleted, whatever it was
    assert {name: (data_dir / name).read_bytes() for name in before} == before   # config.db and prior log untouched
    assert "mode=uninstall" in setup.setup_log_path().read_text(encoding="utf-8")
    assert ("log", setup.KEPT) in seen and "installing Lockdown again picks them up" in setup.KEPT
    # what depends on Windows is still undone: policies, firewall, hosts, DNS, the service and its tasks
    exe = str(setup.INSTALL_DIR / "LockdownService.exe")
    for call in ((exe, "restore-dns"), (exe, "remove-policies"), (exe, "remove"), ("sc", "delete", setup.SERVICE),
                 ("schtasks", "/Delete", "/F", "/TN", setup.WATCHDOG),
                 ("schtasks", "/Delete", "/F", "/TN", setup.AGENT_WATCHDOG)):
        assert call in windows, call
    assert "delete_data" not in setup.work.__code__.co_varnames                 # (no "also delete my data" option)


def test_a_new_install_reads_the_kept_database_as_it_was(setup, windows, data_dir):
    import antibypass as ab
    import challenge_secrets as cs
    from db import Database
    before = (data_dir / "config.db").read_bytes()
    setup.data_folder(lambda text: None)                                     # the install's own step for it
    assert (data_dir / "config.db").read_bytes() == before
    db = Database(data_dir / "config.db")                                    # what the new install's app opens
    try:
        assert ab.settings(db)["length"] == 45 and ab.settings(db)["phrase"] is True
        assert [i["display_name"] for i in db.list_items()] == ["YouTube"]
        assert cs.verify_secret("correct horse", cs.load(db)["password"])
    finally:
        db.conn.close()


def test_the_uninstall_window_says_the_settings_are_kept(setup):
    text = open(SETUP_PY, encoding="utf-8").read()
    assert "Also delete my settings" not in text
    assert "Your settings, blocks and history are kept: installing Lockdown again brings them back" in text


# ---------- the window (needs a display) ----------

@pytest.fixture
def window_of(setup, monkeypatch):
    tkinter = pytest.importorskip("tkinter")
    if sys.platform != "win32":
        try:
            tkinter.Tk().destroy()
        except tkinter.TclError:
            pytest.skip("no display")
    monkeypatch.setattr(setup, "accent", lambda: setup.ORANGE)
    made = []

    def make(mode):
        made.append(setup.SetupWindow(mode))
        return made[-1]
    yield make
    for win in made:
        try:
            win.destroy()
        except tkinter.TclError:
            pass


def pump(win, seconds, until=lambda: False):
    end = time.time() + seconds
    while time.time() < end and not until():
        try:
            win.update()
        except Exception:   # (destroyed)
            return
        time.sleep(0.01)


def test_update_window_asks_nothing_and_closes_after_starting_lockdown(setup, window_of, monkeypatch):
    launched = []
    monkeypatch.setattr(setup, "install", lambda log, at, relaunch=False:
                        ([at(i) for i in range(8)], setup.launch_app() if relaunch else None))
    monkeypatch.setattr(setup, "launch_app", lambda: launched.append(1))
    win = window_of("update")
    assert win.page == "progress"
    gone = []
    win.bind("<Destroy>", lambda e: e.widget is win and gone.append(1))
    pump(win, 4, until=lambda: gone)
    assert launched == [1] and gone


def test_running_lockdown_is_asked_about_in_the_window(setup, window_of, monkeypatch):
    monkeypatch.setattr(setup, "lockdown_running", lambda: True)
    monkeypatch.setattr(setup, "work", lambda *a, **k: None)
    win = window_of("install")
    assert win.page == "welcome"
    win.primary.invoke()
    pump(win, 2, until=lambda: win.page == "running")
    assert win.page == "running"
    win.primary.invoke()   # OK
    assert win.page == "progress" and win.busy


def test_a_failure_stays_on_screen_with_the_details_open(setup, window_of, monkeypatch):
    def fails(mode, post):
        post("log", "Copying the program...")
        post("log", setup.RECOVERING)
        post("failed", "disk full")
    monkeypatch.setattr(setup, "work", fails)
    win = window_of("update")
    pump(win, 1, until=lambda: not win.busy)
    assert not win.busy and win.details_open
    assert win.p_file.cget("text") == "disk full"
    assert win.primary.cget("text") == "Close"


def test_the_install_outlives_the_window(setup, window_of, monkeypatch):
    """The worker isn't a daemon thread: if the window goes away mid-install, the process still finishes the
    install (and so starts Lockdown again) instead of dying half-way with the service stopped."""
    seen = []
    monkeypatch.setattr(setup, "work", lambda *a, **k: seen.append(threading.current_thread().daemon))
    win = window_of("update")
    pump(win, 1, until=lambda: seen)
    assert seen == [False]


def test_a_bad_event_does_not_stop_the_window_following_the_install(setup, window_of, monkeypatch):
    monkeypatch.setattr(setup, "work", lambda *a, **k: None)
    win = window_of("update")
    monkeypatch.setattr(win, "report_callback_exception", lambda *a: None)
    win.events.put(("nonsense", None))   # (no handler: raises in the drain)
    pump(win, 0.2)
    win.events.put(("log", "Copying the program..."))   # (a later round: only seen if the drain kept going)
    pump(win, 1, until=lambda: win.p_status.cget("text") == "Copying the program...")
    assert win.p_status.cget("text") == "Copying the program..."


def test_tool_output_that_does_not_decode_still_reads_as_text(setup):
    """0.93.1: on Polish Windows `sc query` prints cp852 bytes that cp1250 can't decode; stdout came back None and
    "Stopping Lockdown" failed with "argument of type 'NoneType' is not iterable"."""
    import sys
    setup.NO_WINDOW = 0   # (Windows-only flag; the test runs on Linux)
    out = setup.run(sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'STAN \\x81\\x98\\xff STOPPED')")
    assert isinstance(out.stdout, str) and "STOPPED" in out.stdout


@pytest.fixture
def program(setup, tmp_path, monkeypatch):
    """A previous working install and a new complete payload; all Windows operations are recorded."""
    setup.INSTALL_DIR.mkdir()
    (setup.INSTALL_DIR / "Lockdown.exe").write_bytes(b"old app")
    (setup.INSTALL_DIR / "LockdownService.exe").write_bytes(b"old service")
    (setup.INSTALL_DIR / "_internal").mkdir()
    (setup.INSTALL_DIR / "_internal" / "old.dll").write_bytes(b"old library")
    archive = tmp_path / "payload.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("Lockdown.exe", b"new app")
        z.writestr("LockdownService.exe", b"new service")
        z.writestr("_internal/new.dll", b"new library")
    monkeypatch.setattr(setup, "payload", lambda: archive)
    calls = []
    for name in ("stop_everything", "data_folder", "register_service", "shortcuts", "start", "webview2_step",
                 "uninstall_entry", "launch_app"):
        monkeypatch.setattr(setup, name, lambda *a, _n=name, **kw: calls.append(_n))
    monkeypatch.setattr(setup, "current_service_state", lambda: 4)
    return archive, calls


def test_payload_failure_recovers_even_if_the_legacy_app_quits(setup, program, monkeypatch):
    archive, calls = program
    archive.write_bytes(b"truncated zip")
    monkeypatch.setattr(setup.time, "sleep", lambda delay: calls.append(("wait", delay)))
    with pytest.raises(zipfile.BadZipFile):
        setup.install(lambda text: None, relaunch=True)
    assert calls == [("wait", 2), "start", "launch_app"]  # no stop or swap before preparation succeeds
    assert (setup.INSTALL_DIR / "Lockdown.exe").read_bytes() == b"old app"


@pytest.mark.parametrize("name", ["Lockdown.exe", "LockdownService.exe", "_internal/new.dll"])
def test_quarantine_after_publish_restores_all_previous_files(setup, program, monkeypatch, name):
    _, calls = program
    real_verify = setup.verify_files

    def quarantine(folder=None):
        if folder is None:
            (setup.INSTALL_DIR / name).unlink()
        real_verify(folder)
    monkeypatch.setattr(setup, "verify_files", quarantine)
    with pytest.raises(OSError, match="Protection history"):
        setup.install(lambda text: None, relaunch=True)
    assert (setup.INSTALL_DIR / "Lockdown.exe").read_bytes() == b"old app"
    assert (setup.INSTALL_DIR / "_internal" / "old.dll").read_bytes() == b"old library"
    assert "uninstall_entry" not in calls
    assert not list(setup.INSTALL_DIR.parent.glob("Lockdown-update-*"))


def test_a_publish_lock_restores_the_previous_install(setup, program, monkeypatch):
    original = setup.rename_files

    def locked(source, target):
        if source.parent.name == "program":
            raise PermissionError("file is locked")
        original(source, target)
    monkeypatch.setattr(setup, "rename_files", locked)
    with pytest.raises(PermissionError, match="locked"):
        setup.install(lambda text: None)
    assert (setup.INSTALL_DIR / "Lockdown.exe").read_bytes() == b"old app"


def test_failed_swap_does_not_remove_an_old_file_when_its_staged_copy_vanishes(setup, program, monkeypatch):
    original = setup.rename_files

    def quarantine(source, target):
        if source.parent.name == "program" and source.name == "Lockdown.exe":
            (source.parent / "LockdownService.exe").unlink()
            raise PermissionError("file blocked")
        original(source, target)

    monkeypatch.setattr(setup, "rename_files", quarantine)
    with pytest.raises(PermissionError, match="file blocked"):
        setup.install(lambda text: None)
    assert (setup.INSTALL_DIR / "Lockdown.exe").read_bytes() == b"old app"
    assert (setup.INSTALL_DIR / "LockdownService.exe").read_bytes() == b"old service"
    assert not list(setup.INSTALL_DIR.parent.glob("Lockdown-update-*"))


def test_restart_failure_rolls_back_before_recovery_and_keeps_a_log(setup, program, monkeypatch):
    _, calls = program
    def failed_launch():
        deployed = (setup.INSTALL_DIR / "Lockdown.exe").read_bytes()
        calls.append(("launch", deployed))
        if deployed == b"new app":
            raise OSError("app did not restart")
    monkeypatch.setattr(setup, "launch_app", failed_launch)
    seen = events_of(setup, "update")
    assert (setup.INSTALL_DIR / "Lockdown.exe").read_bytes() == b"old app"
    assert calls.count("stop_everything") == 2   # stop the failed new version before restoring the old one
    assert "uninstall_entry" not in calls
    assert calls[-2:] == ["start", ("launch", b"old app")]
    assert ("log", setup.RECOVERED) in seen
    log = setup.setup_log_path().read_text(encoding="utf-8")
    assert "Traceback" in log and "app did not restart" in log and "Restoring the previous" in log
    assert seen[-1][0] == "failed" and str(setup.setup_log_path()) in seen[-1][1]


def test_failed_rollback_preserves_the_backup_for_repair(setup, program, monkeypatch):
    original = setup.rename_files
    def locked_backup(source, target):
        if source.parent.name == "previous" and source.name == "Lockdown.exe":
            raise PermissionError("backup is locked")
        original(source, target)
    monkeypatch.setattr(setup, "rename_files", locked_backup)
    monkeypatch.setattr(setup, "start", lambda log: (_ for _ in ()).throw(OSError("service failed")))
    lines = []
    with pytest.raises(OSError, match="backup is locked"):
        setup.install(lines.append)
    backups = list(setup.INSTALL_DIR.parent.glob("Lockdown-update-*/previous/Lockdown.exe"))
    assert len(backups) == 1 and backups[0].read_bytes() == b"old app"
    assert any("kept for repair" in text for text in lines)


def test_success_verifies_restart_before_recording_the_new_version(setup, program):
    _, calls = program
    original_inode = setup.INSTALL_DIR.stat().st_ino
    setup.install(lambda text: None, relaunch=True)
    assert calls.index("start") < calls.index("launch_app") < calls.index("uninstall_entry")
    assert (setup.INSTALL_DIR / "Lockdown.exe").read_bytes() == b"new app"
    assert not (setup.INSTALL_DIR / "_internal" / "old.dll").exists()
    assert setup.INSTALL_DIR.stat().st_ino == original_inode
    assert not list(setup.INSTALL_DIR.parent.glob("Lockdown-update-*"))


@pytest.mark.parametrize("state", [1, 2, 3, 4])
def test_service_states_do_not_depend_on_windows_language(setup, state):
    assert setup.service_state(f"NAZWA : LockdownEnforcer\n TYP : 1 TYPE\n STAN : {state} État en cours") == state
    assert setup.service_state(None) is None


def test_service_start_failure_is_reported(setup, monkeypatch):
    monkeypatch.setattr(setup, "current_service_state", lambda: 1)
    monkeypatch.setattr(setup, "run", lambda *a, **kw: None)
    monkeypatch.setattr(setup, "time", type("Clock", (), {"sleep": staticmethod(lambda s: None)}))
    with pytest.raises(OSError, match="service did not start"):
        setup.start(lambda text: None)


def test_app_launch_retries_explorer_but_requires_a_ready_window(setup, windows, monkeypatch):
    # Restore the real launch function (windows fixture replaces it).
    spec = importlib.util.spec_from_file_location("real_setup_launch", SETUP_PY)
    real = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(real)
    monkeypatch.setattr(real, "INSTALL_DIR", setup.INSTALL_DIR)
    monkeypatch.setattr(real, "DATA_DIR", setup.DATA_DIR)
    monkeypatch.setattr(real, "time", type("Clock", (), {"sleep": staticmethod(lambda s: None)}))
    launches = []
    monkeypatch.setattr(real.subprocess, "Popen", lambda *a, **kw: launches.append(a))
    monkeypatch.setattr(real, "app_window_pid", lambda: 123 if len(launches) == 2 else None)
    real.launch_app()
    assert len(launches) == 2
    monkeypatch.setattr(real, "app_window_pid", lambda: None)
    with pytest.raises(OSError, match="did not restart"):
        real.launch_app()


@pytest.mark.parametrize("error_code,retries", [(32, 1), (225, 0)])
def test_file_lock_retries_do_not_retry_defender_blocks(setup, monkeypatch, error_code, retries):
    calls, sleeps = [], []
    class Source:
        def rename(self, target):
            calls.append(target)
            if len(calls) == 1:
                error = OSError("blocked")
                error.winerror = error_code
                raise error
    monkeypatch.setattr(setup, "time", type("Clock", (), {"sleep": staticmethod(sleeps.append)}))
    if retries:
        setup.rename_files(Source(), "target")
    else:
        with pytest.raises(OSError):
            setup.rename_files(Source(), "target")
    assert len(sleeps) == retries
