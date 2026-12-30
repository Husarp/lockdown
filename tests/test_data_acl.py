"""Tests for src/blocker/data_acl.py: the data folder's service-only files are read-only for Users.
Reason: with the installer's Users Modify on the data folder, any program could rewrite the protection lists and
config.db.
Defines: test functions only."""
import ctypes
import os
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import pytest

from blocker import data_acl


class Recorder(list):
    def __call__(self, *args):
        self.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")


def admins(path):
    return "S-1-5-32-544"                # (files made by the service have Administrators as the owner)


@pytest.fixture
def windows(monkeypatch, windows_folders):
    monkeypatch.setattr(data_acl, "_locked", set())


def test_the_protection_and_seal_folders_and_their_files_are_locked(tmp_path, windows):
    (tmp_path / "protection").mkdir()
    (tmp_path / "protection" / "adult.txt").write_text("example.com\n")
    run = Recorder()
    assert data_acl.lock_service_files(tmp_path, run, admins) == []
    folder, seal = str(tmp_path / "protection"), str(tmp_path / "seal")
    grant = ("/inheritance:r", "/grant:r", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F", "*S-1-5-32-545:(OI)(CI)RX",
             "/L", "/C", "/Q")
    assert run == [(folder, *grant), (os.path.join(folder, "*"), "/reset", "/L", "/C", "/Q"), (seal, *grant)]


def test_missing_service_folders_are_made_and_empty_ones_need_no_reset(tmp_path, windows):
    run = Recorder()
    data_acl.lock_service_files(tmp_path, run, admins)
    assert (tmp_path / "protection").is_dir() and (tmp_path / "seal").is_dir() and len(run) == 2


def test_the_hosts_backup_is_locked_once_it_exists(tmp_path, windows):
    run = Recorder()
    assert data_acl.lock_new(tmp_path / "hosts.backup", run) == [] and run == []
    (tmp_path / "hosts.backup").write_text("127.0.0.1 localhost\n")
    data_acl.lock_new(tmp_path / "hosts.backup", run)
    data_acl.lock_new(tmp_path / "hosts.backup", run)                       # (once per process)
    assert run == [(str(tmp_path / "hosts.backup"), "/inheritance:r", "/grant:r", "*S-1-5-18:F", "*S-1-5-32-544:F",
                    "*S-1-5-32-545:R", "/C", "/Q")]


def test_icacls_failures_come_back_with_its_own_text(tmp_path, windows):
    def refuses(*args):
        return subprocess.CompletedProcess(args, 5, "", "Access is denied.")
    problems = data_acl.lock_service_files(tmp_path, refuses, admins)
    assert problems == [f"icacls {tmp_path / 'protection'} exit 5: Access is denied.",
                        f"icacls {tmp_path / 'seal'} exit 5: Access is denied."]


def test_config_db_and_its_wal_files_are_owned_by_system_and_read_only_for_users(tmp_path, windows):
    for name in ("config.db", "config.db-wal"):           # (no -shm: only the files that are there)
        (tmp_path / name).write_bytes(b"")
    run = Recorder()
    assert data_acl.lock_database(tmp_path, run) == []
    expected = []
    for name in ("config.db", "config.db-wal"):
        path = str(tmp_path / name)
        expected += [(path, "/setowner", "*S-1-5-18", "/C", "/Q"),
                     (path, "/inheritance:r", "/grant:r", "*S-1-5-18:F", "*S-1-5-32-544:F", "*S-1-5-32-545:R", "/C",
                      "/Q")]
    assert run == expected and not (tmp_path / "config.db-shm").exists()


def test_the_approvals_file_and_its_wal_files_get_the_same_lock_as_config_db(tmp_path, windows):
    names = ("config.db", "config.db.approvals", "config.db.approvals-wal", "config.db.approvals-shm")
    for name in names:
        (tmp_path / name).write_bytes(b"")
    run = Recorder()
    assert data_acl.lock_database(tmp_path, run) == []
    expected = []
    for name in names:
        path = str(tmp_path / name)
        expected += [(path, "/setowner", "*S-1-5-18", "/C", "/Q"),
                     (path, "/inheritance:r", "/grant:r", "*S-1-5-18:F", "*S-1-5-32-544:F", "*S-1-5-32-545:R", "/C",
                      "/Q")]
    assert run == expected


def test_the_uninstaller_gives_the_approvals_files_the_data_folder_permissions_again(tmp_path, windows):
    for name in ("config.db.approvals", "config.db.approvals-wal"):
        (tmp_path / name).write_bytes(b"")
    run = Recorder()
    assert data_acl.unlock_database(tmp_path, run) == []
    assert run == [(str(tmp_path / "config.db.approvals"), "/reset", "/C", "/Q"),
                   (str(tmp_path / "config.db.approvals-wal"), "/reset", "/C", "/Q")]


def test_the_uninstaller_gives_config_db_the_data_folder_permissions_again(tmp_path, windows):
    (tmp_path / "config.db").write_bytes(b"")
    run = Recorder()
    assert data_acl.unlock_database(tmp_path, run) == []
    assert run == [(str(tmp_path / "config.db"), "/reset", "/C", "/Q")]


def test_a_refused_database_step_comes_back_and_the_next_one_still_runs(tmp_path, windows):
    (tmp_path / "config.db").write_bytes(b"")

    def no_owner(*args):
        return subprocess.CompletedProcess(args, 1 if "/setowner" in args else 0, "", "Access is denied.")
    assert data_acl.lock_database(tmp_path, no_owner) == [f"icacls {tmp_path / 'config.db'} exit 1: Access is denied."]


def test_nothing_runs_off_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(data_acl.sys, "platform", "linux")
    (tmp_path / "config.db").write_bytes(b"")
    run = Recorder()
    assert data_acl.lock_service_files(tmp_path, run, admins) == [] and run == []
    assert data_acl.lock_database(tmp_path, run) == [] and data_acl.unlock_database(tmp_path, run) == [] and run == []


def _me() -> str:
    out = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True).stdout
    return "*" + out.strip().split(",")[-1].strip('"')


@pytest.mark.skipif(sys.platform != "win32", reason="real Windows permissions")
def test_a_locked_folder_and_file_are_read_only_for_this_user(tmp_path):
    if ctypes.windll.shell32.IsUserAnAdmin():
        pytest.skip("this user is an Administrator, and Administrators keep write access")
    folder = tmp_path / "protection"
    folder.mkdir()
    (folder / "adult.txt").write_text("example.com\n")
    backup = tmp_path / "hosts.backup"
    backup.write_text("127.0.0.1 localhost\n")
    try:
        assert data_acl.lock(folder, folder=True) == [] and data_acl.lock(backup, folder=False) == []
        assert (folder / "adult.txt").read_text() == "example.com\n" and backup.read_text() == "127.0.0.1 localhost\n"
        for write in (lambda: (folder / "adult.txt").write_text(""), lambda: (folder / "new.txt").write_text("x"),
                      lambda: backup.write_text("")):
            with pytest.raises(PermissionError):
                write()
    finally:                                         # (the owner can always change the permissions back)
        for path in (folder, backup):
            subprocess.run(["icacls", str(path), "/grant", f"{_me()}:F", "/T", "/C", "/Q"], capture_output=True)


@pytest.mark.skipif(sys.platform != "win32", reason="real Windows permissions")
def test_the_tray_app_reads_a_locked_config_db_without_its_wal_files_and_cannot_write_it(tmp_path, monkeypatch):
    if ctypes.windll.shell32.IsUserAnAdmin():
        pytest.skip("this user is an Administrator, and Administrators keep write access")
    import service_writes
    from db import Database
    path = tmp_path / "config.db"
    service = Database(path, service=True)
    service.set_setting("ui.theme", "dark")
    service.close()                                  # (the last connection: SQLite deletes the WAL files)
    assert not (tmp_path / "config.db-wal").exists() and not (tmp_path / "config.db-shm").exists()
    data_acl.lock_database(tmp_path)                 # (this user can't set SYSTEM as the owner, the rest applies)
    try:
        with pytest.raises(PermissionError):
            open(path, "r+b").close()
        monkeypatch.setattr(service_writes, "_client", [object()])    # (this process as the tray app)
        tray = Database(path)
        try:
            assert tray.read_only and tray.get_setting("ui.theme") == "dark"
            with pytest.raises(sqlite3.OperationalError, match="readonly"):
                tray.conn.execute("DELETE FROM settings")
        finally:
            tray.close()
        plain = sqlite3.connect(path)                # (a request for write access gets read access)
        try:
            with pytest.raises(sqlite3.OperationalError, match="readonly"):
                plain.execute("DELETE FROM settings")
        finally:
            plain.close()
    finally:                                         # (the owner can always change the permissions back)
        subprocess.run(["icacls", str(path), "/grant", f"{_me()}:F", "/C", "/Q"], capture_output=True)

_TRAY_READ = """import sqlite3, sys
db = sqlite3.connect(sys.argv[1], uri=True, timeout=1.5)
print(db.execute("SELECT enabled FROM preferences WHERE name='requests'").fetchone()[0])
try:
    db.execute("DELETE FROM preferences")
except sqlite3.OperationalError as error:
    print(error)
"""


@pytest.mark.skipif(sys.platform != "win32", reason="real Windows permissions")
def test_the_tray_app_reads_a_locked_approvals_file_and_cannot_write_it(tmp_path):
    if ctypes.windll.shell32.IsUserAnAdmin():
        pytest.skip("this user is an Administrator, and Administrators keep write access")
    import approval_store
    import supervisor_requests
    service = approval_store.open_store(tmp_path / "config.db")     # (open until the end, like in service.py)
    service.execute("INSERT INTO preferences VALUES ('requests', 0)")
    service.commit()
    path = approval_store.approvals_path(tmp_path / "config.db")
    files = [tmp_path / (path.name + suffix) for suffix in ("", "-wal", "-shm")]
    try:
        assert all(file.exists() for file in files)
        data_acl.lock_database(tmp_path)    # (as a non-administrator the owner step fails and the rest applies)
        for file in files:
            with pytest.raises(PermissionError):
                open(file, "r+b").close()
        tray = subprocess.run([sys.executable, "-c", _TRAY_READ, path.absolute().as_uri() + "?mode=ro"],
                              capture_output=True, text=True, timeout=60)     # (the tray app's own process)
        assert tray.stdout.splitlines() == ["0", "attempt to write a readonly database"], tray.stderr
        service.close()                              # (the service stopped)
        service = None
        inbox = supervisor_requests.Inbox(SimpleNamespace(db=SimpleNamespace(path=tmp_path / "config.db"),
                                                          writes=object()))
        assert inbox.get()["popup_requests"] is False
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            with inbox._db(write=True) as db:
                db.execute("DELETE FROM preferences")
    finally:
        if service is not None:
            service.close()
        for file in files:                           # (the owner can always change the permissions back)
            if file.exists():
                subprocess.run(["icacls", str(file), "/grant", f"{_me()}:F", "/C", "/Q"], capture_output=True)


def test_a_folder_someone_else_owns_is_renamed_and_never_read(tmp_path, windows):
    planted = tmp_path / "seal"
    planted.mkdir()
    (planted / "config.txt").write_text("planted")
    theirs = os.stat(planted).st_ino

    def owner_of(path):
        return "S-1-5-21-1-2-3-1001" if os.stat(path).st_ino == theirs else "S-1-5-32-544"
    run = Recorder()
    problems = data_acl.lock_service_files(tmp_path, run, owner_of)
    assert len(problems) == 1 and problems[0].startswith(
        f"{planted} has the owner S-1-5-21-1-2-3-1001 (SYSTEM or Administrators expected): renamed to seal.untrusted-")
    aside = tmp_path / problems[0].rsplit(" ", 1)[-1]
    assert (aside / "config.txt").read_text() == "planted" and list(planted.iterdir()) == []
    assert [args[0] for args in run] == [str(tmp_path / "protection"), str(planted)]      # (the new folders only)


def test_a_new_folder_that_got_entries_while_it_was_made_is_renamed(tmp_path, windows):
    seal, planted = tmp_path / "seal", []

    def planting(*args):                            # (someone writes into the new folder before it is locked)
        if args[0] == str(seal) and not planted:
            (seal / "config.txt").write_text("planted")
            planted.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")
    problems = data_acl.lock_service_files(tmp_path, planting, admins)
    assert len(problems) == 1 and problems[0].startswith(
        f"{seal} got entries during creation: renamed to seal.untrusted-")
    assert list(seal.iterdir()) == []


@pytest.mark.skipif(sys.platform != "win32", reason="a real junction")
def test_a_junction_at_a_service_folders_name_is_renamed_and_never_followed(tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "keep.txt").write_text("mine")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(tmp_path / "seal"), str(target)], check=True, capture_output=True)
    run = Recorder()
    problems = data_acl.lock_service_files(tmp_path, run, admins)
    assert len(problems) == 1 and problems[0].startswith(f"{tmp_path / 'seal'} is a link: renamed to seal.untrusted-")
    assert (target / "keep.txt").read_text() == "mine" and list((tmp_path / "seal").iterdir()) == []
    assert all(str(target) not in args[0] for args in run)


@pytest.mark.skipif(sys.platform != "win32", reason="real Windows permissions")
def test_locking_a_folder_never_follows_a_junction_in_it(tmp_path):
    folder, target = tmp_path / "protection", tmp_path / "elsewhere"
    folder.mkdir()
    target.mkdir()
    (target / "keep.txt").write_text("mine")
    subprocess.run(["icacls", str(target / "keep.txt"), "/inheritance:r", "/grant:r", f"{_me()}:F", "/Q"],
                   capture_output=True, check=True)
    before = subprocess.run(["icacls", str(target / "keep.txt")], capture_output=True, text=True).stdout
    subprocess.run(["cmd", "/c", "mklink", "/J", str(folder / "J"), str(target)], check=True, capture_output=True)
    try:
        data_acl.lock(folder, folder=True)
        assert subprocess.run(["icacls", str(target / "keep.txt")], capture_output=True, text=True).stdout == before
    finally:                                         # (the owner can always change the permissions back)
        subprocess.run(["icacls", str(folder), "/grant", f"{_me()}:F", "/C", "/Q"], capture_output=True)
