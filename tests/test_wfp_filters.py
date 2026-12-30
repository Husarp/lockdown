"""Tests of WFP filters without a real filter: structure layout, the round trip of each filter kind through
FWPM_FILTER0, the sets from firewall.py, the read-back check, program ids, and the engine's single-transaction
changes.

Reason: the ctypes layer fails with an error code or a crash when a structure is off by a byte.
Defines: store (fixture), FakeDll."""
import ctypes
import json
import struct
import sys

import pytest

import wfp_fake
from blocker import firewall, wfp, wfp_api as W

APP = "\\device\\harddiskvolume3\\games\\game.exe"
GAME = r"C:\Games\Game.exe"


@pytest.fixture
def store(monkeypatch):
    return wfp_fake.FakeWfp(monkeypatch)


@pytest.mark.skipif(struct.calcsize("P") != 8, reason="the sizes are those of 64-bit Windows")
def test_the_structures_have_the_64_bit_windows_layout():
    sizes = {W.FWPM_FILTER0: 200, W.FWPM_FILTER_CONDITION0: 40, W.FWP_VALUE0: 16, W.FWPM_ACTION0: 20,
             W.FWPM_SESSION0: 72, W.FWPM_PROVIDER0: 64, W.FWPM_SUBLAYER0: 72, W.FWPM_FILTER_ENUM_TEMPLATE0: 72}
    assert {t.__name__: ctypes.sizeof(t) for t in sizes} == {t.__name__: n for t, n in sizes.items()}
    assert (W.FWPM_FILTER0.weight.offset, W.FWPM_FILTER0.action.offset, W.FWPM_FILTER0.context.offset,
            W.FWPM_FILTER0.filterId.offset) == (96, 128, 152, 176)


@pytest.mark.parametrize("specs", [
    firewall.app_filters(APP),
    firewall.quic_filters(APP),
    firewall.video_filters(["192.0.2.10", "198.51.100.7", "2001:db8::10"]),
], ids=["app", "quic", "video"])
def test_each_filter_kind_comes_back_from_its_wfp_structure_unchanged(specs):
    data = json.dumps({"set": "Lockdown block game.exe", "kind": "app", "target": GAME.lower()}).encode()
    for spec in specs:
        f, _keep = wfp.build_filter("Lockdown block game.exe", "Lockdown: network blocked for game.exe", spec, data)
        name, identity, back, _id = wfp.read_filter(f)
        assert (name, back) == ("Lockdown block game.exe", spec)
        assert identity == json.loads(data)
        assert W.guid_text(f.subLayerKey) == W.guid_text(wfp.SUBLAYER)
        assert W.guid_text(f.providerKey.contents) == W.guid_text(wfp.PROVIDER)


def test_an_app_block_covers_every_connection_in_and_out_except_loopback(store):
    assert firewall.add("game.exe", GAME)
    found = store.sets["lockdown block game.exe"]
    assert {s.layer for s in found.specs} == {"connect4", "connect6", "accept4", "accept6"}
    assert {(s.action, s.conditions) for s in found.specs} == {
        ("block", frozenset({("app", wfp_fake.program_id(GAME)), ("not_loopback", True)}))}
    assert found.identity == {"set": "Lockdown block game.exe", "kind": "app", "target": GAME.lower()}
    assert firewall.remove("game.exe") and not store.sets
    assert firewall.remove("game.exe")      # nothing left to remove counts as removed


def test_quic_blocks_udp_443_of_the_browser_and_video_splits_ipv4_from_ipv6(store):
    rule = firewall.quic_rule(r"C:\Chrome\chrome.exe")
    assert rule.add()
    assert {s.layer: s.conditions for s in store.sets[rule.name.casefold()].specs}["connect4"] == {
        ("app", wfp_fake.program_id(rule.target)), ("protocol", 17), ("remote_port", 443), ("not_loopback", True)}
    assert firewall.set_video_block(["192.0.2.10", "2001:db8::10", "127.0.0.1"])
    video = firewall.video_rule(["192.0.2.10", "2001:db8::10"])
    assert {s.layer: s.conditions for s in store.sets[video.name.casefold()].specs} == {
        "connect4": {("remote_addr", "192.0.2.10")}, "connect6": {("remote_addr", "2001:db8::10")}}


def test_a_set_counts_as_installed_only_while_its_filters_match_its_name(store):
    rule = firewall.quic_rule(r"C:\Chrome\chrome.exe")
    rule.add()
    key = rule.name.casefold()
    assert firewall.inventory("quic")[2] == {key: rule}
    store.tamper(rule.name, "remote_port", 80)
    present, owned, installed = firewall.inventory("quic")
    assert key in present and key in owned and not installed
    assert firewall.remove_site_rule("quic", rule.name) and key not in store.sets
    assert firewall.inventory("video") == (set(), set(), {})


@pytest.mark.skipif(sys.platform != "win32", reason="program ids come from fwpuclnt.dll")
def test_a_program_not_installed_yet_gets_the_id_windows_gives_once_it_is(tmp_path):
    existing = tmp_path / "Tool.exe"
    existing.write_bytes(b"MZ")
    given = wfp_fake.REAL_APP_ID(str(existing))
    assert given == given.lower() and given.startswith("\\device\\") and "~" not in given
    folder = given.rsplit("\\", 1)[0]
    assert wfp_fake.REAL_APP_ID(str(tmp_path / "Other.EXE")) == folder + "\\other.exe"
    assert wfp_fake.REAL_APP_ID(str(tmp_path / "later" / "Tool.EXE")) == folder + "\\later\\tool.exe"


class FakeDll:
    """The fwpuclnt.dll calls the engine makes, recorded; FwpmFilterAdd0 fails once `added` holds `fail_add`."""

    def __init__(self, fail_add=None):
        self.calls, self.added, self.fail_add = [], [], fail_add

    def FwpmEngineOpen0(self, server, authn, identity, session, handle):
        self.calls.append(("open", session._obj.flags))
        handle._obj.value = 1234
        return 0

    def FwpmTransactionBegin0(self, handle, flags):
        self.calls.append("begin")
        return 0

    def FwpmTransactionCommit0(self, handle):
        self.calls.append("commit")
        return 0

    def FwpmTransactionAbort0(self, handle):
        self.calls.append("abort")
        return 0

    def FwpmProviderAdd0(self, handle, provider, sd):
        self.calls.append("provider")
        return W.FWP_E_ALREADY_EXISTS    # another Lockdown process holds it: still usable

    def FwpmSubLayerAdd0(self, handle, sublayer, sd):
        self.calls.append(("sublayer", sublayer._obj.weight))
        return 0

    def FwpmFilterAdd0(self, handle, f, sd, filter_id):
        if len(self.added) == self.fail_add:
            return 0x80320002            # FWP_E_CONDITION_NOT_FOUND
        self.added.append(wfp.read_filter(f._obj))
        return 0

    def FwpmFilterDeleteById0(self, handle, filter_id):
        self.calls.append(("delete", filter_id))
        return 0

    def FwpmEngineClose0(self, handle):
        self.calls.append("close")
        return 0


class EnumDll(FakeDll):
    """FakeDll that also enumerates (no filters); the first enumeration fails the way a dead RPC link does."""

    def __init__(self):
        super().__init__()
        self.enum_codes = [1722]          # RPC_S_SERVER_UNAVAILABLE, then success

    def FwpmFilterCreateEnumHandle0(self, handle, template, enum):
        self.calls.append("enum")
        return self.enum_codes.pop(0) if self.enum_codes else 0

    def FwpmFilterEnum0(self, handle, enum, wanted, entries, count):
        count._obj.value = 0
        return 0

    def FwpmFilterDestroyEnumHandle0(self, handle, enum):
        return 0

    def FwpmFreeMemory0(self, pointer):
        return None


def test_a_lost_session_is_let_go_and_the_next_call_opens_a_new_one(monkeypatch, caplog):
    dll = EnumDll()
    monkeypatch.setattr(W, "api", lambda: dll)
    engine = wfp.Engine()
    with caplog.at_level("WARNING", logger="lockdown.service"):
        with pytest.raises(wfp.WfpError):
            engine.inventory()
    assert engine.losses == 1 and "close" in dll.calls
    assert "WFP session lost (FwpmFilterCreateEnumHandle0 returned 0x000006BA)" in caplog.text
    assert engine.inventory() == {}
    assert dll.calls.count(("open", W.FWPM_SESSION_FLAG_DYNAMIC)) == 2 and engine.losses == 1


def test_the_engine_changes_a_set_in_one_transaction_or_not_at_all(monkeypatch, caplog):
    dll = FakeDll(fail_add=2)
    monkeypatch.setattr(W, "api", lambda: dll)
    monkeypatch.setattr(wfp.Engine, "_filters", lambda self, handle: [("Lockdown block game.exe", None, None, 7)])
    engine, specs = wfp.Engine(), firewall.app_filters(APP)
    with caplog.at_level("WARNING", logger="lockdown.service"):
        assert not engine.install("Lockdown block game.exe", specs, {"kind": "app"}, "test")
        assert not engine.install("Lockdown block game.exe", specs, {"kind": "app"}, "test")
    assert dll.calls[:5] == [("open", W.FWPM_SESSION_FLAG_DYNAMIC), "begin", "provider", ("sublayer", 0xFFFF), "commit"]
    assert dll.calls.count("abort") == 2 and dll.calls.count("commit") == 1
    assert caplog.text.count("WFP change not made") == 1      # the same failure is reported once
    dll.fail_add, dll.added = None, []
    assert engine.install("Lockdown block game.exe", specs, {"kind": "app"}, "test")
    assert dll.calls.count("commit") == 2 and dll.calls.count(("delete", 7)) == 3
    assert {spec for _name, _identity, spec, _id in dll.added} == specs
    assert {identity["kind"] for _name, identity, _spec, _id in dll.added} == {"app"}
    engine.close()
    assert dll.calls[-1] == "close"
