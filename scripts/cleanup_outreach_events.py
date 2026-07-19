"""One-time cleanup for outreach_events integrity.

Usage:
  python scripts/cleanup_outreach_events.py
  python scripts/cleanup_outreach_events.py --db data/leads.db
"""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = ROOT_DIR / "data" / "leads.db"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Cleanup outreach_events bad rows and duplicates.")
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH), help="Path to SQLite database file.")
    return parser.parse_args()


def fetch_count(connection: sqlite3.Connection, query: str) -> int:
    row = connection.execute(query).fetchone()
    return int(row[0]) if row else 0


def main() -> int:
    args = parse_args()
    db_path = Path(args.db).expanduser().resolve()

    if not db_path.exists():
        raise FileNotFoundError(f"Database not found: {db_path}")

    connection = sqlite3.connect(db_path)
    try:
        connection.execute("BEGIN")

        empty_before = fetch_count(
            connection,
            "SELECT COUNT(*) FROM outreach_events WHERE payload IS NULL OR TRIM(payload) = ''",
        )
        connection.execute(
            "DELETE FROM outreach_events WHERE payload IS NULL OR TRIM(payload) = ''"
        )

        connection.execute(
            """
            UPDATE outreach_events
            SET payload = TRIM(payload)
            WHERE payload IS NOT NULL AND payload <> TRIM(payload)
            """
        )

        duplicate_before = fetch_count(
            connection,
            """
            SELECT COUNT(*)
            FROM outreach_events AS duplicate
            JOIN (
                SELECT
                    lead_id,
                    event_type,
                    COALESCE(channel, '') AS channel_key,
                    payload,
                    MIN(id) AS keep_id,
                    COUNT(*) AS total_rows
                FROM outreach_events
                WHERE payload IS NOT NULL AND TRIM(payload) <> ''
                GROUP BY lead_id, event_type, COALESCE(channel, ''), payload
                HAVING COUNT(*) > 1
            ) AS grouped
              ON grouped.lead_id = duplicate.lead_id
             AND grouped.event_type = duplicate.event_type
             AND grouped.channel_key = COALESCE(duplicate.channel, '')
             AND grouped.payload = duplicate.payload
            WHERE duplicate.id <> grouped.keep_id
            """,
        )
        connection.execute(
            """
            DELETE FROM outreach_events
            WHERE id IN (
                SELECT duplicate.id
                FROM outreach_events AS duplicate
                JOIN (
                    SELECT
                        lead_id,
                        event_type,
                        COALESCE(channel, '') AS channel_key,
                        payload,
                        MIN(id) AS keep_id,
                        COUNT(*) AS total_rows
                    FROM outreach_events
                    WHERE payload IS NOT NULL AND TRIM(payload) <> ''
                    GROUP BY lead_id, event_type, COALESCE(channel, ''), payload
                    HAVING COUNT(*) > 1
                ) AS grouped
                  ON grouped.lead_id = duplicate.lead_id
                 AND grouped.event_type = duplicate.event_type
                 AND grouped.channel_key = COALESCE(duplicate.channel, '')
                 AND grouped.payload = duplicate.payload
                WHERE duplicate.id <> grouped.keep_id
            )
            """
        )

        connection.execute("DROP INDEX IF EXISTS ux_outreach_events_lead_channel_payload")
        connection.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS ux_outreach_events_lead_event_channel_payload
            ON outreach_events (lead_id, event_type, IFNULL(channel, ''), payload)
            """
        )

        connection.commit()

        remaining_rows = fetch_count(connection, "SELECT COUNT(*) FROM outreach_events")
        print(f"db={db_path}")
        print(f"deleted_empty_payload_rows={empty_before}")
        print(f"deleted_duplicate_rows={duplicate_before}")
        print(f"remaining_rows={remaining_rows}")
        print("status=ok")
        return 0
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


if __name__ == "__main__":
    raise SystemExit(main())
