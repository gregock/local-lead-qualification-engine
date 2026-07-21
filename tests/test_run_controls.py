from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest


ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.agents.lead_hunter import LeadHunter
from app.db.database import init_db
from app.services.search_service import build_search_plan
from scripts.run_hunter import parse_args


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


def test_run_hunter_parse_args_accepts_control_flags() -> None:
    args = parse_args(
        ["--search-mode", "mock", "--max-queries", "2", "--max-results-per-query", "3", "--db", "/tmp/mock.db"]
    )

    assert args.search_mode == "mock"
    assert args.max_queries == 2
    assert args.max_results_per_query == 3
    assert args.db == "/tmp/mock.db"
