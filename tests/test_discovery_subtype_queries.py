from __future__ import annotations

import sys
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.services.search_service import DEFAULT_TARGET_CATEGORIES, NEIGHBORHOODS, SUBTYPE_QUERIES, build_search_plan


EXPECTED_VALIDATED_SUBTYPES = {
    "hotel",
    "serviced_apartments",
    "restaurant_group",
    "coworking",
    "housing_association",
    "property_manager",
}
EXPECTED_DISCOVERY_SUBTYPES = {
    "fitness",
    "clinic",
    "office_operator",
    "education",
    "event_venue",
    "retail_chain",
    "creative_studio",
}
EXPECTED_ALL_SUBTYPES = EXPECTED_VALIDATED_SUBTYPES | EXPECTED_DISCOVERY_SUBTYPES
PRE_PHASE4A_QUERY_COUNT = 22
OPERATOR_INTENT_TERMS = ("contact", "website", "kontakt", "company")

BANNED_BROAD_QUERIES = {
    "venues copenhagen",
    "facility management copenhagen",
    "services copenhagen",
}


def test_phase3b_subtype_query_map_has_required_subtypes() -> None:
    assert EXPECTED_VALIDATED_SUBTYPES.issubset(set(SUBTYPE_QUERIES.keys()))
    assert EXPECTED_DISCOVERY_SUBTYPES.issubset(set(SUBTYPE_QUERIES.keys()))
    assert set(SUBTYPE_QUERIES.keys()) == EXPECTED_ALL_SUBTYPES
    assert set(DEFAULT_TARGET_CATEGORIES) == EXPECTED_ALL_SUBTYPES


def test_phase3b_subtype_query_map_has_non_empty_query_lists() -> None:
    for subtype, queries in SUBTYPE_QUERIES.items():
        assert queries, f"{subtype} query list must not be empty"
        assert all(str(query).strip() for query in queries), f"{subtype} has an empty query value"


def test_phase3b_build_search_plan_returns_subtype_grouped_items() -> None:
    plan = build_search_plan(city="Copenhagen")
    assert plan

    planned_subtypes = {item["operator_subtype"] for item in plan}
    assert planned_subtypes == EXPECTED_ALL_SUBTYPES
    assert all(item["category"] == item["operator_subtype"] for item in plan)

    counts_by_subtype = {subtype: 0 for subtype in EXPECTED_ALL_SUBTYPES}
    for item in plan:
        counts_by_subtype[item["operator_subtype"]] += 1
        assert item["query"].strip()
        assert item["query"].strip().lower() not in BANNED_BROAD_QUERIES

    assert all(count > 0 for count in counts_by_subtype.values())


def test_phase4a_query_mix_contains_local_intent_and_variations() -> None:
    lowered_queries = {
        subtype: [query.strip().lower() for query in queries]
        for subtype, queries in SUBTYPE_QUERIES.items()
    }
    flattened = [query for queries in lowered_queries.values() for query in queries]

    assert any("københavn" in query for query in flattened)
    assert any(" kontakt" in query or query.endswith("kontakt") for query in flattened)
    assert any("hjemmeside" in query for query in flattened)

    assert "hotel copenhagen" in lowered_queries["hotel"]
    assert "hotel copenhagen official website" in lowered_queries["hotel"]
    assert "restaurant copenhagen website" in lowered_queries["restaurant_group"]
    assert "restaurant københavn kontakt" in lowered_queries["restaurant_group"]
    assert "andelsboligforening københavn" in lowered_queries["housing_association"]
    assert "serviced apartments copenhagen" in lowered_queries["serviced_apartments"]
    assert "kontorfællesskab københavn kontakt" in lowered_queries["coworking"]
    assert "property management copenhagen" in lowered_queries["property_manager"]


def test_phase4a_each_subtype_has_operator_intent_coverage() -> None:
    for subtype, queries in SUBTYPE_QUERIES.items():
        intent_count = sum(
            1
            for query in queries
            if any(term in query.strip().lower() for term in OPERATOR_INTENT_TERMS)
        )
        assert intent_count >= 2, f"{subtype} must have at least two operator-intent queries"


def test_phase4a_query_count_increased_materially() -> None:
    total_queries = sum(len(queries) for queries in SUBTYPE_QUERIES.values())

    assert total_queries > PRE_PHASE4A_QUERY_COUNT


def test_phase4c_balanced_allocation_represents_categories_before_repeats() -> None:
    categories = ["hotel", "serviced_apartments", "restaurant_group", "coworking"]
    plan = build_search_plan(categories=categories, city="Copenhagen", max_queries=8)

    assert len(plan) == 8
    assert [item["operator_subtype"] for item in plan[:4]] == categories
    assert [item["operator_subtype"] for item in plan[4:8]] == categories

    for subtype in categories:
        subtype_queries = [item["query"] for item in plan if item["operator_subtype"] == subtype]
        assert subtype_queries == SUBTYPE_QUERIES[subtype][:2]


def test_phase4c_balanced_allocation_prevents_late_category_starvation() -> None:
    categories = ["hotel", "serviced_apartments", "restaurant_group", "coworking"]
    plan = build_search_plan(categories=categories, city="Copenhagen", max_queries=5)

    counts = {subtype: 0 for subtype in categories}
    for item in plan:
        counts[item["operator_subtype"]] += 1

    assert counts["hotel"] == 2
    assert counts["serviced_apartments"] == 1
    assert counts["restaurant_group"] == 1
    assert counts["coworking"] == 1


def test_phase4c_neighborhood_expansion_increases_query_count_for_local_subtypes() -> None:
    base_count = len(SUBTYPE_QUERIES["housing_association"])
    plan = build_search_plan(categories=["housing_association"], city="Copenhagen")

    assert len(plan) > base_count


def test_phase4c_neighborhood_terms_appear_in_generated_queries() -> None:
    plan = build_search_plan(categories=["housing_association"], city="Copenhagen")
    generated_queries = [item["query"].strip().lower() for item in plan]

    assert any("nørrebro" in query for query in generated_queries)
    assert any("vesterbro" in query for query in generated_queries)
    assert any("frederiksberg" in query for query in generated_queries)


def test_phase4c_expansion_generates_no_duplicate_queries() -> None:
    plan = build_search_plan(
        categories=["housing_association", "property_manager", "fitness", "clinic", "education", "event_venue"],
        city="Copenhagen",
    )
    queries = [item["query"].strip().lower() for item in plan]

    assert len(queries) == len(set(queries))


def test_phase4c_expansion_respects_max_queries_cap() -> None:
    plan = build_search_plan(
        categories=["housing_association", "property_manager", "fitness", "clinic", "education", "event_venue"],
        city="Copenhagen",
        max_queries=7,
    )

    assert len(plan) == 7
    assert all(
        any(neighborhood in item["query"].strip().lower() for neighborhood in NEIGHBORHOODS) for item in plan
    )


def test_phase4d_removes_low_novelty_or_high_duplicate_queries() -> None:
    prior_metrics = {
        "hotel copenhagen contact": {
            "inserted": 0,
            "novelty": 0.7,
            "duplicate_current_run": 0,
            "total_results": 10,
        },
        "hotel københavn kontakt": {
            "inserted": 0,
            "novelty": 0.9,
            "duplicate_current_run": 8,
            "total_results": 10,
        },
    }
    plan = build_search_plan(categories=["hotel"], city="Copenhagen", prior_query_metrics=prior_metrics)
    queries = [item["query"].strip().lower() for item in plan]
    assert "hotel copenhagen contact" not in queries
    assert "hotel københavn kontakt" not in queries


def test_phase4d_expands_high_queries_with_danish_variant() -> None:
    prior_metrics = {
        "hotel copenhagen official website": {
            "inserted": 1,
            "novelty": 0.9,
            "duplicate_current_run": 1,
            "total_results": 10,
        }
    }
    plan = build_search_plan(categories=["hotel"], city="Copenhagen", prior_query_metrics=prior_metrics)
    queries = [item["query"].strip().lower() for item in plan]
    assert "hotel copenhagen official website" in queries
    assert "hotel københavn official website" in queries
