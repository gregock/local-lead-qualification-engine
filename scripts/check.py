"""Canonical offline validation entrypoint for the repository."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from unittest.mock import patch


ROOT_DIR = Path(__file__).resolve().parents[1]
SYNTHETIC_LEADS_PATH = ROOT_DIR / "examples" / "synthetic-leads.json"
SYNTHETIC_OSM_PATH = ROOT_DIR / "examples" / "synthetic-osm-elements.json"
SYNTHETIC_PLACES_PATH = ROOT_DIR / "examples" / "synthetic-places-responses.json"


def _run_step(name: str, command: list[str]) -> None:
    print(f"==> {name}")
    print(" ".join(command))
    completed = subprocess.run(command, cwd=ROOT_DIR, check=False)
    if completed.returncode != 0:
        raise SystemExit(completed.returncode)


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_synthetic_query_fixtures() -> list[dict[str, Any]]:
    payload = _load_json(SYNTHETIC_LEADS_PATH)
    return [item for item in payload if isinstance(item, dict)]


def _build_mock_results_by_category(fixtures: list[dict[str, Any]]) -> dict[str, list[dict[str, str]]]:
    grouped: dict[str, list[dict[str, str]]] = {}
    for item in fixtures:
        category = str(item.get("category") or "").strip()
        title = str(item.get("title") or item.get("company_name") or "").strip()
        url = str(item.get("url") or item.get("website") or "").strip()
        snippet = str(item.get("snippet") or item.get("business_summary") or "").strip()
        if not category or not title or not url:
            continue
        grouped.setdefault(category, []).append({"title": title, "url": url, "snippet": snippet})
    return grouped


def _load_synthetic_osm_payload() -> dict[str, Any]:
    payload = _load_json(SYNTHETIC_OSM_PATH)
    if not isinstance(payload, dict):
        raise SystemExit(f"Invalid synthetic OSM payload fixture: {SYNTHETIC_OSM_PATH}")
    return payload


def _load_synthetic_places_payload() -> dict[str, Any]:
    payload = _load_json(SYNTHETIC_PLACES_PATH)
    if not isinstance(payload, dict):
        raise SystemExit(f"Invalid synthetic Places payload fixture: {SYNTHETIC_PLACES_PATH}")
    return payload


def _fixture_page(
    *,
    domain: str,
    text: str,
    contact_email: str | None,
    phone: str | None,
    address: str | None,
    postal_code: str | None,
    maps_url: str | None,
    contact_page: str | None,
) -> dict[str, Any]:
    return {
        "contact_email": contact_email,
        "phone": phone,
        "address": address,
        "postal_code": postal_code,
        "maps_url": maps_url,
        "contact_page": contact_page,
        "linkedin_url": None,
        "notes": None,
        "og_site_name": None,
        "json_ld_name": None,
        "og_title": None,
        "page_title": None,
        "first_heading": None,
        "text": text,
        "signals": [],
        "contact_form_detected": False,
        "keyword_links": [],
        "domain": domain,
        "company_summary": text,
        "cvr": None,
        "key_contacts": [],
    }


def _synthetic_website_pages() -> dict[str, dict[str, Any]]:
    return {
        "https://north-pier-workspace.example.com": _fixture_page(
            domain="north-pier-workspace.example.com",
            text=(
                "Coworking operator in Copenhagen with multiple locations, meeting rooms, "
                "workspace facilities, and recurring member operations."
            ),
            contact_email="hello@north-pier-workspace.example.com",
            phone="+4500003001",
            address="Examplegade 10, 2100 Copenhagen",
            postal_code="2100",
            maps_url="https://maps.example.test/north-pier-workspace",
            contact_page="https://north-pier-workspace.example.com/contact",
        )
    }


def _offline_query_plan() -> list[dict[str, str]]:
    return [
        {
            "category": "coworking",
            "operator_subtype": "coworking",
            "query": "synthetic coworking discovery",
            "city": "Copenhagen",
        },
        {
            "category": "hotel",
            "operator_subtype": "hotel",
            "query": "synthetic hotel discovery",
            "city": "Copenhagen",
        },
    ]


def _network_guard(*args, **kwargs):  # noqa: ANN002, ANN003
    raise AssertionError("Offline check attempted an external network/provider call")


def _normal_db_snapshot(default_db_path: Path) -> tuple[bool, int]:
    if not default_db_path.exists():
        return (False, 0)
    connection = sqlite3.connect(default_db_path)
    try:
        count = int(connection.execute("SELECT COUNT(*) FROM leads").fetchone()[0])
    finally:
        connection.close()
    return (True, count)


def _fetch_leads(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT
            id,
            company_name,
            website,
            domain,
            source,
            source_query,
            category,
            city,
            contact_email,
            phone,
            address,
            review_label,
            contact_stage,
            lead_score
        FROM leads
        ORDER BY id
        """
    ).fetchall()
    return [dict(row) for row in rows]


def _run_demo_hunter(db_path: Path) -> dict[str, Any]:
    from app.agents.lead_hunter import LeadHunter
    from app.db.database import DEFAULT_DB_PATH, get_connection, init_db
    from app.services.dashboard_export import _normalize_top_lead
    from app.services.extract_service import _extract_domain
    from app.ui.leads_dashboard import prepare_dataframe
    from scripts.run_hunter import open_hunter_connection

    query_fixtures = _load_synthetic_query_fixtures()
    mock_results = _build_mock_results_by_category(query_fixtures)
    osm_payload = _load_synthetic_osm_payload()
    website_pages = _synthetic_website_pages()
    normal_db_before = _normal_db_snapshot(DEFAULT_DB_PATH)

    demo_connection = open_hunter_connection(dry_run=False, db_path=str(db_path))
    init_db(demo_connection)

    with ExitStack() as stack:
        stack.enter_context(patch("app.services.search_service.MOCK_RESULTS", mock_results))
        stack.enter_context(patch("app.agents.lead_hunter.build_search_plan", lambda **kwargs: _offline_query_plan()))
        stack.enter_context(patch("app.services.osm_service.fetch_osm_payload", lambda **kwargs: osm_payload))
        stack.enter_context(
            patch(
                "app.services.extract_service._resolve_website",
                lambda website: (website, None, "offline_synthetic_fixture"),
            )
        )
        stack.enter_context(
            patch(
                "app.services.extract_service._extract_website_data",
                lambda website, initial_html=None: website_pages.get(
                    website,
                    _fixture_page(
                        domain=_extract_domain(website),
                        text="Synthetic offline page",
                        contact_email=None,
                        phone=None,
                        address=None,
                        postal_code=None,
                        maps_url=None,
                        contact_page=None,
                    ),
                ),
            )
        )
        stack.enter_context(patch("app.services.search_service._search_brave", _network_guard))
        stack.enter_context(patch("app.services.search_service._search_ddgs", _network_guard))
        stack.enter_context(patch("app.services.osm_service.requests", None))
        stack.enter_context(patch("app.services.extract_service.requests", None))

        hunter = LeadHunter(demo_connection)
        query_summary = hunter.run(
            search_mode="mock",
            categories=["coworking", "hotel"],
            max_queries=2,
            limit_per_query=3,
            dry_run=False,
        )
        osm_summary = hunter.run(
            search_mode="osm",
            dry_run=False,
            candidate_limit=10,
            candidate_offset=0,
        )

    leads = _fetch_leads(demo_connection)
    review_frame = prepare_dataframe(leads)
    exported_top_leads = [
        _normalize_top_lead(
            {
                **lead,
                "status": "new",
                "likely_noise": 0,
                "outreach_priority": lead.get("outreach_priority"),
                "score": None,
                "last_seen_at": "",
                "created_at": "",
                "last_run_id": 1,
            }
        )
        for lead in leads
    ]
    search_outcomes = [dict(row) for row in demo_connection.execute("SELECT source, url, outcome, reason FROM search_results ORDER BY id")]
    demo_connection.close()

    normal_db_after = _normal_db_snapshot(DEFAULT_DB_PATH)
    if normal_db_before != normal_db_after:
        raise SystemExit("Offline demo touched the normal application database")

    query_lead = next((lead for lead in leads if lead["source"] == "mock_search" and lead["company_name"] == "Harbor Workspace Studio"), None)
    osm_website_lead = next((lead for lead in leads if lead["source"] == "openstreetmap" and lead["company_name"] == "North Pier Workspace"), None)
    osm_nowebsite_lead = next((lead for lead in leads if lead["source"] == "openstreetmap" and lead["company_name"] == "Signal Hall Workspace"), None)

    if query_lead is None:
        raise SystemExit("Query-driven synthetic lead did not persist")
    if osm_website_lead is None:
        raise SystemExit("Website-backed OSM lead did not persist")
    if osm_nowebsite_lead is None:
        raise SystemExit("No-website OSM lead did not persist")
    if str(osm_nowebsite_lead.get("domain") or "").strip():
        raise SystemExit("No-website OSM lead should have blank commercial domain internally")
    if not str(osm_nowebsite_lead.get("website") or "").startswith("structured://"):
        raise SystemExit("No-website OSM lead did not retain internal structured identity")

    review_row = review_frame[review_frame["company_name"] == "Signal Hall Workspace"].iloc[0]
    if str(review_row.get("commercial_website") or "").strip():
        raise SystemExit("Structured identity leaked into review commercial website field")
    if str(review_row.get("commercial_domain") or "").strip():
        raise SystemExit("Structured identity leaked into review commercial domain field")

    exported_row = next((row for row in exported_top_leads if row.get("name") == "Signal Hall Workspace"), None)
    if exported_row is None:
        raise SystemExit("No-website OSM lead missing from export normalization check")
    if str(exported_row.get("commercial_website") or "").strip():
        raise SystemExit("Structured identity leaked into export commercial website field")
    if str(exported_row.get("commercial_domain") or "").strip():
        raise SystemExit("Structured identity leaked into export commercial domain field")

    duplicate_query_leads = [lead for lead in leads if _extract_domain(str(lead.get("website") or "")) == "harbor-workspace.example.com"]
    if len(duplicate_query_leads) != 1:
        raise SystemExit("Duplicate website/domain candidate created a duplicate persisted lead")

    duplicate_osm_identity_leads = [lead for lead in leads if str(lead.get("website") or "") == "structured://openstreetmap/node/910002"]
    if len(duplicate_osm_identity_leads) != 1:
        raise SystemExit("Repeated OSM structured identity created duplicate persisted leads")

    if any(lead["company_name"] == "Office Listing Exchange" for lead in leads):
        raise SystemExit("Rejected/noisy query-driven candidate persisted unexpectedly")
    if any(lead["company_name"] == "Social Fitness Listing" for lead in leads):
        raise SystemExit("Social-only OSM website candidate persisted unexpectedly")

    if not any(row.get("outcome") == "suppressed" and "office-listings.example.com" in str(row.get("url") or "") for row in search_outcomes):
        raise SystemExit("Invalid/noisy candidate was not rejected as expected")
    if int(osm_summary.get("processed_results") or 0) != 2:
        raise SystemExit("Structured OSM normalization did not collapse repeated identity as expected")

    modes = sorted({str(item or "").strip() for item in review_frame["discovery_mode"].tolist() if str(item or "").strip()})
    if len(modes) < 2:
        raise SystemExit("Expected at least two discovery modes in review data")

    sources = sorted({str(lead.get("source") or "").strip() for lead in leads if str(lead.get("source") or "").strip()})
    if "mock_search" not in sources or "openstreetmap" not in sources:
        raise SystemExit("Source provenance was not retained across multi-source demo")

    return {
        "query_summary": query_summary,
        "osm_summary": osm_summary,
        "lead_count": len(leads),
        "sources": sources,
        "modes": modes,
        "lead_names": [str(lead.get("company_name") or "") for lead in leads],
        "normal_db_touched": False,
    }


def _run_places_demo() -> dict[str, Any]:
    from app.services.google_places_pilot import run_google_places_gap_fill
    from app.services.extract_service import _extract_domain

    payloads = _load_synthetic_places_payload()
    cache_calls: list[str] = []
    website_pages = _synthetic_website_pages()

    def candidate_lookup(candidate: dict[str, Any]) -> dict[str, Any]:
        cache_calls.append(str(candidate["structured_identity"]))
        return payloads["matched_accept_website"]

    matched_candidate = {
        "title": "North Pier Workspace",
        "candidate_name": "North Pier Workspace",
        "url": "structured://openstreetmap/node/910001",
        "candidate_url": "structured://openstreetmap/node/910001",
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
    ambiguous_candidate = {
        **matched_candidate,
        "title": "Signal Hall Workspace",
        "candidate_name": "Signal Hall Workspace",
        "url": "structured://openstreetmap/node/910002",
        "candidate_url": "structured://openstreetmap/node/910002",
        "phone": "+45 00 00 30 02",
        "address": "Pilotvej 2, 2300 Copenhagen",
        "postal_code": "2300",
        "source_metadata": {
            **matched_candidate["source_metadata"],
            "osm_ref": "node/910002",
            "phone": "+45 00 00 30 02",
            "address": "Pilotvej 2, 2300 Copenhagen",
            "postal_code": "2300",
            "coordinates": [55.6700, 12.5800],
        },
    }
    rejected_website_candidate = {
        **matched_candidate,
        "title": "Social Fitness Listing",
        "candidate_name": "Social Fitness Listing",
        "url": "structured://openstreetmap/node/910003",
        "candidate_url": "structured://openstreetmap/node/910003",
        "category": "fitness",
        "phone": "+45 00 00 90 01",
        "address": "Harbor Road 5, 1400 Copenhagen",
        "postal_code": "1400",
        "snippet": "Structured fitness operator with recurring member operations.",
        "description": "Structured fitness operator with recurring member operations.",
        "source_metadata": {
            **matched_candidate["source_metadata"],
            "osm_ref": "node/910003",
            "phone": "+45 00 00 90 01",
            "address": "Harbor Road 5, 1400 Copenhagen",
            "postal_code": "1400",
            "coordinates": [55.68, 12.59],
            "category_family": "fitness",
        },
    }

    with tempfile.TemporaryDirectory(prefix="lead-qualification-places-check-") as tmp_dir:
        cache_path = Path(tmp_dir) / "places-cache.json"
        with ExitStack() as stack:
            stack.enter_context(
                patch(
                    "app.services.extract_service._resolve_website",
                    lambda website: (website, None, "offline_synthetic_fixture"),
                )
            )
            stack.enter_context(
                patch(
                    "app.services.extract_service._extract_website_data",
                    lambda website, initial_html=None: website_pages.get(
                        website,
                        _fixture_page(
                            domain=_extract_domain(website),
                            text="Synthetic offline page",
                            contact_email=None,
                            phone=None,
                            address=None,
                            postal_code=None,
                            maps_url=None,
                            contact_page=None,
                        ),
                    ),
                )
            )
            stack.enter_context(patch("app.services.extract_service.requests", None))

            matched = run_google_places_gap_fill(
                matched_candidate,
                cache_path=cache_path,
                lookup_client=candidate_lookup,
                default_country_code="+45",
            )
            cached = run_google_places_gap_fill(
                matched_candidate,
                cache_path=cache_path,
                lookup_client=lambda candidate: (_ for _ in ()).throw(AssertionError("cache was not reused")),
                default_country_code="+45",
            )
            ambiguous = run_google_places_gap_fill(
                ambiguous_candidate,
                cache_path=cache_path,
                lookup_client=lambda candidate: payloads["ambiguous_match"],
                default_country_code="+45",
            )
            rejected_website = run_google_places_gap_fill(
                rejected_website_candidate,
                cache_path=cache_path,
                lookup_client=lambda candidate: payloads["matched_reject_website"],
                default_country_code="+45",
            )

    if matched["status"] != "matched" or matched["website_status"] != "accepted":
        raise SystemExit("Synthetic Places matched case failed")
    if cached["cached"] is not True:
        raise SystemExit("Synthetic Places cache reuse failed")
    if ambiguous["status"] != "ambiguous":
        raise SystemExit("Synthetic Places ambiguous case failed")
    if rejected_website["status"] != "matched" or rejected_website["website_status"] != "rejected":
        raise SystemExit("Synthetic Places rejected-website case failed")
    if len(cache_calls) != 1:
        raise SystemExit("Synthetic Places cache unexpectedly repeated the lookup")

    return {
        "matched": matched,
        "cached": cached,
        "ambiguous": ambiguous,
        "rejected_website": rejected_website,
    }


def run_offline_multisource_demo() -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="lead-qualification-check-") as tmp_dir:
        db_path = Path(tmp_dir) / "offline-demo.db"
        result = _run_demo_hunter(db_path)
    places_result = _run_places_demo()

    print("Local Lead Qualification Engine — offline check")
    print()
    print("Query-driven discovery: OK")
    print("Structured OSM discovery: OK")
    print("No-website identity handling: OK")
    print("Domain dedupe: OK")
    print("Structured identity dedupe: OK")
    print("Export masking: OK")
    print("Places gap fill: OK")
    print(f"Discovery sources: {', '.join(result['sources'])}")
    print(f"Discovery modes: {', '.join(result['modes'])}")
    print(f"Persistent production DB touched: {'YES' if result['normal_db_touched'] else 'NO'}")
    print()
    print("Offline multi-source demo: PASS")
    result["places_demo"] = places_result
    return result


def main() -> None:
    _run_step("pytest", [sys.executable, "-m", "pytest", "-q"])
    run_offline_multisource_demo()


if __name__ == "__main__":
    main()
