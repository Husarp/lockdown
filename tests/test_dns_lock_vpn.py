"""Tests for the DNS lock's VPN pass-through: blocker/dns_adapters.tunnel_servers, point_to_filter's `vpn`, and
service.dns_loop with those servers for the DNS lock.
Reason: tunnel adapters have their own DNS, and the DNS lock must allow the DNS servers of a connected VPN.
Defines: test functions only."""
import service
from blocker import dns_adapters
from db import Database


class DB:
    def __init__(self):
        self.values = {}

    def get_setting(self, key, default=""):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value


def adapter(v4="", dhcp="", v6="", index=0, tunnel=False):
    return {"v4": v4, "dhcp": dhcp, "v6": v6, "index": index, "name": "", "tunnel": tunnel}


class Lock:
    def __init__(self):
        self.calls = []

    def update(self, wanted, servers=()):
        self.calls.append((wanted, list(servers)))
        return wanted


class Filter:
    def __init__(self, blocked, log, safe):
        self.upstreams = []

    def start(self):
        pass

    def serving(self):
        return True

    def close(self):
        pass


class Stop:
    def __init__(self, ticks):
        self.left = ticks

    def is_set(self):
        return self.left <= 0

    def wait(self, seconds):
        self.left -= 1


def test_tunnel_servers_are_the_vpn_adapters_own_plain_addresses():
    current = {"wifi": adapter(v4="127.0.0.1,192.168.12.1", v6="::1"),
               "wg": adapter(v4="10.66.0.1,10.66.0.1", v6="fd00::53 fe80::1%12", tunnel=True),
               "ts": adapter(dhcp="100.100.100.100 127.0.0.1", tunnel=True)}
    assert dns_adapters.tunnel_servers(current) == ["10.66.0.1", "fd00::53", "fe80::1", "100.100.100.100"]


def test_point_to_filter_tells_the_vpn_servers(monkeypatch):
    found = {"wifi": adapter(dhcp="192.168.12.1", index=17), "wg": adapter(v4="10.66.0.1", index=38, tunnel=True)}
    monkeypatch.setattr(dns_adapters, "adapters", lambda: found)
    monkeypatch.setattr(dns_adapters, "best_interface", lambda family=None: 17)
    monkeypatch.setattr(dns_adapters, "set_dns", lambda *a: 0)
    heard = []
    assert dns_adapters.point_to_filter(DB(), None, vpn=heard.append) == ["192.168.12.1"]
    assert heard == [["10.66.0.1"]]


def test_the_dns_lock_keeps_a_connected_vpns_dns_servers_reachable(tmp_path, monkeypatch):
    enforcer = service.Enforcer(Database(tmp_path / "config.db"))
    enforcer.dns_blocks = {"googlevideo.com": {}}
    lock = Lock()

    def point(db, log, ready, vpn=None):
        ready(["192.168.12.1"])
        vpn(["10.66.0.1"])
        return ["192.168.12.1"]

    monkeypatch.setattr(service.firewall, "DnsLock", lambda: lock)
    monkeypatch.setattr(service.dnsfilter, "Server", Filter)
    monkeypatch.setattr(service.dns_adapters, "point_to_filter", point)
    monkeypatch.setattr(service.dns_adapters, "restore", lambda *a: None)
    monkeypatch.setattr(service.hosts, "flush_dns", lambda: None)
    monkeypatch.setattr(enforcer.protection, "refresh", lambda cfg: False)
    service.dns_loop(enforcer, Stop(2))
    assert lock.calls[0] == (True, ["10.66.0.1"])
    assert lock.calls[-1] == (False, [])     # the lock ends before the adapters get their own DNS back
