# Architecture

The system converts broad discovery into a small review queue.

```text
search result
  -> pre-insert suppression
  -> domain-level dedupe
  -> single-page extraction
  -> contactability checks
  -> deterministic enrichment
  -> SQLite persistence
  -> dashboard review
  -> outreach event
  -> external operations handoff
```

## Design Choices

- **Local-first:** SQLite keeps the system inspectable and easy to reset.
- **Single-page extraction:** avoids uncontrolled crawling and keeps behavior predictable.
- **Deterministic scoring:** every decision should be explainable.
- **Human-in-the-loop:** the dashboard prepares decisions; it does not automate contact.
- **Event boundary:** outreach is recorded as an event so downstream systems can treat it as a real handoff.

## Main Modules

- `app/services/search_service.py`: search providers, query variation, suppression rules.
- `app/services/extract_service.py`: HTML fetching, contact extraction, scoring signals.
- `app/agents/lead_hunter.py`: run orchestration, dedupe, persistence.
- `app/db/database.py`: SQLite schema and query helpers.
- `app/ui/leads_dashboard.py`: local review and event-recording surface.
