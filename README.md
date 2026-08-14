# Local Lead Qualification Engine

Local-first multi-source business discovery and qualification engine.

This repository shows how structured local discovery and query-driven web discovery can converge into one deterministic pipeline for business qualification, SQLite persistence, and human review. It is designed to keep weak evidence from silently becoming authoritative data, and it includes a fully offline synthetic demo that runs in minutes.

```text
query-driven discovery           structured discovery              optional corroboration
Brave / DDGS / mock              OpenStreetMap / Overpass          Google Places pilot
        \                               |                                   /
         \                              |                                  /
          +------ source-aware normalized candidate contract -------------+
                                      |
                           identity + domain dedupe
                                      |
                        conservative enrichment + quality checks
                                      |
                           deterministic qualification
                                      |
                              SQLite audit trail
                                      |
                           human review / export boundary
```

## What Problem It Solves

Real local-business discovery is messy:

- query-driven search returns directories, marketplaces, and generic content pages
- structured geographic sources can identify real businesses that do not have a commercial website
- third-party pages often expose weak or misleading contact data
- the same business can appear through different providers with different evidence quality

This project demonstrates a practical answer:

- normalize heterogeneous discovery inputs into one contract
- dedupe safely even when a business has no website
- enrich conservatively
- reject weak website/contact evidence
- persist an inspectable SQLite trail for human review

It is a portfolio project about local-first data quality and qualification workflow design. It is not positioned as an automated outreach tool, bulk scraper, CRM, or production sales platform.

## Why The Architecture Is Interesting

- **Heterogeneous discovery, one pipeline:** query-driven results, structured physical-business results, and optional secondary corroboration all converge into the same qualification flow.
- **Business identity is not always a website:** structured businesses can remain valid without inventing a fake commercial domain.
- **Weak evidence is not trusted by default:** social pages, directory pages, technical/service URLs, placeholder emails, and ambiguous entity matches are rejected before persistence.
- **Local-first and inspectable:** SQLite, Python, synthetic fixtures, and a Streamlit review layer keep the workflow easy to run and audit.
- **Offline demo is first-class:** the repository can demonstrate the architecture without API keys, live provider access, or network calls.

## Quickstart

### Offline Portfolio Demo

Run the canonical offline validation:

```bash
python -m scripts.check
```

That command:

- requires no API keys
- performs no external network requests
- uses synthetic fixtures only
- uses isolated temporary SQLite state
- exercises query-driven discovery and structured discovery
- covers website-backed and no-website businesses
- demonstrates source provenance and dedupe
- demonstrates quality rejection rules
- demonstrates optional Places-style corroboration with synthetic responses
- leaves the normal application database untouched

Expected result: a short `PASS` summary from the offline multi-source check after the test suite completes.

### Install

Supported environment:

- Python `>=3.10`
- validated in this repository on modern Python 3.x

Setup:

```bash
python3 -m venv .venv
./.venv/bin/pip install -e ".[dev]"
```

Run tests directly:

```bash
./.venv/bin/python -m pytest -q
```

Optional dashboard:

```bash
./.venv/bin/streamlit run app/ui/leads_dashboard.py
```

## Optional Live Providers

The portfolio demo is fully offline. Live providers are optional.

### Query-Driven Discovery

- `BRAVE_API_KEY`: enables Brave when using live query-driven discovery
- DDGS can run without an API key when the dependency is installed

Example runner:

```bash
python scripts/run_hunter.py --search-mode auto --dry-run
```

### Structured Physical-Business Discovery

OpenStreetMap / Overpass is used for broad structured local-business discovery.

- no credentials required
- local cache with stale-cache fallback
- deterministic limit/offset batching
- configurable bounding box

Example:

```bash
python scripts/run_hunter.py --search-mode osm --structured-result-limit 25 --structured-result-offset 0 --dry-run
```

### Optional Google Places Gap Filler

Google Places is **not** a general hunter mode and does **not** sit beside Brave, DDGS, or OSM as a primary discovery source.

Its intended role is:

- optional corroboration for an already-known structured candidate
- cached local lookup
- conservative entity matching
- read-only by default
- explicit write required

Live access, when used, relies only on:

- `GOOGLE_PLACES_API_KEY`

The offline portfolio demo does not require it.

## Discovery Source Roles

### Query-Driven Discovery

- **Brave**
  Query-driven live web discovery.
- **DDGS**
  Query-driven live web discovery fallback.
- **Mock**
  Deterministic offline query-driven path for testing and portfolio demonstration.

### Structured Physical-Business Discovery

- **OpenStreetMap / Overpass**
  Broad structured discovery for physical businesses using name, location, category, website, phone, and address evidence when available.

### Optional Secondary Corroboration

- **Google Places pilot**
  Narrow cached gap filler for already-known structured candidates. It is optional, conservative, and secondary.

### Official Business Websites

Business websites are enrichment/contact evidence when available. They are not the universal identity model for every discovered business.

## Business Identity Is Not Always A Website

This is one of the central design decisions in the repository.

- Web-discovered leads usually rely on commercial websites/domains as identity evidence.
- Structured OSM businesses can still be real, useful records even when they do not have a commercial website.
- Those records use a stable internal structured identity such as a source-specific reference.
- That internal identity is used for dedupe and repeat discovery safety.
- It is not exposed as the public commercial website or domain in review/export views.
- The system never invents a commercial website merely because an email domain exists.

This lets the engine represent real structured businesses without forcing all identities into a website-first model.

## Quality / Safety Philosophy

Weak evidence should not silently become authoritative data.

Examples in the current public implementation:

- social pages are not automatically treated as official websites
- directory and aggregator pages are treated cautiously
- technical/support/platform URLs are rejected as commercial website evidence
- placeholder and telemetry-style emails are rejected
- free-mail addresses are allowed when otherwise plausible
- email domain mismatch alone is not treated as invalid
- ambiguous Places matches do not persist
- `no_match` and `api_error` Places outcomes do not persist
- the Places utility only writes when explicitly requested
- dry-run execution isolates database changes in memory

These rules are intentionally small and readable. The goal is to demonstrate defensive engineering principles, not to ship a giant blacklist.

## Human Review Workflow

The intended public workflow is:

```text
Discover
  -> Normalize
  -> Qualify
  -> Review
  -> Accept / Reject
  -> Export or record downstream workflow events
```

The dashboard exists to help a human inspect, accept, reject, and export qualified records. Outreach-related audit support remains optional and downstream; the software is not documented here as an automatic email sender.

## Architecture Notes

Key design constraints reflected in the codebase:

- no provider/plugin framework
- no general Places discovery mode
- no external CRM dependency
- no schema expansion merely to represent structured no-website identity
- deterministic heuristics preferred over opaque ML scoring
- synthetic offline validation is treated as a first-class capability

For a more detailed architecture walkthrough, see [docs/architecture.md](docs/architecture.md).

## Project Structure

Important modules:

```text
app/
  agents/
    lead_hunter.py
  services/
    search_service.py
    osm_service.py
    google_places_pilot.py
    extract_service.py
    dashboard_export.py
  ui/
    leads_dashboard.py

scripts/
  run_hunter.py
  check.py

examples/
  synthetic-leads.json
  synthetic-osm-elements.json
  synthetic-places-responses.json

tests/
  ...
```

## What Is Deliberately Out Of Scope

This public repository does not aim to demonstrate:

- automated outreach sending
- CRM workflow complexity
- production provider orchestration
- private targeting strategy
- real lead data
- external SaaS dependencies for core operation

The focus is the architecture of local-first multi-source discovery, qualification, quality control, persistence, and review.

## Public Boundary

This repository contains synthetic fixtures and public-safe code only. See [docs/public-boundary.md](docs/public-boundary.md) for the documentation boundary used for publication.

## License

This repository is available for portfolio review and professional evaluation under the [Portfolio Evaluation License](LICENSE). It is not open source and may not be used in production, redistributed, or incorporated into another project without prior written permission.
