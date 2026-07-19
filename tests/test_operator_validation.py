from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.agents.lead_hunter import (
    calculate_operator_score_v2,
    classify_operator_subtype,
    suppressed_domain_reason,
    should_discard_lead,
    validate_operator,
    LeadHunter,
)
from app.db.database import count_leads, init_db


def _lead(
    domain: str,
    *,
    text: str,
    is_denmark: int = 1,
    is_copenhagen_like: int = 1,
    operator_type: str = "unknown",
    contact_email: str | None = "ops@example.com",
    phone: str | None = "+4511223344",
    contact_page: str | None = "https://operator.example.com/contact",
    linkedin_url: str | None = "https://linkedin.com/company/example",
    address: str = "Copenhagen",
) -> dict[str, object]:
    return {
        "company_name": domain.split(".")[0].replace("-", " ").title(),
        "website": f"https://{domain}",
        "domain": domain,
        "notes": text,
        "address": address if is_copenhagen_like else "",
        "contact_email": contact_email,
        "phone": phone,
        "contact_page": contact_page,
        "linkedin_url": linkedin_url,
        "city": "Copenhagen",
        "is_denmark": is_denmark,
        "is_copenhagen_like": is_copenhagen_like,
        "enrichment": {
            "operator_type": operator_type,
            "business_summary": text,
            "offered_services_text": text,
            "fit_reason": text,
            "recommended_angle": text,
        },
    }


@pytest.mark.parametrize(
    ("domain", "text", "expected_reason"),
    [
        ("travel-media.example.com", "media company editorial travel magazine", "not_operator_media"),
        ("venue-marketplace.example.com", "marketplace for venue listings", "not_operator_marketplace"),
        ("office-listings.example.com", "find and compare office listings", "not_operator_marketplace"),
        ("global-facilities.example.com", "facility management and integrated facilities services", "not_operator_fm_provider"),
        ("support-services.example.com", "support services and catering services provider", "not_operator_fm_provider"),
        ("rental-law-guide.example.com", "legal advisor on the danish rent act", "not_operator_advisor"),
        ("property-directory.example.com", "directory and property listings platform", "not_operator_directory"),
        ("sales-intel.example.com", "sales intelligence saas software platform", "not_operator_software"),
    ],
)
def test_validate_operator_rejects_known_non_operators(domain: str, text: str, expected_reason: str) -> None:
    valid, reason = validate_operator(_lead(domain, text=text))

    assert valid is False
    assert reason == expected_reason


def test_validate_operator_rejects_wrong_geo() -> None:
    valid, reason = validate_operator(
        _lead(
            "hands-on-homes.example.com",
            text="property management and tenant services",
            is_denmark=0,
            is_copenhagen_like=0,
            phone=None,
        )
    )

    assert valid is False
    assert reason == "not_operator_wrong_geo"


@pytest.mark.parametrize(
    ("domain", "text", "operator_type"),
    [
        ("table-group.example.com", "restaurant group operates multiple restaurants with daily diners", "unknown"),
        ("canal-hotel.example.com", "hotel operator with rooms and ongoing guest stays", "short_term_operator"),
        ("workspace-labs.example.com", "coworking workspace operator with member operations", "coworking"),
        ("northstay.example.com", "serviced apartments operator with guest stays and units", "short_term_operator"),
        ("gueststay.example.com", "serviced apartments with recurring guest operations", "short_term_operator"),
    ],
)
def test_validate_operator_allows_known_operator_patterns(domain: str, text: str, operator_type: str) -> None:
    valid, reason = validate_operator(_lead(domain, text=text, operator_type=operator_type))

    assert valid is True
    assert reason == "operator_validated"


def test_should_discard_uses_operator_reason_codes() -> None:
    lead = _lead("venue-marketplace.example.com", text="marketplace venue listings")
    should_discard, _, discard_reason = should_discard_lead(lead)

    assert should_discard is True
    assert discard_reason == "not_operator_marketplace"
    assert lead["is_operator"] == 0


def test_should_discard_marks_valid_operator() -> None:
    lead = _lead(
        "table-group.example.com",
        text="restaurant group operates multiple restaurants with daily diners",
    )
    should_discard, _, discard_reason = should_discard_lead(lead)

    assert should_discard is False
    assert discard_reason is None
    assert lead["is_operator"] == 1


@pytest.mark.parametrize(
    ("domain", "text", "expected_subtype", "expected_angle"),
    [
        (
            "table-group.example.com",
            (
                "restaurant group operates multiple restaurants with booking tables, "
                "daily operations and recurring diners"
            ),
            "restaurant_group",
            "hospitality_maintenance_support",
        ),
        (
            "canal-hotel.example.com",
            "hotel group operates rooms, reception and meeting rooms with recurring guest stays",
            "hotel",
            "hospitality_facilities_support",
        ),
        (
            "workspace-labs.example.com",
            (
                "coworking operator runs shared office workspace with private office, "
                "dedicated desk, meeting rooms and recurring members"
            ),
            "coworking",
            "coworking_facilities_support",
        ),
        (
            "northstay.example.com",
            (
                "serviced apartments operator with furnished apartments for short stay, "
                "long stay and recurring guest stays"
            ),
            "serviced_apartments",
            "inspection_turnover_support",
        ),
        (
            "gueststay.example.com",
            (
                "apartment hotel operator with serviced apartments for recurring guest stays, "
                "long stay residents and daily operations"
            ),
            "serviced_apartments",
            "inspection_turnover_support",
        ),
        (
            "housing-board.example.com",
            (
                "andelsboligforening housing association board manages residents, units, "
                "staircases and shared systems with ongoing operations"
            ),
            "housing_association",
            "property_operations_support",
        ),
    ],
)
def test_phase2_classifies_operator_subtype_and_angle(
    domain: str, text: str, expected_subtype: str, expected_angle: str
) -> None:
    lead = _lead(domain, text=text)
    should_discard, _, discard_reason = should_discard_lead(lead)

    assert should_discard is False
    assert discard_reason is None
    assert lead["operator_subtype"] == expected_subtype
    assert classify_operator_subtype(lead) == expected_subtype
    assert isinstance(lead["enrichment"], dict)
    assert lead["enrichment"]["recommended_angle"] == expected_angle


def test_phase2_scoring_v2_applies_for_valid_operator() -> None:
    lead = _lead(
        "canal-hotel.example.com",
        text=(
            "hotel operator with rooms, reception, meeting rooms, guest stays, "
            "multiple locations and daily operations"
        ),
    )
    should_discard, _, discard_reason = should_discard_lead(lead)

    assert should_discard is False
    assert discard_reason is None
    assert int(lead["lead_score"]) >= 16
    assert lead["outreach_priority"] == "high"


def test_phase2_scoring_v2_non_operator_never_reaches_medium_or_high() -> None:
    non_operator = _lead(
        "venue-marketplace.example.com",
        text="marketplace platform with multiple locations and daily operations",
        contact_email=None,
        phone=None,
        contact_page=None,
        linkedin_url=None,
    )
    non_operator["is_operator"] = 0
    non_operator["operator_subtype"] = "unknown"

    assert calculate_operator_score_v2(non_operator) < 8


@pytest.mark.parametrize(
    ("url", "expected_reason"),
    [
        ("https://travel-media.example.com", "media"),
        ("https://venue-marketplace.example.com/copenhagen", "marketplace"),
        ("https://office-listings.example.com/denmark", "marketplace"),
        ("https://local-space-portal.example.com", "marketplace"),
        ("https://global-facilities.example.com", "fm_provider"),
        ("https://support-services.example.com", "fm_provider"),
        ("https://rental-law-guide.example.com", "advisor"),
        ("https://hands-on-homes.example.com", "wrong_geo"),
    ],
)
def test_phase3a_suppressed_domains(url: str, expected_reason: str) -> None:
    match = suppressed_domain_reason(url)

    assert match is not None
    _, reason = match
    assert reason == expected_reason


@pytest.mark.parametrize(
    "url",
    [
        "https://table-group.example.com",
        "https://canal-hotel.example.com",
        "https://workspace-labs.example.com",
        "https://northstay.example.com",
        "https://gueststay.example.com",
    ],
)
def test_phase3a_valid_domains_not_suppressed(url: str) -> None:
    assert suppressed_domain_reason(url) is None


def test_phase3a_suppression_runs_before_extraction(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    init_db(connection)

    monkeypatch.setattr(
        "app.agents.lead_hunter.build_search_plan",
        lambda categories=None, city="Copenhagen": [{"category": "hospitality", "query": "test query"}],
    )
    monkeypatch.setattr(
        "app.agents.lead_hunter.search_leads",
        lambda **kwargs: {
            "mode_used": "mock",
            "results": [
                {
                    "source": "unit_test",
                    "title": "Venue Marketplace",
                    "url": "https://venue-marketplace.example.com/copenhagen",
                    "snippet": "marketplace",
                    "query": "test query",
                    "source_query": "test query",
                }
            ],
        },
    )

    def _extract_should_not_run(*args, **kwargs):
        raise AssertionError("extract_lead must not run for suppressed domains")

    monkeypatch.setattr("app.agents.lead_hunter.extract_lead", _extract_should_not_run)

    hunter = LeadHunter(connection)
    summary = hunter.run(search_mode="mock", limit_per_query=1)

    search_result_row = connection.execute("SELECT outcome, reason FROM search_results LIMIT 1").fetchone()
    assert search_result_row is not None
    assert search_result_row["outcome"] == "suppressed"
    assert search_result_row["reason"] == "suppressed_domain:marketplace"
    assert summary["suppressed_results"] == 1
    assert summary["suppressed_marketplace"] == 1
    assert count_leads(connection=connection) == 0

    connection.close()
