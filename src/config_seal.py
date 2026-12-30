"""config.db's seal: a copy of the settings and blocks from the service's last write, in a folder with write access
only for SYSTEM and Administrators. The service compares the copy with config.db every few seconds.
Reason: an elevated program can still edit config.db (blocker/data_acl.py). A change from outside the service is found
here, logged and undone from the copy. blocker/list_seals.py has the SHA-256 of the copy.
Defines: SEAL_DIR, SNAPSHOT_KEY, CHECK_SEC, TABLES, VOLATILE, SealedConnection, content(conn), start(data_dir, db_path,
log, watch), check(db, log), stop()."""
import functools
import json
import re
import sqlite3
import threading
from pathlib import Path

SEAL_DIR = "seal"            # in the data folder: blocker/data_acl.SERVICE_ONLY_FOLDERS makes and locks it
SNAPSHOT_KEY = "config"      # the copy is seal/config.txt, with the SHA-256 in seal/seals.json (list_seals)
CHECK_SEC = 5                # how often the service compares config.db with the copy
SHOWN = 8                    # changed parts named in one App log line
# Sealed tables, parents before children (_put_back inserts in this order and deletes in the reverse one)
TABLES = ("blocked_items", "block_rules", "block_groups", "group_rules", "group_members", "categories",
          "emergency_unlocks")
# Settings the service rewrites every few seconds, left out of the seal: service.HEARTBEAT_KEY,
# trusted_time.OFFSET_KEY and LAST_TRUSTED_KEY, quota_accounting.COUNTED_KEY (tests/test_config_seal.py checks the
# names).
VOLATILE = frozenset({"service_heartbeat", "clock_offset", "clock_last_trusted", "usage.counted_until"})

_TARGET = re.compile(r"\s*(?:INSERT(?:\s+OR\s+\w+)?\s+INTO|REPLACE\s+INTO|UPDATE(?:\s+OR\s+\w+)?|DELETE\s+FROM|"
                     r"ALTER\s+TABLE)\s+[\"`\[]?(\w+)", re.IGNORECASE)
_UPDATE_BY_KEY = re.compile(r"\s*UPDATE\b.*\bWHERE\s+key\s*=\s*\?\s*$", re.IGNORECASE | re.DOTALL)
_MISSING = object()


class _State:
    """The seal state of the process: the path of the copy, the copy, the open sealed transactions (`inflight`) and
    the count of begun and ended ones (`gen`). check() compares `gen` for a stable read."""

    def __init__(self):
        self.lock = threading.Lock()
        self.folder: Path | None = None      # None: no seal in this process (the tray app, tests, before start)
        self.content: dict | None = None
        self.inflight = 0
        self.gen = 0
        self.broken = False                  # the last copy could not be written: no check until one is
        self.log = None
        self.stop = threading.Event()        # ends the _watch thread of the last start()


_state = _State()


@functools.lru_cache(maxsize=1024)
def _target(sql: str) -> str | None:
    """The table a write statement changes (lower case), or None for a statement that writes no table."""
    m = _TARGET.match(sql)
    return m.group(1).lower() if m else None


def _settings_keys(sql: str, seq) -> list | None:
    """The settings keys in the parameters of a write to the settings table, or None for keys in the SQL text or named
    parameters."""
    keys = []
    for params in seq:
        if not isinstance(params, (list, tuple)) or not params:
            return None
        keys.append(params[-1] if _UPDATE_BY_KEY.match(sql) else params[0])
    return keys


def _sealed(sql: str, seq) -> bool:
    """Does this statement write the sealed part of config.db?"""
    table = _target(sql)
    if table in TABLES:
        return True
    if table != "settings":
        return False
    keys = _settings_keys(sql, seq)
    return keys is None or any(k not in VOLATILE for k in keys)


class SealedConnection(sqlite3.Connection):
    """The connection type of a Database outside the tray app. A transaction that changes the sealed part writes the
    copy before the commit, and check() then accepts the change as the service's own. `with conn:` uses commit() and
    rollback() of this class (sqlite3.Connection.__exit__ would skip them)."""

    _in_seal = False         # this connection's open transaction has run a statement on the sealed part
    _dirty = False           # ... and that statement changed rows or columns
    _copied = False          # ... and the copy already holds what the transaction leaves

    def execute(self, sql, parameters=(), /):
        sealed = _sealed(sql, (parameters,))
        if sealed and not self._in_seal:
            self._begin()
        try:
            cursor = super().execute(sql, parameters)
        except BaseException:
            self._after_statement()
            raise
        if sealed and cursor.rowcount != 0:      # (-1: ALTER TABLE, a change of the columns)
            self._dirty = True
        self._after_statement()
        return cursor

    def executemany(self, sql, seq_of_parameters, /):
        seq = list(seq_of_parameters)
        sealed = bool(seq) and _sealed(sql, seq)
        if sealed and not self._in_seal:
            self._begin()
        try:
            cursor = super().executemany(sql, seq)
        except BaseException:
            self._after_statement()
            raise
        if sealed and cursor.rowcount != 0:
            self._dirty = True
        self._after_statement()
        return cursor

    def executescript(self, script, /):
        if self.in_transaction:
            self.commit()            # (executescript commits first: this way the copy is written before)
        if not self._in_seal:
            self._begin()
        self._dirty = True           # (the schema and its upgrades: the columns are part of the seal)
        try:
            cursor = super().executescript(script)
        finally:
            self._after_statement()
        return cursor

    def commit(self):
        if self._dirty and self.in_transaction and _state.folder is not None:
            _write_copy(self)
            self._copied = True
        try:
            super().commit()
        except BaseException:
            if not self.in_transaction:          # (SQLite rolled the transaction back)
                self._end(committed=False)
            raise
        self._end(committed=True)

    def rollback(self):
        try:
            super().rollback()
        finally:
            self._end(committed=False)

    def __exit__(self, exc_type, exc, tb):
        if exc_type is not None:
            self.rollback()
            return False
        try:
            self.commit()
        except BaseException:
            self.rollback()
            raise
        return False

    def _begin(self):
        self._in_seal = True
        with _state.lock:
            _state.inflight += 1
            _state.gen += 1

    def _after_statement(self):
        """A sealed statement that committed by itself (outside a transaction, or executescript): its copy now."""
        if self._in_seal and not self.in_transaction:
            dirty, self._dirty = self._dirty, False
            if dirty and _state.folder is not None:
                _write_copy(self)
            self._end(committed=True)

    def _end(self, committed: bool):
        if not self._in_seal:
            return
        if not committed and self._copied and _state.folder is not None:
            _write_copy(self)        # (the copy had what this transaction would have left)
        self._in_seal = self._dirty = self._copied = False
        with _state.lock:
            _state.inflight -= 1
            _state.gen += 1


def content(conn) -> dict:
    """The sealed part of config.db as JSON values: the settings (VOLATILE aside) and every row of TABLES with the
    table's column names. Read in one transaction (or inside the caller's, seeing its own changes). A table that
    isn't there yet (a brand-new database) is left out."""
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN")
    try:
        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        settings = {}
        if "settings" in names:
            settings = {row[0]: row[1] for row in conn.execute("SELECT key, value FROM settings ORDER BY key")
                        if row[0] not in VOLATILE}
        tables = {}
        for table in TABLES:
            if table in names:
                cursor = conn.execute(f"SELECT * FROM {table} ORDER BY rowid")
                tables[table] = {"columns": [d[0] for d in cursor.description],
                                 "rows": [[_plain(v) for v in row] for row in cursor]}
        return {"settings": settings, "tables": tables}
    finally:
        if own:
            sqlite3.Connection.commit(conn)      # (the end of this read only: SealedConnection.commit ends a seal)


def _plain(value):
    return {"blob": value.hex()} if isinstance(value, bytes) else value


def _stored(value):
    return bytes.fromhex(value["blob"]) if isinstance(value, dict) else value


def _write_copy(conn):
    """Write the copy (seal/config.txt) of the current content of `conn`, sealed with list_seals before the old copy
    is replaced. A failure is logged and never stops the write."""
    from blocker import list_seals
    folder = _state.folder
    try:
        data = content(conn)
        tmp = folder / f"{SNAPSHOT_KEY}.txt.tmp"
        tmp.write_text(json.dumps({"v": 1, "content": data}, separators=(",", ":"), sort_keys=True),
                       encoding="utf-8")
        list_seals.record(folder, SNAPSHOT_KEY, tmp)
        tmp.replace(folder / f"{SNAPSHOT_KEY}.txt")
    except Exception:
        with _state.lock:
            first, _state.broken = not _state.broken, True
        if first and _state.log is not None:
            _state.log.exception("The sealed copy of config.db could not be written. The next write tries again")
        return
    with _state.lock:
        _state.content, _state.broken = data, False


def _saved(folder: Path):
    """The copy on disk: its content, None when there is none, False when it no longer matches its seal."""
    from blocker import list_seals
    found = list_seals.check(folder, SNAPSHOT_KEY)
    if not found:
        return found
    try:
        saved = json.loads((folder / f"{SNAPSHOT_KEY}.txt").read_text(encoding="utf-8"))["content"]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    ok = isinstance(saved, dict) and isinstance(saved.get("settings"), dict) and isinstance(saved.get("tables"), dict)
    return saved if ok else False


def _diff(sealed: dict, current: dict) -> list[str]:
    """What differs, in words for the log: setting keys and table names."""
    out = []
    a, b = sealed.get("settings", {}), current.get("settings", {})
    out += [f"setting {k}" for k in sorted(set(a) | set(b)) if a.get(k, _MISSING) != b.get(k, _MISSING)]
    ta, tb = sealed.get("tables", {}), current.get("tables", {})
    out += [f"table {t}" for t in TABLES if ta.get(t) != tb.get(t)]
    return out


def _listed(changed: list[str]) -> str:
    more = len(changed) - SHOWN
    return ", ".join(changed[:SHOWN]) + (f" and {more} more" if more > 0 else "")


def _put_back(conn, sealed: dict, current: dict):
    """Write the copy's settings and, when any sealed table differs, all its tables back into config.db. The caller
    holds the write lock (BEGIN IMMEDIATE) and commits."""
    a, b = sealed.get("settings", {}), current.get("settings", {})
    for key in set(b) - set(a):
        conn.execute("DELETE FROM settings WHERE key = ?", (key,))
    for key, value in a.items():
        if b.get(key, _MISSING) != value:
            conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                         "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
    ta, tb = sealed.get("tables", {}), current.get("tables", {})
    if all(ta.get(t) == tb.get(t) for t in TABLES):
        return
    conn.execute("PRAGMA defer_foreign_keys = ON")
    for table in reversed(TABLES):
        if table in tb:
            conn.execute(f"DELETE FROM {table}")
    for table in TABLES:
        saved = ta.get(table)
        if not saved or table not in tb:
            continue
        have = set(tb[table]["columns"])
        cols = [c for c in saved["columns"] if c in have]
        index = [saved["columns"].index(c) for c in cols]
        if saved["rows"] and cols:
            conn.executemany(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                             [[_stored(row[i]) for i in index] for row in saved["rows"]])


def _restore(conn, sealed: dict):
    """_put_back in a transaction of its own, against config.db as it is once the write lock is taken."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        _put_back(conn, sealed, content(conn))
        conn.commit()
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise


def _report(text: str, conn):
    """A change found: the service log, and the App log (config_tampered, shown under Problems) through `conn`."""
    import applog
    if _state.log is not None:
        _state.log.warning(text)
    try:
        with conn:
            applog.insert(conn, applog.now_text(), "service", "config_tampered", applog.clip(text))
    except sqlite3.Error:
        if _state.log is not None:
            _state.log.exception("The App log line could not be written")


def check(db, log=None) -> list[str] | None:
    """Compare config.db with the copy and put back what changed outside Lockdown. -> the changed parts ([] when
    nothing changed), or None when there is no seal or a service write was under way (the next check looks again).
    A difference is read again under the write lock and compared with the copy on disk too: another Lockdown process
    (an uninstall step) seals what it writes there, and that copy is put back when it is the newer one."""
    with _state.lock:
        if _state.folder is None or _state.broken or _state.inflight or _state.content is None:
            return None
        gen, sealed, folder = _state.gen, _state.content, _state.folder
    if not _diff(sealed, content(db.conn)):
        return []
    conn = db.conn
    conn.execute("BEGIN IMMEDIATE")              # (no other connection can commit now)
    try:
        with _state.lock:
            still = not _state.inflight and _state.gen == gen
        if not still:                            # (a service write of this process ended meanwhile)
            conn.rollback()
            return None
        current, saved = content(conn), _saved(folder)
        if isinstance(saved, dict) and not _diff(saved, current):
            conn.rollback()                      # (written and sealed by another Lockdown process)
            with _state.lock:
                if _state.gen == gen:
                    _state.content = saved
            return []
        reference = saved if isinstance(saved, dict) else sealed
        changed = _diff(reference, current)
        if not changed:
            conn.rollback()
            return []
        _put_back(conn, reference, current)
        conn.commit()                            # (SealedConnection.commit writes the copy again first)
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    if saved is False:
        _report("The sealed copy of config.db was changed outside Lockdown, and a new copy was written", conn)
    _report(f"config.db was changed outside Lockdown ({_listed(changed)}), and the sealed copy was put back", conn)
    return changed


def start(data_dir: Path, db_path: Path, log, watch: bool = True):
    """The service, before its first Database: compare config.db with the copy and put back what changed while the
    service was stopped (into a new schema when config.db was emptied or replaced), seal a database that has no copy
    yet without a word (an upgrade, a first start), and with `watch` check it every CHECK_SEC seconds.
    config.db as another Lockdown version left it (its applog.version differs from the copy's: a downgrade and back)
    is sealed as it is. A seal folder that is a link or that anyone but SYSTEM or Administrators owns
    (blocker/data_acl.foreign_folder) is never read or written: config.db then runs without a seal."""
    import applog
    from blocker import data_acl
    from db import Database
    stop()
    folder = data_dir / SEAL_DIR
    folder.mkdir(parents=True, exist_ok=True)
    _state.log = log
    foreign = data_acl.foreign_folder(folder)
    saved = None if foreign else _saved(folder)
    reports = []
    conn = sqlite3.connect(db_path, timeout=10, factory=SealedConnection)
    try:
        current = content(conn)
        if not current["tables"]:            # a new config.db, or one emptied or replaced: its schema first
            Database(db_path, service=True).close()
            current = content(conn)
        if foreign:
            reports.append(f"The seal folder {foreign}. config.db is not sealed while the service runs")
        elif saved is False:
            reports.append("The sealed copy of config.db was changed outside Lockdown, and the current config.db was sealed")
        elif saved is not None:
            ours, theirs = saved["settings"].get(applog.VERSION_KEY), current["settings"].get(applog.VERSION_KEY)
            changed = _diff(saved, current)
            if theirs is not None and theirs != ours:
                log.info("Lockdown %s used config.db after the last seal. The current file was sealed",
                         theirs)
            elif changed:
                _restore(conn, saved)
                reports.append(f"config.db was changed while the service was stopped ({_listed(changed)}), and "
                             "the sealed copy was put back")
        if not foreign:
            _state.folder = folder
            _write_copy(conn)                # (sealed now: the copy of config.db as it stands after all this)
        for text in reports:
            _report(text, conn)
    finally:
        conn.close()
    if watch and not foreign:
        stopper = _state.stop = threading.Event()
        threading.Thread(target=_watch, args=(db_path, log, stopper), name="lockdown-config-seal",
                         daemon=True).start()


def _watch(db_path: Path, log, stopper: threading.Event):
    from db import Database
    db = Database(db_path, service=True)
    try:
        while not stopper.wait(CHECK_SEC):
            try:
                check(db, log)
            except Exception:
                log.exception("Checking config.db against the seal failed")
    finally:
        db.close()


def stop():
    """Ends the seal in this process: no more checks or copies (tests; the service ends with its process)."""
    _state.stop.set()
    with _state.lock:
        _state.folder = _state.content = None
        _state.broken = False
