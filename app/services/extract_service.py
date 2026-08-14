"""Extraction and normalization helpers for lead candidates."""

from __future__ import annotations

import base64
import binascii
import json
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlparse, urlunparse

try:
    import requests
except ImportError:  # pragma: no cover - keeps the local script runnable
    requests = None

try:
    from bs4 import BeautifulSoup
except ImportError:  # pragma: no cover - keeps the local script runnable
    BeautifulSoup = None

from app.db.database import is_structured_identity


REQUEST_TIMEOUT = 10
MAX_HTML_BYTES = 1_000_000
UNKNOWN_SOURCE_QUERY = "unknown_query"
EMAIL_PATTERN = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
PHONE_PATTERN = re.compile(r"(?:\+\d{1,3}[\s-]*)?(?:\(?\d{2,4}\)?[\s.-]*){2,5}\d{2,4}")
CVR_PATTERN = re.compile(r"\bcvr(?:-?nr\.?)?\s*[:#]?\s*(\d{8})\b", re.IGNORECASE)
CONTACT_ROLE_PATTERN = re.compile(
    r"\b(?:ceo|founder|co-founder|owner|director|manager|operations manager|facility manager|driftchef|direktør)\b"
    r"\s*[:\-]\s*([A-ZÆØÅ][A-Za-zÆØÅæøå.'-]{1,30}(?:\s+[A-ZÆØÅ][A-Za-zÆØÅæøå.'-]{1,30}){0,2})",
    re.IGNORECASE,
)
POSTAL_CITY_PATTERN = re.compile(
    r"\b(\d{4})\s+([A-Za-zÆØÅæøå][A-Za-zÆØÅæøå'-]{1,30}(?:\s+[A-Za-zÆØÅæøå][A-Za-zÆØÅæøå'-]{1,30}){0,2})\b"
)
LINK_KEYWORDS = ["contact", "about", "kontakt", "om", "company", "reach", "team"]
RESOLUTION_PATH_HINTS = ["/contact", "/kontakt", "/about", "/om", "/team", "/company", "/workspace", "/coworking"]
FALLBACK_PATHS = ["/contact", "/kontakt", "/about", "/om-os", "/team"]
GEO_ROOT_PATH_PATTERNS = ["/copenhagen", "/denmark", "/emea"]
MAX_EXTRACTION_PAGES = 2
TRACKING_QUERY_PARAMS = {
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "msclkid",
    "ref_src",
    "utm_campaign",
    "utm_content",
    "utm_id",
    "utm_medium",
    "utm_source",
    "utm_term",
}
REDIRECT_QUERY_KEYS = ["url", "u", "q", "target", "dest", "destination", "redirect"]
SIGNAL_KEYWORDS = {
    "property management": ["property management", "property manager", "ejendomsadministration"],
    "short-term rental operations": ["short-term rental", "short term rental", "holiday apartment", "airbnb management", "vacation rental"],
    "furnished apartments": ["furnished apartments", "furnished apartment", "fully furnished"],
    "serviced apartments": ["serviced apartments", "serviced apartment", "extended stay"],
    "coliving": ["coliving", "co-living", "shared living"],
    "multi-unit portfolio": ["portfolio", "multiple units", "units", "properties", "buildings", "landlord portfolio"],
    "maintenance/turnover support": ["maintenance", "repairs", "inspection", "inspections", "turnover", "move-out", "tenant support"],
    "facilities/building operations": ["facility management", "facilities", "building operations", "building services"],
    "hospitality/hotel operations": ["hotel", "hospitality", "rooms", "guest services", "venue"],
    "office/coworking operations": ["coworking", "co-working", "office space", "workspace", "serviced office"],
}
OPERATOR_COWORKING_TERMS = ["cowork", "co-work", "workspace", "office space", "serviced office", "kontorfællesskab"]
OPERATOR_SHORT_TERM_TERMS = ["apartment", "stay", "short term", "short-term", "guest", "serviced apartment"]
OPERATOR_ADVISOR_TERMS = ["real estate", "advisory", "advisor", "broker", "brokerage", "leasing"]
OPERATOR_CLEANING_TERMS = ["cleaning", "cleaner", "janitorial", "rengøring", "rengoering"]
OPERATOR_PROPERTY_TERMS = ["property", "ejendoms", "administration", "property manager", "property management"]
STRONG_SIGNAL_TERMS = list(SIGNAL_KEYWORDS.keys())
OPERATOR_PRIORITY_TERMS = [
    "ejendomsservice",
    "ejendomsadministration",
    "boligforening",
    "andelsboligforening",
    "property management",
    "property manager",
    "building operations",
    "facility management",
    "hotel",
    "hospitality",
    "coworking",
    "restaurant group",
    "venue operations",
]
SCALE_SIGNAL_TERMS = [
    "portfolio",
    "multiple properties",
    "multiple locations",
    "multiple units",
    "buildings",
    "facilities",
    "locations",
]
DENMARK_SIGNALS = ["denmark", "danmark", "copenhagen", "københavn", "greater copenhagen"]
COPENHAGEN_SIGNALS = ["copenhagen", "københavn", "greater copenhagen"]
NON_DK_LOCATION_SIGNALS = ["london", "uk", "manchester", "usa", "australia"]
SEO_CONTENT_SIGNALS = [
    "blog",
    "article",
    "guide",
    "how to",
    "tips",
    "checklist",
    "best ",
    "top 10",
    "top ten",
    "2025",
    "2026",
]
BAD_SOURCE_DOMAINS = {
    "reddit.com": "blocked-domain",
    "bing.com": "redirect-page",
    "google.com": "redirect-page",
    "wikipedia.org": "encyclopedia",
}
LOW_SIGNAL_DOMAINS = {
    "agoda.com": "marketplace-domain",
    "airbnb.com": "marketplace-domain",
    "boligportal.dk": "marketplace-domain",
    "boligsurf.dk": "marketplace-domain",
    "booking.com": "marketplace-domain",
    "dba.dk": "marketplace-domain",
    "edc.dk": "aggregator-domain",
    "estate.dk": "aggregator-domain",
    "expedia.com": "marketplace-domain",
    "lejebolig.dk": "marketplace-domain",
    "home.dk": "aggregator-domain",
    "danbolig.dk": "aggregator-domain",
    "vrbo.com": "marketplace-domain",
    "yelp.com": "aggregator-domain",
    "tripadvisor.com": "aggregator-domain",
    "boliga.dk": "aggregator-domain",
    "boligsiden.dk": "aggregator-domain",
    "findroommate.dk": "marketplace-domain",
    "yellowpages.com": "aggregator-domain",
    "trustpilot.com": "review-aggregator",
}
HARD_BLOCKED_DOMAINS = {
    "reddit.com": "blocked-domain",
    "booking.com": "blocked-domain",
    "wikipedia.org": "blocked-domain",
    "boligportal.dk": "blocked-domain",
    "boligsurf.dk": "blocked-domain",
    "lejebolig.dk": "blocked-domain",
}
SOCIAL_DOMAINS = {"facebook.com", "instagram.com", "youtube.com"}
TECHNICAL_SERVICE_DOMAINS = {
    "sentry.io",
    "wixpress.com",
    "godaddy.com",
    "wordpress.com",
    "squarespace.com",
}
TECHNICAL_SERVICE_HOST_MARKERS = (
    "support.",
    "help.",
    "status.",
    "docs.",
    "developers.",
    "developer.",
)
PLACEHOLDER_EMAIL_DOMAINS = {"example.com", "example.org", "example.net", "example.test", "test.com", "invalid"}
PLACEHOLDER_EMAIL_LOCAL_PARTS = {"name", "your", "email", "test", "example", "placeholder", "sample"}
DIRECTORY_TERMS = [
    "directory",
    "listing",
    "listings",
    "top ",
    "best ",
    "guide",
    "compare",
    "agencies in copenhagen",
    "rental agencies in",
]
AGGREGATOR_TERMS = [
    "find ",
    "near me",
    "compare",
    "book now",
    "top rated",
    "best ",
    "reviews",
    "rating",
]
LOCATION_PAGE_TERMS = [
    " in copenhagen",
    " copenhagen area",
    " in denmark",
    " near copenhagen",
]
MARKETPLACE_PATH_TERMS = [
    "listing",
    "listings",
    "property",
    "properties",
    "apartment",
    "apartments",
    "rental",
    "rentals",
    "for-rent",
    "marketplace",
    "booking",
    "search",
    "offers",
]
DEEP_CONTENT_PATH_TERMS = [
    "blog",
    "news",
    "article",
    "articles",
    "guide",
    "guides",
    "resources",
    "insights",
    "portfolio",
    "projects",
    "category",
    "tag",
]
HARD_SUPPRESSION_PATH_TERMS = [
    "blog",
    "news",
    "tag",
    "category",
    "comments",
    "search",
    "results",
    "article",
]
NON_OPERATOR_SUBPAGE_TERMS = [
    "office",
    "offices",
    "portfolio",
    "property-portfolio",
    "residential-properties",
    "viden-kartotek",
    "knowledge",
    "legal",
    "moms",
    "tax",
    "policy",
]
PUBLIC_INFO_TERMS = [
    "city of",
    "municipality",
    "official information",
    "public information",
    "wikipedia",
]
JUNK_EMAIL_FRAGMENTS = ["example.com", "wix.com", "godaddy.com", "sentry.io"]
JUNK_EMAIL_VALUES = {"your@email.com", "name@example.com", "email@example.com"}
GENERIC_EMAIL_DOMAINS = {"gmail.com", "outlook.com", "hotmail.com", "yahoo.com", "icloud.com"}
HIGH_IMPACT_NOISE_REASONS = {
    "blocked-domain",
    "hard-suppressed-path",
    "hard-suppressed-query-page",
    "marketplace-listing",
    "marketplace-domain",
    "aggregator-listing",
    "aggregator-domain",
    "review-aggregator",
    "directory-listing",
    "deep-content-page",
    "non-operator-page",
    "public-information",
    "social-profile",
    "encyclopedia",
    "redirect-page",
}


def extract_lead_from_url(
    url: str,
    source_query: str | None = None,
    category: str | None = None,
    city: str = "Copenhagen",
) -> dict[str, Any]:
    """Extract one lead from a plain website URL for refresh/rehydration use cases."""
    return extract_lead(
        result={
            "source": "manual_refresh",
            "source_query": source_query,
            "category": category or "unknown",
            "city": city,
        },
        url=url,
        category=category,
        city=city,
    )


def extract_lead(
    result: dict[str, str] | str | None = None,
    url: str | None = None,
    category: str | None = None,
    city: str = "Copenhagen",
) -> dict[str, Any]:
    """Normalize one search result into a lead record and enrich it from the website."""
    normalized_result: dict[str, str] | None = None
    normalized_url = url

    if isinstance(result, str):
        if normalized_url is not None:
            raise ValueError("extract_lead received both a string result URL and explicit url")
        normalized_url = result
    elif isinstance(result, dict):
        normalized_result = result
    elif result is not None:
        raise TypeError("extract_lead expects result to be a dict, URL string, or None")

    if normalized_result is None and normalized_url is None:
        raise ValueError("extract_lead requires either a result or a url")

    website_candidate = normalized_url or normalized_result.get("url")
    if not website_candidate:
        raise ValueError("extract_lead requires a website URL from either `url` or result['url']")
    if normalized_result is not None and _is_structured_no_website_result(normalized_result, website_candidate):
        return _extract_structured_no_website_lead(normalized_result, category=category, city=city)

    website_quality = _evaluate_website_evidence_candidate(website_candidate)
    website_seed = website_quality["normalized_website"] or _normalize_url(website_candidate)
    geo_normalization_note: str | None = None
    extraction_seed = website_seed
    if _should_normalize_to_root_domain(website_seed):
        extraction_seed = get_root_domain(website_seed)
        if extraction_seed and extraction_seed != website_seed:
            geo_normalization_note = f"Geo URL normalized to root domain: {website_seed} -> {extraction_seed}"

    website, seed_html, resolution_note = _resolve_website(extraction_seed)
    resolved_quality = _evaluate_website_evidence_candidate(website, source_website=website_seed)
    if resolved_quality["status"] != "accepted":
        website = website_seed
        seed_html = None
        resolution_note = _merge_notes(
            resolution_note,
            f"Website candidate rejected: {resolved_quality['reason']}",
        )
    page_data = _extract_website_data(website, initial_html=seed_html)
    domain = page_data["domain"] or _extract_domain(website)
    source_query = _normalize_source_query(
        (normalized_result.get("source_query") if normalized_result else None)
        or (normalized_result.get("query") if normalized_result else None)
    )
    category_value = category or (normalized_result.get("category") if normalized_result else None) or "unknown"
    city_value = (normalized_result.get("city") if normalized_result else None) or city
    source_value = (normalized_result.get("source") if normalized_result else None) or "manual"

    company_name, name_note = _extract_company_name(normalized_result, domain, page_data)
    page_text = str(page_data.get("text") or "")
    combined_text = _combine_text(
        normalized_result.get("title") if normalized_result else None,
        normalized_result.get("snippet") if normalized_result else None,
        page_data.get("og_site_name"),
        page_data.get("og_title"),
        page_data.get("page_title"),
        page_data.get("first_heading"),
        page_text,
        website,
        domain,
    )
    is_denmark = _detect_is_denmark(combined_text, domain)
    is_copenhagen_like = _detect_is_copenhagen_like(combined_text)
    hard_suppression_reasons = _detect_hard_suppression_reasons(
        domain=domain,
        website=website,
    )
    bad_source_reasons = _detect_bad_source_patterns(
        domain=domain,
        website=website,
        title=normalized_result.get("title") if normalized_result else None,
        snippet=normalized_result.get("snippet") if normalized_result else None,
        page_title=page_data.get("page_title"),
    )
    all_source_reasons = sorted(set(hard_suppression_reasons + bad_source_reasons))
    raw_contact_email = page_data.get("contact_email") or (normalized_result.get("contact_email") if normalized_result else None)
    email_evaluation = evaluate_contact_email_candidate(
        raw_contact_email,
        page_website=website,
        company_website=website,
    )
    contact_email = email_evaluation["normalized_email"] if email_evaluation["status"] == "accepted" else None
    likely_noise, noise_reasons = _detect_likely_noise(
        domain=domain,
        title=normalized_result.get("title") if normalized_result else None,
        snippet=normalized_result.get("snippet") if normalized_result else None,
        page_title=page_data.get("page_title"),
        page_text=page_text,
        contact_email=contact_email,
        website=website,
        bad_source_reasons=all_source_reasons,
        hard_suppression_reasons=hard_suppression_reasons,
    )

    notes = _merge_notes(
        f"Source query: {source_query}",
        geo_normalization_note,
        resolution_note,
        _build_hard_suppression_note(hard_suppression_reasons),
        _build_operational_summary_note(page_data.get("signals"), page_data.get("contact_form_detected")),
        _build_company_context_note(page_data.get("company_summary")),
        _build_cvr_note(page_data.get("cvr")),
        _build_key_contacts_note(page_data.get("key_contacts")),
        _build_contactability_note(
            contact_email=contact_email,
            phone=page_data.get("phone"),
            contact_page=page_data.get("contact_page")
            or (normalized_result.get("contact_page") if normalized_result else None),
            linkedin_url=page_data.get("linkedin_url"),
            address=page_data.get("address"),
            maps_url=page_data.get("maps_url"),
        ),
        page_data.get("notes"),
        None if email_evaluation["status"] == "accepted" else f"Recovered email rejected: {email_evaluation['reason']}",
        _build_geo_notes(is_denmark, is_copenhagen_like),
        _build_noise_notes(noise_reasons),
        name_note,
    )
    contact_page = page_data["contact_page"] or (normalized_result.get("contact_page") if normalized_result else None)
    linkedin_url = page_data.get("linkedin_url")
    phone = page_data.get("phone")
    address = page_data.get("address")
    postal_code = page_data.get("postal_code")
    maps_url = page_data.get("maps_url")
    lead_score = _calculate_lead_score(
        domain=domain,
        source_query=source_query,
        is_denmark=is_denmark,
        is_copenhagen_like=is_copenhagen_like,
        likely_noise=likely_noise,
        bad_source_reasons=all_source_reasons,
        hard_suppression_reasons=hard_suppression_reasons,
        contact_email=contact_email,
        phone=phone,
        contact_page=contact_page,
        linkedin_url=linkedin_url,
        address=address,
        maps_url=maps_url,
        notes=notes,
        combined_text=combined_text,
    )
    enrichment = _build_lead_enrichment(
        company_name=company_name,
        category=category_value,
        combined_text=combined_text,
        company_summary=page_data.get("company_summary"),
        signal_labels=page_data.get("signals"),
        contact_email=contact_email,
        phone=phone,
        contact_page=contact_page,
        linkedin_url=linkedin_url,
        maps_url=maps_url,
    )
    operator_type = str(enrichment.get("operator_type") or "")
    fit_label = str(enrichment.get("fit_label") or "")
    if operator_type == "cleaning_service" or (operator_type == "unknown" and fit_label == "none"):
        likely_noise = True
        lead_score = max(0, lead_score - 8)
        notes = _merge_notes(notes, "Noise flags: non-target-operator")

    return {
        "company_name": company_name,
        "website": website,
        "domain": domain,
        "linkedin_url": linkedin_url,
        "contact_email": contact_email,
        "phone": phone,
        "address": address,
        "postal_code": postal_code,
        "maps_url": maps_url,
        "contact_page": contact_page,
        "source": source_value,
        "source_query": source_query,
        "category": category_value,
        "city": city_value,
        "score": None,
        "lead_score": lead_score,
        "outreach_priority": _derive_outreach_priority(lead_score),
        "notes": notes,
        "outreach_draft": None,
        "status": "new",
        "is_denmark": int(is_denmark),
        "is_copenhagen_like": int(is_copenhagen_like),
        "likely_noise": int(likely_noise),
        "enrichment": enrichment,
    }


def _is_structured_no_website_result(result: dict[str, Any], website_candidate: str) -> bool:
    source_metadata = result.get("source_metadata") if isinstance(result.get("source_metadata"), dict) else {}
    has_commercial_website = bool(source_metadata.get("has_commercial_website"))
    return is_structured_identity(website_candidate) and not has_commercial_website


def _extract_structured_no_website_lead(
    result: dict[str, Any],
    *,
    category: str | None,
    city: str,
) -> dict[str, Any]:
    """Return a deterministic lead without fetching a commercial website."""
    source_metadata = result.get("source_metadata") if isinstance(result.get("source_metadata"), dict) else {}
    website = str(result.get("url") or result.get("candidate_url") or "").strip().lower()
    company_name = (
        str(result.get("candidate_name") or result.get("title") or "").strip()
        or str(source_metadata.get("osm_ref") or "Structured business").strip()
    )
    source_query = _normalize_source_query(result.get("source_query") or result.get("query"))
    category_value = category or result.get("category") or "unknown"
    city_value = str(result.get("city") or city).strip() or city
    source_value = str(result.get("source") or "manual").strip() or "manual"
    phone = _normalize_optional_text(result.get("phone") or source_metadata.get("phone"))
    address = _normalize_optional_text(result.get("address") or source_metadata.get("address"))
    postal_code = _normalize_optional_text(result.get("postal_code") or source_metadata.get("postal_code"))
    maps_url = _normalize_optional_text(result.get("maps_url") or source_metadata.get("maps_url"))
    snippet = _normalize_optional_text(result.get("snippet") or result.get("description"))
    tag_summary = source_metadata.get("tag_summary") if isinstance(source_metadata.get("tag_summary"), dict) else {}
    tag_summary_text = ", ".join(f"{key}={value}" for key, value in sorted(tag_summary.items()) if value)
    combined_text = _combine_text(
        company_name,
        snippet,
        address,
        postal_code,
        city_value,
        category_value,
        source_query,
        tag_summary_text,
        source_metadata.get("category_family"),
    )
    is_denmark = _detect_is_denmark(combined_text, "")
    is_copenhagen_like = _detect_is_copenhagen_like(combined_text)
    notes = _merge_notes(
        f"Source query: {source_query}",
        "Structured discovery without commercial website",
        f"Structured identity: {website}",
        _build_contactability_note(
            contact_email=None,
            phone=phone,
            contact_page=None,
            linkedin_url=None,
            address=address,
            maps_url=maps_url,
        ),
        _build_geo_notes(is_denmark, is_copenhagen_like),
    )
    enrichment = _build_lead_enrichment(
        company_name=company_name,
        category=category_value,
        combined_text=combined_text,
        company_summary=snippet,
        signal_labels=[str(source_metadata.get("category_family") or "").strip()] if source_metadata.get("category_family") else [],
        contact_email=None,
        phone=phone,
        contact_page=None,
        linkedin_url=None,
        maps_url=maps_url,
    )
    lead_score = _calculate_lead_score(
        domain="",
        source_query=source_query,
        is_denmark=is_denmark,
        is_copenhagen_like=is_copenhagen_like,
        likely_noise=False,
        bad_source_reasons=[],
        hard_suppression_reasons=[],
        contact_email=None,
        phone=phone,
        contact_page=None,
        linkedin_url=None,
        address=address,
        maps_url=maps_url,
        notes=notes,
        combined_text=combined_text,
    )
    return {
        "company_name": company_name,
        "website": website,
        "domain": "",
        "linkedin_url": None,
        "contact_email": None,
        "phone": phone,
        "address": address,
        "postal_code": postal_code,
        "maps_url": maps_url,
        "contact_page": None,
        "source": source_value,
        "source_query": source_query,
        "category": category_value,
        "city": city_value,
        "score": None,
        "lead_score": lead_score,
        "outreach_priority": _derive_outreach_priority(lead_score),
        "notes": notes,
        "outreach_draft": None,
        "status": "new",
        "is_denmark": int(is_denmark),
        "is_copenhagen_like": int(is_copenhagen_like),
        "likely_noise": 0,
        "enrichment": enrichment,
    }


def _build_lead_enrichment(
    company_name: str,
    category: str,
    combined_text: str,
    company_summary: object,
    signal_labels: object,
    contact_email: str | None,
    phone: str | None,
    contact_page: str | None,
    linkedin_url: str | None,
    maps_url: str | None,
) -> dict[str, Any]:
    """Return a compact deterministic enrichment payload for one extracted lead."""
    lowered = combined_text.lower()
    signal_set = {label.lower() for label in _as_signal_list(signal_labels)}
    operator_type = _derive_operator_type(company_name, category, lowered)
    fit_label = _derive_fit_label(operator_type, lowered, signal_set)

    portfolio_signal = int(any(term in lowered for term in ["portfolio", "multiple units", "multiple properties"]))
    multi_location_signal = int(any(term in lowered for term in ["multiple locations", "locations", "venues", "sites"]))
    maintenance_signal = int(any(term in lowered for term in ["maintenance", "repairs", "building services"]))
    turnover_signal = int(any(term in lowered for term in ["turnover", "move-out", "handover"]))
    inspection_signal = int(any(term in lowered for term in ["inspection", "inspections"]))
    tenant_support_signal = int(any(term in lowered for term in ["tenant support", "tenant services", "resident support"]))
    facilities_signal = int(any(term in lowered for term in ["facility management", "facilities", "workspace facilities"]))
    furnished_units_signal = int(any(term in lowered for term in ["furnished apartment", "furnished apartments", "serviced apartment"]))
    short_term_signal = int(any(term in lowered for term in ["short-term rental", "short term rental", "holiday apartment", "guest stays"]))
    hospitality_signal = int(any(term in lowered for term in ["hotel", "hospitality", "guest services", "restaurant", "cafe", "bar"]))

    offered_services = _derive_offered_services_text(lowered, signal_set)
    contactability_status = _derive_contactability_status(
        contact_email=contact_email,
        phone=phone,
        contact_page=contact_page,
        linkedin_url=linkedin_url,
        maps_url=maps_url,
    )
    recommended_angle = _derive_recommended_angle(
        operator_type=operator_type,
        turnover_signal=turnover_signal,
        inspection_signal=inspection_signal,
        hospitality_signal=hospitality_signal,
        facilities_signal=facilities_signal,
    )
    fit_reason = _derive_fit_reason(operator_type, fit_label)
    business_summary = _derive_business_summary(
        operator_type=operator_type,
        portfolio_signal=portfolio_signal,
        multi_location_signal=multi_location_signal,
        contactability_status=contactability_status,
        company_summary=_normalize_optional_text(company_summary),
    )

    if portfolio_signal and multi_location_signal:
        portfolio_estimate_text = "Portfolio and multi-location language detected"
    elif portfolio_signal:
        portfolio_estimate_text = "Portfolio language detected"
    elif multi_location_signal:
        portfolio_estimate_text = "Multi-location language detected"
    else:
        portfolio_estimate_text = None

    return {
        "operator_type": operator_type,
        "business_summary": business_summary,
        "portfolio_signal": portfolio_signal,
        "portfolio_estimate_text": portfolio_estimate_text,
        "multi_location_signal": multi_location_signal,
        "maintenance_signal": maintenance_signal,
        "turnover_signal": turnover_signal,
        "inspection_signal": inspection_signal,
        "tenant_support_signal": tenant_support_signal,
        "facilities_signal": facilities_signal,
        "furnished_units_signal": furnished_units_signal,
        "short_term_signal": short_term_signal,
        "hospitality_signal": hospitality_signal,
        "offered_services_text": offered_services,
        "contactability_status": contactability_status,
        "fit_reason": fit_reason,
        "recommended_angle": recommended_angle,
        "fit_label": fit_label,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def _derive_operator_type(company_name: str, category: str, lowered_text: str) -> str:
    """Return one operator type label from deterministic rules."""
    lowered_category = str(category or "").lower()
    candidate_text = f"{str(company_name or '').lower()} {lowered_text} {lowered_category}"

    if any(term in candidate_text for term in OPERATOR_COWORKING_TERMS):
        return "coworking"
    if any(term in candidate_text for term in OPERATOR_SHORT_TERM_TERMS):
        return "short_term_operator"
    if any(term in candidate_text for term in OPERATOR_ADVISOR_TERMS):
        return "advisor"
    if any(term in candidate_text for term in OPERATOR_PROPERTY_TERMS):
        return "property_manager"
    if any(term in candidate_text for term in OPERATOR_CLEANING_TERMS) or (
        "maintenance" in candidate_text
        and ("service" in candidate_text or "services" in candidate_text)
    ):
        return "cleaning_service"
    return "unknown"


def _derive_fit_label(operator_type: str, lowered_text: str, signal_set: set[str]) -> str:
    """Return simple fit level aligned with operator type and text coverage."""
    mapping = {
        "property_manager": "high",
        "short_term_operator": "high",
        "coworking": "medium",
        "advisor": "medium",
        "cleaning_service": "none",
    }
    if operator_type in mapping:
        return mapping[operator_type]
    low_content = len(lowered_text.split()) < 80 and len(signal_set) == 0
    return "none" if low_content else "weak"


def _derive_offered_services_text(lowered_text: str, signal_set: set[str]) -> str | None:
    """Return compact offered services text from deterministic signal terms."""
    candidates: list[str] = []
    mapping = [
        ("property management", ["property management", "property manager", "ejendomsadministration"]),
        ("inspections", ["inspection", "inspections"]),
        ("tenant support", ["tenant support", "tenant services"]),
        ("building operations", ["building operations", "ejendomsservice", "facility management"]),
        ("facilities", ["facilities", "workspace facilities"]),
        ("coworking", ["coworking", "serviced office", "workspace"]),
        ("hospitality", ["hotel", "hospitality", "guest services"]),
        ("restaurant venues", ["restaurant", "cafe", "bar", "venue"]),
        ("serviced apartments", ["serviced apartment", "serviced apartments"]),
        ("furnished stays", ["furnished apartment", "furnished apartments"]),
        ("short-term rental operations", ["short-term rental", "short term rental", "holiday apartment"]),
    ]
    for label, terms in mapping:
        if any(term in lowered_text for term in terms):
            candidates.append(label)

    if "maintenance/turnover support" in signal_set and "maintenance support" not in candidates:
        candidates.append("maintenance support")
    if "office/coworking operations" in signal_set and "coworking" not in candidates:
        candidates.append("coworking")
    if "hospitality/hotel operations" in signal_set and "hospitality" not in candidates:
        candidates.append("hospitality")

    deduped = list(dict.fromkeys(candidates))
    return ", ".join(deduped[:4]) if deduped else None


def _derive_contactability_status(
    contact_email: str | None,
    phone: str | None,
    contact_page: str | None,
    linkedin_url: str | None,
    maps_url: str | None,
) -> str:
    """Return strong/medium/weak contactability label."""
    if bool(contact_email or phone):
        return "strong"
    if has_contact_surface({"contact_page": contact_page, "linkedin": linkedin_url}):
        return "medium"
    return "weak"


def _derive_recommended_angle(
    operator_type: str,
    turnover_signal: int,
    inspection_signal: int,
    hospitality_signal: int,
    facilities_signal: int,
) -> str:
    """Return a compact recommended outreach angle label."""
    if operator_type == "property_manager":
        if turnover_signal or inspection_signal:
            return "inspection_turnover_support"
        return "property_operations_support"
    if operator_type == "coworking" or facilities_signal:
        return "coworking_facilities_support"
    if operator_type == "short_term_operator":
        return "inspection_turnover_support"
    if operator_type == "advisor":
        return "advisor_referral_outreach"
    if operator_type == "cleaning_service":
        return "non_target_skip"
    if hospitality_signal:
        return "general_operator_outreach"
    if operator_type == "unknown":
        return "unknown"
    return "general_operator_outreach"


def _derive_fit_reason(operator_type: str, fit_label: str) -> str:
    """Return one short Example Services-fit rationale aligned with operator_type and fit."""
    if operator_type == "property_manager":
        return "high fit: direct property operations with recurring maintenance needs"
    if operator_type == "short_term_operator":
        return "high fit: turnover-driven operations with recurring fast-response needs"
    if operator_type == "coworking":
        return "medium fit: shared workspace operations with ongoing facilities needs"
    if operator_type == "advisor":
        return "medium fit: intermediary profile with potential referral/handover opportunities"
    if operator_type == "cleaning_service":
        return "none fit: service peer profile, not a target operator"
    if fit_label == "none":
        return "none fit: unknown operator with limited useful context"
    return "weak fit: unknown operator requires manual review"


def _derive_business_summary(
    operator_type: str,
    portfolio_signal: int,
    multi_location_signal: int,
    contactability_status: str,
    company_summary: str | None,
) -> str:
    """Return one short operator summary sentence."""
    if company_summary:
        return company_summary
    label_map = {
        "property_manager": "Property manager",
        "building_operator": "Building operator",
        "housing_association": "Housing association",
        "hotel": "Hotel operator",
        "coworking": "Coworking operator",
        "restaurant": "Restaurant/venue operator",
        "short_term_operator": "Short-term rental operator",
        "relocation": "Relocation operator",
        "unknown": "Operator type unclear",
    }
    components: list[str] = []
    if portfolio_signal:
        components.append("portfolio language")
    if multi_location_signal:
        components.append("multi-location signals")
    components.append(f"{contactability_status} contactability")
    return f"{label_map.get(operator_type, 'Operator')} with {', '.join(components)}"


def _extract_company_name(
    result: dict[str, str] | None,
    domain: str,
    page_data: dict[str, object],
) -> tuple[str, str | None]:
    """Return a cleaner company name and an optional note about the original title."""
    original_title = (result.get("title") if result else None) or page_data.get("page_title")
    fallback_name = _domain_to_company_name(domain)

    candidates = [
        page_data.get("og_site_name"),
        page_data.get("json_ld_name"),
        _first_title_segment(page_data.get("og_title")),
        page_data.get("first_heading"),
        _first_title_segment(page_data.get("page_title")),
        _first_title_segment(result.get("title") if result else None),
    ]

    for candidate in candidates:
        cleaned = _clean_company_name(candidate)
        if cleaned and not _looks_like_seo_title(cleaned):
            return cleaned, _original_title_note(original_title, cleaned)

    cleaned_original = _clean_company_name(_first_title_segment(original_title))
    if cleaned_original and not _looks_like_seo_title(cleaned_original):
        return cleaned_original, None

    return fallback_name, _original_title_note(original_title, fallback_name)


def _extract_website_data(website: str, initial_html: str | None = None) -> dict[str, object]:
    """Fetch a website, parse basic contact data, and detect business signals."""
    html = initial_html if initial_html is not None else _fetch_html(website)
    if not html:
        return {
            "contact_email": None,
            "phone": None,
            "address": None,
            "postal_code": None,
            "maps_url": None,
            "contact_page": None,
            "linkedin_url": _website_linkedin_url(website),
            "notes": None,
            "og_site_name": None,
            "json_ld_name": None,
            "og_title": None,
            "page_title": None,
            "first_heading": None,
            "text": None,
            "signals": [],
            "contact_form_detected": False,
            "cvr": None,
            "key_contacts": None,
            "company_summary": None,
            "domain": _extract_domain(website),
        }

    page_data = _parse_page(html, website)
    contact_page = page_data["contact_page"]
    contact_email = page_data["contact_email"]
    phone = page_data["phone"]
    address = page_data["address"]
    postal_code = page_data["postal_code"]
    maps_url = page_data["maps_url"]
    linkedin_url = page_data["linkedin_url"] or _website_linkedin_url(website)
    candidate_pages = _build_extraction_candidate_pages(
        website=website,
        primary_contact_page=contact_page,
        keyword_links=page_data.get("keyword_links"),
    )
    visited = {website}
    for candidate_page in candidate_pages[:MAX_EXTRACTION_PAGES]:
        if candidate_page in visited:
            continue
        visited.add(candidate_page)
        contact_html = _fetch_html(candidate_page)
        if not contact_html:
            continue
        contact_data = _parse_page(contact_html, candidate_page)
        contact_email = contact_data["contact_email"] or contact_email
        phone = contact_data["phone"] or phone
        address = contact_data["address"] or address
        postal_code = contact_data["postal_code"] or postal_code
        maps_url = contact_data["maps_url"] or maps_url
        if not contact_page:
            contact_page = (
                contact_data["contact_page"]
                or (candidate_page if _is_contact_like_page(candidate_page) else None)
            )
        linkedin_url = linkedin_url or contact_data["linkedin_url"]
        page_data["notes"] = _merge_notes(page_data["notes"], contact_data["notes"])
        page_data["signals"] = _merge_signal_labels(page_data.get("signals"), contact_data.get("signals"))
        page_data["contact_form_detected"] = bool(
            page_data.get("contact_form_detected") or contact_data.get("contact_form_detected")
        )
        page_data["text"] = _combine_text(page_data.get("text"), contact_data.get("text"))

    if not contact_email and not phone and contact_page:
        print(f"[contact_page_fetch] {contact_page}")
        contact_page_html = _fetch_html(contact_page)
        if contact_page_html:
            contact_page_text = _html_to_text(contact_page_html)
            page_email = _find_email(f"{contact_page_html} {contact_page_text}")
            page_phone = _find_phone(contact_page_html, contact_page_text, contact_page)
            if page_email and not contact_email:
                contact_email = page_email
                print("[extract] email found via contact_page")
            if page_phone and not phone:
                phone = page_phone
                print("[extract] phone found via contact_page")

    company_text = str(page_data.get("text") or "")
    cvr = _extract_cvr(company_text)
    key_contacts = _extract_key_contacts(company_text)
    company_summary = _build_company_summary(company_text, page_data.get("signals"))
    return {
        "contact_email": contact_email,
        "phone": phone,
        "address": address,
        "postal_code": postal_code,
        "maps_url": maps_url,
        "contact_page": contact_page,
        "linkedin_url": linkedin_url,
        "notes": page_data["notes"],
        "og_site_name": page_data["og_site_name"],
        "json_ld_name": page_data.get("json_ld_name"),
        "og_title": page_data["og_title"],
        "page_title": page_data["page_title"],
        "first_heading": page_data["first_heading"],
        "text": page_data["text"],
        "signals": page_data.get("signals") or [],
        "contact_form_detected": bool(page_data.get("contact_form_detected")),
        "cvr": cvr,
        "key_contacts": key_contacts,
        "company_summary": company_summary,
        "domain": page_data["domain"],
    }


def _fetch_html(url: str) -> str | None:
    """Return HTML for one page or None when the request fails."""
    if requests is None:
        return None

    print(f"[fetch] {url}")
    try:
        response = requests.get(
            url,
            headers={"User-Agent": "LeadQualificationEngine/0.1"},
            timeout=REQUEST_TIMEOUT,
            stream=True,
        )
        response.raise_for_status()

        # Validate headers before reading body
        content_type = response.headers.get("Content-Type", "").lower()
        if "text/html" not in content_type:
            return None

        # Limit response size
        content = b""
        for chunk in response.iter_content(chunk_size=8192):
            content += chunk
            if len(content) > MAX_HTML_BYTES:
                return None

        # Safe decoding
        return content.decode("utf-8", errors="ignore")
    except (
        requests.exceptions.Timeout,
        requests.exceptions.ReadTimeout,
        requests.exceptions.ConnectTimeout,
        requests.exceptions.RequestException,
        requests.exceptions.ChunkedEncodingError,
        requests.exceptions.ContentDecodingError,
    ):
        print(f"[fetch_fail] {url}")
        return None


def _parse_page(html: str, base_url: str) -> dict[str, object]:
    """Extract contact data and simple page signals from one HTML page."""
    text = _html_to_text(html)
    contact_email = _find_email(f"{html} {text}")
    phone = _find_phone(html, text, base_url)
    address, postal_code = _find_address_and_postal(html, text)
    maps_url = _find_maps_url(html, base_url)
    contact_page = _find_contact_page(html, base_url)
    linkedin_url = _find_linkedin_url(html, base_url)
    if contact_email:
        print("[extract] email found")
    if phone:
        print("[extract] phone found")
    if contact_page:
        print("[extract] contact_page found")
    signals = _detect_signal_labels(text)
    has_contact_form = _has_contact_form(html)
    notes = _merge_notes(
        _build_signal_notes(signals),
        "Contact form detected" if has_contact_form else None,
    )
    return {
        "contact_email": contact_email,
        "phone": phone,
        "address": address,
        "postal_code": postal_code,
        "maps_url": maps_url,
        "contact_page": contact_page,
        "linkedin_url": linkedin_url,
        "notes": notes,
        "og_site_name": _extract_meta_content(html, "property", "og:site_name"),
        "json_ld_name": _extract_json_ld_company_name(html),
        "og_title": _extract_meta_content(html, "property", "og:title"),
        "page_title": _extract_page_title(html),
        "first_heading": _extract_first_heading(html),
        "text": text,
        "signals": signals,
        "contact_form_detected": has_contact_form,
        "keyword_links": _find_keyword_internal_links(html, base_url),
        "domain": _extract_domain(base_url),
    }


def _resolve_website(seed_website: str) -> tuple[str, str | None, str | None]:
    """Return a better canonical website candidate when the seed looks weak."""
    seed_html = _fetch_html(seed_website)
    if not seed_html:
        return seed_website, None, None

    canonical_candidate = _extract_canonical_candidate(seed_html, seed_website)
    seed_domain = _extract_domain(seed_website)
    seed_base_domain = _base_domain(seed_domain)
    weak_seed = (
        seed_base_domain in LOW_SIGNAL_DOMAINS
        or seed_base_domain in HARD_BLOCKED_DOMAINS
        or seed_base_domain in BAD_SOURCE_DOMAINS
        or seed_base_domain in SOCIAL_DOMAINS
        or _looks_like_marketplace_listing_page(seed_website)
        or _looks_like_deep_content_page(seed_website)
        or _looks_like_non_operator_subpage(seed_website)
    )

    if canonical_candidate and canonical_candidate != seed_website:
        canonical_base_domain = _base_domain(_extract_domain(canonical_candidate))
        website_quality = _evaluate_website_evidence_candidate(canonical_candidate, source_website=seed_website)
        if (
            website_quality["status"] == "accepted"
            and canonical_base_domain not in LOW_SIGNAL_DOMAINS
            and canonical_base_domain not in HARD_BLOCKED_DOMAINS
        ):
            if weak_seed or canonical_base_domain == seed_base_domain:
                return canonical_candidate, None, f"Website resolved: {seed_website} -> {canonical_candidate}"

    if weak_seed:
        for candidate in _extract_external_operator_candidates(seed_html, seed_website):
            candidate_base_domain = _base_domain(_extract_domain(candidate))
            website_quality = _evaluate_website_evidence_candidate(candidate, source_website=seed_website)
            if website_quality["status"] != "accepted":
                continue
            return candidate, None, f"Website resolved: {seed_website} -> {candidate}"

    parsed_seed = urlparse(seed_website)
    if parsed_seed.path not in {"", "/"} and _is_shallow_non_contact_page(seed_html):
        root_candidate = _normalize_url(f"https://{seed_domain}")
        if root_candidate != seed_website:
            root_html = _fetch_html(root_candidate)
            if root_html:
                return root_candidate, root_html, f"Website resolved: {seed_website} -> {root_candidate}"

    return seed_website, seed_html, None


def _extract_canonical_candidate(html: str, base_url: str) -> str | None:
    """Return canonical URL from HTML metadata when available."""
    if BeautifulSoup is None:
        canonical_match = re.search(r'<link[^>]+rel=["\']canonical["\'][^>]+href=["\'](.*?)["\']', html, re.IGNORECASE)
        if canonical_match:
            return _normalize_url(urljoin(base_url, canonical_match.group(1).strip()))
        og_match = re.search(
            r'<meta[^>]+property=["\']og:url["\'][^>]+content=["\'](.*?)["\']',
            html,
            re.IGNORECASE,
        )
        if og_match:
            return _normalize_url(urljoin(base_url, og_match.group(1).strip()))
        return None

    soup = BeautifulSoup(html, "html.parser")
    canonical_tag = soup.find("link", attrs={"rel": lambda value: value and "canonical" in str(value).lower()})
    if canonical_tag and canonical_tag.get("href"):
        return _normalize_url(urljoin(base_url, str(canonical_tag.get("href")).strip()))
    og_tag = soup.find("meta", attrs={"property": "og:url"})
    if og_tag and og_tag.get("content"):
        return _normalize_url(urljoin(base_url, str(og_tag.get("content")).strip()))
    return None


def _extract_external_operator_candidates(html: str, base_url: str) -> list[str]:
    """Return likely official-site links from a listing-like page."""
    if BeautifulSoup is None:
        matches = re.findall(r'href=["\'](https?://[^"\']+)["\']', html, flags=re.IGNORECASE)
        return [_normalize_url(url) for url in matches[:20]]

    soup = BeautifulSoup(html, "html.parser")
    base_domain = _extract_domain(base_url)
    scored: list[tuple[int, str]] = []
    for link in soup.find_all("a", href=True):
        href = str(link.get("href") or "").strip()
        if not href:
            continue
        resolved = _normalize_url(urljoin(base_url, href))
        parsed = urlparse(resolved)
        if parsed.scheme not in {"http", "https"}:
            continue
        candidate_domain = _extract_domain(resolved)
        if not candidate_domain or candidate_domain == base_domain:
            continue
        website_quality = _evaluate_website_evidence_candidate(resolved, source_website=base_url)
        if website_quality["status"] != "accepted":
            continue
        text = link.get_text(" ", strip=True).lower()
        href_lower = href.lower()
        score = 0
        if any(hint in text for hint in ["website", "official", "homepage", "hjemmeside", "visit site"]):
            score += 4
        if any(hint in href_lower for hint in RESOLUTION_PATH_HINTS):
            score += 2
        if parsed.path in {"", "/"}:
            score += 1
        if score >= 4:
            scored.append((score, resolved))
    scored.sort(key=lambda item: (-item[0], len(item[1])))
    ordered: list[str] = []
    seen: set[str] = set()
    for _, candidate in scored:
        if candidate in seen:
            continue
        seen.add(candidate)
        ordered.append(candidate)
    return ordered


def _find_keyword_internal_links(html: str, base_url: str) -> list[str]:
    """Return internal links that look contact/company-relevant."""
    if BeautifulSoup is None:
        return []

    soup = BeautifulSoup(html, "html.parser")
    base_domain = _extract_domain(base_url)
    scored: list[tuple[int, str]] = []
    for link in soup.find_all("a", href=True):
        href = str(link.get("href") or "").strip()
        text = link.get_text(" ", strip=True).lower()
        if not href:
            continue
        href_lower = href.lower()
        if not _matches_link_keyword(href_lower, text):
            continue
        resolved = _normalize_url(urljoin(base_url, href))
        if _extract_domain(resolved) != base_domain:
            continue
        combined = f"{href_lower} {text}"
        score = sum(keyword in combined for keyword in LINK_KEYWORDS)
        scored.append((score, resolved))
    scored.sort(key=lambda item: (-item[0], len(item[1])))
    ordered: list[str] = []
    seen: set[str] = set()
    for _, candidate in scored:
        if candidate in seen:
            continue
        seen.add(candidate)
        ordered.append(candidate)
    return ordered


def _build_extraction_candidate_pages(
    website: str,
    primary_contact_page: object,
    keyword_links: object,
) -> list[str]:
    """Return ordered deterministic fallback pages for bounded extraction."""
    _ = primary_contact_page
    _ = keyword_links
    candidates: list[str] = []
    base = website if website.endswith("/") else f"{website}/"
    for suffix in FALLBACK_PATHS:
        candidates.append(_normalize_url(urljoin(base, suffix.lstrip("/"))))

    website_domain = _extract_domain(website)
    ordered: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        if _extract_domain(candidate) != website_domain:
            continue
        if candidate == website:
            continue
        ordered.append(candidate)
    return ordered


def _is_shallow_non_contact_page(html: str) -> bool:
    """Return whether page content lacks practical contact/context signals."""
    lowered = html.lower()
    if any(marker in lowered for marker in ["mailto:", "tel:", "cvr", "kontakt", "contact"]):
        return False
    return len(_html_to_text(html).split()) < 120


def get_root_domain(url: str) -> str:
    """Return scheme + netloc root for one URL."""
    parsed = urlparse(url)
    if not parsed.netloc:
        return _normalize_url(url)
    scheme = parsed.scheme or "https"
    return f"{scheme}://{parsed.netloc}"


def _should_normalize_to_root_domain(url: str) -> bool:
    """Return whether a URL should use root domain for extraction entry point."""
    path = (urlparse(str(url or "")).path or "").lower()
    return any(pattern in path for pattern in GEO_ROOT_PATH_PATTERNS)


def has_contact_surface(data: dict[str, object]) -> bool:
    """Return whether any contact surface exists in extracted data."""
    return any(
        [
            bool(data.get("email")),
            bool(data.get("phone")),
            bool(data.get("contact_page")),
            bool(data.get("linkedin")),
        ]
    )


def _is_contact_like_page(url: str) -> bool:
    """Return whether a URL path is contact-like and usable as a contact page."""
    path = (urlparse(url).path or "").lower()
    return any(marker in path for marker in ["/contact", "/kontakt", "/om-os", "/team"])


def _extract_cvr(text: str) -> str | None:
    """Return CVR number from text when explicitly labeled."""
    match = CVR_PATTERN.search(text)
    return match.group(1) if match else None


def _extract_key_contacts(text: str) -> str | None:
    """Return compact named-contact list when role-labeled contacts are visible."""
    names: list[str] = []
    seen: set[str] = set()
    for match in CONTACT_ROLE_PATTERN.finditer(text):
        name = re.sub(r"\s+", " ", match.group(1)).strip(" ,.-")
        if len(name.split()) < 2:
            continue
        lowered = name.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        names.append(name)
        if len(names) >= 3:
            break
    return ", ".join(names) if names else None


def _build_company_summary(text: str, signals: object) -> str | None:
    """Return short operator context summary for outreach preparation."""
    lowered = text.lower()
    labels: list[str] = []
    signal_labels = {item.lower() for item in _as_signal_list(signals)}
    mapping = [
        ("coworking", ["coworking", "workspace", "kontorfællesskab"]),
        ("private offices", ["private office", "private offices"]),
        ("meeting rooms", ["meeting room", "meeting rooms", "mødelokale", "møderum"]),
        ("events", ["events", "event space", "arrangement"]),
        ("serviced apartments", ["serviced apartment", "serviced apartments"]),
        ("tenants", ["tenant", "tenants", "lejer", "lejere"]),
        ("portfolio/locations", ["portfolio", "locations", "venues", "sites"]),
        ("inspections", ["inspection", "inspections"]),
        ("turnover", ["turnover", "move-out", "handover"]),
        ("facilities/front desk", ["facilities", "front desk", "reception"]),
    ]
    for label, keywords in mapping:
        if any(keyword in lowered for keyword in keywords):
            labels.append(label)
    if "property management" in signal_labels and "property management" not in labels:
        labels.append("property management")
    if not labels:
        return None
    deduped = list(dict.fromkeys(labels))
    return f"Operator context: {', '.join(deduped[:6])}"


def _build_company_context_note(company_summary: object) -> str | None:
    """Return compact note for extracted company context."""
    normalized = _normalize_optional_text(company_summary)
    if not normalized:
        return None
    return normalized


def _build_cvr_note(cvr: object) -> str | None:
    """Return compact note for extracted CVR."""
    normalized = _normalize_optional_text(cvr)
    if not normalized:
        return None
    return f"CVR: {normalized}"


def _build_key_contacts_note(key_contacts: object) -> str | None:
    """Return compact note for extracted named contacts."""
    normalized = _normalize_optional_text(key_contacts)
    if not normalized:
        return None
    return f"Key contacts: {normalized}"


def _html_to_text(html: str) -> str:
    """Return plain text from HTML."""
    if BeautifulSoup is None:
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()

    soup = BeautifulSoup(html, "html.parser")
    return soup.get_text(" ", strip=True)


def _extract_meta_content(html: str, attribute: str, key: str) -> str | None:
    """Return a specific meta tag value when available."""
    if BeautifulSoup is None:
        pattern = rf'<meta[^>]+{attribute}=["\']{re.escape(key)}["\'][^>]+content=["\'](.*?)["\']'
        match = re.search(pattern, html, re.IGNORECASE | re.DOTALL)
        return _clean_company_name(match.group(1)) if match else None

    soup = BeautifulSoup(html, "html.parser")
    tag = soup.find("meta", attrs={attribute: key})
    content = tag.get("content") if tag else None
    return _clean_company_name(str(content)) if content else None


def _extract_page_title(html: str) -> str | None:
    """Return the page title when available."""
    if BeautifulSoup is None:
        match = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
        return _clean_company_name(match.group(1)) if match else None

    soup = BeautifulSoup(html, "html.parser")
    return _clean_company_name(soup.title.get_text(" ", strip=True) if soup.title else None)


def _extract_first_heading(html: str) -> str | None:
    """Return the first H1 or H2 heading when available."""
    if BeautifulSoup is None:
        return None

    soup = BeautifulSoup(html, "html.parser")
    for tag_name in ["h1", "h2"]:
        tag = soup.find(tag_name)
        if tag:
            return _clean_company_name(tag.get_text(" ", strip=True))
    return None


def _extract_json_ld_company_name(html: str) -> str | None:
    """Return company name from JSON-LD organization-like blocks when available."""
    if BeautifulSoup is None:
        return None

    soup = BeautifulSoup(html, "html.parser")
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text(" ", strip=True)
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            continue
        for node in _iterate_json_ld_nodes(payload):
            node_type = str(node.get("@type") or "").lower()
            if not node_type:
                continue
            if any(
                token in node_type
                for token in ["organization", "localbusiness", "corporation", "lodgingbusiness", "realestateagent"]
            ):
                candidate = _clean_company_name(str(node.get("name") or ""))
                if candidate:
                    return candidate
    return None


def _iterate_json_ld_nodes(payload: object) -> list[dict[str, object]]:
    """Return flattened JSON-LD objects for lightweight extraction."""
    if isinstance(payload, dict):
        graph = payload.get("@graph")
        if isinstance(graph, list):
            return [item for item in graph if isinstance(item, dict)] + [payload]
        return [payload]
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    return []


def _find_mailto_email(html: str, base_url: str) -> str | None:
    """Return the first useful email address found in mailto links."""
    if BeautifulSoup is None:
        match = re.search(r"mailto:([^\"'?#\s>]+)", html, flags=re.IGNORECASE)
        if not match:
            return None
        email = match.group(1).strip().lower()
        evaluation = evaluate_contact_email_candidate(email, page_website=base_url)
        return evaluation["normalized_email"] if evaluation["status"] == "accepted" else None

    soup = BeautifulSoup(html, "html.parser")
    for link in soup.find_all("a", href=True):
        href = str(link.get("href") or "").strip()
        if not href.lower().startswith("mailto:"):
            continue
        resolved = urljoin(base_url, href)
        email = resolved.split("mailto:", 1)[1].split("?", 1)[0].strip().lower()
        if email:
            evaluation = evaluate_contact_email_candidate(email, page_website=base_url)
            if evaluation["status"] == "accepted":
                return evaluation["normalized_email"]
    return None


def _find_email(content: str) -> str | None:
    """Return the first useful email found in the page content."""
    candidates: list[str] = []
    seen: set[str] = set()
    for email in EMAIL_PATTERN.findall(content):
        normalized = email.lower().strip(".,;:()[]{}<>\"'")
        if not _is_useful_email(normalized):
            continue
        if normalized in seen:
            continue
        seen.add(normalized)
        candidates.append(normalized)
    return candidates[0] if candidates else None


def _is_useful_email(email: str) -> bool:
    """Filter out obviously low-value or junk email addresses."""
    return evaluate_contact_email_candidate(email)["status"] == "accepted"


def evaluate_contact_email_candidate(
    email: str | None,
    *,
    page_website: str | None = None,
    company_website: str | None = None,
) -> dict[str, str | None]:
    """Return whether a recovered email is safe enough to treat as business evidence."""
    normalized = str(email or "").strip().lower()
    if not normalized or "@" not in normalized:
        return {"status": "rejected", "reason": "missing_or_malformed", "normalized_email": None}
    if normalized in JUNK_EMAIL_VALUES:
        return {"status": "rejected", "reason": "placeholder_email", "normalized_email": None}
    local_part, domain = normalized.split("@", 1)
    if (
        not local_part
        or local_part.startswith(".")
        or local_part.endswith(".")
        or ".." in local_part
        or local_part in PLACEHOLDER_EMAIL_LOCAL_PARTS
    ):
        return {"status": "rejected", "reason": "placeholder_local_part", "normalized_email": None}
    if domain in PLACEHOLDER_EMAIL_DOMAINS or domain.endswith(".example") or domain.endswith(".test"):
        return {"status": "rejected", "reason": "placeholder_domain", "normalized_email": None}
    if any(fragment in normalized for fragment in JUNK_EMAIL_FRAGMENTS):
        return {"status": "rejected", "reason": "technical_or_placeholder_domain", "normalized_email": None}
    if normalized.startswith(("noreply@", "no-reply@", "donotreply@", "do-not-reply@")):
        return {"status": "rejected", "reason": "nonreply_address", "normalized_email": None}
    if _looks_like_technical_service_domain(domain):
        return {"status": "rejected", "reason": "technical_service_domain", "normalized_email": None}

    page_domain = _base_domain(_extract_domain(page_website or ""))
    company_domain = _base_domain(_extract_domain(company_website or ""))
    email_base_domain = _base_domain(domain)
    if page_domain and email_base_domain == page_domain and _is_low_quality_website_domain(page_domain):
        return {"status": "rejected", "reason": "third_party_page_email", "normalized_email": None}
    if company_domain and page_domain and company_domain != page_domain and email_base_domain == page_domain:
        return {"status": "rejected", "reason": "cross_entity_page_email", "normalized_email": None}
    return {"status": "accepted", "reason": "accepted_email", "normalized_email": normalized}


def _evaluate_website_evidence_candidate(
    website: str | None,
    *,
    source_website: str | None = None,
) -> dict[str, str | None]:
    """Return whether a website candidate is safe enough to treat as commercial evidence."""
    normalized = _normalize_url(str(website or ""))
    if not normalized:
        return {"status": "rejected", "reason": "missing_or_invalid_url", "normalized_website": None}
    if is_structured_identity(normalized):
        return {"status": "accepted", "reason": "structured_identity", "normalized_website": normalized}

    domain = _extract_domain(normalized)
    base_domain = _base_domain(domain)
    lowered = normalized.lower()
    if base_domain in SOCIAL_DOMAINS or _looks_like_social_profile_page(base_domain, normalized):
        return {"status": "rejected", "reason": "social_profile_url", "normalized_website": None}
    if base_domain in HARD_BLOCKED_DOMAINS or base_domain in LOW_SIGNAL_DOMAINS or base_domain in BAD_SOURCE_DOMAINS:
        return {"status": "rejected", "reason": "low_quality_domain", "normalized_website": None}
    if _looks_like_technical_service_domain(domain):
        return {"status": "rejected", "reason": "technical_service_url", "normalized_website": None}
    if any(marker in lowered for marker in ["/support", "/help", "/status", "/docs", "/developers", "/developer", "/login", "/wp-admin"]):
        return {"status": "rejected", "reason": "technical_service_url", "normalized_website": None}
    if _looks_like_marketplace_listing_page(normalized) or _looks_like_aggregator_page(base_domain, normalized, lowered):
        return {"status": "rejected", "reason": "directory_or_aggregator_url", "normalized_website": None}
    if source_website:
        source_base_domain = _base_domain(_extract_domain(source_website))
        if source_base_domain and source_base_domain != base_domain:
            source_quality = _evaluate_website_evidence_candidate(source_website)
            source_path = urlparse(source_website).path or ""
            if source_quality["status"] == "accepted" or source_path.strip("/") not in {"", "contact", "kontakt", "about", "om"}:
                return {"status": "rejected", "reason": "cross_domain_promotion", "normalized_website": None}
    return {"status": "accepted", "reason": "accepted_website", "normalized_website": normalized}


def _is_low_quality_website_domain(base_domain: str) -> bool:
    return base_domain in HARD_BLOCKED_DOMAINS or base_domain in LOW_SIGNAL_DOMAINS or base_domain in BAD_SOURCE_DOMAINS or base_domain in SOCIAL_DOMAINS


def _looks_like_technical_service_domain(domain: str) -> bool:
    lowered = str(domain or "").lower()
    base_domain = _base_domain(lowered)
    if base_domain in TECHNICAL_SERVICE_DOMAINS:
        return True
    return lowered.startswith(TECHNICAL_SERVICE_HOST_MARKERS)


def _find_phone(html: str, text: str, base_url: str) -> str | None:
    """Return a plausible business phone number from tel links or visible text."""
    link_phone = _find_phone_from_tel_links(html, base_url)
    if link_phone:
        return link_phone

    for candidate in re.findall(r"(?:tel|phone|tlf|mobile|mob)\s*[:.]?\s*(\+?[0-9][0-9\s().-]{6,}[0-9])", text, flags=re.IGNORECASE):
        normalized = _normalize_phone(candidate)
        if normalized:
            return normalized

    for candidate in PHONE_PATTERN.findall(text):
        normalized = _normalize_phone(candidate)
        if normalized:
            return normalized
    return None


def _find_phone_from_tel_links(html: str, base_url: str) -> str | None:
    """Return phone number from a tel: link if present."""
    if BeautifulSoup is None:
        match = re.search(r"tel:([^\"'?#\s>]+)", html, flags=re.IGNORECASE)
        return _normalize_phone(match.group(1)) if match else None

    soup = BeautifulSoup(html, "html.parser")
    for link in soup.find_all("a", href=True):
        href = str(link.get("href") or "").strip()
        if not href.lower().startswith("tel:"):
            continue
        resolved = urljoin(base_url, href)
        normalized = _normalize_phone(resolved.split("tel:", 1)[1].split("?", 1)[0])
        if normalized:
            return normalized
    return None


def _normalize_phone(value: str | None) -> str | None:
    """Return normalized phone value or None when unlikely to be a real phone number."""
    if not value:
        return None
    normalized = re.sub(r"[\s-]+", "", value.strip())
    normalized = re.sub(r"[().]", "", normalized)
    if normalized.startswith("00"):
        normalized = f"+{normalized[2:]}"
    if normalized.count("+") > 1 or ("+" in normalized and not normalized.startswith("+")):
        return None
    if re.search(r"[^0-9+]", normalized):
        return None
    digits = "".join(ch for ch in normalized if ch.isdigit())
    if len(digits) < 8 or len(digits) > 15:
        return None
    if len(set(digits)) <= 2:
        return None
    return normalized


def _find_maps_url(html: str, base_url: str) -> str | None:
    """Return a map link when a page clearly exposes one."""
    if BeautifulSoup is None:
        match = re.search(r'https?://[^"\'>\s]*(?:google\.[^"\'>\s]*/maps|maps\.app\.goo\.gl|goo\.gl/maps)[^"\'>\s]*', html, flags=re.IGNORECASE)
        return _normalize_url(match.group(0)) if match else None

    soup = BeautifulSoup(html, "html.parser")
    for link in soup.find_all("a", href=True):
        href = str(link.get("href") or "").strip()
        resolved_raw = urljoin(base_url, href)
        if urlparse(resolved_raw).scheme not in {"http", "https"}:
            continue
        resolved = _normalize_url(resolved_raw)
        lowered = resolved.lower()
        if any(token in lowered for token in ["google.com/maps", "maps.app.goo.gl", "goo.gl/maps", "maps.google."]):
            return resolved
    return None


def _find_address_and_postal(html: str, text: str) -> tuple[str | None, str | None]:
    """Return a compact visible address and postal code when extractable."""
    address_from_tag = _find_address_from_address_tag(html)
    if address_from_tag:
        postal_from_tag = _extract_postal_code(address_from_tag)
        return (address_from_tag, postal_from_tag)

    compact_text = re.sub(r"\s+", " ", text)
    for match in POSTAL_CITY_PATTERN.finditer(compact_text):
        postal_code = match.group(1)
        city = match.group(2).strip(" ,.-")
        prefix = compact_text[max(0, match.start() - 120) : match.start()]
        street_match = re.search(
            r"([A-Za-zÆØÅæøå0-9 .'-]{3,70}(?:vej|gade|allé|alle|boulevard|plads|torv|street|road|lane|avenue|ave)\s+\d{1,4}[A-Za-z]?)\s*,?\s*$",
            prefix,
            flags=re.IGNORECASE,
        )
        if street_match:
            street = street_match.group(1).strip(" ,.-")
        else:
            generic_match = re.search(
                r"([A-Za-zÆØÅæøå0-9 .'-]{3,70}\s+\d{1,4}[A-Za-z]?)\s*,?\s*$",
                prefix,
                flags=re.IGNORECASE,
            )
            if not generic_match:
                continue
            street = generic_match.group(1).strip(" ,.-")
        address = f"{street}, {postal_code} {city}"
        return (_normalize_address(address), postal_code)
    return (None, None)


def _find_address_from_address_tag(html: str) -> str | None:
    """Return visible address-like text from an <address> element."""
    if BeautifulSoup is None:
        return None

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all("address"):
        content = " ".join(stripped for stripped in tag.stripped_strings)
        normalized = _normalize_address(content)
        if normalized and _extract_postal_code(normalized):
            return normalized
    return None


def _normalize_address(value: str | None) -> str | None:
    """Return normalized address text."""
    if not value:
        return None
    normalized = re.sub(r"\s+", " ", value).strip(" ,.-")
    return normalized or None


def _extract_postal_code(value: str | None) -> str | None:
    """Return 4-digit postal code from text when present."""
    if not value:
        return None
    match = re.search(r"\b(\d{4})\b", value)
    return match.group(1) if match else None


def _find_contact_page(html: str, base_url: str) -> str | None:
    """Return the best matching contact or about page link from a page."""
    if BeautifulSoup is None:
        href_matches = re.findall(r'href=["\']([^"\']+)["\']', html, flags=re.IGNORECASE)
        base_domain = urlparse(base_url).netloc
        for href in href_matches:
            lowered = href.lower()
            if "contact" not in lowered and "kontakt" not in lowered:
                continue
            resolved = _normalize_url(urljoin(base_url, href.strip()))
            parsed = urlparse(resolved)
            if parsed.scheme not in {"http", "https"}:
                continue
            if base_domain and parsed.netloc and parsed.netloc != base_domain:
                continue
            return resolved
        return base_url if _has_contact_form(html) else None

    soup = BeautifulSoup(html, "html.parser")
    base_domain = urlparse(base_url).netloc

    for link in soup.find_all("a", href=True):
        href = str(link.get("href") or "").strip()
        lowered = href.lower()
        if "contact" not in lowered and "kontakt" not in lowered:
            continue

        resolved = _normalize_url(urljoin(base_url, href))
        parsed = urlparse(resolved)
        if parsed.scheme not in {"http", "https"}:
            continue
        if base_domain and parsed.netloc and parsed.netloc != base_domain:
            continue
        return resolved
    return base_url if _has_contact_form(html) else None


def _has_contact_form(html: str) -> bool:
    """Return whether an HTML page appears to contain a usable contact form."""
    lowered = html.lower()
    if "<form" not in lowered:
        return False
    form_signals = ["name=", "email", "message", "textarea", "contact", "submit"]
    return sum(signal in lowered for signal in form_signals) >= 3


def _find_linkedin_url(html: str, base_url: str) -> str | None:
    """Return the first LinkedIn company/profile URL found in page HTML."""
    scan_html = html.replace("\\/", "/")
    pattern = re.compile(
        r"(?:(?:https?:)?//)?(?:[a-z0-9-]+\.)?linkedin\.com/(?:company|in)/[a-z0-9%._~:/?#@!$&'()*+,;=-]+",
        re.IGNORECASE,
    )
    seen: set[str] = set()
    for match in pattern.findall(scan_html):
        raw = match.strip()
        if raw.startswith("//"):
            raw = f"https:{raw}"
        elif not raw.startswith(("http://", "https://")):
            raw = f"https://{raw}"
        resolved = _normalize_url(urljoin(base_url, raw))
        lowered = resolved.lower()
        if "linkedin.com/company/" not in lowered and "linkedin.com/in/" not in lowered:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        return resolved
    return None


def _website_linkedin_url(website: str) -> str | None:
    """Return the website itself when it already is a LinkedIn company-style URL."""
    lowered = website.lower()
    if "linkedin.com/company/" in lowered or "linkedin.com/in/" in lowered:
        return _normalize_url(website)
    return None


def _matches_link_keyword(href: str, text: str) -> bool:
    """Return whether a link looks like a contact or about page."""
    combined = f"{href} {text}"
    if any(keyword in combined for keyword in ["contact", "about", "kontakt", "company"]):
        return True
    return bool(
        re.search(r"(^|[\s/\\_-])om($|[\s/\\_-])", text)
        or re.search(r"/om($|[/?#_-])", href)
    )


def _detect_signal_labels(text: str) -> list[str]:
    """Return matching operational signal labels from page text."""
    lowered = text.lower()
    return [
        label
        for label, keywords in SIGNAL_KEYWORDS.items()
        if any(keyword in lowered for keyword in keywords)
    ]


def _build_signal_notes(signals: list[str]) -> str | None:
    """Build compact notes from operational signals."""
    if not signals:
        return None
    return f"Signals: {', '.join(signals[:4])}"


def _build_operational_summary_note(signals: object, contact_form_detected: object) -> str | None:
    """Return short operator-fit summary note for manual review."""
    signal_labels = _as_signal_list(signals)
    if not signal_labels:
        if bool(contact_form_detected):
            return "Likely operator, but only generic contact form found"
        return "Limited operator language detected"

    top_signals = ", ".join(signal_labels[:2])
    if any(label in signal_labels for label in ["property management", "multi-unit portfolio"]):
        return f"Property-focused operator language: {top_signals}"
    if "hospitality/hotel operations" in signal_labels:
        return f"Hospitality operator language: {top_signals}"
    if "office/coworking operations" in signal_labels:
        return f"Office/coworking operator language: {top_signals}"
    if "short-term rental operations" in signal_labels:
        return f"Short-term rental language present: {top_signals}"
    return f"Operational signals detected: {top_signals}"


def _build_contactability_note(
    contact_email: object,
    phone: object,
    contact_page: object,
    linkedin_url: object,
    address: object,
    maps_url: object,
) -> str:
    """Return short contactability note for outreach readiness."""
    parts: list[str] = []
    if contact_email:
        parts.append("email")
    if phone:
        parts.append("phone")
    if contact_page:
        parts.append("contact page")
    if linkedin_url:
        parts.append("linkedin")
    if address:
        parts.append("address")
    if maps_url:
        parts.append("map")
    if not parts:
        return "No direct public contact signals found"
    return f"Contact signals: {', '.join(parts)}"


def _merge_signal_labels(*signals: object) -> list[str]:
    """Merge signal labels without duplicates."""
    merged: list[str] = []
    seen: set[str] = set()
    for raw in signals:
        for signal in _as_signal_list(raw):
            if signal in seen:
                continue
            seen.add(signal)
            merged.append(signal)
    return merged


def _as_signal_list(value: object) -> list[str]:
    """Normalize supported signal input values into a list."""
    if value in (None, ""):
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return []


def _build_geo_notes(is_denmark: bool, is_copenhagen_like: bool) -> str | None:
    """Return a compact geography note for review."""
    parts: list[str] = []
    if is_denmark:
        parts.append("Denmark-like")
    if is_copenhagen_like:
        parts.append("Copenhagen-like")
    if not parts:
        return None
    return f"Geo: {', '.join(parts)}"


def _build_noise_notes(noise_reasons: list[str]) -> str | None:
    """Return a compact noise note for review."""
    if not noise_reasons:
        return None
    return f"Noise flags: {', '.join(noise_reasons)}"


def _build_hard_suppression_note(hard_suppression_reasons: list[str]) -> str | None:
    """Return explicit hard-suppression note when deterministic blocks trigger."""
    if not hard_suppression_reasons:
        return None
    return f"Hard suppression: {', '.join(hard_suppression_reasons)}"


def _detect_is_denmark(text: str, domain: str) -> bool:
    """Return whether the lead looks Denmark-related."""
    lowered = text.lower()
    return domain.endswith(".dk") or any(signal in lowered for signal in DENMARK_SIGNALS)


def _detect_is_copenhagen_like(text: str) -> bool:
    """Return whether the lead looks Copenhagen-related."""
    lowered = text.lower()
    return any(signal in lowered for signal in COPENHAGEN_SIGNALS)


def _detect_bad_source_patterns(
    domain: str,
    website: str,
    title: str | None,
    snippet: str | None,
    page_title: str | None,
) -> list[str]:
    """Return explicit reasons why the source looks like a bad lead result."""
    reasons: list[str] = []
    base_domain = _base_domain(domain)
    combined = _combine_text(domain, website, title, snippet, page_title).lower()

    domain_reason = BAD_SOURCE_DOMAINS.get(base_domain)
    if domain_reason:
        reasons.append(domain_reason)
    low_signal_reason = LOW_SIGNAL_DOMAINS.get(base_domain)
    if low_signal_reason:
        reasons.append(low_signal_reason)
    if "/wiki/" in website.lower():
        reasons.append("encyclopedia")
    if any(marker in website.lower() for marker in ["/aclick?", "adurl=", "clk?", "redirect"]):
        reasons.append("redirect-page")
    if any(term in combined for term in DIRECTORY_TERMS):
        reasons.append("directory-listing")
    if _looks_like_marketplace_listing_page(website):
        reasons.append("marketplace-listing")
    if _looks_like_aggregator_page(base_domain, website, combined):
        reasons.append("aggregator-listing")
    if _looks_like_deep_content_page(website):
        reasons.append("deep-content-page")
    if _looks_like_non_operator_subpage(website):
        reasons.append("non-operator-page")
    if any(term in combined for term in PUBLIC_INFO_TERMS):
        reasons.append("public-information")
    if base_domain in SOCIAL_DOMAINS:
        reasons.append("social-profile")
    if _looks_like_social_profile_page(base_domain, website):
        reasons.append("social-profile")
    if _looks_like_location_landing_page(website, combined):
        reasons.append("location-landing-page")
    if _looks_like_non_operator_page(website, combined, reasons):
        reasons.append("non-operator-page")

    return sorted(set(reasons))


def _detect_hard_suppression_reasons(domain: str, website: str) -> list[str]:
    """Return deterministic hard-block reasons for clearly non-operator URLs."""
    reasons: list[str] = []
    base_domain = _base_domain(domain)
    blocked_reason = HARD_BLOCKED_DOMAINS.get(base_domain)
    if blocked_reason:
        reasons.append(blocked_reason)
    if _looks_like_hard_suppressed_path(website):
        reasons.append("hard-suppressed-path")
    if _looks_like_hard_suppressed_query_page(website):
        reasons.append("hard-suppressed-query-page")
    return sorted(set(reasons))


def _looks_like_social_profile_page(base_domain: str, website: str) -> bool:
    """Return whether a social domain URL looks like a profile page."""
    if base_domain not in SOCIAL_DOMAINS and base_domain not in {"linkedin.com", "x.com", "twitter.com"}:
        return False
    lowered = website.lower()
    return any(
        marker in lowered
        for marker in ["/company/", "/in/", "/people/", "/profile/", "/pages/", "/@", "/user/"]
    )


def _looks_like_aggregator_page(base_domain: str, website: str, combined: str) -> bool:
    """Return whether a page looks like an aggregator/listing rather than an operator site."""
    lowered_site = website.lower()
    if base_domain in LOW_SIGNAL_DOMAINS:
        return True
    if any(marker in lowered_site for marker in ["/directory", "/list", "/listing", "/category", "/search"]):
        return True
    return any(term in combined for term in AGGREGATOR_TERMS)


def _looks_like_marketplace_listing_page(website: str) -> bool:
    """Return whether URL path looks like a marketplace/listing detail page."""
    segments = _path_segments(website)
    if not segments:
        return False
    joined = "/".join(segments)
    if any(term in joined for term in MARKETPLACE_PATH_TERMS):
        return True
    if re.search(r"(^|[-_/])id[-_/]?\d+", joined):
        return True
    if any(term in joined for term in ["værelser", "vaerelser", "vaer", "lejebolig", "bolig"]):
        return True
    if len(segments) >= 3 and any(segment.isdigit() for segment in segments):
        return True
    return False


def _looks_like_deep_content_page(website: str) -> bool:
    """Return whether URL path looks like deep content rather than a company entry page."""
    segments = _path_segments(website)
    if len(segments) < 2:
        return False
    return any(term in segment for segment in segments for term in DEEP_CONTENT_PATH_TERMS)


def _looks_like_non_operator_subpage(website: str) -> bool:
    """Return whether a URL looks like a corporate/info subpage, not an operator entry point."""
    segments = _path_segments(website)
    if len(segments) < 2:
        return False
    joined = "/".join(segments)
    return any(term in joined for term in NON_OPERATOR_SUBPAGE_TERMS)


def _looks_like_location_landing_page(website: str, combined: str) -> bool:
    """Return whether a page looks like generic SEO location content."""
    lowered_site = website.lower()
    if any(marker in lowered_site for marker in ["/locations/", "/location/", "/city/", "/area/"]):
        return True
    return any(term in combined for term in LOCATION_PAGE_TERMS) and any(
        marker in combined for marker in ["guide", "directory", "best ", "top "]
    )


def _looks_like_non_operator_page(website: str, combined: str, reasons: list[str]) -> bool:
    """Return whether page looks informational/listing-heavy without operator signals."""
    listing_like_reasons = {
        "marketplace-listing",
        "aggregator-listing",
        "directory-listing",
        "deep-content-page",
        "location-landing-page",
        "public-information",
    }
    if not any(reason in listing_like_reasons for reason in reasons):
        return False
    if _has_operator_site_signals(website, combined):
        return False
    return True


def _has_operator_site_signals(website: str, combined: str) -> bool:
    """Return whether URL/text has basic indicators of a real operator site."""
    lowered = combined.lower()
    if any(
        phrase in lowered
        for phrase in [
            "about us",
            "contact us",
            "our services",
            "our team",
            "property management",
            "serviced apartments",
            "relocation",
            "tenant support",
        ]
    ):
        return True
    segments = _path_segments(website)
    if len(segments) <= 1:
        return True
    return any(segment in {"about", "contact", "services", "company"} for segment in segments)


def _path_segments(website: str) -> list[str]:
    """Return normalized URL path segments."""
    parsed = urlparse(website)
    return [segment.lower() for segment in parsed.path.split("/") if segment]


def _base_domain(domain: str) -> str:
    """Return a stable base domain for deterministic domain rules."""
    cleaned = str(domain or "").lower().strip().removeprefix("www.")
    if not cleaned:
        return ""
    parts = [part for part in cleaned.split(".") if part]
    if len(parts) < 2:
        return cleaned
    return ".".join(parts[-2:])


def _looks_like_hard_suppressed_path(website: str) -> bool:
    """Return whether URL path is strongly associated with content/listing noise."""
    segments = _path_segments(website)
    if not segments:
        return False
    if any(segment in HARD_SUPPRESSION_PATH_TERMS for segment in segments):
        return True
    joined = "/".join(segments)
    if re.search(r"/page/\d+$", f"/{joined}"):
        return True
    return False


def _looks_like_hard_suppressed_query_page(website: str) -> bool:
    """Return whether URL query clearly indicates listing/search result pages."""
    parsed = urlparse(website)
    query_keys = {key.lower() for key, _ in parse_qsl(parsed.query, keep_blank_values=False)}
    if not query_keys:
        return False
    return bool(query_keys.intersection({"s", "search", "query", "q", "results", "filter", "sort"}))


def _detect_likely_noise(
    domain: str,
    title: str | None,
    snippet: str | None,
    page_title: str | None,
    page_text: str | None,
    contact_email: str | None,
    website: str,
    bad_source_reasons: list[str],
    hard_suppression_reasons: list[str],
) -> tuple[bool, list[str]]:
    """Return a simple likely-noise flag and the reasons that triggered it."""
    reasons = list(bad_source_reasons)
    combined_text = _combine_text(title, snippet, page_title, page_text, website)
    lowered = combined_text.lower()

    if any(signal in lowered for signal in NON_DK_LOCATION_SIGNALS):
        reasons.append("non-dk-location")
    if _looks_like_seo_content(website, title, snippet, page_title, page_text):
        reasons.append("seo-content")
    if hard_suppression_reasons:
        reasons.extend(hard_suppression_reasons)

    deduped_reasons = sorted(set(reasons))
    return (bool(deduped_reasons), deduped_reasons)


def _looks_like_seo_content(
    website: str,
    title: str | None,
    snippet: str | None,
    page_title: str | None,
    page_text: str | None,
) -> bool:
    """Return whether the source looks more like article content than a company site."""
    combined = _combine_text(
        website,
        title,
        snippet,
        page_title,
        page_text[:300] if page_text else None,
    )
    lowered = combined.lower()
    return "/blog/" in website.lower() or any(signal in lowered for signal in SEO_CONTENT_SIGNALS)


def _calculate_lead_score(
    domain: str,
    source_query: str,
    is_denmark: bool,
    is_copenhagen_like: bool,
    likely_noise: bool,
    bad_source_reasons: list[str],
    hard_suppression_reasons: list[str],
    contact_email: str | None,
    phone: str | None,
    contact_page: str | None,
    linkedin_url: str | None,
    address: str | None,
    maps_url: str | None,
    notes: str | None,
    combined_text: str,
) -> int:
    """Return a stricter heuristic lead score."""
    score = 0
    lowered_notes = str(notes or "").lower()
    lowered_text = combined_text.lower()
    contactability_count = sum(1 for value in [contact_email, phone, contact_page] if value)
    operator_signal_hits = sum(1 for term in OPERATOR_PRIORITY_TERMS if term in lowered_text)
    scale_signal_hits = sum(1 for term in SCALE_SIGNAL_TERMS if term in lowered_text)

    if domain.endswith(".dk"):
        score += 3
    if is_copenhagen_like:
        score += 4
    if is_denmark:
        score += 2
    if contact_email:
        score += 4
    if phone:
        score += 5
    if contact_page:
        score += 3
    if linkedin_url:
        score += 1
    if address:
        score += 3
    if maps_url:
        score += 2
    if contactability_count == 0:
        score -= 8
    elif contactability_count == 1:
        score -= 3
    if any(signal in lowered_notes or signal in lowered_text for signal in STRONG_SIGNAL_TERMS):
        score += 3
    if operator_signal_hits:
        score += min(8, operator_signal_hits * 2)
    if scale_signal_hits:
        score += min(4, scale_signal_hits)
    if source_query == UNKNOWN_SOURCE_QUERY:
        score -= 3
    if hard_suppression_reasons:
        score -= 20
    if likely_noise:
        score -= 8
    if bad_source_reasons:
        # Keep this deterministic and explainable: severe non-operator/listing reasons
        # get a stronger penalty than generic weak-source flags.
        high_impact_count = sum(1 for reason in bad_source_reasons if reason in HIGH_IMPACT_NOISE_REASONS)
        if high_impact_count:
            score -= 8
            score -= min(8, max(0, high_impact_count - 1) * 2)
        else:
            score -= 4
    if any(signal in lowered_text for signal in NON_DK_LOCATION_SIGNALS):
        score -= 5

    return max(score, 0)


def _derive_outreach_priority(lead_score: int) -> str:
    """Return an outreach priority label from the lead score."""
    if lead_score >= 16:
        return "high"
    if lead_score >= 8:
        return "medium"
    return "low"


def _merge_notes(*parts: str | None) -> str | None:
    """Merge note fragments without repeating the same text."""
    values: list[str] = []
    seen: set[str] = set()

    for part in parts:
        if not part:
            continue
        for piece in str(part).split(" | "):
            normalized = piece.strip()
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            values.append(normalized)

    return " | ".join(values) if values else None


def _normalize_url(raw_url: str) -> str:
    """Return a cleaned website URL without tracking parameters or wrapper redirects."""
    cleaned = _unwrap_redirect_url(raw_url.strip())
    if is_structured_identity(cleaned):
        return cleaned.lower()
    parsed = urlparse(cleaned)
    if not parsed.scheme:
        parsed = urlparse(f"https://{cleaned.lstrip('/')}")

    hostname = (parsed.hostname or parsed.netloc or parsed.path).lower().removeprefix("www.")
    if hostname.endswith(":80"):
        hostname = hostname[:-3]
    if hostname.endswith(":443"):
        hostname = hostname[:-4]

    path = re.sub(r"/{2,}", "/", parsed.path or "")
    if path in {"", "/"}:
        normalized_path = ""
    else:
        normalized_path = path.rstrip("/")
        for suffix in ["/index.html", "/index.htm", "/index.php", "/default.asp", "/default.aspx"]:
            if normalized_path.lower().endswith(suffix):
                normalized_path = normalized_path[: -len(suffix)] or ""
                break

    query_items = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=False):
        if key.lower() in TRACKING_QUERY_PARAMS:
            continue
        query_items.append((key, value))
    normalized_query = urlencode(query_items, doseq=True)

    return urlunparse(("https", hostname, normalized_path, "", normalized_query, ""))


def _unwrap_redirect_url(raw_value: str) -> str:
    """Return the underlying target when a URL is wrapped in a common redirect format."""
    parsed = urlparse(raw_value)
    if not parsed.scheme and not parsed.netloc:
        return raw_value
    query_values = dict(parse_qsl(parsed.query, keep_blank_values=True))
    for key in REDIRECT_QUERY_KEYS:
        candidate = query_values.get(key)
        resolved = _decode_redirect_candidate(candidate)
        if resolved:
            return resolved
    return raw_value


def _decode_redirect_candidate(candidate: str | None) -> str | None:
    """Decode a redirect candidate from plain, percent-encoded, or base64 form."""
    if not candidate:
        return None
    unquoted = unquote(candidate).strip()
    if unquoted.startswith(("http://", "https://")):
        return unquoted
    padded = candidate + "=" * (-len(candidate) % 4)
    try:
        decoded = base64.urlsafe_b64decode(padded).decode("utf-8", errors="ignore").strip()
    except (binascii.Error, ValueError):
        return None
    decoded = unquote(decoded)
    if decoded.startswith(("http://", "https://")):
        return decoded
    return None


def _normalize_optional_text(value: object) -> str | None:
    """Return stripped text or None."""
    if value in (None, ""):
        return None
    normalized = str(value).strip()
    return normalized or None


def _extract_domain(website: str) -> str:
    """Return a clean domain from a website URL."""
    if is_structured_identity(website):
        return ""
    return urlparse(website).netloc.lower().removeprefix("www.")


def _normalize_source_query(source_query: str | None) -> str:
    """Return a non-empty source query string."""
    if source_query in (None, ""):
        return UNKNOWN_SOURCE_QUERY
    normalized = str(source_query).strip()
    return normalized or UNKNOWN_SOURCE_QUERY


def _combine_text(*parts: str | None) -> str:
    """Return one lowercase-friendly text block for heuristics."""
    return " ".join(str(part).strip() for part in parts if part)


def _first_title_segment(value: str | None) -> str | None:
    """Return the first useful title segment from a long SEO-style title."""
    if not value:
        return None
    for separator in [" | ", " - ", ": "]:
        if separator in value:
            return value.split(separator, 1)[0].strip()
    return value.strip()


def _clean_company_name(value: str | None) -> str | None:
    """Return a compact company-name candidate."""
    if not value:
        return None
    cleaned = re.sub(r"\s+", " ", str(value)).strip(" -|:")
    cleaned = re.sub(r"\b(home|official site|homepage)\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -|:")
    return cleaned or None


def _domain_to_company_name(domain: str) -> str:
    """Return a readable company name derived from the domain."""
    stem = domain.split(".")[0].replace("-", " ").replace("_", " ")
    return stem.title()


def _looks_like_seo_title(value: str) -> bool:
    """Return whether a title looks more like SEO copy than a company name."""
    lowered = value.lower()
    return len(value.split()) > 8 or any(
        signal in lowered for signal in SEO_CONTENT_SIGNALS + NON_DK_LOCATION_SIGNALS + DIRECTORY_TERMS
    )


def _original_title_note(original_title: str | None, chosen_name: str) -> str | None:
    """Return a note when the stored company name differs from the original title."""
    if not original_title:
        return None
    normalized_original = _clean_company_name(original_title)
    if not normalized_original or normalized_original == chosen_name:
        return None
    return f"Original title: {normalized_original}"
