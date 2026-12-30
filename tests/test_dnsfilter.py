import socket
import struct
import threading
import time

import pytest

from blocker import dnsfilter


def query(name: str, qtype: int = 1, qid: int = 0x1234) -> bytes:
    labels = b"".join(bytes([len(p)]) + p.encode() for p in name.split("."))
    return struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0) + labels + b"\0" + struct.pack(">HH", qtype, 1)


def test_question_and_blocked_reply():
    msg = query("Bad.Example.com")
    name, qtype, end = dnsfilter.question(msg)
    assert (name, qtype, end) == ("bad.example.com", 1, len(msg))
    reply = dnsfilter.blocked_reply(msg, qtype, end)
    qid, flags, qd, an = struct.unpack(">HHHH", reply[:8])
    assert qid == 0x1234 and flags & 0x8000 and flags & 0x0100 and (qd, an) == (1, 1)
    assert reply.endswith(socket.inet_aton("127.0.0.1"))
    aaaa = query("bad.example.com", qtype=28)
    reply = dnsfilter.blocked_reply(aaaa, 28, len(aaaa))
    assert struct.unpack(">H", reply[6:8])[0] == 1 and reply.endswith(socket.inet_pton(socket.AF_INET6, "::1"))
    assert dnsfilter.records(reply, 28) == [(dnsfilter.BLOCK_TTL, socket.inet_pton(socket.AF_INET6, "::1"))]
    https = query("bad.example.com", qtype=65)
    reply = dnsfilter.blocked_reply(https, 65, len(https))
    assert struct.unpack(">H", reply[6:8])[0] == 0 and reply[12:] == https[12:]   # anything else: empty answer
    assert dnsfilter.question(b"\0" * 5) is None


def test_server_blocks_listed_names_and_forwards_the_rest():
    # a fake "network DNS server" that answers every query with its own marker
    upstream = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    upstream.bind(("127.0.0.1", 0))

    def serve():
        while True:
            msg, addr = upstream.recvfrom(512)
            upstream.sendto(msg[:2] + b"\x81\x80" + msg[4:] + b"UPSTREAM", addr)
    threading.Thread(target=serve, daemon=True).start()

    server = dnsfilter.Server(lambda name: name.endswith("bad.test"), listen=[("127.0.0.1", socket.AF_INET)], port=0)
    server.upstreams, server.upstream_port = ["127.0.0.1"], upstream.getsockname()[1]
    assert server.answer(query("www.bad.test")).endswith(socket.inet_aton("127.0.0.1"))
    assert server.answer(query("good.test")).endswith(b"UPSTREAM")
    server.upstreams = ["127.0.0.1"]
    server.upstream_port = 9   # nothing listens there: SERVFAIL
    reply = server.answer(query("good.test"))
    assert struct.unpack(">H", reply[2:4])[0] & 0xF == 2


class Settings:
    def get_setting(self, key, default=""):
        return default


def test_a_listed_domain_and_its_subdomains_get_both_blocked_addresses(tmp_path):
    from blocker import protection
    protection.list_path("scam", tmp_path).write_text("fake-shop.com\n*.adult.example\n", encoding="utf-8")
    lists = protection.Protection(tmp_path)
    lists.refresh(protection.settings(Settings()))
    server = dnsfilter.Server(lists.which, listen=[], port=0)
    v4, v6 = socket.inet_pton(socket.AF_INET, "127.0.0.1"), socket.inet_pton(socket.AF_INET6, "::1")
    for name in ("fake-shop.com", "www.fake-shop.com", "login.fake-shop.com", "a.b.adult.example"):
        assert dnsfilter.records(server.answer(query(name, 1)), 1) == [(dnsfilter.BLOCK_TTL, v4)]
        assert dnsfilter.records(server.answer(query(name, 28)), 28) == [(dnsfilter.BLOCK_TTL, v6)]
    assert server.answer(query("notfake-shop.com", 28))[3] & 0x0F == 2   # not blocked: forwarded (no server here)


# ---------- parallel upstream queries: fake network DNS servers on 127.0.0.x, all on 1 port ----------

class Upstreams:
    """Fake DNS servers on loopback addresses with a shared port. kind: "answer", "servfail" or "silent" (receives and
    never replies, like a server behind a VPN's firewall). delay: seconds before the reply."""

    def __init__(self, tcp=False):
        self.tcp, self.port, self.socks, self.held = tcp, 0, [], []

    def add(self, host, kind="answer", delay=0.0, marker=b""):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM if self.tcp else socket.SOCK_DGRAM)
        sock.bind((host, self.port))
        self.port = sock.getsockname()[1]
        self.socks.append(sock)
        serve = self._serve_tcp if self.tcp else self._serve_udp
        if self.tcp:
            sock.listen(4)
        threading.Thread(target=serve, args=(sock, kind, delay, marker or host.encode()), daemon=True).start()
        return host

    @staticmethod
    def send(sock, data, addr):
        try:
            sock.sendto(data, addr)
        except OSError:   # the test already closed it
            pass

    @staticmethod
    def reply(msg, kind, marker):
        rcode = 2 if kind == "servfail" else 0
        return msg[:2] + struct.pack(">H", 0x8180 | rcode) + msg[4:] + marker

    def _serve_udp(self, sock, kind, delay, marker):
        while True:
            try:
                msg, addr = sock.recvfrom(512)
            except OSError:
                return
            if kind != "silent":
                threading.Timer(delay, self.send, (sock, self.reply(msg, kind, marker), addr)).start()

    def _serve_tcp(self, sock, kind, delay, marker):
        while True:
            try:
                conn, _ = sock.accept()
            except OSError:
                return
            if kind == "silent":
                self.held.append(conn)   # accepted, never answered
                continue
            time.sleep(delay)
            msg = dnsfilter._read_tcp(conn)
            reply = self.reply(msg, kind, marker)
            conn.sendall(struct.pack(">H", len(reply)) + reply)

    def close(self):
        for sock in self.socks + self.held:
            sock.close()


@pytest.fixture
def udp():
    ups = Upstreams()
    yield ups
    ups.close()


def race(ups, servers, seconds=2.0, tcp=False):
    msg = query("good.test")
    started = time.monotonic()
    ask = dnsfilter.ask_tcp if tcp else dnsfilter.ask_udp
    reply = ask(msg, servers, ups.port, started + seconds)
    return reply, time.monotonic() - started


def test_a_silent_server_costs_nothing_when_another_answers(udp):
    servers = [udp.add("127.0.0.2", "silent"), udp.add("127.0.0.3", delay=0.05)]
    reply, took = race(udp, servers)
    assert reply.endswith(b"127.0.0.3") and took < 1.0   # one at a time, the silent one alone took 2 s


def test_a_server_failure_waits_for_a_real_answer(udp):
    servers = [udp.add("127.0.0.2", "servfail"), udp.add("127.0.0.3", delay=0.2)]
    reply, _took = race(udp, servers)
    assert reply.endswith(b"127.0.0.3") and reply[3] & 0x0F == 0


def test_only_failures_come_back_as_the_failure_at_once(udp):
    reply, took = race(udp, [udp.add("127.0.0.2", "servfail")])
    assert reply[3] & 0x0F == 2 and took < 1.0


def test_nobody_answering_ends_at_the_deadline(udp):
    reply, took = race(udp, [udp.add("127.0.0.2", "silent"), udp.add("127.0.0.3", "silent")], seconds=0.3)
    assert reply is None and 0.25 < took < 1.0


def test_a_server_with_nothing_listening_drops_out_at_once(udp):
    servers = [udp.add("127.0.0.3", delay=0.05), "127.0.0.4"]   # nothing on 127.0.0.4: "port unreachable"
    reply, took = race(udp, servers)
    assert reply.endswith(b"127.0.0.3") and took < 1.0
    reply, took = race(udp, ["127.0.0.4"])
    assert reply is None and took < 1.0


def test_the_tcp_race_skips_a_silent_server():
    tcp = Upstreams(tcp=True)
    try:
        servers = [tcp.add("127.0.0.2", "silent"), tcp.add("127.0.0.3", delay=0.05)]
        reply, took = race(tcp, servers, tcp=True)
        assert reply.endswith(b"127.0.0.3") and took < 1.0
    finally:
        tcp.close()


def test_a_lookup_waits_at_most_the_timeout_for_all_servers_together(udp, monkeypatch):
    monkeypatch.setattr(dnsfilter, "UPSTREAM_TIMEOUT", 0.3)
    server = dnsfilter.Server(lambda name: None, listen=[], port=0)
    server.upstreams = [udp.add("127.0.0.2", "silent"), udp.add("127.0.0.3", "silent"), udp.add("127.0.0.5", "silent")]
    server.upstream_port = udp.port
    started = time.monotonic()
    reply = server.answer(query("good.test"))
    took = time.monotonic() - started
    assert reply[3] & 0x0F == 2 and took < 0.8   # SERVFAIL after 1 timeout
