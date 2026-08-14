"""SQLite helpers for storing and retrieving lead candidates."""

from __future__ import annotations

import base64
import binascii
import logging
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urlparse, urlunparse


ROOT_DIR = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = ROOT_DIR / "data" / "leads.db"
LOGGER = logging.getLogger(__name__)
REQUIRED_LEAD_COLUMNS = {
    "phone": "TEXT",
    "address": "TEXT",
    "postal_code": "TEXT",
    "maps_url": "TEXT",
    "source_query": "TEXT",
    "first_source_query": "TEXT",
    "last_source_query": "TEXT",
    "first_seen_at": "TEXT",
    "last_seen_at": "TEXT",
    "last_run_id": "INTEGER",
    "review_label": "TEXT",
    "domain": "TEXT",
    "is_denmark": "INTEGER",
    "is_copenhagen_like": "INTEGER",
    "likely_noise": "INTEGER",
    "is_operator": "INTEGER",
    "operator_subtype": "TEXT DEFAULT NULL",
    "lead_score": "INTEGER",
    "outreach_priority": "TEXT",
    "linkedin_url": "TEXT",
    "contact_stage": "TEXT",
    "next_action": "TEXT",
    "manual_notes": "TEXT",
    "discard_reason": "TEXT",
    "contacted_at": "TEXT",
    "replied_at": "TEXT",
    "last_outreach_at": "TEXT",
    "outreach_channel": "TEXT",
}
INDEX_DEFINITIONS = {
    "idx_leads_website": "CREATE INDEX IF NOT EXISTS idx_leads_website ON leads(website)",
    "idx_leads_source_query": "CREATE INDEX IF NOT EXISTS idx_leads_source_query ON leads(source_query)",
    "idx_leads_review_label": "CREATE INDEX IF NOT EXISTS idx_leads_review_label ON leads(review_label)",
    "idx_leads_contact_stage": "CREATE INDEX IF NOT EXISTS idx_leads_contact_stage ON leads(contact_stage)",
    "idx_leads_outreach_priority": "CREATE INDEX IF NOT EXISTS idx_leads_outreach_priority ON leads(outreach_priority)",
    "idx_hunter_runs_created_at": "CREATE INDEX IF NOT EXISTS idx_hunter_runs_created_at ON hunter_runs(created_at)",
    "idx_search_results_run_id": "CREATE INDEX IF NOT EXISTS idx_search_results_run_id ON search_results(run_id)",
    "idx_search_results_query": "CREATE INDEX IF NOT EXISTS idx_search_results_query ON search_results(query)",
    "idx_search_results_normalized_url": "CREATE INDEX IF NOT EXISTS idx_search_results_normalized_url ON search_results(normalized_url)",
    "idx_search_results_lead_id": "CREATE INDEX IF NOT EXISTS idx_search_results_lead_id ON search_results(lead_id)",
    "idx_search_results_outcome": "CREATE INDEX IF NOT EXISTS idx_search_results_outcome ON search_results(outcome)",
    "idx_outreach_events_lead_id": "CREATE INDEX IF NOT EXISTS idx_outreach_events_lead_id ON outreach_events(lead_id)",
    "idx_outreach_events_created_at": "CREATE INDEX IF NOT EXISTS idx_outreach_events_created_at ON outreach_events(created_at)",
    "ux_outreach_events_lead_event_channel_payload": (
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_outreach_events_lead_event_channel_payload "
        "ON outreach_events(lead_id, event_type, IFNULL(channel, ''), payload)"
    ),
    "idx_lead_enrichment_lead_id": "CREATE INDEX IF NOT EXISTS idx_lead_enrichment_lead_id ON lead_enrichment(lead_id)",
}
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
CANONICAL_DOMAIN_PREFIXES = {"m", "en", "da", "dk"}
REVIEW_LABEL_OPTIONS = {"good", "maybe", "bad"}
UNKNOWN_SOURCE_QUERY = "unknown_query"
CONTACT_STAGE_OPTIONS = [
    "new",
    "reviewed",
    "qualified",
    "ready_to_contact",
    "contacted",
    "discarded",
    "closed",
]
DISCARD_REASON_OPTIONS = [
    "directory_or_listing_site",
    "not_real_operator",
    "irrelevant_business_type",
    "no_local_presence",
    "no_actionable_contact",
    "content_site_only",
    "too_broad_or_unclear",
    "duplicate_or_redundant",
    "low_quality_source_artifact",
    "other",
]
...
def discard_lead(
    lead_id: int,
    reason: str,
    connection: sqlite3.Connection | None = None,
) -> bool:
    """Mark a lead as discarded with a specific reason."""
    normalized_reason = _normalize_optional_text(reason)
    if not normalized_reason:
        return False

    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)

    existing = connection.execute(
        "SELECT manual_notes FROM leads WHERE id = ?", (int(lead_id),)
    ).fetchone()
    if existing is None:
        if owns_connection:
            connection.close()
        return False

    current_notes = str(existing["manual_notes"] or "").strip()
    new_note = f"[Discarded] Reason: {normalized_reason}"
    updated_notes = f"{current_notes}\n{new_note}".strip()

    cursor = connection.execute(
        """
        UPDATE leads
        SET
            review_label = 'bad',
            contact_stage = 'discarded',
            manual_notes = ?,
            discard_reason = ?
        WHERE id = ?
        """,
        (updated_notes, normalized_reason, int(lead_id)),
    )
    connection.commit()
    updated = cursor.rowcount > 0
    if owns_connection:
        connection.close()
    return updated


def update_discard_reason(
    lead_id: int,
    reason: str,
    connection: sqlite3.Connection | None = None,
) -> bool:
    """Update discard reason for a discarded lead."""
    normalized_reason = _normalize_optional_text(reason)
    if not normalized_reason or normalized_reason not in DISCARD_REASON_OPTIONS:
        return False

    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)

    existing = connection.execute(
        "SELECT contact_stage, discard_reason FROM leads WHERE id = ?",
        (int(lead_id),),
    ).fetchone()
    if existing is None:
        if owns_connection:
            connection.close()
        return False

    current_stage = _normalize_contact_stage(existing["contact_stage"])
    if current_stage != "discarded":
        if owns_connection:
            connection.close()
        return False

    cursor = connection.execute(
        "UPDATE leads SET discard_reason = ? WHERE id = ?",
        (normalized_reason, int(lead_id)),
    )
    connection.commit()
    updated = cursor.rowcount > 0
    if owns_connection:
        connection.close()
    return updated


def restore_discarded_lead(
    lead_id: int,
    connection: sqlite3.Connection | None = None,
) -> bool:
    """Restore a discarded lead back to active review queue."""
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)

    existing = connection.execute(
        "SELECT contact_stage FROM leads WHERE id = ?",
        (int(lead_id),),
    ).fetchone()
    if existing is None:
        if owns_connection:
            connection.close()
        return False

    current_stage = _normalize_contact_stage(existing["contact_stage"])
    if current_stage != "discarded":
        if owns_connection:
            connection.close()
        return False

    cursor = connection.execute(
        """
        UPDATE leads
        SET
            review_label = NULL,
            contact_stage = 'new'
        WHERE id = ?
        """,
        (int(lead_id),),
    )
    connection.commit()
    restored = cursor.rowcount > 0
    if owns_connection:
        connection.close()
    return restored


NEXT_ACTION_OPTIONS = [
    "review_later",
    "research_more",
    "prepare_message",
    "contact_now",
    "discard",
]
OUTREACH_PRIORITY_OPTIONS = {"high", "medium", "low"}
OPERATOR_SUBTYPE_OPTIONS = {
    "hotel",
    "serviced_apartments",
    "restaurant_group",
    "coworking",
    "housing_association",
    "property_manager",
    "unknown",
}
OUTREACH_CHANNEL_OPTIONS = {"email", "linkedin", "phone", "other", "whatsapp"}
OUTREACH_EVENT_TYPES = {
    "drafted",
    "contacted",
    "followup",
    "replied",
}
SEARCH_RESULT_OUTCOMES = {
    "inserted_lead",
    "updated_lead",
    "duplicate_existing",
    "duplicate_current_run",
    "likely_noise",
    "suppressed",
    "auto_discarded",
    "extraction_failed",
    "ignored_non_company",
    "ignored_mock_source",
    "skipped_invalid",
}
NON_COMPANY_DOMAINS = {
    "facebook.com",
    "instagram.com",
    "linkedin.com",
    "wikipedia.org",
    "youtube.com",
}
CONTACT_STAGE_RANK = {label: index for index, label in enumerate(CONTACT_STAGE_OPTIONS)}
DENMARK_BACKFILL_SIGNALS = [
    "denmark",
    "danmark",
    "copenhagen",
    "københavn",
    "greater copenhagen",
]
NON_DK_BACKFILL_SIGNALS = [
    "london",
    "uk",
    "manchester",
    "usa",
    "australia",
]
BAD_SOURCE_PATTERNS = [
    "wikipedia",
    "directory",
    "listing",
    "listings",
    "city of",
    "municipality",
    "official information",
    "public information",
    "search results",
]
BAD_SOURCE_DOMAINS = {
    "bing.com",
    "wikipedia.org",
}
STRONG_SIGNAL_BACKFILL_SIGNALS = [
    "property management",
    "serviced apartment",
    "serviced apartments",
    "coliving",
    "co-living",
    "relocation",
    "short-term rental",
    "short term rental",
    "furnished apartment",
    "furnished apartments",
    "apartment operations",
    "rental management",
    "tenant support",
]


def get_connection(db_path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Return a SQLite connection configured for dictionary-style rows."""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(db_path))
    connection.row_factory = sqlite3.Row
    return connection


def init_db(connection: sqlite3.Connection | None = None) -> sqlite3.Connection:
    """Create the leads table and migrate older databases when needed."""
    connection = connection or get_connection()
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS leads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_name TEXT NOT NULL,
            website TEXT NOT NULL,
            contact_email TEXT,
            phone TEXT,
            address TEXT,
            postal_code TEXT,
            maps_url TEXT,
            contact_page TEXT,
            source TEXT NOT NULL,
            source_query TEXT,
            first_source_query TEXT,
            last_source_query TEXT,
            first_seen_at TEXT,
            last_seen_at TEXT,
            last_run_id INTEGER,
            domain TEXT,
            category TEXT NOT NULL,
            city TEXT NOT NULL,
            score REAL,
            notes TEXT,
            outreach_draft TEXT,
            status TEXT NOT NULL DEFAULT 'new',
            review_label TEXT,
            is_denmark INTEGER,
            is_copenhagen_like INTEGER,
            likely_noise INTEGER,
            is_operator INTEGER DEFAULT NULL,
            operator_subtype TEXT DEFAULT NULL,
            lead_score INTEGER,
            outreach_priority TEXT,
            linkedin_url TEXT,
            contact_stage TEXT DEFAULT 'new',
            next_action TEXT,
            manual_notes TEXT,
            discard_reason TEXT,
            contacted_at TEXT,
            replied_at TEXT,
            last_outreach_at TEXT,
            outreach_channel TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS hunter_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            category TEXT,
            city TEXT NOT NULL,
            search_mode TEXT NOT NULL,
            query_count INTEGER NOT NULL DEFAULT 0,
            query_summary TEXT,
            result_count INTEGER NOT NULL DEFAULT 0,
            processed_count INTEGER NOT NULL DEFAULT 0,
            inserted_count INTEGER NOT NULL DEFAULT 0,
            updated_count INTEGER NOT NULL DEFAULT 0,
            notes TEXT
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS search_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            query TEXT NOT NULL,
            source TEXT NOT NULL,
            rank INTEGER NOT NULL,
            title TEXT NOT NULL,
            url TEXT NOT NULL,
            normalized_url TEXT NOT NULL,
            snippet TEXT,
            domain TEXT,
            outcome TEXT,
            lead_id INTEGER,
            reason TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS outreach_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lead_id INTEGER NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            event_type TEXT NOT NULL,
            channel TEXT,
            note TEXT,
            payload TEXT NOT NULL CHECK (TRIM(payload) <> '')
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS lead_enrichment (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lead_id INTEGER NOT NULL UNIQUE,
            operator_type TEXT,
            business_summary TEXT,
            portfolio_signal INTEGER,
            portfolio_estimate_text TEXT,
            multi_location_signal INTEGER,
            maintenance_signal INTEGER,
            turnover_signal INTEGER,
            inspection_signal INTEGER,
            tenant_support_signal INTEGER,
            facilities_signal INTEGER,
            furnished_units_signal INTEGER,
            short_term_signal INTEGER,
            hospitality_signal INTEGER,
            offered_services_text TEXT,
            contactability_status TEXT,
            fit_reason TEXT,
            recommended_angle TEXT,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    _ensure_required_columns(connection)
    _ensure_indexes(connection)
    _backfill_derived_fields(connection)
    connection.commit()
    return connection


def insert_lead(
    lead: dict[str, Any], connection: sqlite3.Connection | None = None
) -> int:
    """Insert a single lead and return the new row id."""
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)
    prepared = _prepare_lead(lead)
    cursor = connection.execute(
        """
        INSERT INTO leads (
            company_name,
            website,
            contact_email,
            phone,
            address,
            postal_code,
            maps_url,
            contact_page,
            source,
            source_query,
            first_source_query,
            last_source_query,
            first_seen_at,
            last_seen_at,
            last_run_id,
            domain,
            category,
            city,
            score,
            notes,
            outreach_draft,
            status,
            review_label,
            is_denmark,
            is_copenhagen_like,
            likely_noise,
            is_operator,
            operator_subtype,
            lead_score,
            outreach_priority,
            linkedin_url,
            contact_stage,
            next_action,
            manual_notes,
            contacted_at,
            replied_at,
            last_outreach_at,
            outreach_channel
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            prepared["company_name"],
            prepared["website"],
            prepared.get("contact_email"),
            prepared.get("phone"),
            prepared.get("address"),
            prepared.get("postal_code"),
            prepared.get("maps_url"),
            prepared.get("contact_page"),
            prepared["source"],
            prepared.get("source_query"),
            prepared.get("first_source_query"),
            prepared.get("last_source_query"),
            prepared.get("first_seen_at"),
            prepared.get("last_seen_at"),
            prepared.get("last_run_id"),
            prepared.get("domain"),
            prepared["category"],
            prepared["city"],
            prepared.get("score"),
            prepared.get("notes"),
            prepared.get("outreach_draft"),
            prepared.get("status", "new"),
            prepared.get("review_label"),
            prepared.get("is_denmark"),
            prepared.get("is_copenhagen_like"),
            prepared.get("likely_noise"),
            prepared.get("is_operator"),
            prepared.get("operator_subtype"),
            prepared.get("lead_score"),
            prepared.get("outreach_priority"),
            prepared.get("linkedin_url"),
            prepared.get("contact_stage", "new"),
            prepared.get("next_action"),
            prepared.get("manual_notes"),
            prepared.get("contacted_at"),
            prepared.get("replied_at"),
            prepared.get("last_outreach_at"),
            prepared.get("outreach_channel"),
        ),
    )
    connection.commit()
    row_id = int(cursor.lastrowid)
    if owns_connection:
        connection.close()
    return row_id


def fetch_all_leads(connection: sqlite3.Connection | None = None) -> list[dict[str, Any]]:
    """Return all stored leads ordered for default review priority."""
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)
    rows = connection.execute(
        """
        SELECT
            id,
            company_name,
            website,
            contact_email,
            phone,
            address,
            postal_code,
            maps_url,
            contact_page,
            source,
            source_query,
            first_source_query,
            last_source_query,
            first_seen_at,
            last_seen_at,
            last_run_id,
            domain,
            category,
            city,
            score,
            notes,
            outreach_draft,
            status,
            review_label,
            is_denmark,
            is_copenhagen_like,
            likely_noise,
            is_operator,
            operator_subtype,
            lead_score,
            outreach_priority,
            linkedin_url,
            contact_stage,
            next_action,
            manual_notes,
            discard_reason,
            contacted_at,
            replied_at,
            last_outreach_at,
            outreach_channel,
            created_at,
            operator_type,
            contactability_status,
            business_summary,
            offered_services_text,
            recommended_angle,
            fit_reason
        FROM (
            SELECT
                leads.id,
                leads.company_name,
                leads.website,
                leads.contact_email,
                leads.phone,
                leads.address,
                leads.postal_code,
                leads.maps_url,
                leads.contact_page,
                leads.source,
                leads.source_query,
                leads.first_source_query,
                leads.last_source_query,
                leads.first_seen_at,
                leads.last_seen_at,
                leads.last_run_id,
                leads.domain,
                leads.category,
                leads.city,
                leads.score,
                leads.notes,
                leads.outreach_draft,
                leads.status,
                leads.review_label,
                leads.is_denmark,
                leads.is_copenhagen_like,
                leads.likely_noise,
                leads.is_operator,
                leads.operator_subtype,
                leads.lead_score,
                leads.outreach_priority,
                leads.linkedin_url,
                leads.contact_stage,
                leads.next_action,
                leads.manual_notes,
                leads.discard_reason,
                leads.contacted_at,
                leads.replied_at,
                leads.last_outreach_at,
                leads.outreach_channel,
                leads.created_at,
                lead_enrichment.operator_type,
                lead_enrichment.contactability_status,
                lead_enrichment.business_summary,
                lead_enrichment.offered_services_text,
                lead_enrichment.recommended_angle,
                lead_enrichment.fit_reason
            FROM leads
            LEFT JOIN lead_enrichment ON lead_enrichment.lead_id = leads.id
        )
        ORDER BY
            CASE WHEN lead_score IS NULL THEN 1 ELSE 0 END ASC,
            COALESCE(lead_score, 0) DESC,
            CASE outreach_priority
                WHEN 'high' THEN 3
                WHEN 'medium' THEN 2
                WHEN 'low' THEN 1
                ELSE 0
            END DESC,
            datetime(
                COALESCE(
                    NULLIF(TRIM(last_seen_at), ''),
                    NULLIF(TRIM(first_seen_at), ''),
                    created_at
                )
            ) DESC,
            id DESC
        """
    ).fetchall()
    results = [dict(row) for row in rows]
    if owns_connection:
        connection.close()
    return results


def fetch_distinct_values(
    column: str, connection: sqlite3.Connection | None = None
) -> list[str]:
    """Return distinct non-empty values for a supported lead column."""
    allowed_columns = {
        "category",
        "status",
        "city",
        "source_query",
        "review_label",
        "contact_stage",
        "next_action",
        "outreach_priority",
        "outreach_channel",
        "operator_subtype",
        "operator_type",
        "recommended_angle",
    }
    if column not in allowed_columns:
        raise ValueError(f"Unsupported column: {column}")

    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)
    if column in {"operator_type", "recommended_angle"}:
        rows = connection.execute(
            f"""
            SELECT DISTINCT {column}
            FROM lead_enrichment
            WHERE {column} IS NOT NULL AND TRIM({column}) <> ''
            ORDER BY {column}
            """
        ).fetchall()
    else:
        rows = connection.execute(
            f"""
            SELECT DISTINCT {column}
            FROM leads
            WHERE {column} IS NOT NULL AND TRIM({column}) <> ''
            ORDER BY {column}
            """
        ).fetchall()
    values = [str(row[0]) for row in rows]
    if owns_connection:
        connection.close()
    return values


def update_lead_status(
    lead_id: int, status: str, connection: sqlite3.Connection | None = None
) -> bool:
    """Update the status of one lead and return whether a row was changed."""
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)
    existing = connection.execute("SELECT status FROM leads WHERE id = ?", (lead_id,)).fetchone()
    if existing is None:
        if owns_connection:
            connection.close()
        return False

    normalized_status = status.strip()
    cursor = connection.execute(
        "UPDATE leads SET status = ? WHERE id = ?",
        (normalized_status, lead_id),
    )
    connection.commit()
    updated = cursor.rowcount > 0
    if owns_connection:
        connection.close()
    return updated


def update_review_label(
    lead_id: int,
    review_label: str | None,
    connection: sqlite3.Connection | None = None,
) -> bool:
    """Update the review label of one lead and return whether a row was changed."""
    normalized_label = _normalize_review_label(review_label)
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)
    existing = connection.execute("SELECT review_label FROM leads WHERE id = ?", (lead_id,)).fetchone()
    if existing is None:
        if owns_connection:
            connection.close()
        return False
    cursor = connection.execute(
        "UPDATE leads SET review_label = ? WHERE id = ?",
        (normalized_label, lead_id),
    )
    connection.commit()
    updated = cursor.rowcount > 0
    if owns_connection:
        connection.close()
    return updated


def update_lead_workflow(
    lead_id: int,
    contact_stage: str | None = None,
    next_action: str | None = None,
    manual_notes: str | None = None,
    outreach_channel: str | None = None,
    connection: sqlite3.Connection | None = None,
) -> bool:
    """Update one or more workflow fields for a lead."""
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)
    existing = connection.execute(
        """
        SELECT
            contact_stage,
            next_action,
            manual_notes,
            contacted_at,
            replied_at,
            last_outreach_at,
            outreach_channel
        FROM leads
        WHERE id = ?
        """,
        (lead_id,),
    ).fetchone()
    if existing is None:
        if owns_connection:
            connection.close()
        return False

    updates: dict[str, Any] = {}
    if contact_stage is not None:
        normalized_stage = _normalize_contact_stage(contact_stage)
        # Only mark a lead as contacted through mark_lead_contacted(),
        # which first records a real outreach event.
        if normalized_stage != "contacted":
            updates["contact_stage"] = _resolve_contact_stage_transition(
                existing_stage=existing["contact_stage"],
                requested_stage=normalized_stage,
            )
    if next_action is not None:
        updates["next_action"] = _normalize_next_action(next_action)
    if manual_notes is not None:
        updates["manual_notes"] = _normalize_manual_notes(manual_notes)
    if outreach_channel is not None:
        updates["outreach_channel"] = _normalize_outreach_channel(outreach_channel)

    if not updates:
        if owns_connection:
            connection.close()
        return False

    assignments = ", ".join(f"{column} = ?" for column in updates)
    values = list(updates.values()) + [lead_id]
    cursor = connection.execute(f"UPDATE leads SET {assignments} WHERE id = ?", values)
    connection.commit()
    updated = cursor.rowcount > 0
    if owns_connection:
        connection.close()
    return updated


def mark_lead_contacted(
    lead_id: int,
    *,
    channel: str | None = None,
    message_body: str | None = None,
    connection: sqlite3.Connection | None = None,
) -> bool:
    """Mark a lead as contacted and persist one real outreach event."""
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)

    existing = connection.execute(
        """
        SELECT
            id,
            contact_stage,
            contacted_at,
            last_outreach_at
        FROM leads
        WHERE id = ?
        """,
        (int(lead_id),),
    ).fetchone()
    if existing is None:
        if owns_connection:
            connection.close()
        return False

    if _lead_has_contact_boundary(existing, connection=connection):
        LOGGER.info("Skipped duplicate contacted lifecycle for lead_id=%s", int(lead_id))
        if owns_connection:
            connection.close()
        return False

    normalized_channel = _normalize_outreach_channel(channel)
    normalized_message = _normalize_optional_text(message_body)
    event_logged = create_outreach_event(
        int(lead_id),
        "contacted",
        channel=normalized_channel,
        note="Real outreach logged from dashboard",
        payload=normalized_message,
        connection=connection,
    )
    if not event_logged:
        if owns_connection:
            connection.close()
        return False

    timestamp = _timestamp_now()
    contacted_at = existing["contacted_at"] or timestamp

    cursor = connection.execute(
        """
        UPDATE leads
        SET
            review_label = 'good',
            contact_stage = 'contacted',
            contacted_at = ?,
            last_outreach_at = ?,
            outreach_channel = ?
        WHERE id = ?
        """,
        (
            contacted_at,
            timestamp,
            normalized_channel,
            int(lead_id),
        ),
    )
    connection.commit()
    updated = cursor.rowcount > 0
    if owns_connection:
        connection.close()
    return updated


def fetch_lead_by_website(
    website: str, connection: sqlite3.Connection | None = None
) -> dict[str, Any] | None:
    """Return the most recent lead stored for a normalized website."""
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)
    normalized_website = _normalize_website(website)
    row = connection.execute(
        """
        SELECT
            id,
            company_name,
            website,
            contact_email,
            phone,
            address,
            postal_code,
            maps_url,
            contact_page,
            source,
            source_query,
            first_source_query,
            last_source_query,
            first_seen_at,
            last_seen_at,
            last_run_id,
            domain,
            category,
            city,
            score,
            notes,
            outreach_draft,
            status,
            review_label,
            is_denmark,
            is_copenhagen_like,
            likely_noise,
            is_operator,
            operator_subtype,
            lead_score,
            outreach_priority,
            linkedin_url,
            contact_stage,
            next_action,
            manual_notes,
            contacted_at,
            replied_at,
            last_outreach_at,
            outreach_channel,
            created_at,
            operator_type,
            contactability_status,
            business_summary,
            offered_services_text,
            recommended_angle,
            fit_reason
        FROM (
            SELECT
                leads.id,
                leads.company_name,
                leads.website,
                leads.contact_email,
                leads.phone,
                leads.address,
                leads.postal_code,
                leads.maps_url,
                leads.contact_page,
                leads.source,
                leads.source_query,
                leads.first_source_query,
                leads.last_source_query,
                leads.first_seen_at,
                leads.last_seen_at,
                leads.last_run_id,
                leads.domain,
                leads.category,
                leads.city,
                leads.score,
                leads.notes,
                leads.outreach_draft,
                leads.status,
                leads.review_label,
                leads.is_denmark,
                leads.is_copenhagen_like,
                leads.likely_noise,
                leads.is_operator,
                leads.operator_subtype,
                leads.lead_score,
                leads.outreach_priority,
                leads.linkedin_url,
                leads.contact_stage,
                leads.next_action,
                leads.manual_notes,
                leads.contacted_at,
                leads.replied_at,
                leads.last_outreach_at,
                leads.outreach_channel,
                leads.created_at,
                lead_enrichment.operator_type,
                lead_enrichment.contactability_status,
                lead_enrichment.business_summary,
                lead_enrichment.offered_services_text,
                lead_enrichment.recommended_angle,
                lead_enrichment.fit_reason
            FROM leads
            LEFT JOIN lead_enrichment ON lead_enrichment.lead_id = leads.id
        )
        WHERE website = ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (normalized_website,),
    ).fetchone()
    result = dict(row) if row else None
    if owns_connection:
        connection.close()
    return result


def fetch_lead_by_domain(
    domain: str, connection: sqlite3.Connection | None = None
) -> dict[str, Any] | None:
    """Return an existing lead for the same domain with priority logic."""
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)

    normalized_domain = _normalize_domain_key(domain)
    if not normalized_domain:
        if owns_connection:
            connection.close()
        return None

    lookup_domains = sorted(_domain_lookup_candidates(normalized_domain))
    placeholders = ", ".join("?" for _ in lookup_domains)

    row = connection.execute(
        """
        SELECT
            id,
            company_name,
            website,
            contact_email,
            phone,
            address,
            postal_code,
            maps_url,
            contact_page,
            source,
            source_query,
            first_source_query,
            last_source_query,
            first_seen_at,
            last_seen_at,
            last_run_id,
            domain,
            category,
            city,
            score,
            notes,
            outreach_draft,
            status,
            review_label,
            is_denmark,
            is_copenhagen_like,
            likely_noise,
            is_operator,
            operator_subtype,
            lead_score,
            outreach_priority,
            linkedin_url,
            contact_stage,
            next_action,
            manual_notes,
            contacted_at,
            replied_at,
            last_outreach_at,
            outreach_channel,
            created_at,
            operator_type,
            contactability_status,
            business_summary,
            offered_services_text,
            recommended_angle,
            fit_reason
        FROM (
            SELECT
                leads.id,
                leads.company_name,
                leads.website,
                leads.contact_email,
                leads.phone,
                leads.address,
                leads.postal_code,
                leads.maps_url,
                leads.contact_page,
                leads.source,
                leads.source_query,
                leads.first_source_query,
                leads.last_source_query,
                leads.first_seen_at,
                leads.last_seen_at,
                leads.last_run_id,
                leads.domain,
                leads.category,
                leads.city,
                leads.score,
                leads.notes,
                leads.outreach_draft,
                leads.status,
                leads.review_label,
                leads.is_denmark,
                leads.is_copenhagen_like,
                leads.likely_noise,
                leads.is_operator,
                leads.operator_subtype,
                leads.lead_score,
                leads.outreach_priority,
                leads.linkedin_url,
                leads.contact_stage,
                leads.next_action,
                leads.manual_notes,
                leads.contacted_at,
                leads.replied_at,
                leads.last_outreach_at,
                leads.outreach_channel,
                leads.created_at,
                lead_enrichment.operator_type,
                lead_enrichment.contactability_status,
                lead_enrichment.business_summary,
                lead_enrichment.offered_services_text,
            lead_enrichment.recommended_angle,
            lead_enrichment.fit_reason
        FROM leads
        LEFT JOIN lead_enrichment ON lead_enrichment.lead_id = leads.id
            WHERE domain IN ({placeholders})
        )
        ORDER BY
            CASE WHEN contact_stage = 'contacted' THEN 0 ELSE 1 END,
            lead_score DESC,
            id DESC
        LIMIT 1
        """.format(placeholders=placeholders),
        lookup_domains,
    ).fetchone()

    result = dict(row) if row else None
    if owns_connection:
        connection.close()
    return result


def insert_or_update_lead(
    lead: dict[str, Any], connection: sqlite3.Connection | None = None
) -> tuple[str, int]:
    """Insert a new lead or update missing fields on an existing website/domain."""
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)
    prepared = _prepare_lead(lead)

    # 1. Exact website match
    existing = fetch_lead_by_website(prepared["website"], connection=connection)

    # 2. Domain match if no exact website match
    if existing is None and prepared.get("domain"):
        existing = fetch_lead_by_domain(prepared["domain"], connection=connection)

    if existing is None:
        lead_id = insert_lead(prepared, connection=connection)
        _upsert_lead_enrichment(lead_id, prepared.get("enrichment"), connection=connection)
        if owns_connection:
            connection.close()
        return ("inserted", lead_id)

    updates = _build_lead_updates(existing, prepared)
    if not updates:
        _upsert_lead_enrichment(int(existing["id"]), prepared.get("enrichment"), connection=connection)
        if owns_connection:
            connection.close()
        return ("skipped", int(existing["id"]))

    assignments = ", ".join(f"{column} = ?" for column in updates)
    values = list(updates.values()) + [existing["id"]]
    connection.execute(f"UPDATE leads SET {assignments} WHERE id = ?", values)
    connection.commit()
    _upsert_lead_enrichment(int(existing["id"]), prepared.get("enrichment"), connection=connection)
    if owns_connection:
        connection.close()
    return ("updated", int(existing["id"]))


def count_leads(connection: sqlite3.Connection | None = None) -> int:
    """Return the total number of stored leads."""
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)
    row = connection.execute("SELECT COUNT(*) AS total FROM leads").fetchone()
    total = int(row["total"]) if row else 0
    if owns_connection:
        connection.close()
    return total


def create_hunter_run(
    *,
    category: str,
    city: str,
    search_mode: str,
    query_count: int,
    query_summary: str,
    notes: str | None = None,
    connection: sqlite3.Connection | None = None,
) -> int:
    """Create one hunter run row and return its id."""
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)
    cursor = connection.execute(
        """
        INSERT INTO hunter_runs (
            category,
            city,
            search_mode,
            query_count,
            query_summary,
            notes
        )
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            category.strip(),
            city.strip(),
            search_mode.strip(),
            int(query_count),
            query_summary.strip(),
            notes.strip() if notes else None,
        ),
    )
    connection.commit()
    run_id = int(cursor.lastrowid)
    if owns_connection:
        connection.close()
    return run_id


def finalize_hunter_run(
    run_id: int,
    *,
    search_mode: str,
    result_count: int,
    processed_count: int,
    inserted_count: int,
    updated_count: int,
    notes: str | None = None,
    connection: sqlite3.Connection | None = None,
) -> bool:
    """Update the final metrics for one hunter run."""
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)
    cursor = connection.execute(
        """
        UPDATE hunter_runs
        SET search_mode = ?,
            result_count = ?,
            processed_count = ?,
            inserted_count = ?,
            updated_count = ?,
            notes = ?
        WHERE id = ?
        """,
        (
            search_mode.strip(),
            int(result_count),
            int(processed_count),
            int(inserted_count),
            int(updated_count),
            notes.strip() if notes else None,
            run_id,
        ),
    )
    connection.commit()
    updated = cursor.rowcount > 0
    if owns_connection:
        connection.close()
    return updated


def fetch_recent_hunter_runs(
    limit: int = 10, connection: sqlite3.Connection | None = None
) -> list[dict[str, Any]]:
    """Return recent hunter runs ordered from newest to oldest."""
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)
    rows = connection.execute(
        """
        SELECT
            id,
            created_at,
            category,
            city,
            search_mode,
            query_count,
            query_summary,
            result_count,
            processed_count,
            inserted_count,
            updated_count,
            notes
        FROM hunter_runs
        ORDER BY id DESC
        LIMIT ?
        """,
        (int(limit),),
    ).fetchall()
    results = [dict(row) for row in rows]
    if owns_connection:
        connection.close()
    return results


def create_search_result(
    *,
    run_id: int,
    query: str,
    source: str,
    rank: int,
    title: str,
    url: str,
    snippet: str | None = None,
    connection: sqlite3.Connection | None = None,
) -> int:
    """Persist one raw search result row and return its id."""
    normalized_url = _normalize_website(url)
    domain = _normalize_domain(None, normalized_url)
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)
    cursor = connection.execute(
        """
        INSERT INTO search_results (
            run_id,
            query,
            source,
            rank,
            title,
            url,
            normalized_url,
            snippet,
            domain
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            int(run_id),
            str(query).strip(),
            str(source).strip(),
            int(rank),
            str(title).strip(),
            str(url).strip(),
            normalized_url,
            _normalize_optional_text(snippet),
            domain,
        ),
    )
    connection.commit()
    result_id = int(cursor.lastrowid)
    if owns_connection:
        connection.close()
    return result_id


def update_search_result_outcome(
    result_id: int,
    outcome: str,
    *,
    lead_id: int | None = None,
    reason: str | None = None,
    connection: sqlite3.Connection | None = None,
) -> bool:
    """Update the outcome metadata for one persisted search result."""
    normalized_outcome = _normalize_search_result_outcome(outcome)
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)
    cursor = connection.execute(
        """
        UPDATE search_results
        SET outcome = ?,
            lead_id = ?,
            reason = ?
        WHERE id = ?
        """,
        (
            normalized_outcome,
            int(lead_id) if lead_id is not None else None,
            _normalize_optional_text(reason),
            int(result_id),
        ),
    )
    connection.commit()
    updated = cursor.rowcount > 0
    if owns_connection:
        connection.close()
    return updated


def fetch_recent_run_result_summary(
    limit: int = 8, connection: sqlite3.Connection | None = None
) -> list[dict[str, Any]]:
    """Return recent hunter runs enriched with search-result outcome counts."""
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)
    rows = connection.execute(
        """
        SELECT
            hr.id,
            hr.created_at,
            hr.city,
            hr.search_mode,
            hr.query_count,
            hr.processed_count,
            COUNT(sr.id) AS stored_results,
            SUM(CASE WHEN sr.outcome = 'inserted_lead' THEN 1 ELSE 0 END) AS inserted_leads,
            SUM(CASE WHEN sr.outcome = 'updated_lead' THEN 1 ELSE 0 END) AS updated_leads,
            SUM(CASE WHEN sr.outcome = 'duplicate_existing' THEN 1 ELSE 0 END) AS duplicate_existing,
            SUM(CASE WHEN sr.outcome = 'duplicate_current_run' THEN 1 ELSE 0 END) AS duplicate_current_run,
            SUM(CASE WHEN sr.outcome = 'likely_noise' THEN 1 ELSE 0 END) AS likely_noise,
            SUM(CASE WHEN sr.outcome = 'suppressed' THEN 1 ELSE 0 END) AS suppressed,
            SUM(CASE WHEN sr.outcome = 'extraction_failed' THEN 1 ELSE 0 END) AS extraction_failed,
            SUM(CASE WHEN sr.outcome = 'ignored_non_company' THEN 1 ELSE 0 END) AS ignored_non_company,
            SUM(CASE WHEN sr.outcome = 'skipped_invalid' THEN 1 ELSE 0 END) AS skipped_invalid
        FROM hunter_runs hr
        LEFT JOIN search_results sr ON sr.run_id = hr.id
        GROUP BY hr.id, hr.created_at, hr.city, hr.search_mode, hr.query_count, hr.processed_count
        ORDER BY hr.id DESC
        LIMIT ?
        """,
        (int(limit),),
    ).fetchall()
    results = [dict(row) for row in rows]
    if owns_connection:
        connection.close()
    return results


def fetch_query_result_intelligence(
    limit: int = 20, connection: sqlite3.Connection | None = None
) -> list[dict[str, Any]]:
    """Return per-query search-result conversion metrics."""
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)
    rows = connection.execute(
        """
        SELECT
            sr.query AS source_query,
            COUNT(*) AS total_results,
            SUM(CASE WHEN sr.outcome = 'inserted_lead' THEN 1 ELSE 0 END) AS inserted_leads,
            SUM(CASE WHEN sr.outcome = 'updated_lead' THEN 1 ELSE 0 END) AS updated_leads,
            SUM(CASE WHEN sr.outcome = 'duplicate_existing' THEN 1 ELSE 0 END) AS duplicate_existing,
            SUM(CASE WHEN sr.outcome = 'duplicate_current_run' THEN 1 ELSE 0 END) AS duplicate_current_run,
            SUM(CASE WHEN sr.outcome = 'likely_noise' THEN 1 ELSE 0 END) AS likely_noise,
            SUM(CASE WHEN sr.outcome = 'suppressed' THEN 1 ELSE 0 END) AS suppressed,
            SUM(CASE WHEN sr.outcome = 'extraction_failed' THEN 1 ELSE 0 END) AS extraction_failed,
            SUM(CASE WHEN sr.outcome = 'ignored_non_company' THEN 1 ELSE 0 END) AS ignored_non_company,
            SUM(CASE WHEN sr.outcome = 'skipped_invalid' THEN 1 ELSE 0 END) AS skipped_invalid,
            SUM(CASE WHEN leads.review_label = 'good' THEN 1 ELSE 0 END) AS good_count,
            SUM(CASE WHEN leads.review_label = 'maybe' THEN 1 ELSE 0 END) AS maybe_count,
            SUM(CASE WHEN leads.review_label = 'bad' THEN 1 ELSE 0 END) AS bad_count,
            SUM(CASE WHEN leads.contacted_at IS NOT NULL AND TRIM(leads.contacted_at) <> '' THEN 1 ELSE 0 END) AS contacted_count,
            SUM(CASE WHEN leads.replied_at IS NOT NULL AND TRIM(leads.replied_at) <> '' THEN 1 ELSE 0 END) AS replied_count
        FROM search_results sr
        LEFT JOIN leads ON leads.id = sr.lead_id
        GROUP BY sr.query
        ORDER BY
            replied_count DESC,
            contacted_count DESC,
            good_count DESC,
            inserted_leads + updated_leads DESC,
            total_results DESC,
            sr.query ASC
        LIMIT ?
        """,
        (int(limit),),
    ).fetchall()
    results = [dict(row) for row in rows]
    if owns_connection:
        connection.close()
    return results


def fetch_noisy_domain_summary(
    limit: int = 15, connection: sqlite3.Connection | None = None
) -> list[dict[str, Any]]:
    """Return domains that frequently produce low-value result outcomes."""
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)
    rows = connection.execute(
        """
        SELECT
            domain,
            COUNT(*) AS total_results,
            SUM(CASE WHEN outcome = 'likely_noise' THEN 1 ELSE 0 END) AS likely_noise,
            SUM(CASE WHEN outcome = 'suppressed' THEN 1 ELSE 0 END) AS suppressed,
            SUM(CASE WHEN outcome = 'ignored_non_company' THEN 1 ELSE 0 END) AS ignored_non_company,
            SUM(CASE WHEN outcome = 'duplicate_existing' THEN 1 ELSE 0 END) AS duplicate_existing,
            SUM(CASE WHEN outcome = 'duplicate_current_run' THEN 1 ELSE 0 END) AS duplicate_current_run,
            SUM(CASE WHEN outcome = 'inserted_lead' THEN 1 ELSE 0 END) AS inserted_leads,
            SUM(CASE WHEN outcome = 'updated_lead' THEN 1 ELSE 0 END) AS updated_leads
        FROM search_results
        WHERE domain IS NOT NULL AND TRIM(domain) <> ''
        GROUP BY domain
        HAVING likely_noise > 0 OR suppressed > 0 OR ignored_non_company > 0
        ORDER BY likely_noise DESC, suppressed DESC, ignored_non_company DESC, total_results DESC, domain ASC
        LIMIT ?
        """,
        (int(limit),),
    ).fetchall()
    results = [dict(row) for row in rows]
    if owns_connection:
        connection.close()
    return results


def create_outreach_event(
    lead_id: int,
    event_type: str,
    *,
    channel: str | None = None,
    note: str | None = None,
    payload: str | None = None,
    connection: sqlite3.Connection | None = None,
) -> bool:
    """Create one outreach event and return whether it was inserted."""
    normalized_payload = _normalize_optional_text(payload)
    if normalized_payload is None:
        LOGGER.warning(
            "Skipped outreach event insert due to empty payload (lead_id=%s, event_type=%s, channel=%s)",
            int(lead_id),
            event_type,
            channel,
        )
        return False

    normalized_type = _normalize_outreach_event_type(event_type)
    normalized_channel = _normalize_outreach_channel(channel)
    normalized_note = _normalize_optional_text(note)

    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)

    if normalized_type == "contacted":
        existing_lead = connection.execute(
            """
            SELECT
                id,
                contact_stage,
                contacted_at,
                last_outreach_at
            FROM leads
            WHERE id = ?
            """,
            (int(lead_id),),
        ).fetchone()
        if existing_lead is None:
            if owns_connection:
                connection.close()
            return False
        if _lead_has_contact_boundary(existing_lead, connection=connection):
            LOGGER.info("Skipped duplicate contacted event insert for lead_id=%s", int(lead_id))
            if owns_connection:
                connection.close()
            return False

    LOGGER.info(
        "Attempting outreach event insert (lead_id=%s, event_type=%s, channel=%s, payload_len=%s)",
        int(lead_id),
        normalized_type,
        normalized_channel,
        len(normalized_payload),
    )

    cursor = connection.execute(
        """
        INSERT OR IGNORE INTO outreach_events (
            lead_id,
            event_type,
            channel,
            note,
            payload
        )
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            int(lead_id),
            normalized_type,
            normalized_channel,
            normalized_note,
            normalized_payload,
        ),
    )
    connection.commit()
    inserted = cursor.rowcount > 0
    if inserted:
        LOGGER.info(
            "Inserted outreach event (lead_id=%s, event_type=%s, channel=%s)",
            int(lead_id),
            normalized_type,
            normalized_channel,
        )
    else:
        LOGGER.info(
            "Skipped duplicate outreach event (lead_id=%s, event_type=%s, channel=%s)",
            int(lead_id),
            normalized_type,
            normalized_channel,
        )
    if owns_connection:
        connection.close()
    return inserted


def fetch_outreach_events(
    lead_id: int,
    limit: int = 20,
    connection: sqlite3.Connection | None = None,
) -> list[dict[str, Any]]:
    """Return recent outreach events for one lead."""
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)
    rows = connection.execute(
        """
        SELECT
            id,
            lead_id,
            created_at,
            event_type,
            channel,
            note,
            payload
        FROM outreach_events
        WHERE lead_id = ?
        ORDER BY id DESC
        LIMIT ?
        """,
        (int(lead_id), int(limit)),
    ).fetchall()
    results = [dict(row) for row in rows]
    if owns_connection:
        connection.close()
    return results


def fetch_query_performance(
    limit: int = 25, connection: sqlite3.Connection | None = None
) -> list[dict[str, Any]]:
    """Return query-level lead quality and outreach metrics."""
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)
    rows = connection.execute(
        """
        SELECT
            source_query,
            COUNT(*) AS total_leads,
            SUM(CASE WHEN review_label = 'good' THEN 1 ELSE 0 END) AS good_count,
            SUM(CASE WHEN review_label = 'maybe' THEN 1 ELSE 0 END) AS maybe_count,
            SUM(CASE WHEN review_label = 'bad' THEN 1 ELSE 0 END) AS bad_count,
            SUM(CASE WHEN likely_noise = 1 THEN 1 ELSE 0 END) AS likely_noise_count,
            SUM(CASE WHEN contacted_at IS NOT NULL AND TRIM(contacted_at) <> '' THEN 1 ELSE 0 END) AS contacted_count,
            SUM(CASE WHEN replied_at IS NOT NULL AND TRIM(replied_at) <> '' THEN 1 ELSE 0 END) AS replied_count
        FROM leads
        GROUP BY source_query
        ORDER BY
            replied_count DESC,
            contacted_count DESC,
            good_count DESC,
            total_leads DESC,
            source_query ASC
        LIMIT ?
        """,
        (int(limit),),
    ).fetchall()
    results = [dict(row) for row in rows]
    if owns_connection:
        connection.close()
    return total


def fetch_domain_duplicates(
    connection: sqlite3.Connection | None = None,
) -> list[dict[str, Any]]:
    """Return groups of leads that share the same domain."""
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)

    rows = connection.execute(
        """
        SELECT
            id,
            company_name,
            domain,
            contact_stage
        FROM leads
        WHERE domain IS NOT NULL AND TRIM(domain) <> ''
        ORDER BY domain ASC, id ASC
        """
    ).fetchall()

    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        canonical_domain = _normalize_domain_key(row["domain"])
        if not canonical_domain:
            continue
        group = grouped.setdefault(
            canonical_domain,
            {
                "domain": canonical_domain,
                "ids": [],
                "company_names": [],
                "stages": [],
                "has_contacted": 0,
            },
        )
        group["ids"].append(int(row["id"]))
        company_name = str(row["company_name"] or "").strip()
        if company_name:
            group["company_names"].append(company_name)
        stage = str(row["contact_stage"] or "").strip()
        if stage:
            group["stages"].append(stage)
        if stage == "contacted":
            group["has_contacted"] = 1

    results = [
        {
            "domain": group["domain"],
            "count": len(group["ids"]),
            "ids": ", ".join(str(item) for item in group["ids"]),
            "company_names": " | ".join(group["company_names"]),
            "stages": " | ".join(group["stages"]),
            "has_contacted": group["has_contacted"],
        }
        for group in grouped.values()
        if len(group["ids"]) > 1
    ]
    results.sort(key=lambda item: (-int(item["has_contacted"]), -int(item["count"]), str(item["domain"])))
    if owns_connection:
        connection.close()
    return results


def get_exhausted_outreach_domains(
    connection: sqlite3.Connection | None = None,
) -> set[str]:
    """Return domains that are exhausted for outreach queueing."""
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)
    rows = connection.execute(
        """
        SELECT DISTINCT l.domain AS domain
        FROM leads l
        WHERE l.domain IS NOT NULL
          AND TRIM(l.domain) <> ''
          AND (
            l.contact_stage = 'contacted'
            OR (l.contacted_at IS NOT NULL AND TRIM(l.contacted_at) <> '')
            OR (l.last_outreach_at IS NOT NULL AND TRIM(l.last_outreach_at) <> '')
            OR EXISTS (
                SELECT 1
                FROM outreach_events oe
                WHERE oe.lead_id = l.id
                  AND oe.event_type IN ('contacted', 'followup', 'replied')
            )
          )
        """
    ).fetchall()
    exhausted = {
        canonical_domain
        for row in rows
        if (canonical_domain := _normalize_domain_key(row["domain"]))
    }
    if owns_connection:
        connection.close()
    return exhausted


def deduplicate_leads_by_website(
    connection: sqlite3.Connection | None = None,
) -> dict[str, int]:
    """Remove historical duplicate rows and keep one preferred row per website."""
    owns_connection = connection is None
    connection = connection or get_connection()
    init_db(connection)
    duplicate_websites = connection.execute(
        """
        SELECT website
        FROM leads
        WHERE website IS NOT NULL AND TRIM(website) <> ''
        GROUP BY website
        HAVING COUNT(*) > 1
        """
    ).fetchall()

    websites_deduplicated = 0
    rows_removed = 0

    for row in duplicate_websites:
        website = str(row["website"])
        lead_rows = connection.execute(
            """
            SELECT
                id,
                company_name,
                website,
                contact_email,
                phone,
                address,
                postal_code,
                maps_url,
                contact_page,
                source,
                source_query,
                first_source_query,
                last_source_query,
                first_seen_at,
                last_seen_at,
                last_run_id,
                domain,
                category,
                city,
                score,
                notes,
                outreach_draft,
                status,
                review_label,
                is_denmark,
                is_copenhagen_like,
                likely_noise,
                is_operator,
                operator_subtype,
                lead_score,
                outreach_priority,
                linkedin_url,
                contact_stage,
                next_action,
                manual_notes,
                contacted_at,
                replied_at,
                last_outreach_at,
                outreach_channel,
                created_at
            FROM leads
            WHERE website = ?
            ORDER BY id DESC
            """,
            (website,),
        ).fetchall()
        records = [dict(item) for item in lead_rows]
        if len(records) < 2:
            continue

        kept_record = _pick_preferred_record(records)
        merged_record = dict(kept_record)

        for record in records:
            if record["id"] == kept_record["id"]:
                continue
            updates = _build_lead_updates(merged_record, record)
            merged_record.update(updates)

        final_updates = _build_lead_updates(kept_record, merged_record)
        if final_updates:
            assignments = ", ".join(f"{column} = ?" for column in final_updates)
            values = list(final_updates.values()) + [kept_record["id"]]
            connection.execute(f"UPDATE leads SET {assignments} WHERE id = ?", values)

        duplicate_ids = [record["id"] for record in records if record["id"] != kept_record["id"]]
        if duplicate_ids:
            _merge_outreach_events_for_lead_merge(
                connection=connection,
                kept_lead_id=int(kept_record["id"]),
                duplicate_lead_ids=duplicate_ids,
            )
            placeholders = ", ".join("?" for _ in duplicate_ids)
            connection.execute(
                f"UPDATE search_results SET lead_id = ? WHERE lead_id IN ({placeholders})",
                [kept_record["id"]] + duplicate_ids,
            )
            kept_enrichment = connection.execute(
                "SELECT id FROM lead_enrichment WHERE lead_id = ? LIMIT 1",
                (kept_record["id"],),
            ).fetchone()
            if kept_enrichment is None:
                candidate_enrichment = connection.execute(
                    f"""
                    SELECT id
                    FROM lead_enrichment
                    WHERE lead_id IN ({placeholders})
                    ORDER BY updated_at DESC, id DESC
                    LIMIT 1
                    """,
                    duplicate_ids,
                ).fetchone()
                if candidate_enrichment is not None:
                    connection.execute(
                        "UPDATE lead_enrichment SET lead_id = ? WHERE id = ?",
                        (kept_record["id"], candidate_enrichment["id"]),
                    )
            connection.execute(
                f"DELETE FROM lead_enrichment WHERE lead_id IN ({placeholders})",
                duplicate_ids,
            )
        placeholders = ", ".join("?" for _ in duplicate_ids)
        connection.execute(f"DELETE FROM leads WHERE id IN ({placeholders})", duplicate_ids)

        websites_deduplicated += 1
        rows_removed += len(duplicate_ids)

    connection.commit()
    if owns_connection:
        connection.close()
    return {
        "websites_deduplicated": websites_deduplicated,
        "rows_removed": rows_removed,
    }


def _prepare_lead(lead: dict[str, Any]) -> dict[str, Any]:
    """Return a lead dictionary with normalized stored fields."""
    prepared = dict(lead)
    prepared["website"] = _normalize_website(str(prepared["website"]))
    prepared["source_query"] = _normalize_source_query(prepared.get("source_query"))
    prepared["first_source_query"] = _normalize_source_query(
        prepared.get("first_source_query") or prepared.get("source_query")
    )
    prepared["last_source_query"] = _normalize_source_query(
        prepared.get("last_source_query") or prepared.get("source_query")
    )
    prepared["last_seen_at"] = _normalize_timestamp(prepared.get("last_seen_at")) or _timestamp_now()
    prepared["first_seen_at"] = _normalize_timestamp(
        prepared.get("first_seen_at")
    ) or prepared["last_seen_at"]
    prepared["last_run_id"] = _normalize_optional_integer(prepared.get("last_run_id"))
    prepared["domain"] = _normalize_domain(prepared.get("domain"), prepared["website"])
    prepared["phone"] = _normalize_phone(prepared.get("phone"))
    prepared["address"] = _normalize_optional_text(prepared.get("address"))
    prepared["postal_code"] = _normalize_postal_code(prepared.get("postal_code"))
    prepared["maps_url"] = _normalize_optional_url(prepared.get("maps_url"))
    prepared["review_label"] = _normalize_review_label(prepared.get("review_label"))
    prepared["is_denmark"] = _normalize_optional_boolean(prepared.get("is_denmark"))
    prepared["is_copenhagen_like"] = _normalize_optional_boolean(
        prepared.get("is_copenhagen_like")
    )
    prepared["likely_noise"] = _normalize_optional_boolean(prepared.get("likely_noise"))
    prepared["is_operator"] = _normalize_optional_boolean(prepared.get("is_operator"))
    prepared["operator_subtype"] = _normalize_operator_subtype(prepared.get("operator_subtype"))
    prepared["lead_score"] = _normalize_lead_score(prepared.get("lead_score"))
    prepared["outreach_priority"] = _derive_outreach_priority_from_score(prepared["lead_score"])
    prepared["linkedin_url"] = _normalize_linkedin_url(prepared.get("linkedin_url"))
    # Contact transitions to `contacted` must go through mark_lead_contacted().
    prepared_contact_stage = _normalize_contact_stage(prepared.get("contact_stage"))
    prepared["contact_stage"] = "new" if prepared_contact_stage == "contacted" else prepared_contact_stage
    prepared["next_action"] = _normalize_next_action(prepared.get("next_action"))
    prepared["manual_notes"] = _normalize_manual_notes(prepared.get("manual_notes"))
    # Prevent setting contacted_at from ingest/update payloads.
    prepared["contacted_at"] = None
    prepared["replied_at"] = _normalize_timestamp(prepared.get("replied_at"))
    prepared["last_outreach_at"] = _normalize_timestamp(prepared.get("last_outreach_at"))
    prepared["outreach_channel"] = _normalize_outreach_channel(prepared.get("outreach_channel"))
    return prepared


def _upsert_lead_enrichment(
    lead_id: int,
    enrichment: dict[str, Any] | None,
    connection: sqlite3.Connection,
) -> None:
    """Upsert one enrichment row for a lead when enrichment payload is available."""
    if not enrichment:
        return

    prepared = _prepare_lead_enrichment(enrichment)
    lead_contact_row = connection.execute(
        """
        SELECT contact_email, phone, contact_page, linkedin_url, maps_url
        FROM leads
        WHERE id = ?
        LIMIT 1
        """,
        (int(lead_id),),
    ).fetchone()
    if lead_contact_row is not None:
        prepared["contactability_status"] = _derive_contactability_status_from_contact_fields(
            contact_email=lead_contact_row["contact_email"],
            phone=lead_contact_row["phone"],
            contact_page=lead_contact_row["contact_page"],
            linkedin_url=lead_contact_row["linkedin_url"],
            maps_url=lead_contact_row["maps_url"],
        )
    connection.execute(
        """
        INSERT INTO lead_enrichment (
            lead_id,
            operator_type,
            business_summary,
            portfolio_signal,
            portfolio_estimate_text,
            multi_location_signal,
            maintenance_signal,
            turnover_signal,
            inspection_signal,
            tenant_support_signal,
            facilities_signal,
            furnished_units_signal,
            short_term_signal,
            hospitality_signal,
            offered_services_text,
            contactability_status,
            fit_reason,
            recommended_angle,
            updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(lead_id) DO UPDATE SET
            operator_type = excluded.operator_type,
            business_summary = excluded.business_summary,
            portfolio_signal = excluded.portfolio_signal,
            portfolio_estimate_text = excluded.portfolio_estimate_text,
            multi_location_signal = excluded.multi_location_signal,
            maintenance_signal = excluded.maintenance_signal,
            turnover_signal = excluded.turnover_signal,
            inspection_signal = excluded.inspection_signal,
            tenant_support_signal = excluded.tenant_support_signal,
            facilities_signal = excluded.facilities_signal,
            furnished_units_signal = excluded.furnished_units_signal,
            short_term_signal = excluded.short_term_signal,
            hospitality_signal = excluded.hospitality_signal,
            offered_services_text = excluded.offered_services_text,
            contactability_status = excluded.contactability_status,
            fit_reason = excluded.fit_reason,
            recommended_angle = excluded.recommended_angle,
            updated_at = excluded.updated_at
        """,
        (
            int(lead_id),
            prepared.get("operator_type"),
            prepared.get("business_summary"),
            prepared.get("portfolio_signal"),
            prepared.get("portfolio_estimate_text"),
            prepared.get("multi_location_signal"),
            prepared.get("maintenance_signal"),
            prepared.get("turnover_signal"),
            prepared.get("inspection_signal"),
            prepared.get("tenant_support_signal"),
            prepared.get("facilities_signal"),
            prepared.get("furnished_units_signal"),
            prepared.get("short_term_signal"),
            prepared.get("hospitality_signal"),
            prepared.get("offered_services_text"),
            prepared.get("contactability_status"),
            prepared.get("fit_reason"),
            prepared.get("recommended_angle"),
            prepared.get("updated_at") or _timestamp_now(),
        ),
    )
    connection.commit()


def _prepare_lead_enrichment(enrichment: dict[str, Any]) -> dict[str, Any]:
    """Normalize enrichment payload before persistence."""
    prepared = dict(enrichment)
    for field in [
        "operator_type",
        "business_summary",
        "portfolio_estimate_text",
        "offered_services_text",
        "contactability_status",
        "fit_reason",
        "recommended_angle",
        "updated_at",
    ]:
        prepared[field] = _normalize_optional_text(prepared.get(field))

    for field in [
        "portfolio_signal",
        "multi_location_signal",
        "maintenance_signal",
        "turnover_signal",
        "inspection_signal",
        "tenant_support_signal",
        "facilities_signal",
        "furnished_units_signal",
        "short_term_signal",
        "hospitality_signal",
    ]:
        prepared[field] = _normalize_optional_boolean(prepared.get(field))
    return prepared


def _derive_contactability_status_from_contact_fields(
    contact_email: Any,
    phone: Any,
    contact_page: Any,
    linkedin_url: Any,
    maps_url: Any,
) -> str:
    """Return deterministic strong/medium/weak contactability from stored lead fields."""
    has_email = bool(_normalize_optional_text(contact_email))
    has_phone = bool(_normalize_phone(phone))
    has_contact_page = bool(_normalize_optional_text(contact_page))
    has_linkedin = bool(_normalize_linkedin_url(linkedin_url))

    if has_email or has_phone:
        return "strong"
    if has_contact_page or has_linkedin:
        return "medium"
    return "weak"


def _ensure_required_columns(connection: sqlite3.Connection) -> None:
    """Add required columns to older SQLite databases when missing."""
    existing_columns = set()
    for row in connection.execute("PRAGMA table_info(leads)").fetchall():
        try:
            column_name = str(row["name"])
        except (TypeError, KeyError, IndexError):
            column_name = str(row[1])
        existing_columns.add(column_name)

    for column_name, column_type in REQUIRED_LEAD_COLUMNS.items():
        if column_name in existing_columns:
            continue
        try:
            connection.execute(f"ALTER TABLE leads ADD COLUMN {column_name} {column_type}")
        except sqlite3.OperationalError as error:
            if "duplicate column name" not in str(error).lower():
                raise


def _ensure_indexes(connection: sqlite3.Connection) -> None:
    """Create read-performance indexes used by the local dashboard and upsert flow."""
    connection.execute("DROP INDEX IF EXISTS ux_outreach_events_lead_channel_payload")
    for index_name, statement in INDEX_DEFINITIONS.items():
        try:
            connection.execute(statement)
        except sqlite3.IntegrityError:
            if index_name != "ux_outreach_events_lead_event_channel_payload":
                raise
            LOGGER.warning(
                "Could not create unique outreach index due to existing duplicate rows. "
                "Run cleanup script, then apply migration."
            )


def _normalize_website(website: str) -> str:
    """Normalize a website string for lookup and persistence."""
    cleaned = _unwrap_redirect_url(str(website).strip())
    if is_structured_identity(cleaned):
        return cleaned.lower()
    parsed = urlparse(cleaned)
    if not parsed.scheme:
        parsed = urlparse(f"https://{cleaned.lstrip('/')}")

    hostname = (parsed.hostname or parsed.netloc or parsed.path).lower()
    hostname = hostname.removeprefix("www.")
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


STRUCTURED_IDENTITY_PREFIX = "structured://"


def build_structured_identity(source: str, reference: str) -> str:
    """Return a stable internal identity for structured no-website records."""
    normalized_source = str(source or "").strip().lower()
    normalized_reference = str(reference or "").strip().lower().lstrip("/")
    if not normalized_source or not normalized_reference:
        raise ValueError("Structured identity requires source and reference")
    return f"{STRUCTURED_IDENTITY_PREFIX}{normalized_source}/{normalized_reference}"


def is_structured_identity(value: Any) -> bool:
    """Return whether the value is an internal structured identity, not a public website."""
    return str(value or "").strip().lower().startswith(STRUCTURED_IDENTITY_PREFIX)


def _unwrap_redirect_url(raw_value: str) -> str:
    """Return the underlying target when a URL is wrapped in a common redirect format."""
    value = raw_value.strip()
    parsed = urlparse(value)
    if not parsed.scheme and not parsed.netloc:
        return value
    query_values = dict(parse_qsl(parsed.query, keep_blank_values=True))
    for key in REDIRECT_QUERY_KEYS:
        candidate = query_values.get(key)
        resolved = _decode_redirect_candidate(candidate)
        if resolved:
            return resolved
    return value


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


def _build_lead_updates(existing: dict[str, Any], new_lead: dict[str, Any]) -> dict[str, Any]:
    """Return explicit field updates for an existing lead."""
    updates: dict[str, Any] = {}

    existing_first_seen = _normalize_timestamp(existing.get("first_seen_at"))
    new_first_seen = _normalize_timestamp(new_lead.get("first_seen_at"))
    if existing_first_seen is None and new_first_seen is not None:
        updates["first_seen_at"] = new_first_seen

    existing_last_seen = _normalize_timestamp(existing.get("last_seen_at"))
    new_last_seen = _normalize_timestamp(new_lead.get("last_seen_at"))
    if _should_refresh_timestamp(existing_last_seen, new_last_seen):
        updates["last_seen_at"] = new_last_seen

    existing_first_source = _normalize_source_query(
        existing.get("first_source_query") or existing.get("source_query")
    )
    new_first_source = _normalize_source_query(
        new_lead.get("first_source_query") or new_lead.get("source_query")
    )
    if existing_first_source == UNKNOWN_SOURCE_QUERY and new_first_source != UNKNOWN_SOURCE_QUERY:
        updates["first_source_query"] = new_first_source
    elif existing.get("first_source_query") in (None, ""):
        updates["first_source_query"] = existing_first_source

    existing_last_source = _normalize_source_query(
        existing.get("last_source_query") or existing.get("source_query")
    )
    new_last_source = _normalize_source_query(
        new_lead.get("last_source_query") or new_lead.get("source_query")
    )
    if _should_refresh_source_query(existing_last_source, new_last_source):
        updates["last_source_query"] = new_last_source
        updates["source_query"] = new_last_source

    existing_last_run_id = _normalize_optional_integer(existing.get("last_run_id"))
    new_last_run_id = _normalize_optional_integer(new_lead.get("last_run_id"))
    if _should_refresh_integer(existing_last_run_id, new_last_run_id):
        updates["last_run_id"] = new_last_run_id

    if _should_replace_company_name(existing.get("company_name"), new_lead.get("company_name")):
        updates["company_name"] = new_lead.get("company_name")

    for field in [
        "contact_email",
        "phone",
        "address",
        "postal_code",
        "maps_url",
        "contact_page",
        "domain",
        "category",
        "city",
        "linkedin_url",
        "score",
        "outreach_draft",
    ]:
        if _should_replace(existing.get(field), new_lead.get(field)):
            updates[field] = new_lead.get(field)

    if _should_refresh_lead_score(existing.get("lead_score"), new_lead.get("lead_score")):
        updates["lead_score"] = new_lead.get("lead_score")

    score_for_priority = updates.get("lead_score", existing.get("lead_score"))
    existing_priority = _normalize_outreach_priority(existing.get("outreach_priority"))
    new_priority = _derive_outreach_priority_from_score(score_for_priority)
    if existing_priority != new_priority:
        updates["outreach_priority"] = new_priority

    if _should_refresh_source(existing.get("source"), new_lead.get("source")):
        updates["source"] = new_lead.get("source")

    merged_notes = _merge_text(existing.get("notes"), new_lead.get("notes"))
    if merged_notes != existing.get("notes"):
        updates["notes"] = merged_notes

    merged_manual_notes = _merge_manual_notes(
        existing.get("manual_notes"),
        new_lead.get("manual_notes"),
    )
    if merged_manual_notes != existing.get("manual_notes"):
        updates["manual_notes"] = merged_manual_notes

    if not existing.get("status") and new_lead.get("status"):
        updates["status"] = new_lead["status"]
    if not existing.get("review_label") and new_lead.get("review_label"):
        updates["review_label"] = new_lead["review_label"]
    if _should_refresh_contact_stage(existing.get("contact_stage"), new_lead.get("contact_stage")):
        updates["contact_stage"] = new_lead.get("contact_stage")
    if not existing.get("next_action") and new_lead.get("next_action"):
        updates["next_action"] = new_lead["next_action"]

    for field in ["is_denmark", "is_copenhagen_like", "likely_noise"]:
        new_value = new_lead.get(field)
        if _should_refresh_boolean(existing.get(field), new_value):
            updates[field] = new_value
    if _should_refresh_optional_boolean(existing.get("is_operator"), new_lead.get("is_operator")):
        updates["is_operator"] = new_lead.get("is_operator")
    if _should_refresh_operator_subtype(existing.get("operator_subtype"), new_lead.get("operator_subtype")):
        updates["operator_subtype"] = new_lead.get("operator_subtype")

    for field in [
        "replied_at",
        "last_outreach_at",
        "outreach_channel",
    ]:
        if _should_replace(existing.get(field), new_lead.get(field)):
            updates[field] = new_lead.get(field)

    return updates


def _pick_preferred_record(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Return the best record to keep among duplicate website rows."""
    return max(records, key=_record_completeness_key)


def _record_completeness_key(record: dict[str, Any]) -> tuple[int, int, int]:
    """Return a sort key that favors more complete lead rows."""
    populated_fields = 0
    total_text_length = 0

    for field in [
        "company_name",
        "contact_email",
        "phone",
        "address",
        "postal_code",
        "maps_url",
        "contact_page",
        "source",
        "source_query",
        "first_source_query",
        "last_source_query",
        "first_seen_at",
        "last_seen_at",
        "last_run_id",
        "domain",
        "category",
        "city",
        "notes",
        "outreach_draft",
        "status",
        "review_label",
        "is_denmark",
        "is_copenhagen_like",
        "likely_noise",
        "is_operator",
        "operator_subtype",
        "lead_score",
        "outreach_priority",
        "linkedin_url",
        "contact_stage",
        "next_action",
        "manual_notes",
        "contacted_at",
        "replied_at",
        "last_outreach_at",
        "outreach_channel",
    ]:
        value = record.get(field)
        if value not in (None, ""):
            populated_fields += 1
            if isinstance(value, str):
                total_text_length += len(value.strip())

    score_value = 1 if record.get("score") not in (None, "") else 0
    return (populated_fields + score_value, total_text_length, -int(record["id"]))


def _should_replace(existing_value: Any, new_value: Any) -> bool:
    """Return whether a new value should replace an existing field."""
    if new_value in (None, ""):
        return False
    if existing_value in (None, ""):
        return True
    if str(new_value).strip().lower() == UNKNOWN_SOURCE_QUERY:
        return False
    if str(existing_value).strip().lower() == UNKNOWN_SOURCE_QUERY:
        return True
    if isinstance(existing_value, str) and isinstance(new_value, str):
        return len(new_value.strip()) > len(existing_value.strip())
    return False


def _should_refresh_source(existing_source: Any, new_source: Any) -> bool:
    """Return whether the source field should be refreshed."""
    if not new_source:
        return False
    if not existing_source:
        return True
    return str(existing_source) != str(new_source)


def _should_refresh_source_query(existing_value: Any, new_value: Any) -> bool:
    """Return whether latest query provenance should be refreshed."""
    if new_value in (None, "", UNKNOWN_SOURCE_QUERY):
        return False
    if existing_value in (None, "", UNKNOWN_SOURCE_QUERY):
        return True
    return str(existing_value).strip() != str(new_value).strip()


def _merge_text(existing_value: Any, new_value: Any) -> str | None:
    """Merge two pipe-delimited text fields without duplicates."""
    values: list[str] = []
    seen: set[str] = set()

    for raw_value in [existing_value, new_value]:
        if not raw_value:
            continue
        for part in str(raw_value).split(" | "):
            normalized = part.strip()
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            values.append(normalized)

    return " | ".join(values) if values else None


def _normalize_review_label(review_label: Any) -> str | None:
    """Return a normalized review label or None."""
    if review_label in (None, ""):
        return None
    normalized = str(review_label).strip().lower()
    if normalized not in REVIEW_LABEL_OPTIONS:
        raise ValueError(f"Unsupported review label: {review_label}")
    return normalized


def _normalize_contact_stage(contact_stage: Any) -> str:
    """Return a normalized contact stage string."""
    if contact_stage in (None, ""):
        return "new"
    normalized = str(contact_stage).strip().lower()
    if normalized == "replied":
        # Keep compatibility with historical values without creating synthetic contact transitions.
        return "closed"
    if normalized not in CONTACT_STAGE_OPTIONS:
        raise ValueError(f"Unsupported contact stage: {contact_stage}")
    return normalized


def _normalize_next_action(next_action: Any) -> str | None:
    """Return a normalized next-action value or None."""
    if next_action in (None, ""):
        return None
    normalized = str(next_action).strip().lower()
    if normalized not in NEXT_ACTION_OPTIONS:
        raise ValueError(f"Unsupported next action: {next_action}")
    return normalized


def _normalize_manual_notes(manual_notes: Any) -> str | None:
    """Return normalized free-text manual notes."""
    if manual_notes in (None, ""):
        return None
    normalized = str(manual_notes).strip()
    return normalized or None


def _normalize_optional_text(value: Any) -> str | None:
    """Return normalized optional text or None."""
    if value in (None, ""):
        return None
    normalized = str(value).strip()
    return normalized or None


def _normalize_phone(value: Any) -> str | None:
    """Return normalized phone number text or None."""
    if value in (None, ""):
        return None
    normalized = re.sub(r"[^\d+]", "", str(value).strip())
    if normalized.startswith("00"):
        normalized = f"+{normalized[2:]}"
    digits = "".join(ch for ch in normalized if ch.isdigit())
    if len(digits) < 8 or len(digits) > 15:
        return None
    return normalized


def _normalize_postal_code(value: Any) -> str | None:
    """Return four-digit postal code when available."""
    if value in (None, ""):
        return None
    match = re.search(r"\b(\d{4})\b", str(value))
    return match.group(1) if match else None


def _normalize_optional_url(value: Any) -> str | None:
    """Return normalized URL text or None."""
    if value in (None, ""):
        return None
    text = str(value).strip()
    if not text:
        return None
    return _normalize_website(text)


def _normalize_source_query(source_query: Any) -> str:
    """Return a non-empty source query string."""
    if source_query in (None, ""):
        return UNKNOWN_SOURCE_QUERY
    normalized = str(source_query).strip()
    return normalized or UNKNOWN_SOURCE_QUERY


def _normalize_lead_score(value: Any) -> int | None:
    """Return a normalized integer lead score or None."""
    if value in (None, ""):
        return None
    return int(value)


def _normalize_optional_integer(value: Any) -> int | None:
    """Return a normalized integer value or None."""
    if value in (None, ""):
        return None
    return int(value)


def _normalize_operator_subtype(value: Any) -> str | None:
    """Return normalized operator subtype or None."""
    if value in (None, ""):
        return None
    normalized = str(value).strip().lower()
    if normalized not in OPERATOR_SUBTYPE_OPTIONS:
        return "unknown"
    return normalized


def _normalize_outreach_priority(value: Any) -> str | None:
    """Return a normalized priority string without deriving it from lead_score."""
    if value not in (None, ""):
        normalized = str(value).strip().lower()
        if normalized not in OUTREACH_PRIORITY_OPTIONS:
            raise ValueError(f"Unsupported outreach priority: {value}")
        return normalized
    return None


def _derive_outreach_priority_from_score(value: Any) -> str:
    """Return priority strictly derived from lead score."""
    normalized_score = _normalize_lead_score(value)
    score = normalized_score if normalized_score is not None else 0
    if score >= 16:
        return "high"
    if score >= 8:
        return "medium"
    return "low"


def _normalize_linkedin_url(value: Any) -> str | None:
    """Return a cleaned LinkedIn URL or None."""
    if value in (None, ""):
        return None
    normalized = _normalize_website(str(value))
    if "linkedin.com/" not in normalized.lower():
        return None
    return normalized


def _normalize_outreach_channel(value: Any) -> str | None:
    """Return a normalized outreach channel or None."""
    if value in (None, ""):
        return None
    normalized = str(value).strip().lower()
    if normalized not in OUTREACH_CHANNEL_OPTIONS:
        raise ValueError(f"Unsupported outreach channel: {value}")
    return normalized


def _normalize_outreach_event_type(value: Any) -> str:
    """Return a normalized outreach event type."""
    normalized = str(value or "").strip().lower()
    if normalized not in OUTREACH_EVENT_TYPES:
        raise ValueError(f"Unsupported outreach event type: {value}")
    return normalized


def _lead_has_contact_boundary(
    lead_row: sqlite3.Row | dict[str, Any],
    *,
    connection: sqlite3.Connection,
) -> bool:
    """Return whether a lead has already crossed the contact boundary."""
    lead = dict(lead_row)
    contact_stage = _normalize_contact_stage(lead.get("contact_stage"))
    if contact_stage == "contacted":
        return True

    if _normalize_timestamp(lead.get("contacted_at")) is not None:
        return True
    if _normalize_timestamp(lead.get("last_outreach_at")) is not None:
        return True

    row = connection.execute(
        """
        SELECT 1
        FROM outreach_events
        WHERE lead_id = ?
          AND event_type IN ('contacted', 'followup', 'replied')
        LIMIT 1
        """,
        (int(lead["id"]),),
    ).fetchone()
    return row is not None


def _merge_outreach_notes(existing_note: Any, incoming_note: Any) -> str | None:
    """Merge two outreach notes without dropping unique context."""
    existing_text = _normalize_optional_text(existing_note)
    incoming_text = _normalize_optional_text(incoming_note)
    if not existing_text:
        return incoming_text
    if not incoming_text:
        return existing_text
    if incoming_text == existing_text:
        return existing_text
    if incoming_text in existing_text:
        return existing_text
    if existing_text in incoming_text:
        return incoming_text
    return f"{existing_text}\n\n{incoming_text}"


def _merge_outreach_events_for_lead_merge(
    *,
    connection: sqlite3.Connection,
    kept_lead_id: int,
    duplicate_lead_ids: list[int],
) -> None:
    """Collapse outreach-event conflicts before reassigning duplicate lead rows."""
    if not duplicate_lead_ids:
        return

    placeholders = ", ".join("?" for _ in duplicate_lead_ids)
    rows = connection.execute(
        f"""
        SELECT
            id,
            lead_id,
            created_at,
            event_type,
            channel,
            note,
            payload
        FROM outreach_events
        WHERE lead_id IN ({placeholders})
        ORDER BY created_at ASC, id ASC
        """,
        duplicate_lead_ids,
    ).fetchall()

    for row in rows:
        source_id = int(row["id"])
        normalized_channel = _normalize_outreach_channel(row["channel"])
        existing = connection.execute(
            """
            SELECT id, note
            FROM outreach_events
            WHERE lead_id = ?
              AND event_type = ?
              AND IFNULL(channel, '') = ?
              AND payload = ?
            ORDER BY id ASC
            LIMIT 1
            """,
            (
                int(kept_lead_id),
                str(row["event_type"]),
                normalized_channel or "",
                str(row["payload"]),
            ),
        ).fetchone()

        if existing is not None:
            merged_note = _merge_outreach_notes(existing["note"], row["note"])
            if merged_note != existing["note"]:
                connection.execute(
                    "UPDATE outreach_events SET note = ? WHERE id = ?",
                    (merged_note, int(existing["id"])),
                )
            connection.execute("DELETE FROM outreach_events WHERE id = ?", (source_id,))
            continue

        connection.execute(
            "UPDATE outreach_events SET lead_id = ? WHERE id = ?",
            (int(kept_lead_id), source_id),
        )


def _normalize_search_result_outcome(value: Any) -> str:
    """Return a normalized search-result outcome."""
    normalized = str(value or "").strip().lower()
    if normalized not in SEARCH_RESULT_OUTCOMES:
        raise ValueError(f"Unsupported search result outcome: {value}")
    return normalized


def _normalize_timestamp(value: Any) -> str | None:
    """Return a normalized timestamp string or None."""
    if value in (None, ""):
        return None
    normalized = str(value).strip()
    return normalized or None


def _should_refresh_contact_stage(existing_value: Any, new_value: Any) -> bool:
    """Return whether a contact stage should move forward."""
    if not new_value:
        return False
    if not existing_value:
        return True
    existing_stage = _normalize_contact_stage(existing_value)
    new_stage = _normalize_contact_stage(new_value)
    if new_stage == "contacted":
        # Contacted is only set by mark_lead_contacted() after a real outreach event.
        return False
    return CONTACT_STAGE_RANK[new_stage] > CONTACT_STAGE_RANK[existing_stage]


def _resolve_contact_stage_transition(existing_stage: Any, requested_stage: str) -> str:
    """Return a safe stage transition while keeping post-contact workflow bounded."""
    current = _normalize_contact_stage(existing_stage)
    if requested_stage == current:
        return current
    if current == "contacted" and requested_stage != "closed":
        return "contacted"
    if current == "closed":
        return "closed"
    return requested_stage


def _merge_manual_notes(existing_value: Any, new_value: Any) -> str | None:
    """Merge manual notes conservatively when duplicate rows are combined."""
    existing_text = _normalize_manual_notes(existing_value)
    new_text = _normalize_manual_notes(new_value)
    if not existing_text:
        return new_text
    if not new_text or new_text == existing_text:
        return existing_text
    return f"{existing_text}\n\n{new_text}"


def _normalize_domain(domain: Any, website: str) -> str:
    """Return a normalized domain for storage."""
    candidate = domain if domain not in (None, "") else website
    return _normalize_domain_key(candidate)


def _normalize_domain_key(value: Any) -> str:
    """Return a canonical domain key for storage, lookup, and exhaustion checks."""
    if value in (None, ""):
        return ""

    text = str(value).strip().lower()
    if not text:
        return ""
    if is_structured_identity(text):
        return ""

    parsed = urlparse(text if "://" in text else f"https://{text.lstrip('/')}")
    host = (parsed.hostname or parsed.netloc or parsed.path or "").strip().lower().rstrip(".")
    if not host:
        return ""

    if host.startswith("www."):
        host = host.removeprefix("www.")

    labels = [label for label in host.split(".") if label]
    if len(labels) == 3 and labels[0] in CANONICAL_DOMAIN_PREFIXES:
        host = ".".join(labels[1:])

    return host


def _domain_lookup_candidates(domain: Any) -> set[str]:
    """Return safe exact-match candidates for a canonical domain key."""
    canonical = _normalize_domain_key(domain)
    if not canonical:
        return set()

    candidates = {canonical, f"www.{canonical}"}
    for prefix in CANONICAL_DOMAIN_PREFIXES:
        candidates.add(f"{prefix}.{canonical}")
    return candidates


def _normalize_optional_boolean(value: Any) -> int | None:
    """Return an SQLite-friendly boolean value or None."""
    if value in (None, ""):
        return None
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"0", "false", "no"}:
            return 0
        if normalized in {"1", "true", "yes"}:
            return 1
    return 1 if bool(value) else 0


def _should_refresh_boolean(existing_value: Any, new_value: Any) -> bool:
    """Return whether a boolean field should be updated."""
    if new_value in (None, ""):
        return False
    if existing_value in (None, ""):
        return True
    return int(bool(new_value)) > int(bool(existing_value))


def _should_refresh_optional_boolean(existing_value: Any, new_value: Any) -> bool:
    """Return whether an optional boolean should be updated when explicitly provided."""
    if new_value in (None, ""):
        return False
    if existing_value in (None, ""):
        return True
    return int(bool(new_value)) != int(bool(existing_value))


def _should_refresh_operator_subtype(existing_value: Any, new_value: Any) -> bool:
    """Return whether stored operator subtype should be updated."""
    normalized_new = _normalize_operator_subtype(new_value)
    if normalized_new is None:
        return False
    normalized_existing = _normalize_operator_subtype(existing_value)
    if normalized_existing is None:
        return True
    if normalized_existing == normalized_new:
        return False
    # Prefer replacing placeholder unknown with a concrete subtype.
    if normalized_existing == "unknown" and normalized_new != "unknown":
        return True
    return normalized_existing != normalized_new


def _should_refresh_lead_score(existing_value: Any, new_value: Any) -> bool:
    """Return whether a stored lead score should be replaced."""
    if new_value in (None, ""):
        return False
    if existing_value in (None, ""):
        return True
    return int(new_value) != int(existing_value)


def _should_refresh_integer(existing_value: Any, new_value: Any) -> bool:
    """Return whether a stored integer should be replaced."""
    if new_value is None:
        return False
    if existing_value is None:
        return True
    return int(new_value) != int(existing_value)


def _should_refresh_timestamp(existing_value: Any, new_value: Any) -> bool:
    """Return whether the new timestamp is a better latest-seen value."""
    if new_value in (None, ""):
        return False
    if existing_value in (None, ""):
        return True
    return str(new_value) > str(existing_value)


def _should_replace_company_name(existing_value: Any, new_value: Any) -> bool:
    """Return whether a cleaned company name should replace an existing one."""
    if new_value in (None, ""):
        return False
    if existing_value in (None, ""):
        return True
    existing_text = str(existing_value).strip()
    new_text = str(new_value).strip()
    if existing_text == new_text:
        return False
    if _looks_like_seo_title(existing_text) and not _looks_like_seo_title(new_text):
        return True
    if not _looks_like_seo_title(new_text):
        return len(new_text) > len(existing_text)
    return False


def _looks_like_seo_title(value: str) -> bool:
    """Return whether a company name looks more like SEO copy than a company name."""
    lowered = value.lower()
    return any(token in value for token in ["|", " - ", ":"]) or any(
        signal in lowered
        for signal in ["best ", "guide", "tips", "london", "uk", "manchester", "usa", "australia"]
    ) or len(value.split()) > 8


def _backfill_derived_fields(connection: sqlite3.Connection) -> None:
    """Backfill stored derived fields for older lead rows."""
    rows = connection.execute(
        """
        SELECT
            id,
            website,
            company_name,
            contact_email,
            contact_page,
            notes,
            city,
            source_query,
            first_source_query,
            last_source_query,
            first_seen_at,
            last_seen_at,
            last_run_id,
            domain,
            review_label,
            is_denmark,
            is_copenhagen_like,
            likely_noise,
            is_operator,
            operator_subtype,
            lead_score,
            outreach_priority,
            contact_stage,
            created_at
        FROM leads
        """
    ).fetchall()

    for row in rows:
        existing = dict(row)
        updates: dict[str, Any] = {}

        normalized_website = _normalize_website(str(existing["website"]))
        if existing.get("website") != normalized_website:
            updates["website"] = normalized_website

        normalized_source_query = _normalize_source_query(existing.get("source_query"))
        if existing.get("source_query") != normalized_source_query:
            updates["source_query"] = normalized_source_query

        normalized_first_source_query = _normalize_source_query(
            existing.get("first_source_query") or normalized_source_query
        )
        if existing.get("first_source_query") != normalized_first_source_query:
            updates["first_source_query"] = normalized_first_source_query

        normalized_last_source_query = _normalize_source_query(
            existing.get("last_source_query") or normalized_source_query
        )
        if existing.get("last_source_query") != normalized_last_source_query:
            updates["last_source_query"] = normalized_last_source_query

        normalized_first_seen_at = _normalize_timestamp(
            existing.get("first_seen_at") or existing.get("created_at")
        )
        if existing.get("first_seen_at") != normalized_first_seen_at:
            updates["first_seen_at"] = normalized_first_seen_at

        normalized_last_seen_at = _normalize_timestamp(
            existing.get("last_seen_at") or existing.get("created_at")
        )
        if existing.get("last_seen_at") != normalized_last_seen_at:
            updates["last_seen_at"] = normalized_last_seen_at

        normalized_domain = _normalize_domain(existing.get("domain"), normalized_website)
        if existing.get("domain") != normalized_domain:
            updates["domain"] = normalized_domain

        combined_text = " ".join(
            str(existing.get(field) or "")
            for field in [
                "company_name",
                "notes",
                "city",
                "source_query",
                "website",
                "domain",
            ]
        ).lower()

        is_denmark = existing.get("is_denmark")
        if is_denmark in (None, ""):
            is_denmark = int(
                normalized_domain.endswith(".dk")
                or any(signal in combined_text for signal in DENMARK_BACKFILL_SIGNALS)
            )
            updates["is_denmark"] = is_denmark

        is_copenhagen_like = existing.get("is_copenhagen_like")
        if is_copenhagen_like in (None, ""):
            is_copenhagen_like = int(
                any(signal in combined_text for signal in ["copenhagen", "københavn", "greater copenhagen"])
            )
            updates["is_copenhagen_like"] = is_copenhagen_like

        likely_noise = existing.get("likely_noise")
        if likely_noise in (None, ""):
            likely_noise = int(_looks_like_bad_source(combined_text, normalized_domain, normalized_website))
            updates["likely_noise"] = likely_noise

        normalized_stage = _normalize_contact_stage(existing.get("contact_stage"))
        if existing.get("contact_stage") != normalized_stage:
            updates["contact_stage"] = normalized_stage

        existing_score = existing.get("lead_score")
        is_operator = int(existing.get("is_operator") or 0) == 1
        has_operator_subtype = str(existing.get("operator_subtype") or "").strip().lower() not in {"", "unknown"}
        if existing_score not in (None, "") and is_operator and has_operator_subtype:
            derived_score = int(existing_score)
        else:
            derived_score = _calculate_backfill_lead_score(
                domain=normalized_domain,
                source_query=normalized_source_query,
                review_label=existing.get("review_label"),
                is_denmark=is_denmark,
                is_copenhagen_like=is_copenhagen_like,
                likely_noise=likely_noise,
                contact_email=existing.get("contact_email"),
                contact_page=existing.get("contact_page"),
                notes=existing.get("notes"),
                combined_text=combined_text,
                website=normalized_website,
            )
        if existing.get("lead_score") in (None, "") or int(existing["lead_score"]) != derived_score:
            updates["lead_score"] = derived_score

        derived_priority = _derive_outreach_priority_from_score(
            updates.get("lead_score", existing.get("lead_score"))
        )
        existing_priority = _normalize_outreach_priority(existing.get("outreach_priority"))
        if existing_priority != derived_priority:
            updates["outreach_priority"] = derived_priority

        if not updates:
            continue

        assignments = ", ".join(f"{column} = ?" for column in updates)
        values = list(updates.values()) + [existing["id"]]
        connection.execute(f"UPDATE leads SET {assignments} WHERE id = ?", values)


def _looks_like_bad_source(text: str, domain: str, website: str) -> bool:
    """Return whether a lead looks like a bad or non-company source."""
    lowered = f"{text} {domain} {website}".lower()
    return domain in BAD_SOURCE_DOMAINS or any(pattern in lowered for pattern in BAD_SOURCE_PATTERNS)


def _calculate_backfill_lead_score(
    domain: str,
    source_query: str,
    review_label: Any,
    is_denmark: Any,
    is_copenhagen_like: Any,
    likely_noise: Any,
    contact_email: Any,
    contact_page: Any,
    notes: Any,
    combined_text: str,
    website: str,
) -> int:
    """Return a simple local lead score for migrated rows."""
    score = 0
    lowered_notes = str(notes or "").lower()
    lowered_text = str(combined_text or "").lower()

    if domain.endswith(".dk"):
        score += 3
    if bool(is_copenhagen_like):
        score += 3
    if bool(is_denmark):
        score += 1
    if contact_email not in (None, ""):
        score += 2
    if contact_page not in (None, ""):
        score += 1
    if any(
        signal in lowered_notes or signal in lowered_text
        for signal in STRONG_SIGNAL_BACKFILL_SIGNALS
    ):
        score += 2
    if source_query == UNKNOWN_SOURCE_QUERY:
        score -= 1
    if bool(likely_noise):
        score -= 4
    if any(signal in lowered_text for signal in NON_DK_BACKFILL_SIGNALS):
        score -= 3
    if _looks_like_bad_source(lowered_text, domain, website):
        score -= 4

    normalized_review = _normalize_review_label(review_label)
    if normalized_review == "good":
        score += 2
    elif normalized_review == "bad":
        score -= 4

    return max(score, 0)


def _timestamp_now() -> str:
    """Return an ISO-like local timestamp string for workflow tracking."""
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
