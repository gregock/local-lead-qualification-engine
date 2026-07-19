# AGENTS.md - Local Lead Qualification Engine

## System Identity

This system is not a generic lead scraper.

It is a local-first qualification workflow designed to:

- discover candidate business operators
- extract contactability and operational signals
- suppress noisy sources before they enter review
- prepare a small queue for human validation
- record real contact attempts as explicit events

## Public Edition Rules

- Use synthetic data only.
- Do not add production leads, real outreach history, private business names, phone numbers, emails, exports, or databases.
- Keep `data/` ignored.
- Keep outreach manual. Do not add automated sending.
- Keep the handoff boundary explicit: this repo ends at the recorded outreach event.

## Core Principles

- Fewer qualified candidates over large lead volume.
- Contactability over vague interest.
- Deterministic logic over AI guessing.
- Human review before contact.
- Local inspectability over infrastructure complexity.
- Event logs for real actions, not silent state transitions.

## System Hierarchy

1. `app/services/extract_service.py` owns contactability and fit signals.
2. `app/services/search_service.py` owns query input and source suppression.
3. `app/agents/lead_hunter.py` owns orchestration and gating.
4. SQLite owns local persistence.
5. The Streamlit dashboard is an operating surface, not a source of logic.

## Out Of Scope

- bulk scraping
- CRM behavior
- automated outreach
- background workers
- multi-page crawling
- LLM scoring inside the core flow
- production customer data
