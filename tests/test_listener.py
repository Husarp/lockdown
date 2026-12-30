import logging
import socket
import ssl
import sys
import time

import pytest

from blocker import connections
from blocker.listener import BlockListener, parse_http_host, parse_sni

WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows: reads the real Windows TCP table (iphlpapi.GetTcpTable)")


def client_hello(server_name: str) -> bytes:
    """A real TLS ClientHello, as a browser would send it."""
    ctx = ssl.create_default_context()
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    tls = ctx.wrap_bio(incoming, outgoing, server_hostname=server_name)
    try:
        tls.do_handshake()
    except ssl.SSLWantReadError:
        pass
    return outgoing.read()


def test_parse_sni():
    assert parse_sni(client_hello("www.reddit.com")) == "www.reddit.com"


def test_parse_sni_garbage():
    assert parse_sni(b"") is None
    assert parse_sni(b"GET / HTTP/1.1\r\n\r\n") is None
    assert parse_sni(client_hello("x.com")[:40]) is None


def test_parse_http_host():
    req = b"GET /r/python HTTP/1.1\r\nUser-Agent: x\r\nHost: Old.Reddit.com:80\r\n\r\n"
    assert parse_http_host(req) == "old.reddit.com"
    assert parse_http_host(b"GET / HTTP/1.1\r\n\r\n") is None


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows: the listener binds with SO_EXCLUSIVEADDRUSE")
def test_the_listener_hears_a_blocked_visit_on_ipv4_and_ipv6():
    visits = []
    listener = BlockListener(visits.append, logging.getLogger("test.listener"), ports=((0, False),))
    listener.start()
    assert [host for host, _port in listener.bound] == ["127.0.0.1", "::1"]   # addresses for blocked names (A, AAAA)
    for host, port in listener.bound:
        with socket.create_connection((host, port), timeout=2) as s:
            s.sendall(f"GET / HTTP/1.1\r\nHost: blocked-{port}.example\r\n\r\n".encode())
    deadline = time.monotonic() + 3
    while len(visits) < 2 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert sorted(visits) == sorted(f"blocked-{port}.example" for _host, port in listener.bound)


def test_resolve_skips_loopback():
    assert connections.resolve(["localhost"]) == set()


@WINDOWS_ONLY
def test_tcp_table_readable():
    rows = connections._tcp_rows()
    assert isinstance(rows, list)
