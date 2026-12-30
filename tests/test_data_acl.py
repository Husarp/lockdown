"""Tests for src/blocker/data_acl.py: the data folder's service-only files are read-only for Users.
Reason: with the installer's Users Modify on the data folder, any program could rewrite the protection lists.
Defines: test functions only."""
import ctypes
import subprocess
import sys

import pytest

from blocker import data_acl


class Recorder(list):
    def __call__(self, *args):
        self.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(data_acl.sys, "platform", "win32")
    monkeypatch.setattr(data_acl, "_locked", set())


def test_the_protection_folder_and_its_files_are_locked(tmp_path, windows):
    (tmp_path / "protection").mkdir()
    (tmp_path / "protection" / "adult.txt").write_text("example.com\n")
    run = Recorder()
    assert data_acl.lock_service_files(tmp_path, run) == []
    folder = str(tmp_path / "protection")
    assert run == [(folder, "/inheritance:r", "/grant:r", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F",
                    "*S-1-5-32-545:(OI)(CI)RX", "/C", "/Q"),
                   (str(tmp_path / "protection" / "*"), "/reset", "/T", "/C", "/Q")]


def test_a_missing_protection_folder_is_made_and_an_empty_one_needs_no_reset(tmp_path, windows):
    run = Recorder()
    data_acl.lock_service_files(tmp_path, run)
    assert (tmp_path / "protection").is_dir() and len(run) == 1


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
    problems = data_acl.lock_service_files(tmp_path, refuses)
    assert problems == [f"icacls {tmp_path / 'protection'} exit 5: Access is denied."]


def test_nothing_runs_off_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(data_acl.sys, "platform", "linux")
    run = Recorder()
    assert data_acl.lock_service_files(tmp_path, run) == [] and run == []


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
