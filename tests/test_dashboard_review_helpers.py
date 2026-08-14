from __future__ import annotations

from app.services.dashboard_export import _normalize_top_lead
from app.ui.leads_dashboard import (
    build_dashboard_run_kwargs,
    filter_review_dataframe,
    prepare_dataframe,
)


def test_prepare_dataframe_exposes_discovery_review_fields() -> None:
    frame = prepare_dataframe(
        [
            {
                "id": 1,
                "company_name": "Website-backed Workspace",
                "website": "https://workspace.example.com",
                "domain": "workspace.example.com",
                "source": "openstreetmap",
                "category": "coworking",
                "city": "Copenhagen",
                "review_label": "good",
                "lead_score": 13,
            },
            {
                "id": 2,
                "company_name": "Structured Venue",
                "website": "structured://openstreetmap/node/2",
                "domain": "",
                "source": "openstreetmap",
                "category": "event_venue",
                "city": "Copenhagen",
                "review_label": "",
                "lead_score": 6,
            },
        ]
    )

    website_backed = frame[frame["id"] == 1].iloc[0]
    structured = frame[frame["id"] == 2].iloc[0]

    assert website_backed["source_label"] == "OpenStreetMap"
    assert website_backed["discovery_mode"] == "osm"
    assert bool(website_backed["has_commercial_website"]) is True
    assert website_backed["commercial_website"] == "https://workspace.example.com"
    assert website_backed["commercial_domain"] == "workspace.example.com"
    assert website_backed["review_state"] == "Accepted"

    assert bool(structured["has_commercial_website"]) is False
    assert structured["commercial_website"] == ""
    assert structured["commercial_domain"] == ""
    assert structured["structured_record_status"] == "Structured record without commercial website"
    assert structured["review_state"] == "Unreviewed"


def test_filter_review_dataframe_supports_source_category_website_and_review_filters() -> None:
    frame = prepare_dataframe(
        [
            {
                "id": 1,
                "company_name": "Structured Venue",
                "website": "structured://openstreetmap/node/10",
                "domain": "",
                "source": "openstreetmap",
                "category": "event_venue",
                "city": "Copenhagen",
                "review_label": "",
                "contact_stage": "new",
                "lead_score": 5,
            },
            {
                "id": 2,
                "company_name": "Web Hotel",
                "website": "https://hotel.example.com",
                "domain": "hotel.example.com",
                "source": "brave_search",
                "category": "hotel",
                "city": "Copenhagen",
                "review_label": "good",
                "contact_stage": "reviewed",
                "lead_score": 14,
            },
        ]
    )

    filtered = filter_review_dataframe(
        frame,
        discovery_source="OpenStreetMap",
        website_availability="No commercial website",
        review_state="Unreviewed",
        category="event_venue",
    )

    assert filtered["id"].tolist() == [1]


def test_build_dashboard_run_kwargs_applies_osm_only_controls() -> None:
    web_kwargs = build_dashboard_run_kwargs(search_mode="mock", dry_run=True, structured_result_limit=50, structured_result_offset=3)
    osm_kwargs = build_dashboard_run_kwargs(search_mode="osm", dry_run=False, structured_result_limit=50, structured_result_offset=3)

    assert web_kwargs == {"dry_run": True}
    assert osm_kwargs["dry_run"] is False
    assert osm_kwargs["candidate_limit"] == 50
    assert osm_kwargs["candidate_offset"] == 3
    assert "structured_bbox" in osm_kwargs


def test_export_preserves_expected_public_fields_without_structured_identity_leakage() -> None:
    exported = _normalize_top_lead(
        {
            "company_name": "Structured Venue",
            "website": "structured://openstreetmap/node/40",
            "domain": "",
            "source": "openstreetmap",
            "category": "event_venue",
            "city": "Copenhagen",
            "contact_email": "",
            "phone": "+45 12 34 56 78",
            "address": "Examplegade 8, 2100 Copenhagen",
            "status": "new",
            "likely_noise": 0,
            "review_label": "",
            "contact_stage": "new",
            "outreach_priority": "low",
            "lead_score": 6,
            "score": None,
            "last_seen_at": "",
            "created_at": "",
            "last_run_id": 1,
        }
    )

    assert exported["commercial_website"] == ""
    assert exported["commercial_domain"] == ""
    assert exported["discovery_source"] == "openstreetmap"
    assert exported["category"] == "event_venue"
    assert exported["phone"] == "+45 12 34 56 78"
