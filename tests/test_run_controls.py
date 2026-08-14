from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest


ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.agents.lead_hunter import LeadHunter
from app.db.database import count_leads, get_connection, init_db
from app.services.search_service import apply_candidate_window, build_search_plan, normalize_discovery_candidate
from scripts.run_hunter import open_hunter_connection, parse_args


def _memory_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    init_db(connection)
    return connection


def test_build_search_plan_limits_query_count_when_max_queries_is_set() -> None:
    full_plan = build_search_plan(categories=["hotel", "clinic"], city="Copenhagen")
    limited_plan = build_search_plan(categories=["hotel", "clinic"], city="Copenhagen", max_queries=3)

    assert len(full_plan) > 3
    assert len(limited_plan) == 3
    assert limited_plan[0]["operator_subtype"] == "hotel"
    assert limited_plan[1]["operator_subtype"] == "clinic"
    assert limited_plan[2]["operator_subtype"] == "hotel"
    assert limited_plan[0]["query"] == full_plan[0]["query"]
    assert limited_plan[1]["query"] == next(
        item["query"] for item in full_plan if item["operator_subtype"] == "clinic"
    )


def test_lead_hunter_run_limits_executed_queries(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = _memory_connection()
    executed_queries: list[str] = []

    monkeypatch.setattr(
        "app.agents.lead_hunter.build_search_plan",
        lambda categories=None, city="Copenhagen", max_queries=None: [
            {"category": "hotel", "operator_subtype": "hotel", "query": "query one"},
            {"category": "hotel", "operator_subtype": "hotel", "query": "query two"},
            {"category": "hotel", "operator_subtype": "hotel", "query": "query three"},
        ][: max_queries or 999],
    )

    def _search_stub(**kwargs):
        executed_queries.append(str(kwargs.get("query") or ""))
        return {"mode_used": "mock", "results": []}

    monkeypatch.setattr("app.agents.lead_hunter.search_leads", _search_stub)

    hunter = LeadHunter(connection)
    summary = hunter.run(search_mode="mock", max_queries=2)

    assert executed_queries == ["query one", "query two"]
    assert summary["queries_count"] == 2
    connection.close()


def test_lead_hunter_run_keeps_full_query_plan_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = _memory_connection()
    executed_queries: list[str] = []

    monkeypatch.setattr(
        "app.agents.lead_hunter.build_search_plan",
        lambda categories=None, city="Copenhagen", max_queries=None: [
            {"category": "hotel", "operator_subtype": "hotel", "query": "query one"},
            {"category": "hotel", "operator_subtype": "hotel", "query": "query two"},
            {"category": "hotel", "operator_subtype": "hotel", "query": "query three"},
        ],
    )

    def _search_stub(**kwargs):
        executed_queries.append(str(kwargs.get("query") or ""))
        return {"mode_used": "mock", "results": []}

    monkeypatch.setattr("app.agents.lead_hunter.search_leads", _search_stub)

    hunter = LeadHunter(connection)
    summary = hunter.run(search_mode="mock")

    assert executed_queries == ["query one", "query two", "query three"]
    assert summary["queries_count"] == 3
    connection.close()


def test_lead_hunter_passes_limit_per_query_to_search_layer(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = _memory_connection()
    received_limits: list[int] = []

    monkeypatch.setattr(
        "app.agents.lead_hunter.build_search_plan",
        lambda categories=None, city="Copenhagen", max_queries=None: [
            {"category": "hotel", "operator_subtype": "hotel", "query": "query one"}
        ],
    )

    def _search_stub(**kwargs):
        received_limits.append(int(kwargs.get("limit", -1)))
        return {"mode_used": "mock", "results": []}

    monkeypatch.setattr("app.agents.lead_hunter.search_leads", _search_stub)

    hunter = LeadHunter(connection)
    hunter.run(search_mode="mock", limit_per_query=7)

    assert received_limits == [7]
    connection.close()


def test_run_hunter_parse_args_defaults() -> None:
    args = parse_args([])

    assert args.search_mode == "auto"
    assert args.max_queries is None
    assert args.max_results_per_query is None
    assert args.db is None
    assert args.dry_run is False
    assert args.structured_result_limit is None
    assert args.structured_result_offset == 0


def test_run_hunter_parse_args_accepts_control_flags() -> None:
    args = parse_args(
        [
            "--search-mode",
            "mock",
            "--max-queries",
            "2",
            "--max-results-per-query",
            "3",
            "--db",
            "/tmp/mock.db",
            "--dry-run",
            "--structured-result-limit",
            "10",
            "--structured-result-offset",
            "2",
            "--structured-bbox",
            "40.70,-74.03,40.75,-73.96",
        ]
    )

    assert args.search_mode == "mock"
    assert args.max_queries == 2
    assert args.max_results_per_query == 3
    assert args.db == "/tmp/mock.db"
    assert args.dry_run is True
    assert args.structured_result_limit == 10
    assert args.structured_result_offset == 2
    assert args.structured_bbox == (40.70, -74.03, 40.75, -73.96)


def test_run_hunter_parse_args_accepts_osm_mode() -> None:
    args = parse_args(["--search-mode", "osm"])
    assert args.search_mode == "osm"


def test_normalized_candidate_retains_source_information() -> None:
    candidate = normalize_discovery_candidate(
        source="test_source",
        discovery_mode="test_mode",
        title="Example Candidate",
        url="https://example.test/company",
        snippet="Direct operator site",
        query="example query",
        category="hotel",
        city="Copenhagen",
        source_metadata={"external_id": "abc123"},
    )

    assert candidate is not None
    assert candidate["source"] == "test_source"
    assert candidate["discovery_mode"] == "test_mode"
    assert candidate["candidate_name"] == "Example Candidate"
    assert candidate["candidate_url"] == "https://example.test/company"
    assert candidate["description"] == "Direct operator site"
    assert candidate["source_metadata"] == {"external_id": "abc123"}


def test_apply_candidate_window_rejects_invalid_batch_controls() -> None:
    candidates = [{"title": "A", "url": "https://a.test"}]

    with pytest.raises(ValueError, match="positive integer"):
        apply_candidate_window(candidates, limit=0)

    with pytest.raises(ValueError, match="non-negative integer"):
        apply_candidate_window(candidates, offset=-1)


def test_apply_candidate_window_is_deterministic() -> None:
    candidates = [
        {"title": "A", "url": "https://a.test"},
        {"title": "B", "url": "https://b.test"},
        {"title": "C", "url": "https://c.test"},
    ]

    window = apply_candidate_window(candidates, limit=2, offset=1)

    assert [item["title"] for item in window] == ["B", "C"]


def test_open_hunter_connection_dry_run_isolated_from_persistent_database(tmp_path: Path) -> None:
    db_path = tmp_path / "leads.db"
    base_connection = get_connection(str(db_path))
    init_db(base_connection)
    LeadHunter(base_connection).run(search_mode="mock", categories=["hotel"], max_queries=1, limit_per_query=1)
    persisted_before = count_leads(base_connection)
    base_connection.close()

    clone = open_hunter_connection(dry_run=True, db_path=str(db_path))
    summary = LeadHunter(clone).run(
        search_mode="mock",
        categories=["coworking"],
        max_queries=1,
        limit_per_query=1,
        dry_run=True,
    )
    clone_count = count_leads(clone)
    clone.close()

    persisted_connection = get_connection(str(db_path))
    init_db(persisted_connection)
    persisted_after = count_leads(persisted_connection)
    persisted_connection.close()

    assert summary["dry_run"] is True
    assert clone_count == persisted_before + 1
    assert persisted_after == persisted_before


def test_open_hunter_connection_normal_mode_persists_to_selected_database(tmp_path: Path) -> None:
    db_path = tmp_path / "leads.db"

    connection = open_hunter_connection(dry_run=False, db_path=str(db_path))
    summary = LeadHunter(connection).run(
        search_mode="mock",
        categories=["hotel"],
        max_queries=1,
        limit_per_query=1,
        dry_run=False,
    )
    connection.close()

    persisted_connection = get_connection(str(db_path))
    init_db(persisted_connection)
    persisted_count = count_leads(persisted_connection)
    persisted_connection.close()

    assert summary["dry_run"] is False
    assert persisted_count == 1
