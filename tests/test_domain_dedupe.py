from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.db.database import (
    fetch_domain_duplicates,
    fetch_lead_by_domain,
    create_outreach_event,
    deduplicate_leads_by_website,
    init_db,
    insert_or_update_lead,
    _normalize_domain_key,
)

def _memory_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    init_db(connection)
    return connection

def _extracted_lead(domain: str, website: str, company: str = "Example") -> dict[str, object]:
    return {
        "company_name": company,
        "website": website,
        "domain": domain,
        "source": "unit_test",
        "source_query": "test query",
        "category": "hotel",
        "city": "Copenhagen",
        "is_denmark": 1,
    }


def _insert_raw_lead(
    connection: sqlite3.Connection,
    *,
    company_name: str,
    website: str,
    domain: str,
    contact_stage: str = "new",
    contacted_at: str | None = None,
) -> int:
    cursor = connection.execute(
        """
        INSERT INTO leads (
            company_name,
            website,
            domain,
            contact_stage,
            contacted_at,
            source,
            category,
            city
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            company_name,
            website,
            domain,
            contact_stage,
            contacted_at,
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
        ("https://www.example.com/path?utm_source=x", "example.com"),
        ("m.example.com", "example.com"),
        ("en.example.com", "example.com"),
        ("da.example.com", "example.com"),
        ("booking.example.com", "booking.example.com"),
    ],
)
def test_canonical_domain_key_is_conservative(value: str, expected: str) -> None:
    assert _normalize_domain_key(value) == expected

def test_existing_contacted_domain_scenario():
    """Existing contacted lead with one URL, incoming lead with different URL but same domain."""
    connection = _memory_connection()
    
    # 1. Insert existing contacted lead
    lead1 = _extracted_lead(
        "estate-admin.example.com",
        "https://estate-admin.example.com/about",
        "Estate Admin",
    )
    action1, lead_id1 = insert_or_update_lead(lead1, connection=connection)
    assert action1 == "inserted"
    
    # Manually mark as contacted
    connection.execute("UPDATE leads SET contact_stage = 'contacted', contacted_at = '2026-04-21' WHERE id = ?", (lead_id1,))
    connection.commit()
    
    # 2. Incoming lead with same domain but different URL
    lead2 = _extracted_lead(
        "estate-admin.example.com",
        "https://estate-admin.example.com/contact",
        "Estate Admin New",
    )
    action2, lead_id2 = insert_or_update_lead(lead2, connection=connection)
    
    # Result: should be updated (or skipped if no fields change), not inserted
    assert action2 in ("updated", "skipped")
    assert lead_id2 == lead_id1
    
    # Check that contacted status is preserved
    updated_lead = connection.execute("SELECT contact_stage FROM leads WHERE id = ?", (lead_id1,)).fetchone()
    assert updated_lead["contact_stage"] == "contacted"
    
    connection.close()

def test_contacted_domain_scenario():
    """Same domain with contacted record and new incoming URL should match contacted."""
    connection = _memory_connection()
    
    # 1. Insert lead A (new)
    leadA = _extracted_lead("table-group.example.com", "https://table-group.example.com/new", "Table Group New")
    _, idA = insert_or_update_lead(leadA, connection=connection)
    
    # 2. Insert lead B (contacted)
    leadB = _extracted_lead("table-group.example.com", "https://table-group.example.com/contacted", "Table Group Old")
    # We simulate leadB being already in DB and contacted
    connection.execute(
        "INSERT INTO leads (company_name, website, domain, contact_stage, contacted_at, source, category, city) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            "Table Group Old",
            "https://table-group.example.com/contacted",
            "table-group.example.com",
            "contacted",
            "2026-01-01",
            "seed",
            "hotel",
            "Copenhagen",
        )
    )
    connection.commit()
    idB = connection.execute("SELECT last_insert_rowid()").fetchone()[0]
    
    # 3. Fetch by domain
    matched = fetch_lead_by_domain("table-group.example.com", connection=connection)
    assert matched["id"] == idB
    assert matched["contact_stage"] == "contacted"
    
    connection.close()

def test_domain_lookup_priority():
    """Contacted preferred over new, highest score preferred if no contacted."""
    connection = _memory_connection()
    
    # Two 'new' leads, one with higher score
    connection.execute(
        "INSERT INTO leads (company_name, website, domain, contact_stage, lead_score, source, category, city) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("Low Score", "https://test.dk/1", "test.dk", "new", 10, "test", "hotel", "Copenhagen")
    )
    connection.execute(
        "INSERT INTO leads (company_name, website, domain, contact_stage, lead_score, source, category, city) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("High Score", "https://test.dk/2", "test.dk", "new", 90, "test", "hotel", "Copenhagen")
    )
    connection.commit()
    
    matched = fetch_lead_by_domain("test.dk", connection=connection)
    assert matched["company_name"] == "High Score"
    
    # Now add a contacted lead
    connection.execute(
        "INSERT INTO leads (company_name, website, domain, contact_stage, source, category, city) VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("Contacted", "https://test.dk/3", "test.dk", "contacted", "test", "hotel", "Copenhagen")
    )
    connection.commit()
    
    matched = fetch_lead_by_domain("test.dk", connection=connection)
    assert matched["company_name"] == "Contacted"

    connection.close()


@pytest.mark.parametrize(
    "stored_domain",
    ["www.example.com", "m.example.com", "en.example.com", "da.example.com"],
)
def test_domain_lookup_collapses_safe_subdomains(stored_domain: str) -> None:
    connection = _memory_connection()
    lead_id = _insert_raw_lead(
        connection,
        company_name="Safe Variant",
        website=f"https://{stored_domain}/contact",
        domain=stored_domain,
        contact_stage="contacted",
        contacted_at="2026-05-21T09:00:00+00:00",
    )

    matched = fetch_lead_by_domain("example.com", connection=connection)
    assert matched is not None
    assert matched["id"] == lead_id
    assert matched["contact_stage"] == "contacted"

    connection.close()


def test_domain_duplicate_audit_collapses_safe_subdomains_but_not_booking() -> None:
    connection = _memory_connection()
    _insert_raw_lead(
        connection,
        company_name="Root",
        website="https://example.com",
        domain="example.com",
    )
    _insert_raw_lead(
        connection,
        company_name="WWW",
        website="https://www.example.com",
        domain="www.example.com",
    )
    _insert_raw_lead(
        connection,
        company_name="Mobile",
        website="https://m.example.com",
        domain="m.example.com",
    )
    _insert_raw_lead(
        connection,
        company_name="Booking",
        website="https://booking.example.com",
        domain="booking.example.com",
    )

    duplicates = fetch_domain_duplicates(connection=connection)
    example_group = next((row for row in duplicates if row["domain"] == "example.com"), None)
    assert example_group is not None
    assert example_group["count"] == 3
    assert "booking.example.com" not in {row["domain"] for row in duplicates}

    connection.close()


def test_deduplicate_leads_by_website_collapses_conflicting_outreach_events() -> None:
    connection = _memory_connection()
    lead1 = _insert_raw_lead(
        connection,
        company_name="Merge One",
        website="https://dup.dk",
        domain="dup.dk",
    )
    lead2 = _insert_raw_lead(
        connection,
        company_name="Merge Two",
        website="https://dup.dk",
        domain="dup.dk",
    )

    create_outreach_event(
        lead_id=lead1,
        event_type="drafted",
        channel="email",
        note="first note",
        payload="Hello from Example Services",
        connection=connection,
    )
    create_outreach_event(
        lead_id=lead2,
        event_type="drafted",
        channel="email",
        note="second note",
        payload="Hello from Example Services",
        connection=connection,
    )

    summary = deduplicate_leads_by_website(connection=connection)

    assert summary["websites_deduplicated"] == 1
    assert summary["rows_removed"] == 1

    lead_rows = connection.execute(
        "SELECT id, company_name FROM leads WHERE website = ? ORDER BY id",
        ("https://dup.dk",),
    ).fetchall()
    assert len(lead_rows) == 1

    outreach_rows = connection.execute(
        """
        SELECT lead_id, event_type, channel, note, payload
        FROM outreach_events
        WHERE lead_id = ?
        ORDER BY id
        """,
        (int(lead_rows[0]["id"]),),
    ).fetchall()
    assert len(outreach_rows) == 1
    assert outreach_rows[0]["event_type"] == "drafted"
    assert outreach_rows[0]["payload"] == "Hello from Example Services"
    assert "first note" in str(outreach_rows[0]["note"])
    assert "second note" in str(outreach_rows[0]["note"])

    connection.close()
