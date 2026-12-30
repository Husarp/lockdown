"""Tests for src/blocker/list_seals.py and the sealed loading in blocker/protection.py's Protection.
Reason: a protection list file changed outside Lockdown loosened the blocking until its next download.
Defines: test functions only."""
import os
from types import SimpleNamespace

import pytest

from blocker import list_seals, protection
from db import Database


@pytest.fixture
def folder(tmp_path):
    f = tmp_path / "protection"
    f.mkdir()
    return f


_STAMP = [1_800_000_000.0]


def write_list(folder, text, key="adult"):
    path = folder / f"{key}.txt"
    path.write_text(text, encoding="utf-8")
    _STAMP[0] += 10                                  # (each rewrite gets its own later file time)
    os.utime(path, (_STAMP[0], _STAMP[0]))
    return path


def test_a_sealed_list_matches_until_its_content_changes(folder):
    assert list_seals.check(folder, "adult") is None
    write_list(folder, "bad.example\n")
    list_seals.record(folder, "adult")
    assert list_seals.check(folder, "adult") is True
    write_list(folder, "bat.example\n")              # same size, other content
    assert list_seals.check(folder, "adult") is False
    write_list(folder, "")
    assert list_seals.check(folder, "adult") is False


def test_a_list_from_an_older_version_gets_its_seal_on_first_check(folder):
    write_list(folder, "bad.example\n")
    assert list_seals.check_or_seal(folder, "adult") is True and list_seals.check(folder, "adult") is True
    write_list(folder, "")
    assert list_seals.check_or_seal(folder, "adult") is False


def test_a_changed_list_is_refused_and_the_copy_from_before_keeps_blocking(folder, tmp_path):
    cfg = protection.settings(Database(tmp_path / "t.db"))
    cfg["enabled"] = ["adult"]
    write_list(folder, "bad.example\n")
    calls = []

    def verify(f, key):
        calls.append(key)
        return list_seals.check_or_seal(f, key)
    p = protection.Protection(folder, verify=verify)
    assert p.refresh(cfg) and p.which("bad.example") == "adult" and p.take_tampered() == []
    write_list(folder, "")                                                   # emptied by something else
    p.refresh(cfg)
    assert p.which("bad.example") == "adult" and p.take_tampered() == ["adult"] and p.take_tampered() == []
    calls.clear()
    p.refresh(cfg)
    assert calls == [] and p.which("bad.example") == "adult"                # (the refused file isn't hashed again)


def test_a_download_seals_its_file_before_moving_it_into_place(folder, tmp_path):
    cfg = protection.settings(Database(tmp_path / "t.db"))
    cfg["enabled"] = ["adult"]
    write_list(folder, "bad.example\n")
    p = protection.Protection(folder, verify=list_seals.check_or_seal)
    p.refresh(cfg)
    tmp = folder / "adult.tmp"
    tmp.write_text("other.example\n", encoding="utf-8")
    list_seals.record(folder, "adult", tmp)                                  # (like protection.download)
    tmp.replace(folder / "adult.txt")
    _STAMP[0] += 10
    os.utime(folder / "adult.txt", (_STAMP[0], _STAMP[0]))
    assert p.refresh(cfg) and p.which("other.example") == "adult" and p.which("bad.example") is None
    assert p.take_tampered() == []


def test_a_refused_list_is_logged_and_downloaded_again(tmp_path):
    db = Database(tmp_path / "t.db")
    cfg = protection.settings(db)
    cfg["info"]["adult"] = {"count": 1, "updated": "2026-12-24T00:00:00", "sources": protection.sources("adult")}
    protection.save_settings(db, cfg)
    warnings = []
    log = SimpleNamespace(warning=lambda text, *args: warnings.append(text % args))
    refused = SimpleNamespace(take_tampered=lambda: ["adult"])
    assert list_seals.restore_tampered(refused, db, log) == ["adult"]
    assert "updated" not in protection.settings(db)["info"]["adult"]
    assert protection.due(protection.settings(db), "adult", protection.datetime(2026, 12, 24, 1, 0))
    assert warnings == ["Protection list adult was changed outside Lockdown. The copy from before is used "
                        "until the next download"]
    assert list_seals.restore_tampered(SimpleNamespace(take_tampered=lambda: []), db, log) == []
