"""Tests for the supervisor's signing key at rest: supervisor_relay.protect_profile, and supervisor_requests with the
stored key at pairing and decision time. Windows DPAPI protects the key in config.db.approvals for the account that
stored it (the service in an installed Lockdown).
Reason: other local accounts can read config.db.approvals, and the raw key signs approvals that the paired desktop
accepts.
Defines: test functions and stored_key (the desktops are from tests/test_supervisor_requests.py)."""
import json
import sqlite3
import sys

import pytest

import supervisor_relay
from test_supervisor_requests import deliver_request, desktops  # noqa: F401 (desktops: the pytest fixture)

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows only")


def stored_key(desktop):
    db = sqlite3.connect(desktop.inbox.path)
    try:
        row = db.execute("SELECT profile FROM pairs WHERE role='supervisor'").fetchone()
    finally:
        db.close()
    return json.loads(row[0]).get("signing_key")


def approve(requester, supervisor):
    request_id = deliver_request(requester, supervisor)
    supervisor.inbox.decide(request_id, "approved")
    supervisor.inbox.tick()
    requester.inbox.tick()


@windows_only
def test_a_new_pairing_keeps_its_signing_key_protected_and_its_approvals_still_count(desktops):
    _relay, requester, supervisor, _invitation = desktops
    key = stored_key(supervisor)
    assert key.startswith("dpapi:")
    approve(requester, supervisor)
    assert requester.applied == [{"scope": "local"}]


@windows_only
def test_a_pairing_from_before_gets_its_key_protected_at_its_next_decision(desktops):
    _relay, requester, supervisor, _invitation = desktops
    db = sqlite3.connect(supervisor.inbox.path)
    try:
        with db:                                     # (the stored key as an older Lockdown left it: raw)
            row = db.execute("SELECT id, profile FROM pairs WHERE role='supervisor'").fetchone()
            raw = supervisor_relay._signing_key(json.loads(row[1]))
            plain = {**json.loads(row[1]), "signing_key": supervisor_relay._encode(raw)}
            db.execute("UPDATE pairs SET profile=? WHERE id=?", (json.dumps(plain), row[0]))
    finally:
        db.close()
    assert stored_key(supervisor) == plain["signing_key"] and not plain["signing_key"].startswith("dpapi:")
    approve(requester, supervisor)
    assert requester.applied == [{"scope": "local"}] and stored_key(supervisor).startswith("dpapi:")


@windows_only
def test_a_protected_key_signs_only_where_it_can_be_read():
    supervisor, invitation = supervisor_relay.generate_pair()
    requester = supervisor_relay.load_pair(invitation)
    protected = supervisor_relay.protect_profile(supervisor)
    assert protected["signing_key"].startswith("dpapi:") and supervisor["signing_key"] not in protected["signing_key"]
    assert supervisor_relay.protect_profile(protected) is protected                # (protected only once)
    message = {"v": 1, "id": "a" * 32, "decision": "approved"}
    packet = supervisor_relay.seal(protected, "decision", message)
    assert supervisor_relay.open_message(requester, "decision", packet) == message
    broken = {**protected, "signing_key": protected["signing_key"][:-8] + "AAAAAAA="}
    with pytest.raises(ValueError, match="can't be read by this Windows account"):
        supervisor_relay.seal(broken, "decision", message)
