"""Seals for the downloaded protection lists: each list file's SHA-256 and size as the service last wrote it.
Reason: a list file changed by an elevated editor or a script loosened the blocking until the next download. With a
seal, the service uses the earlier copy and downloads the list again.
Defines: SEALS_FILE, record(folder, key, source), check(folder, key), check_or_seal(folder, key),
restore_tampered(protection, db, log)."""
import hashlib
import json
import threading
from pathlib import Path

SEALS_FILE = "seals.json"     # in the protection folder (write access: SYSTEM and Administrators)
_lock = threading.Lock()      # the download thread and the DNS thread both write seals


def _digest(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _load(folder: Path) -> dict:
    try:
        seals = json.loads((folder / SEALS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return seals if isinstance(seals, dict) else {}


def record(folder: Path, key: str, source: Path | None = None):
    """Seal the list <key> with the content of `source` (default folder/<key>.txt). A download seals the temporary
    file before the move into place. The DNS thread then always reads a new file with a seal."""
    path = source or folder / f"{key}.txt"
    seal = {"sha256": _digest(path), "size": path.stat().st_size}
    with _lock:
        seals = _load(folder)
        seals[key] = seal
        tmp = folder / (SEALS_FILE + ".tmp")
        tmp.write_text(json.dumps(seals), encoding="utf-8")
        tmp.replace(folder / SEALS_FILE)


def check(folder: Path, key: str) -> bool | None:
    """True when folder/<key>.txt matches its seal, False when it differs, None when the list has no seal yet."""
    seal = _load(folder).get(key)
    path = folder / f"{key}.txt"
    if not isinstance(seal, dict) or not path.exists():
        return None
    if path.stat().st_size != seal.get("size"):
        return False
    return _digest(path) == seal.get("sha256")


def check_or_seal(folder: Path, key: str) -> bool:
    """check(), and a list file that has no seal yet (downloaded by an older version) gets one now."""
    result = check(folder, key)
    if result is None and (folder / f"{key}.txt").exists():
        record(folder, key)
        return True
    return result is not False


def restore_tampered(protection, db, log) -> list[str]:
    """For lists the Protection refused (different from the seal): write lockdown.log and the App log, and clear the
    download time for a new download by the protection loop. Returns the handled keys."""
    import applog
    from blocker import protection as lists
    keys = protection.take_tampered()
    if not keys:
        return []
    cfg = lists.settings(db)
    for key in keys:
        log.warning("Protection list %s was changed outside Lockdown. The copy from before is used "
                    "until the next download", key)
        applog.record("list_tampered", f"Protection list {key} was changed outside Lockdown. The copy from before "
                      "is used until the next download", db)
        cfg["info"].get(key, {}).pop("updated", None)
    lists.save_settings(db, cfg)
    return keys
