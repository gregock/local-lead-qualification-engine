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
from app.services.search_service import search_leads


class _FakeResponse:
    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, object]:
        return {"web": {"results": [{"title": "A", "url": "https://a.dk", "description": "A"}]}}


def test_phase4c_brave_locale_params_are_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def _fake_get(url, *, headers, params, timeout):
        captured["url"] = url
        captured["headers"] = headers
        captured["params"] = params
        captured["timeout"] = timeout
        return _FakeResponse()

    class _RequestsStub:
        @staticmethod
        def get(url, *, headers, params, timeout):
            return _fake_get(url, headers=headers, params=params, timeout=timeout)

    monkeypatch.setenv("BRAVE_API_KEY", "unit-test-key")
    monkeypatch.setattr("app.services.search_service.requests", _RequestsStub())

    response = search_leads(
        query="hotel københavn kontakt",
        category="hotel",
        city="Copenhagen",
        limit=5,
        mode="brave",
    )

    assert response["mode_used"] == "brave"
    params = captured["params"]
    assert params["country"] == "DK"
    assert params["search_lang"] == "da"


def test_phase4c_ddgs_locale_region_is_forwarded(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_cmd: list[str] = []

    class _Completed:
        returncode = 0
        stdout = "[]"
        stderr = ""

    def _fake_run(cmd, **kwargs):
        nonlocal captured_cmd
        captured_cmd = cmd
        return _Completed()

    monkeypatch.setattr("app.services.search_service.subprocess.run", _fake_run)

    response = search_leads(
        query="property management copenhagen company",
        category="property_manager",
        city="Copenhagen",
        limit=5,
        mode="ddgs",
    )

    assert response["mode_used"] == "ddgs"
    assert captured_cmd[-1] == "dk-en"


def test_phase4c_run_summary_has_query_metrics_and_duplicate_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    init_db(connection)

    monkeypatch.setattr(
        "app.agents.lead_hunter.build_search_plan",
        lambda categories=None, city="Copenhagen", max_queries=None: [
            {
                "category": "hotel",
                "operator_subtype": "hotel",
                "query": "hotel copenhagen contact",
                "city": city,
            }
        ],
    )
    monkeypatch.setattr(
        "app.agents.lead_hunter.search_leads",
        lambda **kwargs: {
            "mode_used": "mock",
            "results": [
                {"source": "unit", "title": "A", "url": "https://a.dk", "snippet": "operator"},
                {"source": "unit", "title": "A2", "url": "https://a.dk/about", "snippet": "duplicate domain"},
                {"source": "unit", "title": "B", "url": "https://b.dk", "snippet": "discard me"},
                {"source": "unit", "title": "C", "url": "https://c.dk", "snippet": "noise"},
                {"source": "unit", "title": "D", "url": "https://d.dk", "snippet": "operator"},
            ],
        },
    )

    def _fake_extract_lead(result, category, city):
        url = str(result.get("url") or "")
        domain = url.split("//", 1)[1].split("/", 1)[0]
        return {
            "company_name": domain,
            "website": f"https://{domain}",
            "domain": domain,
            "source": "unit",
            "source_query": "hotel copenhagen contact",
            "first_source_query": "hotel copenhagen contact",
            "last_source_query": "hotel copenhagen contact",
            "notes": "hotel operator with guest stays",
            "address": "Copenhagen",
            "contact_email": "ops@example.dk",
            "phone": "+4512345678",
            "contact_page": f"https://{domain}/contact",
            "linkedin_url": f"https://linkedin.com/company/{domain.replace('.', '-')}",
            "category": category,
            "city": city,
            "likely_noise": domain == "c.dk",
        }

    def _fake_should_discard(lead_data):
        if str(lead_data.get("domain")) == "b.dk":
            return (True, "marketplace", "not_operator_marketplace")
        return (False, "", None)

    monkeypatch.setattr("app.agents.lead_hunter.extract_lead", _fake_extract_lead)
    monkeypatch.setattr("app.agents.lead_hunter.should_discard_lead", _fake_should_discard)

    summary = LeadHunter(connection).run(search_mode="mock", limit_per_query=5)

    assert summary["duplicate_current_run"] == 1
    assert summary["query_metrics"]
    query_metric = summary["query_metrics"][0]
    assert query_metric["query"] == "hotel copenhagen contact"
    assert query_metric["raw_results_count"] == 5
    assert query_metric["unique_domains_processed"] == 4
    assert query_metric["duplicate_current_run"] == 1
    assert query_metric["auto_discarded"] == 1
    assert query_metric["likely_noise"] == 1
    assert query_metric["inserted"] == 2
    assert "top_queries_by_duplicate_current_run" in summary
    assert summary["top_queries_by_duplicate_current_run"][0]["duplicate_current_run"] == 1

    connection.close()
