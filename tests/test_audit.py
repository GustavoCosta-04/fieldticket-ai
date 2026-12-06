"""C14 audit log: T-19 (NFR-16) tamper detection, plus append-only enforcement."""

import sqlite3

import pytest

from conftest import C8, TECH
from fieldticket.audit import GENESIS_HASH, AuditLog, _canonical, _event_hash, _sha256


@pytest.fixture
def log(conn):
    audit = AuditLog(conn)
    for i in range(5):
        audit.append(case_id="wo-1", event_type="test", actor=C8, payload={"n": i})
    return audit


def _drop_protection(conn):
    """Simulate an attacker with direct database file access."""
    conn.execute("DROP TRIGGER audit_no_update")
    conn.execute("DROP TRIGGER audit_no_delete")


def test_untouched_chain_verifies(log):
    assert log.verify() == []


def test_first_event_links_to_genesis(conn, log):
    first = conn.execute("SELECT prev_hash FROM audit_events ORDER BY seq LIMIT 1").fetchone()
    assert first["prev_hash"] == GENESIS_HASH


def test_application_cannot_update_audit_events(conn, log):
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("UPDATE audit_events SET payload = '{}' WHERE seq = 2")


def test_application_cannot_delete_audit_events(conn, log):
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("DELETE FROM audit_events WHERE seq = 2")


def test_T19_tampered_payload_is_detected(conn, log):
    _drop_protection(conn)
    conn.execute("""UPDATE audit_events SET payload = '{"n":999}' WHERE seq = 3""")
    problems = log.verify()
    assert any("seq=3" in p and "payload" in p for p in problems)


def test_T19_tampered_actor_is_detected(conn, log):
    _drop_protection(conn)
    conn.execute("UPDATE audit_events SET actor_id = 'someone-else' WHERE seq = 2")
    problems = log.verify()
    assert any("seq=2" in p and "stored hash" in p for p in problems)


def test_T19_rewritten_event_with_recomputed_hash_breaks_next_link(conn, log):
    """Even if the attacker recomputes the hash of the edited event, the next event's
    prev_hash still points at the original, so the chain breaks there."""
    _drop_protection(conn)
    # The attacker edits event 2 and correctly recomputes its payload hash and event hash,
    # so event 2 on its own looks valid.
    row = dict(conn.execute("SELECT * FROM audit_events WHERE seq = 2").fetchone())
    row["payload"] = _canonical({"n": 999})
    row["payload_hash"] = _sha256(row["payload"])
    row["hash"] = _event_hash(row)
    conn.execute("UPDATE audit_events SET payload = ?, payload_hash = ?, hash = ? WHERE seq = 2",
                 (row["payload"], row["payload_hash"], row["hash"]))
    problems = log.verify()
    assert not any("seq=2" in p for p in problems)
    assert any("seq=3" in p and "prev_hash" in p for p in problems)


def test_T19_deleted_middle_event_is_detected(conn, log):
    _drop_protection(conn)
    conn.execute("DELETE FROM audit_events WHERE seq = 3")
    problems = log.verify()
    assert any("seq=4" in p and "prev_hash" in p for p in problems)


def test_events_for_case_returns_only_that_case_in_order(conn):
    audit = AuditLog(conn)
    audit.append(case_id="wo-a", event_type="x", actor=TECH, payload={"i": 1})
    audit.append(case_id="wo-b", event_type="x", actor=TECH, payload={"i": 2})
    audit.append(case_id="wo-a", event_type="x", actor=TECH, payload={"i": 3})
    events = audit.events_for_case("wo-a")
    assert [e["payload"]["i"] for e in events] == [1, 3]
