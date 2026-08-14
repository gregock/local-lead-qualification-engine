from __future__ import annotations

import sqlite3

import pytest

from app.agents.lead_hunter import LeadHunter
from app.db.database import build_structured_identity, count_leads, init_db
from app.services import extract_service as es
from app.services import google_places_pilot as pilot


def _memory_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    init_db(connection)
    return connection


def _structured_candidate() -> dict[str, object]:
    return {
        "title": "North Pier Workspace",
        "candidate_name": "North Pier Workspace",
        "url": build_structured_identity("openstreetmap", "node/910001"),
        "candidate_url": build_structured_identity("openstreetmap", "node/910001"),
        "snippet": "Structured coworking operator with recurring member operations.",
        "description": "Structured coworking operator with recurring member operations.",
        "source": "openstreetmap",
        "discovery_mode": "osm",
        "query": "osm:office=coworking",
        "source_query": "osm:office=coworking",
        "category": "coworking",
        "city": "Copenhagen",
        "phone": "+45 00 00 30 01",
        "address": "Examplegade 10, 2100 Copenhagen",
        "postal_code": "2100",
        "maps_url": "https://maps.example.test/north-pier-workspace",
        "source_metadata": {
            "osm_ref": "node/910001",
            "phone": "+45 00 00 30 01",
            "address": "Examplegade 10, 2100 Copenhagen",
            "postal_code": "2100",
            "maps_url": "https://maps.example.test/north-pier-workspace",
            "coordinates": [55.7, 12.6],
            "category_family": "workspace",
            "has_commercial_website": False,
        },
    }


def test_social_url_cannot_become_commercial_website() -> None:
    outcome = es._evaluate_website_evidence_candidate("https://facebook.com/example-business")
    assert outcome["status"] == "rejected"


def test_directory_url_cannot_become_commercial_website() -> None:
    outcome = es._evaluate_website_evidence_candidate("https://directory.example.com/listing/example")
    assert outcome["status"] == "rejected"


def test_unrelated_third_party_website_candidate_is_rejected() -> None:
    outcome = es._evaluate_website_evidence_candidate(
        "https://operator-business.example.com",
        source_website="https://listing-portal.example.org/copenhagen/operator",
    )
    assert outcome["status"] == "rejected"
    assert outcome["reason"] == "cross_domain_promotion"


def test_placeholder_email_is_rejected() -> None:
    outcome = es.evaluate_contact_email_candidate("name@example.test")
    assert outcome["status"] == "rejected"


def test_telemetry_platform_email_is_rejected() -> None:
    outcome = es.evaluate_contact_email_candidate("alerts@sentry.io")
    assert outcome["status"] == "rejected"


def test_free_gmail_style_business_email_remains_allowed() -> None:
    outcome = es.evaluate_contact_email_candidate("northpierworkspace@gmail.com")
    assert outcome["status"] == "accepted"


def test_different_email_domain_and_website_domain_can_remain_valid() -> None:
    outcome = es.evaluate_contact_email_candidate(
        "ops@parent-operator.testmail.com",
        page_website="https://workspace-brand.example.com",
        company_website="https://workspace-brand.example.com",
    )
    assert outcome["status"] == "accepted"


def test_directory_page_email_does_not_contaminate_business_contact() -> None:
    outcome = es.evaluate_contact_email_candidate(
        "sales@listing-directory.example.com",
        page_website="https://listing-directory.example.com/copenhagen/north-pier",
        company_website="https://north-pier-workspace.example.com",
    )
    assert outcome["status"] == "rejected"


def test_rejected_email_cannot_persist(monkeypatch: pytest.MonkeyPatch) -> None:
    candidate = _structured_candidate()
    monkeypatch.setattr(
        pilot,
        "extract_lead",
        lambda result, category=None, city="Copenhagen": {
            "company_name": result["title"],
            "website": result["url"],
            "domain": "north-pier-workspace.example.com",
            "category": category,
            "city": city,
            "source": result["source"],
            "source_query": result["source_query"],
            "phone": result.get("phone"),
            "address": result.get("address"),
            "postal_code": result.get("postal_code"),
            "maps_url": result.get("maps_url"),
            "contact_email": "alerts@sentry.io",
            "likely_noise": 0,
            "is_operator": 1,
            "lead_score": 12,
            "status": "new",
            "notes": "synthetic",
            "enrichment": {"operator_type": category},
        },
    )
    connection = _memory_connection()
    outcome = pilot.run_google_places_gap_fill(
        candidate,
        connection=connection,
        write=True,
        cache_path="/tmp/quality-regression-places.json",
        lookup_client=lambda row: {
            "places": [
                {
                    "id": "places/synthetic-north-pier",
                    "displayName": {"text": "North Pier Workspace"},
                    "formattedAddress": "Examplegade 10, 2100 Copenhagen",
                    "location": {"latitude": 55.6999, "longitude": 12.6001},
                    "nationalPhoneNumber": "+45 00 00 30 01",
                    "websiteUri": "https://north-pier-workspace.example.com",
                    "businessStatus": "OPERATIONAL",
                    "googleMapsUri": "https://maps.example.test/north-pier-workspace",
                }
            ]
        },
        default_country_code="+45",
    )
    stored = connection.execute("SELECT contact_email FROM leads LIMIT 1").fetchone()
    assert outcome["persistence_status"] == "inserted"
    assert stored is not None
    assert stored["contact_email"] in (None, "")
    connection.close()


def test_rejected_website_does_not_invalidate_otherwise_valid_structured_business(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    candidate = _structured_candidate()
    monkeypatch.setattr(
        pilot,
        "extract_lead",
        lambda result, category=None, city="Copenhagen": {
            "company_name": "Unrelated Vendor Portal" if not str(result["url"]).startswith("structured://") else result["title"],
            "website": result["url"],
            "domain": "" if str(result["url"]).startswith("structured://") else "vendor-portal.example.com",
            "category": category,
            "city": city,
            "source": result["source"],
            "source_query": result["source_query"],
            "phone": None if not str(result["url"]).startswith("structured://") else result.get("phone"),
            "address": "Elsewhere 20, 9999 Other City" if not str(result["url"]).startswith("structured://") else result.get("address"),
            "postal_code": "9999" if not str(result["url"]).startswith("structured://") else result.get("postal_code"),
            "maps_url": result.get("maps_url"),
            "contact_email": None,
            "likely_noise": 0,
            "is_operator": 1,
            "lead_score": 8,
            "status": "new",
            "notes": "synthetic",
            "enrichment": {"operator_type": category},
        },
    )
    outcome = pilot.run_google_places_gap_fill(
        candidate,
        cache_path=tmp_path / "places.json",
        lookup_client=lambda row: {
            "places": [
                {
                    "id": "places/synthetic-north-pier",
                    "displayName": {"text": "North Pier Workspace"},
                    "formattedAddress": "Examplegade 10, 2100 Copenhagen",
                    "location": {"latitude": 55.6999, "longitude": 12.6001},
                    "nationalPhoneNumber": "+45 00 00 30 01",
                    "websiteUri": "https://north-pier-workspace.example.com",
                    "businessStatus": "OPERATIONAL",
                    "googleMapsUri": "https://maps.example.test/north-pier-workspace",
                }
            ]
        },
        default_country_code="+45",
    )
    assert outcome["status"] == "matched"
    assert outcome["website_status"] == "rejected"
    assert outcome["lead"]["website"].startswith("structured://")


def test_ambiguous_places_match_cannot_persist(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    connection = _memory_connection()
    monkeypatch.setattr(pilot, "extract_lead", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not extract")))
    outcome = pilot.run_google_places_gap_fill(
        {
            **_structured_candidate(),
            "phone": "+45 00 00 30 02",
            "source_metadata": {
                **_structured_candidate()["source_metadata"],
                "phone": "+45 00 00 30 02",
            },
        },
        connection=connection,
        write=True,
        cache_path=tmp_path / "places.json",
        lookup_client=lambda row: {
            "places": [
                {
                    "id": "places/a",
                    "displayName": {"text": "Signal Hall Workspace"},
                    "formattedAddress": "Pilotvej 2, 2300 Copenhagen",
                    "location": {"latitude": 55.67005, "longitude": 12.58005},
                    "nationalPhoneNumber": "+45 00 00 30 02",
                    "websiteUri": "https://signal-hall.example.com",
                },
                {
                    "id": "places/b",
                    "displayName": {"text": "Signal Hall Workspaces"},
                    "formattedAddress": "Pilotvej 4, 2300 Copenhagen",
                    "location": {"latitude": 55.67008, "longitude": 12.58008},
                    "nationalPhoneNumber": "+45 00 00 30 02",
                    "websiteUri": "https://signal-hall-b.example.com",
                },
            ]
        },
        default_country_code="+45",
    )
    assert outcome["persistence_status"] == "not_persisted"
    assert count_leads(connection) == 0
    connection.close()
