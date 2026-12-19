"""Pairing and encrypted messages for Lockdown's online supervisor approvals."""
import base64
import json
import re
import secrets
from http.client import HTTPException
from urllib import error, request

from cryptography.exceptions import InvalidSignature
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey


_ENDPOINT = "https://ntfy.sh"
_INVITATION_PREFIX = "lockdown-approval-v1."
_PAIR_ID = re.compile(r"[0-9a-f]{32}")
_TOPIC = re.compile(r"lockdown-[rd]-[0-9a-f]{48}")
_BASE64 = re.compile(r"[A-Za-z0-9_-]+={0,2}")
_PAIR_FIELDS = {"id", "request_topic", "decision_topic", "encryption_key", "verification_key"}
_SENDERS = {"request": "requester", "decision": "supervisor"}
_RECIPIENTS = {"request": "supervisor", "decision": "requester"}
_SIGNATURE_SIZE = 64
_MAX_MESSAGE = 4096
_MAX_RESPONSE = 2 * 1024 * 1024
_POLL_BATCH = 10
_TIMEOUT = 5


def _pack(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def _reject_constant(_):
    raise ValueError("Invalid JSON constant.")


def _unpack(value):
    return json.loads(value.decode("utf-8"), parse_constant=_reject_constant)


def _encode(value):
    return base64.urlsafe_b64encode(value).decode("ascii")


def _decode(value):
    if not isinstance(value, str) or not _BASE64.fullmatch(value):
        raise ValueError("Invalid base64 value.")
    decoded = base64.b64decode(value, altchars=b"-_", validate=True)
    if _encode(decoded) != value:
        raise ValueError("Invalid base64 value.")
    return decoded


def _key_bytes(value):
    raw = _decode(value)
    if len(raw) != 32:
        raise ValueError("Invalid pairing key.")
    return raw


def _relay_topic(value):
    if not isinstance(value, str) or not _TOPIC.fullmatch(value):
        raise ValueError("Invalid approval relay topic.")
    return value


def generate_pair() -> tuple[dict, str]:
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    public_fields = {
        "id": secrets.token_hex(16),
        "request_topic": "lockdown-r-" + secrets.token_hex(24),
        "decision_topic": "lockdown-d-" + secrets.token_hex(24),
        "encryption_key": Fernet.generate_key().decode("ascii"),
        "verification_key": _encode(public),
    }
    invitation = _INVITATION_PREFIX + _encode(_pack(public_fields))
    private_bytes = private.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    return {**public_fields, "role": "supervisor", "signing_key": _encode(private_bytes)}, invitation


def load_pair(invitation) -> dict:
    if not isinstance(invitation, str) or len(invitation) > 1024:
        raise ValueError("Invalid Lockdown pairing invitation.")
    invitation = invitation.strip()
    if not invitation.startswith(_INVITATION_PREFIX):
        raise ValueError("Invalid Lockdown pairing invitation.")
    try:
        profile = _unpack(_decode(invitation[len(_INVITATION_PREFIX):]))
        if not isinstance(profile, dict) or profile.keys() != _PAIR_FIELDS:
            raise ValueError
        if not isinstance(profile["id"], str) or not _PAIR_ID.fullmatch(profile["id"]):
            raise ValueError
        if not topic(profile, "request").startswith("lockdown-r-"):
            raise ValueError
        if not topic(profile, "decision").startswith("lockdown-d-"):
            raise ValueError
        _key_bytes(profile["encryption_key"])
        _key_bytes(profile["verification_key"])
    except (ValueError, RecursionError):
        raise ValueError("Invalid Lockdown pairing invitation.") from None
    return {**profile, "role": "requester"}


def topic(profile, kind) -> str:
    if kind not in ("request", "decision"):
        raise ValueError("Invalid approval message kind.")
    return _relay_topic(profile.get(kind + "_topic"))


def seal(profile, kind, message: dict) -> str:
    if kind not in ("request", "decision") or profile.get("role") != _SENDERS[kind]:
        raise ValueError("This pairing cannot send that approval message.")
    if not isinstance(message, dict):
        raise ValueError("Invalid approval message.")
    body = _pack([1, profile["id"], kind, message])
    if kind == "decision":
        private = Ed25519PrivateKey.from_private_bytes(_key_bytes(profile.get("signing_key")))
        body = private.sign(body) + body
    ciphertext = Fernet(profile["encryption_key"]).encrypt(body)
    if len(ciphertext) > _MAX_MESSAGE:
        raise ValueError("The approval message is too large.")
    return ciphertext.decode("ascii")


def open_message(profile, kind, ciphertext) -> dict:
    if kind not in ("request", "decision") or profile.get("role") != _RECIPIENTS[kind]:
        raise ValueError("This pairing cannot receive that approval message.")
    if not isinstance(ciphertext, str) or len(ciphertext) > _MAX_MESSAGE or not _BASE64.fullmatch(ciphertext):
        raise ValueError("Invalid approval message.")
    try:
        body = Fernet(profile["encryption_key"]).decrypt(ciphertext.encode("ascii"))
        if kind == "decision":
            signature, body = body[:_SIGNATURE_SIZE], body[_SIGNATURE_SIZE:]
            public = Ed25519PublicKey.from_public_bytes(_key_bytes(profile["verification_key"]))
            public.verify(signature, body)
        envelope = _unpack(body)
        if (not isinstance(envelope, list) or len(envelope) != 4
                or envelope[:3] != [1, profile["id"], kind] or not isinstance(envelope[3], dict)):
            raise ValueError
        return envelope[3]
    except (InvalidToken, InvalidSignature, ValueError, RecursionError):
        raise ValueError("Invalid approval message.") from None


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Relay:
    def __init__(self):
        self._opener = request.build_opener(_NoRedirect())

    def _exchange(self, req, read_body=False):
        try:
            with self._opener.open(req, timeout=_TIMEOUT) as response:
                body = response.read(_MAX_RESPONSE + 1) if read_body else b""
        except error.HTTPError as exc:
            exc.close()
            raise OSError("The approval relay is unavailable.") from None
        except (OSError, HTTPException, ValueError):
            raise OSError("The approval relay is unavailable.") from None
        if len(body) > _MAX_RESPONSE:
            raise OSError("The approval relay returned too much data.")
        return body

    def publish(self, topic, message: str):
        topic = _relay_topic(topic)
        if not isinstance(message, str) or len(message) > _MAX_MESSAGE or not _BASE64.fullmatch(message):
            raise ValueError("Invalid approval relay message.")
        req = request.Request(
            _ENDPOINT + "/" + topic, data=message.encode("ascii"), headers={"Content-Type": "text/plain"}
        )
        self._exchange(req)

    def poll(self, topics: list[str]) -> list[tuple[str, str]]:
        topics = list(dict.fromkeys(_relay_topic(value) for value in topics))
        messages = []
        for offset in range(0, len(topics), _POLL_BATCH):
            batch = topics[offset:offset + _POLL_BATCH]
            req = request.Request(_ENDPOINT + "/" + ",".join(batch) + "/json?poll=1&since=all")
            for line in self._exchange(req, read_body=True).splitlines():
                try:
                    event = _unpack(line)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(event, dict) or event.get("event") != "message":
                    continue
                name, message = event.get("topic"), event.get("message")
                if (name in batch and isinstance(message, str) and len(message) <= _MAX_MESSAGE
                        and _BASE64.fullmatch(message)):
                    messages.append((name, message))
        return messages
