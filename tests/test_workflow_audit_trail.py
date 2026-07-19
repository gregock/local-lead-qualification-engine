from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest


ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.db.database import (
    create_outreach_event,
    discard_lead,
    init_db,
    restore_discarded_lead,
    update_discard_reason,
    update_lead_status,
    update_lead_workflow,
    update_review_label,
)


def _memory_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    init_db(connection)
    return connection


def _insert_lead(connection: sqlite3.Connection) -> int:
    cursor = connection.execute(
        """
        INSERT INTO leads (
            company_name,
            website,
            source,
            category,
            city
        )
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            "Audit Trail Lead",
            "https://audit-trail.dk",
            "unit_test",
            "hotel",
            "Copenhagen",
        ),
    )
    connection.commit()
    return int(cursor.lastrowid)


def test_workflow_actions_do_not_create_outreach_events() -> None:
    connection = _memory_connection()
    lead_id = _insert_lead(connection)

    assert update_review_label(lead_id, "good", connection=connection) is True
    assert update_lead_status(lead_id, "reviewing", connection=connection) is True
    assert (
        update_lead_workflow(
            lead_id,
            contact_stage="reviewed",
            next_action="research_more",
            manual_notes="Needs a local contact check",
            outreach_channel="email",
            connection=connection,
        )
        is True
    )
    assert discard_lead(lead_id, reason="other", connection=connection) is True
    assert update_discard_reason(lead_id, "duplicate_or_redundant", connection=connection) is True
    assert update_lead_status(lead_id, "hold", connection=connection) is True
    assert restore_discarded_lead(lead_id, connection=connection) is True

    events = connection.execute(
        "SELECT event_type FROM outreach_events WHERE lead_id = ? ORDER BY id",
        (lead_id,),
    ).fetchall()
    assert events == []
    connection.close()


@pytest.mark.parametrize("event_type", ["status_changed", "note_added"])
def test_outreach_event_rejects_non_outreach_event_types(event_type: str) -> None:
    connection = _memory_connection()
    lead_id = _insert_lead(connection)

    with pytest.raises(ValueError):
        create_outreach_event(
            lead_id,
            event_type=event_type,
            channel="email",
            payload="not a real outreach event",
            connection=connection,
        )
    connection.close()
