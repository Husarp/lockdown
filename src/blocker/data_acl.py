"""Write access for the data folder's service-only files: SYSTEM and Administrators write, everyone else reads.
Reason: the installer gives Users Modify on the data folder for the tray app, and any program could rewrite the
protection lists and the hosts backup through that permission.
Defines: SERVICE_ONLY_FOLDERS, SERVICE_ONLY_FILES, lock(path, folder, run), lock_new(path, run),
lock_service_files(data_dir, run)."""
import os
import subprocess
import sys
from pathlib import Path

SERVICE_ONLY_FOLDERS = ("protection",)   # the protection lists (blocker/protection.py downloads them)
SERVICE_ONLY_FILES = ("hosts.backup",)   # the hosts file as it was before Lockdown (blocker/hosts.py)
SYSTEM, ADMINS, USERS = "*S-1-5-18", "*S-1-5-32-544", "*S-1-5-32-545"
_locked: set[str] = set()                # files lock_new already locked in this process


def _icacls(*args) -> subprocess.CompletedProcess:
    exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "icacls.exe"
    return subprocess.run([str(exe), *args], capture_output=True, text=True, errors="replace", timeout=60,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def lock(path: Path, folder: bool, run=_icacls) -> list[str]:
    """SYSTEM and Administrators full control, Users read, nothing inherited from the data folder. The files of a
    folder get the folder's new permissions. Returns the icacls output of every failed step."""
    if folder:
        steps = [(str(path), "/inheritance:r", "/grant:r", f"{SYSTEM}:(OI)(CI)F", f"{ADMINS}:(OI)(CI)F",
                  f"{USERS}:(OI)(CI)RX", "/C", "/Q")]
        if any(path.iterdir()):
            steps.append((str(path / "*"), "/reset", "/T", "/C", "/Q"))
    else:
        steps = [(str(path), "/inheritance:r", "/grant:r", f"{SYSTEM}:F", f"{ADMINS}:F", f"{USERS}:R", "/C", "/Q")]
    problems = []
    for args in steps:
        done = run(*args)
        if done.returncode != 0:
            problems.append(f"icacls {args[0]} exit {done.returncode}: {(done.stderr or done.stdout or '').strip()}")
    return problems


def lock_new(path: Path, run=_icacls) -> list[str]:
    """lock() a service-only file the first time this process finds it existing (one the service has just made)."""
    if sys.platform != "win32" or str(path) in _locked or not path.exists():
        return []
    _locked.add(str(path))
    return lock(path, folder=False, run=run)


def lock_service_files(data_dir: Path, run=_icacls) -> list[str]:
    """Locks the service-only folders (made when missing) and the service-only files that exist. Windows only."""
    if sys.platform != "win32":
        return []
    problems = []
    for name in SERVICE_ONLY_FOLDERS:
        folder = data_dir / name
        folder.mkdir(parents=True, exist_ok=True)
        problems += lock(folder, folder=True, run=run)
    for name in SERVICE_ONLY_FILES:
        path = data_dir / name
        if path.exists():
            _locked.add(str(path))
            problems += lock(path, folder=False, run=run)
    return problems
