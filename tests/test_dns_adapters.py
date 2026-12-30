"""Tests for blocker/dns_adapters.py: the adapters set to the DNS filter, the upstream servers by route and the restore.
Reason: VPN tunnels must never be rewritten, and lookups must use the servers of the route for internet traffic.
Defines: test functions and their fakes only."""
import logging
import socket
import sys

import pytest

from blocker import connections, dns_adapters

WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows: calls the real iphlpapi")


class DB:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=""):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value


def adapter(v4="", dhcp="", v6="", index=0, name="", tunnel=False):
    return {"v4": v4, "dhcp": dhcp, "v6": v6, "index": index, "name": name, "tunnel": tunnel}


def wifi(**kw):
    return adapter(**{"dhcp": "192.168.12.1", "index": 17, "name": "Wi-Fi", **kw})


def wireguard(**kw):
    return adapter(**{"v4": "10.66.0.1", "index": 38, "name": "server4", "tunnel": True, **kw})


# (interface type, description, name) as Windows reports them on a PC with WireGuard, Tailscale and OpenVPN installed
@pytest.mark.parametrize("if_type, description, name, tunnel", [
    (71, "Intel(R) Wi-Fi 6E AX211 160MHz", "Wi-Fi", False),
    (6, "Hyper-V Virtual Ethernet Adapter", "vEthernet (Default Switch)", False),
    (6, "Realtek PCIe GbE Family Controller", "Ethernet", False),
    (53, "WireGuard Tunnel", "server4", True),
    (53, "Tailscale Tunnel", "Tailscale", True),
    (53, "TAP-Windows Adapter V9", "Local Area Connection", True),
    (23, "WAN Miniport (PPPOE)", "Local Area Connection* 5", True),
    (131, "Teredo Tunneling Pseudo-Interface", "Teredo Tunneling Pseudo-Interface", True),
    (6, "Cisco AnyConnect Secure Mobility Client Virtual Miniport Adapter for Windows x64", "Ethernet 3", True),
    (6, "Wintun Userspace Tunnel", "ProtonVPN TUN", True),
])
def test_tunnels_are_told_apart_by_interface_type_and_driver_name(if_type, description, name, tunnel):
    assert dns_adapters.is_tunnel(if_type, description, name) is tunnel


def test_plan_points_adapters_at_the_filter_and_keeps_originals():
    current = {
        "{a}": adapter(dhcp="192.168.1.1"),                                     # automatic DNS
        "{b}": adapter(v4="1.1.1.1,8.8.8.8", v6="2606:4700::1111"),             # own DNS servers
        "{c}": adapter(),                                                       # no DNS: left alone
    }
    saved, changes, upstreams = dns_adapters.plan(current, {})
    assert saved["{a}"] == {"v4": "", "v6": ""} and saved["{b}"] == {"v4": "1.1.1.1,8.8.8.8", "v6": "2606:4700::1111"}
    assert ("{a}", "127.0.0.1,192.168.1.1", False) in changes and ("{a}", "::1", True) in changes
    assert ("{b}", "127.0.0.1,1.1.1.1,8.8.8.8", False) in changes
    assert not [c for c in changes if c[0] == "{c}"]
    assert upstreams == ["192.168.1.1", "1.1.1.1", "8.8.8.8"]   # no route known: every adapter's servers

    # next check: already pointed at the filter -> no change, originals unchanged
    current["{a}"] = adapter(v4="127.0.0.1,192.168.1.1", dhcp="192.168.1.1", v6="::1")
    current["{b}"] = adapter(v4="127.0.0.1,1.1.1.1,8.8.8.8", v6="::1")
    saved2, changes, _ = dns_adapters.plan(current, saved)
    assert saved2 == saved and changes == []

    # a new network (different DHCP DNS) on the same adapter: follows it
    current["{a}"]["dhcp"] = "10.0.0.1"
    _, changes, upstreams = dns_adapters.plan(current, saved)
    assert changes == [("{a}", "127.0.0.1,10.0.0.1", False)] and upstreams[0] == "10.0.0.1"


def test_a_tunnel_keeps_its_own_dns_and_carries_the_lookups_while_it_holds_the_route():
    current = {"{wifi}": wifi(), "{wg}": wireguard()}
    saved, changes, upstreams = dns_adapters.plan(current, {}, best=38)
    assert upstreams == ["10.66.0.1"]                              # only the VPN's: nothing leaves outside the tunnel
    assert not [c for c in changes if c[0] == "{wg}"] and "{wg}" not in saved
    assert ("{wifi}", "127.0.0.1,192.168.12.1", False) in changes   # the filter is still the first server on the Wi-Fi

    del current["{wg}"]                                            # the VPN disconnects: Wi-Fi holds the route again
    current["{wifi}"] = wifi(v4="127.0.0.1,192.168.12.1", v6="::1")
    saved, changes, upstreams = dns_adapters.plan(current, saved, best=17)
    assert upstreams == ["192.168.12.1"] and changes == []


def test_the_best_route_picks_one_adapter_and_the_others_are_only_a_fallback():
    current = {"{eth}": adapter(dhcp="10.0.0.1", index=5, name="Ethernet"), "{wifi}": wifi()}
    assert dns_adapters.plan(current, {}, best=5)[2] == ["10.0.0.1"]
    assert dns_adapters.plan(current, {}, best=17)[2] == ["192.168.12.1"]
    current["{wg}"] = wireguard(v4="")                             # the route is a tunnel without DNS
    assert dns_adapters.plan(current, {}, best=38)[2] == ["10.0.0.1", "192.168.12.1"]
    assert dns_adapters.plan({"{wg}": wireguard()}, {}, best=None)[2] == ["10.66.0.1"]   # tunnels last, still used


def test_loopback_and_a_vpns_servers_are_never_saved_as_an_adapters_own():
    current = {"{wifi}": wifi(v4="1.1.1.1,127.0.0.2", v6="::1,2606:4700::1111")}
    saved, _changes, _ups = dns_adapters.plan(current, {})
    assert saved["{wifi}"] == {"v4": "1.1.1.1", "v6": "2606:4700::1111"}

    # a VPN wrote its own server on the Wi-Fi: the earlier save (automatic) and the servers after the filter are
    # unchanged
    current = {"{wifi}": wifi(v4="10.66.0.1"), "{wg}": wireguard()}
    saved, changes, upstreams = dns_adapters.plan(current, {"{wifi}": {"v4": "", "v6": ""}}, best=38)
    assert saved["{wifi}"] == {"v4": "", "v6": ""}
    assert ("{wifi}", "127.0.0.1,192.168.12.1", False) in changes and upstreams == ["10.66.0.1"]
    saved, _changes, _ups = dns_adapters.plan(current, {}, best=38)  # first sight: saved without the VPN's server
    assert saved["{wifi}"]["v4"] == ""


def test_a_tunnel_pointed_at_the_filter_by_an_older_version_gets_its_own_dns_back():
    current = {"{wg}": wireguard(v4="127.0.0.1,10.66.0.1", v6="::1")}
    saved, changes, upstreams = dns_adapters.plan(current, {"{wg}": {"v4": "10.66.0.1", "v6": ""}}, best=38)
    assert changes == [("{wg}", "10.66.0.1", False), ("{wg}", "", True)]
    assert "{wg}" not in saved and upstreams == ["10.66.0.1"]
    _saved, changes, _ups = dns_adapters.plan(current, {}, best=38)   # nothing saved: the filter is taken out
    assert changes == [("{wg}", "10.66.0.1", False), ("{wg}", "", True)]


def test_direct_lookups_ask_the_servers_the_filter_forwards_to(monkeypatch):
    found = {"{wifi}": wifi(v4="127.0.0.1,192.168.12.1", v6="::1"), "{wg}": wireguard()}
    monkeypatch.setattr(dns_adapters, "adapters", lambda: found)
    monkeypatch.setattr(dns_adapters, "best_interface", lambda family=socket.AF_INET: 38)
    assert dns_adapters.network_upstreams() == ["10.66.0.1"] and connections.dns_servers() == ["10.66.0.1"]
    monkeypatch.setattr(dns_adapters, "best_interface", lambda family=socket.AF_INET: 17)
    assert connections.dns_servers() == ["192.168.12.1"]


def test_restore_gives_every_adapter_its_own_dns_back(monkeypatch):
    found = {"{wifi}": wifi(v4="127.0.0.1,192.168.12.1", v6="::1"),
             "{wg}": wireguard(v4="127.0.0.1,10.66.0.1", v6="::1"),
             "{eth}": adapter(v4="127.0.0.1,9.9.9.9", v6="::1", index=5)}
    calls = []
    monkeypatch.setattr(dns_adapters, "adapters", lambda: found)
    monkeypatch.setattr(dns_adapters, "set_dns", lambda guid, servers, ipv6=False: calls.append((guid, servers, ipv6)) or 0)
    db = DB({dns_adapters.SAVED_KEY: '{"{eth}": {"v4": "9.9.9.9", "v6": "2620:fe::fe"}}'})
    assert dns_adapters.restore(db)
    assert sorted(calls) == [("{eth}", "2620:fe::fe", True), ("{eth}", "9.9.9.9", False),
                             ("{wg}", "", True), ("{wg}", "10.66.0.1", False),       # the servers of a tunnel are unchanged
                             ("{wifi}", "", False), ("{wifi}", "", True)]            # unsaved: automatic DNS
    assert db.values[dns_adapters.SAVED_KEY] == "{}"


def test_the_route_is_logged_when_it_changes(monkeypatch, caplog):
    found = {"{wifi}": wifi(v4="127.0.0.1,192.168.12.1", v6="::1"), "{wg}": wireguard()}
    route = {"best": 17}
    monkeypatch.setattr(dns_adapters, "adapters", lambda: found)
    monkeypatch.setattr(dns_adapters, "best_interface", lambda family=socket.AF_INET: route["best"])
    monkeypatch.setattr(dns_adapters, "set_dns", lambda *a: 0)
    monkeypatch.setattr(dns_adapters, "_logged", None)
    log, db = logging.getLogger("test.dns_adapters"), DB()
    with caplog.at_level(logging.INFO, logger="test.dns_adapters"):
        assert dns_adapters.point_to_filter(db, log) == ["192.168.12.1"]
        assert dns_adapters.point_to_filter(db, log) == ["192.168.12.1"]   # nothing changed: nothing logged
        route["best"] = 38                                                 # the VPN connects
        ready = []
        assert dns_adapters.point_to_filter(db, log, ready.append) == ["10.66.0.1"] and ready == [["10.66.0.1"]]
    assert [r.getMessage() for r in caplog.records] == [
        "DNS filter: internet route via Wi-Fi, forwarding to 192.168.12.1",
        "DNS filter: internet route via server4, forwarding to 10.66.0.1"]


@WINDOWS_ONLY
def test_set_dns_signature_is_accepted():
    # without admin rights the result is "access denied", never "invalid parameter" (87)
    assert dns_adapters.set_dns("{00000000-0000-0000-0000-000000000000}", "") != 87


@WINDOWS_ONLY
def test_the_best_route_is_one_of_the_adapters_that_are_up():
    up = {info["index"] for info in dns_adapters._interfaces().values()}
    for family in (socket.AF_INET, socket.AF_INET6):
        best = dns_adapters.best_interface(family)
        assert best is None or best in up


@WINDOWS_ONLY
def test_the_adapters_of_this_pc_read_with_their_interface_and_kind():
    for guid, info in dns_adapters.adapters().items():
        assert guid.startswith("{") and set(info) == {"v4", "dhcp", "v6", "index", "name", "tunnel"}
        assert isinstance(info["tunnel"], bool) and (info["v4"] or info["dhcp"])
