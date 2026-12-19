import io
import json
from email.message import Message
from urllib import response

import pytest
from cryptography.fernet import Fernet

import supervisor_relay as relay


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
    with pytest.raises(OSError, match="unavailable"):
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
    with pytest.raises(OSError, match="too much data"):
        transport.poll([relay.topic(requester, "request")])
    assert sent == [33]
