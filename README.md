# Local Lead Qualification Engine

Flagship runnable implementation of a local-first lead discovery and qualification workflow.

This repository demonstrates how to turn broad web discovery into a small, auditable queue of business candidates for human review. It uses deterministic filtering, single-page extraction, SQLite persistence, and a Streamlit review console. All examples are synthetic.

## Portfolio Context

This project is a public-safe engineering case study and the main runnable proof point for this workflow. It focuses on source filtering, contactability extraction, domain dedupe, deterministic scoring, human review, and an explicit outreach handoff. It is intentionally not positioned as a growth-hacking tool or automated outreach product.

## Public Boundary

This is a public portfolio edition.

- No production business name is used.
- No real leads, customers, emails, phone numbers, outreach history, exports, or databases are included.
- Runtime data belongs in `data/`, which is ignored by Git.
- The included examples are synthetic and exist only to explain the workflow.

## What It Shows

1. **Discover** candidate company websites from search providers or mock results.
2. **Filter** marketplaces, directories, aggregators, and weak operator pages.
3. **Extract** contactability and operational signals from a single page.
4. **Qualify** leads with deterministic scoring and explainable fit reasons.
5. **Review** candidates in a local Streamlit dashboard.
6. **Record** outreach as explicit events without turning the tool into a CRM.

## Operational Problem

Broad search results contain too many directories, marketplaces, media sites, and weak matches to be useful for a real outreach queue. This implementation narrows that noisy input into a smaller local review set by prioritizing direct operator websites, contactability, explainable qualification signals, and explicit human decisions.

## Architecture

```text
search provider or mock data
  -> URL suppression and domain dedupe
  -> single-page extraction
  -> deterministic enrichment and scoring
  -> SQLite persistence
  -> human review dashboard
  -> outreach event log
  -> handoff boundary to an external operations system
```

The workflow intentionally stays small: Python, SQLite, Streamlit, and tests.

## End-to-End Workflow

1. Search input is planned from deterministic subtype query sets.
2. Search results are suppressed or discarded before noisy domains enter review.
3. Single-page extraction collects contactability and operational evidence.
4. Qualification assigns deterministic `lead_score` values and outreach priority.
5. SQLite persists leads, run summaries, search-result outcomes, and outreach events.
6. Streamlit presents a local human review surface before any real contact attempt.

## Supported Environment

- Python `>=3.10`
- Validated in CI on Python `3.12`
- Public repository data is synthetic only

## Installation

```bash
python3 -m venv .venv
./.venv/bin/pip install -e ".[dev]"
```

Optional environment variables:

| Variable | Required | Purpose |
| --- | --- | --- |
| `BRAVE_API_KEY` | No | Enables Brave Search when using real discovery. |
| `SEARCH_COUNTRY_CODE` | No | Country bias for search results. Defaults to `DK`. |
| `SEARCH_LANGUAGE` | No | Language bias for search results. |
| `DDGS_REGION` | No | DuckDuckGo regional bias. Defaults to `dk-da`. |

## Validation

Canonical offline validation:

```bash
python -m scripts.check
```

That command runs the full pytest suite, executes the deterministic mock demo in a temporary SQLite database, verifies that the run writes meaningful scored synthetic leads, and confirms that the persisted output is usable without any live provider access.

## Offline Demo

Use mock mode for safe local validation:

```bash
python3 scripts/run_hunter.py --search-mode mock --max-queries 6 --max-results-per-query 2 --db /tmp/local-leads-mock-demo.db
```

This explicit `mock` mode is fully offline. The current public demo uses the first six mock-capable categories with two deterministic mock results each, producing 12 synthetic leads in SQLite with `mock_search` provenance.

The demo creates:

- one SQLite database file at the path passed with `--db`
- populated `leads`, `hunter_runs`, and `search_results` tables
- deterministic scored records using `lead_score`

The legacy `score` column still exists for compatibility, but the active workflow writes and sorts on `lead_score`.

## Streamlit Interface

Launch the dashboard against the generated SQLite database:

```bash
./.venv/bin/streamlit run app/ui/leads_dashboard.py
```

## Direct Test Command

If you only want the test suite:

```bash
./.venv/bin/python -m pytest -q
```

## What Runs Publicly

This public repository includes:

- the deterministic workflow code
- the offline mock/demo path
- SQLite persistence
- synthetic example data
- tests and offline-safe CI validation

It does not include:

- production leads
- automated outreach
- private datasets
- live-account credentials
- hidden scoring services

## License

This repository is available for portfolio review and professional evaluation under the [Portfolio Evaluation License](LICENSE). It is not open source and may not be used in production, redistributed, or incorporated into another project without prior written permission.

## SQLite State

The local database stores:

- lead records and deterministic qualification fields
- search-result audit rows for each run
- run summaries
- outreach events recorded as explicit actions

This keeps the review process inspectable without introducing external infrastructure.

## Human Review Boundary

The repository stops at a human-reviewed operating queue plus recorded outreach events. Real contact decisions, messages, and operational follow-through remain manual and outside this public codebase.

## My Role

I designed and developed the workflow, qualification logic, deterministic scoring model, SQLite persistence layer, mock/demo path, review process, validation surface, and the public-safe publication boundary for this repository.

## AI-assisted Development

I use AI for architecture exploration, implementation support, debugging, tests, documentation, and iteration.

I remain responsible for requirements, workflow design, qualification and scoring rules, database and persistence decisions, validation, privacy and publication boundaries, and accepting or rejecting generated changes.

## Synthetic Example

See [examples/synthetic-leads.json](examples/synthetic-leads.json) for safe example records.

## GitHub Metadata

Suggested GitHub settings are documented in [docs/github-publication.md](docs/github-publication.md).

## Recruiter Notes

This project is meant to show:

- local-first workflow design
- end-to-end runnable implementation
- deterministic extraction and scoring
- event-driven handoff boundaries
- human-in-the-loop review
- practical data hygiene
- public/private boundary discipline

It is not a scraping product, a CRM, or an automated outreach system.
