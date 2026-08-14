# Architecture

This repository demonstrates a local-first multi-source business discovery and qualification engine.

The interesting part is not a single provider. It is the convergence model:

- query-driven web discovery
- structured physical-business discovery
- optional secondary corroboration

all flowing into one deterministic qualification pipeline with one SQLite audit trail.

## System Story

```text
1. Query-driven discovery
   - Brave
   - DDGS
   - mock/offline

2. Structured physical-business discovery
   - OpenStreetMap / Overpass

3. Optional narrow corroboration
   - Google Places pilot
   - only for already-known structured candidates
   - cached
   - read-only by default

                ↓
   source-aware normalized candidate contract
                ↓
      validation + source-aware quality rules
                ↓
      identity / domain dedupe and persistence
                ↓
       deterministic qualification signals
                ↓
            SQLite audit trail
                ↓
         dashboard review / export boundary
```

## Source Roles

### Query-Driven Discovery

Implemented in `app/services/search_service.py`.

Purpose:

- discover candidates through web search results
- support live providers and a deterministic offline path
- normalize Brave, DDGS, and mock results into one result shape

Important characteristics:

- provider-specific behavior stays at the edge
- downstream extraction and qualification operate on a shared normalized candidate contract
- mock mode is first-class for offline validation

### Structured Physical-Business Discovery

Implemented in `app/services/osm_service.py`.

Purpose:

- discover physical businesses through structured geographic data
- preserve location, phone, address, category, and optional website evidence
- support businesses that do not have a commercial website

Important characteristics:

- Overpass caching with stale-cache fallback
- deterministic limit/offset batching
- configurable structured geography
- source-aware metadata retained through normalization

### Optional Google Places Corroboration

Implemented in `app/services/google_places_pilot.py`.

Purpose:

- optionally corroborate already-known structured candidates
- fill narrow gaps such as phone-backed website evidence
- demonstrate conservative external enrichment with caching

Important characteristics:

- not a general hunter mode
- not a primary discovery provider
- cached locally
- explicit write gating
- live API optional
- ambiguous/no-match/error outcomes do not persist

## Source-Aware Discovery Contract

The current public implementation intentionally avoids a heavy provider framework. Instead, heterogeneous results converge into a shared normalized candidate shape that can carry:

- source
- discovery mode
- candidate URL
- title / name-like evidence
- snippet / description-like evidence
- category
- optional source-specific metadata

That contract lets the pipeline remain provider-aware without making qualification logic depend directly on Brave, DDGS, OSM, or Places-specific payloads.

## Identity Model

### Website-Backed Discovery

When a business has a credible commercial website:

- website/domain act as strong identity evidence
- normal domain dedupe applies

### No-Website Structured Discovery

When a structured business has no credible commercial website:

- the record remains valid
- a stable internal structured identity is used for dedupe
- the structured identity is not exposed as the public commercial website/domain
- review/export masking prevents that internal identity from appearing as if it were a real website

This is a key design decision: business identity is not forced to equal commercial website identity.

## Qualification Pipeline

Main orchestration lives in `app/agents/lead_hunter.py`.

Shared stages:

1. discover candidates
2. normalize into a shared result shape
3. suppress or discard clearly weak results early
4. extract website/contact evidence when appropriate
5. apply quality checks
6. qualify with deterministic heuristics
7. dedupe and persist into SQLite
8. expose records to review/export

The same general flow supports:

- query-driven web candidates
- structured OSM candidates with websites
- structured OSM candidates without websites
- optional Places-correlated structured candidates

## Website And Contact Quality Boundaries

The repository includes small defensive rules that protect the pipeline from weak evidence becoming authoritative.

Examples:

- social pages are not accepted as commercial websites
- directory and aggregator pages are rejected as website identity evidence
- technical/support/platform pages are rejected
- placeholder or telemetry-style emails are rejected
- third-party page emails are not promoted as business contact data
- ambiguous corroboration never persists

These rules are intentionally compact and deterministic. The goal is to show quality boundaries clearly, not to replicate a giant production blacklist.

## Caching Boundaries

### OSM / Overpass Cache

- local payload cache
- stale-cache fallback allowed when live fetch fails
- no credentials required

### Google Places Pilot Cache

- persistent local cache
- explicit refresh required to bypass it
- safe atomic writes
- no secret persistence
- tests and offline demo do not require live Google access

## Persistence Model

Persistence remains intentionally simple:

- SQLite is the source of truth
- no external CRM dependency
- no schema expansion merely to support structured identity
- search/discovery provenance is retained
- dry-run mode uses an isolated in-memory clone

Relevant modules:

- `app/db/database.py`
- `app/services/dashboard_export.py`
- `scripts/run_hunter.py`

## Human Review Boundary

Human review is part of the architecture, not an afterthought.

The repository is designed around:

```text
Discover
  -> Normalize
  -> Qualify
  -> Review
  -> Accept / Reject
  -> Export or record downstream workflow events
```

The dashboard is a local review surface, not a source of qualification logic and not a CRM.

## Offline Demo Boundary

`scripts/check.py` is a first-class architecture component in the public portfolio story.

It demonstrates, without network access:

- query-driven discovery
- structured discovery
- website-backed structured businesses
- no-website structured businesses
- source provenance
- dedupe behavior
- quality rejection
- optional Places-style corroboration with synthetic payloads
- isolation from the normal application database

## Intentional Constraints

The current public implementation intentionally avoids:

- provider/plugin frameworks
- opaque scoring or ML
- general Places discovery mode
- schema churn for structured identity
- external SaaS dependencies for core operation
- production/private operational configuration

The result is a smaller codebase, but one that makes the architecture easier to inspect and discuss during technical review.
