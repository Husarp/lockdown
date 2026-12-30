"""Real WFP filters in a dynamic session the test closes: an app block cuts a program's connections, loopback is still
open, and closing the session restores the network. Runs only in an elevated Windows session.

The probe program is pythonw.exe next to this Python. 192.0.2.1 (TEST-NET-1) is never routed, and no real host gets
traffic.
Defines: probe(), pythonw(), answering(), PROBE."""
import ctypes
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from blocker import firewall, wfp

WSAEACCES = "10013"    # the connect() error of a connection blocked by a WFP filter
TEST_NET = "192.0.2.1"
RESOLVER = "1.1.1.1"   # a public DNS server (a UDP block has no error, only a missing reply)
NAME = "Lockdown block test pythonw.exe"
PROBE = """import socket, sys
kind, host, port, out = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
try:
    if kind == "tcp":
        socket.create_connection((host, port), timeout=1.5).close()
        result = "ok"
    else:
        s = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(2)
        s.sendto(bytes.fromhex("123401000001000000000000076578616d706c6503636f6d0000010001"), (host, port))
        s.recvfrom(512)
        result = "reply"
except OSError as error:
    result = str(getattr(error, "winerror", None) or error.errno or type(error).__name__)
open(out, "w").write(result)
"""


def _elevated():
    try:
        return sys.platform == "win32" and bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


pytestmark = [pytest.mark.elevated, pytest.mark.skipif(not _elevated(), reason="needs an elevated Windows session")]


def pythonw():
    return Path(getattr(sys, "_base_executable", sys.executable)).with_name("pythonw.exe")


def probe(program, kind, host, port):
    """What `program` gets: "ok" (TCP connected), "reply" (a DNS answer over UDP) or the Windows error number."""
    with tempfile.TemporaryDirectory() as folder:
        script, out = Path(folder, "probe.py"), Path(folder, "result.txt")
        script.write_text(PROBE)
        subprocess.run([str(program), str(script), kind, host, str(port), str(out)], timeout=30, check=False)
        return out.read_text() if out.exists() else "no result"


def answering(program):
    if probe(program, "dns", RESOLVER, 53) != "reply":
        pytest.skip(f"{RESOLVER} gives no DNS answer to this PC, so a dropped UDP query can't be told apart")


def test_an_app_block_cuts_the_program_and_closing_the_session_gives_it_back():
    program = pythonw()
    assert program.exists()
    assert probe(program, "tcp", TEST_NET, 9) != WSAEACCES          # nothing blocks it before
    app = wfp.app_id(str(program))
    engine = wfp.Engine()
    try:
        assert engine.install(NAME, firewall.app_filters(app), {"kind": "app", "target": str(program)},
                              "Lockdown test filter")
        found = engine.inventory()[NAME]
        assert found.specs == firewall.app_filters(app) and len(found.ids) == 4
        assert probe(program, "tcp", TEST_NET, 9) == WSAEACCES
        assert probe(program, "tcp", "127.0.0.1", 9) != WSAEACCES   # loopback is still open
    finally:
        engine.close()
    assert probe(program, "tcp", TEST_NET, 9) != WSAEACCES
    other = wfp.Engine()
    try:
        assert NAME not in other.inventory()
    finally:
        other.close()


def test_an_app_block_drops_the_programs_udp_too():
    program = pythonw()
    answering(program)
    engine = wfp.Engine()
    try:
        assert engine.install(NAME, firewall.app_filters(wfp.app_id(str(program))), {"kind": "app"}, "Lockdown test filter")
        assert probe(program, "dns", RESOLVER, 53) == "TimeoutError"
    finally:
        engine.close()
    assert probe(program, "dns", RESOLVER, 53) == "reply"


def test_video_addresses_and_browser_quic_are_taken_and_verified_as_firewall_py_asks(monkeypatch):
    program = pythonw()
    video, quic = firewall.video_rule([TEST_NET, "2001:db8::1"]), firewall.quic_rule(str(program))
    engine = wfp.Engine()
    monkeypatch.setattr(firewall, "_engine", lambda: engine)
    try:
        assert video.add() and quic.add()
        assert firewall.inventory("video")[2] == {video.name.casefold(): video}
        assert firewall.inventory("quic")[2] == {quic.name.casefold(): quic}
        assert probe(program, "tcp", TEST_NET, 9) == WSAEACCES       # the address filter, for every program
        assert probe(program, "tcp", "192.0.2.2", 443) != WSAEACCES  # the QUIC filter is UDP only
        assert firewall.remove_site_rule("video", video.name) and firewall.remove_site_rule("quic", quic.name)
        assert firewall.inventory("video")[0] == set() and firewall.inventory("quic")[0] == set()
    finally:
        engine.close()


def test_the_dns_lock_blocks_other_programs_and_leaves_loopback_and_its_own_programs():
    program, own = pythonw(), Path(wfp.own_program())
    answering(program)
    service = Path(r"C:\Program Files\Lockdown\LockdownService.exe")   # (an installed filter still forwards)
    apps = [wfp.app_id(str(own))] + ([wfp.app_id(str(service))] if service.exists() else [])
    engine = wfp.Engine()
    try:
        assert engine.install(firewall.DNS_LOCK, firewall.dns_lock_filters(apps), {"kind": "dns_lock"}, "Lockdown test filter")
        assert probe(program, "dns", RESOLVER, 53) == "TimeoutError"      # another program: no outside DNS
        assert probe(program, "tcp", RESOLVER, 853) == WSAEACCES          # nor DNS over TLS
        assert probe(own, "dns", RESOLVER, 53) == "reply"                 # a permitted program can still send a query
        if service.exists():
            assert probe(program, "dns", "127.0.0.1", 53) == "reply"     # loopback, to the installed filter
    finally:
        engine.close()
    assert probe(program, "dns", RESOLVER, 53) == "reply"
