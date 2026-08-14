"""Build and persist a compact dashboard snapshot for external consumers."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from app.db.database import ROOT_DIR, init_db, is_structured_identity

EXPORT_DIR = ROOT_DIR / "data" / "exports"
EXPORT_TMP_PATH = EXPORT_DIR / "dashboard_summary.tmp.json"
EXPORT_PATH = EXPORT_DIR / "dashboard_summary.json"


def _safe_int(value: Any) -> int:
    """Return an integer fallback for aggregate values."""
    return int(value) if value is not None else 0


def _fetch_latest_run(connection: Any) -> dict[str, Any] | None:
    """Return the latest hunter run row."""
    row = connection.execute(
        """
        SELECT
            id,
            created_at,
            category,
            city,
            search_mode,
            query_count,
            result_count,
            processed_count,
            inserted_count,
            updated_count,
            notes
        FROM hunter_runs
        ORDER BY id DESC
        LIMIT 1
        """
    ).fetchone()
    return dict(row) if row else None


def _fetch_status_counts(connection: Any) -> dict[str, int]:
    """Return lead counts grouped by status."""
    rows = connection.execute(
        """
        SELECT status, COUNT(*) AS total
        FROM leads
        GROUP BY status
        """
    ).fetchall()
    return {str(row["status"]): _safe_int(row["total"]) for row in rows if row["status"] is not None}


def _fetch_stage_counts(connection: Any) -> dict[str, int]:
    """Return lead counts grouped by contact stage."""
    rows = connection.execute(
        """
        SELECT contact_stage, COUNT(*) AS total
        FROM leads
        GROUP BY contact_stage
        """
    ).fetchall()
    return {
        str(row["contact_stage"]): _safe_int(row["total"])
        for row in rows
        if row["contact_stage"] is not None
    }


def _fetch_summary_counts(connection: Any) -> dict[str, int]:
    """Return high-level lead totals derived from persisted columns."""
    row = connection.execute(
        """
        SELECT
            COUNT(*) AS total_leads,
            SUM(CASE WHEN review_label = 'good' THEN 1 ELSE 0 END) AS good_count,
            SUM(CASE WHEN review_label = 'maybe' THEN 1 ELSE 0 END) AS maybe_count,
            SUM(CASE WHEN review_label = 'bad' THEN 1 ELSE 0 END) AS bad_count,
            SUM(CASE WHEN likely_noise = 1 THEN 1 ELSE 0 END) AS likely_noise_count,
            SUM(CASE WHEN contacted_at IS NOT NULL AND TRIM(contacted_at) <> '' THEN 1 ELSE 0 END) AS contacted_count,
            SUM(CASE WHEN replied_at IS NOT NULL AND TRIM(replied_at) <> '' THEN 1 ELSE 0 END) AS replied_count
        FROM leads
        """
    ).fetchone()
    if row is None:
        return {
            "total_leads": 0,
            "good_count": 0,
            "maybe_count": 0,
            "bad_count": 0,
            "likely_noise_count": 0,
            "contacted_count": 0,
            "replied_count": 0,
        }
    return {
        "total_leads": _safe_int(row["total_leads"]),
        "good_count": _safe_int(row["good_count"]),
        "maybe_count": _safe_int(row["maybe_count"]),
        "bad_count": _safe_int(row["bad_count"]),
        "likely_noise_count": _safe_int(row["likely_noise_count"]),
        "contacted_count": _safe_int(row["contacted_count"]),
        "replied_count": _safe_int(row["replied_count"]),
    }


def _fetch_source_db_updated_at(connection: Any) -> str | None:
    """Return newest created_at timestamp across core tables."""
    row = connection.execute(
        """
        SELECT MAX(ts) AS max_ts
        FROM (
            SELECT MAX(created_at) AS ts FROM leads
            UNION ALL
            SELECT MAX(created_at) AS ts FROM hunter_runs
            UNION ALL
            SELECT MAX(created_at) AS ts FROM search_results
            UNION ALL
            SELECT MAX(created_at) AS ts FROM outreach_events
        )
        """
    ).fetchone()
    return str(row["max_ts"]) if row and row["max_ts"] else None


def _fetch_top_leads(connection: Any, limit: int = 10) -> list[dict[str, Any]]:
    """Return top leads for dashboard preview ordered by real persisted priority fields."""
    rows = connection.execute(
        """
        SELECT
            id,
            company_name,
            website,
            domain,
            source,
            category,
            city,
            contact_email,
            phone,
            address,
            status,
            likely_noise,
            review_label,
            contact_stage,
            outreach_priority,
            lead_score,
            score,
            last_seen_at,
            created_at,
            last_run_id
        FROM leads
        ORDER BY
            COALESCE(likely_noise, 0) ASC,
            COALESCE(lead_score, -1) DESC,
            COALESCE(score, -1) DESC,
            COALESCE(last_seen_at, '') DESC,
            id DESC
        LIMIT ?
        """,
        (int(limit),),
    ).fetchall()
    return [dict(row) for row in rows]


def _normalize_top_lead(row: dict[str, Any]) -> dict[str, Any]:
    website = "" if is_structured_identity(row.get("website")) else row.get("website")
    domain = "" if is_structured_identity(row.get("website")) else row.get("domain")
    return {
        "name": row.get("company_name"),
        "commercial_website": website,
        "commercial_domain": domain,
        "discovery_source": row.get("source"),
        "category": row.get("category"),
        "contact_email": row.get("contact_email") or "",
        "phone": row.get("phone") or "",
        "address": row.get("address") or "",
        "priority": row.get("outreach_priority"),
        "score": row.get("lead_score") if row.get("lead_score") is not None else row.get("score"),
        "likely_noise": bool(row.get("likely_noise")),
        "status": row.get("status"),
        "city": row.get("city"),
    }


def _build_warnings(latest_run: dict[str, Any] | None, stage_counts: dict[str, int]) -> list[str]:
    warnings: list[str] = []
    if latest_run is None:
        warnings.append("no hunter_runs found")
    if "ready_for_outreach" not in stage_counts:
        warnings.append("ready_for_outreach not present in contact_stage")
    if "drafted" not in stage_counts:
        warnings.append("drafted not present in contact_stage")
    return warnings


def build_dashboard_summary() -> dict[str, Any]:
    """Build a read-only JSON summary for downstream dashboard consumption."""
    connection = init_db()
    try:
        latest_run = _fetch_latest_run(connection)
        summary_counts = _fetch_summary_counts(connection)
        status_counts = _fetch_status_counts(connection)
        stage_counts = _fetch_stage_counts(connection)
        warnings = _build_warnings(latest_run, stage_counts)

        return {
            "schema_version": 1,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "source_run_id": int(latest_run["id"]) if latest_run else None,
            "source_db_updated_at": _fetch_source_db_updated_at(connection),
            "status": "ok",
            "summary": {
                "total_leads": summary_counts["total_leads"],
                "new_leads": status_counts.get("new", 0),
                "qualified_leads": summary_counts["good_count"],
                "ready_for_outreach": stage_counts.get("ready_for_outreach", 0),
                "likely_noise": summary_counts["likely_noise_count"],
                "needs_review": summary_counts["maybe_count"],
            },
            "pipeline_counts": {
                "discovered": summary_counts["total_leads"],
                "reviewed": summary_counts["good_count"] + summary_counts["maybe_count"],
                "qualified": summary_counts["good_count"],
                "ready_for_outreach": stage_counts.get("ready_for_outreach", 0),
                "drafted": stage_counts.get("drafted", 0),
                "ignored": summary_counts["bad_count"],
            },
            "latest_run": {
                "run_id": int(latest_run["id"]) if latest_run else None,
                "city": latest_run["city"] if latest_run else None,
                "search_mode": latest_run["search_mode"] if latest_run else None,
                "processed_results": _safe_int(latest_run["processed_count"]) if latest_run else 0,
                "inserted_leads": _safe_int(latest_run["inserted_count"]) if latest_run else 0,
                "updated_leads": _safe_int(latest_run["updated_count"]) if latest_run else 0,
                "likely_noise": 0,
                "extraction_failed": 0,
                "finished_at": latest_run["created_at"] if latest_run else None,
            },
            "top_leads": [_normalize_top_lead(row) for row in _fetch_top_leads(connection, limit=10)],
            "warnings": warnings,
        }
    finally:
        connection.close()


def write_dashboard_summary() -> None:
    """Write snapshot JSON atomically to the exports directory."""
    summary = build_dashboard_summary()
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    with EXPORT_TMP_PATH.open("w", encoding="utf-8") as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    EXPORT_TMP_PATH.replace(EXPORT_PATH)


if __name__ == "__main__":
    write_dashboard_summary()
