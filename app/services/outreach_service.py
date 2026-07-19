"""Local outreach draft helpers for qualified lead candidates."""

from __future__ import annotations

from typing import Any


def generate_email_draft(lead: dict[str, Any]) -> str:
    """Return a short email draft for a qualified lead."""
    company_name = _company_name(lead)
    intro = _intro_line(lead, company_name)
    service_line = _service_line(lead)
    note_line = _manual_note_line(lead)

    parts = [
        "Hello,",
        "",
        intro,
        service_line,
        note_line,
        "If this is relevant for your operations, I would be happy to connect.",
        "",
        "Best,",
        "Alex",
        "Example Services",
    ]
    return "\n".join(part for part in parts if part is not None)


def generate_linkedin_draft(lead: dict[str, Any]) -> str:
    """Return a short LinkedIn draft for a qualified lead."""
    company_name = _company_name(lead)
    intro = _intro_line(lead, company_name)
    service_line = _service_line(lead, short=True)
    note_line = _manual_note_line(lead, short=True)

    parts = [
        "Hi,",
        "",
        intro,
        service_line,
        note_line,
        "Would be great to connect if this is relevant for your operations.",
        "",
        "Alex",
    ]
    return "\n".join(part for part in parts if part is not None)


def _company_name(lead: dict[str, Any]) -> str:
    """Return a readable company name for outreach."""
    return str(lead.get("company_name") or "your company").strip()


def _intro_line(lead: dict[str, Any], company_name: str) -> str:
    """Return the intro line adapted to the lead source."""
    source_query = str(lead.get("source_query") or "").strip().lower()
    category = str(lead.get("category") or "").strip().replace("_", " ")
    if source_query and source_query != "unknown_query":
        return f"I came across {company_name} while researching {category or 'property operators'} in Copenhagen."
    return f"I came across {company_name} while researching property operators in Copenhagen."


def _service_line(lead: dict[str, Any], short: bool = False) -> str:
    """Return the core Example Services positioning line."""
    category = str(lead.get("category") or "").strip()
    support_line = _category_support_line(category)
    if short:
        return f"I run Example Services, helping {support_line}."
    return f"At Example Services we support {support_line}."


def _category_support_line(category: str) -> str:
    """Return a short category-adapted support description."""
    mapping = {
        "property_managers": "property managers with on-site maintenance, installations, and apartment operations support",
        "short_term_rental_operators": "short-term rental operators with apartment maintenance, repairs, and turnover support",
        "relocation_companies": "relocation and housing operators with practical apartment setup and maintenance support",
        "serviced_apartments_coliving": "serviced apartment and coliving operators with maintenance and operational support",
        "rental_agencies": "rental operators with apartment maintenance, installations, and tenant-ready support",
    }
    return mapping.get(
        category,
        "property managers and rental operators with on-site maintenance, installations, and operational support for apartments",
    )


def _manual_note_line(lead: dict[str, Any], short: bool = False) -> str | None:
    """Return a subtle line based on manual review notes when useful."""
    manual_notes = str(lead.get("manual_notes") or "").strip()
    if not manual_notes:
        return None

    cleaned = manual_notes.splitlines()[0].strip(" -")
    if not cleaned:
        return None
    if len(cleaned) > 90:
        cleaned = cleaned[:87].rstrip() + "..."

    if short:
        return f"I noticed your team may be relevant for {cleaned.lower()}."
    return f"I noticed your team may be relevant for {cleaned.lower()}."
