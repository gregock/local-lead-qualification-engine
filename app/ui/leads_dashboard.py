"""Streamlit dashboard for reviewing lead candidates."""

from __future__ import annotations

import json
import sqlite3
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

# Ensure repo root is in Python path so `app.*` imports work when running via Streamlit
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.agents.lead_hunter import LeadHunter
from app.db.database import (
    CONTACT_STAGE_OPTIONS,
    DEFAULT_DB_PATH,
    DISCARD_REASON_OPTIONS,
    NEXT_ACTION_OPTIONS,
    create_outreach_event,
    deduplicate_leads_by_website,
    fetch_all_leads,
    fetch_distinct_values,
    fetch_domain_duplicates,
    get_exhausted_outreach_domains,
    fetch_lead_by_domain,
    fetch_noisy_domain_summary,
    fetch_outreach_events,
    fetch_query_performance,
    fetch_query_result_intelligence,
    fetch_recent_run_result_summary,
    init_db,
    mark_lead_contacted,
    discard_lead,
    restore_discarded_lead,
    update_lead_workflow,
    update_discard_reason,
    update_review_label,
    update_lead_status,
    _normalize_domain_key,
    is_structured_identity,
)
from app.services.osm_service import DEFAULT_EXAMPLE_BBOX
from app.services.outreach_service import generate_email_draft, generate_linkedin_draft
from app.services.search_service import SEARCH_MODE_OPTIONS


DEFAULT_STATUS_OPTIONS = ["new", "reviewing", "qualified", "hold", "rejected"]
REVIEW_LABEL_OPTIONS = ["good", "maybe", "bad"]
OUTREACH_CHANNEL_OPTIONS = ["", "email", "linkedin", "phone", "other"]
CONTACT_LOG_CHANNEL_OPTIONS = ["email", "phone", "linkedin", "whatsapp"]
DISPLAY_COLUMNS = [
    "company_name",
    "contact_stage",
    "outreach_priority",
    "lead_score",
    "review_label",
]
ATTENTION_STAGE_VALUES = {"new", "reviewed", "qualified", "ready_to_contact"}
GUIDED_MODE_KEY = "guided_mode"
FLASH_MESSAGES_KEY = "ui_flash_messages"
RESET_SELECTED_LEAD_KEY = "reset_selected_lead"
ARCHIVE_TARGET_LEAD_KEY = "archive_target_lead_id"
DISCARDED_ARCHIVE_OPEN_KEY = "discarded_archive_open"
OUTREACH_LANDING_PAGE_BY_CATEGORY = {
    "property_manager": "https://example.com/services/property-maintenance-copenhagen",
    "short_term_operator": "https://example.com/services/short-term-rental-maintenance-copenhagen",
    "hotel": "https://example.com/services/hospitality-maintenance-copenhagen",
    "restaurant": "https://example.com/services/hospitality-maintenance-copenhagen",
    "housing_association": "https://example.com/services/property-maintenance-copenhagen",
    "coworking": "https://example.com/services/property-maintenance-copenhagen",
    "relocation": "https://example.com/services/property-maintenance-copenhagen",
    "advisor": "https://example.com/services/property-maintenance-copenhagen",
    "unknown": "https://example.com/services/property-maintenance-copenhagen",
}
SOURCE_LABELS = {
    "openstreetmap": "OpenStreetMap",
    "mock_search": "Mock",
    "brave_search": "Brave Search",
    "ddgs_search": "DuckDuckGo",
}
DISCOVERY_MODES_BY_SOURCE = {
    "openstreetmap": "osm",
    "mock_search": "mock",
    "brave_search": "brave",
    "ddgs_search": "ddgs",
}
WEBSITE_AVAILABILITY_OPTIONS = ["All", "Has commercial website", "No commercial website"]
REVIEW_STATE_OPTIONS = ["All", "Unreviewed", "Accepted", "Maybe", "Rejected", "Discarded"]


def load_leads() -> list[dict[str, object]]:
    """Load all leads from SQLite."""
    return fetch_all_leads()


def run_hunter_now(search_mode: str, run_kwargs: dict[str, object] | None = None) -> dict[str, object]:
    """Run the lead hunter and return its summary."""
    connection = init_db()
    try:
        hunter = LeadHunter(connection)
        summary = hunter.run(search_mode=search_mode, **(run_kwargs or {}))
        summary["timestamp"] = _now_label()
        return summary
    finally:
        connection.close()


def run_deduplication() -> dict[str, int]:
    """Run historical website deduplication and return its summary."""
    connection = init_db()
    try:
        summary = deduplicate_leads_by_website(connection=connection)
        summary["total_leads_in_database"] = len(fetch_all_leads(connection=connection))
        summary["timestamp"] = _now_label()
        return summary
    finally:
        connection.close()


def run_domain_audit() -> list[dict[str, Any]]:
    """Identify domain-level duplicates without merging."""
    connection = init_db()
    try:
        return fetch_domain_duplicates(connection=connection)
    finally:
        connection.close()


def _now_label() -> str:
    """Return a readable local timestamp."""
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


def get_filter_options(column: str) -> list[str]:
    """Return distinct values for a dashboard filter."""
    return ["All"] + fetch_distinct_values(column)


def _queue_flash_message(level: str, message: str) -> None:
    """Queue one message to show on the next rerun."""
    current = st.session_state.get(FLASH_MESSAGES_KEY)
    messages: list[tuple[str, str]] = []
    if isinstance(current, list):
        for item in current:
            if (
                isinstance(item, (list, tuple))
                and len(item) == 2
                and isinstance(item[0], str)
                and isinstance(item[1], str)
            ):
                messages.append((item[0], item[1]))
    messages.append((level, message))
    st.session_state[FLASH_MESSAGES_KEY] = messages


def _render_flash_messages() -> None:
    """Render and clear one-shot UI messages."""
    pending = st.session_state.pop(FLASH_MESSAGES_KEY, [])
    if not isinstance(pending, list):
        return
    for item in pending:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            continue
        level, message = item
        if level == "success":
            st.success(message)
        elif level == "warning":
            st.warning(message)
        elif level == "error":
            st.error(message)
        else:
            st.info(message)


def prepare_dataframe(leads: list[dict[str, object]]) -> pd.DataFrame:
    """Return a dataframe enriched with consistent derived values."""
    dataframe = pd.DataFrame(leads)
    if dataframe.empty:
        return dataframe

    defaults: dict[str, object] = {
        "domain": "",
        "source": "",
        "website": "",
        "created_at": "",
        "linkedin_url": "",
        "contact_email": "",
        "phone": "",
        "address": "",
        "maps_url": "",
        "contact_page": "",
        "manual_notes": "",
        "notes": "",
        "source_query": "",
        "outreach_priority": "",
        "outreach_channel": "",
        "contacted_at": "",
        "replied_at": "",
        "last_outreach_at": "",
        "first_source_query": "",
        "last_source_query": "",
        "first_seen_at": "",
        "operator_type": "",
        "contactability_status": "",
        "business_summary": "",
        "offered_services_text": "",
        "recommended_angle": "",
        "fit_reason": "",
        "last_seen_at": "",
        "last_run_id": pd.NA,
        "lead_score": pd.NA,
        "is_denmark": False,
        "is_copenhagen_like": False,
        "likely_noise": False,
    }
    for column, default in defaults.items():
        if column not in dataframe.columns:
            dataframe[column] = default

    dataframe["website"] = dataframe["website"].fillna("").astype(str).str.strip()
    dataframe["source"] = dataframe["source"].fillna("").astype(str).str.strip()
    dataframe["domain"] = dataframe["domain"].fillna("").astype(str).map(_normalize_domain_key)
    dataframe.loc[dataframe["domain"] == "", "domain"] = dataframe["website"].apply(derive_domain)
    for column in [
        "linkedin_url",
        "contact_email",
        "contact_page",
        "source_query",
        "first_source_query",
        "last_source_query",
        "manual_notes",
        "notes",
        "outreach_priority",
        "outreach_channel",
        "contacted_at",
        "replied_at",
        "last_outreach_at",
        "first_seen_at",
        "last_seen_at",
        "operator_type",
        "recommended_angle",
        "fit_reason",
        "business_summary",
        "offered_services_text",
    ]:
        dataframe[column] = dataframe[column].fillna("").astype(str).str.strip()

    dataframe["lead_score"] = pd.to_numeric(dataframe["lead_score"], errors="coerce").astype("Int64")
    dataframe["last_run_id"] = pd.to_numeric(dataframe["last_run_id"], errors="coerce").astype("Int64")
    for column in ["is_denmark", "is_copenhagen_like", "likely_noise"]:
        dataframe[column] = dataframe[column].apply(as_bool)
    dataframe["contact_form_detected"] = dataframe["notes"].apply(has_contact_form_signal)
    dataframe["contact_surface"] = dataframe.apply(build_contact_surface_label, axis=1)
    dataframe["source_label"] = dataframe["source"].map(derive_source_label)
    dataframe["discovery_mode"] = dataframe["source"].map(derive_discovery_mode)
    dataframe["has_commercial_website"] = dataframe["website"].apply(has_commercial_website)
    dataframe["commercial_website"] = dataframe["website"].apply(_display_website)
    dataframe["commercial_domain"] = dataframe.apply(
        lambda row: str(row.get("domain") or "").strip() if bool(row.get("has_commercial_website")) else "",
        axis=1,
    )
    dataframe["structured_record_status"] = dataframe["has_commercial_website"].map(
        lambda value: "Website-backed" if bool(value) else "Structured record without commercial website"
    )
    dataframe["review_state"] = dataframe.apply(derive_review_state, axis=1)

    return dataframe


def derive_domain(website: object) -> str:
    """Return a readable domain derived from the website URL."""
    if is_structured_identity(website):
        return ""
    return _normalize_domain_key(website)


def _display_website(value: object) -> str:
    """Return the public website string for UI display."""
    if is_structured_identity(value):
        return ""
    return str(value or "").strip()


def has_commercial_website(value: object) -> bool:
    """Return whether a stored website value is a public commercial website."""
    return bool(_display_website(value))


def derive_source_label(value: object) -> str:
    """Return a readable discovery source label."""
    normalized = str(value or "").strip().lower()
    return SOURCE_LABELS.get(normalized, normalized or "unknown")


def derive_discovery_mode(value: object) -> str:
    """Return a readable discovery mode derived from stored source when possible."""
    normalized = str(value or "").strip().lower()
    return DISCOVERY_MODES_BY_SOURCE.get(normalized, normalized or "unknown")


def derive_review_state(row: pd.Series) -> str:
    """Return a human review state without adding a new workflow system."""
    contact_stage = str(row.get("contact_stage") or "").strip().lower()
    review_label = str(row.get("review_label") or "").strip().lower()
    if contact_stage == "discarded":
        return "Discarded"
    if review_label == "good":
        return "Accepted"
    if review_label == "maybe":
        return "Maybe"
    if review_label == "bad":
        return "Rejected"
    return "Unreviewed"


def as_bool(value: object) -> bool:
    """Return a consistent boolean value for dashboard display and filtering."""
    if isinstance(value, bool):
        return value
    if value in (None, "", 0, "0", "false", "False"):
        return False
    return bool(value)


def has_real_source_query(value: object) -> bool:
    """Return whether a stored source query is usable for review."""
    normalized = str(value or "").strip().lower()
    return normalized not in {"", "unknown_query"}


def has_contact_form_signal(value: object) -> bool:
    """Return whether stored notes indicate a likely contact form."""
    return "contact form detected" in str(value or "").strip().lower()


def build_contact_surface_label(row: pd.Series) -> str:
    """Return a compact contact-surface label for queue scanning."""
    parts: list[str] = []
    if str(row.get("contact_email") or "").strip():
        parts.append("email")
    if str(row.get("contact_page") or "").strip():
        parts.append("page")
    if bool(row.get("contact_form_detected")):
        parts.append("form")
    if str(row.get("linkedin_url") or "").strip():
        parts.append("linkedin")
    return " + ".join(parts) if parts else "none"


def _snapshot_value(value: object, *, fallback: str = "not found") -> str:
    """Return a readable snapshot value with null/empty normalization."""
    if value is None:
        return fallback
    try:
        if pd.isna(value):
            return fallback
    except TypeError:
        pass
    text = str(value).strip()
    if not text:
        return fallback
    if text.lower() in {"none", "nan", "nat"}:
        return fallback
    return text


def _recommended_landing_page(operator_type: object) -> str:
    """Return the recommended landing page for one operator type."""
    normalized = str(operator_type or "").strip().lower()
    if not normalized:
        normalized = "unknown"
    return OUTREACH_LANDING_PAGE_BY_CATEGORY.get(
        normalized,
        OUTREACH_LANDING_PAGE_BY_CATEGORY["unknown"],
    )


def render_suggested_outreach_context(selected_row: pd.Series) -> None:
    """Render compact outreach context for manual email writing."""
    category = _snapshot_value(selected_row.get("operator_type"), fallback="Missing")
    recommended_angle = _snapshot_value(selected_row.get("recommended_angle"), fallback="Missing")
    fit_reason = _snapshot_value(selected_row.get("fit_reason"), fallback="Missing")
    website_summary = _snapshot_value(selected_row.get("business_summary"), fallback="Not available")
    website_evidence = _snapshot_value(selected_row.get("offered_services_text"), fallback="Not available")
    landing_page = _recommended_landing_page(selected_row.get("operator_type"))

    with st.expander("Outreach prompt helper", expanded=False):
        st.caption(
            "Step 1: Copy the Outreach generation block below.\n"
            "Use the Review prompt only after generating your email."
        )

        additional_context: list[str] = []
        metadata_context: list[str] = []
        email = str(selected_row.get("contact_email") or "").strip()
        phone = str(selected_row.get("phone") or "").strip()
        contact_page = str(selected_row.get("contact_page") or "").strip()
        linkedin_url = str(selected_row.get("linkedin_url") or "").strip()
        contactability_status = str(selected_row.get("contactability_status") or "").strip()
        source_query = str(selected_row.get("source_query") or "").strip()
        first_seen_at = str(selected_row.get("first_seen_at") or "").strip()
        last_seen_at = str(selected_row.get("last_seen_at") or "").strip()

        if email:
            additional_context.append(f"- email: {email}")
        if phone:
            additional_context.append(f"- phone: {phone}")
        if contact_page:
            additional_context.append(f"- contact page: {contact_page}")
        if contactability_status:
            additional_context.append(f"- operator context: contactability_status={contactability_status}")
        if linkedin_url:
            additional_context.append(f"- enrichment signal: linkedin_url={linkedin_url}")
        if source_query and has_real_source_query(source_query):
            metadata_context.append(f"- source_query: {source_query}")
        if first_seen_at:
            metadata_context.append(f"- first_seen_at: {first_seen_at}")
        if last_seen_at:
            metadata_context.append(f"- last_seen_at: {last_seen_at}")

        lead_data_lines = [
            f"- company_name: {str(selected_row.get('company_name') or '').strip() or 'Missing'}",
            f"- website: {str(selected_row.get('website') or '').strip() or 'Not available'}",
            f"- operator_type: {category}",
            f"- recommended_angle: {recommended_angle}",
            f"- fit_reason: {fit_reason}",
            f"- business_summary: {website_summary}",
            f"- offered_services_text: {website_evidence}",
            f"- recommended_landing_page: {landing_page}",
        ]
        contact_name = str(selected_row.get("contact_name") or "").strip()
        if contact_name:
            lead_data_lines.insert(1, f"- contact_name: {contact_name}")

        unified_generation_block = "\n".join(
            [
                "Outreach generation block",
                "",
                "1. Instruction",
                "Generate a personalized outreach email for this lead.",
                "Before writing the email:",
                "- derive ONE operational insight from the data below",
                "- this must describe how the company operates and where coordination or recurring work is required",
                "- the first sentence of the email MUST be based on this operational insight",
                "",
                "2. Lead data (structured)",
                *lead_data_lines,
                "",
                "3. Additional context (use if helpful, do not force)",
                *(additional_context if additional_context else ["No additional context available."]),
                "",
                "Metadata only (not personalization material):",
                *(metadata_context if metadata_context else ["No metadata available."]),
                "",
                "4. Rules",
                "- final email only",
                "- under 120 words",
                "- plain English",
                "- no em dash",
                "- no invented claims",
                "- the first sentence MUST be specific to this company",
                "- use ONE operational insight only, no lists",
                "- one practical Example Services value proposition",
                "- one simple CTA",
                "- natural, direct, not salesy",
                '- avoid phrases like "I saw that"',
                '- do not introduce Example Services with "I run..." or similar pitch language',
                "",
                "5. Category instruction",
                "- Use docs/outreach-guidelines.md and select the guidance matching operator_type.",
                "- If operator_type is unknown, use the unknown template and keep email cautious and generic.",
            ]
        )
        st.markdown("**A. Outreach generation block (copy this first)**")
        st.text_area(
            "Outreach generation block",
            value=unified_generation_block,
            height=460,
            help="Copy into ChatGPT/Codex manually. No model call is made from this UI.",
            key=f"outreach_generation_block_{int(selected_row['id'])}",
            disabled=True,
        )
        block_id = f"copy-outreach-block-{int(selected_row['id'])}"
        outreach_block_json = json.dumps(unified_generation_block).replace("</", "<\\/")
        components.html(
            f"""
            <div>
              <button id="{block_id}-btn" type="button">Copy outreach block</button>
              <div id="{block_id}-status" style="margin-top:8px;"></div>
              <textarea
                id="{block_id}-fallback"
                readonly
                style="display:none; width:100%; height:180px; margin-top:8px;"
              ></textarea>
            </div>
            <script>
              const textToCopy = {outreach_block_json};
              const button = document.getElementById("{block_id}-btn");
              const status = document.getElementById("{block_id}-status");
              const fallback = document.getElementById("{block_id}-fallback");

              button.addEventListener("click", async () => {{
                try {{
                  await navigator.clipboard.writeText(textToCopy);
                  status.textContent = "Copied";
                  fallback.style.display = "none";
                }} catch (error) {{
                  status.textContent = "Select the text area and press Cmd+C / Ctrl+C";
                  fallback.value = textToCopy;
                  fallback.style.display = "block";
                  fallback.focus();
                  fallback.select();
                }}
              }});
            </script>
            """,
            height=300,
        )

        review_prompt = "\n".join(
            [
                "Review this outreach email before sending.",
                "",
                "Email draft:",
                "[PASTE EMAIL HERE]",
                "",
                "Check:",
                "- under 120 words",
                "- no em dash",
                "- no invented claims",
                "- category fit",
                "- personalization quality",
                "- CTA clarity",
                "- not too generic",
                "- not too salesy",
                "",
                "Return:",
                "- PASS / NEEDS EDIT",
                "- issues found",
                "- improved version if needed",
            ]
        )
        st.markdown("**Step 2 (optional): Review your generated email**")
        st.text_area(
            "Review prompt",
            value=review_prompt,
            height=280,
            help="Copy and run after you draft the email. No model call is made from this UI.",
            key=f"review_prompt_{int(selected_row['id'])}",
            disabled=True,
        )


def format_counts(values: list[str]) -> str:
    """Return a compact markdown list of counts."""
    counts = Counter(values)
    return "\n".join(f"- {label}: {count}" for label, count in sorted(counts.items()))


def compact_count_lines(items: list[tuple[str, int]]) -> str:
    """Return compact count lines for dashboard summaries."""
    return "\n".join(f"**{label}:** {count}" for label, count in items)


def _latest_run_summary() -> dict[str, object] | None:
    """Return the newest persisted hunter run summary when available."""
    rows = fetch_recent_run_result_summary(limit=1)
    return rows[0] if rows else None


def guided_mode_enabled() -> bool:
    """Return whether optional in-UI guidance is enabled."""
    return bool(st.session_state.get(GUIDED_MODE_KEY, False))


def render_guided_mode_toggle() -> None:
    """Render the optional guided mode control near the top of the page."""
    st.toggle(
        "Guided Mode",
        key=GUIDED_MODE_KEY,
        help="Show short workflow guidance and section explanations.",
    )


def render_workflow_guide() -> None:
    """Render a compact weekly workflow guide when guided mode is enabled."""
    return


def render_guidance(message: str) -> None:
    """Render a short contextual guide only when guided mode is enabled."""
    return


def build_next_action_summary(dataframe: pd.DataFrame) -> tuple[str, str, str]:
    """Return a compact recommendation and its reason."""
    if dataframe.empty:
        return (
            "Run discovery",
            "No leads are stored yet. Run the hunter to capture a fresh batch.",
            "There is no current queue to review, so discovery is the first useful step.",
        )

    review_labels = dataframe["review_label"].fillna("").astype(str).str.strip()
    unreviewed = int((review_labels == "").sum())
    ready_to_contact = int(dataframe["contact_stage"].fillna("").eq("ready_to_contact").sum())
    high_priority_open = int(
        (
            dataframe["outreach_priority"].fillna("").eq("high")
            & dataframe["contact_stage"].fillna("new").isin(ATTENTION_STAGE_VALUES)
            & ~dataframe["likely_noise"]
        ).sum()
    )
    noisy_unreviewed = int(((review_labels == "") & dataframe["likely_noise"]).sum())
    latest_run = _latest_run_summary()

    if unreviewed:
        return (
            "Review unreviewed leads first",
            f"There are {unreviewed} unreviewed leads. Clear the review queue before spending time on deeper analysis.",
            "This is suggested because unreviewed leads are still waiting for a basic quality decision.",
        )
    if ready_to_contact:
        return (
            "Prepare outreach for ready leads",
            f"There are {ready_to_contact} leads already marked `ready_to_contact`. Generate drafts and move the best ones into manual outreach.",
            "This is suggested because the queue already contains leads that are ready for manual contact.",
        )
    if high_priority_open:
        return (
            "Qualify the strongest open leads",
            f"There are {high_priority_open} high-priority leads still in active stages. Confirm fit and move the best ones toward outreach.",
            "This is suggested because there are strong leads that still need a manual qualification step.",
        )
    if noisy_unreviewed:
        return (
            "Review weak discovery areas",
            f"{noisy_unreviewed} noisy leads are still unreviewed. Check weak queries and noisy domains before the next run.",
            "This is suggested because recent discovery looks noisy and may benefit from manual review before another run.",
        )
    if latest_run:
        usable = int(latest_run.get("inserted_leads", 0)) + int(latest_run.get("updated_leads", 0))
        total_results = int(latest_run.get("stored_results", 0))
        if total_results and usable == 0:
            return (
                "Review search intelligence before rerunning",
                "The latest persisted run produced no usable leads. Check query conversion and noisy domains before the next hunt.",
                "This is suggested because the latest run produced results but none of them became usable leads.",
            )
    return (
        "System is ready for the next weekly pass",
        "The current queue is reasonably under control. Review recent runs and query conversion before launching the next search pass.",
        "This is suggested because there is no urgent review or outreach backlog visible in the current data.",
    )


def filter_review_dataframe(
    dataframe: pd.DataFrame,
    *,
    text_query: str = "",
    review_label: str = "All",
    contact_stage: str = "All",
    outreach_priority: str = "All",
    operator_type: str = "All",
    recommended_angle: str = "All",
    category: str = "All",
    city: str = "All",
    status: str = "All",
    next_action: str = "All",
    source_query: str = "All",
    discovery_source: str = "All",
    website_availability: str = "All",
    review_state: str = "All",
    only_real_leads: bool = False,
    only_unreviewed: bool = False,
    only_good: bool = False,
    only_ready_to_contact: bool = False,
    only_without_manual_notes: bool = False,
    only_denmark_like: bool = False,
    only_likely_noise: bool = False,
    exclude_likely_noise: bool = False,
    has_source_query: bool = False,
    has_email: bool = False,
    has_contact_page: bool = False,
    only_with_linkedin: bool = False,
    min_selected: int | None = None,
) -> pd.DataFrame:
    """Apply review filters independently from Streamlit widgets."""
    filtered = dataframe.copy()
    filtered = filtered[~filtered["contact_stage"].isin(["discarded", "contacted"])]

    normalized_text_query = str(text_query or "").strip().lower()
    if normalized_text_query:
        company_names = filtered["company_name"].fillna("").astype(str).str.lower()
        websites = filtered["commercial_website"].fillna("").astype(str).str.lower()
        filtered = filtered[company_names.str.contains(normalized_text_query) | websites.str.contains(normalized_text_query)]
    if category != "All":
        filtered = filtered[filtered["category"] == category]
    if status != "All":
        filtered = filtered[filtered["status"] == status]
    if contact_stage != "All":
        filtered = filtered[filtered["contact_stage"] == contact_stage]
    if next_action != "All":
        filtered = filtered[filtered["next_action"] == next_action]
    if city != "All":
        filtered = filtered[filtered["city"] == city]
    if source_query != "All":
        filtered = filtered[filtered["source_query"] == source_query]
    if discovery_source != "All":
        filtered = filtered[filtered["source_label"] == discovery_source]
    if website_availability == "Has commercial website":
        filtered = filtered[filtered["has_commercial_website"]]
    elif website_availability == "No commercial website":
        filtered = filtered[~filtered["has_commercial_website"]]
    if review_state != "All":
        filtered = filtered[filtered["review_state"] == review_state]
    if only_unreviewed:
        filtered = filtered[filtered["review_state"] == "Unreviewed"]
    elif review_label != "All":
        filtered = filtered[filtered["review_label"] == review_label]
    if outreach_priority != "All":
        filtered = filtered[filtered["outreach_priority"] == outreach_priority]
    if operator_type != "All":
        filtered = filtered[filtered["operator_type"] == operator_type]
    if recommended_angle != "All":
        filtered = filtered[filtered["recommended_angle"] == recommended_angle]
    if only_good:
        filtered = filtered[filtered["review_label"] == "good"]
    if only_ready_to_contact:
        filtered = filtered[filtered["contact_stage"] == "ready_to_contact"]
    if only_without_manual_notes:
        filtered = filtered[filtered["manual_notes"].fillna("").astype(str).str.strip() == ""]
    if only_real_leads:
        filtered = filtered[filtered["source"].fillna("").astype(str) != "mock_search"]
    if only_denmark_like:
        filtered = filtered[filtered["is_denmark"] | filtered["is_copenhagen_like"]]
    if only_likely_noise:
        filtered = filtered[filtered["likely_noise"]]
    if exclude_likely_noise:
        filtered = filtered[~filtered["likely_noise"]]
    if has_source_query:
        filtered = filtered[filtered["source_query"].apply(has_real_source_query)]
    if has_email:
        filtered = filtered[filtered["contact_email"].ne("")]
    if has_contact_page:
        filtered = filtered[filtered["contact_page"].ne("")]
    if only_with_linkedin:
        filtered = filtered[filtered["linkedin_url"].ne("")]
    if min_selected is not None:
        filtered = filtered[filtered["lead_score"].fillna(min_selected - 1) >= int(min_selected)]
    return filtered


def apply_filters(dataframe: pd.DataFrame) -> pd.DataFrame:
    """Apply sidebar filters to the dataframe."""
    st.sidebar.subheader("Filters")
    text_query = st.sidebar.text_input("Search company or commercial website").strip().lower()
    discovery_source = st.sidebar.selectbox(
        "Discovery source",
        ["All"] + sorted(dataframe["source_label"].dropna().astype(str).unique().tolist()),
    )
    website_availability = st.sidebar.selectbox("Website availability", WEBSITE_AVAILABILITY_OPTIONS)
    review_state = st.sidebar.selectbox("Review state", REVIEW_STATE_OPTIONS)
    review_label = st.sidebar.selectbox("Review label", ["All"] + fetch_distinct_values("review_label"))
    contact_stage = st.sidebar.selectbox("Contact stage", get_filter_options("contact_stage"))
    outreach_priority = st.sidebar.selectbox(
        "Qualification priority",
        ["All"] + fetch_distinct_values("outreach_priority"),
    )
    operator_type = st.sidebar.selectbox("Operator type", get_filter_options("operator_type"))
    recommended_angle = st.sidebar.selectbox("Recommended angle", get_filter_options("recommended_angle"))
    min_selected: int | None = None

    with st.sidebar.expander("Advanced filters", expanded=False):
        lead_scores = dataframe["lead_score"].dropna()
        if not lead_scores.empty:
            min_score = int(lead_scores.min())
            max_score = int(lead_scores.max())
            min_selected = int(
                st.number_input(
                    "Lead score minimum",
                    min_value=min_score,
                    max_value=max_score,
                    value=min_score,
                    step=1,
                )
            )
        category = st.selectbox("Category", get_filter_options("category"))
        city = st.selectbox("City", get_filter_options("city"))
        status = st.selectbox("Status", get_filter_options("status"))
        next_action = st.selectbox("Next action", get_filter_options("next_action"))
        source_query = st.selectbox("Source query", get_filter_options("source_query"))
        only_real_leads = st.checkbox("Only real leads")
        only_unreviewed = st.checkbox("Only unreviewed")
        only_good = st.checkbox("Only leads marked good")
        only_ready_to_contact = st.checkbox("Only leads ready_to_contact")
        only_without_manual_notes = st.checkbox("Only leads with no manual notes")
        only_denmark_like = st.checkbox("Only Denmark-like")
        only_likely_noise = st.checkbox("Only likely noise")
        exclude_likely_noise = st.checkbox("Exclude likely noise")
        has_source_query = st.checkbox("Only leads with source query")
        has_email = st.checkbox("Only leads with email")
        has_contact_page = st.checkbox("Only leads with contact page")
        only_with_linkedin = st.checkbox("Only leads with LinkedIn")

    return filter_review_dataframe(
        dataframe,
        text_query=text_query,
        review_label=review_label,
        contact_stage=contact_stage,
        outreach_priority=outreach_priority,
        operator_type=operator_type,
        recommended_angle=recommended_angle,
        category=category,
        city=city,
        status=status,
        next_action=next_action,
        source_query=source_query,
        discovery_source=discovery_source,
        website_availability=website_availability,
        review_state=review_state,
        only_real_leads=only_real_leads,
        only_unreviewed=only_unreviewed,
        only_good=only_good,
        only_ready_to_contact=only_ready_to_contact,
        only_without_manual_notes=only_without_manual_notes,
        only_denmark_like=only_denmark_like,
        only_likely_noise=only_likely_noise,
        exclude_likely_noise=exclude_likely_noise,
        has_source_query=has_source_query,
        has_email=has_email,
        has_contact_page=has_contact_page,
        only_with_linkedin=only_with_linkedin,
        min_selected=min_selected,
    )


def apply_domain_outreach_exclusion(
    dataframe: pd.DataFrame, exhausted_domains: set[str] | list[str]
) -> pd.DataFrame:
    """Exclude contacted/discarded rows and domains exhausted by outreach history."""
    if dataframe.empty:
        return dataframe
    exhausted = {_normalize_domain_key(domain) for domain in exhausted_domains}
    exhausted.discard("")
    filtered = dataframe.copy()
    filtered = filtered[~filtered["contact_stage"].isin(["discarded", "contacted"])]
    if exhausted:
        domains = filtered["domain"].fillna("").astype(str).map(_normalize_domain_key)
        filtered = filtered[~domains.isin(exhausted)]
    return filtered


def build_dashboard_run_kwargs(
    *,
    search_mode: str,
    dry_run: bool,
    structured_result_limit: int | None = None,
    structured_result_offset: int = 0,
    structured_bbox: tuple[float, float, float, float] = DEFAULT_EXAMPLE_BBOX,
) -> dict[str, object]:
    """Return safe hunter kwargs for dashboard-triggered discovery."""
    run_kwargs: dict[str, object] = {"dry_run": bool(dry_run)}
    if search_mode == "osm":
        if structured_result_limit is not None:
            run_kwargs["candidate_limit"] = int(structured_result_limit)
        run_kwargs["candidate_offset"] = int(structured_result_offset)
        run_kwargs["structured_bbox"] = structured_bbox
    return run_kwargs


def is_actionable_lead(dataframe: pd.DataFrame) -> pd.Series:
    """Return mask of leads with at least one direct contact path."""
    return (
        dataframe["contact_email"].fillna("").astype(str).str.strip().ne("")
        | dataframe["phone"].fillna("").astype(str).str.strip().ne("")
        | dataframe["contact_page"].fillna("").astype(str).str.strip().ne("")
        | dataframe["linkedin_url"].fillna("").astype(str).str.strip().ne("")
    )


def sort_for_review(dataframe: pd.DataFrame) -> pd.DataFrame:
    """Return the current filtered set ordered for weekly review work."""
    if dataframe.empty:
        return dataframe

    priority_rank = {"high": 3, "medium": 2, "low": 1}

    sorted_frame = dataframe.copy()
    sorted_frame["sort_priority"] = (
        sorted_frame["outreach_priority"].fillna("").astype(str).map(priority_rank).fillna(0)
    )
    sorted_frame["sort_score"] = pd.to_numeric(sorted_frame["lead_score"], errors="coerce")
    sorted_frame["sort_score_missing"] = sorted_frame["sort_score"].isna().astype(int)
    recent_source = (
        sorted_frame["last_seen_at"].replace("", pd.NA)
        .fillna(sorted_frame["first_seen_at"].replace("", pd.NA))
        .fillna(sorted_frame["created_at"].replace("", pd.NA))
    )
    sorted_frame["sort_recent"] = pd.to_datetime(recent_source, errors="coerce", utc=True).fillna(
        pd.Timestamp(0, tz="UTC")
    )

    sorted_frame = sorted_frame.sort_values(
        by=[
            "sort_score_missing",
            "sort_score",
            "sort_priority",
            "sort_recent",
            "id",
        ],
        ascending=[True, False, False, False, False],
        kind="stable",
    )
    return sorted_frame.drop(
        columns=[
            "sort_score_missing",
            "sort_priority",
            "sort_score",
            "sort_recent",
        ]
    )


def render_metrics(dataframe: pd.DataFrame) -> None:
    """Render a compact operator-first summary line."""
    review_labels = dataframe["review_label"].fillna("").astype(str).str.strip()
    unreviewed_count = int((review_labels == "").sum())
    ready_to_contact_count = int(dataframe["contact_stage"].fillna("").eq("ready_to_contact").sum())
    contacted_count = int(dataframe["contacted_at"].ne("").sum())
    high_priority_open = int(
        (
            dataframe["outreach_priority"].fillna("").eq("high")
            & dataframe["contact_stage"].fillna("new").isin(ATTENTION_STAGE_VALUES)
            & ~dataframe["likely_noise"]
        ).sum()
    )
    noisy_review_count = int(((review_labels == "") & dataframe["likely_noise"]).sum())
    weak_query_rows = fetch_query_result_intelligence(limit=100)
    weak_query_count = sum(
        1
        for row in weak_query_rows
        if int(row.get("total_results") or 0) > 0
        and (int(row.get("inserted_leads") or 0) + int(row.get("updated_leads") or 0)) == 0
    )
    st.caption(
        " · ".join(
            [
                f"Unreviewed: {unreviewed_count}",
                f"High-priority open: {high_priority_open}",
                f"Ready to contact: {ready_to_contact_count}",
                f"Contacted: {contacted_count}",
                f"Noisy leads: {noisy_review_count}",
                f"Weak queries: {weak_query_count}",
            ]
        )
    )


def render_overview_snapshot(dataframe: pd.DataFrame) -> None:
    """Render broader supporting metrics below the operator summary."""
    total_leads = len(dataframe)
    statuses = dataframe["status"].fillna("unknown").astype(str).tolist()
    categories = dataframe["category"].fillna("unknown").astype(str).tolist()
    review_labels = dataframe["review_label"].fillna("").astype(str).str.strip()
    reviewed_count = int((review_labels != "").sum())
    has_email_count = int(dataframe["contact_email"].ne("").sum())
    has_contact_page_count = int(dataframe["contact_page"].ne("").sum())
    denmark_like_count = int((dataframe["is_denmark"] | dataframe["is_copenhagen_like"]).sum())
    likely_noise_count = int(dataframe["likely_noise"].sum())
    linkedin_count = int(dataframe["linkedin_url"].ne("").sum())
    contacted_count = int(dataframe["contacted_at"].ne("").sum())
    replied_count = int(dataframe["replied_at"].ne("").sum())
    label_counts = review_labels.replace("", pd.NA).dropna().value_counts()

    with st.expander("Overview snapshot", expanded=False):
        summary = st.columns(5)
        summary[0].metric("Leads with email", has_email_count)
        summary[1].metric("Leads with contact page", has_contact_page_count)
        summary[2].metric("Reviewed leads", reviewed_count)
        summary[3].metric("Leads with LinkedIn", linkedin_count)
        summary[4].metric(
            "Reply rate",
            f"{(replied_count / contacted_count * 100):.0f}%" if contacted_count else "0%",
        )

        review_column, status_column, category_column, geo_column = st.columns([1.1, 1.1, 1.4, 1.2])
        review_column.markdown("**Review labels**")
        review_column.markdown(
            "\n".join(f"- {label}: {int(label_counts.get(label, 0))}" for label in REVIEW_LABEL_OPTIONS)
            if total_leads
            else "- none"
        )
        status_column.markdown("**Leads by status**")
        status_column.markdown(format_counts(statuses) if statuses else "- none")
        category_column.markdown("**Leads by category**")
        category_column.markdown(format_counts(categories) if categories else "- none")
        geo_column.markdown("**Geography and noise**")
        geo_column.markdown(
            "\n".join(
                [
                    f"- denmark-like: {denmark_like_count}",
                    f"- likely noise: {likely_noise_count}",
                    f"- contacted: {contacted_count}",
                    f"- replied: {replied_count}",
                ]
            )
            if total_leads
            else "- none"
        )


def render_query_summary(dataframe: pd.DataFrame) -> None:
    """Render a compact view of query performance in the current filtered set."""
    if dataframe.empty or "source_query" not in dataframe:
        return

    review_labels = dataframe["review_label"].fillna("").astype(str).str.strip().str.lower()
    query_frame = dataframe.assign(
        source_query_clean=dataframe["source_query"].fillna("").astype(str).str.strip(),
        has_email=dataframe["contact_email"].ne(""),
        good=review_labels.eq("good").astype(int),
        maybe=review_labels.eq("maybe").astype(int),
        bad=review_labels.eq("bad").astype(int),
        contacted=dataframe["contacted_at"].ne("").astype(int),
        replied=dataframe["replied_at"].ne("").astype(int),
        likely_noise_count=dataframe["likely_noise"].astype(int),
    )
    known_query_frame = query_frame[query_frame["source_query_clean"].apply(has_real_source_query)]
    unknown_rows = int((~query_frame["source_query_clean"].apply(has_real_source_query)).sum())

    if not known_query_frame.empty:
        summary = (
            known_query_frame.groupby("source_query_clean", dropna=False)
        .agg(
            lead_count=("id", "count"),
            with_email=("has_email", "sum"),
            contacted=("contacted", "sum"),
            replied=("replied", "sum"),
            good=("good", "sum"),
            maybe=("maybe", "sum"),
            bad=("bad", "sum"),
            likely_noise=("likely_noise_count", "sum"),
            avg_lead_score=("lead_score", "mean"),
        )
            .sort_values(["replied", "contacted", "good", "lead_count"], ascending=[False, False, False, False])
            .reset_index()
            .head(10)
        )
        summary["avg_lead_score"] = summary["avg_lead_score"].round(1)
        summary["reply_rate"] = summary.apply(
            lambda row: f"{(row['replied'] / row['contacted'] * 100):.0f}%"
            if row["contacted"]
            else "0%",
            axis=1,
        )

        st.markdown("**Query performance in current view**")
        st.dataframe(
            summary.rename(columns={"source_query_clean": "source_query"}),
            hide_index=True,
            width="stretch",
        )

    if unknown_rows:
        unknown_frame = query_frame[~query_frame["source_query_clean"].apply(has_real_source_query)]
        st.caption(
            "Unknown-query rows are older leads without recoverable query provenance. "
            "They are kept visible, but not invented or backfilled from guesswork."
        )
        st.markdown(
            "\n".join(
                [
                    "**Unknown query rows in current view**",
                    f"- total: {unknown_rows}",
                    f"- contacted: {int(unknown_frame['contacted'].sum())}",
                    f"- replied: {int(unknown_frame['replied'].sum())}",
                    f"- good: {int(unknown_frame['good'].sum())}",
                    f"- likely noise: {int(unknown_frame['likely_noise_count'].sum())}",
                ]
            )
        )


def render_workflow_summary(dataframe: pd.DataFrame) -> None:
    """Render compact counts for contact stages, next actions, and outreach activity."""
    if dataframe.empty:
        return

    stage_counts = dataframe["contact_stage"].fillna("new").astype(str).value_counts()
    next_action_counts = (
        dataframe["next_action"]
        .fillna("")
        .astype(str)
        .str.strip()
        .replace("", pd.NA)
        .dropna()
        .value_counts()
    )
    channel_counts = (
        dataframe["outreach_channel"]
        .fillna("")
        .astype(str)
        .str.strip()
        .replace("", pd.NA)
        .dropna()
        .value_counts()
    )

    stage_column, action_column, channel_column = st.columns(3)
    stage_column.markdown("**Contact stages in current view**")
    stage_column.markdown(
        "\n".join(f"- {stage}: {count}" for stage, count in stage_counts.items())
        if not stage_counts.empty
        else "- none"
    )
    action_column.markdown("**Next actions in current view**")
    action_column.markdown(
        "\n".join(f"- {action}: {count}" for action, count in next_action_counts.items())
        if not next_action_counts.empty
        else "- none"
    )
    channel_column.markdown("**Outreach channels in current view**")
    channel_column.markdown(
        "\n".join(f"- {channel}: {count}" for channel, count in channel_counts.items())
        if not channel_counts.empty
        else "- none"
    )


def render_recent_runs() -> None:
    """Render a compact persisted hunter run history table."""
    recent_runs = fetch_recent_run_result_summary(limit=8)
    if not recent_runs:
        return

    st.markdown("**Recent hunter runs**")
    render_guidance("Use recent runs to see whether the latest hunt was productive before you decide to rerun discovery.")
    runs_frame = pd.DataFrame(recent_runs)
    st.dataframe(
        runs_frame[
            [
                "id",
                "created_at",
                "city",
                "search_mode",
                "query_count",
                "stored_results",
                "inserted_leads",
                "updated_leads",
                "duplicate_existing",
                "likely_noise",
                "extraction_failed",
            ]
        ],
        hide_index=True,
        width="stretch",
    )


def render_query_performance_history() -> None:
    """Render all-time query performance from SQLite."""
    rows = fetch_query_performance(limit=12)
    if not rows:
        return

    frame = pd.DataFrame(rows)
    frame["reply_rate"] = frame.apply(
        lambda row: f"{(row['replied_count'] / row['contacted_count'] * 100):.0f}%"
        if row["contacted_count"]
        else "0%",
        axis=1,
    )
    st.markdown("**All-time query performance**")
    st.dataframe(frame, hide_index=True, width="stretch")


def render_search_result_intelligence() -> None:
    """Render all-time search-result intelligence from persisted raw results."""
    rows = fetch_query_result_intelligence(limit=12)
    if not rows:
        st.caption(
            "Result-level search analytics will appear after v0.6 hunter runs create `search_results` rows."
        )
        return

    frame = pd.DataFrame(rows)
    frame["usable_leads"] = frame["inserted_leads"] + frame["updated_leads"]
    frame["usable_lead_rate"] = frame.apply(
        lambda row: f"{(row['usable_leads'] / row['total_results'] * 100):.0f}%"
        if row["total_results"]
        else "0%",
        axis=1,
    )
    frame["reply_rate"] = frame.apply(
        lambda row: f"{(row['replied_count'] / row['contacted_count'] * 100):.0f}%"
        if row["contacted_count"]
        else "0%",
        axis=1,
    )
    st.markdown("**Query conversion from raw search results**")
    render_guidance("Use query conversion to spot searches that return usable leads versus searches that mostly produce duplicates or weak results.")
    st.dataframe(frame, hide_index=True, width="stretch")
    st.caption(
        "Rows with `unknown_query` reflect older leads without full result-level history. "
        "v0.6 analytics are strongest for runs captured after `search_results` was added."
    )


def render_noisy_domain_summary() -> None:
    """Render domains that repeatedly produce low-value search results."""
    st.markdown("**Noisy domains from persisted search results**")
    render_guidance("Domains listed here may be candidates for suppression in a later calibration pass. For now, use them to understand where search noise is coming from.")
    rows = fetch_noisy_domain_summary(limit=10)
    if not rows:
        st.caption("No noisy domains have been identified from persisted result outcomes yet.")
        return

    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def render_outreach_history(selected_row: pd.Series | None) -> None:
    """Render recent outreach events for the selected lead."""
    if selected_row is None:
        return

    events = fetch_outreach_events(int(selected_row["id"]), limit=12)
    st.markdown("**Recorded workflow events**")
    if not events:
        st.info("No outreach events have been recorded for this lead yet.")
        return

    frame = pd.DataFrame(events)
    st.dataframe(
        frame[["created_at", "event_type", "channel", "note"]],
        hide_index=True,
        width="stretch",
    )


def render_controls() -> None:
    """Render dashboard actions for running and maintaining the local database."""
    st.subheader("Discovery controls")
    render_guidance("Run discovery when you need new candidates. Keep dry run enabled when you want to inspect results without changing the saved database.")
    selected_mode = st.selectbox(
        "Discovery mode",
        SEARCH_MODE_OPTIONS,
        index=SEARCH_MODE_OPTIONS.index(st.session_state.get("search_mode", "auto")),
        help="Use Brave or DDGS for web discovery, mock for deterministic demos, and OSM for structured physical-business discovery.",
    )
    st.session_state["search_mode"] = selected_mode
    dry_run = st.checkbox(
        "Dry run",
        value=bool(st.session_state.get("dashboard_dry_run", True)),
        help="Discovery and qualification still run, but database changes are kept in an isolated in-memory clone.",
    )
    st.session_state["dashboard_dry_run"] = dry_run

    structured_result_limit: int | None = None
    structured_result_offset = 0
    if selected_mode == "osm":
        with st.container(border=True):
            st.caption("Structured-source controls")
            structured_result_limit = int(
                st.number_input(
                    "Structured result limit",
                    min_value=1,
                    value=int(st.session_state.get("dashboard_structured_result_limit", 25)),
                    step=1,
                )
            )
            structured_result_offset = int(
                st.number_input(
                    "Structured result offset",
                    min_value=0,
                    value=int(st.session_state.get("dashboard_structured_result_offset", 0)),
                    step=1,
                )
            )
            st.session_state["dashboard_structured_result_limit"] = structured_result_limit
            st.session_state["dashboard_structured_result_offset"] = structured_result_offset

    run_kwargs = build_dashboard_run_kwargs(
        search_mode=selected_mode,
        dry_run=dry_run,
        structured_result_limit=structured_result_limit,
        structured_result_offset=structured_result_offset,
    )
    column_run, column_dedup, column_audit, column_refresh = st.columns(4)

    if column_run.button("Run discovery", type="primary", width="stretch"):
        with st.spinner("Running lead hunter..."):
            st.session_state["last_hunter_summary"] = run_hunter_now(selected_mode, run_kwargs=run_kwargs)
        st.rerun()

    if column_dedup.button("Deduplicate database", width="stretch"):
        with st.spinner("Cleaning historical duplicates..."):
            st.session_state["last_dedup_summary"] = run_deduplication()
        st.rerun()

    if column_audit.button("Audit domain duplicates", width="stretch"):
        with st.spinner("Analyzing domain duplicates..."):
            st.session_state["last_domain_audit"] = run_domain_audit()
        st.rerun()

    if column_refresh.button("Refresh leads", width="stretch"):
        st.rerun()


def render_last_run_summary() -> None:
    """Render the latest hunter, deduplication, and audit summaries."""
    hunter_summary = st.session_state.get("last_hunter_summary")
    dedup_summary = st.session_state.get("last_dedup_summary")
    audit_summary = st.session_state.get("last_domain_audit")

    if not hunter_summary and not dedup_summary and audit_summary is None:
        return

    st.markdown("**Latest local actions**")

    if hunter_summary:
        st.markdown("**Hunter**")
        st.markdown(
            "\n".join(
                [
                    f"- timestamp: {hunter_summary['timestamp']}",
                    f"- run id: {hunter_summary['run_id']}",
                    f"- discovery mode: {hunter_summary['search_mode']}",
                    f"- dry run: {'yes' if hunter_summary.get('dry_run') else 'no'}",
                    f"- processed results: {hunter_summary['processed_results']}",
                    f"- inserted leads: {hunter_summary['inserted_leads']}",
                    f"- updated leads: {hunter_summary['updated_leads']}",
                    f"- skipped duplicates: {hunter_summary['skipped_duplicates']}",
                    f"- likely noise results: {hunter_summary.get('likely_noise_results', 0)}",
                    f"- ignored non-company results: {hunter_summary.get('ignored_non_company_results', 0)}",
                    f"- extraction failures: {hunter_summary.get('extraction_failed_results', 0)}",
                    f"- total leads in database: {hunter_summary['total_leads_in_database']}",
                ]
            )
        )

    if dedup_summary:
        st.markdown("**Deduplication**")
        st.markdown(
            "\n".join(
                [
                    f"- timestamp: {dedup_summary['timestamp']}",
                    f"- websites deduplicated: {dedup_summary['websites_deduplicated']}",
                    f"- rows removed: {dedup_summary['rows_removed']}",
                    f"- total leads in database: {dedup_summary['total_leads_in_database']}",
                ]
            )
        )

    if audit_summary is not None:
        st.markdown("**Domain Duplicate Audit**")
        if not audit_summary:
            st.success("No domain-level duplicates found.")
        else:
            frame = pd.DataFrame(audit_summary)
            st.warning(f"Found {len(audit_summary)} domains with multiple records.")
            st.dataframe(
                frame[["domain", "count", "company_names", "stages"]],
                hide_index=True,
                width="stretch",
            )


def render_lead_details(dataframe: pd.DataFrame) -> pd.Series | None:
    """Render the current lead details and return the selected row."""
    if dataframe.empty:
        return None

    st.subheader("Review candidate")
    render_guidance("Use this area to inspect one candidate at a time, confirm it is a valid business, then accept or reject it before any downstream workflow.")
    if st.session_state.pop(RESET_SELECTED_LEAD_KEY, False):
        st.session_state.pop("selected_lead_id", None)
    lead_ids = [int(lead_id) for lead_id in dataframe["id"].tolist()]
    current_lead_id = st.session_state.get("selected_lead_id")
    if current_lead_id not in lead_ids:
        current_lead_id = lead_ids[0]
        st.session_state["selected_lead_id"] = current_lead_id

    label_map = {
        int(row.id): f"{int(row.id)} - {row.company_name} ({row.contact_stage})"
        for row in dataframe[["id", "company_name", "contact_stage"]].itertuples(index=False)
    }
    lead_id = st.selectbox(
        "Select lead",
        lead_ids,
        index=lead_ids.index(current_lead_id),
        format_func=lambda item: label_map[item],
        key="selected_lead_id",
    )
    selected_row = dataframe[dataframe["id"] == lead_id].iloc[0]

    # Secondary safety warning for non-main-queue contexts.
    domain = _normalize_domain_key(selected_row.get("domain"))
    if domain and selected_row.get("contact_stage") != "contacted":
        exhausted_domains = get_exhausted_outreach_domains()
        other_contacted = fetch_lead_by_domain(domain)
        if (
            domain in exhausted_domains
            and other_contacted
            and other_contacted.get("contact_stage") == "contacted"
            and int(other_contacted["id"]) != int(selected_row["id"])
        ):
            contacted_at = other_contacted.get("contacted_at") or "unknown date"
            st.warning(
                f"⚠️ **This domain has already been contacted**\n\n"
                f"Existing lead: **#{other_contacted['id']} - {other_contacted['company_name']}**\n\n"
                f"Contacted at: {contacted_at}"
            )
        elif domain in exhausted_domains:
            st.warning("⚠️ **This domain has already been contacted**")

    linkedin_url = str(selected_row.get("linkedin_url") or "").strip()
    contact_email = str(selected_row.get("contact_email") or "").strip()
    phone = str(selected_row.get("phone") or "").strip()
    address = str(selected_row.get("address") or "").strip()
    maps_url = str(selected_row.get("maps_url") or "").strip()
    contact_page = str(selected_row.get("contact_page") or "").strip()
    source_label = str(selected_row.get("source_label") or derive_source_label(selected_row.get("source")) or "unknown")
    discovery_mode = str(selected_row.get("discovery_mode") or derive_discovery_mode(selected_row.get("source")) or "unknown")
    commercial_domain = str(selected_row.get("commercial_domain") or "").strip()
    structured_status = str(selected_row.get("structured_record_status") or "").strip()
    lead_score = selected_row.get("lead_score")
    lead_score_label = str(int(lead_score)) if pd.notna(lead_score) else "unknown"
    review_state = str(selected_row.get("review_state") or derive_review_state(selected_row) or "Unreviewed")
    contact_column, identity_column, enrichment_column = st.columns([1.15, 1.15, 1.4])
    contact_column.markdown("**Contact**")
    contact_column.markdown(
        f"**Email:** [{contact_email}](mailto:{contact_email})" if contact_email else "**Email:** not found"
    )
    contact_column.markdown(f"**Phone:** {phone}" if phone else "**Phone:** not found")
    contact_column.markdown(
        f"**Contact page:** [{contact_page}]({contact_page})" if contact_page else "**Contact page:** not found"
    )
    contact_column.markdown(f"**Address:** {address}" if address else "**Address:** not found")
    contact_column.markdown(f"**Maps:** [{maps_url}]({maps_url})" if maps_url else "**Maps:** not found")
    contact_column.markdown(
        "**Contact form:** likely present"
        if bool(selected_row.get("contact_form_detected"))
        else "**Contact form:** not detected"
    )
    contact_column.markdown(
        f"**LinkedIn:** [{linkedin_url}]({linkedin_url})" if linkedin_url else "**LinkedIn:** not found"
    )

    identity_column.markdown("**Discovery**")
    identity_column.markdown(f"**Company:** {selected_row['company_name']}")
    public_website = str(selected_row.get("commercial_website") or _display_website(selected_row.get("website")) or "").strip()
    identity_column.markdown(f"**Source:** {source_label}")
    identity_column.markdown(f"**Mode:** {discovery_mode}")
    identity_column.markdown(f"**Category:** {selected_row.get('category') or 'unknown'}")
    identity_column.markdown(f"**Record type:** {structured_status or 'unknown'}")
    identity_column.markdown(
        f"**Commercial website:** [{public_website}]({public_website})"
        if public_website
        else "**Commercial website:** not available"
    )
    identity_column.markdown(
        f"**Commercial domain:** {commercial_domain}" if commercial_domain else "**Commercial domain:** not available"
    )

    enrichment_column.markdown("**Qualification**")
    enrichment_column.markdown(f"**Review state:** {review_state}")
    enrichment_column.markdown(f"**Lead score:** {lead_score_label}")
    enrichment_column.markdown(f"**Operator type:** {selected_row.get('operator_type') or 'unknown'}")
    enrichment_column.markdown(
        f"**Contactability status:** {selected_row.get('contactability_status') or 'unknown'}"
    )
    enrichment_column.markdown(
        f"**Recommended angle:** {selected_row.get('recommended_angle') or 'unknown'}"
    )
    enrichment_column.markdown(f"**Fit reason:** {selected_row.get('fit_reason') or 'unknown'}")
    enrichment_column.markdown(
        f"**Business summary:** {selected_row.get('business_summary') or 'not available'}"
    )
    enrichment_column.markdown(
        f"**Qualification evidence:** {selected_row.get('offered_services_text') or 'not available'}"
    )

    st.markdown("---")
    action_col1, action_col2, action_col3 = st.columns(3)
    action_col1.button(
        "Accept",
        type="primary",
        key=f"accept_lead_{int(selected_row['id'])}",
        width="stretch",
        on_click=_save_review_label,
        args=(int(selected_row["id"]), "good"),
    )
    action_col2.button(
        "Needs review",
        key=f"maybe_lead_{int(selected_row['id'])}",
        width="stretch",
        on_click=_save_review_label,
        args=(int(selected_row["id"]), "maybe"),
    )
    action_col3.button(
        "Reject",
        key=f"reject_lead_{int(selected_row['id'])}",
        width="stretch",
        on_click=_save_review_label,
        args=(int(selected_row["id"]), "bad"),
    )

    st.markdown("---")
    st.markdown("**Record downstream workflow event (optional)**")
    lead_id = int(selected_row["id"])
    current_channel_for_contact = str(selected_row.get("outreach_channel") or "").strip().lower()
    default_channel = (
        current_channel_for_contact
        if current_channel_for_contact in CONTACT_LOG_CHANNEL_OPTIONS
        else "email"
    )
    col1, col2 = st.columns([1, 2])
    selected_contact_channel = col1.selectbox(
        "Contact channel",
        CONTACT_LOG_CHANNEL_OPTIONS,
        index=CONTACT_LOG_CHANNEL_OPTIONS.index(default_channel),
        key=f"log_contact_channel_{lead_id}",
    )
    message_key = f"log_contact_message_{lead_id}"
    message_sent = col2.text_area(
        "Message sent",
        key=message_key,
        height=100,
        help="Paste the real message sent. Optional but recommended.",
    )
    if st.button("Record contacted event", key=f"mark_contacted_{lead_id}", width="stretch"):
        message = str(message_sent or "").strip()
        if not message:
            st.error("Message cannot be empty.")
            return

        dedupe_guard_key = f"record_outreach_guard_{lead_id}"
        payload_fingerprint = f"{lead_id}|{selected_contact_channel}|{message}"
        now_monotonic = time.monotonic()
        guard = st.session_state.get(dedupe_guard_key)
        if (
            isinstance(guard, dict)
            and guard.get("fingerprint") == payload_fingerprint
            and (now_monotonic - float(guard.get("timestamp", 0.0))) < 2.0
        ):
            st.info("Duplicate click ignored.")
            return
        st.session_state[dedupe_guard_key] = {
            "fingerprint": payload_fingerprint,
            "timestamp": now_monotonic,
        }

        success = mark_lead_contacted(
            lead_id,
            channel=selected_contact_channel,
            message_body=message,
        )
        if success:
            st.session_state[RESET_SELECTED_LEAD_KEY] = True
            _queue_flash_message("success", f"Outreach recorded via {selected_contact_channel}.")
            st.rerun()
        if not success:
            st.error("Outreach not recorded (duplicate or invalid).")

    st.markdown("---")
    st.markdown("**Reject or discard**")
    st.caption("Remove this lead from the active review queue when it is not a valid or useful business record.")
    discard_col1, discard_col2 = st.columns([1, 1])
    discard_reason = discard_col1.selectbox(
        "Reason for discarding",
        DISCARD_REASON_OPTIONS,
        key=f"discard_reason_{lead_id}"
    )
    if discard_col2.button("Discard lead", type="secondary", key=f"btn_discard_{lead_id}", width="stretch"):
        if discard_lead(lead_id, reason=discard_reason):
            st.session_state[RESET_SELECTED_LEAD_KEY] = True
            _queue_flash_message("warning", f"Lead {lead_id} discarded.")
            st.rerun()

    action_links = st.columns(3)
    if public_website:
        action_links[0].link_button("Open website", public_website, width="stretch")
    if contact_page:
        action_links[1].link_button("Open contact page", contact_page, width="stretch")
    if linkedin_url:
        action_links[2].link_button("Open LinkedIn", linkedin_url, width="stretch")

    # Legacy blocks hidden to reduce noise
    if False:
        st.caption("Review classification")
        review_buttons = st.columns(3)
        if review_buttons[0].button("Mark Good", width="stretch"):
            _save_review_label(int(selected_row["id"]), "good")
        st.caption("Workflow progression")
        workflow_buttons = st.columns(5)
        if workflow_buttons[0].button("Mark Reviewed", width="stretch"):
            _save_contact_stage(int(selected_row["id"]), "reviewed")

    with st.expander("More lead context", expanded=False):
        context_left, context_right = st.columns(2)
        context_left.markdown(f"**Source:** {source_label}")
        context_left.markdown(f"**Discovery mode:** {discovery_mode}")
        context_left.markdown(f"**Source query:** {selected_row.get('source_query') or 'unknown'}")
        context_left.markdown(f"**First source query:** {selected_row.get('first_source_query') or 'unknown'}")
        context_left.markdown(f"**Last source query:** {selected_row.get('last_source_query') or 'unknown'}")
        context_left.markdown(f"**First seen at:** {selected_row.get('first_seen_at') or 'unknown'}")
        context_left.markdown(f"**Last seen at:** {selected_row.get('last_seen_at') or 'unknown'}")
        context_left.markdown(
            f"**Last hunter run:** {int(selected_row.get('last_run_id')) if pd.notna(selected_row.get('last_run_id')) else 'unknown'}"
        )

        context_right.markdown(f"**Status:** {selected_row.get('status') or 'unknown'}")
        context_right.markdown(f"**Outreach channel:** {selected_row.get('outreach_channel') or 'none'}")
        context_right.markdown(f"**Last outreach:** {selected_row.get('last_outreach_at') or 'none'}")
        context_right.markdown(f"**Contacted at:** {selected_row.get('contacted_at') or 'none'}")
        context_right.markdown(f"**Replied at:** {selected_row.get('replied_at') or 'none'}")
        context_right.markdown(f"**Created at:** {selected_row.get('created_at') or 'unknown'}")
        context_right.markdown(f"**Denmark-like:** {'yes' if selected_row.get('is_denmark') else 'no'}")
        context_right.markdown(
            f"**Copenhagen-like:** {'yes' if selected_row.get('is_copenhagen_like') else 'no'}"
        )
        context_right.markdown(f"**Likely noise:** {'yes' if selected_row.get('likely_noise') else 'no'}")
        st.text_area(
            "Notes and extraction context",
            value=str(selected_row.get("notes") or ""),
            height=150,
            disabled=True,
        )
        if is_structured_identity(selected_row.get("website")):
            st.caption("Structured identity is stored internally for dedupe/audit and intentionally hidden from the main review surface.")

    with st.expander("Optional downstream drafting", expanded=False):
        st.caption("This is optional. The primary workflow in this dashboard is discovery review and human acceptance or rejection.")
        render_suggested_outreach_context(selected_row)
    return selected_row


def render_status_editor(selected_row: pd.Series | None) -> None:
    """Render a one-lead status editor."""
    if selected_row is None:
        return

    st.subheader("Update Lead Status")

    existing_statuses = sorted(set(fetch_distinct_values("status") + DEFAULT_STATUS_OPTIONS))
    current_status = str(selected_row["status"]) if pd.notna(selected_row["status"]) else "new"
    if current_status not in existing_statuses:
        existing_statuses.append(current_status)
        existing_statuses.sort()
    default_index = existing_statuses.index(current_status)
    new_status = st.selectbox("New status", existing_statuses, index=default_index)

    if st.button("Save status", type="primary"):
        lead_id = int(selected_row["id"])
        if update_lead_status(lead_id, new_status):
            st.success(f"Updated lead {lead_id} to '{new_status}'.")
            st.rerun()
        st.error("Could not update the selected lead.")


def render_workflow_editor(selected_row: pd.Series | None) -> None:
    """Render lightweight CRM controls for the selected lead."""
    if selected_row is None:
        return

    st.subheader("Workflow")
    render_guidance(
        "Use workflow fields after a lead passes basic review. Keep `next_action` practical. These fields update the lead row only and are not written to outreach history. `contacted` is the Lead Engine handoff boundary."
    )
    current_stage = str(selected_row.get("contact_stage") or "new")
    current_action = str(selected_row.get("next_action") or "")
    current_channel = str(selected_row.get("outreach_channel") or "")
    current_manual_notes = str(selected_row.get("manual_notes") or "")

    stage_options = list(CONTACT_STAGE_OPTIONS)
    if current_stage not in stage_options:
        stage_options.append(current_stage)
    action_options = [""] + list(NEXT_ACTION_OPTIONS)
    if current_action and current_action not in action_options:
        action_options.append(current_action)
    channel_options = list(OUTREACH_CHANNEL_OPTIONS)
    if current_channel and current_channel not in channel_options:
        channel_options.append(current_channel)

    workflow_column, notes_column = st.columns([1, 1.4])
    selected_stage = workflow_column.selectbox(
        "Contact stage",
        stage_options,
        index=stage_options.index(current_stage),
    )
    selected_action = workflow_column.selectbox(
        "Next action",
        action_options,
        index=action_options.index(current_action) if current_action in action_options else 0,
        format_func=lambda value: value or "None",
    )
    selected_channel = workflow_column.selectbox(
        "Outreach channel",
        channel_options,
        index=channel_options.index(current_channel) if current_channel in channel_options else 0,
        format_func=lambda value: value or "None",
    )
    manual_notes = notes_column.text_area(
        "Edit manual notes",
        value=current_manual_notes,
        height=160,
    )

    if st.button("Save workflow", type="primary"):
        lead_id = int(selected_row["id"])
        if update_lead_workflow(
            lead_id,
            contact_stage=selected_stage,
            next_action=selected_action or None,
            manual_notes=manual_notes,
            outreach_channel=selected_channel or None,
        ):
            st.success(f"Updated workflow fields for lead {lead_id}.")
            st.rerun()
        st.error("Could not update the selected lead workflow.")


def render_outreach_section(selected_row: pd.Series | None) -> None:
    """Render dynamic outreach drafts for qualified leads."""
    if selected_row is None:
        return

    review_label = str(selected_row.get("review_label") or "").strip().lower()
    contact_stage = str(selected_row.get("contact_stage") or "").strip().lower()
    is_available = review_label == "good" or contact_stage in {"qualified", "ready_to_contact"}

    st.subheader("Outreach Draft")
    render_guidance("Drafts are only for qualified leads. Generate one, edit it locally, then send it manually outside the system.")
    if not is_available:
        st.caption("Outreach drafts become available once the lead is qualified.")
        return

    lead_id = int(selected_row["id"])
    draft_type_key = f"outreach_draft_type_{lead_id}"
    draft_text_key = f"outreach_draft_text_{lead_id}"

    button_email, button_linkedin, button_regenerate = st.columns(3)
    if button_email.button("Generate Email Draft", width="stretch"):
        st.session_state[draft_type_key] = "email"
        draft_text = generate_email_draft(selected_row.to_dict())
        st.session_state[draft_text_key] = draft_text
        create_outreach_event(
            lead_id,
            "drafted",
            channel="email",
            note="Email draft generated locally",
            payload=draft_text,
        )
    if button_linkedin.button("Generate LinkedIn Draft", width="stretch"):
        st.session_state[draft_type_key] = "linkedin"
        draft_text = generate_linkedin_draft(selected_row.to_dict())
        st.session_state[draft_text_key] = draft_text
        create_outreach_event(
            lead_id,
            "drafted",
            channel="linkedin",
            note="LinkedIn draft generated locally",
            payload=draft_text,
        )
    if button_regenerate.button("Regenerate Draft", width="stretch"):
        draft_kind = st.session_state.get(draft_type_key, "email")
        generator = generate_linkedin_draft if draft_kind == "linkedin" else generate_email_draft
        st.session_state[draft_type_key] = draft_kind
        draft_text = generator(selected_row.to_dict())
        st.session_state[draft_text_key] = draft_text
        create_outreach_event(
            lead_id,
            "drafted",
            channel="linkedin" if draft_kind == "linkedin" else "email",
            note=f"{draft_kind.title()} draft regenerated locally",
            payload=draft_text,
        )

    if draft_text_key not in st.session_state:
        st.session_state[draft_type_key] = "email"
        st.session_state[draft_text_key] = generate_email_draft(selected_row.to_dict())

    draft_label = (
        "Email draft"
        if st.session_state.get(draft_type_key) == "email"
        else "LinkedIn draft"
    )
    st.text_area(
        draft_label,
        key=draft_text_key,
        height=220,
    )


def _save_review_label(lead_id: int, review_label: str) -> None:
    """Persist a manual review label and refresh the UI."""
    if update_review_label(lead_id, review_label):
        st.success(f"Updated review label for lead {lead_id} to '{review_label}'.")
        st.rerun()
    st.error("Could not update the selected lead review label.")


def _save_contact_stage(lead_id: int, contact_stage: str, outreach_channel: str | None = None) -> None:
    """Persist a contact stage and refresh the UI."""
    if update_lead_workflow(lead_id, contact_stage=contact_stage, outreach_channel=outreach_channel):
        st.success(f"Updated contact stage for lead {lead_id} to '{contact_stage}'.")
        st.rerun()
    st.error("Could not update the selected lead contact stage.")


def _select_next_lead(lead_ids: list[int], current_lead_id: int) -> None:
    """Advance the selected lead within the current filtered set."""
    if not lead_ids:
        return
    current_index = lead_ids.index(current_lead_id)
    next_index = (current_index + 1) % len(lead_ids)
    st.session_state["selected_lead_id"] = lead_ids[next_index]


def _clamp_selected_archive_lead(lead_ids: list[int]) -> None:
    """Clamp archived lead selection to the current visible archived list."""
    if not lead_ids:
        st.session_state.pop("archive_selected_lead_id", None)
        return
    current_archived_id = st.session_state.get("archive_selected_lead_id")
    if current_archived_id not in lead_ids:
        st.session_state["archive_selected_lead_id"] = lead_ids[0]


def render_table(dataframe: pd.DataFrame) -> None:
    """Render the lead table."""
    if dataframe.empty:
        st.info("No leads match the current filters.")
        return

    display_data = dataframe[DISPLAY_COLUMNS].copy()
    st.dataframe(
        display_data,
        hide_index=True,
        width="stretch",
        column_config={
            "company_name": st.column_config.TextColumn("Company"),
            "review_label": st.column_config.TextColumn("Review"),
            "contact_stage": st.column_config.TextColumn("Stage"),
            "outreach_priority": st.column_config.TextColumn("Priority"),
            "lead_score": st.column_config.NumberColumn("Lead Score", format="%d"),
        },
    )


def render_queue_panel(filtered: pd.DataFrame) -> None:
    """Render the lead queue panel."""
    st.subheader("Review queue")
    st.caption(f"{len(filtered)} leads match the current filters.")
    render_guidance(
        "Use this queue for human review. The default sort pushes the strongest candidates upward, but no lead is accepted automatically."
    )
    render_table(filtered)


def render_review_panel(filtered: pd.DataFrame) -> pd.Series | None:
    """Render the lead review panel."""
    return render_lead_details(filtered)


def render_analysis_sections(filtered: pd.DataFrame) -> None:
    """Render secondary analysis and history below the main work queue."""
    with st.expander("Analysis and Search Intelligence", expanded=False):
        st.caption("These sections support review and discovery decisions, but they are secondary to the queue above.")
        render_guidance(
            "Use these sections after the queue is under control. They help you judge discovery quality, "
            "not replace lead-by-lead review."
        )

        with st.expander("Current view summaries", expanded=False):
            render_query_summary(filtered)
            render_workflow_summary(filtered)

        with st.expander("Recent hunter runs", expanded=False):
            render_recent_runs()

        with st.expander("Query conversion from raw search results", expanded=False):
            render_search_result_intelligence()

        with st.expander("Noisy domains", expanded=False):
            render_noisy_domain_summary()

        with st.expander("All-time query performance", expanded=False):
            render_query_performance_history()


def render_discarded_archive(dataframe: pd.DataFrame) -> None:
    """Render a compact archive for discarded leads below the main workflow."""
    archive_expanded = bool(st.session_state.get(DISCARDED_ARCHIVE_OPEN_KEY, False))
    with st.expander("Discarded leads archive", expanded=archive_expanded):
        st.caption(
            "These leads are hidden from the review queue and are shown here only for audit, correction, or restore."
        )

        discarded = dataframe[dataframe["contact_stage"].fillna("").astype(str) == "discarded"].copy()
        if discarded.empty:
            st.caption("No discarded leads found.")
            return

        discarded = discarded.sort_values(by=["id"], ascending=False)
        st.dataframe(
            discarded[["company_name", "source", "website", "discard_reason"]],
            hide_index=True,
            width="stretch",
        )

        lead_ids = [int(item) for item in discarded["id"].tolist()]
        target_archived_id = st.session_state.pop(ARCHIVE_TARGET_LEAD_KEY, None)
        if target_archived_id is not None:
            st.session_state["archive_selected_lead_id"] = target_archived_id
        _clamp_selected_archive_lead(lead_ids)
        labels = {
            int(row.id): f"{int(row.id)} - {row.company_name}"
            for row in discarded[["id", "company_name"]].itertuples(index=False)
        }
        selected_archived_id = st.selectbox(
            "Archived lead",
            lead_ids,
            format_func=lambda item: labels[item],
            key="archive_selected_lead_id",
        )
        selected_archived_index = lead_ids.index(selected_archived_id)
        nav_col1, nav_col2, nav_col3 = st.columns([1, 1, 2])
        if nav_col1.button(
            "Previous",
            key=f"archive_prev_{selected_archived_id}",
            disabled=selected_archived_index == 0,
            width="stretch",
        ):
            st.session_state[DISCARDED_ARCHIVE_OPEN_KEY] = True
            st.session_state[ARCHIVE_TARGET_LEAD_KEY] = lead_ids[selected_archived_index - 1]
            st.rerun()
        if nav_col2.button(
            "Next",
            key=f"archive_next_{selected_archived_id}",
            disabled=selected_archived_index == len(lead_ids) - 1,
            width="stretch",
        ):
            st.session_state[DISCARDED_ARCHIVE_OPEN_KEY] = True
            st.session_state[ARCHIVE_TARGET_LEAD_KEY] = lead_ids[selected_archived_index + 1]
            st.rerun()
        nav_col3.caption(f"{selected_archived_index + 1} / {len(lead_ids)}")

        selected_archived = discarded[discarded["id"] == selected_archived_id].iloc[0]

        identity_col, reason_col = st.columns([1.2, 1])
        identity_col.markdown(f"**Company:** {selected_archived['company_name']}")
        identity_col.markdown(f"**Source:** {selected_archived.get('source') or 'unknown'}")
        website = _display_website(selected_archived.get("website"))
        identity_col.markdown(f"**Website:** [{website}]({website})" if website else "**Website:** not available")
        reason_col.markdown(
            f"**Current discard reason:** {selected_archived.get('discard_reason') or 'not set'}"
        )

        current_reason = str(selected_archived.get("discard_reason") or "").strip()
        default_reason = current_reason if current_reason in DISCARD_REASON_OPTIONS else "other"
        new_reason = st.selectbox(
            "Update discard reason",
            DISCARD_REASON_OPTIONS,
            index=DISCARD_REASON_OPTIONS.index(default_reason),
            key=f"archive_reason_{selected_archived_id}",
        )
        action_col1, action_col2 = st.columns([1, 1])
        if action_col1.button("Save discard reason", key=f"archive_save_reason_{selected_archived_id}"):
            if update_discard_reason(selected_archived_id, new_reason):
                st.session_state[DISCARDED_ARCHIVE_OPEN_KEY] = True
                _queue_flash_message("success", f"Updated discard reason for lead {selected_archived_id}.")
                st.rerun()
            st.error("Could not update discard reason.")

        if action_col2.button(
            "Restore lead to active queue",
            type="secondary",
            key=f"archive_restore_{selected_archived_id}",
        ):
            if restore_discarded_lead(selected_archived_id):
                st.session_state[DISCARDED_ARCHIVE_OPEN_KEY] = True
                if len(lead_ids) > 1:
                    if selected_archived_index < len(lead_ids) - 1:
                        st.session_state["archive_selected_lead_id"] = lead_ids[selected_archived_index + 1]
                    else:
                        st.session_state["archive_selected_lead_id"] = lead_ids[selected_archived_index - 1]
                else:
                    st.session_state.pop("archive_selected_lead_id", None)
                _queue_flash_message("success", f"Restored lead {selected_archived_id} to active queue.")
                st.rerun()
            st.error("Could not restore lead.")

def main() -> None:
    """Run the Streamlit dashboard."""
    st.set_page_config(page_title="Discovery review dashboard", layout="wide")

    if not DEFAULT_DB_PATH.exists():
        st.warning(
            "The local database was not found. Run `python3 scripts/run_hunter.py` first "
            "to create and populate `data/leads.db`."
        )
        return

    try:
        leads = load_leads()
    except (sqlite3.Error, ValueError) as error:
        st.error(f"Could not load leads from SQLite: {error}")
        return

    if not leads:
        st.info(
            "No leads are stored yet. Run `python3 scripts/run_hunter.py` and return to "
            "the dashboard once data has been captured."
        )
        return

    dataframe = prepare_dataframe(leads)
    filtered = apply_filters(dataframe)
    exhausted_domains = get_exhausted_outreach_domains()
    filtered = apply_domain_outreach_exclusion(filtered, exhausted_domains)
    actionable_mask = is_actionable_lead(filtered)
    review_candidates = sort_for_review(filtered)
    actionable_filtered = sort_for_review(filtered[actionable_mask])
    needs_enrichment_filtered = sort_for_review(filtered[~actionable_mask])

    _render_flash_messages()
    render_metrics(dataframe)
    
    st.title("Discovery review dashboard")
    st.caption("Discover, review, accept or reject, then export or record downstream workflow events.")

    render_queue_panel(actionable_filtered)

    with st.expander("Show leads without contact (needs enrichment)", expanded=False):
        st.caption(f"{len(needs_enrichment_filtered)} leads look valid but still need more contact or website evidence.")
        render_table(needs_enrichment_filtered)
    
    st.markdown("---")
    
    selected_row = render_review_panel(review_candidates)
    if selected_row is not None:
        st.markdown("---")
        render_outreach_history(selected_row)
        
        st.markdown("---")
        current_manual_notes = str(selected_row.get("manual_notes") or "")
        new_notes = st.text_area(
            "Manual notes",
            value=current_manual_notes,
            height=120,
            key=f"notes_panel_{int(selected_row['id'])}",
        )
        if st.button("Save notes", key=f"save_notes_{int(selected_row['id'])}"):
            if update_lead_workflow(int(selected_row["id"]), manual_notes=new_notes):
                st.success("Notes saved.")
                st.rerun()

    st.markdown("---")
    render_discarded_archive(dataframe)

    with st.expander("System controls", expanded=False):
        render_guided_mode_toggle()
        render_controls()


    # Hidden legacy blocks (Fase 2A simplification)
    if False:
        workflow_column, outreach_column = st.columns([1, 1])
        with workflow_column:
            render_workflow_editor(selected_row)
            with st.expander("Advanced status", expanded=False):
                render_status_editor(selected_row)
        with outreach_column:
            render_outreach_section(selected_row)



if __name__ == "__main__":
    main()
