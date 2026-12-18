"""Engine orchestration — runs the 8 deterministic underwriting engines.

The Run Model button in the web app posts to ``/deals/{id}/engines/run``
or ``/deals/{id}/engines/{name}/run``; the FastAPI handler delegates to
the helpers here. Each engine output is persisted as a row in
``engine_outputs`` so the UI can poll for completion and read back the
last result without re-running the math.

Engine dependency order (used for the run-all chain):

    revenue → fb → expense → capital → debt → returns
                                                  ├─→ sensitivity
                                                  └─→ partnership

When an engine fails its row lands with ``status='failed'`` and a
``error`` blob; downstream dependents that need its output are also
marked failed (with a "skipped: <upstream>" error) so the UI can show a
clear failure path. Independent engines (e.g. ``capital`` does not depend
on ``revenue``) keep running.
"""

from __future__ import annotations

import json
import logging
import math
import re
import statistics
import time
from collections.abc import Callable, Mapping, Sequence
import dataclasses
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, NamedTuple
from uuid import UUID, uuid4

from pydantic import BaseModel, ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from fondok_schemas.financial import ModelAssumptions
from fondok_schemas.partnership import WaterfallTier
from fondok_schemas.reasons import ReasonCode

from ..alerting import report_alert

# Phase 2.1 — provenance carriers. ``Resolution`` is the registry's own
# "what resolved, from where" record; ``concept_for_path`` classifies a raw
# extraction path into (concept, basis, scope). Neither is used to CHOOSE a
# value here: the loaders keep their existing ``field_catalog`` alias
# matching (DRIFT_NOTES §6 — widening the vocabulary is a separate change
# set with a golden diff, and needs the basis filter first). The registry is
# used only to DESCRIBE the row the legacy matcher already picked — and
# (W5) to read a statement's total revenue / NOI when two statements of one
# period are compared for a conflict notice; it supplies no Year-1 value.
from ..ontology.registry import Resolution, concept_for_path
from ..ontology.registry import resolve as resolve_concept
# FON-101 — the ``pip_document`` source id (see the SOURCE_* block below).
from .renovation_budget import SOURCE_PIP_DOCUMENT

# 2026-10 — ONE primary-financial-source key, shared with the Data Room
# badge (``api.documents._mark_primary_financial``). See the module
# docstring for the order of preference and the live bug that forced it.
from ..extraction.debt_terms import is_debt_terms_extraction
from .financial_source_rank import (
    CURRENT_PERIOD_SORTKEY,
    FULL_YEAR_PERIOD_TYPES as _SHARED_FULL_YEAR_PERIOD_TYPES,
    date_sortkey,
    financial_source_sort_key,
    is_trailing_twelve,
    period_recency,
    period_tier,
    year_sortkey,
)
from .statement_lines import half_unit

# Phase 2.1 — run lineage. ``services/lineage.py`` is landing on a sibling
# branch; guard the import so this branch is mergeable before it does. When
# the module is absent the hook in ``run_all_engines`` is a no-op.
try:  # pragma: no cover - exercised by whichever branch merges first
    from .lineage import persist_for_run
except ImportError:  # pragma: no cover
    persist_for_run = None  # type: ignore[assignment]

# Field alias maps + period-type ranks are externalized to
# apps/worker/app/extraction/field_catalog.yaml (Phase 2 of the
# dynamic-extensibility refactor). Adding a new extracted-field
# alias is a YAML edit; no Python change required.
from ..extraction.field_catalog import (
    OM_CAPITAL_FIELD_ALIASES as _CATALOG_OM_CAPITAL_FIELD_ALIASES,
    OM_DEBT_FIELD_ALIASES as _CATALOG_OM_DEBT_FIELD_ALIASES,
    OM_PERCENTAGE_KEYS as _CATALOG_OM_PERCENTAGE_KEYS,
    PERIOD_TYPE_RANK as _CATALOG_PERIOD_TYPE_RANK,
    T12_EXPENSE_FIELD_ALIASES as _CATALOG_T12_EXPENSE_FIELD_ALIASES,
    T12_REVENUE_FIELD_ALIASES as _CATALOG_T12_REVENUE_FIELD_ALIASES,
)

from ..engines.fb_revenue import FBRevenueOutput, FBRevenueYear
from ..engines import (
    CapitalEngine,
    CapitalEngineInput,
    DebtEngine,
    DebtEngineInputExt,
    ExpenseEngine,
    ExpenseEngineInput,
    FBRevenueEngine,
    FBRevenueInput,
    PartnershipEngine,
    PartnershipInputExt,
    ReturnsEngine,
    ReturnsEngineInputExt,
    RevenueEngine,
    SensitivityEngine,
    SensitivityInput,
    SensitivitySpec,
)
from ..engines.cash_flow import CashFlowStatementEngine, CashFlowStatementInput
from ..engines.capital import JuniorDebtFunding
from ..engines.debt import funded_junior_tranches
from ..engines.price_sizing import debt_sizing_inputs, returns_financing_inputs
from ..engines.partnership import (
    NO_PARTNERSHIP_TERMS_REASON,
    ownership_range_error,
    ownership_sum_error,
    promote_tier_label,
)
from ..engines.comp_sales import (
    EXIT_CAP_COMPS_SOURCE,
    cap_rate_fraction,
    exit_cap_from_comps,
)
from ..engines.entry_disclosure import EntryContext
from ..engines.stabilization import resolve_stabilized_year_index
from ..engines.timeline import RENOVATION_START_OFFSET_MONTHS
from ..tenants import TenantDataPolicies, load_tenant_data_policy
from .deal_type import development_hold_default, is_development_like
from fondok_schemas.underwriting import (
    PIPDisplacement,
    RenovationDisplacementPeriod,
    RevenueEngineInput,
    RevenueProjectionYear,
    RevenueSegment,
    GrowthYear,
    ToplineDrivers,
    ToplineReference,
)

logger = logging.getLogger(__name__)


# Wave 2 P2.1 / A9 (go-live audit) — the PLATFORM defaults the segment model
# fills in where an STR Segmentation report is silent. None of these is deal
# data: every segment field they set is badged
# ``SOURCE_PLATFORM_DEFAULT_SEGMENTATION`` ("Platform default — no
# segmentation data on file"); a field the report does state is badged
# ``SOURCE_STR_SEGMENTATION`` (grounded) and an analyst override wins over
# both.
#
# Channel cost per demand segment (share of gross segment revenue):
#   transient_bar   2%  — direct + brand.com — credit-card fees only
#   transient_ota  20%  — OTA / opaque commissions
#   corporate       8%  — LRA / RFP rates — commissions + TMC fees
#   group           5%  — conferences / weddings — commissions + attrition
#   contract        2%  — crew / sports / airline — low-rate baseline
# STR Segmentation reports carry no channel costs, so these always apply
# unless the analyst overrides them.
_PLATFORM_CHANNEL_COST_DEFAULTS: dict[str, float] = {
    "transient_bar": 0.02,
    "transient_ota": 0.20,
    "corporate": 0.08,
    "group": 0.05,
    "contract": 0.02,
}

# Per-segment ADR as a ratio of the property-overall ADR, used where the
# report states no segment ADR (corporate ~10% below BAR for the LRA discount,
# group ~8% below for volume / attrition allowances, contract ~35% below).
_PLATFORM_SEGMENT_ADR_RATIO: dict[str, float] = {
    "transient_bar": 1.00,
    "transient_ota": 1.00,
    "corporate": 0.90,
    "group": 0.92,
    "contract": 0.65,
}

# The split of transient demand into BAR / OTA / corporate when the report
# carries no channel-mix block.
_PLATFORM_TRANSIENT_CHANNEL_SPLIT: dict[str, float] = {
    "transient_bar": 0.60,
    "transient_ota": 0.30,
    "corporate": 0.10,
}


# The BASE engines that define a *canonical run* (FON-73). A deal-wide run is
# canonical only when it has all of these — the full ``run_all_engines`` chain,
# not a lone single-engine re-run. Kept separate from ``ENGINE_NAMES`` so that
# additive, composed *views* (e.g. ``cash_flow``, Move 2) can be part of the run
# and served, yet never count toward — or hijack — canonical gating. A lone
# ``cash_flow`` re-run has zero base engines (0 < 8) and can't become canonical;
# existing 8-engine runs stay canonical with no backfill.
CANONICAL_ENGINES: tuple[str, ...] = (
    "revenue",
    "fb",
    "expense",
    "capital",
    "debt",
    "returns",
    "sensitivity",
    "partnership",
)


# Canonical engine identifiers — match what the web app posts. ``cash_flow``
# (Move 2) is LAST: a composed view over the base engines' canonical outputs,
# run after them and served like any engine, but excluded from canonical
# gating (see ``CANONICAL_ENGINES``).
ENGINE_NAMES: tuple[str, ...] = (
    "revenue",
    "fb",
    "expense",
    "capital",
    "debt",
    "returns",
    "sensitivity",
    "partnership",
    "cash_flow",
)


ENGINE_REGISTRY: dict[str, type] = {
    "revenue": RevenueEngine,
    "fb": FBRevenueEngine,
    "expense": ExpenseEngine,
    "capital": CapitalEngine,
    "debt": DebtEngine,
    "returns": ReturnsEngine,
    "sensitivity": SensitivityEngine,
    "partnership": PartnershipEngine,
    "cash_flow": CashFlowStatementEngine,
}


# Each engine declares the upstream outputs it needs. When any
# dependency failed we mark this engine ``skipped`` rather than running
# it with stale inputs — except a dependency listed in
# ``OPTIONAL_WHEN_NOT_APPLICABLE`` that reported ``not_applicable`` (B5: the
# cash-flow statement runs without distribution lines on a deal with no
# partnership terms).
ENGINE_DEPS: dict[str, list[str]] = {
    "revenue": [],
    "fb": ["revenue"],
    "expense": ["revenue", "fb"],
    "capital": [],
    "debt": ["expense", "capital"],
    "returns": ["expense", "debt", "capital"],
    "sensitivity": ["returns"],
    "partnership": ["returns", "capital"],
    # Move 2 — a composed view over the canonical outputs; runs LAST.
    "cash_flow": ["capital", "expense", "debt", "returns", "partnership"],
}

#: B5 — a dependency an engine runs WITHOUT when that dependency reported
#: ``not_applicable`` (never when it failed or was skipped).
OPTIONAL_WHEN_NOT_APPLICABLE: dict[str, frozenset[str]] = {
    "cash_flow": frozenset({"partnership"}),
}


def _is_not_applicable(result: Mapping[str, Any] | None) -> bool:
    """True when an engine result has the ``not_applicable`` status."""
    return isinstance(result, Mapping) and result.get("status") == STATUS_NOT_APPLICABLE


# ──────── Plain-language engine failure messages (E-023, FON-63) ────────
#
# When an engine's typed input fails pydantic validation the raw validator
# text ("Input should be greater than or equal to 0 [type=...]") used to land
# on the engine row, and the UI could not say WHICH input, WHICH year or WHAT
# range. The helpers below turn each ``ValidationError`` entry into a sentence
# an analyst can act on, name the engines that consequently did not run
# (derived from ``ENGINE_DEPS`` — never hard-coded), and say that the saved
# assumptions survived (they live in ``deals.field_overrides`` and a failed
# run never touches them). The raw pydantic text is NOT echoed to the user
# (it may quote deal data); it goes to the log and the alert only.
# Message-only: no validator, engine math or numeric behaviour changes here.

# Reader-facing engine names used INSIDE the stored error text. The web
# banner recognises these at the head of a runner-formatted error
# (``EngineFailuresBanner.tsx`` → ``RUNNER_ENGINE_LABELS``); keep in sync.
_ENGINE_LABELS: dict[str, str] = {
    "revenue": "Revenue",
    "fb": "F&B",
    "expense": "Expense",
    "capital": "Capital",
    "debt": "Debt",
    "returns": "Returns",
    "sensitivity": "Sensitivity",
    "partnership": "Partnership",
    "cash_flow": "Cash Flow",
}

# What an analyst can actually change when a given (engine, field) rejects a
# value. The Debt NOI series is the expense engine's NOI path, so a negative
# year is an upstream revenue / expense / occupancy problem, not a debt one.
_VALIDATION_HINTS: dict[tuple[str, str], str] = {
    ("debt", "noi_by_year"): (
        "Check key count, revenue base, expense base, or a starting-occupancy "
        "override, then re-run."
    ),
    # FON-63 — operating NOI may be negative and flows through; the exit-year
    # NOI is the one real stop, because the reversion is NOI ÷ exit cap.
    ("returns", "terminal_noi"): (
        "Exit-year NOI is not positive, so no exit value can be computed. "
        "Check the hold period, growth, the stabilized exit basis, or an opening "
        "date after the end of the hold."
    ),
}

# pydantic ``ctx`` bound keys → the symbol shown in the generic sentence.
_CTX_BOUND_SYMBOLS: tuple[tuple[str, str], ...] = (
    ("ge", "≥"),
    ("gt", ">"),
    ("le", "≤"),
    ("lt", "<"),
)


def _downstream_engines(engine_name: str) -> list[str]:
    """Engines that cannot run once ``engine_name`` fails.

    The transitive dependants per :data:`ENGINE_DEPS`, in :data:`ENGINE_NAMES`
    (registry) order — e.g. ``debt`` → ``returns``, ``sensitivity``,
    ``partnership``, ``cash_flow``. Fixed-point so it does not rely on the
    registry being topologically sorted.
    """
    blocked = {engine_name}
    changed = True
    while changed:
        changed = False
        for name, deps in ENGINE_DEPS.items():
            if name not in blocked and any(d in blocked for d in deps):
                blocked.add(name)
                changed = True
    return [n for n in ENGINE_NAMES if n in blocked and n != engine_name]


def _join_labels(labels: list[str]) -> str:
    """``["A", "B", "C"]`` → ``"A, B and C"``."""
    if len(labels) <= 1:
        return "".join(labels)
    return f"{', '.join(labels[:-1])} and {labels[-1]}"


def _format_usd(value: float) -> str:
    """``-4879452.5`` → ``−$4,879,453``.

    Whole dollars, rounded half away from zero (``round()`` is banker's and
    would give 4,879,452), thousands separators, a leading U+2212 minus sign
    for negatives.
    """  # noqa: RUF002 - the U+2212 glyph IS the documented output
    whole = Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    sign = "−" if whole < 0 else ""  # noqa: RUF001 - U+2212 per the E-023 message spec
    return f"{sign}${abs(int(whole)):,}"


def _format_plain_number(value: Any) -> str:
    """Thousands-separated number for the generic sentence; non-numbers as-is."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, float) and value.is_integer():
        return f"{int(value):,}"
    return f"{value:,}"


def _format_loc(loc: tuple[Any, ...]) -> str:
    """``("noi_by_year", 0)`` → ``noi_by_year[0]``; ``("a", "b")`` → ``a.b``."""
    out = ""
    for part in loc:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out = f"{out}.{part}" if out else str(part)
    return out or "input"


def _format_bound(ctx: Mapping[str, Any]) -> str:
    """``{"ge": 0.0}`` → ``≥ 0``; empty when the entry carries no bound."""
    return ", ".join(
        f"{symbol} {_format_plain_number(ctx[key])}"
        for key, symbol in _CTX_BOUND_SYMBOLS
        if key in ctx
    )


def _describe_validation_entry(label: str, err: Mapping[str, Any]) -> str:
    """One plain sentence for one ``ValidationError.errors()`` entry."""
    loc = tuple(err.get("loc") or ())
    etype = str(err.get("type") or "")
    ctx: Mapping[str, Any] = err.get("ctx") or {}
    value = err.get("input")
    is_number = isinstance(value, (int, float)) and not isinstance(value, bool)

    # The E-023 case: one year of the NOI series below the model's floor.
    # ``loc[1]`` is the 0-based list index → 1-based projection year.
    if (
        len(loc) >= 2
        and loc[0] == "noi_by_year"
        and isinstance(loc[1], int)
        and etype == "greater_than_equal"
        and is_number
        and "ge" in ctx
    ):
        return (
            f"NOI for year {loc[1] + 1} is {_format_usd(value)}, below the "
            f"{_format_usd(ctx['ge'])} minimum the {label} model accepts."
        )

    path = _format_loc(loc)
    bound = _format_bound(ctx)
    if bound and is_number:
        return (
            f"{path} = {_format_plain_number(value)} is outside the allowed "
            f"range ({bound})."
        )
    msg = str(err.get("msg") or etype or "failed validation").rstrip(".")
    return f"{path}: {msg}."


def _humanize_engine_validation_error(engine_name: str, exc: ValidationError) -> str:
    """The ``error`` text stored for an engine whose input failed validation.

    Shape (E-023)::

        Debt: NOI for year 1 is −$4,879,453, below the $0 minimum the Debt
        model accepts. The model stops here and Returns, Sensitivity,
        Partnership and Cash Flow were not run. Your saved assumptions were
        kept. Check key count, revenue base, expense base, or a
        starting-occupancy override, then re-run.

    One sentence per error entry (from ``loc`` / ``type`` / ``input`` /
    ``ctx``); the downstream list is the transitive dependants of
    ``engine_name`` in ``ENGINE_DEPS``. The raw pydantic text is NOT appended
    (security review, 2026-10-30: user-facing text carries field names and
    bounds only); it reaches the log via ``logger.exception`` in the runner.
    """  # noqa: RUF002 - the U+2212 glyph IS the documented output
    label = _ENGINE_LABELS.get(engine_name, engine_name)
    problems: list[str] = []
    hints: list[str] = []
    for err in exc.errors():
        problems.append(_describe_validation_entry(label, err))
        loc = tuple(err.get("loc") or ())
        hint = _VALIDATION_HINTS.get((engine_name, str(loc[0]))) if loc else None
        if hint and hint not in hints:
            hints.append(hint)
    if not problems:  # pragma: no cover - a ValidationError always has entries
        problems.append("An input failed validation.")

    downstream = [_ENGINE_LABELS.get(n, n) for n in _downstream_engines(engine_name)]
    if downstream:
        verb = "were" if len(downstream) > 1 else "was"
        stops = f"The model stops here and {_join_labels(downstream)} {verb} not run."
    else:
        stops = "The model stops here; no other model depends on it."
    if not hints:
        hints.append(f"Check the assumptions feeding the {label} model, then re-run.")

    human = " ".join(
        [
            f"{label}: {' '.join(problems)}",
            stops,
            "Your saved assumptions were kept.",
            *hints,
        ]
    )
    return human


def _engine_error_text(engine_name: str, exc: BaseException) -> str:
    """The ``error`` string persisted on a failed engine row — USER-FACING.

    pydantic ``ValidationError`` → the plain-language form above (built from
    the error entries' ``loc`` / ``type`` / ``ctx`` — field names and bounds,
    never the raw pydantic text). Every other exception → a generic sentence
    naming the exception TYPE only: ``str(exc)`` can carry a connection string,
    SQL or a file path and goes to the logger / ``report_alert`` instead
    (security review, 2026-10-30). A bug in the formatter itself must never
    mask the engine failure, so it falls back to the generic sentence.
    """
    if isinstance(exc, ValidationError):
        try:
            return _humanize_engine_validation_error(engine_name, exc)
        except Exception:  # message-only path; never mask the engine failure
            logger.exception(
                "could not humanize validation error for engine %s", engine_name
            )
    label = _ENGINE_LABELS.get(engine_name, engine_name)
    return (
        f"{label}: the model raised {type(exc).__name__} and did not produce "
        f"an output. The failure has been reported; your saved assumptions "
        f"were kept."
    )


# ─────────────────── Identity inputs + labelled defaults ───────────────────

#: The deal's IDENTITY inputs: the figures that describe THIS property and
#: have no legitimate industry default. Production carries NO value for
#: them — they come from the deal row, an extracted OM or an analyst
#: override, or the dependent engines refuse to run
#: (``ReasonCode.MISSING_IDENTITY_INPUTS``). Until 2026-10-30 the loader
#: seeded 132 keys / $36.4M from the Kimpton demo fixture and a deal that
#: carried neither ran as a 132-key $36.4M hotel; that seed set is now a test
#: fixture (``tests/fixtures/kimpton_seed.py``) injected through
#: ``run_all_engines(..., assumptions=...)``.
IDENTITY_INPUT_KEYS: tuple[str, ...] = ("keys", "purchase_price")

#: FON-116 — the loader-context key under which ``_load_engine_inputs``
#: publishes the tenant's :class:`TenantDataPolicies` (the CoStar licensing
#: gate). Metadata like ``__sources__``: filtered by every serializer, read by
#: no engine. The topline resolvers (topline PR 3) take it as ``policy``.
DATA_POLICY_KEY = "__data_policy__"
#: FON-116 / FON-117 — the loader-level ``topline_status`` block (served by
#: ``GET /deals/{id}/assumption_sources``; ``services.topline``).
TOPLINE_STATUS_KEY = "__topline_status__"
#: FON-130 — the twelve-month basis statement's own revenue total and expense lines.
T12_STATEMENT_KEY = "__t12_statement__"
#: FON-116 staged rollout (temporary) — the topline mode the loader ran and
#: the growth-only per-year growth record, for the revenue input builder.
TOPLINE_MODE_KEY = "__topline_mode__"
GROWTH_PROVENANCE_KEY = "__topline_growth_provenance__"
#: FON-121 review I1 — why a stored ``acquisition_month_offset`` was not
#: applied (the deal's close date sets the deal years); echoed on Returns.
DEAL_YEAR_TIMING_NOTE_KEY = "__deal_year_timing_note__"

#: Which identity inputs each engine reads DIRECTLY off ``base`` (the
#: ``base["keys"]`` / ``base["purchase_price"]`` reads in ``_build_input_for``).
#: :func:`identity_inputs_needed` closes this over ``ENGINE_DEPS`` so an
#: engine downstream of a refusing engine refuses for the same reason.
_ENGINE_DIRECT_IDENTITY_INPUTS: dict[str, frozenset[str]] = {
    "revenue": frozenset({"keys"}),
    "capital": frozenset({"keys", "purchase_price"}),
    "returns": frozenset({"purchase_price"}),
    "sensitivity": frozenset({"purchase_price"}),
}


def identity_inputs_needed(engine_name: str) -> frozenset[str]:
    """Identity inputs ``engine_name`` needs, directly or through an upstream
    engine whose output it consumes."""
    needed: set[str] = set(_ENGINE_DIRECT_IDENTITY_INPUTS.get(engine_name, ()))
    for dep in ENGINE_DEPS.get(engine_name, ()):
        needed |= identity_inputs_needed(dep)
    return frozenset(needed)


def missing_identity_inputs(base: Mapping[str, Any]) -> tuple[str, ...]:
    """The identity inputs ``base`` does not carry, in declaration order."""
    return tuple(
        key for key in IDENTITY_INPUT_KEYS if base.get(key) in (None, "")
    )


#: Review I-5 — the Year-1 occupancy / ADR basis of the revenue engine. Like
#: the identity inputs they have NO default: they come from the analyst, the
#: topline (benchmark × penetration × ramp) or the T-12, or the revenue engine
#: and every engine consuming its output refuse (``no_revenue_basis``).
REVENUE_BASIS_KEYS: tuple[str, ...] = ("starting_occupancy", "starting_adr")

#: The sentence every ``no_revenue_basis`` surface prints, by topline mode.
#: With the benchmark switch off (FON-116 growth-only) an STR report does not
#: set Year 1, so the guidance must not send the analyst to upload one.
REVENUE_BASIS_GUIDANCE_BENCHMARK = "Upload a T-12 or STR report, or enter Year-1 occupancy and ADR"
REVENUE_BASIS_GUIDANCE_GROWTH_ONLY = "Upload a T-12, or enter Year-1 occupancy and ADR"


def revenue_basis_guidance() -> str:
    """The guidance sentence for the topline mode in force."""
    from .topline import topline_mode

    if topline_mode() == "benchmark":
        return REVENUE_BASIS_GUIDANCE_BENCHMARK
    return REVENUE_BASIS_GUIDANCE_GROWTH_ONLY


def revenue_basis_needed(engine_name: str) -> bool:
    """Does ``engine_name`` need the Year-1 occupancy / ADR basis — the revenue
    engine itself, or any engine whose input chain runs through it?"""
    if engine_name == "revenue":
        return True
    return any(revenue_basis_needed(dep) for dep in ENGINE_DEPS.get(engine_name, ()))


def missing_revenue_basis(base: Mapping[str, Any]) -> tuple[str, ...]:
    """The basis keys ``base`` does not carry, sorted (the failure's ``missing``)."""
    return tuple(sorted(key for key in REVENUE_BASIS_KEYS if base.get(key) in (None, "")))


def _missing_revenue_basis_message(missing: Sequence[str]) -> str:
    names = {"starting_occupancy": "Year-1 occupancy", "starting_adr": "Year-1 ADR"}
    what = " or ".join(names.get(k, k) for k in sorted(missing, reverse=True))
    from .topline import topline_mode

    sources = (
        "no T-12, no STR or market benchmark and no analyst value sets it"
        if topline_mode() == "benchmark"
        else "no T-12 and no analyst value sets it"
    )
    return (
        f"The deal has no {what} basis — {sources}. {revenue_basis_guidance()} on the "
        "Future P&L, and run the model again — the model never substitutes a placeholder rate."
    )


class EngineFailure(BaseModel):
    """Why an engine row landed ``status='failed'`` — typed, persisted.

    ``reason`` is one of the engine-run members of :class:`ReasonCode` (the
    web reads ``failures: [{engine, reason, message, ...}]``):

    * ``missing_identity_inputs`` — ``missing`` lists the identity inputs the
      engine needs and the deal does not carry;
    * ``load_error`` — reading the deal's data failed; ``exception_type`` names
      the exception; the run was NOT attempted on defaults;
    * ``engine_skipped`` — an upstream engine did not complete;
    * ``engine_error`` — the engine raised; ``exception_type`` names it.

    ``message`` is the sentence the UI may print (it is also what the
    ``error`` column holds). Serialized into ``engine_outputs.failure`` and
    carried on every run surface (``GET …/engines/run/{run_id}``,
    ``GET …/engines``, ``POST …/engines/{name}/run``, scenario runs) so the
    web can render "not available" with the reason instead of a blank.
    """

    model_config = {"extra": "forbid"}

    engine: str
    reason: ReasonCode
    message: str
    missing: list[str] = []
    exception_type: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


#: The engine-row status of an engine that does not apply to the deal as
#: configured (B5: the partnership waterfall on a deal without complete
#: partnership terms). NOT a failure: it never appears in ``failures``, never
#: counts toward ``engine_failures_last_hour``, and a run whose only
#: non-complete engine is ``not_applicable`` is complete.
STATUS_NOT_APPLICABLE = "not_applicable"


def _revenue_basis_failure(engine_name: str, base: Mapping[str, Any]) -> EngineFailure | None:
    """The typed ``no_revenue_basis`` failure for ``engine_name``, or None."""
    if not revenue_basis_needed(engine_name):
        return None
    missing = missing_revenue_basis(base)
    if not missing:
        return None
    return EngineFailure(
        engine=engine_name,
        reason=ReasonCode.NO_REVENUE_BASIS,
        message=_missing_revenue_basis_message(missing),
        missing=list(missing),
    )


class EngineNotApplicable(BaseModel):
    """Why an engine row landed ``status='not_applicable'`` — typed, persisted
    (in the ``failure`` column, read back as ``not_applicable``).

    ``reason`` is ``not_applicable`` (the deal carries none of the terms the
    engine needs) or ``awaiting_analyst`` (it carries some, and the analyst
    has to finish entering them). ``missing`` names the absent term groups;
    ``incomplete`` names each half-entered item in words ("Tier 3 has a GP
    split but no hurdle"). ``message`` is the sentence the UI prints.
    """

    model_config = {"extra": "forbid"}

    engine: str
    reason: ReasonCode
    message: str
    missing: list[str] = []
    incomplete: list[str] = []
    # Set only when the stored GP / LP ownership is what blocks the engine:
    # the two shares exactly as the deal stores them (``None`` = not stored),
    # so the tab shows the values that fail rather than a derived complement.
    ownership: dict[str, float | None] | None = None

    def as_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class EngineInputsLoadError(RuntimeError):
    """Raised by the non-persisting paths (``run_returns_preview``) when the
    deal's data could not be read; carries the typed ``load_error``
    :class:`EngineFailure` (``report_alert`` has already fired). The
    persisting runners record the failure row instead of raising."""

    def __init__(self, failure: EngineFailure) -> None:
        self.failure = failure
        super().__init__(failure.message)


class MissingIdentityInputsError(LookupError):
    """Raised by the non-persisting paths (``run_returns_preview``) when the
    deal lacks an identity input; the persisting runners record an
    :class:`EngineFailure` row instead of raising."""

    #: The typed reason the app-level handler answers with (422).
    reason: ReasonCode = ReasonCode.MISSING_IDENTITY_INPUTS

    def __init__(self, missing: tuple[str, ...]) -> None:
        self.missing = list(missing)
        super().__init__(_missing_identity_message(missing))


class MissingRevenueBasisError(MissingIdentityInputsError):
    """Review I-5 — the revenue chain has no Year-1 occupancy / ADR basis.
    A subclass so every in-memory path that already answers the identity
    refusal (422) answers this one too, with its own reason and message."""

    reason = ReasonCode.NO_REVENUE_BASIS

    def __init__(self, missing: tuple[str, ...]) -> None:
        self.missing = list(missing)
        LookupError.__init__(self, _missing_revenue_basis_message(missing))


#: Where the analyst enters each identity input, in the words the refusal
#: prints (W5 "price"). The price has an editor on Overview (Entry Valuation)
#: and on CAPEX (Deal Summary — rendered even when the capital engine has no
#: output); the key count is edited on CAPEX. Both write the inputs the loader
#: reads (``field_overrides.purchase_price`` / ``deals.keys``).
_IDENTITY_INPUT_ENTRY: dict[str, tuple[str, str]] = {
    "keys": ("key count", "the deal's CAPEX tab"),
    "purchase_price": ("purchase price", "the deal's Overview or CAPEX tab"),
}


def _missing_identity_message(missing: tuple[str, ...] | frozenset[str]) -> str:
    keys = sorted(missing)
    names = [_IDENTITY_INPUT_ENTRY.get(k, (k, "the deal"))[0] for k in keys]
    steps = [
        f"enter the {label} on {where}"
        for label, where in (_IDENTITY_INPUT_ENTRY.get(k, (k, "the deal")) for k in keys)
    ]
    guidance = ", ".join(steps) + ("," if len(steps) > 1 else "")
    return (
        f"The deal has no {' or '.join(names)}. {guidance[0].upper()}{guidance[1:]} "
        f"and run the model again — the model never substitutes a placeholder "
        f"property."
    )


def _default_assumptions() -> dict[str, Any]:
    """The labelled DEFAULT assumptions — every key the loader may leave on
    ``SOURCE_SEED`` when no document, deal-row value or override supplies it.

    Each is a suggestion a reader can see as such: the loader badges it
    ``seed`` and ``_seed_reasons`` says why (``no_document`` / ``no_source``),
    and the UI / exports carry that provenance. The identity inputs
    (``IDENTITY_INPUT_KEYS``) are deliberately ABSENT — they have no default.
    ``soft_costs`` / ``contingency`` are 0 (FON-44: zero uses are omitted;
    an analyst who carries them enters the amounts explicitly).
    """
    return {
        # Review I-5 (W5 topline fix) — NO Year-1 occupancy / ADR seed. The
        # 76.2% / $385 that used to sit here were the Kimpton demo's rates: a
        # deal with no T-12, no STR / market benchmark and no analyst value ran
        # as a Kimpton-priced hotel. ``REVENUE_BASIS_KEYS`` have no default;
        # without a basis the revenue engine (and everything on it) refuses
        # with ``no_revenue_basis``.
        # FON-116 / FON-117 (topline v2) — NO growth seed. The 0.8% / 4.0% /
        # 4.5% occupancy / ADR / RevPAR growth that used to sit here was applied
        # to every deal as if it were the market's; growth now comes from the
        # analyst or a market forecast (``services.topline_growth``) and is
        # otherwise unavailable (held flat, with a labelled 4.5% suggestion).
        "fb_revenue_per_occupied_room": 88.0,
        "other_revenue_pct_of_rooms": 0.065,
        "hold_years": 5,
        "hotel_type": "lifestyle",
        "fb_ratio": 0.29,
        "other_ratio": 0.06,
        "mgmt_fee_pct": 0.03,
        "ffe_reserve_pct": 0.04,
        "expense_growth": 0.035,
        "grow_opex_independently": True,
        "renovation_budget": 5_280_000,
        # FON-44 (D2) — no universal soft-cost / contingency allowance. The
        # 528K/528K pair was a demo-fixture leftover that landed on EVERY
        # deal as two extra Sources & Uses lines (+$1.056M of total uses and
        # of the unlevered basis). Zero means the lines are omitted (the
        # capital engine filters zero uses); an analyst who carries them
        # enters the amounts explicitly. ``working_capital`` stays — it is a
        # real use the source models carry. (The two dollar figures above and
        # here, renovation budget and working capital, are the remaining
        # non-ratio defaults; see the go-live plan for their follow-up.)
        "soft_costs": 0.0,
        "contingency": 0.0,
        "working_capital": 500_000,
        "closing_costs_pct": 0.02,
        "loan_costs_pct": 0.015,
        "ltv": 0.65,
        "interest_rate": 0.068,
        "amortization_years": 30,
        "term_years": 5,
        "interest_only_years": 0,
        "exit_cap_rate": 0.07,
        "selling_costs_pct": 0.02,
        # FON-67 — transfer/recordation tax on exit (0 unless the analyst sets it).
        "transfer_tax_pct": 0.0,
        # B5 / C3 (go-live audit) — NO partnership terms here. The GP / LP
        # split, the preferred return and the promote tiers come only from an
        # analyst override or an extracted partnership document; without them
        # the partnership engine reports ``not_applicable``. There is no
        # platform suggestion for any of them.
    }


# ──────────────────────────── Loading inputs ──────────────────────────


# Source labels for the assumption-provenance map. The web app uses
# them verbatim as badge text on the Returns / Investment / Overview
# views so analysts can see which numbers are seed defaults vs which
# are grounded in extracted/uploaded data.
SOURCE_SEED = "seed"
SOURCE_DEAL_ROW = "deal_row"
# FON-118 / FON-44 (2026-10-30) — the hold default a development-like deal
# type carries (7 years ground-up, 6 adaptive reuse; see
# ``services.deal_type``). A labelled SUGGESTION: the web badges it
# "Default for development deals — confirm" and every analyst / scenario /
# request-body ``hold_years`` override overwrites it in the routing loop.
SOURCE_DEAL_TYPE_DEFAULT = "deal_type_default"
#: ``deals.deal_type`` parked on ``base`` (a deal COLUMN, like
#: ``reopening_date``), read by the returns input builder for the
#: development-like row label and by nothing else.
DEAL_TYPE_KEY = "deal_type"
SOURCE_T12_ACTUAL = "t12_actual"
SOURCE_CBRE_HORIZONS = "cbre_horizons"
# FON-109 — the loader no longer stamps this: a P&L benchmark is a
# suggestion the analyst applies (then it reads ``analyst_override``). The
# label stays for older persisted runs / exports that carry it.
SOURCE_PNL_BENCHMARK = "pnl_benchmark"
# Wave 2 P2.7 — analyst's in-house portfolio benchmark. Outranks
# ``pnl_benchmark`` (generic HostStats default) and ``cbre_horizons``
# (market-wide CBRE Horizons benchmark) for op-ratios because a firm's
# own portfolio P&L is the most credible peer set for hotels they
# already operate. Outranked only by ``t12_actual`` (subject's own
# historical P&L) and ``analyst_override`` (explicit analyst intent).
# See ``apps/worker/app/services/op_ratio_precedence.py``.
SOURCE_PORTFOLIO_PNL = "portfolio_pnl"
# C12 — the one exit-cap-from-comps provenance label, owned by the comp-sales
# module that owns the derivation (``exit_cap_from_comps``).
SOURCE_OM_COMPS = EXIT_CAP_COMPS_SOURCE
SOURCE_OM_BROKER = "om_broker"
SOURCE_ANALYST_OVERRIDE = "analyst_override"
# Wave 2 P2.1 / A9 (go-live audit) — institutional revenue segmentation. When
# the deal has an STR_SEGMENTATION extraction the loader builds a
# ``segments: list[RevenueSegment]`` on the revenue engine input and badges
# EACH segment field by where it came from: ``SOURCE_STR_SEGMENTATION`` when
# the report states it (grounded), ``SOURCE_PLATFORM_DEFAULT_SEGMENTATION``
# when a platform default filled it (channel costs, the 60/30/10 transient
# split, the per-segment ADR ratios). Until 2026-10-30 every field — invented
# or not — carried ``str_segmentation_default``, a label that read as STR
# data; it is kept only so runs persisted before then still resolve.
SOURCE_STR_SEGMENTATION = "str_segmentation"
SOURCE_PLATFORM_DEFAULT_SEGMENTATION = "platform_default_segmentation"
SOURCE_STR_SEGMENTATION_DEFAULT = "str_segmentation_default"  # legacy only
# Wave 2 P2.4 — structured PIP displacement (``pip_displacement.*``).
# Wave 2 P2.5 — capex three-bucket (``capex_plan.*``). ``SOURCE_PIP_USER``
# covers analyst override on both the PIP-displacement and PIP-cost legs;
# the rest tag the FF&E reserve and discretionary-ROI legs.
SOURCE_PIP_OM = "pip_om"
SOURCE_PIP_USER = "pip_user"
# FON-101 — the renovation budget read off a separate PIP / CapEx document
# (``capex_plan.pip.total_usd`` on a CAPEX extraction in the PIP lane —
# ``doc_subtype`` ``pip`` or untagged; Historic / Future CapEx are reference
# only). Outranks ``om_broker`` for ``renovation_budget``; among
# several documents the latest plan date wins. The string is owned by
# ``services.renovation_budget`` (one definition, imported at the top of
# this module) and listed here next to its siblings for the reader.
assert SOURCE_PIP_DOCUMENT == "pip_document"
SOURCE_CAPEX_FFE_DEFAULT = "capex_ffe_default"
SOURCE_ROI_USER = "roi_user"
# Wave 3 W3.3 — STR forward-forecast seed. When the analyst opts in via
# ``revenue_seed_from_str_forecast=True`` the revenue engine's
# ``starting_occupancy`` + ``starting_adr`` are seeded from the BASE
# scenario's Month-12 STRMonth so the rooms-revenue projection inherits
# the forecast's bottom-up math (rather than the T-12 / Kimpton seed).
# Default is OFF — no regression to existing deals.
SOURCE_STR_FORECAST = "str_forecast"
# FON-61 (61.2) — one id used to carry THREE provenances: the Market tab's
# comp-set blended rates, the subject property's own TTM actual, and the BASE
# forward forecast's Month-12 point. Clicking Base Year Occupancy therefore
# said "STR forecast" about a figure that is the subject's TTM ACTUAL. The id
# is split three ways and each seed path stamps the one it actually took;
# ``SOURCE_STR_FORECAST`` now means the forward projection and nothing else.
# The VALUE is untouched on every branch — this changes labels and badges only.
SOURCE_STR_SUBJECT_TTM = "str_subject_ttm"
SOURCE_STR_COMP_SET = "str_comp_set"
# Every id that says "the Year-1 rates are on an STR basis". Read this, never a
# single equality — the web has the matching ``isStrBasisSource`` helper.
STR_BASIS_SOURCES: frozenset[str] = frozenset(
    {SOURCE_STR_FORECAST, SOURCE_STR_SUBJECT_TTM, SOURCE_STR_COMP_SET}
)
# FON-61 (D4) — the STR seed is never silent. When the analyst has flipped
# ``revenue_seed_from_str_forecast`` on but the seed cannot populate (no
# STR_TREND extraction, coverage too low, or a loader failure) the flag key is
# tagged with this label. The UI must never show the seed as "active" unless
# ``starting_occupancy`` / ``starting_adr`` carry one of ``STR_BASIS_SOURCES``.
SOURCE_STR_UNAVAILABLE = "str_forecast_unavailable"
# FON-61 (D4) — the Market tab's "Use STR rates" writes EXPLICIT
# ``starting_occupancy`` / ``starting_adr`` field_overrides (exactly the
# numbers the Market card shows) carrying this note. The loader recognizes
# the note and badges those keys ``SOURCE_STR_COMP_SET`` rather than a
# generic analyst override, so the provenance is honest about where the
# Year-1 rates came from — the comp set, not the subject's own performance.
STR_MARKET_OVERRIDE_NOTE = "STR comp-set market rates (Market tab)"
_STR_SEEDED_KEYS: tuple[str, ...] = ("starting_occupancy", "starting_adr")
# FON-69 — ``adr_growth`` DERIVED from an analyst RevPAR-growth override. The
# revenue engine grows rooms revenue by occupancy_growth x adr_growth only;
# ``revpar_growth`` on its own reaches the returns engine as terminal-NOI
# growth (and the resort-fee growth fallback), so a Scenario / Projections
# edit of RevPAR growth never moved operating NOI. When ``revpar_growth`` is
# overridden and ``adr_growth`` is NOT, the loader derives
#     adr_growth = (1 + revpar_growth) / (1 + occupancy_growth) - 1
# and tags it with this label ("derived from RevPAR growth").
SOURCE_DERIVED_FROM_REVPAR_GROWTH = "derived_from_revpar_growth"
# FON-116 / FON-117 — a Year-1 rate set by the topline (benchmark × penetration
# × ramp, ``services.topline``). The benchmark's own source (STR comp set,
# CoStar submarket, …) and its rows travel on ``topline_status.benchmark``.
SOURCE_TOPLINE_BENCHMARK = "topline_benchmark"
# FON-66 Slice B — partnership/JV terms extracted from an uploaded
# PARTNERSHIP-classified document (ownership split, preferred return, promote
# waterfall). An analyst override wins over it. B5 — there is no seed beneath
# it: without either, the partnership engine reports ``not_applicable``.
SOURCE_PARTNERSHIP_DOC = "partnership_doc"
# Review I-1 (2026-11) — fee terms read off the deal's hotel management
# agreement (an extracted LEASES / CONTRACT document): the base management fee
# %, the FF&E reserve %, and an incentive fee whose basis the model supports.
SOURCE_MANAGEMENT_AGREEMENT = "management_agreement"
# Phase 2.1 (as-of gate) — the market-report siblings of
# ``str_forecast_unavailable``. A CBRE Horizons report or an OM comp table
# published AFTER the deal's underwriting as-of date is not knowable at that
# date, so the loader refuses it and the key keeps its prior (seed) value
# with an honest "unavailable" badge + a ``not_knowable_as_of`` reason.
# Both labels are inert unless the deal carries an explicit
# ``underwriting_as_of`` override (never ``acquisition_close_date`` — see
# ``_underwriting_as_of_from``).
SOURCE_CBRE_HORIZONS_UNAVAILABLE = "cbre_horizons_unavailable"
SOURCE_OM_COMPS_UNAVAILABLE = "om_comps_unavailable"


# ───────────────────────── Phase 2.1 — source fields ──────────────────────


@dataclass(frozen=True)
class SourceField:
    """The extraction ROW that supplied one assumption value.

    ``resolution`` is the registry's :class:`~app.ontology.registry.Resolution`
    describing the row (concept / scope / basis / unit / page); the three
    extra members are the identity the registry cannot know — which document
    and which extraction result the row came off, and that document's
    ``report_as_of`` (``None`` = the column is absent or NULL, i.e. unknown).

    The loaders keep returning their plain ``dict[str, float]``; the parallel
    ``dict[str, SourceField]`` only appears when a caller passes
    ``with_provenance=True``, so every existing caller and test is untouched.
    """

    resolution: Resolution
    document_id: str | None = None
    extraction_result_id: str | None = None
    as_of: str | None = None
    #: Extra derivation facts carried on the wire only when set (e.g. the
    #: comp lookback anchor behind a comp-derived exit cap).
    extra: tuple[tuple[str, Any], ...] = ()

    def as_dict(self) -> dict[str, Any]:
        """The wire shape of one ``__source_fields__`` entry."""
        r = self.resolution
        return dict(self.extra) | {
            "document_id": self.document_id,
            "extraction_result_id": self.extraction_result_id,
            "field_name": r.field_name,
            "source_page": r.source_page,
            "concept": r.concept,
            "scope": r.scope,
            "basis": r.basis,
            "doc_type": r.doc_type,
            "as_of": self.as_of,
        }


def _row_provenance(
    *,
    canonical: str,
    field: Mapping[str, Any],
    value: Any,
    doc_type: str | None,
    document_id: Any = None,
    extraction_result_id: Any = None,
    as_of: Any = None,
) -> SourceField:
    """Describe one extraction row as a :class:`SourceField`.

    The row has ALREADY been chosen by the loader's ``field_catalog`` alias
    match — this only classifies it. ``concept_for_path`` gives the registry
    concept + basis + scope for the raw path; when the registry does not know
    the path (the catalog is a gated subset, so this is possible) we fall back
    to the loader's own canonical key with ``unknown`` basis / scope rather
    than inventing a classification.
    """
    name = str(field.get("field_name") or "").strip()
    dt = (doc_type or "").strip().upper() or None
    classified = concept_for_path(name, doc_type=dt) if name else None
    if classified is not None:
        concept, basis, scope = classified
    else:
        concept, basis, scope = canonical, "unknown", "unknown"
    page = field.get("source_page")
    conf = field.get("confidence")
    reviewed = field.get("reviewed")
    return SourceField(
        resolution=Resolution(
            concept=concept,
            value=value,
            field_name=name or None,
            source_page=int(page) if isinstance(page, int) else None,
            unit=field.get("unit") if isinstance(field.get("unit"), str) else None,
            confidence=float(conf) if isinstance(conf, (int, float)) else None,
            reviewed=reviewed if isinstance(reviewed, str) else None,
            doc_type=dt,
            scope=scope,
            basis=basis,
            reason=None,
            candidates=(),
        ),
        document_id=str(document_id) if document_id else None,
        extraction_result_id=(
            str(extraction_result_id) if extraction_result_id else None
        ),
        as_of=_as_iso_date(as_of),
    )


def _derived_provenance(
    *,
    concept: str,
    value: Any,
    doc_type: str | None,
    basis: str = "unknown",
    document_id: Any = None,
    extraction_result_id: Any = None,
    as_of: Any = None,
) -> SourceField:
    """Provenance for a value DERIVED from more than one row (a CAGR over a
    forecast curve, an even-count median). ``field_name`` / ``source_page``
    are ``None`` on purpose — no single row carries the number — but the
    document identity is real, so click-to-source still lands on the report.
    """
    return SourceField(
        resolution=Resolution(
            concept=concept,
            value=value,
            field_name=None,
            source_page=None,
            unit=None,
            confidence=None,
            reviewed=None,
            doc_type=(doc_type or "").strip().upper() or None,
            scope="unknown",
            basis=basis,
            reason=None,
            candidates=(),
        ),
        document_id=str(document_id) if document_id else None,
        extraction_result_id=(
            str(extraction_result_id) if extraction_result_id else None
        ),
        as_of=_as_iso_date(as_of),
    )


def _as_iso_date(value: Any) -> str | None:
    """``YYYY-MM-DD`` for a date / datetime / ISO string; ``None`` otherwise.

    ``documents.report_as_of`` is being added by another builder right now
    (``services/as_of.py::derive_report_as_of``); until it lands every read
    yields ``None``, which the as-of gate reads as "unknown", never as a
    refusal.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str) and value.strip():
        try:
            return date.fromisoformat(value.strip()[:10]).isoformat()
        except ValueError:
            return None
    return None


def _as_of_date(value: Any) -> date | None:
    """The parsed ``date`` behind :func:`_as_iso_date` (``None`` = unknown)."""
    iso = _as_iso_date(value)
    return date.fromisoformat(iso) if iso else None


def _underwriting_as_of_from(overrides: Mapping[str, Any] | None) -> date | None:
    """The deal's EXPLICIT underwriting as-of date, or ``None``.

    Only ``underwriting_as_of`` counts. ``acquisition_close_date`` is
    deliberately NOT a fallback: it is a modelling input, not a knowledge
    horizon. On the live QA deal e577f547 it is 2021-06-01 (the deal
    reconciles to a historical model) while the STR / CoStar material is
    from 2025 — treating the close date as the as-of would refuse every one
    of those documents and blank the Market tab on a deal mid-QA.

    ``None`` — the case for every deal today — makes the whole as-of gate
    inert: no loader changes behaviour, no source label flips, no
    ``not_knowable_as_of`` reason is attached.
    """
    if not overrides:
        return None
    return _as_of_date(overrides.get("underwriting_as_of"))


def _is_after_as_of(
    report_as_of: Any, precision: Any, as_of: date | None
) -> bool:
    """True when a document is dated strictly AFTER the underwriting date
    **at the document's own precision**.

    ``documents.report_as_of_precision`` is ``day | month | quarter | year``.
    The as-of builder dates a report to the END of its known period — a May
    2025 STAR report with only a ``report_year`` becomes ``2025-12-31`` at
    ``year`` precision — so comparing those raw dates would refuse a report
    that is perfectly knowable. We therefore compare year-to-year for
    ``year``, quarter-to-quarter for ``quarter``, month-to-month for
    ``month``, and only day-to-day for ``day`` (and for a NULL precision,
    which means the date is exact). A ``year``-precision document whose year
    EQUALS the underwriting year is admitted.

    An unknown (missing column / NULL / unparseable) ``report_as_of`` is
    never "after" — the gate is a flag, not a refusal, in that case. That
    keeps Sam's numbers on every deal whose documents predate the column.
    """
    if as_of is None:
        return False
    reported = _as_of_date(report_as_of)
    if reported is None:
        return False
    prec = str(precision or "").strip().lower()
    if prec == "year":
        return reported.year > as_of.year
    if prec == "quarter":
        return (reported.year, (reported.month - 1) // 3) > (
            as_of.year,
            (as_of.month - 1) // 3,
        )
    if prec == "month":
        return (reported.year, reported.month) > (as_of.year, as_of.month)
    return reported > as_of


_REPORT_AS_OF_CACHE_KEY = "fondok_documents_has_report_as_of"
#: The as-of SELECT columns for a caller that does not need them at all.
_NO_AS_OF_COLS = "NULL AS report_as_of, NULL AS report_as_of_precision"


async def _documents_has_report_as_of(session: AsyncSession) -> frozenset[str]:
    """Which as-of columns ``documents`` carries on the live schema.

    Introspects the catalog rather than probing with a SELECT: a failed
    statement inside an open transaction poisons the session, and this runs
    on the hot ``_load_engine_inputs`` path. Any failure answers "none", so
    a missing column degrades to "as-of unknown" instead of an error.

    Memoised on ``session.info`` so one ``_load_engine_inputs`` pass asks
    once, not once per loader.
    """
    try:
        cached = session.info.get(_REPORT_AS_OF_CACHE_KEY)
    except Exception:  # noqa: BLE001
        cached = None
    if isinstance(cached, frozenset):
        return cached
    answer = await _probe_report_as_of(session)
    try:
        session.info[_REPORT_AS_OF_CACHE_KEY] = answer
    except Exception:  # noqa: BLE001
        pass
    return answer


async def _probe_report_as_of(session: AsyncSession) -> frozenset[str]:
    """Which of the two as-of columns exist on ``documents`` right now."""
    wanted = {"report_as_of", "report_as_of_precision"}
    try:
        from ..config import get_settings as _gs

        is_sqlite = str(_gs().async_database_url).startswith("sqlite")
    except Exception:  # noqa: BLE001
        is_sqlite = False
    try:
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
    except Exception:  # noqa: BLE001
        return frozenset()
    return frozenset(wanted & have)


async def _report_as_of_expr(session: AsyncSession) -> str:
    """The two as-of SELECT columns, aliased — real when the columns exist,
    NULL stand-ins otherwise.

    Every loader SELECT can then name ``report_as_of`` /
    ``report_as_of_precision`` unconditionally, and a schema without the
    columns (another builder is adding them right now) reads as "unknown".
    """
    have = await _documents_has_report_as_of(session)
    as_of = "d.report_as_of" if "report_as_of" in have else "NULL"
    prec = (
        "d.report_as_of_precision"
        if "report_as_of_precision" in have
        else "NULL"
    )
    return f"{as_of} AS report_as_of, {prec} AS report_as_of_precision"


def _is_str_market_note(note: Any) -> bool:
    """True when an override note marks the value as the STR comp-set market
    rate the Market tab seeded (see ``STR_MARKET_OVERRIDE_NOTE``).

    Tolerant of casing / whitespace so a hand-typed variant still badges
    correctly, but requires the note to lead with "STR" AND name the market
    or comp-set so an unrelated analyst note never masquerades as STR data.
    """
    if not isinstance(note, str):
        return False
    n = " ".join(note.lower().split())
    if not n.startswith("str"):
        return False
    return any(m in n for m in ("comp-set", "compset", "comp set", "market"))


# ──────────────── Stabilization Year (FON-41 / FON-59 #3) ─────────────
#
# The analyst's stabilized operating year, 1-based (model "Year 2" → 2). It is
# a persisted assumption on the deal's ``field_overrides``, NOT a deal column,
# and it is DISPLAY-ONLY: the expense engine publishes the stabilized block
# from it and nothing downstream reads that block, so setting or changing the
# year cannot move gross sale, either IRR, MOIC or terminal NOI. The guard is
# ``tests/test_stabilization_year.py::test_stabilization_year_does_not_move_returns``.
#
# It must trigger a FULL run (never a single-engine run) — the block lives on
# the expense output, and a lone re-run of one engine would re-fragment the
# canonical snapshot (FON-73).
STABILIZATION_YEAR_KEY = "stabilization_year"

# ──────────────── Exit NOI basis (FON-44 / R-059) ─────────────────────
#
# Which NOI the reversion caps. ``forward_12m`` (the default, and the only
# behavior before FON-44) = the exit year's NOI grown one more year;
# ``stabilized`` = the stabilized year's NOI grown to the exit year;
# ``sale_year`` (FON-44 addition, 2026-10-30) = the sale year's own Cash NOI,
# not grown. Arrives as a scalar ``field_overrides.exit_noi_basis`` through
# the generic routing branch; anything outside this allow-list reads as the
# default. Note: with ``stabilized`` selected, the stabilization year above
# DOES move returns — it is display-only on the other bases.
EXIT_NOI_BASIS_KEY = "exit_noi_basis"
_EXIT_NOI_BASES: frozenset[str] = frozenset({"forward_12m", "stabilized", "sale_year"})


def _coerce_exit_noi_basis(value: Any) -> str:
    """The allow-listed basis, or ``forward_12m``. Never a guess."""
    if isinstance(value, dict):
        value = value.get("value")
    if isinstance(value, str) and value.strip() in _EXIT_NOI_BASES:
        return value.strip()
    return "forward_12m"


def _timeline_months(value: Any) -> int | None:
    """A non-negative whole number of months, or ``None`` (not stated)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        months = int(float(value))
    except (TypeError, ValueError):
        return None
    return months if months >= 0 else None


def _construction_end_month(base: Mapping[str, Any]) -> int | None:
    """FON-118 — the last month of the ANALYST-STATED construction window.

    The window exists only when the analyst stated its duration (the
    Investment timeline override ``renovation_duration_months``); its start
    is ``renovation_start_offset_months`` or, exactly as the timeline does,
    the module default when not stated. ``None`` = no window stated, so the
    returns engine dashes no row for construction — a development deal with
    no stated window has no construction in the model.
    """
    duration = _timeline_months(base.get("renovation_duration_months"))
    if duration is None:
        return None
    start = _timeline_months(base.get("renovation_start_offset_months"))
    if start is None:
        start = RENOVATION_START_OFFSET_MONTHS
    return start + duration

# ──────────────── field_overrides keys that are NOT engine input ──────
#
# Some ``field_overrides`` entries are UI state the analyst persists on the
# deal, not assumptions any engine consumes. They are skipped BY NAME in the
# override-routing loop so nothing about their shape is load-bearing: an
# incidental type-check (the scalar guard drops non-scalars) is not a contract,
# and the day one of these becomes a scalar it would silently start reaching
# ``base`` and changing engine input.
#
# ``worksheet_layout`` — the Grounded Worksheet's per-deal row layout
# (relabel / split / reorder / memo). Presentation only; the worksheet's
# numbers come from the engines regardless of how its rows are arranged.
#
# ``market.selected_comps`` (FON-60 60.1) — which extracted transaction comps
# the analyst has included as comps. It is analyst CURATION of a display set:
# the Market tab recomputes its median $/key and cap-rate tiles from the
# selection, and no engine consumes it. It is also a LIST, and the scalar
# guard in the routing loop would drop it incidentally — which is exactly the
# accident this named skip exists to replace.
_OVERRIDE_NON_ENGINE_KEYS: frozenset[str] = frozenset(
    {"worksheet_layout", "market.selected_comps"}
)


# ──────────────── Reopening / re-flag date (FON-98) ───────────────────
#
# ``deals.reopening_date`` — a deal COLUMN (not a ``field_overrides`` key),
# parked on ``base`` so the expense and debt builders can hand the
# stabilization resolver both anchor inputs. Rani + Eshan: the stabilized
# year defaults to Year 3 of operations; for a material repositioning /
# re-flag that is counted from the reopening date, else from the acquisition
# close. Nothing else reads it.
REOPENING_DATE_KEY = "reopening_date"


def _iso_date_or_none(value: Any) -> str | None:
    """An ISO ``YYYY-MM-DD`` string for a date / ISO-string value, else None."""
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text_value = str(value).strip()
    try:
        return date.fromisoformat(text_value[:10]).isoformat()
    except ValueError:
        return None


def _stabilization_anchor_kwargs(base: Mapping[str, Any]) -> dict[str, str | None]:
    """The two anchor inputs the stabilization resolver takes (FON-98) —
    passed identically to the expense, debt and returns builders so all three
    resolve ONE default year."""
    return {
        "acquisition_close_date": _iso_date_or_none(
            base.get("acquisition_close_date")
        ),
        "reopening_date": _iso_date_or_none(base.get(REOPENING_DATE_KEY)),
    }


def _coerce_stabilization_year(value: Any) -> int | None:
    """A 1-based model year, or ``None``. Never a guess, never a clamp to 1."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, dict):
        # The OverridePanel's ``{value, note}`` shape, if it reaches here raw.
        value = value.get("value")
    if value in (None, ""):
        return None
    try:
        year = int(float(value))
    except (TypeError, ValueError):
        return None
    return year if year >= 1 else None


def _occupancy_by_year(accumulated: dict[str, BaseModel]) -> list[float] | None:
    """The revenue engine's projected occupancy path (index 0 = Year 1)."""
    revenue_out = accumulated.get("revenue")
    years = getattr(revenue_out, "years", None) if revenue_out else None
    if not years:
        return None
    return [yr.occupancy for yr in years]


def _adr_by_year(accumulated: dict[str, BaseModel]) -> list[float] | None:
    """The revenue engine's projected ADR path (index 0 = Year 1)."""
    revenue_out = accumulated.get("revenue")
    years = getattr(revenue_out, "years", None) if revenue_out else None
    if not years:
        return None
    return [yr.adr for yr in years]


def _stabilized_occupancy_assumption(base: dict[str, Any]) -> float | None:
    """The deal's post-ramp stabilized occupancy — the derivation signal.

    ``starting_occupancy`` IS the stabilized baseline in the revenue engine
    (only Year 1, and a PIP's recovery year, sit below it). Exactly what the
    debt builder passes for the stabilized DSCR / debt yield, so the two
    resolve the same year.
    """
    value = base.get("starting_occupancy")
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _is_shadow_override(prior: Any, new: Any) -> bool:
    """Is this override a SHADOW — the same value the deal already resolved to?

    FON-63 / FON-65. An analyst who opens a field to inspect it and clicks Save
    writes an override whose value is identical to the value that was already on
    screen. Presence of the key — not a changed value — is what used to stamp
    ``analyst_override``, so the Data Key dot flipped blue on a deal nobody had
    actually changed.

    Deliberately NON-destructive: the caller still assigns ``base[path]``, so
    every engine input (and therefore every engine output) is byte-identical.
    Only the provenance label changes — a shadow override reports the source the
    value really came from.

    Numbers compare at ``math.isclose(rel_tol=1e-9, abs_tol=1e-6)`` (tight
    enough that a genuinely changed assumption is never swallowed); strings
    compare after ``strip()``; ``None`` on either side alone is a real change.
    """
    if prior is None or new is None:
        return prior is None and new is None
    if isinstance(prior, bool) or isinstance(new, bool):
        return bool(prior) is bool(new)
    if isinstance(prior, (int, float)) and isinstance(new, (int, float)):
        return math.isclose(float(prior), float(new), rel_tol=1e-9, abs_tol=1e-6)
    if isinstance(prior, str) and isinstance(new, str):
        return prior.strip() == new.strip()
    if isinstance(prior, str) != isinstance(new, str):
        # One side is a string ("0.07") and the other a number — compare
        # numerically when the string parses, else treat as a real change.
        try:
            return math.isclose(
                float(prior), float(new), rel_tol=1e-9, abs_tol=1e-6  # type: ignore[arg-type]
            )
        except (TypeError, ValueError):
            return False
    return bool(prior == new)


def _stamp_override_source(
    sources: dict[str, str],
    applied: set[str],
    path: str,
    prior: Any,
    value: Any,
) -> None:
    """Record one applied analyst override.

    ``applied`` ALWAYS gets the path: behaviour that keys off "the analyst
    overrode this key" (the STR-seed re-badge, the FON-69 adr_growth
    derivation) must not change just because the value happens to equal its
    source. ``sources`` is stamped ``analyst_override`` only when the value
    actually differs from what the deal had resolved to.
    """
    applied.add(path)
    if not _is_shadow_override(prior, value):
        sources[path] = SOURCE_ANALYST_OVERRIDE


def _derive_adr_growth_from_revpar_override(
    base: dict[str, Any],
    sources: dict[str, str],
    override_paths: set[str] | None = None,
) -> None:
    """FON-69 — make an analyst ``revpar_growth`` override move operating NOI.

    Derives ``adr_growth`` ONLY when ``revpar_growth`` carries an analyst
    override (deal ``field_overrides``, a scenario, or the run request body)
    AND ``adr_growth`` does not — an analyst who set both keeps both (no
    double-apply). With no RevPAR override this returns without touching
    ``base`` / ``sources``, so every default run is byte-identical.
    """
    applied = override_paths or set()
    # An override whose value equals its source keeps its source badge
    # (``_stamp_override_source``) but is still an override for this purpose —
    # ``applied`` carries every key the override loop actually applied.
    if (
        sources.get("revpar_growth") != SOURCE_ANALYST_OVERRIDE
        and "revpar_growth" not in applied
    ):
        return
    if sources.get("adr_growth") == SOURCE_ANALYST_OVERRIDE or "adr_growth" in applied:
        return
    try:
        revpar_g = float(base.get("revpar_growth"))  # type: ignore[arg-type]
        occ_g = float(base.get("occupancy_growth", 0.0))
    except (TypeError, ValueError):
        return
    if not (math.isfinite(revpar_g) and math.isfinite(occ_g)) or occ_g <= -1.0:
        return
    derived = (1.0 + revpar_g) / (1.0 + occ_g) - 1.0
    # The revenue engine accepts adr_growth in [-50%, +50%]; outside that the
    # override is nonsensical — leave adr_growth alone rather than feed the
    # engine a value it would reject.
    if not math.isfinite(derived) or not (-0.50 <= derived <= 0.50):
        return
    base["adr_growth"] = derived
    sources["adr_growth"] = SOURCE_DERIVED_FROM_REVPAR_GROWTH


async def _load_engine_inputs(
    session: AsyncSession,
    deal_id: str,
    overrides: dict[str, Any] | None = None,
    scenario_id: str | None = None,
    *,
    tenant_id: str | None = None,
    assumptions: Mapping[str, Any] | None = None,
    scenario_overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve the underwriting assumptions for ``deal_id``.

    Strategy:
        1. Start from the labelled defaults (``_default_assumptions``) —
           which carry NO identity input (``IDENTITY_INPUT_KEYS``).
        2. Load the deal row (purchase_price, keys) when present, then every
           document-grounded source, then the deal's / scenario's persisted
           overrides, then the caller overrides from the API request body.
        3. An identity input still missing at the end is reported under
           ``__reasons__`` as ``missing_identity_inputs`` and left ABSENT from
           ``base``; the runners then refuse the dependent engines
           (``identity_inputs_needed``) instead of running on a seed.

    A failure to READ anything (the deal row, the overrides, an extraction
    table) propagates: the runners record it as a ``load_error`` failure and
    alert. Nothing here degrades a read error to "no document".

    ``assumptions`` — the ONE seam for an explicit, complete assumption set
    (``run_all_engines(..., assumptions=...)``): when given, NOTHING is read
    from the database — no deal row, no documents, no persisted overrides —
    and the dict is used as the base verbatim (every key badged ``seed``),
    with ``overrides`` layered on top exactly as the request body is on the
    database path. It exists for golden / fixture runs
    (``tests/fixtures/kimpton_seed.py`` → ``evals/baselines``); production
    callers never pass it.

    Also populates ``base["__sources__"]`` — a parallel dict mapping
    each canonical assumption key to its provenance label (one of the
    ``SOURCE_*`` constants above). Callers that build engine inputs
    pick specific keys with .get() and ignore the metadata; the
    ``GET /deals/{id}/assumption_sources`` endpoint reads it.

    Phase 2.1 adds two more ``__``-prefixed metadata keys, both additive
    and both invisible to the engines (``_build_input_for`` reads named
    keys; every serializer filters the ``__`` prefix):

    * ``base["__source_fields__"]`` — ``{assumption_key: {document_id,
      extraction_result_id, field_name, source_page, concept, scope, basis,
      doc_type, as_of}}``: the exact extraction row behind each grounded
      number. A derived number (a CAGR, an even-count median, a forecast
      point) names its document with ``field_name = None`` rather than
      pointing at a row that does not carry it.
    * ``base["__reasons__"]`` — ``{assumption_key: {"code": ReasonCode,
      "detail": str | None}}``: why a key is still a seed
      (``no_document`` / ``no_source`` / ``str_unavailable``), or what the
      as-of gate did (``not_knowable_as_of`` / ``as_of_unknown``), or that
      an identity input is missing (``missing_identity_inputs``).
    * ``base["__data_policy__"]`` (``DATA_POLICY_KEY``, FON-116) — the
      tenant's :class:`~app.tenants.TenantDataPolicies` (the CoStar
      licensing gate), loaded from the registry before any market loader
      runs. The loader-context seam the topline resolvers take as
      ``policy``; nothing reads it yet and it moves no number. On the
      explicit-assumptions seam it is the default policy (no registry read).

    Wave 3 W3.2: when ``scenario_id`` is set, the scenario's overrides
    merge on top of the deal's persisted ``field_overrides`` and feed
    the same override-routing loop the deal overrides use. Without a
    ``scenario_id`` the path is unchanged — running with the deal's
    base scenario id is byte-identical to running with no scenario_id
    at all (the base scenario carries an empty override list).

    ``scenario_overrides`` (FON-69, Sam 9-14 #2) — an UNSAVED scenario's
    override map, applied at exactly the points a persisted scenario's
    (``scenario_id``) would be: same precedence over the deal's
    ``field_overrides``, same routing loop (PIP / segment / capex paths,
    the RevPAR→ADR derivation). It is how the Scenario editor's pre-save
    Preview runs the full model on the overrides being typed, so the
    preview and the saved run cannot disagree. When given it replaces the
    ``scenario_id`` read; pass one or the other.
    """
    base = dict(assumptions) if assumptions is not None else _default_assumptions()
    # Every key starts marked as a seed; later steps overwrite the
    # source label as data sources land. Only the subset of keys the
    # web app surfaces gets badged — extras are tracked anyway so
    # downstream callers can introspect freely.
    sources: dict[str, str] = {k: SOURCE_SEED for k in base.keys()}
    # FON-63 — the senior origination fee joins the deal's assumption vocabulary
    # under the key the DEBT TAB edits, seeded from ``loan_costs_pct`` (1.50%).
    # Two consequences, both wanted: the provenance walk lands on an editable
    # field instead of a platform constant, and re-saving 1.50% unchanged has a
    # prior to compare against, so the shadow-override guard recognizes it
    # instead of minting a phantom analyst override. Re-resolved on the way out
    # (below) once every source and override has had its say.
    base[SENIOR_ORIGINATION_FEE_KEY] = _seed_senior_origination_fee_pct(base)
    sources[SENIOR_ORIGINATION_FEE_KEY] = SOURCE_SEED
    # Phase 2.1 — the row behind each grounded number, and the reason
    # behind each ungrounded one. Both additive; neither reaches an engine.
    source_fields: dict[str, SourceField] = {}
    reasons: dict[str, dict[str, Any]] = {}
    # Resolve tenant_id up-front so every helper below can scope its
    # SELECT. FON-93: the tenant is REQUIRED. The old fallback to
    # DEFAULT_TENANT_ID let a caller that forgot the tenant quietly read
    # the shared catch-all tenant's rows (and miss its own); every
    # production caller threads ``Depends(get_tenant_id)`` here, so a
    # ``None`` is a programming error — fail loud.
    if tenant_id is None:
        raise ValueError("_load_engine_inputs: tenant_id is required")
    effective_tenant = str(tenant_id)
    if assumptions is not None:
        # The explicit-assumptions seam: the caller supplied the complete set,
        # so no database read happens. Request-body overrides layer on top
        # exactly as they do on the database path.
        seam_paths: set[str] = set()
        if overrides:
            base.update(overrides)
            for k in overrides:
                sources[k] = SOURCE_ANALYST_OVERRIDE
            seam_paths = set(overrides)
            # FON-69 — a request-body RevPAR-growth override derives
            # adr_growth here too (no-op without one).
            _derive_adr_growth_from_revpar_override(base, sources)
        # FON-116 / FON-117 — the same topline step as the database path, with
        # no document rows (nothing is read on this seam): no benchmark, and
        # growth only where the caller's overrides set it.
        seam_reasons: dict[str, dict[str, Any]] = {}
        _apply_topline(
            base,
            sources,
            {},
            seam_reasons,
            seam_paths,
            rows=[],
            as_of=None,
            positioning=None,
            policy=TenantDataPolicies(),
            str_noted_keys=frozenset(),
            t12=None,
        )
        _apply_deal_year_timing(base, seam_reasons)
        _apply_revenue_basis(base, sources, {}, seam_reasons)
        _resolve_senior_origination_fee(base, sources)
        base["__sources__"] = sources
        base["__source_fields__"] = {}
        base["__reasons__"] = seam_reasons
        base[PARTNERSHIP_TERMS_VIEW_KEY] = _partnership_terms_view(base, sources)
        # No registry read on this path either: a complete, explicit
        # assumption set carries the default policy by construction.
        base[DATA_POLICY_KEY] = TenantDataPolicies()
        return base

    # FON-116 — the tenant's data policies (the CoStar licensing gate), read
    # BEFORE any market loader so the topline resolvers (next PR) can take
    # ``policy`` from the loader context. Today nothing below reads it and no
    # number moves; a registry outage propagates as a load error rather than
    # running a ``withhold`` tenant on ``allow``.
    data_policy = await load_tenant_data_policy(effective_tenant)

    # Phase 2.1 — the underwriting as-of date, resolved BEFORE the market
    # loaders run so a report published after it can be refused. Read from
    # the deal's persisted overrides, the active scenario, then the request
    # body (last write wins, same precedence the loop below uses).
    # ONLY an explicit ``underwriting_as_of`` counts — never
    # ``acquisition_close_date`` (see ``_underwriting_as_of_from``). With no
    # such key the whole gate is inert and every loader behaves as today.
    # B7 (2026-10-30): a failed override read propagates — the run fails
    # ``load_error``; the gate is never silently switched off.
    # The scenario overlay: the persisted scenario's overrides, or the unsaved
    # map the caller handed in (``scenario_overrides``). One reader for the
    # three places below that layer a scenario on the deal.
    has_scenario = bool(scenario_id) or scenario_overrides is not None

    async def _scenario_overlay() -> dict[str, Any]:
        if scenario_overrides is not None:
            return dict(scenario_overrides)
        if scenario_id:
            return await _load_scenario_overrides(
                session, scenario_id=scenario_id, tenant_id=effective_tenant
            )
        return {}

    as_of_overrides: dict[str, Any] = _normalize_override_shape(
        await _load_deal_overrides_raw(
            session, deal_id=deal_id, tenant_id=effective_tenant
        )
    )
    if has_scenario:
        as_of_overrides.update(await _scenario_overlay())
    if overrides:
        as_of_overrides.update(overrides)
    underwriting_as_of = _underwriting_as_of_from(as_of_overrides)

    # FON-98 — ``reopening_date`` is read only when the live schema has
    # the column (catalog probe, memoised on the session) so an old DB
    # keeps serving keys / purchase_price instead of losing the whole row.
    # A4 (2026-10-30): the row read itself is NOT guarded — a failure here
    # propagates and the run fails ``load_error`` rather than proceeding on
    # defaults and persisting them as the deal's own figures.
    from ..api.deals import _deals_has_column

    has_reopening_col = await _deals_has_column(
        session, "reopening_date", "fondok_deals_has_reopening_date"
    )
    reopening_col = ", reopening_date" if has_reopening_col else ""
    # FON-118 — ``deal_type`` the same way (FON-46 column; same probe).
    has_deal_type_col = await _deals_has_column(
        session, "deal_type", "fondok_deals_has_deal_type"
    )
    deal_type_col = ", deal_type" if has_deal_type_col else ""
    row = (
        await session.execute(
            text(
                # tenant-scope predicate required by tenant_middleware
                f"""
                SELECT keys, purchase_price, positioning, brand{reopening_col}{deal_type_col}
                  FROM deals
                 WHERE id = :id AND tenant_id = :tenant
                """
            ),
            {"id": deal_id, "tenant": effective_tenant},
        )
    ).first()

    # Track keys whose values originated on the ``deals`` row so the OM
    # extraction layer below doesn't clobber a user-edited price with the
    # broker's headline (deals table > OM actuals > labelled defaults; the
    # identity inputs have no default at all).
    deals_table_keys: set[str] = set()
    # Subject chain scale — Wave 4 W4.1 uses this to filter portfolio
    # library entries to the ones whose ``chain_scales_covered`` overlap.
    # Best-effort: positioning carries the chain-scale tier today; when
    # unset the library loader degrades to "no chain-scale filter" so an
    # entry with empty ``chain_scales_covered`` (tenant didn't tag) can
    # still contribute.
    subject_chain_scale: str | None = None
    # FON-116 — the deal's positioning picks the CoStar class bucket the
    # topline growth / submarket benchmark read (``class_bucket_from_positioning``).
    deal_positioning: Any = None
    if row is not None:
        mapping = row._mapping
        if mapping.get("keys"):
            base["keys"] = int(mapping["keys"])
            deals_table_keys.add("keys")
            sources["keys"] = SOURCE_DEAL_ROW
        if mapping.get("purchase_price"):
            try:
                base["purchase_price"] = float(mapping["purchase_price"])
                deals_table_keys.add("purchase_price")
                sources["purchase_price"] = SOURCE_DEAL_ROW
            except (TypeError, ValueError):
                pass
        subject_chain_scale = chain_scale_from_positioning(
            mapping.get("positioning")
        )
        deal_positioning = mapping.get("positioning")
        # FON-98 — the reopening / re-flag date anchors the stabilization
        # default (Year 3 from the first full operating year after it). A
        # deal row value, so it is badged ``deal_row``; absent → the close
        # anchor, exactly as before.
        reopening_iso = _iso_date_or_none(mapping.get("reopening_date"))
        if reopening_iso is not None:
            base[REOPENING_DATE_KEY] = reopening_iso
            deals_table_keys.add(REOPENING_DATE_KEY)
            sources[REOPENING_DATE_KEY] = SOURCE_DEAL_ROW
        # FON-118 / FON-44 — the deal type (wizard / Investment Profile) and
        # the hold default it carries. A development-like deal whose hold is
        # still the seed moves to the labelled default (7 ground-up, 6
        # adaptive reuse) and is badged ``deal_type_default`` so the UI and
        # the exports show it as a suggestion. Applied here, BEFORE the
        # override-routing loops, so a deal / scenario / request-body
        # ``hold_years`` (and the preview sandbox) overwrite it — the
        # analyst's number always wins. Acquisitions are untouched.
        raw_deal_type = mapping.get("deal_type") if has_deal_type_col else None
        if isinstance(raw_deal_type, str) and raw_deal_type.strip():
            base[DEAL_TYPE_KEY] = raw_deal_type.strip()
            deals_table_keys.add(DEAL_TYPE_KEY)
            sources[DEAL_TYPE_KEY] = SOURCE_DEAL_ROW
            dev_hold = development_hold_default(raw_deal_type)
            if dev_hold is not None and sources.get("hold_years") == SOURCE_SEED:
                base["hold_years"] = dev_hold
                sources["hold_years"] = SOURCE_DEAL_TYPE_DEFAULT

    # Pull Year-1 T-12 expense actuals from the deal's extraction results
    # so the expense engine can ground synthesis on real numbers (Sam QA
    # #1: synthesized expenses ($457K Insurance vs actual $1.16M;
    # $905K Utilities vs actual $288K) cascaded into wrong DSCR / returns
    # / per-key metrics). Best-effort — partial extraction degrades to
    # ratio synthesis line-by-line.
    # W5 — Year-1 lines read from a statement other than the primary one
    # (same period first, then another period); each becomes a notice below.
    line_fills: list[_LineFill] = []
    line_skips: list[_LineSkip] = []
    footing_notes: list[_FootingNote] = []
    expense_actuals, expense_prov = await _load_t12_expense_actuals(
        session,
        deal_id=deal_id,
        tenant_id=effective_tenant,
        with_provenance=True,
        fills=line_fills,
        skips=line_skips,
    )
    base["t12_expense_actuals"] = expense_actuals
    # Expense canonicals ARE the assumption keys the override panel edits
    # (``_OVERRIDE_EXPENSE_ACTUAL_KEYS``), so they carry straight across.
    source_fields.update(expense_prov)

    # Same idea on the revenue side (Sam QA #16): when a T-12 has been
    # extracted, prefer the actual occupancy / ADR over the Kimpton seed
    # so the Per-Key tab and downstream rooms-revenue projection reflect
    # the real property instead of the demo defaults.
    # W5 — same-period statements that disagree; each becomes a
    # ``needs_review`` notice on the assumptions grounded on the statement
    # the model uses (attached once every override has had its say, below).
    statement_conflicts: list[_StatementConflict] = []
    revenue_actuals, revenue_prov = await _load_t12_revenue_actuals(
        session,
        deal_id=deal_id,
        tenant_id=effective_tenant,
        with_provenance=True,
        conflicts=statement_conflicts,
        fills=line_fills,
        skips=line_skips,
        footing_notes=footing_notes,
    )

    def _ground(assumption_key: str, canonical: str) -> None:
        """Record the T-12 row behind an assumption key (no-op if absent)."""
        hit = revenue_prov.get(canonical)
        if hit is not None:
            source_fields[assumption_key] = hit
        else:
            source_fields.pop(assumption_key, None)

    if "occupancy" in revenue_actuals:
        base["starting_occupancy"] = revenue_actuals["occupancy"]
        sources["starting_occupancy"] = SOURCE_T12_ACTUAL
        _ground("starting_occupancy", "occupancy")
    if "adr" in revenue_actuals:
        base["starting_adr"] = revenue_actuals["adr"]
        sources["starting_adr"] = SOURCE_T12_ACTUAL
        _ground("starting_adr", "adr")
    # RevPAR is occupancy × ADR — only consume the extracted RevPAR when
    # one of the two underlying drivers wasn't itself extracted, to avoid
    # contradicting them. (The engine doesn't take RevPAR directly; we
    # back out the missing factor.)
    if (
        "revpar" in revenue_actuals
        and "adr" not in revenue_actuals
        and "occupancy" in revenue_actuals
        and revenue_actuals["occupancy"] > 0
    ):
        base["starting_adr"] = revenue_actuals["revpar"] / revenue_actuals["occupancy"]
        sources["starting_adr"] = SOURCE_T12_ACTUAL
        _ground("starting_adr", "revpar")
    elif (
        "revpar" in revenue_actuals
        and "occupancy" not in revenue_actuals
        and "adr" in revenue_actuals
        and revenue_actuals["adr"] > 0
    ):
        base["starting_occupancy"] = min(
            0.95, revenue_actuals["revpar"] / revenue_actuals["adr"]
        )
        sources["starting_occupancy"] = SOURCE_T12_ACTUAL
        _ground("starting_occupancy", "revpar")

    # When the T-12 carries Y1 revenue dollars, derive the engine's
    # per-occupied-room F&B anchor and the other-revenue ratio so the
    # Operating Statement's revenue mix reflects the real property
    # rather than the Kimpton seed (~$88 F&B/occupied room, ~6.5% other).
    # Resort Fees get their OWN engine input (Sam QA #11); we only fold
    # them into the "other" pool as a fallback when an older T-12
    # extraction collapsed them.
    rooms_rev = revenue_actuals.get("rooms_revenue")
    fb_rev = revenue_actuals.get("fb_revenue")
    other_ratio_capped_detail: str | None = None
    other_rev = revenue_actuals.get("other_revenue", 0.0) or 0.0
    resort_fees = revenue_actuals.get("resort_fees", 0.0) or 0.0
    misc_rev = revenue_actuals.get("misc_revenue", 0.0) or 0.0
    # When the T-12 broke out Resort Fees as a distinct line, route it
    # to the revenue engine's dedicated ``starting_resort_fees`` input
    # so the Operating Statement renders it on its own row. The
    # remaining "other_pool" then drops resort_fees out — otherwise
    # we'd double-count revenue.
    if resort_fees > 0:
        base["starting_resort_fees"] = resort_fees
        _ground("starting_resort_fees", "resort_fees")
        other_pool = other_rev + misc_rev
    else:
        other_pool = other_rev + misc_rev

    starting_occupancy = base.get("starting_occupancy", 0.0)
    keys = base.get("keys", 0)
    occupied_room_nights = (
        starting_occupancy * float(keys) * 365.0
        if starting_occupancy and keys
        else 0.0
    )

    if (
        fb_rev
        and occupied_room_nights > 0
        and not _is_sub_period_source(revenue_prov.get("fb_revenue"))
    ):
        base["fb_revenue_per_occupied_room"] = fb_rev / occupied_room_nights
        # The ratio is derived, but ONE extracted line (F&B revenue) is its
        # numerator — that is the row an analyst wants to click through to.
        _ground("fb_revenue_per_occupied_room", "fb_revenue")
    # A monthly rooms line (the loader's last-resort fallback, provenance
    # scope "monthly") must never be the denominator of an annual ratio —
    # one month of rooms under a year of other revenue read 135% and hit
    # the 30% cap on a 14% hotel (2026-10).
    if (
        other_pool
        and rooms_rev
        and rooms_rev > 0
        and not _is_sub_period_source(revenue_prov.get("rooms_revenue"))
        and not any(
            _is_sub_period_source(revenue_prov.get(k))
            for k in ("other_revenue", "misc_revenue", "resort_fees")
        )
    ):
        # Cap the ratio at a sane upper bound so a partial extraction
        # (rooms revenue missing, all other_pool present) can't blow up.
        # A clip is a symptom of a bad input, never an answer: it is recorded
        # on the provenance (the statement's own ratio + the cap) and becomes
        # a ``needs_review`` notice below — never silent (W5, deal b67bfdee
        # was clipped from 31% with no trace).
        other_ratio = other_pool / rooms_rev
        base["other_revenue_pct_of_rooms"] = min(OTHER_REVENUE_PCT_CAP, other_ratio)
        _ground(
            "other_revenue_pct_of_rooms",
            "other_revenue" if "other_revenue" in revenue_prov else "misc_revenue",
        )
        if other_ratio > OTHER_REVENUE_PCT_CAP:
            capped_sf = source_fields.get("other_revenue_pct_of_rooms")
            if capped_sf is not None:
                source_fields["other_revenue_pct_of_rooms"] = dataclasses.replace(
                    capped_sf,
                    extra=capped_sf.extra
                    + (("uncapped_ratio", other_ratio), ("cap", OTHER_REVENUE_PCT_CAP)),
                )
            other_ratio_capped_detail = (
                f"Other revenue reads {other_ratio:.1%} of rooms revenue "
                f"({_money(other_pool)} of other / misc revenue over "
                f"{_money(rooms_rev)} of rooms revenue on the statement); the "
                f"model caps the ratio at {OTHER_REVENUE_PCT_CAP:.0%}. "
                "A ratio this high usually means a revenue line was misread — "
                "check the statement or override the ratio."
            )

    # Sam finding 2c / review C-1 (2026-11) — the T-12 revenue of each operated
    # department that is the denominator of that department's T-12 cost ratio
    # in the expense engine. Published ONLY when it pairs with the T-12
    # departmental expense: see ``_paired_t12_dept_revenue``.
    t12_dept_revenue = _paired_t12_dept_revenue(
        expense_actuals=expense_actuals,
        expense_prov=expense_prov,
        revenue_actuals=revenue_actuals,
        revenue_prov=revenue_prov,
        implied_rooms_revenue=(
            float(revenue_actuals["occupancy"])
            * float(revenue_actuals["adr"])
            * float(keys)
            * 365.0
            if "occupancy" in revenue_actuals and "adr" in revenue_actuals and keys
            else None
        ),
    )
    base["t12_dept_revenue"] = t12_dept_revenue

    # When the deal has an extracted OM, prefer the broker's published
    # capital + debt numbers over the Kimpton seed so the capital stack
    # and debt service reflect this property rather than the demo
    # defaults. Override priority: deals table > OM actuals > Kimpton
    # defaults — a user-edited purchase price on the deals row is never
    # clobbered by the broker's headline. Best-effort — partial
    # extraction degrades to Kimpton key-by-key.
    # FON-63 / FON-65 — what each assumption resolved to WITHOUT the analyst
    # override. The OM loaders apply the deal's overrides to their extracted
    # actuals before handing them back, so ``base`` alone cannot answer "did
    # this override change anything?" for the OM-aliased keys (purchase price,
    # LTV, rate, term…). Populated only for keys the OM merge touches; every
    # other key reads its prior straight off ``base``.
    pre_override_values: dict[str, Any] = {}
    om_capital_pre: dict[str, float] = {}
    capital_actuals, capital_prov = await _load_om_capital_actuals(
        session,
        deal_id=deal_id,
        tenant_id=effective_tenant,
        with_provenance=True,
        pre_override=om_capital_pre,
    )
    for key, value in capital_actuals.items():
        if key in deals_table_keys:
            # The deals row wins — the OM row did NOT supply this number.
            continue
        pre_override_values.setdefault(
            key, om_capital_pre[key] if key in om_capital_pre else base.get(key)
        )
        base[key] = value
        prov = capital_prov.get(key)
        if prov is None:
            # No row behind the number: the loader applied an analyst
            # override that CHANGED the OM figure and dropped the
            # provenance. The label stays ``seed`` here; the override
            # loop below stamps ``analyst_override`` on it.
            continue
        source_fields[key] = prov
        # FON-85 — label truth. A capital key grounded on an OM extraction
        # row is the broker's number, so its label flips off ``seed`` to
        # ``om_broker`` (the loader reads ``d.doc_type = 'OM'`` only, so
        # every row it returns is the broker's; the doc_type check keeps
        # the rule explicit should the loader ever widen). An override
        # whose value equals the OM figure keeps the row AND this label
        # (FON-65: a shadow override reports the source the value really
        # came from). Before this the label stayed ``seed`` on a
        # document-grounded value, so the web had to read the
        # ``source_fields`` row as the document signal. (The label no longer
        # drives Year-1 displacement — a budget never does, 2026-10-15.)
        if (prov.resolution.doc_type or "OM").upper() == "OM":
            sources[key] = SOURCE_OM_BROKER

    # FON-101 — a separate PIP / CapEx document outranks the OM's broker
    # figure for ``renovation_budget`` (Sam, 2026-10-14: it is the more
    # detailed source). Candidates are every CAPEX extraction carrying
    # ``capex_plan.pip.total_usd`` in the PIP lane (``doc_subtype`` ``pip``
    # or untagged; Historic and Future CapEx are reference only, never
    # auto-incorporated whatever namespace their rows carry);
    # the latest plan date wins (``capex_plan.document.plan_date``, else the
    # report date, else the upload date). The analyst override still wins
    # over all of it: the override loop below re-applies it on top, and
    # ``pre_override_values`` carries the PIP figure as the prior so an
    # override EQUAL to the selected PIP keeps this label (FON-65 shadow
    # rule) while one that differs badges ``analyst_override``. Precedence
    # and parsing live in ``services.renovation_budget``; this block only
    # applies the pick. A read failure propagates (``load_error``) — it must
    # not leave the model on the OM / seed figure as if no PIP existed.
    from .renovation_budget import load_capex_documents, select_pip_candidate

    capex_docs = await load_capex_documents(
        session, deal_id=deal_id, tenant_id=effective_tenant
    )
    pip_doc = select_pip_candidate(capex_docs)
    if pip_doc is not None and pip_doc.pip_total_usd is not None:
        pip_value = float(pip_doc.pip_total_usd)
        pre_override_values["renovation_budget"] = pip_value
        base["renovation_budget"] = pip_value
        sources["renovation_budget"] = SOURCE_PIP_DOCUMENT
        pip_as_of, _pip_date_basis = pip_doc.effective_date
        source_fields["renovation_budget"] = _row_provenance(
            canonical="renovation_budget",
            field=pip_doc.pip_total_row or {"field_name": "capex_plan.pip.total_usd"},
            value=pip_value,
            doc_type="CAPEX",
            document_id=pip_doc.document_id,
            extraction_result_id=pip_doc.extraction_result_id,
            as_of=pip_as_of,
        )

    om_debt_pre: dict[str, float] = {}
    debt_actuals, debt_prov = await _load_om_debt_actuals(
        session,
        deal_id=deal_id,
        tenant_id=effective_tenant,
        with_provenance=True,
        pre_override=om_debt_pre,
    )
    for key, value in debt_actuals.items():
        if key in deals_table_keys:
            continue
        pre_override_values.setdefault(
            key, om_debt_pre[key] if key in om_debt_pre else base.get(key)
        )
        base[key] = value
        prov = debt_prov.get(key)
        if prov is None:
            # Override changed the OM figure; the override loop labels it.
            continue
        source_fields[key] = prov
        # FON-85 / R-070 — the same label rule as the capital loop above:
        # an in-place-debt figure read off the OM is the broker's, so the
        # Debt tab's source chip reads "OM · in-place debt", not "Seed".
        if (prov.resolution.doc_type or "OM").upper() == "OM":
            sources[key] = SOURCE_OM_BROKER

    # CBRE Hotel Horizons — the LONG-RUN averages only (the broker-vs-market
    # variance flags read them). FON-116 / FON-117 (topline v2): the report's
    # per-year occupancy / ADR change rows reach the model through the topline
    # growth resolver (``services.topline_growth``, placed by calendar year),
    # and its levels through the benchmark resolver's market level. The old
    # forecast-window CAGR written onto ``adr_growth`` / ``revpar_growth`` and
    # the ``cbre_year_1_*`` Year-1 anchors are gone — one mechanism per concern.
    cbre_overrides, cbre_prov, cbre_reason = await _load_cbre_horizons_overrides(
        session,
        deal_id=deal_id,
        tenant_id=effective_tenant,
        with_provenance=True,
        as_of=underwriting_as_of,
    )
    # FON-116 staged rollout (TEMPORARY — goes with the growth-only mode): under
    # the growth-only topline Year 1 keeps the rules it had before topline v2.
    # With no T-12 ADR, CBRE Hotel Horizons' first forecast year's ADR is the
    # Year-1 ADR (an analyst value set below still wins). The RevPAR ÷
    # occupancy back-out is NOT restored: it divided by the retired 76.2%
    # seed occupancy.
    from .topline import topline_mode as _topline_mode

    if (
        _topline_mode() == "growth_only"
        and "adr" not in revenue_actuals
        and "cbre_year_1_adr" in cbre_overrides
    ):
        base["starting_adr"] = cbre_overrides["cbre_year_1_adr"]
        sources["starting_adr"] = SOURCE_CBRE_HORIZONS
        if "cbre_year_1_adr" in cbre_prov:
            source_fields["starting_adr"] = cbre_prov["cbre_year_1_adr"]
    for key, value in cbre_overrides.items():
        if not key.startswith("long_run_avg_"):
            continue
        base[key] = value
        sources[key] = SOURCE_CBRE_HORIZONS
        if key in cbre_prov:
            source_fields[key] = cbre_prov[key]
        if cbre_reason is ReasonCode.AS_OF_UNKNOWN:
            reasons[key] = _reason(
                ReasonCode.AS_OF_UNKNOWN,
                "The CBRE Horizons report carries no reporting date, so it "
                "cannot be placed against the underwriting as-of date. The "
                "value is used.",
            )

    # FON-109 (Sam, 2026-10-15) — a P&L benchmark report (CBRE Benchmarker /
    # HotStats, ``PNL_BENCHMARK``) is a SUGGESTION, never engine input. Its
    # ratios (rooms / F&B departmental, management fee, FF&E reserve) are
    # served by ``GET /deals/{id}/benchmark-suggestions``
    # (``services.benchmark_suggestions``) and reach the model only when the
    # analyst applies one — as an ordinary ``field_overrides`` entry with a
    # justification note. With no override the value falls through to the
    # next source: the portfolio P&L (below) when present, else the seed /
    # hotel-type default.

    # Wave 4 W4.1 — firm-level Portfolio P&L Library. When the tenant
    # has uploaded active library entries that cover the subject deal's
    # chain scale (within the 3-year vintage look-back), the engine
    # uses the per-ratio median as the portfolio_pnl candidate. This
    # OUTRANKS pnl_benchmark + cbre_horizons (per
    # ``op_ratio_precedence``) so we layer it AFTER those steps.
    # Per-deal PORTFOLIO_PNL docs take precedence over the library
    # median for the same chain scale (analyst intent on this specific
    # deal beats firm-wide benchmarks).
    if tenant_id is not None:
        library_overrides = await _load_portfolio_library_overrides(
            session,
            tenant_id=tenant_id,
            subject_chain_scale=subject_chain_scale,
        )
    else:
        library_overrides = {}
    per_deal_portfolio = await _load_per_deal_portfolio_pnl_overrides(
        session, deal_id=deal_id, tenant_id=effective_tenant
    )
    # Per-deal docs overlay the library median (same chain scale wins
    # per-deal). Both feed into ``SOURCE_PORTFOLIO_PNL`` provenance.
    portfolio_overrides: dict[str, float] = {}
    portfolio_overrides.update(library_overrides)
    portfolio_overrides.update(per_deal_portfolio)
    if portfolio_overrides:
        existing = dict(base.get("overrides") or {})
        existing.update(portfolio_overrides)
        base["overrides"] = existing
        for key, value in portfolio_overrides.items():
            # Promote the top-level engine keys (mgmt_fee_pct, ffe_reserve_pct)
            # AND tag the per-ratio overrides so the UI badges render
            # "Portfolio" instead of "Seed" / "PnL Bench".
            if key in ("mgmt_fee_pct", "ffe_reserve_pct"):
                base[key] = value
            sources[key] = SOURCE_PORTFOLIO_PNL

    # Review I-1 (2026-11) — the hotel management agreement is the contract
    # the fee is paid under, so its stated terms outrank a portfolio ratio and
    # the seed; an analyst override (the loop below) still wins.
    hma = await _load_management_agreement_terms(
        session, deal_id=deal_id, tenant_id=effective_tenant
    )
    for key, term in (
        ("mgmt_fee_pct", hma.base_fee),
        ("ffe_reserve_pct", hma.ffe_reserve),
        # Review R3-I-1 — the fee in lieu (and an escalation only if stated).
        ("mgmt_fee_in_lieu_usd", hma.fee_in_lieu),
        ("mgmt_fee_in_lieu_escalation", hma.fee_in_lieu_escalation),
    ):
        if term is not None:
            base[key] = term.value
            sources[key] = SOURCE_MANAGEMENT_AGREEMENT
            source_fields[key] = term.provenance
    if hma.incentive is not None:
        if hma.incentive_modelled:
            base[INCENTIVE_MGMT_FEE_KEY] = hma.incentive.value
            sources[INCENTIVE_MGMT_FEE_KEY] = SOURCE_MANAGEMENT_AGREEMENT
            source_fields[INCENTIVE_MGMT_FEE_KEY] = hma.incentive.provenance
        else:
            reasons[INCENTIVE_MGMT_FEE_KEY] = _reason(
                ReasonCode.AWAITING_ANALYST, hma.incentive_disclosure
            )

    # FON-66 Slice B — partnership/JV terms extracted from an uploaded
    # PARTNERSHIP document (gp/lp/pref scalars + the per-tier promote
    # waterfall), tagged SOURCE_PARTNERSHIP_DOC. They share the
    # ``partnership_waterfall_overrides`` channel the analyst override loop
    # writes to later, so an analyst entry on the same tier field still wins:
    # partnership_doc < analyst_override. B5 — nothing seeds these keys; a deal
    # with neither source carries no partnership terms.
    pship_scalars, pship_waterfall = await _load_partnership_terms(
        session, deal_id=deal_id, tenant_id=effective_tenant
    )
    for key, value in pship_scalars.items():
        base[key] = value
        sources[key] = SOURCE_PARTNERSHIP_DOC
    if pship_waterfall:
        wf = base.setdefault("partnership_waterfall_overrides", {})
        for idx, tier_fields in pship_waterfall.items():
            tier = wf.setdefault(idx, {})
            for field, value in tier_fields.items():
                tier[field] = value
                sources[f"partnership.waterfall.{idx}.{field}"] = SOURCE_PARTNERSHIP_DOC

    # OM-derived exit-cap anchor — the broker's "Comparable Sales"
    # table gives us market-specific cap rates we should prefer over
    # the 7.0% seed. Analyst overrides via field_overrides still win
    # because they're applied last.
    (
        om_median_cap,
        om_comps_prov,
        om_comps_reason,
    ) = await _load_om_transaction_comps_cap_rate(
        session,
        deal_id=deal_id,
        tenant_id=effective_tenant,
        with_provenance=True,
        as_of=underwriting_as_of,
    )
    if om_median_cap is not None:
        base["exit_cap_rate"] = om_median_cap
        sources["exit_cap_rate"] = SOURCE_OM_COMPS
        if om_comps_prov is not None:
            source_fields["exit_cap_rate"] = om_comps_prov
            _extra = dict(om_comps_prov.extra)
            if "lookback_anchor" in _extra:
                base[EXIT_CAP_LOOKBACK_KEY] = {
                    "date": _extra["lookback_anchor"],
                    "source": _extra["lookback_anchor_source"],
                }
        if om_comps_reason is ReasonCode.AS_OF_UNKNOWN:
            reasons["exit_cap_rate"] = _reason(
                ReasonCode.AS_OF_UNKNOWN,
                "The offering memorandum carries no reporting date, so its "
                "comp table cannot be placed against the underwriting as-of "
                "date. The value is used.",
            )
    elif om_comps_reason is ReasonCode.NOT_KNOWABLE_AS_OF:
        sources["exit_cap_rate"] = SOURCE_OM_COMPS_UNAVAILABLE
        reasons["exit_cap_rate"] = _reason(
            ReasonCode.NOT_KNOWABLE_AS_OF,
            f"The offering memorandum's comparable-sales table is dated "
            f"after the underwriting as-of date ({underwriting_as_of}).",
        )

    # Year-1 renovation displacement — EXPLICIT ASSUMPTIONS ONLY (Sam,
    # 2026-10-15): "An analyst-entered renovation budget should not
    # automatically reduce Year 1 occupancy or ADR … renovation impacts
    # should be driven by explicit assumptions around timing, room
    # displacement, and rate adjustments." The loader therefore never derives
    # a displacement from the renovation BUDGET — not an analyst-entered one,
    # not the OM broker's pro forma figure, not a PIP / CapEx document's
    # total. (Before 2026-10-15 a deal-specific budget over $5,000 / key set
    # a flat 15% occupancy / 8% ADR Year-1 haircut; that heuristic is gone.)
    #
    # Year 1 is displaced only by:
    #   * the analyst's ``y1_occupancy_displacement_pct`` /
    #     ``y1_adr_displacement_pct`` overrides (applied by the override loop
    #     below, note-required like every engine input), or
    #   * the analyst's structured ``pip_displacement.*`` closure schedule, or
    #   * the analyst's explicit ``renovation_displacement_schedule`` (periods
    #     in months from close × rooms offline × rate discount — the lever Sam
    #     described; it wins over both of the above, see
    #     ``_coerce_renovation_schedule`` and ``_displacement_status``).
    # No extraction schema carries an explicit rooms-offline / rate-displacement
    # figure today (capex.md emits PIP spend timing in dollars / % of total,
    # never rooms out of service), so nothing extracted feeds these keys.
    # Defaults are 0.0 — the revenue engine then runs the bare Year-1 basis.
    base.setdefault("y1_occupancy_displacement_pct", 0.0)
    base.setdefault("y1_adr_displacement_pct", 0.0)
    sources["y1_occupancy_displacement_pct"] = SOURCE_SEED
    sources["y1_adr_displacement_pct"] = SOURCE_SEED

    # Wave 2 P2.1 — when the deal has an STR_SEGMENTATION extraction,
    # build a default ``segments`` list on the revenue engine input. The
    # analyst's segment-field overrides (loaded below) merge on top so
    # an analyst tweak survives a re-run.
    str_seg_payload = await _load_str_segmentation_payload(
        session, deal_id=deal_id, tenant_id=effective_tenant
    )
    if str_seg_payload:
        # The analyst's segment-field overrides — read once here so
        # the seed builder can apply them in-place. The override-routing
        # loop below ALSO updates ``base["segments_overrides"]`` but the
        # seed needs them up-front to compute correct provenance.
        pre_load_seg_overrides_raw = await _load_deal_overrides(
            session, deal_id=deal_id, tenant_id=effective_tenant
        )
        if has_scenario:
            # Wave 3 W3.2 — scenario overrides win over deal-level
            # overrides on conflicts (same precedence model as the
            # below ``persisted_overrides`` merge).
            scenario_overrides_pre = await _scenario_overlay()
            pre_load_seg_overrides_raw = {
                **pre_load_seg_overrides_raw,
                **scenario_overrides_pre,
            }
        pre_load_seg_overrides: dict[str, dict[str, float]] = {}
        for path, value in pre_load_seg_overrides_raw.items():
            if not isinstance(value, (int, float)):
                continue
            parsed = _parse_segment_override_path(path)
            if parsed:
                seg_name, field = parsed
                pre_load_seg_overrides.setdefault(seg_name, {})[field] = float(value)
        # Property-overall ADR: the analyst's Year-1 ADR when set, else the
        # T-12 actual that already landed on ``base["starting_adr"]``. Review
        # I-5 — there is no seeded ADR any more, so a deal with neither seeds
        # no segments (the revenue engine refuses without a basis anyway).
        _analyst_adr = pre_load_seg_overrides_raw.get("starting_adr")
        if isinstance(_analyst_adr, dict):
            _analyst_adr = _analyst_adr.get("value")
        overall_adr = (
            float(_analyst_adr)
            if isinstance(_analyst_adr, (int, float)) and not isinstance(_analyst_adr, bool) and _analyst_adr > 0
            else float(base.get("starting_adr") or 0.0)
        )
        if overall_adr > 0:
            seeded_segments, seg_sources = _build_segments_from_str(
                payload=str_seg_payload,
                overall_adr=overall_adr,
                overrides=pre_load_seg_overrides or None,
            )
            if seeded_segments:
                base["segments"] = seeded_segments
                # Stash the pre-applied analyst-override map so the
                # below override-routing loop doesn't re-apply (no-op
                # safe, but explicit is clearer).
                if pre_load_seg_overrides:
                    base["segments_overrides"] = pre_load_seg_overrides
                for k, src in seg_sources.items():
                    sources[k] = src

    # Caller-supplied overrides from the API request body (the
    # ``assumptions`` payload on ``POST /deals/{id}/engines/run``).
    # Every override path the loops below actually applied — including the ones
    # whose value equalled their source (FON-65 shadow overrides, stamped under
    # their true source). Behaviour that keys off "the analyst overrode this"
    # reads this set, never the ``sources`` label.
    analyst_override_paths: set[str] = set()
    if overrides:
        # The same named skip the persisted-override loop applies below: UI
        # state is never engine input, whatever route it arrives by.
        for k, v in overrides.items():
            if k in _OVERRIDE_NON_ENGINE_KEYS:
                continue
            base[k] = v
            sources[k] = SOURCE_ANALYST_OVERRIDE
            analyst_override_paths.add(k)

    # Persisted analyst overrides from the deal's ``field_overrides``
    # JSONB column (Roadmap item #6, June 2026 — see
    # ``_normalize_override_shape``). These are the structured
    # ``{value, note}`` records the OverridePanel writes via
    # ``PATCH /deals/{id}`` and they MUST be applied to the headline
    # assumptions (starting_occupancy, starting_adr, exit_cap_rate,
    # mgmt_fee_pct, etc.) — without this step the override was a no-op
    # because nothing in the engine chain read ``field_overrides`` for
    # these top-level keys. Applied last so analyst intent beats every
    # other data source (T12 actuals, CBRE, OM comps, deal row, seed).
    # FON-61 (D4) — read the RAW column once so the structured entries'
    # ``note`` survives alongside the scalar the engines consume (the STR
    # "Use STR rates" seed is recognized by its note, below).
    raw_deal_overrides = await _load_deal_overrides_raw(
        session, deal_id=deal_id, tenant_id=effective_tenant
    )
    persisted_overrides = _normalize_override_shape(raw_deal_overrides)
    override_notes = _override_notes(raw_deal_overrides)
    scenario_overlay: dict[str, Any] = {}
    if has_scenario:
        # Wave 3 W3.2 — overlay the scenario's overrides on top of the
        # deal's persisted overrides; scenario values win on conflict
        # so the analyst can flex any base assumption inside a what-if.
        scenario_overlay = await _scenario_overlay()
        if scenario_overlay:
            persisted_overrides = {**persisted_overrides, **scenario_overlay}
    if persisted_overrides:
        for path, value in persisted_overrides.items():
            # UI state the analyst persists on the deal, never engine input.
            # Skipped BY NAME (``_OVERRIDE_NON_ENGINE_KEYS``) so the skip does
            # not depend on the value's shape: today the Grounded Worksheet's
            # ``worksheet_layout`` is a JSON object that the scalar guard below
            # would incidentally drop, but an incidental drop is not a
            # contract — a layout that ever serialized as a string would start
            # landing on ``base`` and changing engine input.
            if path in _OVERRIDE_NON_ENGINE_KEYS:
                continue
            # E-016 — per-line projection method
            # ``projection_methods.<line>.method|value``. Parked in a nested
            # map the expense input builder reads; a line with no entry keeps
            # the engine's default behaviour.
            parsed_pm = _parse_projection_method_path(path)
            if parsed_pm is not None:
                pm_line, pm_field = parsed_pm
                prior_pm = (
                    (base.get("projection_methods") or {})
                    .get(pm_line, {})
                    .get(pm_field)
                )
                base.setdefault("projection_methods", {}).setdefault(
                    pm_line, {}
                )[pm_field] = value
                _stamp_override_source(
                    sources, analyst_override_paths, path, prior_pm, value
                )
                continue
            # Wave 2 P2.5 — capex array overrides land first because
            # they're the only override paths that legitimately carry a
            # JSON list (``roi_projects``, ``timing_pct_by_year``). The
            # scalar guard below would otherwise skip them.
            if path in _OVERRIDE_CAPEX_LIST_KEYS:
                if path == "capex_plan.roi_projects" and isinstance(value, list):
                    capex_overrides = base.setdefault("capex_plan_overrides", {})
                    capex_overrides["roi_projects"] = value
                    sources[path] = SOURCE_ROI_USER
                    continue
                if (
                    path == "capex_plan.pip.timing_pct_by_year"
                    and isinstance(value, list)
                ):
                    capex_overrides = base.setdefault("capex_plan_overrides", {})
                    capex_overrides.setdefault("pip", {})[
                        "timing_pct_by_year"
                    ] = value
                    sources[path] = SOURCE_PIP_USER
                    continue
            # FON-67 — the operating NOI path reconciliation override is a JSON
            # list (NOI per year). Route it before the scalar guard would drop
            # it; the returns/debt builders read base['noi_override_by_year'].
            if path == "noi_override_by_year" and isinstance(value, list):
                prior = base.get("noi_override_by_year")
                base["noi_override_by_year"] = value
                _stamp_override_source(
                    sources, analyst_override_paths, path, prior, value
                )
                continue
            # Sam, 2026-10-15 — the explicit renovation displacement schedule
            # (JSON list of {start_month, end_month, rooms_offline_pct,
            # rate_discount_pct, note?}). Routed before the scalar guard; the
            # revenue input builder materializes it via
            # ``_coerce_renovation_schedule``. Default (absent) = no schedule,
            # byte-identical outputs.
            if path == KEY_RENOVATION_SCHEDULE and isinstance(value, list):
                prior = base.get(KEY_RENOVATION_SCHEDULE)
                base[KEY_RENOVATION_SCHEDULE] = value
                _stamp_override_source(
                    sources, analyst_override_paths, path, prior, value
                )
                continue
            # FON-95 part 2 — Index Analysis penetration targets BY YEAR (JSON
            # lists, index y-1 = model year y, null = unset). Routed before the
            # scalar guard; the STR-basis block below reads them off ``base``
            # (``index_methodology.build_index_drivers``) — with the toggle off
            # they sit on base and move nothing.
            if path in _OVERRIDE_INDEX_BY_YEAR_KEYS and isinstance(value, list):
                prior = base.get(path)
                base[path] = value
                _stamp_override_source(
                    sources, analyst_override_paths, path, prior, value
                )
                continue
            # FON-63 — a monthly SOFR forward curve (list of annualized rates).
            # Route it before the scalar guard drops it; the debt builder reads
            # base['sofr_curve'].
            if path == "sofr_curve" and isinstance(value, list):
                prior = base.get("sofr_curve")
                base["sofr_curve"] = value
                _stamp_override_source(
                    sources, analyst_override_paths, path, prior, value
                )
                continue
            # FON-67 — explicit per-month equity draw schedule (list of dollars).
            if path == "equity_draw_schedule" and isinstance(value, list):
                prior = base.get("equity_draw_schedule")
                base["equity_draw_schedule"] = value
                _stamp_override_source(
                    sources, analyst_override_paths, path, prior, value
                )
                continue
            # Wave 2 P2.4 — PIP-displacement overrides include a list field
            # (``pct_rooms_offline_by_month``). Accept it as JSON-array
            # string or real list; everything else has to be a scalar.
            # Wave 3 W3.1 — comp_sales overrides similarly include a
            # list field (``exclude_transaction_ids``); same exemption.
            is_pip_key = path in _OVERRIDE_PIP_KEYS
            is_comps_key = path in _OVERRIDE_COMPS_KEYS
            # FON-63 / FON-65 — what the deal had ALREADY resolved to for this
            # path, before this override was applied anywhere. Only the generic
            # scalar branch writes ``base[path]``, so this is the prior for
            # every branch below.
            prior_value = (
                pre_override_values[path]
                if path in pre_override_values
                else base.get(path)
            )
            if (
                not is_pip_key
                and not is_comps_key
                and not isinstance(value, (int, float, str, bool))
            ):
                continue
            # Route overrides to the right consumer based on key family.
            # Top-level base keys (starting_occupancy, exit_cap_rate,
            # mgmt_fee_pct, revpar_growth, ...) feed the engine inputs
            # directly. Expense-line dollar overrides need to flow into
            # ``t12_expense_actuals`` so the Expense engine treats them
            # as Y1 anchors. Ratio overrides land in ``overrides`` so
            # they beat the hotel-type defaults. Without this routing
            # an analyst override on ``rooms_dept_expense`` or
            # ``rooms_dept_pct`` would land at ``base[path]`` and never
            # be read by any engine.
            if path in _OVERRIDE_EXPENSE_ACTUAL_KEYS:
                base.setdefault("t12_expense_actuals", {})[path] = value
            elif path in _OVERRIDE_RATIO_KEYS:
                base.setdefault("overrides", {})[path] = value
            elif path in _OVERRIDE_SEGMENT_KEYS:
                # Wave 2 P2.1 — segment field override
                # ``segments.<name>.<field>``. Park in a nested map; the
                # segment builder layers these over the STR_SEGMENTATION
                # defaults (analyst always wins).
                parsed = _parse_segment_override_path(path)
                if parsed:
                    seg_name, field = parsed
                    seg_overrides = base.setdefault("segments_overrides", {})
                    seg_overrides.setdefault(seg_name, {})[field] = value
            elif is_pip_key:
                # Wave 2 P2.4 — PIP-displacement override. Park each
                # field on ``base['pip_displacement_overrides']`` as a
                # flat dict; ``_build_input_for('revenue')`` reads it
                # and materializes a ``PIPDisplacement`` object.
                pip_field = path.split(".", 1)[1]
                pip_value = _coerce_pip_override_value(pip_field, value)
                if pip_value is not None:
                    base.setdefault("pip_displacement_overrides", {})[
                        pip_field
                    ] = pip_value
                    sources[path] = SOURCE_PIP_USER
                continue
            elif path in _OVERRIDE_CAPEX_SCALAR_KEYS:
                # Wave 2 P2.5 — capex three-bucket scalar override.
                # ``capex_plan.<bucket>.<field>`` lands in a nested
                # map the build_capex_plan() helper consumes.
                parts = path.split(".")
                if len(parts) == 3:
                    _, bucket, field = parts
                    capex_overrides = base.setdefault("capex_plan_overrides", {})
                    capex_overrides.setdefault(bucket, {})[field] = value
                    sources[path] = (
                        SOURCE_PIP_USER if bucket == "pip"
                        else SOURCE_CAPEX_FFE_DEFAULT
                    )
                    continue
            elif is_comps_key:
                # Wave 3 W3.1 — Comparable Sales override. Two paths:
                # ``comp_sales.derived_cap_rate_override`` pins a manual
                # cap rate (0..100 percent); ``comp_sales.exclude_transaction_ids``
                # marks specific comp rows as excluded from derivation.
                # Both land on ``base['comp_sales_overrides']`` so the
                # comp-sales loader can consume them transparently.
                comps_field = path.split(".", 1)[1]
                comps_value = _coerce_comp_sales_override_value(
                    comps_field, value
                )
                if comps_value is not None:
                    base.setdefault("comp_sales_overrides", {})[
                        comps_field
                    ] = comps_value
                    sources[path] = SOURCE_OM_COMPS
                continue
            elif path in _OVERRIDE_DEBT_KEYS:
                # Wave 4 W4.4 — debt stack v2 override. Tranche-indexed
                # scalars (``debt_stack.tranches.<idx>.<field>``) land
                # in ``base['debt_stack_overrides']['tranches'][idx]``;
                # stack-level scalars (refi knobs) land at the top of
                # that map. The debt-stack builder reads from this
                # nested dict after seeding the default stack.
                parsed_debt = _parse_debt_stack_override_path(path)
                if parsed_debt is not None:
                    kind, idx, field = parsed_debt
                    debt_overrides = base.setdefault("debt_stack_overrides", {})
                    if kind == "tranche" and idx is not None:
                        tranche_overrides = debt_overrides.setdefault(
                            "tranches", {}
                        )
                        if field in _DEBT_STACK_TRANCHE_STRING_FIELDS:
                            # Wave 2 — ``rate_type`` is a string pick; only
                            # the two known bases are accepted.
                            str_value = (
                                str(value).strip().lower()
                                if isinstance(value, str)
                                else None
                            )
                            if str_value in ("fixed", "floating"):
                                tranche_overrides.setdefault(idx, {})[field] = str_value
                                _stamp_override_source(
                                    sources, analyst_override_paths, path,
                                    prior_value, str_value,
                                )
                            continue
                        try:
                            num_value = float(value) if isinstance(value, (int, float, str)) else None
                        except (TypeError, ValueError):
                            num_value = None
                        if num_value is not None:
                            tranche_overrides.setdefault(idx, {})[field] = num_value
                            if idx == 0 and field == "principal_usd":
                                # FON-68/FON-69 — the senior's principal is the
                                # ONE loan amount. ``_apply_tranche_overrides``
                                # hard-pins the debt engine to it, while capital
                                # would otherwise keep sizing from ltv ×
                                # purchase price: a pinned principal that
                                # disagreed with LTV produced a levered IRR on
                                # one loan against another loan's debt service.
                                # capital.py already prefers an explicit
                                # ``senior_loan_amount`` over LTV sizing, so
                                # mirroring here makes the two engines agree by
                                # construction. On every existing deal the two
                                # already coincide — byte-identical today.
                                base["senior_loan_amount"] = num_value
                            if idx == 0 and field == "upfront_fee_pct":
                                # FON-63 — keep the assumption-vocabulary entry
                                # (seeded above) on the RESOLVED fee, so the
                                # lineage node shows what the engines charged.
                                base[SENIOR_ORIGINATION_FEE_KEY] = num_value
                            _stamp_override_source(
                                sources, analyst_override_paths, path,
                                prior_value, num_value,
                            )
                    elif kind == "stack":
                        try:
                            num_value = float(value) if isinstance(value, (int, float, str)) else None
                        except (TypeError, ValueError):
                            num_value = None
                        if num_value is not None:
                            debt_overrides[field] = num_value
                            _stamp_override_source(
                                sources, analyst_override_paths, path,
                                prior_value, num_value,
                            )
                continue
            elif path == _PARTNERSHIP_TIER_COUNT_KEY:
                # FON-66 Part A — analyst-controlled promote-tier COUNT: the
                # upper bound of the tier index space the builder walks (a
                # lower count drops the highest tiers; tiers are defined by
                # their per-index terms). Absent → one past the highest
                # carried index. Lands as a plain int on ``base`` for the
                # partnership builder to read.
                try:
                    n_tiers = (
                        int(float(value))
                        if isinstance(value, (int, float, str))
                        else None
                    )
                except (TypeError, ValueError):
                    n_tiers = None
                if n_tiers is not None:
                    base["partnership_waterfall_tier_count"] = n_tiers
                    _stamp_override_source(
                        sources, analyst_override_paths, path, prior_value, n_tiers
                    )
                continue
            elif (tomb_idx := _parse_partnership_tombstone_path(path)) is not None:
                # FON-66 follow-up — per-index tier TOMBSTONE
                # (``partnership.waterfall.<idx>.removed``). Lands as a bool
                # flag beside that index's numeric overrides in
                # ``base['partnership_waterfall_overrides'][idx]``; the
                # partnership builder skips a tombstoned index and packs the
                # survivors contiguously (removes ANY tier, mid-stack
                # included — not only the top one via tier_count). Checked
                # BEFORE the numeric per-tier parser so the bool can never be
                # coerced into a hurdle/split. An unreadable value is ignored
                # (a tier is never removed by accident).
                flag = _coerce_override_flag(value)
                if flag is not None:
                    wf_overrides = base.setdefault(
                        "partnership_waterfall_overrides", {}
                    )
                    wf_overrides.setdefault(tomb_idx, {})[
                        _PARTNERSHIP_TIER_REMOVED_FIELD
                    ] = flag
                    _stamp_override_source(
                        sources, analyst_override_paths, path, prior_value, flag
                    )
                continue
            elif path == STABILIZATION_YEAR_KEY:
                # FON-41 / FON-59 #3 — the analyst's stabilized operating year
                # (1-based). Parked on ``base`` for the expense builder, which
                # publishes the stabilized block; nothing downstream reads it,
                # so it moves no return. Its PROVENANCE is deliberately NOT
                # stamped here: whether this value is an analyst override or a
                # re-confirmed Fondok-derived seed can only be known once the
                # projection exists, so the expense engine decides it and
                # publishes the answer on ``stabilization.source``. Stamping
                # ``analyst_override`` here would contradict that block for
                # every analyst who re-saved the seed unchanged (FON-65).
                stab_year = _coerce_stabilization_year(value)
                if stab_year is not None:
                    base[STABILIZATION_YEAR_KEY] = stab_year
                    analyst_override_paths.add(path)
                continue
            elif _parse_partnership_override_path(path) is not None:
                # FON-66 — partnership waterfall per-tier field override. Indexed
                # scalars (``partnership.waterfall.<idx>.<field>``) land in
                # ``base['partnership_waterfall_overrides'][idx][field]`` (over a
                # partnership document's tier at that index, if any); the
                # partnership builder builds each tier from these terms
                # (deriving the complementary split so a single-side entry
                # keeps gp + lp == 1.0). Any index is accepted.
                parsed_wf = _parse_partnership_override_path(path)
                if parsed_wf is not None:
                    idx, field = parsed_wf
                    try:
                        num_value = (
                            float(value)
                            if isinstance(value, (int, float, str))
                            else None
                        )
                    except (TypeError, ValueError):
                        num_value = None
                    if num_value is not None:
                        wf_overrides = base.setdefault(
                            "partnership_waterfall_overrides", {}
                        )
                        wf_overrides.setdefault(idx, {})[field] = num_value
                        _stamp_override_source(
                            sources, analyst_override_paths, path,
                            prior_value, num_value,
                        )
                continue
            else:
                base[path] = value
            # The generic scalar branch — this is where Sam's shadow overrides
            # live (exit_cap_rate 0.07 re-saved as 0.07). ``base[path]`` still
            # carries the value, so no engine input moves; only the badge does.
            _stamp_override_source(
                sources, analyst_override_paths, path, prior_value, value
            )

    # FON-61 (D4) — an explicit Year-1 rate override whose note marks it as
    # the STR comp-set market rate IS the Market tab's "Use STR rates" seed
    # (it carries exactly what the Market card shows). Badge it as STR data,
    # not a generic analyst override. A scenario override on the same key
    # wins and keeps its analyst label; a note on an override the loop did
    # not apply (non-scalar) tags nothing.
    # FON-61 (61.2) — these are the COMP SET's blended rates, so they carry
    # ``str_comp_set``. The subject's own TTM and the forward forecast each
    # stamp their own id below; no id ever stands for more than one of them.
    str_noted_keys: set[str] = {
        key
        for key in _STR_SEEDED_KEYS
        if key not in scenario_overlay
        and (
            sources.get(key) == SOURCE_ANALYST_OVERRIDE
            or key in analyst_override_paths
        )
        and _is_str_market_note(override_notes.get(key))
    }
    for key in str_noted_keys:
        sources[key] = SOURCE_STR_COMP_SET

    # FON-69 — an analyst RevPAR-growth override (deal / scenario / request
    # body) derives adr_growth so operating NOI moves; no-op without one.
    _derive_adr_growth_from_revpar_override(base, sources, analyst_override_paths)

    # FON-116 staged rollout (TEMPORARY — goes with the growth-only mode): the
    # retired "Use STR rates" switch keeps its pre-v2 effect under the
    # growth-only topline — see ``_apply_growth_only_str_seed``.
    if _topline_mode() == "growth_only" and base.get("revenue_seed_from_str_forecast") is True:
        await _apply_growth_only_str_seed(
            session,
            base,
            sources,
            source_fields,
            reasons,
            deal_id=deal_id,
            tenant_id=effective_tenant,
            underwriting_as_of=underwriting_as_of,
            str_noted_keys=frozenset(str_noted_keys),
        )

    # FON-116 / FON-117 — topline methodology v2: ONE unconditional step sets
    # every model year's occupancy / ADR basis (benchmark × penetration × ramp)
    # and per-year growth. The retired "Use STR rates" switch
    # (``revenue_seed_from_str_forecast``) is ignored and reported as a legacy
    # flag; a read failure of the market rows propagates (``load_error``).
    from .index_methodology import load_index_rows

    index_rows = await load_index_rows(session, deal_id=deal_id, tenant_id=effective_tenant)
    _apply_topline(
        base,
        sources,
        source_fields,
        reasons,
        analyst_override_paths,
        rows=index_rows,
        as_of=underwriting_as_of,
        positioning=deal_positioning,
        policy=data_policy,
        str_noted_keys=frozenset(str_noted_keys),
        t12=_t12_reference(revenue_actuals, revenue_prov),
    )
    # FON-121 review I1 — deal years govern Returns timing too.
    _apply_deal_year_timing(base, reasons)

    # FON-122 (Sam, 2026-11-23) — the going-in cap is struck on Year 1's NOI
    # before the FF&E reserve with no closure and no displacement (the expense
    # engine builds it). What is read here off the basis statement: its own
    # stated NOI before reserve (EBITDA) for the in-place (T-12) cap — absent
    # when the statement states none, never derived — and, for a hotel that
    # closes at purchase, WHEN its T-12 ends: one that ends more than twelve
    # months before the close is out of date, and the export says so instead
    # of a cap.
    year_one = await year_one_actual_lines(session, deal_id=deal_id, tenant_id=effective_tenant)
    if year_one is not None:
        # A twelve-month statement only: a shorter period's EBITDA is not a T-12.
        # A dunder key: a document line, not an assumption, so it stays off the
        # public ``assumption_sources.values`` (Phase 2.1 snapshot).
        if year_one.twelve and year_one.stated.get("ebitda") is not None:
            base["__t12_ebitda__"] = year_one.stated["ebitda"]
        # FON-130 — the statement's own lines, for the sentences under the Entry
        # NOI and on the T-12 NOI: what the T-12 paid in management fee, and
        # whether its stated NOI foots. Never a fill, never an override.
        if year_one.twelve:
            base[T12_STATEMENT_KEY] = {
                "total_revenue": year_one.stated.get("total_revenue"),
                "fb_revenue": year_one.revenue.get("fb_revenue"),
                "other_revenue": year_one.revenue.get("other_revenue"),
                "lines": dict(year_one.expense),
                # The statement's own pair, in either topline mode: never the
                # loader's merged actuals, which fill a missing line from another year.
                "level": _t12_reference(year_one.revenue, {}),
            }
        if _closed_months_for(base) > 0 and year_one.twelve and year_one.period_end:
            base["t12_period_end"] = year_one.period_end
            base["t12_months_before_close"] = _t12_months_before_close(
                year_one.period_end, base.get("acquisition_close_date")
            )

    # ── Phase 2.1 — a source field only survives on a DOCUMENT-backed key.
    # An analyst override, a deals-row entry or a derived value does not come
    # off an extraction row, so pointing at one would mis-badge it.
    for key in [
        k for k in source_fields if sources.get(k) in _NON_DOCUMENT_SOURCES
    ]:
        source_fields.pop(key, None)

    # ── W5 — loader notices on the numbers that ARE used ────────────────
    # A same-period statement conflict, or a clipped other-revenue ratio,
    # lands as ``needs_review`` on every assumption still grounded on the
    # statement concerned (an analyst override already dropped its source
    # field above, so an overridden key carries no stale notice).
    reasons.update(
        _loader_notices(
            source_fields,
            conflicts=statement_conflicts,
            fills=line_fills,
            skips=line_skips,
            footing_notes=footing_notes,
            other_ratio_capped_detail=other_ratio_capped_detail,
            already=reasons,
            sources=sources,
        )
    )

    # ── Phase 2.1 — explain every remaining seed ────────────────────────
    reasons.update(
        await _seed_reasons(
            session,
            deal_id=deal_id,
            tenant_id=effective_tenant,
            sources=sources,
            already=reasons,
            # A key that names a real extraction row is grounded, whatever
            # its source label says — never tell the analyst "no source"
            # about a number we can point at. Since FON-85 the OM capital
            # keys carry ``om_broker`` and no longer need this; the two
            # derived T-12 anchors that deliberately keep the ``seed`` label
            # (see ``_NON_DOCUMENT_SOURCES``) still do.
            grounded=frozenset(source_fields),
        )
    )

    # ── Identity inputs still missing after every source had its say ────
    # No default exists for them: the key stays ABSENT from ``base`` (so no
    # engine can read a placeholder) and the reason says so. The runners turn
    # this into the per-engine ``missing_identity_inputs`` failure.
    for key in missing_identity_inputs(base):
        base.pop(key, None)
        sources.pop(key, None)
        reasons[key] = _reason(
            ReasonCode.MISSING_IDENTITY_INPUTS,
            _missing_identity_message((key,)),
        )
    _apply_revenue_basis(base, sources, source_fields, reasons)

    _resolve_senior_origination_fee(base, sources)
    # A9 — a segment's un-overridden ``adr_growth`` is ``None`` (it inherits
    # the property's ADR growth), so it carries the property key's FINAL
    # label — resolved only now, after every override.
    for seg_name in _SEGMENT_NAMES:
        seg_key = f"segments.{seg_name}.adr_growth"
        if seg_key in sources and sources[seg_key] != SOURCE_ANALYST_OVERRIDE:
            sources[seg_key] = sources.get("adr_growth") or _topline_adr_growth_source(base)
    base["__sources__"] = sources
    # C3 — the partnership terms view (the terms the deal carries) the
    # Partnership tab reads off assumption_sources.
    base[PARTNERSHIP_TERMS_VIEW_KEY] = _partnership_terms_view(base, sources)
    base["__source_fields__"] = {
        key: sf.as_dict() for key, sf in source_fields.items()
    }
    base["__reasons__"] = reasons
    # FON-116 — the loader-context seam for the topline resolvers: the typed
    # policy object, as metadata (``__`` prefix: filtered by every serializer,
    # read by no engine). PR 3 passes it as ``policy`` to resolve_growth_by_year
    # / resolve_benchmark; until then it moves nothing.
    base[DATA_POLICY_KEY] = data_policy
    # Review I-1 — an analyst's incentive fee settles the HMA disclosure.
    if INCENTIVE_MGMT_FEE_KEY in analyst_override_paths:
        reasons.pop(INCENTIVE_MGMT_FEE_KEY, None)
    # Review C-1 — an analyst-entered departmental expense is not the
    # statement's figure, so it no longer pairs with the statement's revenue:
    # the expense engine prices it on projected, undisplaced Year-1 revenue.
    if base.get("t12_dept_revenue"):
        base["t12_dept_revenue"] = {
            rev: v
            for rev, v in base["t12_dept_revenue"].items()
            if _DEPT_EXPENSE_FOR_REVENUE[rev] not in analyst_override_paths
        }
    # FON-89 — say what Year-1 displacement the model runs with and why,
    # AFTER the override loop (the explicit y1_* / pip_displacement.*
    # assumptions are analyst overrides, so only now is the answer final).
    base["__displacement_status__"] = _displacement_status(
        base,
        sources,
        source_fields=frozenset(source_fields),
        analyst_override_paths=analyst_override_paths,
    )
    return base


async def _apply_growth_only_str_seed(
    session: AsyncSession,
    base: dict[str, Any],
    sources: dict[str, str],
    source_fields: dict[str, SourceField],
    reasons: dict[str, dict[str, Any]],
    *,
    deal_id: str,
    tenant_id: str,
    underwriting_as_of: date | None,
    str_noted_keys: frozenset[str],
) -> None:
    """FON-116 staged rollout (TEMPORARY — removed with the growth-only mode):
    a deal whose retired "Use STR rates" switch (``revenue_seed_from_str_forecast``)
    is on keeps the Year-1 rates it had before topline v2.

    * Both Year-1 rates written by the Market tab's button (STR-noted
      overrides) → they ARE the seed; the switch is tagged ``str_comp_set``.
    * Else the STR SUBJECT TTM (the subject's own trailing twelve months, an
      actual — as-of gated) replaces ``starting_occupancy`` / ``starting_adr``,
      badged ``str_subject_ttm`` (Sam QA 8/25, FON-61 61.2).
    * Deliberate difference from before v2: with no subject TTM the old path
      fell back to the 24-month STR scenario engine's Month-12 point (a
      synthetic +2.5% CAGR forecast). That fallback is not restored — the
      switch is tagged ``str_forecast_unavailable`` with the reason and Year 1
      stays on the basis it has (T-12 / analyst), or refuses with
      ``no_revenue_basis``.
    """
    if len(str_noted_keys & set(_STR_SEEDED_KEYS)) == len(_STR_SEEDED_KEYS):
        sources["revenue_seed_from_str_forecast"] = SOURCE_STR_COMP_SET
        return
    from .str_forecast_loader import load_str_subject_ttm

    reason: ReasonCode | None = None
    seed: tuple[float, float] | None = None
    try:
        str_docs = (
            await _str_documents(session, deal_id=deal_id, tenant_id=tenant_id)
            if underwriting_as_of is not None
            else []
        )
        if str_docs and all(
            _is_after_as_of(d.get("report_as_of"), d.get("report_as_of_precision"), underwriting_as_of)
            for d in str_docs
        ):
            reason = ReasonCode.NOT_KNOWABLE_AS_OF
        else:
            seed = await load_str_subject_ttm(session, deal_id=deal_id, tenant_id=tenant_id)
            if seed is not None and str_docs and not any(_as_of_date(d.get("report_as_of")) for d in str_docs):
                reason = ReasonCode.AS_OF_UNKNOWN
    except Exception:  # noqa: BLE001 — degrade to "unavailable", never silently
        logger.exception("str seed (growth-only): loader failed for deal %s — tagging unavailable", deal_id)
        seed, reason = None, None
    if seed is not None:
        occ, adr = seed
        base["starting_occupancy"] = occ
        base["starting_adr"] = adr
        for key in _STR_SEEDED_KEYS:
            sources[key] = SOURCE_STR_SUBJECT_TTM
            # The subject-TTM read carries no row identity: drop any stale
            # T-12 attribution rather than point at a row no longer used.
            source_fields.pop(key, None)
        sources["revenue_seed_from_str_forecast"] = SOURCE_STR_SUBJECT_TTM
        if reason is ReasonCode.AS_OF_UNKNOWN:
            reasons["revenue_seed_from_str_forecast"] = _reason(
                ReasonCode.AS_OF_UNKNOWN,
                "The STR report carries no reporting date, so it cannot be placed against the "
                "underwriting as-of date. The seed is used.",
            )
        return
    sources["revenue_seed_from_str_forecast"] = SOURCE_STR_UNAVAILABLE
    source_fields.pop("revenue_seed_from_str_forecast", None)
    reasons["revenue_seed_from_str_forecast"] = _reason(
        reason or ReasonCode.STR_UNAVAILABLE,
        (
            f"The STR report is dated after the underwriting as-of date ({underwriting_as_of})."
            if reason is ReasonCode.NOT_KNOWABLE_AS_OF
            else "STR rates were requested but the subject's STR TTM is not on file; the model "
            "stays on the T-12 base."
        ),
    )


async def _str_documents(session: AsyncSession, *, deal_id: str, tenant_id: str) -> list[Any]:
    """The deal's STR / STR_TREND extraction rows, newest first (identity +
    ``report_as_of`` only; ``str_forecast_loader`` owns the field read).
    ``[]`` on any failure. FON-116 staged rollout — used by the growth-only
    STR seed only."""
    as_of_expr = await _report_as_of_expr(session)
    try:
        rows = await session.execute(
            text(
                # tenant-scope predicate required by tenant_middleware
                f"""
                SELECT er.id AS extraction_result_id, er.document_id,
                       {as_of_expr}
                  FROM extraction_results er
                  JOIN documents d ON d.id = er.document_id
                 WHERE er.deal_id = :deal
                   AND er.tenant_id = :tenant
                   AND d.tenant_id = :tenant
                   AND UPPER(COALESCE(d.doc_type, '')) IN ('STR', 'STR_TREND')
                 ORDER BY er.created_at DESC
                """  # as_of_expr is a fixed column literal, never user input
            ),
            {"deal": deal_id, "tenant": tenant_id},
        )
        return [r._mapping for r in rows.fetchall()]
    except Exception:  # noqa: BLE001
        return []


def _t12_reference(
    revenue_actuals: Mapping[str, float], revenue_prov: Mapping[str, SourceField]
) -> ToplineReference | None:
    """The subject's own T-12 occupancy / ADR / RevPAR as the topline's
    REFERENCE row (it moves no number). ``None`` without a T-12 actual."""
    occ = revenue_actuals.get("occupancy")
    adr = revenue_actuals.get("adr")
    if occ is None and adr is None:
        return None
    revpar = revenue_actuals.get("revpar")
    if revpar is None and occ is not None and adr is not None:
        revpar = occ * adr
    prov = revenue_prov.get("occupancy") or revenue_prov.get("adr")
    period = prov.as_of if prov is not None else None
    try:
        return ToplineReference(
            occupancy=occ if occ is not None and 0 <= occ <= 1 else None,
            adr=adr if adr is not None and adr > 0 else None,
            revpar=revpar if revpar is not None and revpar >= 0 else None,
            period_label=f"T-12 to {period}" if period else "T-12",
            doc_name=None,
        )
    except ValidationError:
        return None


def _topline_adr_growth_source(base: Mapping[str, Any]) -> str:
    """The source id of the first out-year's resolved ADR growth (what a
    segment without its own ``adr_growth`` inherits)."""
    status = base.get(TOPLINE_STATUS_KEY) or {}
    for row in status.get("growth_by_year") or []:
        if row.get("year", 0) >= 2:
            return str((row.get("adr") or {}).get("source_id") or "market_forecast_unavailable")
    return "market_forecast_unavailable"


#: FON-116 staged rollout — the keys only the benchmark topline reads
#: (stored and validated in both modes; the growth-only status names them as
#: kept but not applied).
_TOPLINE_BENCHMARK_ONLY_KEYS: frozenset[str] = frozenset(
    {
        "index_mpi_target",
        "index_ari_target",
        "index_mpi_target_by_year",
        "index_ari_target_by_year",
        "penetration_ramp_by_year",
        "topline_benchmark_level",
    }
)

#: The growth scalars the topline replaces when the analyst did not set them.
_TOPLINE_GROWTH_SCALARS: tuple[str, ...] = ("occupancy_growth", "adr_growth")


def _apply_topline(
    base: dict[str, Any],
    sources: dict[str, str],
    source_fields: dict[str, SourceField],
    reasons: dict[str, dict[str, Any]],
    analyst_override_paths: set[str],
    *,
    rows: Sequence[Any],
    as_of: date | None,
    positioning: Any,
    policy: TenantDataPolicies,
    str_noted_keys: frozenset[str],
    t12: ToplineReference | None,
) -> None:
    """FON-116 / FON-117 — resolve the topline and park it on ``base``.

    Review I-4 / R2-I1 — the model calendar: the acquisition close date; with
    none, and a document forecast on file, a calendar ASSUMED from the
    underwriting as-of date; with neither, no calendar — the forecast stays
    unplaced with reason ``calendar_unknown`` (never the run date).
    ``topline_status.calendar_anchor`` names the anchor.

    Writes ``base["topline"]`` (the ``ToplineDrivers`` payload), the per-year
    growth lists, ``base[TOPLINE_STATUS_KEY]`` (the ``topline_status`` block),
    the Year-1 ``starting_*`` the topline sets (badged ``topline_benchmark``;
    an explicit analyst value is never overwritten) and ``revpar_growth`` for
    Returns when the analyst set none (the last projected year's resolved
    RevPAR growth — 0.0 badged ``market_forecast_unavailable`` when no figure
    exists). A growth scalar the analyst did not set is REMOVED from ``base``:
    no seeded rate is ever shown as the deal's growth.
    """
    from .topline import (
        TOPLINE_STATUS_KEY as _STATUS,
        build_topline,
        read_topline_inputs,
    )
    from ..engines.timeline import parse_iso_date
    from .topline import NO_CALENDAR_ANCHOR, build_growth_only, calendar_anchor, topline_mode
    from .topline_benchmark import resolve_benchmark
    from .topline_growth import (
        CALENDAR_UNKNOWN_DETAIL,
        class_bucket_from_positioning,
        document_growth_on_file,
        resolve_growth_by_year,
    )

    try:
        hold = int(base.get("hold_years") or 5)
    except (TypeError, ValueError):
        hold = 5
    hold = max(1, min(hold, 20))
    knowable = [
        r for r in rows
        if not _is_after_as_of(getattr(r, "report_as_of", None), getattr(r, "report_as_of_precision", None), as_of)
    ]
    # Review M-1 — identity, not equality: ``r not in knowable`` compared
    # frozen dataclasses field by field, quadratic on a deal with thousands
    # of extracted rows.
    knowable_ids = {id(r) for r in knowable}
    gated = sorted({(r.doc_type or "").upper() for r in rows if id(r) not in knowable_ids})
    # FON-116 staged rollout (temporary): ``growth_only`` (the default) runs
    # the growth half only — Year 1 stays on the subject's own basis set
    # above, no benchmark is resolved; ``benchmark`` runs FON-117 in full.
    mode = topline_mode()
    growth_only = mode == "growth_only"
    inputs = read_topline_inputs(
        base, sources, analyst_override_paths, str_noted_keys=str_noted_keys,
        derived_adr_source=SOURCE_DERIVED_FROM_REVPAR_GROWTH, mode=mode,
    )
    bucket = class_bucket_from_positioning(positioning)
    bench = None if growth_only else resolve_benchmark(
        knowable, class_bucket=bucket, forced_level=inputs.forced_level, policy=policy, gated_doc_types=gated
    )
    close = parse_iso_date(_iso_date_or_none(base.get("acquisition_close_date")))
    if close is not None or document_growth_on_file(knowable):
        anchor = calendar_anchor(close, underwriting_as_of=as_of)
    else:
        anchor = NO_CALENDAR_ANCHOR
    growth = resolve_growth_by_year(
        knowable,
        inputs.growth,
        # FON-121 — deal years: twelve months from the close.
        deal_years=anchor.years(hold),
        hold_years=hold,
        class_bucket=bucket,
        policy=policy,
        benchmark_base_year=bench.base_calendar_year if bench is not None else None,
        gated_doc_types=gated,
        # Decision 1b — occupancy flat after the stabilization year.
        stabilization_year=inputs.stabilization_year,
    )
    if bench is None:
        build = build_growth_only(
            growth, inputs, hold_years=hold, t12=t12, long_run=_long_run_growth(base, sources),
            stored_benchmark_keys=sorted(analyst_override_paths & _TOPLINE_BENCHMARK_ONLY_KEYS),
        )
    else:
        build = build_topline(
            bench, growth, inputs, hold_years=hold, t12=t12, long_run=_long_run_growth(base, sources)
        )
    # Metadata (``__`` prefix: never an assumption value) — read by the
    # revenue input builder only.
    base[TOPLINE_MODE_KEY] = mode
    if build.drivers is not None:
        base["topline"] = build.drivers.model_dump(mode="json")
    else:
        base.pop("topline", None)
    base[GROWTH_PROVENANCE_KEY] = [g.model_dump(mode="json") for g in build.growth_provenance]
    base["occupancy_growth_by_year"] = build.occupancy_growth_by_year
    base["adr_growth_by_year"] = build.adr_growth_by_year
    status = dict(build.status)
    status["data_policy"] = policy.as_dict()
    status["calendar_anchor"] = anchor.as_dict()
    doc_sourced = any(
        row[m]["source"] in ("cbre_horizons", "costar_submarket_forecast", "carried_forward")
        for row in status["growth_by_year"] for m in ("occupancy", "adr")
    )
    if anchor.assumed and doc_sourced:
        status["notes"] = [*status.get("notes", []), anchor.label]
    base[_STATUS] = status
    # The per-year growth lists carry the source of their first projected
    # out-year (the per-year sources travel on ``topline_status``) — the
    # lineage walk names them, never a "seed".
    for list_key, metric in (("occupancy_growth_by_year", "occupancy"), ("adr_growth_by_year", "adr")):
        if list_key in analyst_override_paths:
            sources[list_key] = SOURCE_ANALYST_OVERRIDE
            continue
        first = next((r for r in status["growth_by_year"] if r["year"] >= 2), None)
        sources[list_key] = (
            first[metric]["source_id"] if first is not None else "market_forecast_unavailable"
        )

    for key, value in (("starting_occupancy", build.year1_occupancy), ("starting_adr", build.year1_adr)):
        if value is None:
            continue
        base[key] = value
        sources[key] = SOURCE_TOPLINE_BENCHMARK
        source_fields.pop(key, None)

    state = status["growth_state"]
    calendar_unknown = bool(status.get("calendar_unknown"))
    growth_reason = (
        ReasonCode.LICENSE_WITHHELD if state == "withheld"
        # R2-I1 — a forecast on file that no calendar places: the close date
        # is the fix, ranked above the labelled 4.5% suggestion.
        else ReasonCode.CALENDAR_UNKNOWN
        if state in ("unavailable", "partially_sourced") and calendar_unknown
        # Review I-3 — a CoStar report extracted before the class series
        # existed is "re-extract", never "no market forecast".
        else ReasonCode.REEXTRACT_NEEDED
        if state in ("unavailable", "partially_sourced") and status.get("reextract_needed")
        else ReasonCode.NO_MARKET_FORECAST if state in ("unavailable", "partially_sourced")
        else None
    )
    for key in _TOPLINE_GROWTH_SCALARS:
        if key in analyst_override_paths or sources.get(key) == SOURCE_DERIVED_FROM_REVPAR_GROWTH:
            continue
        base.pop(key, None)
        sources.pop(key, None)
        source_fields.pop(key, None)
        if growth_reason is not None:
            reasons[key] = _reason(
                growth_reason,
                "Growth is resolved per year (topline_status.growth_by_year); "
                + ("a CoStar forecast is withheld by the workspace's data policy." if state == "withheld"
                   else f"{CALENDAR_UNKNOWN_DETAIL}." if growth_reason is ReasonCode.CALENDAR_UNKNOWN
                   else "; ".join(status["reextract_needed"]) if growth_reason is ReasonCode.REEXTRACT_NEEDED
                   else "no market forecast covers every projected year."),
            )
    if "revpar_growth" not in analyst_override_paths:
        base["revpar_growth"] = build.terminal_revpar_growth
        sources["revpar_growth"] = build.terminal_revpar_source
        source_fields.pop("revpar_growth", None)
        if build.terminal_revpar_source == "market_forecast_unavailable":
            reasons["revpar_growth"] = (
                _reason(
                    ReasonCode.CALENDAR_UNKNOWN,
                    f"{CALENDAR_UNKNOWN_DETAIL} — until then the exit-year NOI is not grown (0%).",
                )
                if calendar_unknown
                else _reason(
                    ReasonCode.REEXTRACT_NEEDED,
                    "; ".join(status["reextract_needed"])
                    + " Until then the exit-year NOI is not grown (0%).",
                )
                if status.get("reextract_needed")
                else _reason(
                    ReasonCode.NO_MARKET_FORECAST,
                    "No market forecast for the last projected year — the exit-year NOI is not grown "
                    "(0%). Set RevPAR growth manually, or apply the labelled 4.5% platform suggestion.",
                )
            )


def _apply_deal_year_timing(base: dict[str, Any], reasons: dict[str, dict[str, Any]]) -> None:
    """FON-121 review I1 — with an acquisition close date, deal years (twelve
    months from the close) govern every engine, Returns timing included.

    FON-67's ``acquisition_month_offset`` re-aligns the Returns monthly cash
    flows to CALENDAR years with a stub. On deal years it is 0 by
    construction, so a stored non-zero offset on a deal WITH a close date is
    not applied: it is removed from ``base`` and a ``not_applicable`` reason
    (with the stored value) says so, and Returns carries the same note. With
    no close date the offset applies as before."""
    from ..engines.deal_years import deal_years
    from ..engines.timeline import parse_iso_date

    raw = base.get("acquisition_month_offset")
    if raw in (None, ""):
        return
    try:
        offset = int(float(raw))
    except (TypeError, ValueError):
        return
    close = parse_iso_date(_iso_date_or_none(base.get("acquisition_close_date")))
    if close is None or offset == 0:
        return
    ys = deal_years(close, 1)
    year1 = ys[0].label if ys else "twelve months from the close"
    detail = (
        f"Acquisition month offset {offset} not applied: the deal has an acquisition close date "
        f"({close.isoformat()}), so every model year — Returns cash flows and sale dates included — runs "
        f"twelve months from it (Year 1 = {year1}). The stored offset aligned the Returns cash flows to "
        "calendar years (FON-67); clear it, or clear the close date to use it."
    )
    base.pop("acquisition_month_offset", None)
    base[DEAL_YEAR_TIMING_NOTE_KEY] = detail
    reasons["acquisition_month_offset"] = _reason(ReasonCode.NOT_APPLICABLE, detail)


def _long_run_growth(base: Mapping[str, Any], sources: Mapping[str, str]) -> Any:
    """Review I-2 — the source's long-run growth for the exit year: CBRE Hotel
    Horizons' long-run average RevPAR change, else its long-run ADR change
    (both loaded as-of gated by ``_load_cbre_horizons_overrides``). None when
    neither is on file."""
    from .topline import LongRunGrowth

    for key, what in (
        ("long_run_avg_revpar_growth", "RevPAR change"),
        ("long_run_avg_adr_change", "ADR change"),
    ):
        value = base.get(key)
        if sources.get(key) != SOURCE_CBRE_HORIZONS or not isinstance(value, (int, float)):
            continue
        return LongRunGrowth(
            value=float(value),
            source_id=SOURCE_CBRE_HORIZONS,
            label=f"CBRE Hotel Horizons long-run average {what} {float(value) * 100:+.1f}%",
        )
    return None


def _apply_revenue_basis(
    base: dict[str, Any],
    sources: dict[str, str],
    source_fields: dict[str, SourceField],
    reasons: dict[str, dict[str, Any]],
) -> None:
    """Review I-5 — after every source had its say (analyst value, topline
    Year 1, T-12 actual), a Year-1 occupancy / ADR still missing stays ABSENT
    from ``base`` with a ``no_revenue_basis`` reason, and ``topline_status``
    says so (``revenue_basis``). The runners turn it into the typed failure."""
    missing = missing_revenue_basis(base)
    for key in missing:
        base.pop(key, None)
        sources.pop(key, None)
        source_fields.pop(key, None)
        reasons[key] = _reason(ReasonCode.NO_REVENUE_BASIS, _missing_revenue_basis_message(missing))
    status = base.get(TOPLINE_STATUS_KEY)
    if isinstance(status, dict):
        status["revenue_basis"] = {
            "state": "missing" if missing else "present",
            "missing": list(missing),
            "message": _missing_revenue_basis_message(missing) if missing else None,
        }
        # FON-116 — which source set each Year-1 rate (the growth-only basis
        # line names it; the benchmark topline badges ``topline_benchmark``).
        status["year1_sources"] = {
            "occupancy": sources.get("starting_occupancy"),
            "adr": sources.get("starting_adr"),
        }


def _reason(code: ReasonCode, detail: str | None = None) -> dict[str, Any]:
    """One ``__reasons__`` entry."""
    return {"code": code, "detail": detail}


#: The ceiling on ``other_revenue_pct_of_rooms`` derived from a statement. A
#: statement that reads above it is clipped WITH a ``needs_review`` notice.
OTHER_REVENUE_PCT_CAP = 0.30


#: The assumption keys a revenue canonical feeds. Expense canonicals ARE
#: their assumption keys.
_REVENUE_LINE_KEYS: dict[str, tuple[str, ...]] = {
    "occupancy": ("starting_occupancy",),
    "adr": ("starting_adr",),
    "revpar": ("starting_adr", "starting_occupancy"),
    "resort_fees": ("starting_resort_fees",),
    "fb_revenue": ("fb_revenue_per_occupied_room",),
    "rooms_revenue": ("other_revenue_pct_of_rooms",),
    "other_revenue": ("other_revenue_pct_of_rooms",),
    "misc_revenue": ("other_revenue_pct_of_rooms",),
}
#: Assumptions derived from more than one line: a filled input line flags
#: them whichever line their source row names.
_DERIVED_LINE_KEYS: frozenset[str] = frozenset(
    {"fb_revenue_per_occupied_room", "other_revenue_pct_of_rooms"}
)


def _loader_notices(
    source_fields: Mapping[str, SourceField],
    *,
    conflicts: list[_StatementConflict],
    fills: list[_LineFill],
    other_ratio_capped_detail: str | None,
    already: Mapping[str, Any],
    skips: list[_LineSkip] = (),  # type: ignore[assignment]
    footing_notes: list[_FootingNote] = (),  # type: ignore[assignment]
    sources: Mapping[str, str] | None = None,
) -> dict[str, dict[str, Any]]:
    """``needs_review`` reasons for Year-1 assumptions the analyst must review:

    * every key grounded on a statement with a same-period conflict — the
      note names each statement once, why the one used was chosen, and which
      lines came from which other statement;
    * every key whose line was read from a statement other than the primary
      one (same period or another period), with source and period;
    * every key whose line the primary lacks and no eligible statement
      carried (a monthly slice, or a statement over two years older), so the
      documented default is used;
    * every revenue-derived key grounded on a statement whose revenue lines
      fail their own footing;
    * a clipped other-revenue ratio.

    A key that already carries a reason keeps it: the earlier entry travels
    under ``also`` (never silently dropped).
    """
    sources = sources or {}
    # Per key: statement label -> how the note already names it ("the
    # primary statement" / "the statement used" / "the source statement"),
    # so a later part refers back instead of naming it twice.
    named: dict[str, dict[str, str]] = {}
    details: dict[str, list[str]] = {}

    def _add(key: str, text: str, labels: Mapping[str, str]) -> None:
        parts = details.setdefault(key, [])
        if text not in parts:
            parts.append(text)
            seen = named.setdefault(key, {})
            for label, role in labels.items():
                seen.setdefault(label, role)

    def _keys_for(canonical: str) -> tuple[str, ...]:
        return _REVENUE_LINE_KEYS.get(canonical, (canonical,))

    conflict_docs: set[str] = set()
    for conflict in conflicts:
        if conflict.document_id is None:
            continue
        conflict_docs.add(conflict.document_id)
        # Lines read from another statement, appended to that statement's
        # entry (same period) or as one closing clause (other periods).
        per_doc: dict[str | None, list[str]] = {}
        elsewhere: dict[str, list[str]] = {}
        sibling_docs = {doc for doc, _label, _clause in conflict.others}
        for fill in fills:
            if fill.primary_document_id != conflict.document_id:
                continue
            words = _LINE_WORDS.get(fill.canonical, fill.canonical)
            if fill.document_id in sibling_docs:
                bucket = per_doc.setdefault(fill.document_id, [])
            else:
                bucket = elsewhere.setdefault(f"{fill.source_label} ({fill.where})", [])
            if words not in bucket:
                bucket.append(words)
        extra = {doc: "supplies " + ", ".join(lines) for doc, lines in per_doc.items()}
        text_ = _compose_conflict(conflict, extra) if conflict.used_label else conflict.detail
        if elsewhere:
            text_ += " Lines no statement of this period carries are read from: " + "; ".join(
                f"{', '.join(lines)} from {src}" for src, lines in elsewhere.items()
            ) + "."
        labels = {conflict.used_label: "the statement used"} | {
            label: "the other statement" for _d, label, _c in conflict.others
        }
        for key in sorted(source_fields):
            if source_fields[key].document_id == conflict.document_id:
                _add(key, text_, labels)

    # Fills not already described by a conflict note on the same key.
    fill_groups: dict[str, dict[str, list[str]]] = {}
    fill_primary: dict[str, str] = {}
    for fill in fills:
        if fill.primary_document_id in conflict_docs:
            covered = True
        else:
            covered = False
        for key in _keys_for(fill.canonical):
            sf = source_fields.get(key)
            if sf is None:
                continue
            if not (
                key in _DERIVED_LINE_KEYS
                or (sf.document_id == fill.document_id and sf.resolution.field_name == fill.field_name)
            ):
                continue
            if covered and key in details:
                continue
            src = f"{fill.source_label} ({fill.where})"
            lines = fill_groups.setdefault(key, {}).setdefault(src, [])
            words = _LINE_WORDS.get(fill.canonical, fill.canonical)
            if words not in lines:
                lines.append(words)
            fill_primary[key] = fill.primary_label
    for key, by_src in fill_groups.items():
        primary = fill_primary[key]
        prim_name = primary.rsplit(" (", 1)[0]
        lead = (
            f"Not on {named[key][prim_name]}"
            if prim_name in named.get(key, {})
            else f"Not on {primary}, the primary statement"
        )
        body = "; ".join(f"{', '.join(lines)}, read from {src}" for src, lines in by_src.items())
        _add(
            key,
            f"{lead}: {body}.",
            {prim_name: "the primary statement"}
            | {s_.rsplit(" (", 1)[0]: "the statement it is read from" for s_ in by_src},
        )

    for skip in skips:
        for key in _keys_for(skip.canonical):
            if sources.get(key) == SOURCE_ANALYST_OVERRIDE:
                continue
            if key in source_fields and key not in _DERIVED_LINE_KEYS:
                continue
            role = named.get(key, {}).get(skip.primary_name)
            text_ = (
                f"{_LINE_WORDS.get(skip.canonical, skip.canonical)} is not on {role}; "
                f"{skip.why}, so the platform default is used."
                if role and skip.why
                else skip.detail
            )
            _add(key, text_, {skip.primary_name: "the primary statement"} if skip.primary_name else {})

    for note in footing_notes:
        noted: set[str] = set()
        for canonical in sorted(note.canonicals):
            for key in _keys_for(canonical):
                sf = source_fields.get(key)
                if sf is None or key in noted:
                    continue
                noted.add(key)
                if key not in _DERIVED_LINE_KEYS and sf.document_id != note.document_id:
                    continue
                role = named.get(key, {}).get(note.label)
                subject = role[0].upper() + role[1:] if role else note.label
                _add(
                    key,
                    f"{subject} does not foot: {note.why}; review its revenue lines.",
                    {note.label: "the statement"},
                )

    if other_ratio_capped_detail and "other_revenue_pct_of_rooms" in source_fields:
        _add("other_revenue_pct_of_rooms", other_ratio_capped_detail, {})
    out: dict[str, dict[str, Any]] = {}
    for key, parts in details.items():
        entry = _reason(ReasonCode.NEEDS_REVIEW, " ".join(parts))
        earlier = already.get(key)
        if earlier is not None:
            entry["also"] = [earlier]
        out[key] = entry
    return out


# ───────────── FON-89 — Year-1 displacement status (honest UI) ─────────────
#
# Year-1 renovation displacement comes ONLY from explicit assumptions (Sam,
# 2026-10-15): the analyst's ``y1_occupancy_displacement_pct`` /
# ``y1_adr_displacement_pct`` overrides, or the analyst's structured
# ``pip_displacement.*`` closure schedule. A renovation budget — typed by the
# analyst, read off the OM's broker pro forma, or read off a PIP / CapEx
# document — is a capital cost and never moves Year-1 occupancy or ADR on its
# own. ``_displacement_status`` is computed once the loader is done (every
# override applied) and travels on ``GET /deals/{id}/assumption_sources`` as
# ``displacement_status``; the CAPEX tab's Renovation section and the Future
# P&L Year-1 basis line print its ``detail`` verbatim. Numbers in the detail
# are the loader's own (the percentages the revenue engine will apply) —
# nothing is invented here.

#: ``displacement_status.state`` vocabulary (closed set; the web switches on it).
DISPLACEMENT_ON_ANALYST = "on_analyst"
DISPLACEMENT_ON_PIP_SCHEDULE = "on_pip_schedule"
#: Sam, 2026-10-15 — the explicit renovation displacement schedule is set and
#: moves at least one model year. It outranks both the scalar ``y1_*`` and the
#: ``pip_displacement.*`` levers inside the revenue engine (never stacked), so
#: the status names the periods and says the others are not applied.
DISPLACEMENT_ON_SCHEDULE = "on_schedule"

#: The ``field_overrides`` key of the explicit schedule (one list, one note).
KEY_RENOVATION_SCHEDULE = "renovation_displacement_schedule"
DISPLACEMENT_ON = "on"
DISPLACEMENT_OFF_ANALYST = "off_analyst"
DISPLACEMENT_OFF_NO_ASSUMPTION = "off_no_assumption"

_DISPLACEMENT_PCT_KEYS = frozenset(
    {"y1_occupancy_displacement_pct", "y1_adr_displacement_pct"}
)

#: The sentence for "no explicit displacement assumption" — never implies the
#: budget causes (or should cause) an impact.
_DISPLACEMENT_NONE_DETAIL = (
    "No Year-1 renovation impact — set rooms offline / rate displacement "
    "assumptions to model one."
)
_DISPLACEMENT_BUDGET_IS_CAPITAL = (
    " The renovation budget is a capital cost only; it does not change "
    "Year-1 occupancy or ADR."
)


def _pct_label(fraction: float) -> str:
    """``0.15`` → ``"15%"``; ``0.075`` → ``"7.5%"``."""
    pct = fraction * 100.0
    return f"{pct:.0f}%" if abs(pct - round(pct)) < 1e-9 else f"{pct:.1f}%"


def _displacement_status(
    base: dict[str, Any],
    sources: dict[str, str],
    *,
    source_fields: frozenset[str],
    analyst_override_paths: set[str],
) -> dict[str, Any]:
    """Describe the Year-1 displacement the model will run with, and why.

    Returns ``{active, state, source, detail, renovation_budget,
    renovation_budget_per_key, y1_occupancy_displacement_pct,
    y1_adr_displacement_pct}``. ``state`` is one of the ``DISPLACEMENT_*``
    constants; ``detail`` is the sentence the UI prints. ``source`` is the
    renovation budget's label, carried for context only — it never decides
    the state (``source_fields`` is accepted for the same reason and unused).
    """

    def _f(v: Any) -> float:
        try:
            return float(v) if v not in (None, "") else 0.0
        except (TypeError, ValueError):
            return 0.0

    budget = _f(base.get("renovation_budget"))
    keys = _f(base.get("keys"))
    per_key = budget / keys if keys > 0 else 0.0
    occ = _f(base.get("y1_occupancy_displacement_pct"))
    adr = _f(base.get("y1_adr_displacement_pct"))
    source = sources.get("renovation_budget", SOURCE_SEED)
    analyst_set_pct = bool(_DISPLACEMENT_PCT_KEYS & analyst_override_paths)
    # The structured closure schedule wins over the flat percentages inside
    # the revenue engine (``closure_strategy != "none"``), so it is checked
    # first — the status names the lever the engine actually pulls.
    schedule = _build_pip_displacement(base)
    schedule_on = schedule is not None and schedule.closure_strategy != "none"
    flat_on = occ > 0.0 or adr > 0.0
    active = schedule_on or flat_on
    pcts = f"occupancy −{_pct_label(occ)}, ADR −{_pct_label(adr)}"
    # Sam, 2026-10-15 — the explicit renovation displacement schedule outranks
    # both levers above inside the revenue engine, so it is checked before
    # either. The per-year factors are the engine's own helper's output —
    # the status never re-derives a number.
    closed_months = _closed_months_for(base)
    # Months inside a closure are dropped: the closure already covers them.
    reno_schedule = [
        p.model_copy(update={"start_month": max(p.start_month, closed_months + 1)})
        for p in _coerce_renovation_schedule(base)
        if p.end_month > closed_months
    ]
    reno_by_year: dict[int, Any] = {}
    if reno_schedule:
        from ..engines.revenue import renovation_displacement_factors

        try:
            hold = int(float(base.get("hold_years") or 5))
        except (TypeError, ValueError):
            hold = 5
        reno_by_year = renovation_displacement_factors(reno_schedule, max(1, hold))
    reno_schedule_on = bool(reno_by_year)

    extra: dict[str, Any] = {
        "schedule": [p.model_dump() for p in reno_schedule],
        "schedule_by_year": [reno_by_year[k].model_dump() for k in sorted(reno_by_year)],
    }

    if reno_schedule_on:
        from ..engines.revenue import schedule_period_label

        active = True
        state = DISPLACEMENT_ON_SCHEDULE
        periods = "; ".join(schedule_period_label(p) for p in reno_schedule)
        # Factors → the percentage haircut a reviewer reads (×0.875 → −12.5%).
        years = "; ".join(
            f"Year {y}: occupancy −{_pct_label(1.0 - reno_by_year[y].occupancy_factor)}, "
            f"ADR −{_pct_label(1.0 - reno_by_year[y].adr_factor)}"
            for y in sorted(reno_by_year)
        )
        detail = (
            f"Renovation impact on — analyst-set displacement schedule "
            f"({periods}). {years}."
        )
        if 1 not in reno_by_year:
            detail += " Year 1 is not inside a renovation period and is undisplaced."
        if flat_on or schedule_on:
            superseded: list[str] = []
            if flat_on:
                superseded.append(f"the Year-1 displacement assumptions ({pcts})")
            if schedule_on:
                superseded.append("the renovation closure schedule")
            detail += (
                f" The renovation schedule takes precedence; {' and '.join(superseded)} "
                f"{'are' if len(superseded) > 1 else 'is'} not applied in addition."
            )
    elif reno_schedule:
        # Every period lies past the hold — nothing to apply. Say so rather
        # than fall through to a sentence that denies the schedule exists.
        active = False
        state = DISPLACEMENT_OFF_ANALYST
        detail = (
            "No renovation impact — the displacement schedule's periods all "
            "fall after the projection period, so no model year is displaced."
        )
    elif schedule_on:
        state = DISPLACEMENT_ON_PIP_SCHEDULE
        strategy = str(schedule.closure_strategy).replace("_", " ")
        detail = (
            f"Year-1 renovation impact on — analyst-set PIP closure schedule "
            f"({strategy})."
        )
    elif flat_on and analyst_set_pct:
        state = DISPLACEMENT_ON_ANALYST
        detail = (
            f"Year-1 renovation impact on — analyst-set displacement "
            f"assumptions ({pcts})."
        )
    elif flat_on:
        state = DISPLACEMENT_ON
        detail = f"Year-1 renovation impact on ({pcts})."
    elif analyst_set_pct:
        state = DISPLACEMENT_OFF_ANALYST
        detail = (
            "No Year-1 renovation impact — the displacement assumptions are "
            "analyst-set to 0."
        )
    else:
        state = DISPLACEMENT_OFF_NO_ASSUMPTION
        detail = _DISPLACEMENT_NONE_DETAIL + (
            _DISPLACEMENT_BUDGET_IS_CAPITAL if budget > 0.0 else ""
        )

    if closed_months > 0:
        from .topline import _displacement_on_top

        if (active or _coerce_renovation_schedule(base)) and not _displacement_on_top(base):
            active = False
            state = DISPLACEMENT_OFF_ANALYST
            detail = "No renovation impact beyond the closure, which already covers the displacement set."
        detail = (
            f"Closed until the opening date: the first {closed_months} months earn nothing and carry "
            f"no operating costs. Taxes, insurance and other fixed charges keep running. {detail}"
        )
    return {
        "active": active,
        "state": state,
        "source": source,
        "detail": detail,
        "renovation_budget": budget,
        "renovation_budget_per_key": per_key,
        "y1_occupancy_displacement_pct": occ,
        "y1_adr_displacement_pct": adr,
        **extra,
    }


#: Source labels that CONTRADICT document provenance — an analyst typed the
#: number, the deals row carried it, it was derived from another assumption,
#: or it was refused. A key tagged with one of these carries no
#: ``__source_fields__`` entry.
#:
#: ``seed`` is deliberately NOT here. Two derived Year-1 anchors
#: (``fb_revenue_per_occupied_room``, ``other_revenue_pct_of_rooms``) are
#: computed from extracted T-12 revenue lines but have always kept the
#: ``seed`` label — a pre-existing labelling gap in ``__sources__`` that
#: Phase 2.1 must not "fix", because that map is the live contract an
#: external tester is mid-QA against. Recording the row those numbers came
#: off is additive and makes the gap visible instead of hiding it.
_NON_DOCUMENT_SOURCES: frozenset[str] = frozenset({
    SOURCE_DEAL_ROW,
    SOURCE_ANALYST_OVERRIDE,
    SOURCE_DERIVED_FROM_REVPAR_GROWTH,
    SOURCE_PIP_USER,
    SOURCE_ROI_USER,
    SOURCE_CAPEX_FFE_DEFAULT,
    SOURCE_STR_UNAVAILABLE,
    SOURCE_CBRE_HORIZONS_UNAVAILABLE,
    SOURCE_OM_COMPS_UNAVAILABLE,
})


# Phase 2.1 — which document types would ground each headline assumption.
# Used ONLY to explain a value that is still a seed: ``no_document`` when
# the deal carries none of those types, ``no_source`` when it does and
# nothing resolved. Keys not listed here get no reason (they are modelling
# choices — hold_years, closing_costs_pct — that no document grounds).
_SEED_REASON_DOC_TYPES: dict[str, tuple[str, ...]] = {
    "starting_occupancy": ("T12", "PNL", "PNL_MONTHLY", "PNL_YTD"),
    "starting_adr": ("T12", "PNL", "PNL_MONTHLY", "PNL_YTD"),
    "fb_revenue_per_occupied_room": ("T12", "PNL", "PNL_MONTHLY", "PNL_YTD"),
    "other_revenue_pct_of_rooms": ("T12", "PNL", "PNL_MONTHLY", "PNL_YTD"),
    "purchase_price": ("OM",),
    "keys": ("OM",),
    # FON-101 — a PIP / CapEx document grounds the renovation budget too.
    "renovation_budget": ("OM", "CAPEX"),
    "entry_cap_rate": ("OM",),
    "ltv": ("OM",),
    "interest_rate": ("OM",),
    "amortization_years": ("OM",),
    "term_years": ("OM",),
    "exit_cap_rate": ("OM",),
    "adr_growth": ("CBRE_HORIZONS",),
    "revpar_growth": ("CBRE_HORIZONS",),
    # FON-109 — a PNL_BENCHMARK no longer grounds these (it is a suggestion
    # the analyst applies as an override), so only a portfolio P&L counts.
    "mgmt_fee_pct": ("PORTFOLIO_PNL", "LEASES"),
    "ffe_reserve_pct": ("PORTFOLIO_PNL", "LEASES"),
}


async def _deal_doc_types(
    session: AsyncSession, *, deal_id: str, tenant_id: str
) -> frozenset[str]:
    """Uppercased ``doc_type``s of the deal's EXTRACTED documents.

    A read failure propagates (the run fails ``load_error``): "we cannot see
    the deal's documents" is not the same statement as "no document was
    uploaded", and only the second may be told to the analyst.
    """
    rows = await session.execute(
        text(
            # tenant-scope predicate required by tenant_middleware
            """
            SELECT DISTINCT UPPER(COALESCE(d.doc_type, '')) AS dt
              FROM documents d
             WHERE d.deal_id = :deal
               AND d.tenant_id = :tenant
            """
        ),
        {"deal": deal_id, "tenant": tenant_id},
    )
    return frozenset(str(r[0]) for r in rows.fetchall() if r[0])


async def _seed_reasons(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    sources: Mapping[str, str],
    already: Mapping[str, Any],
    grounded: frozenset[str] = frozenset(),
) -> dict[str, dict[str, Any]]:
    """``no_document`` / ``no_source`` for every key still on the seed.

    A key that already carries a reason (the as-of gate got there first) is
    left alone — that reason is more specific. So is a key in ``grounded``:
    it names a real extraction row, so "no source" would be a lie even
    though its label still reads ``seed``.
    """
    pending = [
        key
        for key, doc_types in _SEED_REASON_DOC_TYPES.items()
        if sources.get(key) == SOURCE_SEED
        and key not in already
        and key not in grounded
        and doc_types
    ]
    if not pending:
        return {}
    have = await _deal_doc_types(session, deal_id=deal_id, tenant_id=tenant_id)
    out: dict[str, dict[str, Any]] = {}
    for key in pending:
        doc_types = _SEED_REASON_DOC_TYPES[key]
        wanted = " / ".join(doc_types)
        if have & set(doc_types):
            out[key] = _reason(
                ReasonCode.NO_SOURCE,
                f"The deal has a {wanted} document but none of its "
                f"extracted fields resolves to this assumption.",
            )
        else:
            out[key] = _reason(
                ReasonCode.NO_DOCUMENT,
                f"No {wanted} document has been uploaded to the deal.",
            )
    return out


# Canonical T-12 expense-actual keys (per-line dollar amounts). When the
# analyst overrides one of these, route it into ``t12_expense_actuals``
# so the Expense engine sees it as a Y1 anchor instead of a stray
# top-level field. Keep in sync with `T12_EXPENSE_FIELD_ALIASES` keys.
_OVERRIDE_EXPENSE_ACTUAL_KEYS: frozenset[str] = frozenset({
    "rooms_dept_expense",
    "fb_dept_expense",
    "other_dept_expense",
    "administrative_general",
    "information_telecom",
    "sales_marketing",
    "property_operations",
    "utilities",
    "property_taxes",
    "insurance",
    "mgmt_fee",
    "ffe_reserve",
})

# E-016 — per-line projection-method override paths:
# ``projection_methods.<line>.method`` (growth | pct_revenue | por | par) and
# ``projection_methods.<line>.value`` (number, or null = the method's default).
_PROJECTION_METHOD_FIELDS: frozenset[str] = frozenset({"method", "value"})
_PROJECTION_METHOD_NAMES: frozenset[str] = frozenset(
    {"growth", "pct_revenue", "por", "par"}
)


def _parse_projection_method_path(path: str) -> tuple[str, str] | None:
    """Split ``projection_methods.<line>.<field>`` → ``(line, field)``."""
    if not isinstance(path, str) or not path.startswith("projection_methods."):
        return None
    from ..engines.expense import PROJECTION_METHOD_LINES

    parts = path.split(".")
    if len(parts) != 3:
        return None
    _, line, field = parts
    if line not in PROJECTION_METHOD_LINES or field not in _PROJECTION_METHOD_FIELDS:
        return None
    return line, field


def _coerce_projection_methods(base: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The analyst's per-line methods as ``{line: {method, value}}``.

    Reads the nested map the persisted-override loop builds AND flat
    ``projection_methods.<line>.<field>`` keys a run request body may carry.
    Entries with no / an unknown method are dropped (the line keeps its
    default); a non-numeric value reads as None (the method's default).
    """
    raw: dict[str, dict[str, Any]] = {}
    nested = base.get("projection_methods")
    if isinstance(nested, dict):
        for line, entry in nested.items():
            if isinstance(entry, dict):
                raw.setdefault(str(line), {}).update(entry)
    for key, val in base.items():
        parsed = _parse_projection_method_path(key)
        if parsed is not None:
            raw.setdefault(parsed[0], {})[parsed[1]] = val
    out: dict[str, dict[str, Any]] = {}
    for line, entry in raw.items():
        method = entry.get("method")
        if isinstance(method, dict):
            method = method.get("value")
        if method not in _PROJECTION_METHOD_NAMES:
            continue
        value = entry.get("value")
        if isinstance(value, dict):
            value = value.get("value")
        try:
            num = (
                float(value)
                if value not in (None, "") and not isinstance(value, bool)
                else None
            )
        except (TypeError, ValueError):
            num = None
        out[line] = {"method": method, "value": num}
    return out


def _projection_method_kwargs(base: dict[str, Any]) -> dict[str, Any]:
    """ExpenseEngineInput kwargs for E-016 — empty when no method is set."""
    methods = _coerce_projection_methods(base)
    if not methods:
        return {}
    kwargs: dict[str, Any] = {"projection_methods": methods}
    try:
        keys = int(base.get("keys") or 0)
    except (TypeError, ValueError):
        keys = 0
    if keys >= 1:
        kwargs["keys"] = keys
    return kwargs


# Hotel-type ratio overrides — these beat the HOTEL_TYPE_DEFAULTS dict
# on the Expense engine. Land them in ``base['overrides']`` so the
# engine's existing override-merge path picks them up.
_OVERRIDE_RATIO_KEYS: frozenset[str] = frozenset({
    "rooms_dept_pct",
    "fb_dept_pct",
    "other_dept_pct",
    "undistributed_pct_revenue",
    "fixed_pct_revenue",
})


# Wave 2 P2.1 — segment overrides. The analyst can override any of the
# 5 segments × 4 fields (mix_pct, adr, channel_cost_pct, adr_growth)
# via the OverridePanel. We route these into ``base["segments_overrides"]``
# as a nested ``{segment_name: {field: value}}`` dict; the segment
# builder consumes that map after layering on the STR_SEGMENTATION
# defaults so analyst intent wins regardless of seed source.
_SEGMENT_NAMES: tuple[str, ...] = (
    "transient_bar",
    "transient_ota",
    "corporate",
    "group",
    "contract",
)
_SEGMENT_FIELDS: tuple[str, ...] = (
    "mix_pct",
    "adr",
    "channel_cost_pct",
    "adr_growth",
)
_OVERRIDE_SEGMENT_KEYS: frozenset[str] = frozenset({
    f"segments.{seg}.{field}"
    for seg in _SEGMENT_NAMES
    for field in _SEGMENT_FIELDS
})




# Wave 2 P2.5 - capex three-bucket override paths. Scalars route into
# the canonical ``capex_plan.*`` map; ``roi_projects`` is a full-array
# replacement (analysts add/remove projects explicitly).
_OVERRIDE_CAPEX_SCALAR_KEYS: frozenset[str] = frozenset({
    "capex_plan.pip.total_usd",
    "capex_plan.pip.per_key_usd",
    "capex_plan.pip.completion_quarter",
    "capex_plan.non_pip.annual_pct_of_revenue",
    "capex_plan.non_pip.minimum_per_key_per_year",
})
_OVERRIDE_CAPEX_LIST_KEYS: frozenset[str] = frozenset({
    "capex_plan.pip.timing_pct_by_year",
    "capex_plan.roi_projects",
})
# FON-95 part 2 — Index Analysis penetration targets by model year (lists).
_OVERRIDE_INDEX_BY_YEAR_KEYS: frozenset[str] = frozenset({
    "index_mpi_target_by_year",
    "index_ari_target_by_year",
    # FON-116 / FON-117 — topline v2 per-year lists (``services.topline``).
    "occupancy_growth_by_year",
    "adr_growth_by_year",
    "penetration_ramp_by_year",
})


def _parse_segment_override_path(path: str) -> tuple[str, str] | None:
    """Split ``segments.<name>.<field>`` into ``(name, field)``.

    Returns ``None`` for paths that aren't segment overrides — caller
    treats those as legacy top-level keys.
    """
    if not path.startswith("segments."):
        return None
    parts = path.split(".", 2)
    if len(parts) != 3:
        return None
    _, name, field = parts
    if name not in _SEGMENT_NAMES or field not in _SEGMENT_FIELDS:
        return None
    return name, field


# Wave 2 P2.4 — structured PIP displacement overrides. The OverridePanel
# writes scalar keys (and one JSON-array key for the month-by-month
# schedule) under the ``pip_displacement.*`` path prefix; we route them
# into ``base['pip_displacement_overrides']`` so the revenue builder can
# materialize a ``PIPDisplacement``.
_OVERRIDE_PIP_KEYS: frozenset[str] = frozenset({
    "pip_displacement.closure_strategy",
    "pip_displacement.brand",
    "pip_displacement.revpar_index_post_reno",
    "pip_displacement.occupancy_recovery_months",
    "pip_displacement.pct_rooms_offline_by_month",
})


# Wave 3 W3.1 — Comparable Sales overrides. The analyst pins a manual
# derived cap rate (``derived_cap_rate_override``, 0..100 percent) or
# marks specific comp rows as excluded from the derivation
# (``exclude_transaction_ids``, JSON array of transaction_id strings).
# Both land on ``base['comp_sales_overrides']`` and the comp-sales
# engine consumes them when building the CompSalesSet.
_OVERRIDE_COMPS_KEYS: frozenset[str] = frozenset({
    "comp_sales.derived_cap_rate_override",
    "comp_sales.exclude_transaction_ids",
})


# Wave 4 W4.4 — debt stack v2 overrides. The Debt tab writes
# tranche-indexed scalars (``debt_stack.tranches.<idx>.<field>``) for
# rate/principal/amort along with the stack-level refi knobs. Every
# override here lands on ``base['debt_stack_overrides']`` as a nested
# map the debt-stack builder consumes; provenance is tagged
# SOURCE_ANALYST_OVERRIDE so the UI badge reads "Analyst override".
# FON-63 (Wave 2) — the Loan Terms workspace adds the floating build-up
# (rate_type / spread / index / floor / cap); keep in lockstep with
# ``engines.debt._TRANCHE_OVERRIDE_FIELDS``. ``rate_type`` is the one
# string-valued tranche field ("fixed" | "floating").
_DEBT_STACK_TRANCHE_FIELDS: tuple[str, ...] = (
    "rate_pct",
    "rate_type",
    "spread_pct",
    "index_rate_pct",
    "rate_floor_pct",
    "rate_cap_pct",
    "principal_usd",
    "amortization_months",
    "io_period_months",
    "upfront_fee_pct",
    "exit_fee_pct",
)
_DEBT_STACK_TRANCHE_STRING_FIELDS: frozenset[str] = frozenset({"rate_type"})
# FON-63 — the senior origination fee has exactly ONE owner: the Debt tab. The
# capital engine's ``loan_costs_pct`` (the Sources & Uses "Senior Loan
# Origination Fee") and the Debt tab's tranche fee are the same assumption on
# the same base, so both are resolved from this key. The deal's
# ``loan_costs_pct`` (1.5%) is the SEED it starts on; an analyst edit wins.
SENIOR_ORIGINATION_FEE_KEY = "debt_stack.tranches.0.upfront_fee_pct"


def _seed_senior_origination_fee_pct(base: dict[str, Any]) -> float:
    """The Fondok seed for the senior origination fee, as a 0..10 percent."""
    try:
        return max(0.0, float(base.get("loan_costs_pct", 0.015)) * 100.0)
    except (TypeError, ValueError):
        return 1.5


def _resolve_senior_origination_fee(
    base: dict[str, Any], sources: dict[str, str]
) -> None:
    """Land the RESOLVED senior origination fee on the assumption vocabulary.

    Called on both ``_load_engine_inputs`` return paths so the key always
    carries what the engines actually charged (the seed, or the analyst's Debt
    tab edit). Its provenance label follows ``loan_costs_pct`` unless the
    override loop already stamped it as an analyst override.
    """
    base[SENIOR_ORIGINATION_FEE_KEY] = _resolved_senior_origination_fee_pct(base)
    if sources.get(SENIOR_ORIGINATION_FEE_KEY) in (None, SOURCE_SEED):
        sources[SENIOR_ORIGINATION_FEE_KEY] = sources.get(
            "loan_costs_pct", SOURCE_SEED
        )


def _resolved_senior_origination_fee_pct(base: dict[str, Any]) -> float:
    """The senior origination fee the Debt tab RESOLVES to, as a 0..10 percent.

    An analyst edit on the Debt tab lands in
    ``base['debt_stack_overrides']['tranches'][0]['upfront_fee_pct']``; absent
    one, the deal's own ``loan_costs_pct`` seed stands. Capital reads this so
    editing the fee on Debt moves Sources & Uses, Total Uses, required equity
    and LTC — one number, one owner.
    """
    tranches = ((base.get("debt_stack_overrides") or {}).get("tranches") or {})
    ov = tranches.get(0)
    if ov is None:
        ov = tranches.get("0")
    if isinstance(ov, dict) and "upfront_fee_pct" in ov:
        try:
            return max(0.0, float(ov["upfront_fee_pct"]))
        except (TypeError, ValueError):
            pass
    return _seed_senior_origination_fee_pct(base)

_DEBT_STACK_TRANCHE_INDEXES: tuple[int, ...] = (0, 1, 2)
# FON-63 (Wave 2) — covenant thresholds are analyst inputs on the Debt tab
# (fractions for LTV / LTC / debt yield, a ratio for DSCR). They land on the
# stack-level map exactly where ``engines.debt._covenant_thresholds`` reads.
_DEBT_STACK_COVENANT_KEYS: frozenset[str] = frozenset({
    "debt_stack.covenant_max_ltv",
    "debt_stack.covenant_max_ltc",
    "debt_stack.covenant_min_dscr",
    "debt_stack.covenant_min_debt_yield",
})
_OVERRIDE_DEBT_KEYS: frozenset[str] = frozenset(
    {
        f"debt_stack.tranches.{idx}.{field}"
        for idx in _DEBT_STACK_TRANCHE_INDEXES
        for field in _DEBT_STACK_TRANCHE_FIELDS
    }
    | _DEBT_STACK_COVENANT_KEYS
    | {
        "debt_stack.refi_test_year",
        "debt_stack.refi_market_debt_yield_pct",
        "debt_stack.refi_market_dscr_min",
        "debt_stack.refi_market_cap_rate",
        "debt_stack.refi_market_rate_pct",
        # FON-67 — LTV-based refi sizing + timing + fee.
        "debt_stack.refi_market_ltv_pct",
        "debt_stack.refi_stabilized_value",
        "debt_stack.refi_stabilized_noi",
        "debt_stack.refi_exit_cap_rate",
        "debt_stack.refi_fee_pct",
        "debt_stack.refi_month",
        # FON-63 — refi margin over SOFR, used when a monthly SOFR curve is set.
        "debt_stack.refi_spread_pct",
    }
)


def _parse_debt_stack_override_path(path: str) -> tuple[str, int | None, str] | None:
    """Split a ``debt_stack.*`` override path into (kind, index, field).

    Returns ``("tranche", idx, field)`` for tranche scalar paths and
    ``("stack", None, field)`` for stack-level scalars; ``None`` for
    paths that don't fit either pattern.
    """
    if not path.startswith("debt_stack."):
        return None
    parts = path.split(".")
    if len(parts) == 4 and parts[1] == "tranches":
        try:
            idx = int(parts[2])
        except ValueError:
            return None
        field = parts[3]
        if field not in _DEBT_STACK_TRANCHE_FIELDS:
            return None
        return ("tranche", idx, field)
    if len(parts) == 2:
        return ("stack", None, parts[1])
    return None


# ── Partnership waterfall terms (FON-66, B5) ──────────────────────────
# The promote waterfall is built ONLY from terms the deal carries: an
# extracted partnership document or the analyst's per-tier entries from the
# Partnership tab. Each editable field is an indexed scalar path —
# ``partnership.waterfall.<idx>.<field>`` — so the values clear the scalar
# override guard the same way the debt-stack tranche overrides do. Splits
# always sum to 1.0; entering one side derives the other in the builder, so a
# single-field entry never trips the ``WaterfallTier`` validator. Until
# 2026-10-30 every deal's stack was seeded from the Kimpton Angler benchmark
# (unbadged); that seed is gone, and no platform stack replaces it.
_PARTNERSHIP_WATERFALL_FIELDS: tuple[str, ...] = (
    "hurdle_rate",
    "gp_split",
    "lp_split",
)
# FON-66 Part A — the analyst controls the promote-tier COUNT via a single
# ``partnership.waterfall.tier_count`` integer override. Bounded so a
# malformed / abusive value can't build an unbounded tier list; 1 is the
# floor (the waterfall must have at least one promote tier).
_PARTNERSHIP_TIER_COUNT_KEY = "partnership.waterfall.tier_count"
_MAX_PARTNERSHIP_TIERS = 12
# FON-66 follow-up — an analyst can remove ANY promote tier (mid-stack, not
# just the top one) via a per-index TOMBSTONE override
# ``partnership.waterfall.<idx>.removed = true``. The builder skips a
# tombstoned index and packs the survivors contiguously, so the emitted
# list has no gaps and the engine's ``sorted(..., key=hurdle_rate)`` walk is
# unaffected. ``tier_count`` stays the upper bound of the index space.
# Tombstones only ever come from analyst overrides — the field is
# deliberately NOT in ``_PARTNERSHIP_WATERFALL_FIELDS``, so the numeric
# per-tier parser (and the partnership-document loader built on it) can
# never mistake it for a hurdle/split value, and a document can never
# remove a tier. No tombstones → the builder is byte-identical to before.
_PARTNERSHIP_TIER_REMOVED_FIELD = "removed"


def _parse_partnership_override_path(path: str) -> tuple[int, str] | None:
    """Split ``partnership.waterfall.<idx>.<field>`` → ``(index, field)``.

    Returns ``None`` for paths that don't fit the pattern or name a field
    outside ``_PARTNERSHIP_WATERFALL_FIELDS`` (so the tombstone path
    ``partnership.waterfall.<idx>.removed`` is never parsed as a numeric
    tier field — see ``_parse_partnership_tombstone_path``).
    """
    if not path.startswith("partnership.waterfall."):
        return None
    parts = path.split(".")
    if len(parts) != 4:
        return None
    try:
        idx = int(parts[2])
    except ValueError:
        return None
    field = parts[3]
    if field not in _PARTNERSHIP_WATERFALL_FIELDS:
        return None
    return (idx, field)


def _parse_partnership_tombstone_path(path: str) -> int | None:
    """``partnership.waterfall.<idx>.removed`` → ``idx``; anything else → None.

    The tombstone is the ONLY non-numeric per-tier override path. It is
    parsed separately from ``_parse_partnership_override_path`` so the two
    families can never collide.
    """
    if not path.startswith("partnership.waterfall."):
        return None
    parts = path.split(".")
    if len(parts) != 4 or parts[3] != _PARTNERSHIP_TIER_REMOVED_FIELD:
        return None
    try:
        return int(parts[2])
    except ValueError:
        return None


def _coerce_override_flag(value: Any) -> bool | None:
    """Read a boolean override value leniently; ``None`` when unreadable.

    The Partnership tab writes a JSON ``true``; the override panel may wrap
    it as ``{value: true}`` (unwrapped upstream), a scenario may carry a
    string. ``False``/``"false"``/``0`` explicitly clear a tombstone.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("true", "1", "yes", "y", "t"):
            return True
        if v in ("false", "0", "no", "n", "f", ""):
            return False
    return None


def _tier_is_tombstoned(tier_overrides: Mapping[str, Any]) -> bool:
    """True when the analyst has removed this tier index."""
    return _coerce_override_flag(tier_overrides.get(_PARTNERSHIP_TIER_REMOVED_FIELD)) is True


def _resolve_partnership_tier_count(
    tier_count: int | None, overrides: Mapping[int, Any] | None = None
) -> int:
    """How many promote-tier indices the builder walks.

    ``None`` (no tier-count entry) → one past the highest index the deal's
    terms carry (0 when it carries none — no tiers, no waterfall). An
    explicit value is bounded to ``[1, _MAX_PARTNERSHIP_TIERS]``.
    """
    carried = (max(int(i) for i in overrides) + 1) if overrides else 0
    if tier_count is None:
        return min(carried, _MAX_PARTNERSHIP_TIERS)
    try:
        count = int(tier_count)
    except (TypeError, ValueError):
        return min(carried, _MAX_PARTNERSHIP_TIERS)
    return max(1, min(count, _MAX_PARTNERSHIP_TIERS))


def _build_partnership_waterfall(
    overrides: dict[int, dict[str, Any]] | None,
    tier_count: int | None = None,
) -> list[WaterfallTier]:
    """Build the promote stack from the deal's own tier terms.

    B5 (go-live audit) — there is no seed stack: each tier index in
    ``[0, count)`` is built from the terms carried at that index (a
    partnership document's extracted tier, or the analyst's entries). A tier
    needs its ``hurdle_rate`` and at least one split — the other split
    derives (``gp + lp == 1``); a tier missing either is OMITTED, never
    backfilled with a fabricated split. Labels come from
    :func:`~app.engines.partnership.promote_tier_label`.

    ``tier_count`` (FON-66 Part A) bounds the index space: ``None`` → one past
    the highest carried index; an explicit count drops higher indices.

    FON-66 follow-up — per-index TOMBSTONES remove ANY tier, mid-stack
    included: ``overrides[idx]["removed"] is True`` (the
    ``partnership.waterfall.<idx>.removed`` override) makes the builder skip
    that index; the surviving tiers are packed contiguously, each keeping its
    OWN terms. Floor of one: if honoring every tombstone would leave NO tier
    while a buildable one exists, the tombstone on the lowest index is
    ignored. An empty result means the deal carries no promote terms.
    """
    overrides = overrides or {}
    count = _resolve_partnership_tier_count(tier_count, overrides)
    tombstoned = frozenset(
        idx for idx in range(count) if _tier_is_tombstoned(overrides.get(idx, {}))
    )
    tiers = _assemble_partnership_tiers(overrides, count, skip=tombstoned)
    if not tiers and tombstoned:
        tiers = _assemble_partnership_tiers(
            overrides, count, skip=tombstoned - {min(tombstoned)}
        )
    return tiers


def _assemble_partnership_tiers(
    overrides: dict[int, dict[str, Any]],
    count: int,
    *,
    skip: frozenset[int],
) -> list[WaterfallTier]:
    """Walk indices ``[0, count)``, skipping ``skip``, building each tier from
    its carried terms. Survivors are appended in index order — contiguous, no
    gaps — and labelled by their position in the built stack."""
    return [t for _idx, t in _assemble_indexed_tiers(overrides, count, skip=skip)]


def _assemble_indexed_tiers(
    overrides: Mapping[int, Mapping[str, Any]],
    count: int,
    *,
    skip: frozenset[int],
) -> list[tuple[int, WaterfallTier]]:
    """:func:`_assemble_partnership_tiers` keeping each tier's override index
    (the Partnership tab edits tiers by index)."""
    terms: list[tuple[int, float, float, float]] = []
    for idx in range(count):
        if idx in skip:
            continue
        ov = overrides.get(idx, {})
        if "hurdle_rate" not in ov:
            continue
        gp_ov = "gp_split" in ov
        lp_ov = "lp_split" in ov
        if not gp_ov and not lp_ov:
            continue
        try:
            hurdle = float(ov["hurdle_rate"])
            if gp_ov and lp_ov:
                gp_split = float(ov["gp_split"])
                lp_split = float(ov["lp_split"])
            elif gp_ov:
                gp_split = float(ov["gp_split"])
                lp_split = round(1.0 - gp_split, 6)
            else:
                lp_split = float(ov["lp_split"])
                gp_split = round(1.0 - lp_split, 6)
            # Validate the tier on its own before it joins the stack.
            WaterfallTier(label="_", hurdle_rate=hurdle, gp_split=gp_split, lp_split=lp_split)
        except (ValueError, TypeError):
            # Invalid values (e.g. splits that don't sum to 1.0, or a
            # hurdle outside 0..1) — omit rather than crash the run.
            continue
        terms.append((idx, hurdle, gp_split, lp_split))
    tiers: list[tuple[int, WaterfallTier]] = []
    for pos, (idx, hurdle, gp_split, lp_split) in enumerate(terms):
        tiers.append(
            (
                idx,
                WaterfallTier(
                    label=promote_tier_label(
                        pos,
                        hurdle=hurdle,
                        gp_split=gp_split,
                        prev_hurdle=terms[pos - 1][1] if pos > 0 else None,
                        is_top=pos == len(terms) - 1 and len(terms) > 1,
                    ),
                    hurdle_rate=hurdle,
                    gp_split=gp_split,
                    lp_split=lp_split,
                ),
            )
        )
    return tiers


# ── B5 / C3 — does the deal carry partnership terms? ──────────────────────

#: Human names of the term groups the waterfall needs.
_PARTNERSHIP_TERM_NAMES: dict[str, str] = {
    "split": "GP / LP equity split",
    "pref_rate": "preferred return",
    "tiers": "promote tiers",
}


@dataclass(frozen=True)
class PartnershipTerms:
    """The partnership terms a deal carries, as the engine would run them.

    ``missing`` lists the term groups (``split`` / ``pref_rate`` / ``tiers``)
    the deal does not carry (``tiers`` = no COMPLETE promote tier).
    ``incomplete`` names each half-entered tier ("Tier 3 has a GP promote but no
    hurdle"). The engine runs only when both are empty: a half-entered tier
    is never silently dropped from the stack.
    """

    gp_equity_pct: float | None
    lp_equity_pct: float | None
    pref_rate: float | None
    tiers: tuple[WaterfallTier, ...]
    missing: tuple[str, ...]
    incomplete: tuple[str, ...] = ()
    # Set when the deal stores BOTH ownership shares and they do not add up to
    # 100%: the engine is refused with this sentence rather than rescaling.
    ownership_error: str | None = None
    # The (GP, LP) shares exactly as stored, set only with ``ownership_error``.
    stored_ownership: tuple[float | None, float | None] | None = None

    @property
    def applicable(self) -> bool:
        return not self.missing and not self.incomplete and self.ownership_error is None

    @property
    def carries_any(self) -> bool:
        return bool(self.incomplete) or len(self.missing) < len(_PARTNERSHIP_TERM_NAMES)

    def refusal_message(self) -> str:
        if not self.carries_any:
            return NO_PARTNERSHIP_TERMS_REASON
        if self.ownership_error is not None and not self.missing and not self.incomplete:
            return self.ownership_error
        parts: list[str] = []
        for m in self.missing:
            if m == "tiers" and self.incomplete:
                parts.append("no complete promote tier")
            else:
                parts.append(f"no {_PARTNERSHIP_TERM_NAMES[m]}")
        parts.extend(self.incomplete)
        rest = "partnership terms incomplete on this deal: " + "; ".join(parts)
        if self.ownership_error is not None:
            return f"{self.ownership_error} Also, {rest}"
        return rest


def _num_or_none(value: Any) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def partnership_terms(base: Mapping[str, Any]) -> PartnershipTerms:
    """B5 — the partnership terms ``base`` carries (an analyst override or an
    extracted partnership document put them there; the loader seeds none).

    The GP / LP split is one term: when only one side is carried the other is
    its complement (a two-party split, not a default). The promote tiers are
    :func:`_build_partnership_waterfall` over the carried per-tier terms.
    """
    gp = _num_or_none(base.get("gp_equity_pct"))
    lp = _num_or_none(base.get("lp_equity_pct"))
    # The values as the deal stores them, before a complement is derived: a
    # refusal reports these so the tab can show what fails to add up.
    stored = (gp, lp)
    # A share outside 0..1 (10 typed for 10%) is refused in words. No
    # complement is derived from it: 1 - 10 would be a negative share.
    ownership_error = ownership_range_error(gp, lp)
    if ownership_error is None:
        if gp is not None and lp is None:
            lp = round(1.0 - gp, 6)
        elif lp is not None and gp is None:
            gp = round(1.0 - lp, 6)
    pref = _num_or_none(base.get("pref_rate"))
    overrides = base.get("partnership_waterfall_overrides") or {}
    tier_count = base.get("partnership_waterfall_tier_count")
    tiers = tuple(_build_partnership_waterfall(overrides, tier_count))
    missing: list[str] = []
    # A stored share that is out of range is a split the deal carries (and
    # must fix), not a missing one.
    if gp is None and ownership_error is None:
        missing.append("split")
    if pref is None:
        missing.append("pref_rate")
    if not tiers:
        missing.append("tiers")
    # Both sides stored: they are one split and must add up to 100%. The check
    # lives here, where the terms are resolved, so every caller refuses the
    # same way. One side stored is its complement above and always adds up.
    if ownership_error is None and gp is not None and lp is not None:
        ownership_error = ownership_sum_error(gp, lp)
    return PartnershipTerms(
        gp, lp, pref, tiers, tuple(missing),
        incomplete=tuple(_incomplete_tiers(overrides, tier_count)),
        ownership_error=ownership_error,
        stored_ownership=stored if ownership_error is not None else None,
    )


def _incomplete_tiers(
    overrides: Mapping[int, Mapping[str, Any]], tier_count: Any
) -> list[str]:
    """Review fix (B5) — every tier index in the walked range (not removed)
    whose terms are half-entered or invalid, in words. "Tier N" is the tier's
    index + 1 (the Partnership tab edits tiers by index)."""
    out: list[str] = []
    if not overrides:
        return out
    count = _resolve_partnership_tier_count(tier_count, overrides)
    for idx in range(count):
        ov = overrides.get(idx) or {}
        if _tier_is_tombstoned(ov):
            continue
        has_h = "hurdle_rate" in ov
        has_gp = "gp_split" in ov
        has_lp = "lp_split" in ov
        if not (has_h or has_gp or has_lp):
            continue
        name = f"Tier {idx + 1}"
        if has_h and not (has_gp or has_lp):
            out.append(f"{name} has a hurdle but no GP promote")
            continue
        if not has_h:
            split = (
                # FON-146 — a tier's two figures are the GP promote and the
                # share that goes to all capital pro rata.
                "a GP promote and a pro rata share" if has_gp and has_lp
                else "a GP promote" if has_gp else "a pro rata share"
            )
            out.append(f"{name} has {split} but no hurdle")
            continue
        try:
            gp = float(ov["gp_split"]) if has_gp else round(1.0 - float(ov["lp_split"]), 6)
            lp = float(ov["lp_split"]) if has_lp else round(1.0 - gp, 6)
            WaterfallTier(label="_", hurdle_rate=float(ov["hurdle_rate"]), gp_split=gp, lp_split=lp)
        except (ValueError, TypeError):
            out.append(
                f"{name}'s terms are not valid (the hurdle must be 0–100% and "
                "the GP promote and the pro rata share must sum to 100%)"
            )
    return out


#: Loader metadata key: the partnership terms VIEW served on
#: ``GET /deals/{id}/assumption_sources`` (C3).
PARTNERSHIP_TERMS_VIEW_KEY = "__partnership_terms__"


def _partnership_terms_view(
    base: Mapping[str, Any], sources: Mapping[str, str]
) -> dict[str, dict[str, Any]]:
    """C3 — ``{"values", "sources", "reasons"}`` keyed ``partnership.*``: the
    partnership terms the deal CARRIES, each with its own label
    (``partnership_doc`` / ``analyst_override``).

    A term the deal does not carry is OMITTED — there is no platform
    suggestion (review fix 3: the old suggested split, pref and promote stack
    were one deal's terms under a new name). The GP / LP split is one term:
    when only one side is carried the other is published as its complement,
    labelled with the carried side's source.
    """
    values: dict[str, Any] = {}
    srcs: dict[str, str] = {}
    reasons: dict[str, str] = {}

    gp = _num_or_none(base.get("gp_equity_pct"))
    lp = _num_or_none(base.get("lp_equity_pct"))
    pref = _num_or_none(base.get("pref_rate"))
    if gp is not None:
        values["partnership.gp_equity_pct"] = gp
        srcs["partnership.gp_equity_pct"] = sources.get("gp_equity_pct", SOURCE_SEED)
    if lp is not None:
        values["partnership.lp_equity_pct"] = lp
        srcs["partnership.lp_equity_pct"] = sources.get("lp_equity_pct", SOURCE_SEED)
    if gp is not None and lp is None:
        values["partnership.lp_equity_pct"] = round(1.0 - gp, 6)
        srcs["partnership.lp_equity_pct"] = srcs["partnership.gp_equity_pct"]
    if lp is not None and gp is None:
        values["partnership.gp_equity_pct"] = round(1.0 - lp, 6)
        srcs["partnership.gp_equity_pct"] = srcs["partnership.lp_equity_pct"]
    if pref is not None:
        values["partnership.pref_rate"] = pref
        srcs["partnership.pref_rate"] = sources.get("pref_rate", SOURCE_SEED)

    overrides = base.get("partnership_waterfall_overrides") or {}
    tier_count = base.get("partnership_waterfall_tier_count")
    if overrides:
        count = _resolve_partnership_tier_count(tier_count, overrides)
        values["partnership.waterfall.tier_count"] = count
        # An explicit count carries its own label; a count derived from the
        # carried tiers carries theirs.
        carried_labels = [
            sources[k]
            for k in sorted(sources)
            if k.startswith("partnership.waterfall.") and k != _PARTNERSHIP_TIER_COUNT_KEY
        ]
        srcs["partnership.waterfall.tier_count"] = sources.get(
            _PARTNERSHIP_TIER_COUNT_KEY,
            carried_labels[0] if carried_labels else SOURCE_SEED,
        )
        labels = {
            idx: tier.label
            for idx, tier in _assemble_indexed_tiers(
                overrides,
                count,
                skip=frozenset(
                    i for i in range(count) if _tier_is_tombstoned(overrides.get(i, {}))
                ),
            )
        }
        for idx in range(count):
            tier_ov = overrides.get(idx, {})
            for field in _PARTNERSHIP_WATERFALL_FIELDS:
                if field in tier_ov:
                    key = f"partnership.waterfall.{idx}.{field}"
                    values[key] = float(tier_ov[field])
                    srcs[key] = sources.get(key, SOURCE_SEED)
            if _tier_is_tombstoned(tier_ov):
                key = f"partnership.waterfall.{idx}.{_PARTNERSHIP_TIER_REMOVED_FIELD}"
                values[key] = True
                srcs[key] = sources.get(key, SOURCE_ANALYST_OVERRIDE)
            if idx in labels:
                key = f"partnership.waterfall.{idx}.label"
                values[key] = labels[idx]
                srcs[key] = sources.get(
                    f"partnership.waterfall.{idx}.hurdle_rate", SOURCE_SEED
                )
    return {"values": values, "sources": srcs, "reasons": reasons}


def _coerce_comp_sales_override_value(field: str, value: Any) -> Any:
    """Best-effort coercion of a comp_sales override value to its native type.

    ``derived_cap_rate_override`` is a scalar percent (0..100 — Sam's
    pilots write the value the same way the OM publishes it). The
    exclude list comes in either as a real Python list (PATCH from a
    typed client) or a JSON-array string (the OverridePanel writes the
    JSONB value as a string). Returns ``None`` to skip a malformed
    override rather than crash the run.
    """
    if field == "exclude_transaction_ids":
        if isinstance(value, list):
            return [str(x) for x in value if x is not None]
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except (json.JSONDecodeError, TypeError):
                return None
            if isinstance(parsed, list):
                return [str(x) for x in parsed if x is not None]
            return None
        return None
    if field == "derived_cap_rate_override":
        try:
            v = float(value)
        except (TypeError, ValueError):
            return None
        # Tolerate 0..1 fractions (analyst typed "0.0725") or 0..100
        # percents (analyst typed "7.25"). Treat anything ≤ 0.30 as a
        # fraction and rescale to percent — keeps the engine math
        # uniformly in percent space.
        if 0 < v <= 0.30:
            v = v * 100.0
        if 0 < v <= 30.0:
            return v
        return None
    return None


def _coerce_pip_override_value(field: str, value: Any) -> Any:
    """Best-effort coercion of a PIP override value to its native type.

    The ``pct_rooms_offline_by_month`` field comes in as a JSON-array
    string from the OverridePanel (the underlying ``field_overrides``
    JSONB column carries scalars in the Roadmap-#6 design). Other PIP
    fields are scalars. Returns ``None`` to skip the override on a
    malformed value rather than crash the run.
    """
    if field == "pct_rooms_offline_by_month":
        if isinstance(value, list):
            try:
                return [float(x) for x in value]
            except (TypeError, ValueError):
                return None
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except (json.JSONDecodeError, TypeError):
                return None
            if isinstance(parsed, list):
                try:
                    return [float(x) for x in parsed]
                except (TypeError, ValueError):
                    return None
            return None
        return None
    if field == "occupancy_recovery_months":
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
    if field == "revpar_index_post_reno":
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
    if field == "closure_strategy":
        if isinstance(value, str) and value in (
            "rolling",
            "full_closure",
            "wing_by_wing",
            "none",
        ):
            return value
        return None
    if field == "brand":
        return str(value) if value is not None else None
    return None


def _build_pip_displacement(
    base: dict[str, Any],
) -> "PIPDisplacement | None":
    """Materialize a ``PIPDisplacement`` from the override map.

    Returns ``None`` unless the analyst has supplied at least
    ``closure_strategy`` (the gating field — without a strategy the
    engine has no way to interpret the rest). All other fields fall
    back to the schema defaults. Validation errors (e.g. inconsistent
    strategy/schedule) are swallowed at this layer so a malformed
    override doesn't crash the whole run; the caller sees ``None`` and
    we fall back to the legacy flat-pct path.
    """
    overrides = base.get("pip_displacement_overrides") or {}
    if not overrides or not overrides.get("closure_strategy"):
        return None
    kwargs: dict[str, Any] = {
        "closure_strategy": overrides["closure_strategy"],
    }
    if "brand" in overrides:
        kwargs["brand"] = overrides["brand"]
    if "revpar_index_post_reno" in overrides:
        kwargs["revpar_index_post_reno"] = overrides["revpar_index_post_reno"]
    if "occupancy_recovery_months" in overrides:
        kwargs["occupancy_recovery_months"] = overrides["occupancy_recovery_months"]
    if "pct_rooms_offline_by_month" in overrides:
        kwargs["pct_rooms_offline_by_month"] = overrides[
            "pct_rooms_offline_by_month"
        ]
    try:
        return PIPDisplacement(**kwargs)
    except Exception:  # noqa: BLE001 - intentional swallow
        logger.warning(
            "failed to materialize PIPDisplacement from overrides: %r",
            overrides,
        )
        return None


def _coerce_renovation_schedule(
    base: dict[str, Any],
) -> "list[RenovationDisplacementPeriod]":
    """Materialize the analyst's explicit renovation displacement schedule
    (``base['renovation_displacement_schedule']``, a JSON list) as typed
    periods. ``[]`` when absent, not a list, or empty.

    An entry that fails validation (months out of order, a percentage
    outside 0–1, an unknown field) is DROPPED with a warning rather than
    crashing the run — the API gate (``deals.py``) refuses such an entry
    at save time, so this only guards a hand-edited row. The status and
    the engine both read the result of this function, so they can never
    disagree about which periods are live.
    """
    raw = base.get(KEY_RENOVATION_SCHEDULE)
    if not isinstance(raw, list) or not raw:
        return []
    out: list[RenovationDisplacementPeriod] = []
    for i, entry in enumerate(raw):
        if not isinstance(entry, dict):
            logger.warning("renovation_displacement_schedule[%d] is not an object: %r", i, entry)
            continue
        try:
            out.append(RenovationDisplacementPeriod(**entry))
        except Exception:  # noqa: BLE001 - intentional swallow, see docstring
            logger.warning(
                "renovation_displacement_schedule[%d] failed validation: %r", i, entry
            )
    return out


def renovation_schedule_problems(value: Any) -> list[str]:
    """Validation messages for a ``renovation_displacement_schedule`` override
    value; ``[]`` when every entry is a well-formed period. Shared by the API
    gate and the Excel apply so a bad row is refused with the same words."""
    if not isinstance(value, list):
        return ["must be a list of periods"]
    problems: list[str] = []
    for i, entry in enumerate(value):
        if not isinstance(entry, dict):
            problems.append(f"period {i + 1}: not an object")
            continue
        try:
            RenovationDisplacementPeriod(**entry)
        except Exception as exc:  # noqa: BLE001 - message only
            errors = getattr(exc, "errors", None)
            msgs: list[str] = []
            if callable(errors):
                for e in errors():
                    loc = ".".join(str(x) for x in e.get("loc", ()))
                    msg = str(e.get("msg", "invalid")).removeprefix("Value error, ")
                    msgs.append(f"{loc}: {msg}" if loc else msg)
            problems.append(f"period {i + 1}: " + ("; ".join(msgs) if msgs else "invalid"))
    return problems


# Map extracted T-12 field paths onto the canonical expense-line keys
# the expense engine recognizes. Both the dotted ``p_and_l_usali.*``
# paths the Extractor agent emits and the bare lowercase aliases the
# legacy normalizer uses are accepted.
# Alias map externalized to extraction/field_catalog.yaml.
_T12_EXPENSE_FIELD_ALIASES: dict[str, str] = _CATALOG_T12_EXPENSE_FIELD_ALIASES


# Map extracted T-12 field paths onto the canonical revenue-side keys
# the revenue engine recognizes. As with the expense aliases, we accept
# both the dotted ``p_and_l_usali.operational_kpis.*`` paths the
# Extractor agent emits and the bare aliases the legacy normalizer uses.
# Alias map externalized to extraction/field_catalog.yaml.
_T12_REVENUE_FIELD_ALIASES: dict[str, str] = _CATALOG_T12_REVENUE_FIELD_ALIASES


# Rank P&L extraction rows by period_type so an annual T-12 always
# wins over a YTD-through-May or single-month upload — even when the
# monthly was extracted later. Eshan's QA found that a 5/2024 monthly
# upload was clobbering the annual T-12 baseline (~89% YTD occupancy
# vs ~81% true annual). Lower rank = preferred.
# Externalized to extraction/field_catalog.yaml.
_PERIOD_TYPE_RANK: dict[str, int] = _CATALOG_PERIOD_TYPE_RANK


def _extract_period_type(raw_fields: list[Any]) -> str:
    """Pull `p_and_l_usali.period_type` (or any `*.period_type`) off a
    flat extraction-fields list. Lower-cases the value so the rank
    map matches.
    """
    for f in raw_fields:
        if not isinstance(f, dict):
            continue
        name = (f.get("field_name") or "").strip().lower()
        if not name.endswith("period_type"):
            continue
        v = f.get("value")
        if isinstance(v, str) and v.strip():
            return v.strip().lower()
    return ""


# Full-year P&L period types. A trailing-twelve (TTM) and a calendar annual
# are BOTH complete operating years — neither is a partial period — so they
# share the top ranking tier and are separated by RECENCY of period, not by
# type. Partial periods (YTD / quarterly / monthly) always rank below.
# Defined once in ``services.financial_source_rank`` (the shared ranking
# key); re-exported here for the corroboration gate below and the tests.
_FULL_YEAR_PERIOD_TYPES = _SHARED_FULL_YEAR_PERIOD_TYPES


def _extract_period_ending(raw_fields: list[Any]) -> str:
    """Pull ``*.period_ending`` (an ISO-ish date) off a flat field list."""
    for f in raw_fields:
        if not isinstance(f, dict):
            continue
        name = (f.get("field_name") or "").strip().lower()
        if not name.endswith("period_ending"):
            continue
        v = f.get("value")
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _pnl_completeness_score(raw_fields: list[Any]) -> int:
    """Count of distinct populated *numeric* line items in a P&L extraction.

    A proxy for financial detail (FON-22): a Detailed P&L breaks out many
    USALI line items (departmental expenses, undistributed by category —
    A&G / S&M / utilities / R&M / IT — fixed charges by type) while a
    Summary P&L of the same period aggregates them into a handful of
    totals, so the Detailed doc scores higher. ``coerce_cell_number``
    is the canonical numeric parser, so text metadata (property name,
    period label, dates) is naturally excluded — only real financial
    line items count.
    """
    from ..extraction.numeric import coerce_cell_number

    seen: set[str] = set()
    for f in raw_fields:
        if not isinstance(f, dict):
            continue
        name = (f.get("field_name") or "").strip().lower()
        if not name or name.endswith("period_type"):
            continue
        if coerce_cell_number(f.get("value")) is not None:
            seen.add(name)
    return len(seen)


def _rank_pnl_rows(rows: list[Any]) -> list[tuple[list[Any], str]]:
    """Pre-parse + rank P&L extraction rows, best first.

    Thin wrapper over :func:`_rank_pnl_shims` that drops the third member
    (the originating row). The two-tuple shape is the long-standing
    contract ``tests/test_pnl_ranking_completeness.py`` pins.
    """
    return [(fields, doc_type) for fields, doc_type, _ in _rank_pnl_shims(rows)]


def _rank_pnl_shims(rows: list[Any]) -> list[tuple[list[Any], str, Any]]:
    """:func:`_rank_pnl_rows` plus the ROW each ranked field-list came from.

    Phase 2.1 needs the winning row's ``document_id`` / ``extraction_result_id``
    / ``report_as_of``, which the ranked ``(fields, doc_type)`` pair discards.
    Ranking is byte-identical — this is the same function body; the caller
    just gets a handle on the source row as well.

    Preference order — ONE key, ``financial_source_rank.financial_source_sort_key``.
    :func:`choose_statements_by_period` then picks each period's statement;
    the Data Room's "Primary source" badge reads that choice
    (:func:`statement_roles`), so the document the UI calls primary is the
    one that drives Year-1 actuals:
      1. **Period tier** — full-year sources (annual + trailing-twelve) rank
         above partial periods (YTD / quarterly / monthly). From the extracted
         ``period_type`` when labelled; otherwise from ``doc_type`` (``T12``
         and ``PNL`` are full-year by definition — 2026-10: an unlabelled
         T-12 fell to the unknown tier, BELOW a monthly, and a 2024 P&L with a
         mis-mapped $96K F&B line drove a $13.8M deal to $9.6M / IRR -100%).
      2. **Period recency** — within full-year, the most recent period wins,
         so a current TTM (period_ending 2025-06-30) beats a stale calendar
         annual (2023-12-31) as the underwriting base. This fixes a real
         mis-grounding: uploading last year's annual alongside a current
         T-12 had the older annual drive Year-1 occupancy/ADR/expenses.
         Falls through ``period_ending`` → ``report_as_of`` →
         ``extracted_period_year`` → ``fiscal_year``; an undated T-12 is the
         current period.
      3. **T12 before PNL** on an equal period.
      4. **Completeness** (FON-22) — a Detailed P&L beats a Summary of the
         same period.
      5. **Upload recency** — final tiebreaker (idx; SQL sorted newest-first).

    Rows are dict shims or SQLAlchemy rows; the ``documents`` columns
    (``report_as_of`` / ``fiscal_year`` / ``extracted_period_year``) are read
    with ``.get`` so a caller that only carries ``fields`` + ``doc_type``
    (``tests/test_pnl_ranking_completeness.py``) ranks exactly as before.
    """
    parsed: list[tuple[tuple[int, int, int, float, int], list[Any], str, Any]] = []
    for idx, r in enumerate(rows):
        # Accept both SQLAlchemy Row objects and plain dict shims —
        # the terse-expansion call sites pre-process rows (await the
        # async expander) and hand us {"fields", "doc_type"} dicts
        # (hotfix 2026-07-05; 4fa867b passed bare tuples here which
        # crashed on ._mapping for every P&L deal).
        m = r._mapping if hasattr(r, "_mapping") else r
        raw_fields = m["fields"]
        if isinstance(raw_fields, str):
            try:
                raw_fields = json.loads(raw_fields)
            except (json.JSONDecodeError, TypeError):
                continue
        if not isinstance(raw_fields, list):
            continue
        # W5 review I2: an extraction that is only debt terms (a loan template
        # typed — or analyst-tagged — T-12) is not a statement and never ranks.
        if is_debt_terms_extraction(raw_fields):
            continue
        key = financial_source_sort_key(
            doc_type=m.get("doc_type"),
            period_type=_extract_period_type(raw_fields),
            period_ending=_extract_period_ending(raw_fields),
            report_as_of=m.get("report_as_of"),
            extracted_period_year=m.get("extracted_period_year"),
            fiscal_year=m.get("fiscal_year"),
            completeness=_pnl_completeness_score(raw_fields),
            upload_order=idx,
        )
        parsed.append((key, raw_fields, m.get("doc_type") or "", m))
    parsed.sort(key=lambda t: t[0])
    return [(p[1], p[2], p[3]) for p in parsed]


# Source-label → list of doc_types that produce that label. Used by
# _load_source_documents to map each provenance-tagged assumption back
# to the specific document_id that fed it.
_SOURCE_TO_DOC_TYPES: dict[str, tuple[str, ...]] = {
    SOURCE_T12_ACTUAL: ("T12", "PNL", "PNL_MONTHLY", "PNL_YTD"),
    SOURCE_CBRE_HORIZONS: ("CBRE_HORIZONS",),
    SOURCE_PNL_BENCHMARK: ("PNL_BENCHMARK",),
    SOURCE_OM_COMPS: ("OM",),
    SOURCE_OM_BROKER: ("OM",),
    SOURCE_PARTNERSHIP_DOC: ("PARTNERSHIP",),
    SOURCE_MANAGEMENT_AGREEMENT: ("LEASES", "CONTRACT"),
    # A9 — a segment field the STR Segmentation report states.
    SOURCE_STR_SEGMENTATION: ("STR_SEGMENTATION",),
    # FON-101 — coarse fallback only; ``source_fields.renovation_budget``
    # names the exact PIP / CapEx document the loader selected.
    SOURCE_PIP_DOCUMENT: ("CAPEX",),
}


async def _load_source_documents(
    session: AsyncSession,
    *,
    deal_id: str,
    sources: Mapping[str, str],
    tenant_id: str,
) -> dict[str, str]:
    """For each provenance-tagged assumption key, return the
    ``document_id`` that most likely contributed the value.

    Approximate but useful: we don't track at value-write time which
    individual extraction row supplied each canonical key, so this
    function maps source labels back to doc_types and picks the
    highest-ranked document of that type for the deal:

      - P&L family (t12_actual) → the statement the model grounds Year-1
        on (the Year-1 basis period's chosen statement,
        :func:`choose_statements_by_period`).
      - OM / CBRE / PNL_BENCHMARK → newest extracted doc of that type.

    Source labels with no document provenance (seed / deal_row /
    analyst_override) are omitted from the returned dict.

    The web UI uses this for "click NOI → jump to the T-12 that
    fed it" deep links.
    """
    out: dict[str, str] = {}

    # Build the by-doc-type pick once, then map source-tagged keys
    # onto it. Keeps the SQL count to one round-trip regardless of how
    # many assumption keys carry a source.
    needed_doc_types: set[str] = set()
    for src in sources.values():
        for dt in _SOURCE_TO_DOC_TYPES.get(src, ()):
            needed_doc_types.add(dt)
    if not needed_doc_types:
        return out

    try:
        rows = await session.execute(
            text(
                # tenant-scope predicate required by tenant_middleware
                """
                SELECT er.document_id, d.doc_type, er.created_at
                  FROM extraction_results er
                  JOIN documents d ON d.id = er.document_id
                 WHERE er.deal_id = :deal
                   AND er.tenant_id = :tenant
                   AND d.tenant_id = :tenant
                   AND d.doc_type = ANY(:types)
                 ORDER BY er.created_at DESC
                """
            ),
            {"deal": deal_id, "tenant": tenant_id, "types": list(needed_doc_types)},
        )
        all_rows = rows.fetchall()
    except Exception:
        # SQLite doesn't support ARRAY parameters — fall back to a
        # plain IN-list. Best-effort; the API caller treats a missing
        # map as a degraded UI signal, not a failure.
        try:
            placeholders = ",".join(f":t{i}" for i, _ in enumerate(needed_doc_types))
            params: dict[str, Any] = {"deal": deal_id, "tenant": tenant_id}
            for i, t in enumerate(needed_doc_types):
                params[f"t{i}"] = t
            rows = await session.execute(
                text(
                    # tenant-scope predicate required by tenant_middleware
                    f"""
                    SELECT er.document_id, d.doc_type, er.created_at
                      FROM extraction_results er
                      JOIN documents d ON d.id = er.document_id
                     WHERE er.deal_id = :deal
                       AND er.tenant_id = :tenant
                       AND d.tenant_id = :tenant
                       AND d.doc_type IN ({placeholders})
                     ORDER BY er.created_at DESC
                    """
                ),
                params,
            )
            all_rows = rows.fetchall()
        except Exception:
            return out

    # Group rows by doc_type, ranking the P&L family by period_type.
    by_doc_type: dict[str, list[Any]] = {}
    for r in all_rows:
        dt = (r._mapping.get("doc_type") or "").upper()
        by_doc_type.setdefault(dt, []).append(r)

    # Pick the winner per doc_type. The P&L family links to the statement the
    # model grounds Year-1 on — the Year-1 basis period's chosen statement
    # (FON-22: :func:`choose_statements_by_period`, the one choice every
    # surface reads), never a separate period-type ranking.
    winners: dict[str, str] = {}
    pnl_family = {"T12", "PNL", "PNL_MONTHLY", "PNL_YTD"}
    pnl_types = [dt for dt in by_doc_type if dt in pnl_family]
    if pnl_types:
        primary: str | None = None
        try:
            shims = await _read_pnl_shims(session, deal_id=deal_id, tenant_id=tenant_id)
            choices = choose_statements_by_period(_rank_pnl_shims(shims))
            doc = choices[0].chosen.shim.get("document_id") if choices else None
            primary = str(doc) if doc else None
        except Exception:
            logger.warning(
                "_load_source_documents: statement choice unavailable for deal=%s",
                deal_id, exc_info=True,
            )
            primary = None
        if primary:
            for dt in pnl_types:
                winners[dt] = primary
    for dt, rs in by_doc_type.items():
        if dt not in pnl_family:
            # OM / CBRE / PNL_BENCHMARK — newest doc by created_at.
            winners[dt] = str(rs[0]._mapping["document_id"])

    # Map each source-tagged key to whichever doc_type's winner applies.
    for canonical, src in sources.items():
        candidate_types = _SOURCE_TO_DOC_TYPES.get(src, ())
        for dt in candidate_types:
            if dt in winners:
                out[canonical] = winners[dt]
                break
    return out


#: Path segments that scope a line to something other than the statement's
#: own full period. The loaders accept a field by its LAST segment when the
#: full path has no alias (partial extractions), which let
#: ``p_and_l_usali.monthly.apr_2024.rooms_revenue`` ($954K, one month) satisfy
#: the ``rooms_revenue`` canonical ahead of
#: ``p_and_l_usali.operating_revenue.rooms_revenue`` ($9.33M) simply because
#: the monthly block came first in the field list — other revenue then read
#: 135% of rooms and hit the 30% cap (2026-10, two testers' deals).
_SUB_PERIOD_PATH_SEGMENTS: frozenset[str] = frozenset(
    {
        "monthly",
        "months",
        "by_month",
        "quarterly",
        "quarters",
        "weekly",
        "prior_year",
        "prior_period",
        "budget",
        "forecast",
        "seasonality",
        "variance",
    }
)


def _is_sub_period_path(name: str) -> bool:
    """True when a dotted field path is scoped to a month / quarter / prior
    period / budget rather than the statement's own period."""
    return any(seg in _SUB_PERIOD_PATH_SEGMENTS for seg in str(name or "").lower().split("."))


#: Path segments naming ANOTHER period or basis than the statement's own
#: actuals — a prior year, a budget, a forecast, a variance column. Unlike a
#: month of the statement's own period (a slice the loader may fall back on
#: when the statement states no full-period line), such a line is never the
#: statement's value for any canonical (FON-22 round 4: on 2e1db521 /
#: 76d10a64 ``prior_year.rooms_revenue`` — FY2023's 9,807,990 — became FY2024
#: Year-1 rooms revenue through the tail match).
_OTHER_BASIS_PATH_SEGMENTS: frozenset[str] = frozenset(
    {"prior_year", "prior_period", "budget", "forecast", "variance"}
)


def _is_other_basis_path(name: str) -> bool:
    """True when a dotted field path is another period's or basis's line."""
    return any(seg in _OTHER_BASIS_PATH_SEGMENTS for seg in str(name or "").lower().split("."))


def _full_period_lines_first(fields: list[Any]) -> list[Any]:
    """The row's fields with every sub-period line moved AFTER the
    full-period ones, so a canonical resolves to the statement's own line
    whenever it has one and falls back to a monthly / prior-period slice
    only when it does not (that fallback is pinned by
    ``test_with_provenance_classifies_scope_and_basis`` and is what the
    ``resolution.scope == "monthly"`` provenance tag reports)."""
    full: list[Any] = []
    sub: list[Any] = []
    for f in fields:
        name = (f.get("field_name") or "") if isinstance(f, dict) else ""
        (sub if _is_sub_period_path(name) else full).append(f)
    return full + sub


#: Department revenue field → the T-12 departmental expense it divides.
_DEPT_EXPENSE_FOR_REVENUE: dict[str, str] = {
    "rooms_revenue": "rooms_dept_expense",
    "fb_revenue": "fb_dept_expense",
    "other_revenue": "other_dept_expense",
}
#: The revenue canonicals that make up each department's T-12 revenue (other
#: = other operated + miscellaneous; resort fees stated on their own line are
#: a separate engine input and are not in the pool).
_DEPT_REVENUE_PARTS: dict[str, tuple[str, ...]] = {
    "rooms_revenue": ("rooms_revenue",),
    "fb_revenue": ("fb_revenue",),
    "other_revenue": ("other_revenue", "misc_revenue"),
}
#: Review C-1 — a T-12 rooms revenue more than this far (relative) from the
#: T-12's own occupancy × ADR × keys × 365 is not a rooms revenue (the Angler
#: orig deal read 552.77 off a cost-of-services row against ~$9.47M implied).
T12_ROOMS_REVENUE_TOLERANCE = 0.25


def _paired_t12_dept_revenue(
    *,
    expense_actuals: Mapping[str, float],
    expense_prov: Mapping[str, Any],
    revenue_actuals: Mapping[str, float],
    revenue_prov: Mapping[str, Any],
    implied_rooms_revenue: float | None,
) -> dict[str, float]:
    """The T-12 revenue of each department whose T-12 expense it can divide.

    Review C-1 (2026-11): a cost ratio is only meaningful when its numerator
    and denominator come off the SAME statement and period. A department's
    revenue is published only when:

    * the department's expense was extracted (``expense_actuals``), and every
      revenue row in the department's pool and the expense row carry the same
      ``extraction_result_id`` (one document's one extraction) and scope — a
      corroborated median across documents has no single row and never pairs;
    * no row is a sub-period slice (a month is never an annual denominator);
    * for rooms, the figure lies within ``T12_ROOMS_REVENUE_TOLERANCE`` of the
      statement's own occupancy × ADR × keys × 365 when those are stated.

    Anything else is left out, and the expense engine prices that department's
    T-12 expense on projected, undisplaced Year-1 revenue instead.
    """
    out: dict[str, float] = {}

    def _identity(prov: Any) -> tuple[str, str | None] | None:
        er = getattr(prov, "extraction_result_id", None)
        if not er:
            return None
        return (str(er), getattr(getattr(prov, "resolution", None), "scope", None))

    for rev_field, expense_line in _DEPT_EXPENSE_FOR_REVENUE.items():
        if expense_line not in expense_actuals:
            continue
        exp_id = _identity(expense_prov.get(expense_line))
        if exp_id is None or _is_sub_period_source(expense_prov.get(expense_line)):
            continue
        parts = [k for k in _DEPT_REVENUE_PARTS[rev_field] if k in revenue_actuals]
        if not parts:
            continue
        if any(
            _identity(revenue_prov.get(k)) != exp_id
            or _is_sub_period_source(revenue_prov.get(k))
            for k in parts
        ):
            continue
        total = sum(float(revenue_actuals[k] or 0.0) for k in parts)
        if total <= 0:
            continue
        if (
            rev_field == "rooms_revenue"
            and implied_rooms_revenue is not None
            and implied_rooms_revenue > 0
            and abs(total / implied_rooms_revenue - 1.0) > T12_ROOMS_REVENUE_TOLERANCE
        ):
            continue
        out[rev_field] = total
    return out


def _is_sub_period_source(prov: Any) -> bool:
    """True when a canonical's provenance row is a sub-period slice (its
    field path carries a monthly / prior-period / budget segment). A ratio
    anchored on such a line would be a month over a year."""
    try:
        return _is_sub_period_path(prov.resolution.field_name)
    except AttributeError:
        return False


#: Path segments that place a line in a cost / expense section. The revenue
#: loader never resolves a canonical by its TAIL through such a path: the FY2024
#: Detailed P&L of deal b67bfdee lists
#: ``minor_operated_departments.cost_of_services.rooms_revenue_usd`` ($552.77,
#: a cost-of-services sub-line) before ``operating_revenue.rooms_revenue``
#: ($9.50M), and the tail alias ``rooms_revenue_usd`` let the cost line claim
#: rooms revenue (2026-11).
_COST_SECTION_SEGMENTS: frozenset[str] = frozenset(
    {
        "cost",
        "costs",
        "cost_of_services",
        "cost_of_sales",
        "cost_of_goods_sold",
        "expense",
        "expenses",
        "departmental_expenses",
        "operating_expenses",
        "undistributed",
        "undistributed_expenses",
        "undistributed_operating_expenses",
        "fixed_charges",
        "fees_and_reserves",
        "management_fees",
        "payroll",
    }
)

#: Path segments that place a line in a revenue section — the expense
#: loader's mirror of :data:`_COST_SECTION_SEGMENTS`.
_REVENUE_SECTION_SEGMENTS: frozenset[str] = frozenset(
    {
        "revenue",
        "revenues",
        "operating_revenue",
        "operating_revenues",
        "departmental_revenue",
        "departmental_revenues",
    }
)


def _is_cost_section(segment: str) -> bool:
    return (
        segment in _COST_SECTION_SEGMENTS
        or segment.startswith("cost_of_")
        or segment.endswith(("_expense", "_expenses", "_costs"))
    )


def _is_revenue_section(segment: str) -> bool:
    return segment in _REVENUE_SECTION_SEGMENTS or segment.endswith(
        ("_revenue", "_revenues")
    )


def _resolve_statement_lines(
    fields: list[Any],
    aliases: Mapping[str, str],
    *,
    opposite_section: Callable[[str], bool],
    admit: Callable[[float], bool] = lambda _v: True,
) -> dict[str, tuple[float, dict[str, Any]]]:
    """``{canonical: (value, field)}`` for ONE statement's extraction fields.

    Two passes over the fields, full-period lines ahead of sub-period slices
    (:func:`_full_period_lines_first`):

    1. **Exact** — a field whose full path is a catalog alias claims its
       canonical, wherever it sits in the row.
    2. **Tail** — only for a canonical no exact path claimed: a dotted path
       whose LAST segment is an alias, unless the path runs through a section
       ``opposite_section`` rejects (a cost / expense section for a revenue
       canonical, a revenue section for an expense canonical).

    A line under another period or basis (:data:`_OTHER_BASIS_PATH_SEGMENTS`
    — prior year, budget, forecast, variance) never claims a canonical.

    The first field to claim a canonical in a pass keeps it. ``admit`` is the
    loader's value guard (the expense loader drops non-positive lines, so a
    later field may still claim that canonical).
    """
    ordered = [f for f in _full_period_lines_first(fields) if isinstance(f, dict)]
    usable: list[tuple[str, float, dict[str, Any]]] = []
    for f in ordered:
        name = (f.get("field_name") or "").strip().lower()
        value = f.get("value")
        if not name or not isinstance(value, (int, float)):
            continue
        if _is_other_basis_path(name):
            continue  # another period's / a budget's line is never this one's
        usable.append((name, float(value), f))

    lines: dict[str, tuple[float, dict[str, Any]]] = {}
    for name, v, f in usable:
        canonical = aliases.get(name)
        if canonical is None or canonical in lines or not admit(v):
            continue
        lines[canonical] = (v, f)
    for name, v, f in usable:
        if "." not in name:
            continue  # a bare name was already tried as an exact alias
        segments = name.split(".")
        canonical = aliases.get(segments[-1])
        if canonical is None or canonical in lines or not admit(v):
            continue
        if any(opposite_section(seg) for seg in segments[:-1]):
            continue
        lines[canonical] = (v, f)
    return lines


def _pnl_period_identity(
    ranked_fields: list[Any], doc_type: str, shim: Any
) -> tuple[bool, tuple[int, int]]:
    """``(is_full_year, (tier, recency))`` for one ranked P&L row.

    Full-year is decided by the same tier the ranking uses — an unlabelled
    T-12 is full-year by doc_type, not "unknown" — and the recency is the
    statement's period (``period_ending`` → ``report_as_of`` → year
    columns → undated-T12-is-current), so two rows share a period key only
    when they describe the same period.
    """
    m = shim if isinstance(shim, Mapping) else {}
    period_type = _extract_period_type(ranked_fields)
    tier = period_tier(period_type, doc_type)
    recency = period_recency(
        doc_type=doc_type,
        period_ending=_extract_period_ending(ranked_fields),
        report_as_of=m.get("report_as_of"),
        extracted_period_year=m.get("extracted_period_year"),
        fiscal_year=m.get("fiscal_year"),
    )
    return tier == 0, (tier, recency)


# ─────────── one statement per period (same-period conflicts) ───────────

#: Two statements of the same period that differ by more than this on a
#: headline line disagree: the analyst gets a ``needs_review`` notice.
_SAME_PERIOD_CONFLICT_TOLERANCE = 0.05
#: With three or more statements of one period (and footing undecided), the
#: top-ranked statement is set aside as a mis-read only when a headline line
#: sits further than this from the median of the statements carrying it
#: (deal 7a9928e0: F&B $96,528 against $2.74M / $2.91M). A few percent apart is
#: a different basis or version — a notice, never a switch.
_SAME_PERIOD_OUTLIER_TOLERANCE = 0.25
#: A line the primary statement lacks is never filled from a statement whose
#: period ends more than this many years before the Year-1 basis period.
_FILL_MAX_AGE_YEARS = 2  # the notes say "two years" — keep them in step
#: The lines two statements of a period are compared on, with their wording.
_HEADLINE_LINES: tuple[tuple[str, str], ...] = (
    ("rooms_revenue", "rooms revenue"),
    ("fb_revenue", "F&B revenue"),
    ("total_revenue", "total revenue"),
    ("noi", "NOI"),
)
#: The revenue lines a statement's stated total revenue is built from.
_FOOTING_REVENUE_LINES: tuple[str, ...] = (
    "rooms_revenue",
    "fb_revenue",
    "other_revenue",
    "misc_revenue",
    "resort_fees",
)
_MONTH_TOKENS: frozenset[str] = frozenset(
    {"jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"}
)
#: Analyst-facing wording of each Year-1 line a loader resolves.
_LINE_WORDS: dict[str, str] = {
    "occupancy": "Occupancy",
    "adr": "ADR",
    "revpar": "RevPAR",
    "rooms_revenue": "Rooms revenue",
    "fb_revenue": "F&B revenue",
    "other_revenue": "Other operated revenue",
    "misc_revenue": "Miscellaneous revenue",
    "resort_fees": "Resort fees",
    "rooms_dept_expense": "Rooms departmental expense",
    "fb_dept_expense": "F&B departmental expense",
    "other_dept_expense": "Other departmental expense",
    "administrative_general": "Administrative & general",
    "information_telecom": "Information & telecom",
    "sales_marketing": "Sales & marketing",
    "property_operations": "Property operations",
    "utilities": "Utilities",
    "mgmt_fee": "Management fee",
    "ffe_reserve": "FF&E reserve",
    "property_taxes": "Property taxes",
    "insurance": "Insurance",
}


class _StatementConflict(NamedTuple):
    """Two or more statements of one period: which one the model uses, why,
    and how each other statement differs. ``document_id`` is the statement
    USED — the notice lands on every assumption grounded on it. ``detail`` is
    the note without the line-fill summary (``_loader_notices`` adds that)."""

    document_id: str | None
    detail: str
    period_words: str = ""
    used_label: str = ""
    used_why: str = ""
    disagree: bool = False
    #: ``(document_id, label, clause)`` per other statement of the period.
    others: tuple[tuple[str | None, str, str], ...] = ()


class _LineFill(NamedTuple):
    """A Year-1 line read from a statement other than the primary one."""

    canonical: str
    document_id: str | None
    field_name: str | None
    detail: str
    #: The primary statement the line is missing from.
    primary_document_id: str | None = None
    primary_label: str = ""
    source_label: str = ""
    #: "the same period, FY2024" / "a different period, FY2023".
    where: str = ""


class _LineSkip(NamedTuple):
    """A line the primary lacks that only an ineligible statement carries
    (a monthly / YTD slice, or a statement more than two years older than
    the Year-1 basis): the documented default is used instead."""

    canonical: str
    detail: str
    primary_name: str = ""
    #: "<source> (<period>) carries it but is …" clauses.
    why: str = ""


class _FootingNote(NamedTuple):
    """A statement supplying Year-1 revenue lines whose lines do not foot."""

    document_id: str | None
    canonicals: frozenset[str]
    label: str
    why: str


class _Statement(NamedTuple):
    """One ranked P&L-family statement and the period it states."""

    rank: int
    fields: list[Any]
    doc_type: str
    shim: Mapping[str, Any]
    #: Exact period identity — ``None`` when the documents do not state one
    #: precisely enough to say two statements cover the same period.
    period: tuple[Any, ...] | None
    #: How the period is named to the analyst (never an invented date).
    period_words: str
    is_full: bool
    #: The shared ranking's period recency (``YYYYMMDD``; year columns
    #: count as their Dec 31) — used to ORDER fills, never printed.
    recency: int
    #: Its full-period lines cover twelve months (a full year, or a
    #: trailing-twelve however the document is typed).
    twelve: bool


def _iso_sortkey(key: int) -> str:
    return f"{key // 10_000:04d}-{key // 100 % 100:02d}-{key % 100:02d}"


def _monthly_block(fields: list[Any]) -> set[str]:
    """The distinct month columns of a statement's ``monthly`` block
    (``apr_2024`` / ``jan``)."""
    out: set[str] = set()
    for f in fields:
        if not isinstance(f, dict):
            continue
        parts = str(f.get("field_name") or "").lower().split(".")
        if "monthly" in parts:
            i = parts.index("monthly")
            if i + 1 < len(parts) - 1 and parts[i + 1][:3] in _MONTH_TOKENS:
                out.add(parts[i + 1])
    return out


def _covers_twelve_months(fields: list[Any], is_full: bool) -> bool:
    """A full-year statement, or an unlabelled partial-typed statement whose
    monthly block spans twelve months (the sibling-template T-12 typed as
    monthly financials: its full-period lines are the trailing twelve). A
    statement labelled monthly / YTD / quarterly never qualifies — its lines
    are never annualised."""
    if is_full:
        return True
    if _extract_period_type(fields):
        return False
    return len(_monthly_block(fields)) >= 12


def _is_calendar_block(fields: list[Any]) -> bool:
    """Its monthly block names January through December with no year (or a
    single year): the statement's year is a calendar year."""
    block = _monthly_block(fields)
    if {seg[:3] for seg in block} != set(_MONTH_TOKENS):
        return False
    years = {seg[4:] for seg in block if len(seg) > 4}
    return len(years) <= 1


def _statement_period(
    fields: list[Any],
    doc_type: str,
    shim: Mapping[str, Any],
    *,
    december_year_end: bool,
) -> tuple[tuple[Any, ...] | None, str]:
    """``(period identity, words)`` for one statement.

    Two statements share a period only when both its end and its length
    agree: a full-year statement is identified by its stated period end
    (``period_ending`` → ``report_as_of``) or, failing that, its fiscal year
    — which is the calendar year ending Dec 31 only when that is known (the
    deal's dated annual statements all end Dec 31, or its own monthly block
    runs January–December); otherwise it groups only with statements of the
    same fiscal year known the same way. An undated T-12 is the current
    trailing twelve months. A partial period is identified only by a STATED
    end and its period type; with none it stands alone. A partial period
    never shares an identity with a full year.
    """
    is_full, (tier, recency) = _pnl_period_identity(fields, doc_type, shim)
    stated = date_sortkey(_extract_period_ending(fields)) or date_sortkey(
        shim.get("report_as_of")
    )
    if is_full:
        if stated:
            # A Dec 31 year end IS the fiscal year it closes — the same words
            # as a statement dated only by that fiscal year (FON-22 M5).
            if stated % 10_000 == 1231:
                return ("full", stated), f"FY{stated // 10_000}"
            return ("full", stated), f"the year ending {_iso_sortkey(stated)}"
        year = year_sortkey(shim.get("extracted_period_year")) or year_sortkey(
            shim.get("fiscal_year")
        )
        if year:
            words = f"FY{year // 10_000}"
            if december_year_end or _is_calendar_block(fields):
                return ("full", year), words
            return ("fiscal_year", year), words
        if recency == CURRENT_PERIOD_SORTKEY:
            return ("full", recency), "the current trailing twelve months"
        return None, "an undated full-year statement"
    period_type = _extract_period_type(fields) or ""
    if stated:
        kind = f"{period_type} " if period_type else ""
        return (
            ("partial", tier, period_type, stated),
            f"the {kind}period ending {_iso_sortkey(stated)}",
        )
    return None, "an undated partial period"


def _statement_label(shim: Mapping[str, Any]) -> str:
    name = shim.get("filename")
    if isinstance(name, str) and name.strip():
        return name.strip()
    return f"document {shim.get('document_id') or '(unknown)'}"


def _money(value: float) -> str:
    return f"-${abs(value):,.0f}" if value < 0 else f"${value:,.0f}"


def _full_period_revenue_lines(fields: list[Any]) -> dict[str, tuple[float, dict[str, Any]]]:
    lines = _resolve_statement_lines(
        fields, _T12_REVENUE_FIELD_ALIASES, opposite_section=_is_cost_section
    )
    return {
        k: hit
        for k, hit in lines.items()
        if not _is_sub_period_path(hit[1].get("field_name") or "")
    }


def _stated_total(fields: list[Any], doc_type: str, concept: str) -> tuple[float, str | None] | None:
    """A statement's own stated total (``total_revenue`` / ``noi``) and the
    raw text it was read from, via the concept registry."""
    dt = (doc_type or "").strip().upper() or None
    res = resolve_concept(fields, concept, doc_type=dt, want="annual")
    if res.reason is not None or not isinstance(res.value, (int, float)):
        return None
    raw = next(
        (
            f.get("raw_text")
            for f in fields
            if isinstance(f, dict) and f.get("field_name") == res.field_name
        ),
        None,
    )
    return float(res.value), raw if isinstance(raw, str) else None


def _statement_headlines(fields: list[Any], doc_type: str) -> dict[str, float]:
    """The statement's own full-period headline lines (rooms / F&B through
    the revenue loader's resolution, total revenue / NOI through the concept
    registry). A sub-period slice is not the statement's figure, so it is
    never compared."""
    lines = _full_period_revenue_lines(fields)
    out = {k: lines[k][0] for k in ("rooms_revenue", "fb_revenue") if k in lines}
    for concept in ("total_revenue", "noi"):
        stated = _stated_total(fields, doc_type, concept)
        if stated is not None:
            out[concept] = stated[0]
    return out


class _Footing(NamedTuple):
    #: ``foots`` · ``fails`` (no full-period rooms line, or the lines miss the
    #: stated total) · ``unverifiable`` (no stated total to foot against —
    #: the absence of a check, never a failure).
    status: str
    lines: float | None
    stated: float | None
    why: str


def _revenue_footing(fields: list[Any], doc_type: str) -> _Footing:
    """Do the statement's revenue lines foot to its own stated total revenue?

    The same check the Historical P&L worksheet runs (``worksheetFooting``):
    the sum of the full-period revenue lines against the stated total, to the
    precision the figures were read at (the sum of their half-units,
    :func:`statement_lines.half_unit`) — never a flat tolerance.
    """
    stated = _stated_total(fields, doc_type, "total_revenue")
    lines = _full_period_revenue_lines(fields)
    if "rooms_revenue" not in lines:
        tail = f" (its stated total revenue is {_money(stated[0])})" if stated else ""
        return _Footing(
            "fails", None, stated[0] if stated else None,
            f"it carries no full-period rooms revenue line{tail}",
        )
    if stated is None:
        return _Footing("unverifiable", None, None, "it states no total revenue")
    parts = [lines[k] for k in _FOOTING_REVENUE_LINES if k in lines]
    total = sum(v for v, _f in parts)
    tolerance = sum(
        half_unit(v, f.get("raw_text") if isinstance(f.get("raw_text"), str) else None)
        for v, f in parts
    ) + half_unit(stated[0], stated[1])
    if abs(total - stated[0]) <= tolerance:
        return _Footing("foots", total, stated[0], "its revenue lines foot")
    return _Footing(
        "fails",
        total,
        stated[0],
        f"its revenue lines sum to {_money(total)} against its stated total "
        f"revenue of {_money(stated[0])}",
    )


def _outlier_lines(
    head: Mapping[str, float], peers: list[Mapping[str, float]]
) -> list[tuple[str, float, float, int]]:
    """``(line, value, median, n)`` for each headline line on which ``head``
    sits further than :data:`_SAME_PERIOD_OUTLIER_TOLERANCE` from the median
    of the ``n >= 3`` statements carrying it."""
    out: list[tuple[str, float, float, int]] = []
    for line, _label in _HEADLINE_LINES:
        if line not in head:
            continue
        values = [p[line] for p in peers if line in p]
        if len(values) < 3:
            continue
        mid = float(statistics.median(values))
        if mid and abs(head[line] - mid) > _SAME_PERIOD_OUTLIER_TOLERANCE * abs(mid):
            out.append((line, head[line], mid, len(values)))
    return out


def _headline_words(line: str) -> str:
    return next(label for ln, label in _HEADLINE_LINES if ln == line)


def _compose_conflict(c: _StatementConflict, extra: Mapping[str | None, str] | None = None) -> str:
    """The conflict note, naming every statement exactly once. ``extra``
    appends a clause to an other statement's entry (the lines read from it)."""
    intro = (
        f"Statements for {c.period_words} disagree by more than "
        f"{_SAME_PERIOD_CONFLICT_TOLERANCE:.0%}."
        if c.disagree
        else f"Statements for {c.period_words}."
    )
    parts = [intro, f"The model uses {c.used_label} because {c.used_why}."]
    for doc, label, clause in c.others:
        bits = [b for b in (clause, (extra or {}).get(doc)) if b]
        parts.append(f"{label}: {'; '.join(bits) if bits else 'not blended in'}.")
    parts.append(
        "Two statements are never blended; override the affected assumptions if "
        "another statement is the one to underwrite."
    )
    return " ".join(parts)


class PeriodChoice(NamedTuple):
    """The engine's choice for ONE exact period (FON-22): the statement whose
    lines the period uses, and every other statement of the period.

    This is the only "primary statement" rule on the platform — the loader,
    the Data Room's "Primary source" badge, the Historical P&L columns and
    the ledger link all read it (:func:`statement_roles`)."""

    #: Exact period identity (:func:`_statement_period`); ``None`` when the
    #: statement does not state its period precisely enough to group.
    period_key: tuple[Any, ...] | None
    #: How the period is named to the analyst ("FY2024", "the year ending …").
    period_words: str
    chosen: _Statement
    #: The period's other statements, in rank order.
    siblings: tuple[_Statement, ...]
    #: Why ``chosen`` is the period's statement, in the notice's words.
    why: str
    #: ``foots`` / ``fails`` / ``unverifiable`` for ``chosen`` when the period
    #: has two or more statements (footing decides only then); else ``None``.
    footing_status: str | None


def choose_statements_by_period(
    ranked: list[tuple[list[Any], str, Any]],
) -> list[PeriodChoice]:
    """One :class:`PeriodChoice` per exact period, the Year-1 basis first.

    ``ranked`` is :func:`_rank_pnl_shims` output (the shared key with
    field-count completeness). See :func:`_choose_period_statements` for the
    footing / outlier rules that pick each period's statement.
    """
    return _period_choices(ranked)[0]


def _choose_period_statements(
    ranked: list[tuple[list[Any], str, Any]],
) -> tuple[list[_Statement], list[_Statement], list[_StatementConflict]]:
    """``(primary period, other statements, conflicts)``.

    Statements are grouped by EXACT period (:func:`_statement_period`). Each
    period's lines come from ONE statement, chosen in this order:

    1. **Footing** — when the top-ranked statement FAILS footing (no
       full-period rooms line, or its lines miss its stated total) and another
       statement of the period foots, the footing statement takes the WHOLE
       period. A statement with no stated total is unverifiable and never
       loses on that ground.
    2. **Outlier** — otherwise, with three or more statements of the period,
       the median may set the top-ranked aside as a mis-read
       (:func:`_outlier_lines`); the next statement that is not itself an
       outlier takes the whole period.
    3. Otherwise the top-ranked statement — it ranks first for the period.

    The first list is the Year-1 basis period: its chosen statement (the
    primary), then its siblings in rank order. The second is every other
    statement, in rank order. Siblings are never averaged in.

    Also returns one :class:`_StatementConflict` per period whose statements
    disagree by more than :data:`_SAME_PERIOD_CONFLICT_TOLERANCE` on a
    headline line, or whose top-ranked statement was set aside.

    A thin wrapper over :func:`choose_statements_by_period` (the same choice
    every surface reads).
    """
    choices, conflicts = _period_choices(ranked)
    if not choices:
        return [], [], conflicts
    rest = sorted(
        (st for ch in choices[1:] for st in (ch.chosen, *ch.siblings)),
        key=lambda st: st.rank,
    )
    return [choices[0].chosen, *choices[0].siblings], rest, conflicts


def _period_choices(
    ranked: list[tuple[list[Any], str, Any]],
) -> tuple[list[PeriodChoice], list[_StatementConflict]]:
    """:func:`choose_statements_by_period` plus the same-period conflicts."""
    stated_full_ends: list[int] = []
    identities = []
    for fields, doc_type, shim in ranked:
        is_full, (_tier, recency) = _pnl_period_identity(fields, doc_type, shim)
        identities.append((is_full, recency))
        # FON-22 (b67bfdee, 2026-11-11): only ANNUAL statements speak to the
        # deal's year-end. A trailing twelve months ends whenever its last
        # month does — the March 2025 T-12 (period_ending 2025-03-31) vetoed
        # the Dec-31 inference, so the FY2024 Detailed P&L (dated only by its
        # year) keyed ``("fiscal_year", 2024)`` while the FY2024 Summary CSV
        # (stated end 2024-12-31) keyed ``("full", 20241231)``: two periods,
        # two columns, no supplemental.
        if is_full and not is_trailing_twelve(_extract_period_type(fields), doc_type):
            stated = date_sortkey(_extract_period_ending(fields)) or date_sortkey(
                shim.get("report_as_of")
            )
            if stated:
                stated_full_ends.append(stated)
    # The deal's year-end is known to be Dec 31 when every dated annual
    # statement on it ends Dec 31 (a trailing-twelve's end is not a year-end).
    december = bool(stated_full_ends) and all(e % 10_000 == 1231 for e in stated_full_ends)

    statements: list[_Statement] = []
    for i, (fields, doc_type, shim) in enumerate(ranked):
        period, words = _statement_period(fields, doc_type, shim, december_year_end=december)
        is_full, recency = identities[i]
        twelve = _covers_twelve_months(fields, is_full)
        if not is_full and twelve and period is None:
            words = "an undated trailing twelve months"
        statements.append(
            _Statement(i, fields, doc_type, shim, period, words, is_full, recency, twelve)
        )

    groups: list[list[_Statement]] = []
    by_period: dict[tuple[Any, ...], list[_Statement]] = {}
    for st in statements:
        if st.period is None:
            groups.append([st])
            continue
        members = by_period.get(st.period)
        if members is None:
            members = by_period[st.period] = []
            groups.append(members)
        members.append(st)

    choices: list[PeriodChoice] = []
    conflicts: list[_StatementConflict] = []
    for members in groups:
        top = members[0]
        pick = top
        why = "it ranks first for the period"
        top_clause = ""
        footing_status: str | None = None
        if len(members) >= 2:
            footing = {st.rank: _revenue_footing(st.fields, st.doc_type) for st in members}
            footers = [st for st in members if footing[st.rank].status == "foots"]
            heads = {st.rank: _statement_headlines(st.fields, st.doc_type) for st in members}
            peers = [heads[st.rank] for st in members]
            if footers and footing[top.rank].status == "fails":
                pick = footers[0]
                why = (
                    "its revenue lines foot to its stated total revenue of "
                    f"{_money(footing[pick.rank].stated or 0.0)}"
                )
                top_clause = f"ranks first, but {footing[top.rank].why}"
            elif len(members) >= 3:
                set_aside = _outlier_lines(heads[top.rank], peers)
                replacement = next(
                    (st for st in members[1:] if not _outlier_lines(heads[st.rank], peers)),
                    None,
                )
                if set_aside and replacement is not None:
                    pick = replacement
                    why = "the statement that ranks first is set aside as a mis-read"
                    top_clause = "ranks first, but reads " + "; ".join(
                        f"{_headline_words(line)} {_money(v)} against a median of "
                        f"{_money(mid)} across {n} statements"
                        for line, v, mid, n in set_aside
                    ) + f" (more than {_SAME_PERIOD_OUTLIER_TOLERANCE:.0%} off)"
            others: list[tuple[str | None, str, str]] = []
            disagree = False
            for st in members:
                if st is pick:
                    continue
                diffs: list[str] = []
                for line, label in _HEADLINE_LINES:
                    a, b = heads[pick.rank].get(line), heads[st.rank].get(line)
                    if a is None or b is None:
                        continue
                    scale = max(abs(a), abs(b))
                    if scale and abs(a - b) > _SAME_PERIOD_CONFLICT_TOLERANCE * scale:
                        diffs.append(f"{label} {_money(b)} (used: {_money(a)})")
                disagree = disagree or bool(diffs)
                clause = "; ".join(
                    x for x in ((top_clause if st is top else ""), ", ".join(diffs)) if x
                )
                doc = st.shim.get("document_id")
                others.append((str(doc) if doc else None, _statement_label(st.shim), clause))
            if disagree or pick is not top:
                doc = pick.shim.get("document_id")
                conflict = _StatementConflict(
                    document_id=str(doc) if doc else None,
                    detail="",
                    period_words=pick.period_words,
                    used_label=_statement_label(pick.shim),
                    used_why=why,
                    disagree=disagree,
                    others=tuple(others),
                )
                conflicts.append(conflict._replace(detail=_compose_conflict(conflict)))
            footing_status = footing[pick.rank].status
        choices.append(
            PeriodChoice(
                period_key=pick.period,
                period_words=pick.period_words,
                chosen=pick,
                siblings=tuple(st for st in members if st is not pick),
                why=why,
                footing_status=footing_status,
            )
        )
    return choices, conflicts


async def _read_pnl_shims(
    session: AsyncSession, *, deal_id: str, tenant_id: str
) -> list[dict[str, Any]]:
    """The deal's P&L-family extraction rows as ranking shims (terse rows
    expanded to long form), shared by both T-12 loaders so they rank and
    choose statements on the same rows."""
    # The as-of columns feed the shared ranking key (period recency falls
    # through ``period_ending`` → ``report_as_of`` → …), so they are read
    # regardless of ``with_provenance`` — the winner must not depend on the
    # provenance flag. ``_report_as_of_expr`` is schema-probed (NULL
    # stand-ins on a schema without the columns) and memoised per session.
    as_of_expr = await _report_as_of_expr(session)
    rows = await session.execute(
        text(
            # tenant-scope predicate required by tenant_middleware
            f"""
            SELECT er.fields, d.doc_type, er.catalog_version,
                   er.id AS extraction_result_id, er.document_id,
                   {as_of_expr},
                   d.fiscal_year, d.extracted_period_year, d.filename
              FROM extraction_results er
              JOIN documents d ON d.id = er.document_id
             WHERE er.deal_id = :deal
               AND er.tenant_id = :tenant
               AND d.tenant_id = :tenant
               AND d.doc_type IN ('T12','PNL','PNL_MONTHLY','PNL_YTD')
             ORDER BY er.created_at DESC
            """  # as_of_expr is a fixed column literal, never user input
        ),
        {"deal": deal_id, "tenant": tenant_id},
    )

    # HOTFIX 2026-07-05: 4fa867b fed bare (fields, doc_type) tuples into
    # _rank_pnl_rows one row at a time — crashing on ._mapping AND
    # destroying the rank-across-rows semantics — and called
    # asyncio.run() inside this async function (RuntimeError on any
    # terse row). Restored: expand terse first, then rank all rows
    # together via dict shims. Routed through the shared sync
    # ``read_extraction_fields`` accessor — same accessor every read path
    # uses, so terse/long/mixed all resolve identically.
    from ..extraction.terse_schema import read_extraction_fields

    shims: list[dict[str, Any]] = []
    for row in rows.fetchall():
        raw_fields = row[0]
        catalog_version = row[2] if len(row) > 2 else None
        if isinstance(raw_fields, list):
            raw_fields = read_extraction_fields(raw_fields, catalog_version)
        shims.append(
            {
                "fields": raw_fields,
                "doc_type": row[1],
                # Phase 2.1 — row identity rides along on the shim so
                # ``_rank_pnl_shims`` can hand it back with the winner.
                "extraction_result_id": row[3] if len(row) > 3 else None,
                "document_id": row[4] if len(row) > 4 else None,
                "report_as_of": row[5] if len(row) > 5 else None,
                "report_as_of_precision": row[6] if len(row) > 6 else None,
                # 2026-10 — ``documents`` period columns for the shared
                # ranking key (an unlabelled T-12 dates itself off these).
                "fiscal_year": row[7] if len(row) > 7 else None,
                "extracted_period_year": row[8] if len(row) > 8 else None,
                # W5 — names the statement in a same-period conflict notice.
                "filename": row[9] if len(row) > 9 else None,
            }
        )
    return shims


#: Statement roles (FON-22), best first. ``year_one_primary`` — the chosen
#: statement of the Year-1 basis period (the Data Room's "Primary source");
#: ``period_primary`` — the chosen statement of another period;
#: ``supplemental`` — another statement of a period, never blended in;
#: ``not_a_statement`` — a P&L-typed extraction the ranking drops (debt terms,
#: an unreadable field list).
STATEMENT_ROLES: tuple[str, ...] = (
    "year_one_primary",
    "period_primary",
    "supplemental",
    "not_a_statement",
)


class StatementRole(NamedTuple):
    """One document's part in the engine's statement choice (FON-22)."""

    role: str
    #: Stable, opaque identity of the statement's exact period — two
    #: documents share it only when the loader groups them as one period.
    #: ``None`` for an undated statement (it stands alone) and for
    #: ``not_a_statement``.
    period_key: str | None
    #: The period as the analyst reads it ("FY2024"); ``None`` when no role.
    period_words: str | None
    #: Position in the period's order: 0 = the period's chosen statement,
    #: then the siblings in the loader's fill order.
    period_rank: int | None
    #: The chosen statement of this document's period.
    primary_document_id: str | None
    why: str


def _period_key_text(period: tuple[Any, ...] | None) -> str | None:
    if period is None:
        return None
    return ":".join(str(p) for p in period)


def statement_roles_from_shims(shims: list[dict[str, Any]]) -> dict[str, StatementRole]:
    """``{document_id: StatementRole}`` over the loader's own rows — the
    ranking (:func:`_rank_pnl_shims`) and per-period choice
    (:func:`choose_statements_by_period`) the engine grounds Year-1 on. A
    document with several extraction rows takes its best role."""
    choices = choose_statements_by_period(_rank_pnl_shims(shims))
    order = {r: i for i, r in enumerate(STATEMENT_ROLES)}
    roles: dict[str, StatementRole] = {}

    def _offer(doc: Any, cand: StatementRole) -> None:
        if not doc:
            return
        cur = roles.get(str(doc))
        if cur is None or order[cand.role] < order[cur.role]:
            roles[str(doc)] = cand

    for gi, ch in enumerate(choices):
        primary = ch.chosen.shim.get("document_id")
        primary_id = str(primary) if primary else None
        key = _period_key_text(ch.period_key)
        used = _statement_label(ch.chosen.shim)
        for pos, st in enumerate((ch.chosen, *ch.siblings)):
            if pos == 0:
                role = "year_one_primary" if gi == 0 else "period_primary"
                why = ch.why
            else:
                role = "supplemental"
                why = f"{used} is the statement used for {ch.period_words}"
            _offer(
                st.shim.get("document_id"),
                StatementRole(role, key, ch.period_words, pos, primary_id, why),
            )
    for shim in shims:
        _offer(
            shim.get("document_id"),
            StatementRole(
                "not_a_statement", None, None, None, None,
                "its extraction carries no P&L statement lines",
            ),
        )
    return roles


async def statement_roles(
    session: AsyncSession, *, deal_id: str, tenant_id: str
) -> dict[str, StatementRole]:
    """Every P&L-family document's :class:`StatementRole` on the deal — read
    off the same rows, ranking and per-period choice as the Year-1 loaders,
    so no surface re-ranks. A read failure propagates (the caller decides
    its fallback)."""
    shims = await _read_pnl_shims(session, deal_id=deal_id, tenant_id=tenant_id)
    return statement_roles_from_shims(shims)


class YearOneBasis(NamedTuple):
    """The statement the model grounds Year-1 on: its document and the exact
    extraction row the loader reads."""

    document_id: str | None
    extraction_result_id: str | None
    doc_type: str


class YearOneActuals(NamedTuple):
    """The basis statement's own actuals as the engine reads Year-1 (FON-22):
    the loaders' revenue and expense lines that come off the basis statement
    itself (never a fill from another statement), plus its own stated profit
    lines. Every value is the statement's; an absent line is absent (never 0)."""

    basis: YearOneBasis
    #: The basis statement's file name and period words ("FY2024").
    statement: str
    period_words: str
    #: Engine canonicals — :data:`_T12_REVENUE_FIELD_ALIASES` values.
    revenue: dict[str, float]
    #: Engine canonicals — :data:`_T12_EXPENSE_FIELD_ALIASES` values.
    expense: dict[str, float]
    #: The basis statement's own full-period ``gop`` / ``noi`` / ``ebitda``
    #: (NOI before the FF&E reserve), when stated, and ``total_revenue``
    #: unless its own revenue lines contradict it.
    stated: dict[str, float]
    #: Lines computed from stated ones, engine canonical -> how (labelled
    #: wherever shown): today only ``rooms_revenue`` = RevPAR (or occupancy ×
    #: ADR) × keys × the period's days when the statement states no
    #: full-period rooms revenue line.
    derived: dict[str, str] = {}
    #: The statement covers twelve months.
    twelve: bool = False
    #: FON-122 — the day the basis statement's period ends (ISO ``YYYY-MM-DD``):
    #: its stated period end (a year column counts as its Dec 31). ``None``
    #: for an undated current T-12.
    period_end: str | None = None


#: Profit lines read off the basis statement itself (concept registry ids).
_STATED_PROFIT_CONCEPTS: tuple[str, ...] = ("gop", "noi", "ebitda")


def _stated_full_period(fields: list[Any], doc_type: str, concept: str) -> float | None:
    """A statement's own full-period line for ``concept`` — never a budget,
    forecast, prior-year, variance or monthly line (the loader's
    :func:`_is_sub_period_path` rule)."""
    dt = (doc_type or "").strip().upper() or None
    res = resolve_concept(fields, concept, doc_type=dt, want="annual")
    if res.reason is not None or isinstance(res.value, bool) or not isinstance(res.value, (int, float)):
        return None
    if _is_sub_period_path(res.field_name or ""):
        return None
    return float(res.value)


def _period_days(period: tuple[Any, ...] | None) -> int:
    """Days in a full-year period ending Dec 31 of a leap year: 366; else 365."""
    if period and period[0] == "full" and isinstance(period[1], int) and period[1] % 10_000 == 1231:
        y = period[1] // 10_000
        return 366 if (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)) else 365
    return 365


def year_one_actuals_from_shims(
    shims: list[dict[str, Any]], *, keys: int | None = None
) -> YearOneActuals | None:
    """:func:`year_one_actual_lines` over already-read loader rows."""
    choices = choose_statements_by_period(_rank_pnl_shims(shims))
    if not choices:
        return None
    chosen = choices[0].chosen
    shim = chosen.shim
    doc, er = shim.get("document_id"), shim.get("extraction_result_id")
    basis = YearOneBasis(
        str(doc) if doc else None,
        str(er) if er else None,
        (shim.get("doc_type") or "").upper(),
    )
    revenue, rev_src = _year_one_revenue_lines(shims, with_provenance=True)
    expense, exp_src = _year_one_expense_lines(shims, with_provenance=True)

    basis_doc = basis.document_id

    def full_period(lines: dict[str, float], src: dict[str, SourceField]) -> dict[str, float]:
        # ONE statement, ONE period (FON-22 round 4): a line the loader filled
        # from another statement (same period first, then the most recent
        # twelve months — 2e1db521: seven lines from the March 2025 TTM) is
        # the model's, but not the basis statement's, so it is absent here.
        # The loader's sub-period fallback on the primary (a month of its own
        # period) is never an annual actual either.
        out: dict[str, float] = {}
        for k, v in lines.items():
            sf = src.get(k)
            if sf is None or (basis_doc and str(sf.document_id) != basis_doc):
                continue
            name = getattr(sf.resolution, "field_name", None) or ""
            if not _is_sub_period_path(name):
                out[k] = v
        return out

    revenue = full_period(revenue, rev_src)
    expense = full_period(expense, exp_src)
    # No full-period rooms revenue line (2e1db521 / 76d10a64: only budget /
    # prior-year rooms lines): rooms revenue is what the statement's own
    # RevPAR — or occupancy × ADR — earns over the deal's keys in the
    # period, the figure the model's Year-1 rooms revenue is built from.
    derived: dict[str, str] = {}
    # Only over twelve months: a part-year statement's RevPAR × 365 would
    # annualise it, so rooms revenue stays not stated there.
    if "rooms_revenue" not in revenue and keys and keys > 0 and chosen.twelve:
        occ, adr = revenue.get("occupancy"), revenue.get("adr")
        revpar = revenue.get("revpar") or (occ * adr if occ and adr else None)
        if revpar:
            days = _period_days(chosen.period)
            revenue["rooms_revenue"] = revpar * keys * days
            basis_words = "RevPAR" if revenue.get("revpar") else "occupancy × ADR"
            derived["rooms_revenue"] = (
                f"{basis_words} × {keys} keys × {days} days; the statement states no "
                "full-period rooms revenue line"
            )
    stated = {
        c: v
        for c in _STATED_PROFIT_CONCEPTS
        if (v := _stated_full_period(chosen.fields, chosen.doc_type, c)) is not None
    }
    # Total revenue: the statement's own stated total — unless the
    # statement's revenue lines contradict it (the engine's footing check, the
    # same one the Historical P&L runs): it itemises no full-period rooms
    # revenue line, or its full-period lines sum to MORE than it beyond the
    # precision they were read at. Lines short of the total only mean a line
    # was not itemised. 2e1db521 / 76d10a64: 10,839,200 on the operating-revenue
    # line (the HR-sheet figure) with no rooms line beside a 13.48M
    # ``total_revenue_2024`` — not an actual to compare a broker's claim against.
    total = _stated_full_period(chosen.fields, chosen.doc_type, "total_revenue")
    if total is not None:
        footing = _revenue_footing(chosen.fields, chosen.doc_type)
        contradicted = footing.status == "fails" and (
            footing.lines is None or footing.lines > total
        )
        if not contradicted:
            stated["total_revenue"] = total
    period_end = (
        _iso_sortkey(chosen.recency)
        if chosen.recency and chosen.recency != CURRENT_PERIOD_SORTKEY
        else None
    )
    return YearOneActuals(
        basis, _statement_label(shim), chosen.period_words, revenue, expense, stated, derived, chosen.twelve,
        period_end,
    )


async def year_one_actual_lines(
    session: AsyncSession, *, deal_id: str, tenant_id: str, keys: int | None = None
) -> YearOneActuals | None:
    """The engine's own Year-1 actuals (FON-22 round 3) — the variance, IC
    memo and dossier actual side reads THIS, so it equals the model by
    construction. ``None`` when the deal has no statement."""
    shims = await _read_pnl_shims(session, deal_id=deal_id, tenant_id=tenant_id)
    return year_one_actuals_from_shims(shims, keys=keys)


async def year_one_basis_statement(
    session: AsyncSession, *, deal_id: str, tenant_id: str
) -> YearOneBasis | None:
    """The Year-1 basis period's chosen statement (FON-22) — the same rows,
    ranking and per-period choice as the Year-1 loaders. ``None`` when the
    deal has no statement. A read failure propagates."""
    shims = await _read_pnl_shims(session, deal_id=deal_id, tenant_id=tenant_id)
    choices = choose_statements_by_period(_rank_pnl_shims(shims))
    if not choices:
        return None
    shim = choices[0].chosen.shim
    doc, er = shim.get("document_id"), shim.get("extraction_result_id")
    return YearOneBasis(
        str(doc) if doc else None,
        str(er) if er else None,
        (shim.get("doc_type") or "").upper(),
    )


def _year_one_lines(
    shims: list[dict[str, Any]],
    aliases: Mapping[str, str],
    *,
    opposite_section: Callable[[str], bool],
    admit: Callable[[float], bool] = lambda _v: True,
    normalize: Callable[[str, float], float] = lambda _c, v: v,
    with_provenance: bool,
    conflicts: list[_StatementConflict] | None = None,
    fills: list[_LineFill] | None = None,
    skips: list[_LineSkip] | None = None,
    footing_notes: list[_FootingNote] | None = None,
) -> tuple[dict[str, float], dict[str, SourceField]]:
    """Each canonical from the first statement, in fill order, that carries it.

    Fill order (W5, decided): the primary statement (the chosen statement of
    the Year-1 basis period, :func:`_choose_period_statements`) supplies
    every line it carries; a line it lacks comes from another statement of
    the SAME period first; then from the MOST RECENT statement whose line
    covers twelve months (a full year or a trailing-twelve, however typed);
    a monthly / YTD slice is never annualised for a fill, and a statement
    whose period ends more than :data:`_FILL_MAX_AGE_YEARS` years before the
    Year-1 basis period never fills — the documented default is used. Every
    fill (``fills``) and every refused fill (``skips``) is reported so the
    caller can tell the analyst. Nothing is ever averaged.

    ``footing_notes`` (revenue loader): every statement that supplies Year-1
    revenue lines and FAILS its own footing (:func:`_revenue_footing`).
    """
    ranked = _rank_pnl_shims(shims)
    basis_group, rest, found = _choose_period_statements(ranked)
    if conflicts is not None:
        conflicts.extend(found)
    if not basis_group:
        return {}, {}
    primary = basis_group[0]

    # The Year-1 basis period's end; an undated primary borrows the latest
    # dated period on the deal so the age limit still applies.
    dated = [
        st.recency for st in rest if st.recency and st.recency != CURRENT_PERIOD_SORTKEY
    ]
    basis_end = (
        primary.recency
        if primary.recency and primary.recency != CURRENT_PERIOD_SORTKEY
        else max(dated, default=0)
    )
    cutoff = basis_end - _FILL_MAX_AGE_YEARS * 10_000 if basis_end else None
    eligible: list[_Statement] = []
    refused: list[tuple[_Statement, str]] = []
    for st in rest:
        if not st.twelve:
            refused.append((st, "a monthly or year-to-date figure, which is never annualised"))
        elif cutoff is not None and st.recency != CURRENT_PERIOD_SORTKEY and st.recency < cutoff:
            refused.append(
                (st, "more than two years older than the Year-1 basis")
            )
        else:
            eligible.append(st)
    eligible.sort(key=lambda st: (-st.recency, st.rank))

    primary_label = _statement_label(primary.shim)
    primary_doc = primary.shim.get("document_id")
    actuals: dict[str, float] = {}
    provenance: dict[str, SourceField] = {}
    supplied: dict[int, set[str]] = {}
    for st in [*basis_group, *eligible]:
        lines = _resolve_statement_lines(
            st.fields, aliases, opposite_section=opposite_section, admit=admit
        )
        for canonical, (value, field) in lines.items():
            if canonical in actuals:
                continue
            if st is not primary and _is_sub_period_path(field.get("field_name") or ""):
                continue  # a slice of another statement never fills
            v = normalize(canonical, value)
            actuals[canonical] = v
            supplied.setdefault(st.rank, set()).add(canonical)
            if with_provenance:
                provenance[canonical] = _row_provenance(
                    canonical=canonical,
                    field=field,
                    value=v,
                    doc_type=st.doc_type,
                    document_id=st.shim.get("document_id"),
                    extraction_result_id=st.shim.get("extraction_result_id"),
                    as_of=st.shim.get("report_as_of"),
                )
            if fills is not None and st is not primary:
                same = st.period is not None and st.period == primary.period
                where = (
                    f"the same period, {st.period_words}"
                    if same
                    else f"a different period, {st.period_words}"
                )
                doc = st.shim.get("document_id")
                fills.append(
                    _LineFill(
                        canonical=canonical,
                        document_id=str(doc) if doc else None,
                        field_name=(field.get("field_name") or None),
                        detail=(
                            f"{_LINE_WORDS.get(canonical, canonical)} is not on "
                            f"{primary_label} ({primary.period_words}), the primary "
                            f"statement; it is read from {_statement_label(st.shim)} "
                            f"({where})."
                        ),
                        primary_document_id=str(primary_doc) if primary_doc else None,
                        primary_label=f"{primary_label} ({primary.period_words})",
                        source_label=_statement_label(st.shim),
                        where=where,
                    )
                )

    if skips is not None:
        missing: dict[str, list[str]] = {}
        for st, reason in refused:
            lines = _resolve_statement_lines(
                st.fields, aliases, opposite_section=opposite_section, admit=admit
            )
            for canonical in lines:
                if canonical not in actuals:
                    missing.setdefault(canonical, []).append(
                        f"{_statement_label(st.shim)} ({st.period_words}) carries it but is {reason}"
                    )
        for canonical, why in missing.items():
            skips.append(
                _LineSkip(
                    canonical=canonical,
                    detail=(
                        f"{_LINE_WORDS.get(canonical, canonical)} is not on "
                        f"{primary_label} ({primary.period_words}), the primary "
                        f"statement; {'; '.join(why)}, so the platform default is used."
                    ),
                    primary_name=primary_label,
                    why="; ".join(why),
                )
            )

    if footing_notes is not None:
        for st in [*basis_group, *eligible]:
            revenue = supplied.get(st.rank, set()) & set(_FOOTING_REVENUE_LINES)
            if not revenue:
                continue
            footing = _revenue_footing(st.fields, st.doc_type)
            if footing.status == "fails":
                doc = st.shim.get("document_id")
                footing_notes.append(
                    _FootingNote(
                        document_id=str(doc) if doc else None,
                        canonicals=frozenset(supplied[st.rank]),
                        label=_statement_label(st.shim),
                        why=footing.why,
                    )
                )
    return actuals, provenance



def _normalize_revenue_line(canonical: str, value: float) -> float:
    if canonical == "occupancy":
        # Extractors emit either a 0..1 ratio or a percent.
        if value > 1.0:
            value = value / 100.0
        return max(0.0, min(0.99, value))
    return value


async def _load_t12_revenue_actuals(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    with_provenance: bool = False,
    conflicts: list[_StatementConflict] | None = None,
    fills: list[_LineFill] | None = None,
    skips: list[_LineSkip] | None = None,
    footing_notes: list[_FootingNote] | None = None,
) -> dict[str, float] | tuple[dict[str, float], dict[str, SourceField]]:
    """Read Year-1 occupancy / ADR / RevPAR and revenue lines off the deal's
    primary financial statement.

    Returns ``{}`` (no overrides — the key keeps its labelled default)
    when no T-12 has been extracted. A read failure propagates.

    Occupancy is normalized to a 0..1 fraction (extractors sometimes emit
    it as a percent like ``70.1`` and sometimes as a ratio like ``0.701``).

    Lines resolve exact-alias first, tail second, never by tail from a cost /
    expense section (:func:`_resolve_statement_lines`). Each period's lines
    come from ONE statement (:func:`_choose_period_statements`); a value is
    never a blend of two documents, so every canonical's provenance is the
    row it came off. ``conflicts`` (optional) collects the same-period
    disagreements the caller turns into analyst notices.

    Phase 2.1 — ``with_provenance=True`` returns
    ``(actuals, {canonical: SourceField})``; the plain call returns the same
    values.
    """
    shims = await _read_pnl_shims(session, deal_id=deal_id, tenant_id=tenant_id)
    actuals, provenance = _year_one_revenue_lines(
        shims,
        with_provenance=with_provenance,
        conflicts=conflicts,
        fills=fills,
        skips=skips,
        footing_notes=footing_notes,
    )
    return (actuals, provenance) if with_provenance else actuals


def _year_one_revenue_lines(
    shims: list[dict[str, Any]], **kw: Any
) -> tuple[dict[str, float], dict[str, SourceField]]:
    """The Year-1 revenue lines exactly as the revenue loader reads them —
    the one definition both the loader and :func:`year_one_actual_lines`
    (variance / IC memo / dossier actuals) call."""
    kw.setdefault("with_provenance", False)
    return _year_one_lines(
        shims,
        _T12_REVENUE_FIELD_ALIASES,
        opposite_section=_is_cost_section,
        normalize=_normalize_revenue_line,
        **kw,
    )


def _year_one_expense_lines(
    shims: list[dict[str, Any]], **kw: Any
) -> tuple[dict[str, float], dict[str, SourceField]]:
    """The Year-1 expense lines exactly as the expense loader reads them."""
    kw.setdefault("with_provenance", False)
    return _year_one_lines(
        shims,
        _T12_EXPENSE_FIELD_ALIASES,
        opposite_section=_is_revenue_section,
        # Zero-leak guard (Eshan's NOI bug): every real hotel has admin &
        # general, sales & marketing, utilities, property ops, mgmt fee, FF&E
        # reserve, fixed charges. The extractor emits 0.0 when it can't find
        # the line; honoring that zero wrote it into the projection P&L and
        # NOI collapsed to ~100% of revenue. Non-positive lines never claim a
        # canonical, so the USALI ratio fallback supplies the missing line.
        admit=lambda v: v > 0.0,
        **kw,
    )


async def _load_t12_expense_actuals(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    with_provenance: bool = False,
    fills: list[_LineFill] | None = None,
    skips: list[_LineSkip] | None = None,
) -> dict[str, float] | tuple[dict[str, float], dict[str, SourceField]]:
    """Read Year-1 expense actuals off the deal's primary financial statement.

    Returns ``{}`` (no overrides — engine falls back to USALI ratios) when
    no T-12 has been extracted. A read failure propagates.

    Same rules as :func:`_load_t12_revenue_actuals` — exact alias first, no
    tail match through a revenue section, one statement per period (the
    same statement the revenue loader keeps, so revenue and expenses share a
    basis) — plus the zero-leak guard below.

    Phase 2.1 — ``with_provenance=True`` returns
    ``(actuals, {canonical: SourceField})``; the plain call returns the same
    values.
    """
    shims = await _read_pnl_shims(session, deal_id=deal_id, tenant_id=tenant_id)
    actuals, provenance = _year_one_expense_lines(
        shims,
        with_provenance=with_provenance,
        fills=fills,
        skips=skips,
    )
    return (actuals, provenance) if with_provenance else actuals


# Map extracted OM field paths onto the canonical capital-side keys the
# capital engine recognizes. The Extractor agent emits OM fields under
# the ``broker_proforma.*``, ``asking_price.*``, ``in_place_debt.*`` and
# ``property_overview.*`` roots (see apps/worker/app/agents/extractor.py
# SYSTEM_PROMPT). Both the dotted root paths and the bare last-segment
# aliases are accepted so partial extractions still flow through.
# Externalized to extraction/field_catalog.yaml.
_OM_CAPITAL_FIELD_ALIASES: dict[str, str] = _CATALOG_OM_CAPITAL_FIELD_ALIASES


# Map extracted OM field paths onto the canonical debt-side keys the
# debt engine recognizes. ``in_place_debt.*`` carries the broker's quote
# of the seller's existing financing; we let it override the LTV-derived
# default loan amount when the broker publishes a hard balance.
# Externalized to extraction/field_catalog.yaml.
_OM_DEBT_FIELD_ALIASES: dict[str, str] = _CATALOG_OM_DEBT_FIELD_ALIASES


# Canonical keys whose extracted value lands in the assumption dict as a
# 0..1 fraction. Extractors emit either a 0..1 ratio or a 0..100 percent;
# we normalize defensively (mirrors the T-12 occupancy normalization).
# Externalized to extraction/field_catalog.yaml (percentage_keys).
_OM_PERCENTAGE_KEYS: frozenset[str] = _CATALOG_OM_PERCENTAGE_KEYS


def _normalize_override_shape(raw: dict[str, Any]) -> dict[str, Any]:
    """Flatten both legacy and structured override shapes to ``{path: value}``.

    Roadmap item #6 (June 2026 call). Two shapes coexist:

    * Legacy (pre-2026-06): ``{"property_overview.year_built": 2005}``
    * Structured (2026-06+): ``{"property_overview.year_built": {
        "value": 2005, "note": "Major facade refresh per OM",
        "overridden_by": "user:alice", "overridden_at": "..."}}``

    Engines only need the scalar; the note + audit fields are surfaced
    by the deal-row response shape and the IC memo's underwriting
    section. Normalize here so ``_apply_overrides`` stays simple.
    """
    out: dict[str, Any] = {}
    for path, val in raw.items():
        if isinstance(val, dict) and "value" in val:
            out[path] = val["value"]
        else:
            out[path] = val
    return out


async def _load_scenario_overrides(
    session: AsyncSession,
    *,
    scenario_id: str,
    tenant_id: str,
) -> dict[str, Any]:
    """Read a scenario's overrides as a flat ``{field_path: value}`` map.

    Wave 3 W3.2. Scenarios store overrides as a JSONB array of
    ``{field_path, value, source}`` objects (see
    :class:`apps.worker.app.api.scenarios.ScenarioOverrideBody`); we
    flatten here so the engine input loader's existing override-routing
    loop accepts the same shape it already understands.

    Returns ``{}`` for a missing row or an empty / NULL column. A DB error
    propagates and a malformed payload raises ``ValueError`` — the caller
    (the run) reports a ``load_error``; the scenario is never silently run
    as the Base case (D3, 2026-10-30).
    """
    row = (
        await session.execute(
            # tenant-scope predicate required by tenant_middleware
            text(
                "SELECT overrides FROM scenarios "
                "WHERE id = :id AND tenant_id = :tenant"
            ),
            {"id": scenario_id, "tenant": str(tenant_id)},
        )
    ).first()
    if row is None:
        return {}
    raw = row._mapping.get("overrides")
    if raw is None:
        return {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"scenarios.overrides on scenario {scenario_id} is not valid JSON: {exc}"
            ) from exc
    if not isinstance(raw, list):
        raise ValueError(
            f"scenarios.overrides on scenario {scenario_id} is not a JSON array "
            f"(got {type(raw).__name__})"
        )
    out: dict[str, Any] = {}
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        path = entry.get("field_path")
        if not isinstance(path, str) or not path:
            continue
        out[path] = entry.get("value")
    return out


async def _load_deal_overrides_raw(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
) -> dict[str, Any]:
    """Read the deal's ``field_overrides`` JSONB column AS STORED.

    Entries are either a primitive (legacy) or the structured
    ``{value, note, overridden_by, overridden_at}`` record — see
    ``_normalize_override_shape``. Returns ``{}`` for a missing row or a NULL
    column. A DB error propagates and a malformed blob raises ``ValueError``
    — the run reports a ``load_error`` rather than running the Base case
    with the analyst's overrides silently dropped (D3, 2026-10-30). Callers
    that only need the scalars use :func:`_load_deal_overrides`; the engine
    input loader reads this raw shape so the ``note`` survives (FON-61).
    """
    row = (
        await session.execute(
            text(
                # tenant-scope predicate required by tenant_middleware
                "SELECT field_overrides FROM deals "
                "WHERE id = :id AND tenant_id = :tenant"
            ),
            {"id": deal_id, "tenant": tenant_id},
        )
    ).first()
    if row is None:
        return {}
    raw = row._mapping.get("field_overrides")
    if raw is None:
        return {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"deals.field_overrides on deal {deal_id} is not valid JSON: {exc}"
            ) from exc
    if not isinstance(raw, dict):
        raise ValueError(
            f"deals.field_overrides on deal {deal_id} is not a JSON object "
            f"(got {type(raw).__name__})"
        )
    return raw


async def _load_deal_overrides(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
) -> dict[str, Any]:
    """Read the deal's `field_overrides` JSONB column.

    Returns ``{}`` for a missing row; a read failure or a malformed blob
    raises (see :func:`_load_deal_overrides_raw`). The column is keyed by canonical
    extractor field path (e.g. ``property_overview.year_built``) →
    primitive value. See ``_normalize_override_shape`` for the legacy /
    structured shape handling.
    """
    return _normalize_override_shape(
        await _load_deal_overrides_raw(
            session, deal_id=deal_id, tenant_id=tenant_id
        )
    )


def _override_notes(raw: dict[str, Any]) -> dict[str, str]:
    """``{path: note}`` for the structured override entries carrying a
    non-empty note (legacy scalar entries have none)."""
    out: dict[str, str] = {}
    for path, val in raw.items():
        if isinstance(val, dict):
            note = val.get("note")
            if isinstance(note, str) and note.strip():
                out[path] = note
    return out


def _apply_overrides(
    actuals: dict[str, float],
    overrides: Mapping[str, Any],
    aliases: Mapping[str, str],
    *,
    percentage_keys: frozenset[str] = frozenset(),
) -> None:
    """Layer per-field overrides on top of extracted actuals in-place.

    Each override key is run through the same alias map the extracted
    loader uses, so an analyst editing ``property_overview.year_built``
    on the Overview lands on the same canonical key the engine reads.
    Non-numeric overrides are dropped silently — only the descriptive
    OM fields are editable from the UI today.
    """
    for path, value in overrides.items():
        if not isinstance(value, (int, float)):
            continue
        name = (path or "").strip().lower()
        canonical = aliases.get(name)
        if canonical is None:
            tail = name.rsplit(".", 1)[-1] if "." in name else name
            canonical = aliases.get(tail)
        if canonical is None:
            continue
        v = float(value)
        if canonical in percentage_keys and v > 1.0:
            v = v / 100.0
        actuals[canonical] = v


async def _load_partnership_terms(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
) -> tuple[dict[str, float], dict[int, dict[str, float]]]:
    """FON-66 Slice B — read partnership/JV terms off the deal's most recent
    PARTNERSHIP-classified document.

    Returns ``(scalars, waterfall)`` where ``scalars`` carries any of
    ``gp_equity_pct`` / ``lp_equity_pct`` / ``pref_rate`` and ``waterfall`` maps
    tier index → ``{hurdle_rate, gp_split, lp_split}`` (the same shape
    ``_build_partnership_waterfall`` already overlays). Empty when no partnership
    document has been extracted — the engine then falls back to the
    benchmark seed. A read failure propagates.
    """
    scalars: dict[str, float] = {}
    waterfall: dict[int, dict[str, float]] = {}
    rows = await session.execute(
        text(
            """
            SELECT er.fields
              FROM extraction_results er
              JOIN documents d ON d.id = er.document_id
             WHERE er.deal_id = :deal
               AND er.tenant_id = :tenant
               AND d.tenant_id = :tenant
               AND d.doc_type = 'PARTNERSHIP'
             ORDER BY er.created_at DESC
            """
        ),
        {"deal": deal_id, "tenant": tenant_id},
    )

    _SCALAR_FIELDS = {
        "partnership.gp_equity_pct": "gp_equity_pct",
        "partnership.lp_equity_pct": "lp_equity_pct",
        "partnership.pref_rate": "pref_rate",
    }
    # Most-recent extraction wins; don't let an older doc overwrite it.
    for r in rows.fetchall():
        raw_fields = r._mapping["fields"]
        if isinstance(raw_fields, str):
            try:
                raw_fields = json.loads(raw_fields)
            except (json.JSONDecodeError, TypeError):
                continue
        if not isinstance(raw_fields, list):
            continue
        for f in raw_fields:
            if not isinstance(f, dict):
                continue
            name = (f.get("field_name") or "").strip().lower()
            value = f.get("value")
            if not name or not isinstance(value, (int, float)):
                continue
            if name in _SCALAR_FIELDS:
                scalars.setdefault(_SCALAR_FIELDS[name], float(value))
                continue
            parsed = _parse_partnership_override_path(name)
            if parsed is not None:
                idx, field = parsed
                waterfall.setdefault(idx, {}).setdefault(field, float(value))
        if scalars or waterfall:
            break  # newest document with terms wins
    return scalars, waterfall


async def _load_om_capital_actuals(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    with_provenance: bool = False,
    pre_override: dict[str, float] | None = None,
) -> dict[str, float] | tuple[dict[str, float], dict[str, SourceField]]:
    """Read capital-side broker numbers off the deal's most recent OM.

    Returns ``{}`` (no overrides — the key keeps its labelled default)
    when no OM has been extracted. A read failure propagates.

    Percentage-style keys (``entry_cap_rate``) are normalized from a
    ``0..100`` percent to a ``0..1`` fraction when the broker emitted the
    raw percent.

    Phase 2.1 — ``with_provenance=True`` returns
    ``(actuals, {canonical: SourceField})``. A key an ANALYST override
    replaced carries NO source field: the number no longer comes off a
    document, and claiming otherwise would mis-badge the override.
    """
    as_of_expr = await _report_as_of_expr(session) if with_provenance else _NO_AS_OF_COLS
    rows = await session.execute(
        text(
            # tenant-scope predicate required by tenant_middleware
            f"""
            SELECT er.fields, d.doc_type,
                   er.id AS extraction_result_id, er.document_id,
                   {as_of_expr}
              FROM extraction_results er
              JOIN documents d ON d.id = er.document_id
             WHERE er.deal_id = :deal
               AND er.tenant_id = :tenant
               AND d.tenant_id = :tenant
               AND d.doc_type = 'OM'
             ORDER BY er.created_at DESC
            """  # as_of_expr is a fixed column literal, never user input
        ),
        {"deal": deal_id, "tenant": tenant_id},
    )

    actuals: dict[str, float] = {}
    provenance: dict[str, SourceField] = {}
    for r in rows.fetchall():
        m = r._mapping
        raw_fields = m["fields"]
        if isinstance(raw_fields, str):
            try:
                raw_fields = json.loads(raw_fields)
            except (json.JSONDecodeError, TypeError):
                continue
        if not isinstance(raw_fields, list):
            continue
        for f in raw_fields:
            if not isinstance(f, dict):
                continue
            name = (f.get("field_name") or "").strip().lower()
            value = f.get("value")
            if not name or not isinstance(value, (int, float)):
                continue
            canonical = _OM_CAPITAL_FIELD_ALIASES.get(name)
            if canonical is None:
                tail = name.rsplit(".", 1)[-1] if "." in name else name
                canonical = _OM_CAPITAL_FIELD_ALIASES.get(tail)
            if canonical is None or canonical in actuals:
                continue
            v = float(value)
            if canonical in _OM_PERCENTAGE_KEYS and v > 1.0:
                v = v / 100.0
            actuals[canonical] = v
            if with_provenance:
                provenance[canonical] = _row_provenance(
                    canonical=canonical,
                    field=f,
                    value=v,
                    doc_type=m.get("doc_type") or "OM",
                    document_id=m.get("document_id"),
                    extraction_result_id=m.get("extraction_result_id"),
                    as_of=m.get("report_as_of"),
                )
    # Analyst overrides win over extracted broker numbers.
    overrides = await _load_deal_overrides(
        session, deal_id=deal_id, tenant_id=tenant_id
    )
    before = dict(actuals) if with_provenance else None
    if pre_override is not None:
        # FON-63 — what the OM said BEFORE the analyst override landed. The
        # runner compares an override against this, never against the value
        # the override itself put on ``base``.
        pre_override.update(actuals)
    _apply_overrides(
        actuals,
        overrides,
        _OM_CAPITAL_FIELD_ALIASES,
        percentage_keys=_OM_PERCENTAGE_KEYS,
    )
    if with_provenance and before is not None:
        for key, v in actuals.items():
            if key not in before or before[key] != v:
                provenance.pop(key, None)
        return actuals, provenance
    return actuals


async def _load_om_transaction_comps_cap_rate(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    with_provenance: bool = False,
    as_of: date | None = None,
) -> float | None | tuple[float | None, SourceField | None, ReasonCode | None]:
    """Derive a median exit-cap-rate anchor from OM transaction comps.

    The Extractor emits ``comparable_sales.<n>.*`` / ``transaction_comps.<n>.*``
    per broker-published comp. The comps come from the same
    :func:`_load_comp_transactions` and
    :func:`app.engines.comp_sales.select_comps` as the Comparable Sales tab
    (analyst exclusions, five-year lookback), and the value is
    :func:`app.engines.comp_sales.exit_cap_from_comps` — the ONE exit-cap
    derivation (C12): comps outside the plausible band are dropped and, with
    at least ``EXIT_CAP_MIN_COMPS`` left, their median is the exit cap
    (badged ``om_comps``). Eshan's QA #5: "OM exit-cap
    median wired up to market.py but never reaches ModelAssumptions."

    Returns the median as a 0..1 fraction (extractor may emit either),
    or ``None`` when too few plausible comps are extracted (the key then
    keeps its labelled seed default).

    Phase 2.1
    ---------
    ``with_provenance=True`` returns ``(value, SourceField | None, reason)``.
    An ODD comp count means the median IS one extracted row, so the source
    field names it exactly; an EVEN count averages two rows and gets a
    derived record (no ``field_name``).

    ``as_of`` (the deal's underwriting date) drops every OM whose
    ``documents.report_as_of`` is strictly LATER — a comp table published
    after the underwriting date was not knowable then. When that leaves no
    OM at all the reason is ``not_knowable_as_of``; when the OMs carry no
    ``report_as_of`` the value LOADS as today and the reason is
    ``as_of_unknown`` — a flag, never a refusal. ``as_of=None`` (no
    underwriting date on the deal) is exactly today's behaviour.
    """
    from app.engines.comp_sales import COMP_LOOKBACK_YEARS, select_comps

    # Review fix (C12) — the ONE comp load and the ONE selection the
    # Comparable Sales tab uses: both OM comp namespaces, the as-of gate, the
    # analyst's excluded comps and the five-year lookback (measured from the
    # underwriting as-of date, else today — the tab's anchor), then the one
    # derivation. The tab's median and this exit cap cannot disagree.
    transactions, info = await _load_comp_transactions(
        session, deal_id=deal_id, tenant_id=tenant_id, as_of=as_of, with_rows=True
    )
    overrides = await _load_deal_overrides(
        session, deal_id=deal_id, tenant_id=tenant_id
    )
    anchor, anchor_source = comp_lookback_anchor(as_of, info)
    anchor_extra = (
        ("lookback_anchor", anchor.isoformat()),
        ("lookback_anchor_source", anchor_source),
    )
    selection = select_comps(
        transactions,
        today=anchor,
        lookback_years=COMP_LOOKBACK_YEARS,
        exclude_transaction_ids=_comp_exclude_ids(overrides),
    )

    def _wrap(
        value: float | None,
        prov: SourceField | None,
        reason: ReasonCode | None,
    ) -> Any:
        return (value, prov, reason) if with_provenance else value

    derivation = exit_cap_from_comps(selection.qualifying, lambda t: t.cap_rate_pct)
    if derivation.value is None:
        if info.gated_count and not derivation.plausible:
            return _wrap(None, None, ReasonCode.NOT_KNOWABLE_AS_OF)
        if not info.saw_any_om:
            return _wrap(None, None, ReasonCode.NO_DOCUMENT)
        return _wrap(None, None, ReasonCode.NO_SOURCE)

    unknown = (
        ReasonCode.AS_OF_UNKNOWN
        if (as_of is not None and not info.any_known_as_of)
        else None
    )
    v = derivation.value
    if not with_provenance:
        return v
    if len(derivation.median_items) == 1:
        row = info.cap_rows.get(derivation.median_items[0].transaction_id or "")
        if row is not None:
            f, m = row
            return _wrap(
                v,
                dataclasses.replace(
                    _row_provenance(
                        canonical="exit_cap_rate",
                        field=f,
                        value=v,
                        doc_type="OM",
                        document_id=m.get("document_id"),
                        extraction_result_id=m.get("extraction_result_id"),
                        as_of=m.get("report_as_of"),
                    ),
                    extra=anchor_extra,
                ),
                unknown,
            )
    # An even count averages two comps (or the row is unknown): a derived
    # record naming the document, no single field.
    lo_row = info.cap_rows.get(derivation.median_items[0].transaction_id or "")
    lo_m = lo_row[1] if lo_row is not None else {}
    return _wrap(
        v,
        dataclasses.replace(
            _derived_provenance(
                concept="exit_cap_rate",
                value=v,
                doc_type="OM",
                basis="broker",
                document_id=lo_m.get("document_id"),
                extraction_result_id=lo_m.get("extraction_result_id"),
                as_of=lo_m.get("report_as_of"),
            ),
            extra=anchor_extra,
        ),
        unknown,
    )


@dataclass
class _CompRowInfo:
    """What the exit-cap loader needs beyond the comps themselves: the
    extraction row behind each comp's cap rate (for provenance) and the
    as-of gate's bookkeeping (for the reason codes)."""

    cap_rows: dict[str, tuple[dict[str, Any], Any]]
    saw_any_om: bool = False
    gated_count: int = 0
    any_known_as_of: bool = False
    #: ``report_as_of`` of every admitted OM (the comp tables' own dates).
    report_dates: list[date] = dataclasses.field(default_factory=list)


#: Where the comp lookback window is measured from (most specific first).
LOOKBACK_ANCHOR_UNDERWRITING = "underwriting_as_of"
LOOKBACK_ANCHOR_COMP_REPORT = "comp_report_as_of"
LOOKBACK_ANCHOR_RUN_DATE = "run_date"
#: Loader metadata key: ``{"date": ISO, "source": <anchor label>}`` of the
#: comp lookback behind the exit cap; carried onto the returns engine input.
EXIT_CAP_LOOKBACK_KEY = "__exit_cap_lookback__"


def comp_lookback_anchor(as_of: date | None, info: _CompRowInfo) -> tuple[date, str]:
    """The date the five-year comp lookback is measured from, and why: the
    deal's underwriting as-of when set; else the comp table's own date (the
    latest ``report_as_of`` of the OMs the comps came off); today only when
    neither exists. Shared by the comp tab and the model's exit cap."""
    if as_of is not None:
        return as_of, LOOKBACK_ANCHOR_UNDERWRITING
    if info.report_dates:
        return max(info.report_dates), LOOKBACK_ANCHOR_COMP_REPORT
    return date.today(), LOOKBACK_ANCHOR_RUN_DATE


async def _load_comp_transactions(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    as_of: date | None = None,
    with_rows: bool = False,
) -> Any:
    """Build the list of ``CompTransaction`` rows for a deal.

    Reads OM extraction results and assembles per-comp records keyed
    on the row's 1-based index. Reads BOTH the rich ``comparable_sales.<n>.*``
    namespace (Wave 3 W3.1) and the legacy ``transaction_comps.<n>.*``
    namespace (pre-W3.1) — both produce a ``CompTransaction``. When a
    comp appears under both namespaces, the richer ``comparable_sales.*``
    fields win.

    Returns an empty list for deals with no OM extraction (the engine
    then reports
    ``coverage_quality="low"`` with no derivation).

    Review fix (C12) — this is the ONE comp load behind both the Comparable
    Sales tab and the model's exit cap. ``as_of`` (the deal's underwriting
    date) drops every OM dated strictly after it — a comp table published
    later was not knowable then. ``with_rows=True`` returns
    ``(transactions, _CompRowInfo)`` for the exit-cap provenance.
    """
    from fondok_schemas.comp_sales import CompTransaction

    as_of_expr = (
        await _report_as_of_expr(session)
        if (as_of is not None or with_rows)
        else _NO_AS_OF_COLS
    )
    rows = await session.execute(
        text(
            # tenant-scope predicate required by tenant_middleware
            f"""
            SELECT er.fields, er.document_id,
                   er.id AS extraction_result_id,
                   {as_of_expr}
              FROM extraction_results er
              JOIN documents d ON d.id = er.document_id
             WHERE er.deal_id = :deal
               AND er.tenant_id = :tenant
               AND d.tenant_id = :tenant
               AND d.doc_type = 'OM'
             ORDER BY er.created_at DESC
            """  # as_of_expr is a fixed column literal, never user input
        ),
        {"deal": deal_id, "tenant": tenant_id},
    )
    info = _CompRowInfo(cap_rows={})

    # Each comp is keyed by (document_id, index) so two OMs uploaded
    # for the same deal don't collide on comp #1. ``slot`` is a dict
    # the schema fields land into; we convert to ``CompTransaction``
    # at the end.
    comps: dict[tuple[str, int], dict[str, Any]] = {}

    for r in rows.fetchall():
        m = r._mapping
        info.saw_any_om = True
        if _as_of_date(m.get("report_as_of")) is not None:
            info.any_known_as_of = True
        if _is_after_as_of(m.get("report_as_of"), m.get("report_as_of_precision"), as_of):
            info.gated_count += 1
            continue
        _report_date = _as_of_date(m.get("report_as_of"))
        if _report_date is not None:
            info.report_dates.append(_report_date)
        raw_fields = m["fields"]
        doc_id = str(m.get("document_id") or "")
        if isinstance(raw_fields, str):
            try:
                raw_fields = json.loads(raw_fields)
            except (json.JSONDecodeError, TypeError):
                continue
        if not isinstance(raw_fields, list):
            continue
        for f in raw_fields:
            if not isinstance(f, dict):
                continue
            name = (f.get("field_name") or "").strip().lower()
            value = f.get("value")
            page = f.get("page_number") if isinstance(f.get("page_number"), int) else None

            # Match both namespaces. Skip anything that isn't structured
            # as ``<prefix>.<index>.<field>``.
            prefix: str
            if name.startswith("comparable_sales."):
                prefix = "comparable_sales"
            elif name.startswith("transaction_comps."):
                prefix = "transaction_comps"
            else:
                continue
            parts = name.split(".", 2)
            if len(parts) != 3:
                continue
            try:
                idx = int(parts[1])
            except (TypeError, ValueError):
                continue
            field = parts[2]

            key = (doc_id, idx)
            slot = comps.setdefault(key, {
                "_doc_id": doc_id,
                "_idx": idx,
                "_page": page,
                "_namespace_priority": 0,
            })
            # Track namespace priority. ``comparable_sales`` (priority 1)
            # wins over ``transaction_comps`` (priority 0) when both
            # produce the same field.
            ns_priority = 1 if prefix == "comparable_sales" else 0

            # Field aliasing: the legacy namespace uses ``name`` /
            # ``market`` / ``sale_date`` / ``buyer_name`` / ``buyer_type``;
            # the new namespace uses ``property_name`` / ``city`` /
            # ``state`` / ``brand_family`` / ``flag`` / ``chain_scale`` /
            # ``note``. Reconcile here.
            field_canonical = {
                # legacy → new
                "name": "property_name",
                "market": "city",
                "sale_date": "sale_date",
                "keys": "keys",
                "sale_price_usd": "sale_price_usd",
                "price_per_key_usd": "sale_price_per_key_usd",
                "sale_price_per_key_usd": "sale_price_per_key_usd",
                "cap_rate_pct": "cap_rate_pct",
                "cap_rate": "cap_rate_pct",
                # new namespace fields pass through
                "property_name": "property_name",
                "city": "city",
                "state": "state",
                "noi_usd": "noi_usd",
                "chain_scale": "chain_scale",
                "brand_family": "brand_family",
                "flag": "flag",
                "note": "note",
                # FON-72 — buyer / seller (design comps table columns).
                "buyer": "buyer",
                "buyer_name": "buyer",
                "purchaser": "buyer",
                "seller": "seller",
                "seller_name": "seller",
                "vendor": "seller",
            }.get(field)
            if field_canonical is None:
                continue

            # Apply priority: only overwrite if the incoming row's
            # namespace is at least as authoritative.
            if (
                field_canonical in slot
                and slot.get("_namespace_priority", 0) > ns_priority
            ):
                continue

            # Type coerce per-field.
            if field_canonical in (
                "keys",
            ):
                try:
                    slot[field_canonical] = int(value)
                except (TypeError, ValueError):
                    continue
            elif field_canonical in (
                "sale_price_usd",
                "sale_price_per_key_usd",
                "noi_usd",
                "cap_rate_pct",
            ):
                try:
                    fv = float(value)
                except (TypeError, ValueError):
                    continue
                # cap_rate_pct: tolerate 0..1 fractions from the legacy
                # extractor (transaction_comps.<n>.cap_rate).
                if field_canonical == "cap_rate_pct" and 0 < fv <= 1.0:
                    fv = fv * 100.0
                slot[field_canonical] = fv
                if field_canonical == "cap_rate_pct":
                    # The row behind this comp's cap rate (provenance).
                    slot["_cap_row"] = (f, m)
            elif field_canonical == "sale_date":
                if isinstance(value, str):
                    try:
                        from datetime import date as _date

                        slot[field_canonical] = _date.fromisoformat(value[:10])
                    except (ValueError, TypeError):
                        continue
            else:
                # All other fields are str | None on the schema.
                if value is None:
                    continue
                slot[field_canonical] = str(value)
            slot["_namespace_priority"] = ns_priority
            if page is not None and slot.get("_page") is None:
                slot["_page"] = page

    out: list[Any] = []
    for (doc_id, idx), slot in comps.items():
        # transaction_id is a stable per-deal identifier — the analyst
        # exclude-list keys off this. Use ``<doc-tail>:<idx>`` so two
        # OMs uploaded for the same deal don't collide.
        doc_tail = (doc_id or "doc")[:8] or "doc"
        transaction_id = f"{doc_tail}:{idx}"
        if "_cap_row" in slot:
            info.cap_rows[transaction_id] = slot["_cap_row"]
        try:
            out.append(
                CompTransaction(
                    property_name=slot.get("property_name"),
                    city=slot.get("city"),
                    state=slot.get("state"),
                    sale_date=slot.get("sale_date"),
                    keys=slot.get("keys"),
                    sale_price_usd=slot.get("sale_price_usd"),
                    sale_price_per_key_usd=slot.get("sale_price_per_key_usd"),
                    noi_usd=slot.get("noi_usd"),
                    cap_rate_pct=slot.get("cap_rate_pct"),
                    chain_scale=slot.get("chain_scale"),
                    brand_family=slot.get("brand_family"),
                    flag=slot.get("flag"),
                    buyer=slot.get("buyer"),
                    seller=slot.get("seller"),
                    source_document_id=doc_id or "",
                    source_page_number=slot.get("_page"),
                    note=slot.get("note"),
                    transaction_id=transaction_id,
                )
            )
        except Exception:  # noqa: BLE001 - silent skip malformed rows
            logger.warning(
                "comp_sales: skipping malformed extracted comp idx=%s doc=%s",
                idx,
                doc_id,
            )
            continue
    # Sort by sale_date desc with no-date rows last — keeps the table
    # view stable across runs.
    out.sort(
        key=lambda t: (
            t.sale_date is None,
            -(t.sale_date.toordinal() if t.sale_date else 0),
        )
    )
    return (out, info) if with_rows else out


def _comp_exclude_ids(overrides: Mapping[str, Any]) -> list[str]:
    """The analyst's comp exclude list (``comp_sales.exclude_transaction_ids``
    — a list, or the JSON-array string the OverridePanel writes)."""
    raw = overrides.get("comp_sales.exclude_transaction_ids")
    if isinstance(raw, list):
        return [str(x) for x in raw if x is not None]
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return []
        if isinstance(parsed, list):
            return [str(x) for x in parsed if x is not None]
    return []


async def _build_comp_sales_set(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    subject_market: str | None = None,
    subject_chain_scale: str | None = None,
    lookback_years: int = 5,
) -> Any:
    """Run the comp-sales engine for a deal, end-to-end.

    Reads comp transactions from extraction, layers analyst overrides
    (exclude list + manual cap rate pin) on top, and returns the
    ``CompSalesSet`` Pydantic model. The API endpoint hands it back to
    the web UI as-is.

    When a ``derived_cap_rate_override`` is pinned, both the median +
    weighted derivations are recomputed normally — the override stays
    on the side as a "pinned" indicator the UI surfaces; the engine
    runner is responsible for actually wiring the pinned number to
    ``exit_cap_rate``.

    Phase 2.1 — when the deal carries an explicit ``underwriting_as_of``
    override it becomes the engine's ``today`` anchor, so the 5-year
    lookback window and the recency weights are measured from the
    underwriting date rather than from the wall clock. (``acquisition_close_date``
    is NOT read here — see ``_underwriting_as_of_from``.) This is an INPUT
    change: ``build_comp_set``
    already takes ``today`` and defaults it to ``date.today()``, which is
    exactly what a deal with no as-of date still gets.
    """
    from app.engines.comp_sales import build_comp_set

    overrides = await _load_deal_overrides(
        session, deal_id=deal_id, tenant_id=tenant_id
    )
    # The same comp load (and as-of gate) and the same lookback anchor as
    # the model's exit cap.
    as_of = _underwriting_as_of_from(overrides)
    transactions, info = await _load_comp_transactions(
        session, deal_id=deal_id, tenant_id=tenant_id, as_of=as_of, with_rows=True,
    )
    anchor, anchor_source = comp_lookback_anchor(as_of, info)
    exclude_ids = _comp_exclude_ids(overrides)

    comp_set = build_comp_set(
        deal_id=deal_id,
        transactions=transactions,
        subject_market=subject_market,
        subject_chain_scale=subject_chain_scale,
        lookback_years=lookback_years,
        exclude_transaction_ids=exclude_ids,
        today=anchor,
    )
    return comp_set.model_copy(
        update={
            "lookback_anchor": anchor,
            "lookback_anchor_source": anchor_source,
        }
    )


async def _load_om_debt_actuals(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    with_provenance: bool = False,
    pre_override: dict[str, float] | None = None,
) -> dict[str, float] | tuple[dict[str, float], dict[str, SourceField]]:
    """Read in-place debt terms off the deal's most recent OM extraction.

    Returns ``{}`` (no overrides — the key keeps its labelled default)
    when no OM has been extracted. A read failure propagates.

    Percentage-style keys (``interest_rate``, ``ltv``) are normalized
    from ``0..100`` percent to ``0..1`` fraction when the broker emitted
    the raw percent.

    Phase 2.1 — ``with_provenance=True`` returns
    ``(actuals, {canonical: SourceField})``; an analyst-overridden key
    carries no source field (see ``_load_om_capital_actuals``).
    """
    as_of_expr = await _report_as_of_expr(session) if with_provenance else _NO_AS_OF_COLS
    rows = await session.execute(
        text(
            # tenant-scope predicate required by tenant_middleware
            f"""
            SELECT er.fields, d.doc_type,
                   er.id AS extraction_result_id, er.document_id,
                   {as_of_expr}
              FROM extraction_results er
              JOIN documents d ON d.id = er.document_id
             WHERE er.deal_id = :deal
               AND er.tenant_id = :tenant
               AND d.tenant_id = :tenant
               AND d.doc_type = 'OM'
             ORDER BY er.created_at DESC
            """  # as_of_expr is a fixed column literal, never user input
        ),
        {"deal": deal_id, "tenant": tenant_id},
    )

    actuals: dict[str, float] = {}
    provenance: dict[str, SourceField] = {}
    for r in rows.fetchall():
        m = r._mapping
        raw_fields = m["fields"]
        if isinstance(raw_fields, str):
            try:
                raw_fields = json.loads(raw_fields)
            except (json.JSONDecodeError, TypeError):
                continue
        if not isinstance(raw_fields, list):
            continue
        for f in raw_fields:
            if not isinstance(f, dict):
                continue
            name = (f.get("field_name") or "").strip().lower()
            value = f.get("value")
            if not name or not isinstance(value, (int, float)):
                continue
            canonical = _OM_DEBT_FIELD_ALIASES.get(name)
            if canonical is None:
                tail = name.rsplit(".", 1)[-1] if "." in name else name
                canonical = _OM_DEBT_FIELD_ALIASES.get(tail)
            if canonical is None or canonical in actuals:
                continue
            v = float(value)
            if canonical in _OM_PERCENTAGE_KEYS and v > 1.0:
                v = v / 100.0
            actuals[canonical] = v
            if with_provenance:
                provenance[canonical] = _row_provenance(
                    canonical=canonical,
                    field=f,
                    value=v,
                    doc_type=m.get("doc_type") or "OM",
                    document_id=m.get("document_id"),
                    extraction_result_id=m.get("extraction_result_id"),
                    as_of=m.get("report_as_of"),
                )
    # Analyst overrides win over extracted broker numbers.
    overrides = await _load_deal_overrides(
        session, deal_id=deal_id, tenant_id=tenant_id
    )
    before = dict(actuals) if with_provenance else None
    if pre_override is not None:
        # FON-63 — see ``_load_om_capital_actuals``.
        pre_override.update(actuals)
    _apply_overrides(
        actuals,
        overrides,
        _OM_DEBT_FIELD_ALIASES,
        percentage_keys=_OM_PERCENTAGE_KEYS,
    )
    if with_provenance and before is not None:
        for key, v in actuals.items():
            if key not in before or before[key] != v:
                provenance.pop(key, None)
        return actuals, provenance
    return actuals


# ─────────────────── CBRE Horizons projection overrides ─────────────────


async def _load_cbre_horizons_overrides(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    with_provenance: bool = False,
    as_of: date | None = None,
) -> (
    dict[str, float]
    | tuple[dict[str, float], dict[str, SourceField], ReasonCode | None]
):
    """Read the deal's extracted CBRE Horizons report: the forecast-window
    ADR / RevPAR CAGRs, the ``cbre_year_1_*`` points and the long-run averages.

    FON-116 / FON-117 (topline v2): the LOADER takes only the ``long_run_avg_*``
    keys from here; the per-year growth and the market level reach the model
    through ``services.topline_growth`` / ``services.topline_benchmark``. The
    CAGRs remain for the broker-vs-market variance flags
    (``api.analysis``), a comparison display that never feeds an engine.

    Reads BOTH field-path conventions emitted by the extractor:

    * Legacy: ``cbre_horizons.year_<i>.{adr_usd,revpar_usd}`` where ``i``
      is the 1-indexed forecast year (older mock reports).
    * Real CBRE Hotel Horizons: ``cbre_horizons.segment_<scope>.<YYYY>.{adr_usd,revpar_usd}``
      where ``<scope>`` ∈ ``{all, upper_priced, mid_priced, lower_priced}``
      and ``<YYYY>`` is the calendar year. We use ``segment_all`` as the
      anchor today; positioning-based segment selection is a follow-up.

    CAGR is computed over the FORECAST window — for the segment paths we
    keep only years strictly greater than the most recent historical
    year (forecast period) so backward-looking history doesn't pollute
    the growth rate.

    Also surfaces ``long_run_avg_revpar_growth`` (the next-4-quarters
    Long Run Average block) for use by the broker-vs-market variance
    flag — broker projections that exceed the long-run average by more
    than 2 percentage points warrant a warning.

    Returns ``{}`` on missing data or when neither path yields a
    valid CAGR.

    Phase 2.1
    ---------
    ``with_provenance=True`` returns ``(overrides, source_fields, reason)``.
    The three ``long_run_avg_*`` keys and the two ``cbre_year_1_*`` anchors
    each come off ONE extraction row and name it exactly; ``adr_growth`` /
    ``revpar_growth`` are CAGRs over a curve, so they get a derived record
    (document identity, no ``field_name``).

    ``as_of`` drops every CBRE report dated strictly LATER than the deal's
    underwriting date — a forecast published after the underwriting date
    was not knowable then (``not_knowable_as_of``). A report with no
    ``report_as_of`` LOADS as today and flags ``as_of_unknown``.
    """
    need_as_of = with_provenance or as_of is not None
    as_of_expr = await _report_as_of_expr(session) if need_as_of else _NO_AS_OF_COLS
    rows = await session.execute(
        text(
            # tenant-scope predicate required by tenant_middleware
            f"""
            SELECT er.fields,
                   er.id AS extraction_result_id, er.document_id,
                   {as_of_expr}
              FROM extraction_results er
              JOIN documents d ON d.id = er.document_id
             WHERE er.deal_id = :deal
               AND er.tenant_id = :tenant
               AND d.tenant_id = :tenant
               AND UPPER(COALESCE(d.doc_type, '')) = 'CBRE_HORIZONS'
             ORDER BY er.created_at DESC
            """  # as_of_expr is a fixed column literal, never user input
        ),
        {"deal": deal_id, "tenant": tenant_id},
    )

    # Legacy (1-indexed forecast-year) path
    legacy_adr: dict[int, float] = {}
    legacy_revpar: dict[int, float] = {}
    # Real CBRE segmented path: segment_<scope>.<YYYY>.<metric>
    segment_adr: dict[str, dict[int, float]] = {}
    segment_revpar: dict[str, dict[int, float]] = {}
    # ``period`` flag per (scope, year): "actual" vs "forecast"
    segment_period: dict[str, dict[int, str]] = {}
    long_run_revpar_growth: float | None = None
    long_run_adr_change: float | None = None
    long_run_occupancy: float | None = None
    # Phase 2.1 — the row behind each single-row key, and the document
    # identity used for the derived (CAGR) keys.
    prov_rows: dict[str, tuple[dict[str, Any], Any]] = {}
    doc_ident: Any = None
    saw_any_doc = False
    gated_count = 0
    any_known_as_of = False

    for r in rows.fetchall():
        m = r._mapping
        saw_any_doc = True
        if _as_of_date(m.get("report_as_of")) is not None:
            any_known_as_of = True
        if _is_after_as_of(m.get("report_as_of"), m.get("report_as_of_precision"), as_of):
            gated_count += 1
            continue
        if doc_ident is None:
            doc_ident = m
        raw = m["fields"]
        if isinstance(raw, str):
            try:
                raw = json.loads(raw) if raw else None
            except (json.JSONDecodeError, TypeError):
                continue
        if not isinstance(raw, list):
            continue
        for f in raw:
            if not isinstance(f, dict):
                continue
            name = (f.get("field_name") or "").strip().lower()
            value = f.get("value")
            if not name.startswith("cbre_horizons."):
                continue

            # Long run averages — anchor for variance flags.
            if name == "cbre_horizons.long_run_avg.revpar_change_pct" and isinstance(
                value, (int, float)
            ):
                long_run_revpar_growth = _normalize_pct(float(value))
                prov_rows.setdefault("long_run_avg_revpar_growth", (f, m))
                continue
            if name == "cbre_horizons.long_run_avg.adr_change_pct" and isinstance(
                value, (int, float)
            ):
                long_run_adr_change = _normalize_pct(float(value))
                prov_rows.setdefault("long_run_avg_adr_change", (f, m))
                continue
            if name == "cbre_horizons.long_run_avg.occupancy_pct" and isinstance(
                value, (int, float)
            ):
                long_run_occupancy = _normalize_pct(float(value))
                prov_rows.setdefault("long_run_avg_occupancy", (f, m))
                continue

            if not isinstance(value, (int, float)):
                continue
            v = float(value)

            # Real segmented path: cbre_horizons.segment_<scope>.<YYYY>.<metric>
            if name.startswith("cbre_horizons.segment_"):
                try:
                    _, scope_part, year_part, metric = name.split(".", 3)
                    scope = scope_part.removeprefix("segment_")
                    year_idx = int(year_part)
                except (ValueError, IndexError):
                    continue
                if metric in ("adr_usd", "adr"):
                    segment_adr.setdefault(scope, {}).setdefault(year_idx, v)
                    if scope == "all":
                        prov_rows.setdefault(f"__adr_year_{year_idx}", (f, m))
                elif metric in ("revpar_usd", "revpar"):
                    segment_revpar.setdefault(scope, {}).setdefault(year_idx, v)
                    if scope == "all":
                        prov_rows.setdefault(f"__revpar_year_{year_idx}", (f, m))
                elif metric == "period":
                    # Stored numerically as 0/1 by some extractors; only
                    # the segmented forecast filter uses this hint.
                    segment_period.setdefault(scope, {}).setdefault(year_idx, str(v))
                continue

            # Legacy 1-indexed path: cbre_horizons.year_<i>.<metric>
            if name.startswith("cbre_horizons.year_"):
                try:
                    _, year_part, metric = name.split(".", 2)
                    year_idx = int(year_part.split("_", 1)[1])
                except (ValueError, IndexError):
                    continue
                if metric in ("adr_usd", "adr"):
                    legacy_adr.setdefault(year_idx, v)
                    prov_rows.setdefault(f"__legacy_adr_year_{year_idx}", (f, m))
                elif metric in ("revpar_usd", "revpar"):
                    legacy_revpar.setdefault(year_idx, v)
                    prov_rows.setdefault(f"__legacy_revpar_year_{year_idx}", (f, m))

    out: dict[str, float] = {}
    # ``cbre_year_1_*`` is one row on the curve — remember which.
    y1_row_key: dict[str, str] = {}

    def _cagr(series: dict[int, float]) -> float | None:
        if len(series) < 2:
            return None
        years_sorted = sorted(series)
        start, end = series[years_sorted[0]], series[years_sorted[-1]]
        n = years_sorted[-1] - years_sorted[0]
        if start <= 0 or end <= 0 or n <= 0:
            return None
        return (end / start) ** (1.0 / n) - 1.0

    # Prefer the segmented (real-report) path. Use ``segment_all`` as
    # the headline market view; restrict to forecast years (strictly >
    # max historical year) so the CAGR reflects the forward window
    # rather than the post-COVID rebound.
    primary_adr = segment_adr.get("all", {})
    primary_revpar = segment_revpar.get("all", {})
    if primary_adr or primary_revpar:
        # When the report carries 5+ years history + 5y forecast, the
        # forecast window starts at the second-highest year ≥ today.
        all_years = sorted(set(primary_adr) | set(primary_revpar))
        if all_years:
            # Heuristic: drop the bottom half of years (treat them as
            # historical). Real CBRE reports carry 2019..2028, and the
            # forecast block begins at the report's vintage year.
            cutoff = all_years[len(all_years) // 2]
            forecast_adr = {y: v for y, v in primary_adr.items() if y >= cutoff}
            forecast_revpar = {y: v for y, v in primary_revpar.items() if y >= cutoff}
        else:
            forecast_adr = primary_adr
            forecast_revpar = primary_revpar
        adr_cagr = _cagr(forecast_adr) or _cagr(primary_adr)
        if adr_cagr is not None and -0.20 <= adr_cagr <= 0.20:
            out["adr_growth"] = adr_cagr
        revpar_cagr = _cagr(forecast_revpar) or _cagr(primary_revpar)
        if revpar_cagr is not None and -0.20 <= revpar_cagr <= 0.20:
            out["revpar_growth"] = revpar_cagr
        # Year-1 baseline for the deal's starting ADR/RevPAR fallback
        # is the first FORECAST year on the segment_all curve.
        if forecast_adr:
            first = sorted(forecast_adr)[0]
            if forecast_adr[first] > 0:
                out["cbre_year_1_adr"] = forecast_adr[first]
                y1_row_key["cbre_year_1_adr"] = f"__adr_year_{first}"
        if forecast_revpar:
            first = sorted(forecast_revpar)[0]
            if forecast_revpar[first] > 0:
                out["cbre_year_1_revpar"] = forecast_revpar[first]
                y1_row_key["cbre_year_1_revpar"] = f"__revpar_year_{first}"
    else:
        # Legacy path — only emit if no segmented data was present.
        adr_cagr = _cagr(legacy_adr)
        if adr_cagr is not None and -0.20 <= adr_cagr <= 0.20:
            out["adr_growth"] = adr_cagr
        revpar_cagr = _cagr(legacy_revpar)
        if revpar_cagr is not None and -0.20 <= revpar_cagr <= 0.20:
            out["revpar_growth"] = revpar_cagr
        if 1 in legacy_adr and legacy_adr[1] > 0:
            out["cbre_year_1_adr"] = legacy_adr[1]
            y1_row_key["cbre_year_1_adr"] = "__legacy_adr_year_1"
        if 1 in legacy_revpar and legacy_revpar[1] > 0:
            out["cbre_year_1_revpar"] = legacy_revpar[1]
            y1_row_key["cbre_year_1_revpar"] = "__legacy_revpar_year_1"

    if long_run_revpar_growth is not None and -0.20 <= long_run_revpar_growth <= 0.20:
        out["long_run_avg_revpar_growth"] = long_run_revpar_growth
    if long_run_adr_change is not None and -0.20 <= long_run_adr_change <= 0.20:
        out["long_run_avg_adr_change"] = long_run_adr_change
    if long_run_occupancy is not None and 0 < long_run_occupancy <= 1.0:
        out["long_run_avg_occupancy"] = long_run_occupancy

    if not with_provenance:
        return out

    # ── Phase 2.1 provenance ────────────────────────────────────────────
    provenance: dict[str, SourceField] = {}
    for key in out:
        row_key = y1_row_key.get(key, key)
        hit = prov_rows.get(row_key)
        if hit is not None:
            f_row, m_row = hit
            provenance[key] = _row_provenance(
                canonical=key,
                field=f_row,
                value=out[key],
                doc_type="CBRE_HORIZONS",
                document_id=m_row.get("document_id"),
                extraction_result_id=m_row.get("extraction_result_id"),
                as_of=m_row.get("report_as_of"),
            )
        else:
            # adr_growth / revpar_growth are CAGRs over the whole curve —
            # no single row carries them, so name the report instead.
            provenance[key] = _derived_provenance(
                concept=key,
                value=out[key],
                doc_type="CBRE_HORIZONS",
                basis="market",
                document_id=doc_ident.get("document_id") if doc_ident else None,
                extraction_result_id=(
                    doc_ident.get("extraction_result_id") if doc_ident else None
                ),
                as_of=doc_ident.get("report_as_of") if doc_ident else None,
            )

    reason: ReasonCode | None = None
    if not out:
        if gated_count and doc_ident is None:
            reason = ReasonCode.NOT_KNOWABLE_AS_OF
        elif not saw_any_doc:
            reason = ReasonCode.NO_DOCUMENT
        else:
            reason = ReasonCode.NO_SOURCE
    elif as_of is not None and not any_known_as_of:
        reason = ReasonCode.AS_OF_UNKNOWN
    return out, provenance, reason


def _normalize_pct(v: float) -> float:
    """Normalize a percentage value to the 0..1 decimal form.

    Accepts both forms — 5.8 (as printed) and 0.058 (decimal). Anything
    >1 is treated as a percent and divided by 100. ``-50`` becomes
    ``-0.50``; ``0.058`` stays as-is.
    """
    if abs(v) > 1.0:
        return v / 100.0
    return v


# ─────────────────── STR Segmentation → segment defaults ──────────────


async def _load_str_segmentation_payload(
    session: AsyncSession, *, deal_id: str, tenant_id: str
) -> dict[str, Any]:
    """Read the deal's most recent STR_SEGMENTATION extraction into a
    flat namespace dict shaped as ``{<path>: value}``.

    Returns ``{}`` when no STR_SEGMENTATION extraction exists. A read
    failure propagates.
    """
    rows = await session.execute(
        text(
            # tenant-scope predicate required by tenant_middleware
            """
            SELECT er.fields
              FROM extraction_results er
              JOIN documents d ON d.id = er.document_id
             WHERE er.deal_id = :deal
               AND er.tenant_id = :tenant
               AND d.tenant_id = :tenant
               AND UPPER(COALESCE(d.doc_type, '')) = 'STR_SEGMENTATION'
             ORDER BY er.created_at DESC
            """
        ),
        {"deal": deal_id, "tenant": tenant_id},
    )

    out: dict[str, Any] = {}
    for r in rows.fetchall():
        raw = r._mapping["fields"]
        if isinstance(raw, str):
            try:
                raw = json.loads(raw) if raw else None
            except (json.JSONDecodeError, TypeError):
                continue
        if not isinstance(raw, list):
            continue
        for f in raw:
            if not isinstance(f, dict):
                continue
            name = (f.get("field_name") or "").strip().lower()
            value = f.get("value")
            if not name or value is None:
                continue
            # First-write wins (we sort newest first; the freshest
            # extraction's value lands first and stays).
            out.setdefault(name, value)
    return out


def _seg_pct(value: Any) -> float | None:
    """Coerce a percentage / ratio into the 0..1 form.

    Returns ``None`` when the value isn't numeric or rounds to 0. We
    treat values strictly > 1 as 0..100 percentages (the extractor
    sometimes emits them in either form).
    """
    if not isinstance(value, (int, float)):
        return None
    v = float(value)
    if v <= 0:
        return None
    if v > 1.0:
        v = v / 100.0
    if v <= 0 or v > 1.0:
        return None
    return v


def _select_segmentation_period(payload: dict[str, Any]) -> str | None:
    """Pick the best STR Segmentation period — TTM > YTD > MTD.

    Returns the canonical prefix (e.g. ``"str_segmentation.ttm"``) or
    ``None`` when no transient mix is present in any period.
    """
    for period in ("ttm", "ytd", "mtd"):
        prefix = f"str_segmentation.{period}"
        transient_mix = _seg_pct(payload.get(f"{prefix}.transient.mix_pct"))
        if transient_mix is not None and transient_mix > 0:
            return prefix
    return None


def _build_segments_from_str(
    *,
    payload: dict[str, Any],
    overall_adr: float,
    overrides: Mapping[str, Mapping[str, float]] | None = None,
    adr_growth_source: str = SOURCE_SEED,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Translate an STR_SEGMENTATION extraction into a default list of
    ``RevenueSegment``-shaped dicts plus a provenance map.

    The five segments are always emitted in canonical order (transient_bar,
    transient_ota, corporate, group, contract). Empty buckets get
    ``mix_pct=0`` so the engine can short-circuit. The mix shares are
    re-normalized to sum to 1.0 within ±0.001 tolerance so analyst-rounded
    inputs survive the validator.

    Returns a tuple ``(segments, sources_by_field)`` where
    ``sources_by_field`` keys look like ``segments.transient_ota.mix_pct``
    so the assumption-source map matches the override-routing path
    naming.

    A9 (go-live audit) — each field is badged by where it came from:

    * ``SOURCE_STR_SEGMENTATION`` (grounded) when the report states it: a
      demand mix the report carries, the transient channel split when the
      report's channel-mix block carries the shares it needs, a segment ADR
      the report states;
    * ``SOURCE_PLATFORM_DEFAULT_SEGMENTATION`` when a platform default filled
      it: every channel cost, the 60/30/10 transient split, a segment ADR at
      its ratio to the property ADR, a demand bucket the report omits (0);
    * ``SOURCE_ANALYST_OVERRIDE`` when ``overrides`` set it — applied AFTER
      the seed so analyst intent wins regardless of seed source;
    * ``adr_growth`` (never set here: ``None`` inherits the property's ADR
      growth) carries ``adr_growth_source``, the property ``adr_growth``'s
      own label.
    """
    period_prefix = _select_segmentation_period(payload)
    if not period_prefix:
        # No useful STR Segmentation data — return empty so the engine
        # stays on the legacy single-line path.
        return [], {}

    grounded = SOURCE_STR_SEGMENTATION
    default = SOURCE_PLATFORM_DEFAULT_SEGMENTATION

    # Mix shares (room-night basis). Transient is always stated (it selected
    # the period); a group / contract bucket the report omits is 0.
    transient_mix = _seg_pct(payload.get(f"{period_prefix}.transient.mix_pct")) or 0.0
    group_stated = _seg_pct(payload.get(f"{period_prefix}.group.mix_pct"))
    contract_stated = _seg_pct(payload.get(f"{period_prefix}.contract.mix_pct"))
    group_mix = group_stated or 0.0
    contract_mix = contract_stated or 0.0

    declared_total = transient_mix + group_mix + contract_mix
    if declared_total <= 0:
        return [], {}

    # Channel mix WITHIN transient demand: the report's Direct / OTA / Brand
    # / Voice block splits transient into BAR / OTA / Corporate; BAR is the
    # remainder (Voice + Direct + Brand.com — a CC-fee-only channel). Without
    # the block the platform split applies.
    ota_pct = _seg_pct(payload.get(f"{period_prefix}.channel_mix.ota_pct"))
    corp_in_t_pct = _seg_pct(payload.get(f"{period_prefix}.channel_mix.corporate_pct"))
    mix_source: dict[str, str] = {
        "group": grounded if group_stated is not None else default,
        "contract": grounded if contract_stated is not None else default,
    }
    if ota_pct is not None or corp_in_t_pct is not None:
        ota = ota_pct or 0.0
        corp_in_t = corp_in_t_pct or 0.0
        bar = max(0.0, 1.0 - ota - corp_in_t)
        transient_bar_mix = transient_mix * bar
        transient_ota_mix = transient_mix * ota
        corporate_mix = transient_mix * corp_in_t
        # When the block's stated channel shares cover all of transient
        # demand, an omitted channel IS 0 and every split is the report's.
        # Otherwise an omitted share is 0 by assumption, and BAR (the
        # remainder) is only stated when both shares are.
        stated_channels = [
            v
            for v in (
                _seg_pct(payload.get(f"{period_prefix}.channel_mix.{ch}_pct"))
                for ch in ("direct", "ota", "brand", "voice", "corporate")
            )
            if v is not None
        ]
        block_complete = sum(stated_channels) >= 0.995
        mix_source["transient_ota"] = (
            grounded if ota_pct is not None or block_complete else default
        )
        mix_source["corporate"] = (
            grounded if corp_in_t_pct is not None or block_complete else default
        )
        mix_source["transient_bar"] = (
            grounded
            if block_complete or (ota_pct is not None and corp_in_t_pct is not None)
            else default
        )
    else:
        split = _PLATFORM_TRANSIENT_CHANNEL_SPLIT
        transient_bar_mix = transient_mix * split["transient_bar"]
        transient_ota_mix = transient_mix * split["transient_ota"]
        corporate_mix = transient_mix * split["corporate"]
        for name in split:
            mix_source[name] = default

    # Per-segment ADRs: the report's segment ADR when it states one; else the
    # platform ratio to the property-overall ADR. Corporate is never stated.
    adr_source: dict[str, str] = {}

    def _adr_for(str_field: str | None, *seg_names: str) -> float:
        if str_field is not None:
            extracted = payload.get(f"{period_prefix}.{str_field}.adr_usd")
            if isinstance(extracted, (int, float)) and extracted > 0:
                for n in seg_names:
                    adr_source[n] = grounded
                return float(extracted)
        for n in seg_names:
            adr_source[n] = default
        return overall_adr * _PLATFORM_SEGMENT_ADR_RATIO[seg_names[0]]

    transient_adr = _adr_for("transient", "transient_bar", "transient_ota")
    corporate_adr = _adr_for(None, "corporate")
    group_adr = _adr_for("group", "group")
    contract_adr = _adr_for("contract", "contract")

    segments: list[dict[str, Any]] = [
        {
            "name": "transient_bar",
            "mix_pct": transient_bar_mix,
            "adr": transient_adr,
            "channel_cost_pct": _PLATFORM_CHANNEL_COST_DEFAULTS["transient_bar"],
        },
        {
            "name": "transient_ota",
            "mix_pct": transient_ota_mix,
            "adr": transient_adr,
            "channel_cost_pct": _PLATFORM_CHANNEL_COST_DEFAULTS["transient_ota"],
        },
        {
            "name": "corporate",
            "mix_pct": corporate_mix,
            "adr": corporate_adr,
            "channel_cost_pct": _PLATFORM_CHANNEL_COST_DEFAULTS["corporate"],
        },
        {
            "name": "group",
            "mix_pct": group_mix,
            "adr": group_adr,
            "channel_cost_pct": _PLATFORM_CHANNEL_COST_DEFAULTS["group"],
        },
        {
            "name": "contract",
            "mix_pct": contract_mix,
            "adr": contract_adr,
            "channel_cost_pct": _PLATFORM_CHANNEL_COST_DEFAULTS["contract"],
        },
    ]

    # Renormalize mix shares to 1.0 — analyst-rounded STR percentages
    # frequently sum to 0.998 or 1.002, which the validator rejects.
    total_mix = sum(s["mix_pct"] for s in segments)
    if total_mix <= 0:
        return [], {}
    for s in segments:
        s["mix_pct"] = s["mix_pct"] / total_mix

    # Apply analyst overrides (segment-field grain). Overrides win over
    # the STR seed unconditionally.
    if overrides:
        for s in segments:
            seg_overrides = overrides.get(s["name"])
            if not seg_overrides:
                continue
            for field, val in seg_overrides.items():
                if field not in _SEGMENT_FIELDS:
                    continue
                s[field] = val
        # Re-normalize if mix overrides made the total drift outside
        # tolerance. We don't force-rescale — that would silently
        # rewrite analyst intent — but if the sum is within 0.5% we
        # nudge it back, otherwise we leave it for the validator.
        total_mix = sum(s["mix_pct"] for s in segments)
        if 0 < total_mix and abs(total_mix - 1.0) <= 0.005 and total_mix != 1.0:
            for s in segments:
                s["mix_pct"] = s["mix_pct"] / total_mix

    seed_source: dict[str, dict[str, str]] = {
        s["name"]: {
            "mix_pct": mix_source[s["name"]],
            "adr": adr_source[s["name"]],
            "channel_cost_pct": default,
            "adr_growth": adr_growth_source,
        }
        for s in segments
    }
    sources_by_field: dict[str, str] = {}
    for s in segments:
        for field in _SEGMENT_FIELDS:
            key = f"segments.{s['name']}.{field}"
            if overrides and s["name"] in overrides and field in overrides[s["name"]]:
                sources_by_field[key] = SOURCE_ANALYST_OVERRIDE
            else:
                sources_by_field[key] = seed_source[s["name"]][field]

    return segments, sources_by_field


# ────────────── Portfolio P&L Library + per-deal PORTFOLIO_PNL ───────────


# Map PORTFOLIO_PNL extraction field_names → canonical engine ratio keys.
# Mirrors ``apps/worker/app/api/portfolio_library.py::_PORTFOLIO_FIELD_MAP``
# (kept in sync — they're the same paths defined in the schema MD).
_PORTFOLIO_PNL_FIELD_MAP: dict[str, str] = {
    "portfolio_pnl.rooms_dept_pct": "rooms_dept_pct",
    "portfolio_pnl.fb_dept_pct": "fb_dept_pct",
    "portfolio_pnl.other_ops_dept_pct": "other_ops_dept_pct",
    "portfolio_pnl.admin_pct": "admin_pct",
    "portfolio_pnl.sales_pct": "sales_pct",
    "portfolio_pnl.prop_ops_pct": "prop_ops_pct",
    "portfolio_pnl.utilities_pct": "utilities_pct",
    "portfolio_pnl.marketing_pct": "marketing_pct",
    "portfolio_pnl.management_fee_pct": "mgmt_fee_pct",
    "portfolio_pnl.property_tax_pct": "property_tax_pct",
    "portfolio_pnl.insurance_pct": "insurance_pct",
    "portfolio_pnl.ffe_reserve_pct": "ffe_reserve_pct",
    "portfolio_pnl.gop_margin": "gop_margin",
    "portfolio_pnl.noi_margin": "noi_margin",
}

# Vintage look-back window — Wave 1 product decision (2026-06-27):
# 5-year gap look-back for op-ratios is too stale; portfolio benchmarks
# decay faster than that. The library defaults to a 3-year window
# (current_year - vintage_year <= 3) so analysts can't accidentally
# apply a 2018 portfolio roll-up to a 2026 deal.
_PORTFOLIO_LIBRARY_LOOKBACK_YEARS = 3


#: ``deals.positioning`` values that are NOT a chain scale. ``default`` is
#: the wizard's "no tier chosen" sentinel (web ``positioningTiers``); passing
#: it on as the subject chain scale made the portfolio-library gate skip
#: every tagged entry (``"default"`` matches nothing) where an unknown scale
#: would have accepted them all, and gave the comp-sales matcher a scale no
#: comparable can carry.
_NON_CHAIN_SCALE_POSITIONING: frozenset[str] = frozenset({"default", "various"})


def chain_scale_from_positioning(value: object) -> str | None:
    """The deal's chain scale from ``deals.positioning``, or ``None``.

    Accepts the web's tier ids (``upper-upscale``) and STR labels
    (``Upper Upscale``) alike — consumers normalise dashes / case. Blank
    and the ``default`` sentinel read as *unknown* (no chain-scale filter),
    never as a scale of their own.
    """
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s or s.lower() in _NON_CHAIN_SCALE_POSITIONING:
        return None
    return s


def _normalize_chain_scale_for_library(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    return s.lower().replace("_", " ").replace("-", " ")


def _current_year_for_library() -> int:
    return datetime.now(UTC).year


async def _load_portfolio_library_overrides(
    session: AsyncSession,
    *,
    tenant_id: str,
    subject_chain_scale: str | None,
) -> dict[str, float]:
    """Aggregate firm-level Portfolio Library entries into per-ratio medians.

    Strategy:
        1. Query every active library entry for the tenant whose
           ``vintage_year`` is within the 3-year look-back window.
        2. Filter to entries whose ``chain_scales_covered`` overlap the
           subject deal's chain scale. An entry with an EMPTY
           ``chain_scales_covered`` list is treated as "covers
           everything" (analyst opt-in to apply across all deals).
        3. For each ratio present in ANY qualifying entry, compute the
           median across entries that define that ratio.
        4. Return the median map keyed by canonical engine ratio name.

    Returns ``{}`` when no qualifying entries exist — the engine then
    falls through to per-deal PORTFOLIO_PNL docs, then CBRE, etc.
    """
    min_vintage = _current_year_for_library() - _PORTFOLIO_LIBRARY_LOOKBACK_YEARS
    rows = await session.execute(
        text(
            """
            SELECT chain_scales_covered, expense_ratios
              FROM portfolio_library
             WHERE tenant_id = :tenant
               AND is_active = :is_active
               AND vintage_year >= :min_vintage
            """
        ),
        {
            "tenant": tenant_id,
            "is_active": True,
            "min_vintage": min_vintage,
        },
    )

    normalized_subject = _normalize_chain_scale_for_library(subject_chain_scale)
    per_ratio_values: dict[str, list[float]] = {}
    for r in rows.fetchall():
        m = r._mapping
        chain_scales_raw = m.get("chain_scales_covered")
        # JSONB parsed by asyncpg arrives as list; SQLite as TEXT.
        if isinstance(chain_scales_raw, str):
            try:
                chain_scales = json.loads(chain_scales_raw)
            except (json.JSONDecodeError, TypeError):
                chain_scales = []
        elif isinstance(chain_scales_raw, list):
            chain_scales = chain_scales_raw
        else:
            chain_scales = []

        # Chain-scale gate: empty list ⇒ entry covers everything; non-
        # empty ⇒ at least one element must match the subject (loose
        # equality). When the subject's chain scale is unknown we accept
        # every entry (degraded matching beats no library at all).
        if chain_scales:
            normalized_entries = [
                _normalize_chain_scale_for_library(s) for s in chain_scales
            ]
            normalized_entries = [x for x in normalized_entries if x]
            if normalized_subject is not None and normalized_entries:
                if normalized_subject not in normalized_entries:
                    continue

        ratios_raw = m.get("expense_ratios")
        if isinstance(ratios_raw, str):
            try:
                ratios = json.loads(ratios_raw)
            except (json.JSONDecodeError, TypeError):
                ratios = {}
        elif isinstance(ratios_raw, dict):
            ratios = ratios_raw
        else:
            ratios = {}
        if not isinstance(ratios, dict):
            continue

        for k, v in ratios.items():
            if not isinstance(v, (int, float)):
                continue
            value = float(v)
            # Normalize 0..100 → 0..1 when the analyst stored as percent.
            if value > 1.0 and value <= 100.0:
                value = value / 100.0
            if not (0.0 < value < 1.5):
                # Reject obvious garbage (negatives, > 150% are not ratios).
                continue
            per_ratio_values.setdefault(str(k), []).append(value)

    out: dict[str, float] = {}
    for key, values in per_ratio_values.items():
        if not values:
            continue
        sorted_vals = sorted(values)
        n = len(sorted_vals)
        mid = n // 2
        median = (
            (sorted_vals[mid - 1] + sorted_vals[mid]) / 2
            if n % 2 == 0
            else sorted_vals[mid]
        )
        out[key] = median
    return out


@dataclass(frozen=True)
class _AgreementTerm:
    value: float
    provenance: "SourceField"


@dataclass(frozen=True)
class _AgreementTerms:
    """Fee terms read off the deal's hotel management agreement (review I-1)."""

    base_fee: _AgreementTerm | None = None
    ffe_reserve: _AgreementTerm | None = None
    #: Review R3-I-1 — a stated annual fee in lieu (USD) and, only when the
    #: agreement states one, its annual escalation.
    fee_in_lieu: _AgreementTerm | None = None
    fee_in_lieu_escalation: _AgreementTerm | None = None
    incentive: _AgreementTerm | None = None
    #: True when the incentive's stated basis is GOP after the base fee with
    #: no hurdle — the one structure the expense engine models.
    incentive_modelled: bool = False
    #: The sentence shown when an extracted incentive fee is NOT modelled.
    incentive_disclosure: str | None = None


#: Last dotted segment of an agreement row → the term it states.
_HMA_BASE_FEE_FIELDS = frozenset(
    {"management_fee_base_pct", "base_management_fee_pct", "base_management_fee_pct_of_revenue"}
)
_HMA_FFE_FIELDS = frozenset(
    {"ffe_reserve_pct", "ffe_reserve_pct_of_revenue", "ffe_reserve_rate_pct"}
)
_HMA_INCENTIVE_FIELDS = frozenset(
    {"incentive_management_fee_pct", "incentive_fee_pct"}
)
_HMA_INCENTIVE_BASIS_FIELDS = frozenset(
    {"incentive_management_fee_basis", "incentive_fee_basis"}
)
#: Review R3-M-2 — a LEASES / CONTRACT document counts as the hotel
#: management agreement only with evidence: its filename, an extracted row
#: that names the agreement, or a row's own text.
_HMA_EVIDENCE_RE = re.compile(
    r"(?<![a-z])hma(?![a-z])|management[\s_-]*agreement", re.IGNORECASE
)


def _is_management_agreement(filename: str | None, fields: list[Any]) -> bool:
    """True when the document shows it IS a hotel management agreement."""
    if filename and _HMA_EVIDENCE_RE.search(filename):
        return True
    for f in fields:
        if not isinstance(f, dict):
            continue
        name = str(f.get("field_name") or "")
        if "management_agreement" in name.lower() or name.lower().rsplit(".", 1)[-1].startswith("hma_"):
            return True
        for text_value in (f.get("raw_text"), f.get("value")):
            if isinstance(text_value, str) and _HMA_EVIDENCE_RE.search(text_value):
                return True
    return False


def _hma_pct(value: Any, *, high: float) -> float | None:
    """A stated percentage as a fraction (3.25 → 0.0325) inside (0, high]."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    v = float(value)
    if 1.0 < v <= 100.0:
        v /= 100.0
    return v if 0.0 < v <= high else None


async def _load_management_agreement_terms(
    session: AsyncSession, *, deal_id: str, tenant_id: str
) -> _AgreementTerms:
    """The fee terms the deal's hotel management agreement states.

    Review I-1 (2026-11): the Angler HMA (an extracted LEASES document) states
    a 3.25% base fee, a 15% incentive over a 10% hurdle and a fee in lieu, and
    nothing read them. Reads every extracted LEASES / CONTRACT document, newest
    first, the first stated value per term winning:

    * base management fee % → ``mgmt_fee_pct`` (0–10%);
    * FF&E reserve % → ``ffe_reserve_pct`` (0–10%);
    * incentive fee % (0–50%): modelled as ``incentive_mgmt_fee_pct_of_gop``
      only when the agreement states its basis as gross operating profit and
      states no hurdle — the structure the expense engine runs. Otherwise it
      is disclosed (``awaiting_analyst``) as not modelled, never mapped onto a
      different structure.

    * a stated fee in lieu (USD) → ``mgmt_fee_in_lieu_usd``, its own expense
      line every year; escalated only at a rate the agreement states
      (``mgmt_fee_in_lieu_escalation``), otherwise flat (review R3-I-1).

    Only a document with management-agreement evidence is read (its filename,
    a row naming the agreement, or a row's text — review R3-M-2); each term's
    provenance shows the agreement's own words and the file. A read failure
    propagates.
    """
    rows = await session.execute(
        text(
            # tenant-scope predicate required by tenant_middleware
            """
            SELECT er.id AS er_id, er.document_id AS doc_id, er.fields,
                   UPPER(COALESCE(d.doc_type, '')) AS doc_type, d.filename
              FROM extraction_results er
              JOIN documents d ON d.id = er.document_id
             WHERE er.deal_id = :deal
               AND er.tenant_id = :tenant
               AND d.tenant_id = :tenant
               AND UPPER(COALESCE(d.doc_type, '')) IN ('LEASES', 'CONTRACT')
             ORDER BY er.created_at DESC
            """
        ),
        {"deal": deal_id, "tenant": tenant_id},
    )
    found: dict[str, tuple[float | str, Mapping[str, Any], Any, Any, str]] = {}
    for r in rows.fetchall():
        m = r._mapping
        blob = m["fields"]
        if isinstance(blob, str):
            try:
                blob = json.loads(blob) if blob else None
            except (json.JSONDecodeError, TypeError):
                continue
        if not isinstance(blob, list):
            continue
        # R3-M-2 — a lease that is not the management agreement (a ground or
        # retail lease, a mis-typed broker pro forma) sets no fee term.
        if not _is_management_agreement(m["filename"], blob):
            continue
        for f in blob:
            if not isinstance(f, dict):
                continue
            leaf = str(f.get("field_name") or "").strip().lower().rsplit(".", 1)[-1]
            value = f.get("value")
            term: str | None = None
            parsed: float | str | None = None
            if leaf in _HMA_BASE_FEE_FIELDS:
                term, parsed = "base", _hma_pct(value, high=0.10)
            elif leaf in _HMA_FFE_FIELDS:
                term, parsed = "ffe", _hma_pct(value, high=0.10)
            elif "lieu" in leaf and "escalat" in leaf:
                term, parsed = "lieu_escalation", _hma_pct(value, high=0.50)
            elif "lieu" in leaf and (leaf.endswith("_usd") or leaf.endswith("_fee")):
                term, parsed = "lieu", (
                    float(value)
                    if isinstance(value, (int, float))
                    and not isinstance(value, bool)
                    and value > 0
                    else None
                )
            elif leaf in _HMA_INCENTIVE_FIELDS:
                term, parsed = "incentive", _hma_pct(value, high=0.50)
            elif "incentive" in leaf and "hurdle" in leaf:
                term, parsed = "hurdle", _hma_pct(value, high=1.0)
            elif leaf in _HMA_INCENTIVE_BASIS_FIELDS and isinstance(value, str):
                term, parsed = "basis", value.strip() or None
            if term is None or parsed is None or term in found:
                continue
            found[term] = (parsed, f, m["doc_id"], m["er_id"], m["doc_type"], m["filename"])

    def _term(key: str, canonical: str) -> _AgreementTerm | None:
        hit = found.get(key)
        if hit is None:
            return None
        value, field, doc_id, er_id, doc_type, filename = hit
        prov = _row_provenance(
            canonical=canonical,
            field=field,
            value=float(value),
            doc_type=doc_type,
            document_id=doc_id,
            extraction_result_id=er_id,
        )
        # R3-M-2 — show the agreement's own words and the file, never the
        # extractor's path (``broker_proforma.*`` is only the namespace a
        # schema-less LEASES document is extracted under).
        raw = field.get("raw_text")
        shown = (
            str(raw).strip()
            if isinstance(raw, str) and raw.strip()
            else f"{filename or 'Management agreement'} (management agreement)"
        )
        prov = dataclasses.replace(
            prov,
            extra=prov.extra
            + (("field", shown), ("source_text", raw if isinstance(raw, str) else None))
            + ((("filename", filename),) if filename else ()),
        )
        return _AgreementTerm(value=float(value), provenance=prov)

    incentive = _term("incentive", INCENTIVE_MGMT_FEE_KEY)
    modelled = False
    disclosure: str | None = None
    if incentive is not None:
        basis = str(found["basis"][0]) if "basis" in found else None
        hurdle = float(found["hurdle"][0]) if "hurdle" in found else None
        on_gop = basis is not None and (
            "gop" in basis.lower() or "gross operating profit" in basis.lower()
        )
        modelled = on_gop and hurdle is None
        if not modelled:
            stated = f"an incentive fee of {incentive.value:.1%}"
            if hurdle is not None:
                stated += f" over a {hurdle:.1%} hurdle"
            if basis:
                stated += f" (basis: {basis})"
            else:
                # R3-M-1 — no basis field was extracted, but the agreement's
                # own text usually states it: quote it.
                raw = found["incentive"][1].get("raw_text")
                stated += (
                    f"; the agreement reads: “{str(raw).strip()}”"
                    if isinstance(raw, str) and raw.strip()
                    else "; its basis was not extracted"
                )
            disclosure = (
                f"The management agreement states {stated}. The model's incentive "
                "fee is a share of GOP after the base fee with no hurdle"
                + (
                    " and no owner's-return threshold"
                    if hurdle is not None
                    else ""
                )
                + ", so this fee is not modelled — enter an incentive rate on the "
                "Future P&L if it applies."
            )
    return _AgreementTerms(
        base_fee=_term("base", "mgmt_fee_pct"),
        ffe_reserve=_term("ffe", "ffe_reserve_pct"),
        fee_in_lieu=_term("lieu", "mgmt_fee_in_lieu_usd"),
        fee_in_lieu_escalation=(
            _term("lieu_escalation", "mgmt_fee_in_lieu_escalation")
            if "lieu" in found
            else None
        ),
        incentive=incentive,
        incentive_modelled=modelled,
        incentive_disclosure=disclosure,
    )


async def _load_per_deal_portfolio_pnl_overrides(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
) -> dict[str, float]:
    """Translate per-deal PORTFOLIO_PNL extractions into engine overrides.

    Per-deal docs always outrank the library median for the same chain
    scale (analyst intent on this specific deal beats firm-wide
    benchmarks). The loader merges every PORTFOLIO_PNL extraction for
    the deal onto a single ``{ratio: value}`` dict — when multiple docs
    cover the same ratio we keep the first non-None value (most-recent
    first via ``ORDER BY created_at DESC``).
    """
    rows = await session.execute(
        text(
            # tenant-scope predicate required by tenant_middleware
            """
            SELECT er.fields
              FROM extraction_results er
              JOIN documents d ON d.id = er.document_id
             WHERE er.deal_id = :deal
               AND er.tenant_id = :tenant
               AND d.tenant_id = :tenant
               AND UPPER(COALESCE(d.doc_type, '')) = 'PORTFOLIO_PNL'
             ORDER BY er.created_at DESC
            """
        ),
        {"deal": deal_id, "tenant": tenant_id},
    )

    out: dict[str, float] = {}
    for r in rows.fetchall():
        blob = r._mapping["fields"]
        if isinstance(blob, str):
            try:
                blob = json.loads(blob) if blob else None
            except (json.JSONDecodeError, TypeError):
                continue
        if not isinstance(blob, list):
            continue
        for f in blob:
            if not isinstance(f, dict):
                continue
            name = (f.get("field_name") or "").strip().lower()
            value = f.get("value")
            if not isinstance(value, (int, float)):
                continue
            canonical = _PORTFOLIO_PNL_FIELD_MAP.get(name)
            if canonical is None:
                continue
            v = float(value)
            if v > 1.0 and v <= 100.0:
                v = v / 100.0
            if not (0.0 < v < 1.5):
                continue
            out.setdefault(canonical, v)
    return out


def _coerce_resort_fee_per_night(value: Any) -> float | None:
    """Dollars/occupied-night for the resort-fee build-up, else ``None``.

    A value <= 0 (or unparseable) means "off" → ``None`` so the revenue
    engine keeps the flat ``starting_resort_fees`` path.
    """
    if value is None or value == "":
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def _coerce_capture_pct(value: Any) -> float | None:
    """Resort-fee capture fraction, clamped to [0, 1]; ``None`` when unset.

    Stored as a fraction (the Projections panel divides the typed percent
    by 100 before persisting). Clamped so an out-of-range value can never
    trip the schema validator and crash a run.
    """
    if value is None or value == "":
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, min(1.0, v))


def _coerce_other_expense_growth(value: Any) -> float | None:
    """Undistributed-expense inflation fraction, clamped to [-0.5, 0.5].

    ``None`` when unset → the expense engine grows the undistributed
    category at the blanket ``expense_growth`` exactly as today.
    """
    if value is None or value == "":
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return max(-0.5, min(0.5, v))


#: Sam #9 — the opt-in incentive management fee rate (fraction of GOP after
#: the base fee). The ``field_overrides`` key the Future P&L Assumptions panel
#: and the Excel round-trip write; routed through the generic scalar override
#: branch onto ``base`` and read by the expense input builder below.
INCENTIVE_MGMT_FEE_KEY = "incentive_mgmt_fee_pct_of_gop"


def _coerce_incentive_mgmt_fee_pct(value: Any) -> float | None:
    """Incentive management fee as a fraction of GOP after the base fee.

    ``None`` when unset (or unparseable) → the expense engine models no
    incentive fee and every NOI is byte-identical to before. Clamped to
    [0, 0.5], the engine field's bounds, so a stray value cannot trip the
    schema validator and crash a run.
    """
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v != v:  # NaN
        return None
    return max(0.0, min(0.5, v))


def _exit_month_override(base: dict[str, Any]) -> int | None:
    """FON-67 — the off-cycle disposition month (e.g. a 52-month hold) the
    analyst set, or None for the clean hold × 12 exit (unset, or ≤ 0).

    A value that is not a number of months FAILS CLOSED (ValueError): pricing
    the hold × 12 sale instead would be a different sale from the one the
    analyst entered, with no disclosure."""
    raw = base.get("exit_month")
    if raw in (None, ""):
        return None
    try:
        month = int(float(raw))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"exit_month {raw!r} is not a number of months") from exc
    return month if month > 0 else None


def _selected_exit_month(base: dict[str, Any]) -> int:
    """The selected exit month from close, exactly as the returns engine
    resolves it: the override clamped to [1, hold × 12], else hold × 12."""
    full_term = int(base["hold_years"]) * 12
    override = _exit_month_override(base)
    return max(1, min(full_term, override)) if override is not None else full_term


def _optional_nonneg(raw: Any) -> float | None:
    """A non-negative number, else None (blank / unreadable → no value)."""
    if raw in (None, "") or isinstance(raw, bool):
        return None
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    return v if v >= 0 else None


def _optional_float(raw: Any) -> float | None:
    """A finite number of either sign, else None (blank / unreadable → no value)."""
    if raw in (None, "") or isinstance(raw, bool):
        return None
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _optional_rate(raw: Any) -> float | None:
    """An annual rate within ±50%, else None."""
    if raw in (None, "") or isinstance(raw, bool):
        return None
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    return v if -0.5 <= v <= 0.5 else None


def _analyst_year_one_dollars(base: Mapping[str, Any], key: str) -> float | None:
    """The analyst's explicit Year-1 ``mgmt_fee`` / ``ffe_reserve`` dollars,
    else ``None``.

    Sam finding 4 (2026-11): the base management fee is contractual —
    ``mgmt_fee_pct`` × projected total revenue in every year — so the T-12
    ``mgmt_fee`` dollar line never drives Year 1. An analyst who overrides the
    Year-1 fee (the worksheet's management-fee row, with its note) states a
    figure; that one wins for Year 1. Only an override whose value differs
    from what the deal resolved to counts (``sources`` reads
    ``analyst_override``): re-saving the T-12 figure unchanged is not a fee
    statement. A persisted override lands in ``t12_expense_actuals``; a
    request-body override lands on ``base`` itself. The FF&E reserve
    (review I-3) follows the same rule. The figure is a fixed Year-1 dollar
    amount: it does not follow renovation displacement.
    """
    if (base.get("__sources__") or {}).get(key) != SOURCE_ANALYST_OVERRIDE:
        return None
    raw = (
        base[key]
        if key in base
        else (base.get("t12_expense_actuals") or {}).get(key)
    )
    try:
        value = float(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None
    return value if value is not None and value >= 0 else None


def _closed_months_for(base: dict[str, Any]) -> int:
    from .topline import closed_months_for

    return closed_months_for(base)


def _t12_months_before_close(period_end: str | None, close_date: Any) -> int | None:
    """FON-122 — whole months from the T-12's period end to the acquisition
    close; ``None`` without both dates."""
    from ..engines.timeline import parse_iso_date, whole_months_between

    end = parse_iso_date(period_end)
    close = parse_iso_date(_iso_date_or_none(close_date))
    if end is None or close is None:
        return None
    return whole_months_between(end, close)


#: The revenue input with every displacement lever and the closure off.
_UNDISPLACED_REVENUE: dict[str, Any] = {
    "closed_months": 0,
    "renovation_displacement_schedule": [],
    "y1_occupancy_displacement_pct": 0.0,
    "y1_adr_displacement_pct": 0.0,
    "pip_displacement": None,
}


def _year_one_displaced(accumulated: dict[str, BaseModel]) -> bool:
    """Year 1's occupancy or ADR is held below the open hotel's by an analyst
    schedule or a PIP's displacement."""
    y1 = accumulated["revenue"].years[0]
    return y1.occupancy_displacement_factor < 1.0 or y1.adr_displacement_factor < 1.0


def _year_one_penetration_moves(topline: ToplineDrivers, hold_years: int) -> dict[str, float]:
    """The metrics whose Year 1 the topline moves off today's index — the T-12's
    own level against the benchmark (``start_index_*``) — and that index. Empty
    when Year 1 already runs at it for every metric that has one: a metric with
    no index (no T-12, a new or reopened hotel), an explicit Year-1 value or no
    Year-1 benchmark is not penetrated and is left as it runs."""
    from ..engines.revenue import penetration_for_year

    bench = next((b for b in topline.benchmark_by_year if b.year == 1), None)
    moved: dict[str, float] = {}
    for metric, start, by_year in (
        ("occupancy", topline.start_index_occ, topline.penetration_occ_by_year),
        ("adr", topline.start_index_adr, topline.penetration_adr_by_year),
    ):
        if start is None or metric in topline.explicit_year1:
            continue
        if bench is None or getattr(bench, metric) is None:
            continue
        v = by_year[0] if by_year else None
        pen = v if v is not None else penetration_for_year(topline, metric, 1, hold_years)[0]
        if abs(pen - start) > 1e-9:
            moved[metric] = start
    return moved


def _entry_topline(topline: ToplineDrivers | None, hold_years: int) -> ToplineDrivers | None:
    """FON-122 follow-up (Sam, 2026-11-26) — the entry run's topline, or ``None``
    when the deal's own already is it.

    Sam's QA: the undisplaced Year 1 still carried the penetration RAMP (Year 1
    ADR $263 against a T-12 of $233), so the entry cap stripped the renovation's
    disruption but kept its upside. The entry basis is Year 1 AT the T-12's own
    occupancy and ADR: each metric whose today's index is known runs Year 1 at
    that index — no movement toward the stabilized penetration, whether the
    straight line, an analyst's ramp or a by-year target would move it. Held
    through the Year-1 per-year override, which the engine applies before any
    ramp; nothing else about the topline changes, and the deal's own years are
    never run on it. The benchmark's own Year-1 level (the comp set grown by the
    year's market growth) is kept: the index is what is held."""
    if topline is None:
        return None
    moved = _year_one_penetration_moves(topline, hold_years)
    if not moved:
        return None
    update: dict[str, Any] = {}
    for metric, key in (("occupancy", "penetration_occ_by_year"), ("adr", "penetration_adr_by_year")):
        if metric in moved:
            current = list(getattr(topline, key))
            update[key] = [moved[metric], *current[1:]]
    return topline.model_copy(update=update)


def _entry_context(
    base: dict[str, Any], topline: ToplineDrivers | None, entry_year: RevenueProjectionYear
) -> EntryContext:
    """FON-130 — the facts behind the sentences under the Entry NOI. The index is
    claimed only when BOTH entry-year metrics are today's index × the benchmark's
    own Year 1 level, checked by arithmetic: an explicit Year 1 value, a missing
    index, the 95% occupancy cap or a RevPAR uplift each leave it unsaid."""
    statement = base.get(T12_STATEMENT_KEY) or {}
    t12 = statement.get("level")
    fee_source = (base.get("__sources__") or {}).get("mgmt_fee_pct")
    facts: dict[str, Any] = {}
    bench = next((b for b in topline.benchmark_by_year if b.year == 1), None) if topline is not None else None
    if topline is not None and bench is not None and topline.benchmark_level != "none":
        occ, adr = topline.start_index_occ, topline.start_index_adr
        held = (
            occ is not None and adr is not None and bench.occupancy is not None and bench.adr is not None
            and math.isclose(entry_year.occupancy, bench.occupancy * occ / 100.0, rel_tol=1e-6)
            and math.isclose(entry_year.adr, bench.adr * adr / 100.0, rel_tol=1e-6)
        )
        if held:
            facts = {
                "index_occ": occ,
                "index_adr": adr,
                "benchmark": topline.benchmark_level.replace("_", " "),
                "benchmark_grown": any(
                    g.year == 1 and (g.occupancy_growth or g.adr_growth) for g in topline.growth_by_year
                ),
            }
    return EntryContext(
        entry_occupancy=entry_year.occupancy,
        entry_adr=entry_year.adr,
        t12_occupancy=t12.occupancy if t12 is not None else None,
        t12_adr=t12.adr if t12 is not None else None,
        fee_contractual=fee_source == SOURCE_MANAGEMENT_AGREEMENT,
        fee_pct_analyst=fee_source == SOURCE_ANALYST_OVERRIDE,
        fee_pct_portfolio=fee_source == SOURCE_PORTFOLIO_PNL,
        t12_statement=bool(statement),
        t12_total_revenue=statement.get("total_revenue"),
        t12_fb_revenue=statement.get("fb_revenue"),
        t12_other_revenue=statement.get("other_revenue"),
        t12_lines=statement.get("lines") or {},
        **facts,
    )


def _entry_basis(
    deal_id: str, base: dict[str, Any], accumulated: dict[str, BaseModel]
) -> tuple[FBRevenueOutput | None, FBRevenueYear | None, EntryContext]:
    """``(entry_revenue, seed_year_one, entry_context)`` for ``ExpenseEngineInput``.

    FON-122 (Sam, 2026-11-23) — the entry NOI's revenue is the deal's with the
    closure and every displacement lever off, built whenever anything suppresses
    Year 1: a closure OR a displacement factor below 1 (one path for both). FON-122
    follow-up (Sam, 2026-11-26) — and with Year 1's penetration held at the T-12's
    own index (:func:`_entry_topline`), built whenever the topline moves it. ``None``
    when Year 1 has none of the three — the projection's own Year 1 is then the
    entry NOI, exactly as before.

    The seed (the cost level later years grow from when Year 1 is displaced) stays
    the UNDISPLACED Year 1 with the deal's own topline, ramp included, so the
    projection's ``years[]`` never move with the entry basis."""
    closed = _closed_months_for(base) > 0
    displaced = _year_one_displaced(accumulated)
    payload = _build_input_for("revenue", deal_id, base, accumulated)
    held = _entry_topline(payload.topline, payload.hold_years)
    if not closed and not displaced and held is None:
        return None, None, _entry_context(base, payload.topline, accumulated["revenue"].years[0])

    entry_years: list[RevenueProjectionYear] = []

    def run(update: dict[str, Any]) -> FBRevenueOutput:
        revenue = RevenueEngine().run(payload.model_copy(update=update))
        entry_years.append(revenue.years[0])  # the entry run is the last one made
        return FBRevenueEngine().run(_build_input_for("fb", deal_id, base, {"revenue": revenue}))

    undisplaced = run(_UNDISPLACED_REVENUE) if displaced or held is None else None
    entry = run({**_UNDISPLACED_REVENUE, "topline": held}) if held is not None else undisplaced
    seed = undisplaced.years[0] if displaced and undisplaced is not None else None
    return entry, seed, _entry_context(base, payload.topline, entry_years[-1])


def _expense_revenue_basis(
    deal_id: str, base: dict[str, Any], accumulated: dict[str, BaseModel]
) -> tuple[dict[str, BaseModel], dict[int, float], BaseModel | None]:
    """``(what costs are priced on, months-open shares, the revenue actually earned)``.

    Sam, 2026-11-04: the closed months before an opening carry no operating costs
    (pre-opening costs are the analyst's input). Costs are priced on the same deal
    without the closure, with its displacement kept: only a schedule's or PIP's months
    inside the closure go, since they describe months that sell nothing. A fully closed Year 1
    has no revenue to seed a ratio, so it seeds from the hotel open and undisplaced.
    ``ExpenseEngine._closed_year`` then brings the years the closure touches to what
    they earned. No closure → the accumulated engines as they are.
    """
    from ..engines.revenue import MONTHS_PER_YEAR, months_open_shares
    from .topline import closed_months_for

    closed = closed_months_for(base)
    if closed <= 0:
        return accumulated, {}, None
    payload = _build_input_for("revenue", deal_id, base, accumulated)
    analyst_schedule = list(payload.renovation_displacement_schedule or [])
    open_periods = [
        p.model_copy(update={"start_month": max(p.start_month, closed + 1)})
        for p in analyst_schedule
        if p.end_month > closed
    ]
    # A schedule switches the other levers off, in the run this prices and the real one.
    update = (
        _UNDISPLACED_REVENUE | {"renovation_displacement_schedule": open_periods}
        if analyst_schedule
        else {"closed_months": 0, "pip_closed_months": closed}
    )
    revenue = RevenueEngine().run(payload.model_copy(update=update))
    if closed >= MONTHS_PER_YEAR:
        seed = RevenueEngine().run(payload.model_copy(update=_UNDISPLACED_REVENUE))
        revenue = revenue.model_copy(update={"years": [seed.years[0], *revenue.years[1:]]})
    fb = FBRevenueEngine().run(_build_input_for("fb", deal_id, base, {"revenue": revenue}))
    return (
        {**accumulated, "revenue": revenue, "fb": fb},
        months_open_shares(closed, payload.hold_years),
        accumulated["fb"],
    )


def _full_year_noi_by_year(
    deal_id: str, base: dict[str, Any], accumulated: dict[str, BaseModel], noi_by_year: list[float]
) -> list[float]:
    """The NOI a sale or a refinance is sized on when the hotel is closed until its
    opening: a partly open year reads as the open hotel, because a buyer or lender
    underwrites a full year; every other year is its own NOI. ``[]`` with no closure."""
    _, shares, _actual = _expense_revenue_basis(deal_id, base, accumulated)
    if not shares:
        return []
    as_if_open = ExpenseEngine().run(
        _build_input_for("expense", deal_id, base, accumulated).model_copy(
            update={"open_shares_by_year": {}, "actual_revenue": None, "actual_occupancy_by_year": None, "entry_revenue": None}
        )
    )
    return [
        as_if_open.years[i].noi if 0.0 < shares.get(i + 1, 1.0) < 1.0 else noi
        for i, noi in enumerate(noi_by_year)
    ]


def _build_input_for(
    engine_name: str,
    deal_id: str,
    base: dict[str, Any],
    accumulated: dict[str, BaseModel],
) -> BaseModel:
    """Materialize the typed Pydantic input for ``engine_name``.

    Raises :class:`MissingIdentityInputsError` (never a bare ``KeyError``)
    when an identity input this engine reads is absent from ``base`` — the
    persisting runners refuse before reaching here; the in-memory chains
    (returns preview, pricing) let it propagate to the app-level handler,
    which answers 422 with the missing fields.
    """
    needed = _ENGINE_DIRECT_IDENTITY_INPUTS.get(engine_name, frozenset()) & set(
        missing_identity_inputs(base)
    )
    if needed:
        raise MissingIdentityInputsError(tuple(sorted(needed)))
    if engine_name == "revenue" and (basis_missing := missing_revenue_basis(base)):
        raise MissingRevenueBasisError(basis_missing)
    deal_uuid = _coerce_uuid(deal_id)

    if engine_name == "revenue":
        # Wave 2 P2.1 — institutional revenue segmentation. The loader
        # populates ``base["segments"]`` with a list[dict] when the
        # deal has an STR_SEGMENTATION extraction; otherwise it's
        # empty and the engine runs the legacy single-line path.
        seg_dicts = base.get("segments") or []
        # Analyst overrides that landed AFTER the seed (rare — the
        # loader already merged them when building the seed) get
        # re-applied here so a late-arriving override on a deal that
        # didn't have an STR Segmentation report at seed time still
        # surfaces. When no seed exists and only an override is
        # present we can't synthesize a partial segment list — the
        # validator would reject mix_pct < 1.0 — so a standalone
        # override without an STR extraction is a no-op (analyst
        # needs to upload the STR report first).
        post_seed_overrides = base.get("segments_overrides") or {}
        if seg_dicts and post_seed_overrides:
            for s in seg_dicts:
                seg_overrides = post_seed_overrides.get(s["name"])
                if not seg_overrides:
                    continue
                for field, value in seg_overrides.items():
                    if field in _SEGMENT_FIELDS:
                        s[field] = value
        segments = [RevenueSegment(**s) for s in seg_dicts]
        # Review M-4 — the engine compounds the RESOLVED per-year lists; a
        # revenue input built without them (the topline step did not run)
        # would silently compound the 0.0 scalar fallback below. Fail loud.
        if not isinstance(base.get("occupancy_growth_by_year"), list) or not isinstance(
            base.get("adr_growth_by_year"), list
        ):
            raise ValueError(
                "revenue input needs the resolved per-year growth lists "
                "(occupancy_growth_by_year / adr_growth_by_year from _apply_topline)"
            )
        return RevenueEngineInput(
            deal_id=deal_uuid,
            keys=base["keys"],
            starting_occupancy=base["starting_occupancy"],
            starting_adr=base["starting_adr"],
            # FON-116 / FON-117 (topline v2) — the scalars are the analyst's
            # all-years shorthand only; the engine compounds the RESOLVED
            # per-year lists (``None`` = held flat) and drives each year off
            # ``topline`` (benchmark × penetration × ramp).
            occupancy_growth=_optional_rate(base.get("occupancy_growth")) or 0.0,
            adr_growth=_optional_rate(base.get("adr_growth")) or 0.0,
            occupancy_growth_by_year=base.get("occupancy_growth_by_year"),
            adr_growth_by_year=base.get("adr_growth_by_year"),
            topline=(
                ToplineDrivers.model_validate(base["topline"])
                if base.get("topline") is not None
                else None
            ),
            # FON-116 staged rollout (temporary) — which topline mode the
            # loader ran, and the growth-only per-year growth record.
            topline_mode=base.get(TOPLINE_MODE_KEY),
            growth_provenance=[
                GrowthYear.model_validate(g) for g in (base.get(GROWTH_PROVENANCE_KEY) or [])
            ],
            fb_revenue_per_occupied_room=base["fb_revenue_per_occupied_room"],
            other_revenue_pct_of_rooms=base["other_revenue_pct_of_rooms"],
            # Sam QA #11: when the deal has an extracted T-12 with a
            # distinct Resort Fees line, the loader stashes the Y1
            # actual on ``base["starting_resort_fees"]``. Default 0
            # leaves the engine emitting the Resort Fees column at
            # zero so the UI hides the row on legacy deals.
            starting_resort_fees=base.get("starting_resort_fees", 0.0),
            resort_fees_growth=base.get("resort_fees_growth", base.get("revpar_growth", 0.03)),
            # Financials Projections panel (opt-in). When set, the engine
            # builds resort-fee revenue bottom-up from per-night × occupied
            # room-nights × capture ramp, replacing ``starting_resort_fees``.
            # All default to None → the flat anchor path is unchanged.
            resort_fee_per_night=_coerce_resort_fee_per_night(
                base.get("resort_fee_per_night")
            ),
            resort_fee_capture_y1=_coerce_capture_pct(
                base.get("resort_fee_capture_y1")
            ),
            resort_fee_capture_y2=_coerce_capture_pct(
                base.get("resort_fee_capture_y2")
            ),
            resort_fee_capture_y3=_coerce_capture_pct(
                base.get("resort_fee_capture_y3")
            ),
            hold_years=base["hold_years"],
            # Y1 renovation/PIP displacement (Eshan v2 QA). Defaults
            # come from ``_load_engine_inputs`` which sets non-zero
            # values when the capital engine carries a renovation
            # budget. Pass 0 explicitly when there's no PIP so the
            # engine behaves identically to pre-displacement code.
            y1_occupancy_displacement_pct=base.get(
                "y1_occupancy_displacement_pct", 0.0
            ),
            y1_adr_displacement_pct=base.get(
                "y1_adr_displacement_pct", 0.0
            ),
            segments=segments,
            pip_displacement=_build_pip_displacement(base),
            # Sam, 2026-10-15 — the explicit renovation displacement schedule
            # (empty unless the analyst entered one; wins over the two levers
            # above inside the engine).
            renovation_displacement_schedule=_coerce_renovation_schedule(base),
            # Sam, 2026-11-04 — closed until the opening date: those months earn
            # nothing.
            closed_months=_closed_months_for(base),
            # FON-41 #2 — the projection calendar anchor. The SAME date the
            # timeline engine is built on (below), so "Year 1 — 2025" on the
            # statement and "Hotel Purchase 2025-09-30" on the timeline can
            # never disagree. Absent → the engine emits no calendar and the
            # statement shows the ordinal alone.
            acquisition_close_date=(
                str(base["acquisition_close_date"])
                if base.get("acquisition_close_date") not in (None, "")
                else None
            ),
        )

    if engine_name == "fb":
        return FBRevenueInput(
            deal_id=deal_uuid,
            revenue=accumulated["revenue"],
            hotel_type=base.get("hotel_type", "full"),
            fb_ratio=base.get("fb_ratio"),
            other_ratio=base.get("other_ratio"),
        )

    if engine_name == "expense":
        expense_basis, open_shares, actual_revenue = _expense_revenue_basis(deal_id, base, accumulated)
        # FON-122 (Sam, 2026-11-23 / 2026-11-26) — the entry NOI's revenue: no
        # closure, no displacement, Year 1 at today's index (no ramp),
        # built when any of the three would move Year 1 (one path for all).
        entry_revenue, seed_year_one, entry_context = _entry_basis(deal_id, base, accumulated)
        return ExpenseEngineInput(
            deal_id=deal_uuid,
            revenue=expense_basis["fb"],
            open_shares_by_year=open_shares,
            t12_period_end=base.get("t12_period_end"),
            t12_months_before_close=base.get("t12_months_before_close"),
            # FON-122 — the basis statement's stated NOI before reserve (its
            # EBITDA line), for the in-place (T-12) cap; absent → no cap, never invented.
            t12_ebitda=_optional_float(base.get("__t12_ebitda__")),
            entry_context=entry_context,
            actual_revenue=actual_revenue,
            actual_occupancy_by_year=_occupancy_by_year(accumulated) if actual_revenue is not None else None,
            entry_revenue=entry_revenue,
            seed_year_one=seed_year_one,
            hotel_type=base.get("hotel_type", "full"),
            mgmt_fee_pct=base["mgmt_fee_pct"],
            ffe_reserve_pct=base["ffe_reserve_pct"],
            expense_growth=base["expense_growth"],
            # Financials Projections panel (opt-in). When set, the
            # undistributed ("other") expense category grows at this rate
            # instead of ``expense_growth``. None → unchanged behavior.
            other_expense_growth=_coerce_other_expense_growth(
                base.get("other_expense_growth")
            ),
            # Sam #9 — opt-in incentive management fee (fraction of GOP after
            # the base fee). Absent → None → no incentive fee, byte-identical.
            incentive_mgmt_fee_pct_of_gop=_coerce_incentive_mgmt_fee_pct(
                base.get(INCENTIVE_MGMT_FEE_KEY)
            ),
            grow_opex_independently=base["grow_opex_independently"],
            # Benchmark overrides populated by `_load_engine_inputs`
            # from the CBRE / brand catalog. Previously dropped before
            # construction so brand-specific ratios never made it into
            # the projection.
            overrides=base.get("overrides") or {},
            # When the deal has an extracted T-12, the engine prefers
            # actuals over USALI benchmark ratios for Year 1. Loaded by
            # ``_load_engine_inputs`` below; absent on demo deals.
            t12_actuals=base.get("t12_expense_actuals", {}) or {},
            # Sam finding 2c — the T-12 revenue per department, so each T-12
            # departmental expense becomes a cost ratio priced against the
            # projected (displaced, where displaced) department revenue.
            t12_dept_revenue=base.get("t12_dept_revenue", {}) or {},
            # Sam finding 4 — the base fee is contractual (mgmt_fee_pct ×
            # revenue, Year 1 included). Only an analyst's explicit Year-1 fee
            # reaches the engine; the extracted T-12 fee line never does.
            mgmt_fee_y1_override=_analyst_year_one_dollars(base, "mgmt_fee"),
            # Review I-3 — the FF&E reserve, the same rule.
            ffe_reserve_y1_override=_analyst_year_one_dollars(base, "ffe_reserve"),
            # Review R3-I-1 — the management agreement's fee in lieu (or an
            # analyst override of it); absent → no line.
            mgmt_fee_in_lieu_usd=_optional_nonneg(base.get("mgmt_fee_in_lieu_usd")),
            mgmt_fee_in_lieu_escalation=_optional_rate(
                base.get("mgmt_fee_in_lieu_escalation")
            ),
            # FON-41 / FON-59 #3 — the stabilized-year block. The expense engine
            # publishes it (it is the one engine holding revenue AND NOI on the
            # same year index); these are the inputs it cannot derive itself.
            # ``stabilized_occupancy`` is EXACTLY what the debt engine is passed
            # for its stabilized DSCR / debt yield, so both resolve one year.
            occupancy_by_year=_occupancy_by_year(expense_basis),
            adr_by_year=_adr_by_year(expense_basis),
            stabilized_occupancy=_stabilized_occupancy_assumption(base),
            stabilization_year=_coerce_stabilization_year(
                base.get(STABILIZATION_YEAR_KEY)
            ),
            # FON-98 — the anchor inputs (reopening date → Year 3 after the
            # first full operating year after reopening; else after close).
            **_stabilization_anchor_kwargs(base),
            # E-016 — analyst per-line projection methods. Empty → the
            # engine's default per-line behaviour (byte-identical); ``keys``
            # rides along only when a method needs it (POR / PAR).
            **_projection_method_kwargs(base),
        )

    if engine_name == "capital":
        # FON-67 — an explicit senior loan reconciles the stack to a source
        # model; None (absent / blank) keeps LTV sizing.
        _senior = base.get("senior_loan_amount")
        senior_loan_amount = (
            float(_senior)
            if _senior not in (None, "") and float(_senior) > 0
            else None
        )
        # FON-71 follow-up — renovation contingency percent (of hard costs).
        # Arrives as a top-level field_override scalar; absent → 0.0 (no fold-in,
        # byte-identical).
        _rcp = base.get("renovation_contingency_pct")
        try:
            renovation_contingency_pct = (
                float(_rcp) if _rcp not in (None, "") else 0.0
            )
        except (TypeError, ValueError):
            renovation_contingency_pct = 0.0
        return CapitalEngineInput(
            deal_id=deal_uuid,
            purchase_price=base["purchase_price"],
            keys=base["keys"],
            renovation_budget=base.get("renovation_budget", 0.0),
            soft_costs=base.get("soft_costs", 0.0),
            contingency=base.get("contingency", 0.0),
            working_capital=base.get("working_capital", 0.0),
            insurance_reserve=base.get("insurance_reserve", 0.0),
            closing_costs_pct=base.get("closing_costs_pct", 0.02),
            # FON-63 — the senior loan fee is the DEBT TAB's origination fee.
            # Reading the resolved tranche fee (seed, or the analyst's edit)
            # is what makes Sources & Uses, Total Uses, equity and LTC move
            # when the fee is changed where it is owned.
            loan_costs_pct=_resolved_senior_origination_fee_pct(base) / 100.0,
            senior_loan_amount=senior_loan_amount,
            # Funded, priced junior tranches (the Debt tab's PACE loan) are
            # sources at close — the same resolution the debt engine runs.
            junior_debt=[
                JuniorDebtFunding(
                    label=t.label or t.kind,
                    amount=t.loan_amount,
                    origination_fee_pct=t.origination_fee_pct,
                )
                for t in funded_junior_tranches(base.get("debt_stack_overrides"))
            ],
            ltv=base["ltv"],
            debt_basis="purchase",
            renovation_contingency_pct=renovation_contingency_pct,
        )

    if engine_name == "debt":
        capital_out = accumulated["capital"]
        expense_out = accumulated["expense"]
        noi_by_year = [yr.noi for yr in expense_out.years]
        # FON-67 — reconciliation input: pin the operating NOI path to the
        # source model's schedule when the analyst provides it (list override).
        # ``noi_from_expense_engine`` is PROVENANCE ONLY — no calculation reads
        # it. It tells the engine whether it may honestly assert
        # ``traces_to="expense.years[i].noi"`` on the traces that consume this
        # series; once the pin replaces it, that claim would be false.
        noi_from_expense_engine = True
        _noi_ovr = base.get("noi_override_by_year")
        if isinstance(_noi_ovr, list) and _noi_ovr:
            try:
                noi_by_year = [float(x) for x in _noi_ovr]
                noi_from_expense_engine = False
            except (TypeError, ValueError):
                pass
        # FON-72 follow-up — stabilized-year signal for the stabilized credit
        # metrics. The revenue engine's projected occupancy path + the deal's
        # stabilized-occupancy assumption let the debt engine key the stabilized
        # year off occupancy (the approved definition). Best-effort: absent the
        # revenue output the debt engine falls back to the NOI plateau.
        revenue_out = accumulated.get("revenue")
        occupancy_by_year = (
            [yr.occupancy for yr in revenue_out.years]
            if revenue_out is not None and getattr(revenue_out, "years", None)
            else None
        )
        _stab_occ = base.get("starting_occupancy")
        try:
            stabilized_occupancy = (
                float(_stab_occ) if _stab_occ not in (None, "") else None
            )
        except (TypeError, ValueError):
            stabilized_occupancy = None
        # FON-72 follow-up — Completion Guarantee covenant status (qualitative).
        _cg = base.get("debt.completion_guarantee")
        completion_guarantee = (
            _cg if _cg in ("required", "in_place", "not_required") else None
        )
        return DebtEngineInputExt(
            deal_id=deal_uuid,
            # The senior the capital engine sized, and (FON-63) the deal basis
            # for the multi-tranche stack's LTV / LTC — one mapping, shared
            # with the price re-sizing every purchase-price flex runs.
            **debt_sizing_inputs(capital_out, base.get("purchase_price")),
            ltv=base["ltv"],
            interest_rate=base["interest_rate"],
            term_years=base["term_years"],
            amortization_years=base["amortization_years"],
            interest_only_years=base.get("interest_only_years", 0),
            noi_by_year=noi_by_year,
            refi_noi_by_year=(
                _full_year_noi_by_year(deal_id, base, accumulated, noi_by_year)
                if noi_from_expense_engine
                else []
            ),
            noi_from_expense_engine=noi_from_expense_engine,
            # FON-63 — analyst per-tranche edits (Senior rate/principal/amort,
            # activated PACE, etc.) layered over the default stack.
            debt_stack_overrides=base.get("debt_stack_overrides"),
            # The sale the loan is repaid at — the SAME selected exit the
            # returns engine prices (override clamped to hold × 12, else
            # hold × 12), so Balance at Exit is the payoff Returns deducts.
            hold_years=int(base["hold_years"]),
            exit_month=_selected_exit_month(base),
            # FON-63 — seed the senior tranche's origination fee from the deal's
            # own senior loan fee so Debt renders 1.50% / $354,900, not 0.00%/$0.
            # An analyst edit on the same field is layered over this seed.
            senior_origination_fee_pct=_seed_senior_origination_fee_pct(base),
            # FON-63 — monthly SOFR forward curve + senior spread for a
            # floating senior priced off market data instead of a flat rate.
            sofr_curve=(
                [float(x) for x in base["sofr_curve"]]
                if isinstance(base.get("sofr_curve"), list) and base["sofr_curve"]
                else None
            ),
            senior_spread_pct=(
                float(base["senior_spread_pct"])
                if base.get("senior_spread_pct") not in (None, "")
                else None
            ),
            # FON-72 follow-up — stabilized-year signal + Completion Guarantee.
            occupancy_by_year=occupancy_by_year,
            stabilized_occupancy=stabilized_occupancy,
            stabilization_year=_coerce_stabilization_year(
                base.get(STABILIZATION_YEAR_KEY)
            ),
            # FON-98 — same anchor inputs as the expense engine, so Debt's
            # stabilized DSCR / debt yield read the same default year.
            **_stabilization_anchor_kwargs(base),
            completion_guarantee=completion_guarantee,
        )

    if engine_name == "returns":
        capital_out = accumulated["capital"]
        debt_out = accumulated["debt"]
        expense_out = accumulated["expense"]
        noi_by_year = [yr.noi for yr in expense_out.years]
        # FON-67 — reconciliation input: pin the operating NOI path to the
        # source model's schedule when the analyst provides it (list override).
        # ``noi_from_expense_engine`` is PROVENANCE ONLY — no calculation reads
        # it. It tells the engine whether it may honestly assert
        # ``traces_to="expense.years[i].noi"`` on the traces that consume this
        # series; once the pin replaces it, that claim would be false.
        noi_from_expense_engine = True
        _noi_ovr = base.get("noi_override_by_year")
        if isinstance(_noi_ovr, list) and _noi_ovr:
            try:
                noi_by_year = [float(x) for x in _noi_ovr]
                noi_from_expense_engine = False
            except (TypeError, ValueError):
                pass
        assumptions = ModelAssumptions(
            purchase_price=base["purchase_price"],
            ltv=base["ltv"],
            interest_rate=base["interest_rate"],
            amortization_years=base["amortization_years"],
            loan_term_years=base["term_years"],
            hold_years=base["hold_years"],
            exit_cap_rate=base["exit_cap_rate"],
            revpar_growth=base["revpar_growth"],
            expense_growth=base["expense_growth"],
            selling_costs_pct=base["selling_costs_pct"],
            transfer_tax_pct=base.get("transfer_tax_pct", 0.0),
            closing_costs_pct=base["closing_costs_pct"],
        )
        # FON-67 — forward the debt engine's phased debt service + refinance
        # cash-out + post-refi exit balance, plus (FON-118) the per-month
        # senior balance and the post-refi balance that price the payoff of
        # every sale at its own month. One mapping (``returns_debt_inputs``),
        # shared with the sensitivity financing grid. All default to the
        # single-phase values when no refi is modeled.
        # The loan funded at close and the equity ride in the same mapping
        # (``returns_financing_inputs``), which the purchase-price flexes
        # reuse so a cell at another price is a real re-sized deal.
        debt_returns_fields = returns_financing_inputs(capital_out, debt_out)
        # FON-67 — date-based IRR timing: a `refi_month` override (months from
        # acquisition) places the cash-out at its actual time (month 30 → 2.5y).
        # None keeps the cash-out at its year-end, so the IRR is unchanged.
        _dso = base.get("debt_stack_overrides") or {}
        _refi_month = _dso.get("refi_month") if isinstance(_dso, dict) else None
        try:
            refi_time_years = (
                float(_refi_month) / 12.0
                if _refi_month is not None and float(_refi_month) > 0
                else None
            )
        except (TypeError, ValueError):
            refi_time_years = None
        # FON-44 (R-059) — the exit NOI basis. Only the ``stabilized`` basis
        # reads a stabilized year: the analyst's ``stabilization_year`` wins,
        # else the same occupancy-first signal the debt / expense engines use.
        exit_noi_basis = _coerce_exit_noi_basis(base.get(EXIT_NOI_BASIS_KEY))
        stabilized_year: int | None = None
        if exit_noi_basis == "stabilized":
            stabilized_year = _coerce_stabilization_year(
                base.get(STABILIZATION_YEAR_KEY)
            )
            if stabilized_year is None:
                _stab_idx = resolve_stabilized_year_index(
                    occupancy_by_year=_occupancy_by_year(accumulated),
                    stabilized_occupancy=_stabilized_occupancy_assumption(base),
                    noi_by_year=noi_by_year,
                    # FON-98 — the same anchor the expense / debt engines use.
                    **_stabilization_anchor_kwargs(base),
                )
                stabilized_year = _stab_idx + 1 if _stab_idx is not None else None
        _lookback = base.get(EXIT_CAP_LOOKBACK_KEY) or {}
        return ReturnsEngineInputExt(
            deal_id=deal_uuid,
            assumptions=assumptions,
            # Lookback anchor of the comp-derived exit cap (recorded so a
            # re-run diff can explain an exit-cap move; never read by math).
            exit_cap_comp_lookback_anchor=_lookback.get("date"),
            exit_cap_comp_lookback_anchor_source=_lookback.get("source"),
            year_one_noi=noi_by_year[0],
            noi_by_year=noi_by_year,
            exit_noi_by_year=(
                _full_year_noi_by_year(deal_id, base, accumulated, noi_by_year)
                if noi_from_expense_engine
                else []
            ),
            noi_from_expense_engine=noi_from_expense_engine,
            exit_noi_basis=exit_noi_basis,
            stabilized_year=stabilized_year,
            # Loan funded at close (senior + junior), equity and every debt
            # field the returns engine reads.
            **debt_returns_fields,
            refi_time_years=refi_time_years,
            # FON-67 — reconciliation overrides: pin the exit-year terminal NOI
            # (for the reversion) to the source model's stabilized NOI when set.
            terminal_noi_override=(
                float(base["terminal_noi_override"])
                if base.get("terminal_noi_override") not in (None, "")
                else None
            ),
            deferred_capital=float(base.get("deferred_capital") or 0.0),
            deferred_capital_year=(
                int(float(base["deferred_capital_year"]))
                if base.get("deferred_capital_year") not in (None, "")
                else None
            ),
            acquisition_month_offset=(
                max(0, min(11, int(float(base["acquisition_month_offset"]))))
                if base.get("acquisition_month_offset") not in (None, "")
                else 0
            ),
            # FON-67 — off-cycle disposition month (e.g. a 52-month hold).
            exit_month_override=_exit_month_override(base),
            # FON-121 review I1 — why a stored month offset is not applied.
            timing_note=base.get(DEAL_YEAR_TIMING_NOTE_KEY),
            # FON-67 — explicit per-month equity draw schedule.
            equity_draw_schedule=(
                [float(x) for x in base["equity_draw_schedule"]]
                if isinstance(base.get("equity_draw_schedule"), list)
                and base["equity_draw_schedule"]
                else []
            ),
            # FON-118 — a development-like deal labels the rows inside the
            # analyst-stated construction window; never changes a number.
            development_like=is_development_like(base.get(DEAL_TYPE_KEY)),
            construction_end_month=_construction_end_month(base),
        )

    if engine_name == "sensitivity":
        # Reuse the returns engine input as the base; flex two assumptions per
        # spec and re-run the returns engine across each grid.
        returns_input = _build_input_for(
            "returns", deal_id, base, accumulated
        )
        # mypy: returns_input is ReturnsEngineInputExt by construction
        assert isinstance(returns_input, ReturnsEngineInputExt)
        a = returns_input.assumptions

        def _cl(vals: list[float], lo: float, hi: float) -> list[float]:
            return [max(lo, min(hi, round(v, 6))) for v in vals]

        # Symmetric 5-point ranges centred on the base value, so the base case
        # is always the middle cell (highlighted in the UI).
        ec_v = _cl([a.exit_cap_rate - 0.01, a.exit_cap_rate - 0.005, a.exit_cap_rate,
                    a.exit_cap_rate + 0.005, a.exit_cap_rate + 0.01], 0.001, 0.5)
        rp_v = _cl([a.revpar_growth - 0.02, a.revpar_growth - 0.01, a.revpar_growth,
                    a.revpar_growth + 0.01, a.revpar_growth + 0.02], -0.49, 0.49)
        pp_v = _cl([a.purchase_price * m for m in (0.95, 0.975, 1.0, 1.025, 1.05)],
                   1.0, 1e13)

        # Financing axes (FON-53). Re-sizing the loan changes equity, so the
        # loan range is clamped to keep equity positive (≤ 90% of total capital).
        capital_out = accumulated["capital"]
        total_capital = capital_out.total_capital
        base_loan = capital_out.debt_amount
        debt_input = _build_input_for("debt", deal_id, base, accumulated)
        assert isinstance(debt_input, DebtEngineInputExt)
        # The purchase-price grids re-size the deal per row: the capital input
        # is what turns a price into closing costs, a loan and an equity cheque.
        capital_input = _build_input_for("capital", deal_id, base, accumulated)
        assert isinstance(capital_input, CapitalEngineInput)
        loan_v = _cl([base_loan * m for m in (0.9, 0.95, 1.0, 1.05, 1.1)],
                     1.0, 0.9 * total_capital)
        rate_v = _cl([a.interest_rate - 0.01, a.interest_rate - 0.005, a.interest_rate,
                      a.interest_rate + 0.005, a.interest_rate + 0.01], 0.02, 0.12)

        # FON-53 — the sensitivities the Scenario Analysis dropdown offers. The
        # first two flex levers the returns engine re-prices on directly (exit
        # cap, RevPAR growth). The four purchase-price grids re-size the deal
        # per price row (capital + debt engines re-run: closing costs, loan,
        # equity, debt service and payoff all follow the price) — a price is
        # not a field the returns input can swap alone. The last two are true financing
        # grids: mode="financing" re-runs the Debt engine per cell (loan amount ×
        # rate), recomputing equity + debt service — not the flat grid you'd get
        # flexing LTV on the returns input alone.
        #
        # Still pending Sam's definitions (asked on FON-53): WDP (needs the
        # partnership waterfall per cell + which metric it maps to) and the
        # literal "Sale Price" axis semantics.
        specs = [
            SensitivitySpec(key="irr_exit_revpar",
                            label="Levered IRR — Exit Cap × RevPAR Growth",
                            row_variable="exit_cap_rate", row_values=ec_v,
                            col_variable="revpar_growth", col_values=rp_v,
                            metric="levered_irr"),
            SensitivitySpec(key="em_exit_revpar",
                            label="Equity Multiple — Exit Cap × RevPAR Growth",
                            row_variable="exit_cap_rate", row_values=ec_v,
                            col_variable="revpar_growth", col_values=rp_v,
                            metric="equity_multiple"),
            SensitivitySpec(key="irr_price_exit",
                            label="Levered IRR — Purchase Price × Exit Cap",
                            row_variable="purchase_price", row_values=pp_v,
                            col_variable="exit_cap_rate", col_values=ec_v,
                            metric="levered_irr"),
            SensitivitySpec(key="em_price_exit",
                            label="Equity Multiple — Purchase Price × Exit Cap",
                            row_variable="purchase_price", row_values=pp_v,
                            col_variable="exit_cap_rate", col_values=ec_v,
                            metric="equity_multiple"),
            SensitivitySpec(key="irr_price_revpar",
                            label="Levered IRR — Purchase Price × RevPAR Growth",
                            row_variable="purchase_price", row_values=pp_v,
                            col_variable="revpar_growth", col_values=rp_v,
                            metric="levered_irr"),
            SensitivitySpec(key="em_price_revpar",
                            label="Equity Multiple — Purchase Price × RevPAR Growth",
                            row_variable="purchase_price", row_values=pp_v,
                            col_variable="revpar_growth", col_values=rp_v,
                            metric="equity_multiple"),
            SensitivitySpec(key="irr_loan_rate",
                            label="Levered IRR — Loan Amount × Loan Rate",
                            row_variable="loan_amount", row_values=loan_v,
                            col_variable="interest_rate", col_values=rate_v,
                            metric="levered_irr", mode="financing"),
            SensitivitySpec(key="em_loan_rate",
                            label="Equity Multiple — Loan Amount × Loan Rate",
                            row_variable="loan_amount", row_values=loan_v,
                            col_variable="interest_rate", col_values=rate_v,
                            metric="equity_multiple", mode="financing"),
            # FON-68 step 5 — the Returns tab's third grid (Year-1 Cash-on-Cash).
            # Year-1 CoC = Year-1 cash-flow-after-debt ÷ equity, so it is flat
            # against exit cap / RevPAR growth (both bite in later years) — it
            # only moves with the financing: a bigger loan cuts equity + lifts
            # debt service, a higher rate lifts debt service. So this is a true
            # financing grid (mode="financing", loan amount × loan rate), the
            # only pair of axes CoC actually varies across.
            SensitivitySpec(key="coc_loan_rate",
                            label="Year-1 Cash-on-Cash — Loan Amount × Loan Rate",
                            row_variable="loan_amount", row_values=loan_v,
                            col_variable="interest_rate", col_values=rate_v,
                            metric="year_one_coc", mode="financing"),
        ]
        return SensitivityInput(
            deal_id=deal_uuid,
            base_returns_input=returns_input,
            row_variable="exit_cap_rate",
            row_values=ec_v,
            col_variable="revpar_growth",
            col_values=rp_v,
            metric="levered_irr",
            specs=specs,
            base_debt_input=debt_input,
            base_capital_input=capital_input,
            total_capital=total_capital,
        )

    if engine_name == "partnership":
        capital_out = accumulated["capital"]
        returns_out = accumulated["returns"]
        # The returns engine emits the levered cash-flow series; strip
        # the Year 0 (-equity) entry so we feed annual project cash.
        flows = returns_out.cash_flows[1:] if returns_out.cash_flows else []
        if not flows:
            # Defensive fallback: synthesize a flat annual cash flow.
            flows = [returns_out.equity_multiple * capital_out.equity_amount / max(1, base["hold_years"])]
        # B5 — the deal's OWN terms only (partnership document / analyst
        # entries; tier count and per-index tombstones applied by the
        # builder). ``run_single_engine`` refuses the engine before this point
        # when the deal does not carry the full set.
        terms = partnership_terms(base)
        if not terms.applicable:
            raise ValueError(terms.refusal_message())
        waterfall = list(terms.tiers)
        # FON-66 (Sam) — the partner IRRs run on the SAME monthly cash flows
        # as the deal IRR whenever the Returns engine published its levered
        # monthly series, so an LP can reconcile the two; the annual waterfall
        # (year-end flows, annual IRR) is the fallback when no monthly series
        # exists. An explicit ``waterfall_period`` override forces either —
        # "annual" keeps the legacy timing on a deal that has monthly flows.
        monthly_flows = list(getattr(returns_out, "levered_monthly", []) or [])
        _period_override = str(base.get("waterfall_period") or "").strip().lower()
        if _period_override in ("annual", "monthly"):
            period = _period_override
        else:
            period = "monthly" if monthly_flows else "annual"
        return PartnershipInputExt(
            deal_id=deal_uuid,
            total_equity=capital_out.equity_amount,
            gp_equity_pct=terms.gp_equity_pct,
            lp_equity_pct=terms.lp_equity_pct,
            pref_rate=terms.pref_rate,
            waterfall=waterfall,
            cash_flows=flows,
            # The annual walk's close draw is the annual stream's OWN Year 0
            # (the equity at close net of deferred capital, whose later draws
            # the year rows above already carry) — never the sized equity
            # beside rows that charge part of it again. Equal to
            # ``equity_amount`` on a deal with no deferred capital.
            close_equity=(
                max(0.0, -float(returns_out.cash_flows[0]))
                if returns_out.cash_flows and len(returns_out.cash_flows) > 1
                else None
            ),
            # FON-72 — GP catch-up is opt-in per deal (analyst-set override);
            # defaults False so every existing deal's waterfall is unchanged.
            catch_up=bool(base.get("partnership_catch_up") or False),
            period=period,
            cash_flows_monthly=monthly_flows,
            # The refinance equity contribution as its own gross capital call
            # (the streams carry it netted into its period) — so GP / LP
            # contributions equal the amount charged, in either period mode.
            capital_calls=list(getattr(returns_out, "equity_calls", None) or [])[1:],
            capital_calls_monthly=list(
                getattr(returns_out, "equity_calls_monthly", None) or []
            ),
            close_date=(
                str(base["acquisition_close_date"])
                if base.get("acquisition_close_date") not in (None, "")
                else None
            ),
            # The row count of the Returns annual series the roll-up sits
            # beside (one row per hold year, the sale folded into the last) —
            # the series itself, not a re-parse of ``base['hold_years']``
            # (review 2026-11-29, third pass). The synthesized one-row fallback
            # above is not that series, so it does not set the count here, and
            # the engine ignores a one-element ``cash_flows`` for the same
            # reason (fourth pass) — then ``base['hold_years']`` or nothing.
            hold_years=(
                len(returns_out.cash_flows[1:])
                if returns_out.cash_flows and len(returns_out.cash_flows) > 1
                else (
                    int(float(base["hold_years"]))
                    if base.get("hold_years") not in (None, "")
                    else None
                )
            ),
            # FON-67 — the same month offset the Returns input carries (0 on a
            # deal whose close date sets the deal years), so the partner flows
            # roll up on Returns' own year boundaries.
            acquisition_month_offset=(
                max(0, min(11, int(float(base["acquisition_month_offset"]))))
                if base.get("acquisition_month_offset") not in (None, "")
                else 0
            ),
        )

    if engine_name == "cash_flow":
        # Move 2 — a composed VIEW over the canonical outputs. It re-derives no
        # math; it decomposes the returns engine's cash-flow series into legible
        # line items and reconciles to the cent. Pull only the disposition /
        # phased-capital scalars that live on the assumptions rather than any
        # single engine output, so the unlevered stream ties out for
        # transfer-tax and deferred-capital deals.
        _dc = base.get("deferred_capital")
        _dcy = base.get("deferred_capital_year")
        return CashFlowStatementInput(
            deal_id=deal_uuid,
            capital=accumulated["capital"],
            expense=accumulated["expense"],
            debt=accumulated["debt"],
            returns=accumulated["returns"],
            # B5 — absent when the deal carries no partnership terms (the
            # partnership engine reported ``not_applicable``): the statement
            # then has no distribution lines and says why.
            partnership=accumulated.get("partnership"),
            # FON-66 review — the same offset the Returns and partnership
            # inputs carry, so the monthly levered series rolls up on the
            # partnership engine's year boundaries for the distribution tie.
            acquisition_month_offset=(
                max(0, min(11, int(float(base["acquisition_month_offset"]))))
                if base.get("acquisition_month_offset") not in (None, "")
                else 0
            ),
            transfer_tax_pct=float(base.get("transfer_tax_pct") or 0.0),
            deferred_capital=float(_dc) if _dc not in (None, "") else 0.0,
            deferred_capital_year=(
                int(float(_dcy)) if _dcy not in (None, "") else None
            ),
        )

    raise ValueError(f"unknown engine: {engine_name!r}")


def _coerce_uuid(value: str) -> UUID:
    """The deal id as a UUID. A deal id IS a UUID: a non-UUID string is a
    caller bug and raises ``ValueError`` (the API routes 404 unknown ids
    before any runner is reached). The former uuid5 fallback for demo slugs
    is gone with the demo fork (2026-10-30)."""
    return UUID(str(value))


# ──────────────────────────── Persistence ─────────────────────────────


def _now() -> datetime:
    return datetime.now(UTC)


def _json_dumps(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, BaseModel):
        return value.model_dump_json()
    return json.dumps(value, default=str)


async def _persist_status(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    engine_name: str,
    run_id: str,
    inputs: BaseModel | dict[str, Any] | None,
    started_at: datetime,
) -> str:
    """Insert a ``running`` row; return the row id."""
    row_id = str(uuid4())
    await session.execute(
        text(
            """
            INSERT INTO engine_outputs (
                id, deal_id, tenant_id, run_id, engine_name,
                status, inputs, outputs, error,
                started_at, completed_at, runtime_ms
            ) VALUES (
                :id, :deal, :tenant, :run, :engine,
                'running', :inputs, NULL, NULL,
                :started_at, NULL, NULL
            )
            """
        ),
        {
            "id": row_id,
            "deal": deal_id,
            "tenant": tenant_id,
            "run": run_id,
            "engine": engine_name,
            "inputs": _json_dumps(inputs),
            "started_at": started_at,
        },
    )
    await session.commit()
    return row_id


async def _persist_complete(
    session: AsyncSession,
    *,
    row_id: str,
    tenant_id: str,
    output: BaseModel,
    inputs: BaseModel | dict[str, Any] | None,
    runtime_ms: int,
) -> None:
    await session.execute(
        # tenant_id predicate keeps tenant_middleware / Sentry quiet — see
        # apps/worker/app/tenant_middleware.py.
        text(
            """
            UPDATE engine_outputs
               SET status = 'complete',
                   inputs = :inputs,
                   outputs = :outputs,
                   completed_at = :ts,
                   runtime_ms = :runtime_ms
             WHERE id = :id
               AND tenant_id = :tenant
            """
        ),
        {
            "id": row_id,
            "tenant": str(tenant_id),
            "inputs": _json_dumps(inputs),
            "outputs": _json_dumps(output),
            "ts": _now(),
            "runtime_ms": runtime_ms,
        },
    )
    await session.commit()


async def _persist_failed(
    session: AsyncSession,
    *,
    row_id: str,
    tenant_id: str,
    failure: EngineFailure,
) -> None:
    """Mark the row failed with the typed failure (``failure`` JSON) and its
    message (``error`` text — the column older readers print)."""
    await session.execute(
        # tenant_id predicate keeps tenant_middleware / Sentry quiet — see
        # apps/worker/app/tenant_middleware.py.
        text(
            """
            UPDATE engine_outputs
               SET status = 'failed',
                   error = :error,
                   failure = :failure,
                   completed_at = :ts
             WHERE id = :id
               AND tenant_id = :tenant
            """
        ),
        {
            "id": row_id,
            "tenant": str(tenant_id),
            "error": failure.message,
            "failure": _json_dumps(failure.as_dict()),
            "ts": _now(),
        },
    )
    await session.commit()


async def _persist_failure_row(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    run_id: str,
    failure: EngineFailure,
) -> dict[str, Any]:
    """Insert + fail one engine row in a single step and return the result
    envelope (``run_single_engine``'s failed shape). Used for the refusals
    that never reach an engine: missing identity inputs, a loader error, an
    upstream skip."""
    row_id = await _persist_status(
        session,
        deal_id=str(_coerce_uuid(deal_id)),
        tenant_id=tenant_id,
        engine_name=failure.engine,
        run_id=run_id,
        inputs=None,
        started_at=_now(),
    )
    await _persist_failed(session, row_id=row_id, tenant_id=tenant_id, failure=failure)
    return _failed_result(failure, runtime_ms=0)


async def _persist_not_applicable_row(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    run_id: str,
    refusal: EngineNotApplicable,
) -> dict[str, Any]:
    """Insert one engine row with ``status='not_applicable'`` and the typed
    refusal (``failure`` column, ``error`` left NULL — it is not an error),
    and return the result envelope ``{engine, status, not_applicable,
    runtime_ms}``. No ``failure`` key: :func:`failures_of` never lists it."""
    row_id = await _persist_status(
        session,
        deal_id=str(_coerce_uuid(deal_id)),
        tenant_id=tenant_id,
        engine_name=refusal.engine,
        run_id=run_id,
        inputs=None,
        started_at=_now(),
    )
    await session.execute(
        text(
            """
            UPDATE engine_outputs
               SET status = :status,
                   error = NULL,
                   failure = :failure,
                   completed_at = :ts
             WHERE id = :id
               AND tenant_id = :tenant
            """
        ),
        {
            "id": row_id,
            "tenant": str(tenant_id),
            "status": STATUS_NOT_APPLICABLE,
            "failure": _json_dumps(refusal.as_dict()),
            "ts": _now(),
        },
    )
    await session.commit()
    return {
        "engine": refusal.engine,
        "status": STATUS_NOT_APPLICABLE,
        "not_applicable": refusal.as_dict(),
        "runtime_ms": 0,
    }


def _failed_result(failure: EngineFailure, *, runtime_ms: int) -> dict[str, Any]:
    """The API-facing envelope for a failed engine: ``error`` keeps the
    message (older readers), ``failure`` carries the typed record."""
    return {
        "engine": failure.engine,
        "status": "failed",
        "error": failure.message,
        "failure": failure.as_dict(),
        "runtime_ms": runtime_ms,
    }


def _load_error_failure(engine_name: str, exc: BaseException) -> EngineFailure:
    """The user-facing ``load_error`` record. Generic text plus the exception
    TYPE only: ``str(exc)`` can carry a connection string or SQL and goes to
    the logger / ``report_alert`` (``_report_load_error``), never to the API."""
    return EngineFailure(
        engine=engine_name,
        reason=ReasonCode.LOAD_ERROR,
        message=(
            f"The model did not run: reading the deal's data failed "
            f"({type(exc).__name__}). The failure has been reported; "
            f"run the model again once it is resolved."
        ),
        exception_type=type(exc).__name__,
    )


def _report_load_error(
    exc: BaseException, *, deal_id: str, tenant_id: str, run_id: str | None
) -> None:
    """A4 / B6 / B7 — a loader failure is an infrastructure event: log it and
    page at error severity. ``report_alert`` never raises."""
    # The full exception text is for operators only (log + alert); the
    # persisted / API-facing message carries the type name alone.
    logger.exception(
        "engine inputs: loader failed deal=%s run=%s — run marked load_error: %s",
        deal_id, run_id, exc,
    )
    report_alert(
        severity="error",
        title="Engine run failure: could not load deal inputs",
        deal_id=str(deal_id),
        tenant_id=str(tenant_id),
        stage="engine.load_inputs",
        exc=exc,
        extra={
            "run_id": run_id,
            "exception_type": type(exc).__name__,
            "exception_text": str(exc),
        },
    )


# ────────────────────────────── Runners ───────────────────────────────


def _y1_noi_headline(noi_institutional: Any, noi: Any) -> str:
    """FON-124 — the expense engine's one-line headline ("Y1 NOI $1.65M").

    The figure is Year 1 NOI BEFORE the FF&E reserve (``noi_institutional``),
    the same NOI Overview, Entry Valuation and the Cash Flow statement label
    "NOI" (FON-82 / FON-44). A row written before ``noi_institutional`` existed
    carries only the after-reserve ``noi``; that figure is still shown, but
    labelled for what it is. No years → no headline (never "$0.00M").
    """
    if isinstance(noi_institutional, (int, float)) and not isinstance(noi_institutional, bool):
        return f"Y1 NOI ${noi_institutional / 1e6:.2f}M"
    if isinstance(noi, (int, float)) and not isinstance(noi, bool):
        return f"Y1 NOI after reserve ${noi / 1e6:.2f}M"
    return ""


def _summary_for(engine_name: str, output: BaseModel) -> str:
    """Compact one-line headline shown next to the Run button."""
    try:
        if engine_name == "returns":
            return (
                f"IRR {output.levered_irr * 100:.1f}% "
                f"· Multiple {output.equity_multiple:.2f}x"
            )
        if engine_name == "expense":
            if not output.years:
                return ""
            y1 = output.years[0]
            return _y1_noi_headline(
                getattr(y1, "noi_institutional", None), getattr(y1, "noi", None)
            )
        if engine_name == "revenue":
            cagr = getattr(output, "total_revenue_cagr", 0.0)
            return f"Revenue CAGR {cagr * 100:.1f}%"
        if engine_name == "fb":
            ratio = getattr(output, "fb_ratio_used", 0.0)
            return f"F&B {ratio * 100:.0f}% of rooms"
        if engine_name == "capital":
            return (
                f"Equity ${output.equity_amount / 1e6:.2f}M "
                f"· LTC {output.ltc * 100:.1f}%"
            )
        if engine_name == "debt":
            dscr = getattr(output, "year_one_dscr", None) or 0.0
            return f"DSCR {dscr:.2f}x"
        if engine_name == "sensitivity":
            return f"{len(output.cells)} cells"
        if engine_name == "partnership":
            return (
                f"LP IRR {output.lp.irr * 100:.1f}% "
                f"· GP IRR {output.gp.irr * 100:.1f}%"
            )
        if engine_name == "cash_flow":
            lev = sum(output.levered_cash_flow[1:]) if output.levered_cash_flow else 0.0
            return f"Levered CF ${lev / 1e6:.2f}M"
    except Exception:
        return ""
    return ""


async def run_single_engine(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    engine_name: str,
    run_id: str | None = None,
    overrides: dict[str, Any] | None = None,
    accumulated: dict[str, BaseModel] | None = None,
    base_inputs: dict[str, Any] | None = None,
    scenario_id: str | None = None,
    assumptions: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run a single engine and persist the output.

    Returns a serializable dict suitable for the API response: on success
    ``{engine, status: "complete", outputs, summary, runtime_ms}``; on failure
    ``{engine, status: "failed", error, failure, runtime_ms}`` where
    ``failure`` is the :class:`EngineFailure` record (also persisted).

    Refusals that never reach the engine, in order:

    * the deal's inputs could not be read → ``load_error`` (+ alert);
    * an identity input the engine needs is missing →
      ``missing_identity_inputs`` (the dependency walk is not attempted —
      every upstream engine needs the same inputs or fewer).

    Wave 3 W3.2: ``scenario_id`` (when set) layers a named scenario's
    overrides on top of the deal's persisted ``field_overrides`` before
    the engine input is built. Without ``scenario_id`` the path is
    unchanged.

    ``assumptions`` — the explicit-assumption seam (see
    :func:`_load_engine_inputs`); fixture / golden runs only.
    """
    if engine_name not in ENGINE_REGISTRY:
        raise ValueError(
            f"unknown engine {engine_name!r}; "
            f"expected one of {sorted(ENGINE_REGISTRY)}"
        )

    run_id = run_id or str(uuid4())
    accumulated = accumulated if accumulated is not None else {}
    if base_inputs is None:
        try:
            base_inputs = await _load_engine_inputs(
                session, deal_id, overrides, scenario_id=scenario_id,
                tenant_id=tenant_id, assumptions=assumptions,
            )
        except Exception as exc:  # noqa: BLE001 — recorded as the typed load_error
            # On Postgres the failed statement aborted the transaction; the
            # failure row below cannot be written until it is rolled back.
            await session.rollback()
            _report_load_error(exc, deal_id=deal_id, tenant_id=tenant_id, run_id=run_id)
            return await _persist_failure_row(
                session, deal_id=deal_id, tenant_id=tenant_id, run_id=run_id,
                failure=_load_error_failure(engine_name, exc),
            )

    needed = identity_inputs_needed(engine_name) & set(missing_identity_inputs(base_inputs))
    if needed:
        return await _persist_failure_row(
            session, deal_id=deal_id, tenant_id=tenant_id, run_id=run_id,
            failure=EngineFailure(
                engine=engine_name,
                reason=ReasonCode.MISSING_IDENTITY_INPUTS,
                message=_missing_identity_message(needed),
                missing=sorted(needed),
            ),
        )
    if (basis_failure := _revenue_basis_failure(engine_name, base_inputs)) is not None:
        return await _persist_failure_row(
            session, deal_id=deal_id, tenant_id=tenant_id, run_id=run_id,
            failure=basis_failure,
        )

    # B5 — the waterfall runs only on terms the deal carries. Without them the
    # engine is not applicable: a typed refusal row, never a run on defaults.
    if engine_name == "partnership":
        terms = partnership_terms(base_inputs)
        if not terms.applicable:
            return await _persist_not_applicable_row(
                session, deal_id=deal_id, tenant_id=tenant_id, run_id=run_id,
                refusal=EngineNotApplicable(
                    engine=engine_name,
                    reason=(
                        ReasonCode.AWAITING_ANALYST
                        if terms.carries_any
                        else ReasonCode.NOT_APPLICABLE
                    ),
                    message=terms.refusal_message(),
                    missing=list(terms.missing),
                    incomplete=list(terms.incomplete),
                    ownership=(
                        {"gp": terms.stored_ownership[0], "lp": terms.stored_ownership[1]}
                        if terms.stored_ownership is not None
                        else None
                    ),
                ),
            )

    # Some engines need upstream outputs. When called in single-engine
    # mode we transparently run prerequisites first so the user can hit
    # any one Run button without manually orchestrating the chain.
    for dep in ENGINE_DEPS[engine_name]:
        if dep not in accumulated:
            # B5 — an optional dependency that does not apply to this deal
            # (Partnership without complete terms) is not re-run: the chain
            # already recorded its ``not_applicable`` row, and the dependant
            # runs without it.
            if dep in OPTIONAL_WHEN_NOT_APPLICABLE.get(engine_name, frozenset()) and (
                dep == "partnership" and not partnership_terms(base_inputs).applicable
            ):
                continue
            await run_single_engine(
                session,
                deal_id=deal_id,
                tenant_id=tenant_id,
                engine_name=dep,
                run_id=run_id,
                overrides=overrides,
                accumulated=accumulated,
                base_inputs=base_inputs,
                scenario_id=scenario_id,
            )

    started_at = _now()
    # Persist the running row first so a build-time failure (e.g. a
    # Pydantic ValidationError on a bad override) still surfaces to
    # the UI as a normal failed row instead of bubbling up to FastAPI
    # as a 500.
    row_id = await _persist_status(
        session,
        deal_id=str(_coerce_uuid(deal_id)),
        tenant_id=tenant_id,
        engine_name=engine_name,
        run_id=run_id,
        inputs=None,
        started_at=started_at,
    )

    t0 = time.monotonic()
    try:
        engine_input = _build_input_for(
            engine_name, deal_id, base_inputs, accumulated
        )
        engine = ENGINE_REGISTRY[engine_name]()
        output = engine.run(engine_input)
    except Exception as exc:
        runtime_ms = int((time.monotonic() - t0) * 1000)
        logger.exception(
            "engine %s failed deal=%s runtime=%dms", engine_name, deal_id, runtime_ms
        )
        # ``report_alert`` never raises (alerting is best-effort by contract).
        report_alert(
            severity="error",
            title=f"Engine run failure: {engine_name}",
            deal_id=str(deal_id),
            tenant_id=tenant_id,
            stage=f"engine.{engine_name}",
            exc=exc,
            extra={"runtime_ms": runtime_ms, "run_id": run_id},
        )
        # E-023 — a pydantic ValidationError lands as a sentence the analyst
        # can act on (which input, which year, what range, what did not run,
        # assumptions kept); the raw text goes to the log and alert only.
        # Every other exception is stored as its type plus a generic sentence.
        failure = EngineFailure(
            engine=engine_name,
            reason=ReasonCode.ENGINE_ERROR,
            message=_engine_error_text(engine_name, exc),
            exception_type=type(exc).__name__,
        )
        await _persist_failed(
            session, row_id=row_id, tenant_id=tenant_id, failure=failure
        )
        return _failed_result(failure, runtime_ms=runtime_ms)

    runtime_ms = int((time.monotonic() - t0) * 1000)
    accumulated[engine_name] = output
    await _persist_complete(
        session,
        row_id=row_id,
        tenant_id=tenant_id,
        output=output,
        inputs=engine_input,
        runtime_ms=runtime_ms,
    )
    return {
        "engine": engine_name,
        "status": "complete",
        "outputs": json.loads(output.model_dump_json()),
        "summary": _summary_for(engine_name, output),
        "runtime_ms": runtime_ms,
    }


async def run_all_engines(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    run_id: str,
    overrides: dict[str, Any] | None = None,
    on_complete: Callable[[str, dict[str, Any]], None] | None = None,
    scenario_id: str | None = None,
    assumptions: Mapping[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Run the full engine chain; persist each output as it lands.

    Returns a dict keyed by engine name with the per-engine result
    dicts (matching ``run_single_engine``'s return shape). Every failed
    entry carries the typed ``failure`` (:class:`EngineFailure`);
    :func:`failures_of` collects them for the API's ``failures`` field.

    Failure policy, in order:

    * the deal's inputs could not be read → EVERY engine lands
      ``load_error`` (nothing can run without a base), ``report_alert``
      fires once at error severity, and no default is persisted as the
      deal's own figure;
    * an identity input is missing → each engine that needs it (directly
      or through an upstream engine, :func:`identity_inputs_needed`) lands
      ``missing_identity_inputs`` naming the missing fields; engines that
      do not need it still run;
    * an engine fails → its row lands ``engine_error`` and the engines that
      need its output land ``engine_skipped``; engines independent of the
      failure keep running so the user sees partial progress.

    Wave 3 W3.2: ``scenario_id`` (when set) layers the named scenario's
    overrides on top of the deal's persisted ``field_overrides`` so the
    same run_id chain reflects the scenario-specific assumptions. The
    base scenario carries an empty override list — a run against it is
    byte-identical to a run without ``scenario_id``.

    ``assumptions`` — the explicit-assumption seam: the complete assumption
    set to run on, with NOTHING read from the deal (see
    :func:`_load_engine_inputs`). This is how the Kimpton golden fixture
    (``tests/fixtures/kimpton_seed.py``) is run by
    ``tests/test_engine_runner.py::test_run_all_engines_kimpton`` and
    ``scripts/compare_golden_baseline.py``; production callers never pass it.
    """
    results: dict[str, dict[str, Any]] = {}

    def _record(result: dict[str, Any]) -> None:
        results[result["engine"]] = result
        if on_complete:
            on_complete(result["engine"], result)

    try:
        base_inputs = await _load_engine_inputs(
            session, deal_id, overrides, scenario_id=scenario_id,
            tenant_id=tenant_id, assumptions=assumptions,
        )
    except Exception as exc:  # noqa: BLE001 — recorded as the typed load_error
        # On Postgres the failed statement aborted the transaction; the failure
        # rows below cannot be written until it is rolled back (without this the
        # INSERTs raise InFailedSQLTransactionError, the background task logs
        # it, and the run ends with zero rows — the silent failure forbidden).
        await session.rollback()
        _report_load_error(exc, deal_id=deal_id, tenant_id=tenant_id, run_id=run_id)
        for name in ENGINE_NAMES:
            _record(
                await _persist_failure_row(
                    session, deal_id=deal_id, tenant_id=tenant_id, run_id=run_id,
                    failure=_load_error_failure(name, exc),
                )
            )
        return results

    missing_identity = set(missing_identity_inputs(base_inputs))
    accumulated: dict[str, BaseModel] = {}

    # Review 2026-11-27 — an exception escaping the chain (a persistence error,
    # a bug in the runner itself; engine exceptions are caught inside
    # ``run_single_engine``) used to leave every later engine with NO row: the
    # web polled the run until its 60 s timeout and printed a generic message.
    # The run must still reach a terminal state, so every scheduled engine
    # that has no row yet lands ``failed`` naming the abort, and the exception
    # then propagates as before (the background task logs it).
    try:
        await _run_chain(
            session, deal_id=deal_id, tenant_id=tenant_id, run_id=run_id,
            overrides=overrides, scenario_id=scenario_id, base_inputs=base_inputs,
            missing_identity=missing_identity, accumulated=accumulated,
            results=results, record=_record,
        )
    except Exception as exc:  # noqa: BLE001 — re-raised after the rows land
        await _abort_remaining_engines(
            session, deal_id=deal_id, tenant_id=tenant_id, run_id=run_id,
            results=results, record=_record, exc=exc,
        )
        raise

    # Phase 2.1 — persist this run's value lineage. Best-effort by design:
    # a lineage failure must never fail a model run, and the module is
    # landing on a sibling branch, so the import is guarded too.
    if persist_for_run is not None:
        try:
            await persist_for_run(session, deal_id, tenant_id, run_id)
        except Exception:  # noqa: BLE001
            logger.exception(
                "lineage: persist_for_run failed for deal %s run %s "
                "(engine results are unaffected)",
                deal_id,
                run_id,
            )

    return results


def run_aborted_message(exc: BaseException) -> str:
    """The ``error`` text on an engine row the chain never reached.

    Names only the exception TYPE: this text is served to the browser on the
    run-status endpoint, and a driver or ORM error's ``str()`` can carry SQL,
    a host name or a connection string. The full exception goes to the log
    (``logger.exception`` in ``run_all_engines``), never to the row.
    """
    return (
        f"run aborted before this engine ({type(exc).__name__}); "
        "the failure has been logged"
    )


def run_aborted_while_running_message(exc: BaseException) -> str:
    """The ``error`` text on the ``running`` row the RAISING step left behind
    (review 2026-11-27, nit 3b): that engine was not "before" the abort — it
    was the one running when the chain died. Type only, as above."""
    return (
        f"run aborted while this engine was running ({type(exc).__name__}); "
        "the failure has been logged"
    )


async def _abort_remaining_engines(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    run_id: str,
    results: dict[str, dict[str, Any]],
    record: Callable[[dict[str, Any]], None],
    exc: BaseException,
) -> None:
    """Land a ``failed`` row for every engine in ``ENGINE_NAMES`` that has
    none for this run (``engine_error``, "run aborted before this engine
    (<Type>); the failure has been logged"), and fail the ``running`` row the
    raising step left behind with its own words ("run aborted while this
    engine was running (<Type>); the failure has been logged"), so
    ``get_run_status`` reports a terminal run. Row text names the exception
    TYPE only (:func:`run_aborted_message`); the message goes to the log.

    Best-effort: a persistence failure on one engine is logged, never raised
    over the original exception, and the session is rolled back before the
    next engine is tried — on Postgres one failed INSERT aborts the whole
    transaction, and without that rollback every later row would fail too.

    Out of scope: ``asyncio.CancelledError`` (worker shutdown, a cancelled
    request) is a ``BaseException`` that the ``except Exception`` clauses here
    let through on purpose. The terminal-row guarantee holds for exceptions;
    a cancelled task is not caught to write rows (never ``except
    BaseException`` here)."""
    # On Postgres the failed statement aborted the transaction; nothing can be
    # written until it is rolled back (see the loader branch above).
    try:
        await session.rollback()
    except Exception:  # noqa: BLE001
        logger.debug("abort: rollback failed", exc_info=True)
    message = run_aborted_message(exc)
    running_message = run_aborted_while_running_message(exc)
    try:
        rows = (
            await session.execute(
                text(
                    "SELECT id, engine_name, status FROM engine_outputs "
                    "WHERE run_id = :run AND tenant_id = :tenant"
                ),
                {"run": run_id, "tenant": str(tenant_id)},
            )
        ).mappings().all()
    except Exception:  # noqa: BLE001
        logger.exception("abort: could not read run %s rows; recording nothing", run_id)
        return
    written = {r["engine_name"]: r for r in rows}
    for name in ENGINE_NAMES:
        if name in results:
            continue
        row = written.get(name)
        was_running = row is not None and row["status"] == "running"
        failure = EngineFailure(
            engine=name,
            reason=ReasonCode.ENGINE_ERROR,
            message=running_message if was_running else message,
            exception_type=type(exc).__name__,
        )
        try:
            if was_running:
                await _persist_failed(session, row_id=str(row["id"]), tenant_id=tenant_id, failure=failure)
                record(_failed_result(failure, runtime_ms=0))
            elif row is None:
                record(
                    await _persist_failure_row(
                        session, deal_id=deal_id, tenant_id=tenant_id, run_id=run_id, failure=failure,
                    )
                )
        except Exception:  # noqa: BLE001
            logger.exception("abort: could not fail engine %s on run %s", name, run_id)
            # Postgres: the failed statement aborted the transaction; roll it
            # back so the NEXT engine's row can still be written (nit 3a).
            try:
                await session.rollback()
            except Exception:  # noqa: BLE001
                logger.debug("abort: rollback after a failed row write failed", exc_info=True)


async def _run_chain(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    run_id: str,
    overrides: dict[str, Any] | None,
    scenario_id: str | None,
    base_inputs: Any,
    missing_identity: set[str],
    accumulated: dict[str, BaseModel],
    results: dict[str, dict[str, Any]],
    record: Callable[[dict[str, Any]], None],
) -> None:
    """The per-engine loop of :func:`run_all_engines` (split out so an
    exception from any step is caught in one place)."""
    _record = record
    for name in ENGINE_NAMES:
        needed = identity_inputs_needed(name) & missing_identity
        if needed:
            _record(
                await _persist_failure_row(
                    session, deal_id=deal_id, tenant_id=tenant_id, run_id=run_id,
                    failure=EngineFailure(
                        engine=name,
                        reason=ReasonCode.MISSING_IDENTITY_INPUTS,
                        message=_missing_identity_message(needed),
                        missing=sorted(needed),
                    ),
                )
            )
            continue
        if (basis_failure := _revenue_basis_failure(name, base_inputs)) is not None:
            _record(
                await _persist_failure_row(
                    session, deal_id=deal_id, tenant_id=tenant_id, run_id=run_id,
                    failure=basis_failure,
                )
            )
            continue

        deps = ENGINE_DEPS[name]
        missing = [
            d
            for d in deps
            if d not in accumulated
            and not (
                d in OPTIONAL_WHEN_NOT_APPLICABLE.get(name, frozenset())
                and _is_not_applicable(results.get(d))
            )
        ]
        if missing:
            # Upstream failed — record a skipped row and move on.
            _record(
                await _persist_failure_row(
                    session, deal_id=deal_id, tenant_id=tenant_id, run_id=run_id,
                    failure=EngineFailure(
                        engine=name,
                        reason=ReasonCode.ENGINE_SKIPPED,
                        message=(
                            f"skipped: upstream {', '.join(missing)} did not complete"
                        ),
                    ),
                )
            )
            continue

        result = await run_single_engine(
            session,
            deal_id=deal_id,
            tenant_id=tenant_id,
            engine_name=name,
            run_id=run_id,
            overrides=overrides,
            accumulated=accumulated,
            base_inputs=base_inputs,
            scenario_id=scenario_id,
        )
        _record(result)


# ─────────────────────── Ephemeral sandbox preview ────────────────────


# The top-level sandbox slider keys the Returns tab's Live Assumptions card
# flexes. All are top-level scalar assumption keys on the ``base`` dict, so a
# plain overwrite (applied AFTER the canonical load) makes the sandbox win over
# the deal's persisted ``field_overrides`` — exactly the ephemeral, testing-only
# semantics the design guardrail promises ("the canonical assumptions in
# Investment and Debt are unchanged").
RETURNS_PREVIEW_KEYS: tuple[str, ...] = (
    "exit_cap_rate",
    "revpar_growth",
    "hold_years",
    "ltv",
    "interest_rate",
)


def _value_moved(prior: Any, new_value: float) -> bool:
    """True when ``new_value`` is a real departure from ``prior``."""
    if prior is None:
        return True
    try:
        return abs(float(prior) - new_value) > 1e-9
    except (TypeError, ValueError):
        return True


def _release_pinned_senior_principal(base: dict[str, Any]) -> None:
    """Drop a pinned senior principal from an IN-MEMORY base so an LTV flex is honest.

    FON-68 §3 — the Debt tab writes BOTH "Senior Loan Amount" and "LTV" as
    ``debt_stack.tranches.0.principal_usd``. The sandbox, by contrast, flexes
    ``ltv``. With the pin still in place the capital engine sized the loan from
    ``ltv × purchase_price`` while ``_apply_tranche_overrides`` hard-pinned the
    debt engine to the stored principal, so the preview reported a levered IRR
    computed on one loan amount against another loan's debt service — and DSCR
    never moved at all. Releasing the pin lets the flexed LTV resize the senior
    end-to-end (interest, principal, debt service, DSCR).

    Mutates the caller's in-memory copy ONLY. The deal's stored
    ``field_overrides`` are never touched — this runs inside the non-persisting
    preview path.
    """
    base["senior_loan_amount"] = None
    dso = base.get("debt_stack_overrides")
    if not isinstance(dso, dict):
        return
    tranches = dso.get("tranches")
    if not isinstance(tranches, dict):
        return
    # Only the SENIOR pin conflicts with the LTV lever. A funded PACE / mezz
    # tranche keeps its principal — LTV sizes the senior, so stripping the
    # junior tranches would silently de-fund them in the preview.
    base["debt_stack_overrides"] = {
        **dso,
        "tranches": {
            idx: (
                {f: v for f, v in fields.items() if f != "principal_usd"}
                if str(idx) == "0" and isinstance(fields, dict)
                else fields
            )
            for idx, fields in tranches.items()
        },
    }


async def run_returns_preview(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
    overrides: dict[str, Any] | None = None,
    include_sensitivity: bool = False,
    scenario_overrides: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run the engine chain in-memory with sandbox overrides; persist NOTHING.

    FON-68 step 3 — the ephemeral sensitivity sandbox behind the Returns tab's
    Live Assumptions card. Unlike :func:`run_single_engine` /
    :func:`run_all_engines` this NEVER touches ``engine_outputs``: no INSERT,
    no ``run_id``, no canonical-run advance. Viewing / dragging a sandbox
    slider therefore cannot mutate the deal or pollute the canonical run —
    the same read-only guarantee the pricing endpoints make.

    Sandbox overrides win over the deal's persisted ``field_overrides`` because
    they are layered onto the canonical ``base`` dict AFTER
    :func:`_load_engine_inputs` has resolved it. Only the recognized
    :data:`RETURNS_PREVIEW_KEYS` are applied; any other keys in ``overrides``
    are ignored so a sandbox request can't reach unrelated engine inputs.

    ``scenario_overrides`` (FON-69, Sam 9-14 #2) is the other, full-model
    seam: the Scenario editor's unsaved override map, handed to
    :func:`_load_engine_inputs` exactly as a saved scenario's overrides are
    (same precedence, same routing — every catalog key, not just the five
    slider keys). The preview then equals what ``POST /scenarios/{id}/run``
    would persist for the same overrides against the same Base, which the
    five-key sandbox could not promise (a ``starting_occupancy`` or
    ``purchase_price`` override was silently dropped: 25.7% preview vs 12.1%
    run). Still persists nothing.

    Raises :class:`MissingIdentityInputsError` when the deal lacks an
    identity input, and :class:`EngineInputsLoadError` (carrying the typed
    ``load_error`` :class:`EngineFailure`, after ``report_alert``) when the
    deal's data could not be read — nothing is persisted here, so there is
    no row to mark failed; ``app.main`` turns both into the client answer.
    """
    try:
        base = await _load_engine_inputs(
            session,
            deal_id,
            tenant_id=tenant_id,
            scenario_overrides=scenario_overrides,
        )
    except Exception as exc:  # surfaced as the typed load_error
        await session.rollback()
        _report_load_error(exc, deal_id=deal_id, tenant_id=tenant_id, run_id=None)
        raise EngineInputsLoadError(_load_error_failure("returns", exc)) from exc
    missing = missing_identity_inputs(base)
    if missing:
        raise MissingIdentityInputsError(missing)
    if basis_missing := missing_revenue_basis(base):
        raise MissingRevenueBasisError(basis_missing)
    # Did the sandbox actually MOVE the LTV lever? The Returns tab posts all five
    # keys on every drag, so "ltv is present" is not the question — only a value
    # that differs from the canonical one may release the pinned senior
    # principal. Releasing it on an exit-cap-only preview would silently resize
    # the loan of any deal whose pinned principal differs from ltv × price.
    ltv_flexed = False
    if overrides:
        for key in RETURNS_PREVIEW_KEYS:
            if key not in overrides:
                continue
            value = overrides[key]
            if key == "hold_years":
                # hold_years drives range()/indexing math — keep it an int.
                try:
                    base[key] = int(round(float(value)))
                except (TypeError, ValueError):
                    continue
            else:
                try:
                    new_value = float(value)
                except (TypeError, ValueError):
                    continue
                if key == "ltv":
                    ltv_flexed = _value_moved(base.get(key), new_value)
                base[key] = new_value
        if ltv_flexed:
            _release_pinned_senior_principal(base)

    accumulated: dict[str, BaseModel] = {}
    for name in ("revenue", "fb", "expense", "capital", "debt", "returns"):
        engine_input = _build_input_for(name, deal_id, base, accumulated)
        accumulated[name] = ENGINE_REGISTRY[name]().run(engine_input)

    returns_out = accumulated["returns"]
    debt_out = accumulated["debt"]
    capital_out = accumulated["capital"]

    result: dict[str, Any] = {
        # FON-68 §3 — the loan the sandbox actually ran on. ``loan_amount`` is
        # what the capital engine sized (and therefore what the returns engine
        # levered); ``total_debt`` is the debt engine's whole stack. On a
        # senior-only deal they are the same number, and a preview where they
        # disagree is reporting returns on one loan against another loan's debt
        # service — exactly the desync the LTV pin-release above prevents.
        "loan_amount": capital_out.debt_amount,
        "total_debt": debt_out.loan_amount,
        # FON-68 §1 — everything the Returns Summary headline renders, so a
        # dirty sandbox can show its OWN numbers instead of leaving the hero
        # tiles on the canonical case while the banner says an override is on.
        # All real engine outputs from this in-memory chain; nothing derived
        # here that the tab could not derive from the canonical run.
        "avg_coc": returns_out.avg_coc,
        "total_capital": capital_out.total_capital,
        "noi_by_year": list(returns_out.noi_by_year),
        "cash_flows": list(returns_out.cash_flows),
        "levered_irr": returns_out.levered_irr,
        "unlevered_irr": returns_out.unlevered_irr,
        "equity_multiple": returns_out.equity_multiple,
        "year_one_coc": returns_out.year_one_coc,
        "exit_value": returns_out.gross_sale_price,
        "net_proceeds": returns_out.net_proceeds,
        "hold_years": returns_out.hold_years,
        "exit_cap_rate": returns_out.exit_cap_rate,
        "dscr_y1": getattr(debt_out, "year_one_dscr", None),
        # FON-118 — the sandbox's own returns-by-exit-year table, so a dragged
        # hold slider shows the rows of the hold it is previewing.
        "exit_schedule": list(returns_out.exit_schedule),
        "selected_exit_month": returns_out.selected_exit_month,
        "selected_exit_year": returns_out.selected_exit_year,
        "peak_levered_exit_year": returns_out.peak_levered_exit_year,
    }
    if include_sensitivity:
        sens_input = _build_input_for("sensitivity", deal_id, base, accumulated)
        sens_out = ENGINE_REGISTRY["sensitivity"]().run(sens_input)
        result["sensitivity"] = json.loads(sens_out.model_dump_json())
    return result


# ─────────────────────────── Reading back ─────────────────────────────


async def get_latest_output(
    session: AsyncSession,
    *,
    deal_id: str,
    engine_name: str,
    tenant_id: str,
) -> dict[str, Any] | None:
    """Return the latest persisted row for ``(deal_id, engine_name)``."""
    row = (
        await session.execute(
            text(
                # tenant-scope predicate required by tenant_middleware
                """
                SELECT id, deal_id, tenant_id, run_id, engine_name,
                       status, inputs, outputs, error, failure,
                       started_at, completed_at, runtime_ms
                  FROM engine_outputs
                 WHERE deal_id = :deal AND tenant_id = :tenant
                   AND engine_name = :engine
                 ORDER BY started_at DESC
                 LIMIT 1
                """
            ),
            {
                "deal": str(_coerce_uuid(deal_id)),
                "engine": engine_name,
                "tenant": str(tenant_id),
            },
        )
    ).first()
    if row is None:
        return None
    return _row_to_dict(row._mapping)


async def get_latest_outputs(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
) -> dict[str, dict[str, Any]]:
    """Return the latest row per engine for ``deal_id``.

    Result is keyed by engine name; engines with no rows are omitted.
    """
    rows = await session.execute(
        text(
            # tenant-scope predicate required by tenant_middleware
            """
            SELECT id, deal_id, tenant_id, run_id, engine_name,
                   status, inputs, outputs, error, failure,
                   started_at, completed_at, runtime_ms
              FROM engine_outputs
             WHERE deal_id = :deal AND tenant_id = :tenant
             ORDER BY started_at DESC
            """
        ),
        {"deal": str(_coerce_uuid(deal_id)), "tenant": str(tenant_id)},
    )
    seen: dict[str, dict[str, Any]] = {}
    for r in rows.fetchall():
        mapping = r._mapping
        name = mapping["engine_name"]
        if name in seen:
            continue
        seen[name] = _row_to_dict(mapping)
    return seen


async def get_run_status(
    session: AsyncSession,
    *,
    deal_id: str,
    run_id: str,
    tenant_id: str,
) -> list[dict[str, Any]]:
    """Return every engine row tagged with ``run_id`` for ``deal_id``."""
    rows = await session.execute(
        text(
            # tenant-scope predicate required by tenant_middleware
            """
            SELECT id, deal_id, tenant_id, run_id, engine_name,
                   status, inputs, outputs, error, failure,
                   started_at, completed_at, runtime_ms
              FROM engine_outputs
             WHERE deal_id = :deal AND run_id = :run AND tenant_id = :tenant
             ORDER BY started_at ASC
            """
        ),
        {"deal": str(_coerce_uuid(deal_id)), "run": run_id, "tenant": str(tenant_id)},
    )
    return [_row_to_dict(r._mapping) for r in rows.fetchall()]


async def get_canonical_run_id(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
) -> str | None:
    """FON-73 — resolve the deal's canonical (deal-wide, base-case) run.

    The canonical run is the most-recent ``run_id`` that

    * has a row for *every* engine in :data:`ENGINE_NAMES` — i.e. it came
      from a full ``run_all_engines`` chain, not a lone single-engine
      re-run (which stamps its own fresh ``run_id`` on a single row), and
    * is NOT a non-base scenario's run.

    Serving this one run's snapshot keeps every deal-wide tab
    (Financials/Investment/Debt → Cash Flow → Returns → IC Memo) pinned to
    a single internally-consistent set of outputs. Before FON-73 the
    deal-wide read took the latest row *per engine*, so a single-engine
    re-run could silently de-sync it (Debt from run A, Returns from run B)
    — the root cause of the cross-tab "two different Base" drift
    (FON-54: IC Memo 31.6% vs Scenario 26.8%; FON-69: 38.6% vs -0.8%).

    Returns ``None`` when the deal has never completed a full chain
    (mid-migration / never run); callers then fall back to
    ``get_latest_outputs`` so nothing 404s or renders empty.

    Migration-free: derived purely from existing ``engine_outputs`` rows
    plus ``scenarios.last_run_id`` — no schema change, no stored pointer,
    identical SQL on SQLite and Postgres.
    """
    deal = str(_coerce_uuid(deal_id))
    tenant = str(tenant_id)

    # Non-base scenario runs also land in ``engine_outputs`` (they share
    # ``run_all_engines``) but must never become the deal-wide canonical
    # snapshot — they carry scenario-specific overrides. Exclude their
    # run_ids. The BASE scenario's run stays eligible: its empty override
    # list makes it byte-identical to the deal base case.
    excluded: set[str] = set()
    try:
        scen_rows = await session.execute(
            text(
                # tenant-scope predicate required by tenant_middleware
                """
                SELECT last_run_id
                  FROM scenarios
                 WHERE deal_id = :deal AND tenant_id = :tenant
                   AND is_base = :is_base AND last_run_id IS NOT NULL
                """
            ),
            {"deal": deal, "tenant": tenant, "is_base": False},
        )
        excluded = {
            str(r._mapping["last_run_id"])
            for r in scen_rows.fetchall()
            if r._mapping["last_run_id"] is not None
        }
    except Exception:  # pragma: no cover - scenarios table is always migrated
        excluded = set()

    # Candidate full-chain runs, newest first. COUNT(DISTINCT engine_name)
    # and MAX(started_at) behave identically on both dialects (started_at
    # is TIMESTAMPTZ on PG, ISO-8601 TEXT on SQLite — both sort correctly).
    #
    # FON-73 / Move 2: gate on the BASE engines only. Restricting the count to
    # ``engine_name IN CANONICAL_ENGINES`` (and requiring all 8) means a run is
    # canonical iff it has the full base chain — composed views like
    # ``cash_flow`` neither count toward nor can hijack canonical (a lone
    # cash_flow re-run has 0 base engines). Existing 8-engine runs stay
    # canonical with no backfill.
    _canon_placeholders = ", ".join(
        f":canon_{i}" for i in range(len(CANONICAL_ENGINES))
    )
    _params: dict[str, Any] = {
        "deal": deal,
        "tenant": tenant,
        "engine_count": len(CANONICAL_ENGINES),
    }
    for i, name in enumerate(CANONICAL_ENGINES):
        _params[f"canon_{i}"] = name
    rows = await session.execute(
        text(
            # tenant-scope predicate required by tenant_middleware
            f"""
            SELECT run_id
              FROM engine_outputs
             WHERE deal_id = :deal AND tenant_id = :tenant
               AND run_id IS NOT NULL
               AND engine_name IN ({_canon_placeholders})
             GROUP BY run_id
            HAVING COUNT(DISTINCT engine_name) >= :engine_count
             ORDER BY MAX(started_at) DESC
            """
        ),
        _params,
    )
    for r in rows.fetchall():
        run_id = r._mapping["run_id"]
        if run_id is None:
            continue
        run_id = str(run_id)
        if run_id not in excluded:
            return run_id
    return None


async def get_run_scoped_outputs(
    session: AsyncSession,
    *,
    deal_id: str,
    tenant_id: str,
) -> dict[str, dict[str, Any]]:
    """FON-73 — the deal-wide engine snapshot, pinned to ONE run.

    Returns the canonical run's rows keyed by engine name — the SAME
    shape as :func:`get_latest_outputs` (``{engine: envelope}``) — so it
    is a drop-in replacement for every deal-wide reader (the ``/engines``
    list, the IC Memo / due-diligence context, the provenance endpoint,
    the transaction timeline). Routing them all through here is what
    keeps the cross-tab surface — Financials / Investment / Debt → Cash
    Flow → Returns → Scenario → IC Memo — reading one internally
    consistent Base (closes FON-54 / FON-69).

    Falls back to :func:`get_latest_outputs` (latest row per engine, even
    if cross-run) only when the deal has never completed a full chain, so
    mid-migration / never-run deals still render instead of going empty.
    """
    canonical_run_id = await get_canonical_run_id(
        session, deal_id=deal_id, tenant_id=tenant_id
    )
    if canonical_run_id is None:
        return await get_latest_outputs(
            session, deal_id=deal_id, tenant_id=tenant_id
        )
    run_rows = await get_run_status(
        session, deal_id=deal_id, run_id=canonical_run_id, tenant_id=tenant_id
    )
    return {r["engine"]: r for r in run_rows if r.get("engine") in ENGINE_NAMES}


def _row_to_dict(mapping: Any) -> dict[str, Any]:
    """Coerce a SQL row into the engine-output JSON envelope.

    JSONB columns come back as dicts on Postgres; on SQLite they're
    serialized strings (we did the encoding ourselves) so we decode
    here to keep the API response shape consistent across backends.
    """
    def _decode(value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, (dict, list)):
            return value
        if isinstance(value, str):
            try:
                return json.loads(value)
            except json.JSONDecodeError:
                return value
        return value

    name = mapping["engine_name"]
    outputs = _decode(mapping["outputs"])
    status = mapping["status"]
    stored = _decode(mapping["failure"])
    summary = ""
    if outputs and mapping["status"] == "complete":
        summary = _summary_from_dict(name, outputs)

    return {
        "id": str(mapping["id"]),
        "deal_id": str(mapping["deal_id"]),
        "tenant_id": str(mapping["tenant_id"]),
        "run_id": str(mapping["run_id"]) if mapping["run_id"] else None,
        "engine": name,
        "status": mapping["status"],
        "inputs": _decode(mapping["inputs"]),
        "outputs": outputs,
        "summary": summary,
        "error": mapping["error"],
        # Typed failure (``EngineFailure``) — None on complete / running /
        # not-applicable rows and on failed rows written before the column
        # existed.
        "failure": None if status == STATUS_NOT_APPLICABLE else stored,
        # B5 — the typed ``EngineNotApplicable`` on a ``not_applicable`` row
        # (the web renders a neutral state, not an error); None otherwise.
        "not_applicable": stored if status == STATUS_NOT_APPLICABLE else None,
        "started_at": _coerce_iso(mapping["started_at"]),
        "completed_at": _coerce_iso(mapping["completed_at"]),
        "runtime_ms": mapping["runtime_ms"],
    }


def failures_of(rows: Any) -> list[dict[str, Any]]:
    """The typed failures among engine-row envelopes (a ``{engine: row}`` map
    or a list of rows), in the order given. The stable ``failures`` field
    every run surface carries."""
    items = rows.values() if isinstance(rows, Mapping) else rows
    return [
        dict(r["failure"])
        for r in items
        if isinstance(r, Mapping) and isinstance(r.get("failure"), Mapping)
    ]


def _summary_from_dict(engine_name: str, output: dict[str, Any]) -> str:
    """Compute the headline summary directly from a JSON dict.

    Mirrors ``_summary_for`` but operates on the deserialized output so
    the GET endpoints don't have to re-instantiate the Pydantic model.
    """
    try:
        if engine_name == "returns":
            return (
                f"IRR {output.get('levered_irr', 0) * 100:.1f}% "
                f"· Multiple {output.get('equity_multiple', 0):.2f}x"
            )
        if engine_name == "expense":
            years = output.get("years") or []
            if not years:
                return ""
            y1 = years[0] or {}
            return _y1_noi_headline(y1.get("noi_institutional"), y1.get("noi"))
        if engine_name == "revenue":
            cagr = output.get("total_revenue_cagr", 0.0)
            return f"Revenue CAGR {cagr * 100:.1f}%"
        if engine_name == "fb":
            return f"F&B {output.get('fb_ratio_used', 0) * 100:.0f}% of rooms"
        if engine_name == "capital":
            return (
                f"Equity ${output.get('equity_amount', 0) / 1e6:.2f}M "
                f"· LTC {output.get('ltc', 0) * 100:.1f}%"
            )
        if engine_name == "debt":
            dscr = output.get("year_one_dscr") or 0.0
            return f"DSCR {dscr:.2f}x"
        if engine_name == "sensitivity":
            return f"{len(output.get('cells') or [])} cells"
        if engine_name == "partnership":
            lp = output.get("lp", {})
            gp = output.get("gp", {})
            return (
                f"LP IRR {lp.get('irr', 0) * 100:.1f}% "
                f"· GP IRR {gp.get('irr', 0) * 100:.1f}%"
            )
        if engine_name == "cash_flow":
            lev = output.get("levered_cash_flow") or []
            total = sum(lev[1:]) if len(lev) > 1 else 0.0
            return f"Levered CF ${total / 1e6:.2f}M"
    except Exception:
        return ""
    return ""


def _coerce_iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    return str(value)


__all__ = [
    "CANONICAL_ENGINES",
    "STATUS_NOT_APPLICABLE",
    "EngineNotApplicable",
    "ENGINE_DEPS",
    "ENGINE_NAMES",
    "ENGINE_REGISTRY",
    "IDENTITY_INPUT_KEYS",
    "EngineFailure",
    "EngineInputsLoadError",
    "MissingIdentityInputsError",
    "MissingRevenueBasisError",
    "REVENUE_BASIS_KEYS",
    "missing_revenue_basis",
    "revenue_basis_needed",
    "failures_of",
    "identity_inputs_needed",
    "missing_identity_inputs",
    "get_canonical_run_id",
    "get_latest_output",
    "get_latest_outputs",
    "get_run_scoped_outputs",
    "get_run_status",
    "run_all_engines",
    "run_single_engine",
]
