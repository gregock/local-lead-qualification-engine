from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.agents.lead_hunter import LeadHunter
from app.db.database import init_db, insert_or_update_lead


def _memory_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    init_db(connection)
    return connection


def _extracted_lead(domain: str, *, source_query: str) -> dict[str, object]:
    return {
        "company_name": "Example Operator",
        "website": f"https://{domain}",
        "domain": domain,
        "source": "unit_test",
        "source_query": source_query,
        "category": "hotel",
        "city": "Copenhagen",
        "notes": "hotel operator with recurring guest operations",
        "is_denmark": 1,
        "is_copenhagen_like": 1,
        "likely_noise": 0,
        "is_operator": 1,
        "operator_subtype": "hotel",
        "lead_score": 16,
        "contact_email": "ops@example.com",
    }


def test_run_level_domain_dedupe_processes_same_domain_once(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = _memory_connection()
    extract_calls: list[str] = []

    monkeypatch.setattr(
        "app.agents.lead_hunter.build_search_plan",
        lambda categories=None, city="Copenhagen": [
            {"category": "hotel", "operator_subtype": "hotel", "query": "query one"},
            {"category": "hotel", "operator_subtype": "hotel", "query": "query two"},
        ],
    )

    def _search_stub(**kwargs):
        query = kwargs.get("query")
        if query == "query one":
            return {
                "mode_used": "mock",
                "results": [
                    {
                        "source": "unit_test",
                        "title": "Example",
                        "url": "https://www.operator.example.com/a",
                        "snippet": "operator page",
                    }
                ],
            }
        return {
            "mode_used": "mock",
            "results": [
                {
                    "source": "unit_test",
                    "title": "Example duplicate",
                    "url": "https://operator.example.com/b",
                    "snippet": "same operator domain",
                }
            ],
        }

    monkeypatch.setattr("app.agents.lead_hunter.search_leads", _search_stub)
    monkeypatch.setattr("app.agents.lead_hunter.should_discard_lead", lambda lead: (False, None, None))

    def _extract_stub(result, category, city):
        extract_calls.append(str(result.get("url") or ""))
        return _extracted_lead("operator.example.com", source_query=str(result.get("query") or ""))

    monkeypatch.setattr("app.agents.lead_hunter.extract_lead", _extract_stub)

    hunter = LeadHunter(connection)
    summary = hunter.run(search_mode="mock", limit_per_query=1)

    rows = connection.execute("SELECT outcome, reason FROM search_results ORDER BY id").fetchall()
    assert len(rows) == 2
    assert len(extract_calls) == 1
    assert rows[0]["outcome"] in {"inserted_lead", "updated_lead"}
    assert rows[1]["outcome"] == "duplicate_current_run"
    assert rows[1]["reason"] == "duplicate_domain_current_run"
    assert summary["duplicate_current_run"] == 1
    assert summary["duplicate_existing"] == 0

    connection.close()


def test_run_level_domain_dedupe_collapses_mobile_subdomain(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = _memory_connection()
    extract_calls: list[str] = []

    monkeypatch.setattr(
        "app.agents.lead_hunter.build_search_plan",
        lambda categories=None, city="Copenhagen": [
            {"category": "hotel", "operator_subtype": "hotel", "query": "query one"},
            {"category": "hotel", "operator_subtype": "hotel", "query": "query two"},
        ],
    )

    def _search_stub(**kwargs):
        query = kwargs.get("query")
        if query == "query one":
            return {
                "mode_used": "mock",
                "results": [
                    {
                        "source": "unit_test",
                        "title": "Example",
                        "url": "https://m.example.dk/a",
                        "snippet": "operator page",
                    }
                ],
            }
        return {
            "mode_used": "mock",
            "results": [
                {
                    "source": "unit_test",
                    "title": "Example duplicate",
                    "url": "https://example.dk/b",
                    "snippet": "same operator domain",
                }
            ],
        }

    monkeypatch.setattr("app.agents.lead_hunter.search_leads", _search_stub)
    monkeypatch.setattr("app.agents.lead_hunter.should_discard_lead", lambda lead: (False, None, None))

    def _extract_stub(result, category, city):
        extract_calls.append(str(result.get("url") or ""))
        return _extracted_lead("example.dk", source_query=str(result.get("query") or ""))

    monkeypatch.setattr("app.agents.lead_hunter.extract_lead", _extract_stub)

    hunter = LeadHunter(connection)
    summary = hunter.run(search_mode="mock", limit_per_query=1)

    rows = connection.execute("SELECT outcome, reason FROM search_results ORDER BY id").fetchall()
    assert len(rows) == 2
    assert len(extract_calls) == 1
    assert rows[0]["outcome"] in {"inserted_lead", "updated_lead"}
    assert rows[1]["outcome"] == "duplicate_current_run"
    assert rows[1]["reason"] == "duplicate_domain_current_run"
    assert summary["duplicate_current_run"] == 1
    assert summary["duplicate_existing"] == 0

    connection.close()


def test_suppression_runs_before_run_level_domain_dedupe(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = _memory_connection()

    monkeypatch.setattr(
        "app.agents.lead_hunter.build_search_plan",
        lambda categories=None, city="Copenhagen": [
            {"category": "hotel", "operator_subtype": "hotel", "query": "query one"},
            {"category": "hotel", "operator_subtype": "hotel", "query": "query two"},
        ],
    )
    monkeypatch.setattr(
        "app.agents.lead_hunter.search_leads",
        lambda **kwargs: {
            "mode_used": "mock",
            "results": [
                {
                    "source": "unit_test",
                    "title": "Suppressed",
                    "url": "https://venue-marketplace.example.com/copenhagen",
                    "snippet": "marketplace",
                }
            ],
        },
    )

    def _extract_should_not_run(*args, **kwargs):
        raise AssertionError("extract_lead must not run for suppressed domains")

    monkeypatch.setattr("app.agents.lead_hunter.extract_lead", _extract_should_not_run)

    hunter = LeadHunter(connection)
    summary = hunter.run(search_mode="mock", limit_per_query=1)

    rows = connection.execute("SELECT outcome FROM search_results ORDER BY id").fetchall()
    assert len(rows) == 2
    assert all(row["outcome"] == "suppressed" for row in rows)
    assert summary["suppressed_results"] == 2
    assert summary["duplicate_current_run"] == 0

    connection.close()


def test_existing_db_duplicate_handling_remains_duplicate_existing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = _memory_connection()
    action, lead_id = insert_or_update_lead(
        lead={
            "company_name": "Existing Operator",
            "website": "https://existing.dk",
            "source": "seed",
            "source_query": "seed query",
            "category": "hotel",
            "city": "Copenhagen",
            "domain": "existing.dk",
            "lead_score": 12,
        },
        connection=connection,
    )
    assert action == "inserted"

    monkeypatch.setattr(
        "app.agents.lead_hunter.build_search_plan",
        lambda categories=None, city="Copenhagen": [
            {"category": "hotel", "operator_subtype": "hotel", "query": "query one"}
        ],
    )
    monkeypatch.setattr(
        "app.agents.lead_hunter.search_leads",
        lambda **kwargs: {
            "mode_used": "mock",
            "results": [
                {
                    "source": "unit_test",
                    "title": "Existing",
                    "url": "https://www.existing.dk/rooms",
                    "snippet": "existing operator",
                }
            ],
        },
    )
    monkeypatch.setattr("app.agents.lead_hunter.should_discard_lead", lambda lead: (False, None, None))
    monkeypatch.setattr(
        "app.agents.lead_hunter.insert_or_update_lead",
        lambda lead, connection: ("skipped", int(lead_id)),
    )
    monkeypatch.setattr(
        "app.agents.lead_hunter.extract_lead",
        lambda result, category, city: _extracted_lead(
            "existing.dk", source_query=str(result.get("query") or "")
        ),
    )

    hunter = LeadHunter(connection)
    summary = hunter.run(search_mode="mock", limit_per_query=1)

    row = connection.execute("SELECT outcome, reason FROM search_results ORDER BY id DESC LIMIT 1").fetchone()
    assert row is not None
    assert row["outcome"] == "duplicate_existing"
    assert row["reason"] == "Existing website already stored"
    assert summary["duplicate_existing"] == 1
    assert summary["duplicate_current_run"] == 0

    connection.close()
