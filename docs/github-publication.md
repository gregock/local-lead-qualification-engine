# GitHub Publication

## Repository Name

`local-lead-qualification-engine`

## Description

Local-first lead qualification workflow with deterministic filtering, SQLite persistence, human review, and event-based handoff.

## Topics

- `portfolio`
- `python`
- `sqlite`
- `streamlit`
- `lead-qualification`
- `workflow-automation`
- `human-in-the-loop`
- `data-pipeline`
- `local-first`
- `decision-support`

## Website

Leave blank unless a live demo is intentionally created later.

## Visibility

Public, after final verification.

## Features

Recommended GitHub settings:

- Issues: off, unless using it for public roadmap notes.
- Wiki: off.
- Projects: off.
- Discussions: off.

## Pinning Recommendation

Use as a supporting repo first.

Pin only if the GitHub profile needs a fourth proof point around acquisition intelligence, local-first data workflows, or human-reviewed decision support. The current three pinned repos already cover the primary story.

## Pre-Publication Checklist

- README renders clearly.
- No production business name appears.
- No real leads, emails, phone numbers, databases, exports, screenshots, or private strategy docs are tracked.
- `git remote -v` is empty before creating the GitHub remote.
- `python3 scripts/run_hunter.py --search-mode mock --max-queries 1 --max-results-per-query 2` passes.
- Python syntax check passes.
- GitHub description and topics match this file.
