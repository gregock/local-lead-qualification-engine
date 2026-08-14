from __future__ import annotations

from app.db.database import build_structured_identity
from app.services.dashboard_export import _normalize_top_lead
from app.services.extract_service import extract_lead
from app.ui.leads_dashboard import prepare_dataframe


def test_extract_lead_handles_structured_no_website_result_without_fetching() -> None:
    identity = build_structured_identity("openstreetmap", "node/900")

    lead = extract_lead(
        result={
            "title": "Identity Workspace",
            "candidate_name": "Identity Workspace",
            "url": identity,
            "candidate_url": identity,
            "snippet": "OpenStreetMap structured business: workspace; office=coworking",
            "source": "openstreetmap",
            "source_query": "osm:office=coworking",
            "query": "osm:office=coworking",
            "category": "coworking",
            "city": "Copenhagen",
            "phone": "+45 12 34 56 78",
            "address": "Examplegade 8, 2100 Copenhagen",
            "postal_code": "2100",
            "maps_url": "https://www.openstreetmap.org/?mlat=55.67&mlon=12.56#map=19/55.67/12.56",
            "source_metadata": {
                "osm_ref": "node/900",
                "category_family": "workspace",
                "tag_summary": {"office": "coworking"},
                "has_commercial_website": False,
                "commercial_website": "",
            },
        }
    )

    assert lead["website"] == identity
    assert lead["domain"] == ""
    assert lead["maps_url"].startswith("https://www.openstreetmap.org/")
    assert lead["is_denmark"] == 1
    assert lead["is_copenhagen_like"] == 1


def test_dashboard_and_export_blank_public_website_for_structured_identity() -> None:
    identity = build_structured_identity("openstreetmap", "node/901")

    dataframe = prepare_dataframe(
        [
            {
                "id": 1,
                "company_name": "Identity Venue",
                "website": identity,
                "domain": "",
                "source": "openstreetmap",
                "category": "event_venue",
                "city": "Copenhagen",
            }
        ]
    )
    exported = _normalize_top_lead(
        {
            "company_name": "Identity Venue",
            "website": identity,
            "domain": "",
            "category": "event_venue",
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

    assert dataframe.iloc[0]["domain"] == ""
    assert exported["commercial_website"] == ""
    assert exported["commercial_domain"] == ""
