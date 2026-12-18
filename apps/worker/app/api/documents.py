"""Document upload + extraction endpoints.

Endpoints
---------
POST   /deals/{deal_id}/documents/upload                — multi-file PDF upload
POST   /deals/{deal_id}/documents/{doc_id}/extract       — kick off extraction
GET    /deals/{deal_id}/documents/{doc_id}/extraction    — latest extraction result
GET    /deals/{deal_id}/documents                        — list documents on deal
GET    /deals/{deal_id}/documents/{doc_id}/download     — raw bytes (authenticated)
GET    /deals/{deal_id}/documents/{doc_id}/download-url — short-lived link for a new tab
GET    /deals/{deal_id}/documents/{doc_id}/download/signed — HMAC-signed bytes (no session)

The upload route hashes each file, persists to the configured raw
store (local FS or S3), parses the PDF (LlamaParse or PyMuPDF), and
writes a ``documents`` row with status ``UPLOADED``. The extract
route kicks the LangGraph runtime via ``BackgroundTasks`` and
transitions the row through ``CLASSIFYING → EXTRACTING → EXTRACTED``
(or ``FAILED``).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import re
import secrets
import time
from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal
from urllib.parse import quote, urlencode
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..audit import log_audit
from ..auth import AuthContext, get_current_auth, require_role
from ..config import get_settings
from ..auth.context import current_tenant_id
from ..database import (
    advisory_xact_lock,
    end_transaction_before_external_call,
    get_session,
    get_session_factory,
)
from ..engines.historical_baseline import (
    HistoricalYear,
    YoYDelta,
    build_historical_baseline,
    walk_yoy,
)
from ..extraction import ParseError, parse_document
from ..extraction.parser import conversion_hint
from ..services.comp_set_drift import (
    CompSetDriftReportOut,
    compute_comp_set_drift,
    drift_report_to_pydantic,
)
from ..services.deal_confidence import refresh_deal_ai_confidence_best_effort
from ..services.financial_source_rank import (
    FULL_YEAR_DOC_TYPES as _SHARED_FULL_YEAR_DOC_TYPES,
)
from ..services.financial_source_rank import (
    financial_source_sort_key,
)
from ..services.market_comp_set import (
    CompSetDerivation,
    StrMarketInputs,
    build_str_inputs,
    derive_comp_set_from_inputs,
    normalized_hotel_name,
    resolve_report_period_end,
)
from ..services.market_fields import extraction_lane, parse_extraction_records
from ..services.pnl_benchmark_map import map_benchmark_to_categories
from ..storage import S3RawStore, StorageError, get_raw_store
from .deals import _assert_deal_belongs_to_tenant, get_tenant_id

logger = logging.getLogger(__name__)
router = APIRouter()

#: Client-facing names for the ``DocType`` enum tokens. The enum values are
#: wire codes (``PNL_YTD``); copy a reviewer reads uses these.
_DOC_TYPE_LABELS: dict[str, str] = {
    "OM": "Offering Memorandum",
    "T12": "T-12",
    "STR": "STR Report",
    "STR_TREND": "STR Trend Report",
    "STR_SEGMENTATION": "STR Segmentation Report",
    "CBRE_HORIZONS": "CBRE Horizons Forecast",
    "PNL_BENCHMARK": "P&L Benchmark",
    "PORTFOLIO_PNL": "Portfolio P&L",
    "PNL": "Annual P&L",
    "PNL_MONTHLY": "Monthly P&L",
    "PNL_YTD": "Year-to-Date P&L",
    "RENT_ROLL": "Rent Roll",
    "ROOM_MIX": "Room Mix",
    "MARKET_STUDY": "Market Study",
    "CONTRACT": "Contract",
    "INSURANCE": "Insurance",
    "PROPERTY_TAX": "Property Tax",
    "CAPEX": "CapEx / PIP",
    "PROPERTY_INFO": "Property Information",
    "LEASES": "Leases",
    "SURVEYS": "Surveys",
    "DEBT": "Debt / Term Sheet",
    "PARTNERSHIP": "Partnership Agreement",
    "OTHER": "Other",
}


def doc_type_label(doc_type: str | None) -> str:
    """Display name for a ``DocType`` value — never the raw enum token."""
    if not doc_type:
        return "Unclassified"
    code = str(doc_type).upper()
    return _DOC_TYPE_LABELS.get(code, code.replace("_", " ").title())


#: The one sentence a client sees when the semantic-search backfill cannot
#: run on this worker. Which half is missing (chunk table, embeddings key)
#: is operator detail and goes to the log.
SEMANTIC_SEARCH_DISABLED_REASON = "Semantic search is not enabled for this workspace."

#: What a client sees when a document is not on the deal it asked about. The
#: diagnosis (wrong deal / wrong tenant / deleted) is logged, never returned.
DOCUMENT_NOT_FOUND_DETAIL = "Document not found on this deal."
EXTRACTION_NOT_FOUND_DETAIL = "No extraction found for this document on this deal."


# ─────────────────────────── status enum ───────────────────────────


# Lifecycle:
#   PARSING (upload accepted, LlamaParse / PyMuPDF in flight) →
#   UPLOADED (parse done, ready for extraction)              →
#   CLASSIFYING                                              →
#   EXTRACTING                                               →
#   EXTRACTED  (terminal success)
#   PARSE_FAILED / FAILED (terminal failure)
#
# PARSING is new (Sam QA re-test #2): LlamaParse can take 30-60s on
# dense PDFs, which exceeded the inline upload-request budget on
# Vercel/Railway proxies — large OMs were timing out before parse
# completed. Upload now returns 201 immediately at PARSING, and a
# background task drives the row through PARSING → UPLOADED →
# CLASSIFYING → EXTRACTING → EXTRACTED end-to-end. The frontend just
# polls /documents until it sees EXTRACTED (or one of the failure
# states) — no separate /extract trigger required.
DOC_STATUS_PARSING = "PARSING"
DOC_STATUS_UPLOADED = "UPLOADED"
DOC_STATUS_CLASSIFYING = "CLASSIFYING"
DOC_STATUS_EXTRACTING = "EXTRACTING"
DOC_STATUS_EXTRACTED = "EXTRACTED"
DOC_STATUS_PARSE_FAILED = "PARSE_FAILED"
DOC_STATUS_FAILED = "FAILED"

#: FON-91 — statuses that mean "a background task owns this row right
#: now". A row that stays in one of these longer than
#: ``EXTRACTION_STUCK_MINUTES`` has lost its task (worker redeploy, task
#: cancelled, unhandled BaseException); the watchdog in
#: ``services.extraction_watchdog`` marks it FAILED / ``timeout`` and the
#: /extract + /reprocess endpoints accept a retry on it (and refuse one on
#: a fresher row so two pipelines never run on one document).
DOC_PROCESSING_STATUSES: frozenset[str] = frozenset(
    {DOC_STATUS_PARSING, DOC_STATUS_CLASSIFYING, DOC_STATUS_EXTRACTING}
)

#: Human stage names for log lines, error messages and the audit trail.
DOC_STAGE_LABELS: dict[str, str] = {
    DOC_STATUS_PARSING: "Parsing",
    DOC_STATUS_UPLOADED: "Uploaded",
    DOC_STATUS_CLASSIFYING: "Classifying",
    DOC_STATUS_EXTRACTING: "Extracting",
    DOC_STATUS_EXTRACTED: "Extracted",
    DOC_STATUS_PARSE_FAILED: "Parse failed",
    DOC_STATUS_FAILED: "Failed",
}


def _stage_label(status: str | None) -> str:
    return DOC_STAGE_LABELS.get((status or "").upper(), status or "unknown")


# FON-91 — the id of the background job currently driving a document.
# Set by ``_run_parse_and_extract`` / ``_run_extraction_pipeline`` so every
# stage log line (PARSING → UPLOADED → CLASSIFYING → EXTRACTING →
# EXTRACTED / FAILED) can be joined back to one job; ``None`` on request
# paths.
_extraction_job_id: ContextVar[str | None] = ContextVar(
    "fondok_extraction_job_id", default=None
)


def _job_tag() -> str:
    return _extraction_job_id.get() or "-"


_STATUS_CHANGED_AT_CACHE_KEY = "fondok_documents_has_status_changed_at"


async def _documents_has_status_changed_at(session: AsyncSession) -> bool:
    """Does the live ``documents`` table carry ``status_changed_at`` (FON-91)?

    Same catalog-introspection pattern as ``_documents_has_doc_subtype``:
    a failed probe SELECT would poison the open transaction, so we read
    the catalog instead. Any failure answers False — status writes then
    skip the stamp and readers fall back to ``uploaded_at``. Memoised on
    ``session.info``.
    """
    try:
        cached = session.info.get(_STATUS_CHANGED_AT_CACHE_KEY)
    except Exception:
        cached = None
    if isinstance(cached, bool):
        return cached
    try:
        is_sqlite = (
            session.bind is not None and session.bind.dialect.name == "sqlite"
        )
        if is_sqlite:
            rows = await session.execute(text("PRAGMA table_info(documents)"))
            have = {str(r[1]).lower() for r in rows.fetchall()}
        else:
            rows = await session.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'documents'"
                )
            )
            have = {str(r[0]).lower() for r in rows.fetchall()}
        answer = "status_changed_at" in have
    except Exception:
        answer = False
    if not answer:
        logger.debug(
            "documents: status_changed_at column absent — status writes "
            "unstamped; stuck-row age falls back to uploaded_at"
        )
    with contextlib.suppress(Exception):
        session.info[_STATUS_CHANGED_AT_CACHE_KEY] = answer
    return answer


def _timestamp_bind(session: AsyncSession, value: datetime) -> Any:
    """Bind value for a timestamp column on either dialect — SQLite stores
    TEXT (ISO-8601 so it round-trips through ``_coerce_timestamp``),
    Postgres takes the datetime."""
    is_sqlite = session.bind is not None and session.bind.dialect.name == "sqlite"
    return value.astimezone(UTC).isoformat() if is_sqlite else value


async def _status_stamp(
    session: AsyncSession, *, now: datetime | None = None
) -> tuple[str, dict[str, Any]]:
    """SQL fragment + bind params that stamp ``status_changed_at`` on a
    status write — ``("", {})`` on a schema without the column.

    Usage: ``frag, params = await _status_stamp(session)``, then splice
    ``{frag}`` after ``SET status = :s`` in the (tenant-scoped, as always)
    UPDATE and spread ``**params`` into its bind dict.
    """
    if not await _documents_has_status_changed_at(session):
        return "", {}
    return ", status_changed_at = :status_at", {
        "status_at": _timestamp_bind(session, now or _now())
    }


async def _with_status_changed_at(session: AsyncSession, sql: str) -> str:
    """Fill the ``/*status_changed_at*/`` marker in a documents SELECT with
    the real column, or a NULL stand-in on a schema without it."""
    col = (
        ", status_changed_at"
        if await _documents_has_status_changed_at(session)
        else ", NULL AS status_changed_at"
    )
    return sql.replace("/*status_changed_at*/", col)


def _coerce_timestamp(value: Any) -> datetime | None:
    """Postgres returns tz-aware datetimes; SQLite returns the TEXT we (or
    ``CURRENT_TIMESTAMP``) wrote. Naive values are read as UTC."""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        raw = value.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            return None
    else:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _status_age_minutes(
    row: Mapping[str, Any], *, now: datetime | None = None
) -> float | None:
    """Minutes since the row's status last changed — ``status_changed_at``
    first, ``uploaded_at`` when the column is absent / NULL (a fresh
    upload's first status IS its upload). ``None`` when neither parses."""
    since = _coerce_timestamp(row.get("status_changed_at")) or _coerce_timestamp(
        row.get("uploaded_at")
    )
    if since is None:
        return None
    now = (now or _now()).astimezone(UTC)
    return max(0.0, (now - since).total_seconds() / 60.0)


def _merge_error_payload(
    raw: Any, *, error_kind: str, error_message: str, **extra: Any
) -> dict[str, Any]:
    """Merge a typed failure into an ``extraction_data`` blob (dict, JSON
    text or NULL) without dropping the parse-stage payload."""
    data: dict[str, Any] = {}
    if isinstance(raw, dict):
        data = dict(raw)
    elif isinstance(raw, str) and raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                data = dict(parsed)
        except (json.JSONDecodeError, TypeError):
            data = {}
    data["error_kind"] = error_kind
    data["error_message"] = error_message
    for k, v in extra.items():
        if v is not None:
            data[k] = v
    return data


#: Keys a failure writes into ``documents.extraction_data`` (the
#: ``_merge_error_payload`` / parse-failure / 0-field writers). A successful
#: extraction removes every one of them: a completed row carries no failure.
EXTRACTION_FAILURE_KEYS: tuple[str, ...] = (
    "error_kind",
    "error_message",
    "error_raw",
    "failed_from_status",
    "failed_job_id",
)
#: Audit action when a job completes a document someone else had already
#: failed while it ran (the FON-91 watchdog's ``timeout``, typically).
AUDIT_COMPLETED_AFTER_FAILURE = "document.extraction_completed_after_failure"


async def _settle_failure_state_on_completion(
    session: AsyncSession, *, doc_id: str, deal_id: str, tenant_id: str
) -> None:
    """Make a completing extraction's row consistent, inside the caller's
    persist transaction (before it sets ``EXTRACTED`` and commits).

    Incident 2026-11-03 (doc 21eece07): the watchdog failed the row as
    ``timeout`` at 30 minutes; the job finished at 60 and set ``EXTRACTED``,
    but ``extraction_data.error_kind='timeout'`` stayed — a row both
    extracted and failed. Decision: **completion wins**. The job produced and
    persisted a real extraction, so the row's status is ``EXTRACTED`` and
    every :data:`EXTRACTION_FAILURE_KEYS` entry is removed (the same clean-up
    applies to a stale error left by an earlier failed attempt that a
    ``POST .../extract`` retry, which does not re-parse, has now fixed).
    When the row was ``FAILED`` under the running job (it is ``EXTRACTING``
    otherwise — this job stamped it), or it still carries the watchdog's
    ``timeout`` verdict (a Retry may have re-stamped it EXTRACTING since),
    the superseded failure is recorded in
    ``audit_log`` (:data:`AUDIT_COMPLETED_AFTER_FAILURE`, ``before`` = the
    failure, ``after`` = ``EXTRACTED``) so the watchdog's earlier audit row is
    not left as the last word. On Postgres the row is read ``FOR UPDATE`` so
    a watchdog write cannot slip between this read and the status update.
    """
    from ..database import is_sqlite_session

    lock = "" if is_sqlite_session(session) else " FOR UPDATE"
    row = (
        await session.execute(
            text(
                "SELECT status, extraction_data FROM documents "
                f"WHERE id = :id AND tenant_id = :tenant{lock}"
            ),
            {"id": doc_id, "tenant": str(tenant_id)},
        )
    ).first()
    if row is None:
        return
    status_now = str(row._mapping.get("status") or "")
    raw = row._mapping.get("extraction_data")
    data: dict[str, Any] | None = None
    if isinstance(raw, dict):
        data = dict(raw)
    elif isinstance(raw, str) and raw:
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            parsed = None
        data = dict(parsed) if isinstance(parsed, dict) else None
    stale = {k: data[k] for k in EXTRACTION_FAILURE_KEYS if data and k in data}
    if stale and data is not None:
        for k in stale:
            data.pop(k, None)
        await session.execute(
            text(
                "UPDATE documents SET extraction_data = :d "
                "WHERE id = :id AND tenant_id = :tenant"
            ),
            {"d": json.dumps(data), "id": doc_id, "tenant": str(tenant_id)},
        )
    # The superseded failure is audited when this job completes a row that
    # is FAILED under it, or that still carries the watchdog's timeout
    # verdict — the latter also when a Retry re-stamped the row EXTRACTING
    # in between (watchdog FAILED → Retry → this older job completes), where
    # the status alone no longer shows it.
    from ..services.extraction_watchdog import TIMEOUT_ERROR_KIND

    superseded_timeout = stale.get("error_kind") == TIMEOUT_ERROR_KIND
    if status_now == DOC_STATUS_FAILED or superseded_timeout:
        logger.warning(
            "extraction: doc=%s job=%s completed after the row was FAILED "
            "(error_kind=%s) — completion wins, failure cleared",
            doc_id,
            _job_tag(),
            stale.get("error_kind"),
        )
        await log_audit(
            session,
            tenant_id=str(tenant_id),
            action=AUDIT_COMPLETED_AFTER_FAILURE,
            resource_type="document",
            resource_id=doc_id,
            deal_id=deal_id,
            severity="warning",
            before={"status": status_now, **stale},
            after={"status": DOC_STATUS_EXTRACTED},
            diff_summary=(
                "extraction completed after the document was marked failed "
                f"({stale.get('error_kind') or 'unknown'}); the failure is cleared"
            ),
            metadata={"job_id": _job_tag()},
            tags=["fon-91", "watchdog", "completed_after_failure"],
        )


async def _mark_document_failed(
    *,
    doc_id: str,
    tenant_id: str,
    error_kind: str,
    error_message: str,
    error_raw: str | None = None,
    expected_statuses: frozenset[str] | set[str] | None = None,
    terminal_status: str = DOC_STATUS_FAILED,
    factory: Any = None,
) -> bool:
    """Mark a document FAILED from a FRESH session. Never raises.

    FON-91: the failure write used to share the pipeline's own session —
    when the exception was a DB error that session was poisoned, the
    follow-up UPDATE failed too ("failed to record FAILED status") and the
    row stayed EXTRACTING forever. A fresh session also lets the
    cancellation / shutdown path record the failure after the task's
    transaction is gone. ``expected_statuses`` makes the write optimistic
    (``AND status IN (…)``) so a row that already moved on is left alone;
    returns True when a row was updated.
    """
    factory = factory or get_session_factory()
    try:
        async with factory() as s:
            existing = (
                await s.execute(
                    text(
                        "SELECT status, extraction_data FROM documents "
                        "WHERE id = :id AND tenant_id = :tenant"
                    ),
                    {"id": str(doc_id), "tenant": str(tenant_id)},
                )
            ).first()
            if existing is None:
                return False
            current_status = str(existing._mapping.get("status") or "")
            if expected_statuses is not None and current_status not in expected_statuses:
                return False
            payload = _merge_error_payload(
                existing._mapping.get("extraction_data"),
                error_kind=error_kind,
                error_message=error_message,
                error_raw=(str(error_raw)[:500] if error_raw else None),
                failed_from_status=current_status or None,
                failed_job_id=_extraction_job_id.get(),
            )
            frag, stamp = await _status_stamp(s)
            guard = ""
            params: dict[str, Any] = {
                "s": terminal_status,
                "d": json.dumps(payload),
                "id": str(doc_id),
                "tenant": str(tenant_id),
                **stamp,
            }
            if expected_statuses is not None:
                names = sorted(expected_statuses)
                guard = " AND status IN (" + ", ".join(
                    f":exp{i}" for i in range(len(names))
                ) + ")"
                params.update({f"exp{i}": n for i, n in enumerate(names)})
            result = await s.execute(
                # tenant_id predicate keeps tenant_middleware / Sentry quiet
                # — see apps/worker/app/tenant_middleware.py.
                text(
                    f"UPDATE documents SET status = :s, extraction_data = :d{frag} "
                    f"WHERE id = :id AND tenant_id = :tenant{guard}"
                ),
                params,
            )
            await s.commit()
            updated = (result.rowcount or 0) > 0
            logger.warning(
                "stage %s: doc=%s job=%s error_kind=%s from=%s updated=%s — %s",
                terminal_status,
                doc_id,
                _job_tag(),
                error_kind,
                current_status,
                updated,
                error_message,
            )
            return updated
    except Exception:
        logger.exception(
            "documents: failed to record %s for doc=%s job=%s (error_kind=%s)",
            terminal_status,
            doc_id,
            _job_tag(),
            error_kind,
        )
        return False


async def _fail_interrupted_document(
    *, doc_id: str, tenant_id: str, exc: BaseException, stage: str
) -> None:
    """Outermost safety net for a background task that died with a
    BaseException (``asyncio.CancelledError`` on worker shutdown / task
    cancellation, ``KeyboardInterrupt``, ``SystemExit``). Marks the row
    FAILED only if it is still in a processing status — the inner
    handlers normally got there first.

    ``UPLOADED`` is included here on purpose: the upload job sits at
    UPLOADED between the parse commit and the EXTRACTING stamp (context-
    store embedding, then the extractor-slot wait), and a cancellation in
    that window used to leave the row at UPLOADED with no task behind it —
    a status the web renders as in-flight and the watchdog never scans."""
    kind = "cancelled" if isinstance(exc, asyncio.CancelledError) else "other"
    message = (
        ERROR_KIND_MESSAGES["cancelled"]
        if kind == "cancelled"
        else f"Extraction stopped during {stage} ({type(exc).__name__}). Click Retry to re-run."
    )
    await _mark_document_failed(
        doc_id=doc_id,
        tenant_id=tenant_id,
        error_kind=kind,
        error_message=message,
        error_raw=repr(exc),
        expected_statuses=DOC_PROCESSING_STATUSES | {DOC_STATUS_UPLOADED},
    )


def _refuse_if_still_processing(
    row: Mapping[str, Any], *, stuck_minutes: int
) -> float | None:
    """FON-91 — gate for ``/extract`` and ``/reprocess`` on a row in a
    processing status.

    A row younger than ``stuck_minutes`` still has a live task: refuse
    with 409 so two pipelines never run on one document. A row older
    than that has lost its task (or the watchdog hasn't ticked yet):
    accept the retry and return the age in minutes so the caller can
    log + audit it. Rows in a terminal status return ``None`` untouched.
    A processing row whose timestamps don't parse is accepted — the
    alternative is a permanent dead end.
    """
    status_now = str(row.get("status") or "").upper()
    if status_now not in DOC_PROCESSING_STATUSES:
        return None
    age = _status_age_minutes(row)
    if age is not None and age < stuck_minutes:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"document is still {_stage_label(status_now)} "
                f"({age:.0f} min elapsed). A retry is accepted once a job "
                f"has made no progress for {stuck_minutes} min "
                "(EXTRACTION_STUCK_MINUTES); until then wait for it to "
                "finish or fail."
            ),
        )
    logger.warning(
        "documents: accepting retry of a stuck row doc=%s status=%s age_min=%s "
        "threshold_min=%d",
        row.get("id"),
        status_now,
        f"{age:.1f}" if age is not None else "unknown",
        stuck_minutes,
    )
    return age if age is not None else float("nan")


#: #18 re-extraction — a ``/extract`` (or ``/reprocess``) call on a document
#: in one of these statuses re-runs a document that already finished, so it
#: is audited as ``document.re_extract_requested`` and (on ``/extract``)
#: always runs with ``force`` semantics.
_RE_EXTRACT_STATUSES: frozenset[str] = frozenset(
    {DOC_STATUS_EXTRACTED, DOC_STATUS_FAILED}
)


async def _audit_re_extract_requested(
    session: AsyncSession,
    *,
    auth: AuthContext,
    tenant_id: str,
    deal_id: str,
    doc_id: str,
    endpoint: str,
    previous_status: str,
    job_id: str,
    force_requested: bool,
    force_effective: bool,
) -> None:
    """#18 — one ``document.re_extract_requested`` audit row naming who asked
    for the re-run (``actor_id`` / ``actor_email`` from the caller's auth;
    both None on the header-only / default path) and under which pipeline."""
    await log_audit(
        session,
        tenant_id=tenant_id,
        actor_id=auth.user_id,
        actor_email=auth.email,
        action="document.re_extract_requested",
        resource_type="document",
        resource_id=doc_id,
        deal_id=deal_id,
        metadata={
            "endpoint": endpoint,
            "previous_status": previous_status,
            "job_id": job_id,
            "force_requested": force_requested,
            "force": force_effective,
            "pipeline_version": EXTRACTION_PIPELINE_VERSION,
            "auth_source": auth.source,
        },
        tags=["re-extract"],
    )


# ─────────────────── extraction-cache versioning ────────────────────
#
# Sam cost-opt (2026-07): the Router → Extractor → Normalizer chain is
# the single biggest LLM spend on a deal — $6-10 in tokens even when
# the exact same file bytes were extracted last week for a different
# deal or in a QA reprocess. The content-hash cache short-circuits
# every re-upload of previously-extracted content at zero LLM cost.
#
# ``EXTRACTION_PIPELINE_VERSION`` is a bump-me-when-the-agents-change
# tag baked into every persisted ``extraction_results.agent_version``
# so a change to the schema addendum, USALI rules, or extractor
# prompt-template auto-invalidates the cache without a manual purge.
# The lookup requires an EXACT match on both ``content_hash`` and
# this pipeline version, so:
#
#   * Same content, same version → HIT (clone the prior row; no LLM).
#   * Same content, older version → MISS (run the extractor fresh).
#   * Different content, any version → MISS (obviously).
#
# When bumping this constant, bump the trailing integer. Old cache
# rows stay in place (they're still real extractions) but they no
# longer satisfy the ``LIKE '%;pv=vN'`` filter and every doc runs the
# full pipeline once against the new agents.
# v2 (2026-10-07): the STR template now emits ``compset.<n>.str_id`` /
# ``.status`` and classifies monthly vs daily/weekly by the report's own
# period line; the market-study reader expects those rows. Every STR
# extraction cached under v1 must re-run once.
# v3 (2026-10-07): FON-41 — P&L-family extractions now pass through the
# deterministic Summary-sheet reconciler (``extraction/usali_summary_reconcile``:
# a USALI total that disagrees with the workbook's own ``Summary`` sheet by
# > 5% is replaced with the Summary value, ``reviewed="reconciled"``) and the
# per-deal statement-plausibility critic (``agents/critic``: a revenue line
# below 25% of the deal's other statements is capped at 0.5 confidence)
# BEFORE the row is persisted. Every P&L extraction cached under v2 still
# carries the outlet-level F&B line and must re-run once.
# v4 (2026-10-08): the reconciler gained a NAMESPACE GUARD. The ontology
# registry resolves a path by its LAST segment, so under v3 department
# sub-rows (``p_and_l_usali.dept_house_laundry.total_revenue`` = 0,
# ``.dept_pm_con.total_dept_expense`` = 691,361) were read as the hotel's
# totals and overwritten with the Summary's 13.48M / 5.06M — and persisted
# that way into the cache. A hotel-level total now reconciles only at
# statement level (directly under ``p_and_l_usali.`` or under
# ``operating_revenue`` / ``summary`` / ``totals`` / ``undistributed`` /
# ``fixed_charges`` / ``departmental_expenses``), a department line only
# under its own department's namespace, and budget / prior-year /
# reference / monthly rows are never touched. Every P&L extraction cached
# under v3 may carry the over-reached sub-rows and must re-run once.
# v5 (2026-10-08): R-064 — the OM comp-table guidance now asks for
# ``transaction_comps.<n>.interest_type`` (fee simple vs ground lease) when
# the broker's table states it. OMs cached under v4 never emitted it, so the
# Transaction Comps "Interest" column would stay "—" until they re-run once.
# v6 (2026-10-08): R-067 / R-030 — the Router now names CBRE Benchmarker /
# "Trends in the Hotel Industry" P&L reports as PNL_BENCHMARK (they were read
# as CBRE_HORIZONS by the bare ``cbre`` cue), and the PNL_BENCHMARK schema
# pins ``ratio_pct`` to the report's printed basis + asks for ``total_usd``
# so the benchmark → expense-category map can recompute departmental ratios.
# CSV uploads now parse (they previously failed at parse time). Every
# benchmark extraction cached under v5 must re-run once.
# v7 (2026-10-14): FON-94 — the CBRE Horizons template extractor now emits
# ``cbre_horizons.year_<n>.calendar_year`` beside each legacy forecast-ordinal
# row, so the market-data envelope can place Year 1 on the calendar instead of
# assuming it is "next year". Horizons reports cached under v6 carry no
# calendar_year row (the envelope falls back to the report's own
# ``segment_all.<YYYY>`` forecast rows / publication year) and re-run once.
# v8 (FON-101, 2026-10-14): CAPEX documents gained an extraction contract
# (``extraction_schemas/capex.md`` + the matching legacy-prompt block) —
# ``capex_plan.pip.*`` / ``future_capex.*`` — and a critic pass. Every prior
# CAPEX extraction carries none of those fields, so a cached row must not be
# served for them.
# v9 (FON-116, 2026-10-30): MARKET_STUDY gained class-bucket performance /
# forecast rows — ``market_study.class.<bucket>.<YYYY>.{occupancy_pct,
# adr_usd, revpar_usd, *_change_pct, period}``, ``market_study.forecast.
# first_year`` / ``last_year`` and the overall ``occupancy_change_pct`` /
# ``adr_change_pct`` columns (``extraction_schemas/market_study.md``, which the
# legacy prompt now splices in verbatim) — plus the critic pass that reconciles
# each printed YoY change to its two levels. Cached CoStar submarket
# extractions carry none of the class rows and must re-run once.
# v10 (W5, 2026-11-02): P&L-family workbooks with a dated ``T12`` sheet whose
# twelve months add up to its TOTAL are typed a trailing twelve months
# (``extraction/trailing_twelve``): the sheet's USALI totals and KPIs are added
# at the canonical paths when the extraction holds no other full-period
# statement, and ``p_and_l_usali.period_type = trailing_twelve`` /
# ``period_ending`` are stated, so the refine types them T12. The Summary-sheet
# label reader also reads the non-operating block (rent / property & other
# taxes / insurance) that follows "Income before non-operating" on layouts
# without a separate header, and the clipped "Property Operation & Maintenan"
# label. Every "<Month> Financials" extraction cached under v9 was typed and
# read as a single month and must re-run once.
# v11 (FON-121, 2026-11-03): the MARKET_STUDY contract asks for the CoStar
# overview's published "Forecast Average" column
# (``market_study.performance.forecast_avg_*_change_pct``) — the future P&L
# grows ADR past the forecast at it. A CoStar report cached under v10 never
# read it and must re-run once (until then the computed average applies,
# labelled).
# v12 (FON-123, 2026-11-23): the structural recognizer now requires STR
# template markers before it types a document STR_TREND. A Business Plan
# cached under v11 as STR_TREND must re-run once.
EXTRACTION_PIPELINE_VERSION = "v12"


# Phase 0.2 provenance stamps. Every persisted ``agent_version`` now reads
#
#     {base};ps={prompt sha8};reg={ontology registry version};pv=vN
#
# ``ps=`` is ``sha256(<extractor instructions actually sent>)[:8]`` (see
# ``agents.extractor.prompt_sha``); ``reg=`` is the ontology registry
# version. Both sit in FRONT of ``;pv=vN`` because the cache lookup below
# is a SUFFIX match on ``;pv=`` -- any new segment must go before it.
#
# Soft import: ``app.ontology.registry`` is being built in a parallel
# change; until it lands every row stamps ``reg=0``.
try:
    from ..ontology.registry import registry_version
except ImportError:  # pragma: no cover -- exercised until the registry lands

    def registry_version() -> int:
        return 0


def _current_registry_version() -> str:
    """The ``reg=`` token: the ontology registry version in effect, as
    text. Never raises -- a misbehaving registry must not fail an
    extraction (falls back to ``"0"``)."""
    try:
        value = registry_version()
    except Exception:
        return "0"
    token = str(value).strip()
    return token if token and ";" not in token else "0"


def _current_prompt_sha() -> str | None:
    """The ``ps=`` fallback for rows that never sent a prompt (mock /
    template / sibling reuse): the SHA of the extractor's default
    instructions in effect at write time -- a code-version stamp like
    ``pv``, not a claim that an LLM ran. LLM rows carry the SHA of the
    instructions actually used, spliced in by ``_run_graph_extraction``."""
    try:
        from ..agents.extractor import PROMPT_SHA
    except Exception:
        return None
    return PROMPT_SHA


# Per-tenant cache-hit counter surfaced via /health so ops can eyeball
# cache efficiency (Sam: "I want to know how much we're saving each
# week"). Process-local — sums are reset on worker restart, which is
# fine for a "current running total" gauge; long-term aggregate lives
# in the DB via the extraction_results rows themselves (``cached_from``
# column would be a natural next step if we start reporting weekly $
# saved). Keyed by tenant_id string.
_EXTRACTION_CACHE_HITS: dict[str, int] = {}
_EXTRACTION_CACHE_MISSES: dict[str, int] = {}


def _record_cache_hit(tenant_id: str) -> None:
    """Bump the per-tenant HIT counter surfaced by ``GET /health``."""
    _EXTRACTION_CACHE_HITS[tenant_id] = _EXTRACTION_CACHE_HITS.get(tenant_id, 0) + 1


def _record_cache_miss(tenant_id: str) -> None:
    """Bump the per-tenant MISS counter surfaced by ``GET /health``."""
    _EXTRACTION_CACHE_MISSES[tenant_id] = (
        _EXTRACTION_CACHE_MISSES.get(tenant_id, 0) + 1
    )


def get_extraction_cache_metrics() -> dict[str, Any]:
    """Snapshot of the per-tenant cache-hit counters for ``/admin/health``.

    Returns a mapping ``{tenant_id: {"hits": int, "misses": int,
    "hit_rate": float}}`` plus a rolled-up ``total`` block. Read-only.
    Served to internal tenants only since 2026-10-17 — the per-tenant keys
    are Clerk org ids, so the public probe must not list them (numbers only,
    no doc IDs or tenant PII).
    """
    all_tenants = set(_EXTRACTION_CACHE_HITS) | set(_EXTRACTION_CACHE_MISSES)
    per_tenant: dict[str, dict[str, Any]] = {}
    total_hits = 0
    total_misses = 0
    for tid in sorted(all_tenants):
        h = _EXTRACTION_CACHE_HITS.get(tid, 0)
        m = _EXTRACTION_CACHE_MISSES.get(tid, 0)
        total_hits += h
        total_misses += m
        denom = h + m
        per_tenant[tid] = {
            "hits": h,
            "misses": m,
            "hit_rate": (h / denom) if denom else 0.0,
        }
    denom_total = total_hits + total_misses
    return {
        "pipeline_version": EXTRACTION_PIPELINE_VERSION,
        "total": {
            "hits": total_hits,
            "misses": total_misses,
            "hit_rate": (total_hits / denom_total) if denom_total else 0.0,
        },
        "per_tenant": per_tenant,
    }


def _reset_extraction_cache_metrics() -> None:
    """Zero out the counters — for test isolation."""
    _EXTRACTION_CACHE_HITS.clear()
    _EXTRACTION_CACHE_MISSES.clear()


def _parse_route_from_agent_version(agent_version: str | None) -> str | None:
    """Pull the Router's route out of an ``agent_version`` string.

    Real extractor rows use the format
    ``router:{route};dt:{doc_type};extractor;ps={sha8};reg={v};pv=vN``
    (see the tail of ``_run_graph_extraction``; ``ps=``/``reg=`` are the
    Phase 0.2 stamps and are ignored here); mock rows use
    ``mock-evals;...;pv=vN`` and carry no route. Returns ``None`` when the
    string doesn't carry a ``router:`` segment — the cache-hit branch
    then falls through to the same "no classified type" behavior the
    mock path uses.
    """
    if not agent_version:
        return None
    for segment in agent_version.split(";"):
        segment = segment.strip()
        if segment.startswith("router:"):
            route = segment[len("router:"):].strip()
            return route or None
    return None


def _parse_doc_type_from_agent_version(agent_version: str | None) -> str | None:
    """Pull the persisted doc_type out of an ``agent_version`` string.

    Format ``router:{route};dt:{doc_type};extractor;ps={sha8};reg={v};pv=vN``
    (the ``ps=``/``reg=`` stamps are ignored here). The ``dt:``
    segment was added after the cache-hit path was found reading the graph
    ROUTE ("extractor") back as the doc_type — which stamped the bogus
    "EXTRACTOR" token onto every cloned doc. Legacy rows carry no ``dt:``
    segment → returns None so the caller can fall back to the filename guess.
    """
    if not agent_version:
        return None
    for segment in agent_version.split(";"):
        segment = segment.strip()
        if segment.startswith("dt:"):
            return segment[len("dt:"):].strip() or None
    return None


def _parse_prompt_sha_from_agent_version(agent_version: str | None) -> str | None:
    """Pull the ``ps=`` prompt SHA out of an ``agent_version`` string.

    Format ``router:{route};dt:{doc_type};extractor;ps={sha8};reg={v};pv=vN``
    (Phase 0.2). Legacy rows carry no ``ps=`` segment -> None.
    """
    if not agent_version:
        return None
    for segment in agent_version.split(";"):
        segment = segment.strip()
        if segment.startswith("ps="):
            return segment[len("ps="):].strip() or None
    return None


def _parse_registry_version_from_agent_version(
    agent_version: str | None,
) -> str | None:
    """Pull the ``reg=`` ontology-registry version out of ``agent_version``.

    Returned as text (compare against ``str(registry_version())``) so a
    registry that later moves to dotted versions round-trips losslessly.
    Legacy rows carry no ``reg=`` segment -> None.
    """
    if not agent_version:
        return None
    for segment in agent_version.split(";"):
        segment = segment.strip()
        if segment.startswith("reg="):
            return segment[len("reg="):].strip() or None
    return None


def _tag_agent_version(base: str, *, prompt_sha: str | None = None) -> str:
    """Stamp an agent_version string with provenance + pipeline version.

    Output shape (Phase 0.2)::

        {base};ps={prompt sha8};reg={registry version};pv={EXTRACTION_PIPELINE_VERSION}

    ``;pv=vN`` stays the LAST segment: ``_lookup_extraction_cache`` filters
    with ``LIKE '%;pv=vN'`` (a suffix match), so every new segment goes
    in front of it, and a code change that bumps
    ``EXTRACTION_PIPELINE_VERSION`` still invalidates every prior row
    without a manual purge.

    ``ps=`` is kept when ``base`` already carries one -- the extractor's
    own token (``extractor;ps=<sha>``) hashes the instructions actually
    sent for that run; otherwise ``prompt_sha`` or the extractor's
    default-instructions SHA fills it. ``reg=`` comes from
    ``app.ontology.registry.registry_version`` (``0`` until it lands).

    Idempotent -- a string already ending in the ``;pv=`` suffix is
    returned unchanged.
    """
    suffix = f";pv={EXTRACTION_PIPELINE_VERSION}"
    if base.endswith(suffix):
        return base
    stamped = base
    if _parse_prompt_sha_from_agent_version(stamped) is None:
        sha = prompt_sha or _current_prompt_sha()
        if sha:
            stamped = f"{stamped};ps={sha}"
    if _parse_registry_version_from_agent_version(stamped) is None:
        stamped = f"{stamped};reg={_current_registry_version()}"
    return f"{stamped}{suffix}"


async def _lookup_extraction_cache(
    session: AsyncSession,
    *,
    tenant_id: str,
    content_hash: str,
) -> dict[str, Any] | None:
    """Look for a prior extraction on the same content_hash + tenant.

    Returns ``None`` on cache miss (no prior row, or every prior row
    was written by a different pipeline version). Returns a dict with
    ``id``, ``fields``, ``confidence_report``, ``agent_version`` on
    hit — enough for the caller to clone into a new extraction_results
    row for the current doc.

    Safety gates enforced here:
      * ``tenant_id`` is a hard filter (cross-tenant lookups impossible).
      * ``content_hash`` must match exactly.
      * ``agent_version`` must end with the current pipeline version
        suffix, so a redeploy with an updated extractor doesn't serve
        stale results.
      * ``documents.status = 'EXTRACTED'`` — never cache-hit off a
        FAILED / PARSE_FAILED row.
    """
    if not content_hash or not tenant_id:
        return None
    suffix = f"%;pv={EXTRACTION_PIPELINE_VERSION}"
    row = (
        await session.execute(
            text(
                """
                SELECT er.id, er.fields, er.confidence_report, er.agent_version,
                       er.catalog_version
                  FROM extraction_results er
                  JOIN documents d ON d.id = er.document_id
                 WHERE er.tenant_id = :tenant
                   AND d.content_hash = :h
                   -- Case-insensitive to match every other status reader
                   -- (e.g. engines/historical_baseline.py uses UPPER(...)).
                   -- A document stored as 'Extracted' silently disabled the
                   -- cache before this; found by the evidence-ablation suite.
                   AND UPPER(COALESCE(d.status, '')) = :status
                   AND er.agent_version LIKE :suffix
                 ORDER BY er.created_at DESC
                 LIMIT 1
                """
            ),
            {
                "tenant": tenant_id,
                "h": content_hash,
                "status": DOC_STATUS_EXTRACTED,
                "suffix": suffix,
            },
        )
    ).first()
    if row is None:
        return None
    return dict(row._mapping)


# ───────────────── FON-20 — which lookup failed? (404 detail) ─────────────────
#
# Every per-document route resolves a document by ``id AND deal_id AND
# tenant_id`` and answered a bare "document <id> not found on deal <deal>"
# when that failed. The Data Room list uses the same tenant dependency and
# the same three predicates, so a document the list shows IS openable — yet
# the ticket kept coming back, and the bare detail could not say whether the
# documents row was missing, sat on another deal, or sat on another tenant
# (the July root cause: an org-less Clerk token resolving ``DEFAULT_TENANT_ID``
# wrote documents whose ``tenant_id`` was not their deal's). These helpers
# append the failed lookup to the detail. They never name another tenant's
# data: a row on another tenant reads exactly like a missing row, and a
# caller who does not own the deal learns only that.


def _same_id(a: Any, b: Any) -> bool:
    return str(a).lower() == str(b).lower()


async def _document_not_found_diagnosis(
    session: AsyncSession,
    *,
    deal_id: UUID | str,
    doc_id: UUID | str,
    tenant_id: UUID | str,
) -> str:
    """``"document <doc> not found on deal <deal> (<which lookup failed>)"``.

    Operator diagnosis — WHICH lookup failed and why. Logged by
    :func:`_document_not_found_detail`, never returned to a client (FON-20
    put it on the wire and every raw-body toast in the web app then showed
    ``tenant_mismatch: … data repair needed``). Best-effort: any read failure
    returns the bare prefix.
    """
    base = f"document {doc_id} not found on deal {deal_id}"
    try:
        deal_row = (
            await session.execute(
                text("SELECT tenant_id FROM deals WHERE id = :id"),
                {"id": str(deal_id)},
            )
        ).first()
        doc_row = (
            await session.execute(
                text(
                    """
                    SELECT deal_id, tenant_id, status
                      FROM documents
                     WHERE id = :id
                    """
                ),
                {"id": str(doc_id)},
            )
        ).first()
    except Exception:  # noqa: BLE001 — diagnostics must never mask the 404
        return base

    if deal_row is None or not _same_id(deal_row._mapping["tenant_id"], tenant_id):
        # The caller does not own the deal (or it does not exist). Say only
        # that; the document's whereabouts are not theirs to learn.
        return f"{base} (deal_lookup_failed: deal {deal_id} is not on this tenant)"
    if doc_row is None:
        return (
            f"{base} (document_lookup_failed: no documents row with id {doc_id} "
            "— deleted or never uploaded)"
        )
    m = doc_row._mapping
    if not _same_id(m["deal_id"], deal_id):
        if _same_id(m["tenant_id"], tenant_id):
            return (
                f"{base} (document_lookup_failed: document {doc_id} belongs to "
                f"deal {m['deal_id']} on this tenant, not deal {deal_id})"
            )
        return f"{base} (document_lookup_failed: no document {doc_id} on this tenant)"
    if not _same_id(m["tenant_id"], tenant_id):
        # Same deal, so only the tenant predicate failed: the row's tenant is
        # not its deal's. That is the FON-20 data shape — repair the row.
        return (
            f"{base} (tenant_mismatch: the documents row is on a different tenant "
            f"than its deal — data repair needed; status={m['status']})"
        )
    return f"{base} (document_lookup_failed: row exists; status={m['status']})"


async def _document_not_found_detail(
    session: AsyncSession,
    *,
    deal_id: UUID | str,
    doc_id: UUID | str,
    tenant_id: UUID | str,
) -> str:
    """Client detail for a 404 on a document route.

    Returns :data:`DOCUMENT_NOT_FOUND_DETAIL`. The FON-20 diagnosis (wrong
    deal, wrong tenant, deleted row, tenant-mismatched row) is operator intel
    and goes to ``logger.warning`` so a support ticket can still be answered
    from the logs. The web never matched on the historical prefix (it keys on
    status only — ``openDocument.ts``), so nothing downstream reads this text.
    """
    diagnosis = await _document_not_found_diagnosis(
        session, deal_id=deal_id, doc_id=doc_id, tenant_id=tenant_id
    )
    logger.warning("document 404: %s (tenant=%s)", diagnosis, tenant_id)
    return DOCUMENT_NOT_FOUND_DETAIL


async def _extraction_not_found_diagnosis(
    session: AsyncSession,
    *,
    deal_id: UUID | str,
    doc_id: UUID | str,
    tenant_id: UUID | str,
) -> str:
    """Detail for a review route that found no ``extraction_results`` row:
    distinguishes "the document itself is not on this deal" from "the
    document is here but has no extraction" (and whether rows exist for it
    under another deal on this tenant)."""
    base = f"no extraction for document {doc_id} on deal {deal_id}"
    doc_detail = await _document_not_found_diagnosis(
        session, deal_id=deal_id, doc_id=doc_id, tenant_id=tenant_id
    )
    if " (" not in doc_detail:
        return base  # diagnostics unavailable (read failure) — bare prefix
    if "row exists;" not in doc_detail:
        # The document lookup itself failed — reuse its diagnosis verbatim.
        return f"{base} ({doc_detail.split(' (', 1)[1]}"
    try:
        doc_row = (
            await session.execute(
                text("SELECT status FROM documents WHERE id = :id"),
                {"id": str(doc_id)},
            )
        ).first()
        elsewhere = (
            await session.execute(
                text(
                    """
                    SELECT deal_id, COUNT(*) AS n
                      FROM extraction_results
                     WHERE document_id = :id AND tenant_id = :tenant
                     GROUP BY deal_id
                    """
                ),
                {"id": str(doc_id), "tenant": str(tenant_id)},
            )
        ).fetchall()
    except Exception:  # noqa: BLE001
        return base
    status_txt = doc_row._mapping["status"] if doc_row is not None else None
    other = [str(r._mapping["deal_id"]) for r in elsewhere if not _same_id(r._mapping["deal_id"], deal_id)]
    if other:
        return (
            f"{base} (extraction_lookup_failed: document status={status_txt}; its "
            f"extraction_results rows are on deal {', '.join(other)}, not deal {deal_id})"
        )
    return (
        f"{base} (extraction_lookup_failed: document status={status_txt}; "
        "no extraction_results row on this deal and tenant)"
    )


async def _extraction_not_found_detail(
    session: AsyncSession,
    *,
    deal_id: UUID | str,
    doc_id: UUID | str,
    tenant_id: UUID | str,
) -> str:
    """Client detail for a review route that found no extraction row; the
    diagnosis is logged (see :func:`_document_not_found_detail`)."""
    diagnosis = await _extraction_not_found_diagnosis(
        session, deal_id=deal_id, doc_id=doc_id, tenant_id=tenant_id
    )
    logger.warning("extraction 404: %s (tenant=%s)", diagnosis, tenant_id)
    return EXTRACTION_NOT_FOUND_DETAIL


# ─────────────────────────── response shapes ───────────────────────────


class DocumentRecord(BaseModel):
    """Row-level view of a deal document."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    deal_id: UUID
    tenant_id: UUID
    filename: str
    doc_type: str | None = None
    status: str = DOC_STATUS_UPLOADED
    uploaded_at: datetime
    content_hash: str | None = None
    storage_key: str | None = None
    size_bytes: int | None = None
    page_count: int | None = None
    parser: str | None = None
    # Typed failure signal — populated on FAILED rows so the web UI can
    # surface a meaningful banner instead of a vague "extraction failed"
    # toast. Kind is one of: ``billing`` (Anthropic credit balance
    # exhausted), ``auth`` (API key rejected), ``rate_limit``
    # (Anthropic 429), ``parse`` (PDF/XLS parser couldn't read the
    # file), ``other`` (anything else).
    error_kind: str | None = None
    error_message: str | None = None
    # USALI compliance scoring (ROADMAP #3). ``usali_score`` is a 0-100
    # percentage written after a successful P&L-family extraction (T12,
    # PNL_MONTHLY, PNL_YTD). ``None`` means "inconclusive" — fewer than
    # 5 USALI rules were applicable; the UI shows that as a label
    # instead of a misleading percent. ``usali_deviations`` carries the
    # full JSONB shape: ``{inconclusive, applicable_count, passed_count,
    # deviations: [...]}``.
    usali_score: float | None = None
    usali_deviations: list[dict] | dict | None = None
    # Phase 2.2 — the date this document's content is current AS OF,
    # derived by ``services.as_of.derive_report_as_of`` from what the
    # document STATES (the P&L's ``period_ending``, the STR report's
    # ``report_year``, the CBRE header's ``publication_date``, the OM's
    # newest comparable sale). ``None`` means the document stated no
    # date — we never guess one. ``report_as_of_precision`` says how
    # much of the date was stated: ``day`` | ``month`` | ``quarter`` |
    # ``year``, so the UI can render "Q3 2024" instead of implying a
    # spurious 30 September. Annotated as ``date`` so it validates on
    # both dialects (Postgres DATE returns a ``date``; SQLite TEXT
    # returns an ISO string Pydantic coerces).
    report_as_of: date | None = None
    report_as_of_precision: str | None = None
    # FON-77 — post-extraction passes that FAILED on this document, in
    # pipeline order: ``verification_report`` | ``critic_report`` |
    # ``usali_score`` | ``report_as_of``. A pass is listed only when it
    # raised; "ran and found nothing" (no stated date, USALI not applicable)
    # and "has not run" are both absent, as is every document processed
    # before the record existed. Cleared when the pass next runs cleanly.
    failed_passes: list[str] = Field(default_factory=list)
    # Guided-onboarding wizard signals (ROADMAP #1).
    #   * ``user_provided_doc_type`` — the analyst's tag at upload time
    #     (e.g. "T12", "PNL_MONTHLY", "STR_TREND"). Stays sticky even
    #     after the Router agent runs — we never silently overwrite
    #     analyst intent.
    #   * ``fiscal_year`` — optional year the file represents (2025,
    #     2024, …). Only set when the user pinned a year in the wizard
    #     "Financials by year" step.
    #   * ``misclassified`` — flipped to True when the Router disagrees
    #     with ``user_provided_doc_type``. The UI surfaces a warn-tone
    #     banner with "Use Fondok's classification" / "Keep mine"
    #     choices; the worker honors ``user_provided_doc_type`` until
    #     the user accepts the AI classification.
    user_provided_doc_type: str | None = None
    fiscal_year: int | None = None
    misclassified: bool = False
    # Sam QA Bug #2 v2 (June 2026) — the Router-or-refined doc_type the
    # AI proposed at extraction time. Kept SEPARATE from ``doc_type``
    # (which stays equal to the analyst tag when ``misclassified=True``)
    # so the banner can render BOTH sides distinctly. Without this the
    # banner displayed ``doc_type`` for both ``userLabel`` and
    # ``aiLabel`` and showed "T-12 vs T-12" because they resolved to
    # the same persisted value.
    # NULL when ``misclassified=False`` (no conflict to display).
    ai_proposed_doc_type: str | None = None
    # Wave 1 — year-mismatch banner (June 2026).
    #   * ``year_mismatch`` — True when the analyst pinned a fiscal_year
    #     in the wizard AND the Extractor pulled a ``period_ending``
    #     whose year disagrees. Cleared by ``POST .../accept_year``.
    #   * ``extracted_period_year`` — the year inferred from
    #     ``p_and_l_usali.period_ending`` (or any ``*.period_ending``).
    #     Surfaced so the banner can render Fondok's read without
    #     re-walking the extraction_results JSON.
    year_mismatch: bool = False
    extracted_period_year: int | None = None
    # Wave 4 USALI v4 — structural P&L recognizer confidence (0.0-1.0).
    # Written during extraction by the recognizer in
    # ``app.services.structural_recognizer.classify_structure``. Used by
    # the misclassification override (v4 trusts the user's tag when this
    # is high) and surfaced to the UI for analysts who want to see why
    # the recognizer made its call. NULL on docs extracted before v4 OR
    # on non-P&L docs the recognizer ignored.
    structural_pnl_score: float | None = None
    # FON-22 — True on the single financial statement the engines ground
    # Year-1 on: the chosen statement of the Year-1 basis period in the
    # loader's own per-period choice (``engine_runner.statement_roles``), so
    # the UI can badge it "Primary source" and mark the rest supplemental.
    # Purely derived — not persisted; recomputed on every list.
    primary_financial_source: bool = False
    # FON-22 — this document's part in that same choice, for every P&L-family
    # document with an extraction: ``year_one_primary`` | ``period_primary``
    # (the chosen statement of another period) | ``supplemental`` (another
    # statement of a period, never blended in) | ``not_a_statement``. NULL on
    # any other document, or when the statement rows could not be read.
    statement_role: str | None = None
    # The loader's exact-period identity (opaque; two documents share it only
    # when the loader treats them as one period) and its words ("FY2024").
    statement_period: str | None = None
    statement_period_words: str | None = None
    # 0 = the period's chosen statement, then the siblings in fill order.
    statement_period_rank: int | None = None
    # The chosen statement of this document's period.
    period_primary_document_id: UUID | None = None
    # FON-41 / R-036 — per-file subcategory inside a doc_type. Today only
    # CAPEX carries one — its lane: ``pip`` (PIP / renovation budget — the
    # one lane that feeds the model), ``future`` (forward hold-period
    # capital plan, reference only) or ``historic`` (spend already incurred,
    # reference only). NULL = not stated (bulk drop / legacy upload): the
    # classifier decides, so the loader treats it like ``pip`` and the Data
    # Room files it under PIP / Renovation Budget. Set by the upload's
    # ``user_doc_subtypes[]`` or the reclassify endpoint; never by the
    # Router or extraction.
    doc_subtype: str | None = None


# doc_type families for the FON-22 primary-source ranking. Full-year
# sources (annual T-12 / annual P&L) outrank partial-period statements
# (monthly / YTD); everything else is not a financial-history source.
# The full-year set is the shared ranking module's — one definition.
_FINANCIAL_DOC_TYPES = {"T12", "PNL", "PNL_MONTHLY", "PNL_YTD"}
_FULL_YEAR_DOC_TYPES = _SHARED_FULL_YEAR_DOC_TYPES


def _mark_statement_roles(
    records: list["DocumentRecord"], roles: Mapping[str, Any]
) -> None:
    """Stamp the engine's statement choice onto the list in place (FON-22).

    ``roles`` is ``engine_runner.statement_roles`` — the loader's ranking and
    per-period choice (footing / outlier override included) over its own
    extraction rows. The badge is the Year-1 basis period's chosen
    statement; nothing here re-ranks.
    """
    for r in records:
        role = roles.get(str(r.id))
        if role is None:
            continue
        r.statement_role = role.role
        r.statement_period = role.period_key
        r.statement_period_words = role.period_words
        r.statement_period_rank = role.period_rank
        r.period_primary_document_id = (
            UUID(role.primary_document_id) if role.primary_document_id else None
        )
        r.primary_financial_source = role.role == "year_one_primary"


def _mark_primary_financial(records: list["DocumentRecord"]) -> None:
    """FALLBACK badge when the statement rows cannot be read (FON-22).

    The badge normally comes from :func:`_mark_statement_roles`. When the
    extraction rows behind it cannot be read, this keeps the badge on the
    statement the shared key (``financial_source_sort_key``) ranks first on
    the ``documents`` columns alone, so it never disappears. It has no
    extraction in hand, so there is no completeness to rank on (the engine's
    measure is a field count) — equal periods fall to the newest upload.
    ``structural_pnl_score`` is never a ranking member: it saturates at 1.0
    on any real statement (b67bfdee: Detailed P&L and Summary CSV tied).
    Only EXTRACTED financial docs are eligible.
    """
    eligible = [
        r
        for r in records
        if (r.doc_type or "").upper() in _FINANCIAL_DOC_TYPES
        and r.status == DOC_STATUS_EXTRACTED
        # W5 review I2: a debt document an analyst tagged as a P&L keeps the
        # tag (banner) but is never the primary statement — the loader's
        # ranking drops it on the same evidence (``extraction.debt_terms``).
        and not (r.misclassified and (r.ai_proposed_doc_type or "").upper() == "DEBT")
    ]
    if not eligible:
        return

    def sort_key(indexed: tuple[int, DocumentRecord]) -> tuple[int, int, int, float, int]:
        idx, r = indexed
        return financial_source_sort_key(
            doc_type=r.doc_type,
            period_type=None,
            period_ending=None,
            report_as_of=r.report_as_of,
            extracted_period_year=r.extracted_period_year,
            fiscal_year=r.fiscal_year,
            # ``records`` is uploaded_at DESC — lower index = newer upload,
            # the key's final tiebreaker.
            upload_order=idx,
        )

    _, winner = min(enumerate(eligible), key=sort_key)
    winner.primary_financial_source = True


class ExtractionStartResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: UUID
    job_id: str
    status: str = "extraction_started"


class ExtractionFieldOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field_name: str
    value: Any | None = None
    unit: str | None = None
    source_page: int | None = None
    confidence: float | None = None
    raw_text: str | None = None
    # FON-23: set when an analyst has reviewed this field via the
    # accept/edit workflow. "accepted" (value confirmed as-is) or
    # "edited" (value corrected). Distinguishes analyst-verified High
    # Confidence from AI-high-confidence; None for un-reviewed fields.
    # FON-41: "reconciled" when the Summary-sheet reconciler replaced
    # the extracted value with the workbook's own Summary total.
    reviewed: str | None = None
    # FON-74 — the analyst's justification when ``reviewed == "edited"``.
    review_note: str | None = None
    # FON-41: set by the Summary-sheet reconciler — ``{field_name,
    # old_value, sheet, row, label, old_source_page, old_raw_text}``:
    # what the extractor read and where, so the Data Room can show the
    # change. None for every other field.
    reconciled_from: dict[str, Any] | None = None
    # FON-41: one-sentence plain-language provenance / plausibility note
    # (reconciler or statement-plausibility critic). None otherwise.
    note: str | None = None


class ConfidenceReportOut(BaseModel):
    # Sam QA 2026-07-02: the /extraction read path was 500-ing on any
    # doc whose confidence blob carried the chunk_errors payload the
    # extractor added in June (structural_contradiction + rate-limit
    # error surfacing). Loosen to extra="ignore" so a write-side
    # schema addition can never brick the read path again.
    model_config = ConfigDict(extra="ignore")

    overall: float = 0.0
    by_field: dict[str, float] = Field(default_factory=dict)
    low_confidence_fields: list[str] = Field(default_factory=list)
    requires_human_review: bool = False
    # Explicitly modeled so the field survives into the JSON response.
    # Present when the extractor hit per-chunk failures (auth, rate
    # limit, structural_contradiction) so the UI can surface a real
    # error message instead of a bare "0 fields" empty envelope.
    chunk_errors: list[str] = Field(default_factory=list)


class ExtractionResultResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: UUID
    status: str
    fields: list[ExtractionFieldOut] = Field(default_factory=list)
    confidence_report: ConfidenceReportOut | None = None
    agent_version: str | None = None
    created_at: datetime | None = None
    # Per-page text from the parser cache, keyed by page number as
    # string. Lets the citation side-pane show the cited page's
    # contents without re-parsing the PDF. Empty when extraction
    # hasn't run yet or the parser produced no usable pages.
    parsed_pages: dict[str, str] = Field(default_factory=dict)
    page_count: int | None = None


# ─────────────────────────── market-data envelope ───────────────────────────


class CompSetEntry(BaseModel):
    """One competitor row inside a STR_TREND extraction."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    keys: int | None = None
    occupancy_pct: float | None = None
    adr_usd: float | None = None
    revpar_usd: float | None = None
    #: ``closed`` when ANY STR report on the deal marks this hotel closed
    #: (extracted ``status`` or STR's "Closed - " label — the Market tab's
    #: ``market_comp_set`` rule); closed hotels are listed but excluded from
    #: the roster's key total and hotel count.
    status: Literal["active", "closed"] = "active"


class StrSubjectAnnual(BaseModel):
    """FON-95 — one calendar year of the subject's STR annual history
    (``ttm_performance.subject.annual.<YYYY>.*``, the "Total Year" rows of
    the By Measure tab). Index Analysis shows these in its subject history
    columns ahead of the P&L fiscal-year fallback."""

    model_config = ConfigDict(extra="forbid")

    calendar_year: int
    occupancy_pct: float | None = None
    adr_usd: float | None = None
    revpar_usd: float | None = None
    page: int | None = None


class StrTrendBlock(BaseModel):
    """Subject + comp set + indices, from a STR_TREND extraction."""

    model_config = ConfigDict(extra="forbid")

    subject_occupancy_pct: float | None = None
    subject_adr_usd: float | None = None
    subject_revpar_usd: float | None = None
    rgi_revpar_index: float | None = None
    ari_adr_index: float | None = None
    mpi_occupancy_index: float | None = None
    comp_set_size: int | None = None
    total_keys: int | None = None
    compset: list[CompSetEntry] = Field(default_factory=list)
    #: ``str_trend.report_year`` — the calendar year the TTM window ends in.
    report_year: int | None = None
    #: Sam #6 (2026-10-15) — the reporting period end of the subject TTM
    #: (ISO ``YYYY-MM`` / ``YYYY-MM-DD``; a bare year only when nothing finer
    #: is stated) for the extraction that supplied the subject TTM, resolved by
    #: the STR reader's rule (``market_comp_set.resolve_report_period_end``):
    #: an extracted period-end field, the subject monthly series, period start
    #: + months, the document's ``report_as_of``, a filename token, the report
    #: year. ``ttm_period_end_basis`` names which. None = nothing dates it.
    ttm_period_end: str | None = None
    ttm_period_end_basis: str | None = None
    #: The document that supplied the subject TTM (may differ from
    #: ``doc_name`` when an older report carries the TTM and a newer one only
    #: the roster).
    ttm_doc_name: str | None = None
    #: The STR Trend document the block was read from (newest extraction).
    doc_name: str | None = None
    #: FON-95 — the subject's STR annual history, oldest year first.
    subject_annual: list[StrSubjectAnnual] = Field(default_factory=list)


class CbreYearProjection(BaseModel):
    """One forecast year inside a CBRE Horizons extraction.

    FON-94 — ``year_index`` is the report's 1-indexed FORECAST ordinal
    (Year 1 = the first forecast year, never a historical actual).
    ``calendar_year`` is the calendar year that ordinal stands for, read
    from the extractor's ``cbre_horizons.year_<n>.calendar_year`` row, or
    recovered from the report's own calendar-keyed ``segment_all.<YYYY>``
    forecast rows / its publication year. ``None`` when the report gives
    no way to place the year — the UI then refuses to place it, rather
    than assuming Year 1 is "next year".
    """

    model_config = ConfigDict(extra="forbid")

    year_index: int
    calendar_year: int | None = None
    occupancy_pct: float | None = None
    adr_usd: float | None = None
    revpar_usd: float | None = None
    revpar_growth_pct: float | None = None
    #: Report page the row was read from, when the extractor recorded it.
    page: int | None = None


class CbreHorizonsBlock(BaseModel):
    """Five-year forward projection from a CBRE_HORIZONS extraction."""

    model_config = ConfigDict(extra="forbid")

    submarket: str | None = None
    chain_scale: str | None = None
    publication_date: str | None = None
    years: list[CbreYearProjection] = Field(default_factory=list)
    #: The CBRE Horizons document the block was read from (newest extraction).
    doc_name: str | None = None


class MarketHistoryPoint(BaseModel):
    """FON-95 — one reported market-level (or chain-scale segment) actual.

    The broader market series Index Analysis shows beside the comp set:
    ``market_study.trend.<YYYY>.*`` (period ``actual``),
    ``ttm_performance.segment.<scale>.*`` / ``ttm_performance.market.*`` /
    ``pnl_benchmark.market.*`` / ``market_study.market.*`` rows. ``segment``
    is ``None`` for the market-wide figure. ``calendar_year`` is ``None`` for
    a trailing-twelve-month (``period == "ttm"``) or undated row.
    """

    model_config = ConfigDict(extra="forbid")

    calendar_year: int | None = None
    period: Literal["annual", "ttm", "undated"] = "annual"
    segment: str | None = None
    occupancy_pct: float | None = None
    adr_usd: float | None = None
    revpar_usd: float | None = None
    doc_type: str | None = None
    doc_name: str | None = None
    page: int | None = None
    #: The field path(s) the point was read from (for the trace).
    fields: list[str] = Field(default_factory=list)


class PnlBenchmarkCategory(BaseModel):
    """R-067 — one benchmark line mapped onto a model expense category.

    Built by ``services.pnl_benchmark_map`` from the report's comp-set
    ("peer") column. ``ratio`` is a fraction on ``ratio_basis`` —
    departmental lines over their own department's revenue, everything
    else over total revenue (the same basis the Future P&L's "% Rev" cell
    uses). Read-only: the engines do not read this block.
    """

    model_config = ConfigDict(extra="forbid")

    key: str
    label: str
    benchmark_line: str
    ratio: float | None = None
    ratio_basis: Literal["department_revenue", "total_revenue"]
    ratio_source: (
        Literal["computed_from_totals", "computed_from_par", "reported", "legacy_summary"]
        | None
    ) = None
    par_usd: float | None = None
    por_usd: float | None = None


class PnlBenchmarkBlock(BaseModel):
    """Peer-set ratios + PAR/POR figures from a PNL_BENCHMARK extraction."""

    model_config = ConfigDict(extra="forbid")

    peer_set_size: int | None = None
    peer_set_avg_keys: int | None = None
    # FON-97 — the benchmark report's filename (the most recent
    # PNL_BENCHMARK extraction's document), so the Future P&L's Benchmark
    # column can name its source document. None when the caller did not
    # carry the filename (older rows / unit fixtures).
    source_filename: str | None = None
    # R-067 — the report's cost lines mapped to the model's expense
    # categories (empty when the extraction carried no per-line rows).
    categories: list[PnlBenchmarkCategory] = Field(default_factory=list)
    rooms_dept_pct: float | None = None
    fb_dept_margin: float | None = None
    gop_margin: float | None = None
    a_and_g_pct: float | None = None
    sales_marketing_pct: float | None = None
    utilities_pct: float | None = None
    property_taxes_pct: float | None = None
    insurance_pct: float | None = None
    rooms_revenue_par: float | None = None
    total_revenue_par: float | None = None
    noi_par: float | None = None
    rooms_revenue_por: float | None = None
    fb_revenue_por: float | None = None


class MarketDataResponse(BaseModel):
    """Aggregated external-report envelope for the Market tab.

    The web app's Market tab + the forward-projection engine read this
    single endpoint instead of hitting three separate extraction
    queries. Every block is optional — empty when the deal has no
    extracted document of that type yet — so the frontend can render
    "awaiting <doc>" cards without needing a separate 404 path.
    """

    model_config = ConfigDict(extra="forbid")

    deal_id: UUID
    str_trend: StrTrendBlock | None = None
    cbre_horizons: CbreHorizonsBlock | None = None
    pnl_benchmark: PnlBenchmarkBlock | None = None
    #: FON-95 — market-level / chain-scale actuals by calendar year, for the
    #: Index Analysis "Market" row (historical half; CBRE Horizons is the
    #: forecast half). Empty when no report carries a market-level figure.
    market_history: list[MarketHistoryPoint] = Field(default_factory=list)
    sources: dict[str, list[UUID]] = Field(
        default_factory=dict,
        description=(
            "Map from doc_type ('STR_TREND' / 'CBRE_HORIZONS' / "
            "'PNL_BENCHMARK' / 'MARKET_STUDY') to the document_ids whose "
            "extractions fed each block. Lets the UI deep-link from a block "
            "back to the underlying source PDF."
        ),
    )


# ─────────────────────────── helpers ───────────────────────────


def _now() -> datetime:
    return datetime.now(UTC)


# ─────────────────────────── upload validation ───────────────────────────
#
# Wave 1 hardening (June 2026). Reject obvious garbage at the
# request boundary so a stray 500 MB MOV / 200 MB PDF doesn't drag
# the worker into a 60-second LlamaParse spiral that's guaranteed
# to FAIL. Numbers are deliberately loose — the largest legit OM
# Sam has shipped was 38 MB, biggest workbook 18 MB.
#
# Cap is env-overridable via ``MAX_UPLOAD_MB`` (default 50). Read
# lazily so a test that bumps the setting via env or monkeypatch
# takes effect without reloading the module.


def _max_upload_bytes() -> int:
    return get_settings().MAX_UPLOAD_MB * 1024 * 1024


# Module-level alias preserved for tests + readability at the call
# site. Computed at import — bumping the env after worker boot
# requires a restart, which matches every other Settings field.
_MAX_UPLOAD_BYTES = _max_upload_bytes()

# Lower-cased file extensions Fondok accepts. PDF for OMs / reports,
# Excel for P&Ls / room mixes, CSV for raw exports, Word for the
# narrative spec sheet, PowerPoint for OM teasers (R-030 — OMs often
# arrive as decks). Google Sheets / Slides arrive as their .xlsx /
# .pptx / .csv exports. Every entry has a registered parser
# (``extraction/parser.py``); legacy / foreign formats (.ppt, .key,
# .doc, .ods, .gsheet, …) are rejected up front with a conversion
# hint (``extraction.parser.CONVERT_FIRST_HINTS``) rather than
# accepted and then failing at parse time.
_ALLOWED_EXTENSIONS = {
    ".pdf",
    ".xls",
    ".xlsx",
    ".xlsm",
    ".csv",
    ".docx",
    ".pptx",
}

# Lower-cased Content-Type prefixes. We match by prefix so the
# vendor-specific ``application/vnd.openxmlformats-officedocument…``
# Office MIME types pass without a full enumeration. Browsers and
# Excel exports also sometimes send ``application/octet-stream`` for
# .xlsm — we don't allowlist that, but the extension check above
# catches it.
_ALLOWED_MIME_PREFIXES = (
    "application/pdf",
    "application/vnd.openxmlformats",  # .xlsx / .docx / .pptx family
    "application/vnd.ms-excel",  # .xls
    "application/vnd.ms-excel.sheet.macroenabled",  # .xlsm
    "application/msword",  # legacy .doc — the conversion hint rejects it first
    "text/csv",
    # Some browsers / OSes send no explicit MIME for legitimate
    # .csv uploads ("application/octet-stream" or ""); the extension
    # check covers those — they don't need to appear here.
)


def _content_matches_extension(filename: str, body: bytes) -> bool:
    """Magic-byte sniff: does the leading byte signature match what
    the filename's extension implies?

    Sam QA: a ``.exe`` renamed to ``.pdf`` slipped through the
    extension/MIME allowlist (the MIME side is intentionally permissive
    so broker-stripped uploads aren't blocked). This second pass reads
    the first few bytes and rejects anything whose magic doesn't match.

    Permissive on .csv — CSVs have no magic (legacy .doc is now rejected
    earlier with a conversion hint); we accept whatever the allowlist passed for
    those. Everything else (PDF / xlsx / xlsm / docx / pptx / xls) has a well-known
    magic and we enforce it.
    """
    if not body or len(body) < 4:
        return False
    name = (filename or "").lower()
    dot = name.rfind(".")
    ext = name[dot:] if dot >= 0 else ""
    head = body[:8]
    if ext == ".pdf":
        # PDF spec: every conforming file starts with ``%PDF-`` in the
        # first 1024 bytes. We require it in the first 8 — every PDF
        # I've ever seen lands it at offset 0.
        return head.startswith(b"%PDF-")
    if ext in (".xlsx", ".xlsm", ".docx", ".pptx"):
        # ZIP archive (Office Open XML) — starts with ``PK\x03\x04``.
        return head.startswith(b"PK\x03\x04") or head.startswith(b"PK\x05\x06")
    if ext == ".xls":
        # Legacy OLE Compound Document — starts with the well-known
        # ``D0 CF 11 E0 A1 B1 1A E1`` signature.
        return head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    # .csv (no magic, just text) and .doc (weak magic, varied) — trust
    # the extension/MIME pass.
    return True


def _is_allowed_upload(filename: str, content_type: str | None) -> bool:
    """Return True when ``filename`` extension OR ``content_type``
    matches the Wave 1 allowlist. Reject only when BOTH fail.

    Why permissive: real-world broker uploads occasionally arrive
    with stripped or generic content-types (e.g. ``application/octet-stream``)
    even though the file is a legit PDF. Insisting on both checks would
    block uploads that obviously belong here. A spreadsheet with a
    ``.pdf`` extension is similarly rare — we trade a sliver of false-
    accept risk for far fewer false-rejects.
    """
    name = (filename or "").lower()
    dot = name.rfind(".")
    ext = name[dot:] if dot >= 0 else ""
    ext_ok = ext in _ALLOWED_EXTENSIONS
    ct = (content_type or "").lower().strip()
    ct_ok = any(ct.startswith(prefix) for prefix in _ALLOWED_MIME_PREFIXES)
    return ext_ok or ct_ok


# A .xlsx that's tiny is almost never a full-year P&L — real T-12s
# carry 12 monthly columns × dozens of departmental lines and weigh
# in around 80-300KB at the smallest. Anything materially below
# that threshold is more likely a room-types lookup, a rate sheet,
# or a one-tab summary. Falling through to the T12 default for
# those wastes an extractor LLM call on the wrong USALI schema and
# returns 0 fields (Sam QA 2026-05-30: ROOM TYPES COUNT LOCATION.xlsx
# at 11KB classified as T12). Threshold tuned to admit thin annual
# P&L exports from small properties while excluding lookup tables.
_TINY_XLSX_BYTES = 30_000


#: Filename tokens that name debt (``_guess_doc_type``) …
_DEBT_FILENAME_TOKENS: frozenset[str] = frozenset({"debt", "loan", "loans", "mortgage"})
#: … and the document forms that make such a file a debt DOCUMENT.
_DEBT_DOCUMENT_FORM_TOKENS: frozenset[str] = frozenset(
    {"template", "upload", "agreement", "agreements", "terms", "note", "commitment", "input", "inputs"}
)
#: Words that name a financial statement or report: never a debt document.
_STATEMENT_FILENAME_TOKENS: frozenset[str] = frozenset(
    {
        "statement", "statements", "financials", "financial", "budget", "operating",
        "forecast", "appraisal", "service", "sizing", "reporting", "report",
    }
)


def _guess_doc_type(filename: str, size_bytes: int | None = None) -> str:
    """Cheap filename-driven hint. The Router agent overrides on extract.

    Live smoke test caught a regression: ``sample_OM.pdf`` was being
    classified as T12 because the OM check required the ENTIRE base
    name to equal "om". The looser ``"_om" in name`` / token check
    correctly catches "sample_OM.pdf" and "Coral_Bay_OM_v2.pdf"
    without false-matching benign substrings (the previous
    ``"offering" in name`` check is preserved).

    Order matters: more-specific external-report types
    (``STR_TREND``, ``PNL_BENCHMARK``, ``CBRE_HORIZONS``) are checked
    BEFORE the broader ``STR`` / ``PNL`` so a "STR_trend.pdf" doesn't
    get mis-routed as a plain STR benchmark and lose its comp-set
    fan-out.

    When ``size_bytes`` is provided AND the file is a tiny .xlsx
    (< 30KB), the function refuses to fall through to the T12 default
    and returns ``UNKNOWN`` instead — small Excel files are nearly
    always lookups / rate sheets, not full P&Ls, and the Extractor
    will burn an LLM call returning 0 fields if pointed at the
    wrong schema.
    """
    name = (filename or "").lower()
    base = name.rsplit(".", 1)[0]
    # Tokenize on underscore, hyphen, AND whitespace — uploads from
    # broker pipelines sometimes carry literal-space filenames
    # ("ROOM TYPES COUNT LOCATION.xlsx") that the old underscore-only
    # split treated as one giant token, defeating every heuristic
    # below (Sam QA 2026-05-30).
    tokens = set(
        base.replace("-", "_").replace(" ", "_").split("_")
    )

    # Room mix / unit mix lookup tables — usually thin Excel files.
    # Check before the size guard so a "room_types_breakdown.xlsx"
    # gets the correct ROOM_MIX label even when tiny.
    if (
        ("room" in tokens and ("types" in tokens or "type" in tokens))
        or ("rooms" in tokens and ("types" in tokens or "type" in tokens))
        or ("room" in tokens and "mix" in tokens)
        or ("unit" in tokens and "mix" in tokens)
        or "roommix" in name
        or "unitmix" in name
        or "room_count" in name
        or "roomcount" in name
        or "key_count" in name
        or ("room" in tokens and "count" in tokens)
    ):
        return "ROOM_MIX"

    # External market reports (May 7 scope) — check first so the more
    # specific patterns win over the generic STR / PNL fallbacks.
    if (
        ("str" in tokens and "trend" in tokens)
        or ("trend" in tokens and ("comp" in tokens or "compset" in tokens))
        or "comp_set" in name
        or "compset" in name
        or "competitive_set" in name
        or "competitiveset" in name
        or ("str" in tokens and ("comp" in tokens or "competitive" in tokens))
    ):
        return "STR_TREND"
    # R-067 — a CBRE P&L benchmark ("CBRE Benchmarker", "CBRE Trends in
    # the Hotel Industry", "CBRE_PnL_Benchmark_Submarket.pdf") is a
    # PNL_BENCHMARK, not a Horizons forecast. Checked BEFORE the bare
    # ``cbre`` token below, which otherwise swallowed every CBRE file.
    if "horizons" not in tokens and (
        "benchmark" in tokens
        or "benchmarker" in tokens
        or "benchmarks" in tokens
        or (
            "cbre" in tokens
            and (
                "trends" in tokens
                or "pnl" in tokens
                or "p&l" in name
                or "usali" in tokens
                or "hotstats" in tokens
            )
        )
    ):
        return "PNL_BENCHMARK"
    if "cbre" in tokens or "horizons" in tokens or "forecast" in tokens:
        return "CBRE_HORIZONS"
    if (
        "benchmark" in tokens
        or "hotstats" in tokens
        or "por_par" in name
        or "porpar" in name
        or "industry_avg" in name
        or "industryavg" in name
        or ("industry" in tokens and "avg" in tokens)
    ):
        return "PNL_BENCHMARK"

    # Wave 1 — 11-category guided onboarding additions. Each filename
    # hint maps onto a recommended-for-IC category so a "coi_2025.pdf"
    # or "phase1_environmental.pdf" gets bucketed correctly even when
    # the Router LLM is offline. Order matters — more-specific tokens
    # before generic fall-throughs.
    if (
        "insurance" in tokens
        or "coi" in tokens
        or "policy" in tokens and "ins" in name
        or ("certificate" in tokens and ("insurance" in name or "liability" in name))
        or "loss_run" in name
        or "lossrun" in name
    ):
        return "INSURANCE"
    if (
        ("property" in tokens and ("tax" in tokens or "taxes" in tokens))
        or "property_tax" in name
        or "propertytax" in name
        or "tax_bill" in name
        or "taxbill" in name
        or "assessor" in tokens
        or "assessment" in tokens
    ):
        return "PROPERTY_TAX"
    if (
        "capex" in tokens
        or "capital_expenditure" in name
        or "capitalexpenditure" in name
        or ("pip" in tokens and ("scope" in tokens or "budget" in tokens))
        or "ffe_reserve" in name
        or "ffereserve" in name
        or "renovation_budget" in name
    ):
        return "CAPEX"
    if (
        "floorplan" in tokens
        or "floor_plan" in name
        or "site_plan" in name
        or "siteplan" in name
        or "franchise_agreement" in name
        or "brand_standards" in name
        or "property_info" in name
        or "propertyinfo" in name
    ):
        return "PROPERTY_INFO"
    if (
        "lease" in tokens
        or "leases" in tokens
        or "ground_lease" in name
        or "groundlease" in name
        or "management_agreement" in name
        or "operator_agreement" in name
    ):
        return "LEASES"
    if (
        "alta" in tokens
        or "phase1" in tokens
        or "phase_1" in name
        or "phase2" in tokens
        or "phase_2" in name
        or "environmental" in tokens
        or "pca" in tokens
        or "engineering_report" in name
        or "structural_report" in name
        or "survey" in tokens
        or "surveys" in tokens
    ):
        return "SURVEYS"
    if "t12" in name or "t-12" in name:
        return "T12"
    if "om" in tokens or base == "om" or "offering" in name or "memorandum" in name:
        return "OM"
    if "str" in tokens or "smith" in name:
        return "STR"
    if "rent" in name and "roll" in name:
        return "RENT_ROLL"
    if "market" in name:
        return "MARKET_STUDY"
    if "p&l" in name or "pnl" in name or "p_l" in name:
        return "PNL"
    # W5 (2026-11): a debt / loan DOCUMENT — term sheet, loan agreement, the
    # Fondok debt upload template — is DEBT. Without this rule the Router's
    # off-enum fallback dropped "Kimpton_Fondok_Debt_Upload_Template.xlsx"
    # through to the T12 default, and the template outranked every real P&L
    # on the deal as an undated "current" T-12. A loan word alone is not
    # enough ("Operating Statement - Loan Package.xlsx" is a P&L): the name
    # must also say what kind of debt document it is, and must not name a
    # statement. DEBT is a non-financial Router label, so a real P&L that
    # still lands here is rescued by the structural recognizer (Bug H).
    if not (tokens & _STATEMENT_FILENAME_TOKENS) and (
        "term_sheet" in name.replace(" ", "_")
        or "termsheet" in name
        or (tokens & _DEBT_FILENAME_TOKENS and tokens & _DEBT_DOCUMENT_FORM_TOKENS)
    ):
        return "DEBT"
    if "contract" in name:
        return "CONTRACT"

    # Tiny-xlsx guard — don't fall through to the T12 default for
    # spreadsheets too small to plausibly be a P&L.
    if (
        size_bytes is not None
        and (name.endswith(".xlsx") or name.endswith(".xlsm"))
        and size_bytes < _TINY_XLSX_BYTES
    ):
        return "UNKNOWN"

    return "T12"


# Lower-cased period_type tokens the Extractor emits on P&L documents
# under `p_and_l_usali.period_type`. Maps to the narrower DocType.
_PERIOD_TYPE_TO_PNL_DOC_TYPE: dict[str, str] = {
    # A calendar/fiscal ANNUAL P&L is a PNL, not a T-12. Only a genuine
    # trailing-twelve maps to T12. Previously all full-year periods mapped
    # to T12, which conflated an FY2023 annual with the current TTM — that
    # emptied the "Annual/Monthly P&L" checklist bucket, blocked FON-22's
    # primary-source ranking, and (via the frontend doc_type fallback)
    # forced annual P&Ls into the T-12 historicals column. Engine grounding
    # is unaffected: the loaders filter T12/PNL/... and rank by the
    # extracted period_type field + period recency, not by this label.
    "annual": "PNL",
    "fiscal_year": "PNL",
    "full_year": "PNL",
    "trailing_twelve": "T12",
    "ttm": "T12",
    "t12": "T12",
    "rolling_twelve": "T12",
    "ytd": "PNL_YTD",
    "year_to_date": "PNL_YTD",
    "monthly": "PNL_MONTHLY",
    "month": "PNL_MONTHLY",
    "single_month": "PNL_MONTHLY",
    # Quarterly P&Ls are uncommon enough to leave broadly classified.
    # They'll still pass the engine_runner SQL filter as PNL.
}


def _canonical_doc_type(value: str | None) -> str:
    """Collapse a doc-type token to its canonical comparison form.

    Two stores feed the misclassification check:
      * ``user_provided_doc_type`` — wizard-supplied canonical enum
        ``T12``, but legacy uploads / external clients sometimes
        emit ``"T-12"``, ``"t 12"``, or ``"PNL_MONTHLY"`` with mixed
        case. The Router-or-refined ``doc_type`` is always canonical
        enum form.
      * The Router-or-refined ``doc_type`` is canonical enum form.

    Sam QA (Bug #2, June 2026): a banner fired on a correctly
    categorized T-12 because the user-supplied string and the AI
    label compared as plain strings: ``"T-12" != "T12"``. This helper
    canonicalizes both sides — uppercases, strips, and drops
    hyphens / spaces / underscores so the three common surface forms
    (``T-12`` / ``T 12`` / ``T_12`` / ``T12``) collapse to ``T12``.
    Returns ``""`` for empty input so the misclassified check can
    short-circuit on missing tags via truthiness.
    """
    if value is None:
        return ""
    return value.upper().replace("-", "").replace(" ", "").replace("_", "").strip()


def _refine_pnl_doc_type(
    classified: str | None, fields: list[dict[str, Any]]
) -> str | None:
    """Refine a P&L-ish doc_type using the extracted period_type.

    The Router agent classifies docs from filename + first ~2k chars and
    can't reliably distinguish a single-month P&L from a true trailing-
    twelve. The Extractor pulls the period span off the table itself
    under ``p_and_l_usali.period_type``. We use that to narrow the
    persisted ``doc_type`` so downstream engines rank annual T-12s
    above YTD/monthly rolls (Rani's QA: a May 2024 monthly was being
    treated as a T-12).

    Returns ``None`` to mean "no change" — the caller still falls back
    to updating just the status. Non-P&L doc types (OM, STR, etc.)
    pass through unchanged.
    """
    base = (classified or "").upper().strip() or None
    # Only refine docs the Router landed in the P&L family.
    if base not in {"T12", "PNL", "PNL_MONTHLY", "PNL_YTD"}:
        return base
    if not isinstance(fields, list):
        return base
    period_type = ""
    for f in fields:
        if not isinstance(f, dict):
            continue
        name = (f.get("field_name") or "").strip().lower()
        if not name.endswith("period_type"):
            continue
        v = f.get("value")
        if isinstance(v, str) and v.strip():
            period_type = v.strip().lower()
            break
    if not period_type:
        return base
    refined = _PERIOD_TYPE_TO_PNL_DOC_TYPE.get(period_type)
    if refined is None:
        return base
    return refined


# ── Document-type classification (Wave 5 dispatch refactor) ──────────
#
# Two phases of doc-type classification, previously inlined in
# ``_run_graph_extraction`` (pre-extraction, decides which extractor to
# run) and the extraction success-branch (post-extraction refinement,
# needs the extracted ``fields``). Extracted into ``classify_for_extraction``
# and ``refine_doc_type_post_extraction`` respectively. Zero behavior
# change — the label sets / thresholds below were duplicated inline in
# both the Bug H override block and the misclassification-banner block;
# they now live here ONCE.

# Router labels whose downstream semantics are non-financial. When the
# Router lands here but the structural recognizer is confident the
# payload is a P&L (Bug H), the doc_type is rewritten to a P&L lane so
# the YoY / broker-question engines (which filter T12/PNL/PNL_MONTHLY/
# PNL_YTD) actually see the row.
_NON_FINANCIAL_ROUTER_LABELS = {
    # W5 review I1: a P&L typed DEBT (filename hint / Router) is rescued.
    "DEBT",
    "PROPERTY_INFO",
    "UNKNOWN",
    "CONTRACT",
    "PROPERTY_TAX",
    "INSURANCE",
    "CAPEX",
    "LEASES",
    "SURVEYS",
    "ROOM_MIX",
}
# Router financial labels. When the Router lands here but the recognizer
# is confident the payload is an STR Trend / CoStar report (Bug J),
# rewrite to STR_TREND so the comp-set / Index Analysis pipeline sees it.
_FINANCIAL_ROUTER_LABELS = {"T12", "PNL", "PNL_MONTHLY", "PNL_YTD"}
# Structural-recognizer confidence floors for the Bug H / Bug J overrides.
_STRUCTURAL_PNL_OVERRIDE_THRESHOLD = 0.85
_STRUCTURAL_STR_OVERRIDE_THRESHOLD = 0.85


@dataclass
class ClassificationDecision:
    """Phase 1 (pre-extraction) doc-type decision.

    ``doc_type`` — the doc_type to hand the extractor.
    ``route`` — the byte-identical route sentinel embedded into the
        agent_version string (``router:{route};extractor``), parsed back
        out by ``_parse_route_from_agent_version``.
    ``source`` — which strategy won (``pre-router-override`` / ``router``
        / ``router-fallback`` / ``hint-fallback``). The call site keys the
        early ``UPDATE documents SET doc_type`` side-effect off
        ``pre-router-override``.
    """

    doc_type: str
    route: str
    source: str


@dataclass
class RefinedClassification:
    """Phase 2 (post-extraction) doc-type refinement result.

    ``doc_type`` — the refined doc_type to persist (may be ``None`` when
        the refinement produced no change and the caller only updates
        status).
    ``ai_proposed_doc_type`` — the value bound to the ``ai_proposed_doc_type``
        column: the Router's read (``normalized_ai``) when misclassified,
        the Router's overridden-original call when a structural override
        rewrote the type, else ``None``.
    ``misclassified`` — the analyst-tag-vs-AI disagreement flag.
    ``route`` — threaded through unchanged (Phase 2 does not alter it).
    Extra fields carry state the call-site UPDATE branches / logging need:
    ``classified_doc_type`` (mutated by the Bug H/J overrides),
    ``structural_pnl_score`` (persisted on every branch),
    ``normalized_ai`` (banner label + misclassified-branch apdt),
    ``router_overridden_original`` (refined-branch apdt).
    """

    doc_type: str | None
    ai_proposed_doc_type: str | None
    misclassified: bool
    route: str | None
    classified_doc_type: str | None
    structural_pnl_score: float
    normalized_ai: str | None
    router_overridden_original: str | None


def _is_debt_terms_extraction(fields: list[dict[str, Any]]) -> bool:
    """See :func:`app.extraction.debt_terms.is_debt_terms_extraction` — the one
    predicate the T-12 loader's ranking shares."""
    from ..extraction.debt_terms import is_debt_terms_extraction

    return is_debt_terms_extraction(fields)


def refine_doc_type_post_extraction(
    *,
    classified_doc_type: str | None,
    route: str | None,
    fields: list[dict[str, Any]],
    user_provided_doc_type: str | None,
    doc_id: str,
) -> RefinedClassification:
    """Phase 2: refine the doc_type using the extracted ``fields``.

    Same ordered strategies (and byte-identical log lines) as the inline
    extraction success-branch it replaces:

      1. ``_refine_pnl_doc_type`` — narrow T12 ↔ PNL_MONTHLY/PNL_YTD from
         the extracted ``period_type``.
      2. Bug H — Router non-financial label + recognizer confident P&L
         (``is_pnl`` and ``pnl_score >= 0.85``) → rewrite to a P&L lane.
      3. Bug J — Router financial label + recognizer confident STR
         (``is_str`` and ``str_score >= 0.85`` and not ``is_pnl``) →
         rewrite to STR_TREND.
      4. Misclassification banner (Wave 1 #1 + Bug #2 v4 structural
         override): compare the analyst tag against the AI proposal and
         set/clear ``misclassified`` + ``ai_proposed_doc_type``.

    Pure decision function — the caller owns the persistence UPDATE and
    the year-mismatch derivation.
    """
    from ..services.structural_recognizer import classify_structure

    refined_doc_type = _refine_pnl_doc_type(classified_doc_type, fields)

    structural_signals = classify_structure(fields)
    structural_pnl_score = float(structural_signals.pnl_score)

    router_overridden_original: str | None = None
    # W5 (2026-11) — a P&L label on an extraction that carries debt terms and
    # not one P&L statement line is a mis-typed debt document (the Fondok
    # debt upload template typed T12 by the filename fallback). Retype it
    # DEBT so it leaves the P&L family and can never become the primary
    # statement; the original call travels on ``ai_proposed_doc_type``.
    label = (refined_doc_type or classified_doc_type or "").upper().strip()
    if (
        label in _FINANCIAL_ROUTER_LABELS
        and not structural_signals.is_pnl
        and _is_debt_terms_extraction(fields)
    ):
        logger.info(
            "debt-shaped extraction under a P&L label: %s → DEBT doc=%s",
            label,
            doc_id,
        )
        router_overridden_original = label
        refined_doc_type = "DEBT"
        classified_doc_type = "DEBT"
    router_call_for_override = (
        (refined_doc_type or classified_doc_type or "")
        .upper()
        .strip()
    )
    if (
        router_call_for_override in _NON_FINANCIAL_ROUTER_LABELS
        and structural_signals.is_pnl
        and structural_pnl_score
        >= _STRUCTURAL_PNL_OVERRIDE_THRESHOLD
    ):
        # Re-run the period-type narrowing against the structural
        # override so a single-month upload lands as PNL_MONTHLY rather
        # than the catch-all T12.
        overridden = _refine_pnl_doc_type("T12", fields) or "T12"
        router_overridden_original = router_call_for_override
        logger.info(
            "structural_recognizer overrode Router: %s → %s "
            "(signal=%.2f, %s) doc=%s",
            router_call_for_override,
            overridden,
            structural_pnl_score,
            structural_signals.reason,
            doc_id,
        )
        refined_doc_type = overridden
        classified_doc_type = overridden
    elif (
        router_call_for_override in _FINANCIAL_ROUTER_LABELS
        and structural_signals.is_str
        and float(structural_signals.str_score)
        >= _STRUCTURAL_STR_OVERRIDE_THRESHOLD
        and not structural_signals.is_pnl
    ):
        # Sam QA Bug J: STR Trend mis-classified as T12.
        router_overridden_original = router_call_for_override
        logger.info(
            "structural_recognizer overrode Router (Bug J): "
            "%s → STR_TREND (str_score=%.2f, %s) doc=%s",
            router_call_for_override,
            float(structural_signals.str_score),
            structural_signals.reason,
            doc_id,
        )
        refined_doc_type = "STR_TREND"
        classified_doc_type = "STR_TREND"

    ai_proposed_doc_type = refined_doc_type or classified_doc_type

    normalized_ai = (
        (ai_proposed_doc_type or "").upper().strip() or None
    )
    canonical_user = _canonical_doc_type(user_provided_doc_type)
    canonical_ai = _canonical_doc_type(normalized_ai)
    misclassified_flag = bool(
        canonical_user
        and canonical_ai
        and canonical_user != canonical_ai
    )

    _PNL_TAG_CANONICALS = {"T12", "PNL", "PNLMONTHLY", "PNLYTD"}
    user_tag_is_pnl = canonical_user in _PNL_TAG_CANONICALS

    from ..extraction.trailing_twelve import is_derived_trailing_twelve

    if (
        user_tag_is_pnl
        and canonical_user != "T12"
        and is_derived_trailing_twelve(fields)
    ):
        # W5 (2026-11) — the statement's own dated month columns and lines
        # prove a trailing twelve months (``extraction.trailing_twelve``),
        # but the analyst tagged it monthly / YTD / annual. Keep the tag as
        # the document type, never silently: raise the banner proposing T-12.
        # The engines rank on the statement's period fields, which already say
        # trailing twelve.
        misclassified_flag = True
        normalized_ai = "T12"
        logger.info(
            "router v4: doc=%s user tagged %s, dated monthly columns prove a "
            "trailing twelve — proposing T12",
            doc_id,
            user_provided_doc_type,
        )
    elif structural_signals.is_pnl and user_tag_is_pnl:
        # Trust the user's tag — recognizer confirms shape.
        if misclassified_flag:
            logger.info(
                "router v4: doc=%s structural override — "
                "user tagged %s, router said %s, recognizer "
                "confirms P&L (%s). Clearing misclassified.",
                doc_id,
                user_provided_doc_type,
                normalized_ai,
                structural_signals.reason,
            )
        misclassified_flag = False
        # FON-18 root cause: bind the REAL enum value (with separators),
        # NOT ``canonical_user`` — that's the underscore-stripped COMPARISON
        # form (_canonical_doc_type), so using it as the persisted doc_type
        # turned "PNL_MONTHLY" into "PNLMONTHLY", which matches no DocType
        # member and silently dropped the doc from coverage + ranking.
        resolved_user = (user_provided_doc_type or "").upper().strip()
        normalized_ai = resolved_user
        refined_doc_type = resolved_user
    elif (
        structural_signals.is_pnl
        and canonical_user
        and not user_tag_is_pnl
    ):
        # Analyst uploaded a P&L under a non-P&L tag — structural wins.
        misclassified_flag = True
        if not normalized_ai:
            normalized_ai = "T12"  # generic P&L lane

    # Resolve the value the persistence branches bind to
    # ``ai_proposed_doc_type``: normalized_ai when misclassified, the
    # Router's overridden-original call when a structural override
    # rewrote the type, else NULL.
    if misclassified_flag:
        resolved_apdt = normalized_ai
    elif refined_doc_type:
        resolved_apdt = router_overridden_original
    else:
        resolved_apdt = None

    return RefinedClassification(
        doc_type=refined_doc_type,
        ai_proposed_doc_type=resolved_apdt,
        misclassified=misclassified_flag,
        route=route,
        classified_doc_type=classified_doc_type,
        structural_pnl_score=structural_pnl_score,
        normalized_ai=normalized_ai,
        router_overridden_original=router_overridden_original,
    )


async def classify_for_extraction(
    *,
    filename: str,
    pages: list[dict[str, Any]],
    tenant_id: str,
    deal_id: str,
    doc_id: str,
) -> ClassificationDecision:
    """Phase 1 (pre-extraction) doc-type decision.

    Ordered strategies (byte-identical route sentinels + log lines to the
    inline block it replaces):

      1. pre-router structural override — ``detect_text_signals`` over the
         FULL parsed text says ``looks_str`` → pin STR_TREND and skip the
         Router LLM call entirely (``route=extract-pre-router-structural-
         override``, ``source=pre-router-override``). The caller performs
         the early ``UPDATE documents SET doc_type`` side-effect when it
         sees this source — kept OUT of this pure decision function.
         FON-123 — ``looks_str`` needs STR's TEMPLATE fingerprint (the
         STAR Report header, "Index (MPI)" / "My Property" row labels,
         tab names, CoStar footer), not just comp-set vocabulary; a
         narrative with a comp list (the one-page Business Plan .docx)
         falls through to the Router like any other document.
      2. Router LLM (``run_router``) — ``route`` from the router, or
         ``extract-fallback`` if the call raises.
      3. filename-hint fallback (``_guess_doc_type``) — when the router
         returns an invalid / off-enum doc_type (``UNKNOWN`` sentinel,
         rate-limit, off-list) → ``route=extract-hint-fallback``.

    Template extraction (which does real work + re-derives doc_type) stays
    at the call site, driven by ``ClassificationDecision.doc_type``.
    """
    from fondok_schemas import DocType

    from ..agents.router import RouterInput, run_router

    # Small content sample for the Router classification — first ~2
    # pages is plenty to recognize doc type without paying to
    # serialize the whole document.
    router_sample = "\n\n".join(
        (p.get("text", "") or "") for p in pages[:2]
    )[:2000]

    # Cheap filename-based doc-type hint passes to Router; agent confirms.
    hint = _guess_doc_type(filename)

    # Pre-compute structural text signals on the FULL parsed text BEFORE
    # the Router runs. If the full document is unambiguously STR-shaped
    # (template fingerprint + vocabulary, FON-123), bypass the Router
    # entirely and pin doc_type to STR_TREND. Vocabulary-only matches are
    # ambiguous and go to the Router.
    from ..services.structural_recognizer import (
        detect_text_signals as _detect_text_signals,
    )

    full_text_for_recognizer = "\n\n".join(
        (p.get("text", "") or "") for p in pages
    )
    pre_router_text_signals = _detect_text_signals(full_text_for_recognizer)
    pre_router_str_override: str | None = None
    if pre_router_text_signals.looks_str:
        pre_router_str_override = "STR_TREND"
        logger.info(
            "pre-router structural override: doc=%s str_markers=%d "
            "template_markers=%d pnl_markers=%d matched=%s — pinning "
            "doc_type=STR_TREND, skipping Router LLM call",
            doc_id,
            pre_router_text_signals.str_marker_hits,
            pre_router_text_signals.template_marker_hits,
            pre_router_text_signals.pnl_marker_hits,
            ", ".join(pre_router_text_signals.str_markers_matched[:5]),
        )
    elif pre_router_text_signals.str_marker_hits >= 4:
        # FON-123 — STR vocabulary without STR's template: ambiguous, so
        # the Router decides. Logged so a missed real report is findable.
        logger.info(
            "pre-router structural override NOT applied: doc=%s str_markers=%d "
            "template_markers=%d pnl_markers=%d — vocabulary only, Router decides",
            doc_id,
            pre_router_text_signals.str_marker_hits,
            pre_router_text_signals.template_marker_hits,
            pre_router_text_signals.pnl_marker_hits,
        )

    if pre_router_str_override is not None:
        doc_type = pre_router_str_override
        route = "extract-pre-router-structural-override"
        source = "pre-router-override"
    else:
        router_input = RouterInput(
            tenant_id=tenant_id,
            deal_id=deal_id,
            filename=filename,
            content_sample=router_sample,
        ) if "filename" in RouterInput.model_fields else RouterInput(
            tenant_id=tenant_id, deal_id=deal_id,
        )
        try:
            router_out = await run_router(router_input)
            doc_type = getattr(router_out, "doc_type", None) or hint
            route = getattr(router_out, "route", "extract")
            source = "router"
        except Exception as exc:
            logger.warning("router failed for doc=%s — falling back to %s: %s", doc_id, hint, exc)
            doc_type = hint
            route = "extract-fallback"
            source = "router-fallback"

    # The router returns 'UNKNOWN' as a sentinel when the LLM call
    # rate-limits, the credit balance is exhausted, or the model emits
    # an off-list value. 'UNKNOWN' is not a valid DocType enum member,
    # so passing it through to ExtractorDocument crashes Pydantic
    # validation and the upload row lands FAILED. Fall back to the
    # cheap filename hint instead so extraction still proceeds.
    valid_types = {dt.value for dt in DocType}
    if doc_type not in valid_types:
        logger.warning(
            "router returned invalid doc_type=%r for doc=%s — falling back to filename hint=%s",
            doc_type,
            doc_id,
            hint,
        )
        doc_type = hint
        route = "extract-hint-fallback"
        source = "hint-fallback"

    return ClassificationDecision(
        doc_type=doc_type, route=route, source=source
    )


# ─────────── FON-41 / R-036 — CAPEX subcategory (doc_subtype) ───────────

# The subcategories each doc_type accepts. Only CAPEX has any today; every
# other doc_type stores NULL. Deliberately NOT new DocType values — the
# Router, the extractor and every engine keep reading plain ``CAPEX``.
#
# CAPEX lanes (mirrored by ``apps/web/src/lib/docSubtype.ts`` and read by
# ``services.renovation_budget``):
#   pip       PIP / Renovation budget — the day-one PIP, owner budget or
#             approved capital plan. The ONLY tagged lane that grounds
#             ``renovation_budget`` (untagged NULL counts as this lane).
#   future    Future CapEx — forward hold-period plan. Reference only; the
#             loader reads ``future_capex.*`` off it and nothing else.
#   historic  Historic CapEx — spend already incurred. Reference only; the
#             loader reads ``historic_capex.*`` off it and nothing else.
# The lane never reaches the extractor (the prompt is per doc_type), so
# adding one does not change extraction output and needs no pv bump.
DOC_SUBTYPES_BY_DOC_TYPE: dict[str, frozenset[str]] = {
    "CAPEX": frozenset({"pip", "future", "historic"}),
}

_DOC_SUBTYPE_CACHE_KEY = "fondok_documents_has_doc_subtype"


def _normalize_doc_subtype(doc_type: str | None, raw: Any) -> str | None:
    """Return the canonical subtype for ``doc_type`` or ``None``.

    Empty / unknown values and subtypes on a doc_type that takes none
    collapse to ``None`` — the upload must never fail on a stray tag.
    """
    if not isinstance(raw, str) or not raw.strip():
        return None
    allowed = DOC_SUBTYPES_BY_DOC_TYPE.get((doc_type or "").upper().strip())
    candidate = raw.strip().lower()
    if not allowed or candidate not in allowed:
        return None
    return candidate


async def _documents_has_doc_subtype(session: AsyncSession) -> bool:
    """Does the live ``documents`` table carry ``doc_subtype`` (FON-41)?

    Same catalog-introspection pattern as ``deals._deals_has_proposed_brand``:
    a failed probe SELECT would poison the open transaction, so we read the
    catalog instead. Any failure answers False — reads then return NULL and
    writes are skipped rather than 500ing on a not-yet-migrated schema.
    Memoised on ``session.info``.
    """
    try:
        cached = session.info.get(_DOC_SUBTYPE_CACHE_KEY)
    except Exception:
        cached = None
    if isinstance(cached, bool):
        return cached
    try:
        is_sqlite = (
            session.bind is not None and session.bind.dialect.name == "sqlite"
        )
        if is_sqlite:
            rows = await session.execute(text("PRAGMA table_info(documents)"))
            have = {str(r[1]).lower() for r in rows.fetchall()}
        else:
            rows = await session.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'documents'"
                )
            )
            have = {str(r[0]).lower() for r in rows.fetchall()}
        answer = "doc_subtype" in have
    except Exception:
        answer = False
    if not answer:
        logger.warning(
            "documents: doc_subtype column absent — reading NULL and "
            "skipping writes until the startup migration runs"
        )
    with contextlib.suppress(Exception):
        session.info[_DOC_SUBTYPE_CACHE_KEY] = answer
    return answer


async def _with_doc_subtype(session: AsyncSession, sql: str) -> str:
    """Fill the ``/*doc_subtype*/`` marker in a documents SELECT with the
    real column, or a NULL stand-in on a schema without it."""
    col = (
        ", doc_subtype"
        if await _documents_has_doc_subtype(session)
        else ", NULL AS doc_subtype"
    )
    return sql.replace("/*doc_subtype*/", col)


def _row_to_record(row: dict[str, Any]) -> DocumentRecord:
    # Surface typed error info to the UI when present. The
    # extraction_data JSON blob carries `error_kind` and
    # `error_message` for FAILED rows (set on PARSE_FAILED or
    # extraction-time 0-field empties). Web reads these to show an
    # actionable banner instead of just "Pending" / "Failed".
    error_kind: str | None = None
    error_message: str | None = None
    raw_ed = row.get("extraction_data")
    if isinstance(raw_ed, str) and raw_ed:
        try:
            raw_ed = json.loads(raw_ed)
        except (json.JSONDecodeError, TypeError):
            raw_ed = None
    if isinstance(raw_ed, dict):
        ek = raw_ed.get("error_kind")
        em = raw_ed.get("error_message")
        if isinstance(ek, str):
            error_kind = ek
        if isinstance(em, str):
            error_message = em

    # USALI compliance — score is nullable (inconclusive ⇒ NULL).
    # Postgres stores deviations as JSONB (driver returns dict / list);
    # SQLite stores it as TEXT (we json.dumps on write and parse here).
    usali_score_raw = row.get("usali_score")
    try:
        usali_score: float | None = (
            float(usali_score_raw) if usali_score_raw is not None else None
        )
    except (TypeError, ValueError):
        usali_score = None
    usali_deviations: list[dict] | dict | None = None
    raw_dev = row.get("usali_deviations")
    if isinstance(raw_dev, (list, dict)):
        usali_deviations = raw_dev
    elif isinstance(raw_dev, str) and raw_dev:
        try:
            parsed = json.loads(raw_dev)
            if isinstance(parsed, (list, dict)):
                usali_deviations = parsed
        except (json.JSONDecodeError, TypeError):
            usali_deviations = None

    # Wizard signals. ``misclassified`` is BOOLEAN on Postgres and
    # INTEGER (0/1) on SQLite — coerce both into a Python bool so the
    # Pydantic response is consistent across dialects.
    raw_misc = row.get("misclassified")
    if raw_misc is None:
        misclassified = False
    elif isinstance(raw_misc, bool):
        misclassified = raw_misc
    else:
        try:
            misclassified = bool(int(raw_misc))
        except (TypeError, ValueError):
            misclassified = bool(raw_misc)

    fiscal_year_raw = row.get("fiscal_year")
    try:
        fiscal_year: int | None = (
            int(fiscal_year_raw) if fiscal_year_raw is not None else None
        )
    except (TypeError, ValueError):
        fiscal_year = None

    user_provided_doc_type = row.get("user_provided_doc_type")
    if isinstance(user_provided_doc_type, str):
        user_provided_doc_type = user_provided_doc_type.strip() or None

    # Sam QA Bug #2 v2 — Router's proposal at extraction time. Stays
    # NULL when no conflict surfaced.
    ai_proposed_doc_type = row.get("ai_proposed_doc_type")
    if isinstance(ai_proposed_doc_type, str):
        ai_proposed_doc_type = ai_proposed_doc_type.strip() or None
    elif ai_proposed_doc_type is not None:
        # Defensive — non-string non-null shouldn't happen but log
        # silently so we don't crash on a bad cache.
        ai_proposed_doc_type = None

    # Year-mismatch flag (Wave 1). Same BOOLEAN/INTEGER dialect dance as
    # ``misclassified``.
    raw_ym = row.get("year_mismatch")
    if raw_ym is None:
        year_mismatch = False
    elif isinstance(raw_ym, bool):
        year_mismatch = raw_ym
    else:
        try:
            year_mismatch = bool(int(raw_ym))
        except (TypeError, ValueError):
            year_mismatch = bool(raw_ym)
    epy_raw = row.get("extracted_period_year")
    try:
        extracted_period_year: int | None = (
            int(epy_raw) if epy_raw is not None else None
        )
    except (TypeError, ValueError):
        extracted_period_year = None
    sps_raw = row.get("structural_pnl_score")
    try:
        structural_pnl_score: float | None = (
            float(sps_raw) if sps_raw is not None else None
        )
    except (TypeError, ValueError):
        structural_pnl_score = None

    return DocumentRecord(
        id=UUID(str(row["id"])),
        deal_id=UUID(str(row["deal_id"])),
        tenant_id=UUID(str(row["tenant_id"])),
        filename=row["filename"],
        doc_type=row.get("doc_type"),
        status=row["status"],
        uploaded_at=_coerce_dt(row["uploaded_at"]),
        content_hash=row.get("content_hash"),
        storage_key=row.get("storage_key"),
        size_bytes=row.get("size_bytes"),
        page_count=row.get("page_count"),
        parser=row.get("parser"),
        error_kind=error_kind,
        error_message=error_message,
        usali_score=usali_score,
        usali_deviations=usali_deviations,
        report_as_of=row.get("report_as_of"),
        report_as_of_precision=row.get("report_as_of_precision"),
        failed_passes=failed_post_passes(raw_ed),
        user_provided_doc_type=user_provided_doc_type,
        fiscal_year=fiscal_year,
        misclassified=misclassified,
        ai_proposed_doc_type=ai_proposed_doc_type,
        year_mismatch=year_mismatch,
        extracted_period_year=extracted_period_year,
        structural_pnl_score=structural_pnl_score,
        doc_subtype=_normalize_doc_subtype(
            row.get("doc_type"), row.get("doc_subtype")
        ),
    )


def _coerce_dt(value: Any) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value
    if isinstance(value, str):
        # SQLite hands us "YYYY-MM-DD HH:MM:SS" (no TZ).
        try:
            return datetime.fromisoformat(value).replace(tzinfo=UTC)
        except ValueError:
            pass
    return _now()


async def _persist_parse_failure(
    factory: Any,
    *,
    doc_id: str,
    tenant_id: str,
    error_kind: str,
    error_message: str,
) -> None:
    """Merge a typed parse-failure into the documents row.

    Previously the parse failure path just flipped status to
    PARSE_FAILED with no payload; the UI showed a vague "Failed" pill
    and the user had no path to retry. Now we merge error_kind /
    error_message into extraction_data so the web app can surface a
    real reason + a working Retry button.
    """
    async with factory() as s:
        try:
            existing = (
                await s.execute(
                    text(
                        "SELECT extraction_data FROM documents "
                        "WHERE id = :id AND tenant_id = :tenant"
                    ),
                    {"id": doc_id, "tenant": str(tenant_id)},
                )
            ).first()
            existing_data: dict[str, Any] = {}
            if existing is not None:
                raw = existing._mapping.get("extraction_data")
                if isinstance(raw, dict):
                    existing_data = dict(raw)
                elif isinstance(raw, str) and raw:
                    try:
                        parsed = json.loads(raw)
                        if isinstance(parsed, dict):
                            existing_data = dict(parsed)
                    except (json.JSONDecodeError, TypeError):
                        pass
            existing_data["error_kind"] = error_kind
            existing_data["error_message"] = error_message
            stamp_sql, stamp_params = await _status_stamp(s)
            await s.execute(
                # tenant_id predicate keeps tenant_middleware / Sentry quiet
                # — see apps/worker/app/tenant_middleware.py.
                text(
                    f"UPDATE documents SET status = :s{stamp_sql}, "
                    "extraction_data = :d "
                    "WHERE id = :id AND tenant_id = :tenant"
                ),
                {
                    "s": DOC_STATUS_PARSE_FAILED,
                    "d": json.dumps(existing_data),
                    "id": doc_id,
                    "tenant": str(tenant_id),
                    **stamp_params,
                },
            )
            await s.commit()
            logger.warning(
                "stage PARSE_FAILED: doc=%s job=%s error_kind=%s",
                doc_id,
                _job_tag(),
                error_kind,
            )
        except Exception:
            logger.exception(
                "parse_async: failed to record PARSE_FAILED for %s", doc_id
            )


async def _find_duplicate_document(
    session: AsyncSession,
    *,
    deal_id: str,
    content_hash: str,
) -> dict[str, Any] | None:
    """Return the existing documents row matching (deal_id, content_hash),
    or ``None`` if this is a fresh upload. Lets the batch upload loop
    skip a re-upload without re-running parse/extract.
    """
    try:
        row = (
            await session.execute(
                text(
                    await _with_doc_subtype(
                        session,
                        """
                    SELECT id, deal_id, tenant_id, filename, doc_type,
                           status, uploaded_at, content_hash,
                           storage_key, size_bytes, page_count, parser,
                           extraction_data, usali_score, usali_deviations,
                       report_as_of, report_as_of_precision,
                           user_provided_doc_type, fiscal_year,
                           misclassified, ai_proposed_doc_type,
                           year_mismatch, extracted_period_year,
                           structural_pnl_score /*doc_subtype*/
                      FROM documents
                     WHERE deal_id = :deal AND content_hash = :h
                     ORDER BY uploaded_at DESC
                     LIMIT 1
                    """,
                    )
                ),
                {"deal": deal_id, "h": content_hash},
            )
        ).first()
    except Exception:
        return None
    if row is None:
        return None
    return dict(row._mapping)


def _failed_upload_record(
    *,
    deal_id: UUID,
    tenant_id: UUID,
    filename: str,
    error_kind: str,
    error_message: str,
) -> DocumentRecord:
    """Build a synthetic FAILED DocumentRecord for an upload that never
    made it into the documents table (empty body, storage failure,
    DB insert failure). The web app reads ``error_kind`` / ``error_message``
    and can surface a per-file row with a Retry button.
    """
    now = _now()
    return DocumentRecord(
        id=uuid4(),
        deal_id=deal_id,
        tenant_id=tenant_id,
        filename=filename,
        doc_type=_guess_doc_type(filename),
        status=DOC_STATUS_FAILED,
        uploaded_at=now,
        content_hash=None,
        storage_key=None,
        size_bytes=0,
        page_count=None,
        parser=None,
        error_kind=error_kind,
        error_message=error_message,
    )


# ─────────────────────────── upload ───────────────────────────


@router.post(
    "/{deal_id}/documents/upload",
    response_model=list[DocumentRecord],
    status_code=status.HTTP_201_CREATED,
)
async def upload_documents(
    deal_id: UUID,
    background_tasks: BackgroundTasks,
    session: Annotated[AsyncSession, Depends(get_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_id)],
    files: list[UploadFile] = File(...),
    user_doc_types: list[str] | None = Form(None),
    # Accept ``list[str]`` instead of ``list[int]`` so the wizard can
    # send positionally-aligned empty strings for files without a year
    # (e.g. the OM in a mixed batch) without tripping Pydantic's int
    # parser. Each entry is coerced to int inside the loop with a
    # plausibility window (1900-2100).
    fiscal_years: list[str] | None = Form(None),
    # FON-41 / R-036 — optional per-file subcategory, index-aligned with
    # ``files`` exactly like ``fiscal_years``. CAPEX accepts ``pip`` /
    # ``future`` / ``historic``; anything else (or a subtype on another
    # doc_type) collapses to NULL.
    user_doc_subtypes: list[str] | None = Form(None),
) -> list[DocumentRecord]:
    """Persist one-or-more documents against ``deal_id`` and kick off
    parse + extract in the background.

    Accepts ``.pdf`` (OMs / T-12s / CBRE / benchmark reports) and
    ``.xls`` / ``.xlsx`` (STR CoStar Trend exports). Each file is
    hashed and written to the raw store synchronously (cheap), but the
    actual parse + LLM extraction runs as a background task so dense
    OMs don't blow through the proxy's HTTP timeout (Sam QA re-test
    #2). The route returns 201 immediately with each row at status
    ``PARSING``; the background pipeline drives the row through
    ``PARSING → UPLOADED → CLASSIFYING → EXTRACTING → EXTRACTED``. The
    web app just polls /documents.

    Wizard metadata (ROADMAP #1 — guided per-category onboarding)
    --------------------------------------------------------------
    The guided onboarding wizard pre-categorizes each file ("this is a
    2024 detailed P&L"). When provided, ``user_doc_types`` and
    ``fiscal_years`` are positionally aligned with ``files`` —
    ``user_doc_types[i]`` belongs to ``files[i]``. Empty strings or
    out-of-range entries are treated as "not provided" (the legacy
    bulk-upload zone on the Data Room calls this endpoint without
    either array, which must still work).

    ``user_doc_subtypes`` (FON-41 / R-036) rides the same positional
    contract and lands on ``documents.doc_subtype``: a CAPEX file is
    ``pip`` (PIP / renovation budget — feeds the model), ``future``
    (forward plan, reference only) or ``historic`` (reference only). It
    never changes ``doc_type`` — the Router and extractor still see
    ``CAPEX``.

    ``user_provided_doc_type`` is stored verbatim. Once extraction runs,
    if the Router agent's classification disagrees with the analyst's
    tag, ``misclassified`` is flipped to ``True`` so the UI can prompt
    the user to accept or reject the AI classification — we never
    silently overwrite analyst intent.
    """
    if not files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="at least one file is required",
        )

    # Normalize the wizard metadata arrays so we can index them by file
    # position without a per-iteration length guard. An entry shorter
    # than ``files`` is padded with ``None``; over-long entries are
    # truncated (defensive — never expected from the wizard).
    def _pad(seq: list[Any] | None, n: int) -> list[Any]:
        if not seq:
            return [None] * n
        out: list[Any] = list(seq)[:n]
        if len(out) < n:
            out += [None] * (n - len(out))
        return out

    user_doc_types_padded = _pad(user_doc_types, len(files))
    fiscal_years_padded = _pad(fiscal_years, len(files))
    user_doc_subtypes_padded = _pad(user_doc_subtypes, len(files))
    has_doc_subtype = await _documents_has_doc_subtype(session)

    # FON-20 — the caller's tenant must own the deal it uploads to. Without
    # this gate a request that resolved the WRONG tenant (July 2026: an
    # org-less Clerk token fell to DEFAULT_TENANT_ID) wrote documents whose
    # ``tenant_id`` was not their deal's — rows the Data Room could list or
    # not depending on which tenant the next request resolved, and that no
    # per-document route could open. 404 (not 403): a stranger learns
    # nothing about the deal's existence.
    await _assert_deal_belongs_to_tenant(
        session, deal_id=deal_id, tenant_id=tenant_id
    )

    settings = get_settings()
    tenant_id_str = str(tenant_id)
    store = get_raw_store(settings)
    records: list[DocumentRecord] = []
    pending_parse: list[tuple[str, str, str, bytes]] = []

    # Per-file try/except — Rani's QA: uploading a batch that contained
    # a previously-uploaded file would HTTPException mid-loop and leave
    # the surviving files unprocessed. Now each file gets its own
    # outcome (created / duplicate / empty / storage_failed) and the
    # batch never aborts as a whole.
    for idx, upload in enumerate(files):
        filename = upload.filename or "upload.pdf"
        # Pull the wizard-provided category + year for this file. Empty
        # strings (the wizard sends them when the user picked "Not
        # sure") collapse to None so we don't store noise.
        raw_user_type = user_doc_types_padded[idx]
        user_provided_type: str | None = (
            raw_user_type.strip().upper()
            if isinstance(raw_user_type, str) and raw_user_type.strip()
            else None
        )
        raw_year = fiscal_years_padded[idx]
        fiscal_year: int | None
        try:
            # Reject implausible years (e.g. 0, 99) so a sloppy form
            # post doesn't pollute the column. Hotel acquisitions cover
            # roughly 1900-now+1; anything outside that is bad data.
            fiscal_year_candidate = (
                int(raw_year) if raw_year not in (None, "") else None
            )
            fiscal_year = (
                fiscal_year_candidate
                if fiscal_year_candidate is not None
                and 1900 <= fiscal_year_candidate <= 2100
                else None
            )
        except (TypeError, ValueError):
            fiscal_year = None
        try:
            body = await upload.read()
        except Exception as exc:
            logger.exception("upload: read failed for %s", filename)
            records.append(
                _failed_upload_record(
                    deal_id=deal_id,
                    tenant_id=tenant_id,
                    filename=filename,
                    error_kind="read_failed",
                    error_message=str(exc) or "Failed to read uploaded file body.",
                )
            )
            continue
        if not body:
            records.append(
                _failed_upload_record(
                    deal_id=deal_id,
                    tenant_id=tenant_id,
                    filename=filename,
                    error_kind="empty",
                    error_message="Uploaded file is empty — re-export and try again.",
                )
            )
            continue

        # Wave 1 size guard (B1). Reject oversize uploads at the boundary
        # so we don't burn LlamaParse credits + Sonnet tokens on a file
        # that can never realistically be a hotel doc. Cap is
        # env-overridable via ``MAX_UPLOAD_MB`` (default 50, set in
        # ``app/config.py``).
        if len(body) > _MAX_UPLOAD_BYTES:
            mb = len(body) / 1024 / 1024
            cap_mb = _MAX_UPLOAD_BYTES // (1024 * 1024)
            records.append(
                _failed_upload_record(
                    deal_id=deal_id,
                    tenant_id=tenant_id,
                    filename=filename,
                    error_kind="too_large",
                    error_message=(
                        f"File is {mb:.1f} MB — Fondok accepts files up to "
                        f"{cap_mb} MB. Compress the PDF or split the workbook "
                        "and re-upload."
                    ),
                )
            )
            continue

        # R-030 — a known format Fondok does not parse (legacy .ppt /
        # .doc, Keynote, Numbers, OpenDocument, a Google Drive
        # ``.gsheet`` / ``.gslides`` shortcut) gets the specific
        # "convert it to …" instruction instead of the generic
        # allowlist copy below. Checked first: ``.doc`` / ``.ppsx``
        # would otherwise pass the MIME-prefix side of the allowlist
        # and only fail later, at parse time.
        convert_hint = conversion_hint(filename)
        if convert_hint is not None:
            records.append(
                _failed_upload_record(
                    deal_id=deal_id,
                    tenant_id=tenant_id,
                    filename=filename,
                    error_kind="unsupported_type",
                    error_message=convert_hint,
                )
            )
            continue

        # Wave 1 MIME / extension allowlist (B2). Rejects any file
        # whose extension AND content_type are both outside the hotel-
        # doc envelope (PDF / Excel / CSV / Word / PowerPoint). Either-or
        # so a broker-stripped MIME ("application/octet-stream") on a real
        # PDF still passes.
        if not _is_allowed_upload(filename, upload.content_type):
            records.append(
                _failed_upload_record(
                    deal_id=deal_id,
                    tenant_id=tenant_id,
                    filename=filename,
                    error_kind="unsupported_type",
                    error_message=(
                        "Fondok accepts PDF, Excel (.xlsx / .xlsm / .xls), "
                        "CSV, Word (.docx) and PowerPoint (.pptx) files. "
                        "Re-export this file as one of those formats and "
                        "try again (Google Sheets / Slides: File → Download "
                        "→ Microsoft Excel / PowerPoint)."
                    ),
                )
            )
            continue

        # Magic-byte sniff (Sam QA): a renamed .exe → .pdf passes the
        # extension/MIME allowlist above (browser sends content_type
        # ``application/octet-stream`` or worse, ``application/x-msdownload``,
        # but the extension says ``.pdf``). The allowlist trusts that —
        # by design, to tolerate broker-stripped MIME types — so we
        # cross-check the actual leading bytes against the declared
        # type before handing the file to LlamaParse / openpyxl.
        if not _content_matches_extension(filename, body):
            records.append(
                _failed_upload_record(
                    deal_id=deal_id,
                    tenant_id=tenant_id,
                    filename=filename,
                    error_kind="unsupported_type",
                    error_message=(
                        "This file's contents don't match its extension. "
                        "Re-export the original document as a PDF, Excel, "
                        "CSV, Word or PowerPoint file and re-upload."
                    ),
                )
            )
            continue

        content_hash = hashlib.sha256(body).hexdigest()

        # Dedup by (deal_id, content_hash). Same bytes already uploaded
        # for this deal → return the existing row with a "duplicate"
        # marker so the UI can surface it without re-running extraction.
        existing = await _find_duplicate_document(
            session,
            deal_id=str(deal_id),
            content_hash=content_hash,
        )
        if existing is not None:
            existing_record = _row_to_record(existing)
            existing_record_dict = existing_record.model_dump()
            # Don't disturb the existing row's status; just flag it so
            # the UI can show "Already uploaded" without re-processing.
            existing_record = DocumentRecord(**{
                **existing_record_dict,
                "error_kind": existing_record.error_kind or "duplicate",
                "error_message": (
                    existing_record.error_message
                    or f"This file was already uploaded on "
                    f"{existing.get('uploaded_at', 'a prior session')}. "
                    "Skipped to avoid re-processing."
                ),
            })
            records.append(existing_record)
            continue

        # No transaction across the object-store upload: the duplicate
        # check's read transaction would otherwise hold an ACCESS SHARE lock
        # on ``documents`` for the whole put (incident 2026-11-03). The
        # INSERT below runs in its own short transaction.
        await end_transaction_before_external_call(session)
        try:
            storage_key = await store.put(
                tenant_id=tenant_id_str,
                deal_id=str(deal_id),
                content_hash=content_hash,
                filename=filename,
                bytes_=body,
            )
        except Exception as exc:
            logger.exception("upload: store put failed for %s", filename)
            records.append(
                _failed_upload_record(
                    deal_id=deal_id,
                    tenant_id=tenant_id,
                    filename=filename,
                    error_kind="storage_failed",
                    error_message=str(exc) or "Raw storage write failed.",
                )
            )
            continue

        doc_id = uuid4()
        # User-provided doc type wins over the filename heuristic for the
        # initial ``doc_type`` so the downstream pipeline reads the
        # analyst's intent. The filename hint stays available via
        # ``_guess_doc_type`` for the Router fallback path.
        guessed_doc_type = _guess_doc_type(filename, size_bytes=len(body))
        doc_type = user_provided_type or guessed_doc_type
        uploaded_at = _now()
        # FON-41 — the subtype only means something on the doc_type the
        # analyst tagged (CAPEX → future / historic).
        doc_subtype = _normalize_doc_subtype(
            doc_type, user_doc_subtypes_padded[idx]
        )
        if doc_subtype is not None and not has_doc_subtype:
            logger.warning(
                "upload: doc_subtype=%r dropped for %s — column absent on "
                "this schema",
                doc_subtype,
                filename,
            )
            doc_subtype = None
        subtype_col = ", doc_subtype" if has_doc_subtype else ""
        subtype_val = ", :doc_subtype" if has_doc_subtype else ""

        try:
            await session.execute(
                text(
                    f"""
                    INSERT INTO documents (
                        id, deal_id, tenant_id, filename, doc_type, status,
                        uploaded_at, content_hash, storage_key, size_bytes,
                        page_count, parser, extraction_data,
                        user_provided_doc_type, fiscal_year, misclassified,
                        ai_proposed_doc_type,
                        year_mismatch, extracted_period_year{subtype_col}
                    ) VALUES (
                        :id, :deal_id, :tenant_id, :filename, :doc_type, :status,
                        :uploaded_at, :content_hash, :storage_key, :size_bytes,
                        :page_count, :parser, :extraction_data,
                        :user_provided_doc_type, :fiscal_year, :misclassified,
                        :ai_proposed_doc_type,
                        :year_mismatch, :extracted_period_year{subtype_val}
                    )
                    """
                ),
                {
                    "id": str(doc_id),
                    "deal_id": str(deal_id),
                    "tenant_id": tenant_id_str,
                    "filename": filename,
                    "doc_type": doc_type,
                    "status": DOC_STATUS_PARSING,
                    "uploaded_at": uploaded_at,
                    "content_hash": content_hash,
                    "storage_key": storage_key,
                    "size_bytes": len(body),
                    "page_count": None,
                    "parser": None,
                    "extraction_data": None,
                    "user_provided_doc_type": user_provided_type,
                    "fiscal_year": fiscal_year,
                    # Postgres (asyncpg) strictly rejects int for a
                    # BOOLEAN column — every prod upload silently
                    # failed with ``db_insert_failed`` until this was
                    # changed from 0 to False. SQLite's bool→int
                    # coercion is one-way; False round-trips fine on
                    # both dialects.
                    "misclassified": False,
                    # Sam QA Bug #2 v2 — Router has not run at INSERT
                    # time; this column is filled by the extraction
                    # completion block only when a conflict is detected.
                    "ai_proposed_doc_type": None,
                    "year_mismatch": False,
                    "extracted_period_year": None,
                    "doc_subtype": doc_subtype,
                },
            )
            await session.commit()
        except Exception as exc:
            await session.rollback()
            logger.exception("upload: INSERT failed for %s", filename)
            records.append(
                _failed_upload_record(
                    deal_id=deal_id,
                    tenant_id=tenant_id,
                    filename=filename,
                    error_kind="db_insert_failed",
                    error_message=str(exc) or "Database insert failed.",
                )
            )
            continue

        records.append(
            DocumentRecord(
                id=doc_id,
                deal_id=deal_id,
                tenant_id=tenant_id,
                filename=filename,
                doc_type=doc_type,
                status=DOC_STATUS_PARSING,
                uploaded_at=uploaded_at,
                content_hash=content_hash,
                storage_key=storage_key,
                size_bytes=len(body),
                page_count=None,
                parser=None,
                user_provided_doc_type=user_provided_type,
                fiscal_year=fiscal_year,
                misclassified=False,
                doc_subtype=doc_subtype,
            )
        )
        pending_parse.append((str(doc_id), str(deal_id), tenant_id_str, body))

    # Schedule parse + auto-extract for every freshly inserted doc.
    #
    # IMPORTANT: FastAPI's BackgroundTasks runs added tasks
    # SEQUENTIALLY, not concurrently — N add_task() calls means doc 2
    # waits for doc 1 to fully parse+extract before it even starts
    # (Sam QA 2026-05-14: a 2-doc upload took 339s wall time because
    # the OM and the P&L serialized). We schedule ONE batch task that
    # fans out across all docs with asyncio.gather, so a 2-doc upload
    # runs in max(doc1, doc2) wall time instead of the sum.
    batch = [
        {
            "doc_id": doc_id,
            "deal_id": deal_id_str,
            "tenant_id": tenant_id_str_,
            "body": body_bytes,
            "filename": next(
                r.filename for r in records if str(r.id) == doc_id
            ),
        }
        for doc_id, deal_id_str, tenant_id_str_, body_bytes in pending_parse
    ]
    background_tasks.add_task(_run_parse_and_extract_batch, batch=batch)

    logger.info(
        "documents.upload: deal=%s tenant=%s files=%d (parse async)",
        deal_id,
        tenant_id_str,
        len(records),
    )

    # If EVERY document failed (db_insert, read_failed, too_large,
    # unsupported_type, empty, etc.) the previous behaviour was a
    # cheerful 201 with a list of FAILED rows — the UI rendered "2 docs
    # uploaded" while the truth was zero docs survived. Distinguish the
    # whole-batch failure case so the client can surface the actual
    # outcome. Mixed outcomes (some FAILED + some PARSING) still return
    # 201; the UI shows per-row error chips in that case.
    failed_kinds = {
        "db_insert_failed",
        "read_failed",
        "too_large",
        "unsupported_type",
        "empty",
        "storage_failed",
    }
    all_failed = bool(records) and all(
        (rec.error_kind or "") in failed_kinds for rec in records
    )
    if all_failed:
        # Per-row payload still useful for the client error banner.
        from fastapi.responses import JSONResponse

        try:
            from ..alerting import report_alert

            report_alert(
                severity="error",
                title="Batch upload — all documents failed validation",
                deal_id=deal_id,
                stage="upload.batch",
                extra={
                    "doc_count": len(records),
                    "error_kinds": sorted({(rec.error_kind or "") for rec in records}),
                    "filenames": [rec.filename for rec in records][:10],
                },
            )
        except Exception:
            pass

        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=[rec.model_dump(mode="json") for rec in records],
        )

    return records


# Max documents parsed+extracted concurrently within one upload
# batch. Each doc internally fans out its own chunked extraction
# (4-wide), so 2 docs × 4 chunks = up to 8 concurrent Sonnet calls —
# comfortably under Anthropic's rate limit while still cutting a
# multi-doc upload's wall time to ~max(doc) instead of sum(docs).
_PARSE_BATCH_CONCURRENCY = 2


async def _run_parse_and_extract_batch(*, batch: list[dict[str, Any]]) -> None:
    """Parse + extract every doc in an upload batch concurrently.

    FastAPI BackgroundTasks runs scheduled tasks sequentially, so the
    upload endpoint schedules exactly ONE of these per request and we
    fan out internally with asyncio.gather + a concurrency cap. Each
    doc is fully independent — a failure on one never blocks another
    (``_run_parse_and_extract`` already swallows + records its own
    errors).
    """

    sem = asyncio.Semaphore(_PARSE_BATCH_CONCURRENCY)

    async def _one(item: dict[str, Any]) -> None:
        async with sem:
            try:
                await _run_parse_and_extract(
                    doc_id=item["doc_id"],
                    deal_id=item["deal_id"],
                    tenant_id=item["tenant_id"],
                    body=item["body"],
                    filename=item["filename"],
                )
            except Exception:
                logger.exception(
                    "parse_batch: unhandled error for doc=%s",
                    item.get("doc_id"),
                )

    await asyncio.gather(*(_one(item) for item in batch))


async def _run_parse_and_extract(
    *,
    doc_id: str,
    deal_id: str,
    tenant_id: str,
    body: bytes,
    filename: str,
    job_id: str | None = None,
    force: bool = False,
) -> None:
    """Background pipeline: parse → write extraction_data → run extraction.

    ``force`` (#18 re-extraction via ``/reprocess``) is handed to the
    extraction stage: no content-hash cache clone, no sibling reuse.

    Runs entirely off the request loop so a slow LlamaParse on a dense
    OM never trips the proxy's HTTP timeout (Sam QA re-test #2). On
    parse failure we mark the row ``PARSE_FAILED`` and stop — the
    document is still queryable, just unusable for extraction until
    re-uploaded or re-parsed manually.

    FON-91: this is the OUTERMOST frame of the upload/reprocess job. Any
    ``BaseException`` escaping the body — ``asyncio.CancelledError`` on a
    worker shutdown or task cancellation included — marks a row still in
    a processing status FAILED before re-raising, so a document can never
    sit at PARSING / CLASSIFYING / EXTRACTING with no task behind it.
    ``job_id`` is logged with every stage transition.
    """
    job_id = job_id or str(uuid4())
    job_token = _extraction_job_id.set(job_id)
    try:
        await _run_parse_and_extract_inner(
            doc_id=doc_id,
            deal_id=deal_id,
            tenant_id=tenant_id,
            body=body,
            filename=filename,
            force=force,
        )
    except BaseException as exc:  # noqa: BLE001 — mark, then re-raise
        logger.warning(
            "parse_async: job interrupted doc=%s job=%s exc=%s — marking FAILED",
            doc_id,
            job_id,
            type(exc).__name__,
        )
        await _fail_interrupted_document(
            doc_id=doc_id, tenant_id=tenant_id, exc=exc, stage="parse/extract"
        )
        raise
    finally:
        _extraction_job_id.reset(job_token)


async def _run_parse_and_extract_inner(
    *,
    doc_id: str,
    deal_id: str,
    tenant_id: str,
    body: bytes,
    filename: str,
    force: bool = False,
) -> None:
    """Body of :func:`_run_parse_and_extract` (see there)."""
    # FON-93: off the request loop there is no auth dependency to publish
    # the tenant for the RLS GUC hook — do it from the argument.
    current_tenant_id.set(str(tenant_id))
    factory = get_session_factory()
    extraction_data_to_persist: dict[str, Any] | None = None
    page_count_to_persist: int | None = None
    parser_label_to_persist: str | None = None

    logger.info(
        "stage PARSING: doc=%s deal=%s tenant=%s job=%s filename=%s bytes=%d",
        doc_id,
        deal_id,
        tenant_id,
        _job_tag(),
        filename,
        len(body or b""),
    )
    try:
        parsed = await parse_document(body, filename)
        page_count_to_persist = parsed.total_pages
        parser_label_to_persist = parsed.parser
        extraction_data_to_persist = {
            "parser": parsed.parser,
            "total_pages": parsed.total_pages,
            "content_hash": parsed.content_hash,
            "parsed_at": parsed.parsed_at.isoformat(),
            "pages": [
                {
                    "page_num": p.page_num,
                    "text": p.text,
                    "tables": p.tables,
                    "metadata": p.metadata,
                }
                for p in parsed.pages
            ],
        }
    except ParseError as exc:
        logger.warning(
            "parse_async: ParseError for doc=%s (%s) — marking PARSE_FAILED",
            doc_id,
            exc,
        )
        await _persist_parse_failure(
            factory,
            doc_id=doc_id,
            tenant_id=tenant_id,
            error_kind="parse",
            error_message=(
                str(exc)
                or "The parser could not read this file. It may be image-"
                "only / scanned, password-protected, or corrupt. Re-export "
                "the file (or rotate to a text-based PDF) and click Retry."
            ),
        )
        return
    except Exception as exc:
        logger.exception(
            "parse_async: unexpected error for doc=%s — %s", doc_id, exc
        )
        await _persist_parse_failure(
            factory,
            doc_id=doc_id,
            tenant_id=tenant_id,
            error_kind="parse_unexpected",
            error_message=(
                str(exc)
                or "An unexpected error occurred while parsing this file. "
                "Check the worker logs for stack trace details, then click Retry."
            ),
        )
        return

    # Template fingerprint (TASK T2 — sibling-template reuse). Computed
    # from the parsed grid at parse time so the extraction dispatch can
    # find same-template siblings with a plain equality lookup. NULL for
    # non-workbook docs. Best-effort — a fingerprint failure must never
    # block the parse.
    template_fingerprint: str | None = None
    try:
        from ..services.sibling_template import compute_template_fingerprint

        template_fingerprint = compute_template_fingerprint(
            parsed.pages, parser=parsed.parser
        )
    except Exception:  # noqa: BLE001 — fingerprint is additive intelligence
        logger.exception(
            "parse_async: template fingerprint failed for doc=%s (non-fatal)",
            doc_id,
        )

    # Persist parse result and flip status to UPLOADED.
    async with factory() as s:
        try:
            stamp_sql, stamp_params = await _status_stamp(s)
            await s.execute(
                # tenant_id predicate keeps tenant_middleware / Sentry quiet
                # — see apps/worker/app/tenant_middleware.py.
                text(
                    f"""
                    UPDATE documents
                       SET status = :s{stamp_sql},
                           page_count = :pc,
                           parser = :parser,
                           template_fingerprint = :tfp,
                           extraction_data = :data
                     WHERE id = :id
                       AND tenant_id = :tenant
                    """
                ),
                {
                    "s": DOC_STATUS_UPLOADED,
                    "pc": page_count_to_persist,
                    "parser": parser_label_to_persist,
                    "tfp": template_fingerprint,
                    "data": json.dumps(extraction_data_to_persist),
                    "id": doc_id,
                    "tenant": str(tenant_id),
                    **stamp_params,
                },
            )
            await s.commit()
            logger.info(
                "stage UPLOADED: doc=%s job=%s pages=%s parser=%s",
                doc_id,
                _job_tag(),
                page_count_to_persist,
                parser_label_to_persist,
            )
        except Exception as exc:
            logger.exception(
                "parse_async: failed to persist parsed data for doc=%s", doc_id
            )
            # FON-91 — this used to ``return`` with the row still at
            # PARSING and no task behind it. Record the failure (fresh
            # session — this one may be poisoned) so the Data Room gets a
            # Retry button instead of a spinner.
            with contextlib.suppress(Exception):
                await s.rollback()
            await _mark_document_failed(
                doc_id=doc_id,
                tenant_id=tenant_id,
                error_kind="other",
                error_message=(
                    "The parsed document could not be saved. Click Retry "
                    "to re-run; check the worker logs if it repeats."
                ),
                error_raw=repr(exc),
                expected_statuses=DOC_PROCESSING_STATUSES,
            )
            return

    # Index the parsed pages into the context store (chunks + optional
    # embeddings). Best-effort — failures are logged but don't block the
    # rest of the extract pipeline; ``services.embedding_repair`` fills
    # any chunk left without a vector.
    try:
        from ..extraction.context_store import index_parsed_document
        async with factory() as s:
            await index_parsed_document(
                s,
                deal_id=deal_id,
                tenant_id=tenant_id,
                document_id=doc_id,
                parsed=parsed,
            )
    except Exception:
        logger.exception(
            "parse_async: context_store indexing failed for doc=%s "
            "(non-fatal — extraction continues)",
            doc_id,
        )

    # Auto-chain extraction so the user sees a single status timeline
    # without having to call a second endpoint. Failures inside
    # ``_run_extraction_pipeline`` are already caught and recorded as
    # ``FAILED`` on the row. The process-level
    # ``acquire_extractor_slot()`` semaphore lives INSIDE
    # ``_run_extraction_pipeline`` so the cap also applies to the
    # standalone ``POST .../extract`` endpoint that bypasses this
    # function (Wave 4 reliability fix — Bug #2).
    await _run_extraction_pipeline(
        deal_id=deal_id,
        doc_id=doc_id,
        tenant_id=tenant_id,
        force=force,
    )


# ─────────────────────────── list ───────────────────────────


class SearchHit(BaseModel):
    """One result from the deal's context-store search.

    Returned by GET /deals/{deal_id}/search. Each hit points at a
    specific chunk of a specific document so the UI can deep-link to
    the source page for citation.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    document_id: str
    chunk_index: int
    chunk_text: str
    source_page: int | None = None
    score: float


class SearchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deal_id: UUID
    query: str
    hits: list[SearchHit] = Field(default_factory=list)
    # True when embeddings ran for this query (hybrid ranking).
    # False when only FTS contributed — search still works but recall
    # is lower for semantic-similarity queries.
    embeddings_used: bool = False


@router.get("/{deal_id}/search", response_model=SearchResponse)
async def search_deal_chunks(
    deal_id: UUID,
    q: str,
    session: Annotated[AsyncSession, Depends(get_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_id)],
    k: int = 10,
) -> SearchResponse:
    """Search across every chunked document on a deal.

    FON-93 (2026-10-15): this route carried no auth dependency at all —
    any caller holding a deal UUID could full-text search that deal's
    document text with no session. It now resolves the caller's tenant
    like every other deal-scoped route, 404s on a deal the tenant does
    not own, and scopes the chunk query by ``tenant_id``.

    Phase 3 of the dynamic-extensibility refactor. Backs the data-room
    search box + any future agent tool that needs to ground answers in
    arbitrary document text.

    Ranking:
        * Always: Postgres FTS via ``plainto_tsquery('english', q)``.
        * When OPENAI_API_KEY is set + chunks carry current-model
          vectors for this deal: hybrid score = 0.6 × cosine + 0.4 × FTS rank.
    """
    from ..extraction import embeddings
    from ..extraction.context_store import search_chunks

    await _assert_deal_belongs_to_tenant(
        session, deal_id=deal_id, tenant_id=tenant_id
    )
    if not q or not q.strip():
        return SearchResponse(deal_id=deal_id, query=q or "", hits=[])

    k = max(1, min(k, 50))
    hits = await search_chunks(
        session,
        deal_id=str(deal_id),
        tenant_id=str(tenant_id),
        query=q.strip(),
        k=k,
    )
    return SearchResponse(
        deal_id=deal_id,
        query=q.strip(),
        hits=[SearchHit(**h) for h in hits],
        embeddings_used=embeddings.is_enabled(),
    )


class BackfillEmbeddingsResponse(BaseModel):
    """Response shape for the embeddings backfill endpoint."""

    model_config = ConfigDict(extra="forbid")

    deal_id: UUID | None = None
    chunks_total: int = 0
    chunks_missing: int = 0
    chunks_embedded: int = 0
    chunks_failed: int = 0
    skipped_reason: str | None = None


@router.post(
    "/{deal_id}/backfill_embeddings",
    response_model=BackfillEmbeddingsResponse,
)
async def backfill_embeddings(
    deal_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_id)],
    batch_size: int = 64,
) -> BackfillEmbeddingsResponse:
    """Embed this deal's chunks that have no vector from the current model.

    Use case: chunks written before ``OPENAI_API_KEY`` was set, chunks
    whose embed batch failed (they are persisted with embedding=NULL so
    search still works via full text), and chunks embedded by an older
    model (tagged otherwise in ``embedding_model``). The background
    ``services.embedding_repair`` loop does the same thing for every
    tenant; this route runs it now for one deal.

    Idempotent — chunks that already carry a current-model vector are
    skipped.
    """
    from ..extraction import embeddings
    from ..extraction.context_store import _table_exists
    from ..services.embedding_repair import count_chunks, embed_pending_chunks

    # Verify deal exists + tenant authorization FIRST. Until 2026-10-17 the
    # two "skipped" early returns below ran before this check, so on a
    # worker without the chunk table or without an embeddings key another
    # tenant's deal id was answered 200 (an empty envelope) instead of 404
    # — found by scripts/isolation_check.py.
    row = (
        await session.execute(
            text(
                "SELECT id FROM deals "
                "WHERE id = :id AND tenant_id = :tenant"
            ),
            {"id": str(deal_id), "tenant": str(tenant_id)},
        )
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"deal {deal_id} not found",
        )

    if not await _table_exists(session):
        logger.info(
            "backfill_embeddings: skipped for deal=%s — document_chunks table not "
            "present (SQLite or pgvector unavailable)",
            deal_id,
        )
        return BackfillEmbeddingsResponse(
            deal_id=deal_id,
            skipped_reason=SEMANTIC_SEARCH_DISABLED_REASON,
        )

    if not embeddings.is_enabled():
        logger.info(
            "backfill_embeddings: skipped for deal=%s — OPENAI_API_KEY not set",
            deal_id,
        )
        return BackfillEmbeddingsResponse(
            deal_id=deal_id,
            skipped_reason=SEMANTIC_SEARCH_DISABLED_REASON,
        )

    total, missing = await count_chunks(
        session, tenant_id=str(tenant_id), deal_id=str(deal_id)
    )
    result = await embed_pending_chunks(
        session,
        tenant_id=str(tenant_id),
        deal_id=str(deal_id),
        max_chunks=missing,
        batch_size=batch_size,
    )
    logger.info(
        "backfill_embeddings: deal=%s total=%d missing=%d embedded=%d failed=%d",
        deal_id, total, missing, result.embedded, result.failed,
    )
    return BackfillEmbeddingsResponse(
        deal_id=deal_id,
        chunks_total=total,
        chunks_missing=missing,
        chunks_embedded=result.embedded,
        chunks_failed=result.failed,
    )


@router.get("/{deal_id}/documents", response_model=list[DocumentRecord])
async def list_documents(
    deal_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_id)],
) -> list[DocumentRecord]:
    """List documents on a deal in upload-recent order.

    Tenant-scoped: cross-tenant access returns 404 via the deal-belongs
    gate, plus the SQL filters on ``tenant_id`` for belt-and-suspenders.
    """
    await _assert_deal_belongs_to_tenant(
        session, deal_id=deal_id, tenant_id=tenant_id
    )
    rows = await session.execute(
        text(
            await _with_doc_subtype(
                session,
                """
            SELECT id, deal_id, tenant_id, filename, doc_type, status,
                   uploaded_at, content_hash, storage_key, size_bytes,
                   page_count, parser, extraction_data,
                   usali_score, usali_deviations,
                       report_as_of, report_as_of_precision,
                   user_provided_doc_type, fiscal_year, misclassified,
                   ai_proposed_doc_type,
                   year_mismatch, extracted_period_year,
                   structural_pnl_score /*doc_subtype*/
              FROM documents
             WHERE deal_id = :deal_id
               AND tenant_id = :tenant
             ORDER BY uploaded_at DESC
            """,
            )
        ),
        {"deal_id": str(deal_id), "tenant": str(tenant_id)},
    )
    records = [_row_to_record(dict(r._mapping)) for r in rows.fetchall()]
    # FON-22 — the badge and each statement's role come from the loader's own
    # per-period choice; the shared key on the documents columns is only the
    # fallback when the statement rows cannot be read.
    from ..services import engine_runner
    from ..services.read_cache import cached_deal_read

    try:
        # The list is polled every 2 s while documents process; the roles only
        # change with the deal's extraction rows / documents, which the
        # deal-state fingerprint covers.
        roles = await cached_deal_read(
            session,
            name="statement_roles",
            deal_id=deal_id,
            tenant_id=tenant_id,
            compute=lambda: engine_runner.statement_roles(
                session, deal_id=str(deal_id), tenant_id=str(tenant_id)
            ),
        )
    except Exception:  # noqa: BLE001 — the list must still render
        logger.warning("list_documents: statement roles unavailable for deal=%s", deal_id, exc_info=True)
        roles = None
    if roles is None:
        _mark_primary_financial(records)
    else:
        _mark_statement_roles(records, roles)
    return records


# ─────────────────────────── market data aggregator ───────────────────────────


def _coerce_float(v: Any) -> float | None:
    """Best-effort numeric coerce for extraction values.

    The Extractor agent normally emits numeric scalars, but we tolerate
    string forms ("1.05", "75.4%", "$312") so a slightly off-spec
    upstream agent doesn't blank out the Market tab.
    """
    if v is None:
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    if isinstance(v, str):
        s = v.strip().replace(",", "").replace("$", "")
        pct = s.endswith("%")
        if pct:
            s = s[:-1]
        try:
            f = float(s)
        except ValueError:
            return None
        return f / 100.0 if pct else f
    return None


def _coerce_int(v: Any) -> int | None:
    f = _coerce_float(v)
    if f is None:
        return None
    try:
        return int(round(f))
    except (TypeError, ValueError):
        return None


def _aggregate_market_data(
    rows: list[dict[str, Any]], deal_id: UUID
) -> MarketDataResponse:
    """Walk extraction_results × documents rows and bucket fields by
    doc_type into the external-report blocks.

    Each input row is ``{"fields": <list>, "doc_type": <str>,
    "document_id": <uuid>}`` plus, when the caller selected it, the
    document's ``filename`` (carried into each block's ``doc_name`` /
    ``page`` provenance) and the extraction's ``agent_version`` / the
    document's ``ai_proposed_doc_type``. Most-recent extraction for each
    doc_type wins because the caller orders by ``created_at DESC`` and we
    only set a slot the first time we see it.

    FON-86 — an STR / STR_TREND / MARKET_STUDY tag is routed by the LANE the
    extraction ran in (``services.market_fields.extraction_lane``: the
    ``dt:`` stamp in ``agent_version``, the router's proposal, the field
    namespaces), not by the analyst's tag alone. The tester deals' CoStar
    market reports carry the ``STR_TREND`` tag while their extraction ran
    in the MARKET_STUDY lane (``market_study.*`` / ``pnl_benchmark.market.*``
    fields); before this they were bucketed as an STR trend and fed Index
    Analysis as the subject's own history. They land in ``market_history``
    (and ``sources["MARKET_STUDY"]``) now, with every field's doc / page
    provenance intact. CBRE_HORIZONS and PNL_BENCHMARK keep their tags —
    the lane helper only arbitrates the STR ↔ market-study family.

    FON-94 / FON-95 — ``CBRE_HORIZONS`` years carry their calendar year,
    ``STR_TREND`` carries the subject's annual history, and the new
    ``market_history`` list collects market-level actuals from STR_TREND /
    PNL_BENCHMARK / MARKET_STUDY rows for the Index Analysis "Market" row.
    """
    str_trend_fields: dict[str, Any] = {}
    cbre_fields: dict[str, Any] = {}
    pnl_fields: dict[str, Any] = {}
    market_study_fields: dict[str, Any] = {}
    # Per-field provenance (page + document) keyed like the flat dicts.
    meta: dict[str, _FieldMeta] = {}
    # FON-60 / FON-61 (E-009) — every STR-lane extraction on the deal, as
    # records for the Market tab's ONE comp-set derivation
    # (``market_comp_set.build_str_inputs`` → ``derive_comp_set_from_inputs``):
    # the roster Index Analysis reads is the same union, in the same report-
    # period order, as the "N hotels · N keys" headline of Market Overview.
    str_records: list[dict[str, Any]] = []
    sources: dict[str, list[UUID]] = {}
    doc_names: dict[str, str] = {}
    # Sam #6 — the reporting period of the extraction that supplied the
    # subject TTM (the newest one carrying it — the same one ``setdefault``
    # lets win the subject figures below).
    ttm_period: tuple[str | None, str | None, str | None] | None = None

    for row in rows:
        doc_type = (row.get("doc_type") or "").upper()
        doc_id_raw = row.get("document_id")
        try:
            doc_id_uuid = (
                doc_id_raw if isinstance(doc_id_raw, UUID)
                else UUID(str(doc_id_raw))
            )
        except (TypeError, ValueError):
            doc_id_uuid = None

        raw_fields = row.get("fields")
        if isinstance(raw_fields, str):
            try:
                raw_fields = json.loads(raw_fields)
            except json.JSONDecodeError:
                continue
        if not isinstance(raw_fields, list):
            continue

        # Bucket the legacy bare 'STR' label alongside STR_TREND so a
        # row classified before the router canonicalization fix still
        # contributes its comp-set + per-property keys to the STR
        # block (Sam QA 2026-06-30 — same file emitted STR on one
        # deal and STR_TREND on another). FON-86 — within that family
        # the extraction LANE decides: a market report filed under the
        # STR tag is a market study here, never an STR trend.
        if doc_type in _LANE_ARBITRATED_TAGS:
            doc_type = _market_doc_type_for_lane(doc_type, row, raw_fields)
        if doc_type not in {"STR_TREND", "CBRE_HORIZONS", "PNL_BENCHMARK", "MARKET_STUDY"}:
            continue
        if doc_id_uuid is not None:
            sources.setdefault(doc_type, [])
            if doc_id_uuid not in sources[doc_type]:
                sources[doc_type].append(doc_id_uuid)
        filename = row.get("filename")
        doc_name = (
            filename.strip() if isinstance(filename, str) and filename.strip() else None
        )
        if doc_name and doc_type not in doc_names:
            doc_names[doc_type] = doc_name

        if doc_type == "STR_TREND":
            # The roster is read by the comp-set union below, never by a
            # by-index merge of two reports (``compset.1.keys`` of a 2024
            # report must not overwrite a 2025 report's row). An in-process
            # caller may pass records without an extraction id; each record
            # is still one extraction, so give it a per-record id.
            rec = dict(row)
            rec["doc_type"] = "STR_TREND"
            rec["fields"] = raw_fields
            if rec.get("extraction_id") is None:
                rec["extraction_id"] = f"record-{len(str_records) + 1}"
            str_records.append(rec)
        for f in raw_fields:
            if not isinstance(f, dict):
                continue
            name = (f.get("field_name") or "").strip()
            if not name:
                continue
            value = f.get("value")
            page = _coerce_int(f.get("source_page") or f.get("page_number") or f.get("page"))
            if doc_type == "STR_TREND":
                _bucket_str_trend(name, value, str_trend_fields)
            elif doc_type == "CBRE_HORIZONS":
                _bucket_cbre(name, value, cbre_fields)
            elif doc_type == "PNL_BENCHMARK":
                _bucket_pnl(name, value, pnl_fields)
            else:
                market_study_fields.setdefault(name.lower(), value)
            key = f"{doc_type}:{name.lower()}"
            if key not in meta:
                meta[key] = _FieldMeta(page=page, doc_name=doc_name, doc_type=doc_type)
        if doc_type == "STR_TREND" and ttm_period is None and _carries_subject_ttm(raw_fields):
            ttm_period = _str_ttm_period(row, raw_fields, doc_name)

    # ONE derivation for the comp set (FON-60 / E-009): the union of every
    # STR-lane roster, closed hotels excluded — the exact function behind the
    # Market Overview ``comp_set`` block, so the two can never disagree.
    str_inputs = build_str_inputs(parse_extraction_records(str_records)) if str_records else None
    comp_set = derive_comp_set_from_inputs(str_inputs) if str_inputs is not None else None
    str_trend = _build_str_trend_block(
        str_trend_fields,
        _union_compset_entries(str_inputs, comp_set) if str_inputs is not None and comp_set is not None else [],
        meta=meta,
        doc_name=doc_names.get("STR_TREND"),
        active_keys=comp_set.active_keys if comp_set is not None else None,
        active_count=comp_set.active_count if comp_set is not None else None,
    )
    if str_trend is not None and ttm_period is not None:
        str_trend.ttm_period_end, str_trend.ttm_period_end_basis, str_trend.ttm_doc_name = ttm_period
    cbre = _build_cbre_block(cbre_fields, meta=meta, doc_name=doc_names.get("CBRE_HORIZONS"))
    pnl = _build_pnl_block(
        pnl_fields, source_filename=doc_names.get("PNL_BENCHMARK")
    )
    market_history = _build_market_history(
        str_trend_fields, pnl_fields, market_study_fields, meta=meta
    )

    return MarketDataResponse(
        deal_id=deal_id,
        str_trend=str_trend,
        cbre_horizons=cbre,
        pnl_benchmark=pnl,
        market_history=market_history,
        sources=sources,
    )


_SUBJECT_TTM_FIELDS = frozenset(
    {"ttm_performance.subject.occupancy_pct", "ttm_performance.subject.adr_usd"}
)


def _carries_subject_ttm(raw_fields: list[Any]) -> bool:
    return any(
        isinstance(f, dict)
        and isinstance(f.get("field_name"), str)
        and f["field_name"].strip().lower() in _SUBJECT_TTM_FIELDS
        and f.get("value") is not None
        for f in raw_fields
    )


def _str_ttm_period(
    row: Mapping[str, Any], raw_fields: list[Any], doc_name: str | None
) -> tuple[str | None, str | None, str | None]:
    """``(period_end, basis, doc_name)`` of ONE STR extraction — the STR
    reader's own period rule, so Index Analysis and Market Overview name the
    same TTM window. Never raises: an unparseable row reports no period."""
    try:
        rows = parse_extraction_records(
            [
                {
                    "fields": raw_fields,
                    "document_id": row.get("document_id"),
                    "extraction_id": row.get("extraction_id"),
                    "filename": doc_name,
                    "doc_type": "STR_TREND",
                    "created_at": row.get("created_at"),
                    "report_as_of": row.get("report_as_of"),
                    "report_as_of_precision": row.get("report_as_of_precision"),
                }
            ]
        )
        end, basis, _source = resolve_report_period_end(rows)
    except Exception:  # pragma: no cover — provenance must never break the envelope
        return None, None, doc_name
    return end, (basis if end else None), doc_name


@dataclass(frozen=True)
class _FieldMeta:
    """Where one bucketed field was read from (newest extraction wins)."""

    page: int | None
    doc_name: str | None
    doc_type: str


# FON-86 — the document tags whose reader is decided by the extraction lane
# rather than the tag (the same family ``api.market._MARKET_DOC_TYPES`` routes
# for the Market overview blocks).
_LANE_ARBITRATED_TAGS: frozenset[str] = frozenset({"STR", "STR_TREND", "MARKET_STUDY"})


def _market_doc_type_for_lane(
    tag: str, row: Mapping[str, Any], raw_fields: list[Any]
) -> str:
    """The market-data bucket for an STR / STR_TREND / MARKET_STUDY-tagged row.

    ``"MARKET_STUDY"`` when ``extraction_lane`` says the extraction ran in the
    market-study lane (``agent_version`` ``dt:MARKET_STUDY``, the router's
    ``ai_proposed_doc_type``, or ``market_study.*`` / ``pnl_benchmark.market.*``
    field names); ``"STR_TREND"`` otherwise. Rows that carry no
    ``agent_version`` (legacy callers, mock rows) fall back to the tag — the
    legacy bare ``STR`` label still folds into ``STR_TREND``.
    """
    lane = extraction_lane(
        doc_type=tag,
        agent_version=row.get("agent_version"),
        ai_proposed_doc_type=row.get("ai_proposed_doc_type"),
        field_names=(
            f.get("field_name")
            for f in raw_fields
            if isinstance(f, dict) and isinstance(f.get("field_name"), str)
        ),
    )
    return "MARKET_STUDY" if lane == "MARKET_STUDY" else "STR_TREND"


def _meta_of(meta: Mapping[str, _FieldMeta] | None, doc_type: str, lname: str) -> _FieldMeta | None:
    if not meta:
        return None
    return meta.get(f"{doc_type}:{lname}")


def _bucket_str_trend(name: str, value: Any, flat: dict[str, Any]) -> None:
    """Sort STR_TREND field paths into the flat block. The indexed compset
    rows (``ttm_performance.compset.<n>.<attr>``) are NOT bucketed here —
    the roster is the comp-set union (``_union_compset_entries``)."""
    lname = name.lower()
    if lname.startswith("ttm_performance.compset."):
        return
    # Subject + indices + rollups land in the flat dict so the most
    # recent extraction's value wins (don't overwrite if already set
    # because rows arrive newest-first).
    flat.setdefault(lname, value)


def _bucket_cbre(name: str, value: Any, flat: dict[str, Any]) -> None:
    flat.setdefault(name.lower(), value)


def _bucket_pnl(name: str, value: Any, flat: dict[str, Any]) -> None:
    flat.setdefault(name.lower(), value)


_STR_SUBJECT_ANNUAL_RE = re.compile(
    r"^ttm_performance\.subject\.annual\.(?P<year>(?:19|20)\d{2})\.(?P<attr>occupancy_pct|adr_usd|revpar_usd)$"
)


def _build_subject_annual(
    flat: Mapping[str, Any], meta: Mapping[str, _FieldMeta] | None
) -> list[StrSubjectAnnual]:
    """FON-95 — ``ttm_performance.subject.annual.<YYYY>.*`` → one row per
    calendar year, oldest first. A year with no positive metric is dropped."""
    by_year: dict[int, dict[str, Any]] = {}
    pages: dict[int, int | None] = {}
    for lname, value in flat.items():
        m = _STR_SUBJECT_ANNUAL_RE.match(lname)
        if not m:
            continue
        year = int(m.group("year"))
        v = _coerce_float(value)
        if v is None or v <= 0:
            continue
        by_year.setdefault(year, {})[m.group("attr")] = v
        if year not in pages:
            fm = _meta_of(meta, "STR_TREND", lname)
            pages[year] = fm.page if fm else None
    return [
        StrSubjectAnnual(
            calendar_year=y,
            occupancy_pct=by_year[y].get("occupancy_pct"),
            adr_usd=by_year[y].get("adr_usd"),
            revpar_usd=by_year[y].get("revpar_usd"),
            page=pages.get(y),
        )
        for y in sorted(by_year)
    ]


def _union_compset_entries(inputs: StrMarketInputs, derived: CompSetDerivation) -> list[CompSetEntry]:
    """The comp-set union as envelope rows — one per unioned hotel, in the
    union's order, with its status and its keys exactly as the Market
    Overview block carries them. Per-hotel performance (where an extraction
    lists any — STR anonymises it) is read from the roster rows of the most
    recent report that carries it, matched by STR id, then by name."""
    perf_by_id: dict[str, dict[str, Any]] = {}
    perf_by_name: dict[str, dict[str, Any]] = {}
    for snap in inputs.rosters:  # most recent report period first
        for _idx, entry in sorted(snap.rows.items()):
            perf = {k: entry.get(k) for k in ("occupancy_pct", "adr_usd", "revpar_usd")}
            if all(v is None for v in perf.values()):
                continue
            sid = entry.get("str_id")
            if sid is not None and str(sid).strip():
                perf_by_id.setdefault(str(sid).strip(), perf)
            raw_name = entry.get("name")
            if raw_name is not None and str(raw_name).strip():
                perf_by_name.setdefault(normalized_hotel_name(str(raw_name)), perf)

    def _perf_of(h: Any) -> dict[str, Any]:
        if h.str_id and h.str_id in perf_by_id:
            return perf_by_id[h.str_id]
        for n in (h.name, h.name_as_reported, *h.merged_names):
            hit = perf_by_name.get(normalized_hotel_name(n)) if n else None
            if hit is not None:
                return hit
        return {}

    out: list[CompSetEntry] = []
    for h in derived.hotels:
        perf = _perf_of(h)
        out.append(
            CompSetEntry(
                name=h.name or None,
                keys=h.keys,
                occupancy_pct=_coerce_float(perf.get("occupancy_pct")),
                adr_usd=_coerce_float(perf.get("adr_usd")),
                revpar_usd=_coerce_float(perf.get("revpar_usd")),
                status=h.status,
            )
        )
    return out


def _build_str_trend_block(
    flat: dict[str, Any],
    compset_entries: list[CompSetEntry],
    *,
    meta: Mapping[str, _FieldMeta] | None = None,
    doc_name: str | None = None,
    active_keys: int | None = None,
    active_count: int | None = None,
) -> StrTrendBlock | None:
    """``compset_entries`` is the comp-set union (closed hotels listed, never
    counted); ``active_keys`` / ``active_count`` are the union's headline —
    the active roster's keys and count, or the report's own rollup only when
    no roster was extracted (``derive_comp_set_union``). Index Analysis's
    "Keys" row and Market Overview's "N hotels · N keys" read the same
    numbers (FON-60)."""
    if not flat and not compset_entries:
        return None
    derived_total_keys = active_keys if active_keys is not None and active_keys > 0 else None
    derived_size = active_count if active_count is not None and active_count > 0 else None

    report_year = _coerce_int(flat.get("str_trend.report_year"))
    if report_year is not None and not (1990 <= report_year <= 2100):
        report_year = None

    block = StrTrendBlock(
        subject_occupancy_pct=_coerce_float(flat.get("ttm_performance.subject.occupancy_pct")),
        subject_adr_usd=_coerce_float(flat.get("ttm_performance.subject.adr_usd")),
        subject_revpar_usd=_coerce_float(flat.get("ttm_performance.subject.revpar_usd")),
        rgi_revpar_index=_coerce_float(flat.get("ttm_performance.indices.rgi_revpar_index")),
        ari_adr_index=_coerce_float(flat.get("ttm_performance.indices.ari_adr_index")),
        mpi_occupancy_index=_coerce_float(flat.get("ttm_performance.indices.mpi_occupancy_index")),
        comp_set_size=derived_size,
        total_keys=derived_total_keys,
        compset=compset_entries,
        report_year=report_year,
        doc_name=doc_name,
        subject_annual=_build_subject_annual(flat, meta),
    )
    return block


_CBRE_SEGMENT_ALL_RE = re.compile(
    r"^cbre_horizons\.segment_all\.(?P<year>(?:19|20)\d{2})\.(?P<attr>[a-z_]+)$"
)
_CBRE_METRIC_ATTRS = ("occupancy_pct", "adr_usd", "revpar_usd", "revpar_change_pct")


def _cbre_as_of_year(pub_date: Any) -> int | None:
    """The report's publication year — the first forecast year's calendar
    year under the extractor's contract (rows at/after it are forecast)."""
    if not isinstance(pub_date, str):
        return None
    m = re.search(r"(?:19|20)\d{2}", pub_date)
    return int(m.group(0)) if m else None


def _cbre_forecast_calendar_years(flat: Mapping[str, Any]) -> list[int]:
    """FON-94 — the calendar years of the All-Hotels FORECAST rows, ascending.

    Read from ``cbre_horizons.segment_all.<YYYY>.period == "forecast"``;
    when the report tagged no periods, every segment_all year at or after
    the publication year. ``[]`` when the report carries no segment rows.
    """
    years: set[int] = set()
    periods: dict[int, str] = {}
    for lname, value in flat.items():
        m = _CBRE_SEGMENT_ALL_RE.match(lname)
        if not m:
            continue
        year = int(m.group("year"))
        attr = m.group("attr")
        if attr == "period":
            if isinstance(value, str):
                periods[year] = value.strip().lower()
            continue
        if attr in _CBRE_METRIC_ATTRS and _coerce_float(value) is not None:
            years.add(year)
    if not years:
        return []
    if periods:
        tagged = sorted(y for y in years if periods.get(y) == "forecast")
        if tagged:
            return tagged
    as_of = _cbre_as_of_year(flat.get("cbre_horizons.publication_date"))
    if as_of is None:
        return []
    return sorted(y for y in years if y >= as_of)


def _build_cbre_block(
    flat: dict[str, Any],
    *,
    meta: Mapping[str, _FieldMeta] | None = None,
    doc_name: str | None = None,
) -> CbreHorizonsBlock | None:
    if not flat:
        return None
    forecast_years = _cbre_forecast_calendar_years(flat)
    as_of = _cbre_as_of_year(flat.get("cbre_horizons.publication_date"))
    years: list[CbreYearProjection] = []
    for n in (1, 2, 3, 4, 5):
        prefix = f"cbre_horizons.year_{n}."
        occ = _coerce_float(flat.get(prefix + "occupancy_pct"))
        adr = _coerce_float(flat.get(prefix + "adr_usd"))
        revpar = _coerce_float(flat.get(prefix + "revpar_usd"))
        growth = _coerce_float(flat.get(prefix + "revpar_growth_pct"))
        if not any(v is not None for v in (occ, adr, revpar, growth)):
            continue
        # FON-94 — calendar placement, best source first: the extractor's
        # own ``year_<n>.calendar_year`` row; the nth calendar-keyed
        # forecast row of the same report; the publication year + (n-1).
        cal = _coerce_int(flat.get(prefix + "calendar_year"))
        if cal is None and len(forecast_years) >= n:
            cal = forecast_years[n - 1]
        if cal is None and as_of is not None:
            cal = as_of + (n - 1)
        if cal is not None and not (1990 <= cal <= 2100):
            cal = None
        page: int | None = None
        for attr in ("occupancy_pct", "adr_usd", "revpar_usd", "revpar_growth_pct"):
            fm = _meta_of(meta, "CBRE_HORIZONS", prefix + attr)
            if fm and fm.page is not None:
                page = fm.page
                break
        years.append(
            CbreYearProjection(
                year_index=n,
                calendar_year=cal,
                occupancy_pct=occ,
                adr_usd=adr,
                revpar_usd=revpar,
                revpar_growth_pct=growth,
                page=page,
            )
        )
    if not years and forecast_years:
        # An LLM-path extraction that emitted only the calendar-keyed
        # ``segment_all.<YYYY>`` rows: build the forecast series from them,
        # Year 1 = the first forecast calendar year (same contract).
        for n, cal in enumerate(forecast_years[:5], start=1):
            prefix = f"cbre_horizons.segment_all.{cal}."
            occ = _coerce_float(flat.get(prefix + "occupancy_pct"))
            adr = _coerce_float(flat.get(prefix + "adr_usd"))
            revpar = _coerce_float(flat.get(prefix + "revpar_usd"))
            growth = _coerce_float(flat.get(prefix + "revpar_change_pct"))
            if not any(v is not None for v in (occ, adr, revpar, growth)):
                continue
            page = None
            for attr in ("occupancy_pct", "adr_usd", "revpar_usd", "revpar_change_pct"):
                fm = _meta_of(meta, "CBRE_HORIZONS", prefix + attr)
                if fm and fm.page is not None:
                    page = fm.page
                    break
            years.append(
                CbreYearProjection(
                    year_index=n,
                    calendar_year=cal,
                    occupancy_pct=occ,
                    adr_usd=adr,
                    revpar_usd=revpar,
                    revpar_growth_pct=growth,
                    page=page,
                )
            )
    submarket = flat.get("cbre_horizons.submarket")
    chain_scale = flat.get("cbre_horizons.chain_scale")
    pub_date = flat.get("cbre_horizons.publication_date")
    return CbreHorizonsBlock(
        submarket=str(submarket) if submarket is not None else None,
        chain_scale=str(chain_scale) if chain_scale is not None else None,
        publication_date=str(pub_date) if pub_date is not None else None,
        years=years,
        doc_name=doc_name,
    )


# FON-95 — market-level actuals. The same spellings ``services.index_methodology``
# reads for the market benchmark, plus the market study's calendar-year trend.
_MH_METRIC = (
    r"(?P<metric>occupancy|occ|adr|revpar)(?:_(?:pct|usd))?"
    r"(?:_(?P<period>ttm|(?:19|20)\d{2})(?:_annual)?)?"
)
_MH_MARKET_RE = re.compile(
    r"^(?:pnl_benchmark\.market|ttm_performance\.market|market_study\.market)\." + _MH_METRIC + r"$"
)
_MH_SEGMENT_RE = re.compile(r"^ttm_performance\.segment\.(?P<segment>[a-z0-9_]+)\." + _MH_METRIC + r"$")
_MH_STUDY_TREND_RE = re.compile(
    r"^market_study\.trend\.(?P<year>(?:19|20)\d{2})\.(?P<attr>occupancy_pct|adr_usd|revpar_usd|period)$"
)


def _build_market_history(
    str_flat: Mapping[str, Any],
    pnl_flat: Mapping[str, Any],
    study_flat: Mapping[str, Any],
    *,
    meta: Mapping[str, _FieldMeta] | None = None,
) -> list[MarketHistoryPoint]:
    """Collect every market-level / segment actual into calendar-year points.

    A point is keyed by (doc_type, segment, period, year); metrics from the
    same key merge. Forecast-tagged market-study years are excluded — the
    Market row's forecast half is CBRE Horizons, never a study's projection.
    Sorted oldest year first, TTM / undated last.
    """
    points: dict[tuple[str, str | None, str, int | None], dict[str, Any]] = {}

    def put(
        doc_type: str, lname: str, segment: str | None, period: str, year: int | None,
        metric: str, value: Any,
    ) -> None:
        v = _coerce_float(value)
        if v is None or v <= 0:
            return
        key = (doc_type, segment, period, year)
        slot = points.setdefault(key, {"fields": []})
        attr = {"occupancy": "occupancy_pct", "occ": "occupancy_pct", "adr": "adr_usd", "revpar": "revpar_usd"}[metric]
        if attr in slot:
            return  # newest extraction already filled it
        slot[attr] = v
        slot["fields"].append(lname)
        fm = _meta_of(meta, doc_type, lname)
        if fm is not None:
            slot.setdefault("doc_name", fm.doc_name)
            slot.setdefault("page", fm.page)

    def walk(doc_type: str, flat: Mapping[str, Any]) -> None:
        for lname, value in flat.items():
            m = _MH_MARKET_RE.match(lname)
            seg: str | None = None
            if not m:
                m = _MH_SEGMENT_RE.match(lname)
                if m:
                    seg = m.group("segment")
            if not m:
                continue
            p = m.group("period")
            if p == "ttm":
                put(doc_type, lname, seg, "ttm", None, m.group("metric"), value)
            elif p:
                put(doc_type, lname, seg, "annual", int(p), m.group("metric"), value)
            else:
                put(doc_type, lname, seg, "undated", None, m.group("metric"), value)

    walk("STR_TREND", str_flat)
    walk("PNL_BENCHMARK", pnl_flat)
    walk("MARKET_STUDY", study_flat)

    # Market study trend table — calendar-year actuals only.
    trend_period: dict[int, str] = {}
    trend_vals: dict[int, list[tuple[str, str, Any]]] = {}
    for lname, value in study_flat.items():
        m = _MH_STUDY_TREND_RE.match(lname)
        if not m:
            continue
        year = int(m.group("year"))
        attr = m.group("attr")
        if attr == "period":
            if isinstance(value, str):
                trend_period[year] = value.strip().lower()
            continue
        trend_vals.setdefault(year, []).append((lname, attr, value))
    for year, items in trend_vals.items():
        if trend_period.get(year, "actual").startswith("forecast"):
            continue
        for lname, attr, value in items:
            metric = {"occupancy_pct": "occupancy", "adr_usd": "adr", "revpar_usd": "revpar"}[attr]
            put("MARKET_STUDY", lname, None, "annual", year, metric, value)

    def order(key: tuple[str, str | None, str, int | None]) -> tuple[int, int, str, str]:
        doc_type, segment, period, year = key
        return (0 if period == "annual" else 1, year or 0, segment or "", doc_type)

    out: list[MarketHistoryPoint] = []
    for key in sorted(points, key=order):
        doc_type, segment, period, year = key
        slot = points[key]
        out.append(
            MarketHistoryPoint(
                calendar_year=year,
                period=period,  # type: ignore[arg-type]
                segment=segment,
                occupancy_pct=slot.get("occupancy_pct"),
                adr_usd=slot.get("adr_usd"),
                revpar_usd=slot.get("revpar_usd"),
                doc_type=doc_type,
                doc_name=slot.get("doc_name"),
                page=slot.get("page"),
                fields=list(slot["fields"]),
            )
        )
    return out


def _build_pnl_block(
    flat: dict[str, Any], *, source_filename: str | None = None
) -> PnlBenchmarkBlock | None:
    if not flat:
        return None
    return PnlBenchmarkBlock(
        source_filename=source_filename,
        peer_set_size=_coerce_int(flat.get("pnl_benchmark.peer_set_size")),
        rooms_dept_pct=_coerce_float(flat.get("pnl_benchmark.rooms_dept_pct")),
        fb_dept_margin=_coerce_float(flat.get("pnl_benchmark.fb_dept_margin")),
        gop_margin=_coerce_float(flat.get("pnl_benchmark.gop_margin")),
        a_and_g_pct=_coerce_float(flat.get("pnl_benchmark.a_and_g_pct")),
        sales_marketing_pct=_coerce_float(flat.get("pnl_benchmark.sales_marketing_pct")),
        utilities_pct=_coerce_float(flat.get("pnl_benchmark.utilities_pct")),
        property_taxes_pct=_coerce_float(flat.get("pnl_benchmark.property_taxes_pct")),
        insurance_pct=_coerce_float(flat.get("pnl_benchmark.insurance_pct")),
        rooms_revenue_par=_coerce_float(flat.get("pnl_benchmark.rooms_revenue_par")),
        total_revenue_par=_coerce_float(flat.get("pnl_benchmark.total_revenue_par")),
        noi_par=_coerce_float(flat.get("pnl_benchmark.noi_par")),
        rooms_revenue_por=_coerce_float(flat.get("pnl_benchmark.rooms_revenue_por")),
        fb_revenue_por=_coerce_float(flat.get("pnl_benchmark.fb_revenue_por")),
        peer_set_avg_keys=_coerce_int(flat.get("pnl_benchmark.peer_set_avg_keys")),
        categories=[
            PnlBenchmarkCategory(**c) for c in map_benchmark_to_categories(flat)
        ],
    )


@router.get("/{deal_id}/market-data", response_model=MarketDataResponse)
async def get_market_data(
    deal_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_id)],
) -> MarketDataResponse:
    """Aggregate the deal's external-report extractions into one envelope.

    Reads ``extraction_results`` joined to ``documents`` filtered to
    ``doc_type IN ('STR_TREND', 'CBRE_HORIZONS', 'PNL_BENCHMARK',
    'MARKET_STUDY')`` and folds the field rows into the typed blocks (the
    market study feeds only ``market_history``) plus a sources map for
    citation deep-links. Within the STR ↔ market-study family the lane the
    extraction ran in decides the block (FON-86), so a market report tagged
    STR never reads as the subject's STR trend. Every block is optional — when the
    deal has no extracted document of a given type the block is
    ``null`` so the Market tab can render "awaiting <doc>" cards
    without a 404 path.

    Tenant-scoped: cross-tenant access returns 404 before any join
    runs, plus the join itself filters on ``tenant_id``.
    """
    await _assert_deal_belongs_to_tenant(
        session, deal_id=deal_id, tenant_id=tenant_id
    )
    return await load_market_data(session, deal_id=deal_id, tenant_id=tenant_id)


async def load_market_data(
    session: AsyncSession, *, deal_id: UUID, tenant_id: UUID
) -> MarketDataResponse:
    """The ``GET /deals/{id}/market-data`` envelope, for in-process callers.

    FON-97 — the Future P&L export reads the ``pnl_benchmark`` block through
    this so the workbook's "Benchmark %" column and the web's Benchmark
    column come from one aggregation. The caller owns the tenant check
    (``_assert_deal_belongs_to_tenant``); the join still filters on tenant.
    """
    rows = await session.execute(
        text(
            """
            SELECT er.id AS extraction_id,
                   er.fields,
                   er.document_id,
                   er.agent_version,
                   er.created_at,
                   d.doc_type,
                   d.ai_proposed_doc_type,
                   d.filename,
                   d.report_as_of,
                   d.report_as_of_precision
              FROM extraction_results er
              JOIN documents d ON d.id = er.document_id
             WHERE er.deal_id = :deal
               AND er.tenant_id = :tenant
               AND d.tenant_id = :tenant
               AND UPPER(COALESCE(d.doc_type, '')) IN (
                   'STR', 'STR_TREND', 'CBRE_HORIZONS', 'PNL_BENCHMARK',
                   'MARKET_STUDY'
               )
             ORDER BY er.created_at DESC, er.id DESC
            """
        ),
        {"deal": str(deal_id), "tenant": str(tenant_id)},
    )
    materialized = [dict(r._mapping) for r in rows.fetchall()]
    return _aggregate_market_data(materialized, deal_id)


# ─────────────────────────── comp-set drift ───────────────────────────


@router.get("/{deal_id}/comp_set_drift", response_model=CompSetDriftReportOut)
async def get_comp_set_drift(
    deal_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_id)],
) -> CompSetDriftReportOut:
    """STR comp-set drift across years — Wave 1 roadmap item #8.

    Walks every STR_TREND extraction for the deal, sorts by
    ``str_trend.report_year`` (the schema field added alongside this
    feature), and emits one diff per consecutive year pair. The
    response surfaces ``added`` / ``removed`` / ``unchanged`` plus
    ``uncertain_matches`` — fuzzy-name pairs above the 80% threshold
    that an analyst should sanity-check before the side-note ships in
    the memo.

    Eshan's framing on the June 25 2026 call: "In 2024 you had Hilton
    South Beach in your comp set; in 2025 it was replaced with W South
    Beach. Fondok could make those notes on the side." This endpoint
    backs that side-note.

    Tenant-scoped; the underlying SQL filters on both the extraction
    row's ``tenant_id`` and the document's ``tenant_id`` so a
    cross-tenant deal_id guess produces an empty report (drifts=[])
    rather than data leakage. The deal-belongs gate runs first so the
    response is a clean 404 rather than an empty 200 envelope.
    """
    await _assert_deal_belongs_to_tenant(
        session, deal_id=deal_id, tenant_id=tenant_id
    )
    report = await compute_comp_set_drift(
        session,
        deal_id=str(deal_id),
        tenant_id=str(tenant_id),
    )
    return drift_report_to_pydantic(report)


# ─────────────────────────── document-coverage audit ───────────────────────────


class CoverageGapOut(BaseModel):
    """One gap entry — serialized shape of ``CoverageGap`` for the API.

    Mirrors the dataclass in ``services.coverage_audit`` but lives here
    so the OpenAPI schema renders without dragging the service layer
    into the router import path.
    """

    model_config = ConfigDict(extra="forbid")

    gap_type: str
    year: int
    message: str
    severity: str
    months_missing: list[int] | None = None
    dismissible: bool = False


class CoverageDocOut(BaseModel):
    """One contributing document inside a year's coverage entry."""

    model_config = ConfigDict(extra="forbid")

    doc_id: str | None = None
    doc_type: str | None = None
    period_type: str | None = None
    period_ending: str | None = None


class DocumentCoverageResponse(BaseModel):
    """Full coverage rollup returned by GET /deals/{deal_id}/document_coverage."""

    model_config = ConfigDict(extra="forbid")

    deal_id: UUID
    year_coverage: dict[int, list[CoverageDocOut]] = Field(default_factory=dict)
    gaps: list[CoverageGapOut] = Field(default_factory=list)
    lookback_years: int


@router.get(
    "/{deal_id}/document_coverage",
    response_model=DocumentCoverageResponse,
)
async def get_document_coverage(
    deal_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_id)],
    lookback_years: int = 5,
) -> DocumentCoverageResponse:
    """Sequential + detail-level gap detection on the deal's P&L uploads.

    Roadmap item #7 — Sam's June 25 framing: "If I have financials from
    2019 to 2025 but I'm missing detailed for 2024 to 2025, only summary
    — that's a gap I'd want Fondok to flag." This endpoint backs the gap
    chips strip on the Onboarding / Data Room view.

    Query params
    ------------
    lookback_years
        How far back (from the current year) to demand contiguous
        coverage. Wave 1 default is 5 — analysts can pass a custom value
        per deal when the property has a longer / shorter history.

    Tenant scoping
    --------------
    Every query is tenant-scoped via ``X-Tenant-Id`` (see commit
    ``2a8ed64`` for the P0 fix that hardened the previously-leaky
    endpoints). A tenant can only see its own documents — cross-tenant
    rows are filtered out at the SQL layer. The deal-belongs gate
    short-circuits any cross-tenant request to 404.
    """
    await _assert_deal_belongs_to_tenant(
        session, deal_id=deal_id, tenant_id=tenant_id
    )
    from ..services.coverage_audit import audit_document_coverage

    coverage = await audit_document_coverage(
        session,
        deal_id=str(deal_id),
        tenant_id=str(tenant_id),
        lookback_years=lookback_years,
    )

    return DocumentCoverageResponse(
        deal_id=deal_id,
        year_coverage={
            year: [CoverageDocOut(**entry) for entry in entries]
            for year, entries in sorted(coverage.year_coverage.items())
        },
        gaps=[
            CoverageGapOut(
                gap_type=g.gap_type,
                year=g.year,
                message=g.message,
                severity=g.severity,
                months_missing=g.months_missing,
                dismissible=g.dismissible,
            )
            for g in coverage.gaps
        ],
        lookback_years=coverage.lookback_years,
    )


# ─────────────────────────── historical baseline (Wave 2 P2.6) ───────────────────────────


class HistoricalYearOut(BaseModel):
    """One historical fiscal year's P&L roll-up — wire shape.

    Mirrors the ``HistoricalYear`` dataclass in
    ``engines.historical_baseline`` but lives here so the OpenAPI
    schema renders without dragging the engine import into the router
    docs. Numeric fields are ``float | None`` (None = extractor didn't
    ship that line; UI renders an em-dash).
    """

    model_config = ConfigDict(extra="forbid")

    fiscal_year: int
    #: What period the source statement covers — ``FY`` / ``T12`` / ``YTD``
    #: / ``QUARTERLY`` / ``MONTHLY`` (FON-44 §4). ``is_partial`` marks
    #: anything short of twelve months; the YoY walk refuses to divide
    #: across an incomparable pair.
    period_basis: str = "FY"
    is_partial: bool = False
    occupancy: float | None = None
    adr: float | None = None
    revpar: float | None = None
    rooms_revenue: float | None = None
    fnb_revenue: float | None = None
    #: Other Operated Departments + Miscellaneous Income (Wave 5), with the
    #: two lines as stated.
    other_revenue: float | None = None
    other_operated_revenue: float | None = None
    misc_income: float | None = None
    total_revenue: float | None = None
    rooms_dept_expense: float | None = None
    fnb_dept_expense: float | None = None
    other_dept_expense: float | None = None
    undistributed: float | None = None
    gop: float | None = None
    #: mgmt fee + FF&E reserve + property tax + insurance + rent + other
    #: non-operating expense (Wave 5).
    fixed_expenses: float | None = None
    ffe_reserve: float | None = None
    rent: float | None = None
    other_nonop_expense: float | None = None
    #: Non-operating income signed by the statement's own convention; None
    #: when ``nonop_income_basis`` is ``unresolved``.
    nonop_income: float | None = None
    nonop_income_basis: str | None = None
    noi: float | None = None
    source_document_ids: list[str] = Field(default_factory=list)


class YoYDeltaOut(BaseModel):
    """One above-noise YoY swing on a single line + year — wire shape.

    ``yoy_pct=None`` rows are first-year-of-series entries (no prior
    year to compare against), zero-prior-year divisions, or comparisons
    the engine refused as incomparable. The walk is sorted by
    ``abs(yoy_pct) DESC`` with None entries last.
    """

    model_config = ConfigDict(extra="forbid")

    line: str
    year: int
    value: float
    yoy_abs: float | None = None
    yoy_pct: float | None = None
    #: Why there is no percentage, as a ``fondok_schemas.reasons.ReasonCode``
    #: value (``period_mismatch`` / ``no_source``) — FON-44 §4. ``None``
    #: whenever a percentage was produced, and for the first year of the
    #: series, which refuses nothing.
    reason: str | None = None


class HistoricalBaselineResponse(BaseModel):
    """Full envelope returned by GET /deals/{deal_id}/historical-baseline.

    Sam's June 2026 ask (Wave 2 P2.6): "Institutional IC analysts will
    not approve a deal without seeing the multi-year trend." The
    ``years`` list backs the side-by-side table; ``walk`` carries the
    top YoY swings as broker-question candidates; ``coverage_pct`` +
    ``gaps`` drive the "Coverage 3/5 yrs — Missing 2020-2021" chip.
    """

    model_config = ConfigDict(extra="forbid")

    deal_id: UUID
    years: list[HistoricalYearOut] = Field(default_factory=list)
    gaps: list[int] = Field(default_factory=list)
    look_back_years: int = 5
    coverage_pct: float = 0.0
    walk: list[YoYDeltaOut] = Field(default_factory=list)


@router.get(
    "/{deal_id}/historical-baseline",
    response_model=HistoricalBaselineResponse,
)
async def get_historical_baseline(
    deal_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_id)],
    lookback_years: int = 5,
) -> HistoricalBaselineResponse:
    """3-5 year historical baseline of the subject property — Wave 2 P2.6.

    Aggregates the property's OWN historical P&L extractions (every
    T12/PNL/PNL_MONTHLY/PNL_YTD doc with a ``documents.fiscal_year``
    set) into a year-by-year roll-up. Reuses the USALI scorer's alias
    map + ``_derive_usali_rollups`` so synthesized totals
    (``total_revenue`` / ``gop`` / ``noi``) land alongside directly-
    extracted line items.

    ``walk`` is the YoY-delta projection sorted by ``abs(yoy_pct)
    DESC`` with a 0.5% noise floor — feeds the UI's "biggest swings"
    chips that each click-to-create a Broker Question (Wave 1 #4).

    Tenant-scoped: the underlying SQL filters on both the extraction
    row's ``tenant_id`` and the deal-belongs gate runs first. A
    cross-tenant deal_id returns 404 rather than leaking data.
    """
    await _assert_deal_belongs_to_tenant(
        session, deal_id=deal_id, tenant_id=tenant_id
    )
    # Clamp the lookback window to a sane range. Anything < 2 yrs is
    # not a "walk" (you need at least 2 years for a YoY); > 10 is more
    # history than any institutional UW model bothers with.
    lookback = max(2, min(10, lookback_years))
    baseline = await build_historical_baseline(
        session,
        deal_id=str(deal_id),
        tenant_id=str(tenant_id),
        lookback_years=lookback,
    )
    walk = walk_yoy(baseline)
    return HistoricalBaselineResponse(
        deal_id=deal_id,
        years=[HistoricalYearOut(**_year_dict(y)) for y in baseline.years],
        gaps=list(baseline.gaps),
        look_back_years=baseline.look_back_years,
        coverage_pct=baseline.coverage_pct,
        walk=[YoYDeltaOut(**_delta_dict(d)) for d in walk],
    )


# ──────────────────── STR forward forecast (Wave 3 W3.3) ────────────────────


class _STRMonthOut(BaseModel):
    """Wire-format row for one historical-or-forecast STR month.

    Mirrors ``fondok_schemas.str_forecast.STRMonth`` 1:1; defined here
    so the OpenAPI spec is self-contained (the engine schema lives in
    the cross-package ``fondok_schemas`` module). Field semantics:

    * ``period`` — YYYY-MM
    * ``occupancy`` — 0..1 (NOT a percent)
    * ``adr`` — USD
    * ``revpar`` — USD (== occupancy × adr at write-time)
    * ``comp_set_revpar`` — USD comp-set RevPAR for the same period
    * ``revpar_index`` — subject revpar / comp_set_revpar
    * ``is_historical`` — True for ingested rows, False for forecast
    """

    model_config = ConfigDict(extra="forbid")

    period: str
    occupancy: float
    adr: float
    revpar: float
    comp_set_revpar: float
    revpar_index: float
    is_historical: bool


class _STRForecastScenarioOut(BaseModel):
    """Wire-format scenario settings (defaults OR analyst overrides)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    revpar_cagr_pct: float
    revpar_index_target: float
    occupancy_floor: float
    adr_floor: float
    notes: list[str] = Field(default_factory=list)


class _STRForecastResultOut(BaseModel):
    """GET /deals/{id}/str-forecast response envelope."""

    model_config = ConfigDict(extra="forbid")

    deal_id: UUID
    historical_months: list[_STRMonthOut] = Field(default_factory=list)
    forecast_months: dict[str, list[_STRMonthOut]] = Field(default_factory=dict)
    scenario_settings: list[_STRForecastScenarioOut] = Field(default_factory=list)
    coverage_quality: str = "low"


class _STRForecastScenarioOverride(BaseModel):
    """Partial scenario override accepted on POST.

    Every field but ``name`` is optional. Omitted fields fall back to
    the default for that scenario, so callers can flex just one
    knob (e.g. lift the base scenario's RevPAR CAGR) without re-
    declaring the full scenario.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    revpar_cagr_pct: float | None = None
    revpar_index_target: float | None = None
    occupancy_floor: float | None = None
    adr_floor: float | None = None
    notes: list[str] | None = None


class _STRForecastScenariosRequest(BaseModel):
    """POST /deals/{id}/str-forecast/scenarios body."""

    model_config = ConfigDict(extra="forbid")

    scenarios: list[_STRForecastScenarioOverride] = Field(default_factory=list)


def _str_month_out(m: Any) -> _STRMonthOut:
    return _STRMonthOut(
        period=m.period,
        occupancy=m.occupancy,
        adr=m.adr,
        revpar=m.revpar,
        comp_set_revpar=m.comp_set_revpar,
        revpar_index=m.revpar_index,
        is_historical=m.is_historical,
    )


def _str_scenario_out(s: Any) -> _STRForecastScenarioOut:
    return _STRForecastScenarioOut(
        name=s.name,
        revpar_cagr_pct=s.revpar_cagr_pct,
        revpar_index_target=s.revpar_index_target,
        occupancy_floor=s.occupancy_floor,
        adr_floor=s.adr_floor,
        notes=list(s.notes or []),
    )


def _str_forecast_to_out(deal_id: UUID, forecast: Any) -> _STRForecastResultOut:
    return _STRForecastResultOut(
        deal_id=deal_id,
        historical_months=[_str_month_out(m) for m in forecast.historical_months],
        forecast_months={
            k: [_str_month_out(m) for m in v]
            for k, v in forecast.forecast_months.items()
        },
        scenario_settings=[_str_scenario_out(s) for s in forecast.scenario_settings],
        coverage_quality=forecast.coverage_quality,
    )


def _merge_scenario_overrides(
    overrides: list[_STRForecastScenarioOverride] | None,
) -> list[Any] | None:
    """Project the partial overrides onto full STRForecastScenario.

    Returns None when no overrides are supplied. Unknown scenario
    names are ignored (defensive — caller can only override
    downside / base / upside).
    """
    if not overrides:
        return None
    from fondok_schemas.str_forecast import STRForecastScenario

    from ..engines.str_forecast import default_scenarios

    defaults_by_name = {s.name: s for s in default_scenarios()}
    merged: list[STRForecastScenario] = []
    for ov in overrides:
        if ov.name not in defaults_by_name:
            continue
        base = defaults_by_name[ov.name]
        merged.append(
            STRForecastScenario(
                name=ov.name,  # type: ignore[arg-type]
                revpar_cagr_pct=(
                    ov.revpar_cagr_pct
                    if ov.revpar_cagr_pct is not None
                    else base.revpar_cagr_pct
                ),
                revpar_index_target=(
                    ov.revpar_index_target
                    if ov.revpar_index_target is not None
                    else base.revpar_index_target
                ),
                occupancy_floor=(
                    ov.occupancy_floor
                    if ov.occupancy_floor is not None
                    else base.occupancy_floor
                ),
                adr_floor=(
                    ov.adr_floor if ov.adr_floor is not None else base.adr_floor
                ),
                notes=ov.notes if ov.notes is not None else base.notes,
            )
        )
    return merged or None


@router.get(
    "/{deal_id}/str-forecast",
    response_model=_STRForecastResultOut,
)
async def get_str_forecast(
    deal_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_id)],
) -> _STRForecastResultOut:
    """Return the 24-month forward STR forecast (3 scenarios) for the deal.

    Wave 3 W3.3 — Sam's June 2026 ask. Pulls every STR_TREND extraction
    for ``(deal_id, tenant_id)``, materializes the trailing 24 months of
    subject + comp-set monthly RevPAR / Occ / ADR, runs the forecast
    engine with default downside / base / upside scenarios, and returns
    historical + forward rows for all three branches.

    Tenant-scoped: the cross-tenant deal_id returns 404 (the deal-belongs
    gate fires first) and the STR_TREND query is filtered on both the
    extraction row's tenant_id AND the document's tenant_id.

    When the deal has < 12 historical months on file, the response sets
    ``coverage_quality = "low"`` and ``forecast_months`` is keyed but
    empty per scenario. The UI is expected to render an "Awaiting more
    history" banner in that case.
    """
    await _assert_deal_belongs_to_tenant(
        session, deal_id=deal_id, tenant_id=tenant_id
    )

    from ..engines.str_forecast import build_str_forecast
    from ..services.str_forecast_loader import load_str_history_for_deal

    history = await load_str_history_for_deal(
        session, deal_id=str(deal_id), tenant_id=str(tenant_id)
    )
    forecast = build_str_forecast(
        deal_id=str(deal_id),
        historical_months=history,
    )
    return _str_forecast_to_out(deal_id, forecast)


@router.post(
    "/{deal_id}/str-forecast/scenarios",
    response_model=_STRForecastResultOut,
)
async def update_str_forecast_scenarios(
    deal_id: UUID,
    body: _STRForecastScenariosRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_id)],
) -> _STRForecastResultOut:
    """Recompute the STR forecast with caller-supplied scenario overrides.

    The body's ``scenarios`` list may contain a partial override for any
    of ``downside`` / ``base`` / ``upside``. Missing fields on an
    overridden scenario inherit from the engine's default for that
    scenario, so callers can flex one knob (e.g. push the upside
    scenario's CAGR to 7%) without re-declaring every field.

    Same tenant gate as GET. Same coverage-quality semantics — the
    response shape is identical.
    """
    await _assert_deal_belongs_to_tenant(
        session, deal_id=deal_id, tenant_id=tenant_id
    )

    from ..engines.str_forecast import build_str_forecast
    from ..services.str_forecast_loader import load_str_history_for_deal

    history = await load_str_history_for_deal(
        session, deal_id=str(deal_id), tenant_id=str(tenant_id)
    )
    overrides = _merge_scenario_overrides(body.scenarios)
    forecast = build_str_forecast(
        deal_id=str(deal_id),
        historical_months=history,
        scenario_overrides=overrides,
    )
    return _str_forecast_to_out(deal_id, forecast)


def _year_dict(year: HistoricalYear) -> dict[str, Any]:
    """Convert a ``HistoricalYear`` dataclass into the wire-shape dict.

    Plain ``asdict`` would be enough but inline keeps the conversion
    local to the API module without expanding the import surface.
    """
    from dataclasses import asdict

    return asdict(year)


def _delta_dict(delta: YoYDelta) -> dict[str, Any]:
    """Convert a ``YoYDelta`` dataclass into the wire-shape dict."""
    from dataclasses import asdict

    return asdict(delta)


# ─────────────────────────── download ───────────────────────────


@router.delete(
    "/{deal_id}/documents/{doc_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_document(
    deal_id: UUID,
    doc_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    auth: Annotated[AuthContext, Depends(require_role("admin"))],
) -> Response:
    """Hard-delete a single document and its derived artifacts.

    Cascade:
      * ``extraction_results`` rows for this doc (extracted fields,
        confidence report, model-call manifest).
      * Object-store blob (best-effort; storage errors are logged but
        do not block DB deletion — we'd rather have an orphaned blob
        than a stuck row).
      * ``documents`` row itself.

    Tenant-isolated: cross-tenant guesses return 404. Audit-logged so
    a future review can answer "who deleted X?". Irreversible.

    Wave RBAC 2026-07 — gated on ``role="admin"``. Real Clerk
    ``org:member`` sessions get 403; the header/default trusted-caller
    paths still pass so ops runbooks and tests keep working.
    """
    tenant_id = auth.tenant_id
    await _assert_deal_belongs_to_tenant(
        session, deal_id=deal_id, tenant_id=tenant_id
    )
    doc_row = (
        await session.execute(
            text(
                "SELECT id, filename, storage_key FROM documents "
                "WHERE id = :id AND deal_id = :deal AND tenant_id = :tenant"
            ),
            {
                "id": str(doc_id),
                "deal": str(deal_id),
                "tenant": str(tenant_id),
            },
        )
    ).first()
    if doc_row is None:
        raise HTTPException(
            status_code=404, detail=f"document {doc_id} not found"
        )
    storage_key = doc_row._mapping.get("storage_key")
    filename = doc_row._mapping.get("filename")

    # Order: extraction_results first (FK to documents), then the doc.
    await session.execute(
        text(
            "DELETE FROM extraction_results "
            "WHERE document_id = :id AND deal_id = :deal AND tenant_id = :tenant"
        ),
        {"id": str(doc_id), "deal": str(deal_id), "tenant": str(tenant_id)},
    )
    await session.execute(
        text(
            "DELETE FROM documents "
            "WHERE id = :id AND deal_id = :deal AND tenant_id = :tenant"
        ),
        {
            "id": str(doc_id),
            "deal": str(deal_id),
            "tenant": str(tenant_id),
        },
    )

    # A duplicated deal (POST /deals/{id}/duplicate) shares the original's
    # raw objects: its document rows carry the SAME storage_key. Never remove
    # an object another document row still points at.
    key_still_referenced = False
    if storage_key:
        still = (
            await session.execute(
                text(
                    "SELECT 1 FROM documents "
                    "WHERE storage_key = :key AND tenant_id = :tenant LIMIT 1"
                ),
                {"key": storage_key, "tenant": str(tenant_id)},
            )
        ).first()
        key_still_referenced = still is not None

    # Audit BEFORE commit so a crash still leaves the audit row.
    try:
        from ..audit import log_audit

        await log_audit(
            session,
            tenant_id=str(tenant_id),
            deal_id=str(deal_id),
            actor_id=auth.user_id,
            action="document.deleted",
            resource_type="document",
            resource_id=str(doc_id),
            metadata={
                "filename": filename,
                "storage_key": storage_key,
                "auth_source": auth.source,
            },
        )
    except Exception:
        logger.exception("delete_document: audit log failed for doc=%s", doc_id)

    await session.commit()
    # Wave 5 — the deleted document's extraction leaves the deal's AI
    # Confidence rollup (NULL when it was the last one).
    await refresh_deal_ai_confidence_best_effort(
        session, deal_id=deal_id, tenant_id=tenant_id
    )

    # Best-effort object-store cleanup. We don't roll back DB on
    # storage failure — orphaned blobs are an ops nuisance, not a
    # correctness bug. Skipped while another document row (a duplicated
    # deal's copy, or the original) still references the object.
    if storage_key and not key_still_referenced:
        try:
            from ..storage import get_store

            store = get_store()
            await asyncio.to_thread(store.delete, storage_key)
        except Exception:
            logger.exception(
                "delete_document: storage delete failed for key=%s (doc=%s); "
                "doc row already deleted, blob orphaned",
                storage_key,
                doc_id,
            )

    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{deal_id}/documents/{doc_id}/download")
async def download_document(
    deal_id: UUID,
    doc_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_id)],
) -> Response:
    """Stream the raw uploaded file bytes back to the caller.

    Used by the citation side-pane's "See PDF" deep-link so reviewers
    can open the source document at the cited page (browsers honor
    ``#page=N`` anchors on application/pdf URLs). Inline disposition
    keeps the file in the viewer rather than forcing a download.
    """
    row = (
        await session.execute(
            text(
                """
                SELECT filename, storage_key
                  FROM documents
                 WHERE id = :id
                   AND deal_id = :deal
                   AND tenant_id = :tenant
                """
            ),
            {"id": str(doc_id), "deal": str(deal_id), "tenant": str(tenant_id)},
        )
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=await _document_not_found_detail(
                session, deal_id=deal_id, doc_id=doc_id, tenant_id=tenant_id
            ),
        )
    storage_key = row._mapping["storage_key"]
    filename = row._mapping["filename"] or "document.pdf"
    if not storage_key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"document {doc_id} has no stored bytes",
        )

    # No transaction across the object-store fetch (incident 2026-11-03).
    await end_transaction_before_external_call(session)
    settings = get_settings()
    store = get_raw_store(settings)
    try:
        body = await store.get(storage_key)
    except FileNotFoundError as exc:
        # LocalRawStore raises StorageError, not FileNotFoundError, but
        # leaving this branch in case a future backend uses it directly.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"stored bytes missing for document {doc_id}",
        ) from exc
    except StorageError as exc:
        # Local backend raises this on missing-key. Treat as 404 so the
        # citation pane shows a clean "not found" instead of crashing.
        if "missing" in str(exc).lower():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"stored bytes missing for document {doc_id}",
            ) from exc
        logger.exception("download: store.get failed for %s", storage_key)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The document file could not be retrieved.",
        ) from exc
    except Exception as exc:
        logger.exception("download: store.get failed for %s", storage_key)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The document file could not be retrieved.",
        ) from exc

    media_type = "application/pdf" if filename.lower().endswith(".pdf") else "application/octet-stream"
    return Response(
        content=body,
        media_type=media_type,
        headers={
            # Inline so the browser's PDF viewer renders it (and honors
            # the ``#page=N`` anchor) instead of forcing a save dialog.
            "Content-Disposition": f'inline; filename="{filename}"',
            "Cache-Control": "private, max-age=300",
        },
    )


# ───────────────── signed download links (FON-41 / R-040) ─────────────────
#
# "Open document in new tab" is a top-level browser navigation, and a
# navigation never carries the Clerk ``Authorization`` header. The moment the
# worker started refusing header-only tenant requests (2026-10-06) every new
# tab 401'd and the tester saw a raw "document not found on deal". The
# authenticated ``/download`` route above is untouched; the web app now asks
# ``/download-url`` for a short-lived link and sends the *tab* there instead:
#
#   * S3 raw store   → presigned GET (``kind="s3_presigned"``, absolute URL).
#                      AWS checks the signature; the worker never sees the
#                      tab's request. This is what production runs.
#   * local store    → ``/download/signed?token=…&exp=…``
#                      (``kind="signed_path"``, root-relative — the worker sits
#                      behind a proxy and does not reliably know its public
#                      scheme/host, so the client resolves it against the
#                      worker base it already talks to). ``token`` is an
#                      HMAC-SHA256 over ``deal_id|doc_id|exp`` keyed by
#                      ``DOCUMENT_URL_SIGNING_SECRET``. The signature binds the
#                      document, so the route needs no tenant header — but it
#                      still scopes by ``deal_id`` + ``doc_id`` and joins
#                      ``deals`` on ``tenant_id`` for the tenant listener.
#
# Links live ``_DOWNLOAD_URL_TTL_S`` seconds. Tokens and presigned URLs are
# bearer credentials: never log or echo them.

_DOWNLOAD_URL_TTL_S = 300


def _download_ttl_s() -> int:
    """Link lifetime: ``_DOWNLOAD_URL_TTL_S``, but never past a Fondok staff
    support grant's expiry — a link minted under support must not outlive it."""
    from ..auth.context import current_support_expires_at

    expires = current_support_expires_at.get()
    if expires is None:
        return _DOWNLOAD_URL_TTL_S
    left = int((expires - datetime.now(UTC)).total_seconds())
    return max(1, min(_DOWNLOAD_URL_TTL_S, left))
_DOWNLOAD_URL_KINDS = Literal["s3_presigned", "signed_path"]

# Per-process fallback key for non-production workers without an explicit
# ``DOCUMENT_URL_SIGNING_SECRET`` (see config.py). Generated once, lazily.
_DEV_SIGNING_KEY: bytes | None = None


class DocumentDownloadUrl(BaseModel):
    """A short-lived, unauthenticated-navigable link to a document's bytes.

    ``url`` is absolute for ``s3_presigned`` and root-relative (``/deals/…``)
    for ``signed_path``. ``filename`` / ``content_type`` are echoed so the
    client can decide whether a ``#page=N`` PDF fragment makes sense without
    guessing from the id.
    """

    url: str
    expires_in: int
    kind: _DOWNLOAD_URL_KINDS
    filename: str
    content_type: str


def _download_signing_key() -> bytes:
    """Resolve the HMAC key for signed download paths.

    Explicit ``DOCUMENT_URL_SIGNING_SECRET`` wins. Without one, production
    refuses (503 — set the secret), everything else uses a random key
    generated once per process. The dev key is held outside ``Settings`` so a
    ``get_settings.cache_clear()`` (tests) does not silently rotate it.
    """
    global _DEV_SIGNING_KEY
    settings = get_settings()
    secret = settings.DOCUMENT_URL_SIGNING_SECRET
    if secret is not None and secret.get_secret_value():
        return secret.get_secret_value().encode("utf-8")
    if settings.DEPLOYMENT_ENVIRONMENT.strip().lower() in {"production", "prod"}:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "signed document links are not configured on this worker "
                "(set DOCUMENT_URL_SIGNING_SECRET)"
            ),
        )
    if _DEV_SIGNING_KEY is None:
        _DEV_SIGNING_KEY = secrets.token_bytes(32)
        logger.warning(
            "download-url: DOCUMENT_URL_SIGNING_SECRET is unset — using a "
            "random per-process key; signed links will not survive a restart"
        )
    return _DEV_SIGNING_KEY


def _download_token(deal_id: UUID, doc_id: UUID, exp: int, key: bytes) -> str:
    """``hex(HMAC-SHA256(key, "deal_id|doc_id|exp"))``."""
    message = f"{deal_id}|{doc_id}|{exp}".encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def _inline_content_disposition(filename: str) -> str:
    """RFC 6266 ``inline`` disposition carrying the original filename.

    ASCII names go in the plain ``filename=`` quoted-string; anything else
    gets the ASCII-stripped fallback plus an RFC 5987 ``filename*`` so the
    browser's PDF viewer / save dialog still shows the real name.
    """
    from pathlib import Path as _Path

    name = _Path(filename or "").name or "document"
    fallback = "".join(
        ch for ch in name if 32 <= ord(ch) < 127 and ch not in '"\\'
    ) or "document"
    if fallback == name:
        return f'inline; filename="{fallback}"'
    return f"inline; filename=\"{fallback}\"; filename*=UTF-8''{quote(name, safe='')}"


def _media_type_for(filename: str) -> str:
    guessed, _enc = mimetypes.guess_type(filename or "")
    return guessed or "application/octet-stream"


async def _read_document_bytes(storage_key: str, doc_id: UUID) -> bytes:
    """Fetch stored bytes for the signed route with the same error mapping
    the authenticated ``/download`` route uses (missing → 404, else 500)."""
    settings = get_settings()
    store = get_raw_store(settings)
    try:
        return await store.get(storage_key)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"stored bytes missing for document {doc_id}",
        ) from exc
    except StorageError as exc:
        if "missing" in str(exc).lower():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"stored bytes missing for document {doc_id}",
            ) from exc
        logger.exception("download/signed: store.get failed for doc=%s", doc_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="raw store read failed",
        ) from exc
    except Exception as exc:
        logger.exception("download/signed: store.get failed for doc=%s", doc_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="raw store read failed",
        ) from exc


@router.get(
    "/{deal_id}/documents/{doc_id}/download-url",
    response_model=DocumentDownloadUrl,
)
async def get_document_download_url(
    deal_id: UUID,
    doc_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_id)],
) -> DocumentDownloadUrl:
    """Mint a short-lived link the browser can open in a NEW TAB.

    Same auth and the same ``id AND deal_id AND tenant_id`` lookup as
    ``/download`` (cross-deal / cross-tenant → 404). Returns a presigned S3
    GET when the raw store is S3, else an HMAC-signed worker path. Either way
    the link is valid for ``expires_in`` seconds and is served inline under
    the original filename with the right content type.
    """
    row = (
        await session.execute(
            text(
                """
                SELECT filename, storage_key
                  FROM documents
                 WHERE id = :id
                   AND deal_id = :deal
                   AND tenant_id = :tenant
                """
            ),
            {"id": str(doc_id), "deal": str(deal_id), "tenant": str(tenant_id)},
        )
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=await _document_not_found_detail(
                session, deal_id=deal_id, doc_id=doc_id, tenant_id=tenant_id
            ),
        )
    storage_key = row._mapping["storage_key"]
    filename = row._mapping["filename"] or "document.pdf"
    if not storage_key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"document {doc_id} has no stored bytes",
        )
    content_type = _media_type_for(filename)

    ttl = _download_ttl_s()
    settings = get_settings()
    store = get_raw_store(settings)
    if isinstance(store, S3RawStore):
        try:
            url = await store.presigned_get_url(
                storage_key,
                expires_in=ttl,
                content_disposition=_inline_content_disposition(filename),
                content_type=content_type,
            )
        except Exception as exc:
            # Log the failure, never the URL.
            logger.exception(
                "download-url: presign failed for doc=%s (%s)",
                doc_id,
                type(exc).__name__,
            )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="could not sign a download link for this document",
            ) from exc
        return DocumentDownloadUrl(
            url=url,
            expires_in=ttl,
            kind="s3_presigned",
            filename=filename,
            content_type=content_type,
        )

    key = _download_signing_key()
    exp = int(time.time()) + ttl
    token = _download_token(deal_id, doc_id, exp, key)
    path = (
        f"/deals/{deal_id}/documents/{doc_id}/download/signed?"
        + urlencode({"token": token, "exp": exp})
    )
    return DocumentDownloadUrl(
        url=path,
        expires_in=ttl,
        kind="signed_path",
        filename=filename,
        content_type=content_type,
    )


@router.get("/{deal_id}/documents/{doc_id}/download/signed")
async def download_document_signed(
    deal_id: UUID,
    doc_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    token: str = "",
    exp: str = "",
) -> Response:
    """Serve a document's bytes to a tab holding a valid signed link.

    No session and no tenant header: the HMAC (``deal_id|doc_id|exp``) is the
    credential and it already binds the document. Malformed, tampered, or
    expired → 403; signature valid but the document is gone → 404. Only ever
    minted when the raw store is local (S3 gets presigned URLs instead).
    """
    key = _download_signing_key()
    if not exp.isdigit() or not token:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="invalid download link"
        )
    exp_at = int(exp)
    expected = _download_token(deal_id, doc_id, exp_at, key)
    if not hmac.compare_digest(expected, token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="invalid download link"
        )
    if exp_at < int(time.time()):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="download link expired"
        )

    # Scoped by deal + doc; the join on deals carries the tenant predicate
    # (a document must belong to its deal's tenant) without needing a header.
    row = (
        await session.execute(
            text(
                """
                SELECT d.filename, d.storage_key
                  FROM documents d
                  JOIN deals x
                    ON x.id = d.deal_id
                   AND x.tenant_id = d.tenant_id
                 WHERE d.id = :id
                   AND d.deal_id = :deal
                """
            ),
            {"id": str(doc_id), "deal": str(deal_id)},
        )
    ).first()
    if row is None:
        deal_tenant = (
            await session.execute(
                text("SELECT tenant_id FROM deals WHERE id = :id"),
                {"id": str(deal_id)},
            )
        ).scalar()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=await _document_not_found_detail(
                session,
                deal_id=deal_id,
                doc_id=doc_id,
                tenant_id=deal_tenant if deal_tenant is not None else "",
            ),
        )
    storage_key = row._mapping["storage_key"]
    filename = row._mapping["filename"] or "document.pdf"
    if not storage_key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"document {doc_id} has no stored bytes",
        )

    # No transaction across the object-store fetch (incident 2026-11-03).
    await end_transaction_before_external_call(session)
    body = await _read_document_bytes(storage_key, doc_id)
    return Response(
        content=body,
        media_type=_media_type_for(filename),
        headers={
            # Inline so the browser's PDF viewer renders it (and honors the
            # ``#page=N`` fragment) instead of forcing a save dialog.
            "Content-Disposition": _inline_content_disposition(filename),
            "Cache-Control": "private, max-age=300",
        },
    )


# ─────────────────────────── extract ───────────────────────────


@router.post(
    "/{deal_id}/documents/{doc_id}/reprocess",
    response_model=ExtractionStartResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def reprocess_document(
    deal_id: UUID,
    doc_id: UUID,
    background_tasks: BackgroundTasks,
    session: Annotated[AsyncSession, Depends(get_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_id)],
    auth: Annotated[AuthContext, Depends(get_current_auth)],
) -> ExtractionStartResponse:
    """Re-run parse + extract for a doc that previously hit PARSE_FAILED
    or FAILED. Pulls the body back from raw storage by content_hash and
    re-fires `_run_parse_and_extract`. Returns 404 if the row or the
    raw bytes are missing.

    FON-93 (2026-10-15): the route resolved no caller at all — anyone
    with the two UUIDs could re-fire a paid extraction on another
    institution's document. The lookup is now scoped to the caller's
    tenant (cross-tenant → 404, same as ``/download``).

    Sam's QA reported that documents stuck in PARSE_FAILED have no
    user-driven retry path. This endpoint backs the Retry button in
    the Data Room KebabMenu.
    """
    row = (
        await session.execute(
            text(
                await _with_status_changed_at(
                    session,
                    """
                SELECT id, deal_id, tenant_id, filename, content_hash,
                       storage_key, status, uploaded_at /*status_changed_at*/
                  FROM documents
                 WHERE id = :id AND deal_id = :deal_id AND tenant_id = :tenant
                """,
                )
            ),
            {"id": str(doc_id), "deal_id": str(deal_id), "tenant": str(tenant_id)},
        )
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=await _document_not_found_detail(
                session, deal_id=deal_id, doc_id=doc_id, tenant_id=tenant_id
            ),
        )
    m = row._mapping
    filename = m["filename"] or "upload.pdf"
    content_hash = m["content_hash"]
    tenant_id = str(tenant_id)
    storage_key = m["storage_key"]

    # FON-91 — a row still moving (younger than EXTRACTION_STUCK_MINUTES)
    # is refused with 409; an older one has lost its task and the retry
    # is accepted + audited.
    stuck_age = _refuse_if_still_processing(
        m, stuck_minutes=int(get_settings().EXTRACTION_STUCK_MINUTES)
    )
    previous_status = str(m.get("status") or "").upper()
    re_extract = previous_status in _RE_EXTRACT_STATUSES | {DOC_STATUS_PARSE_FAILED}

    if not content_hash or not storage_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "document missing storage metadata — re-upload the file "
                "instead of retrying."
            ),
        )

    # No transaction across the object-store fetch (incident 2026-11-03):
    # the status stamp + audit below run in a fresh, short one.
    await end_transaction_before_external_call(session)
    settings = get_settings()
    store = get_raw_store(settings)
    try:
        body = await store.get(storage_key)
    except (FileNotFoundError, StorageError) as exc:
        # Raw bytes are gone — almost always because the worker is on
        # the ephemeral-/tmp LocalRawStore and Railway wiped the disk
        # on a redeploy. Surface as 410 Gone with an actionable
        # message instead of a generic 500 ("server bug"): the user
        # needs to re-upload, not file a bug.
        msg = str(exc).lower()
        if isinstance(exc, FileNotFoundError) or "missing" in msg:
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail=(
                    "Raw bytes for this document are no longer in storage "
                    "(typically because the worker was redeployed and the "
                    "ephemeral disk was wiped). Please re-upload the file "
                    "to retry."
                ),
            ) from exc
        logger.exception("reprocess: store fetch failed for %s", filename)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The document file could not be retrieved.",
        ) from exc
    except Exception as exc:
        logger.exception("reprocess: store fetch failed for %s", filename)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The document file could not be retrieved.",
        ) from exc

    # Flip the row back to PARSING so the UI shows immediate feedback.
    # `error_kind` / `error_message` are stored *inside* the
    # extraction_data JSON blob (not separate columns) so setting
    # extraction_data = NULL clears the stale failure reason in one
    # shot — the previous "also clear error_kind/error_message"
    # variant tried to update non-existent columns and crashed the
    # endpoint with UndefinedColumnError.
    stamp_sql, stamp_params = await _status_stamp(session)
    await session.execute(
        text(
            f"UPDATE documents SET status = :s{stamp_sql}, extraction_data = NULL "
            "WHERE id = :id AND tenant_id = :tenant"
        ),
        {
            "s": DOC_STATUS_PARSING,
            "id": str(doc_id),
            "tenant": str(tenant_id),
            **stamp_params,
        },
    )
    job_id = uuid4()
    if stuck_age is not None:
        await log_audit(
            session,
            tenant_id=tenant_id,
            action="document.retry_stuck",
            resource_type="document",
            resource_id=str(doc_id),
            deal_id=str(deal_id),
            severity="warning",
            metadata={
                "endpoint": "reprocess",
                "previous_status": str(m.get("status") or ""),
                "age_minutes": None if stuck_age != stuck_age else round(stuck_age, 1),
                "threshold_minutes": int(get_settings().EXTRACTION_STUCK_MINUTES),
                "job_id": str(job_id),
            },
            tags=["fon-91", "stuck"],
        )
    # #18 — the Data Room's "Re-run extraction" on a FAILED / PARSE_FAILED
    # document comes through here (it re-parses from the stored file), so
    # it is audited with the actor and runs fresh (force) like /extract.
    if re_extract:
        await _audit_re_extract_requested(
            session,
            auth=auth,
            tenant_id=tenant_id,
            deal_id=str(deal_id),
            doc_id=str(doc_id),
            endpoint="reprocess",
            previous_status=previous_status,
            job_id=str(job_id),
            force_requested=False,
            force_effective=True,
        )
    await session.commit()

    logger.info(
        "stage PARSING: doc=%s deal=%s tenant=%s job=%s (reprocess, previous_status=%s)",
        doc_id,
        deal_id,
        tenant_id,
        job_id,
        m.get("status"),
    )
    background_tasks.add_task(
        _run_parse_and_extract,
        doc_id=str(doc_id),
        deal_id=str(deal_id),
        tenant_id=tenant_id,
        body=body,
        filename=filename,
        job_id=str(job_id),
        force=re_extract,
    )
    return ExtractionStartResponse(
        document_id=doc_id,
        job_id=str(job_id),
        status="reprocess_started",
    )


class AcceptClassificationBody(BaseModel):
    """Body for the ``accept_classification`` endpoint.

    ``use_ai_classification=True`` accepts Fondok's classification and
    writes the Router's tag onto ``user_provided_doc_type`` so future
    re-routes don't re-flip the banner.
    ``use_ai_classification=False`` rejects the AI suggestion and
    restores the user's original tag as ``doc_type``.
    """

    model_config = ConfigDict(extra="forbid")

    use_ai_classification: bool


@router.post(
    "/{deal_id}/documents/{doc_id}/accept_classification",
    response_model=DocumentRecord,
)
async def accept_classification(
    deal_id: UUID,
    doc_id: UUID,
    body: AcceptClassificationBody,
    session: Annotated[AsyncSession, Depends(get_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_id)],
) -> DocumentRecord:
    """Resolve a misclassification banner — wizard ROADMAP #1.

    When the Router agent disagrees with the analyst's wizard tag, the
    document is left with ``misclassified=True``, the user's original
    ``user_provided_doc_type`` as ``doc_type``, and a warn-tone banner
    in the UI. The analyst then has two choices:

      * ``use_ai_classification=True`` — accept Fondok's read. We copy
        the current ``doc_type`` over to ``user_provided_doc_type`` so
        the row is no longer "in disagreement", clear the flag, and
        return the updated record.
      * ``use_ai_classification=False`` — reject Fondok's read. Keep
        ``user_provided_doc_type`` as the source of truth, clear the
        flag (analyst has now confirmed their tag). ``doc_type`` is
        already the user's tag so no change is required.

    Tenant-scoped via the canonical pattern (see ``deals.py::get_deal``):
    the SELECT requires both ``deal_id`` and ``tenant_id`` to match, so
    a cross-tenant guess produces a 404 rather than leaking another
    tenant's row.
    """
    row = (
        await session.execute(
            text(
                await _with_doc_subtype(
                    session,
                    """
                SELECT id, deal_id, tenant_id, filename, doc_type, status,
                       uploaded_at, content_hash, storage_key, size_bytes,
                       page_count, parser, extraction_data,
                       usali_score, usali_deviations,
                       report_as_of, report_as_of_precision,
                       user_provided_doc_type, fiscal_year, misclassified,
                       ai_proposed_doc_type,
                       year_mismatch, extracted_period_year,
                       structural_pnl_score /*doc_subtype*/
                  FROM documents
                 WHERE id = :id
                   AND deal_id = :deal_id
                   AND tenant_id = :tenant
                """,
                )
            ),
            {
                "id": str(doc_id),
                "deal_id": str(deal_id),
                "tenant": str(tenant_id),
            },
        )
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=await _document_not_found_detail(
                session, deal_id=deal_id, doc_id=doc_id, tenant_id=tenant_id
            ),
        )

    current = dict(row._mapping)
    current_doc_type = current.get("doc_type")
    user_tag = current.get("user_provided_doc_type")

    if body.use_ai_classification:
        # Trust Fondok's read. ``doc_type`` was set to the user's tag
        # by the upload path; the AI's tag was never persisted onto
        # ``doc_type`` (we kept user intent), so we need to fall back
        # to the user tag plus the Router promise here. In practice the
        # banner exposed both labels via the UI; the worker now has to
        # honor the user's accept by re-running the refinement: simplest
        # safe behavior is to copy ``user_provided_doc_type`` (the
        # source-of-truth signal) over the column so a future re-extract
        # doesn't keep flipping the flag. ``doc_type`` itself is kept
        # as-is — re-classification requires a re-extract, which the
        # analyst can trigger via Retry if they want the engines to
        # re-bucket. Clearing ``misclassified`` is the headline change.
        # Bug #2 v2: also clear ``ai_proposed_doc_type`` so the row no
        # longer carries the v2 conflict signal.
        new_user_tag = current_doc_type or user_tag
        await session.execute(
            # tenant_id predicate keeps tenant_middleware / Sentry quiet — see
            # apps/worker/app/tenant_middleware.py.
            text(
                "UPDATE documents "
                "SET user_provided_doc_type = :u, misclassified = :m, "
                "ai_proposed_doc_type = NULL "
                "WHERE id = :id AND tenant_id = :tenant"
            ),
            {
                "u": new_user_tag,
                "m": False,
                "id": str(doc_id),
                "tenant": str(tenant_id),
            },
        )
    else:
        # Keep the user's tag. ``doc_type`` already equals the user
        # tag at this point (the extraction path keeps it that way
        # when the flag was set), so we only need to clear the flag.
        # Defensive: if a future code path writes the AI tag onto
        # ``doc_type``, restore the user tag here.
        # Bug #2 v2: clear ``ai_proposed_doc_type`` on either branch.
        if user_tag and current_doc_type != user_tag:
            await session.execute(
                # tenant_id predicate keeps tenant_middleware / Sentry quiet
                # — see apps/worker/app/tenant_middleware.py.
                text(
                    "UPDATE documents "
                    "SET doc_type = :dt, misclassified = :m, "
                    "ai_proposed_doc_type = NULL "
                    "WHERE id = :id AND tenant_id = :tenant"
                ),
                {
                    "dt": user_tag,
                    "m": False,
                    "id": str(doc_id),
                    "tenant": str(tenant_id),
                },
            )
        else:
            await session.execute(
                # tenant_id predicate keeps tenant_middleware / Sentry quiet
                # — see apps/worker/app/tenant_middleware.py.
                text(
                    "UPDATE documents "
                    "SET misclassified = :m, "
                    "ai_proposed_doc_type = NULL "
                    "WHERE id = :id AND tenant_id = :tenant"
                ),
                {"m": False, "id": str(doc_id), "tenant": str(tenant_id)},
            )

    await session.commit()

    refreshed = (
        await session.execute(
            text(
                await _with_doc_subtype(
                    session,
                    """
                SELECT id, deal_id, tenant_id, filename, doc_type, status,
                       uploaded_at, content_hash, storage_key, size_bytes,
                       page_count, parser, extraction_data,
                       usali_score, usali_deviations,
                       report_as_of, report_as_of_precision,
                       user_provided_doc_type, fiscal_year, misclassified,
                       ai_proposed_doc_type,
                       year_mismatch, extracted_period_year,
                       structural_pnl_score /*doc_subtype*/
                  FROM documents
                 WHERE id = :id
                """,
                )
            ),
            {"id": str(doc_id)},
        )
    ).first()
    assert refreshed is not None  # we just updated it
    logger.info(
        "accept_classification: deal=%s doc=%s use_ai=%s",
        deal_id,
        doc_id,
        body.use_ai_classification,
    )
    return _row_to_record(dict(refreshed._mapping))


# ─────────── reclassify — FON-18 / FON-22 DocumentCoverage ───────────


class ReclassifyBody(BaseModel):
    """Body for the DocumentCoverage inline reclassify dropdowns.

    Lets an analyst correct a document's canonical ``doc_type`` (and
    optionally its reporting ``fiscal_year``) from the Data Room after
    upload — e.g. re-tagging a file the Router read as a monthly P&L as
    the annual T-12 that actually drives the engines. Any field left
    ``None`` is unchanged.

    ``doc_type`` carries BOTH the family (T-12 vs P&L) and the period the
    UI's two dropdowns encode: ``T12`` / ``PNL`` (annual) / ``PNL_MONTHLY``
    / ``PNL_YTD``. The frontend composes the final token; the worker
    validates it against the DocType enum.

    Classification-only: it re-buckets the doc for coverage + primary-
    source ranking on the next load. It does NOT re-run extraction (the
    extracted fields are unchanged) or the engines — the analyst triggers
    a recompute separately.
    """

    model_config = ConfigDict(extra="forbid")

    doc_type: str | None = None
    fiscal_year: int | None = None
    # FON-41 / R-036 + the PIP lane — CAPEX subcategory (``pip`` |
    # ``future`` | ``historic``). Omitted = unchanged; explicit ``null``
    # clears it (an untagged CAPEX file is classifier-assigned: it may
    # ground the model and the Data Room files it under PIP / Renovation
    # Budget). Moving a doc OFF CAPEX always clears it.
    doc_subtype: str | None = None


@router.patch(
    "/{deal_id}/documents/{doc_id}/classification",
    response_model=DocumentRecord,
)
async def reclassify_document(
    deal_id: UUID,
    doc_id: UUID,
    body: ReclassifyBody,
    session: Annotated[AsyncSession, Depends(get_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_id)],
) -> DocumentRecord:
    """Set a document's ``doc_type`` / ``fiscal_year`` / ``doc_subtype``
    post-upload.

    The analyst's explicit reclassify becomes the source of truth: we
    mirror ``doc_type`` onto ``user_provided_doc_type`` and clear the
    misclassification / AI-proposal / year-mismatch signals so no banner
    re-litigates the choice. Tenant-scoped (cross-tenant guess → 404).
    """
    from fondok_schemas import DocType

    new_doc_type: str | None = None
    if body.doc_type is not None:
        candidate = body.doc_type.upper().strip()
        if candidate not in {dt.value for dt in DocType}:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    "Unrecognised document type. Choose one of: "
                    + ", ".join(doc_type_label(dt.value) for dt in DocType)
                    + "."
                ),
            )
        new_doc_type = candidate

    # FON-41 — ``doc_subtype`` sent at all (even as null) means "set it".
    subtype_sent = "doc_subtype" in body.model_fields_set
    if new_doc_type is None and body.fiscal_year is None and not subtype_sent:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "nothing to update: provide doc_type, fiscal_year and/or "
                "doc_subtype"
            ),
        )

    # Tenant gate — confirm the doc exists under this tenant first so we
    # don't leak or mutate another tenant's row.
    row = (
        await session.execute(
            text(
                "SELECT id, doc_type FROM documents "
                "WHERE id = :id AND deal_id = :deal_id AND tenant_id = :tenant"
            ),
            {
                "id": str(doc_id),
                "deal_id": str(deal_id),
                "tenant": str(tenant_id),
            },
        )
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=await _document_not_found_detail(
                session, deal_id=deal_id, doc_id=doc_id, tenant_id=tenant_id
            ),
        )

    sets: list[str] = []
    params: dict[str, Any] = {
        "id": str(doc_id),
        "tenant": str(tenant_id),
        "false": False,
    }
    if new_doc_type is not None:
        sets += [
            "doc_type = :dt",
            "user_provided_doc_type = :dt",
            "misclassified = :false",
            "ai_proposed_doc_type = NULL",
        ]
        params["dt"] = new_doc_type
    if body.fiscal_year is not None:
        sets += ["fiscal_year = :fy", "year_mismatch = :false"]
        params["fy"] = int(body.fiscal_year)

    # FON-41 / R-036 — CAPEX subcategory. Validated against the doc_type
    # the row will carry AFTER this call; moving a doc off a doc_type that
    # takes subtypes clears it.
    effective_doc_type = (
        new_doc_type or str(row._mapping.get("doc_type") or "")
    ).upper()
    allowed_subtypes = DOC_SUBTYPES_BY_DOC_TYPE.get(effective_doc_type)
    new_subtype: str | None = None
    if subtype_sent and body.doc_subtype is not None:
        new_subtype = _normalize_doc_subtype(effective_doc_type, body.doc_subtype)
        if new_subtype is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"doc_subtype '{body.doc_subtype}' is not valid for "
                    f"doc_type '{effective_doc_type or 'unknown'}'"
                    + (
                        f" (expected one of {sorted(allowed_subtypes)})"
                        if allowed_subtypes
                        else ""
                    )
                ),
            )
    write_subtype = subtype_sent or (
        new_doc_type is not None and not allowed_subtypes
    )
    if write_subtype:
        if await _documents_has_doc_subtype(session):
            sets.append("doc_subtype = :subtype")
            params["subtype"] = new_subtype
        elif new_subtype is not None:
            logger.warning(
                "reclassify_document: doc_subtype=%r dropped for doc=%s — "
                "column absent on this schema",
                new_subtype,
                doc_id,
            )

    if not sets:
        # Only a subtype was sent and the schema can't hold it — a no-op,
        # not an error (never 500 on an old DB).
        sets.append("doc_type = doc_type")

    await session.execute(
        text(
            f"UPDATE documents SET {', '.join(sets)} "
            "WHERE id = :id AND tenant_id = :tenant"
        ),
        params,
    )
    await session.commit()

    refreshed = (
        await session.execute(
            text(
                await _with_doc_subtype(
                    session,
                    """
                SELECT id, deal_id, tenant_id, filename, doc_type, status,
                       uploaded_at, content_hash, storage_key, size_bytes,
                       page_count, parser, extraction_data,
                       usali_score, usali_deviations,
                       report_as_of, report_as_of_precision,
                       user_provided_doc_type, fiscal_year, misclassified,
                       ai_proposed_doc_type,
                       year_mismatch, extracted_period_year,
                       structural_pnl_score /*doc_subtype*/
                  FROM documents
                 WHERE id = :id
                """,
                )
            ),
            {"id": str(doc_id)},
        )
    ).first()
    assert refreshed is not None  # we just updated it
    logger.info(
        "reclassify_document: deal=%s doc=%s doc_type=%s fiscal_year=%s "
        "doc_subtype=%s",
        deal_id,
        doc_id,
        new_doc_type,
        body.fiscal_year,
        new_subtype if write_subtype else "(unchanged)",
    )
    return _row_to_record(dict(refreshed._mapping))


# ─────────────────── accept_year — Wave 1 #4 ───────────────────


class AcceptYearBody(BaseModel):
    """Body for the ``accept_year`` endpoint.

    Same UX pattern as ``accept_classification``: the user either
    accepts Fondok's read of the period_ending year or keeps their
    own wizard tag. Either way the banner clears.
    """

    model_config = ConfigDict(extra="forbid")

    use_ai_year: bool


@router.post(
    "/{deal_id}/documents/{doc_id}/accept_year",
    response_model=DocumentRecord,
)
async def accept_year(
    deal_id: UUID,
    doc_id: UUID,
    body: AcceptYearBody,
    session: Annotated[AsyncSession, Depends(get_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_id)],
) -> DocumentRecord:
    """Resolve a year-mismatch banner — Wave 1 B4.

    The Extractor read a ``period_ending`` whose year disagrees with
    the analyst's wizard ``fiscal_year``. The analyst now picks:

      * ``use_ai_year=True`` — accept Fondok's read. Overwrite
        ``fiscal_year`` with ``extracted_period_year`` and clear the
        flag so a re-extract doesn't re-flip the banner.
      * ``use_ai_year=False`` — reject Fondok's read. Keep
        ``fiscal_year`` as-is, clear the flag (analyst has confirmed).

    Tenant-scoped via the canonical pattern.
    """
    row = (
        await session.execute(
            text(
                """
                SELECT id, deal_id, fiscal_year, extracted_period_year
                  FROM documents
                 WHERE id = :id
                   AND deal_id = :deal_id
                   AND tenant_id = :tenant
                """
            ),
            {
                "id": str(doc_id),
                "deal_id": str(deal_id),
                "tenant": str(tenant_id),
            },
        )
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=await _document_not_found_detail(
                session, deal_id=deal_id, doc_id=doc_id, tenant_id=tenant_id
            ),
        )

    current = dict(row._mapping)
    if body.use_ai_year:
        epy = current.get("extracted_period_year")
        await session.execute(
            # tenant_id predicate keeps tenant_middleware / Sentry quiet — see
            # apps/worker/app/tenant_middleware.py.
            text(
                "UPDATE documents "
                "SET fiscal_year = :fy, year_mismatch = :ym "
                "WHERE id = :id AND tenant_id = :tenant"
            ),
            {"fy": epy, "ym": False, "id": str(doc_id), "tenant": str(tenant_id)},
        )
    else:
        await session.execute(
            # tenant_id predicate keeps tenant_middleware / Sentry quiet — see
            # apps/worker/app/tenant_middleware.py.
            text(
                "UPDATE documents "
                "SET year_mismatch = :ym "
                "WHERE id = :id AND tenant_id = :tenant"
            ),
            {"ym": False, "id": str(doc_id), "tenant": str(tenant_id)},
        )
    await session.commit()

    refreshed = (
        await session.execute(
            text(
                # tenant-scope predicate required by tenant_middleware
                await _with_doc_subtype(
                    session,
                    """
                SELECT id, deal_id, tenant_id, filename, doc_type, status,
                       uploaded_at, content_hash, storage_key, size_bytes,
                       page_count, parser, extraction_data,
                       usali_score, usali_deviations,
                       report_as_of, report_as_of_precision,
                       user_provided_doc_type, fiscal_year, misclassified,
                       ai_proposed_doc_type,
                       year_mismatch, extracted_period_year,
                       structural_pnl_score /*doc_subtype*/
                  FROM documents
                 WHERE id = :id AND tenant_id = :tenant
                """,
                )
            ),
            {"id": str(doc_id), "tenant": str(tenant_id)},
        )
    ).first()
    assert refreshed is not None  # we just updated it
    logger.info(
        "accept_year: deal=%s doc=%s use_ai=%s",
        deal_id,
        doc_id,
        body.use_ai_year,
    )
    return _row_to_record(dict(refreshed._mapping))


# ─────────────────── completeness — Wave 1 #1 ───────────────────


class CompletenessCategory(BaseModel):
    """One row in the deal-completeness response."""

    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    covered: bool
    doc_count: int
    required_for_ic: bool


class ModelGate(BaseModel):
    """The minimum-to-run-the-model gate (FON-31 Tier 1).

    Distinct from IC completeness: the engines only need Financials to
    produce an underwrite — a T-12 OR any Annual / YTD / Monthly P&L.
    One upload in either bucket clears the gate. Everything else in the
    checklist sharpens the underwrite but does not block a run. This is
    the signal the user actually needs ("can I run the model yet?"),
    which the IC-readiness percent was drowning out.
    """

    model_config = ConfigDict(extra="forbid")

    met: bool
    # Which financial bucket cleared the gate, or ``None`` when unmet.
    # Prefers ``t12`` when both are present.
    satisfied_by: str | None = None


# Category ids whose coverage satisfies the run-the-model gate. Mirrors
# the wizard's Wave 1 gate (DocumentsStep.tsx) so the two never drift.
_MODEL_GATE_CATEGORY_IDS: tuple[str, ...] = ("t12", "historical_pnl")


class CompletenessResponse(BaseModel):
    """``GET /deals/{deal_id}/completeness`` — Wave 1 #1.

    Surfaces "how IC-ready is this deal?" as a single percent +
    per-category breakdown. The 10 ``required_for_ic`` categories
    define the denominator; ``SURVEYS`` is recommended only and
    excluded from the percent. The wizard's right-rail and the
    CompletenessCard on the deal workspace both consume this.

    FON-31: also carries the run-the-model gate so both surfaces can
    lead with "ready to run" instead of an alarming sub-100% percent.
    """

    model_config = ConfigDict(extra="forbid")

    deal_id: UUID
    completeness_pct: int
    # FON-31 Tier 1 — the minimum-to-run gate. ``can_run_model`` is a
    # convenience mirror of ``model_gate.met`` so clients can branch
    # without reaching into the nested object.
    can_run_model: bool = False
    model_gate: ModelGate = Field(default_factory=lambda: ModelGate(met=False))
    categories: list[CompletenessCategory] = Field(default_factory=list)


# Canonical 11-category checklist. Source of truth for the wizard
# right-rail AND the workspace CompletenessCard so the two never drift.
# ``doc_types`` maps each category to the DocType enum tokens that
# count as "covered". Order matches the wizard sidebar exactly.
COMPLETENESS_CATEGORIES: list[dict[str, Any]] = [
    {
        "id": "om",
        "label": "Offering Memorandum",
        "doc_types": {"OM"},
        "required_for_ic": True,
    },
    {
        "id": "t12",
        "label": "T-12 / Trailing Twelve Months",
        "doc_types": {"T12"},
        "required_for_ic": True,
    },
    {
        "id": "historical_pnl",
        "label": "Annual / YTD / Monthly P&L",
        "doc_types": {"PNL", "PNL_MONTHLY", "PNL_YTD", "PNL_BENCHMARK"},
        "required_for_ic": True,
    },
    {
        "id": "str",
        "label": "STR / Comp Set Report",
        "doc_types": {"STR", "STR_TREND"},
        "required_for_ic": True,
    },
    {
        "id": "insurance",
        "label": "Insurance Records",
        "doc_types": {"INSURANCE"},
        "required_for_ic": True,
    },
    {
        "id": "property_tax",
        "label": "Property Taxes",
        "doc_types": {"PROPERTY_TAX"},
        "required_for_ic": True,
    },
    {
        "id": "room_mix",
        "label": "Room Mix / Unit Mix",
        "doc_types": {"ROOM_MIX"},
        "required_for_ic": True,
    },
    {
        "id": "capex",
        "label": "Historical CapEx",
        "doc_types": {"CAPEX"},
        "required_for_ic": True,
    },
    {
        "id": "property_info",
        "label": "Basic Property Info",
        "doc_types": {"PROPERTY_INFO"},
        "required_for_ic": True,
    },
    {
        "id": "leases",
        "label": "Leases & Agreements",
        # CONTRACT is the legacy token broker agreements were classified
        # under before LEASES landed; honor both so a redeployed worker
        # against a backfilled DB still scores correctly.
        "doc_types": {"LEASES", "CONTRACT"},
        "required_for_ic": True,
    },
    {
        "id": "surveys",
        "label": "Surveys & Reviews",
        "doc_types": {"SURVEYS"},
        "required_for_ic": False,
    },
]


@router.get(
    "/{deal_id}/completeness",
    response_model=CompletenessResponse,
)
async def get_deal_completeness(
    deal_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_id)],
) -> CompletenessResponse:
    """Return the per-category coverage map for a deal.

    Tenant-scoped: a cross-tenant guess returns 404 just like the
    other read endpoints. ``completeness_pct`` is rounded to the
    nearest whole percent over the 10 required-for-IC categories
    (SURVEYS is recommended only and excluded from the denominator).
    """
    # Tenant gate — confirm the deal exists under this tenant first
    # so we don't leak a category list for someone else's deal.
    deal_row = (
        await session.execute(
            text(
                "SELECT id FROM deals "
                "WHERE id = :id AND tenant_id = :tenant"
            ),
            {"id": str(deal_id), "tenant": str(tenant_id)},
        )
    ).first()
    if deal_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"deal {deal_id} not found",
        )

    rows = await session.execute(
        text(
            """
            SELECT doc_type
              FROM documents
             WHERE deal_id = :deal_id
               AND tenant_id = :tenant
            """
        ),
        {"deal_id": str(deal_id), "tenant": str(tenant_id)},
    )
    uploaded: dict[str, int] = {}
    for r in rows.fetchall():
        dt = (r._mapping.get("doc_type") or "").upper().strip()
        if not dt:
            continue
        uploaded[dt] = uploaded.get(dt, 0) + 1

    categories: list[CompletenessCategory] = []
    required_total = 0
    required_covered = 0
    for spec in COMPLETENESS_CATEGORIES:
        doc_types: set[str] = spec["doc_types"]
        count = sum(uploaded.get(dt, 0) for dt in doc_types)
        covered = count > 0
        required = bool(spec["required_for_ic"])
        if required:
            required_total += 1
            if covered:
                required_covered += 1
        categories.append(
            CompletenessCategory(
                id=spec["id"],
                label=spec["label"],
                covered=covered,
                doc_count=count,
                required_for_ic=required,
            )
        )
    pct = (
        round((required_covered / required_total) * 100)
        if required_total > 0
        else 0
    )
    # FON-31 Tier 1 — the run-the-model gate. Covered financials (T-12
    # first, then any P&L) clear it; unmet leaves ``satisfied_by`` None.
    covered_ids = {c.id for c in categories if c.covered}
    satisfied_by = next(
        (cid for cid in _MODEL_GATE_CATEGORY_IDS if cid in covered_ids),
        None,
    )
    gate = ModelGate(met=satisfied_by is not None, satisfied_by=satisfied_by)
    return CompletenessResponse(
        deal_id=deal_id,
        completeness_pct=pct,
        can_run_model=gate.met,
        model_gate=gate,
        categories=categories,
    )


@router.post(
    "/{deal_id}/documents/{doc_id}/rescore-usali",
)
async def rescore_usali(
    deal_id: UUID,
    doc_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_id)],
) -> dict[str, Any]:
    """Re-score a doc's USALI compliance from its persisted extraction
    without re-fetching the source bytes.

    Sam QA 2026-06-29: docs extracted under the broken v4 deploy window
    have ``usali_score=null`` because the scorer hit a swallowed
    exception. This endpoint reloads the most-recent ``extraction_results``
    row for the document, calls the live (post-v4) scorer, persists the
    result, and RETURNS any exception verbatim so we can debug the
    silent-failure path without grepping Railway logs.
    """
    await _assert_deal_belongs_to_tenant(session, deal_id=deal_id, tenant_id=tenant_id)
    doc_row = (
        await session.execute(
            text(
                "SELECT id, doc_type FROM documents "
                "WHERE id = :id AND deal_id = :deal AND tenant_id = :tenant"
            ),
            {"id": str(doc_id), "deal": str(deal_id), "tenant": str(tenant_id)},
        )
    ).first()
    if doc_row is None:
        raise HTTPException(status_code=404, detail=f"document {doc_id} not found")
    dt = (doc_row._mapping.get("doc_type") or "").upper()
    if dt not in _PNL_FAMILY_DOC_TYPES:
        return {
            "ok": False,
            "reason": f"doc_type {dt!r} not in P&L family ({sorted(_PNL_FAMILY_DOC_TYPES)})",
            "score": None,
        }
    extraction_row = (
        await session.execute(
            text(
                # tenant-scope predicate required by tenant_middleware
                "SELECT fields FROM extraction_results "
                "WHERE document_id = :id AND tenant_id = :tenant "
                "ORDER BY created_at DESC LIMIT 1"
            ),
            {"id": str(doc_id), "tenant": str(tenant_id)},
        )
    ).first()
    if extraction_row is None:
        return {"ok": False, "reason": "no extraction_results row", "score": None}

    fields_raw = extraction_row._mapping.get("fields")
    if isinstance(fields_raw, str):
        try:
            fields = json.loads(fields_raw)
        except json.JSONDecodeError as exc:
            return {"ok": False, "reason": f"fields not valid JSON: {exc}", "score": None}
    else:
        fields = fields_raw
    if not isinstance(fields, list) or not fields:
        return {"ok": False, "reason": "fields empty or not a list", "score": None}

    try:
        from ..services.usali_scorer import (
            deviations_to_jsonb,
            flatten_extraction_fields,
            score_extraction,
        )

        flat = flatten_extraction_fields(fields, extra_context={})
        result = score_extraction(flat)
        payload = deviations_to_jsonb(result)

        # Sam QA 2026-06-29: also re-evaluate misclassification with
        # the v4 logic. The 5 OG annual PNLs on deal f3152107... were
        # wrongly flagged misclassified=True under pre-fix code (the
        # null-tag bug). Now that scoring proves they're real P&Ls
        # (score is not None, applicable_count >= 5), clear the flag
        # when the user never tagged it (so there's no real conflict
        # to surface). This keeps rescore idempotent + ensures the
        # post-fix state is internally consistent across docs that
        # extracted under broken vs fixed code.
        also_cleared_misclassified = False
        if (
            result.score is not None
            and not result.inconclusive
        ):
            # Look up user_provided_doc_type — clear misclassified
            # ONLY when there's no conflict to surface.
            doc_check = (
                await session.execute(
                    text(
                        "SELECT user_provided_doc_type, misclassified "
                        "FROM documents WHERE id = :id"
                    ),
                    {"id": str(doc_id)},
                )
            ).first()
            if (
                doc_check is not None
                and doc_check._mapping.get("misclassified")
                and not doc_check._mapping.get("user_provided_doc_type")
            ):
                await session.execute(
                    text(
                        "UPDATE documents "
                        "SET misclassified = :m, "
                        "ai_proposed_doc_type = NULL "
                        "WHERE id = :id AND tenant_id = :tenant"
                    ),
                    {"m": False, "id": str(doc_id), "tenant": str(tenant_id)},
                )
                also_cleared_misclassified = True

        await session.execute(
            text(
                "UPDATE documents "
                "SET usali_score = :score, usali_deviations = :dev "
                "WHERE id = :id AND tenant_id = :tenant"
            ),
            {
                "score": result.score,
                "dev": json.dumps(payload),
                "id": str(doc_id),
                "tenant": str(tenant_id),
            },
        )
        await session.commit()
        # FON-77 — the document now has its score: drop a recorded failure.
        await _clear_post_pass_failure(
            session,
            doc_id=str(doc_id),
            tenant_id=str(tenant_id),
            pass_name=POST_PASS_USALI,
        )

        # Phase 2.2 — re-derive the document's as-of date off the same
        # persisted extraction while we have it in hand, so a rescore
        # backfills the date on docs extracted before this shipped.
        as_of, as_of_precision = await _persist_report_as_of(
            session,
            deal_id=str(deal_id),
            doc_id=str(doc_id),
            tenant_id=str(tenant_id),
            doc_type=dt,
            fields=fields,
        )
        return {
            "ok": True,
            "doc_id": str(doc_id),
            "score": result.score,
            "applicable": result.applicable_count,
            "passed": result.passed_count,
            "inconclusive": result.inconclusive,
            "deviations": len(result.deviations),
            "flat_keys": len(flat),
            "also_cleared_misclassified": also_cleared_misclassified,
            # Additive Phase 2.2 keys — existing keys above are unchanged.
            "report_as_of": as_of.isoformat() if as_of is not None else None,
            "report_as_of_precision": as_of_precision,
        }
    except Exception as exc:
        import traceback

        return {
            "ok": False,
            "error_type": type(exc).__name__,
            "error": str(exc),
            "traceback": traceback.format_exc().splitlines()[-15:],
        }


@router.post(
    "/{deal_id}/documents/{doc_id}/extract",
    response_model=ExtractionStartResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def extract_document(
    deal_id: UUID,
    doc_id: UUID,
    background_tasks: BackgroundTasks,
    session: Annotated[AsyncSession, Depends(get_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_id)],
    auth: Annotated[AuthContext, Depends(get_current_auth)],
    force: Annotated[
        bool,
        Query(
            description=(
                "Bypass the content-hash extraction cache AND sibling-template "
                "reuse for this run so the document goes through the full "
                "router/template/LLM path (then the reconciler and critic as "
                "normal). Accepts true/1. Implied for a document that is "
                "already EXTRACTED or FAILED (a re-extraction)."
            ),
        ),
    ] = False,
) -> ExtractionStartResponse:
    """Kick off the extraction pipeline for a single document.

    The route returns immediately with a job id. The actual work runs
    in a FastAPI ``BackgroundTask`` that drives the LangGraph runtime
    up to (but not through) the first HITL gate.

    ``?force=true`` (also ``force=1``) is the operator's lever after a
    pipeline bump when a prior row or a learned sibling mapping would
    otherwise short-circuit the extraction (2026-10-08: a stale v1 sibling
    mapping reproduced a partial field set under v3 and the result was then
    cached). The resulting row is a fresh extraction, never a cache clone.

    #18 re-extraction (2026-10-15): a document that is already EXTRACTED or
    FAILED is a RE-extraction — the Data Room's "Re-run extraction" action.
    It always runs with ``force`` semantics (otherwise an EXTRACTED row would
    just be cloned back out of the content-hash cache under the same
    pipeline version) and is audited as ``document.re_extract_requested``
    with the caller as actor. A row that is genuinely still processing and
    younger than ``EXTRACTION_STUCK_MINUTES`` is still refused with 409.
    The run writes a NEW ``extraction_results`` row; the previous one is
    kept but no longer read (every reader takes the newest row), so field
    reviews made on the old row (accept / edit / reject) do not carry over.
    """
    row = (
        await session.execute(
            text(
                await _with_status_changed_at(
                    session,
                    """
                SELECT id, deal_id, tenant_id, status, uploaded_at /*status_changed_at*/
                  FROM documents
                 WHERE id = :id AND deal_id = :deal_id AND tenant_id = :tenant
                """,
                )
            ),
            {"id": str(doc_id), "deal_id": str(deal_id), "tenant": str(tenant_id)},
        )
    ).first()
    if row is None:
        # FON-93 (2026-10-15): the lookup is scoped to the caller's tenant —
        # before, this route resolved no caller and any holder of the two
        # UUIDs could fire a paid extraction on another institution's file.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=await _document_not_found_detail(
                session, deal_id=deal_id, doc_id=doc_id, tenant_id=tenant_id
            ),
        )

    tenant_id = str(tenant_id)

    # FON-91 — a row still moving (younger than EXTRACTION_STUCK_MINUTES)
    # is refused with 409 so two pipelines never run on one document; an
    # older one has lost its task and the retry is accepted + audited.
    stuck_minutes = int(get_settings().EXTRACTION_STUCK_MINUTES)
    stuck_age = _refuse_if_still_processing(row._mapping, stuck_minutes=stuck_minutes)

    # #18 — an EXTRACTED / FAILED row is a re-extraction: always a fresh run
    # under the current pipeline (force), never a cache clone of itself.
    previous_status = str(row._mapping.get("status") or "").upper()
    re_extract = previous_status in _RE_EXTRACT_STATUSES
    run_force = bool(force) or re_extract

    # Mark the row as classifying immediately so the UI can pick up
    # the transition before the background task lands.
    stamp_sql, stamp_params = await _status_stamp(session)
    await session.execute(
        text(
            f"UPDATE documents SET status = :s{stamp_sql} "
            "WHERE id = :id AND tenant_id = :tenant"
        ),
        {
            "s": DOC_STATUS_CLASSIFYING,
            "id": str(doc_id),
            "tenant": tenant_id,
            **stamp_params,
        },
    )
    job_id = uuid4()
    if stuck_age is not None:
        await log_audit(
            session,
            tenant_id=tenant_id,
            action="document.retry_stuck",
            resource_type="document",
            resource_id=str(doc_id),
            deal_id=str(deal_id),
            severity="warning",
            metadata={
                "endpoint": "extract",
                "previous_status": str(row._mapping.get("status") or ""),
                "age_minutes": None if stuck_age != stuck_age else round(stuck_age, 1),
                "threshold_minutes": stuck_minutes,
                "job_id": str(job_id),
                "force": bool(run_force),
            },
            tags=["fon-91", "stuck"],
        )
    if re_extract:
        await _audit_re_extract_requested(
            session,
            auth=auth,
            tenant_id=tenant_id,
            deal_id=str(deal_id),
            doc_id=str(doc_id),
            endpoint="extract",
            previous_status=previous_status,
            job_id=str(job_id),
            force_requested=bool(force),
            force_effective=run_force,
        )
    await session.commit()

    logger.info(
        "stage CLASSIFYING: extraction_started doc=%s deal=%s tenant=%s job=%s "
        "force=%s previous_status=%s",
        doc_id,
        deal_id,
        tenant_id,
        job_id,
        run_force,
        row._mapping.get("status"),
    )
    background_tasks.add_task(
        _run_extraction_pipeline,
        deal_id=str(deal_id),
        doc_id=str(doc_id),
        tenant_id=tenant_id,
        force=run_force,
        job_id=str(job_id),
    )
    return ExtractionStartResponse(
        document_id=doc_id,
        job_id=str(job_id),
        status="extraction_started",
    )


# ─────────────────────────── extraction read ───────────────────────────


@router.get(
    "/{deal_id}/documents/{doc_id}/extraction",
    response_model=ExtractionResultResponse,
)
async def get_extraction(
    deal_id: UUID,
    doc_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_id)],
) -> ExtractionResultResponse:
    """Return the latest extraction result for a document.

    Sam 2026-06-30: the prior version didn't take tenant_id at all
    and both its queries missed the tenant predicate, which
    (a) lit up tenant_middleware with CRITICAL "cross-tenant leak
    risk" lines on every poll (heavy log noise — this endpoint
    fires per-doc per-poll), and (b) was a real defense gap:
    statistically near-zero with v4 UUIDs but a uuid-guess bypass
    existed. Both queries now carry `AND tenant_id = :tenant`.
    """
    doc_row = (
        await session.execute(
            text(
                """
                SELECT status, page_count, extraction_data
                  FROM documents
                 WHERE id = :id AND deal_id = :d AND tenant_id = :tenant
                """
            ),
            {"id": str(doc_id), "d": str(deal_id), "tenant": str(tenant_id)},
        )
    ).first()
    if doc_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=await _document_not_found_detail(
                session, deal_id=deal_id, doc_id=doc_id, tenant_id=tenant_id
            ),
        )
    doc_status = doc_row._mapping["status"]
    page_count_raw = doc_row._mapping.get("page_count")
    try:
        page_count_value: int | None = (
            int(page_count_raw) if page_count_raw is not None else None
        )
    except (TypeError, ValueError):
        page_count_value = None

    # Page text comes from the parser cache stashed at upload time —
    # citations need to deep-link to a page even before the LLM
    # Extractor has run, so we surface it whenever it exists.
    raw_extraction_data = doc_row._mapping.get("extraction_data")
    if isinstance(raw_extraction_data, str):
        try:
            extraction_data = json.loads(raw_extraction_data)
        except json.JSONDecodeError:
            extraction_data = None
    else:
        extraction_data = raw_extraction_data

    parsed_pages: dict[str, str] = {}
    for p in (extraction_data or {}).get("pages") or []:
        try:
            num = int(p.get("page_num", 0))
        except (TypeError, ValueError):
            continue
        if num < 1:
            continue
        page_text = p.get("text")
        if not isinstance(page_text, str) or not page_text.strip():
            continue
        parsed_pages[str(num)] = page_text

    extraction_row = (
        await session.execute(
            text(
                """
                SELECT id, fields, confidence_report, agent_version, created_at
                  FROM extraction_results
                 WHERE document_id = :id AND tenant_id = :tenant
                 ORDER BY created_at DESC
                 LIMIT 1
                """
            ),
            {"id": str(doc_id), "tenant": str(tenant_id)},
        )
    ).first()

    if extraction_row is None:
        return ExtractionResultResponse(
            document_id=doc_id,
            status=doc_status,
            parsed_pages=parsed_pages,
            page_count=page_count_value,
        )

    mapping = extraction_row._mapping
    fields_blob = mapping["fields"]
    if isinstance(fields_blob, str):
        fields_blob = json.loads(fields_blob) if fields_blob else []
    # Expand any terse rows ({fid,v,c,u}) to long form BEFORE validating
    # against ExtractionFieldOut (which is extra="forbid" and only knows
    # field_name/value/...). This was the ONE read site the July-2026
    # terse fix missed — with TERSE_OUTPUT_SCHEMA_ENABLED on, every new
    # doc's /extraction call 500'd here (live-verify 2026-07-10). The
    # shared accessor is a no-op on long-form rows, so this is safe with
    # the flag off too.
    from ..extraction.terse_schema import read_extraction_fields

    fields_blob = read_extraction_fields(fields_blob or [])
    fields = [ExtractionFieldOut.model_validate(f) for f in fields_blob]

    cr_blob = mapping["confidence_report"]
    if isinstance(cr_blob, str):
        cr_blob = json.loads(cr_blob) if cr_blob else None
    confidence_report = (
        ConfidenceReportOut.model_validate(cr_blob) if cr_blob else None
    )

    return ExtractionResultResponse(
        document_id=doc_id,
        status=doc_status,
        fields=fields,
        confidence_report=confidence_report,
        agent_version=mapping["agent_version"],
        created_at=_coerce_dt(mapping["created_at"]),
        parsed_pages=parsed_pages,
        page_count=page_count_value,
    )


# ─────────────────────── extraction error classifier ───────────────────


# User-facing copy for each error_kind. The web reads error_kind to pick
# a banner tone and CTA; this dict is the canonical source for the body
# text so we don't drift between server and client.
ERROR_KIND_MESSAGES: dict[str, str] = {
    "billing": (
        "Anthropic API credit balance is exhausted. Extractions are "
        "queued but cannot complete until the API key is topped up at "
        "console.anthropic.com → Billing."
    ),
    "auth": (
        "Anthropic API key is invalid or revoked. Update "
        "ANTHROPIC_API_KEY on the worker environment to resume "
        "extractions."
    ),
    "rate_limit": (
        "Anthropic rate-limit hit — extractions will retry "
        "automatically once the limit resets."
    ),
    "parse": (
        "The file couldn't be parsed (corrupt PDF, password-protected, "
        "or unsupported format). Re-upload or check the original file."
    ),
    # Sam QA Bug J (2026-06-30) — the extractor refused to run because
    # the routed doc_type contradicts the parsed content (e.g. routed
    # as T12 but the text is unambiguously STR Trend / CoStar). The
    # analyst's next step is to re-classify via the wizard and re-run.
    "structural_contradiction": (
        "The document was classified as a P&L but its content looks "
        "like an STR Trend / CoStar comp-set report. Re-classify the "
        "document type in the wizard (likely STR_TREND) and re-run "
        "extraction — running the wrong extractor would have hung for "
        "minutes without producing fields."
    ),
    # FON-91 — the extraction watchdog found the row parked in a
    # processing status past EXTRACTION_STUCK_MINUTES with no task alive.
    # The watchdog writes a message naming the stage + elapsed time; this
    # entry is the fallback copy and the classifier's answer to an
    # asyncio.TimeoutError bubbling out of the pipeline.
    "timeout": (
        "Extraction timed out — the job stopped reporting progress. "
        "Click Retry to re-run."
    ),
    # FON-91 — the worker shut down (redeploy) or the task was cancelled
    # mid-extraction. Nothing is wrong with the file.
    "cancelled": (
        "Extraction was interrupted by a worker restart before it "
        "finished. Nothing is wrong with the file — click Retry to re-run."
    ),
    "other": "Extraction failed. Check the worker logs for details.",
}


def _classify_extraction_error(exc: BaseException) -> tuple[str, str]:
    """Map an exception bubbling out of the extraction pipeline to a
    typed (error_kind, error_message) tuple the web UI can act on.

    The classifier walks both the exception itself and its ``__cause__``
    chain so an Anthropic API error wrapped by a higher-level
    BudgetExceeded / ValidationError still surfaces with the right
    kind. Falls back to ``other`` when no pattern matches.
    """
    cur: BaseException | None = exc
    text_blob = ""
    while cur is not None:
        text_blob += " " + repr(cur) + " " + str(cur)
        cur = cur.__cause__ or cur.__context__

    low = text_blob.lower()
    # Anthropic surfaces credit-balance as a 400 with a specific message.
    if (
        "credit balance is too low" in low
        or "credit balance too low" in low
        or "insufficient credit" in low
        or "budgetexceeded" in low
    ):
        kind = "billing"
    elif (
        "authentication" in low
        or "invalid x-api-key" in low
        or "invalid api key" in low
        or ("401" in low and "anthropic" in low)
    ):
        kind = "auth"
    elif (
        "rate_limit" in low
        or "rate limit" in low
        or "429" in low
    ):
        kind = "rate_limit"
    elif (
        "parseerror" in low
        or "could not parse" in low
        or "unsupported file extension" in low
    ):
        kind = "parse"
    elif isinstance(exc, asyncio.CancelledError) or "cancellederror" in low:
        kind = "cancelled"
    elif isinstance(exc, (asyncio.TimeoutError, TimeoutError)) or "timed out" in low:
        kind = "timeout"
    else:
        kind = "other"

    return kind, ERROR_KIND_MESSAGES[kind]


class FieldReviewBody(BaseModel):
    """FON-23 — one analyst action on a single extracted field."""

    model_config = ConfigDict(extra="forbid")

    field_name: str
    action: Literal["accept", "edit", "reject"]
    # Required only for ``edit`` — the corrected value.
    value: Any | None = None
    # FON-74 — required for ``edit``: the analyst's justification. A corrected
    # statement value IS engine input (it feeds the Year-1 basis), so the same
    # rule as every other override applies: no note, no save. Stored on the
    # field as ``review_note`` and in the audit row.
    note: str | None = Field(default=None, max_length=2000)


FIELD_EDIT_NOTE_REQUIRED = (
    "A justification is required to correct an extracted value — say why your "
    "number replaces the statement's."
)

FIELD_EDIT_NOT_A_FIGURE = (
    "This line is a figure: enter the full number as the statement states it "
    "(for example 9,496,407.22), not an abbreviation such as $10M. A percentage "
    "is entered as its ratio (0.832 for 83.2%)."
)

def _is_numeric_field(field: dict[str, Any]) -> bool:
    """W5 review I3 — see :func:`app.extraction.edited_figures.is_numeric_field`:
    the FIELD decides, not the value it holds now."""
    from ..extraction.edited_figures import is_numeric_field

    return is_numeric_field(field)


def _edited_figure(value: Any) -> float | None:
    """W5 (2026-11) — the corrected value of a numeric field, as a number
    (:func:`app.extraction.edited_figures.edited_figure`): a number or a plain
    written figure passes; "$10M", "83.2%" or a boolean is not a figure. Prod
    deal 7a9928e0 stored ``rooms_revenue = "$10M"``, no reader could use it,
    and the loader fell back to a prior-year line."""
    from ..extraction.edited_figures import edited_figure

    return edited_figure(value)


@router.patch(
    "/{deal_id}/documents/{doc_id}/fields",
    response_model=ExtractionResultResponse,
)
async def review_extraction_field(
    deal_id: UUID,
    doc_id: UUID,
    body: FieldReviewBody,
    session: Annotated[AsyncSession, Depends(get_session)],
    auth: Annotated[AuthContext, Depends(get_current_auth)],
) -> ExtractionResultResponse:
    """FON-23: accept / edit / reject a low-confidence extracted field.

    * ``accept`` — confirm the value as-is → confidence 1.0, ``reviewed="accepted"``.
    * ``edit``   — correct the value → value replaced, confidence 1.0, ``reviewed="edited"``.
    * ``reject`` — drop the field (a bad extraction).

    The confidence report is recomputed so an accepted/edited field leaves
    ``low_confidence_fields`` (moves to High Confidence) and downstream
    validation re-runs against the corrected value on the next engine run.
    Analyst-verified fields are marked ``reviewed`` so they're distinct from
    AI-high-confidence ones.
    """
    from ..audit import log_audit
    from ..extraction.terse_schema import read_extraction_fields

    tenant_id = auth.tenant_id

    row = (
        await session.execute(
            text(
                """
                SELECT er.id, er.fields, er.confidence_report,
                       er.catalog_version, d.status
                  FROM extraction_results er
                  JOIN documents d ON d.id = er.document_id
                 WHERE er.document_id = :doc
                   AND er.deal_id = :deal
                   AND er.tenant_id = :tenant
                   AND d.tenant_id = :tenant
                 ORDER BY er.created_at DESC
                 LIMIT 1
                """
            ),
            {"doc": str(doc_id), "deal": str(deal_id), "tenant": str(tenant_id)},
        )
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=await _extraction_not_found_detail(
                session, deal_id=deal_id, doc_id=doc_id, tenant_id=tenant_id
            ),
        )

    m = row._mapping
    raw_fields = m["fields"]
    if isinstance(raw_fields, str):
        try:
            raw_fields = json.loads(raw_fields)
        except json.JSONDecodeError:
            raw_fields = []
    # Expand terse → long-form so we mutate a stable, catalog-agnostic
    # shape; the terse WRITE path is gated off, so we persist long-form.
    fields = read_extraction_fields(raw_fields or [], m.get("catalog_version"))

    idx = next(
        (
            i
            for i, f in enumerate(fields)
            if isinstance(f, dict) and f.get("field_name") == body.field_name
        ),
        None,
    )
    if idx is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"field {body.field_name!r} not found on this extraction",
        )

    before_value = fields[idx].get("value")
    if body.action == "reject":
        fields.pop(idx)
    elif body.action == "accept":
        fields[idx]["confidence"] = 1.0
        fields[idx]["reviewed"] = "accepted"
    else:  # edit
        if body.value is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="edit requires a value",
            )
        review_note = (body.note or "").strip()
        if not review_note:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=FIELD_EDIT_NOTE_REQUIRED,
            )
        new_value = body.value
        if _is_numeric_field(fields[idx]):
            figure = _edited_figure(body.value)
            if figure is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=FIELD_EDIT_NOT_A_FIGURE,
                )
            new_value = figure
        fields[idx]["value"] = new_value
        fields[idx]["confidence"] = 1.0
        fields[idx]["reviewed"] = "edited"
        fields[idx]["review_note"] = review_note

    # Recompute the rolled-up confidence report (mirror the verification
    # promoter): a field at 1.0 drops out of low_confidence_fields.
    by_field_conf = {
        f["field_name"]: float(f.get("confidence", 0) or 0)
        for f in fields
        if f.get("field_name")
    }
    overall = (
        sum(by_field_conf.values()) / len(by_field_conf) if by_field_conf else 0.0
    )
    confidence_report = {
        "overall": overall,
        "by_field": by_field_conf,
        "low_confidence_fields": [n for n, c in by_field_conf.items() if c < 0.85],
        "requires_human_review": overall < 0.85 or not by_field_conf,
    }

    # An in-place rewrite of the extraction row — no timestamp records it,
    # so the deal read cache is told explicitly (services.read_cache).
    from ..services.read_cache import bump_generation

    bump_generation(tenant_id=tenant_id, deal_id=deal_id)
    await session.execute(
        text(
            """
            UPDATE extraction_results
               SET fields = :fields,
                   confidence_report = :cr
             WHERE id = :id
               AND deal_id = :deal
               AND tenant_id = :tenant
            """
        ),
        {
            "fields": json.dumps(fields),
            "cr": json.dumps(confidence_report),
            "id": str(m["id"]),
            "deal": str(deal_id),
            "tenant": str(tenant_id),
        },
    )
    try:
        await log_audit(
            session,
            tenant_id=str(tenant_id),
            actor_id=auth.user_id,
            actor_email=auth.email,
            action=f"extraction_field.{body.action}",
            resource_type="extraction_field",
            resource_id=str(doc_id),
            before={"field": body.field_name, "value": before_value},
            after=(
                {
                    "field": body.field_name,
                    "value": fields[idx]["value"],
                    **(
                        {"note": fields[idx].get("review_note")}
                        if body.action == "edit"
                        else {}
                    ),
                }
                if body.action != "reject"
                else {"field": body.field_name, "rejected": True}
            ),
        )
    except Exception:  # noqa: BLE001 — audit is best-effort
        logger.warning("review_extraction_field: audit log failed", exc_info=True)
    await session.commit()
    # Wave 5 — the corrected field moved this document's confidence report,
    # so the deal's AI Confidence rollup moves with it.
    await refresh_deal_ai_confidence_best_effort(
        session, deal_id=deal_id, tenant_id=tenant_id
    )

    logger.info(
        "review_extraction_field: %s %r on doc=%s (overall=%.3f)",
        body.action,
        body.field_name,
        doc_id,
        overall,
    )

    return ExtractionResultResponse(
        document_id=doc_id,
        status=m["status"],
        fields=[ExtractionFieldOut.model_validate(f) for f in fields],
        confidence_report=ConfidenceReportOut.model_validate(confidence_report),
    )


# ─────────────────────────── background runner ───────────────────────────


async def _run_extraction_pipeline(
    *,
    deal_id: str,
    doc_id: str,
    tenant_id: str,
    force: bool = False,
    job_id: str | None = None,
) -> None:
    """Drive the LangGraph runtime end-to-end up to the first HITL gate.

    FON-91: ``job_id`` (minted by the ``/extract`` route, or here when the
    upload auto-chain calls in) is published on ``_extraction_job_id`` so
    every stage log line carries it. The inner body marks the row FAILED
    on ANY exception — ``asyncio.CancelledError`` from a worker shutdown
    included — and this frame is the last-resort net for anything that
    still escapes.

    On any failure the document row is marked ``FAILED`` and the error
    is logged. The LLM step goes through the installed
    :class:`ExtractionBackend` (tests and evals install a canned one).
    ``force=True`` (the
    ``POST .../extract?force=true`` lever) skips the content-hash cache
    lookup and sibling-template reuse for this run only.

    Wave 4 reliability fix (Bug #2): every entrypoint into the LLM
    extraction fan-out passes through ``acquire_extractor_slot()`` so
    the process-wide cap (``EXTRACTOR_MAX_CONCURRENT_DOCS``, default 4)
    binds regardless of whether the caller is the auto-chain off
    upload or the standalone ``POST .../extract`` retry endpoint. Slot
    is released even when the body raises — ``async with`` guarantees
    cleanup on the exception path.
    """
    from ..services.extractor_throttle import acquire_extractor_slot

    job_token = _extraction_job_id.set(
        job_id or _extraction_job_id.get() or str(uuid4())
    )
    try:
        async with acquire_extractor_slot():
            await _run_extraction_pipeline_inner(
                deal_id=deal_id, doc_id=doc_id, tenant_id=tenant_id, force=force,
            )
    except BaseException as exc:  # noqa: BLE001 — mark, then re-raise
        await _fail_interrupted_document(
            doc_id=doc_id, tenant_id=tenant_id, exc=exc, stage="extraction"
        )
        raise
    finally:
        _extraction_job_id.reset(job_token)


#: Document types that have a DETERMINISTIC template extractor
#: (``extraction.template_extractors.try_template_extract`` dispatches on
#: these). A learned sibling cell-mapping must never pre-empt them: on
#: 2026-10-07 two STR monthly trend workbooks on a tester's deal were
#: served by ``template:sibling`` (32 fields, "Hotel 1/2/3" placeholder
#: names, no TTM block) instead of ``template:str_trend`` (74 fields),
#: which inflated the comp set to 22 hotels and blanked the TTM blend.
_TEMPLATE_HANDLED_DOC_TYPES: frozenset[str] = frozenset(
    {"STR", "STR_TREND", "STR_SEGMENTATION", "CBRE_HORIZONS", "PARTNERSHIP"}
)
# CAPEX is deliberately NOT in this set (FON-101). It has no deterministic
# template extractor — the LLM reads ``extraction_schemas/capex.md`` — so a
# learned same-template sibling mapping is as good here as it is for a P&L
# workbook. The ``doc_subtype`` an analyst tags a CAPEX file with (``pip`` /
# ``future`` / ``historic``) does not change this: sibling reuse copies the
# SOURCE document's field names (a workbook laid out like a PIP budget yields
# ``capex_plan.pip.*`` either way), and the engine-input loader gates on the
# reusing document's OWN stored subtype — a ``future`` or ``historic``
# document never feeds ``renovation_budget`` whatever namespace its rows carry
# (``services.renovation_budget.select_pip_candidate``). The only cost of a
# subtype mismatch is a mislabelled namespace on a reference-only document,
# which the Data Room shows and the analyst can re-extract with ``force``.


def _sibling_reuse_allowed(doc_type: str | None) -> bool:
    """False when ``doc_type`` is handled by a deterministic template, so
    sibling reuse is neither attempted for it nor learned from it."""
    return (doc_type or "").strip().upper() not in _TEMPLATE_HANDLED_DOC_TYPES


async def _run_extraction_pipeline_inner(
    *, deal_id: str, doc_id: str, tenant_id: str, force: bool = False
) -> None:
    """Inner body of ``_run_extraction_pipeline`` after the process-wide
    extractor-slot semaphore has been acquired. Split out so the slot
    wrapper stays tiny + so tests can exercise the cap by patching
    the wrapper without re-implementing the LangGraph driver.

    ``force`` bypasses BOTH zero-LLM short-circuits — the content-hash
    cache and sibling-template reuse — so the run takes the full
    router/template/LLM path; the quality passes and persistence below
    are unchanged, and the row's ``agent_version`` is whatever that path
    produced (never a cache clone).
    """
    current_tenant_id.set(str(tenant_id))  # FON-93 — see _run_parse_and_extract
    factory = get_session_factory()
    async with factory() as session:
        try:
            if force:
                logger.info(
                    "extraction FORCE: doc=%s deal=%s — bypassing the "
                    "content-hash cache and sibling-template reuse for this run",
                    doc_id,
                    deal_id,
                )
            stamp_sql, stamp_params = await _status_stamp(session)
            await session.execute(
                # tenant_id predicate keeps tenant_middleware / Sentry quiet
                # — see apps/worker/app/tenant_middleware.py.
                text(
                    f"UPDATE documents SET status = :s{stamp_sql} "
                    "WHERE id = :id AND tenant_id = :tenant"
                ),
                {
                    "s": DOC_STATUS_EXTRACTING,
                    "id": doc_id,
                    "tenant": str(tenant_id),
                    **stamp_params,
                },
            )
            await session.commit()
            logger.info(
                "stage EXTRACTING: doc=%s deal=%s tenant=%s job=%s force=%s",
                doc_id,
                deal_id,
                tenant_id,
                _job_tag(),
                force,
            )

            row = (
                await session.execute(
                    text(
                        # tenant-scope predicate required by tenant_middleware
                        "SELECT storage_key, filename, extraction_data, "
                        "user_provided_doc_type, fiscal_year, content_hash "
                        "FROM documents WHERE id = :id AND tenant_id = :tenant"
                    ),
                    {"id": doc_id, "tenant": str(tenant_id)},
                )
            ).first()
            if not row:
                raise RuntimeError(f"document {doc_id} vanished mid-extraction")
            storage_key = row._mapping["storage_key"]
            filename = row._mapping["filename"]
            content_hash = row._mapping.get("content_hash")
            raw_user_provided_doc_type = row._mapping.get(
                "user_provided_doc_type"
            )
            user_provided_doc_type: str | None = (
                raw_user_provided_doc_type.strip().upper()
                if isinstance(raw_user_provided_doc_type, str)
                and raw_user_provided_doc_type.strip()
                else None
            )
            # Wizard fiscal_year — used by the Wave 1 year-mismatch flag
            # below. NULL when the analyst skipped year-tagging.
            raw_user_fiscal_year = row._mapping.get("fiscal_year")
            try:
                user_fiscal_year: int | None = (
                    int(raw_user_fiscal_year)
                    if raw_user_fiscal_year is not None
                    else None
                )
            except (TypeError, ValueError):
                user_fiscal_year = None
            raw_extraction_data = row._mapping["extraction_data"]
            if isinstance(raw_extraction_data, str):
                try:
                    extraction_data = json.loads(raw_extraction_data)
                except json.JSONDecodeError:
                    extraction_data = None
            else:
                extraction_data = raw_extraction_data

            classified_doc_type: str | None = None
            cache_hit_source_id: str | None = None

            # ── Content-hash extraction cache (cost-opt) ───────────────
            # Before spending any LLM tokens, check whether the SAME
            # bytes have already been extracted on this tenant with the
            # current pipeline version. If so, clone the prior result
            # into a new extraction_results row for this doc and skip
            # the Router → Extractor → Normalizer → Verifier chain.
            #
            # Same-tenant only — the JOIN in ``_lookup_extraction_cache``
            # filters ``er.tenant_id = :tenant`` so a doc uploaded to
            # tenant A can never satisfy the lookup from tenant B.
            settings = get_settings()
            cached: dict[str, Any] | None = None
            if settings.EXTRACTION_CACHE_ENABLED and content_hash and not force:
                cached = await _lookup_extraction_cache(
                    session,
                    tenant_id=tenant_id,
                    content_hash=content_hash,
                )

            # Incident 2026-11-03 — end the read transaction NOW. Everything
            # below up to the persist is long and external (the extractor's
            # LLM graph: 15-60 min on a dense workbook; the quality passes'
            # raw-store fetch); a transaction left open here held an ACCESS
            # SHARE lock on ``documents`` and a pooled connection for all of
            # it, and a deploy's boot DDL queued the whole table behind it.
            # The backend gets a session FACTORY for its own short
            # transactions; the persist below autobegins a fresh one.
            await end_transaction_before_external_call(session)

            if cached is not None:
                cached_fields = cached["fields"]
                if isinstance(cached_fields, str):
                    cached_fields = (
                        json.loads(cached_fields) if cached_fields else []
                    )
                cached_cr = cached["confidence_report"]
                if isinstance(cached_cr, str):
                    cached_cr = json.loads(cached_cr) if cached_cr else {}
                # The cached rows may be TERSE (if the source doc was
                # extracted while TERSE_OUTPUT_SCHEMA_ENABLED was on). Every
                # downstream consumer — including the shared INSERT below
                # (which re-compresses when the flag is on) and the 0-field
                # guard — expects LONG-FORM. Expand through the shared
                # accessor so a terse-cached hit never zero-drops into a
                # FAILED doc. No-op on long-form rows (flag OFF).
                from ..extraction.terse_schema import read_extraction_fields

                fields = list(
                    read_extraction_fields(
                        list(cached_fields or []),
                        cached.get("catalog_version"),
                    )
                )
                # ConfidenceReportOut is Pydantic ``extra='forbid'`` so we
                # must not add breadcrumb keys here; the log line below
                # is the ops-visible audit surface for the clone (docs
                # can be joined back to the source via content_hash if
                # forensics ever needs the origin row).
                confidence = dict(cached_cr or {})
                agent_version = cached["agent_version"]
                # Recover the Router's original classification from the
                # cached agent_version string — format is
                # ``router:{route};extractor;pv=vN``. Post-extraction
                # override logic (structural recognizer, misclassified,
                # year-mismatch) runs deterministically over ``fields``
                # so it re-produces the SAME final doc_type without any
                # LLM call.
                # Recover the doc_type from the cached agent_version's dt:
                # segment. Legacy rows only carry the graph route in the
                # router: segment — reading THAT as the doc_type is what
                # stamped "EXTRACTOR" onto cloned docs — so when dt: is
                # absent or not a real DocType, fall back to the filename
                # guess instead of the route (FON-18 EXTRACTOR bug).
                from fondok_schemas import DocType as _DocType

                _cached_dt = _parse_doc_type_from_agent_version(agent_version)
                if _cached_dt and _cached_dt in {d.value for d in _DocType}:
                    classified_doc_type = _cached_dt
                else:
                    classified_doc_type = _guess_doc_type(filename)
                cache_hit_source_id = str(cached["id"])
                _record_cache_hit(tenant_id)
                logger.info(
                    "extraction cache HIT: doc=%s content_hash=%s "
                    "cloned_from=%s zero LLM cost",
                    doc_id,
                    content_hash,
                    cache_hit_source_id,
                )
            else:
                # C7 — the LLM extraction step, through the ONE injectable
                # backend (``current_extraction_backend``). Production runs
                # ``LLM_EXTRACTION_BACKEND`` (sibling-template reuse, then
                # the Router → Extractor graph); there is no env switch in
                # this module. Tests and the evals harness install a canned
                # backend from ``evals/mock_extraction.py``.
                (
                    fields,
                    confidence,
                    agent_version_base,
                    classified_doc_type,
                ) = await current_extraction_backend().extract(
                    ExtractionRequest(
                        session_factory=factory,
                        deal_id=deal_id,
                        tenant_id=tenant_id,
                        doc_id=doc_id,
                        storage_key=storage_key,
                        filename=filename,
                        extraction_data=extraction_data,
                        user_provided_doc_type=user_provided_doc_type,
                        force=force,
                    )
                )
                agent_version = _tag_agent_version(agent_version_base)
                _record_cache_miss(tenant_id)

            # FON-41 — P&L quality passes, BEFORE the row is persisted so
            # the Data Room, the Historicals grid and the engines all read
            # the reconciled values: (1) the deterministic Summary-sheet
            # reconciler, (2) the per-deal statement-plausibility critic.
            # Both are no-ops for OM / STR / market documents and
            # best-effort — a failure logs and leaves ``fields`` untouched.
            fields, confidence = await _apply_pnl_quality_passes(
                session,
                deal_id=deal_id,
                doc_id=doc_id,
                tenant_id=tenant_id,
                doc_type=classified_doc_type or user_provided_doc_type,
                fields=fields,
                confidence=confidence,
                extraction_data=extraction_data,
                storage_key=storage_key,
            )
            # FON-101 — CAPEX arithmetic check: the PIP total against the
            # sum of its scope items. Flags only (value and confidence
            # untouched); a no-op for every other doc type.
            fields, confidence = _apply_capex_quality_pass(
                doc_id=doc_id,
                doc_type=classified_doc_type or user_provided_doc_type,
                fields=fields,
                confidence=confidence,
            )
            # FON-116 — CoStar submarket series check: each printed YoY
            # change against its two levels. Keyed on the rows themselves,
            # not the tag (a CoStar report tagged STR_TREND still extracts
            # in the MARKET_STUDY lane). Flagged changes are capped at 0.5.
            fields, confidence = _apply_market_study_quality_pass(
                doc_id=doc_id,
                fields=fields,
                confidence=confidence,
            )

            ext_id = uuid4()
            # HOTFIX 2026-07-05: terse compression-on-write shipped
            # ungated in 4fa867b while every downstream consumer of
            # extraction_results.fields (get_extraction response
            # model, memo analyst, USALI scorer, QA overrides,
            # sibling-template learner) still reads long-form
            # field_name rows — new extractions 500'd the Validation
            # screen and silently produced zero fields everywhere
            # else. Gate the write behind a flag that defaults OFF
            # until every read path expands terse (or reads through
            # a shared expander). Zero terse rows existed in prod at
            # gate time, so no backfill needed.
            if get_settings().TERSE_OUTPUT_SCHEMA_ENABLED:
                from ..extraction.terse_schema import compress_extraction_result
                terse_fields, catalog_version = compress_extraction_result(fields)
            else:
                terse_fields, catalog_version = fields, None

            await session.execute(
                text(
                    """
                    INSERT INTO extraction_results (
                        id, document_id, deal_id, tenant_id,
                        fields, confidence_report, agent_version, catalog_version, created_at
                    ) VALUES (
                        :id, :doc, :deal, :tenant,
                        :fields, :cr, :ver, :cv, :created
                    )
                    """
                ),
                {
                    "id": str(ext_id),
                    "doc": doc_id,
                    "deal": deal_id,
                    "tenant": tenant_id,
                    "fields": json.dumps(terse_fields),
                    "cr": json.dumps(confidence),
                    "ver": agent_version,
                    "cv": catalog_version,
                    "created": _now(),
                },
            )
            # Sam QA 2026-05-13: a 0-field extraction is not a success.
            # Previously we marked the row EXTRACTED regardless of
            # field count; the UI then showed a green "Extracted" pill
            # and the right-panel fell back to mock KPIs ($385 ADR
            # etc.), making it look like extraction worked when it
            # hadn't. Now: zero fields → FAILED row with a typed
            # error_kind ("empty_envelope") merged into extraction_data
            # so the UI can surface the real reason.
            if not fields:
                # Differentiate "the parser couldn't get text" from "the
                # extractor ran on real text but found nothing matching
                # the schema." Sam QA 2026-05-30 surfaced both under the
                # same generic empty_envelope message which masked the
                # actionable distinction (a scanned PDF needs OCR
                # software; a misclassified xlsx needs reclassification).
                parsed_pages = (
                    extraction_data.get("pages", [])
                    if isinstance(extraction_data, dict) else []
                )
                total_chars = sum(
                    len(p.get("text", "") or "") for p in parsed_pages
                    if isinstance(p, dict)
                )
                # Bug J: surface the fail-fast structural-contradiction
                # path with its own error_kind so the analyst gets a
                # clear "re-classify this doc" CTA instead of the
                # generic "use Retry" message that's wrong here
                # (re-running with the same wrong doc_type would just
                # hit the same fail-fast guard).
                chunk_errors = (
                    (confidence or {}).get("chunk_errors") or []
                    if isinstance(confidence, dict) else []
                )
                contradiction_hit = any(
                    isinstance(e, str)
                    and e.startswith("structural_contradiction:")
                    for e in chunk_errors
                )
                # Sam QA 2026-06-30: when the Anthropic API key is
                # invalid/expired/revoked, every LLM call returns 401
                # and (after retries also 401) the extractor accepts
                # failure → 0 fields. Without this check we surface the
                # generic empty_envelope message which reads as "the
                # extractor returned no fields" — invisible that the
                # real problem is auth. Surface auth as its own
                # error_kind so the ops fix is obvious.
                auth_hit = any(
                    isinstance(e, str)
                    and (
                        "401" in e
                        or "invalid x-api-key" in e
                        or "authentication_error" in e
                        or "AuthenticationError" in e
                    )
                    for e in chunk_errors
                )
                if contradiction_hit:
                    kind = "structural_contradiction"
                    friendly = ERROR_KIND_MESSAGES[
                        "structural_contradiction"
                    ]
                elif auth_hit:
                    kind = "auth"
                    friendly = (
                        "Anthropic API key rejected (HTTP 401). The "
                        "extractor LLM couldn't authenticate, so no "
                        "fields could be extracted. Rotate the "
                        "ANTHROPIC_API_KEY environment variable on the "
                        "worker (Railway → Variables) and hit Retry on "
                        "this document — the raw bytes are still in S3 "
                        "and re-extraction will pick them up cleanly."
                    )
                elif total_chars < 100:
                    kind = "no_text"
                    friendly = (
                        "The parser couldn't extract any text from this "
                        "document — usually a scanned or image-only PDF "
                        "without an OCR layer. Run the file through an "
                        "OCR tool (Adobe Acrobat, ABBYY, or Tesseract) "
                        "and re-upload, or upload the source spreadsheet "
                        "instead of a screenshot."
                    )
                else:
                    kind = "empty_envelope"
                    friendly = (
                        "The extractor ran on real text but emitted no "
                        "grounded fields. The document may be classified "
                        "as the wrong type (e.g. a room-types lookup "
                        "table classified as T12), or the LLM hit a "
                        "structured-output edge case. Use Retry to "
                        "re-run, or check the assigned doc type matches "
                        "the content."
                    )
                logger.warning(
                    "extraction: doc=%s deal=%s produced 0 fields "
                    "(parsed_chars=%d) — marking FAILED with error_kind=%s",
                    doc_id,
                    deal_id,
                    total_chars,
                    kind,
                )
                # Merge error info into existing extraction_data so the
                # parse-stage payload (parser/total_pages/pages) stays
                # intact for forensics.
                existing_data: dict[str, Any] = {}
                if isinstance(extraction_data, dict):
                    existing_data = dict(extraction_data)
                existing_data["error_kind"] = kind
                existing_data["error_message"] = friendly
                stamp_sql, stamp_params = await _status_stamp(session)
                await session.execute(
                    # tenant_id predicate keeps tenant_middleware / Sentry
                    # quiet — see apps/worker/app/tenant_middleware.py.
                    text(
                        f"UPDATE documents SET status = :s{stamp_sql}, "
                        "extraction_data = :d "
                        "WHERE id = :id AND tenant_id = :tenant"
                    ),
                    {
                        "s": DOC_STATUS_FAILED,
                        "d": json.dumps(existing_data),
                        "id": doc_id,
                        "tenant": str(tenant_id),
                        **stamp_params,
                    },
                )
                await session.commit()
                logger.warning(
                    "stage FAILED: doc=%s job=%s error_kind=%s (0 fields)",
                    doc_id,
                    _job_tag(),
                    kind,
                )
                # A re-extraction that failed takes this document out of the
                # deal's AI Confidence rollup (it counts EXTRACTED docs only).
                await refresh_deal_ai_confidence_best_effort(
                    session, deal_id=deal_id, tenant_id=tenant_id
                )
            else:
                # Persist the Router agent's classification back to the
                # documents row when it differs from the filename-heuristic
                # ``doc_type`` set at upload. The downstream
                # ``_load_critic_inputs`` filters on
                # ``doc_type IN ('T12','PNL','PNL_MONTHLY','PNL_YTD')``
                # — without this update an OM that was filename-classified as
                # T12 would have its broker_proforma fields silently bucketed
                # as actuals (Sam QA #10 root cause).
                #
                # Then: narrow PNL/T12 → PNL_MONTHLY / PNL_YTD / T12
                # based on `p_and_l_usali.period_type` from the
                # extraction. The Router only sees filename + ~2k chars,
                # so it can't reliably distinguish a single month from
                # a full T-12 — but the Extractor pulls the period_type
                # off the table itself. Rani's QA flagged a May 2024
                # monthly P&L being treated as a T-12.
                # Phase 2 (post-extraction) refinement — narrow the
                # P&L family from the extracted period_type, apply the
                # Bug H / Bug J structural overrides, and resolve the
                # misclassification banner. See
                # ``refine_doc_type_post_extraction``.
                refinement = refine_doc_type_post_extraction(
                    classified_doc_type=classified_doc_type,
                    route=None,
                    fields=fields,
                    user_provided_doc_type=user_provided_doc_type,
                    doc_id=doc_id,
                )
                refined_doc_type = refinement.doc_type
                classified_doc_type = refinement.classified_doc_type
                # Completion wins over a failure recorded while this job ran
                # (watchdog timeout) or left by an earlier attempt.
                await _settle_failure_state_on_completion(
                    session, doc_id=doc_id, deal_id=deal_id, tenant_id=tenant_id
                )
                structural_pnl_score = refinement.structural_pnl_score
                misclassified_flag = refinement.misclassified
                normalized_ai = refinement.normalized_ai
                router_overridden_original = (
                    refinement.router_overridden_original
                )

                # Wave 1 year-mismatch (B4). When the analyst pinned a
                # ``fiscal_year`` AND the Extractor pulled a
                # ``p_and_l_usali.period_ending`` whose year disagrees,
                # surface a YearMismatchBanner. Use the existing
                # ``coverage_audit._extract_period_ending`` helper so we
                # parse the date with the same conventions as every
                # other consumer.
                #
                # Sam QA Bug #4 (June 2026): ALWAYS derive
                # ``extracted_period_year`` when the Extractor surfaced
                # a ``period_ending`` — not just when the user pinned a
                # ``fiscal_year``. Downstream consumers
                # (Broker Questions multi-year detection,
                # HistoricalVarianceEngine year-mapping, document
                # coverage audit) all read this column to decide
                # whether they can compare apples-to-apples across
                # documents; gating it on user_fiscal_year leaves it
                # NULL for the common case where the analyst skipped
                # the year prompt, breaking those features silently.
                from ..services.coverage_audit import _extract_period_ending

                extracted_period_year: int | None = None
                period_end = _extract_period_ending(fields)
                if period_end is not None:
                    extracted_period_year = period_end.year
                year_mismatch_flag = bool(
                    user_fiscal_year is not None
                    and extracted_period_year is not None
                    and extracted_period_year != user_fiscal_year
                )

                if misclassified_flag:
                    # Keep ``doc_type`` = user's tag, flip the flag.
                    # ``year_mismatch`` / ``extracted_period_year`` are
                    # updated regardless of the misclassification branch
                    # so the banner stays accurate even if the analyst
                    # ignores the doc-type mismatch.
                    #
                    # Sam QA Bug #2 v2: also persist
                    # ``ai_proposed_doc_type`` = the Router's read
                    # (normalized_ai). The banner reads this column
                    # for ``aiLabel`` — without it both sides resolved
                    # from ``doc_type`` and rendered "T-12 vs T-12".
                    stamp_sql, stamp_params = await _status_stamp(session)
                    await session.execute(
                        # tenant_id predicate keeps tenant_middleware / Sentry
                        # quiet — see apps/worker/app/tenant_middleware.py.
                        text(
                            "UPDATE documents "
                            f"SET status = :s{stamp_sql}, misclassified = :m, "
                            "ai_proposed_doc_type = :apdt, "
                            "year_mismatch = :ym, "
                            "extracted_period_year = :epy, "
                            "structural_pnl_score = :sps "
                            "WHERE id = :id AND tenant_id = :tenant"
                        ),
                        {
                            **stamp_params,
                            "s": DOC_STATUS_EXTRACTED,
                            # asyncpg rejects int for BOOLEAN — Sam
                            # caught this at INSERT (commit 6e1ad56)
                            # but the extraction UPDATEs had the same
                            # bug, silently failing every doc after
                            # upload survived.
                            "m": True,
                            "apdt": normalized_ai,
                            "ym": bool(year_mismatch_flag),
                            "epy": extracted_period_year,
                            "sps": structural_pnl_score,
                            "id": doc_id,
                            "tenant": str(tenant_id),
                        },
                    )
                    logger.info(
                        "extraction: doc=%s misclassified — user said %s, "
                        "router said %s (keeping user tag); "
                        "structural_pnl_score=%.2f",
                        doc_id,
                        user_provided_doc_type,
                        normalized_ai,
                        structural_pnl_score,
                    )
                elif refined_doc_type:
                    # No conflict — clear the AI proposal column so a
                    # PREVIOUSLY-misclassified row that's been re-run
                    # doesn't leave a stale value behind.
                    #
                    # Bug H exception: when the structural recognizer
                    # overrode the Router's non-financial classification
                    # to a P&L lane, preserve the Router's ORIGINAL call
                    # on ``ai_proposed_doc_type`` so Sam's banner can
                    # surface "Router said PROPERTY_INFO, we overrode
                    # to T12" — silent rewrites are explicitly not
                    # acceptable per the locked product decision.
                    stamp_sql, stamp_params = await _status_stamp(session)
                    await session.execute(
                        # tenant_id predicate keeps tenant_middleware / Sentry
                        # quiet — see apps/worker/app/tenant_middleware.py.
                        text(
                            f"UPDATE documents SET status = :s{stamp_sql}, doc_type = :dt, "
                            "misclassified = :m, "
                            "ai_proposed_doc_type = :apdt, "
                            "year_mismatch = :ym, "
                            "extracted_period_year = :epy, "
                            "structural_pnl_score = :sps "
                            "WHERE id = :id AND tenant_id = :tenant"
                        ),
                        {
                            **stamp_params,
                            "s": DOC_STATUS_EXTRACTED,
                            "dt": refined_doc_type,
                            "m": False,
                            "apdt": router_overridden_original,
                            "ym": bool(year_mismatch_flag),
                            "epy": extracted_period_year,
                            "sps": structural_pnl_score,
                            "id": doc_id,
                            "tenant": str(tenant_id),
                        },
                    )
                else:
                    stamp_sql, stamp_params = await _status_stamp(session)
                    await session.execute(
                        # tenant_id predicate keeps tenant_middleware / Sentry
                        # quiet — see apps/worker/app/tenant_middleware.py.
                        text(
                            f"UPDATE documents SET status = :s{stamp_sql}, "
                            "misclassified = :m, "
                            "ai_proposed_doc_type = NULL, "
                            "year_mismatch = :ym, "
                            "extracted_period_year = :epy, "
                            "structural_pnl_score = :sps "
                            "WHERE id = :id AND tenant_id = :tenant"
                        ),
                        {
                            **stamp_params,
                            "s": DOC_STATUS_EXTRACTED,
                            "m": False,
                            "ym": bool(year_mismatch_flag),
                            "epy": extracted_period_year,
                            "sps": structural_pnl_score,
                            "id": doc_id,
                            "tenant": str(tenant_id),
                        },
                    )
                await session.commit()
                logger.info(
                    "stage EXTRACTED: doc=%s deal=%s job=%s fields=%d agent_version=%s",
                    doc_id,
                    deal_id,
                    _job_tag(),
                    len(fields or []),
                    agent_version,
                )

            # Path-independent doc-type reconciliation (QA Harbor Palms).
            # A fresh re-upload cache-hit / template path can leave doc_type
            # un-refined — the deployed annual->PNL fix proved correct in
            # isolation yet the persisted row stayed T12. Re-derive the
            # doc_type from the SAME period_type in the fields we just
            # persisted, so an annual P&L lands as PNL and a trailing-twelve
            # as T12 no matter which extraction path ran. Idempotent and
            # best-effort — never blocks completion.
            try:
                _cur = (
                    await session.execute(
                        text(
                            "SELECT doc_type FROM documents "
                            "WHERE id = :id AND tenant_id = :tenant"
                        ),
                        {"id": doc_id, "tenant": str(tenant_id)},
                    )
                ).first()
                _cur_dt = _cur._mapping["doc_type"] if _cur else None
                _reconciled = _refine_pnl_doc_type(_cur_dt, fields)
                if _reconciled and _reconciled != _cur_dt:
                    await session.execute(
                        text(
                            "UPDATE documents SET doc_type = :dt "
                            "WHERE id = :id AND tenant_id = :tenant"
                        ),
                        {"dt": _reconciled, "id": doc_id, "tenant": str(tenant_id)},
                    )
                    await session.commit()
                    logger.info(
                        "doc-type reconciled: doc=%s %s -> %s (from period_type)",
                        doc_id,
                        _cur_dt,
                        _reconciled,
                    )
                    classified_doc_type = _reconciled
            except Exception:  # noqa: BLE001 — reconciliation is best-effort
                logger.warning(
                    "doc-type reconciliation failed for doc=%s", doc_id, exc_info=True
                )

            logger.info(
                "extraction complete: doc=%s deal=%s fields=%d doc_type=%s",
                doc_id,
                deal_id,
                len(fields),
                classified_doc_type,
            )

            # Source-of-truth hierarchy (May 7 scope): documents >
            # wizard — but ONLY for documents that describe the subject
            # property (FON-84). A CoStar / STR market report also emits
            # a ``property_overview`` block, and on two tester deals it
            # described a COMP hotel ("Rosewood The Raleigh", 60 keys)
            # and silently rewrote the deal's keys / brand / city. The
            # sync is therefore gated on ``classified_doc_type``: only
            # OM / T12 / PNL-family / ROOM_MIX / PROPERTY_INFO may write,
            # the OM alone may overwrite ``keys``, ``brand`` is
            # fill-if-empty (the analyst's wizard brand is the PROPOSED
            # brand), and ``city`` is fill-if-empty from the OM's
            # submarket / location only. Every applied change is written
            # to audit_log with doc_type + mode for provenance.
            await _sync_deal_metadata_from_extraction(
                session,
                deal_id=deal_id,
                tenant_id=tenant_id,
                fields=fields,
                doc_type=classified_doc_type,
                doc_id=doc_id,
            )

            # Chain-of-verification — re-read each cited number against the
            # parser cache. Best-effort; never blocks completion.
            await _persist_verification_report(
                session,
                deal_id=deal_id,
                tenant_id=tenant_id,
                doc_id=doc_id,
                fields=fields,
                extraction_data=extraction_data,
                attempt_id=str(ext_id),
            )

            # Wave 5 — the deal's AI Confidence is this rollup, persisted now
            # that the extraction (and its verifier-adjusted confidence) has
            # landed. Best-effort; never blocks completion.
            await refresh_deal_ai_confidence_best_effort(
                session, deal_id=deal_id, tenant_id=tenant_id
            )

            # Cross-field critic pass — looks for narrative issues spanning
            # multiple fields (coastal insurance, NOI vs OpEx divergence,
            # etc.). Best-effort; never blocks completion.
            await _persist_critic_report(
                session,
                deal_id=deal_id,
                tenant_id=tenant_id,
                doc_id=doc_id,
                attempt_id=str(ext_id),
            )

            # USALI compliance scoring (ROADMAP #3) — run the 66-rule
            # catalog against this document's extracted fields and
            # persist the score + deviations back onto the documents
            # row. Only P&L-family uploads get scored; OMs/STRs/etc.
            # don't carry the canonical P&L fields the rules check.
            # Best-effort: a failure here never blocks completion.
            scoring_doc_type = (
                refined_doc_type if "refined_doc_type" in locals()
                else (classified_doc_type or "")
            )
            await _persist_usali_score(
                session,
                deal_id=deal_id,
                doc_id=doc_id,
                tenant_id=tenant_id,
                doc_type=scoring_doc_type or "",
                fields=fields,
                attempt_id=str(ext_id),
            )

            # Phase 2.2 — give the document an as-of date. Runs for
            # EVERY doc type (unlike USALI scoring, which is P&L-only):
            # an OM, an STR Trend and a CBRE Horizons report all need
            # placing in time. Derived from what the document STATES;
            # a document that states nothing stays undated rather than
            # getting a guessed date. Best-effort — never blocks
            # completion.
            await _persist_report_as_of(
                session,
                deal_id=deal_id,
                doc_id=doc_id,
                tenant_id=tenant_id,
                doc_type=scoring_doc_type or classified_doc_type or "",
                fields=fields,
                attempt_id=str(ext_id),
            )
        except asyncio.CancelledError:
            # FON-91 — worker shutdown (redeploy) or task cancellation.
            # CancelledError is a BaseException so the ``except Exception``
            # below never saw it and the row stayed EXTRACTING forever.
            # Release this session's transaction first (SQLite would
            # otherwise hold the write lock against the fresh session),
            # record the failure, then re-raise so cancellation completes.
            logger.warning(
                "extraction CANCELLED: doc=%s deal=%s job=%s — marking FAILED",
                doc_id,
                deal_id,
                _job_tag(),
            )
            with contextlib.suppress(Exception):
                await session.rollback()
            await _mark_document_failed(
                doc_id=doc_id,
                tenant_id=tenant_id,
                error_kind="cancelled",
                error_message=ERROR_KIND_MESSAGES["cancelled"],
                error_raw="asyncio.CancelledError",
                expected_statuses=DOC_PROCESSING_STATUSES,
            )
            raise
        except Exception as exc:
            logger.exception(
                "extraction failed: doc=%s job=%s — %s", doc_id, _job_tag(), exc
            )
            kind, friendly = _classify_extraction_error(exc)
            try:
                from ..alerting import report_alert

                report_alert(
                    severity="warning",
                    title="Extraction failure",
                    deal_id=deal_id,
                    stage="extraction",
                    exc=exc,
                    extra={"doc_id": doc_id, "doc_type": scoring_doc_type or "", "error_kind": kind},
                )
            except Exception:
                pass
            # FON-91 — write the failure from a FRESH session. When ``exc``
            # was a DB error this session is poisoned and the old
            # same-session UPDATE failed too ("failed to record FAILED
            # status"), leaving the row EXTRACTING with no task behind it.
            # The parse-stage payload (parser/total_pages/pages) is merged,
            # not replaced, so forensics keep working.
            with contextlib.suppress(Exception):
                await session.rollback()
            await _mark_document_failed(
                doc_id=doc_id,
                tenant_id=tenant_id,
                error_kind=kind,
                error_message=friendly,
                error_raw=str(exc)[:500],
            )
        except BaseException as exc:  # noqa: BLE001 — KeyboardInterrupt / SystemExit
            with contextlib.suppress(Exception):
                await session.rollback()
            await _fail_interrupted_document(
                doc_id=doc_id, tenant_id=tenant_id, exc=exc, stage="extraction"
            )
            raise


# Pages per extraction chunk. Cost-opt pass U (2026-07): the default +
# per-doc-type overrides live on ``Settings`` (see
# ``EXTRACTOR_CHUNK_PAGES_DEFAULT`` / ``EXTRACTOR_CHUNK_PAGES_BY_DOCTYPE``)
# so operators can tune without a code change. Historical default was a
# uniform 5 pages / chunk — a 45-page OM → 9 chunks, a 3-page T-12 → 1
# chunk. The bench in ``scripts/bench_chunk_size.py`` measures
# tokens × wall-time × USALI score across candidate sizes so shifts
# aren't guesses.
def _resolve_chunk_pages(doc_type: str | None) -> int:
    """Return the configured page-per-chunk size for ``doc_type``.

    Looks up the per-doc-type override first, falls back to the global
    default. Kept as a small helper (rather than inline) so the bench
    script + the unit test can exercise the same lookup as production.
    """
    settings = get_settings()
    default = int(settings.EXTRACTOR_CHUNK_PAGES_DEFAULT)
    if not doc_type:
        return default
    overrides = settings.EXTRACTOR_CHUNK_PAGES_BY_DOCTYPE or {}
    try:
        size = int(overrides.get(str(doc_type), default))
    except (TypeError, ValueError):
        size = default
    # Guard against a bad env override slipping past pydantic (e.g. a
    # JSON value that decoded to 0). Any non-positive size collapses
    # to the default so the extractor never hits an infinite loop.
    return size if size > 0 else default


def _build_extractor_chunks(
    *,
    pages: list[dict[str, Any]],
    doc_id: str,
    filename: str,
    doc_type: str,
    make_doc: Any,
    chunk_pages: int | None = None,
) -> list[Any]:
    """Split a parsed document's pages into per-doc-type-sized chunks.

    All chunks share the same ``document_id`` / ``filename`` /
    ``doc_type`` — they're the same source document, just sliced so the
    extractor can fan out concurrently. ``make_doc`` is the
    ``ExtractorDocument`` constructor passed in to avoid a module-level
    import cycle. ``chunk_pages`` lets a caller (e.g. the benchmark
    harness) force a size; when ``None`` (production path) the size is
    resolved from settings via ``_resolve_chunk_pages(doc_type)``.
    Returns at least one chunk even for an empty document so the
    extractor still runs (and reports 0 fields honestly).
    """
    if chunk_pages is None:
        chunk_pages = _resolve_chunk_pages(doc_type)

    if not pages:
        return [
            make_doc(
                document_id=doc_id,
                filename=filename,
                doc_type=doc_type,
                content=f"(empty document: {filename})",
                source_pages=[],
            )
        ]

    chunks: list[Any] = []
    for start in range(0, len(pages), chunk_pages):
        batch = pages[start : start + chunk_pages]
        content = "\n\n".join(
            f"[Page {p.get('page_num', start + i + 1)}]\n{p.get('text', '')}".strip()
            for i, p in enumerate(batch)
        )
        source_pages = [
            int(p.get("page_num", start + i + 1)) for i, p in enumerate(batch)
        ]
        chunks.append(
            make_doc(
                document_id=doc_id,
                filename=filename,
                doc_type=doc_type,
                content=content or f"(empty page range: {filename})",
                source_pages=source_pages,
            )
        )
    return chunks


# ─────────────────────── Structural pre-filter (cost-opt pass S) ─────────
#
# The extractor is charged per-chunk. On a 26-sheet STR Trend xlsx, 20+
# sheets are Cover / Help / Glossary / Notes / SetUp / Instructions —
# none of them carry a P&L line, an STR index, or a dollar figure.
# The extractor confidently returns empty_envelope on each at ~$0.10-
# $0.30 apiece. This filter drops those chunks BEFORE the Sonnet call.
#
# Design constraints:
#   1. Never drop the last chunk. Zero-chunk extractions crash downstream
#      (the merger assumes ≥1 doc). Fall back to keeping the highest-
#      scoring chunk when every chunk fails the signal gate.
#   2. Prose-heavy docs (OM / MARKET_STUDY / SURVEYS) OPT OUT entirely.
#      A 45-page OM has legitimately low-signal pages (broker headshot,
#      table of contents, disclosure boilerplate) that STILL matter for
#      context — e.g. sponsor / brand / location surface only on those
#      pages. Filtering there = data loss.
#   3. Doc types where the extractor's schema is narrow (T12, PNL*,
#      STR*, CBRE_HORIZONS, PNL_BENCHMARK, PORTFOLIO_PNL) use the strict
#      gate — no dollar/P&L/STR signal = drop.
#   4. Light gate (PROPERTY_INFO / ROOM_MIX): keep any chunk with tabular
#      signals (looks like a grid) even if no dollar values — those doc
#      types carry things like room counts / floor plates that aren't
#      currency-shaped.


# Doc types where the filter is disabled entirely. Prose-heavy — every
# chunk potentially matters (broker narrative, market context, etc.).
_PREFILTER_SKIP_DOC_TYPES: frozenset[str] = frozenset({
    "OM",
    "MARKET_STUDY",
    "SURVEYS",
    "LEASES",
    "CONTRACT",
    "INSURANCE",
    "PROPERTY_TAX",
    "CAPEX",
    # A partnership / JV operating agreement is prose-heavy legal text —
    # the equity split, preferred return, and promote waterfall live in
    # defined-term paragraphs, not a dollar-dense grid. The strict signal
    # gate (which keys off currency / P&L / STR vocab) would drop the very
    # pages that carry the terms, so treat it like LEASES / CONTRACT and
    # keep every chunk. FON-66 Part B (prose partnership extraction).
    "PARTNERSHIP",
})

# Doc types where the strict gate applies — tabular, narrow schema, low-
# signal sheets are safe to drop.
_PREFILTER_STRICT_DOC_TYPES: frozenset[str] = frozenset({
    "T12",
    "PNL",
    "PNL_MONTHLY",
    "PNL_YTD",
    "PNL_BENCHMARK",
    "PORTFOLIO_PNL",
    "STR",
    "STR_TREND",
    "STR_SEGMENTATION",
    "CBRE_HORIZONS",
    "RENT_ROLL",
})

# Doc types where a lighter filter applies — keep any chunk with tabular
# (grid-shaped) content even if no dollar / P&L vocab appears.
_PREFILTER_LIGHT_DOC_TYPES: frozenset[str] = frozenset({
    "PROPERTY_INFO",
    "ROOM_MIX",
})

# Any chunk whose content is shorter than this after stripping the
# ``[Page N]`` / whitespace / tab-delimiter noise is a candidate for
# dropping (subject to signal gates). Anything above this floor is
# probably at least a partial data table and worth keeping.
_MIN_MEANINGFUL_CHARS = 200

# Currency / dollar detector — catches "$1,234,567", "1,234,567.89 USD",
# "$4.2M", etc. Used by both the strict and light gates.
_CURRENCY_RE = __import__("re").compile(
    r"(\$\s*[\d,]+(?:\.\d+)?(?:\s*[KMB])?"
    r"|\b\d{1,3}(?:,\d{3})+(?:\.\d+)?\b"
    r"|\b\d+(?:\.\d+)?\s*(?:USD|usd|dollars?)\b)",
)

# Boilerplate-y content that shows up on Cover / Help / Notes / SetUp
# tabs and adds char-count without adding signal. We strip it out
# before comparing against ``_MIN_MEANINGFUL_CHARS`` so a "Help" tab
# with 400 chars of instruction text still trips the drop threshold.
_BOILERPLATE_RE = __import__("re").compile(
    r"(?im)^\s*(?:"
    r"cover(?:\s*sheet)?|"
    r"table\s+of\s+contents|"
    r"instructions?|"
    r"how\s+to\s+use|"
    r"read\s+me|"
    r"notes?|"
    r"disclaimer|"
    r"about\s+this\s+(?:report|workbook|template)|"
    r"help|"
    r"glossary|"
    r"legend|"
    r"definitions?|"
    r"assumptions?|"
    r"set[\s_-]?up|"
    r"index"
    r")\b.*$",
)


def _extract_sheet_names(pages: list[dict[str, Any]]) -> list[str]:
    """Pull ``metadata.sheet_name`` out of each parsed page.

    Returns an empty string in position ``i`` when the source is a PDF /
    docx / other non-workbook format that doesn't carry sheet names.
    """
    out: list[str] = []
    for p in pages:
        meta = p.get("metadata") if isinstance(p, dict) else None
        name = ""
        if isinstance(meta, dict):
            sn = meta.get("sheet_name")
            if isinstance(sn, str):
                name = sn
        out.append(name)
    return out


def _chunk_signal_score(
    *,
    content: str,
    doc_type: str,
) -> tuple[int, str]:
    """Rate a chunk's signal density on a small integer scale.

    Returns ``(score, reason)`` where ``score`` is 0..N (higher =
    stronger signal) and ``reason`` is a compact human-readable
    breakdown for the drop-log. The scoring rubric is intentionally
    simple / conservative:

    * +3 for any P&L text-marker hit
    * +3 for any STR text-marker hit
    * +2 for a currency / dollar figure
    * +2 for tabular-shape signal (≥ 3 tab-delimited rows) — this is the
      "meaningful signal" gate for the light doc types (ROOM_MIX,
      PROPERTY_INFO), which don't carry dollars but do carry grids.
    * +1 for meaningful (non-boilerplate) content ≥ 200 chars — weakest
      signal; alone this does NOT rescue a chunk under the light gate,
      because a Help tab's instructional prose passes the char floor
      while carrying no data.

    A chunk with score 0 in strict mode is a drop candidate. The light
    gate (used for ROOM_MIX / PROPERTY_INFO) requires score >= 2, so
    tabular structure or currency alone survives but instructional
    boilerplate does not.
    """
    # Lazy import to avoid a module-load-order cycle.
    from ..services.structural_recognizer import (
        _PNL_TEXT_MARKERS,
        _STR_TEXT_MARKERS,
    )

    if not isinstance(content, str):
        return 0, "non-string content"

    score = 0
    hits: list[str] = []

    # P&L vocabulary — rooms revenue, F&B, GOP, NOI, EBITDA, etc.
    pnl_hits = sum(1 for rx in _PNL_TEXT_MARKERS if rx.search(content))
    if pnl_hits:
        score += 3
        hits.append(f"pnl={pnl_hits}")

    # STR / CoStar vocabulary — MPI, ARI, RGI, comp set, penetration index.
    str_hits = sum(1 for rx in _STR_TEXT_MARKERS if rx.search(content))
    if str_hits:
        score += 3
        hits.append(f"str={str_hits}")

    # Currency / dollar figures.
    currency_hits = len(_CURRENCY_RE.findall(content))
    if currency_hits >= 1:
        score += 2
        hits.append(f"$={currency_hits}")

    # Tabular-shape signal — parser emits sheet rows as tab-separated,
    # PDF tables also normalize to whitespace-delimited grids. Count
    # lines that look grid-shaped (≥ 3 whitespace-separated columns).
    tabular_lines = 0
    for line in content.splitlines():
        if "\t" in line:
            if line.count("\t") >= 2:
                tabular_lines += 1
        elif len(line.split()) >= 4 and any(c.isdigit() for c in line):
            tabular_lines += 1
        if tabular_lines >= 3:
            break
    if tabular_lines >= 3:
        score += 2
        hits.append(f"grid={tabular_lines}+")

    # Non-boilerplate character count. Strip common instructional
    # patterns first so a "Help" tab with 400 chars of instructions
    # doesn't accidentally score as "meaningful".
    stripped = _BOILERPLATE_RE.sub("", content)
    meaningful_chars = len(stripped.strip())
    if meaningful_chars >= _MIN_MEANINGFUL_CHARS:
        score += 1
        hits.append(f"chars={meaningful_chars}")

    reason = ",".join(hits) if hits else "none"
    return score, reason


def _filter_chunks_by_signal(
    *,
    chunks: list[Any],
    pages: list[dict[str, Any]],
    doc_type: str,
    doc_id: str,
    filename: str,
) -> list[Any]:
    """Drop low-signal chunks before we spend Sonnet tokens on them.

    Doc-type aware:

    * Prose-heavy types (OM / MARKET_STUDY / …): filter DISABLED — every
      chunk is kept regardless of signal density. Prose docs have low-
      signal pages (broker narrative, sponsor bio, TOC) that still
      carry entities the Extractor needs (property name, keys, sponsor).
    * Tabular types (T12 / PNL* / STR* / CBRE_HORIZONS / …): strict
      gate — a chunk with zero P&L / STR / currency hits AND fewer than
      ``_MIN_MEANINGFUL_CHARS`` of non-boilerplate content is dropped.
    * Light types (PROPERTY_INFO / ROOM_MIX): a chunk needs either
      tabular shape OR meaningful non-boilerplate content to survive.

    Safety: at least one chunk is always returned. If EVERY chunk fails
    the gate (pathological case — full workbook is boilerplate), the
    highest-scoring chunk is kept anyway so the extractor still runs
    and honestly reports 0 fields.

    Every drop is logged with the chunk's sheet name(s) + page range +
    reason so an operator can audit the filter after the fact.
    """
    settings = get_settings()
    if not settings.STRUCTURAL_PREFILTER_ENABLED:
        return chunks
    if not chunks:
        return chunks
    if doc_type in _PREFILTER_SKIP_DOC_TYPES:
        # Prose-heavy — filter disabled by policy. Log once so the
        # operator can see we intentionally left chunks in place.
        logger.info(
            "structural pre-filter: doc=%s doc_type=%s — SKIPPED (prose-heavy policy) "
            "chunks_kept=%d",
            doc_id, doc_type, len(chunks),
        )
        return chunks

    # Map page_num → sheet_name (empty for PDFs) so we can name drops
    # with what an operator will recognize.
    sheet_by_page: dict[int, str] = {}
    for i, p in enumerate(pages):
        if not isinstance(p, dict):
            continue
        pn = int(p.get("page_num", i + 1))
        meta = p.get("metadata")
        if isinstance(meta, dict):
            sn = meta.get("sheet_name")
            if isinstance(sn, str) and sn:
                sheet_by_page[pn] = sn

    kept: list[Any] = []
    dropped_names: list[str] = []
    strict = doc_type in _PREFILTER_STRICT_DOC_TYPES
    light = doc_type in _PREFILTER_LIGHT_DOC_TYPES
    # Default = strict when caller passed an unfamiliar doc_type. Better
    # to over-drop and let the fallback safety keep the best chunk.
    if not strict and not light:
        strict = True

    scores: list[tuple[int, Any, str, str]] = []  # score, chunk, label, reason
    for chunk in chunks:
        content = getattr(chunk, "content", "") or ""
        source_pages = list(getattr(chunk, "source_pages", []) or [])
        # Label combines sheet names (unique) + page range for the log.
        sheets = [sheet_by_page.get(pn, "") for pn in source_pages]
        uniq_sheets = [s for s in dict.fromkeys(sheets) if s]
        page_range = (
            f"pages={source_pages[0]}-{source_pages[-1]}"
            if source_pages else "pages=?"
        )
        sheet_label = (
            f"sheets={'/'.join(uniq_sheets)}"
            if uniq_sheets else page_range
        )

        score, reason = _chunk_signal_score(content=content, doc_type=doc_type)

        # Gate:
        #  strict — keep iff score >= 2 (currency alone, or grid, or any
        #  P&L/STR marker); light — keep iff score >= 2 as well, but the
        #  scoring rubric gives grid +2 (light-type docs like ROOM_MIX
        #  earn survival from tabular structure alone). Meaningful char
        #  count is only worth +1, so a Help tab that only has prose
        #  fails both gates. A score of 0-1 drops.
        threshold = 2
        if score >= threshold:
            kept.append(chunk)
        else:
            dropped_names.append(f"{sheet_label} [score={score} {reason}]")

        scores.append((score, chunk, sheet_label, reason))

    # Safety: never send zero chunks. Keep the top-scoring chunk when
    # every one failed the gate — the extractor will report 0 fields
    # honestly, which is better than crashing the pipeline.
    if not kept:
        scores.sort(key=lambda t: t[0], reverse=True)
        top = scores[0]
        logger.warning(
            "structural pre-filter: doc=%s doc_type=%s — ALL %d chunks failed "
            "signal gate; keeping top-scoring chunk (score=%d %s %s) as safety fallback",
            doc_id, doc_type, len(chunks), top[0], top[2], top[3],
        )
        kept = [top[1]]
        # Recompute dropped_names to exclude the safety-kept chunk.
        dropped_names = [
            f"{lbl} [score={sc} {rsn}]"
            for sc, ch, lbl, rsn in scores if ch is not top[1]
        ]

    if dropped_names:
        # Log names truncated at 8 to keep the line readable when a
        # 26-sheet workbook drops 22 of them.
        preview = "; ".join(dropped_names[:8])
        suffix = f" (+{len(dropped_names) - 8} more)" if len(dropped_names) > 8 else ""
        logger.info(
            "structural pre-filter: doc=%s doc_type=%s chunks_before=%d "
            "chunks_after=%d chunks_dropped=%d dropped=[%s%s]",
            doc_id, doc_type, len(chunks), len(kept), len(dropped_names),
            preview, suffix,
        )
    else:
        logger.info(
            "structural pre-filter: doc=%s doc_type=%s — no chunks dropped "
            "(chunks_kept=%d)",
            doc_id, doc_type, len(kept),
        )

    return kept


def _try_template_extraction(
    *,
    extraction_data: dict[str, Any] | None,
    filename: str,
    doc_id: str,
    doc_type: str,
) -> Any | None:
    """Deterministic template-extraction attempt (cost-opt pass W).

    STR / CoStar Trend reports are a standardized format — same tabs,
    same labels, every report — so a label-anchored parser reads the
    exact fields the LLM extractor would emit at $0 and with zero
    hallucination risk. Reconstructs the lossless ``ParsedPage.tables``
    grids from the parser cache on ``extraction_data`` and hands them
    to ``try_template_extract``. Returns a ``TemplateExtractResult``
    on a confident match, ``None`` otherwise (caller falls through to
    the unchanged LLM path). Never raises.

    The doc_type routing table is owned entirely by the dispatcher in
    ``template_extractors/__init__.py`` (one source of truth) — it
    returns ``None`` for any type it doesn't handle, so an unhandled
    doc_type falls through to the LLM path exactly as before. We only
    gate on the feature flag here.
    """
    if not get_settings().TEMPLATE_EXTRACTION_ENABLED:
        return None
    try:
        from ..extraction.models import ParsedDocument, ParsedPage
        from ..extraction.template_extractors import try_template_extract

        data = extraction_data if isinstance(extraction_data, dict) else {}
        pages = [
            ParsedPage(
                page_num=int(p.get("page_num") or i + 1),
                text=p.get("text") or "",
                tables=p.get("tables") or [],
                metadata=p.get("metadata") or {},
            )
            for i, p in enumerate(data.get("pages") or [])
            if isinstance(p, dict)
        ]
        if not pages:
            return None
        parsed = ParsedDocument(
            filename=filename,
            total_pages=int(data.get("total_pages") or len(pages)),
            pages=pages,
            content_hash=str(data.get("content_hash") or ""),
            parsed_at=datetime.now(UTC),
            parser=str(data.get("parser") or "unknown"),
        )
        return try_template_extract(parsed, doc_type)
    except Exception:  # noqa: BLE001 — template miss must never break extraction
        logger.warning(
            "template extraction: error while probing doc=%s — "
            "falling back to LLM",
            doc_id,
            exc_info=True,
        )
        return None


# ───────────── C7 — the injectable LLM extraction backend ──────────────
#
# The extraction pipeline's LLM work — the Router → Extractor graph (with
# sibling-template reuse in front of it) and the Critic's narrative pass — is
# reached through ONE backend object. Production uses ``LLM_EXTRACTION_BACKEND``.
# A caller that must not spend tokens (the worker test suite, the evals
# harness) installs its own backend with :func:`set_extraction_backend`; the
# canned one lives in ``evals/mock_extraction.py``. Until 2026-10-30 this was
# an ``EVALS_MOCK`` environment check inside this module, so a mis-set env var
# in production would have returned canned numbers as a document's extraction.


@dataclass(frozen=True)
class ExtractionRequest:
    """Everything an extraction backend needs for one document.

    ``session_factory`` (not a session): a backend that needs the database
    mid-extraction opens a SHORT transaction of its own
    (``async with request.session_factory() as s: …``) and closes it before
    any LLM call. The pipeline holds no transaction while ``extract`` runs —
    incident 2026-11-03, see ``database.end_transaction_before_external_call``.
    """

    session_factory: Any  # async_sessionmaker[AsyncSession]
    deal_id: str
    tenant_id: str
    doc_id: str
    storage_key: str | None
    filename: str
    extraction_data: dict[str, Any] | None
    user_provided_doc_type: str | None
    force: bool


#: ``(fields, confidence, agent_version_base, classified_doc_type)`` — the
#: pipeline tags ``agent_version_base`` with the pipeline version.
ExtractionResult = tuple[list[dict[str, Any]], dict[str, Any], str, str | None]


@dataclass(frozen=True)
class ExtractionBackend:
    """The pipeline's LLM steps. ``extract`` turns one document into fields;
    ``critic_narrative_pass`` says whether the Critic runs its LLM narrative
    pass after the deterministic checks."""

    name: str
    extract: Any  # Callable[[ExtractionRequest], Awaitable[ExtractionResult]]
    critic_narrative_pass: bool = True


async def _llm_extract(request: ExtractionRequest) -> ExtractionResult:
    """Production extraction: sibling-template reuse, else the LLM graph.

    The sibling lookup and the template learning each run in their own short
    transaction; the Router → Extractor graph between them runs with no
    connection checked out (its pre-router doc_type persist opens its own)."""
    settings = get_settings()
    # ── Sibling-template reuse (TASK T2) ────────────────
    # Before spending LLM tokens: if a cell-mapping was learned from a
    # same-template workbook on this tenant (same
    # ``documents.template_fingerprint``), apply it deterministically. Gated
    # on coverage + USALI identity score inside ``try_sibling_reuse``; any
    # gate failure or exception returns None and we fall through to the
    # normal LLM chain. Zero LLM cost on a HIT — and zero schema drift,
    # because the sibling reuses the source doc's exact field names.
    # ``force`` skips the attempt entirely (see
    # ``_run_extraction_pipeline_inner``).
    sibling_hit = None
    if settings.SIBLING_TEMPLATE_REUSE_ENABLED and _sibling_reuse_allowed(
        request.user_provided_doc_type
    ) and not request.force:
        from ..services.sibling_template import try_sibling_reuse

        async with request.session_factory() as session:
            sibling_hit = await try_sibling_reuse(
                session,
                tenant_id=request.tenant_id,
                doc_id=request.doc_id,
                extraction_data=request.extraction_data,
            )
        if sibling_hit is not None and not _sibling_reuse_allowed(sibling_hit[2]):
            logger.info(
                "sibling reuse REJECTED: doc=%s source_doc_type=%s "
                "is template-handled; running the template/router path",
                request.doc_id,
                sibling_hit[2],
            )
            sibling_hit = None
    if sibling_hit is not None:
        from ..services.sibling_template import SIBLING_AGENT_VERSION_BASE

        fields, confidence, sibling_doc_type = sibling_hit
        return fields, confidence, SIBLING_AGENT_VERSION_BASE, sibling_doc_type

    (
        fields,
        confidence,
        agent_version,
        classified_doc_type,
    ) = await _run_graph_extraction(
        deal_id=request.deal_id,
        tenant_id=request.tenant_id,
        storage_key=request.storage_key,
        doc_id=request.doc_id,
        filename=request.filename,
        extraction_data=request.extraction_data,
    )
    # Learn a template mapping from this fresh LLM extraction so the NEXT
    # same-template sibling can skip the LLM. Best-effort + idempotent (one
    # mapping per tenant+fingerprint); never raises.
    if fields and _sibling_reuse_allowed(classified_doc_type):
        from ..services.sibling_template import maybe_learn_mapping

        async with request.session_factory() as session:
            await maybe_learn_mapping(
                session,
                tenant_id=request.tenant_id,
                doc_id=request.doc_id,
                doc_type=classified_doc_type,
                fields=fields,
                extraction_data=request.extraction_data,
            )
    return fields, confidence, agent_version, classified_doc_type


LLM_EXTRACTION_BACKEND = ExtractionBackend(name="llm", extract=_llm_extract)
_extraction_backend: ExtractionBackend = LLM_EXTRACTION_BACKEND


def current_extraction_backend() -> ExtractionBackend:
    """The backend the pipeline runs (``LLM_EXTRACTION_BACKEND`` unless a
    test / eval harness installed another)."""
    return _extraction_backend


def set_extraction_backend(backend: ExtractionBackend) -> ExtractionBackend:
    """Install ``backend``; returns the previous one so the caller can
    restore it. Called by test and eval harnesses only."""
    global _extraction_backend
    previous = _extraction_backend
    _extraction_backend = backend
    return previous


async def _run_graph_extraction(
    *,
    deal_id: str,
    tenant_id: str,
    storage_key: str | None,
    doc_id: str,
    filename: str,
    extraction_data: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], dict[str, Any], str, str]:
    """Drive Router → Extractor against a single uploaded document.

    FON-93: publishes ``tenant_id`` to ``current_tenant_id`` first — the
    pre-router doc_type persist below opens its own factory session.

    Reads the parsed page text cached on the document row's
    ``extraction_data`` JSONB and feeds it to the Extractor as actual
    content (NOT a URI — the agent has no fetcher). Returns the
    flattened field list + rolled-up confidence + agent version string
    + the Router's classified doc_type (so the caller can update the
    documents row when the LLM disagrees with the filename heuristic).

    Sam QA Bug J (2026-06-30): per-chunk errors from the Extractor are
    now surfaced on ``confidence["chunk_errors"]`` so the 0-fields
    branch can distinguish the new ``structural_contradiction`` failure
    (typed prefix in the chunk error message) from the generic
    ``empty_envelope`` shape. Without this surface the contradiction
    would be reported as a generic empty envelope and the analyst
    would have no signal that the doc just needs re-classification.
    """
    from ..agents.extractor import (
        ExtractorDocument,
        ExtractorInput,
        run_extractor,
    )

    current_tenant_id.set(str(tenant_id))

    # Reconstruct page text from parser cache.
    pages = (extraction_data or {}).get("pages") or []
    if not pages:
        logger.warning(
            "extraction: no parsed pages cached for doc=%s — extractor will see empty content",
            doc_id,
        )

    # Phase 1 (pre-extraction) doc-type decision — pre-router
    # structural override → Router LLM → filename-hint fallback. See
    # ``classify_for_extraction``.
    decision = await classify_for_extraction(
        filename=filename,
        pages=pages,
        tenant_id=tenant_id,
        deal_id=deal_id,
        doc_id=doc_id,
    )
    doc_type = decision.doc_type
    route = decision.route

    if decision.source == "pre-router-override":
        # UX: persist the override to the documents row NOW so the
        # data-room shows the correct doc_type during the ~minutes-long
        # extraction window. Without this the column would keep
        # displaying whatever filename-hint label was written at upload
        # time (typically the misclassified one) until extraction
        # completes and the success-state UPDATE rewrites doc_type.
        # Kept OUT of the pure decision fn — this is a side-effect; the
        # frontend polls documents.doc_type mid-extraction.
        try:
            from sqlalchemy import text as _sa_text

            from ..database import get_session_factory

            _Session = get_session_factory()
            async with _Session() as _early_sess:
                await _early_sess.execute(
                    _sa_text(
                        "UPDATE documents "
                        "   SET doc_type = :dt, "
                        "       ai_proposed_doc_type = COALESCE(ai_proposed_doc_type, doc_type) "
                        " WHERE id = :id AND tenant_id = :tenant"
                    ),
                    {
                        "dt": doc_type,
                        "id": doc_id,
                        "tenant": tenant_id,
                    },
                )
                await _early_sess.commit()
        except Exception as exc:
            logger.warning(
                "pre-router override: failed to persist early doc_type "
                "update for doc=%s (%s); column will still update at "
                "success-state UPDATE",
                doc_id,
                exc,
            )

    # Cost-opt pass W (2026-07): deterministic template extraction.
    # STR Trend workbooks are a standardized industry format, so once
    # the doc_type is pinned to STR/STR_TREND we try the $0 template
    # parser BEFORE spending Sonnet tokens. On a confident hit the
    # entire LLM extraction is skipped — every field was read straight
    # from known cells of the ``ParsedPage.tables`` grids with
    # confidence 1.0. On None (any doubt at all) the LLM path below
    # runs completely unchanged.
    template_result = _try_template_extraction(
        extraction_data=extraction_data,
        filename=filename,
        doc_id=doc_id,
        doc_type=doc_type,
    )
    if template_result is not None and template_result.fields:
        logger.info(
            "template extraction HIT: doc=%s template=%s fields=%d "
            "zero LLM cost",
            doc_id,
            template_result.template_name,
            len(template_result.fields),
        )
        t_by_field = {
            f["field_name"]: float(f.get("confidence", 1.0) or 1.0)
            for f in template_result.fields
            if f.get("field_name")
        }
        t_confidence: dict[str, Any] = {
            "overall": (
                sum(t_by_field.values()) / len(t_by_field)
                if t_by_field
                else 1.0
            ),
            "by_field": t_by_field,
            "low_confidence_fields": [
                n for n, c in t_by_field.items() if c < 0.85
            ],
            "requires_human_review": False,
            "chunk_errors": [],
            "template": template_result.template_name,
            "coverage_note": template_result.coverage_note,
        }
        # Base version string; the caller's ``_tag_agent_version``
        # appends ``;pv=vN`` so the content-hash cache logic keeps
        # working on template-extracted rows.
        # Use the detected doc_type (which may differ from input for CBRE).
        template_doc_type = "STR_TREND" if template_result.template_name == "str_trend" else doc_type
        return (
            template_result.fields,
            t_confidence,
            f"template:{template_result.template_name}:v1",
            template_doc_type,
        )

    # Chunked extraction (Sam QA 2026-05-14, tuned pass U 2026-07):
    # split the document into per-doc-type-sized batches and build one
    # ExtractorDocument per chunk. The extractor agent fans these out
    # in parallel (capped concurrency), so a 45-page OM that used to be
    # a single 3-minute Sonnet call becomes ~6-9 concurrent ~30s calls.
    # Smaller per-call context also lifts per-field confidence — the
    # model isn't juggling 45 pages at once. Small docs (≤ chunk size)
    # produce a single chunk and behave exactly as before. Sizes come
    # from ``EXTRACTOR_CHUNK_PAGES_BY_DOCTYPE`` (see config.py) so
    # operators can tune without redeploying.
    extractor_docs = _build_extractor_chunks(
        pages=pages,
        doc_id=doc_id,
        filename=filename,
        doc_type=doc_type,
        make_doc=ExtractorDocument,
    )
    # Cost-opt pass S: drop chunks that carry no financial / STR / dollar
    # signal before we spend Sonnet tokens on them. Doc-type-aware:
    # aggressive on tabular reports (T12 / PNL* / STR* / CBRE_HORIZONS),
    # light on PROPERTY_INFO / ROOM_MIX, disabled on prose (OM /
    # MARKET_STUDY / SURVEYS). Safety-clamped: never returns 0 chunks.
    extractor_docs = _filter_chunks_by_signal(
        chunks=extractor_docs,
        pages=pages,
        doc_type=doc_type,
        doc_id=doc_id,
        filename=filename,
    )
    extractor_input = ExtractorInput(
        tenant_id=tenant_id,
        deal_id=deal_id,
        documents=extractor_docs,
    )
    extractor_out = await run_extractor(extractor_input)

    # Merge chunk results. Each chunk emits its own field list +
    # confidence report; concatenating naively would double-count any
    # field two adjacent chunks both saw (e.g. a property name in a
    # header repeated across pages). Dedup by field_name, keeping the
    # highest-confidence instance.
    by_name: dict[str, dict[str, Any]] = {}
    # Bug J: collect per-chunk errors so the 0-fields branch downstream
    # can identify ``structural_contradiction`` failures (the fail-fast
    # guard's typed error string) and surface the right error_kind on
    # the documents row.
    chunk_errors: list[str] = []
    for doc in extractor_out.extracted_documents or []:
        as_dict = doc.model_dump() if hasattr(doc, "model_dump") else dict(doc)
        if not as_dict.get("success", True):
            err = as_dict.get("error")
            if err:
                chunk_errors.append(str(err))
        for f in as_dict.get("fields", []) or []:
            fd = dict(f) if not isinstance(f, dict) else f
            name = fd.get("field_name")
            if not name:
                continue
            existing = by_name.get(name)
            if existing is None or (
                float(fd.get("confidence", 0) or 0)
                > float(existing.get("confidence", 0) or 0)
            ):
                by_name[name] = fd
    fields: list[dict[str, Any]] = list(by_name.values())

    # Recompute the rolled-up confidence over the deduped field set so
    # the documents-row confidence reflects the merged result, not a
    # single chunk's report.
    by_field_conf = {
        f["field_name"]: float(f.get("confidence", 0) or 0)
        for f in fields
        if f.get("field_name")
    }
    overall_conf = (
        sum(by_field_conf.values()) / len(by_field_conf)
        if by_field_conf
        else 0.0
    )
    low_conf = [n for n, c in by_field_conf.items() if c < 0.85]
    confidence: dict[str, Any] = {
        "overall": overall_conf,
        "by_field": by_field_conf,
        "low_confidence_fields": low_conf,
        "requires_human_review": overall_conf < 0.85 or not fields,
        # Bug J: surfaced so the 0-fields branch can pattern-match the
        # typed ``structural_contradiction:`` prefix and pick a
        # specific error_kind. Empty list when every chunk succeeded.
        "chunk_errors": chunk_errors,
    }

    # Encode the doc_type (dt:) alongside the route so a later cache hit
    # recovers the real classification instead of misreading the route as
    # the doc_type (the "EXTRACTOR" bug — FON-18). The extractor's own
    # token (``extractor;ps=<sha>``) carries the SHA of the instructions
    # it actually sent this run; ``_tag_agent_version`` then appends
    # ``;reg=<v>;pv=vN`` (Phase 0.2).
    _extractor_av = getattr(extractor_out, "agent_version", None)
    extractor_token = (
        _extractor_av if isinstance(_extractor_av, str) and _extractor_av else "extractor"
    )
    return fields, confidence, f"router:{route};dt:{doc_type};{extractor_token}", doc_type


# ─────────────────────────── doc → deal metadata sync ───────────────────────────


# Map property-metadata field names emitted by the Extractor onto the
# canonical column on the ``deals`` table. Only fields that have a
# 1:1 column mapping are listed; ad-hoc property attributes (year
# built, GBA) live on the extraction row rather than the deals row
# until they justify a column.
#
# FON-84: ``property_overview.address`` is deliberately NOT mapped. It
# carries a full street address and used to land verbatim in ``city``.
# Only the submarket / location tokens may feed ``city``, and only to
# fill an empty value from the OM (see ``_METADATA_SYNC_OM_ONLY_COLS``).
_PROPERTY_METADATA_FIELD_TO_COL: dict[str, str] = {
    "property_overview.keys": "keys",
    "property_overview.brand": "brand",
    "property_overview.submarket": "city",
    "property_overview.location": "city",
    # FON-115 — the OM's service level / segment, normalised to the
    # five-value property-type taxonomy (``services.property_type``);
    # text that maps to none of the five is dropped, never guessed.
    "property_overview.property_type": "service",
}

# Subject-property document types that are allowed to write deal
# metadata at all (FON-84). Compared in ``_canonical_doc_type`` form so
# ``PNL_MONTHLY`` / ``pnl-monthly`` / ``PNL MONTHLY`` all match. Market
# reports (MARKET_STUDY, STR_TREND, CBRE_HORIZONS, PNL_BENCHMARK, ...),
# comps, CAPEX, INSURANCE, LEASES and the Router's UNKNOWN sentinel are
# all excluded: their ``property_overview`` block (when present) tends
# to describe a comp or the market, not the subject hotel.
_METADATA_SYNC_SOURCE_DOC_TYPES: frozenset[str] = frozenset(
    _canonical_doc_type(t)
    for t in (
        "OM",
        "T12",
        "PNL",
        "PNL_MONTHLY",
        "PNL_YTD",
        "ROOM_MIX",
        "PROPERTY_INFO",
    )
)
_OM_CANONICAL_DOC_TYPE = _canonical_doc_type("OM")

# Columns that only the OM may populate (even in fill mode). A P&L's
# ``property_overview.location`` is not a reliable city source.
_METADATA_SYNC_OM_ONLY_COLS: frozenset[str] = frozenset({"city", "service"})

# Columns the OM may OVERWRITE when the extracted value differs from the
# deals row. Everything else is fill-if-empty only, for every doc type.
_METADATA_SYNC_OM_OVERWRITE_COLS: frozenset[str] = frozenset({"keys"})


async def _sync_deal_metadata_from_extraction(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    fields: list[dict[str, Any]],
    doc_type: str | None = None,
    doc_id: str | None = None,
) -> None:
    """Copy subject-property metadata from an extracted document onto the
    ``deals`` row, under the FON-84 provenance rules. Best-effort.

    Implements the May 7 scope rule (docs > wizard) *narrowly*. The
    original version ran for every document type and let the last
    extraction win, so a CoStar market report describing a comp hotel
    overwrote a 132-key deal to 60 keys / "Rosewood Hotel Group", and
    an OM street address landed in ``city``. The rules now are:

    * **Doc-type gate** — only subject-property documents may write:
      ``OM``, ``T12``, ``PNL``, ``PNL_MONTHLY``, ``PNL_YTD``,
      ``ROOM_MIX``, ``PROPERTY_INFO`` (``_METADATA_SYNC_SOURCE_DOC_TYPES``,
      compared via ``_canonical_doc_type``). Any other type — market
      studies, STR reports, comps, CAPEX, insurance, leases, the Router's
      ``UNKNOWN`` sentinel, or ``None`` — returns early and writes
      nothing.
    * **keys** — the OM may overwrite a differing value (docs > wizard).
      Non-OM allowlisted types may only FILL an empty / zero ``keys``,
      never overwrite a non-empty one.
    * **brand** — fill-if-empty ONLY, for every document type including
      the OM. A brand already on the deal is the analyst's intent (their
      PROPOSED brand, e.g. "Thompson Hotels" on a Kimpton-flagged asset)
      until a dedicated proposed-brand column exists.
    * **city** — ``property_overview.address`` is never mapped (a street
      address must not land in ``city``). ``submarket`` / ``location``
      may fill an empty ``city`` only, and only from the OM.
    * **service** (FON-115, Sam 2026-10-20) — OM only, fill-only:
      ``property_overview.property_type`` normalised to the five-value
      property-type taxonomy (Full-Service / Select-Service /
      Limited-Service / Extended-Stay / Resort). A phrase that maps to
      none of them ("Luxury", "Boutique Lifestyle") leaves ``service``
      NULL — never a guess or a default. The audit row carries the OM's
      raw phrase as ``raw_value``.
    * **market / submarket** (FON-96) — OM only, fill-only: the OM's
      location phrase must equal exactly one metro market name in the loaded
      taxonomy list (never a regional market, never two candidates); see
      :func:`app.services.market_match.match_market_from_om`.
    * **positioning** (Sam 2026-10-15) — OM only: when the OM's
      ``property_overview.brand`` confidently matches the brand catalog
      (``services.brand_chain_scale``) and STR publishes that brand's chain
      scale, it becomes the deal's positioning — but only while the deal has
      none (NULL / ``default``) and the analyst never set one. See
      :func:`_suggest_positioning_from_om_brand`.

    Every applied change is written to ``audit_log`` as
    ``deal.metadata_synced_from_extraction`` with ``doc_type`` and
    ``mode`` (``"fill"`` | ``"overwrite"``) in ``input_payload`` so a
    reviewer can see where a value came from. UUID guard, single atomic
    UPDATE, exception-tolerant — never blocks extraction completion.
    """
    try:
        UUID(deal_id)
    except (TypeError, ValueError):
        return

    # FON-84 doc-type gate — see docstring. Evaluated before the SELECT
    # so a skipped document costs nothing.
    canonical_doc_type = _canonical_doc_type(doc_type)
    if canonical_doc_type not in _METADATA_SYNC_SOURCE_DOC_TYPES:
        logger.info(
            "deal_metadata_sync: skipped doc_type=%s deal=%s "
            "(not a subject-property document; allowlist=%s)",
            doc_type,
            deal_id,
            sorted(_METADATA_SYNC_SOURCE_DOC_TYPES),
        )
        return
    is_om = canonical_doc_type == _OM_CANONICAL_DOC_TYPE

    if is_om:
        await _suggest_positioning_from_om_brand(
            session,
            deal_id=deal_id,
            tenant_id=tenant_id,
            fields=fields,
            doc_type=doc_type,
            doc_id=doc_id,
        )
        # FON-96 — the OM's location phrase may fill an EMPTY market /
        # submarket, but only on an exact, unique match against the loaded
        # taxonomy list (services/market_match.py). Best-effort, OM only,
        # never over an analyst's value; its own audit action.
        from ..services.market_match import match_market_from_om

        await match_market_from_om(
            session,
            deal_id=deal_id,
            tenant_id=tenant_id,
            fields=fields,
            doc_type=doc_type,
            doc_id=doc_id,
        )

    # Read the current deals row so we only UPDATE columns whose
    # extracted value is actually allowed to land there.
    try:
        row = (
            await session.execute(
                text(
                    "SELECT keys, brand, city, service FROM deals "
                    "WHERE id = :id AND tenant_id = :tenant"
                ),
                {"id": deal_id, "tenant": str(tenant_id)},
            )
        ).first()
    except Exception:
        return
    if row is None:
        return
    current = row._mapping
    proposed: dict[str, Any] = {}
    # Per-column provenance for the audit row: "fill" when the deals
    # column was empty, "overwrite" when the OM replaced a differing
    # value. Keyed identically to ``proposed``.
    modes: dict[str, str] = {}
    # FON-115 — the OM phrase behind a normalised ``service``, for the audit row.
    raw_property_type: str | None = None

    for f in fields:
        if not isinstance(f, dict):
            continue
        name = (f.get("field_name") or "").strip().lower()
        col = _PROPERTY_METADATA_FIELD_TO_COL.get(name)
        if col is None:
            continue
        if col in _METADATA_SYNC_OM_ONLY_COLS and not is_om:
            continue
        value = f.get("value")
        if value in (None, "", 0):
            continue
        # Coerce to the column's expected type. Keys is int, brand /
        # city are text. Skip anything we can't cleanly cast.
        if col == "keys":
            try:
                value = int(value)
            except (TypeError, ValueError):
                continue
            if value <= 0:
                continue
        elif col == "service":
            # FON-115: store the taxonomy value, never the OM's raw phrase.
            from ..services.property_type import match_property_type

            matched = match_property_type(value)
            if matched is None:
                logger.info(
                    "deal_metadata_sync: property_type %r maps to no taxonomy "
                    "value — service left as is (deal=%s)",
                    str(value)[:80],
                    deal_id,
                )
                continue
            raw_property_type = str(value).strip()
            value = matched.value
        else:
            value = str(value).strip()
            if not value:
                continue

        existing = current.get(col)
        if col == "keys":
            try:
                existing_int = int(existing) if existing is not None else None
            except (TypeError, ValueError):
                existing_int = None
            is_empty = existing_int is None or existing_int <= 0
            if not is_empty and existing_int == value:
                continue
        else:
            existing_str = str(existing).strip() if existing is not None else ""
            is_empty = not existing_str
            if not is_empty and existing_str.lower() == value.lower():
                continue

        if is_empty:
            mode = "fill"
        elif is_om and col in _METADATA_SYNC_OM_OVERWRITE_COLS:
            mode = "overwrite"
        else:
            # Non-empty and this doc type may not overwrite it — the
            # value already on the deal is the analyst's (or the OM's)
            # intent and stays.
            continue

        # First write wins per column within a single document — if the
        # same extraction emits both a submarket and a location token,
        # the earlier one (loop order = field order) lands.
        if col not in proposed:
            proposed[col] = value
            modes[col] = mode

    if not proposed:
        return

    # Build a single UPDATE so the change is atomic.
    # tenant_id predicate keeps tenant_middleware / Sentry quiet — see
    # apps/worker/app/tenant_middleware.py.
    set_clauses = ", ".join(f"{col} = :{col}" for col in proposed)
    params = {"id": deal_id, "tenant": str(tenant_id), **proposed}
    # D2 — CURRENT_TIMESTAMP is the same statement on Postgres and SQLite (no
    # settings-URL string check), and a failed UPDATE raises: the document's
    # facts did not land on the deal, which the pipeline must not report as a
    # completed sync.
    await session.execute(
        text(
            f"UPDATE deals SET {set_clauses}, "
            "updated_at = CURRENT_TIMESTAMP "
            "WHERE id = :id AND tenant_id = :tenant"
        ),
        params,
    )
    await session.commit()

    # Audit log — one entry per column change so reviewers see
    # provenance ("the PNL filled keys=132" / "the OM overwrote keys
    # 132 → 140"). ``doc_type`` + ``mode`` are the FON-84 additions.
    try:
        from ..audit import log_audit

        for col, new_val in proposed.items():
            old_val = current.get(col)
            await log_audit(
                session,
                tenant_id=tenant_id,
                action="deal.metadata_synced_from_extraction",
                resource_type="deal",
                resource_id=deal_id,
                input_payload={
                    "column": col,
                    "old_value": (str(old_val) if old_val is not None else None),
                    "new_value": (str(new_val) if new_val is not None else None),
                    "doc_type": doc_type,
                    "mode": modes.get(col, "fill"),
                    "rule": "docs > wizard (May 7 scope); FON-84 doc-type gate",
                    **(
                        {"raw_value": raw_property_type}
                        if col == "service" and raw_property_type
                        else {}
                    ),
                },
            )
        await session.commit()
    except Exception:
        # Audit failure shouldn't roll back the metadata fix.
        logger.warning(
            "deal_metadata_sync: audit_log write failed for deal=%s — change still applied",
            deal_id,
        )

    logger.info(
        "deal_metadata_sync: deal=%s doc_type=%s applied=%s",
        deal_id,
        doc_type,
        {col: modes.get(col) for col in proposed},
    )


def _om_brand_field(fields: list[dict[str, Any]]) -> tuple[str, int | None] | None:
    """The first non-blank ``property_overview.brand`` value and its page."""
    for f in fields:
        if not isinstance(f, dict):
            continue
        if (f.get("field_name") or "").strip().lower() != "property_overview.brand":
            continue
        value = f.get("value")
        if not isinstance(value, str) or not value.strip():
            continue
        page = _coerce_int(f.get("source_page") or f.get("page_number") or f.get("page"))
        return value.strip(), page
    return None


async def _suggest_positioning_from_om_brand(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    fields: list[dict[str, Any]],
    doc_type: str | None,
    doc_id: str | None,
) -> None:
    """Sam 2026-10-15 — the OM's brand → its STR chain scale as the deal's
    suggested positioning. Best-effort; the caller has already applied the
    FON-84 gate (OM only).

    * The brand must resolve under the confidence rule in
      ``services.brand_chain_scale.match_brand`` (exact / alias / short form /
      unambiguous leading brand mark — never a similarity guess) to a brand
      STR publishes a chain scale for. Ambiguous ("Starwood"), unknown, and
      "Various" / unpublished-scale brands write nothing.
    * Fill-only: the UPDATE's own predicate requires ``positioning`` NULL /
      blank / ``default`` AND ``positioning_source`` not ``analyst``, so an
      analyst's tier is never overwritten, even by a race.
    * ``positioning_source = 'om_brand_str_scale'`` and
      ``positioning_source_detail`` (document id / filename / page, the OM's
      brand text, the catalog brand, the STR scale, the match route) are
      written in the same statement; an ``audit_log`` row records it as a
      ``deal.metadata_synced_from_extraction`` change of ``positioning``.
    """
    from ..services.brand_chain_scale import (
        POSITIONING_SOURCE_ANALYST,
        POSITIONING_SOURCE_OM_BRAND,
        match_brand,
    )
    from .deals import _deals_has_positioning_source

    # The brand lookup (``match_brand`` → the lru-cached catalog read of
    # ``app/data/brand_chain_scales.json``) sits INSIDE the best-effort
    # boundary: a missing / malformed catalog is logged and the OM's
    # extraction still completes — a positioning *suggestion* is never a
    # gate on the document (the pipeline wrapper marks a document FAILED on
    # any exception that escapes this sync).
    try:
        hit = _om_brand_field(fields)
        if hit is None:
            return
        om_brand, page = hit
        match = match_brand(om_brand)
        suggested = match.suggested_positioning
        if suggested is None or match.brand is None:
            logger.info(
                "deal_metadata_sync: no positioning suggestion deal=%s om_brand=%r "
                "status=%s candidates=%s",
                deal_id,
                om_brand,
                match.status,
                list(match.candidates)[:5],
            )
            return
        if not await _deals_has_positioning_source(session):
            return
        filename: str | None = None
        if doc_id:
            with contextlib.suppress(Exception):
                frow = (
                    await session.execute(
                        text(
                            "SELECT filename FROM documents "
                            "WHERE id = :id AND tenant_id = :tenant"
                        ),
                        {"id": str(doc_id), "tenant": str(tenant_id)},
                    )
                ).first()
                if frow is not None:
                    filename = frow._mapping.get("filename")
        detail = {
            "document_id": str(doc_id) if doc_id else None,
            "document_filename": filename,
            "page": page,
            "doc_type": doc_type,
            "om_brand": om_brand,
            "catalog_brand": match.brand.name,
            "catalog_family": match.brand.family,
            "str_scale": match.brand.str_scale,
            "match": match.kind,
        }
        before = (
            await session.execute(
                text(
                    "SELECT positioning FROM deals "
                    "WHERE id = :id AND tenant_id = :tenant"
                ),
                {"id": deal_id, "tenant": str(tenant_id)},
            )
        ).first()
        if before is None:
            return
        old_positioning = before._mapping.get("positioning")
        # The deal row changes, so its modification timestamp moves with it —
        # CURRENT_TIMESTAMP is the same clause on Postgres and SQLite (D2).
        updated_at_sql = "updated_at = CURRENT_TIMESTAMP"
        result = await session.execute(
            text(
                "UPDATE deals SET positioning = :positioning, "
                "positioning_source = :source, "
                f"positioning_source_detail = :detail, {updated_at_sql} "
                "WHERE id = :id AND tenant_id = :tenant "
                "AND (positioning IS NULL OR TRIM(positioning) = '' "
                "     OR LOWER(positioning) = 'default') "
                "AND (positioning_source IS NULL OR positioning_source <> :analyst)"
            ),
            {
                "positioning": suggested,
                "source": POSITIONING_SOURCE_OM_BRAND,
                "detail": json.dumps(detail),
                "id": deal_id,
                "tenant": str(tenant_id),
                "analyst": POSITIONING_SOURCE_ANALYST,
            },
        )
        if not result.rowcount:
            await session.commit()
            logger.info(
                "deal_metadata_sync: positioning kept deal=%s (already set: %r)",
                deal_id,
                old_positioning,
            )
            return
        await session.commit()
    except Exception:
        logger.exception(
            "deal_metadata_sync: positioning suggestion failed for deal=%s", deal_id
        )
        await _rollback_after_best_effort(session, "positioning suggestion")
        return

    try:
        await log_audit(
            session,
            tenant_id=tenant_id,
            action="deal.metadata_synced_from_extraction",
            resource_type="deal",
            resource_id=deal_id,
            input_payload={
                "column": "positioning",
                "old_value": (
                    str(old_positioning) if old_positioning is not None else None
                ),
                "new_value": suggested,
                "doc_type": doc_type,
                "mode": "fill",
                "source": POSITIONING_SOURCE_OM_BRAND,
                "detail": detail,
                "rule": "Sam 2026-10-15 — OM brand → STR chain scale, fill-only",
            },
        )
        await session.commit()
    except Exception:
        logger.warning(
            "deal_metadata_sync: positioning audit write failed for deal=%s",
            deal_id,
        )
        await _rollback_after_best_effort(session, "positioning audit")
    logger.info(
        "deal_metadata_sync: deal=%s positioning=%s from OM brand %r (%s, %s)",
        deal_id,
        suggested,
        om_brand,
        match.brand.name,
        match.kind,
    )


# ─────────────────────────── verification ───────────────────────────


async def _rollback_after_best_effort(session: AsyncSession, what: str) -> None:
    """Return a session to a usable state after a best-effort write failed.

    Every ``_persist_*`` helper in this module is deliberately best-effort:
    it logs and returns rather than failing the upload, because dating a
    document or scoring it against USALI is additive intelligence on top of
    extraction, never a gate on it.

    That contract only holds if the session survives. On Postgres a failed
    statement ABORTS the whole transaction, and every later statement on
    that connection raises ``InFailedSQLTransactionError`` until someone
    rolls back. Four of these helpers run in a row on ONE session during an
    upload, so a single failure in the first silently broke the other three
    — and the LAST one in the chain got the blame.

    That is exactly what production showed (Sentry d8d48c7, 2026-09-20): the
    as-of writer reported ``current transaction is aborted`` while writing
    ``(None, None)``, a statement that cannot fail on its own. Something
    earlier had poisoned the transaction and swallowed its own error.

    Swallowing an exception is a choice about the CALLER. It is not licence
    to hand the next caller a broken connection.
    """
    try:
        await session.rollback()
    except Exception:  # noqa: BLE001 — a failed rollback must not mask the original
        logger.exception("rollback after %s failed; session may be unusable", what)


# ── FON-77: which post-extraction pass FAILED on a document ────────────────
#
# The four best-effort passes below swallow their own exception, so an upload
# whose USALI scoring (or critic, verification, as-of dating) crashed looked
# identical to one where everything landed. Each pass now records its failure
# on the document, and a later run of that pass that does not fail removes it.
#
# Stored under ``documents.extraction_data["post_pass_failures"]``: a mapping
# ``{pass_name: {"failed_at": iso, "error": exception type}}``. No schema
# change: the blob is the same one that already carries the typed extraction
# failure (``error_kind`` / ``error_message``) and every documents SELECT that
# feeds ``DocumentRecord`` already reads it.
#
# Three states, and only one of them is a failure:
#   * the pass RAISED and was swallowed            -> recorded here;
#   * the pass ran and had nothing to write (no stated date, a document type
#     USALI does not apply to, nothing to critique) -> nothing recorded, and a
#     failure recorded by an earlier run is removed;
#   * the pass has not run (still extracting, or the document predates this
#     record)                                      -> nothing recorded.
# Absence of a record therefore never means "failed".
POST_PASS_VERIFICATION = "verification_report"
POST_PASS_CRITIC = "critic_report"
POST_PASS_USALI = "usali_score"
POST_PASS_AS_OF = "report_as_of"
#: The passes, in the order the pipeline runs them (also the API order).
POST_EXTRACTION_PASSES: tuple[str, ...] = (
    POST_PASS_VERIFICATION,
    POST_PASS_CRITIC,
    POST_PASS_USALI,
    POST_PASS_AS_OF,
)
POST_PASS_FAILURES_KEY = "post_pass_failures"


def _extraction_blob(raw: Any) -> dict[str, Any] | None:
    """``documents.extraction_data`` as a dict: JSONB arrives as a dict, the
    SQLite TEXT form is parsed, NULL is an empty blob. ``None`` when the
    stored value is not a JSON object (never overwrite what we cannot read)."""
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return None
        return dict(parsed) if isinstance(parsed, dict) else None
    return None


def failed_post_passes(raw_extraction_data: Any) -> list[str]:
    """Names of the post-extraction passes recorded as FAILED on a document,
    in pipeline order. Empty for a document with no record (every document
    processed before FON-77): unknown is not failed."""
    data = _extraction_blob(raw_extraction_data)
    recorded = (data or {}).get(POST_PASS_FAILURES_KEY)
    if not isinstance(recorded, dict):
        return []
    return [name for name in POST_EXTRACTION_PASSES if name in recorded]


async def _is_current_attempt(
    session: AsyncSession, *, doc_id: str, tenant_id: str, attempt_id: str | None
) -> bool:
    """Is ``attempt_id`` still this document's CURRENT extraction attempt?

    An attempt is identified by the ``extraction_results`` row it inserted
    (``ext_id`` in the pipeline): every extraction, first or re-run, writes
    exactly one, before its post-extraction passes start, and every reader
    takes the newest. So a pass whose own row is no longer the newest belongs
    to a job that has been superseded (the analyst re-ran or reprocessed the
    document while the pass was still in flight), and what it finds out no
    longer describes the document.

    ``attempt_id=None`` (a caller outside the pipeline, e.g. rescore-usali)
    is not guarded.
    """
    if not attempt_id:
        return True
    newest = (
        await session.execute(
            text(
                # tenant-scope predicate required by tenant_middleware
                "SELECT id FROM extraction_results "
                "WHERE document_id = :id AND tenant_id = :tenant "
                "ORDER BY created_at DESC LIMIT 1"
            ),
            {"id": str(doc_id), "tenant": str(tenant_id)},
        )
    ).first()
    return newest is None or str(newest[0]) == str(attempt_id)


async def _record_post_pass_failure(
    session: AsyncSession,
    *,
    doc_id: str | None,
    tenant_id: str,
    pass_name: str,
    exc: BaseException | None = None,
    attempt_id: str | None = None,
) -> None:
    """Record that ``pass_name`` failed on this document.

    Call it AFTER ``_rollback_after_best_effort``: if the pass died on a
    database error the transaction is aborted, and on Postgres this write
    would fail with it. It is itself best-effort and always ends its own
    transaction (commit, or rollback on failure), so the next pass in the
    chain gets a clean session whatever happens here.

    A no-op when ``attempt_id`` is given and a newer extraction of the
    document exists (``_is_current_attempt``): a superseded job must not
    stamp its failure onto the result of the job that replaced it.
    """
    if not doc_id:
        return
    from ..database import is_sqlite_session

    try:
        lock = "" if is_sqlite_session(session) else " FOR UPDATE"
        row = (
            await session.execute(
                text(
                    "SELECT extraction_data FROM documents "
                    f"WHERE id = :id AND tenant_id = :tenant{lock}"
                ),
                {"id": str(doc_id), "tenant": str(tenant_id)},
            )
        ).first()
        data = _extraction_blob(row._mapping.get("extraction_data")) if row else None
        if data is not None and not await _is_current_attempt(
            session, doc_id=str(doc_id), tenant_id=str(tenant_id), attempt_id=attempt_id
        ):
            logger.info(
                "post-pass: %s failed for doc=%s in a superseded extraction "
                "attempt (%s); not recorded",
                pass_name,
                doc_id,
                attempt_id,
            )
            data = None
        if data is not None:
            recorded = data.get(POST_PASS_FAILURES_KEY)
            failures = dict(recorded) if isinstance(recorded, dict) else {}
            failures[pass_name] = {
                "failed_at": _now().isoformat(),
                "error": type(exc).__name__ if exc is not None else None,
            }
            data[POST_PASS_FAILURES_KEY] = failures
            await session.execute(
                text(
                    "UPDATE documents SET extraction_data = :d "
                    "WHERE id = :id AND tenant_id = :tenant"
                ),
                {"d": json.dumps(data), "id": str(doc_id), "tenant": str(tenant_id)},
            )
        await session.commit()
    except Exception:  # the record is additive, never a gate
        await _rollback_after_best_effort(session, f"{pass_name} failure record")
        logger.exception(
            "post-pass: could not record the %s failure for doc=%s",
            pass_name,
            doc_id,
        )


async def _drop_recorded_failure(
    session: AsyncSession, *, doc_id: str, tenant_id: str, pass_name: str
) -> None:
    """Lock one document row and remove ``pass_name`` from its record, inside
    the caller's transaction. Writes nothing when the row does not carry it."""
    from ..database import is_sqlite_session

    binds = {"id": str(doc_id), "tenant": str(tenant_id)}
    lock = "" if is_sqlite_session(session) else " FOR UPDATE"
    row = (
        await session.execute(
            text(
                "SELECT extraction_data FROM documents "
                f"WHERE id = :id AND tenant_id = :tenant{lock}"
            ),
            binds,
        )
    ).first()
    data = _extraction_blob(row._mapping.get("extraction_data")) if row else None
    recorded = (data or {}).get(POST_PASS_FAILURES_KEY)
    if data is None or not isinstance(recorded, dict) or pass_name not in recorded:
        return
    failures = {k: v for k, v in recorded.items() if k != pass_name}
    if failures:
        data[POST_PASS_FAILURES_KEY] = failures
    else:
        data.pop(POST_PASS_FAILURES_KEY, None)
    await session.execute(
        text(
            "UPDATE documents SET extraction_data = :d "
            "WHERE id = :id AND tenant_id = :tenant"
        ),
        {"d": json.dumps(data), **binds},
    )


async def _clear_post_pass_failure(
    session: AsyncSession,
    *,
    doc_id: str | None,
    tenant_id: str,
    pass_name: str,
    attempt_id: str | None = None,
) -> None:
    """Remove a recorded ``pass_name`` failure: the pass has now run on this
    document without failing (it wrote its result, or correctly had nothing
    to write), so the document is no longer missing it.

    Called at the END of a pass, after its own commit. Best-effort and always
    ends its own transaction, like the recorder. The first statement is a
    one-row probe that reads no blob, so a document with nothing recorded (the
    normal case) costs one cheap query and no write.

    Guarded like the recorder: a superseded attempt's late success says
    nothing about the newer extraction, so it must not erase a failure the
    newer attempt recorded.
    """
    if not doc_id:
        return
    try:
        binds = {"id": str(doc_id), "tenant": str(tenant_id)}
        flagged = (
            await session.execute(
                text(
                    "SELECT 1 FROM documents "
                    "WHERE id = :id AND tenant_id = :tenant "
                    "AND extraction_data IS NOT NULL "
                    "AND CAST(extraction_data AS TEXT) LIKE :needle"
                ),
                {**binds, "needle": f"%{POST_PASS_FAILURES_KEY}%"},
            )
        ).first()
        if flagged is not None and await _is_current_attempt(
            session, doc_id=str(doc_id), tenant_id=str(tenant_id), attempt_id=attempt_id
        ):
            await _drop_recorded_failure(
                session, doc_id=str(doc_id), tenant_id=str(tenant_id), pass_name=pass_name
            )
        await session.commit()
    except Exception:  # additive, never a gate
        await _rollback_after_best_effort(session, f"{pass_name} failure clear")
        logger.exception(
            "post-pass: could not clear the %s failure for doc=%s",
            pass_name,
            doc_id,
        )


async def _clear_critic_failure_for_deal(
    session: AsyncSession, *, deal_id: str, tenant_id: str
) -> None:
    """The critic has run on this deal without failing: remove the recorded
    critic failure from EVERY document of the deal.

    The critic is a deal-level review. Its failure is recorded on the
    document whose extraction triggered the failed run, but any later run
    that does not fail covers the whole deal, whichever document triggered
    it. Clearing only the triggering document left the others saying
    "Critic review missing" under a good deal-wide report.

    Same discipline as the per-document clear: called after the pass's own
    commit, best-effort, one transaction of its own that it always ends.
    Only rows that carry a record are locked and rewritten (in id order, so
    two runs on one deal cannot deadlock); a clean deal costs one probe.
    """
    try:
        flagged = (
            await session.execute(
                text(
                    "SELECT id FROM documents "
                    "WHERE deal_id = :deal AND tenant_id = :tenant "
                    "AND extraction_data IS NOT NULL "
                    "AND CAST(extraction_data AS TEXT) LIKE :needle "
                    "ORDER BY id"
                ),
                {
                    "deal": str(deal_id),
                    "tenant": str(tenant_id),
                    "needle": f"%{POST_PASS_FAILURES_KEY}%",
                },
            )
        ).fetchall()
        for r in flagged:
            await _drop_recorded_failure(
                session,
                doc_id=str(r[0]),
                tenant_id=str(tenant_id),
                pass_name=POST_PASS_CRITIC,
            )
        await session.commit()
    except Exception:  # additive, never a gate
        await _rollback_after_best_effort(session, "critic failure clear (deal)")
        logger.exception(
            "post-pass: could not clear the critic failure for deal=%s", deal_id
        )


async def _persist_verification_report(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    doc_id: str,
    fields: list[dict[str, Any]],
    extraction_data: dict[str, Any] | None,
    attempt_id: str | None = None,
) -> None:
    """Run the deterministic citation verifier and persist the report.

    Best-effort: any failure logs and returns silently — verification is
    a defense layer, never a hard gate. The persisted ``pass_rate`` lets
    the UI surface a single grounding-quality score next to the memo.
    """
    if extraction_data is None:
        return
    try:
        from datetime import datetime as _dt

        from fondok_schemas import ExtractionField

        from ..extraction.models import ParsedDocument, ParsedPage
        from ..verification import verify_citations

        # Reconstruct ParsedDocument from the cached extraction_data.
        pages = []
        for p in extraction_data.get("pages") or []:
            pages.append(
                ParsedPage(
                    page_num=int(p.get("page_num", 1)),
                    text=p.get("text", "") or "",
                    tables=p.get("tables") or [],
                    metadata=p.get("metadata") or {},
                )
            )
        if not pages:
            # Nothing to verify against is not a failed verification.
            await _clear_post_pass_failure(
                session,
                doc_id=doc_id,
                tenant_id=tenant_id,
                pass_name=POST_PASS_VERIFICATION,
                attempt_id=attempt_id,
            )
            return
        parsed_at_raw = extraction_data.get("parsed_at")
        try:
            parsed_at = (
                _dt.fromisoformat(parsed_at_raw) if parsed_at_raw else _now()
            )
        except (TypeError, ValueError):
            parsed_at = _now()
        parsed_doc = ParsedDocument(
            filename=extraction_data.get("filename", "uploaded.pdf"),
            total_pages=int(extraction_data.get("total_pages", len(pages))),
            pages=pages,
            content_hash=extraction_data.get("content_hash", "0" * 64),
            parsed_at=parsed_at,
            parser=extraction_data.get("parser", "pymupdf"),
        )

        # Coerce raw field dicts → ExtractionField. Skip non-numeric or
        # malformed entries silently.
        ef_list: list[ExtractionField] = []
        field_doc_ids: dict[str, str] = {}
        for f in fields:
            try:
                ef = ExtractionField.model_validate(f)
            except Exception:
                continue
            ef_list.append(ef)
            field_doc_ids[ef.field_name] = doc_id

        report = verify_citations(
            ef_list,
            {doc_id: parsed_doc},
            deal_id=deal_id,
            field_doc_ids=field_doc_ids,
        )

        report_id = uuid4()
        await session.execute(
            text(
                """
                INSERT INTO verification_reports (
                    id, deal_id, tenant_id, pass_rate, report_json, created_at
                ) VALUES (
                    :id, :deal, :tenant, :pass_rate, :report, :created
                )
                """
            ),
            {
                "id": str(report_id),
                "deal": deal_id,
                "tenant": tenant_id,
                "pass_rate": float(report.pass_rate),
                "report": report.model_dump_json(),
                "created": _now(),
            },
        )
        await session.commit()
        logger.info(
            "verification: deal=%s doc=%s pass_rate=%.3f checks=%d",
            deal_id,
            doc_id,
            report.pass_rate,
            len(report.checks),
        )

        # Critic-promote (Sam QA 2026-05-14): the verifier just
        # re-read every cited number against its source page. A field
        # whose number was confirmed verbatim (MATCH) is as certain as
        # extraction gets — promote its confidence. CLOSE = within
        # tolerance, modest promote. MISMATCH = the cited number isn't
        # on the page, demote hard so the UI flags it for review.
        # UNVERIFIABLE (no parseable number on the page) is left
        # untouched. Best-effort: a failure here never blocks
        # extraction completion.
        try:
            await _apply_verification_to_confidence(
                session,
                deal_id=deal_id,
                tenant_id=tenant_id,
                doc_id=doc_id,
                fields=fields,
                checks=report.checks,
            )
        except Exception as exc:
            logger.warning(
                "verification: confidence-promote failed for doc=%s: %s",
                doc_id,
                exc,
            )
            # The report itself is committed; the promote is a refinement on
            # top of it. Hand the next pass a clean session either way.
            await _rollback_after_best_effort(session, "verification confidence promote")
        await _clear_post_pass_failure(
            session,
            doc_id=doc_id,
            tenant_id=tenant_id,
            pass_name=POST_PASS_VERIFICATION,
            attempt_id=attempt_id,
        )
    except Exception as exc:
        await _rollback_after_best_effort(session, "verification report persist")
        logger.warning(
            "verification: failed to persist report for doc=%s: %s",
            doc_id,
            exc,
        )
        await _record_post_pass_failure(
            session,
            doc_id=doc_id,
            tenant_id=tenant_id,
            pass_name=POST_PASS_VERIFICATION,
            exc=exc,
            attempt_id=attempt_id,
        )


# Confidence floors/ceilings applied after the citation verifier
# re-reads each cited number against its source page.
_VERIFY_PROMOTE_MATCH = 0.98   # number confirmed verbatim on the page
_VERIFY_PROMOTE_CLOSE = 0.92   # confirmed within tolerance
_VERIFY_DEMOTE_MISMATCH = 0.50  # cited number absent from the page


async def _apply_verification_to_confidence(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    doc_id: str,
    fields: list[dict[str, Any]],
    checks: list[Any],
) -> None:
    """Re-write the extraction_results row with verifier-adjusted confidence.

    For every field the citation verifier re-read:
      * MATCH   → confidence floored to 0.98 (verbatim-confirmed)
      * CLOSE   → confidence floored to 0.92 (within tolerance)
      * MISMATCH→ confidence capped at 0.50 (cited number not on page)
      * UNVERIFIABLE / not-checked → untouched

    The row's ``confidence_report`` is recomputed over the adjusted
    field set so the documents-list confidence badge reflects the
    grounded score, not the raw LLM self-assessment.
    """
    from fondok_schemas import CitationStatus

    # field_name → verifier status. A field can appear once per doc.
    status_by_field: dict[str, Any] = {}
    for c in checks:
        fn = getattr(c, "field_name", None)
        st = getattr(c, "status", None)
        if fn and st is not None:
            status_by_field[fn] = st

    if not status_by_field:
        return

    adjusted = 0
    for f in fields:
        name = f.get("field_name")
        st = status_by_field.get(name)
        if st is None:
            continue
        cur = float(f.get("confidence", 0) or 0)
        if st == CitationStatus.MATCH:
            new = max(cur, _VERIFY_PROMOTE_MATCH)
        elif st == CitationStatus.CLOSE:
            new = max(cur, _VERIFY_PROMOTE_CLOSE)
        elif st == CitationStatus.MISMATCH:
            new = min(cur, _VERIFY_DEMOTE_MISMATCH)
        else:  # UNVERIFIABLE — leave as-is
            continue
        if abs(new - cur) > 1e-9:
            f["confidence"] = new
            adjusted += 1

    if adjusted == 0:
        return

    # Recompute the rolled-up confidence report over the adjusted set.
    by_field_conf = {
        f["field_name"]: float(f.get("confidence", 0) or 0)
        for f in fields
        if f.get("field_name")
    }
    overall = (
        sum(by_field_conf.values()) / len(by_field_conf)
        if by_field_conf
        else 0.0
    )
    confidence_report = {
        "overall": overall,
        "by_field": by_field_conf,
        "low_confidence_fields": [
            n for n, c in by_field_conf.items() if c < 0.85
        ],
        "requires_human_review": overall < 0.85 or not by_field_conf,
    }

    # Update the most-recent extraction_results row for this document.
    # tenant_id predicate keeps tenant_middleware / Sentry quiet — see
    # apps/worker/app/tenant_middleware.py. In-place rewrite → tell the
    # deal read cache (services.read_cache).
    from ..services.read_cache import bump_generation

    bump_generation(tenant_id=tenant_id, deal_id=deal_id)
    await session.execute(
        text(
            """
            UPDATE extraction_results
               SET fields = :fields,
                   confidence_report = :cr
             WHERE document_id = :doc
               AND deal_id = :deal
               AND tenant_id = :tenant
            """
        ),
        {
            "fields": json.dumps(fields),
            "cr": json.dumps(confidence_report),
            "doc": doc_id,
            "deal": deal_id,
            "tenant": str(tenant_id),
        },
    )
    await session.commit()
    logger.info(
        "verification: promoted/demoted %d field confidences for doc=%s "
        "(new overall=%.3f)",
        adjusted,
        doc_id,
        overall,
    )


# ─────────────────────────── usali scoring ───────────────────────────


# Doc types that carry the canonical P&L fields the USALI catalog
# expects. Non-P&L docs (OMs, STR reports, market studies, …) lack the
# revenue / expense lines the rules check, so we don't score them —
# every applicable count would be 0 and the deviations list useless.
_PNL_FAMILY_DOC_TYPES: frozenset[str] = frozenset(
    {"T12", "PNL", "PNL_MONTHLY", "PNL_YTD"}
)


async def _persist_usali_score(
    session: AsyncSession,
    *,
    deal_id: str,
    doc_id: str,
    tenant_id: str,
    doc_type: str,
    fields: list[dict[str, Any]],
    attempt_id: str | None = None,
) -> None:
    """Score a P&L extraction against the USALI catalog and persist the
    score + deviations back to the documents row.

    Best-effort: any failure logs and returns silently — USALI scoring
    is additive intelligence on top of extraction, never a gate.

    The score persistence policy honors the Wave 1 product decision:

    * Document has <5 applicable rules → store NULL score with the
      ``inconclusive=True`` flag on the JSONB so the UI shows
      "Inconclusive (N rules)" instead of a misleading percent.
    * Document has ≥5 applicable rules → store the 0-100 percent.
    * Deviations are persisted in both cases (a 3-rule doc can still
      have a CRITICAL identity violation worth surfacing).
    * Rules requiring market context the deal lacks (e.g. coastal
      insurance benchmark) are excluded from the applicable count and
      surfaced with ``requires_market_context=True``.
    """
    dt = (doc_type or "").upper()
    if dt not in _PNL_FAMILY_DOC_TYPES or not fields:
        # USALI scoring does not apply to this document. That is not a
        # failure, and a failure recorded while the document was typed as a
        # P&L no longer describes it.
        await _clear_post_pass_failure(
            session,
            doc_id=doc_id,
            tenant_id=tenant_id,
            pass_name=POST_PASS_USALI,
            attempt_id=attempt_id,
        )
        return
    try:
        # Best-effort: pull a few deal-level context fields off the
        # deals row so the scorer can resolve rules that probe property
        # metadata (keys, purchase_price, coastal/seasonal flags). The
        # extracted fields take precedence — context is only the fallback.
        extra_context: dict[str, Any] = {}
        try:
            deal_row = (
                await session.execute(
                    text(
                        "SELECT keys, purchase_price FROM deals "
                        "WHERE id = :id AND tenant_id = :tenant"
                    ),
                    {"id": deal_id, "tenant": str(tenant_id)},
                )
            ).first()
            if deal_row is not None:
                m = deal_row._mapping
                if m.get("keys") is not None:
                    extra_context["keys"] = m["keys"]
                if m.get("purchase_price") is not None:
                    extra_context["purchase_price"] = m["purchase_price"]
        except Exception:
            pass

        from ..services.usali_scorer import (
            deviations_to_jsonb,
            flatten_extraction_fields,
            score_extraction,
        )

        flat = flatten_extraction_fields(fields, extra_context=extra_context)
        result = score_extraction(flat)
        payload = deviations_to_jsonb(result)

        # SQLite stores JSONB as TEXT; we serialize once and let the
        # driver write either way. ``usali_score`` is NULL on
        # inconclusive (Wave 1 decision).
        await session.execute(
            text(
                "UPDATE documents "
                "SET usali_score = :score, usali_deviations = :dev "
                "WHERE id = :id AND tenant_id = :tenant"
            ),
            {
                "score": result.score,
                "dev": json.dumps(payload),
                "id": doc_id,
                "tenant": tenant_id,
            },
        )
        await session.commit()
        logger.info(
            "usali_score: deal=%s doc=%s score=%s applicable=%d "
            "passed=%d deviations=%d inconclusive=%s",
            deal_id,
            doc_id,
            (
                f"{result.score:.2f}"
                if result.score is not None
                else "INCONCLUSIVE"
            ),
            result.applicable_count,
            result.passed_count,
            len(result.deviations),
            result.inconclusive,
        )
        await _clear_post_pass_failure(
            session,
            doc_id=doc_id,
            tenant_id=tenant_id,
            pass_name=POST_PASS_USALI,
            attempt_id=attempt_id,
        )
    except Exception as exc:
        # Sam QA 2026-06-29 — replace silent WARN with loud surfacing:
        # 1) Full traceback in logs (not just one-line WARN)
        # 2) Record the failure on the doc row so the UI can show
        #    "USALI score missing" (FON-77)
        # 3) report_alert at severity=error so Sentry/Slack catches it
        # The OVERALL extraction stays EXTRACTED (this is a post-extraction
        # scoring pass, not the extraction itself) — we just annotate
        # the doc with the additional failure signal.
        #
        # Roll back FIRST. If the crash came from the database the
        # transaction is already aborted, and the record below would fail
        # with it. The record is the one thing an analyst or operator has
        # to find this document by; it must not be lost to the error it is
        # describing.
        await _rollback_after_best_effort(session, "usali score persist")
        logger.exception(
            "usali_score: scoring crashed for doc=%s deal=%s",
            doc_id,
            deal_id,
        )
        # FON-77 — this replaces an UPDATE of ``documents.error_kind`` /
        # ``error_message``. Those columns have never existed (the typed
        # failure lives inside ``extraction_data``), so that statement failed
        # on every USALI crash, logged "also failed to persist error
        # annotation", and on Postgres left the transaction aborted for the
        # as-of pass that runs next.
        await _record_post_pass_failure(
            session,
            doc_id=doc_id,
            tenant_id=tenant_id,
            pass_name=POST_PASS_USALI,
            exc=exc,
            attempt_id=attempt_id,
        )
        try:
            from ..alerting import report_alert

            report_alert(
                severity="error",
                title=f"USALI scoring crashed: {type(exc).__name__}",
                deal_id=str(deal_id),
                stage="usali_scoring",
                exc=exc,
                extra={"doc_id": str(doc_id), "doc_type": doc_type},
            )
        except Exception:
            pass


# ─────────────────────── document as-of date ───────────────────────


async def _persist_report_as_of(
    session: AsyncSession,
    *,
    deal_id: str,
    doc_id: str,
    tenant_id: str,
    doc_type: str,
    fields: list[dict[str, Any]],
    attempt_id: str | None = None,
) -> tuple[date | None, str | None]:
    """Date the document from what it states and persist the result.

    Phase 2.2. Unlike ``_persist_usali_score`` this runs for EVERY
    document type — an OM, an STR Trend and a CBRE Horizons report all
    need placing in time, not just the P&L family. The derivation lives
    in ``services.as_of.derive_report_as_of``; here we only persist.

    ``(None, None)`` is written when the document states no readable
    date. That is a real answer, not a failure: we never guess an
    as-of date (the registry carries an ``as_of_unknown`` refusal
    reason for exactly this). The columns are therefore also cleared on
    a re-derivation that finds nothing, so a stale date can't survive a
    re-extraction.

    Best-effort: any failure logs and returns ``(None, None)`` —
    dating a document is additive intelligence on top of extraction,
    never a gate on it.
    """
    try:
        from sqlalchemy import Date, bindparam

        from ..services.as_of import derive_report_as_of

        as_of, precision = derive_report_as_of(fields, doc_type)

        # Bind through SQLAlchemy's ``Date`` so the same statement works
        # on both dialects: asyncpg wants a ``datetime.date`` for the
        # Postgres DATE column, SQLite stores the ISO string the type
        # processor produces (see migrations.py, Phase 2.2 entries).
        stmt = text(
            "UPDATE documents "
            "SET report_as_of = :as_of, report_as_of_precision = :precision "
            "WHERE id = :id AND tenant_id = :tenant"
        ).bindparams(bindparam("as_of", type_=Date()))
        await session.execute(
            stmt,
            {
                "as_of": as_of,
                "precision": precision,
                "id": str(doc_id),
                "tenant": str(tenant_id),
            },
        )
        await session.commit()
        logger.info(
            "report_as_of: deal=%s doc=%s doc_type=%s as_of=%s precision=%s",
            deal_id,
            doc_id,
            (doc_type or "").upper() or "UNKNOWN",
            as_of.isoformat() if as_of is not None else "UNSTATED",
            precision or "-",
        )
        # Written, including the honest ``(None, None)`` of a document that
        # states no date: the pass did not fail.
        await _clear_post_pass_failure(
            session,
            doc_id=doc_id,
            tenant_id=tenant_id,
            pass_name=POST_PASS_AS_OF,
            attempt_id=attempt_id,
        )
        return (as_of, precision)
    except Exception as exc:  # noqa: BLE001 — dating is additive, never a gate
        await _rollback_after_best_effort(session, "report_as_of persist")
        logger.exception(
            "report_as_of: derivation/persist failed for doc=%s deal=%s",
            doc_id,
            deal_id,
        )
        await _record_post_pass_failure(
            session,
            doc_id=doc_id,
            tenant_id=tenant_id,
            pass_name=POST_PASS_AS_OF,
            exc=exc,
            attempt_id=attempt_id,
        )
        return (None, None)


# ─────────────── FON-41: P&L quality passes (pre-INSERT) ───────────────


async def _load_pnl_sibling_fields(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    exclude_doc_id: str,
) -> list[tuple[str | None, list[dict[str, Any]]]]:
    """``(doc_type, long-form fields)`` for the deal's OTHER P&L-family docs.

    One entry per document — its most recent ``extraction_results`` row —
    expanded through the shared terse accessor. Feeds the statement-
    plausibility critic; same-tenant only (both ``er`` and ``d`` are
    scoped, belt and braces).
    """
    from ..extraction.terse_schema import read_extraction_fields

    rows = await session.execute(
        text(
            # tenant-scope predicate required by tenant_middleware
            """
            SELECT er.document_id, er.fields, er.catalog_version, d.doc_type
              FROM extraction_results er
              JOIN documents d ON d.id = er.document_id
             WHERE er.deal_id = :deal
               AND er.tenant_id = :tenant
               AND d.tenant_id = :tenant
               AND er.document_id <> :doc
               AND UPPER(d.doc_type) IN ('T12', 'PNL', 'PNL_MONTHLY', 'PNL_YTD')
             ORDER BY er.created_at DESC
            """
        ),
        {"deal": deal_id, "tenant": str(tenant_id), "doc": str(exclude_doc_id)},
    )
    out: list[tuple[str | None, list[dict[str, Any]]]] = []
    seen: set[str] = set()
    for r in rows.fetchall():
        m = r._mapping
        did = str(m["document_id"])
        if did in seen:
            continue
        seen.add(did)
        raw = m["fields"]
        if isinstance(raw, str):
            try:
                raw = json.loads(raw) if raw else []
            except json.JSONDecodeError:
                continue
        if not isinstance(raw, list):
            continue
        try:
            fields = list(read_extraction_fields(raw, m.get("catalog_version")))
        except Exception:  # one bad row must not drop the pass
            continue
        if fields:
            out.append((m.get("doc_type"), fields))
    return out


async def _apply_pnl_quality_passes(
    session: AsyncSession | None,
    *,
    deal_id: str,
    doc_id: str,
    tenant_id: str,
    doc_type: str | None,
    fields: list[dict[str, Any]],
    confidence: dict[str, Any],
    extraction_data: dict[str, Any] | None,
    storage_key: str | None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """FON-41 — deterministic post-extraction passes for P&L-family docs.

    1. **Summary-sheet reconciliation** (``extraction/usali_summary_reconcile``):
       when the parsed workbook carries a ``Summary`` sheet with USALI
       labels, every canonical USALI total the extractor emitted that
       differs from the Summary's annual value by more than 5% is
       replaced with the Summary value (confidence 0.98, ``reviewed =
       "reconciled"``, ``reconciled_from`` provenance), and every Summary-
       stated total the extraction has NO field for (any path — LLM,
       template or sibling) is ADDED at its canonical registry path with
       ``reconciled_from = {"added": true, …}``. The original
       workbook bytes are fetched from the raw store for full-precision
       cell values; on any storage failure the cached grid is used.
    1b. **Trailing-twelve statement** (``extraction/trailing_twelve``): a
       workbook with a dated ``T12`` sheet whose twelve months add up to its
       TOTAL gets that sheet's totals at the canonical paths (when the
       extraction holds no other full-period statement) and
       ``period_type = trailing_twelve`` with its ``period_ending``.
    2. **Statement plausibility** (``agents/critic``): F&B / Rooms / Total
       revenue below 25% of the median of the deal's other full-period
       statements is capped at 0.5 confidence with the reason on the
       field and the confidence report.

    Never runs for OM / STR / market documents. Best-effort throughout:
    any failure logs and returns the inputs unchanged.
    """
    from ..extraction.usali_summary_reconcile import (
        find_summary_page,
        is_pnl_family,
        reconcile_extraction,
    )

    if not fields or not is_pnl_family(doc_type):
        return fields, confidence

    # ── 1. Summary-sheet reconciliation ─────────────────────────────
    try:
        pages = (
            (extraction_data or {}).get("pages")
            if isinstance(extraction_data, dict)
            else None
        )
        file_bytes: bytes | None = None
        if storage_key and find_summary_page(pages) is not None:
            try:
                file_bytes = await get_raw_store(get_settings()).get(storage_key)
            except Exception as exc:  # cached grid is the fallback
                logger.info(
                    "summary reconcile: raw-store fetch failed for doc=%s (%s); "
                    "using the parser cache (6 significant digits)",
                    doc_id,
                    exc,
                )
        result = reconcile_extraction(
            fields,
            confidence,
            doc_type=doc_type,
            extraction_data=extraction_data,
            file_bytes=file_bytes,
        )
        if result.changed:
            fields, confidence = result.fields, result.confidence
            logger.info(
                "summary reconcile: doc=%s deal=%s replaced %d and added %d USALI "
                "total(s) from sheet %r (page %s): %s",
                doc_id,
                deal_id,
                len(result.changes),
                len(result.additions),
                result.table.sheet_name if result.table else None,
                result.table.page_index if result.table else None,
                ", ".join(
                    [
                        f"{c.field_name} "
                        + (repr(c.old_value) if isinstance(c.old_value, str) else f"{c.old_value:,.0f}")
                        + f"→{c.new_value:,.0f}"
                        for c in result.changes
                    ]
                    + [f"+{a.field_name}={a.value:,.0f}" for a in result.additions]
                ),
            )
    except Exception as exc:  # never block extraction
        logger.warning("summary reconcile: failed for doc=%s: %s", doc_id, exc)

    # ── 1b. Trailing-twelve statement (W5) ──────────────────────────
    # A workbook whose dated T12 sheet adds up is a trailing twelve months:
    # read that statement and state its period_type / period_ending
    # (``extraction/trailing_twelve``) so the post-extraction refine types it
    # T12 and the ranking reads its real period.
    try:
        from ..extraction.trailing_twelve import (
            find_trailing_twelve_sheet,
            label_trailing_twelve,
        )

        ttm_pages = (
            (extraction_data or {}).get("pages")
            if isinstance(extraction_data, dict)
            else None
        )
        ttm_bytes: bytes | None = None
        if storage_key and find_trailing_twelve_sheet(ttm_pages) is not None:
            try:
                ttm_bytes = await get_raw_store(get_settings()).get(storage_key)
            except Exception as exc:  # cached grid is the fallback
                logger.info(
                    "trailing twelve: raw-store fetch failed for doc=%s (%s); "
                    "using the parser cache (6 significant digits)",
                    doc_id,
                    exc,
                )
        ttm = label_trailing_twelve(
            fields,
            confidence,
            doc_type=doc_type,
            extraction_data=extraction_data,
            file_bytes=ttm_bytes,
        )
        if ttm.applied:
            fields, confidence = ttm.fields, ttm.confidence
            logger.info(
                "trailing twelve: doc=%s deal=%s typed a trailing twelve "
                "ending %s from sheet %r (added %s)",
                doc_id,
                deal_id,
                ttm.period_end,
                ttm.detail.get("sheet"),
                ", ".join(ttm.detail.get("added") or []) or "nothing",
            )
    except Exception as exc:  # never block extraction
        logger.warning("trailing twelve: failed for doc=%s: %s", doc_id, exc)

    # ── 2. Per-deal statement plausibility ──────────────────────────
    if session is None:
        return fields, confidence
    try:
        from ..agents.critic import apply_statement_plausibility

        siblings = await _load_pnl_sibling_fields(
            session, deal_id=deal_id, tenant_id=tenant_id, exclude_doc_id=doc_id
        )
        if siblings:
            fields, confidence, flags = apply_statement_plausibility(
                fields, confidence, doc_type=doc_type, siblings=siblings
            )
            if flags:
                logger.info(
                    "critic: doc=%s deal=%s %d implausible line(s) capped at 0.5",
                    doc_id,
                    deal_id,
                    len(flags),
                )
    except Exception as exc:  # never block extraction
        await _rollback_after_best_effort(session, "statement plausibility")
        logger.warning(
            "critic: statement plausibility failed for doc=%s: %s", doc_id, exc
        )
    return fields, confidence


def _apply_capex_quality_pass(
    *,
    doc_id: str,
    doc_type: str | None,
    fields: list[dict[str, Any]],
    confidence: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """FON-101 — the CAPEX critic pass (``agents/critic.apply_capex_plausibility``).

    When a CAPEX extraction carries both ``capex_plan.pip.total_usd`` and a
    priced ``capex_plan.pip.scope_items.<n>.usd`` table, a total more than
    2% away from the items' sum is FLAGGED: the reason lands on the field's
    ``note`` and under ``plausibility_flags`` / ``requires_human_review`` on
    the confidence report. Nothing is altered — not the value, not the
    confidence. A no-op for every other doc type; best-effort throughout.
    """
    if not fields or (doc_type or "").strip().upper() != "CAPEX":
        return fields, confidence
    try:
        from ..agents.critic import apply_capex_plausibility

        out_fields, out_conf, flags = apply_capex_plausibility(
            fields, confidence, doc_type=doc_type
        )
        if flags:
            logger.info(
                "critic: doc=%s PIP total disagrees with its scope items: %s",
                doc_id,
                "; ".join(f.reason for f in flags),
            )
        return out_fields, out_conf
    except Exception as exc:  # never block extraction
        logger.warning("critic: capex plausibility failed for doc=%s: %s", doc_id, exc)
        return fields, confidence


_MARKET_STUDY_SERIES_PREFIXES = ("market_study.class.", "market_study.trend.")


def _apply_market_study_quality_pass(
    *,
    doc_id: str,
    fields: list[dict[str, Any]],
    confidence: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """FON-116 — the MARKET_STUDY critic pass
    (``agents/critic.apply_market_study_consistency``).

    When an extraction carries the CoStar appendix series
    (``market_study.class.<bucket>.<YYYY>.*`` / ``market_study.trend.<YYYY>.*``),
    a year's printed YoY change for occupancy, ADR or RevPAR must reconcile to
    that year's and the prior year's printed levels within 0.3 pts. A change
    that does not is kept but capped at 0.5 confidence, with the reason on
    the field's ``note`` and under ``plausibility_flags`` /
    ``requires_human_review``. A no-op for every extraction without those
    rows; best-effort throughout.
    """
    if not fields or not any(
        isinstance(f, dict) and str(f.get("field_name") or "").lower().startswith(_MARKET_STUDY_SERIES_PREFIXES)
        for f in fields
    ):
        return fields, confidence
    try:
        from ..agents.critic import apply_market_study_consistency

        out_fields, out_conf, flags = apply_market_study_consistency(fields, confidence)
        if flags:
            logger.info(
                "critic: doc=%s %d market-study change(s) disagree with their levels: %s",
                doc_id,
                len(flags),
                "; ".join(f.reason for f in flags),
            )
        return out_fields, out_conf
    except Exception as exc:  # never block extraction
        logger.warning("critic: market-study consistency failed for doc=%s: %s", doc_id, exc)
        return fields, confidence


# ─────────────────────────── critic ───────────────────────────


async def _persist_critic_report(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    doc_id: str | None = None,
    attempt_id: str | None = None,
) -> None:
    """Run the Critic agent over the deal and persist findings.

    The critic reads the whole deal, but it runs because ONE document
    finished extracting: ``doc_id`` is that document, and it is the one that
    carries the "critic failed" record (FON-77) when this run crashes
    (unless ``attempt_id`` says that extraction has been superseded). A run
    that does not fail clears that record from every document of the deal.

    Best-effort: any failure logs and returns silently — the Critic is
    additive; never block the extraction pipeline on it. We re-build
    minimal financial inputs from the latest extraction results on the
    deal so the Critic has something to read.

    The LLM narrative pass runs when the installed extraction backend says
    so (``ExtractionBackend.critic_narrative_pass``); the canned test / eval
    backend turns it off, and the deterministic checks still run.
    """
    try:
        from ..agents.critic import CriticInput, run_critic

        # The first cut is intentionally narrow: we read whatever
        # broker / T-12 financials we can synthesize from the latest
        # extraction blob on the deal. When richer context is wired
        # through the LangGraph state, this helper can pick that up
        # without the API surface changing.
        broker, actuals, market_context, keys = await _load_critic_inputs(
            session, deal_id=deal_id, tenant_id=tenant_id
        )

        # If we have neither side of the comparison there's nothing to
        # critique — the agent's empty-input contract makes this safe
        # to invoke, but we skip the DB write so the UI doesn't show a
        # spurious "no findings yet" entry.
        if broker is None and actuals is None:
            # Nothing to critique is not a failed critique.
            await _clear_critic_failure_for_deal(
                session, deal_id=deal_id, tenant_id=tenant_id
            )
            return

        run_narrative = current_extraction_backend().critic_narrative_pass
        # The narrative pass is an LLM call: end the inputs' read
        # transaction first (incident 2026-11-03); the writes below run in a
        # fresh, short one.
        await end_transaction_before_external_call(session)
        critic_input = CriticInput(
            tenant_id=tenant_id,
            deal_id=deal_id,
            t12_actual=actuals,
            broker_proforma=broker,
            initial_variance=None,
            market_context=market_context,
            keys=keys,
        )
        out = await run_critic(critic_input, run_narrative_pass=run_narrative)
        if out.report is None:
            await _clear_critic_failure_for_deal(
                session, deal_id=deal_id, tenant_id=tenant_id
            )
            return

        report = out.report
        report_id = uuid4()
        await session.execute(
            text(
                """
                INSERT INTO critic_reports (
                    id, deal_id, tenant_id, summary, report_json, created_at
                ) VALUES (
                    :id, :deal, :tenant, :summary, :report, :created
                )
                """
            ),
            {
                "id": str(report_id),
                "deal": deal_id,
                "tenant": tenant_id,
                "summary": report.summary,
                "report": report.model_dump_json(),
                "created": _now(),
            },
        )
        # ``critic_findings`` is the deal's CURRENT finding set (the history
        # is ``critic_reports``). Finding ids are stable per (deal, rule,
        # title) — ``agents.critic._make_finding`` — so the plain INSERT this
        # replaced collided on ``critic_findings_pkey`` on every run after a
        # deal's first (deal 76d10a64, 2026-11-03) and rolled the whole
        # report back. Replace the set: drop the deal's findings, then upsert
        # each (the upsert also absorbs a concurrent run on the same deal,
        # e.g. two documents of one upload batch finishing together).
        # Two runs on one deal (two documents of a batch finishing together)
        # would each DELETE before the other's INSERTs commit and leave the
        # union of both sets: serialize the replacement per deal.
        await advisory_xact_lock(session, f"critic_findings:{deal_id}")
        await session.execute(
            text(
                "DELETE FROM critic_findings "
                "WHERE deal_id = :deal AND tenant_id = :tenant"
            ),
            {"deal": deal_id, "tenant": tenant_id},
        )
        unique_findings = {str(f.id): f for f in report.findings}
        for f in unique_findings.values():
            await session.execute(
                text(
                    """
                    INSERT INTO critic_findings (
                        id, deal_id, tenant_id, rule_id, title, narrative,
                        severity, cited_fields, cited_pages,
                        impact_estimate_usd, created_at
                    ) VALUES (
                        :id, :deal, :tenant, :rule_id, :title, :narrative,
                        :severity, :cited_fields, :cited_pages,
                        :impact_estimate_usd, :created
                    )
                    ON CONFLICT (id) DO UPDATE SET
                        rule_id = excluded.rule_id,
                        title = excluded.title,
                        narrative = excluded.narrative,
                        severity = excluded.severity,
                        cited_fields = excluded.cited_fields,
                        cited_pages = excluded.cited_pages,
                        impact_estimate_usd = excluded.impact_estimate_usd,
                        created_at = excluded.created_at
                    """
                ),
                {
                    "id": str(f.id),
                    "deal": deal_id,
                    "tenant": tenant_id,
                    "rule_id": f.rule_id,
                    "title": f.title,
                    "narrative": f.narrative,
                    "severity": f.severity.value,
                    "cited_fields": json.dumps(f.cited_fields or []),
                    "cited_pages": json.dumps(f.cited_pages or []),
                    "impact_estimate_usd": f.impact_estimate_usd,
                    "created": _now(),
                },
            )
        await session.commit()
        logger.info(
            "critic: deal=%s findings=%d (CRIT=%d WARN=%d INFO=%d)",
            deal_id,
            len(report.findings),
            report.critical_count,
            report.warn_count,
            report.info_count,
        )
        await _clear_critic_failure_for_deal(
            session, deal_id=deal_id, tenant_id=tenant_id
        )
    except Exception as exc:
        await _rollback_after_best_effort(session, "critic report persist")
        logger.warning(
            "critic: failed to persist report for deal=%s: %s", deal_id, exc
        )
        await _record_post_pass_failure(
            session,
            doc_id=doc_id,
            tenant_id=tenant_id,
            pass_name=POST_PASS_CRITIC,
            exc=exc,
            attempt_id=attempt_id,
        )


# ── critic inputs: registry adapter (Phase 1.3c) ───────────────────────────
#
# The alias table, the annual/TTM test and the basis rules that used to live
# in ``_load_critic_inputs`` are the concept registry's now
# (``app/ontology/concepts.yaml``): ``concept_for_path`` gives the concept,
# ``bindings.critic_key`` the bucket, ``scope`` says whether the line is a
# period total and ``basis`` says whose number it is. What stays here are the
# rules the loader owns — the ACTUAL side is the engine's own Year-1 lines
# (FON-22, ``engine_runner.year_one_actual_lines``), and a broker ratio line
# is normalised to a fraction before the schema sees it.

#: Documents whose extraction is broker material.
_CRITIC_BROKER_DOC_TYPES: tuple[str, ...] = ("OM",)
#: Registry scopes that ARE an annual line for the critic's purposes (what the
#: hand-written ``_ANNUAL_HINTS`` substring list used to decide).
_CRITIC_ANNUAL_SCOPES: frozenset[str] = frozenset({"annual", "ttm"})
#: Registry bases that are neither the subject's actual nor the broker's own
#: claim: a comp-set / market stat, and the OM's historical-year block.
_CRITIC_EXCLUDED_BASES: frozenset[str] = frozenset({"om_history", "market"})
#: Registry units the loader normalises to a fraction (occupancy 83 → 0.83).
_CRITIC_RATIO_UNITS: frozenset[str] = frozenset({"ratio", "pct"})

#: ── Phase 1.3c parity freeze ──────────────────────────────────────────────
#: The pre-registry ``_canonical_key`` keyed a row by its LAST path segment,
#: remapped through an eight-entry synonym table; every other critic slot was
#: filled only when that segment was LITERALLY the slot name. The registry
#: recognises the full dotted USALI paths too, so switching to it would newly
#: fill ``dept_expenses`` / ``mgmt_fee`` / ``ffe_reserve`` / ``fixed_charges``
#: / ``insurance`` / ``property_taxes`` / ``other_revenue`` / ``noi`` on Sam's
#: live deal — real numbers, but Sam-facing numbers, so not a refactor's call.
#: This phase keeps the old reach; every path the registry would have added is
#: listed in ``app/ontology/DRIFT_NOTES.md`` § "Phase 1.3c parity exceptions".
#: Delete this table and ``_pre_registry_critic_reach`` in one commit once the
#: widening is signed off.
_PRE_REGISTRY_CRITIC_TAILS: dict[str, frozenset[str]] = {
    "gop": frozenset(
        {"gross_operating_profit", "gross_operating_profit_usd", "gop", "gop_usd"}
    ),
    "noi": frozenset(
        {"noi", "noi_usd", "net_operating_income", "net_operating_income_usd"}
    ),
    "rooms_revenue": frozenset({"rooms_revenue", "rooms_revenue_usd"}),
    "fb_revenue": frozenset(
        {"fb_revenue", "fb_revenue_usd", "food_beverage_revenue", "food_beverage_revenue_usd"}
    ),
    "total_revenue": frozenset(
        {"total_revenue", "total_revenue_usd", "total_revenues", "total_revenues_usd",
         "total_operating_revenue", "total_operating_revenue_usd"}
    ),
    "occupancy": frozenset(
        {"occupancy", "occupancy_pct", "occupancy_percent", "occ", "occ_pct"}
    ),
    "adr": frozenset({"adr", "adr_usd", "average_daily_rate", "average_daily_rate_usd"}),
    "revpar": frozenset({"revpar", "revpar_usd"}),
    # Slots the old helper could only reach by an exact tail (its fallback was
    # the raw last segment, and ``_build`` reads these spellings).
    "resort_fees": frozenset({"resort_fees", "resort_fees_usd"}),
    "other_revenue": frozenset({"other_revenue", "other_revenue_usd"}),
    "departmental_rooms": frozenset({"departmental_rooms"}),
    "departmental_fb": frozenset({"departmental_fb"}),
    "departmental_expenses": frozenset({"departmental_expenses"}),
    "undistributed_expenses": frozenset({"undistributed_expenses"}),
    "mgmt_fee": frozenset({"mgmt_fee"}),
    "ffe_reserve": frozenset({"ffe_reserve"}),
    "insurance": frozenset({"insurance"}),
    "property_taxes": frozenset({"property_taxes"}),
    "fixed_charges": frozenset({"fixed_charges"}),
}
#: The two parent-qualified forms the old helper special-cased:
#: ``<parent>.<tail>`` → ``{parents}``, ``{tails}``.
_PRE_REGISTRY_CRITIC_PARENTS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "rooms_revenue": (frozenset({"rooms"}), frozenset({"revenue", "revenue_usd"})),
    "fb_revenue": (
        frozenset({"fb", "food_beverage"}), frozenset({"revenue", "revenue_usd"})
    ),
}


def _pre_registry_critic_reach(lname: str, critic_key: str) -> bool:
    """Would the pre-registry ``_canonical_key`` have mapped ``lname`` here?

    The Phase 1.3c parity guard — see ``_PRE_REGISTRY_CRITIC_TAILS``.
    """
    parts = lname.split(".")
    tail = parts[-1]
    if tail in _PRE_REGISTRY_CRITIC_TAILS.get(critic_key, frozenset()):
        return True
    parents, tails = _PRE_REGISTRY_CRITIC_PARENTS.get(
        critic_key, (frozenset(), frozenset())
    )
    return len(parts) > 1 and parts[-2] in parents and tail in tails


def _critic_actual_fields(year_one: Any) -> dict[str, float]:
    """The critic's actual-side values from the engine's Year-1 lines
    (``engine_runner.YearOneActuals``), keyed as ``_build`` reads them. A line
    the engine did not read is absent; a total is the sum of its STATED parts
    and absent when none is stated (FON-22 round 3)."""
    rev, exp, stated = year_one.revenue, year_one.expense, year_one.stated
    out: dict[str, float] = {}

    def put(key: str, value: float | None) -> None:
        if value is not None:
            out[key] = float(value)

    def total(*parts: str, src: dict[str, float]) -> float | None:
        got = [src[p] for p in parts if p in src]
        return sum(got) if got else None

    put("rooms_revenue", rev.get("rooms_revenue"))
    put("fb_revenue", rev.get("fb_revenue"))
    put("resort_fees", rev.get("resort_fees"))
    # The model's Other Revenue pool: Other Operated + Miscellaneous Income.
    put("other_revenue", total("other_revenue", "misc_revenue", src=rev))
    # Total revenue: the statement's own total, unless its own lines contradict it.
    put("total_revenue", stated.get("total_revenue"))
    put("occupancy", rev.get("occupancy"))
    put("adr", rev.get("adr"))
    put("revpar", rev.get("revpar"))
    put("departmental_rooms", exp.get("rooms_dept_expense"))
    put("departmental_fb", exp.get("fb_dept_expense"))
    put("departmental_other", exp.get("other_dept_expense"))
    put("departmental_expenses", total("rooms_dept_expense", "fb_dept_expense", "other_dept_expense", src=exp))
    for k in ("administrative_general", "information_telecom", "sales_marketing", "property_operations", "utilities"):
        put(k, exp.get(k))
    put(
        "undistributed_expenses",
        total("administrative_general", "information_telecom", "sales_marketing", "property_operations", "utilities", src=exp),
    )
    for k in ("mgmt_fee", "ffe_reserve", "insurance", "property_taxes"):
        put(k, exp.get(k))
    put("fixed_charges", total("insurance", "property_taxes", src=exp))
    put("gop", stated.get("gop"))
    put("noi", stated.get("noi"))
    return out


async def _load_critic_inputs(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
) -> tuple[Any | None, Any | None, dict[str, Any], int | None]:
    """Pull whatever broker proforma + T-12 + market context we can
    reconstruct from the latest extraction results on the deal.

    Returns ``(broker_proforma, t12_actual, market_context, keys)``.
    Both financial sides may be ``None`` when only one document type
    has been extracted yet.
    """
    try:
        from fondok_schemas import (
            DepartmentalExpenses,
            FixedCharges,
            UndistributedExpenses,
            USALIFinancials,
        )
    except ImportError:
        return None, None, {}, None

    # Pull the deal row for market context (city, brand, service, keys).
    deal_row = (
        await session.execute(
            text(
                # tenant-scope predicate required by tenant_middleware
                """
                SELECT city, brand, service, keys
                  FROM deals
                 WHERE id = :id AND tenant_id = :tenant
                """
            ),
            {"id": deal_id, "tenant": tenant_id},
        )
    ).first()
    market_context: dict[str, Any] = {}
    keys: int | None = None
    if deal_row is not None:
        m = deal_row._mapping
        if m.get("city"):
            market_context["city"] = m["city"]
            market_context["location"] = m["city"]
        if m.get("brand"):
            market_context["brand"] = m["brand"]
        if m.get("service"):
            market_context["service"] = m["service"]
        if m.get("keys"):
            try:
                keys = int(m["keys"])
                market_context["keys"] = keys
            except (TypeError, ValueError):
                pass

    # Walk every extraction result on the deal, bucketing fields by the
    # subject's actuals (a T-12 / P&L line) vs the broker's own proforma
    # claim — which side a path is on comes from the registry's basis.
    rows = await session.execute(
        text(
            # tenant-scope predicate required by tenant_middleware
            # (both er and d carry tenant_id — scope both, belt & braces)
            """
            SELECT er.id AS extraction_result_id, er.fields, d.doc_type
              FROM extraction_results er
              JOIN documents d ON d.id = er.document_id
             WHERE er.deal_id = :deal
               AND er.tenant_id = :tenant
               AND d.tenant_id = :tenant
             ORDER BY er.created_at DESC
            """
        ),
        {"deal": deal_id, "tenant": tenant_id},
    )

    # FON-54a — actual-side period sanity + broker-side source sanity.
    #
    # The bucketing before FON-54a keyed every row by its LAST path segment
    # with first-seen-wins across ``created_at DESC`` rows, so on Sam's deal a
    # monthly slice from the newest extraction (an ``…monthly.apr_2024.``
    # rooms revenue of 954K / GOP of 515K) shadowed the T-12's annual rooms
    # revenue (9.33M) / gross operating profit (4.97M), and a percent
    # occupancy (71.6) either failed validation or lost to a monthly
    # occupancy of 1. Rules:
    #   * period slices (a month / quarter / YTD / page namespace — the
    #     registry's ``subordinate_namespaces``) never feed either side;
    #   * rows map to a CANONICAL key — the registry's concept for the path
    #     (``bindings.critic_key``) rather than a bare last segment;
    #   * the ACTUAL side is not read here at all: it is the engine's own
    #     Year-1 lines (FON-22: ``engine_runner.year_one_actual_lines`` — the
    #     loaders' statement choice, aliases, sub-period and section rules),
    #     so it equals the model by construction; a T-12 / P&L row feeds the
    #     broker side only through an explicit broker claim;
    #   * a broker line the registry scopes annual / TTM wins over a
    #     generically-scoped one; broker rows come
    #     only from the OM's own claim (registry basis ``broker``, never
    #     ``om_history`` or ``market``);
    #   * a ratio line (registry ``unit``) is normalised to a fraction before
    #     the schema sees it.
    from ..agents.variance import normalize_broker_value
    from ..ontology import registry as ontology

    reg = ontology.get_registry()

    def _critic_concept(lname: str, doc_type: str) -> tuple[str, str, str, str] | None:
        """``(critic_key, basis, scope, unit)`` for a raw extraction path.

        ``None`` when the registry does not know the path, when the concept
        has no ``critic_key``, or when the pre-registry loader would not have
        reached that slot (the Phase 1.3c parity freeze).
        """
        hit = ontology.concept_for_path(lname, doc_type=doc_type)
        if hit is None:
            return None
        concept_id, basis, scope = hit
        concept = reg.concepts[concept_id]
        key = concept.bindings.critic_key
        if not key or not _pre_registry_critic_reach(lname, key):
            return None
        return key, basis, scope, concept.unit

    # canonical key → (rank tuple, value); lower rank wins, ties keep first seen.
    broker_ranked: dict[str, tuple[tuple[int, int, int], float]] = {}
    order = 0

    def _offer(
        bucket: dict[str, tuple[tuple[int, int, int], float]],
        key: str,
        rank: tuple[int, int, int],
        value: float,
    ) -> None:
        cur = bucket.get(key)
        if cur is None or rank < cur[0]:
            bucket[key] = (rank, value)

    for r in rows.fetchall():
        m = r._mapping
        raw_fields = m["fields"]
        if isinstance(raw_fields, str):
            try:
                raw_fields = json.loads(raw_fields)
            except json.JSONDecodeError:
                continue
        if not isinstance(raw_fields, list):
            continue
        doc_type = (m.get("doc_type") or "").upper()
        for f in raw_fields:
            if not isinstance(f, dict):
                continue
            name = (f.get("field_name") or "").strip()
            value = f.get("value")
            if not name or not isinstance(value, (int, float)):
                continue
            order += 1
            lname = name.lower()
            hit = _critic_concept(lname, doc_type)
            if hit is None:
                continue  # not a concept the critic compares
            key, path_basis, scope, unit = hit
            # ``subordinate_namespaces`` plus the month-name / ``pageN``
            # segment rules; the resolver's own helper, per the adapter plan
            # in DRIFT_NOTES §4 (a ``.budget.`` / ``.forecast.`` namespace is
            # a basis there, not a slice).
            is_slice, _slice_scope = ontology._subordinate_scope(lname, reg._subordinate)
            if is_slice:
                continue  # a month / quarter / page slice is never an annual line
            if path_basis in _CRITIC_EXCLUDED_BASES:
                continue  # a comp-set stat / the OM's history is not the broker's claim
            if path_basis != "broker" and doc_type not in _CRITIC_BROKER_DOC_TYPES:
                continue  # an actual: read from the engine's Year-1 lines below
            # ``normalize_broker_value`` keys its occupancy branch off the field
            # tail; the registry's ``unit`` is what decides, so hand it the
            # concept when the line is a ratio and the raw name otherwise (the
            # currency branch reads the extractor's ``unit``, not the name).
            norm, _note = normalize_broker_value(
                key if unit in _CRITIC_RATIO_UNITS else name, float(value), f.get("unit")
            )
            if norm is None:
                continue  # unit could not be established — do not compare
            # 0 = a line the registry scopes annual / TTM, 1 = a generic line.
            path_rank = 0 if scope in _CRITIC_ANNUAL_SCOPES else 1
            _offer(broker_ranked, key, (0, path_rank, order), norm)

    broker_fields: dict[str, float] = {k: v for k, (_r, v) in broker_ranked.items()}

    from ..services.engine_runner import year_one_actual_lines

    year_one = await year_one_actual_lines(
        session, deal_id=deal_id, tenant_id=tenant_id, keys=keys
    )
    actual_fields = _critic_actual_fields(year_one) if year_one is not None else {}

    def _build(
        values: dict[str, float],
        label: str,
        *,
        source: str | None = None,
        derived: dict[str, str] | None = None,
        require_revenue: bool = True,
    ) -> Any | None:
        """``USALIFinancials`` over the stated ``values``. A line not in
        ``values`` is listed in ``not_stated`` (its schema slot holds 0.0, a
        placeholder) — never derived from another line: GOP is not NOI, and
        the OpEx ratio exists only when NOI is stated (FON-22 round 3)."""
        if not values:
            return None
        # A stated total_revenue; otherwise the sum of the stated legs fills
        # the schema slot, and the total is listed as not stated.
        total_stated = values.get("total_revenue") or values.get("total_revenue_usd")
        total_rev = total_stated
        rooms = values.get("rooms_revenue") or values.get("rooms_revenue_usd") or 0.0
        fb = values.get("fb_revenue") or values.get("fb_revenue_usd") or 0.0
        # Resort Fees — distinct USALI 11th-edition revenue line. Sam
        # QA #11. Sum into total_revenue alongside rooms / fb / other.
        resort_fees = (
            values.get("resort_fees")
            or values.get("resort_fees_usd")
            or 0.0
        )
        other = values.get("other_revenue") or values.get("other_revenue_usd") or 0.0
        if total_rev is None:
            # The slot needs a number; the total itself is listed as not
            # stated below, so this sum is never read as one.
            total_rev = rooms + fb + resort_fees + other
        if total_rev <= 0 and require_revenue:
            return None
        noi_stated = values.get("noi") if values.get("noi") is not None else values.get("noi_usd")
        gop_stated = values.get("gop") if values.get("gop") is not None else values.get("gop_usd")
        noi = float(noi_stated) if noi_stated is not None else 0.0
        gop = float(gop_stated) if gop_stated is not None else 0.0
        opex_ratio = (
            max(0.0, min(2.0, (total_rev - noi) / total_rev))
            if noi_stated is not None and total_stated is not None and total_rev > 0
            else 0.0
        )
        def _has(*keys: str) -> bool:
            return any(values.get(k) is not None for k in keys)

        not_stated = [
            path
            for path, keys in (
                ("rooms_revenue", ("rooms_revenue", "rooms_revenue_usd")),
                ("fb_revenue", ("fb_revenue", "fb_revenue_usd")),
                ("resort_fees", ("resort_fees", "resort_fees_usd")),
                ("other_revenue", ("other_revenue", "other_revenue_usd")),
                ("dept_expenses.rooms", ("departmental_rooms",)),
                ("dept_expenses.food_beverage", ("departmental_fb",)),
                ("dept_expenses.other_operated", ("departmental_other",)),
                ("dept_expenses.total", ("departmental_expenses",)),
                ("undistributed.administrative_general", ("administrative_general",)),
                ("undistributed.information_telecom", ("information_telecom",)),
                ("undistributed.sales_marketing", ("sales_marketing",)),
                ("undistributed.property_operations", ("property_operations",)),
                ("undistributed.utilities", ("utilities",)),
                ("undistributed.total", ("undistributed_expenses",)),
                ("mgmt_fee", ("mgmt_fee",)),
                ("ffe_reserve", ("ffe_reserve",)),
                ("fixed_charges.insurance", ("insurance",)),
                ("fixed_charges.property_taxes", ("property_taxes",)),
                ("fixed_charges.total", ("fixed_charges",)),
                ("gop", ("gop", "gop_usd")),
                ("noi", ("noi", "noi_usd")),
            )
            if not _has(*keys)
        ]
        if total_stated is None:
            not_stated.append("total_revenue")
        if noi_stated is None or total_stated is None:
            not_stated.append("opex_ratio")
        try:
            return USALIFinancials(
                period_label=label,
                rooms_revenue=max(0.0, rooms),
                fb_revenue=max(0.0, fb),
                resort_fees=max(0.0, resort_fees),
                other_revenue=max(0.0, other),
                total_revenue=max(0.0, total_rev),
                dept_expenses=DepartmentalExpenses(
                    rooms=max(0.0, values.get("departmental_rooms", 0.0)),
                    food_beverage=max(0.0, values.get("departmental_fb", 0.0)),
                    other_operated=max(0.0, values.get("departmental_other", 0.0)),
                    total=max(0.0, values.get("departmental_expenses", 0.0)),
                ),
                undistributed=UndistributedExpenses(
                    administrative_general=max(0.0, values.get("administrative_general", 0.0)),
                    information_telecom=max(0.0, values.get("information_telecom", 0.0)),
                    sales_marketing=max(0.0, values.get("sales_marketing", 0.0)),
                    property_operations=max(0.0, values.get("property_operations", 0.0)),
                    utilities=max(0.0, values.get("utilities", 0.0)),
                    total=max(0.0, values.get("undistributed_expenses", 0.0)),
                ),
                mgmt_fee=max(0.0, values.get("mgmt_fee", 0.0)),
                ffe_reserve=max(0.0, values.get("ffe_reserve", 0.0)),
                fixed_charges=FixedCharges(
                    insurance=max(0.0, values.get("insurance", 0.0)),
                    property_taxes=max(0.0, values.get("property_taxes", 0.0)),
                    total=max(0.0, values.get("fixed_charges", 0.0)),
                ),
                gop=gop,
                noi=noi,
                opex_ratio=opex_ratio,
                occupancy=values.get("occupancy") or values.get("occupancy_pct"),
                adr=values.get("adr") or values.get("adr_usd"),
                revpar=values.get("revpar") or values.get("revpar_usd"),
                not_stated=not_stated,
                derived=dict(derived or {}),
                source_statement=source,
            )
        except Exception as exc:
            logger.debug("critic: %s build failed (%s)", label, exc)
            return None

    broker = _build(broker_fields, "Broker Proforma Year 1")
    actuals = (
        _build(
            actual_fields,
            f"Actuals: {year_one.period_words}"[:80],
            source=year_one.statement,
            # Engine canonicals and the spread's paths coincide for rooms.
            derived=dict(year_one.derived),
            # The statement's occupancy / ADR / NOI stand even when no revenue
            # line or total is stated (each absent one is listed).
            require_revenue=False,
        )
        if year_one is not None
        else None
    )
    return broker, actuals, market_context, keys


# Public symbols for tests.
__all__ = [
    "DOC_STATUS_CLASSIFYING",
    "DOC_STATUS_EXTRACTED",
    "DOC_STATUS_EXTRACTING",
    "DOC_PROCESSING_STATUSES",
    "DOC_STATUS_FAILED",
    "DOC_STATUS_UPLOADED",
    "DocumentRecord",
    "ExtractionResultResponse",
    "ExtractionStartResponse",
    "router",
]
