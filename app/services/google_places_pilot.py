"""Narrow cached Google Places gap filler for structured candidates."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from difflib import SequenceMatcher
from math import atan2, cos, radians, sin, sqrt
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

try:
    import requests
except ImportError:  # pragma: no cover - runtime fallback
    requests = None

from app.db.database import (
    build_structured_identity,
    insert_or_update_lead,
    is_structured_identity,
)
from app.services.extract_service import (
    evaluate_contact_email_candidate,
    extract_lead,
)


GOOGLE_PLACES_TEXT_SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"
GOOGLE_PLACES_FIELD_MASK = ",".join(
    [
        "places.id",
        "places.displayName",
        "places.formattedAddress",
        "places.location",
        "places.nationalPhoneNumber",
        "places.websiteUri",
        "places.businessStatus",
        "places.types",
        "places.googleMapsUri",
    ]
)
GOOGLE_PLACES_CACHE_VERSION = 1
GOOGLE_PLACES_CACHE_PATH = (
    Path.home() / ".cache" / "local-lead-qualification-engine" / "google-places-pilot.json"
)
SOCIAL_WEBSITE_HOSTS = {
    "facebook.com",
    "instagram.com",
    "linkedin.com",
    "tiktok.com",
    "twitter.com",
    "x.com",
    "youtube.com",
}
REJECTED_WEBSITE_HOSTS = {
    "tripadvisor.com": "aggregator-domain",
    "yelp.com": "aggregator-domain",
    "booking.com": "aggregator-domain",
    "yellowpages.com": "directory-domain",
}
REJECTED_WEBSITE_PATH_MARKERS = ("/directory", "/list", "/listing", "/category", "/search")
REJECTED_WEBSITE_TEXT_MARKERS = ("directory", "listing", "marketplace", "book", "compare")
NAME_ONLY_DISTANCE_METERS = 75.0
PHONE_MATCH_DISTANCE_METERS = 250.0
PLACE_REQUEST_TIMEOUT_SECONDS = 20


class GooglePlacesPilotError(RuntimeError):
    """Raised when the narrow Places pilot cannot execute safely."""


def canonicalize_phone(value: Any, *, default_country_code: str | None = None) -> str | None:
    """Return a deterministic phone string for cross-format comparisons."""
    text = str(value or "").strip()
    if not text:
        return None

    if text.startswith("00"):
        text = f"+{text[2:]}"

    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) < 8 or len(digits) > 15:
        return None

    if text.startswith("+"):
        return f"+{digits}"

    normalized_default = "".join(ch for ch in str(default_country_code or "") if ch.isdigit())
    if normalized_default:
        if digits.startswith(normalized_default) and len(digits) > len(normalized_default):
            return f"+{digits}"
        return f"+{normalized_default}{digits}"

    return digits


def run_google_places_gap_fill(
    candidate: dict[str, Any],
    *,
    connection: sqlite3.Connection | None = None,
    write: bool = False,
    cache_path: Path | str | None = None,
    force_refresh: bool = False,
    api_key: str | None = None,
    http_post: Any | None = None,
    lookup_client: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    default_country_code: str | None = None,
) -> dict[str, Any]:
    """Run one cached Places lookup for one structured candidate."""
    eligible = build_places_candidate_snapshot(candidate, default_country_code=default_country_code)
    resolved_cache_path = resolve_places_cache_path(cache_path)
    cache = load_places_cache(cache_path=resolved_cache_path)
    cache_key = eligible["structured_identity"]

    cached = None if force_refresh else get_cached_places_result(cache=cache, cache_key=cache_key, candidate=eligible)
    response_payload: dict[str, Any]
    cache_hit = cached is not None
    if cached is not None:
        response_payload = dict(cached["response_payload"])
    else:
        try:
            if lookup_client is not None:
                response_payload = lookup_client(eligible)
            else:
                response_payload = request_google_places_payload(
                    eligible,
                    api_key=api_key,
                    http_post=http_post,
                )
        except Exception as error:  # pragma: no cover - exercised via tests with fakes
            outcome = {
                "status": "api_error",
                "reason": error.__class__.__name__,
                "cached": False,
                "cache_path": str(resolved_cache_path),
                "structured_identity": eligible["structured_identity"],
                "persistable": False,
                "persistence_status": "not_persisted",
                "acceptable_website": None,
                "website_status": "missing",
                "website_reason": "lookup_failed",
            }
            upsert_places_cache_entry(
                cache=cache,
                cache_key=cache_key,
                candidate=eligible,
                response_payload={"api_error": outcome["reason"]},
                outcome=outcome,
            )
            write_places_cache(cache=cache, cache_path=resolved_cache_path)
            return outcome

        classification = classify_places_response(
            candidate=eligible,
            response_payload=response_payload,
            default_country_code=default_country_code,
        )
        outcome = finalize_places_result(
            candidate,
            eligible=eligible,
            classification=classification,
            connection=connection,
            write=write,
        )
        outcome["cached"] = False
        outcome["cache_path"] = str(resolved_cache_path)
        upsert_places_cache_entry(
            cache=cache,
            cache_key=cache_key,
            candidate=eligible,
            response_payload=response_payload,
            outcome=outcome,
        )
        write_places_cache(cache=cache, cache_path=resolved_cache_path)
        return outcome

    if "api_error" in response_payload:
        return {
            "status": "api_error",
            "reason": str(response_payload.get("api_error") or "cached_api_error"),
            "cached": True,
            "cache_path": str(resolved_cache_path),
            "structured_identity": eligible["structured_identity"],
            "persistable": False,
            "persistence_status": "not_persisted",
            "acceptable_website": None,
            "website_status": "missing",
            "website_reason": "lookup_failed",
        }

    classification = classify_places_response(
        candidate=eligible,
        response_payload=response_payload,
        default_country_code=default_country_code,
    )
    outcome = finalize_places_result(
        candidate,
        eligible=eligible,
        classification=classification,
        connection=connection,
        write=write,
    )
    outcome["cached"] = cache_hit
    outcome["cache_path"] = str(resolved_cache_path)
    return outcome


def build_places_candidate_snapshot(
    candidate: dict[str, Any],
    *,
    default_country_code: str | None = None,
) -> dict[str, Any]:
    """Return the stable structured candidate payload for matching and caching."""
    source_metadata = candidate.get("source_metadata") if isinstance(candidate.get("source_metadata"), dict) else {}
    structured_identity = str(candidate.get("candidate_url") or candidate.get("url") or "").strip().lower()
    if not is_structured_identity(structured_identity):
        raise ValueError("Places gap filler requires a stable structured identity candidate")

    name = str(candidate.get("candidate_name") or candidate.get("title") or "").strip()
    if not name:
        raise ValueError("Places gap filler requires a structured candidate name")

    phone = canonicalize_phone(
        candidate.get("phone") or source_metadata.get("phone"),
        default_country_code=default_country_code,
    )
    address = str(candidate.get("address") or source_metadata.get("address") or "").strip()
    postal_code = str(candidate.get("postal_code") or source_metadata.get("postal_code") or "").strip()
    coordinates = _normalize_coordinates(source_metadata.get("coordinates"))
    if not phone and not address and coordinates is None:
        raise ValueError("Places gap filler requires phone and/or location evidence")

    return {
        "structured_identity": structured_identity,
        "name": name,
        "phone": phone,
        "address": address,
        "postal_code": postal_code,
        "coordinates": list(coordinates) if coordinates is not None else None,
        "category": str(candidate.get("category") or "").strip(),
        "city": str(candidate.get("city") or "").strip(),
        "source": str(candidate.get("source") or "").strip(),
        "source_query": str(candidate.get("source_query") or candidate.get("query") or "").strip(),
    }


def request_google_places_payload(
    candidate: dict[str, Any],
    *,
    api_key: str | None = None,
    http_post: Any | None = None,
) -> dict[str, Any]:
    """Request a live Places payload through a tiny mockable boundary."""
    if api_key is None:
        resolved_api_key = str(os.getenv("GOOGLE_PLACES_API_KEY") or "").strip()
    else:
        resolved_api_key = str(api_key).strip()
    if not resolved_api_key:
        raise GooglePlacesPilotError("Missing GOOGLE_PLACES_API_KEY in environment.")

    post = http_post or (requests.post if requests is not None else None)
    if post is None:
        raise GooglePlacesPilotError("requests dependency is required for live Places lookup.")

    response = post(
        GOOGLE_PLACES_TEXT_SEARCH_URL,
        headers={
            "Content-Type": "application/json",
            "X-Goog-Api-Key": resolved_api_key,
            "X-Goog-FieldMask": GOOGLE_PLACES_FIELD_MASK,
        },
        json=build_places_text_search_request(candidate),
        timeout=PLACE_REQUEST_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise GooglePlacesPilotError("Places API returned an unusable payload.")
    return payload


def build_places_text_search_request(candidate: dict[str, Any]) -> dict[str, Any]:
    """Build a narrow text-search request for one known structured candidate."""
    query_parts = [candidate["name"]]
    if candidate.get("address"):
        query_parts.append(candidate["address"])
    elif candidate.get("city"):
        query_parts.append(candidate["city"])
    return {"textQuery": ", ".join(part for part in query_parts if part)}


def classify_places_response(
    *,
    candidate: dict[str, Any],
    response_payload: dict[str, Any],
    default_country_code: str | None = None,
) -> dict[str, Any]:
    """Return matched, ambiguous, or no_match for one candidate."""
    places = response_payload.get("places")
    if not isinstance(places, list) or not places:
        return {"status": "no_match", "reason": "no_places_returned"}

    scored = [
        score_place_match(candidate=candidate, place=place, default_country_code=default_country_code)
        for place in places
        if isinstance(place, dict)
    ]
    if not scored:
        return {"status": "no_match", "reason": "no_usable_places"}

    accepted = [item for item in scored if item["accepted"]]
    if len(accepted) == 1:
        best = accepted[0]
        return {
            "status": "matched",
            "reason": best["match_reason"],
            "place_id": best["place_id"],
            "display_name": best["display_name"],
            "google_phone": best["google_phone"],
            "distance_meters": best["distance_meters"],
            "website_uri": best["website_uri"],
            "formatted_address": best["formatted_address"],
            "google_maps_uri": best["google_maps_uri"],
            "business_status": best["business_status"],
        }
    if len(accepted) > 1:
        return {
            "status": "ambiguous",
            "reason": "multiple_strong_matches",
            "place_id": accepted[0]["place_id"],
            "display_name": accepted[0]["display_name"],
            "website_uri": accepted[0]["website_uri"],
        }

    scored.sort(
        key=lambda item: (
            int(item["exact_phone_match"]),
            int(item["strong_name_match"]),
            -int(item["distance_meters"] if item["distance_meters"] is not None else 10**9),
        ),
        reverse=True,
    )
    best = scored[0]
    if best["plausible"]:
        return {
            "status": "ambiguous",
            "reason": best["match_reason"],
            "place_id": best["place_id"],
            "display_name": best["display_name"],
            "website_uri": best["website_uri"],
        }
    return {"status": "no_match", "reason": "insufficient_corroboration"}


def score_place_match(
    *,
    candidate: dict[str, Any],
    place: dict[str, Any],
    default_country_code: str | None = None,
) -> dict[str, Any]:
    """Score one Places result against one structured candidate."""
    display_name = str(((place.get("displayName") or {}).get("text")) or "").strip()
    google_phone = canonicalize_phone(place.get("nationalPhoneNumber"), default_country_code=default_country_code)
    exact_phone_match = bool(candidate.get("phone") and google_phone and candidate["phone"] == google_phone)
    name_similarity = normalized_name_similarity(candidate["name"], display_name)
    strong_name_match = name_similarity >= 0.88
    very_strong_name_match = name_similarity >= 0.94
    google_coordinates = _normalize_coordinates(place.get("location"))
    distance_meters = compute_distance_meters(candidate.get("coordinates"), google_coordinates)
    close_geo = distance_meters is not None and distance_meters <= PHONE_MATCH_DISTANCE_METERS
    very_close_geo = distance_meters is not None and distance_meters <= NAME_ONLY_DISTANCE_METERS

    accepted = bool(
        (exact_phone_match and strong_name_match)
        or (exact_phone_match and close_geo)
        or (very_strong_name_match and very_close_geo)
    )
    plausible = bool(exact_phone_match or strong_name_match or very_close_geo)

    if exact_phone_match and strong_name_match:
        match_reason = "exact_phone_and_name"
    elif exact_phone_match and close_geo:
        match_reason = "exact_phone_and_geo"
    elif very_strong_name_match and very_close_geo:
        match_reason = "strong_name_and_geo"
    elif exact_phone_match:
        match_reason = "exact_phone_only"
    elif strong_name_match:
        match_reason = "strong_name_only"
    elif very_close_geo:
        match_reason = "close_geo_only"
    else:
        match_reason = "insufficient_evidence"

    return {
        "accepted": accepted,
        "plausible": plausible,
        "place_id": str(place.get("id") or "").strip(),
        "display_name": display_name,
        "google_phone": google_phone,
        "distance_meters": distance_meters,
        "website_uri": str(place.get("websiteUri") or "").strip(),
        "formatted_address": str(place.get("formattedAddress") or "").strip(),
        "google_maps_uri": str(place.get("googleMapsUri") or "").strip(),
        "business_status": str(place.get("businessStatus") or "").strip(),
        "exact_phone_match": exact_phone_match,
        "strong_name_match": strong_name_match,
        "match_reason": match_reason,
    }


def finalize_places_result(
    candidate: dict[str, Any],
    *,
    eligible: dict[str, Any],
    classification: dict[str, Any],
    connection: sqlite3.Connection | None,
    write: bool,
) -> dict[str, Any]:
    """Return the final pilot result and optionally persist a matched lead."""
    status = str(classification.get("status") or "").strip()
    website_evaluation = evaluate_place_website(classification.get("website_uri"))
    result = {
        "status": status,
        "reason": str(classification.get("reason") or ""),
        "structured_identity": eligible["structured_identity"],
        "place_id": str(classification.get("place_id") or ""),
        "display_name": str(classification.get("display_name") or ""),
        "persistable": status == "matched",
        "persistence_status": "not_persisted",
        "acceptable_website": website_evaluation.get("normalized_website"),
        "website_status": website_evaluation["status"],
        "website_reason": website_evaluation["reason"],
    }
    if status != "matched":
        return result

    lead_result = build_matched_place_lead(
        candidate=candidate,
        eligible=eligible,
        classification=classification,
        website_evaluation=website_evaluation,
    )
    lead = lead_result["lead"]
    if lead_result["website_status"] != "accepted":
        result["website_status"] = lead_result["website_status"]
        result["website_reason"] = lead_result["website_reason"]
        result["acceptable_website"] = None
    result["lead"] = {
        "company_name": lead.get("company_name"),
        "website": lead.get("website"),
        "domain": lead.get("domain"),
        "source": lead.get("source"),
    }
    if not write:
        result["persistence_status"] = "dry_run"
        return result

    if connection is None:
        raise ValueError("Writable execution requires a SQLite connection")
    action, lead_id = insert_or_update_lead(lead, connection=connection)
    result["persistence_status"] = action
    result["lead_id"] = lead_id
    return result


def build_matched_place_lead(
    *,
    candidate: dict[str, Any],
    eligible: dict[str, Any],
    classification: dict[str, Any],
    website_evaluation: dict[str, Any],
) -> dict[str, Any]:
    """Reuse the existing lead extraction path for matched place evidence."""
    source_metadata = candidate.get("source_metadata") if isinstance(candidate.get("source_metadata"), dict) else {}
    accepted_website = website_evaluation.get("normalized_website")
    result_candidate = {
        "title": candidate.get("title") or candidate.get("candidate_name") or eligible["name"],
        "candidate_name": candidate.get("candidate_name") or candidate.get("title") or eligible["name"],
        "url": accepted_website or eligible["structured_identity"],
        "candidate_url": accepted_website or eligible["structured_identity"],
        "snippet": candidate.get("snippet") or candidate.get("description") or "",
        "description": candidate.get("description") or candidate.get("snippet") or "",
        "source": candidate.get("source") or "openstreetmap",
        "discovery_mode": candidate.get("discovery_mode") or "osm",
        "query": candidate.get("query") or candidate.get("source_query") or "",
        "source_query": candidate.get("source_query") or candidate.get("query") or "",
        "category": candidate.get("category") or "",
        "city": candidate.get("city") or "",
        "phone": candidate.get("phone") or source_metadata.get("phone") or "",
        "address": candidate.get("address") or source_metadata.get("address") or "",
        "postal_code": candidate.get("postal_code") or source_metadata.get("postal_code") or "",
        "maps_url": candidate.get("maps_url") or source_metadata.get("maps_url") or classification.get("google_maps_uri") or "",
        "source_metadata": {
            **source_metadata,
            "places_place_id": str(classification.get("place_id") or ""),
            "places_display_name": str(classification.get("display_name") or ""),
            "places_formatted_address": str(classification.get("formatted_address") or ""),
            "places_google_maps_uri": str(classification.get("google_maps_uri") or ""),
            "places_business_status": str(classification.get("business_status") or ""),
            "commercial_website": accepted_website or "",
            "has_commercial_website": bool(accepted_website),
        },
    }
    lead = extract_lead(
        result=result_candidate,
        category=str(candidate.get("category") or ""),
        city=str(candidate.get("city") or ""),
    )
    aligned = _validate_extracted_lead_alignment(lead=lead, eligible=eligible)
    if aligned["status"] != "accepted":
        fallback_candidate = {
            **result_candidate,
            "url": eligible["structured_identity"],
            "candidate_url": eligible["structured_identity"],
            "source_metadata": {
                **result_candidate["source_metadata"],
                "commercial_website": "",
                "has_commercial_website": False,
            },
        }
        fallback_lead = extract_lead(
            result=fallback_candidate,
            category=str(candidate.get("category") or ""),
            city=str(candidate.get("city") or ""),
        )
        fallback_notes = str(fallback_lead.get("notes") or "").strip()
        fallback_lead["notes"] = " | ".join(
            part
            for part in [
                fallback_notes,
                f"Places website evidence rejected: {aligned['reason']}",
            ]
            if part
        )
        return {
            "lead": fallback_lead,
            "website_status": "rejected",
            "website_reason": aligned["reason"],
        }
    notes = str(lead.get("notes") or "").strip()
    extra_notes = [
        f"Structured identity: {eligible['structured_identity']}",
        f"Places pilot status: matched ({classification.get('reason')})",
    ]
    lead["notes"] = " | ".join(part for part in [notes, *extra_notes] if part)
    email_evaluation = evaluate_contact_email_candidate(
        lead.get("contact_email"),
        page_website=lead.get("website"),
        company_website=lead.get("website"),
    )
    if email_evaluation["status"] != "accepted":
        lead["contact_email"] = None
        lead["notes"] = " | ".join(
            part
            for part in [
                str(lead.get("notes") or "").strip(),
                f"Recovered email rejected: {email_evaluation['reason']}",
            ]
            if part
        )
    else:
        lead["contact_email"] = email_evaluation["normalized_email"]
    return {
        "lead": lead,
        "website_status": "accepted",
        "website_reason": "accepted_website",
    }


def evaluate_place_website(raw_url: Any) -> dict[str, Any]:
    """Return accepted or rejected website evidence for a matched place."""
    text = str(raw_url or "").strip()
    if not text:
        return {"status": "missing", "reason": "no_website_uri", "normalized_website": None}

    normalized = normalize_website_candidate(text)
    parsed = urlparse(normalized)
    host = (parsed.hostname or "").strip().lower().removeprefix("www.")
    path = (parsed.path or "").strip().lower()
    combined = f"{host}{path}"
    if host in SOCIAL_WEBSITE_HOSTS:
        return {"status": "rejected", "reason": "social_only_url", "normalized_website": None}
    if host in REJECTED_WEBSITE_HOSTS:
        return {"status": "rejected", "reason": REJECTED_WEBSITE_HOSTS[host], "normalized_website": None}
    if any(marker in path for marker in REJECTED_WEBSITE_PATH_MARKERS):
        return {"status": "rejected", "reason": "directory_style_path", "normalized_website": None}
    if any(marker in combined for marker in REJECTED_WEBSITE_TEXT_MARKERS):
        return {"status": "rejected", "reason": "aggregator_style_url", "normalized_website": None}
    return {"status": "accepted", "reason": "acceptable_website", "normalized_website": normalized}


def normalize_website_candidate(raw_url: str) -> str:
    """Return a normalized website candidate URL."""
    text = str(raw_url or "").strip()
    parsed = urlparse(text if "://" in text else f"https://{text.lstrip('/')}")
    hostname = (parsed.hostname or parsed.netloc or parsed.path or "").strip().lower().rstrip(".")
    path = re.sub(r"/{2,}", "/", parsed.path or "")
    if path in {"", "/"}:
        path = ""
    else:
        path = path.rstrip("/")
    query_items = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=False) if not key.lower().startswith("utm_")]
    query = urlencode(query_items, doseq=True)
    return urlunparse(("https", hostname, path, "", query, ""))


def _validate_extracted_lead_alignment(
    *,
    lead: dict[str, Any],
    eligible: dict[str, Any],
) -> dict[str, str]:
    """Return whether fetched website evidence still aligns with the structured business."""
    lead_name_similarity = normalized_name_similarity(
        str(lead.get("company_name") or ""),
        str(eligible.get("name") or ""),
    )
    if lead_name_similarity >= 0.82:
        return {"status": "accepted", "reason": "aligned_name"}

    lead_phone = canonicalize_phone(lead.get("phone"))
    eligible_phone = canonicalize_phone(eligible.get("phone"))
    if lead_phone and eligible_phone and lead_phone == eligible_phone:
        return {"status": "accepted", "reason": "aligned_phone"}

    lead_postal = str(lead.get("postal_code") or "").strip()
    eligible_postal = str(eligible.get("postal_code") or "").strip()
    if lead_postal and eligible_postal and lead_postal == eligible_postal and lead_name_similarity >= 0.65:
        return {"status": "accepted", "reason": "aligned_name_and_postal"}

    return {"status": "rejected", "reason": "cross_entity_website_evidence"}


def resolve_places_cache_path(cache_path: Path | str | None) -> Path:
    """Return the user cache path for this narrow pilot."""
    if cache_path is not None:
        return Path(cache_path).expanduser()
    return GOOGLE_PLACES_CACHE_PATH.expanduser()


def load_places_cache(*, cache_path: Path) -> dict[str, Any]:
    """Load the local Places cache without failing on missing or invalid files."""
    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": GOOGLE_PLACES_CACHE_VERSION, "entries": {}}
    entries = payload.get("entries")
    if not isinstance(entries, dict):
        entries = {}
    return {
        "version": int(payload.get("version") or GOOGLE_PLACES_CACHE_VERSION),
        "entries": entries,
    }


def write_places_cache(*, cache: dict[str, Any], cache_path: Path) -> None:
    """Persist the local Places cache atomically."""
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = cache_path.with_suffix(cache_path.suffix + ".tmp")
    temporary_path.write_text(
        json.dumps(cache, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    temporary_path.replace(cache_path)


def get_cached_places_result(
    *,
    cache: dict[str, Any],
    cache_key: str,
    candidate: dict[str, Any],
) -> dict[str, Any] | None:
    """Return a cached lookup result when the candidate snapshot still matches."""
    entries = cache.get("entries")
    if not isinstance(entries, dict):
        return None
    entry = entries.get(cache_key)
    if not isinstance(entry, dict):
        return None
    if entry.get("candidate") != candidate:
        return None
    response_payload = entry.get("response_payload")
    if not isinstance(response_payload, dict):
        return None
    return entry


def upsert_places_cache_entry(
    *,
    cache: dict[str, Any],
    cache_key: str,
    candidate: dict[str, Any],
    response_payload: dict[str, Any],
    outcome: dict[str, Any],
) -> None:
    """Upsert one cache entry for one structured candidate."""
    entries = cache.setdefault("entries", {})
    if not isinstance(entries, dict):
        cache["entries"] = {}
        entries = cache["entries"]
    entries[cache_key] = {
        "candidate": candidate,
        "response_payload": response_payload,
        "outcome": {
            "status": outcome.get("status"),
            "reason": outcome.get("reason"),
            "website_status": outcome.get("website_status"),
            "website_reason": outcome.get("website_reason"),
            "acceptable_website": outcome.get("acceptable_website"),
        },
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "version": GOOGLE_PLACES_CACHE_VERSION,
    }


def normalized_name_similarity(left: str, right: str) -> float:
    """Return a deterministic name similarity ratio."""
    normalized_left = _normalize_name_for_match(left)
    normalized_right = _normalize_name_for_match(right)
    if not normalized_left or not normalized_right:
        return 0.0
    return SequenceMatcher(a=normalized_left, b=normalized_right).ratio()


def compute_distance_meters(
    left: tuple[float, float] | None,
    right: tuple[float, float] | None,
) -> float | None:
    """Return an approximate haversine distance in meters."""
    if left is None or right is None:
        return None

    lat1, lon1 = left
    lat2, lon2 = right
    earth_radius = 6_371_000.0
    d_lat = radians(lat2 - lat1)
    d_lon = radians(lon2 - lon1)
    a_value = sin(d_lat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(d_lon / 2) ** 2
    c_value = 2 * atan2(sqrt(a_value), sqrt(1 - a_value))
    return earth_radius * c_value


def _normalize_name_for_match(value: Any) -> str:
    normalized = re.sub(r"[^a-z0-9]+", " ", str(value or "").lower())
    return " ".join(normalized.split())


def _normalize_coordinates(value: Any) -> tuple[float, float] | None:
    if isinstance(value, dict):
        latitude = value.get("latitude")
        longitude = value.get("longitude")
    elif isinstance(value, (list, tuple)) and len(value) >= 2:
        latitude, longitude = value[0], value[1]
    else:
        return None
    try:
        return (float(latitude), float(longitude))
    except (TypeError, ValueError):
        return None
