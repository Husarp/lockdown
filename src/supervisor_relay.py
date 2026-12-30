"""Pairing and encrypted messages for Lockdown's online supervisor approvals."""
import base64
import hashlib
import json
import os
import re
import secrets
from http.client import HTTPException
from urllib import error, parse, request

from approval_reports import RelayError
from version import VERSION
from cryptography.exceptions import InvalidSignature
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey


_ENDPOINT = "https://ntfy.sh"
_CLOUDFLARE_ENDPOINT = "https://app-relay-lockdown.small-app-relay-90dc22b9.workers.dev"
_RELAY_URL = "LOCKDOWN_APPROVAL_RELAY_URL"
_RELAY_TOKEN = "LOCKDOWN_APPROVAL_RELAY_TOKEN"
_DNS_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_ORIGIN = re.compile(rf"https?://(?:{_DNS_LABEL}(?:\.{_DNS_LABEL})*|\[[0-9a-f:.]+\])(?::[0-9]{{1,5}})?/?",
                     re.ASCII | re.IGNORECASE)
_BEARER = re.compile(r"[A-Za-z0-9._~+/-]+={0,}")
_INVITATION_PREFIX = "lockdown-approval-v1."
_CLOUDFLARE_INVITATION = "lockdown-approval-v2."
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
_MAX_PER_TOPIC = 32
_TIMEOUT = 5
_PROTECTED = "dpapi:"                # a signing key protected with Windows DPAPI for the account that stored it
_ENTROPY = b"Lockdown supervisor signing key"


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


def protect_profile(profile: dict) -> dict:
    """`profile` with its signing key protected for this Windows account (DPAPI): another account on this PC can't
    read it back. A key protected already, a profile without one, or a PC without DPAPI gives `profile` itself."""
    key = profile.get("signing_key")
    if not isinstance(key, str) or key.startswith(_PROTECTED):
        return profile
    try:
        import win32crypt
    except ImportError:
        return profile
    blob = win32crypt.CryptProtectData(key.encode("ascii"), None, _ENTROPY, None, None, 0x1)  # CRYPTPROTECT_UI_FORBIDDEN
    return {**profile, "signing_key": _PROTECTED + _encode(blob)}


def _signing_key(profile) -> bytes:
    value = profile.get("signing_key")
    if isinstance(value, str) and value.startswith(_PROTECTED):
        import pywintypes
        import win32crypt
        try:
            value = win32crypt.CryptUnprotectData(_decode(value[len(_PROTECTED):]), _ENTROPY, None, None, 0x1)[1]
            value = value.decode("ascii")
        except (pywintypes.error, ValueError, UnicodeError):
            raise ValueError("The signing key of this pairing can't be read by this Windows account.") from None
    return _key_bytes(value)


def new_cloudflare_pair(transport):
    profile, _invitation = generate_pair()
    supervisor, requester = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    transport.enroll(profile["id"], supervisor, requester)
    invitation = {key: profile[key] for key in _PAIR_FIELDS}
    invitation["relay_access"] = requester
    profile["relay_access"] = supervisor
    return profile, _CLOUDFLARE_INVITATION + _encode(_pack(invitation))


def load_pair(invitation) -> dict:
    if not isinstance(invitation, str) or len(invitation) > 1024:
        raise ValueError("Invalid Lockdown pairing invitation.")
    invitation = invitation.strip()
    cloud = invitation.startswith(_CLOUDFLARE_INVITATION)
    prefix = _CLOUDFLARE_INVITATION if cloud else _INVITATION_PREFIX
    if not invitation.startswith(prefix):
        raise ValueError("Invalid Lockdown pairing invitation.")
    try:
        profile = _unpack(_decode(invitation[len(prefix):]))
        fields = _PAIR_FIELDS | {"relay_access"} if cloud else _PAIR_FIELDS
        if not isinstance(profile, dict) or profile.keys() != fields:
            raise ValueError
        if cloud and (not isinstance(profile["relay_access"], str)
                      or not re.fullmatch(r"[A-Za-z0-9_-]{43}", profile["relay_access"])):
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
        private = Ed25519PrivateKey.from_private_bytes(_signing_key(profile))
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


def _relay_origin(value):
    bad_url = f"{_RELAY_URL} must be a custom HTTPS origin or an HTTP loopback origin."
    if len(value) > 2048 or not _ORIGIN.fullmatch(value):
        raise ValueError(bad_url)
    try:
        origin = parse.urlsplit(value)
        port = origin.port
    except ValueError:
        raise ValueError(bad_url) from None
    host = origin.hostname
    loopback = host in {"127.0.0.1", "::1", "localhost"}
    if port == 0 or host == parse.urlsplit(_ENDPOINT).hostname or (origin.scheme == "http" and not loopback):
        raise ValueError(bad_url)
    return origin.scheme + "://" + origin.netloc


def _valid_relay_message(message):
    return isinstance(message, str) and len(message) <= _MAX_MESSAGE and bool(_BASE64.fullmatch(message))


class _HttpRelay:
    def _exchange(self, req, operation, read_body=False, status=None):
        try:
            with self._opener.open(req, timeout=_TIMEOUT) as response:
                if status is not None and response.getcode() != status:
                    raise RelayError(operation, "response")
                body = response.read(_MAX_RESPONSE + 1) if read_body else b""
        except error.HTTPError as exc:
            exc.close()
            if 300 <= exc.code <= 599:
                raise RelayError(operation, "http", exc.code) from None
            raise RelayError(operation, "response") from None
        except RelayError:
            raise
        except (OSError, HTTPException, ValueError):
            raise RelayError(operation, "network") from None
        if len(body) > _MAX_RESPONSE:
            raise RelayError(operation, "response")
        return body


class Relay(_HttpRelay):
    def __init__(self):
        configured_url = os.environ.get(_RELAY_URL)
        self._origin = _relay_origin(configured_url) if configured_url is not None else None
        self._headers = {"Content-Type": "application/json"}
        handlers = [_NoRedirect()]
        if self._origin:
            token = os.environ.get(_RELAY_TOKEN, "")
            if len(token) > 4096 or not _BEARER.fullmatch(token):
                raise ValueError(f"{_RELAY_TOKEN} must contain a valid bearer token when {_RELAY_URL} is set.")
            self._headers["Authorization"] = "Bearer " + token
            self._headers["User-Agent"] = f"Lockdown/{VERSION}"
            if self._origin.startswith("http:"):
                handlers.append(request.ProxyHandler({}))
        self._opener = request.build_opener(*handlers)

    @property
    def can_report(self):
        return self._origin is not None

    def publish(self, topic, message: str):
        topic = _relay_topic(topic)
        if not _valid_relay_message(message):
            raise ValueError("Invalid approval relay message.")
        if self._origin:
            self._post_json("publish", {"topic": topic, "message": message}, status=204)
            return
        req = request.Request(
            _ENDPOINT + "/" + topic, data=message.encode("ascii"), headers={"Content-Type": "text/plain"}
        )
        self._exchange(req, "publish")

    def send_report(self, report):
        if not self.can_report:
            raise RelayError("reports", "network")
        self._post_json("reports", report, status=204)

    def _post_json(self, method, data, status, read_body=False):
        req = request.Request(self._origin + "/v1/lockdown/" + method, data=_pack(data), headers=self._headers)
        return self._exchange(req, method, read_body=read_body, status=status)

    def _poll_json(self, batch):
        body = self._post_json("poll", {"topics": batch}, status=200, read_body=True)
        try:
            response = _unpack(body)
            events = response["messages"]
            if not isinstance(events, list):
                raise ValueError
        except (KeyError, TypeError, ValueError, RecursionError):
            raise RelayError("poll", "response") from None
        counts = dict.fromkeys(batch, 0)
        messages = []
        for event in events:
            if not isinstance(event, dict):
                continue
            name, message = event.get("topic"), event.get("message")
            if isinstance(name, str) and name in counts and _valid_relay_message(message):
                counts[name] += 1
                if counts[name] > _MAX_PER_TOPIC:
                    raise RelayError("poll", "response")
                messages.append((name, message))
        return messages


    def poll(self, topics: list[str]) -> list[tuple[str, str]]:
        topics = list(dict.fromkeys(_relay_topic(value) for value in topics))
        messages = []
        for offset in range(0, len(topics), _POLL_BATCH):
            batch = topics[offset:offset + _POLL_BATCH]
            if self._origin:
                messages.extend(self._poll_json(batch))
                continue
            req = request.Request(_ENDPOINT + "/" + ",".join(batch) + "/json?poll=1&since=all")
            for line in self._exchange(req, "poll", read_body=True).splitlines():
                try:
                    event = _unpack(line)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(event, dict) or event.get("event") != "message":
                    continue
                name, message = event.get("topic"), event.get("message")
                if name in batch and _valid_relay_message(message):
                    messages.append((name, message))
        return messages


class CloudflareRelay(_HttpRelay):
    """Public relay with separate, direction-scoped access for each paired desktop."""

    def __init__(self):
        self._opener = request.build_opener(_NoRedirect())

    def _scoped(self, operation, data, status=204, read_body=False):
        req = request.Request(_CLOUDFLARE_ENDPOINT + "/v2/lockdown/" + operation, data=_pack(data),
                              headers={"Content-Type": "application/json", "User-Agent": f"Lockdown/{VERSION}"})
        return self._exchange(req, operation, status=status, read_body=read_body)

    @staticmethod
    def _credentials(profile):
        return {"pair": profile["id"], "access": profile["relay_access"]}

    def enroll(self, pair, supervisor, requester):
        self._scoped("enroll", {"pair": pair, "supervisor": hashlib.sha256(supervisor.encode()).hexdigest(),
                                "requester": hashlib.sha256(requester.encode()).hexdigest()})

    def poll_pairs(self, profiles):
        credentials = [self._credentials(profile) for profile in profiles]
        messages, unavailable = [], []
        for offset in range(0, len(credentials), _POLL_BATCH):
            batch = credentials[offset:offset + _POLL_BATCH]
            counts = dict.fromkeys((item["pair"] for item in batch), 0)
            body = self._scoped("poll", {"pairs": batch}, status=200, read_body=True)
            try:
                data = _unpack(body)
                events, unavailable_pairs = data["messages"], data["unavailable"]
                if not isinstance(events, list) or not isinstance(unavailable_pairs, list):
                    raise ValueError
                if any(not isinstance(pair, str) or pair not in counts for pair in unavailable_pairs):
                    raise ValueError
                unavailable.extend(unavailable_pairs)
                for event in events:
                    pair, message = event["pair"], event["message"]
                    if not isinstance(pair, str) or pair not in counts or not _valid_relay_message(message):
                        raise ValueError
                    counts[pair] += 1
                    if counts[pair] > _MAX_PER_TOPIC:
                        raise ValueError
                    messages.append((pair, message))
            except (KeyError, TypeError, ValueError, RecursionError):
                raise RelayError("poll", "response") from None
        return messages, unavailable

    def publish_pair(self, profile, message):
        if not _valid_relay_message(message):
            raise ValueError("Invalid approval relay message.")
        self._scoped("publish", {**self._credentials(profile), "message": message})

    def report_pair(self, profile, report):
        self._scoped("reports", {**self._credentials(profile), "report": report})

    def report_application(self, report):
        self._scoped("app-reports", report)
