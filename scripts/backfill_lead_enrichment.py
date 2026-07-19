"""Backfill lead_enrichment rows from stored lead websites."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.db.database import fetch_all_leads, init_db, insert_or_update_lead
from app.services.extract_service import extract_lead_from_url


def main() -> None:
    """Re-run extraction for existing leads and refresh enrichment rows."""
    parser = argparse.ArgumentParser(description="Backfill lead_enrichment from stored lead websites.")
    parser.add_argument("--limit", type=int, default=0, help="Maximum number of leads to process (0 = all).")
    args = parser.parse_args()

    connection = init_db()
    leads = fetch_all_leads(connection=connection)
    if args.limit and args.limit > 0:
        leads = leads[: args.limit]

    attempted = 0
    updated = 0
    failed = 0

    for lead in leads:
        website = str(lead.get("website") or "").strip()
        if not website:
            continue
        attempted += 1
        try:
            extracted = extract_lead_from_url(
                website,
                source_query=str(lead.get("source_query") or ""),
                category=str(lead.get("category") or ""),
                city=str(lead.get("city") or "Copenhagen"),
            )
            extracted["last_run_id"] = lead.get("last_run_id")
            insert_or_update_lead(extracted, connection=connection)
            updated += 1
        except Exception:
            failed += 1

    connection.close()
    print(
        f"Backfill complete: attempted={attempted} updated={updated} failed={failed}"
    )


if __name__ == "__main__":
    main()
