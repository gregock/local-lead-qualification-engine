"""Lead hunter orchestration for the Example Services local MVP."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from app.db.database import (
    count_leads,
    create_hunter_run,
    create_search_result,
    fetch_lead_by_website,
    finalize_hunter_run,
    insert_or_update_lead,
    update_search_result_outcome,
    _normalize_domain_key,
    is_structured_identity,
)
from app.services.extract_service import extract_lead
from app.services.osm_service import OSMUnavailableError, search_osm_businesses
from app.services.search_service import (
    SEARCH_MODE_OPTIONS,
    SearchUnavailableError,
    build_search_plan,
    search_leads,
)

ROOT_DIR = Path(__file__).resolve().parents[2]
SYNTHETIC_LEADS_PATH = ROOT_DIR / "examples" / "synthetic-leads.json"

BLOCKED_PATH_PATTERNS = [
    "/search",
    "/rent",
    "/providers",
    "/companies",
    "/listings",
    "/monthly",
]

DOMAIN_BLOCKLIST_SUBSTRINGS = {
    "sales-intel.example.com",
    "office-listings.example.com",
    "flex-office-platform.example.com",
    "apartment-listings.example.com",
    "venue-marketplace.example.com",
    "rental-law-guide.example.com",
    "shortstay-platform.example.com",
}

INGESTION_REJECT_PATH_PATTERNS = [
    "/contact",
    "/about",
    "/blog",
    "/news",
    "/law",
    "/guide",
    "/rent",
    "/apartments",
    "/search",
]

KNOWN_DIRECTORY_DOMAIN_PATTERNS = [
    "directory",
    "listing",
    "listings",
    "yellowpages",
    "officeproviders",
    "coworker",
    "proff.",
]

CONTENT_PATTERNS = [
    "/blog",
    "/guide",
    "/news",
    "/article",
]

AUTO_DISCARD_CATEGORY_MARKETPLACE = "marketplace"
AUTO_DISCARD_CATEGORY_MEDIA = "media"
AUTO_DISCARD_CATEGORY_GEO = "geo"
AUTO_DISCARD_CATEGORY_FM = "fm"
AUTO_DISCARD_CATEGORY_GOV = "gov"
AUTO_DISCARD_CATEGORY_ADVISOR = "advisor"
AUTO_DISCARD_CATEGORY_SOFTWARE = "software"
AUTO_DISCARD_CATEGORY_DIRECTORY = "directory"
AUTO_DISCARD_CATEGORY_UNKNOWN = "unknown"

SUPPRESSION_CATEGORY_MEDIA = "media"
SUPPRESSION_CATEGORY_MARKETPLACE = "marketplace"
SUPPRESSION_CATEGORY_FM_PROVIDER = "fm_provider"
SUPPRESSION_CATEGORY_ADVISOR = "advisor"
SUPPRESSION_CATEGORY_WRONG_GEO = "wrong_geo"
SUPPRESSION_CATEGORY_OTHER = "other"

SUPPRESSED_DOMAIN_REASONS = {
    "travel-media.example.com": SUPPRESSION_CATEGORY_MEDIA,
    "venue-marketplace.example.com": SUPPRESSION_CATEGORY_MARKETPLACE,
    "office-listings.example.com": SUPPRESSION_CATEGORY_MARKETPLACE,
    "local-space-portal.example.com": SUPPRESSION_CATEGORY_MARKETPLACE,
    "global-facilities.example.com": SUPPRESSION_CATEGORY_FM_PROVIDER,
    "support-services.example.com": SUPPRESSION_CATEGORY_FM_PROVIDER,
    "rental-law-guide.example.com": SUPPRESSION_CATEGORY_ADVISOR,
    "hands-on-homes.example.com": SUPPRESSION_CATEGORY_WRONG_GEO,
}

SUPPRESSION_COUNTER_KEYS = {
    SUPPRESSION_CATEGORY_MEDIA: "suppressed_media",
    SUPPRESSION_CATEGORY_MARKETPLACE: "suppressed_marketplace",
    SUPPRESSION_CATEGORY_FM_PROVIDER: "suppressed_fm_provider",
    SUPPRESSION_CATEGORY_ADVISOR: "suppressed_advisor",
    SUPPRESSION_CATEGORY_WRONG_GEO: "suppressed_wrong_geo",
    SUPPRESSION_CATEGORY_OTHER: "suppressed_other",
}

AUTO_DISCARD_COUNTER_KEYS = {
    AUTO_DISCARD_CATEGORY_MARKETPLACE: "auto_discarded_marketplace",
    AUTO_DISCARD_CATEGORY_MEDIA: "auto_discarded_media",
    AUTO_DISCARD_CATEGORY_GEO: "auto_discarded_geo",
    AUTO_DISCARD_CATEGORY_FM: "auto_discarded_fm",
    AUTO_DISCARD_CATEGORY_GOV: "auto_discarded_gov",
}

MARKETPLACE_TERMS = [
    "find and compare",
    "compare",
    "book venues",
    "marketplace",
    "platform",
    "listings",
    "external venues",
]
MEDIA_TERMS = ["blog", "articles", "editorial", "news", "magazine"]
FACILITY_MANAGEMENT_TERMS = ["facility management", "property services", "integrated services"]
GOVERNMENT_TERMS = [
    ".gov",
    "agency",
    "public institution",
    "municipality",
    "government",
]
OPERATOR_VALID_TYPES = {"property_manager", "short_term_operator", "coworking"}
MARKETPLACE_DOMAIN_PATTERNS = [
    "venue-marketplace.example.com",
    "office-listings.example.com",
]
MEDIA_DOMAIN_PATTERNS = [
    "travel-media.example.com",
]
FM_PROVIDER_DOMAIN_PATTERNS = [
    "global-facilities.example.com",
    "support-services.example.com",
]
ADVISOR_DOMAIN_PATTERNS = [
    "rental-law-guide.example.com",
    "legal-advisor.example.com",
]
SOFTWARE_DOMAIN_PATTERNS = [
    "sales-intel.example.com",
]
DIRECTORY_DOMAIN_PATTERNS = [
    "yellowpages",
    "directory",
    "listings",
    "property-directory.example.com",
]
MARKETPLACE_OPERATOR_TERMS = [
    "marketplace",
    "book venues",
    "find and compare",
    "compare venues",
    "listing platform",
    "property listings",
    "browse listings",
]
MEDIA_OPERATOR_TERMS = [
    "editorial",
    "magazine",
    "newsroom",
    "media company",
    "content studio",
]
FM_PROVIDER_TERMS = [
    "facility management",
    "integrated facilities",
    "facility services",
    "property services provider",
    "support services provider",
    "catering services",
    "cleaning services",
]
ADVISOR_TERMS = [
    "legal",
    "law firm",
    "advokat",
    "advisory",
    "advisor",
    "broker",
    "brokerage",
    "consultant",
    "consultancy",
    "rent act",
    "rent act",
]
SOFTWARE_TERMS = [
    "saas",
    "software platform",
    "sales intelligence",
    "crm platform",
    "data platform",
]
DIRECTORY_TERMS = [
    "directory",
    "listing site",
    "classifieds",
    "find providers",
    "search listings",
    "for rent listings",
]
PHYSICAL_SPACE_TERMS = [
    "hotel",
    "apartment",
    "apartments",
    "serviced apartment",
    "restaurant",
    "cafe",
    "bar",
    "coworking",
    "workspace",
    "office space",
    "property",
    "properties",
    "building",
    "buildings",
    "housing",
    "tenant",
    "venue",
]
RECURRING_USAGE_TERMS = [
    "recurring",
    "guest",
    "guests",
    "guest stays",
    "tenant",
    "tenants",
    "member",
    "members",
    "diners",
    "bookings",
    "reservations",
    "rooms",
    "units",
    "daily operations",
    "ongoing operations",
    "multiple locations",
    "portfolio",
]
DIRECT_CONTROL_TERMS = [
    "we operate",
    "operates",
    "run",
    "runs",
    "operator",
    "operations",
    "managed by",
    "management",
    "our properties",
    "our hotels",
    "our restaurants",
    "our workspace",
    "drift",
]
DK_PHONE_PREFIXES = ("+45", "0045", "45")
CPH_ADDRESS_TERMS = ("copenhagen", "københavn")
VALID_OPERATOR_SUBTYPES = {
    "hotel",
    "serviced_apartments",
    "restaurant_group",
    "coworking",
    "housing_association",
    "property_manager",
    "unknown",
}
SUBTYPE_ANGLE_MAP = {
    "hotel": "hospitality_facilities_support",
    "serviced_apartments": "inspection_turnover_support",
    "restaurant_group": "hospitality_maintenance_support",
    "coworking": "coworking_facilities_support",
    "housing_association": "property_operations_support",
    "property_manager": "property_operations_support",
    "unknown": "general_operator_outreach",
}
HOTEL_SUBTYPE_TERMS = [
    "hotel",
    "hotels",
    "hotel group",
    "rooms",
    "reception",
    "24/7 reception",
    "meeting rooms",
]
SERVICED_APARTMENTS_SUBTYPE_TERMS = [
    "serviced apartments",
    "furnished apartments",
    "apartment hotel",
    "short stay",
    "long stay",
    "guest stays",
]
RESTAURANT_GROUP_SUBTYPE_TERMS = [
    "restaurant group",
    "multiple restaurants",
    "dining",
    "booking tables",
    "hospitality venues",
]
COWORKING_SUBTYPE_TERMS = [
    "coworking",
    "shared office",
    "workspace",
    "private office",
    "dedicated desk",
    "meeting rooms",
    "members",
]
HOUSING_ASSOCIATION_SUBTYPE_TERMS = [
    "andelsboligforening",
    "ejerforening",
    "housing association",
    "board",
    "residents",
    "units",
    "staircases",
    "shared systems",
]
PROPERTY_MANAGER_SUBTYPE_TERMS = [
    "property management",
    "property manager",
    "tenants",
    "owners",
    "rental portfolio",
    "inspections",
    "move-in",
    "move-out",
    "maintenance coordination",
]
MULTI_LOCATION_OR_UNIT_TERMS = [
    "multiple locations",
    "locations",
    "portfolio",
    "multiple units",
    "units",
    "properties",
    "buildings",
    "venues",
    "sites",
    "restaurants",
]
RECURRING_USAGE_V2_TERMS = [
    "recurring",
    "daily operations",
    "ongoing operations",
    "guest stays",
    "bookings",
    "reservations",
    "turnover",
    "move-out",
    "inspection",
    "inspections",
]
SPACE_USAGE_TERMS = [
    "guest",
    "guests",
    "member",
    "members",
    "tenant",
    "tenants",
    "residents",
    "diners",
    "workspace",
    "rooms",
    "restaurants",
]
DIRECT_OPERATIONS_TERMS = [
    "we operate",
    "operate",
    "operator",
    "operations",
    "managed by",
    "management",
    "run",
    "runs",
    "facilities",
    "facility",
]
GENERIC_WEBSITE_TERMS = [
    "welcome",
    "about us",
    "learn more",
    "read more",
    "our story",
]
AMBIGUOUS_FIT_TERMS = [
    "solutions",
    "platform",
    "consulting",
    "advisor",
    "advisory",
]
SUBTYPE_RULES: list[tuple[str, list[str]]] = [
    ("housing_association", HOUSING_ASSOCIATION_SUBTYPE_TERMS),
    ("serviced_apartments", SERVICED_APARTMENTS_SUBTYPE_TERMS),
    ("hotel", HOTEL_SUBTYPE_TERMS),
    ("coworking", COWORKING_SUBTYPE_TERMS),
    ("restaurant_group", RESTAURANT_GROUP_SUBTYPE_TERMS),
    ("property_manager", PROPERTY_MANAGER_SUBTYPE_TERMS),
]

MOCK_OPERATOR_TYPE_BY_CATEGORY = {
    "coworking": "coworking",
    "hotel": "short_term_operator",
    "property_manager": "property_manager",
    "serviced_apartments": "short_term_operator",
}


def _load_synthetic_lead_templates() -> list[dict[str, Any]]:
    """Return reusable synthetic lead templates for explicit mock mode."""
    try:
        payload = json.loads(SYNTHETIC_LEADS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return [item for item in payload if isinstance(item, dict)]


def _build_mock_lead(result: dict[str, Any], *, category: str, city: str) -> dict[str, Any]:
    """Build one deterministic offline lead for explicit mock mode."""
    templates = _load_synthetic_lead_templates()
    template = templates[0] if templates else {}
    website = str(result.get("url") or "").strip()
    domain = _extract_domain(website)
    title = str(result.get("title") or "").strip()
    snippet = str(result.get("snippet") or "").strip()
    company_name = title or (domain.split(".")[0].replace("-", " ").title() if domain else "Synthetic Lead")
    operator_type = MOCK_OPERATOR_TYPE_BY_CATEGORY.get(category, str(template.get("operator_type") or "unknown"))

    business_summary = (
        snippet
        or str(template.get("business_summary") or "Synthetic local operator for offline demo with recurring operations.")
    )
    offered_services_text = str(template.get("offered_services_text") or snippet or business_summary)
    fit_reason = str(template.get("fit_reason") or "Deterministic synthetic lead for offline workflow validation.")
    recommended_angle = str(template.get("recommended_angle") or business_summary)

    if category == "hotel":
        business_summary = (
            snippet
            or "Hotel operator with rooms, recurring guest stays, and daily hospitality operations in Copenhagen."
        )
        offered_services_text = (
            "Rooms, reception, meeting spaces, multiple locations, reservations, and day-to-day guest operations."
        )
        fit_reason = "Synthetic hospitality operator with recurring operations and clear contactability."
        recommended_angle = "hospitality_facilities_support"
    elif category == "serviced_apartments":
        business_summary = (
            snippet
            or "Serviced apartment operator with furnished units, guest stays, turnover coordination, and multiple locations."
        )
        offered_services_text = (
            "Guest-ready apartments, multiple units, turnover coordination, inspections, and local unit operations."
        )
        fit_reason = "Synthetic short-stay operator with recurring turnover and inspection needs."
        recommended_angle = "inspection_turnover_support"
    elif category == "coworking":
        business_summary = (
            snippet
            or "Coworking operator with meeting rooms, recurring member operations, and multi-site workspace support."
        )
        offered_services_text = (
            "Private offices, meeting rooms, daily member support, workspace facilities, and multiple locations."
        )
        fit_reason = "Synthetic workspace operator with recurring facilities coordination needs."
        recommended_angle = "coworking_facilities_support"
    elif category == "property_manager":
        business_summary = (
            snippet
            or "Property manager with multiple buildings, tenant coordination, and recurring building operations."
        )
        offered_services_text = (
            "Tenant support, inspections, repairs coordination, multiple buildings, and building operations."
        )
        fit_reason = "Synthetic property operator with portfolio operations and maintenance coordination."
        recommended_angle = "property_operations_support"

    source_query = str(result.get("source_query") or result.get("query") or "mock_query").strip()
    enrichment = {
        "operator_type": operator_type,
        "business_summary": business_summary,
        "offered_services_text": offered_services_text,
        "fit_reason": fit_reason,
        "recommended_angle": recommended_angle,
        "contactability_status": "strong",
    }
    return {
        "company_name": company_name,
        "website": website,
        "domain": domain,
        "linkedin_url": None,
        "contact_email": str(template.get("contact_email") or "").strip() or "operations+mock@example.test",
        "phone": str(template.get("phone") or "").strip() or "+4511223344",
        "address": f"{city}, Denmark",
        "postal_code": None,
        "maps_url": None,
        "contact_page": f"{website.rstrip('/')}/contact" if website else None,
        "source": str(result.get("source") or "mock_search"),
        "source_query": source_query,
        "category": category,
        "city": city,
        "score": None,
        "lead_score": 0,
        "outreach_priority": "low",
        "notes": (
            "Synthetic mock lead for offline demo with recurring operations, direct operator control, "
            f"and multiple locations. Source query: {source_query}."
        ),
        "outreach_draft": None,
        "status": "new",
        "is_denmark": 1,
        "is_copenhagen_like": 1,
        "likely_noise": 0,
        "enrichment": enrichment,
    }


def _format_rate(numerator: int, denominator: int) -> str:
    """Return compact percentage text for run metrics."""
    if denominator <= 0:
        return "0.0%"
    return f"{(float(numerator) / float(denominator)) * 100.0:.1f}%"


def _fetch_latest_run_query_metrics(connection: sqlite3.Connection) -> dict[str, dict[str, float | int]]:
    """Return query metrics from the most recent run for Phase 4D planning."""
    latest_run = connection.execute("SELECT MAX(id) AS run_id FROM hunter_runs").fetchone()
    run_id = int(latest_run["run_id"]) if latest_run and latest_run["run_id"] is not None else 0
    if run_id <= 0:
        return {}

    rows = connection.execute(
        """
        SELECT
            query,
            COUNT(*) AS total_results,
            SUM(CASE WHEN outcome = 'inserted_lead' THEN 1 ELSE 0 END) AS inserted,
            SUM(CASE WHEN outcome = 'duplicate_current_run' THEN 1 ELSE 0 END) AS duplicate_current_run,
            SUM(CASE WHEN outcome = 'likely_noise' THEN 1 ELSE 0 END) AS likely_noise,
            COUNT(DISTINCT COALESCE(NULLIF(domain, ''), normalized_url)) AS unique_domains
        FROM search_results
        WHERE run_id = ?
        GROUP BY query
        """,
        (run_id,),
    ).fetchall()

    metrics_by_query: dict[str, dict[str, float | int]] = {}
    for row in rows:
        query = str(row["query"] or "").strip().lower()
        if not query:
            continue
        total_results = int(row["total_results"] or 0)
        unique_domains = int(row["unique_domains"] or 0)
        novelty = 0.0 if total_results <= 0 else round(unique_domains / total_results, 4)
        metrics_by_query[query] = {
            "inserted": int(row["inserted"] or 0),
            "duplicate_current_run": int(row["duplicate_current_run"] or 0),
            "likely_noise": int(row["likely_noise"] or 0),
            "total_results": total_results,
            "novelty": novelty,
        }
    return metrics_by_query


def is_blocked_url(url: str) -> bool:
    """Return whether URL matches deterministic blocked listing/search patterns."""
    url_lower = str(url or "").lower()
    return any(pattern in url_lower for pattern in BLOCKED_PATH_PATTERNS)


def is_content_page(url: str) -> bool:
    """Return whether URL matches deterministic content-page patterns."""
    url_lower = str(url or "").lower()
    return any(pattern in url_lower for pattern in CONTENT_PATTERNS)


def _normalize_to_root_website(url: str) -> str | None:
    """Return normalized root homepage URL or None when URL cannot be parsed."""
    if is_structured_identity(url):
        return str(url).strip().lower()
    parsed = _parse_url(url)
    if not parsed:
        return None
    hostname = (parsed.hostname or parsed.netloc or "").strip().lower().removeprefix("www.")
    if not hostname:
        return None
    if hostname.endswith(":80"):
        hostname = hostname[:-3]
    if hostname.endswith(":443"):
        hostname = hostname[:-4]
    return f"https://{hostname}"


def _parse_url(url: str):
    raw_url = str(url or "").strip()
    if not raw_url:
        return None
    parsed = urlparse(raw_url)
    if not parsed.scheme:
        parsed = urlparse(f"https://{raw_url.lstrip('/')}")
    return parsed if (parsed.netloc or parsed.hostname) else None


def _extract_domain(url: str) -> str:
    """Return normalized domain from URL-like input or empty string."""
    return _normalize_domain_key(url)


def suppressed_domain_reason(url: str) -> tuple[str, str] | None:
    """Return (domain, suppression_reason) when URL domain is hard-suppressed."""
    domain = _extract_domain(url)
    if not domain:
        return None
    for blocked_domain, reason in SUPPRESSED_DOMAIN_REASONS.items():
        if domain == blocked_domain or domain.endswith(f".{blocked_domain}"):
            return (domain, reason)
    return None


def _pre_extract_reject_reason(url: str) -> str | None:
    """Return a deterministic rejection reason for clearly bad pre-extraction URLs."""
    raw_url = str(url or "").strip()
    if not raw_url:
        return "Missing URL before extraction"

    if is_blocked_url(raw_url):
        return "Blocked URL pattern before extraction"
    if is_content_page(raw_url):
        return "Content page URL before extraction"

    parsed = _parse_url(raw_url)
    if not parsed:
        return "Invalid URL before extraction"

    domain = (parsed.hostname or parsed.netloc or "").strip().lower().removeprefix("www.")
    for blocked_domain in DOMAIN_BLOCKLIST_SUBSTRINGS:
        if blocked_domain in domain:
            return f"Domain blocklist match before extraction: {blocked_domain}"

    if any(marker in domain for marker in KNOWN_DIRECTORY_DOMAIN_PATTERNS):
        return "Known directory-like domain before extraction"

    return None


class LeadHunter:
    """Run a local lead discovery pass and persist normalized leads."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def run(
        self,
        categories: list[str] | None = None,
        city: str = "Copenhagen",
        limit_per_query: int = 5,
        search_mode: str = "auto",
        max_queries: int | None = None,
        candidate_limit: int | None = None,
        candidate_offset: int = 0,
        dry_run: bool = False,
        structured_bbox: tuple[float, float, float, float] | None = None,
    ) -> dict[str, Any]:
        """Discover, normalize, and store leads for the selected categories."""
        if candidate_limit is not None and int(candidate_limit) <= 0:
            raise ValueError("candidate_limit must be a positive integer")
        if int(candidate_offset) < 0:
            raise ValueError("candidate_offset must be a non-negative integer")

        requested_mode = search_mode if search_mode in SEARCH_MODE_OPTIONS else "auto"
        prior_query_metrics = _fetch_latest_run_query_metrics(connection=self.connection)
        if requested_mode == "osm":
            search_plan = [
                {
                    "category": "structured_business",
                    "operator_subtype": "structured_business",
                    "query": "osm:structured_businesses",
                }
            ]
        else:
            try:
                if max_queries is None:
                    search_plan = build_search_plan(
                        categories=categories,
                        city=city,
                        prior_query_metrics=prior_query_metrics,
                    )
                else:
                    search_plan = build_search_plan(
                        categories=categories,
                        city=city,
                        max_queries=max_queries,
                        prior_query_metrics=prior_query_metrics,
                    )
            except TypeError:
                # Compatibility with test monkeypatches that still use pre-Phase 4D signature.
                if max_queries is None:
                    search_plan = build_search_plan(categories=categories, city=city)
                else:
                    search_plan = build_search_plan(categories=categories, city=city, max_queries=max_queries)
        seen_websites: dict[str, int | None] = {}
        seen_domains_this_run: set[str] = set()
        inserted_count = 0
        updated_count = 0
        duplicate_existing_count = 0
        duplicate_current_run_count = 0
        likely_noise_count = 0
        suppressed_count = 0
        auto_discarded_count = 0
        extraction_failure_count = 0
        ignored_count = 0
        processed_count = 0
        category_counts: dict[str, int] = {}
        suppression_counters = {counter_key: 0 for counter_key in SUPPRESSION_COUNTER_KEYS.values()}
        auto_discard_counters = {counter_key: 0 for counter_key in AUTO_DISCARD_COUNTER_KEYS.values()}
        queries_executed_by_subtype: dict[str, int] = {}
        results_by_subtype: dict[str, int] = {}
        inserted_by_subtype: dict[str, int] = {}
        suppressed_by_subtype: dict[str, int] = {}
        discarded_by_subtype: dict[str, int] = {}
        query_metrics_by_key: dict[tuple[str, str], dict[str, Any]] = {}
        modes_used: set[str] = set()
        result_sources_used: set[str] = set()
        query_summary_lines = [
            f"[{item.get('operator_subtype') or item.get('category') or 'unknown'}] {item['query']}"
            for item in search_plan
        ]
        run_id = create_hunter_run(
            category=", ".join(sorted({item["category"] for item in search_plan})),
            city=city,
            search_mode=requested_mode,
            query_count=len(search_plan),
            query_summary="\n".join(query_summary_lines),
            connection=self.connection,
        )

        try:
            for item in search_plan:
                category = item["category"]
                subtype = str(item.get("operator_subtype") or category or "unknown").strip().lower() or "unknown"
                query = item["query"]
                queries_executed_by_subtype[subtype] = queries_executed_by_subtype.get(subtype, 0) + 1
                query_metrics = _get_query_metrics_entry(
                    query_metrics_by_key=query_metrics_by_key,
                    query=query,
                    category=category,
                    operator_subtype=subtype,
                )
                if requested_mode == "osm":
                    search_response = search_osm_businesses(
                        city=city,
                        categories=categories,
                        bbox=structured_bbox if structured_bbox is not None else None,
                        limit=candidate_limit,
                        offset=candidate_offset,
                    )
                else:
                    search_response = search_leads(
                        query=query,
                        category=category,
                        city=city,
                        limit=limit_per_query,
                        mode=requested_mode,
                        allow_mock_fallback=requested_mode == "mock",
                        candidate_limit=candidate_limit,
                        candidate_offset=candidate_offset,
                    )
                modes_used.add(str(search_response["mode_used"]))
                query_metrics["raw_results_count"] += len(search_response["results"])
                for rank, result in enumerate(search_response["results"], start=1):
                    result = dict(result or {})
                    result["source_query"] = str(result.get("source_query") or result.get("query") or query).strip()
                    result["query"] = str(result.get("query") or result.get("source_query") or query).strip()
                    result["discovery_mode"] = str(
                        result.get("discovery_mode") or search_response["mode_used"] or requested_mode
                    ).strip()
                    result_subtype = (
                        str(result.get("category") or subtype or "unknown").strip().lower() or "unknown"
                    )
                    result["operator_subtype"] = result_subtype
                    result_sources_used.add(str(result.get("source") or "unknown"))
                    processed_count += 1
                    results_by_subtype[result_subtype] = results_by_subtype.get(result_subtype, 0) + 1
                    result_id = create_search_result(
                        run_id=run_id,
                        query=str(result.get("source_query") or query),
                        source=str(result.get("source") or "unknown"),
                        rank=rank,
                        title=str(result.get("title") or ""),
                        url=str(result.get("url") or ""),
                        snippet=str(result.get("snippet") or ""),
                        connection=self.connection,
                    )

                    raw_url = str(result.get("url") or "").strip()
                    normalized_domain = _extract_domain(raw_url)
                    if normalized_domain:
                        query_metrics["_unique_domains"].add(normalized_domain)
                    suppressed_match = suppressed_domain_reason(raw_url)
                    if suppressed_match:
                        _, suppression_reason = suppressed_match
                        suppressed_count += 1
                        query_metrics["suppressed"] += 1
                        suppressed_by_subtype[result_subtype] = suppressed_by_subtype.get(result_subtype, 0) + 1
                        counter_key = SUPPRESSION_COUNTER_KEYS.get(suppression_reason, "suppressed_other")
                        suppression_counters[counter_key] += 1
                        update_search_result_outcome(
                            result_id,
                            "suppressed",
                            reason=f"suppressed_domain:{suppression_reason}",
                            connection=self.connection,
                        )
                        continue

                    pre_extract_reject_reason = _pre_extract_reject_reason(raw_url)
                    if pre_extract_reject_reason:
                        print(f"[filtered_path] {raw_url}")
                        ignored_count += 1
                        update_search_result_outcome(
                            result_id,
                            "ignored_non_company",
                            reason=pre_extract_reject_reason,
                            connection=self.connection,
                        )
                        continue

                    if normalized_domain and normalized_domain in seen_domains_this_run:
                        duplicate_current_run_count += 1
                        query_metrics["duplicate_current_run"] += 1
                        update_search_result_outcome(
                            result_id,
                            "duplicate_current_run",
                            reason="duplicate_domain_current_run",
                            connection=self.connection,
                        )
                        continue
                    if normalized_domain:
                        seen_domains_this_run.add(normalized_domain)

                    if requested_mode == "mock" and str(result.get("source") or "").strip().lower() == "mock_search":
                        lead = _build_mock_lead(result, category=category, city=city)
                    else:
                        try:
                            lead = extract_lead(result=result, category=category, city=city)
                        except Exception as error:
                            extraction_failure_count += 1
                            update_search_result_outcome(
                                result_id,
                                "extraction_failed",
                                reason=str(error),
                                connection=self.connection,
                            )
                            continue

                    lead["last_run_id"] = run_id
                    lead["first_source_query"] = lead.get("source_query")
                    lead["last_source_query"] = lead.get("source_query")
                    website = str(lead.get("website") or "").strip()
                    if not website:
                        update_search_result_outcome(
                            result_id,
                            "skipped_invalid",
                            reason="No normalized website extracted",
                            connection=self.connection,
                        )
                        continue

                    normalized_root_website = _normalize_to_root_website(website)
                    if not normalized_root_website:
                        print(f"[filtered_path] {website}")
                        ignored_count += 1
                        update_search_result_outcome(
                            result_id,
                            "skipped_invalid",
                            reason="Invalid website URL extracted",
                            connection=self.connection,
                        )
                        continue
                    lead["website"] = normalized_root_website
                    website = normalized_root_website

                    blocked_insert_reason = _blocked_insert_reason(lead)
                    if blocked_insert_reason:
                        filtered_domain = str(lead.get("domain") or "").strip().lower()
                        if not filtered_domain:
                            filtered_domain = (urlparse(website).hostname or "").strip().lower()
                        print(f"[filtered] {filtered_domain} - {blocked_insert_reason}")
                        ignored_count += 1
                        update_search_result_outcome(
                            result_id,
                            "ignored_non_company",
                            reason=blocked_insert_reason,
                            connection=self.connection,
                        )
                        continue

                    should_discard, discard_category, discard_reason = should_discard_lead(lead)
                    if should_discard:
                        auto_discarded_count += 1
                        query_metrics["auto_discarded"] += 1
                        discarded_by_subtype[result_subtype] = discarded_by_subtype.get(result_subtype, 0) + 1
                        counter_key = AUTO_DISCARD_COUNTER_KEYS.get(discard_category)
                        if counter_key:
                            auto_discard_counters[counter_key] += 1
                        update_search_result_outcome(
                            result_id,
                            "auto_discarded",
                            reason=discard_reason,
                            connection=self.connection,
                        )
                        continue

                    existing_lead = fetch_lead_by_website(website, connection=self.connection)

                    if website in seen_websites:
                        if existing_lead and _should_refresh_existing_quality(existing_lead, lead):
                            insert_or_update_lead(lead=lead, connection=self.connection)
                        duplicate_existing_count += 1
                        update_search_result_outcome(
                            result_id,
                            "duplicate_existing",
                            lead_id=seen_websites[website] or (int(existing_lead["id"]) if existing_lead else None),
                            reason="Duplicate website within current run",
                            connection=self.connection,
                        )
                        continue

                    ignored_reason = _ignored_non_company_reason(lead)
                    if ignored_reason:
                        ignored_count += 1
                        update_search_result_outcome(
                            result_id,
                            "ignored_non_company",
                            lead_id=int(existing_lead["id"]) if existing_lead else None,
                            reason=ignored_reason,
                            connection=self.connection,
                        )
                        continue

                    hard_suppression_reason = _hard_suppression_reason(lead)
                    if hard_suppression_reason:
                        if existing_lead and _should_refresh_existing_quality(existing_lead, lead):
                            insert_or_update_lead(lead=lead, connection=self.connection)
                        ignored_count += 1
                        update_search_result_outcome(
                            result_id,
                            "ignored_non_company",
                            lead_id=int(existing_lead["id"]) if existing_lead else None,
                            reason=hard_suppression_reason,
                            connection=self.connection,
                        )
                        continue

                    if bool(lead.get("likely_noise")) and existing_lead is None:
                        likely_noise_count += 1
                        query_metrics["likely_noise"] += 1
                        update_search_result_outcome(
                            result_id,
                            "likely_noise",
                            reason=_likely_noise_reason(lead),
                            connection=self.connection,
                        )
                        continue

                    action, lead_id = insert_or_update_lead(lead=lead, connection=self.connection)
                    seen_websites[website] = lead_id
                    if action == "inserted":
                        inserted_count += 1
                        query_metrics["inserted"] += 1
                        lead_category = str(lead.get("category") or category or "").strip()
                        category_counts[lead_category] = category_counts.get(lead_category, 0) + 1
                        inserted_by_subtype[result_subtype] = inserted_by_subtype.get(result_subtype, 0) + 1
                        update_search_result_outcome(
                            result_id,
                            "inserted_lead",
                            lead_id=lead_id,
                            connection=self.connection,
                        )
                    elif action == "updated":
                        updated_count += 1
                        query_metrics["updated"] += 1
                        update_search_result_outcome(
                            result_id,
                            "updated_lead",
                            lead_id=lead_id,
                            connection=self.connection,
                        )
                    else:
                        duplicate_existing_count += 1
                        update_search_result_outcome(
                            result_id,
                            "duplicate_existing",
                            lead_id=lead_id,
                            reason="Existing website already stored",
                            connection=self.connection,
                        )
        except (SearchUnavailableError, OSMUnavailableError) as error:
            subtype_notes = _subtype_metrics_note(
                queries_executed_by_subtype=queries_executed_by_subtype,
                results_by_subtype=results_by_subtype,
                inserted_by_subtype=inserted_by_subtype,
                suppressed_by_subtype=suppressed_by_subtype,
                discarded_by_subtype=discarded_by_subtype,
            )
            finalize_hunter_run(
                run_id,
                search_mode="search_unavailable",
                result_count=processed_count,
                processed_count=processed_count,
                inserted_count=inserted_count,
                updated_count=updated_count,
                notes=(
                    f"requested_mode={requested_mode}; "
                    f"modes_used={','.join(sorted(modes_used)) or 'none'}; "
                    f"sources_used={','.join(sorted(result_sources_used)) or 'none'}; "
                    f"search_unavailable={error}; "
                    f"duplicate_existing={duplicate_existing_count}; "
                    f"duplicate_current_run={duplicate_current_run_count}; "
                    f"likely_noise={likely_noise_count}; "
                    f"ignored={ignored_count}; "
                    f"suppressed={suppressed_count}; "
                    f"suppressed_media={suppression_counters['suppressed_media']}; "
                    f"suppressed_marketplace={suppression_counters['suppressed_marketplace']}; "
                    f"suppressed_fm_provider={suppression_counters['suppressed_fm_provider']}; "
                    f"suppressed_advisor={suppression_counters['suppressed_advisor']}; "
                    f"suppressed_wrong_geo={suppression_counters['suppressed_wrong_geo']}; "
                    f"suppressed_other={suppression_counters['suppressed_other']}; "
                    f"auto_discarded={auto_discarded_count}; "
                    f"auto_discarded_marketplace={auto_discard_counters['auto_discarded_marketplace']}; "
                    f"auto_discarded_media={auto_discard_counters['auto_discarded_media']}; "
                    f"auto_discarded_geo={auto_discard_counters['auto_discarded_geo']}; "
                    f"auto_discarded_fm={auto_discard_counters['auto_discarded_fm']}; "
                    f"auto_discarded_gov={auto_discard_counters['auto_discarded_gov']}; "
                    f"extraction_failed={extraction_failure_count}; "
                    f"{subtype_notes}"
                ),
                connection=self.connection,
            )
            raise

        summarized_mode = _summarize_search_mode(modes_used, requested_mode)
        subtype_notes = _subtype_metrics_note(
            queries_executed_by_subtype=queries_executed_by_subtype,
            results_by_subtype=results_by_subtype,
            inserted_by_subtype=inserted_by_subtype,
            suppressed_by_subtype=suppressed_by_subtype,
            discarded_by_subtype=discarded_by_subtype,
        )
        finalize_hunter_run(
            run_id,
            search_mode=summarized_mode,
            result_count=processed_count,
            processed_count=processed_count,
            inserted_count=inserted_count,
            updated_count=updated_count,
            notes=(
                f"requested_mode={requested_mode}; "
                f"modes_used={','.join(sorted(modes_used)) or 'mock_fallback'}; "
                f"sources_used={','.join(sorted(result_sources_used)) or 'none'}; "
                f"duplicate_existing={duplicate_existing_count}; "
                f"duplicate_current_run={duplicate_current_run_count}; "
                f"likely_noise={likely_noise_count}; "
                f"ignored={ignored_count}; "
                f"suppressed={suppressed_count}; "
                f"suppressed_media={suppression_counters['suppressed_media']}; "
                f"suppressed_marketplace={suppression_counters['suppressed_marketplace']}; "
                f"suppressed_fm_provider={suppression_counters['suppressed_fm_provider']}; "
                f"suppressed_advisor={suppression_counters['suppressed_advisor']}; "
                f"suppressed_wrong_geo={suppression_counters['suppressed_wrong_geo']}; "
                f"suppressed_other={suppression_counters['suppressed_other']}; "
                f"auto_discarded={auto_discarded_count}; "
                f"auto_discarded_marketplace={auto_discard_counters['auto_discarded_marketplace']}; "
                f"auto_discarded_media={auto_discard_counters['auto_discarded_media']}; "
                f"auto_discarded_geo={auto_discard_counters['auto_discarded_geo']}; "
                f"auto_discarded_fm={auto_discard_counters['auto_discarded_fm']}; "
                f"auto_discarded_gov={auto_discard_counters['auto_discarded_gov']}; "
                f"extraction_failed={extraction_failure_count}; "
                f"{subtype_notes}"
            ),
            connection=self.connection,
        )

        subtype_keys = sorted(
            {
                *queries_executed_by_subtype.keys(),
                *results_by_subtype.keys(),
                *inserted_by_subtype.keys(),
                *suppressed_by_subtype.keys(),
                *discarded_by_subtype.keys(),
            }
        )
        insert_rate_by_subtype = {
            subtype: _format_rate(inserted_by_subtype.get(subtype, 0), results_by_subtype.get(subtype, 0))
            for subtype in subtype_keys
        }
        suppression_rate_by_subtype = {
            subtype: _format_rate(suppressed_by_subtype.get(subtype, 0), results_by_subtype.get(subtype, 0))
            for subtype in subtype_keys
        }
        query_metrics = _finalize_query_metrics(query_metrics_by_key)
        top_queries_by_inserted = _top_queries_by_metric(query_metrics, metric="inserted")
        top_queries_by_duplicate_current_run = _top_queries_by_metric(query_metrics, metric="duplicate_current_run")
        top_queries_by_likely_noise = _top_queries_by_metric(query_metrics, metric="likely_noise")

        return {
            "run_id": run_id,
            "city": city,
            "categories": sorted({item["category"] for item in search_plan}),
            "queries_count": len(search_plan),
            "processed_results": processed_count,
            "inserted_leads": inserted_count,
            "updated_leads": updated_count,
            "skipped_duplicates": duplicate_existing_count,
            "duplicate_existing": duplicate_existing_count,
            "duplicate_current_run": duplicate_current_run_count,
            "likely_noise_results": likely_noise_count,
            "suppressed_results": suppressed_count,
            "auto_discarded_results": auto_discarded_count,
            "ignored_non_company_results": ignored_count,
            "extraction_failed_results": extraction_failure_count,
            "category_counts": category_counts,
            "total_leads_in_database": count_leads(connection=self.connection),
            "requested_search_mode": requested_mode,
            "search_mode": summarized_mode,
            "search_modes_used": sorted(modes_used),
            "result_sources_used": sorted(result_sources_used),
            "dry_run": bool(dry_run),
            "queries_executed_by_subtype": queries_executed_by_subtype,
            "results_by_subtype": results_by_subtype,
            "inserted_by_subtype": inserted_by_subtype,
            "suppressed_by_subtype": suppressed_by_subtype,
            "discarded_by_subtype": discarded_by_subtype,
            "insert_rate_by_subtype": insert_rate_by_subtype,
            "suppression_rate_by_subtype": suppression_rate_by_subtype,
            "query_metrics": query_metrics,
            "top_queries_by_inserted": top_queries_by_inserted,
            "top_queries_by_duplicate_current_run": top_queries_by_duplicate_current_run,
            "top_queries_by_likely_noise": top_queries_by_likely_noise,
            **suppression_counters,
            **auto_discard_counters,
        }


def _get_query_metrics_entry(
    *,
    query_metrics_by_key: dict[tuple[str, str], dict[str, Any]],
    query: str,
    category: str,
    operator_subtype: str,
) -> dict[str, Any]:
    """Return mutable metrics bucket for one query/subtype pair."""
    key = (operator_subtype, query)
    if key not in query_metrics_by_key:
        query_metrics_by_key[key] = {
            "query": query,
            "category": category,
            "operator_subtype": operator_subtype,
            "raw_results_count": 0,
            "duplicate_current_run": 0,
            "suppressed": 0,
            "auto_discarded": 0,
            "inserted": 0,
            "updated": 0,
            "likely_noise": 0,
            "_unique_domains": set(),
        }
    return query_metrics_by_key[key]


def _finalize_query_metrics(query_metrics_by_key: dict[tuple[str, str], dict[str, Any]]) -> list[dict[str, Any]]:
    """Return JSON-safe query-level observability metrics."""
    finalized: list[dict[str, Any]] = []
    for key in sorted(query_metrics_by_key.keys()):
        metrics = query_metrics_by_key[key]
        unique_domains_processed = len(metrics.get("_unique_domains", set()))
        raw_results_count = int(metrics.get("raw_results_count", 0))
        novelty_rate = 0.0 if raw_results_count <= 0 else round(unique_domains_processed / raw_results_count, 4)
        finalized.append(
            {
                "query": str(metrics.get("query") or ""),
                "category": str(metrics.get("category") or ""),
                "operator_subtype": str(metrics.get("operator_subtype") or ""),
                "raw_results_count": raw_results_count,
                "unique_domains_processed": unique_domains_processed,
                "duplicate_current_run": int(metrics.get("duplicate_current_run", 0)),
                "suppressed": int(metrics.get("suppressed", 0)),
                "auto_discarded": int(metrics.get("auto_discarded", 0)),
                "inserted": int(metrics.get("inserted", 0)),
                "updated": int(metrics.get("updated", 0)),
                "likely_noise": int(metrics.get("likely_noise", 0)),
                "novelty_rate": novelty_rate,
            }
        )
    return finalized


def _top_queries_by_metric(
    query_metrics: list[dict[str, Any]], metric: str, limit: int = 10
) -> list[dict[str, Any]]:
    """Return top query metric rows ordered by metric desc then novelty desc."""
    sorted_rows = sorted(
        query_metrics,
        key=lambda row: (
            -int(row.get(metric) or 0),
            -float(row.get("novelty_rate") or 0.0),
            -int(row.get("raw_results_count") or 0),
            str(row.get("query") or ""),
        ),
    )
    top_rows: list[dict[str, Any]] = []
    for row in sorted_rows:
        if int(row.get(metric) or 0) <= 0:
            continue
        top_rows.append(
            {
                "query": str(row.get("query") or ""),
                "category": str(row.get("category") or ""),
                "operator_subtype": str(row.get("operator_subtype") or ""),
                metric: int(row.get(metric) or 0),
                "raw_results_count": int(row.get("raw_results_count") or 0),
                "unique_domains_processed": int(row.get("unique_domains_processed") or 0),
                "novelty_rate": float(row.get("novelty_rate") or 0.0),
            }
        )
        if len(top_rows) >= limit:
            break
    return top_rows


def _subtype_metrics_note(
    *,
    queries_executed_by_subtype: dict[str, int],
    results_by_subtype: dict[str, int],
    inserted_by_subtype: dict[str, int],
    suppressed_by_subtype: dict[str, int],
    discarded_by_subtype: dict[str, int],
) -> str:
    """Return compact subtype metrics text for persisted run notes."""
    subtypes = sorted(
        {
            *queries_executed_by_subtype.keys(),
            *results_by_subtype.keys(),
            *inserted_by_subtype.keys(),
            *suppressed_by_subtype.keys(),
            *discarded_by_subtype.keys(),
        }
    )
    parts: list[str] = []
    for subtype in subtypes:
        parts.append(
            (
                f"{subtype}:q={queries_executed_by_subtype.get(subtype, 0)}"
                f",r={results_by_subtype.get(subtype, 0)}"
                f",i={inserted_by_subtype.get(subtype, 0)}"
                f",s={suppressed_by_subtype.get(subtype, 0)}"
                f",d={discarded_by_subtype.get(subtype, 0)}"
            )
        )
    return f"subtype_metrics={' | '.join(parts)}" if parts else "subtype_metrics=none"


def _summarize_search_mode(modes_used: set[str], requested_mode: str) -> str:
    """Return a single search-mode label for the run summary."""
    if not modes_used:
        return "mock_fallback" if requested_mode == "mock" else requested_mode
    if len(modes_used) == 1:
        return next(iter(modes_used))
    if "brave" in modes_used:
        return "brave"
    if "ddgs" in modes_used:
        return "ddgs"
    return "mock_fallback"


def _ignored_non_company_reason(lead: dict[str, Any]) -> str | None:
    """Return a readable reason when a result is clearly not a company lead."""
    domain = str(lead.get("domain") or "").lower()
    notes = str(lead.get("notes") or "").lower()
    if domain in {
        "facebook.com",
        "instagram.com",
        "linkedin.com",
        "wikipedia.org",
        "youtube.com",
        "reddit.com",
        "booking.com",
        "boligportal.dk",
    }:
        return f"Non-company domain: {domain}"
    for marker in [
        "encyclopedia",
        "public-information",
        "social-profile",
        "redirect-page",
        "blocked-domain",
        "hard-suppressed-path",
        "hard-suppressed-query-page",
    ]:
        if marker in notes:
            return f"Non-company result: {marker}"
    return None


def _hard_suppression_reason(lead: dict[str, Any]) -> str | None:
    """Return explicit reason when extraction marked this lead as hard-suppressed."""
    notes = str(lead.get("notes") or "")
    if "Hard suppression:" not in notes:
        return None
    return notes.split("Hard suppression:", 1)[1].split(" | ", 1)[0].strip() or "Hard suppression rules matched"


def _likely_noise_reason(lead: dict[str, Any]) -> str:
    """Return a short reason for a likely-noise search result."""
    notes = str(lead.get("notes") or "").strip()
    if "Noise flags:" in notes:
        return notes.split("Noise flags:", 1)[1].split(" | ", 1)[0].strip() or "Likely noise"
    return "Lead flagged as likely noise by extraction heuristics"


def _should_refresh_existing_quality(existing_lead: dict[str, Any], new_lead: dict[str, Any]) -> bool:
    """Return whether duplicate-hit leads should still refresh persisted quality fields."""
    existing_noise = bool(existing_lead.get("likely_noise"))
    new_noise = bool(new_lead.get("likely_noise"))
    if new_noise and not existing_noise:
        return True

    existing_score = existing_lead.get("lead_score")
    new_score = new_lead.get("lead_score")
    if new_score is not None and existing_score is not None and int(new_score) != int(existing_score):
        return True

    existing_priority = str(existing_lead.get("outreach_priority") or "").strip().lower()
    new_priority = str(new_lead.get("outreach_priority") or "").strip().lower()
    if new_priority and existing_priority != new_priority:
        return True

    return False


def _blocked_insert_reason(lead: dict[str, Any]) -> str | None:
    """Return explicit reason when a lead should not be inserted into the DB."""
    website = str(lead.get("website") or "").strip().lower()
    if not website:
        return None
    if is_structured_identity(website):
        return None

    if is_blocked_url(website):
        return "Blocked URL pattern"
    if is_content_page(website):
        return "Content page URL"

    domain = str(lead.get("domain") or "").strip().lower()
    if not domain:
        domain = (urlparse(website).hostname or "").strip().lower()

    for blocked_domain in DOMAIN_BLOCKLIST_SUBSTRINGS:
        if blocked_domain in domain:
            return f"Domain blocklist match: {blocked_domain}"

    website_path = urlparse(website).path.lower()
    for pattern in INGESTION_REJECT_PATH_PATTERNS:
        if pattern == "/contact":
            # Keep /contact links as optional contact surfaces only.
            contact_page = str(lead.get("contact_page") or "").strip().lower()
            if contact_page and pattern in urlparse(contact_page).path.lower() and pattern not in website_path:
                continue
        if pattern in website_path:
            return f"URL path filter match: {pattern}"

    if domain.endswith(".example"):
        return "Blocked domain suffix: .example"

    has_email = bool(str(lead.get("contact_email") or "").strip())
    has_phone = bool(str(lead.get("phone") or "").strip())
    if not has_email and not has_phone:
        if any(marker in domain for marker in KNOWN_DIRECTORY_DOMAIN_PATTERNS):
            return "No email/phone and domain matches known directory pattern"

    return None


def _combined_lead_text(lead_data: dict[str, Any]) -> str:
    """Return one lowercased text block for deterministic discard checks."""
    enrichment = lead_data.get("enrichment") if isinstance(lead_data.get("enrichment"), dict) else {}
    parts = [
        str(lead_data.get("company_name") or ""),
        str(lead_data.get("website") or ""),
        str(lead_data.get("domain") or ""),
        str(lead_data.get("notes") or ""),
        str(lead_data.get("address") or ""),
        str(lead_data.get("category") or ""),
        str(enrichment.get("business_summary") or ""),
        str(enrichment.get("offered_services_text") or ""),
        str(enrichment.get("fit_reason") or ""),
        str(enrichment.get("operator_type") or ""),
        str(enrichment.get("recommended_angle") or ""),
    ]
    return " ".join(parts).lower()


def _domain_matches(domain: str, patterns: list[str]) -> bool:
    """Return whether domain contains one of the given patterns."""
    return any(pattern in domain for pattern in patterns)


def validate_operator(lead_data: dict[str, Any]) -> tuple[bool, str]:
    """Return whether a lead is a valid operator and the deterministic validation reason."""
    combined = _combined_lead_text(lead_data)
    domain = str(lead_data.get("domain") or "").strip().lower()
    enrichment = lead_data.get("enrichment") if isinstance(lead_data.get("enrichment"), dict) else {}
    operator_type = str(enrichment.get("operator_type") or "").strip().lower()

    if not _has_strong_dk_signal(lead_data, combined):
        return (False, "not_operator_wrong_geo")

    if _domain_matches(domain, MARKETPLACE_DOMAIN_PATTERNS):
        return (False, "not_operator_marketplace")

    if _domain_matches(domain, DIRECTORY_DOMAIN_PATTERNS):
        return (False, "not_operator_directory")

    if any(term in combined for term in MARKETPLACE_OPERATOR_TERMS):
        return (False, "not_operator_marketplace")

    if any(term in combined for term in DIRECTORY_TERMS):
        return (False, "not_operator_directory")

    if _domain_matches(domain, MEDIA_DOMAIN_PATTERNS) or any(term in combined for term in MEDIA_OPERATOR_TERMS):
        return (False, "not_operator_media")

    if _domain_matches(domain, FM_PROVIDER_DOMAIN_PATTERNS) or any(term in combined for term in FM_PROVIDER_TERMS):
        return (False, "not_operator_fm_provider")

    if domain.endswith(".gov") or ".gov." in domain or any(term in combined for term in GOVERNMENT_TERMS):
        return (False, "not_operator_government")

    if _domain_matches(domain, ADVISOR_DOMAIN_PATTERNS) or operator_type == "advisor" or any(
        term in combined for term in ADVISOR_TERMS
    ):
        return (False, "not_operator_advisor")

    if _domain_matches(domain, SOFTWARE_DOMAIN_PATTERNS) or any(term in combined for term in SOFTWARE_TERMS):
        return (False, "not_operator_software")

    if operator_type == "cleaning_service":
        return (False, "not_operator_fm_provider")

    physical_space_evidence = operator_type in OPERATOR_VALID_TYPES or any(
        term in combined for term in PHYSICAL_SPACE_TERMS
    )
    recurring_usage_evidence = any(term in combined for term in RECURRING_USAGE_TERMS)
    operational_control_evidence = operator_type in OPERATOR_VALID_TYPES or any(
        term in combined for term in DIRECT_CONTROL_TERMS
    )

    if physical_space_evidence and recurring_usage_evidence and operational_control_evidence:
        return (True, "operator_validated")
    return (False, "not_operator_unknown")


def classify_operator_subtype(lead_data: dict[str, Any]) -> str:
    """Return deterministic operator subtype for already validated operators."""
    if int(lead_data.get("is_operator") or 0) != 1:
        return "unknown"

    combined = _combined_lead_text(lead_data)
    domain = str(lead_data.get("domain") or "").strip().lower()
    best_subtype = "unknown"
    best_hits = 0

    for subtype, terms in SUBTYPE_RULES:
        hits = sum(1 for term in terms if term in combined)
        if subtype == "hotel" and "hotel" in domain:
            hits += 1
        if hits > best_hits:
            best_subtype = subtype
            best_hits = hits

    if best_hits > 0:
        return best_subtype
    return "unknown"


def _derive_subtype_angle(operator_subtype: str) -> str:
    """Return phase-2 recommended angle from operator subtype."""
    normalized = str(operator_subtype or "").strip().lower()
    return SUBTYPE_ANGLE_MAP.get(normalized, SUBTYPE_ANGLE_MAP["unknown"])


def _derive_contactability_points(lead_data: dict[str, Any]) -> int:
    """Return contactability points for scoring v2."""
    has_email = bool(str(lead_data.get("contact_email") or "").strip())
    has_phone = bool(str(lead_data.get("phone") or "").strip())
    has_contact_page = bool(str(lead_data.get("contact_page") or "").strip())
    has_linkedin = bool(str(lead_data.get("linkedin_url") or "").strip())
    has_address = bool(str(lead_data.get("address") or "").strip())
    contactability_surfaces = sum([has_email, has_phone, has_contact_page, has_linkedin, has_address])
    if has_email and has_phone:
        return 5
    if contactability_surfaces >= 3:
        return 4
    if contactability_surfaces >= 2:
        return 2
    if contactability_surfaces == 1:
        return -2
    return -5


def calculate_operator_score_v2(lead_data: dict[str, Any]) -> int:
    """Return deterministic operator score based on operational evidence."""
    is_operator = int(lead_data.get("is_operator") or 0) == 1
    combined = _combined_lead_text(lead_data)
    subtype = str(lead_data.get("operator_subtype") or "").strip().lower() or "unknown"
    if subtype not in VALID_OPERATOR_SUBTYPES:
        subtype = "unknown"

    score = 0
    if is_operator:
        score += 4

    if _has_strong_dk_signal(lead_data, combined):
        score += 3

    multi_location_or_units = any(term in combined for term in MULTI_LOCATION_OR_UNIT_TERMS)
    recurring_usage = any(term in combined for term in RECURRING_USAGE_V2_TERMS)
    guest_member_tenant_space = any(term in combined for term in SPACE_USAGE_TERMS)
    direct_ops_language = any(term in combined for term in DIRECT_OPERATIONS_TERMS)

    if multi_location_or_units:
        score += 3
    if recurring_usage:
        score += 2
    if guest_member_tenant_space:
        score += 3
    if direct_ops_language:
        score += 3

    score += _derive_contactability_points(lead_data)

    if subtype == "unknown":
        score -= 3

    if any(term in combined for term in GENERIC_WEBSITE_TERMS):
        score -= 2

    operational_evidence_hits = sum(
        [int(multi_location_or_units), int(recurring_usage), int(guest_member_tenant_space), int(direct_ops_language)]
    )
    if operational_evidence_hits <= 1:
        score -= 4

    if subtype == "unknown" and any(term in combined for term in AMBIGUOUS_FIT_TERMS):
        score -= 2

    if not is_operator:
        # Hard rule: non-operators must never score medium/high.
        return min(max(score, 0), 7)
    return max(score, 0)


def _derive_priority_from_score(score: int) -> str:
    """Return priority label from score using strict score mapping."""
    if score >= 16:
        return "high"
    if score >= 8:
        return "medium"
    return "low"


def apply_operator_phase2(lead_data: dict[str, Any]) -> None:
    """Apply subtype classification, angle mapping, and scoring v2 for validated operators."""
    if int(lead_data.get("is_operator") or 0) != 1:
        lead_data["operator_subtype"] = "unknown"
        lead_data["lead_score"] = min(int(lead_data.get("lead_score") or 0), 7)
        lead_data["outreach_priority"] = _derive_priority_from_score(int(lead_data.get("lead_score") or 0))
        return

    subtype = classify_operator_subtype(lead_data)
    lead_data["operator_subtype"] = subtype

    enrichment = lead_data.get("enrichment")
    if not isinstance(enrichment, dict):
        enrichment = {}
    enrichment["operator_subtype"] = subtype
    enrichment["recommended_angle"] = _derive_subtype_angle(subtype)
    lead_data["enrichment"] = enrichment

    lead_score = calculate_operator_score_v2(lead_data)
    lead_data["lead_score"] = lead_score
    lead_data["outreach_priority"] = _derive_priority_from_score(lead_score)


def _has_strong_dk_signal(lead_data: dict[str, Any], combined_text: str) -> bool:
    """Return whether lead has strong Denmark/Copenhagen evidence."""
    # Respect extractor geo classification when already determined upstream.
    if bool(lead_data.get("is_denmark")) or bool(lead_data.get("is_copenhagen_like")):
        return True

    domain = str(lead_data.get("domain") or "").strip().lower()
    if domain.endswith(".dk"):
        return True

    address = str(lead_data.get("address") or "").strip().lower()
    if any(term in address for term in CPH_ADDRESS_TERMS):
        return True

    # Fallback to explicit Copenhagen evidence in extracted text.
    if any(term in combined_text for term in CPH_ADDRESS_TERMS):
        return True

    phone_raw = str(lead_data.get("phone") or "").strip().replace(" ", "").replace("-", "")
    if not phone_raw:
        return False
    return phone_raw.startswith(DK_PHONE_PREFIXES)


def should_discard_lead(lead_data: dict[str, Any]) -> tuple[bool, str, str | None]:
    """Return whether the lead should be auto-discarded before DB writes."""
    combined = _combined_lead_text(lead_data)
    website = str(lead_data.get("website") or "").strip().lower()

    is_operator, operator_reason = validate_operator(lead_data)
    lead_data["is_operator"] = 1 if is_operator else 0
    if not is_operator:
        reason_to_category = {
            "not_operator_marketplace": AUTO_DISCARD_CATEGORY_MARKETPLACE,
            "not_operator_media": AUTO_DISCARD_CATEGORY_MEDIA,
            "not_operator_fm_provider": AUTO_DISCARD_CATEGORY_FM,
            "not_operator_government": AUTO_DISCARD_CATEGORY_GOV,
            "not_operator_wrong_geo": AUTO_DISCARD_CATEGORY_GEO,
            "not_operator_advisor": AUTO_DISCARD_CATEGORY_ADVISOR,
            "not_operator_software": AUTO_DISCARD_CATEGORY_SOFTWARE,
            "not_operator_directory": AUTO_DISCARD_CATEGORY_DIRECTORY,
            "not_operator_unknown": AUTO_DISCARD_CATEGORY_UNKNOWN,
        }
        return (True, reason_to_category.get(operator_reason, AUTO_DISCARD_CATEGORY_UNKNOWN), operator_reason)

    apply_operator_phase2(lead_data)

    if any(term in combined for term in MARKETPLACE_TERMS):
        return (
            True,
            AUTO_DISCARD_CATEGORY_MARKETPLACE,
            "not_operator_marketplace",
        )
    if any(term in combined for term in MEDIA_TERMS) or any(term in website for term in ["/blog", "/news", "/article"]):
        return (
            True,
            AUTO_DISCARD_CATEGORY_MEDIA,
            "not_operator_media",
        )
    if any(term in combined for term in FACILITY_MANAGEMENT_TERMS):
        return (
            True,
            AUTO_DISCARD_CATEGORY_FM,
            "not_operator_fm_provider",
        )
    domain = str(lead_data.get("domain") or "").strip().lower()
    if domain.endswith(".gov") or ".gov." in domain or any(term in combined for term in GOVERNMENT_TERMS):
        return (
            True,
            AUTO_DISCARD_CATEGORY_GOV,
            "not_operator_government",
        )
    if not _has_strong_dk_signal(lead_data, combined):
        return (
            True,
            AUTO_DISCARD_CATEGORY_GEO,
            "not_operator_wrong_geo",
        )
    return (False, "", None)
