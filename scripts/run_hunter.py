"""Run the lead hunter locally."""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.agents.lead_hunter import LeadHunter
from app.db.database import get_connection, init_db
from app.services.osm_service import DEFAULT_EXAMPLE_BBOX
from app.services.search_service import SEARCH_MODE_OPTIONS, SearchUnavailableError


def _format_subtype_summary(summary: dict[str, object]) -> list[str]:
    """Return formatted subtype metric lines for CLI output."""
    queries = summary.get("queries_executed_by_subtype") or {}
    results = summary.get("results_by_subtype") or {}
    inserted = summary.get("inserted_by_subtype") or {}
    suppressed = summary.get("suppressed_by_subtype") or {}
    discarded = summary.get("discarded_by_subtype") or {}
    insert_rate = summary.get("insert_rate_by_subtype") or {}
    suppression_rate = summary.get("suppression_rate_by_subtype") or {}

    subtype_keys = sorted(
        {
            *queries.keys(),
            *results.keys(),
            *inserted.keys(),
            *suppressed.keys(),
            *discarded.keys(),
        }
    )
    if not subtype_keys:
        return []

    lines = ["Subtype metrics:"]
    for subtype in subtype_keys:
        lines.append(
            (
                f"  - {subtype}: "
                f"queries={int(queries.get(subtype, 0))}, "
                f"results={int(results.get(subtype, 0))}, "
                f"inserted={int(inserted.get(subtype, 0))}, "
                f"suppressed={int(suppressed.get(subtype, 0))}, "
                f"discarded={int(discarded.get(subtype, 0))}, "
                f"insert_rate={insert_rate.get(subtype, '0.0%')}, "
                f"suppression_rate={suppression_rate.get(subtype, '0.0%')}"
            )
        )
    return lines


def _format_top_query_metrics(summary: dict[str, object], key: str, label: str) -> list[str]:
    """Return formatted top-query metrics lines for CLI output."""
    top_rows = summary.get(key) or []
    if not isinstance(top_rows, list) or not top_rows:
        return []
    lines = [label]
    for row in top_rows:
        if not isinstance(row, dict):
            continue
        query = str(row.get("query") or "")
        subtype = str(row.get("operator_subtype") or row.get("category") or "unknown")
        metric_key = "inserted" if "inserted" in key else ("likely_noise" if "likely_noise" in key else "duplicate_current_run")
        metric_value = int(row.get(metric_key) or 0)
        novelty_rate = float(row.get("novelty_rate") or 0.0)
        lines.append(
            (
                f"  - [{subtype}] {query}: {metric_key}={metric_value}, "
                f"raw={int(row.get('raw_results_count') or 0)}, "
                f"unique_domains={int(row.get('unique_domains_processed') or 0)}, "
                f"novelty={novelty_rate:.2f}"
            )
        )
    return lines


def _positive_int(value: str) -> int:
    """Return a parsed positive integer for CLI flags."""
    try:
        parsed = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a positive integer") from error
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return parsed


def _non_negative_int(value: str) -> int:
    """Return a parsed non-negative integer for future source-specific batch controls."""
    try:
        parsed = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a non-negative integer") from error
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be a non-negative integer")
    return parsed


def _bbox_value(value: str) -> tuple[float, float, float, float]:
    """Return a parsed bbox tuple in south,west,north,east order."""
    parts = [part.strip() for part in str(value).split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("must contain four comma-separated numbers: south,west,north,east")
    try:
        south, west, north, east = (float(part) for part in parts)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must contain four comma-separated numbers: south,west,north,east") from error
    if south >= north:
        raise argparse.ArgumentTypeError("south must be less than north")
    if west >= east:
        raise argparse.ArgumentTypeError("west must be less than east")
    return (south, west, north, east)


def open_hunter_connection(
    *,
    dry_run: bool,
    db_path: str | None = None,
) -> sqlite3.Connection:
    """Return the real DB connection or an isolated in-memory clone."""
    if db_path:
        source = get_connection(db_path)
        init_db(source)
    else:
        source = init_db()

    if not dry_run:
        return source

    clone = sqlite3.connect(":memory:")
    clone.row_factory = sqlite3.Row

    try:
        source.backup(clone)
    finally:
        source.close()

    return clone


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Return parsed CLI arguments for the local lead hunter runner."""
    parser = argparse.ArgumentParser(description="Run the lead hunter locally.")
    parser.add_argument(
        "--search-mode",
        default="auto",
        choices=SEARCH_MODE_OPTIONS,
        help="Search mode to request (default: auto).",
    )
    parser.add_argument(
        "--max-queries",
        type=_positive_int,
        default=None,
        help="Optional cap on number of discovery queries executed.",
    )
    parser.add_argument(
        "--max-results-per-query",
        type=_positive_int,
        default=None,
        help="Optional cap on number of search results fetched per query.",
    )
    parser.add_argument(
        "--db",
        default=None,
        help="Optional SQLite path for the local run.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "Run against an in-memory clone of the selected database. "
            "Discovery and extraction still execute, but database writes are not persisted."
        ),
    )
    parser.add_argument(
        "--structured-result-limit",
        type=_positive_int,
        default=None,
        help="Optional limit for structured discovery candidates in --search-mode osm.",
    )
    parser.add_argument(
        "--structured-result-offset",
        type=_non_negative_int,
        default=0,
        help="Optional offset for structured discovery candidates in --search-mode osm.",
    )
    parser.add_argument(
        "--structured-bbox",
        type=_bbox_value,
        default=DEFAULT_EXAMPLE_BBOX,
        help="Bounding box for structured OSM discovery as south,west,north,east.",
    )
    parser.epilog = "Recommended controlled validation: python scripts/run_hunter.py --max-queries 40 --max-results-per-query 10"
    return parser.parse_args(argv)


def main() -> None:
    """Initialize the database, run the hunter, and print a short summary."""
    args = parse_args()

    connection = open_hunter_connection(
        dry_run=args.dry_run,
        db_path=args.db,
    )
    hunter = LeadHunter(connection)
    run_kwargs: dict[str, object] = {"search_mode": args.search_mode, "dry_run": args.dry_run}
    if args.max_queries is not None:
        run_kwargs["max_queries"] = args.max_queries
    if args.max_results_per_query is not None:
        run_kwargs["limit_per_query"] = args.max_results_per_query
    if args.search_mode == "osm":
        run_kwargs["candidate_limit"] = args.structured_result_limit
        run_kwargs["candidate_offset"] = args.structured_result_offset
        run_kwargs["structured_bbox"] = args.structured_bbox
    try:
        summary = hunter.run(**run_kwargs)
    except SearchUnavailableError as error:
        print("Local Lead Qualification Engine")
        print(f"Requested search mode: {args.search_mode}")
        print("Search mode used: search_unavailable")
        print(f"Failure reason: {error}")
        print(f"Provider attempts: {', '.join(error.attempts) if error.attempts else 'none'}")
        connection.close()
        raise SystemExit(2)

    print("Local Lead Qualification Engine")
    print(f"Dry run: {'yes' if args.dry_run else 'no'}")
    print(f"Requested search mode: {summary['requested_search_mode']}")
    print(f"Search mode used: {summary['search_mode']}")
    print(f"Search modes used: {', '.join(summary['search_modes_used']) or 'none'}")
    print(f"Sources used: {', '.join(summary.get('result_sources_used', [])) or 'none'}")
    print(f"Run ID: {summary['run_id']}")
    print(f"City: {summary['city']}")
    print(f"Categories: {len(summary['categories'])}")
    print(f"Queries: {summary['queries_count']}")
    print(f"Processed results: {summary['processed_results']}")
    print(f"Inserted leads: {summary['inserted_leads']}")
    print(f"Updated leads: {summary['updated_leads']}")
    print(f"Skipped duplicates: {summary['skipped_duplicates']}")
    print(f"Duplicate existing: {summary.get('duplicate_existing', summary['skipped_duplicates'])}")
    print(f"Duplicate current run: {summary.get('duplicate_current_run', 0)}")
    print(f"Likely noise results: {summary['likely_noise_results']}")
    print(f"Suppressed results: {summary.get('suppressed_results', 0)}")
    print(f"Suppressed media: {summary.get('suppressed_media', 0)}")
    print(f"Suppressed marketplace: {summary.get('suppressed_marketplace', 0)}")
    print(f"Suppressed fm provider: {summary.get('suppressed_fm_provider', 0)}")
    print(f"Suppressed advisor: {summary.get('suppressed_advisor', 0)}")
    print(f"Suppressed wrong geo: {summary.get('suppressed_wrong_geo', 0)}")
    print(f"Suppressed other: {summary.get('suppressed_other', 0)}")
    print(f"Auto-discarded results: {summary.get('auto_discarded_results', 0)}")
    print(f"Auto-discarded marketplace: {summary.get('auto_discarded_marketplace', 0)}")
    print(f"Auto-discarded media: {summary.get('auto_discarded_media', 0)}")
    print(f"Auto-discarded geo: {summary.get('auto_discarded_geo', 0)}")
    print(f"Auto-discarded fm: {summary.get('auto_discarded_fm', 0)}")
    print(f"Auto-discarded gov: {summary.get('auto_discarded_gov', 0)}")
    print(f"Ignored non-company results: {summary['ignored_non_company_results']}")
    print(f"Extraction failures: {summary['extraction_failed_results']}")
    print(f"Total leads in database: {summary['total_leads_in_database']}")
    print(f"Persisted changes: {'no' if args.dry_run else 'yes'}")
    for line in _format_subtype_summary(summary):
        print(line)
    for line in _format_top_query_metrics(summary, "top_queries_by_inserted", "Top queries by inserted:"):
        print(line)
    for line in _format_top_query_metrics(
        summary,
        "top_queries_by_duplicate_current_run",
        "Top queries by duplicate_current_run:",
    ):
        print(line)
    for line in _format_top_query_metrics(summary, "top_queries_by_likely_noise", "Top queries by likely_noise:"):
        print(line)

    connection.close()


if __name__ == "__main__":
    main()
