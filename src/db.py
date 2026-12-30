"""SQLite database layer (shared by GUI and service)."""
import contextlib
import functools
import json
import logging
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import applog
import applog_changes
import modes
import pause
from blocker.apps import greys
from paths import DB_PATH
from block_method import blocking_way
from rules import RESET_KEY, TIME_FMT, LimitClock, Usage, effective_rules, item_block, rule_block

SCHEMA = """
CREATE TABLE IF NOT EXISTS blocked_items (
    id INTEGER PRIMARY KEY,
    display_name TEXT NOT NULL,   -- friendly name: "Reddit", "Discord"
    target TEXT NOT NULL,         -- sites: space-separated hostnames ("x.com twitter.com"); apps: exe name ("discord.exe")
    item_type TEXT NOT NULL,      -- "site" or "app"
    block_type TEXT,
    disabled INTEGER,             -- 1 = paused: kept with its rules, but nothing is enforced              -- apps: kill, firewall, both
    note TEXT,
    source TEXT,                  -- manual, popular, app-browser
    notify TEXT,                  -- blocked-visit alerts override: NULL = default, 'on', 'off'
    app_path TEXT,                -- apps: full exe path (firewall rule, icon)
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS block_rules (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES blocked_items(id) ON DELETE CASCADE,
    rule_type TEXT NOT NULL,      -- permanent, scheduled, time_limit, switch_limit, temporary
    daily_limit_min INTEGER,      -- time_limit: minutes per day / week / month (any combination)
    daily_limit_days TEXT,        -- time_limit: JSON [Mon..Sun] minutes or null, instead of daily_limit_min
    weekly_limit_min INTEGER,
    monthly_limit_min INTEGER,
    daily_switch_limit INTEGER,   -- switch_limit: openings per day / week / month (any combination)
    weekly_switch_limit INTEGER,
    monthly_switch_limit INTEGER,
    schedule TEXT,                -- JSON {"mode": "allow"|"block", "windows": [{"days", "start", "end"}]}
    temp_until DATETIME,          -- local time, "YYYY-MM-DD HH:MM:SS"
    allowance_min INTEGER,        -- scheduled: minutes allowed during blocked hours
    allowance_shared INTEGER,     -- group rule: 0 = each member gets its own allowance (default: one shared pot)
    switch_mode TEXT,             -- switch_limit: "visit" (launches / new visits, default) or "switch" (every switch)
    visit_gap_min INTEGER,        -- switch_limit, visit mode: minutes away before a site visit counts as new
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Groups: named sets of rules shared by their member sites/apps
CREATE TABLE IF NOT EXISTS block_groups (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    disabled INTEGER,             -- 1 = paused: its rules stop applying to every member
    app_block TEXT,               -- how its app members are blocked (blocker.apps flags); NULL = as each is set
    site_block TEXT,              -- how its site members are blocked (blocker.site_block flags); NULL = the same
    member_blocks TEXT,           -- JSON {item_id: flags}: what a member adds on top of the group's way
    icon TEXT,                    -- the picked icon key (group_look.KEYS); NULL = automatic, from the name
    color TEXT,                   -- the picked colour (group_look.HUES); NULL = automatic, from the id
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS group_rules (
    id INTEGER PRIMARY KEY,
    group_id INTEGER NOT NULL REFERENCES block_groups(id) ON DELETE CASCADE,
    rule_type TEXT NOT NULL,
    daily_limit_min INTEGER,      -- a group daily limit is one shared total
    daily_limit_days TEXT,        -- the same per weekday (see block_rules)
    schedule TEXT,
    temp_until DATETIME,
    allowance_min INTEGER,
    allowance_shared INTEGER,
    daily_switch_limit INTEGER,   -- a group opening limit is one shared total
    switch_mode TEXT,
    visit_gap_min INTEGER,
    weekly_limit_min INTEGER,
    monthly_limit_min INTEGER,
    weekly_switch_limit INTEGER,
    monthly_switch_limit INTEGER
);

CREATE TABLE IF NOT EXISTS group_members (
    group_id INTEGER NOT NULL REFERENCES block_groups(id) ON DELETE CASCADE,
    item_id INTEGER NOT NULL REFERENCES blocked_items(id) ON DELETE CASCADE,
    overrides TEXT NOT NULL DEFAULT '{}',   -- JSON {rule_type: customized rule} for this member
    PRIMARY KEY (group_id, item_id)
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS notification_history (
    id INTEGER PRIMARY KEY,
    timestamp REAL NOT NULL,       -- Unix time at delivery
    message TEXT NOT NULL
);

-- Blocked site visits / closed apps (written by the service, read by the tray agent)
CREATE TABLE IF NOT EXISTS block_events (
    id INTEGER PRIMARY KEY,
    timestamp DATETIME,           -- local time
    hostname TEXT,                -- site hostname or app exe name
    item_id INTEGER,
    display_name TEXT,
    reason TEXT,                  -- permanent, temporary, schedule, limit
    until DATETIME                -- local time, NULL = indefinitely
);

-- Seconds used, per owner ("item:<id>" / "group:<id>") and bucket ("day:<date>" / "win:<rule>:<end>")
CREATE TABLE IF NOT EXISTS usage (
    owner TEXT NOT NULL,
    bucket TEXT NOT NULL,
    seconds INTEGER NOT NULL DEFAULT 0,
    day TEXT NOT NULL,            -- date written (for loading recent rows only)
    PRIMARY KEY (owner, bucket)
);

-- Screen time: seconds per minute per foreground app (and site, when it's a browser)
CREATE TABLE IF NOT EXISTS activity (
    minute TEXT NOT NULL,         -- "YYYY-MM-DD HH:MM" (trusted local time)
    exe TEXT NOT NULL,            -- foreground app
    site TEXT NOT NULL DEFAULT '',-- hostname of the active tab, if the app is a browser
    seconds INTEGER NOT NULL DEFAULT 0,
    active_seconds INTEGER NOT NULL DEFAULT 0,   -- of which with keyboard/mouse input in the last 5 min
    PRIMARY KEY (minute, exe, site)
);

-- Every switch to another app / site (for "you switched to Discord 47 times today")
CREATE TABLE IF NOT EXISTS switch_events (
    id INTEGER PRIMARY KEY,
    timestamp DATETIME,           -- trusted local time
    exe TEXT,
    site TEXT
);

-- Emergency unlocks: personal blocks are lifted until `until` (older uses can target specific items)
CREATE TABLE IF NOT EXISTS emergency_unlocks (
    id INTEGER PRIMARY KEY,
    started DATETIME,             -- trusted local time
    until DATETIME,
    item_ids TEXT NOT NULL,       -- JSON list
    names TEXT NOT NULL,          -- JSON list of display names (kept for history / graphs)
    alerts INTEGER,               -- 1: bedtime and break alerts are paused until `until` as well (0.84.7)
    tier TEXT,                    -- the kind of emergency it was a use of (emergency.tiers); NULL: from before kinds
    all_blocks INTEGER            -- 1: every personal block is lifted
);

-- Network log: new connections per minute, app and address (kept for 1 hour; written by the service)
CREATE TABLE IF NOT EXISTS network_log (
    minute TEXT NOT NULL,         -- "YYYY-MM-DD HH:MM" (trusted local time)
    exe TEXT NOT NULL,
    ip TEXT NOT NULL,
    port INTEGER NOT NULL,
    domain TEXT NOT NULL DEFAULT '',   -- from the Windows DNS cache ('' = unknown)
    count INTEGER NOT NULL DEFAULT 0,  -- connections opened in that minute
    windows INTEGER NOT NULL DEFAULT 0,  -- a Windows program (svchost etc.)
    local INTEGER NOT NULL DEFAULT 0,    -- this PC / local network
    PRIMARY KEY (minute, exe, ip, port)
);

-- What happened with reminders: breaks taken, reminders done / snoozed / "really done?" answers
CREATE TABLE IF NOT EXISTS reminder_log (
    timestamp TEXT,               -- trusted local time
    what TEXT,                    -- "break", "sleep" or a reminder id
    result TEXT
);

-- Screen-time category chosen for an app (exe) or site (hostname)
CREATE TABLE IF NOT EXISTS categories (
    kind TEXT NOT NULL,           -- "app" or "site"
    name TEXT NOT NULL,
    category TEXT NOT NULL,       -- productive, neutral, distracting
    PRIMARY KEY (kind, name)
);

-- Sites the user has blocked before (for suggestions; clearable)
CREATE TABLE IF NOT EXISTS site_history (
    hostname TEXT PRIMARY KEY,
    display_name TEXT,
    last_used DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Daily roll-ups, kept forever. Per-minute / per-event detail older than retention.DETAIL_DAYS is added here and
-- deleted in the same transaction (retention.py), so a day is counted exactly once: raw rows + roll-up rows.
CREATE TABLE IF NOT EXISTS daily_activity (
    day TEXT NOT NULL,            -- "YYYY-MM-DD"
    exe TEXT NOT NULL,
    site TEXT NOT NULL DEFAULT '',
    seconds INTEGER NOT NULL DEFAULT 0,
    active_seconds INTEGER NOT NULL DEFAULT 0,
    first_minute TEXT,            -- earliest "YYYY-MM-DD HH:MM" it was recorded that day
    PRIMARY KEY (day, exe, site)
);

CREATE TABLE IF NOT EXISTS daily_switches (
    day TEXT NOT NULL,
    exe TEXT NOT NULL DEFAULT '',
    site TEXT NOT NULL DEFAULT '',
    count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, exe, site)
);

CREATE TABLE IF NOT EXISTS daily_block_events (
    day TEXT NOT NULL,
    item_id INTEGER,
    display_name TEXT,
    hostname TEXT,
    reason TEXT,
    count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS daily_reminders (
    day TEXT NOT NULL,
    what TEXT,
    result TEXT,
    count INTEGER NOT NULL DEFAULT 0
);

-- Bumped (by the triggers below, in the same transaction) whenever any connection changes the blocked items or
-- their rules: list_items() reuses what it loaded until this changes - it was 45 ms with 6 000 items, every 2-5 s.
CREATE TABLE IF NOT EXISTS change_counter (
    name TEXT PRIMARY KEY,
    n INTEGER NOT NULL DEFAULT 0
);
CREATE TRIGGER IF NOT EXISTS blocked_items_insert_count AFTER INSERT ON blocked_items BEGIN
    INSERT INTO change_counter (name, n) VALUES ('items', 1) ON CONFLICT(name) DO UPDATE SET n = n + 1;
END;
CREATE TRIGGER IF NOT EXISTS blocked_items_update_count AFTER UPDATE ON blocked_items BEGIN
    INSERT INTO change_counter (name, n) VALUES ('items', 1) ON CONFLICT(name) DO UPDATE SET n = n + 1;
END;
CREATE TRIGGER IF NOT EXISTS blocked_items_delete_count AFTER DELETE ON blocked_items BEGIN
    INSERT INTO change_counter (name, n) VALUES ('items', 1) ON CONFLICT(name) DO UPDATE SET n = n + 1;
END;
CREATE TRIGGER IF NOT EXISTS block_rules_insert_count AFTER INSERT ON block_rules BEGIN
    INSERT INTO change_counter (name, n) VALUES ('items', 1) ON CONFLICT(name) DO UPDATE SET n = n + 1;
END;
CREATE TRIGGER IF NOT EXISTS block_rules_update_count AFTER UPDATE ON block_rules BEGIN
    INSERT INTO change_counter (name, n) VALUES ('items', 1) ON CONFLICT(name) DO UPDATE SET n = n + 1;
END;
CREATE TRIGGER IF NOT EXISTS block_rules_delete_count AFTER DELETE ON block_rules BEGIN
    INSERT INTO change_counter (name, n) VALUES ('items', 1) ON CONFLICT(name) DO UPDATE SET n = n + 1;
END;
""" + applog.DDL

# Columns added after a table was first released: (table, column, definition)
MIGRATIONS = [("blocked_items", "notify", "TEXT"), ("blocked_items", "app_path", "TEXT"),
              ("block_rules", "allowance_min", "INTEGER"), ("group_rules", "daily_switch_limit", "INTEGER"),
              ("block_rules", "switch_mode", "TEXT"), ("block_rules", "visit_gap_min", "INTEGER"),
              ("group_rules", "switch_mode", "TEXT"), ("group_rules", "visit_gap_min", "INTEGER"),
              ("block_rules", "allowance_shared", "INTEGER"), ("group_rules", "allowance_shared", "INTEGER"),
              ("blocked_items", "disabled", "INTEGER"), ("block_groups", "disabled", "INTEGER"),
              ("emergency_unlocks", "alerts", "INTEGER"),
              ("block_groups", "app_block", "TEXT"), ("block_groups", "site_block", "TEXT"),
              ("block_groups", "member_blocks", "TEXT"),
              ("block_groups", "icon", "TEXT"), ("block_groups", "color", "TEXT"),
              ("block_rules", "daily_limit_days", "TEXT"), ("group_rules", "daily_limit_days", "TEXT"),
              ("emergency_unlocks", "tier", "TEXT"), ("emergency_unlocks", "all_blocks", "INTEGER")]
MIGRATIONS += [(t, c, "INTEGER") for t in ("block_rules", "group_rules")
               for c in ("weekly_limit_min", "monthly_limit_min", "weekly_switch_limit", "monthly_switch_limit")]
RULE_COLUMNS = ("rule_type", "schedule", "temp_until", "daily_limit_min", "allowance_min", "allowance_shared",
                "daily_switch_limit",
                "switch_mode", "visit_gap_min", "weekly_limit_min", "monthly_limit_min", "weekly_switch_limit",
                "monthly_switch_limit", "daily_limit_days")
USAGE_DAYS_LOADED = 40   # monthly limits (+ a long day after a reset-time change)

# One per hot WHERE / ORDER BY (see design/rebuild/inventory-perf.md #3-#5). activity and network_log need none: their
# primary keys start with `minute`, which is what every query on them ranges over.
INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_usage_window ON usage(substr(bucket, -16)) WHERE bucket LIKE 'win:%'",
    "CREATE INDEX IF NOT EXISTS idx_switch_events_ts ON switch_events(timestamp)",      # stats.switches, averages
    "CREATE INDEX IF NOT EXISTS idx_block_events_ts ON block_events(timestamp)",        # blocked_events(day), log
    "CREATE INDEX IF NOT EXISTS idx_usage_day ON usage(day)",                           # usage_lookup, every tick
    "CREATE INDEX IF NOT EXISTS idx_reminder_log_what_ts ON reminder_log(what, timestamp)",   # reminders.counts
    "CREATE INDEX IF NOT EXISTS idx_reminder_log_ts ON reminder_log(timestamp)",        # retention
    "CREATE INDEX IF NOT EXISTS idx_block_rules_item ON block_rules(item_id)",          # update_item, cascades
    "CREATE INDEX IF NOT EXISTS idx_block_rules_temp ON block_rules(temp_until) WHERE rule_type = 'temporary'",
    "CREATE INDEX IF NOT EXISTS idx_group_rules_group ON group_rules(group_id)",        # update_group, cascades
    "CREATE INDEX IF NOT EXISTS idx_group_rules_temp ON group_rules(temp_until) WHERE rule_type = 'temporary'",
    "CREATE INDEX IF NOT EXISTS idx_group_members_item ON group_members(item_id)",      # item delete, cleanup
    "CREATE INDEX IF NOT EXISTS idx_daily_block_events_day ON daily_block_events(day)",
    "CREATE INDEX IF NOT EXISTS idx_daily_reminders_what_day ON daily_reminders(what, day)",
]
QUOTA_SCHEMA = """
-- Local accounting evidence, never imported and never used to authorize enforcement changes.
CREATE TABLE IF NOT EXISTS quota_pauses (
    started TEXT PRIMARY KEY,
    until TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_quota_pause_until ON quota_pauses(until);
CREATE INDEX IF NOT EXISTS idx_emergency_until ON emergency_unlocks(until);
CREATE TABLE IF NOT EXISTS quota_carry (
    owner TEXT NOT NULL,
    bucket TEXT NOT NULL,
    micros INTEGER NOT NULL,
    day TEXT NOT NULL,
    PRIMARY KEY (owner, bucket)
);
CREATE TABLE IF NOT EXISTS quota_service_spans (
    owner TEXT NOT NULL,
    bucket TEXT NOT NULL,
    started TEXT NOT NULL,
    until TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_quota_service_until ON quota_service_spans(until);
CREATE INDEX IF NOT EXISTS idx_quota_service_target ON quota_service_spans(owner, bucket, until);
CREATE TABLE IF NOT EXISTS quota_writer_marks (
    writer TEXT PRIMARY KEY,
    counted_through REAL NOT NULL
);
"""

# PRAGMA user_version of the shared schema. The local quota tables have a separate installation check.
SCHEMA_VERSION = 12   # 2: change_counter + its triggers (0.84.0 review); 3: media hosts for www. sites (0.84.1)
#                      4: emergency_unlocks.alerts (0.84.7); 5: how a group's members are blocked (0.84.11)
#                      6: a daily time limit per weekday (0.84.12); 7: emergency_unlocks.tier (emergency kinds)
#                      8: a member app's own way replaces the group's (was: added on top) - same schema
#                      9: a group's icon and colour (looks only)
#                      10: app_events, the App log (applog.py)
#                      11: carry legacy overlapping-window allowance usage into the continuous bucket
#                      12: global emergency unlocks and local desktop notification history
NOTIFICATION_HISTORY_LIMIT = 100
UI_BUSY_SEC = 1.5        # the window's connection: wait at most this long for a lock (it was 10 s - a frozen window)
BUSY_SEC = 10            # everyone else (service, worker threads)
WRITE_RETRY_SEC = 10     # a structural write from the window is retried this long before it gives up (as before)
# Settings the window may keep in memory while the database is locked (written by a background thread as soon as it
# is free): only how the window looks / what it last showed. Everything else is written at once (see set_setting).
DEFERRABLE_PREFIXES = ("ui.", "dash.", "screentime.", "stats.goal_hours", "notify.last_alert", "updates.",
                       "digest.last")
VERSIONED_SETTINGS = {"app.off", "site_minimize.interval_sec", RESET_KEY}


def deferrable(key: str) -> bool:
    return key.startswith(DEFERRABLE_PREFIXES)

log = logging.getLogger("lockdown.db")


def _locked(error: Exception) -> bool:
    text = str(error).lower()
    return "locked" in text or "busy" in text


def _write(fn):
    """A write the window must not lose: on its connection (short busy timeout) a lock is retried for up to
    WRITE_RETRY_SEC - only for the outermost call, outside any open transaction, so nothing is half-done twice."""
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        if not self.ui or self._write_depth or self.conn.in_transaction:
            self._write_depth += 1
            try:
                return fn(self, *args, **kwargs)
            finally:
                self._write_depth -= 1
        deadline = time.monotonic() + WRITE_RETRY_SEC
        while True:
            self._write_depth += 1
            try:
                return fn(self, *args, **kwargs)
            except sqlite3.OperationalError as e:
                if not _locked(e) or self.conn.in_transaction or time.monotonic() >= deadline:
                    raise
            finally:
                self._write_depth -= 1
            time.sleep(0.05)
    return wrapper



class Database:
    def __init__(self, path: Path = DB_PATH, ui: bool = False, service: bool = False):
        """ui=True for the window's own connection: a short busy timeout, so a lock held by the service or a
        worker never freezes the window for 10 s. Settings written while locked are kept in memory (and read
        back from there) and written by a background thread as soon as the lock is free, never lost.
        service=True for the service's own connections (webapi/service_methods.ServiceContext,
        webapi/resident_ops.database_migrate, config_seal.py): they write config.db themselves, also in a test that
        runs the tray app and the service in one process."""
        import service_writes
        agent = service_writes.through_service() and not service     # (the tray app: its writes go to the service)
        path.parent.mkdir(parents=True, exist_ok=True)
        if agent and not Path(path).exists():
            service_writes.write(None, "database_migrate")       # (the agent: the service makes config.db)
        self.path, self.ui = Path(path), ui
        # The tray app opens config.db read-only. Only SYSTEM and Administrators may write the file
        # (blocker/data_acl.py), and a write from here raises an error.
        self.read_only = agent
        # (the long timeout while opening: right after an update the service may be busy creating the indexes)
        if self.read_only:
            self.conn = sqlite3.connect(self.path.absolute().as_uri() + "?mode=ro", uri=True, timeout=BUSY_SEC,
                                        check_same_thread=False)
        else:          # (the service's connections update the seal of config.db: config_seal.py)
            import config_seal
            self.conn = sqlite3.connect(path, timeout=BUSY_SEC, check_same_thread=False,
                                        factory=config_seal.SealedConnection)
        self.conn.row_factory = sqlite3.Row
        self._write_depth = 0
        self._items = None                            # (items_version, list_items() result)
        self._parsed: dict = {}                       # (key, parse) -> (raw text, parsed value)
        self._pending: dict[str, tuple] = {}          # ui: key -> (newest value, database value when it was set)
        self._pending_lock = threading.Lock()
        self._flushed = threading.Condition(self._pending_lock)
        self._flushing = False
        self._wal(BUSY_SEC)
        self.conn.execute("PRAGMA foreign_keys=ON")
        if agent and self._behind():
            service_writes.write(self, "database_migrate")    # (the agent: the service updates config.db)
            if self._behind():
                raise sqlite3.OperationalError("config.db is from an older version of Lockdown, and the service "
                                               "did not update the file")
        self._migrate()
        has_quota, has_categories = self.conn.execute(
            "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'quota_pauses'), "
            "EXISTS(SELECT 1 FROM settings WHERE key = 'categories.unassigned' AND value = '1')").fetchone()
        if not has_quota:
            self._migrate_quota()
        if not has_categories:
            self._unassigned_categories()
        if ui:
            self.conn.execute(f"PRAGMA busy_timeout={int(UI_BUSY_SEC * 1000)}")

    def _behind(self) -> bool:
        """Does config.db still need what _migrate, _migrate_quota or _unassigned_categories do?"""
        if self.conn.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
            return True
        has_quota, has_categories = self.conn.execute(
            "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'quota_pauses'), "
            "EXISTS(SELECT 1 FROM settings WHERE key = 'categories.unassigned' AND value = '1')").fetchone()
        return not (has_quota and has_categories)

    def _unassigned_categories(self):
        """Move legacy Neutral choices once; later deliberate Neutral choices stay put.
        Keep the marker and the rows in one transaction, including when two processes open together.
        """
        if self.get_setting("categories.unassigned", "") == "1":
            return
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            if self.get_setting("categories.unassigned", "") != "1":
                self.conn.execute("UPDATE categories SET category = 'unassigned' WHERE category = 'neutral'")
                self.conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('categories.unassigned', '1')")
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    def _wal(self, timeout: float):
        """WAL mode (persistent in the file, so normally only read here). Switching a brand-new file to WAL
        doesn't wait for SQLite's busy handler, so two processes creating it together (first start: service and
        tray) could fail with "database is locked" - wait for it here instead."""
        deadline = time.monotonic() + timeout
        while True:
            try:
                if str(self.conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() != "wal":
                    if self.read_only:        # (the service sets WAL mode, and this connection is read-only)
                        return
                    self.conn.execute("PRAGMA journal_mode=WAL")
                return
            except sqlite3.OperationalError as e:
                if not _locked(e) or time.monotonic() >= deadline:
                    raise
                time.sleep(0.02)

    def _migrate(self):
        """Create / upgrade the schema - only when PRAGMA user_version says this database hasn't had it yet, so a
        normal open is two PRAGMAs instead of ~20 queries (it is opened four or more times per session)."""
        was = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if was >= SCHEMA_VERSION:
            return
        self.conn.executescript(SCHEMA)
        self.conn.execute("BEGIN IMMEDIATE")   # the service may be opening it at the same moment
        try:
            for table, column, definition in MIGRATIONS:
                cols = {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")}
                if column not in cols:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
            if self.conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'site_usage'").fetchone():  # 0.3.x
                self.conn.execute("INSERT OR IGNORE INTO usage (owner, bucket, seconds, day) "
                                  "SELECT 'item:' || item_id, 'day:' || date, seconds, date FROM site_usage")
                self.conn.execute("DROP TABLE site_usage")
            for statement in INDEXES:
                self.conn.execute(statement)
            if was < 8:
                self._own_app_ways()
            if was < 11:
                self._merge_window_usage()
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise
        from importer.popular import add_media_hosts
        add_media_hosts(self)   # one-off: youtube.com also covers googlevideo.com now (the video itself)
        import mojibake
        mojibake.repair_saved(self)   # one-off: text typed before 0.70.1, when AltGr letters arrived wrong
        # one-time statistics for the new indexes (sampled, so it is quick even on a years-old database)
        self.conn.execute("PRAGMA analysis_limit=1000")
        self.conn.execute("ANALYZE")
        self.conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        self.conn.commit()

    def _migrate_quota(self):
        """Install the local accounting tables and seed any saved pause exactly once."""
        exists = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'quota_pauses'"
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            if self.conn.execute(exists).fetchone():
                return
            for statement in QUOTA_SCHEMA.split(";"):
                if statement.strip():
                    self.conn.execute(statement)
            saved = pause._load(self.get_setting(pause.KEY))
            if saved:
                self.conn.execute("INSERT INTO quota_pauses VALUES (?, ?)",
                                  (self._quota_stamp(saved["started"]), self._quota_stamp(saved["until"])))

    def _merge_window_usage(self):
        """One-off upgrade: old window-end counters belong to their continuous blocked stretch.
        Move, rather than copy, so reopening cannot count them twice. Never discard a counter we cannot identify.
        """
        from rules import allowance_bucket, allowance_owner, schedule_until, counted_rules
        groups = self.list_groups()
        schedules = {}
        for item in self.list_items():
            for rule in counted_rules(item, groups):
                if rule["rule_type"] == "scheduled" and rule.get("schedule"):
                    schedules[(allowance_owner(rule), rule["rule_key"])] = rule
        rows = self.conn.execute("SELECT owner, bucket, seconds, day FROM usage WHERE bucket LIKE 'win:%'").fetchall()
        for owner, bucket, seconds, day in rows:
            rule = schedules.get((owner, bucket[4:-17]))
            if rule is None:
                continue
            try:
                end = datetime.strptime(bucket[-16:], "%Y-%m-%dT%H:%M")
                until = schedule_until(rule["schedule"], end - timedelta(minutes=1))
            except (ValueError, KeyError, TypeError, OverflowError):
                continue
            target = allowance_bucket(rule, until) if until else bucket
            if target != bucket:
                self.conn.execute("INSERT INTO usage (owner, bucket, seconds, day) VALUES (?, ?, ?, ?) "
                                  "ON CONFLICT(owner, bucket) DO UPDATE SET seconds = seconds + excluded.seconds",
                                  (owner, target, seconds, day))
                self.conn.execute("DELETE FROM usage WHERE owner = ? AND bucket = ?", (owner, bucket))

    def _own_app_ways(self):
        """One-off (schema 8): a member app's own way used to be added on top of the group's (or of its own); it is
        now the way it is blocked with, so each saved one becomes the merged way - blocked exactly as before."""
        import block_method
        items = {r["id"]: r["block_type"] for r in self.conn.execute(
            "SELECT id, block_type FROM blocked_items WHERE item_type != 'site'")}
        for g in self.conn.execute("SELECT id, app_block, member_blocks FROM block_groups "
                                   "WHERE member_blocks IS NOT NULL").fetchall():
            try:
                ways = json.loads(g["member_blocks"] or "{}")
            except ValueError:
                continue
            new = {i: block_method.own_app_way(g["app_block"], items[int(i)], w) if int(i) in items else w
                   for i, w in ways.items()}
            if new != ways:
                self.conn.execute("UPDATE block_groups SET member_blocks = ? WHERE id = ?", (json.dumps(new), g["id"]))

    def close(self):
        self.flush()
        self.conn.close()

    # ---------- blocked items ----------

    @_write
    def add_item(self, display_name: str, targets: list[str], item_type: str = "site", source: str = "manual",
                 rules: list[dict] | None = None, notify: str | None = None, block_type: str | None = None,
                 app_path: str | None = None) -> int:
        """Add a site/app with its own rules (may be none if it's only in groups). Returns the item id."""
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO blocked_items (display_name, target, item_type, source, notify, block_type, app_path) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (display_name, " ".join(targets), item_type, source, notify, block_type, app_path))
            self._insert_rules("block_rules", "item_id", cur.lastrowid, rules or [])
        return cur.lastrowid

    def add_site(self, display_name: str, hostnames: list[str], source: str = "manual",
                 rules: list[dict] | None = None, notify: str | None = None) -> int:
        """Add a site (default: one permanent rule)."""
        return self.add_item(display_name, hostnames, "site", source, rules or [{"rule_type": "permanent"}], notify)

    @_write
    def block_now(self, owner_id: int, until: str, group: bool = False) -> str:
        """Persist only a temporary tightening, atomically merging the longest end. No other edits are saved."""
        table, owner_col, owners = (("group_rules", "group_id", "block_groups") if group else
                                    ("block_rules", "item_id", "blocked_items"))
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            if not self.conn.execute(f"SELECT id FROM {owners} WHERE id = ?", (owner_id,)).fetchone():
                raise ValueError("Save this item or group before using Block now.")
            ends = [r[0] for r in self.conn.execute(
                f"SELECT temp_until FROM {table} WHERE {owner_col} = ? AND rule_type = 'temporary'",
                (owner_id,)) if r[0]]
            until = max([until, *ends])
            self.conn.execute(f"DELETE FROM {table} WHERE {owner_col} = ? AND rule_type = 'temporary'", (owner_id,))
            self._insert_rules(table, owner_col, owner_id, [{"rule_type": "temporary", "temp_until": until}])
        return until

    def _insert_rules(self, table: str, owner_col: str, owner_id: int, rules: list[dict]):
        for r in rules:
            self.conn.execute(
                f"INSERT INTO {table} ({owner_col}, {', '.join(RULE_COLUMNS)}) "
                f"VALUES ({', '.join('?' * (len(RULE_COLUMNS) + 1))})",
                (owner_id, *(r.get(c) for c in RULE_COLUMNS)))

    @_write
    def update_item(self, item_id: int, display_name: str, targets: list[str], notify: str | None,
                    rules: list[dict], block_type: str | None = None, app_path: str | None = None,
                    disabled: bool = False):
        """Replace an item's fields and own rules."""
        with self.conn:
            self.conn.execute("UPDATE blocked_items SET display_name = ?, target = ?, notify = ?, block_type = ?, "
                              "app_path = ?, disabled = ? WHERE id = ?",
                              (display_name, " ".join(targets), notify, block_type, app_path,
                               int(bool(disabled)), item_id))
            self.conn.execute("DELETE FROM block_rules WHERE item_id = ?", (item_id,))
            self._insert_rules("block_rules", "item_id", item_id, rules)

    @_write
    def set_app_path(self, item_id: int, path: str):
        with self.conn:
            self.conn.execute("UPDATE blocked_items SET app_path = ? WHERE id = ?", (path, item_id))

    def item_ids(self) -> set[int]:
        return {r[0] for r in self.conn.execute("SELECT id FROM blocked_items")}

    @_write
    def remove_item(self, item_id: int):
        with self.conn:
            self.conn.execute("DELETE FROM blocked_items WHERE id = ?", (item_id,))

    def items_version(self) -> int | None:
        """None when it can't be told (the counter table missing from a damaged or hand-edited database): then
        list_items loads the items every time instead of failing - enforcement must never stop over a cache."""
        try:
            row = self.conn.execute("SELECT n FROM change_counter WHERE name = 'items'").fetchone()
        except sqlite3.OperationalError:
            return None
        return row[0] if row else 0

    def item_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM blocked_items").fetchone()[0]

    def list_items(self) -> list[dict]:
        """All items, each with a 'rules' list of its own rule dicts. Loaded again only when change_counter says
        some connection changed the items or rules; each call gets its own copies (callers may change them)."""
        version = self.items_version()
        cached = self._items
        if cached is None or version is None or cached[0] != version or self.conn.in_transaction:
            items = [dict(r) for r in self.conn.execute(
                "SELECT * FROM blocked_items ORDER BY display_name COLLATE NOCASE")]
            rules: dict[int, list[dict]] = {}
            for r in self.conn.execute("SELECT * FROM block_rules ORDER BY id"):
                rules.setdefault(r["item_id"], []).append(dict(r))
            for item in items:
                item["rules"] = rules.get(item["id"], [])
            if self.conn.in_transaction:   # (uncommitted: don't remember it)
                return items
            cached = self._items = (version, items)
        return [dict(item, rules=[dict(r) for r in item["rules"]]) for item in cached[1]]

    # ---------- groups ----------

    def list_groups(self) -> list[dict]:
        """All groups: {id, name, rules: [...], members: {item_id: {rule_type: extra rule on top of the group's}},
        app_block / site_block (how its members are blocked, None = as each member is set), member_blocks
        ({item_id: what that member adds on top of the group's way}) - block_method; icon / color: what was picked
        (None = automatic) - group_look."""
        groups = {r["id"]: {**dict(r), "rules": [], "members": {}} for r in self.conn.execute(
            "SELECT * FROM block_groups ORDER BY name COLLATE NOCASE")}
        for r in self.conn.execute("SELECT * FROM group_rules ORDER BY id"):
            groups[r["group_id"]]["rules"].append(dict(r))
        for r in self.conn.execute("SELECT * FROM group_members"):
            groups[r["group_id"]]["members"][r["item_id"]] = json.loads(r["overrides"])
        for g in groups.values():
            try:
                ways = json.loads(g.get("member_blocks") or "{}")
            except ValueError:
                ways = {}
            g["member_blocks"] = {int(i): w for i, w in ways.items() if w and int(i) in g["members"]}
        return list(groups.values())

    @staticmethod
    def _ways(ways: dict) -> tuple:
        """(app_block, site_block, member_blocks JSON) to store from {app_block, site_block, member_blocks}."""
        members = {str(i): w for i, w in (ways.get("member_blocks") or {}).items() if w}
        return ways.get("app_block") or None, ways.get("site_block") or None, json.dumps(members) if members else None

    @_write
    def add_group(self, name: str, rules: list[dict], members: dict[int, dict] | None = None,
                  ways: dict | None = None, look: dict | None = None) -> int:
        """ways: {app_block, site_block, member_blocks} - how members are blocked (None: as each member is set).
        look: {icon, color} - the picked ones (None / missing: automatic)."""
        look = look or {}
        with self.conn:
            cur = self.conn.execute("INSERT INTO block_groups (name, app_block, site_block, member_blocks, icon, color) "
                                    "VALUES (?, ?, ?, ?, ?, ?)",
                                    (name, *self._ways(ways or {}), look.get("icon") or None, look.get("color") or None))
            self._write_group(cur.lastrowid, rules, members or {})
        return cur.lastrowid

    @_write
    def update_group(self, group_id: int, name: str, rules: list[dict], members: dict[int, dict],
                     disabled: bool = False, ways: dict | None = None, look: dict | None = None):
        """ways, look: as for add_group; None keeps what the group has (a caller that only renames it changes nothing
        else)."""
        with self.conn:
            self.conn.execute("UPDATE block_groups SET name = ?, disabled = ? WHERE id = ?",
                              (name, int(bool(disabled)), group_id))
            if ways is not None:
                self.conn.execute("UPDATE block_groups SET app_block = ?, site_block = ?, member_blocks = ? "
                                  "WHERE id = ?", (*self._ways(ways), group_id))
            if look is not None:
                self.conn.execute("UPDATE block_groups SET icon = ?, color = ? WHERE id = ?",
                                  (look.get("icon") or None, look.get("color") or None, group_id))
            self.conn.execute("DELETE FROM group_rules WHERE group_id = ?", (group_id,))
            self.conn.execute("DELETE FROM group_members WHERE group_id = ?", (group_id,))
            self._write_group(group_id, rules, members)

    def _write_group(self, group_id: int, rules: list[dict], members: dict[int, dict]):
        self._insert_rules("group_rules", "group_id", group_id, rules)
        for item_id, overrides in members.items():
            self.conn.execute("INSERT INTO group_members (group_id, item_id, overrides) VALUES (?, ?, ?)",
                              (group_id, item_id, json.dumps(overrides or {})))

    @_write
    def remove_group(self, group_id: int):
        with self.conn:
            self.conn.execute("DELETE FROM block_groups WHERE id = ?", (group_id,))

    def group_ids(self) -> set[int]:
        return {r[0] for r in self.conn.execute("SELECT id FROM block_groups")}

    # ---------- evaluation ----------

    def blocks(self, now: datetime | None = None, usage: Usage | None = None, items: list[dict] | None = None,
               groups: list[dict] | None = None) -> list[dict]:
        """Every item (site or app) blocked at `now`: {item, reason, until, rule} - by its own rules, its groups,
        or the mode that's on (made-up items with id None for things a mode blocks that aren't on the list).
        usage / items / groups: what the caller already loaded for this same tick (one usage_lookup per tick)."""
        now = now or datetime.now()
        usage = usage if usage is not None else self.usage_lookup(now)
        if (paused := getattr(usage, "paused", None)) and now < paused:
            return []   # "Pause my blocks": nothing of yours blocks - items, groups, categories, modes (the
            #             protection lists, blocked words and SafeSearch are not in here: they keep working)
        if (unlocked := getattr(usage, "all_unlocked", None)) and now < unlocked:
            return []
        groups = groups if groups is not None else self.list_groups()
        items = [i for i in (items if items is not None else self.list_items())
                 if not i["disabled"]]   # disabled = paused, nothing applies
        out = []
        for item in items:
            rules = effective_rules(item, groups)
            block = item_block(rules, now, usage)
            if block:
                # how it is blocked: a group's block goes the group's way (+ the member's own), 0.84.11
                way = blocking_way(item, groups, [r for r in rules if rule_block(r, now, usage)])
                if way != item.get("block_type"):
                    item = {**item, "block_type": way}
                out.append({"item": item, "reason": block[0], "until": block[1], "rule": block[2]})
        # a blocked category stands for everything in it: put the real sites and apps in the list, keeping the
        # category's own reason. Anything already blocked in its own right keeps that block.
        cats = [b for b in out if b["item"]["item_type"] == "category"]
        if cats:
            categories = self.categories()
            done = {(b["item"]["item_type"], b["item"]["target"].lower()) for b in out}
            for b in cats:
                # the apps it covers are closed / minimised / cut off the internet the way the category says
                for member in modes.category_members({b["item"]["target"]}, items, categories,
                                                     block_type=b["item"].get("block_type")):
                    key = (member["item_type"], member["target"].lower())
                    # an emergency unlock on one of its sites/apps frees that one (as it does from a mode) -
                    # but not from a permanently-blocked category, which the emergency unlock never touches
                    unlocked = usage.unlocks.get(f"item:{member['id']}")
                    if member["id"] is not None and b["reason"] != "permanent" and unlocked and now < unlocked:
                        continue
                    if key not in done:
                        done.add(key)
                        out.append({**b, "item": member, "category": b["item"]["target"]})
        state = modes.active(self, now)
        if modes.blocking(state):
            until = state["phase"][1] if state["phase"] else state["until"]
            rule = {"rule_type": "mode", "group": None, "mode": state["mode"]["name"]}
            by_mode = []
            for item in modes.targets(state["mode"], items, groups, self.categories()):
                unlocked = usage.unlocks.get(f"item:{item['id']}")
                if item["id"] is not None and unlocked and now < unlocked:
                    continue
                by_mode.append(item)
            # an app its own rules only grey ("Grey it") is closed by a mode that blocks it: the mode's block replaces
            # the grey one (any other way already in force is kept, as always)
            closed = {i["id"] for i in by_mode if i["id"] is not None}
            out = [b for b in out if not (b["item"]["id"] in closed and b["item"]["item_type"] == "app"
                                          and greys(b["item"].get("block_type")))]
            done = {b["item"]["id"] for b in out}
            for item in by_mode:
                if item["id"] is not None and item["id"] in done:
                    continue
                out.append({"item": item, "reason": "mode", "until": until, "rule": rule})
        return out

    def active_blocks(self, now: datetime | None = None) -> dict[str, dict]:
        """hostname -> {item, reason, until, rule} for every site that is blocked at `now`."""
        out = {}
        for b in self.blocks(now):
            if b["item"]["item_type"] == "site":
                for h in b["item"]["target"].split():
                    out.setdefault(h, b)
        return out

    def blocked_hostnames(self, now: datetime | None = None) -> list[str]:
        """Hostnames of all sites that are blocked at `now`."""
        return sorted(self.active_blocks(now))

    @_write
    def delete_expired_temporary(self, now: datetime | None = None) -> int:
        """Remove expired temporary rules, and items left with no rules and no groups. Returns items removed."""
        now = now or datetime.now()
        cutoff = now.strftime(TIME_FMT)
        with self.conn:
            self.conn.execute("DELETE FROM block_rules WHERE rule_type = 'temporary' AND temp_until <= ?", (cutoff,))
            self.conn.execute("DELETE FROM group_rules WHERE rule_type = 'temporary' AND temp_until <= ?", (cutoff,))
            cur = self.conn.execute(
                "DELETE FROM blocked_items WHERE id NOT IN (SELECT item_id FROM block_rules) "
                "AND id NOT IN (SELECT item_id FROM group_members)")
        return cur.rowcount

    # ---------- usage + history ----------

    @staticmethod
    def _quota_stamp(at: datetime) -> str:
        return at.isoformat(" ", timespec="microseconds")

    @_write
    def change_pause(self, now: datetime, value: str, *, expected_revision=None):
        """Close the previous interval and publish its replacement together."""
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            revision = self.get_setting(pause.REVISION_KEY, "0")
            if expected_revision is not None and revision != expected_revision:
                return False
            old = self.get_setting(pause.KEY) or ""
            previous = pause._load(old)
            current = pause._load(value)
            stamp = self._quota_stamp(now)
            if previous:
                start = self._quota_stamp(previous["started"])
                self.conn.execute("UPDATE quota_pauses SET until = min(until, ?) WHERE started = ?", (stamp, start))
            if current:
                self.conn.execute("INSERT OR REPLACE INTO quota_pauses VALUES (?, ?)",
                                  (stamp, self._quota_stamp(current["until"])))
            self.conn.execute("DELETE FROM quota_pauses WHERE until <= started OR until < ?",
                              (self._quota_stamp(now - timedelta(days=2)),))
            self.conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (pause.KEY, value))
            self.conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, '0')", (pause.REVISION_KEY,))
            self.conn.execute("UPDATE settings SET value = CAST(value AS INTEGER) + 1 WHERE key = ?",
                              (pause.REVISION_KEY,))
        if old != value and not applog.is_quiet():
            display = json.dumps({**current, "started": current["started"].strftime(TIME_FMT),
                                  "until": current["until"].strftime(TIME_FMT)}) if current else ""
            applog_changes.setting_changed(self, pause.KEY, old, display)
        return True

    def quota_pauses(self, start: datetime, end: datetime):
        rows = self.conn.execute("SELECT started, until FROM quota_pauses WHERE until > ? AND started <= ?",
                                 (self._quota_stamp(start), self._quota_stamp(end)))
        for row in rows:
            parsed = pause._load(json.dumps(dict(row)))
            if parsed:
                yield parsed["started"], parsed["until"]

    def quota_writer_mark(self, writer: str) -> float:
        row = self.conn.execute("SELECT counted_through FROM quota_writer_marks WHERE writer = ?",
                                (writer,)).fetchone()
        return row[0] if row else 0.0

    @_write
    def commit_quota(self, mark_key, now, spans, openings, activity=(), switches=(), *, service_mark=None):
        """Commit sampled quota and the handoff mark. A stale service computation is retried next pass."""
        from quota_accounting import log_accounting, mark_value, payable
        stamp = self._quota_stamp
        now_mark = f"{now.timestamp():.6f}"
        service = service_mark is not None
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            current = self.get_setting(mark_key) or ""
            if service and current != service_mark:
                return False
            previous = mark_value(current)
            service_spans = {}
            if spans and not service:
                since = stamp(min(start for _, start, _ in spans))
                for owner, bucket, start, end in self.conn.execute(
                        "SELECT owner, bucket, started, until FROM quota_service_spans WHERE until > ?", (since,)):
                    service_spans.setdefault((owner, bucket), []).append(
                        (datetime.fromisoformat(start), datetime.fromisoformat(end)))
            amounts = {}
            for target, start, end in spans:
                pieces = payable(start, end, service_spans.get(target, ()))
                for lo, hi in pieces:
                    micros = (hi - lo) // timedelta(microseconds=1)
                    amounts[target] = amounts.get(target, 0) + micros
            if service:
                # Compact continuous service coverage and retain anything a stalled tray might still be retrying.
                for target, start, end in spans:
                    extension = self.conn.execute(
                        "UPDATE quota_service_spans SET until = ? WHERE owner = ? AND bucket = ? AND until = ?",
                        (stamp(end), *target, stamp(start)))
                    if not extension.rowcount:
                        self.conn.execute("INSERT INTO quota_service_spans VALUES (?, ?, ?, ?)",
                                          (*target, stamp(start), stamp(end)))
            if not service or not self.quota_writer_mark("tray"):
                self.conn.execute("DELETE FROM quota_service_spans WHERE until < ?",
                                  (stamp(now - timedelta(minutes=2)),))
            usage = list(openings)
            carry_micros = 0
            for (owner, bucket), micros in amounts.items():
                row = self.conn.execute("SELECT micros FROM quota_carry WHERE owner = ? AND bucket = ?",
                                        (owner, bucket)).fetchone()
                whole, rest = divmod(micros + (row[0] if row else 0), 1_000_000)
                carry_micros += rest
                if rest:
                    self.conn.execute("INSERT OR REPLACE INTO quota_carry VALUES (?, ?, ?, ?)",
                                      (owner, bucket, rest, now.date().isoformat()))
                elif row:
                    self.conn.execute("DELETE FROM quota_carry WHERE owner = ? AND bucket = ?", (owner, bucket))
                if whole:
                    usage.append((owner, bucket, now.date(), whole))
            if 0 < previous < now.timestamp() and datetime.fromtimestamp(previous).date() < now.date():
                cutoff = (now.date() - timedelta(days=45)).isoformat()
                self.conn.execute("DELETE FROM quota_carry WHERE day < ? "
                                  "AND (bucket NOT LIKE 'win:%' OR substr(bucket, -16) < ?)", (cutoff, cutoff))
            settings = {mark_key: now_mark} if now.timestamp() >= previous else {}
            writer = "service" if service else "tray"
            self.conn.execute("INSERT INTO quota_writer_marks VALUES (?, ?) "
                              "ON CONFLICT(writer) DO UPDATE SET counted_through = max(counted_through, excluded.counted_through)",
                              (writer, now.timestamp()))
            self.add_tracked(usage, activity, switches, settings)
        if service_spans:
            log_accounting("tray", "handoff", next(iter(service_spans)), spans[0][1], now,
                           "paid_microseconds=%d carry_microseconds=%d openings=%d commit=ok",
                           sum(amounts.values()), carry_micros, len(openings))
        return True

    @_write
    def add_usage(self, targets, seconds: int, day: date):
        """Add seconds to every (owner, bucket) in targets."""
        with self.conn:
            for owner, bucket in targets:
                self.conn.execute(
                    "INSERT INTO usage (owner, bucket, seconds, day) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(owner, bucket) DO UPDATE SET seconds = seconds + excluded.seconds, "
                    "day = max(day, excluded.day)",
                    (owner, bucket, seconds, day.isoformat()))

    @_write
    def add_tracked(self, usage=(), activity=(), switches=(), settings: dict | None = None):
        """The usage tracker's batch (monitor/usage.py, 0.84.2) in ONE transaction - one commit every couple of
        seconds instead of three or more on every tick: usage (owner, bucket, day, seconds), screen time
        (minute, exe, site, seconds, active seconds), switches (timestamp, exe, site) and settings (its
        counted-until mark, written with the time it covers so the two can never disagree)."""
        with contextlib.nullcontext() if self.conn.in_transaction else self.conn:
            self._insert_tracked(usage, activity, switches, settings)

    def _insert_tracked(self, usage, activity, switches, settings):
        # usage_lookup loads recent rows by the latest date each row was written on.
        self.conn.executemany(
            "INSERT INTO usage (owner, bucket, seconds, day) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(owner, bucket) DO UPDATE SET seconds = seconds + excluded.seconds, day = max(day, excluded.day)",
            [(owner, bucket, seconds, day.isoformat() if isinstance(day, date) else day)
             for owner, bucket, day, seconds in usage])
        self.conn.executemany(
            "INSERT INTO activity (minute, exe, site, seconds, active_seconds) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(minute, exe, site) DO UPDATE SET seconds = seconds + excluded.seconds, "
            "active_seconds = active_seconds + excluded.active_seconds", list(activity))
        self.conn.executemany("INSERT INTO switch_events (timestamp, exe, site) VALUES (?, ?, ?)",
                              [(ts.strftime(TIME_FMT), exe, site) for ts, exe, site in switches])
        for key, value in (settings or {}).items():
            self.conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                              "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    def usage_of(self, targets) -> dict[tuple[str, str], int]:
        """Seconds (or openings) used in each (owner, bucket) - 0 where nothing is written yet. A primary-key
        lookup each: the tracker asks for the few limits in use, not the whole usage table (usage_lookup)."""
        out = {}
        for owner, bucket in targets:
            row = self.conn.execute("SELECT seconds FROM usage WHERE owner = ? AND bucket = ?",
                                    (owner, bucket)).fetchone()
            out[(owner, bucket)] = row[0] if row else 0
        return out

    def usage_lookup(self, now: datetime) -> Usage:
        """usage(owner, bucket) -> seconds, over recently written rows; with the limit clock, the active emergency
        unlocks and a running "Pause my blocks" (pause.py)."""
        since = (now.date() - timedelta(days=USAGE_DAYS_LOADED)).isoformat()
        data = {(r["owner"], r["bucket"]): r["seconds"] for r in self.conn.execute(
            "SELECT owner, bucket, seconds FROM usage WHERE day >= ?", (since,))}
        # A full-week continuous block has a permanent window bucket: its allowance must not refill on day 41.
        # The partial index keeps this independent of the size of the screen-time history.
        data.update({(r["owner"], r["bucket"]): r["seconds"] for r in self.conn.execute(
            "SELECT owner, bucket, seconds FROM usage WHERE bucket LIKE 'win:%' AND substr(bucket, -16) >= ?",
            (now.strftime("%Y-%m-%dT%H:%M"),))})
        unlocks, all_unlocked = self.unlock_state(now)
        return Usage(data, self.limit_clock(), {f"item:{i}": u for i, u in unlocks.items()},
                     pause.until(self, now), all_unlocked)

    def limit_clock(self) -> LimitClock:
        return self.parsed(RESET_KEY, LimitClock)   # (a LimitClock never changes once made)

    # ---------- emergency unlocks ----------

    @_write
    def add_unlock(self, item_ids: list[int], names: list[str], start: datetime, until: datetime,
                   alerts: bool = False, tier: str | None = None, *, all_blocks: bool = False):
        with self.conn:
            self.conn.execute("INSERT INTO emergency_unlocks (started, until, item_ids, names, alerts, tier, all_blocks) "
                              "VALUES (?, ?, ?, ?, ?, ?, ?)",
                              (self._quota_stamp(start), self._quota_stamp(until), json.dumps(item_ids),
                               json.dumps(names), int(bool(alerts)), tier, int(all_blocks)))

    def unlocks_since(self, since: datetime) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM emergency_unlocks WHERE until > ? ORDER BY started",
                                 (since.strftime(TIME_FMT),))
        out = []
        for r in rows:
            try:
                started, until = (datetime.fromisoformat(r[k]) for k in ("started", "until"))
                item_ids, names = json.loads(r["item_ids"]), json.loads(r["names"])
                if (started.tzinfo is None and until.tzinfo is None and until > since
                        and isinstance(item_ids, list) and all(type(i) is int for i in item_ids)
                        and isinstance(names, list)):
                    out.append({"started": started, "until": until, "item_ids": item_ids, "names": names,
                                "alerts": bool(r["alerts"]), "tier": r["tier"], "all_blocks": bool(r["all_blocks"])})
            except (TypeError, ValueError):
                continue
        return out

    def active_unlocks(self, now: datetime) -> dict[int, datetime]:
        """item id -> until, for existing per-item emergency unlocks."""
        return self.unlock_state(now)[0]

    def unlock_state(self, now: datetime) -> tuple[dict[int, datetime], datetime | None]:
        """Ends of the active per-item unlocks and of the active global unlock."""
        out = {}
        all_unlocked = None
        for u in self.unlocks_since(now):
            if u["started"] > now:
                continue
            if u["all_blocks"]:
                all_unlocked = max(all_unlocked or u["until"], u["until"])
            for i in u["item_ids"]:
                out[i] = max(out.get(i, u["until"]), u["until"])
        return out, all_unlocked

    @_write
    def add_history(self, hostname: str, display_name: str):
        with self.conn:
            self.conn.execute(
                "INSERT INTO site_history (hostname, display_name, last_used) VALUES (?, ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(hostname) DO UPDATE SET display_name = excluded.display_name, last_used = CURRENT_TIMESTAMP",
                (hostname, display_name))

    def history(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM site_history ORDER BY last_used DESC")]

    @_write
    def clear_history(self):
        with self.conn:
            self.conn.execute("DELETE FROM site_history")

    # ---------- screen time ----------

    @_write
    def add_activity(self, minute: str, exe: str, site: str, seconds: int, active_seconds: int):
        with self.conn:
            self.conn.execute(
                "INSERT INTO activity (minute, exe, site, seconds, active_seconds) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(minute, exe, site) DO UPDATE SET seconds = seconds + excluded.seconds, "
                "active_seconds = active_seconds + excluded.active_seconds",
                (minute, exe, site, seconds, active_seconds))

    @_write
    def add_switch(self, timestamp: datetime, exe: str, site: str):
        with self.conn:
            self.conn.execute("INSERT INTO switch_events (timestamp, exe, site) VALUES (?, ?, ?)",
                              (timestamp.strftime(TIME_FMT), exe, site))

    def categories(self) -> dict[tuple[str, str], str]:
        return {(r[0], r[1]): r[2] for r in self.conn.execute("SELECT kind, name, category FROM categories")}

    @_write
    def set_category(self, kind: str, name: str, category: str):
        with self.conn:
            self.conn.execute("INSERT INTO categories (kind, name, category) VALUES (?, ?, ?) "
                              "ON CONFLICT(kind, name) DO UPDATE SET category = excluded.category",
                              (kind, name, category))

    # ---------- network log ----------

    @_write
    def add_network(self, rows: list[dict]):
        """rows: {minute, exe, ip, port, domain, count, windows, local}; counts add up, a known domain is kept."""
        with self.conn:
            self.conn.executemany(
                "INSERT INTO network_log (minute, exe, ip, port, domain, count, windows, local) "
                "VALUES (:minute, :exe, :ip, :port, :domain, :count, :windows, :local) "
                "ON CONFLICT(minute, exe, ip, port) DO UPDATE SET count = count + excluded.count, "
                "domain = CASE WHEN excluded.domain != '' THEN excluded.domain ELSE domain END", rows)

    def network_since(self, minute: str) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM network_log WHERE minute >= ? ORDER BY minute DESC, count DESC", (minute,))]

    @_write
    def prune_network(self, before_minute: str):
        with self.conn:
            self.conn.execute("DELETE FROM network_log WHERE minute < ?", (before_minute,))

    def record_notification(self, timestamp: float, message: str):
        with self.conn:
            self.conn.execute("INSERT INTO notification_history (timestamp, message) VALUES (?, ?)",
                              (timestamp, message))
            self.conn.execute(
                "DELETE FROM notification_history WHERE id <= "
                "(SELECT id FROM notification_history ORDER BY id DESC LIMIT 1 OFFSET ?)",
                (NOTIFICATION_HISTORY_LIMIT,))

    def notification_history(self) -> list[dict]:
        return [dict(row) for row in self.conn.execute(
            "SELECT timestamp, message FROM notification_history ORDER BY id DESC LIMIT ?",
            (NOTIFICATION_HISTORY_LIMIT,))]

    def block_events_since(self, since: datetime) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            # (+id: sort the few recent rows found through the timestamp index, rather than walk the whole table
            # newest-first by id - which is what SQLite picks otherwise)
            "SELECT * FROM block_events WHERE timestamp >= ? ORDER BY +id DESC", (since.strftime(TIME_FMT),))]

    # ---------- block events ----------

    @_write
    def add_block_event(self, hostname: str, item_id: int, display_name: str, reason: str,
                        until: datetime | None, now: datetime | None = None):
        now = now or datetime.now()
        with self.conn:
            self.conn.execute(
                "INSERT INTO block_events (timestamp, hostname, item_id, display_name, reason, until) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (now.strftime(TIME_FMT), hostname, item_id, display_name, reason,
                 until.strftime(TIME_FMT) if until else None),
            )

    def block_events_after(self, last_id: int) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM block_events WHERE id > ? ORDER BY id", (last_id,))]

    def last_block_event_id(self) -> int:
        return self.conn.execute("SELECT COALESCE(MAX(id), 0) FROM block_events").fetchone()[0]

    @_write
    def write(self, sql: str, args=()) -> int:
        """One write statement in its own transaction (retried on the window's connection, like the methods above).
        Returns the rows changed."""
        with self.conn:
            return self.conn.execute(sql, args).rowcount

    # ---------- settings ----------
    # Read straight from the database (a primary-key SELECT costs no more than checking whether a cache is stale -
    # measured), with what the window has waiting for the lock laid over it; parsed() caches the *parsed* value per
    # distinct text, which is where the time went.

    def all_settings(self) -> dict[str, str]:
        with self._pending_lock:   # (snapshot first: the writer may commit and clear them during the SELECT)
            pending = {k: v for k, (v, _base) in self._pending.items()}
        out = {r[0]: r[1] for r in self.conn.execute("SELECT key, value FROM settings")}
        out.update(pending)
        return out

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        pending = self._pending.get(key)
        if pending is not None:
            return pending[0]
        row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    def parsed(self, key: str, parse, default: str | None = None):
        """parse(setting text) - worked out once per distinct text, not on every call (protection lists, the clock
        offset, the limit clock). The result is shared: callers must not change it."""
        raw = self.get_setting(key, default)
        hit = self._parsed.get((key, parse))
        if hit is not None and hit[0] == raw:
            return hit[1]
        value = parse(raw)
        self._parsed[(key, parse)] = (raw, value)
        return value

    def set_setting(self, key: str, value: str):
        """Save a setting. A setting that is a choice of yours (applog_changes.watched) also leaves a line in the App log
        saying what changed, in words - this is the one place every such change passes, whichever page or process made it."""
        if key in VERSIONED_SETTINGS:
            self.set_versioned_setting(key, value)
            return
        watch = applog_changes.watched(key) and not applog.is_quiet()
        old = self.get_setting(key) if watch else None
        self._set_setting(key, value)
        if watch and old != value:
            applog_changes.setting_changed(self, key, old, value)

    def setting_revision(self, key: str) -> str:
        return self.get_setting(f"{key}.revision", "0")

    @_write
    def set_versioned_setting(self, key: str, value: str, *, expected_revision=None) -> bool:
        """Store an approval-sensitive setting and its revision together, optionally rejecting a stale edit."""
        if key not in VERSIONED_SETTINGS:
            raise ValueError("This setting has no revision.")
        with self.conn:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            if expected_revision is not None and self.setting_revision(key) != expected_revision:
                return False
            old = self.get_setting(key)
            if old == value:
                return True
            self.conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))
            self.conn.execute("INSERT INTO settings (key, value) VALUES (?, '1') "
                              "ON CONFLICT(key) DO UPDATE SET value = CAST(value AS INTEGER) + 1", (f"{key}.revision",))
        if applog_changes.watched(key) and not applog.is_quiet():
            applog_changes.setting_changed(self, key, old, value)
        return True

    @_write
    def add_app_event(self, source: str, kind: str, text: str):
        """One line for the App log (applog.record)."""
        with self.conn:
            applog.insert(self.conn, applog.now_text(), source, kind, text)

    def _set_setting(self, key: str, value: str):
        """On the window's connection only display settings (DEFERRABLE) may wait in memory for a lock; everything
        else - Anti-Bypass, modes, protection lists, limits, reminders ... - is written now, retried for up to
        WRITE_RETRY_SEC like any other structural write, so it can neither be lost nor land late on top of a newer
        value written elsewhere."""
        if self.ui and deferrable(key):
            with self._pending_lock:
                if self._pending or self._flushing:   # keep the order: queue behind what is already waiting
                    self._defer(key, value)
                    return
            try:
                self._store_setting(self.conn, key, value)
            except sqlite3.OperationalError as e:
                if not _locked(e) or self.conn.in_transaction:
                    raise
                with self._pending_lock:
                    self._defer(key, value)
        else:
            self._set_now(key, value)

    @_write
    def _set_now(self, key: str, value: str):
        self._store_setting(self.conn, key, value)

    @staticmethod
    def _store_setting(conn, key: str, value: str):
        with conn:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def _defer(self, key: str, value: str):
        """(holding _pending_lock) Remember the value - and what the database held when it was set, so that a newer
        value written meanwhile by another connection is not overwritten - and make sure the writer is on its way."""
        old = self._pending.get(key)
        if old is not None:
            base = old[1]
        else:
            row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()   # (WAL: reads
            base = row[0] if row else None                                                          # never wait)
        self._pending[key] = (value, base)
        if not self._flushing:
            self._flushing = True
            threading.Thread(target=self._flush_pending, name="lockdown-settings-writer", daemon=True).start()

    @staticmethod
    def _write_batch(conn, batch: dict) -> list[str]:
        """Write the waiting values in one IMMEDIATE transaction - each only if the database still holds what it
        held when the value was set (compare-and-set). Returns the keys skipped because someone wrote them since."""
        skipped = []
        conn.execute("BEGIN IMMEDIATE")
        try:
            for key, (value, base) in batch.items():
                row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
                now = row[0] if row else None
                if now != base and now != value:
                    skipped.append(key)
                    continue
                conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                             "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        return skipped

    def _flush_pending(self):
        """Writer thread: wait for the lock on a connection of its own and write what is pending; whatever arrives
        meanwhile goes in the next round. Any database error is retried (logged once) - a waiting value is only
        dropped by a newer one."""
        conn, logged = None, False
        try:
            import config_seal       # (a setting written later is sealed like any other: config_seal.py)
            conn = sqlite3.connect(self.path, timeout=BUSY_SEC, isolation_level=None,
                                   factory=config_seal.SealedConnection)
            while True:
                with self._pending_lock:
                    batch = dict(self._pending)
                    if not batch:
                        self._flushing = False
                        self._flushed.notify_all()
                        return
                try:
                    skipped = self._write_batch(conn, batch)
                except sqlite3.OperationalError as e:
                    if not _locked(e) and not logged:
                        log.exception("Writing settings in the background failed - retrying")
                        logged = True
                    time.sleep(0.2 if _locked(e) else 1.0)
                    continue
                if skipped:
                    log.warning("Settings %s were changed elsewhere while waiting for the lock - kept the newer "
                                "value", ", ".join(skipped))
                with self._pending_lock:
                    for k, v in batch.items():
                        if self._pending.get(k) is v:
                            del self._pending[k]
        except Exception:
            log.exception("Writing settings in the background failed")
            with self._pending_lock:
                self._flushing = False
                self._flushed.notify_all()
        finally:
            if conn is not None:
                conn.close()

    def flush(self, timeout: float = 30) -> bool:
        """Wait until settings written while the database was locked are on disk (before exit / restart). If the
        writer thread is gone with values still waiting, one last synchronous attempt. True if nothing is left."""
        end = time.monotonic() + timeout
        with self._pending_lock:
            while self._flushing:
                left = end - time.monotonic()
                if left <= 0:
                    return False
                self._flushed.wait(left)
            batch = dict(self._pending)
        if batch:
            try:
                self._write_batch(self.conn, batch)
            except sqlite3.Error:
                log.exception("Writing waiting settings failed")
                return False
            with self._pending_lock:
                for k, v in batch.items():
                    if self._pending.get(k) is v:
                        del self._pending[k]
        return not self._pending
