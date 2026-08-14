# Review And Downstream Workflow Notes

This repository is not documented as an outreach automation system and does not send email.

Any downstream contact workflow is manual and outside the core portfolio story. The current public architecture stops at:

```text
Discover
  -> Normalize
  -> Qualify
  -> Review
  -> Accept / Reject
  -> Export or record downstream workflow events
```

## What This Document Covers

This file exists only to clarify the downstream manual boundary.

- The dashboard can help a reviewer inspect qualified records.
- A reviewer can accept or reject records.
- A reviewer can export or record downstream workflow events manually.
- Any actual message drafting or sending is outside the core public implementation story.

## Public Guidance

- Do not invent facts from thin evidence.
- Treat the qualified record as a review starting point, not as guaranteed truth.
- Record a downstream event only after a real manual action.
- Keep manual follow-through outside the architecture claims for this repository.

## Why It Is Still Present

The codebase retains optional downstream workflow/event support as an audit capability, but that is no longer the primary way the repository should be understood.

The main portfolio value is:

- multi-source normalization
- structured identity handling
- conservative qualification
- local persistence
- human review
- offline validation
