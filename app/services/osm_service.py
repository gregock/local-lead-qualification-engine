"""OpenStreetMap discovery for structured local businesses."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

try:
    import requests
except ImportError:  # pragma: no cover - runtime fallback
    requests = None

from app.db.database import build_structured_identity, is_structured_identity
from app.services.search_service import normalize_discovery_candidate


OSM_SOURCE = "openstreetmap"
OSM_DISCOVERY_MODE = "osm"
DEFAULT_OVERPASS_URL = "https://overpass-api.de/api/interpreter"
DEFAULT_CACHE_TTL_SECONDS = 24 * 60 * 60
OSM_OBJECT_BASE_URL = "https://www.openstreetmap.org"
DEFAULT_EXAMPLE_BBOX = (40.70, -74.03, 40.75, -73.96)
BLOCKED_WEBSITE_HOSTS = {
    "facebook.com",
    "instagram.com",
    "linkedin.com",
    "tiktok.com",
    "twitter.com",
    "x.com",
    "youtube.com",
}

FOOD_AMENITIES = {"restaurant", "cafe", "bar", "pub", "fast_food", "food_court"}
HEALTH_AMENITIES = {"clinic", "doctors", "dentist", "pharmacy", "veterinary"}
EDUCATION_AMENITIES = {"school", "college", "university", "kindergarten", "language_school"}
EVENT_AMENITIES = {"events_venue", "conference_centre", "community_centre", "arts_centre", "theatre", "cinema"}
HOTEL_TOURISM_TYPES = {"hotel", "hostel", "guest_house", "motel", "apartment"}
FITNESS_LEISURE_TYPES = {"fitness_centre", "sports_centre", "dance", "bowling_alley"}
HOME_SHOWROOM_SHOPS = {"furniture", "interior_decoration", "lighting", "houseware", "kitchen", "bathroom_furnishing", "curtain", "blinds", "bed", "carpet"}


class OSMUnavailableError(RuntimeError):
    """Raised when the public OSM discovery path cannot complete."""


def classify_osm_category(tags: dict[str, Any]) -> str | None:
    """Map OSM tags onto the public repository category set."""
    shop = _tag(tags, "shop")
    amenity = _tag(tags, "amenity")
    tourism = _tag(tags, "tourism")
    leisure = _tag(tags, "leisure")
    healthcare = _tag(tags, "healthcare")
    office = _tag(tags, "office")

    if tourism in HOTEL_TOURISM_TYPES:
        return "hotel"
    if amenity in FOOD_AMENITIES:
        return "restaurant_group"
    if leisure in FITNESS_LEISURE_TYPES:
        return "fitness"
    if healthcare or amenity in HEALTH_AMENITIES:
        return "clinic"
    if amenity in EDUCATION_AMENITIES:
        return "education"
    if amenity in EVENT_AMENITIES:
        return "event_venue"
    if office == "coworking":
        return "coworking"
    if shop:
        return "retail_chain"

    return None


def extract_osm_website(tags: dict[str, Any]) -> str | None:
    """Return a normalized non-social commercial website candidate."""
    candidate = _extract_osm_website_candidate(tags)
    if candidate is None or _is_blocked_website(candidate):
        return None
    return candidate


def normalize_osm_element(
    element: dict[str, Any],
    *,
    city: str = "Example City",
) -> dict[str, Any] | None:
    """Convert one OSM element into the shared discovery-candidate contract."""
    tags = element.get("tags")
    if not isinstance(tags, dict):
        return None

    name = str(tags.get("name") or "").strip()
    if not name:
        return None

    category = classify_osm_category(tags)
    if not category:
        return None

    website = extract_osm_website(tags)

    source_query = _source_query(tags)
    coordinates = _extract_osm_coordinates(element)
    address = _extract_osm_address(tags)
    maps_url = _extract_osm_maps_url(element)
    phone = _extract_osm_phone(tags)
    postal_code = _extract_osm_postal_code(tags)
    family = _category_family(tags)

    osm_ref = _osm_ref(element)
    if not website and not _supports_no_website_candidate(
        osm_ref=osm_ref,
        category=category,
        coordinates=coordinates,
        address=address,
        phone=phone,
        maps_url=maps_url,
    ):
        return None

    candidate_url = website or build_structured_identity(OSM_SOURCE, osm_ref)
    candidate = normalize_discovery_candidate(
        source=OSM_SOURCE,
        discovery_mode=OSM_DISCOVERY_MODE,
        title=name,
        url=candidate_url,
        snippet=_build_snippet(tags, family=family),
        query=source_query,
        category=category,
        city=city,
        source_metadata={
            "origin": "openstreetmap",
            "osm_type": str(element.get("type") or "").strip().lower(),
            "osm_id": int(element["id"]) if str(element.get("id") or "").strip().isdigit() else element.get("id"),
            "osm_ref": _osm_ref(element),
            "tag_summary": _tag_summary(tags),
            "phone": phone or "",
            "address": address or "",
            "postal_code": postal_code or "",
            "maps_url": maps_url or "",
            "coordinates": list(coordinates) if coordinates else [],
            "category_family": family,
            "commercial_website": website or "",
            "has_commercial_website": bool(website),
        },
    )
    if candidate is None:
        return None

    candidate["phone"] = phone or ""
    candidate["address"] = address or ""
    candidate["postal_code"] = postal_code or ""
    candidate["maps_url"] = maps_url or ""
    return candidate


def normalize_osm_payload(
    payload: dict[str, Any],
    *,
    city: str = "Example City",
    categories: list[str] | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Normalize, dedupe, sort, and batch an Overpass payload."""
    raw_elements = payload.get("elements")
    if not isinstance(raw_elements, list):
        raise OSMUnavailableError("osm_unusable_payload")

    selected_categories = {
        str(category).strip().lower()
        for category in (categories or [])
        if str(category).strip()
    }
    stats = {
        "total_elements": len(raw_elements),
        "classified_elements": 0,
        "category_filtered": 0,
        "with_website": 0,
        "without_website": 0,
        "skipped_without_website": 0,
        "blocked_social_websites": 0,
        "duplicate_domains": 0,
        "available_results": 0,
        "normalized_results": 0,
    }

    deduplicated: list[dict[str, Any]] = []
    seen_domains: set[str] = set()

    for element in raw_elements:
        if not isinstance(element, dict):
            continue
        tags = element.get("tags")
        if not isinstance(tags, dict):
            continue

        category = classify_osm_category(tags)
        if not category:
            continue
        stats["classified_elements"] += 1

        if selected_categories and category not in selected_categories:
            stats["category_filtered"] += 1
            continue

        raw_website = _extract_osm_website_candidate(tags)
        if raw_website and _is_blocked_website(raw_website):
            stats["blocked_social_websites"] += 1
            continue
        result = normalize_osm_element(element, city=city)
        if result is None:
            if not raw_website:
                stats["skipped_without_website"] += 1
            continue

        if raw_website:
            stats["with_website"] += 1
        else:
            stats["without_website"] += 1
        dedupe_key = _result_dedupe_key(result)
        if not dedupe_key:
            continue
        if dedupe_key in seen_domains:
            stats["duplicate_domains"] += 1
            continue
        seen_domains.add(dedupe_key)
        deduplicated.append(result)

    ordered = _balance_results_by_category(deduplicated)
    stats["available_results"] = len(ordered)

    normalized_offset = max(0, int(offset))
    if limit is None:
        results = ordered[normalized_offset:]
    else:
        results = ordered[normalized_offset : normalized_offset + max(0, int(limit))]
    stats["normalized_results"] = len(results)
    return results, stats


def build_overpass_query(
    bbox: tuple[float, float, float, float] = DEFAULT_EXAMPLE_BBOX,
) -> str:
    """Return a compact Overpass query for public structured-business discovery."""
    south, west, north, east = bbox
    box = f"{south},{west},{north},{east}"
    food = "|".join(sorted(FOOD_AMENITIES))
    health = "|".join(sorted(HEALTH_AMENITIES))
    education = "|".join(sorted(EDUCATION_AMENITIES))
    events = "|".join(sorted(EVENT_AMENITIES))
    hotels = "|".join(sorted(HOTEL_TOURISM_TYPES))
    fitness = "|".join(sorted(FITNESS_LEISURE_TYPES))

    return f"""
[out:json][timeout:60];
(
  nwr["name"]["shop"]({box});
  nwr["name"]["amenity"~"^({food})$"]({box});
  nwr["name"]["amenity"~"^({health})$"]({box});
  nwr["name"]["amenity"~"^({education})$"]({box});
  nwr["name"]["amenity"~"^({events})$"]({box});
  nwr["name"]["tourism"~"^({hotels})$"]({box});
  nwr["name"]["leisure"~"^({fitness})$"]({box});
  nwr["name"]["healthcare"]({box});
  nwr["name"]["office"="coworking"]({box});
);
out center tags;
""".strip()


def fetch_osm_payload(
    *,
    bbox: tuple[float, float, float, float] = DEFAULT_EXAMPLE_BBOX,
    timeout: int = 75,
    use_cache: bool = True,
    force_refresh: bool = False,
    cache_path: Path | str | None = None,
    cache_ttl_seconds: int | None = None,
    http_post: Any | None = None,
) -> dict[str, Any]:
    """Return an Overpass payload, preferring cached data and falling back to stale cache."""
    resolved_cache_path = _resolve_cache_path(cache_path)
    ttl_seconds = _resolve_cache_ttl(cache_ttl_seconds)
    stale_cached = _read_cached_payload(resolved_cache_path, ttl_seconds=-1) if use_cache else None

    if use_cache and not force_refresh:
        cached = _read_cached_payload(resolved_cache_path, ttl_seconds=ttl_seconds)
        if cached is not None:
            return cached

    post = http_post or (requests.post if requests is not None else None)
    if post is None:
        if stale_cached is not None:
            return stale_cached
        raise OSMUnavailableError("osm_requests_dependency_missing")

    overpass_url = str(os.getenv("OVERPASS_API_URL") or DEFAULT_OVERPASS_URL).strip()

    try:
        response = post(
            overpass_url,
            data={"data": build_overpass_query(bbox)},
            headers={"User-Agent": "local-lead-qualification-engine/portfolio-osm"},
            timeout=timeout,
        )
        response.raise_for_status()
        payload = response.json()
    except Exception as error:  # pragma: no cover - failure path covered by tests via fakes
        if stale_cached is not None:
            return stale_cached
        error_name = error.__class__.__name__
        raise OSMUnavailableError(f"osm_request_failed:{error_name}") from error

    if not isinstance(payload, dict) or not isinstance(payload.get("elements"), list):
        if stale_cached is not None:
            return stale_cached
        raise OSMUnavailableError("osm_unusable_payload")

    if use_cache:
        _write_cached_payload(resolved_cache_path, payload)

    return payload


def search_osm_businesses(
    *,
    city: str = "Example City",
    categories: list[str] | None = None,
    bbox: tuple[float, float, float, float] | None = DEFAULT_EXAMPLE_BBOX,
    limit: int | None = None,
    offset: int = 0,
    force_refresh: bool = False,
    cache_path: Path | str | None = None,
    cache_ttl_seconds: int | None = None,
    http_post: Any | None = None,
) -> dict[str, Any]:
    """Discover structured businesses from OpenStreetMap."""
    payload = fetch_osm_payload(
        bbox=bbox or DEFAULT_EXAMPLE_BBOX,
        force_refresh=force_refresh,
        cache_path=cache_path,
        cache_ttl_seconds=cache_ttl_seconds,
        http_post=http_post,
    )
    results, stats = normalize_osm_payload(
        payload,
        city=city,
        categories=categories,
        limit=limit,
        offset=offset,
    )
    return {
        "mode_used": OSM_DISCOVERY_MODE,
        "results": results,
        "stats": stats,
    }


def _balance_results_by_category(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for result in results:
        category = str(result.get("category") or "unknown").strip().lower()
        grouped.setdefault(category, []).append(result)

    for rows in grouped.values():
        rows.sort(
            key=lambda item: (
                str(item.get("candidate_name") or item.get("title") or "").lower(),
                str(item.get("candidate_url") or item.get("url") or "").lower(),
            )
        )

    ordered_categories = sorted(grouped)
    balanced: list[dict[str, Any]] = []
    index = 0
    while True:
        added = False
        for category in ordered_categories:
            rows = grouped[category]
            if index >= len(rows):
                continue
            balanced.append(rows[index])
            added = True
        if not added:
            break
        index += 1
    return balanced


def _extract_osm_website_candidate(tags: dict[str, Any]) -> str | None:
    for key in ("website", "contact:website", "url", "contact:url"):
        raw_value = str(tags.get(key) or "").strip()
        if not raw_value:
            continue
        candidate = raw_value.split(";", 1)[0].strip()
        if not candidate:
            continue
        if not candidate.startswith(("http://", "https://")):
            candidate = f"https://{candidate}"
        parsed = urlparse(candidate)
        if not parsed.hostname:
            continue
        return candidate
    return None


def _extract_osm_phone(tags: dict[str, Any]) -> str | None:
    for key in ("phone", "contact:phone"):
        value = str(tags.get(key) or "").strip()
        if value:
            return value.split(";", 1)[0].strip()
    return None


def _extract_osm_postal_code(tags: dict[str, Any]) -> str | None:
    value = str(tags.get("addr:postcode") or "").strip()
    return value or None


def _extract_osm_address(tags: dict[str, Any]) -> str | None:
    street = str(tags.get("addr:street") or "").strip()
    house_number = str(tags.get("addr:housenumber") or "").strip()
    postcode = str(tags.get("addr:postcode") or "").strip()
    city = str(tags.get("addr:city") or "").strip()

    line_one = " ".join(part for part in [street, house_number] if part).strip()
    line_two = " ".join(part for part in [postcode, city] if part).strip()
    parts = [part for part in [line_one, line_two] if part]
    return ", ".join(parts) if parts else None


def _extract_osm_maps_url(element: dict[str, Any]) -> str | None:
    coordinates = _extract_osm_coordinates(element)
    if coordinates is None:
        return None
    latitude, longitude = coordinates
    return f"{OSM_OBJECT_BASE_URL}/?mlat={latitude}&mlon={longitude}#map=19/{latitude}/{longitude}"


def _extract_osm_coordinates(element: dict[str, Any]) -> tuple[float, float] | None:
    latitude = element.get("lat")
    longitude = element.get("lon")
    if latitude is None or longitude is None:
        center = element.get("center")
        if isinstance(center, dict):
            latitude = center.get("lat")
            longitude = center.get("lon")
    try:
        if latitude is None or longitude is None:
            return None
        return (float(latitude), float(longitude))
    except (TypeError, ValueError):
        return None


def _resolve_cache_path(cache_path: Path | str | None) -> Path:
    if cache_path is not None:
        return Path(cache_path).expanduser()

    configured = str(os.getenv("OSM_CACHE_PATH") or "").strip()
    if configured:
        return Path(configured).expanduser()

    xdg_home = str(os.getenv("XDG_CACHE_HOME") or "").strip()
    if xdg_home:
        base = Path(xdg_home).expanduser()
    else:
        base = Path.home() / ".cache"

    return base / "local-lead-qualification-engine" / "osm-structured-businesses.json"


def _resolve_cache_ttl(cache_ttl_seconds: int | None) -> int:
    if cache_ttl_seconds is not None:
        return max(0, int(cache_ttl_seconds))

    configured = str(os.getenv("OSM_CACHE_TTL_SECONDS") or "").strip()
    if configured:
        try:
            return max(0, int(configured))
        except ValueError:
            pass
    return DEFAULT_CACHE_TTL_SECONDS


def _read_cached_payload(cache_path: Path, *, ttl_seconds: int) -> dict[str, Any] | None:
    try:
        stat = cache_path.stat()
    except OSError:
        return None

    if ttl_seconds >= 0:
        age_seconds = time.time() - stat.st_mtime
        if age_seconds > ttl_seconds:
            return None

    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

    if not isinstance(payload, dict) or not isinstance(payload.get("elements"), list):
        return None
    return payload


def _write_cached_payload(cache_path: Path, payload: dict[str, Any]) -> None:
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = cache_path.with_suffix(cache_path.suffix + ".tmp")
        temporary_path.write_text(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        temporary_path.replace(cache_path)
    except OSError:
        return


def _tag(tags: dict[str, Any], key: str) -> str:
    return str(tags.get(key) or "").strip().lower()


def _source_query(tags: dict[str, Any]) -> str:
    for key in ("shop", "amenity", "tourism", "leisure", "healthcare", "office"):
        value = _tag(tags, key)
        if value:
            return f"osm:{key}={value}"
    return "osm:structured_business"


def _tag_summary(tags: dict[str, Any]) -> dict[str, str]:
    summary: dict[str, str] = {}
    for key in ("shop", "amenity", "tourism", "leisure", "healthcare", "office"):
        value = _tag(tags, key)
        if value:
            summary[key] = value
    return summary


def _osm_ref(element: dict[str, Any]) -> str:
    element_type = str(element.get("type") or "").strip().lower()
    element_id = str(element.get("id") or "").strip()
    return f"{element_type}/{element_id}" if element_type and element_id else ""


def _build_snippet(tags: dict[str, Any], *, family: str) -> str:
    context_by_family = {
        "hospitality": "hospitality operator with recurring guest operations",
        "fitness": "physical-space operator with recurring member operations",
        "healthcare": "healthcare operator with recurring appointments and facility operations",
        "education": "education operator with recurring classes and site operations",
        "venue": "venue operator with recurring guest and event operations",
        "workspace": "managed workspace operator with recurring member operations",
        "home_showroom": "physical showroom operator with recurring site operations",
        "retail": "physical retail operator with recurring customer-facing operations",
        "structured_business": "physical-business operator with recurring site operations",
    }
    summary = _tag_summary(tags)
    detail = ", ".join(f"{key}={value}" for key, value in summary.items())
    context = context_by_family.get(family, context_by_family["structured_business"])
    if detail:
        return f"OpenStreetMap structured business: {family}; {context}; {detail}"
    return f"OpenStreetMap structured business: {family}; {context}"


def _category_family(tags: dict[str, Any]) -> str:
    shop = _tag(tags, "shop")
    amenity = _tag(tags, "amenity")
    tourism = _tag(tags, "tourism")
    leisure = _tag(tags, "leisure")
    healthcare = _tag(tags, "healthcare")
    office = _tag(tags, "office")

    if tourism in HOTEL_TOURISM_TYPES or amenity in FOOD_AMENITIES:
        return "hospitality"
    if leisure in FITNESS_LEISURE_TYPES:
        return "fitness"
    if healthcare or amenity in HEALTH_AMENITIES:
        return "healthcare"
    if amenity in EDUCATION_AMENITIES:
        return "education"
    if amenity in EVENT_AMENITIES:
        return "venue"
    if office == "coworking":
        return "workspace"
    if shop in HOME_SHOWROOM_SHOPS:
        return "home_showroom"
    if shop:
        return "retail"
    return "structured_business"


def _is_blocked_website(url: str) -> bool:
    host = _website_domain_key(url)
    if not host:
        return True
    return any(host == blocked or host.endswith(f".{blocked}") for blocked in BLOCKED_WEBSITE_HOSTS)


def _supports_no_website_candidate(
    *,
    osm_ref: str,
    category: str | None,
    coordinates: tuple[float, float] | None,
    address: str | None,
    phone: str | None,
    maps_url: str | None,
) -> bool:
    return bool(
        osm_ref
        and category
        and (coordinates is not None or address or phone or maps_url)
    )


def _result_dedupe_key(result: dict[str, Any]) -> str:
    candidate_url = str(result.get("candidate_url") or result.get("url") or "").strip().lower()
    if is_structured_identity(candidate_url):
        return candidate_url
    return _website_domain_key(candidate_url)


def _website_domain_key(url: str) -> str:
    host = (urlparse(str(url or "").strip()).hostname or "").lower().removeprefix("www.")
    return host
