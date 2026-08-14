from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from app.db.database import build_structured_identity, count_leads, init_db
from app.services import google_places_pilot as pilot


ROOT_DIR = Path(__file__).resolve().parents[1]
SYNTHETIC_PLACES_PATH = ROOT_DIR / "examples" / "synthetic-places-responses.json"


def _memory_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    init_db(connection)
    return connection


def _places_payloads() -> dict[str, dict]:
    return json.loads(SYNTHETIC_PLACES_PATH.read_text(encoding="utf-8"))


def _structured_candidate(
    *,
    name: str = "North Pier Workspace",
    identity: str = "structured://openstreetmap/node/910001",
    phone: str = "+45 00 00 30 01",
    address: str = "Examplegade 10, 2100 Copenhagen",
    coords: tuple[float, float] = (55.7, 12.6),
    category: str = "coworking",
    snippet: str = "Structured coworking operator with recurring member operations.",
) -> dict[str, object]:
    return {
        "title": name,
        "candidate_name": name,
        "url": identity,
        "candidate_url": identity,
        "snippet": snippet,
        "description": snippet,
        "source": "openstreetmap",
        "discovery_mode": "osm",
        "query": "osm:office=coworking",
        "source_query": "osm:office=coworking",
        "category": category,
        "city": "Copenhagen",
        "phone": phone,
        "address": address,
        "postal_code": "2100",
        "maps_url": "https://maps.example.test/structured",
        "source_metadata": {
            "osm_ref": identity.removeprefix("structured://openstreetmap/"),
            "phone": phone,
            "address": address,
            "postal_code": "2100",
            "maps_url": "https://maps.example.test/structured",
            "coordinates": [coords[0], coords[1]],
            "category_family": "workspace",
            "has_commercial_website": False,
        },
    }


def _offline_page(domain: str, email: str | None = None) -> dict[str, object]:
    return {
        "contact_email": email,
        "phone": "+4500003001",
        "address": "Examplegade 10, 2100 Copenhagen",
        "postal_code": "2100",
        "maps_url": "https://maps.example.test/offline",
        "contact_page": f"https://{domain}/contact",
        "linkedin_url": None,
        "notes": None,
        "og_site_name": None,
        "json_ld_name": None,
        "og_title": None,
        "page_title": None,
        "first_heading": None,
        "text": "Coworking operator with multiple locations and recurring member operations.",
        "signals": [],
        "contact_form_detected": False,
        "keyword_links": [],
        "domain": domain,
        "company_summary": "Coworking operator with recurring workspace operations.",
        "cvr": None,
        "key_contacts": [],
    }


def test_canonical_phone_normalization() -> None:
    assert pilot.canonicalize_phone("+45 35 39 83 82", default_country_code="+45") == "+4535398382"
    assert pilot.canonicalize_phone("0045 35 39 83 82", default_country_code="+45") == "+4535398382"
    assert pilot.canonicalize_phone("35 39 83 82", default_country_code="+45") == "+4535398382"
    assert pilot.canonicalize_phone("", default_country_code="+45") is None


def test_exact_canonical_phone_matching() -> None:
    candidate = pilot.build_places_candidate_snapshot(_structured_candidate(), default_country_code="+45")
    place = {
        "id": "places/test",
        "displayName": {"text": "North Pier Workspace"},
        "location": {"latitude": 55.7, "longitude": 12.6},
        "nationalPhoneNumber": "35 39 83 82",
    }
    scored = pilot.score_place_match(candidate=candidate, place=place, default_country_code="+45")
    assert scored["exact_phone_match"] is False

    candidate = pilot.build_places_candidate_snapshot(
        _structured_candidate(phone="35 39 83 82"),
        default_country_code="+45",
    )
    scored = pilot.score_place_match(candidate=candidate, place=place, default_country_code="+45")
    assert scored["exact_phone_match"] is True


def test_clear_strong_match_is_matched() -> None:
    payload = _places_payloads()["matched_accept_website"]
    candidate = pilot.build_places_candidate_snapshot(_structured_candidate(), default_country_code="+45")
    result = pilot.classify_places_response(candidate=candidate, response_payload=payload, default_country_code="+45")
    assert result["status"] == "matched"


def test_insufficient_evidence_is_ambiguous() -> None:
    payload = {
        "places": [
            {
                "id": "places/phone-only",
                "displayName": {"text": "Different Operator"},
                "location": {"latitude": 56.0, "longitude": 12.0},
                "nationalPhoneNumber": "+45 00 00 30 01",
                "websiteUri": "https://different.example.com",
            }
        ]
    }
    candidate = pilot.build_places_candidate_snapshot(_structured_candidate(), default_country_code="+45")
    result = pilot.classify_places_response(candidate=candidate, response_payload=payload, default_country_code="+45")
    assert result["status"] == "ambiguous"


def test_unrelated_candidate_is_no_match() -> None:
    payload = _places_payloads()["no_match"]
    candidate = pilot.build_places_candidate_snapshot(_structured_candidate(), default_country_code="+45")
    result = pilot.classify_places_response(candidate=candidate, response_payload=payload, default_country_code="+45")
    assert result["status"] == "no_match"


def test_api_failure_is_api_error(tmp_path: Path) -> None:
    outcome = pilot.run_google_places_gap_fill(
        _structured_candidate(),
        cache_path=tmp_path / "places.json",
        lookup_client=lambda candidate: (_ for _ in ()).throw(RuntimeError("boom")),
        default_country_code="+45",
    )
    assert outcome["status"] == "api_error"


def test_only_matched_outcome_is_persistable() -> None:
    payload = _places_payloads()
    matched = pilot.classify_places_response(
        candidate=pilot.build_places_candidate_snapshot(_structured_candidate(), default_country_code="+45"),
        response_payload=payload["matched_accept_website"],
        default_country_code="+45",
    )
    ambiguous = pilot.classify_places_response(
        candidate=pilot.build_places_candidate_snapshot(_structured_candidate(phone="+45 00 00 30 02"), default_country_code="+45"),
        response_payload=payload["ambiguous_match"],
        default_country_code="+45",
    )
    assert matched["status"] == "matched"
    assert ambiguous["status"] == "ambiguous"


def test_ambiguous_no_match_and_api_error_cannot_persist(tmp_path: Path) -> None:
    for lookup in [
        lambda candidate: _places_payloads()["ambiguous_match"],
        lambda candidate: _places_payloads()["no_match"],
        lambda candidate: (_ for _ in ()).throw(RuntimeError("boom")),
    ]:
        connection = _memory_connection()
        outcome = pilot.run_google_places_gap_fill(
            _structured_candidate(phone="+45 00 00 30 02"),
            connection=connection,
            write=True,
            cache_path=tmp_path / "places.json",
            lookup_client=lookup,
            default_country_code="+45",
        )
        assert outcome["persistence_status"] == "not_persisted"
        assert count_leads(connection) == 0
        connection.close()


def test_acceptable_website_candidate_survives() -> None:
    outcome = pilot.evaluate_place_website("https://north-pier-workspace.example.com")
    assert outcome["status"] == "accepted"


def test_social_only_website_is_rejected() -> None:
    outcome = pilot.evaluate_place_website("https://facebook.com/example-business")
    assert outcome["status"] == "rejected"
    assert outcome["reason"] == "social_only_url"


def test_directory_aggregator_website_is_rejected() -> None:
    outcome = pilot.evaluate_place_website("https://directory.example.com/listing/example")
    assert outcome["status"] == "rejected"


def test_rejected_website_does_not_invalidate_valid_entity_match(tmp_path: Path) -> None:
    outcome = pilot.run_google_places_gap_fill(
        _structured_candidate(
            name="Social Fitness Listing",
            identity=build_structured_identity("openstreetmap", "node/910003"),
            phone="+45 00 00 90 01",
            address="Harbor Road 5, 1400 Copenhagen",
            coords=(55.68, 12.59),
            category="fitness",
            snippet="Structured fitness operator with recurring member operations.",
        ),
        cache_path=tmp_path / "places.json",
        lookup_client=lambda candidate: _places_payloads()["matched_reject_website"],
        default_country_code="+45",
    )
    assert outcome["status"] == "matched"
    assert outcome["website_status"] == "rejected"
    assert outcome["persistable"] is True


def test_cache_hit_avoids_client_call(tmp_path: Path) -> None:
    calls: list[str] = []

    def lookup(candidate: dict[str, object]) -> dict:
        calls.append(candidate["structured_identity"])
        return _places_payloads()["matched_accept_website"]

    candidate = _structured_candidate()
    first = pilot.run_google_places_gap_fill(
        candidate,
        cache_path=tmp_path / "places.json",
        lookup_client=lookup,
        default_country_code="+45",
    )
    second = pilot.run_google_places_gap_fill(
        candidate,
        cache_path=tmp_path / "places.json",
        lookup_client=lookup,
        default_country_code="+45",
    )
    assert first["cached"] is False
    assert second["cached"] is True
    assert len(calls) == 1


def test_explicit_refresh_bypasses_cache(tmp_path: Path) -> None:
    calls: list[str] = []

    def lookup(candidate: dict[str, object]) -> dict:
        calls.append(candidate["structured_identity"])
        return _places_payloads()["matched_accept_website"]

    candidate = _structured_candidate()
    pilot.run_google_places_gap_fill(
        candidate,
        cache_path=tmp_path / "places.json",
        lookup_client=lookup,
        default_country_code="+45",
    )
    refreshed = pilot.run_google_places_gap_fill(
        candidate,
        cache_path=tmp_path / "places.json",
        lookup_client=lookup,
        force_refresh=True,
        default_country_code="+45",
    )
    assert refreshed["cached"] is False
    assert len(calls) == 2


def test_cache_write_is_safe(tmp_path: Path) -> None:
    cache_path = tmp_path / "places.json"
    cache = {"version": 1, "entries": {"a": {"candidate": {"name": "A"}, "response_payload": {"places": []}}}}
    pilot.write_places_cache(cache=cache, cache_path=cache_path)
    assert cache_path.exists()
    assert not cache_path.with_suffix(".json.tmp").exists()


def test_default_execution_does_not_modify_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    connection = _memory_connection()
    monkeypatch.setattr(
        pilot,
        "extract_lead",
        lambda result, category=None, city="Copenhagen": {
            "company_name": result["title"],
            "website": result["url"],
            "domain": "" if result["url"].startswith("structured://") else "north-pier-workspace.example.com",
            "category": category,
            "city": city,
            "source": result["source"],
            "source_query": result["source_query"],
            "phone": result.get("phone"),
            "address": result.get("address"),
            "postal_code": result.get("postal_code"),
            "maps_url": result.get("maps_url"),
            "likely_noise": 0,
            "is_operator": 1,
            "lead_score": 12,
            "status": "new",
            "notes": "synthetic",
            "enrichment": {"operator_type": category},
        },
    )
    before = count_leads(connection)
    outcome = pilot.run_google_places_gap_fill(
        _structured_candidate(),
        connection=connection,
        write=False,
        cache_path=tmp_path / "places.json",
        lookup_client=lambda candidate: _places_payloads()["matched_accept_website"],
        default_country_code="+45",
    )
    assert outcome["persistence_status"] == "dry_run"
    assert count_leads(connection) == before
    connection.close()


def test_explicit_write_can_persist_valid_synthetic_matched_candidate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = _memory_connection()
    monkeypatch.setattr(
        pilot,
        "extract_lead",
        lambda result, category=None, city="Copenhagen": {
            "company_name": result["title"],
            "website": result["url"],
            "domain": "" if result["url"].startswith("structured://") else "north-pier-workspace.example.com",
            "category": category,
            "city": city,
            "source": result["source"],
            "source_query": result["source_query"],
            "phone": result.get("phone"),
            "address": result.get("address"),
            "postal_code": result.get("postal_code"),
            "maps_url": result.get("maps_url"),
            "likely_noise": 0,
            "is_operator": 1,
            "lead_score": 12,
            "status": "new",
            "notes": "synthetic",
            "enrichment": {"operator_type": category},
        },
    )
    outcome = pilot.run_google_places_gap_fill(
        _structured_candidate(),
        connection=connection,
        write=True,
        cache_path=tmp_path / "places.json",
        lookup_client=lambda candidate: _places_payloads()["matched_accept_website"],
        default_country_code="+45",
    )
    row = connection.execute("SELECT company_name, website FROM leads").fetchone()
    assert outcome["persistence_status"] == "inserted"
    assert row is not None
    assert row["company_name"] == "North Pier Workspace"
    connection.close()


def test_repeated_execution_does_not_duplicate_structured_entity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = _memory_connection()
    monkeypatch.setattr(
        pilot,
        "extract_lead",
        lambda result, category=None, city="Copenhagen": {
            "company_name": result["title"],
            "website": result["url"],
            "domain": "" if result["url"].startswith("structured://") else "north-pier-workspace.example.com",
            "category": category,
            "city": city,
            "source": result["source"],
            "source_query": result["source_query"],
            "phone": result.get("phone"),
            "address": result.get("address"),
            "postal_code": result.get("postal_code"),
            "maps_url": result.get("maps_url"),
            "likely_noise": 0,
            "is_operator": 1,
            "lead_score": 12,
            "status": "new",
            "notes": "synthetic",
            "enrichment": {"operator_type": category},
        },
    )
    candidate = _structured_candidate()
    pilot.run_google_places_gap_fill(
        candidate,
        connection=connection,
        write=True,
        cache_path=tmp_path / "places.json",
        lookup_client=lambda row: _places_payloads()["matched_accept_website"],
        default_country_code="+45",
    )
    pilot.run_google_places_gap_fill(
        candidate,
        connection=connection,
        write=True,
        cache_path=tmp_path / "places.json",
        lookup_client=lambda row: _places_payloads()["matched_accept_website"],
        default_country_code="+45",
    )
    assert count_leads(connection) == 1
    connection.close()


def test_live_request_requires_api_key() -> None:
    candidate = pilot.build_places_candidate_snapshot(_structured_candidate(), default_country_code="+45")
    with pytest.raises(pilot.GooglePlacesPilotError):
        pilot.request_google_places_payload(candidate, api_key="", http_post=lambda *args, **kwargs: None)
