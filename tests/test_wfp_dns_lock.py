"""Tests of the DNS lock (blocker/firewall.py) and serving() of the DNS filter (blocker/dnsfilter.py).
Reason: the PC would have no DNS with the lock on and the filter off.
Defines: test functions only."""
import socket

import pytest

import wfp_fake
from blocker import dnsfilter, firewall, wfp

SERVICE = r"C:\Program Files\Lockdown\LockdownService.exe"
KEY = firewall.DNS_LOCK.casefold()


@pytest.fixture
def store(monkeypatch):
    return wfp_fake.FakeWfp(monkeypatch)


def test_the_lock_blocks_dns_and_dns_over_tls_except_loopback_on_both_ip_versions():
    blocks = {s for s in firewall.dns_lock_filters(["\\device\\lockdown"]) if s.action == "block"}
    assert {s.layer for s in blocks} == {"connect4", "connect6"}
    for spec in blocks:
        assert spec.conditions == {("remote_port", 53), ("remote_port", 853), ("not_loopback", True)}
        assert spec.weight == firewall.DNS_LOCK_WEIGHT["block"] < firewall.BLOCK_WEIGHT


def test_the_service_still_reaches_dns_servers():
    permits = {s for s in firewall.dns_lock_filters(["\\device\\lockdown"]) if s.action == "permit"}
    assert {s.layer for s in permits} == {"connect4", "connect6"}
    for spec in permits:
        assert spec.conditions == {("app", "\\device\\lockdown"), ("remote_port", 53), ("remote_port", 853)}
        assert firewall.DNS_LOCK_WEIGHT["block"] < spec.weight < firewall.BLOCK_WEIGHT


def test_servers_a_vpn_keeps_are_permitted_on_port_53_per_ip_version():
    specs = firewall.dns_lock_filters(["\\device\\lockdown"], ("10.66.0.1", "fd7a:115c:a1e0::53"))
    servers = {s.layer: s.conditions for s in specs if s.weight == firewall.DNS_LOCK_WEIGHT["server"]}
    assert servers == {"connect4": {("remote_addr", "10.66.0.1"), ("remote_port", 53)},
                       "connect6": {("remote_addr", "fd7a:115c:a1e0::53"), ("remote_port", 53)}}


def test_set_and_remove_install_and_delete_one_named_set(store):
    assert firewall.set_dns_lock([SERVICE]) and KEY in store.sets
    assert store.values(firewall.DNS_LOCK, "app") == {wfp_fake.program_id(SERVICE)}
    assert firewall.remove_dns_lock() and not store.sets


def test_the_lock_follows_the_filter_and_is_added_again_after_a_lost_session(store, caplog):
    lock = firewall.DnsLock([SERVICE])
    with caplog.at_level("INFO", logger=firewall.log.name):
        assert lock.update(True) and KEY in store.sets
        assert lock.update(True) and store.commands == [("add", KEY)]       # nothing changed: no command
        store.lose()
        assert lock.update(True) and KEY in store.sets
        assert not lock.update(False) and not store.sets
    assert caplog.text.count("DNS lock on") == 2 and caplog.text.count("DNS lock off") == 1


def test_a_failed_removal_is_tried_again(store):
    lock = firewall.DnsLock([SERVICE])
    lock.update(True)
    store.fail.add(("delete", KEY))
    assert lock.update(False) and KEY in store.sets
    store.fail.clear()
    assert not lock.update(False) and not store.sets


def test_new_vpn_servers_install_the_lock_again(store):
    lock = firewall.DnsLock([SERVICE])
    lock.update(True)
    assert lock.update(True, ["10.66.0.1", "127.0.0.1"])
    assert store.values(firewall.DNS_LOCK, "remote_addr") == {"10.66.0.1"}     # (loopback needs no permit)


def test_no_lock_without_a_program_id(store, monkeypatch):
    monkeypatch.setattr(wfp, "app_id", lambda path: None)
    assert not firewall.DnsLock([SERVICE]).update(True) and not store.sets


def test_the_filter_reports_serving_only_while_its_threads_listen():
    server = dnsfilter.Server(lambda name: None, listen=[("127.0.0.1", socket.AF_INET)], port=0)
    assert not server.serving()
    server.start()
    try:
        assert server.serving()
    finally:
        server.close()
    assert not server.serving()
