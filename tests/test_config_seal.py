"""Tests for src/config_seal.py: the service seals the settings and blocks of config.db, and a change from outside
Lockdown is found, logged and undone.
Reason: the tray app can only read config.db. A change by another program (elevated, or while the service is stopped)
must not loosen the blocking, and Lockdown's own writes must not count as such a change.
Defines: test functions only."""
import json
import logging
import sqlite3

import pytest

import applog
import config_seal
from blocker import data_acl, list_seals
from db import Database

LOG = logging.getLogger("test-config-seal")
PERMANENT = {"rule_type": "permanent"}


@pytest.fixture(autouse=True)
def no_seal_left(monkeypatch):
    monkeypatch.setattr(data_acl, "_owner", lambda path: "S-1-5-32-544")   # (the service's folders: Administrators)
    yield
    config_seal.stop()


def started(folder):
    """The service starting in `folder`: the seal (without its watch thread), then the service's own Database."""
    config_seal.start(folder, folder / "config.db", LOG, watch=False)
    return Database(folder / "config.db", service=True)


def outside(folder):
    """A program that is not Lockdown, with write access to config.db."""
    return sqlite3.connect(folder / "config.db")


def tampered(db):
    return [row["text"] for row in applog.query(db.conn) if row["kind"] == "config_tampered"]


def names(db):
    return sorted(item["display_name"] for item in db.list_items())


def saved(folder):
    return config_seal._saved(folder / "seal")


# ---------------------------------------------------------------- the service's own writes

def test_a_database_without_a_copy_is_sealed_without_a_word(tmp_path):
    old = Database(tmp_path / "config.db", service=True)            # (as an older version left it: no seal folder)
    old.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    old.set_setting("ui.theme", "dark")
    old.close()
    db = started(tmp_path)
    assert list_seals.check(tmp_path / "seal", "config") is True
    assert config_seal.check(db) == [] and tampered(db) == []
    assert saved(tmp_path)["settings"]["ui.theme"] == "dark"
    assert len(saved(tmp_path)["tables"]["blocked_items"]["rows"]) == 1
    db.close()


def test_a_new_config_db_gets_its_schema_and_its_seal(tmp_path):
    db = started(tmp_path)
    assert set(saved(tmp_path)["tables"]) == set(config_seal.TABLES) and tampered(db) == []
    db.close()


def test_the_copy_follows_the_services_own_writes(tmp_path):
    db = started(tmp_path)
    item = db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    db.set_setting("ui.theme", "dark")
    assert config_seal.check(db) == []
    db.remove_item(item)
    db.write("DELETE FROM settings WHERE key = ?", ("ui.theme",))
    assert config_seal.check(db) == [] and tampered(db) == []
    assert "ui.theme" not in saved(tmp_path)["settings"] and saved(tmp_path)["tables"]["blocked_items"]["rows"] == []
    db.close()


def test_settings_the_service_rewrites_every_few_seconds_raise_no_alarm(tmp_path):
    db = started(tmp_path)
    copy = (tmp_path / "seal" / "config.txt").read_bytes()
    db.set_setting("service_heartbeat", "1760190137.5")
    db.set_setting("usage.counted_until", "2026-10-11 15:42:00")
    other = outside(tmp_path)
    with other:
        other.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('clock_offset', '3.5')")
        other.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('clock_last_trusted', '1760190137')")
    other.close()
    assert config_seal.check(db) == [] and tampered(db) == []
    assert (tmp_path / "seal" / "config.txt").read_bytes() == copy           # (not even written again)
    db.close()


def test_a_rolled_back_write_raises_no_alarm(tmp_path):
    db = started(tmp_path)
    with pytest.raises(ZeroDivisionError):
        with db.conn:
            db.conn.execute("INSERT INTO settings (key, value) VALUES ('ui.theme', 'dark')")
            1 / 0
    assert config_seal.check(db) == [] and "ui.theme" not in saved(tmp_path)["settings"]
    item = db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    with pytest.raises(sqlite3.IntegrityError):          # (the copy was written before a commit that failed)
        with db.conn:
            db.conn.execute("BEGIN")
            db.conn.execute("PRAGMA defer_foreign_keys = ON")
            db.conn.execute("INSERT INTO block_rules (item_id, rule_type) VALUES (?, 'permanent')", (item + 1000,))
    assert config_seal.check(db) == [] and tampered(db) == []
    assert len(saved(tmp_path)["tables"]["block_rules"]["rows"]) == 1
    db.close()


def test_a_wal_checkpoint_raises_no_alarm(tmp_path):
    db = started(tmp_path)
    for n in range(50):
        db.add_item(f"Site {n}", [f"site{n}.com"], "site", "manual", [PERMANENT])
    assert db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
    other = outside(tmp_path)
    assert other.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
    other.close()
    assert config_seal.check(db) == [] and tampered(db) == []
    assert (tmp_path / "config.db-wal").stat().st_size == 0
    db.close()


def test_a_schema_upgrade_moves_the_copy_along(tmp_path):
    db = started(tmp_path)
    db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    db.conn.execute("BEGIN IMMEDIATE")
    db.conn.execute("ALTER TABLE blocked_items ADD COLUMN extra TEXT")
    db.conn.commit()
    assert config_seal.check(db) == []
    assert saved(tmp_path)["tables"]["blocked_items"]["columns"][-1] == "extra"
    db.close()


def test_no_check_while_a_service_write_is_under_way(tmp_path):
    db = started(tmp_path)
    writer = Database(tmp_path / "config.db", service=True)
    writer.conn.execute("BEGIN IMMEDIATE")
    writer.conn.execute("INSERT INTO settings (key, value) VALUES ('ui.theme', 'dark')")
    assert config_seal.check(db) is None
    writer.conn.commit()
    assert config_seal.check(db) == [] and saved(tmp_path)["settings"]["ui.theme"] == "dark"
    writer.close()
    db.close()


# ---------------------------------------------------------------- changes made outside Lockdown

def test_a_change_made_outside_lockdown_is_put_back_and_shown_under_problems(tmp_path):
    db = started(tmp_path)
    db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    db.set_setting("ui.theme", "dark")
    other = outside(tmp_path)
    with other:
        other.execute("DELETE FROM blocked_items")
        other.execute("UPDATE settings SET value = 'light' WHERE key = 'ui.theme'")
        other.execute("INSERT INTO settings (key, value) VALUES ('ui.extra', '1')")
    other.close()
    assert config_seal.check(db) == ["setting ui.extra", "setting ui.theme", "table blocked_items"]
    assert names(db) == ["Reddit"] and db.get_setting("ui.theme") == "dark" and db.get_setting("ui.extra") is None
    assert tampered(db) == ["config.db was changed outside Lockdown (setting ui.extra, setting ui.theme, table "
                            "blocked_items), and the sealed copy was put back"]
    lines = [row for row in applog.query(db.conn, chip="problems") if row["kind"] == "config_tampered"]
    assert [row["source"] for row in lines] == ["service"]
    assert config_seal.check(db) == []
    db.close()


def test_a_change_made_while_the_service_was_stopped_is_put_back_when_it_starts(tmp_path):
    db = started(tmp_path)
    db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    db.close()
    config_seal.stop()
    other = outside(tmp_path)
    with other:
        other.execute("DELETE FROM block_rules")
        other.execute("DELETE FROM blocked_items")
    other.close()
    db = started(tmp_path)
    assert names(db) == ["Reddit"] and db.conn.execute("SELECT COUNT(*) FROM block_rules").fetchone()[0] == 1
    assert tampered(db) == ["config.db was changed while the service was stopped (table blocked_items, table "
                            "block_rules), and the sealed copy was put back"]
    db.close()


def test_an_edited_copy_is_shown_and_config_db_is_sealed_as_it_is(tmp_path):
    db = started(tmp_path)
    db.set_setting("ui.theme", "dark")
    db.close()
    config_seal.stop()
    copy = tmp_path / "seal" / "config.txt"
    copy.write_text(copy.read_text(encoding="utf-8").replace('"dark"', '"light"'), encoding="utf-8")
    db = started(tmp_path)
    assert db.get_setting("ui.theme") == "dark" and list_seals.check(tmp_path / "seal", "config") is True
    assert tampered(db) == ["The sealed copy of config.db was changed outside Lockdown, and the current config.db was "
                            "sealed"]
    db.close()


def test_an_emptied_config_db_gets_its_schema_and_the_sealed_copy_back(tmp_path):
    db = started(tmp_path)
    db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    db.set_setting("ui.theme", "dark")
    db.close()
    config_seal.stop()
    for name in ("config.db-wal", "config.db-shm"):
        (tmp_path / name).unlink(missing_ok=True)
    (tmp_path / "config.db").write_bytes(b"")
    db = started(tmp_path)
    assert names(db) == ["Reddit"] and db.get_setting("ui.theme") == "dark"
    assert len(tampered(db)) == 1 and "while the service was stopped" in tampered(db)[0]
    db.close()


def test_config_db_left_by_another_lockdown_version_is_sealed_as_it_is(tmp_path):
    db = started(tmp_path)
    db.set_setting(applog.VERSION_KEY, "9.9.9")
    db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    db.close()
    config_seal.stop()
    older = Database(tmp_path / "config.db", service=True)       # (an older Lockdown without the seal ran since)
    older.set_setting(applog.VERSION_KEY, "0.101.0")
    older.remove_item(older.list_items()[0]["id"])
    older.close()
    db = started(tmp_path)
    assert names(db) == [] and tampered(db) == []
    assert saved(tmp_path)["settings"][applog.VERSION_KEY] == "0.101.0"
    db.close()


def test_a_write_another_lockdown_process_sealed_is_taken_as_it_is(tmp_path):
    db = started(tmp_path)
    folder, other = tmp_path / "seal", outside(tmp_path)

    def by_another_lockdown_process(sql):      # (an uninstall step: its own process seals what it writes)
        with other:
            other.execute(sql)
        text = json.dumps({"v": 1, "content": config_seal.content(other)})
        (folder / "config.txt").write_text(text, encoding="utf-8")
        list_seals.record(folder, "config")
    by_another_lockdown_process("INSERT INTO settings (key, value) VALUES ('ui.theme', 'dark')")
    assert config_seal.check(db) == [] and tampered(db) == []
    with other:
        other.execute("DELETE FROM settings WHERE key = 'ui.theme'")
    assert config_seal.check(db) == ["setting ui.theme"] and db.get_setting("ui.theme") == "dark"
    by_another_lockdown_process("INSERT INTO settings (key, value) VALUES ('ui.size', '110')")
    with other:
        other.execute("UPDATE settings SET value = '90' WHERE key = 'ui.size'")
    assert config_seal.check(db) == ["setting ui.size"]           # (put back from the newer copy)
    assert db.get_setting("ui.size") == "110" and len(tampered(db)) == 2
    other.close()
    db.close()


@pytest.mark.usefixtures("windows_folders")
def test_a_copy_in_a_seal_folder_someone_else_owns_is_never_read_or_written(tmp_path, monkeypatch):
    db = started(tmp_path)
    db.add_item("Reddit", ["reddit.com"], "site", "manual", [PERMANENT])
    db.close()
    config_seal.stop()
    folder, other = tmp_path / "seal", outside(tmp_path)
    with other:                                    # (a copy without Reddit, sealed by whoever owns the folder)
        other.execute("DELETE FROM block_rules")
        other.execute("DELETE FROM blocked_items")
        planted = json.dumps({"v": 1, "content": config_seal.content(other)})
        other.rollback()
    other.close()
    (folder / "config.txt").write_text(planted, encoding="utf-8")
    list_seals.record(folder, "config")
    monkeypatch.setattr(data_acl, "_owner", lambda path: "S-1-5-21-1-2-3-1001")
    db = started(tmp_path)
    assert names(db) == ["Reddit"] and (folder / "config.txt").read_text(encoding="utf-8") == planted
    assert tampered(db) == ["The seal folder has the owner S-1-5-21-1-2-3-1001 (SYSTEM or Administrators expected). "
                            "config.db is not sealed while the service runs"]
    assert config_seal.check(db) is None
    db.close()


def test_check_does_nothing_before_the_seal_starts(tmp_path):
    db = Database(tmp_path / "config.db", service=True)
    assert config_seal.check(db) is None
    db.close()


# ---------------------------------------------------------------- the content of the seal

def test_the_statements_that_change_the_sealed_part_are_told_apart():
    sealed = config_seal._sealed
    upsert = "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value"
    assert sealed(upsert, [("ui.theme", "dark")]) and not sealed(upsert, [("service_heartbeat", "1")])
    assert sealed(upsert, [("service_heartbeat", "1"), ("ui.theme", "dark")])
    assert not sealed("UPDATE settings SET value = ? WHERE key = ?", [("3.5", "clock_offset")])
    assert sealed("UPDATE settings SET value = '' WHERE key = ?", [("modes.active",)])
    assert sealed("DELETE FROM settings WHERE key = 'ui.theme'", [()])           # (a key written into the text)
    assert sealed("DELETE FROM block_rules WHERE item_id = ?", [(1,)])
    assert sealed('INSERT OR REPLACE INTO "categories" VALUES (?, ?, ?)', [(1, 2, 3)])
    assert sealed("ALTER TABLE blocked_items ADD COLUMN extra TEXT", [()])
    assert not sealed("INSERT INTO usage VALUES (?, ?, ?, ?)", [(1, 2, 3, 4)])
    assert not sealed("ALTER TABLE usage ADD COLUMN extra TEXT", [()])
    assert not sealed("SELECT * FROM blocked_items", [()]) and not sealed("BEGIN IMMEDIATE", [()])
    assert config_seal._stored(config_seal._plain(b"\x00\xff")) == b"\x00\xff"


def test_the_settings_left_out_are_the_ones_the_service_rewrites_every_few_seconds():
    import quota_accounting
    import service
    import trusted_time
    assert config_seal.VOLATILE == {service.HEARTBEAT_KEY, trusted_time.OFFSET_KEY, trusted_time.LAST_TRUSTED_KEY,
                                    quota_accounting.COUNTED_KEY}
