"""Search service for discovering lead candidates."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from copy import deepcopy
from collections import deque
from typing import Any

try:
    import requests
except ImportError:  # pragma: no cover - fallback keeps the script runnable
    requests = None

try:
    from ddgs import DDGS
except ImportError:  # pragma: no cover - fallback keeps the script runnable
    DDGS = None


BRAVE_SEARCH_URL = "https://api.search.brave.com/res/v1/web/search"
BRAVE_SOURCE = "brave_search"
DDGS_SOURCE = "ddgs_search"
MOCK_SOURCE = "mock_search"
SEARCH_MODE_OPTIONS = ["auto", "brave", "ddgs", "mock", "osm"]
DEFAULT_COUNTRY_CODE = "DK"
DEFAULT_DANISH_SEARCH_LANG = "da"
DEFAULT_ENGLISH_SEARCH_LANG = "en"
DDGS_DANISH_REGION = "dk-da"
DDGS_ENGLISH_REGION = "dk-en"

DEFAULT_TARGET_CATEGORIES = [
    "hotel",
    "serviced_apartments",
    "restaurant_group",
    "coworking",
    "housing_association",
    "property_manager",
    "fitness",
    "clinic",
    "office_operator",
    "education",
    "event_venue",
    "retail_chain",
    "creative_studio",
]

NEIGHBORHOODS = [
    "københavn",
    "copenhagen",
    "nørrebro",
    "vesterbro",
    "østerbro",
    "frederiksberg",
    "amager",
    "valby",
    "vanløse",
    "hellerup",
    "nordhavn",
    "sydhavn",
]

NEIGHBORHOOD_EXPANSION_SUBTYPES = {
    "housing_association",
    "property_manager",
    "clinic",
    "fitness",
    "event_venue",
    "education",
}

SUBTYPE_QUERIES: dict[str, list[str]] = {
    "hotel": [
        "hotel copenhagen",
        "hotel københavn",
        "hotel copenhagen contact",
        "hotel copenhagen official website",
        "boutique hotel copenhagen website",
        "hotel københavn kontakt",
        "hotel copenhagen address",
    ],
    "serviced_apartments": [
        "serviced apartments copenhagen",
        "serviced apartments copenhagen contact",
        "furnished apartments copenhagen company",
        "apartment rental company copenhagen",
        "serviced apartments copenhagen website",
    ],
    "restaurant_group": [
        "restaurants copenhagen",
        "restaurant copenhagen website",
        "restaurant københavn kontakt",
        "restaurant copenhagen booking direct",
        "restaurant copenhagen address",
    ],
    "coworking": [
        "coworking copenhagen",
        "coworking copenhagen contact",
        "office space copenhagen company",
        "kontorfællesskab københavn kontakt",
        "serviced office copenhagen website",
    ],
    "housing_association": [
        "andelsboligforening københavn",
        "andelsboligforening københavn kontakt",
        "boligforening københavn hjemmeside",
        "ejerforening københavn kontakt",
    ],
    "property_manager": [
        "property management copenhagen",
        "property management copenhagen company",
        "bolig administration københavn kontakt",
        "ejendomsadministration københavn virksomhed",
        "ejendomsadministrator københavn kontakt",
    ],
    "fitness": [
        "gym copenhagen",
        "gym copenhagen contact",
        "fitness center copenhagen website",
        "fitness københavn kontakt",
    ],
    "clinic": [
        "clinic copenhagen",
        "clinic copenhagen contact",
        "dental clinic copenhagen website",
        "fysioterapi københavn kontakt",
    ],
    "education": [
        "language school copenhagen",
        "language school copenhagen contact",
        "kursus center københavn website",
        "kursus center københavn hjemmeside",
    ],
    "event_venue": [
        "event venue copenhagen",
        "event venue copenhagen contact",
        "selskabslokale københavn kontakt",
        "conference venue copenhagen website",
    ],
    "office_operator": [
        "serviced office copenhagen",
        "serviced office copenhagen website",
        "business center copenhagen contact",
        "kontorhotel københavn kontakt",
        "private office copenhagen company",
    ],
    "retail_chain": [
        "showroom copenhagen",
        "showroom copenhagen contact",
        "butik københavn kontakt",
        "retail store copenhagen website",
        "retail company copenhagen address",
    ],
    "creative_studio": [
        "creative studio copenhagen",
        "creative studio copenhagen contact",
        "makerspace copenhagen website",
        "production studio copenhagen company",
        "design studio københavn kontakt",
    ],
}

LEGACY_CATEGORY_TO_SUBTYPE = {
    "building_operators": "property_manager",
    "housing_associations": "housing_association",
    "property_managers": "property_manager",
    "operational_property_managers": "property_manager",
    "facility_services": "property_manager",
    "short_term_rental_operators": "serviced_apartments",
    "hotels": "hotel",
    "coworking_offices": "coworking",
    "restaurants_cafes_bars": "restaurant_group",
}

QUERY_NOVELTY_THRESHOLD = 0.8
QUERY_HIGH_DUPLICATE_RATE_THRESHOLD = 0.5
MINOR_MODIFIER_GROUPS = {
    "contact": {"contact", "kontakt"},
    "website": {"website", "hjemmeside", "official website"},
    "address": {"address", "adresse"},
    "company": {"company", "virksomhed"},
}

DISCOVERY_MODE_AUTO = "auto"
DISCOVERY_MODE_BRAVE = "brave"
DISCOVERY_MODE_DDGS = "ddgs"
DISCOVERY_MODE_MOCK = "mock"
DISCOVERY_MODE_MOCK_FALLBACK = "mock_fallback"
DISCOVERY_MODE_OSM = "osm"


MOCK_RESULTS: dict[str, list[dict[str, str]]] = {
    "hotel": [
        {
            "title": "Harbor House Hotel",
            "url": "https://harbor-house.example.com",
            "snippet": "Boutique hotel in Copenhagen with guest operations, rooms, and hospitality services.",
        },
        {
            "title": "Canal View Hotel",
            "url": "https://canal-view.example.com",
            "snippet": "Modern Copenhagen hotel with accommodation operations and on-site hospitality services.",
        },
    ],
    "serviced_apartments": [
        {
            "title": "Northstay Apartments",
            "url": "https://northstay.example.com",
            "snippet": "Short-term rental operations for furnished apartments in Copenhagen.",
        },
        {
            "title": "Host & Home Copenhagen",
            "url": "https://host-and-home.example.com",
            "snippet": "Guest-ready apartment management, turnover support, and local hosting operations.",
        },
    ],
    "restaurant_group": [
        {
            "title": "Table Group Copenhagen",
            "url": "https://table-group.example.com",
            "snippet": "Restaurant group operating multiple venues in Copenhagen hospitality and food service.",
        },
        {
            "title": "North Kitchen Collective",
            "url": "https://north-kitchen.example.com",
            "snippet": "Copenhagen restaurant and hospitality group running several venues across the city.",
        },
    ],
    "coworking": [
        {
            "title": "Harbor Workspace Group",
            "url": "https://harbor-workspace.example.com",
            "snippet": "Coworking and office community operator in Copenhagen with managed workspace facilities.",
        },
        {
            "title": "Foundry Office Labs",
            "url": "https://foundry-office.example.com",
            "snippet": "Copenhagen office and innovation workspace operator with shared facilities and serviced offices.",
        },
    ],
    "housing_association": [
        {
            "title": "Canal Housing Association",
            "url": "https://canal-housing.example.com",
            "snippet": "Andelsboligforening in Copenhagen with building operations and board contact details.",
        },
        {
            "title": "Harbor Residents Association",
            "url": "https://harbor-residents.example.com",
            "snippet": "Housing association managing residential properties and maintenance coordination.",
        },
    ],
    "property_manager": [
        {
            "title": "Harbor Property Care",
            "url": "https://harbor-property-care.example.com",
            "snippet": "Residential property management and maintenance coordination across Copenhagen.",
        },
        {
            "title": "Harbour Estate Management",
            "url": "https://harbour-estate.example.com",
            "snippet": "Portfolio administration, inspections, tenant support, and building operations.",
        },
    ],
}


class SearchUnavailableError(RuntimeError):
    """Raised when a non-mock search request cannot use any real provider."""

    def __init__(self, requested_mode: str, attempts: list[str]) -> None:
        self.requested_mode = requested_mode
        self.attempts = attempts
        attempt_summary = ", ".join(attempts) if attempts else "no provider attempts recorded"
        super().__init__(f"Real search unavailable for mode '{requested_mode}': {attempt_summary}")


def get_default_queries(category: str | None = None) -> dict[str, list[str]] | list[str]:
    """Return the default subtype-driven Copenhagen queries for one category or all categories."""
    if category is None:
        return deepcopy(SUBTYPE_QUERIES)
    normalized_category = _normalize_category_to_subtype(category)
    return list(SUBTYPE_QUERIES.get(normalized_category, []))


def build_search_plan(
    categories: list[str] | None = None,
    city: str = "Copenhagen",
    max_queries: int | None = None,
    prior_query_metrics: dict[str, dict[str, float | int]] | None = None,
) -> list[dict[str, str]]:
    """Return a flat subtype-first search plan of category/query pairs for a run.

    When `max_queries` is set, queries are allocated round-robin across subtypes
    so categories are represented before any subtype receives a second query.
    """
    selected_categories = categories or list(DEFAULT_TARGET_CATEGORIES)
    grouped_plan: list[list[dict[str, str]]] = []

    for category in selected_categories:
        subtype = _normalize_category_to_subtype(category)
        if not subtype:
            continue
        queries = _build_queries_for_subtype(subtype, prior_query_metrics=prior_query_metrics)
        subtype_items: list[dict[str, str]] = []
        for query in queries:
            subtype_items.append(
                {
                    "category": subtype,
                    "operator_subtype": subtype,
                    "query": query,
                    "city": city,
                }
            )
        if subtype_items:
            grouped_plan.append(subtype_items)

    plan: list[dict[str, str]] = [item for items in grouped_plan for item in items]

    if max_queries is None:
        return plan
    if max_queries <= 0:
        return []
    if max_queries >= len(plan):
        return plan
    return _allocate_balanced_queries(grouped_plan=grouped_plan, max_queries=max_queries)


def _build_queries_for_subtype(
    subtype: str,
    *,
    prior_query_metrics: dict[str, dict[str, float | int]] | None = None,
) -> list[str]:
    """Return deduplicated subtype queries with performance pruning and expansion."""
    base_queries = SUBTYPE_QUERIES.get(subtype, [])
    if subtype not in NEIGHBORHOOD_EXPANSION_SUBTYPES:
        queries = list(dict.fromkeys(base_queries))
    else:
        expanded_queries: list[str] = []
        for base_query in base_queries:
            expanded_queries.extend(_expand_query_with_neighborhoods(base_query))
        queries = list(dict.fromkeys(expanded_queries))

    if prior_query_metrics:
        queries = _apply_query_performance_rules(subtype=subtype, queries=queries, prior_query_metrics=prior_query_metrics)
    return _dedupe_queries_by_signature(queries)


def _apply_query_performance_rules(
    *,
    subtype: str,
    queries: list[str],
    prior_query_metrics: dict[str, dict[str, float | int]],
) -> list[str]:
    """Apply Phase 4D KEEP/REMOVE/EXPAND rules from prior run metrics."""
    kept_queries: list[str] = []
    high_queries: list[str] = []

    for query in queries:
        metrics = prior_query_metrics.get(query.strip().lower())
        if metrics is None:
            kept_queries.append(query)
            continue
        classification = _classify_query_performance(metrics)
        if classification == "low":
            continue
        kept_queries.append(query)
        if classification == "high":
            high_queries.append(query)

    for query in high_queries:
        for variant in _expand_high_query_variants(query, subtype=subtype):
            if variant.strip().lower() not in {item.strip().lower() for item in kept_queries}:
                kept_queries.append(variant)
    return kept_queries


def _classify_query_performance(metrics: dict[str, float | int]) -> str:
    """Return high/mid/low from inserted, novelty, and duplicate rate."""
    inserted = int(metrics.get("inserted", 0) or 0)
    novelty = float(metrics.get("novelty", 0.0) or 0.0)
    duplicate_current_run = int(metrics.get("duplicate_current_run", 0) or 0)
    total_results = int(metrics.get("total_results", 0) or 0)
    duplicate_rate = 0.0 if total_results <= 0 else duplicate_current_run / total_results

    if novelty < QUERY_NOVELTY_THRESHOLD or duplicate_rate >= QUERY_HIGH_DUPLICATE_RATE_THRESHOLD:
        return "low"
    if inserted >= 1 and novelty >= QUERY_NOVELTY_THRESHOLD:
        return "high"
    if inserted == 0 and novelty >= QUERY_NOVELTY_THRESHOLD:
        return "mid"
    return "low"


def _expand_high_query_variants(query: str, *, subtype: str) -> list[str]:
    """Return compact expansion variants for high-performing queries."""
    lowered = query.strip().lower()
    variants: list[str] = []
    if "copenhagen" in lowered and "københavn" not in lowered:
        variants.append(query.replace("copenhagen", "københavn").replace("Copenhagen", "København"))
    elif "københavn" in lowered and "copenhagen" not in lowered:
        variants.append(query.replace("københavn", "copenhagen").replace("København", "Copenhagen"))
    if subtype in NEIGHBORHOOD_EXPANSION_SUBTYPES and not any(name in lowered for name in NEIGHBORHOODS):
        variants.append(f"{query} nørrebro")
    return [item.strip() for item in variants if item.strip()]


def _dedupe_queries_by_signature(queries: list[str]) -> list[str]:
    """Keep one query per (locality + minor modifier) signature."""
    seen_signatures: set[tuple[str, str]] = set()
    deduped: list[str] = []
    for query in queries:
        signature = _query_signature(query)
        if signature in seen_signatures:
            continue
        seen_signatures.add(signature)
        deduped.append(query)
    return deduped


def _query_signature(query: str) -> tuple[str, str]:
    """Return deterministic signature used to avoid near-identical query variants."""
    lowered = query.strip().lower()
    locality = "city"
    for neighborhood in NEIGHBORHOODS:
        if neighborhood in lowered:
            locality = neighborhood
            break
    modifier = "base"
    for group, terms in MINOR_MODIFIER_GROUPS.items():
        if any(term in lowered for term in terms):
            modifier = group
            break
    return locality, modifier


def _expand_query_with_neighborhoods(base_query: str) -> list[str]:
    """Return neighborhood-injected query variants for a single base query."""
    expanded: list[str] = []
    lowered_base = base_query.lower()
    replacement_candidates = [name for name in NEIGHBORHOODS if name in lowered_base]

    for neighborhood in NEIGHBORHOODS:
        query_variant = base_query
        if replacement_candidates:
            for candidate in replacement_candidates:
                query_variant = query_variant.replace(candidate, neighborhood)
                query_variant = query_variant.replace(candidate.title(), neighborhood)
                query_variant = query_variant.replace(candidate.upper(), neighborhood.upper())
        else:
            query_variant = f"{base_query} {neighborhood}"
        expanded.append(query_variant.strip())

    return expanded


def _allocate_balanced_queries(grouped_plan: list[list[dict[str, str]]], max_queries: int) -> list[dict[str, str]]:
    """Return round-robin allocation of query items across subtypes."""
    if max_queries <= 0:
        return []
    allocation: list[dict[str, str]] = []
    buckets: deque[deque[dict[str, str]]] = deque(deque(group) for group in grouped_plan if group)
    while buckets and len(allocation) < max_queries:
        bucket = buckets.popleft()
        allocation.append(bucket.popleft())
        if bucket:
            buckets.append(bucket)
    return allocation


def _normalize_category_to_subtype(category: str | None) -> str:
    """Return the operator subtype key for new and legacy category labels."""
    normalized = str(category or "").strip().lower()
    if normalized in SUBTYPE_QUERIES:
        return normalized
    return str(LEGACY_CATEGORY_TO_SUBTYPE.get(normalized) or "")


def search_leads(
    query: str,
    category: str,
    city: str = "Copenhagen",
    limit: int = 5,
    mode: str = "auto",
    allow_mock_fallback: bool = False,
    candidate_limit: int | None = None,
    candidate_offset: int = 0,
) -> dict[str, Any]:
    """Return normalized search results using the requested search mode."""
    requested_mode = mode.lower().strip()
    attempts: list[str] = []

    for candidate_mode in _candidate_modes(mode):
        if candidate_mode == "brave":
            results, reason = _search_brave(query=query, category=category, city=city, limit=limit)
            if results is not None:
                return {
                    "mode_used": DISCOVERY_MODE_BRAVE,
                    "results": apply_candidate_window(
                        results,
                        limit=candidate_limit,
                        offset=candidate_offset,
                    ),
                }
            if reason:
                attempts.append(reason)
        elif candidate_mode == "ddgs":
            results, reason = _search_ddgs(query=query, category=category, city=city, limit=limit)
            if results is not None:
                return {
                    "mode_used": DISCOVERY_MODE_DDGS,
                    "results": apply_candidate_window(
                        results,
                        limit=candidate_limit,
                        offset=candidate_offset,
                    ),
                }
            if reason:
                attempts.append(reason)
        else:
            if requested_mode == "mock":
                return {
                    "mode_used": DISCOVERY_MODE_MOCK,
                    "results": apply_candidate_window(
                        _mock_search(query, category, city, limit),
                        limit=candidate_limit,
                        offset=candidate_offset,
                    ),
                    "fallback_reason": "explicit_mock_mode",
                }
            if allow_mock_fallback:
                return {
                    "mode_used": DISCOVERY_MODE_MOCK_FALLBACK,
                    "results": apply_candidate_window(
                        _mock_search(query, category, city, limit),
                        limit=candidate_limit,
                        offset=candidate_offset,
                    ),
                    "fallback_reason": ", ".join(attempts) if attempts else "real_search_unavailable",
                }
            attempts.append("mock_fallback_disabled")

    raise SearchUnavailableError(requested_mode=requested_mode, attempts=attempts)


def _candidate_modes(mode: str) -> list[str]:
    """Return the search-mode order for a request."""
    normalized_mode = mode.lower().strip()
    if normalized_mode == "auto":
        return ["brave", "ddgs", "mock"]
    if normalized_mode == "brave":
        return ["brave", "ddgs", "mock"]
    if normalized_mode == "ddgs":
        return ["ddgs", "mock"]
    if normalized_mode == "mock":
        return ["mock"]
    if normalized_mode == "osm":
        return ["osm"]
    return ["brave", "ddgs", "mock"]


def _search_brave(
    query: str, category: str, city: str, limit: int
) -> tuple[list[dict[str, str]] | None, str | None]:
    """Return Brave Search results or None when Brave is unavailable."""
    api_key = os.getenv("BRAVE_API_KEY")
    if not api_key:
        return None, "brave_missing_api_key"
    if requests is None:
        return None, "brave_requests_dependency_missing"

    try:
        search_lang = _preferred_search_language(query)
        country = _search_country_code()
        response = requests.get(
            BRAVE_SEARCH_URL,
            headers={
                "Accept": "application/json",
                "X-Subscription-Token": api_key,
            },
            params={
                "q": query,
                "count": limit,
                "country": country,
                "search_lang": search_lang,
            },
            timeout=10,
        )
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as error:
        return None, f"brave_request_failed:{error.__class__.__name__}"
    except ValueError:
        return None, "brave_invalid_json"

    normalized_results = _normalize_brave_results(payload=payload, query=query, category=category, city=city)
    if normalized_results is None:
        return None, "brave_unusable_payload"
    return normalized_results, None


def _normalize_brave_results(
    payload: dict[str, Any], query: str, category: str, city: str
) -> list[dict[str, str]] | None:
    """Normalize Brave API payload into the project's search result shape."""
    web_data = payload.get("web")
    if not isinstance(web_data, dict):
        return None

    raw_results = web_data.get("results")
    if not isinstance(raw_results, list):
        return None

    normalized_results: list[dict[str, str]] = []
    for item in raw_results:
        if not isinstance(item, dict):
            continue
        normalized = _normalize_search_result(
            title=item.get("title"),
            url=item.get("url"),
            snippet=item.get("description"),
            source=BRAVE_SOURCE,
            query=query,
            category=category,
            city=city,
            discovery_mode=DISCOVERY_MODE_BRAVE,
        )
        if normalized:
            normalized_results.append(normalized)

    return normalized_results


def _search_ddgs(
    query: str, category: str, city: str, limit: int
) -> tuple[list[dict[str, str]] | None, str | None]:
    """Return DDGS results or None when DDGS is unavailable."""
    if DDGS is None:
        return None, "ddgs_dependency_missing"

    # DDGS supports region-based locale controls. We bias toward Denmark and
    # switch language between Danish and English based on query wording.
    region = _preferred_ddgs_region(query)

    try:
        completed = subprocess.run(
            [
                sys.executable,
                "-c",
                _ddgs_runner_script(),
                query,
                str(limit),
                region,
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None, "ddgs_subprocess_failed"

    if completed.returncode != 0:
        stderr_lines = [line.strip() for line in (completed.stderr or "").splitlines() if line.strip()]
        if stderr_lines:
            return None, f"ddgs_runtime_error:{stderr_lines[0][:160]}"
        return None, "ddgs_runtime_error:non_zero_exit"

    try:
        raw_results = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return None, "ddgs_invalid_json"

    if not isinstance(raw_results, list):
        return None, "ddgs_unexpected_payload"

    normalized_results: list[dict[str, str]] = []
    for item in raw_results:
        if not isinstance(item, dict):
            continue
        normalized = _normalize_search_result(
            title=item.get("title"),
            url=item.get("href") or item.get("url"),
            snippet=item.get("body") or item.get("snippet"),
            source=DDGS_SOURCE,
            query=query,
            category=category,
            city=city,
            discovery_mode=DISCOVERY_MODE_DDGS,
        )
        if normalized:
            normalized_results.append(normalized)

    return normalized_results, None


def _normalize_search_result(
    title: Any,
    url: Any,
    snippet: Any,
    source: str,
    query: str,
    category: str,
    city: str,
    discovery_mode: str | None = None,
    source_metadata: dict[str, Any] | None = None,
) -> dict[str, str] | None:
    """Return one normalized search result or None when required fields are missing."""
    normalized_title = str(title or "").strip()
    normalized_url = str(url or "").strip()
    normalized_snippet = str(snippet or "").strip()
    if not normalized_title or not normalized_url:
        return None

    return normalize_discovery_candidate(
        source=source,
        discovery_mode=discovery_mode or source,
        title=normalized_title,
        url=normalized_url,
        snippet=normalized_snippet,
        query=query,
        category=category,
        city=city,
        source_metadata=source_metadata,
    )


def normalize_discovery_candidate(
    *,
    source: str,
    discovery_mode: str,
    title: Any,
    url: Any,
    snippet: Any = "",
    query: str,
    category: str,
    city: str,
    source_metadata: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Return one normalized discovery candidate or None when required fields are missing."""
    normalized_title = str(title or "").strip()
    normalized_url = str(url or "").strip()
    normalized_snippet = str(snippet or "").strip()
    if not normalized_title or not normalized_url:
        return None

    metadata = source_metadata if isinstance(source_metadata, dict) else {}

    return {
        "title": normalized_title,
        "candidate_name": normalized_title,
        "url": normalized_url,
        "candidate_url": normalized_url,
        "snippet": normalized_snippet,
        "description": normalized_snippet,
        "source": str(source or "").strip(),
        "discovery_mode": str(discovery_mode or "").strip(),
        "query": query,
        "source_query": query,
        "category": category,
        "city": city,
        "source_metadata": deepcopy(metadata),
    }


def apply_candidate_window(
    candidates: list[dict[str, Any]],
    *,
    limit: int | None = None,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Return a deterministic candidate slice for source-specific batch processing."""
    if limit is not None and int(limit) <= 0:
        raise ValueError("candidate limit must be a positive integer")
    if int(offset) < 0:
        raise ValueError("candidate offset must be a non-negative integer")

    start = int(offset)
    if limit is None:
        window = candidates[start:]
    else:
        window = candidates[start : start + int(limit)]
    return [dict(candidate) for candidate in window]


def _ddgs_runner_script() -> str:
    """Return the inline Python used to isolate DDGS execution in a subprocess."""
    return (
        "import json, sys\n"
        "from ddgs import DDGS\n"
        "query = sys.argv[1]\n"
        "limit = int(sys.argv[2])\n"
        "region = sys.argv[3]\n"
        "results = list(DDGS().text(query, region=region, max_results=limit))\n"
        "print(json.dumps(results))\n"
    )


def _search_country_code() -> str:
    """Return country code bias for provider calls."""
    country = str(os.getenv("SEARCH_COUNTRY_CODE") or DEFAULT_COUNTRY_CODE).strip().upper()
    if len(country) == 2:
        return country
    return DEFAULT_COUNTRY_CODE


def _preferred_search_language(query: str) -> str:
    """Return search language bias derived from query text with env override."""
    configured = str(os.getenv("SEARCH_LANGUAGE") or "").strip().lower()
    if configured:
        return configured
    lowered_query = str(query or "").lower()
    danish_markers = ("københavn", "kontakt", "hjemmeside", "ejendoms", "bolig", "forening", "drift")
    if any(marker in lowered_query for marker in danish_markers):
        return DEFAULT_DANISH_SEARCH_LANG
    return DEFAULT_ENGLISH_SEARCH_LANG


def _preferred_ddgs_region(query: str) -> str:
    """Return DDGS region code with Denmark-first localization."""
    configured = str(os.getenv("DDGS_REGION") or "").strip().lower()
    if configured:
        return configured
    search_lang = _preferred_search_language(query)
    if search_lang == DEFAULT_DANISH_SEARCH_LANG:
        return DDGS_DANISH_REGION
    return DDGS_ENGLISH_REGION


def _mock_search(query: str, category: str, city: str, limit: int) -> list[dict[str, str]]:
    """Return deterministic mock results when real search is unavailable."""
    base_results = MOCK_RESULTS.get(category, [])
    normalized_results: list[dict[str, str]] = []

    for item in base_results[:limit]:
        normalized_results.append(
            normalize_discovery_candidate(
                source=MOCK_SOURCE,
                discovery_mode=DISCOVERY_MODE_MOCK,
                title=item["title"],
                url=item["url"],
                snippet=item["snippet"],
                query=query,
                category=category,
                city=city,
            )
        )

    return [result for result in normalized_results if result is not None]
