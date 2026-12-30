"""Lockdown's DNS filter: a small DNS server on 127.0.0.1:53 and [::1]:53 (UDP and TCP).

Reason: the protection lists have millions of domains, too many for the hosts file. A blocked name gets 127.0.0.1 and
::1, and the blocked-visit listener shows the list. Other names are forwarded to all DNS servers of the network in
parallel, and the first conclusive answer is passed back. blocker/dns_adapters.py sets the filter in Windows.
Globals: LISTEN, FILTER_V4, FILTER_V6, BLOCKED_V4, BLOCKED_V6, UPSTREAM_TIMEOUT, BLOCK_TTL, TYPE_A, TYPE_AAAA,
question, blocked_reply, query, records, renamed_reply, failure_reply, Server, ask_udp, ask_tcp
Standard library only (runs in the service)."""
import queue
import selectors
import socket
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor

LISTEN = [("127.0.0.1", socket.AF_INET), ("::1", socket.AF_INET6)]
FILTER_V4, FILTER_V6 = "127.0.0.1", "::1"
BLOCKED_V4, BLOCKED_V6 = "127.0.0.1", "::1"   # a blocked name's addresses: the blocked-visit listener
UPSTREAM_TIMEOUT = 2.0   # seconds for the whole race across every upstream server
BLOCK_TTL = 10   # seconds a client may cache "this is blocked" - short, so allowing a site takes effect at once
TYPE_A, TYPE_AAAA = 1, 28


# ---------- DNS messages ----------

def question(msg: bytes) -> tuple[str, int, int] | None:
    """(name, type, end of the question) of a query, or None if it can't be read."""
    if len(msg) < 12 or struct.unpack(">H", msg[4:6])[0] != 1:
        return None
    labels, i = [], 12
    while i < len(msg):
        n = msg[i]
        if n == 0:
            if i + 5 > len(msg):
                return None
            return ".".join(labels).lower(), struct.unpack(">H", msg[i + 1:i + 3])[0], i + 5
        if n & 0xC0 or i + 1 + n > len(msg):
            return None
        labels.append(msg[i + 1:i + 1 + n].decode("ascii", errors="replace"))
        i += 1 + n
    return None


def blocked_reply(msg: bytes, qtype: int, end: int) -> bytes:
    """Answer: 127.0.0.1 for an A query and ::1 for an AAAA query (both the blocked-visit listener), an empty (but
    successful) answer for anything else."""
    flags = 0x8180 | (struct.unpack(">H", msg[2:4])[0] & 0x0100)   # response, recursion available, copy RD
    address = {TYPE_A: socket.inet_pton(socket.AF_INET, BLOCKED_V4),
               TYPE_AAAA: socket.inet_pton(socket.AF_INET6, BLOCKED_V6)}.get(qtype)
    answer = b"" if address is None else struct.pack(">HHHIH", 0xC00C, qtype, 1, BLOCK_TTL, len(address)) + address
    return msg[:2] + struct.pack(">HHHHH", flags, 1, 1 if answer else 0, 0, 0) + msg[12:end] + answer


def query(name: str, qtype: int, qid: bytes) -> bytes:
    labels = b"".join(bytes([len(p)]) + p.encode("ascii") for p in name.split("."))
    return qid + struct.pack(">HHHHH", 0x0100, 1, 0, 0, 0) + labels + b"\0" + struct.pack(">HH", qtype, 1)


def _skip_name(msg: bytes, i: int) -> int:
    while msg[i]:
        if msg[i] & 0xC0:
            return i + 2
        i += 1 + msg[i]
    return i + 1


def records(reply: bytes, qtype: int) -> list[tuple[int, bytes]]:
    """(ttl, data) of the answer records of type `qtype` in a DNS reply."""
    count = struct.unpack(">H", reply[6:8])[0]
    i = _skip_name(reply, 12) + 4
    out = []
    for _ in range(count):
        i = _skip_name(reply, i)
        rtype, _cls, ttl, length = struct.unpack(">HHIH", reply[i:i + 10])
        if rtype == qtype:
            out.append((ttl, reply[i + 10:i + 10 + length]))
        i += 10 + length
    return out


def renamed_reply(msg: bytes, qtype: int, end: int, found: list[tuple[int, bytes]]) -> bytes:
    """Answer the question in `msg` with these A / AAAA records (as if they were the asked name's own)."""
    flags = 0x8180 | (struct.unpack(">H", msg[2:4])[0] & 0x0100)
    answers = b"".join(struct.pack(">HHHIH", 0xC00C, qtype, 1, ttl, len(data)) + data for ttl, data in found)
    return msg[:2] + struct.pack(">HHHHH", flags, 1, len(found), 0, 0) + msg[12:end] + answers


def failure_reply(msg: bytes) -> bytes:
    """SERVFAIL - no network DNS server answered."""
    return msg[:2] + struct.pack(">H", 0x8182) + msg[4:6] + b"\0" * 6 + msg[12:]


# ---------- asking the network's DNS servers ----------

def _answers(reply: bytes, msg: bytes) -> bool:
    """A response to this query (same id, response bit set)."""
    return len(reply) >= 12 and reply[:2] == msg[:2] and bool(reply[2] & 0x80)


def _settles(reply: bytes) -> bool:
    """An answer or "no such name". A server failure or refusal waits for the other servers."""
    return (reply[3] & 0x0F) in (0, 3)


def _socket(server: str, kind: int) -> socket.socket:
    return socket.socket(socket.AF_INET6 if ":" in server else socket.AF_INET, kind)


def ask_udp(msg: bytes, servers: list[str], port: int, deadline: float) -> bytes | None:
    """Send the query to all servers in parallel and return the first conclusive reply. A failure or refusal is
    returned only without a better reply before the deadline. None without any reply."""
    selector, fallback = selectors.DefaultSelector(), None
    try:
        for server in servers:
            try:
                sock = _socket(server, socket.SOCK_DGRAM)
            except OSError:
                continue
            try:
                sock.setblocking(False)
                sock.connect((server, port))   # a connected socket hears only this server, and its "port unreachable"
                sock.send(msg)
            except OSError:
                sock.close()
                continue
            selector.register(sock, selectors.EVENT_READ)
        while selector.get_map() and (left := deadline - time.monotonic()) > 0:
            for key, _events in selector.select(left):
                sock = key.fileobj
                try:
                    reply = sock.recv(65535)
                except BlockingIOError:
                    continue
                except OSError:   # nothing listens at that server (ICMP port unreachable)
                    reply = b""
                if reply and not _answers(reply, msg):
                    continue   # a stray datagram (still waiting for this server)
                if reply and _settles(reply):
                    return reply
                fallback = fallback or reply or None
                selector.unregister(sock)
                sock.close()
        return fallback
    finally:
        for key in list(selector.get_map().values()):
            key.fileobj.close()
        selector.close()


def ask_tcp(msg: bytes, servers: list[str], port: int, deadline: float) -> bytes | None:
    """The same race over TCP (clients switch to TCP when a UDP answer is too big): one thread per server."""
    replies = queue.Queue()

    def ask(server):
        reply = b""
        try:
            with _socket(server, socket.SOCK_STREAM) as s:
                s.settimeout(max(0.01, deadline - time.monotonic()))
                s.connect((server, port))
                s.sendall(struct.pack(">H", len(msg)) + msg)
                reply = _read_tcp(s)
        except (OSError, ValueError):
            pass
        replies.put(reply)

    for server in servers:
        threading.Thread(target=ask, args=(server,), daemon=True).start()
    fallback = None
    for _server in servers:
        try:
            reply = replies.get(timeout=max(0.0, deadline - time.monotonic()))
        except queue.Empty:
            break
        if _answers(reply, msg):
            if _settles(reply):
                return reply
            fallback = fallback or reply
    return fallback


def _read_tcp(s) -> bytes:
    def exactly(n):
        data = b""
        while len(data) < n:
            chunk = s.recv(n - len(data))
            if not chunk:
                raise ValueError("connection closed")
            data += chunk
        return data
    return exactly(struct.unpack(">H", exactly(2))[0])


# ---------- the server ----------

class Server:
    """blocked(name) -> truthy if the name is on a list; safe(name) -> the "safe" name to answer with instead, or
    None. `upstreams`: the network's DNS servers (set by the service from blocker/dns_adapters.py)."""

    def __init__(self, blocked, log=None, listen=LISTEN, port=53, safe=lambda name: None):
        self.blocked, self.log, self.listen, self.port, self.safe = blocked, log, listen, port, safe
        self.upstreams: list[str] = []
        self.upstream_port = 53
        self.pool = ThreadPoolExecutor(max_workers=32)
        self.on_block = None
        self.sockets = []
        self.threads: list[threading.Thread] = []
        self.stopped = threading.Event()

    def start(self):
        """Bind every address first (raises OSError if port 53 is taken), then serve in background threads."""
        sockets = []
        try:
            for host, family in self.listen:
                for target, socktype in ((self._serve_udp, socket.SOCK_DGRAM), (self._serve_tcp, socket.SOCK_STREAM)):
                    sock = socket.socket(family, socktype)
                    sockets.append((target, sock))
                    sock.bind((host, self.port))
                    if socktype == socket.SOCK_STREAM:
                        sock.listen(16)
                    sock.settimeout(0.5)
        except OSError:
            for _, sock in sockets:
                sock.close()
            raise
        self.sockets = [sock for _, sock in sockets]
        self.threads = [threading.Thread(target=target, args=(sock,), daemon=True) for target, sock in sockets]
        for thread in self.threads:
            thread.start()

    def close(self):
        self.stopped.set()
        for sock in self.sockets:
            sock.close()
        self.pool.shutdown(wait=False, cancel_futures=True)

    def serving(self) -> bool:
        """Every listening thread is alive and the server isn't closed (the DNS lock follows this)."""
        return not self.stopped.is_set() and bool(self.threads) and all(t.is_alive() for t in self.threads)

    def answer(self, msg: bytes, tcp: bool = False) -> bytes | None:
        q = question(msg)
        if q and (category := self.blocked(q[0])):
            reply = blocked_reply(msg, q[1], q[2])
            if self.on_block:
                self.on_block(q[0], category)
            return reply
        target = q and self.safe(q[0])
        if target:
            name, qtype, end = q
            if qtype not in (TYPE_A, TYPE_AAAA):   # e.g. HTTPS records could hint the normal addresses: none
                return blocked_reply(msg, qtype, end)
            reply = self._forward(query(target, qtype, msg[:2]), tcp)
            if reply[3] & 0x0F:   # the network's DNS failed: say so (not "no addresses")
                return failure_reply(msg)
            try:
                return renamed_reply(msg, qtype, end, records(reply, qtype))
            except (struct.error, IndexError):
                return failure_reply(msg)
        return self._forward(msg, tcp)

    def _forward(self, msg: bytes, tcp: bool) -> bytes:
        deadline = time.monotonic() + UPSTREAM_TIMEOUT
        ask = ask_tcp if tcp else ask_udp
        return ask(msg, list(self.upstreams), self.upstream_port, deadline) or failure_reply(msg)

    def _serve_udp(self, sock):
        while not self.stopped.is_set():
            try:
                msg, addr = sock.recvfrom(65535)
            except OSError:   # e.g. "connection reset" after a reply to a client that gave up
                continue
            if not self.stopped.is_set():
                self.pool.submit(self._reply_udp, sock, msg, addr)

    def _reply_udp(self, sock, msg, addr):
        try:
            reply = self.answer(msg)
            if reply:
                sock.sendto(reply, addr)
        except Exception:
            if self.log:
                self.log.exception("DNS filter: answering a query failed")

    def _serve_tcp(self, sock):
        while not self.stopped.is_set():
            try:
                conn, _ = sock.accept()
            except OSError:
                continue
            if self.stopped.is_set():
                conn.close()
            else:
                self.pool.submit(self._reply_tcp, conn)

    def _reply_tcp(self, conn):
        with conn:
            try:
                conn.settimeout(5)
                msg = _read_tcp(conn)
                reply = self.answer(msg, tcp=True)
                conn.sendall(struct.pack(">H", len(reply)) + reply)
            except (OSError, ValueError):
                pass
