"""Canonical offline validation entrypoint for the repository."""

from __future__ import annotations

import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
EXPECTED_SYNTHETIC_LEADS = 12


def _run_step(name: str, command: list[str]) -> None:
    print(f"==> {name}")
    print(" ".join(command))
    completed = subprocess.run(command, cwd=ROOT_DIR, check=False)
    if completed.returncode != 0:
        raise SystemExit(completed.returncode)


def _verify_mock_demo_db(db_path: Path) -> None:
    if not db_path.exists():
        raise SystemExit(f"Mock demo did not create SQLite output: {db_path}")

    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    try:
        lead_count = int(connection.execute("SELECT COUNT(*) FROM leads").fetchone()[0])
        run_count = int(connection.execute("SELECT COUNT(*) FROM hunter_runs").fetchone()[0])
        search_result_count = int(connection.execute("SELECT COUNT(*) FROM search_results").fetchone()[0])
        mock_source_count = int(
            connection.execute("SELECT COUNT(*) FROM leads WHERE source = 'mock_search'").fetchone()[0]
        )
        scored_count = int(
            connection.execute("SELECT COUNT(*) FROM leads WHERE COALESCE(lead_score, 0) >= 8").fetchone()[0]
        )
        legacy_score_count = int(
            connection.execute("SELECT COUNT(*) FROM leads WHERE score IS NOT NULL").fetchone()[0]
        )
        max_lead_score = int(
            connection.execute("SELECT COALESCE(MAX(lead_score), 0) FROM leads").fetchone()[0]
        )
    finally:
        connection.close()

    if lead_count != EXPECTED_SYNTHETIC_LEADS:
        raise SystemExit(f"Expected {EXPECTED_SYNTHETIC_LEADS} synthetic leads, found {lead_count}")
    if run_count < 1:
        raise SystemExit("Mock demo did not record a hunter run")
    if search_result_count < EXPECTED_SYNTHETIC_LEADS:
        raise SystemExit(
            f"Expected at least {EXPECTED_SYNTHETIC_LEADS} search results, found {search_result_count}"
        )
    if mock_source_count != EXPECTED_SYNTHETIC_LEADS:
        raise SystemExit("Mock demo produced non-mock lead sources")
    if scored_count == 0 or max_lead_score < 8:
        raise SystemExit("Mock demo did not persist meaningful scored leads")
    if legacy_score_count != 0:
        raise SystemExit("Legacy score column was populated; expected lead_score to remain canonical")

    print(
        "Verified SQLite output:",
        f"leads={lead_count}, hunter_runs={run_count}, search_results={search_result_count}, max_lead_score={max_lead_score}",
    )


def main() -> None:
    _run_step("pytest", [sys.executable, "-m", "pytest"])

    with tempfile.TemporaryDirectory(prefix="lead-qualification-check-") as tmp_dir:
        db_path = Path(tmp_dir) / "mock-demo.db"
        _run_step(
            "offline mock demo",
            [
                sys.executable,
                "scripts/run_hunter.py",
                "--search-mode",
                "mock",
                "--max-queries",
                "6",
                "--max-results-per-query",
                "2",
                "--db",
                str(db_path),
            ],
        )
        _verify_mock_demo_db(db_path)

    print("Offline validation completed successfully.")


if __name__ == "__main__":
    main()
