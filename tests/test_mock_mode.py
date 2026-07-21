from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.agents.lead_hunter import LeadHunter, validate_operator
from app.db.database import count_leads, init_db


def _memory_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    init_db(connection)
    return connection


def test_mock_mode_avoids_extraction_network_path(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = _memory_connection()

    monkeypatch.setattr(
        "app.agents.lead_hunter.build_search_plan",
        lambda **kwargs: [{"category": "hotel", "operator_subtype": "hotel", "query": "hotel copenhagen"}],
    )

    def _extract_should_not_run(*args, **kwargs):
        raise AssertionError("extract_lead must not run in explicit mock mode")

    monkeypatch.setattr("app.agents.lead_hunter.extract_lead", _extract_should_not_run)

    summary = LeadHunter(connection).run(search_mode="mock", limit_per_query=1)

    assert summary["inserted_leads"] == 1
    assert count_leads(connection) == 1
    connection.close()


def test_mock_mode_inserts_reviewable_synthetic_leads() -> None:
    connection = _memory_connection()

    summary = LeadHunter(connection).run(
        search_mode="mock",
        categories=["hotel", "coworking"],
        max_queries=2,
        limit_per_query=1,
    )

    rows = connection.execute(
        """
        SELECT company_name, source, review_label, contact_email, phone, is_operator, lead_score, outreach_priority
        FROM leads
        ORDER BY website
        """
    ).fetchall()

    assert summary["inserted_leads"] == 2
    assert len(rows) == 2
    assert all(row["source"] == "mock_search" for row in rows)
    assert all((row["review_label"] or "") == "" for row in rows)
    assert all(row["contact_email"] for row in rows)
    assert all(row["phone"] for row in rows)
    assert all(int(row["is_operator"] or 0) == 1 for row in rows)
    assert all(int(row["lead_score"] or 0) >= 8 for row in rows)
    assert all(str(row["outreach_priority"]) in {"medium", "high"} for row in rows)
    connection.close()


def test_repeated_mock_runs_are_deterministic_without_duplicate_leads() -> None:
    connection = _memory_connection()
    hunter = LeadHunter(connection)

    first = hunter.run(search_mode="mock", categories=["hotel"], max_queries=1, limit_per_query=1)
    second = hunter.run(search_mode="mock", categories=["hotel"], max_queries=1, limit_per_query=1)

    lead_rows = connection.execute("SELECT website, source, lead_score FROM leads ORDER BY website").fetchall()
    search_result_rows = connection.execute(
        "SELECT outcome FROM search_results ORDER BY id"
    ).fetchall()

    assert first["inserted_leads"] == 1
    assert second["inserted_leads"] == 0
    assert second["updated_leads"] in {0, 1}
    assert second["duplicate_existing"] + second["updated_leads"] == 1
    assert len(lead_rows) == 1
    assert lead_rows[0]["source"] == "mock_search"
    assert int(lead_rows[0]["lead_score"] or 0) >= 8
    assert [row["outcome"] for row in search_result_rows] == ["inserted_lead", "updated_lead"]
    connection.close()


def test_mock_demo_validation_shape_persists_twelve_scored_leads() -> None:
    connection = _memory_connection()

    summary = LeadHunter(connection).run(search_mode="mock", max_queries=6, limit_per_query=2)

    aggregate = connection.execute(
        """
        SELECT
            COUNT(*) AS lead_count,
            SUM(CASE WHEN source = 'mock_search' THEN 1 ELSE 0 END) AS mock_source_count,
            SUM(CASE WHEN COALESCE(lead_score, 0) >= 8 THEN 1 ELSE 0 END) AS scored_count,
            SUM(CASE WHEN score IS NOT NULL THEN 1 ELSE 0 END) AS legacy_score_count
        FROM leads
        """
    ).fetchone()

    assert summary["inserted_leads"] == 12
    assert summary["total_leads_in_database"] == 12
    assert int(aggregate["lead_count"] or 0) == 12
    assert int(aggregate["mock_source_count"] or 0) == 12
    assert int(aggregate["scored_count"] or 0) == 12
    assert int(aggregate["legacy_score_count"] or 0) == 0
    connection.close()


def test_marketplace_classification_wins_over_directory_overlap() -> None:
    valid, reason = validate_operator(
        {
            "company_name": "Office Listings",
            "website": "https://office-listings.example.com",
            "domain": "office-listings.example.com",
            "notes": "find and compare office listings marketplace",
            "address": "Copenhagen",
            "is_denmark": 1,
            "is_copenhagen_like": 1,
            "enrichment": {
                "operator_type": "unknown",
                "business_summary": "find and compare office listings marketplace",
                "offered_services_text": "find and compare office listings marketplace",
                "fit_reason": "",
                "recommended_angle": "",
            },
        }
    )

    assert valid is False
    assert reason == "not_operator_marketplace"
