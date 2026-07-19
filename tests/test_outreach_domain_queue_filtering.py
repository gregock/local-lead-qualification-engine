from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.db.database import (
    create_outreach_event,
    get_exhausted_outreach_domains,
    init_db,
    mark_lead_contacted,
    _normalize_domain_key,
)
from app.ui.leads_dashboard import apply_domain_outreach_exclusion


def _memory_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    init_db(connection)
    return connection


def _insert_lead(
    connection: sqlite3.Connection,
    *,
    company_name: str,
    website: str,
    domain: str,
    contact_stage: str = "new",
    contacted_at: str | None = None,
    last_outreach_at: str | None = None,
) -> int:
    cursor = connection.execute(
        """
        INSERT INTO leads (
            company_name,
            website,
            domain,
            contact_stage,
            contacted_at,
            last_outreach_at,
            source,
            category,
            city
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            company_name,
            website,
            domain,
            contact_stage,
            contacted_at,
            last_outreach_at,
            "unit_test",
            "hotel",
            "Copenhagen",
        ),
    )
    connection.commit()
    return int(cursor.lastrowid)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://www.example.com/path?x=1", "example.com"),
        ("www.example.com", "example.com"),
        ("m.example.com", "example.com"),
        ("en.example.com", "example.com"),
        ("da.example.com", "example.com"),
        ("dk.example.com", "example.com"),
        ("booking.example.com", "booking.example.com"),
    ],
)
def test_canonical_domain_key_handles_safe_subdomains(value: str, expected: str) -> None:
    assert _normalize_domain_key(value) == expected


def test_get_exhausted_outreach_domains_includes_all_truth_signals() -> None:
    connection = _memory_connection()
    _insert_lead(
        connection,
        company_name="Contacted Stage",
        website="https://estate-admin.example.com/a",
        domain="estate-admin.example.com",
        contact_stage="contacted",
    )
    _insert_lead(
        connection,
        company_name="Contacted At",
        website="https://office-hub.example.com/a",
        domain="office-hub.example.com",
        contacted_at="2026-04-21T08:00:00+00:00",
    )
    _insert_lead(
        connection,
        company_name="Last Outreach At",
        website="https://workspace74.example.com/a",
        domain="workspace74.example.com",
        last_outreach_at="2026-04-22T09:00:00+00:00",
    )
    lead_with_event = _insert_lead(
        connection,
        company_name="Outreach Event",
        website="https://outreach-event.example.com/a",
        domain="outreach-event.example.com",
    )
    create_outreach_event(
        lead_id=lead_with_event,
        event_type="contacted",
        channel="email",
        payload="sent",
        connection=connection,
    )
    _insert_lead(
        connection,
        company_name="Empty Domain",
        website="https://empty-domain.example.com/a",
        domain="",
        contact_stage="contacted",
    )

    exhausted = get_exhausted_outreach_domains(connection=connection)
    assert {
        "estate-admin.example.com",
        "office-hub.example.com",
        "workspace74.example.com",
        "outreach-event.example.com",
    }.issubset(exhausted)
    assert "" not in exhausted
    connection.close()


def test_draft_only_keeps_domain_actionable() -> None:
    connection = _memory_connection()
    lead_id = _insert_lead(
        connection,
        company_name="Draft Only",
        website="https://draft-only.example.com",
        domain="draft-only.example.com",
    )
    create_outreach_event(
        lead_id=lead_id,
        event_type="drafted",
        channel="email",
        payload="Hello from Example Services",
        connection=connection,
    )

    exhausted = get_exhausted_outreach_domains(connection=connection)
    assert "draft-only.example.com" not in exhausted

    frame = pd.DataFrame(
        [
            {"id": lead_id, "domain": "draft-only.example.com", "contact_stage": "new"},
        ]
    )
    filtered = apply_domain_outreach_exclusion(frame, exhausted)
    assert filtered["id"].tolist() == [lead_id]
    connection.close()


def test_draft_then_contact_same_payload_succeeds_and_exhausts_domain() -> None:
    connection = _memory_connection()
    lead_id = _insert_lead(
        connection,
        company_name="Draft Then Contact",
        website="https://draft-contact.dk",
        domain="draft-contact.dk",
    )
    message = "Hello from Example Services"

    draft_inserted = create_outreach_event(
        lead_id=lead_id,
        event_type="drafted",
        channel="email",
        payload=message,
        connection=connection,
    )
    assert draft_inserted is True

    contacted = mark_lead_contacted(
        lead_id,
        channel="email",
        message_body=message,
        connection=connection,
    )
    assert contacted is True

    row = connection.execute(
        """
        SELECT contact_stage, contacted_at, last_outreach_at, outreach_channel
        FROM leads
        WHERE id = ?
        """,
        (lead_id,),
    ).fetchone()
    assert row is not None
    assert row["contact_stage"] == "contacted"
    assert row["contacted_at"]
    assert row["last_outreach_at"]
    assert row["outreach_channel"] == "email"

    events = connection.execute(
        "SELECT event_type, channel, payload FROM outreach_events WHERE lead_id = ? ORDER BY id",
        (lead_id,),
    ).fetchall()
    assert [event["event_type"] for event in events] == ["drafted", "contacted"]

    exhausted = get_exhausted_outreach_domains(connection=connection)
    assert "draft-contact.dk" in exhausted
    connection.close()


def test_second_contacted_is_rejected_and_followup_still_works() -> None:
    connection = _memory_connection()
    lead_id = _insert_lead(
        connection,
        company_name="Followup Lead",
        website="https://followup.dk",
        domain="followup.dk",
    )

    first_contacted = mark_lead_contacted(
        lead_id,
        channel="email",
        message_body="Hello from Example Services",
        connection=connection,
    )
    assert first_contacted is True

    second_contacted = mark_lead_contacted(
        lead_id,
        channel="email",
        message_body="Second attempt should not create another contacted event",
        connection=connection,
    )
    assert second_contacted is False

    followup_inserted = create_outreach_event(
        lead_id=lead_id,
        event_type="followup",
        channel="email",
        payload="Second touch after initial outreach",
        connection=connection,
    )
    assert followup_inserted is True

    row = connection.execute(
        "SELECT contact_stage, contacted_at, last_outreach_at FROM leads WHERE id = ?",
        (lead_id,),
    ).fetchone()
    assert row is not None
    assert row["contact_stage"] == "contacted"
    assert row["contacted_at"]
    assert row["last_outreach_at"]

    events = connection.execute(
        "SELECT event_type FROM outreach_events WHERE lead_id = ? ORDER BY id",
        (lead_id,),
    ).fetchall()
    assert [event["event_type"] for event in events] == ["contacted", "followup"]

    exhausted = get_exhausted_outreach_domains(connection=connection)
    assert "followup.dk" in exhausted
    connection.close()


def test_contact_only_behaves_as_before() -> None:
    connection = _memory_connection()
    lead_id = _insert_lead(
        connection,
        company_name="Contact Only",
        website="https://contact-only.dk",
        domain="contact-only.dk",
    )

    contacted = mark_lead_contacted(
        lead_id,
        channel="email",
        message_body="Hello from Example Services",
        connection=connection,
    )
    assert contacted is True

    row = connection.execute(
        "SELECT contact_stage, contacted_at, last_outreach_at FROM leads WHERE id = ?",
        (lead_id,),
    ).fetchone()
    assert row is not None
    assert row["contact_stage"] == "contacted"
    assert row["contacted_at"]
    assert row["last_outreach_at"]

    exhausted = get_exhausted_outreach_domains(connection=connection)
    assert "contact-only.dk" in exhausted
    connection.close()


def test_main_queue_excludes_contacted_sibling_domain() -> None:
    frame = pd.DataFrame(
        [
            {"id": 198, "domain": "estate-admin.example.com", "contact_stage": "contacted"},
            {"id": 255, "domain": "estate-admin.example.com", "contact_stage": "new"},
            {"id": 300, "domain": "new-candidate.example.com", "contact_stage": "new"},
        ]
    )
    filtered = apply_domain_outreach_exclusion(frame, {"estate-admin.example.com"})
    assert 255 not in filtered["id"].tolist()
    assert 300 in filtered["id"].tolist()


def test_contacted_www_domain_excludes_root_domain_from_queue() -> None:
    connection = _memory_connection()
    _insert_lead(
        connection,
        company_name="Contacted WWW",
        website="https://www.example.com",
        domain="www.example.com",
        contact_stage="contacted",
        contacted_at="2026-05-21T08:00:00+00:00",
    )

    exhausted = get_exhausted_outreach_domains(connection=connection)
    assert "example.com" in exhausted

    frame = pd.DataFrame(
        [
            {"id": 1, "domain": "example.com", "contact_stage": "new"},
            {"id": 2, "domain": "booking.example.com", "contact_stage": "new"},
        ]
    )
    filtered = apply_domain_outreach_exclusion(frame, exhausted)
    assert filtered["id"].tolist() == [2]
    connection.close()


def test_draft_www_domain_does_not_exhaust_root_domain() -> None:
    connection = _memory_connection()
    lead_id = _insert_lead(
        connection,
        company_name="Draft WWW",
        website="https://www.example.com",
        domain="www.example.com",
    )
    create_outreach_event(
        lead_id=lead_id,
        event_type="drafted",
        channel="email",
        payload="Hello from Example Services",
        connection=connection,
    )

    exhausted = get_exhausted_outreach_domains(connection=connection)
    assert "example.com" not in exhausted

    frame = pd.DataFrame(
        [
            {"id": 1, "domain": "example.com", "contact_stage": "new"},
            {"id": 2, "domain": "booking.example.com", "contact_stage": "new"},
        ]
    )
    filtered = apply_domain_outreach_exclusion(frame, exhausted)
    assert filtered["id"].tolist() == [1, 2]
    connection.close()


def test_main_queue_excludes_domain_from_outreach_event_truth() -> None:
    frame = pd.DataFrame(
        [
            {"id": 1, "domain": "operator.example.com", "contact_stage": "new"},
            {"id": 2, "domain": "operator.example.com", "contact_stage": "new"},
            {"id": 3, "domain": "new-candidate.example.com", "contact_stage": "new"},
        ]
    )
    filtered = apply_domain_outreach_exclusion(frame, {"operator.example.com"})
    assert 1 not in filtered["id"].tolist()
    assert 2 not in filtered["id"].tolist()
    assert 3 in filtered["id"].tolist()


def test_main_queue_excludes_domain_when_sibling_has_contact_timestamps() -> None:
    frame = pd.DataFrame(
        [
            {"id": 161, "domain": "office-hub.example.com", "contact_stage": "new"},
            {"id": 249, "domain": "office-hub.example.com", "contact_stage": "new"},
            {"id": 246, "domain": "workspace74.example.com", "contact_stage": "new"},
        ]
    )
    filtered = apply_domain_outreach_exclusion(frame, {"office-hub.example.com", "workspace74.example.com"})
    assert filtered.empty


def test_main_queue_keeps_non_contacted_domain_and_excludes_discarded() -> None:
    frame = pd.DataFrame(
        [
            {"id": 401, "domain": "new-candidate.example.com", "contact_stage": "new"},
            {"id": 402, "domain": "old-candidate.example.com", "contact_stage": "discarded"},
        ]
    )
    filtered = apply_domain_outreach_exclusion(frame, set())
    assert filtered["id"].tolist() == [401]
