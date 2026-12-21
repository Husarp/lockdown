import io
import json
import threading
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib import response

import pytest
from cryptography.fernet import Fernet

import supervisor_relay as relay


@pytest.fixture(autouse=True)
def clear_relay_configuration(monkeypatch):
    monkeypatch.delenv(relay._RELAY_URL, raising=False)
    monkeypatch.delenv(relay._RELAY_TOKEN, raising=False)


@pytest.fixture
def profiles():
    supervisor, invitation = relay.generate_pair()
    return supervisor, relay.load_pair(invitation)


def test_pair_invitation_and_round_trip(profiles):
    supervisor, requester = json.loads(json.dumps(profiles))
    assert supervisor["id"] == requester["id"]
    assert set(supervisor) - set(requester) == {"signing_key"}
    assert relay.topic(supervisor, "request") == relay.topic(requester, "request")
    assert relay.topic(supervisor, "decision") == relay.topic(requester, "decision")
    assert relay.topic(requester, "request") != relay.topic(requester, "decision")

    for kind, sender, recipient in (("request", requester, supervisor), ("decision", supervisor, requester)):
        message = {"text": "Add 10 minutes for książki"}
        ciphertext = relay.seal(sender, kind, message)
        assert message["text"] not in ciphertext
        assert relay.open_message(recipient, kind, ciphertext) == message
        with pytest.raises(ValueError):
            relay.seal(recipient, kind, message)
        with pytest.raises(ValueError):
            relay.open_message(sender, kind, ciphertext)


def test_decision_requires_supervisor_signature(profiles):
    supervisor, requester = profiles
    valid = relay.seal(supervisor, "decision", {"decision": "declined"})
    cipher = Fernet(requester["encryption_key"])
    decoded = cipher.decrypt(valid.encode("ascii"))
    modified = cipher.encrypt(decoded.replace(b"declined", b"approved")).decode("ascii")
    with pytest.raises(ValueError):
        relay.open_message(requester, "decision", modified)


def test_request_cannot_be_read_as_a_decision_or_on_another_pair(profiles):
    supervisor, requester = profiles
    ciphertext = relay.seal(requester, "request", {"id": "request-1"})
    other_supervisor, _ = relay.generate_pair()
    with pytest.raises(ValueError):
        relay.open_message(requester, "decision", ciphertext)
    with pytest.raises(ValueError):
        relay.open_message(other_supervisor, "request", ciphertext)
    with pytest.raises(ValueError):
        relay.open_message(supervisor, "request", ciphertext[:-10])
    with pytest.raises(ValueError, match="too large"):
        relay.seal(requester, "request", {"comment": "x" * 4096})


@pytest.mark.parametrize("invitation", ["", [], "lockdown-approval-v1.@@@@", "lockdown-approval-v1.e30="])
def test_rejects_malformed_invitation(invitation):
    with pytest.raises(ValueError, match="pairing invitation"):
        relay.load_pair(invitation)


def test_poll_and_publish_use_the_fixed_https_host(monkeypatch, profiles):
    monkeypatch.setenv(relay._RELAY_TOKEN, "not-for-ntfy")
    _, requester = profiles
    transport = relay.Relay()
    topic = relay.topic(requester, "request")
    other = relay.topic(requester, "decision")
    ciphertext = relay.seal(requester, "request", {"v": 1})
    lines = [
        {"event": "open", "topic": topic},
        {"event": "message", "topic": "unrequested", "message": ciphertext},
        {"event": "message", "topic": topic, "message": ciphertext},
        {"event": "message", "topic": topic, "message": "bad relay message"},
    ]
    body = b"invalid json\n" + "\n".join(json.dumps(line) for line in lines).encode("utf-8")
    sent = []

    def open_request(req, timeout):
        assert not req.has_header("Authorization")
        sent.append((req.get_method(), req.full_url, req.data))
        return io.BytesIO(body)

    monkeypatch.setattr(transport._opener, "open", open_request)
    with pytest.raises(ValueError, match="Invalid approval relay topic"):
        transport.poll([topic, "ntfy.sh@elsewhere/path"])
    assert not sent
    transport.publish(topic, ciphertext)
    assert transport.poll([topic, other, topic]) == [(topic, ciphertext)]
    assert sent == [
        ("POST", "https://ntfy.sh/" + topic, ciphertext.encode("ascii")),
        ("GET", "https://ntfy.sh/" + topic + "," + other + "/json?poll=1&since=all", None),
    ]


def test_transport_rejects_redirect(monkeypatch, profiles):
    _, requester = profiles
    transport = relay.Relay()
    visited = []

    def https_open(self, req):
        visited.append(req.full_url)
        headers = Message()
        headers["Location"] = "https://elsewhere.invalid/receiver"
        result = response.addinfourl(io.BytesIO(), headers, req.full_url, 302)
        result.msg = "Found"
        return result

    monkeypatch.setattr(relay.request.HTTPSHandler, "https_open", https_open)
    topic = relay.topic(requester, "request")
    with pytest.raises(relay.RelayError, match="HTTP 302"):
        transport.poll([topic])
    assert visited == ["https://ntfy.sh/" + topic + "/json?poll=1&since=all"]


def test_transport_bounds_response(monkeypatch, profiles):
    _, requester = profiles
    monkeypatch.setattr(relay, "_MAX_RESPONSE", 32)
    transport = relay.Relay()
    sent = []

    class Oversized(io.BytesIO):
        def read(self, size):
            sent.append(size)
            return super().read(size)

    monkeypatch.setattr(transport._opener, "open", lambda *args, **kwargs: Oversized(b"x" * 100))
    with pytest.raises(relay.RelayError, match="unexpected response"):
        transport.poll([relay.topic(requester, "request")])
    assert sent == [33]


def test_cloudflare_http_contract_and_batches(monkeypatch):
    auth = "Bearer test-relay-token"
    topics = [f"lockdown-r-{number:048x}" for number in range(11)]
    message = "a" * 4096
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            assert self.headers["User-Agent"] == f"Lockdown/{relay.VERSION}"
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, self.headers["Authorization"], self.headers["Content-Type"], payload))
            if self.path.endswith("/publish"):
                self.send_response(204)
                self.end_headers()
                return
            batch = payload["topics"]
            body = json.dumps({"messages": [
                {"topic": batch[0], "message": message},
                {"topic": "wrong-topic", "message": message},
                {"topic": batch[0], "message": message + "x"},
            ]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        host, port = server.server_address
        monkeypatch.setenv(relay._RELAY_URL, f"http://{host}:{port}/")
        monkeypatch.setenv(relay._RELAY_TOKEN, "test-relay-token")
        monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
        monkeypatch.setenv("no_proxy", "")
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            transport = relay.Relay()
            transport.publish(topics[0], message)
            transport.publish(topics[0], message)
            assert transport.poll([*topics, topics[0]]) == [(topics[0], message), (topics[10], message)]
        finally:
            server.shutdown()
            thread.join()

    published = ("/v1/lockdown/publish", auth, "application/json", {"topic": topics[0], "message": message})
    assert requests == [
        published, published,
        ("/v1/lockdown/poll", auth, "application/json", {"topics": topics[:10]}),
        ("/v1/lockdown/poll", auth, "application/json", {"topics": topics[10:]}),
    ]


@pytest.mark.parametrize("value", [
    "", " https://worker.example", "https://worker.example\n", "http://worker.example",
    "https://user@worker.example", "https://worker.example/prefix", "https://worker.example?",
    "https://worker.example/#", "https://worker.example:65536", "https://worker.example:0",
    "https://worker.example\\other.example", "http://127.0.0.1.evil.invalid", "https://ntfy.sh:443",
])
def test_cloudflare_rejects_bad_origins(monkeypatch, value):
    monkeypatch.setenv(relay._RELAY_URL, value)
    monkeypatch.setenv(relay._RELAY_TOKEN, "test-relay-token")
    with pytest.raises(ValueError, match=relay._RELAY_URL):
        relay.Relay()


@pytest.mark.parametrize("token", [None, "", "secret value", "secret\r\nvalue", "śecret"])
def test_cloudflare_requires_a_valid_token(monkeypatch, token):
    monkeypatch.setenv(relay._RELAY_URL, "https://worker.example")
    if token is not None:
        monkeypatch.setenv(relay._RELAY_TOKEN, token)
    with pytest.raises(ValueError, match=relay._RELAY_TOKEN) as caught:
        relay.Relay()
    if token:
        assert token not in str(caught.value)


def test_cloudflare_redirect_does_not_forward_authorization(monkeypatch):
    monkeypatch.setenv(relay._RELAY_URL, "https://worker.example")
    monkeypatch.setenv(relay._RELAY_TOKEN, "test-relay-token")
    visited = []

    def https_open(self, req):
        visited.append((req.full_url, req.get_header("Authorization")))
        headers = Message()
        headers["Location"] = "https://elsewhere.invalid/receiver"
        result = response.addinfourl(io.BytesIO(), headers, req.full_url, 307)
        result.msg = "Temporary Redirect"
        return result

    monkeypatch.setattr(relay.request.HTTPSHandler, "https_open", https_open)
    with pytest.raises(relay.RelayError, match="HTTP 307"):
        relay.Relay().publish("lockdown-r-" + "0" * 48, "packet")
    assert visited == [("https://worker.example/v1/lockdown/publish", "Bearer test-relay-token")]


def test_cloudflare_rejects_bad_poll_responses_and_wrong_publish_status(monkeypatch):
    monkeypatch.setenv(relay._RELAY_URL, "https://worker.example")
    monkeypatch.setenv(relay._RELAY_TOKEN, "test-relay-token")
    transport = relay.Relay()
    topic = "lockdown-r-" + "0" * 48
    message = {"topic": topic, "message": "packet"}
    replies = iter([
        (200, b""), (200, b'{"messages": null}'),
        (200, json.dumps({"messages": [message] * 32}).encode()),
        (200, json.dumps({"messages": [message] * 33}).encode()),
        (201, b'{"messages": []}'),
    ])

    def open_request(req, timeout):
        status, body = next(replies)
        return response.addinfourl(io.BytesIO(body), Message(), req.full_url, status)

    monkeypatch.setattr(transport._opener, "open", open_request)
    with pytest.raises(relay.RelayError, match="unexpected response"):
        transport.publish(topic, "packet")
    with pytest.raises(relay.RelayError, match="unexpected response"):
        transport.poll([topic])
    assert transport.poll([topic]) == [(topic, "packet")] * 32
    with pytest.raises(relay.RelayError, match="unexpected response"):
        transport.poll([topic])
    with pytest.raises(relay.RelayError, match="unexpected response"):
        transport.poll([topic])
