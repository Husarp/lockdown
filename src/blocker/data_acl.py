"""Write access for the data folder's service-only files: SYSTEM and Administrators write, everyone else reads.
Reason: the installer gives Users Modify on the data folder for the tray app, and any program could rewrite the
protection lists and the hosts backup through that permission.
Defines: SERVICE_ONLY_FOLDERS, SERVICE_ONLY_FILES, DATABASE_FILES, TRUSTED_OWNERS, lock(path, folder, run),
lock_new(path, run), foreign_folder(path, owner_of), lock_service_files(data_dir, run, owner_of),
lock_database(data_dir, run), unlock_database(data_dir, run)."""
import os
import secrets
import stat
import subprocess
import sys
from pathlib import Path

SERVICE_ONLY_FOLDERS = ("protection", "seal")   # the protection lists (blocker/protection.py), config.db's seal
#                                                (config_seal.py)
SERVICE_ONLY_FILES = ("hosts.backup",)   # the hosts file as it was before Lockdown (blocker/hosts.py)
# config.db, the approvals inbox's file (approval_store.py) and the WAL files SQLite makes beside them. The service
# writes them, and the tray app opens both databases read-only.
DATABASE_FILES = ("config.db", "config.db-wal", "config.db-shm",
                  "config.db.approvals", "config.db.approvals-wal", "config.db.approvals-shm")
SYSTEM, ADMINS, USERS = "*S-1-5-18", "*S-1-5-32-544", "*S-1-5-32-545"
TRUSTED_OWNERS = ("S-1-5-18", "S-1-5-32-544")   # the owner of files SYSTEM makes is SYSTEM or Administrators
_locked: set[str] = set()                # files lock_new already locked in this process


def _icacls(*args) -> subprocess.CompletedProcess:
    exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "icacls.exe"
    return subprocess.run([str(exe), *args], capture_output=True, text=True, errors="replace", timeout=60,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def lock(path: Path, folder: bool, run=_icacls) -> list[str]:
    """SYSTEM and Administrators full control, Users read, nothing inherited from the data folder. The entries of a
    folder get the folder's new permissions. icacls acts on links themselves (/L) and only on the folder's own
    entries. Returns the icacls output of every failed step."""
    if folder:
        steps = [(str(path), "/inheritance:r", "/grant:r", f"{SYSTEM}:(OI)(CI)F", f"{ADMINS}:(OI)(CI)F",
                  f"{USERS}:(OI)(CI)RX", "/L", "/C", "/Q")]
        if any(path.iterdir()):
            steps.append((str(path / "*"), "/reset", "/L", "/C", "/Q"))
    else:
        steps = [(str(path), "/inheritance:r", "/grant:r", f"{SYSTEM}:F", f"{ADMINS}:F", f"{USERS}:R", "/C", "/Q")]
    problems = []
    for args in steps:
        problems += _step(run, args)
    return problems


def _step(run, args) -> list[str]:
    """One icacls run -> [] or [its own output when it failed]."""
    done = run(*args)
    if done.returncode == 0:
        return []
    return [f"icacls {args[0]} exit {done.returncode}: {(done.stderr or done.stdout or '').strip()}"]


def lock_new(path: Path, run=_icacls) -> list[str]:
    """lock() a service-only file the first time this process finds it existing (one the service has just made)."""
    if sys.platform != "win32" or str(path) in _locked or not path.exists():
        return []
    _locked.add(str(path))
    return lock(path, folder=False, run=run)


def lock_database(data_dir: Path, run=_icacls) -> list[str]:
    """Existing DATABASE_FILES with SYSTEM as the owner, SYSTEM and Administrators full control and Users read. An
    owner can always change the permissions of a file, and in earlier versions the tray app owned these files.
    config.db is open in the service during the lock: SQLite deletes the WAL files after the last connection closes,
    and new ones get the data folder's Users Modify. Windows only. Returns the icacls output of every failed step."""
    if sys.platform != "win32":
        return []
    problems = []
    for name in DATABASE_FILES:
        path = data_dir / name
        if path.exists():
            problems += _step(run, (str(path), "/setowner", SYSTEM, "/C", "/Q"))
            problems += _step(run, (str(path), "/inheritance:r", "/grant:r", f"{SYSTEM}:F", f"{ADMINS}:F",
                                    f"{USERS}:R", "/C", "/Q"))
    return problems


def unlock_database(data_dir: Path, run=_icacls) -> list[str]:
    """Existing DATABASE_FILES get the data folder's permissions back. The uninstaller calls this for any Lockdown
    version installed later. Windows only. Returns the icacls output of every failed step."""
    if sys.platform != "win32":
        return []
    problems = []
    for name in DATABASE_FILES:
        path = data_dir / name
        if path.exists():
            problems += _step(run, (str(path), "/reset", "/C", "/Q"))
    return problems


def _owner(path: Path) -> str | None:
    """The owner SID of `path`, or None when Windows doesn't tell."""
    import pywintypes
    import win32security
    try:
        sd = win32security.GetFileSecurity(str(path), win32security.OWNER_SECURITY_INFORMATION)
        return win32security.ConvertSidToStringSid(sd.GetSecurityDescriptorOwner())
    except pywintypes.error:
        return None


def foreign_folder(path: Path, owner_of=None) -> str | None:
    """None when `path` is a real folder owned by SYSTEM or Administrators, else the difference in words. Windows only
    (None elsewhere)."""
    if sys.platform != "win32":
        return None
    info = os.lstat(path)
    if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return "is a link"
    if not stat.S_ISDIR(info.st_mode):
        return "is not a folder"
    owner = (owner_of or _owner)(path)
    if owner not in TRUSTED_OWNERS:
        return f"has the owner {owner or 'Windows did not report'} (SYSTEM or Administrators expected)"
    return None


def _service_folder(folder: Path, run, owner_of) -> list[str]:
    """`folder` made when missing and locked. A link at its name and a folder someone else owns are renamed out of
    the way without being read or followed, and a new folder takes the name. A new folder that has entries once it
    is locked got them while it was being made, and is renamed too. -> icacls' failures and a line for each rename."""
    problems, reason = [], None
    for _attempt in range(3):
        try:
            folder.mkdir(parents=True)
            new = True
        except FileExistsError:
            new = False
        try:
            reason = foreign_folder(folder, owner_of)
            if reason is None:
                problems += lock(folder, folder=True, run=run)
                reason = foreign_folder(folder, owner_of) or (
                    "got entries during creation" if new and any(folder.iterdir()) else None)
        except FileNotFoundError:
            continue                    # (removed meanwhile: made again on the next try)
        if reason is None:
            return problems
        aside = folder.with_name(f"{folder.name}.untrusted-{secrets.token_hex(4)}")
        try:
            os.rename(folder, aside)
        except FileNotFoundError:
            continue
        except OSError as error:
            return problems + [f"{folder} {reason} and could not be renamed ({error.strerror})"]
        problems.append(f"{folder} {reason}: renamed to {aside.name}")
    return problems + [f"{folder} could not be made and locked in 3 tries" + (f" ({folder.name} {reason})" if reason else "")]


def lock_service_files(data_dir: Path, run=_icacls, owner_of=None) -> list[str]:
    """Locks the service-only folders (made when missing, see _service_folder) and the service-only files that
    exist. Windows only."""
    if sys.platform != "win32":
        return []
    problems = []
    for name in SERVICE_ONLY_FOLDERS:
        problems += _service_folder(data_dir / name, run, owner_of)
    for name in SERVICE_ONLY_FILES:
        path = data_dir / name
        if path.exists():
            _locked.add(str(path))
            problems += lock(path, folder=False, run=run)
    return problems
