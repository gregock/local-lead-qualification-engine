from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services import osm_service
from app.services.osm_service import (
    DEFAULT_EXAMPLE_BBOX,
    OSMUnavailableError,
    build_overpass_query,
    classify_osm_category,
    extract_osm_website,
    fetch_osm_payload,
    normalize_osm_element,
    normalize_osm_payload,
    search_osm_businesses,
)
from app.db.database import build_structured_identity


@pytest.mark.parametrize(
    ("tags", "expected_category"),
    [
        ({"tourism": "hotel"}, "hotel"),
        ({"amenity": "restaurant"}, "restaurant_group"),
        ({"leisure": "fitness_centre"}, "fitness"),
        ({"amenity": "dentist"}, "clinic"),
        ({"amenity": "school"}, "education"),
        ({"amenity": "theatre"}, "event_venue"),
        ({"office": "coworking"}, "coworking"),
        ({"shop": "clothes"}, "retail_chain"),
        ({"shop": "furniture"}, "retail_chain"),
    ],
)
def test_classify_osm_category(tags: dict[str, str], expected_category: str) -> None:
    assert classify_osm_category(tags) == expected_category


def test_build_overpass_query_embeds_bbox() -> None:
    query = build_overpass_query(DEFAULT_EXAMPLE_BBOX)
    assert "40.7,-74.03,40.75,-73.96" in query


def test_extract_osm_website_supports_contact_website() -> None:
    assert extract_osm_website({"contact:website": "example.test"}) == "https://example.test"


@pytest.mark.parametrize(
    "url",
    [
        "https://facebook.com/example",
        "https://www.instagram.com/example",
        "https://m.facebook.com/example",
        "https://linkedin.com/company/example",
        "https://youtube.com/example",
    ],
)
def test_extract_osm_website_blocks_social_profiles(url: str) -> None:
    assert extract_osm_website({"website": url}) is None


def test_normalize_osm_element_matches_discovery_contract() -> None:
    result = normalize_osm_element(
        {
            "type": "node",
            "id": 123,
            "lat": 40.72,
            "lon": -74.0,
            "tags": {
                "name": "Example Wine Shop",
                "shop": "wine",
                "website": "example-wine.test",
                "phone": "+1 555 0100",
                "addr:street": "Market Street",
                "addr:housenumber": "10",
                "addr:postcode": "10001",
                "addr:city": "Example City",
            },
        },
        city="Example City",
    )

    assert result is not None
    assert result["source"] == "openstreetmap"
    assert result["discovery_mode"] == "osm"
    assert result["candidate_name"] == "Example Wine Shop"
    assert result["candidate_url"] == "https://example-wine.test"
    assert result["category"] == "retail_chain"
    assert result["query"] == "osm:shop=wine"
    assert result["source_metadata"]["osm_ref"] == "node/123"
    assert result["phone"] == "+1 555 0100"
    assert result["address"] == "Market Street 10, 10001 Example City"


def test_normalize_osm_payload_deduplicates_by_domain() -> None:
    payload = {
        "elements": [
            {
                "type": "node",
                "id": 1,
                "tags": {
                    "name": "Branch One",
                    "shop": "wine",
                    "website": "https://example.test/amager",
                },
            },
            {
                "type": "node",
                "id": 2,
                "tags": {
                    "name": "Branch Two",
                    "shop": "wine",
                    "website": "https://www.example.test/frederiksberg",
                },
            },
        ]
    }

    results, stats = normalize_osm_payload(payload, city="Example City")

    assert len(results) == 1
    assert stats["duplicate_domains"] == 1
    assert stats["available_results"] == 1


def test_normalize_osm_element_supports_no_website_business_with_stable_identity() -> None:
    result = normalize_osm_element(
        {
            "type": "node",
            "id": 456,
            "lat": 55.6761,
            "lon": 12.5683,
            "tags": {
                "name": "Structured Studio",
                "office": "coworking",
                "phone": "+45 12 34 56 78",
                "addr:street": "Examplegade",
                "addr:housenumber": "4",
                "addr:postcode": "2100",
                "addr:city": "Copenhagen",
            },
        },
        city="Copenhagen",
    )

    assert result is not None
    assert result["candidate_url"] == build_structured_identity("openstreetmap", "node/456")
    assert result["source_metadata"]["commercial_website"] == ""
    assert result["source_metadata"]["has_commercial_website"] is False
    assert result["maps_url"].startswith("https://www.openstreetmap.org/")


def test_normalize_osm_payload_deduplicates_repeated_no_website_osm_identity() -> None:
    payload = {
        "elements": [
            {
                "type": "node",
                "id": 77,
                "lat": 55.67,
                "lon": 12.56,
                "tags": {"name": "Identity One", "office": "coworking"},
            },
            {
                "type": "node",
                "id": 77,
                "lat": 55.67,
                "lon": 12.56,
                "tags": {"name": "Identity One Duplicate", "office": "coworking"},
            },
        ]
    }

    results, stats = normalize_osm_payload(payload, city="Copenhagen")

    assert len(results) == 1
    assert results[0]["candidate_url"] == build_structured_identity("openstreetmap", "node/77")
    assert stats["without_website"] == 2
    assert stats["duplicate_domains"] == 1


def test_normalize_osm_payload_supports_stable_batches_and_category_filter() -> None:
    payload = {
        "elements": [
            {"type": "node", "id": 1, "tags": {"name": "Zulu Cafe", "amenity": "cafe", "website": "https://zulu.test"}},
            {"type": "node", "id": 2, "tags": {"name": "Alpha Shop", "shop": "wine", "website": "https://alpha.test"}},
            {"type": "node", "id": 3, "tags": {"name": "Bravo Cafe", "amenity": "cafe", "website": "https://bravo.test"}},
            {"type": "node", "id": 4, "tags": {"name": "Beta Shop", "shop": "clothes", "website": "https://beta.test"}},
        ]
    }

    filtered, filter_stats = normalize_osm_payload(payload, city="Example City", categories=["retail_chain"])
    batched, batch_stats = normalize_osm_payload(payload, city="Example City", limit=2, offset=1)

    assert [row["category"] for row in filtered] == ["retail_chain", "retail_chain"]
    assert filter_stats["category_filtered"] == 2
    assert [row["candidate_name"] for row in batched] == ["Alpha Shop", "Zulu Cafe"]
    assert batch_stats["normalized_results"] == 2


def test_fetch_osm_payload_uses_fresh_cache_without_network(tmp_path: Path) -> None:
    cache_path = tmp_path / "osm.json"
    payload = {"elements": [{"type": "node", "id": 1, "tags": {"name": "Cached", "shop": "wine", "website": "https://cached.test"}}]}
    cache_path.write_text(json.dumps(payload), encoding="utf-8")

    result = fetch_osm_payload(cache_path=cache_path, cache_ttl_seconds=3600, http_post=lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("network should not run")))

    assert result == payload


def test_fetch_osm_payload_falls_back_to_stale_cache_on_network_failure(tmp_path: Path) -> None:
    cache_path = tmp_path / "osm-stale.json"
    payload = {"elements": [{"type": "node", "id": 1, "tags": {"name": "Cached", "shop": "wine", "website": "https://cached.test"}}]}
    cache_path.write_text(json.dumps(payload), encoding="utf-8")

    stale_result = fetch_osm_payload(
        cache_path=cache_path,
        cache_ttl_seconds=0,
        http_post=lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("boom")),
    )

    assert stale_result == payload


def test_search_osm_businesses_stays_offline_with_synthetic_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        osm_service,
        "fetch_osm_payload",
        lambda **kwargs: {
            "elements": [
                {
                    "type": "node",
                    "id": 1,
                    "tags": {
                        "name": "Example Hotel",
                        "tourism": "hotel",
                        "website": "https://example-hotel.test",
                    },
                }
            ]
        },
    )

    summary = search_osm_businesses(city="Example City", limit=1, offset=0)

    assert summary["mode_used"] == "osm"
    assert len(summary["results"]) == 1
    assert summary["results"][0]["source"] == "openstreetmap"


def test_fetch_osm_payload_raises_without_cache_or_requests() -> None:
    original_requests = osm_service.requests
    osm_service.requests = None
    try:
        with pytest.raises(OSMUnavailableError):
            fetch_osm_payload(use_cache=False, http_post=None)
    finally:
        osm_service.requests = original_requests
