# Local Lead Qualification Engine

Portfolio-safe edition of a local-first lead discovery and qualification workflow.

This repository demonstrates how to turn broad web discovery into a small, auditable queue of business candidates for human review. It uses deterministic filtering, single-page extraction, SQLite persistence, and a Streamlit review console. All examples are synthetic.

## Portfolio Context

This project is a public-safe engineering case study. It focuses on the system design behind local lead qualification: source filtering, contactability extraction, domain dedupe, human review, and event-based handoff. It is intentionally not positioned as a growth-hacking tool or automated outreach product.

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

## Setup

```bash
python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt
./.venv/bin/pip install -r requirements-dev.txt
```

Optional environment variables:

| Variable | Required | Purpose |
| --- | --- | --- |
| `BRAVE_API_KEY` | No | Enables Brave Search when using real discovery. |
| `SEARCH_COUNTRY_CODE` | No | Country bias for search results. Defaults to `DK`. |
| `SEARCH_LANGUAGE` | No | Language bias for search results. |
| `DDGS_REGION` | No | DuckDuckGo regional bias. Defaults to `dk-da`. |

## Run

Use mock mode for safe local validation:

```bash
python3 scripts/run_hunter.py --search-mode mock --db /tmp/local-leads-mock-demo.db
```

This explicit `mock` mode is fully offline. It uses deterministic synthetic records, writes them into SQLite, and keeps `mock_search` provenance visible for dashboard review.

Launch the dashboard:

```bash
./.venv/bin/streamlit run app/ui/leads_dashboard.py
```

Run tests:

```bash
./.venv/bin/python -m pytest -q
```

## Synthetic Example

See [examples/synthetic-leads.json](examples/synthetic-leads.json) for safe example records.

## GitHub Metadata

Suggested GitHub settings are documented in [docs/github-publication.md](docs/github-publication.md).

## Recruiter Notes

This project is meant to show:

- local-first workflow design
- deterministic extraction and scoring
- event-driven handoff boundaries
- human-in-the-loop review
- practical data hygiene
- public/private boundary discipline

It is not a scraping product, a CRM, or an automated outreach system.
