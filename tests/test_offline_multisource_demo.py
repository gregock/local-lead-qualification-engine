from __future__ import annotations

from scripts.check import run_offline_multisource_demo


def test_offline_multisource_demo_succeeds_fully_offline() -> None:
    result = run_offline_multisource_demo()

    assert result["normal_db_touched"] is False
    assert "mock_search" in result["sources"]
    assert "openstreetmap" in result["sources"]
    assert "mock" in result["modes"]
    assert "osm" in result["modes"]
    assert "Harbor Workspace Studio" in result["lead_names"]
    assert "North Pier Workspace" in result["lead_names"]
    assert "Signal Hall Workspace" in result["lead_names"]


def test_offline_multisource_demo_is_repeatable_and_deterministic() -> None:
    first = run_offline_multisource_demo()
    second = run_offline_multisource_demo()

    assert first["lead_count"] == second["lead_count"]
    assert first["sources"] == second["sources"]
    assert first["modes"] == second["modes"]
    assert first["lead_names"] == second["lead_names"]
