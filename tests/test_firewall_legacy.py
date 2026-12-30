"""Tests of the Windows Firewall rules of older Lockdown versions: which ones are Lockdown's, their removal, and the
migration that runs at the first service start with WFP enforcement until it succeeds, then never again.
Defines: rule(), windows (fixture)."""
import contextlib
from types import SimpleNamespace

import pytest

from blocker import firewall_legacy
from db import Database

OWNER = "Lockdown managed site transport rule v2"


def rule(name, description=""):
    return SimpleNamespace(Name=name, Description=description)


@pytest.fixture
def windows(monkeypatch):
    store = SimpleNamespace(rules=[], deleted=[], fail=set())

    def netsh(action, _what, name_argument):
        name = name_argument.split("=", 1)[1]
        store.deleted.append(name)
        if name in store.fail:
            return False
        store.rules[:] = [r for r in store.rules if r.Name != name]
        return True

    monkeypatch.setattr(firewall_legacy, "_netsh", netsh)
    monkeypatch.setattr(firewall_legacy, "_native_rules", lambda: list(store.rules))
    monkeypatch.setattr(firewall_legacy, "_firewall_apartment", contextlib.nullcontext)
    return store


def test_lockdowns_own_rules_are_listed_and_someone_elses_never():
    rules = [rule("Lockdown block game.exe"), rule("Lockdown block game.exe"), rule("Lockdown no QUIC chrome.exe"),
             rule("Lockdown video hosts"), rule("Lockdown Site QUIC 0a1b", OWNER), rule("Lockdown Site Video 9f", OWNER),
             rule("Lockdown Site QUIC c0ffee", "company policy"),
             rule("Lockdown Site Video 77", OWNER), rule("Lockdown Site Video 77"),   # one name, one of them unmarked
             rule("Core Networking - DNS (UDP-Out)"), rule("Lockdown helper")]
    assert firewall_legacy.legacy_names(rules) == ["Lockdown Site QUIC 0a1b", "Lockdown Site Video 9f",
                                                   "Lockdown block game.exe", "Lockdown no QUIC chrome.exe",
                                                   "Lockdown video hosts"]


def test_removal_deletes_each_name_once_and_leaves_other_rules(windows):
    windows.rules += [rule("Lockdown block game.exe"), rule("Lockdown block game.exe"), rule("Lockdown Site QUIC 1", OWNER),
                      rule("Lockdown Site QUIC 2", "company policy"), rule("Core Networking - DNS (UDP-Out)")]
    assert firewall_legacy.remove_legacy()
    assert windows.deleted == ["Lockdown Site QUIC 1", "Lockdown block game.exe"]
    assert [r.Name for r in windows.rules] == ["Lockdown Site QUIC 2", "Core Networking - DNS (UDP-Out)"]


def test_the_migration_runs_until_it_succeeds_then_never_again(windows, tmp_path, caplog):
    db = Database(tmp_path / "rules.db")
    windows.rules.append(rule("Lockdown block game.exe"))
    windows.fail.add("Lockdown block game.exe")
    with caplog.at_level("INFO", logger="lockdown.service"):
        assert not firewall_legacy.migrate(db)
    assert db.get_setting(firewall_legacy.MIGRATED_KEY) is None
    assert "removed: 0 of 1" in caplog.text and "still present after removal: 1" in caplog.text
    windows.fail.clear()
    assert firewall_legacy.migrate(db) and db.get_setting(firewall_legacy.MIGRATED_KEY) == "1"
    windows.rules.append(rule("Lockdown block game.exe"))
    deleted = list(windows.deleted)
    assert firewall_legacy.migrate(db) and windows.deleted == deleted


def test_an_unreadable_windows_firewall_is_never_counted_as_clean(windows, monkeypatch, tmp_path, caplog):
    def unreadable():
        raise OSError("the Windows Firewall service is not running")

    monkeypatch.setattr(firewall_legacy, "_native_rules", unreadable)
    db = Database(tmp_path / "rules.db")
    with caplog.at_level("WARNING", logger="lockdown.service"):
        assert not firewall_legacy.migrate(db)
    assert db.get_setting(firewall_legacy.MIGRATED_KEY) is None
    assert "not read: OSError" in caplog.text and "still present" not in caplog.text
