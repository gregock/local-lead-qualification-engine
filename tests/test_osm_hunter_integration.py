from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.agents import lead_hunter
from app.agents.lead_hunter import LeadHunter
from app.db.database import build_structured_identity, count_leads, get_connection, init_db
from app.services.dashboard_export import _normalize_top_lead
from scripts.run_hunter import open_hunter_connection


def _memory_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    init_db(connection)
    return connection


def test_hunter_uses_one_osm_discovery_call_and_real_result_categories(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = _memory_connection()
    osm_calls: list[dict[str, object]] = []

    monkeypatch.setattr(
        lead_hunter,
        "search_osm_businesses",
        lambda **kwargs: (
            osm_calls.append(kwargs)
            or {
                "mode_used": "osm",
                "stats": {"available_results": 2, "normalized_results": 2},
                "results": [
                    {
                        "title": "Example Shop",
                        "candidate_name": "Example Shop",
                        "url": "https://example-shop.test",
                        "candidate_url": "https://example-shop.test",
                        "snippet": "structured retail business",
                        "source": "openstreetmap",
                        "discovery_mode": "osm",
                        "query": "osm:shop=wine",
                        "source_query": "osm:shop=wine",
                        "category": "retail_chain",
                        "city": "Example City",
                        "source_metadata": {"osm_ref": "node/1"},
                    },
                    {
                        "title": "Example Cafe",
                        "candidate_name": "Example Cafe",
                        "url": "https://example-cafe.test",
                        "candidate_url": "https://example-cafe.test",
                        "snippet": "structured hospitality business",
                        "source": "openstreetmap",
                        "discovery_mode": "osm",
                        "query": "osm:amenity=cafe",
                        "source_query": "osm:amenity=cafe",
                        "category": "restaurant_group",
                        "city": "Example City",
                        "source_metadata": {"osm_ref": "node/2"},
                    },
                ],
            }
        ),
    )
    monkeypatch.setattr(
        lead_hunter,
        "search_leads",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("web search must not run in osm mode")),
    )
    monkeypatch.setattr(
        lead_hunter,
        "extract_lead",
        lambda *, result, category, city: {
            "company_name": result["title"],
            "website": result["candidate_url"],
            "domain": result["candidate_url"].split("//", 1)[1],
            "category": category,
            "city": city,
            "source": result["source"],
            "source_query": result["source_query"],
            "likely_noise": False,
            "is_operator": 1,
            "enrichment": {"operator_type": category},
        },
    )
    monkeypatch.setattr(lead_hunter, "_blocked_insert_reason", lambda lead: None)
    monkeypatch.setattr(lead_hunter, "should_discard_lead", lambda lead: (False, None, None))
    monkeypatch.setattr(lead_hunter, "fetch_lead_by_website", lambda website, connection=None: None)
    monkeypatch.setattr(lead_hunter, "_ignored_non_company_reason", lambda lead: None)
    monkeypatch.setattr(lead_hunter, "_hard_suppression_reason", lambda lead: None)
    monkeypatch.setattr(
        lead_hunter,
        "insert_or_update_lead",
        lambda lead, connection=None: ("inserted", 1000 if "shop" in lead["website"] else 1001),
    )
    monkeypatch.setattr(lead_hunter, "count_leads", lambda connection=None: 2)

    summary = LeadHunter(connection).run(
        search_mode="osm",
        candidate_limit=25,
        candidate_offset=50,
    )

    assert len(osm_calls) == 1
    assert osm_calls[0]["limit"] == 25
    assert osm_calls[0]["offset"] == 50
    assert summary["requested_search_mode"] == "osm"
    assert summary["search_mode"] == "osm"
    assert summary["search_modes_used"] == ["osm"]
    assert summary["queries_count"] == 1
    assert summary["processed_results"] == 2
    assert summary["inserted_leads"] == 2
    assert summary["categories"] == ["structured_business"]
    assert summary["result_sources_used"] == ["openstreetmap"]
    assert summary["results_by_subtype"] == {"restaurant_group": 1, "retail_chain": 1}

    rows = connection.execute("SELECT query, source, url FROM search_results ORDER BY id").fetchall()
    assert [row["query"] for row in rows] == ["osm:shop=wine", "osm:amenity=cafe"]
    assert all(row["source"] == "openstreetmap" for row in rows)
    connection.close()


def test_osm_dry_run_does_not_mutate_persistent_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "leads.db"
    base_connection = get_connection(str(db_path))
    init_db(base_connection)
    base_connection.close()

    monkeypatch.setattr(
        lead_hunter,
        "search_osm_businesses",
        lambda **kwargs: {
            "mode_used": "osm",
            "stats": {"available_results": 1, "normalized_results": 1},
            "results": [
                {
                    "title": "Example Hotel",
                    "candidate_name": "Example Hotel",
                    "url": "https://example-hotel.test",
                    "candidate_url": "https://example-hotel.test",
                    "snippet": "structured hospitality business",
                    "source": "openstreetmap",
                    "discovery_mode": "osm",
                    "query": "osm:tourism=hotel",
                    "source_query": "osm:tourism=hotel",
                    "category": "hotel",
                    "city": "Example City",
                    "source_metadata": {"osm_ref": "node/10"},
                }
            ],
        },
    )
    monkeypatch.setattr(
        lead_hunter,
        "extract_lead",
        lambda *, result, category, city: {
            "company_name": result["title"],
            "website": result["candidate_url"],
            "domain": "example-hotel.test",
            "category": category,
            "city": city,
            "source": result["source"],
            "source_query": result["source_query"],
            "likely_noise": False,
            "is_operator": 1,
            "enrichment": {"operator_type": category},
        },
    )
    monkeypatch.setattr(lead_hunter, "_blocked_insert_reason", lambda lead: None)
    monkeypatch.setattr(lead_hunter, "should_discard_lead", lambda lead: (False, None, None))
    monkeypatch.setattr(lead_hunter, "fetch_lead_by_website", lambda website, connection=None: None)
    monkeypatch.setattr(lead_hunter, "_ignored_non_company_reason", lambda lead: None)
    monkeypatch.setattr(lead_hunter, "_hard_suppression_reason", lambda lead: None)

    clone = open_hunter_connection(dry_run=True, db_path=str(db_path))
    summary = LeadHunter(clone).run(search_mode="osm", dry_run=True)
    clone_count = count_leads(clone)
    clone.close()

    persisted_connection = get_connection(str(db_path))
    init_db(persisted_connection)
    persisted_count = count_leads(persisted_connection)
    persisted_connection.close()

    assert summary["dry_run"] is True
    assert clone_count == 1
    assert persisted_count == 0


def test_normal_osm_run_persists_valid_synthetic_website_backed_lead(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = _memory_connection()

    monkeypatch.setattr(
        lead_hunter,
        "search_osm_businesses",
        lambda **kwargs: {
            "mode_used": "osm",
            "stats": {"available_results": 1, "normalized_results": 1},
            "results": [
                {
                    "title": "Example Workspace",
                    "candidate_name": "Example Workspace",
                    "url": "https://example-workspace.test",
                    "candidate_url": "https://example-workspace.test",
                    "snippet": "structured workspace business",
                    "source": "openstreetmap",
                    "discovery_mode": "osm",
                    "query": "osm:office=coworking",
                    "source_query": "osm:office=coworking",
                    "category": "coworking",
                    "city": "Example City",
                    "source_metadata": {"osm_ref": "node/11"},
                }
            ],
        },
    )
    monkeypatch.setattr(
        lead_hunter,
        "extract_lead",
        lambda *, result, category, city: {
            "company_name": result["title"],
            "website": result["candidate_url"],
            "domain": "example-workspace.test",
            "category": category,
            "city": city,
            "source": result["source"],
            "source_query": result["source_query"],
            "likely_noise": False,
            "is_operator": 1,
            "enrichment": {"operator_type": category},
        },
    )
    monkeypatch.setattr(lead_hunter, "_blocked_insert_reason", lambda lead: None)
    monkeypatch.setattr(lead_hunter, "should_discard_lead", lambda lead: (False, None, None))
    monkeypatch.setattr(lead_hunter, "fetch_lead_by_website", lambda website, connection=None: None)
    monkeypatch.setattr(lead_hunter, "_ignored_non_company_reason", lambda lead: None)
    monkeypatch.setattr(lead_hunter, "_hard_suppression_reason", lambda lead: None)

    result = LeadHunter(connection).run(search_mode="osm")
    stored = connection.execute(
        "SELECT company_name, website, source, source_query FROM leads ORDER BY id DESC LIMIT 1"
    ).fetchone()

    assert result["inserted_leads"] == 1
    assert stored is not None
    assert stored["company_name"] == "Example Workspace"
    assert stored["website"] == "https://example-workspace.test"
    assert stored["source"] == "openstreetmap"
    assert stored["source_query"] == "osm:office=coworking"
    connection.close()


def test_normal_osm_run_persists_no_website_candidate_with_blank_public_website_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = _memory_connection()
    identity = build_structured_identity("openstreetmap", "node/501")

    summary = {
        "mode_used": "osm",
        "stats": {"available_results": 1, "normalized_results": 1},
        "results": [
            {
                "title": "No Website Workspace",
                "candidate_name": "No Website Workspace",
                "url": identity,
                "candidate_url": identity,
                "snippet": "OpenStreetMap structured business: workspace; coworking operator with member workspace facilities",
                "source": "openstreetmap",
                "discovery_mode": "osm",
                "query": "osm:office=coworking",
                "source_query": "osm:office=coworking",
                "category": "coworking",
                "city": "Copenhagen",
                "phone": "+45 12 34 56 78",
                "address": "Examplegade 8, 2100 Copenhagen",
                "postal_code": "2100",
                "maps_url": "https://www.openstreetmap.org/?mlat=55.67&mlon=12.56#map=19/55.67/12.56",
                "source_metadata": {
                    "osm_ref": "node/501",
                    "category_family": "workspace",
                    "tag_summary": {"office": "coworking"},
                    "has_commercial_website": False,
                    "commercial_website": "",
                },
            }
        ],
    }

    monkeypatch.setattr(lead_hunter, "search_osm_businesses", lambda **kwargs: summary)
    stored_summary = LeadHunter(connection).run(search_mode="osm")
    stored = connection.execute(
        "SELECT company_name, website, domain, source, source_query FROM leads ORDER BY id DESC LIMIT 1"
    ).fetchone()

    assert stored_summary["inserted_leads"] == 1
    assert stored is not None
    assert stored["website"] == identity
    assert stored["domain"] == ""
    assert stored["source"] == "openstreetmap"
    assert stored["source_query"] == "osm:office=coworking"

    exported = _normalize_top_lead(
        dict(stored)
        | {
            "category": "coworking",
            "city": "Copenhagen",
            "status": "new",
            "likely_noise": 0,
            "review_label": "",
            "contact_stage": "new",
            "outreach_priority": "low",
            "lead_score": 4,
            "score": None,
            "last_seen_at": "",
            "created_at": "",
            "last_run_id": 1,
        }
    )
    assert exported["commercial_website"] == ""
    assert exported["commercial_domain"] == ""
    connection.close()


def test_repeated_same_no_website_osm_candidate_dedupes_by_structured_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = _memory_connection()
    identity = build_structured_identity("openstreetmap", "node/777")

    monkeypatch.setattr(
        lead_hunter,
        "search_osm_businesses",
        lambda **kwargs: {
            "mode_used": "osm",
            "stats": {"available_results": 1, "normalized_results": 1},
            "results": [
                {
                    "title": "Identity Workspace",
                    "candidate_name": "Identity Workspace",
                    "url": identity,
                    "candidate_url": identity,
                    "snippet": "OpenStreetMap structured business: workspace; coworking operator with member workspace facilities",
                    "source": "openstreetmap",
                    "discovery_mode": "osm",
                    "query": "osm:office=coworking",
                    "source_query": "osm:office=coworking",
                    "category": "coworking",
                    "city": "Copenhagen",
                    "phone": "+45 12 34 56 78",
                    "address": "Examplegade 8, 2100 Copenhagen",
                    "postal_code": "2100",
                    "maps_url": "https://www.openstreetmap.org/?mlat=55.67&mlon=12.56#map=19/55.67/12.56",
                    "source_metadata": {
                        "osm_ref": "node/777",
                        "category_family": "workspace",
                        "tag_summary": {"office": "coworking"},
                        "has_commercial_website": False,
                        "commercial_website": "",
                    },
                }
            ],
        },
    )

    first = LeadHunter(connection).run(search_mode="osm")
    second = LeadHunter(connection).run(search_mode="osm")
    lead_count = connection.execute("SELECT COUNT(*) AS total FROM leads").fetchone()["total"]

    assert first["inserted_leads"] == 1
    assert second["inserted_leads"] == 0
    assert second["duplicate_existing"] + second["updated_leads"] == 1
    assert lead_count == 1
    connection.close()
