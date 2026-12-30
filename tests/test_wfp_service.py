"""Tests of the service with its WFP session: a new service process adds the app blocks again, a lost session gets
them back, and a failed change is tried again on the next pass with matching log lines.
Defines: block(), store (fixture)."""
import json

import pytest

import service
import wfp_fake
from db import Database

GAME = r"C:\Games\Game.exe"


def block(path, way="internet"):
    return {"item": {"block_type": way, "app_path": path, "id": 1, "target": "game.exe"}}


@pytest.fixture
def store(monkeypatch):
    return wfp_fake.FakeWfp(monkeypatch)


def test_a_new_service_process_adds_the_app_blocks_again(tmp_path, store):
    db = Database(tmp_path / "rules.db")
    db.set_setting(service.FIREWALL_KEY, json.dumps({"game.exe": GAME}))   # the filters of the stopped process
    e = service.Enforcer(db)
    assert e.firewalled == {}
    e.app_blocks = {"game.exe": block(GAME)}
    e.update_firewall()
    assert "lockdown block game.exe" in store.sets and e.firewalled == {"game.exe": GAME}
    assert json.loads(db.get_setting(service.FIREWALL_KEY)) == {"game.exe": GAME}


def test_a_lost_session_gets_its_app_blocks_added_again(tmp_path, store):
    e = service.Enforcer(Database(tmp_path / "rules.db"))
    e.app_blocks = {"game.exe": block(GAME)}
    e.update_firewall()
    store.lose()
    e.update_firewall()
    assert "lockdown block game.exe" in store.sets and e.firewalled == {"game.exe": GAME}
    assert store.commands == [("add", "lockdown block game.exe")] * 2


def test_a_failed_change_is_tried_again_and_the_log_says_only_what_happened(tmp_path, store, caplog):
    e = service.Enforcer(Database(tmp_path / "rules.db"))
    e.app_blocks = {"game.exe": block(GAME)}
    store.fail.add(("add", "lockdown block game.exe"))
    with caplog.at_level("INFO", logger=service.log.name):
        e.update_firewall()
        assert e.firewalled == {} and "Firewall rule added" not in caplog.text
        store.fail.clear()
        e.update_firewall()
        assert e.firewalled == {"game.exe": GAME} and caplog.text.count("Firewall rule added: game.exe") == 1
        e.app_blocks = {}
        store.fail.add(("delete", "lockdown block game.exe"))
        e.update_firewall()
        assert e.firewalled == {"game.exe": GAME} and "Firewall rule removed" not in caplog.text
        store.fail.clear()
        e.update_firewall()
    assert e.firewalled == {} and not store.sets and caplog.text.count("Firewall rule removed: game.exe") == 1


def test_an_app_without_the_internet_way_gets_no_filter(tmp_path, store):
    e = service.Enforcer(Database(tmp_path / "rules.db"))
    e.app_blocks = {"game.exe": block(GAME, way="close")}
    e.update_firewall()
    assert not store.sets and e.firewalled == {}
