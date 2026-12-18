"""Expense engine — undistributed and fixed operating expenses by department.

Implements a simplified USALI flow:

    Total Revenue
      - Departmental Expenses (rooms, F&B, other)
      - Undistributed (admin&general, sales&marketing, utilities, R&M, IT)
      = GOP
      - Management Fee  (% of total revenue)
      - FF&E Reserve     (% of total revenue)
      - Fixed Charges    (taxes, insurance, ground rent)
      = NOI
"""

from __future__ import annotations

import re
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from fondok_schemas.entry_basis import ENTRY_NOI_BASIS_STAMP
from fondok_schemas.financial import DepartmentalExpenses, FixedCharges, UndistributedExpenses
from fondok_schemas.provenance import ValueInput, ValueTrace, apply_states
from fondok_schemas.reasons import ReasonCode

# Entry-basis stamp (fix 2026-11-28). The engine writes this beside
# ``run_rate_noi_at_entry`` whenever that figure was struck under the held-index
# rule (Year 1 at today's index to the benchmark, no closure, no displacement,
# before the FF&E reserve). A run from before the stamp carries the field
# WITHOUT it, and every surface then says "earlier run" instead of inferring
# the basis from the figure's presence — between 2026-11-24 and 2026-11-28 the
# same field held an undisplaced-but-RAMPED Year 1. The word lives in the
# ``fondok_schemas.entry_basis`` leaf (the export labels read the same one; the
# web's constant is the same word) — the engine imports nothing from the exports.
from .base import BaseEngine
from .entry_disclosure import EntryContext, fee_sentence, level_sentence, t12_gap_sentence
from .fb_revenue import FBRevenueOutput, FBRevenueYear
from .stabilization import StabilizedYear, build_stabilized_year


# Industry margin defaults (expense as % of *its* revenue category for departmental,
# % of total revenue for undistributed, % of revenue for mgmt/FF&E).
HOTEL_TYPE_DEFAULTS: dict[str, dict[str, float]] = {
    "limited": {
        "rooms_dept_pct": 0.24,
        "fb_dept_pct": 0.50,
        "other_dept_pct": 0.40,
        "undistributed_pct_revenue": 0.18,
        "fixed_pct_revenue": 0.06,
    },
    "select": {
        "rooms_dept_pct": 0.27,
        "fb_dept_pct": 0.65,
        "other_dept_pct": 0.45,
        "undistributed_pct_revenue": 0.22,
        "fixed_pct_revenue": 0.06,
    },
    "full": {
        "rooms_dept_pct": 0.30,
        "fb_dept_pct": 0.75,
        "other_dept_pct": 0.50,
        "undistributed_pct_revenue": 0.26,
        "fixed_pct_revenue": 0.07,
    },
    "lifestyle": {
        "rooms_dept_pct": 0.30,
        "fb_dept_pct": 0.75,
        "other_dept_pct": 0.50,
        "undistributed_pct_revenue": 0.26,
        "fixed_pct_revenue": 0.07,
    },
    "luxury": {
        "rooms_dept_pct": 0.32,
        "fb_dept_pct": 0.78,
        "other_dept_pct": 0.55,
        "undistributed_pct_revenue": 0.30,
        "fixed_pct_revenue": 0.08,
    },
}


# E-016 — per-line projection methodology. The departmental and undistributed
# USALI lines an analyst can re-drive line by line (Excel-style). Management
# fee, FF&E reserve and fixed charges keep their existing drivers.
PROJECTION_METHOD_LINES: tuple[str, ...] = (
    "rooms_dept_expense",
    "fb_dept_expense",
    "other_dept_expense",
    "administrative_general",
    "information_telecom",
    "sales_marketing",
    "property_operations",
    "utilities",
)
_DEPARTMENTAL_LINES: frozenset[str] = frozenset(
    {"rooms_dept_expense", "fb_dept_expense", "other_dept_expense"}
)
#: Revenue line each departmental expense is a share of (``pct_revenue``).
_DEPT_REVENUE_FIELD: dict[str, str] = {
    "rooms_dept_expense": "rooms_revenue",
    "fb_dept_expense": "fb_revenue",
    "other_dept_expense": "other_revenue",
}
#: The hotel-type ratio each departmental line uses today.
_DEPT_RATIO_KEY: dict[str, str] = {
    "rooms_dept_expense": "rooms_dept_pct",
    "fb_dept_expense": "fb_dept_pct",
    "other_dept_expense": "other_dept_pct",
}
#: The plausible band for a departmental cost ratio derived from the T-12
#: (expense ÷ that department's revenue): ``low < ratio <= high``. ONE place
#: (review C-1, 2026-11). A T-12-derived ratio outside it is not used: the line
#: falls back (T-12 ratio → T-12 dollars ÷ undisplaced Year-1 revenue → the
#: hotel-type / override ratio) and every year of the line is flagged
#: ``needs_review`` with the rejected figure. Wide on purpose — it catches a
#: mis-read denominator (a 5,010× rooms ratio), not an unusual hotel. Analyst
#: ratio overrides and the hotel-type defaults are not tested against it.
DEPT_RATIO_BAND: dict[str, tuple[float, float]] = {
    "rooms_dept_expense": (0.05, 0.75),
    "fb_dept_expense": (0.20, 1.50),
    "other_dept_expense": (0.0, 1.50),
}
#: The per-department displacement factor field on ``FBRevenueYear``.
_DEPT_DISPLACEMENT_FIELD: dict[str, str] = {
    "rooms_dept_expense": "rooms_displacement_factor",
    "fb_dept_expense": "fb_displacement_factor",
    "other_dept_expense": "other_displacement_factor",
}
#: Where each line lands on ``ExpenseYear`` (provenance output path).
_LINE_OUTPUT_PATH: dict[str, str] = {
    "rooms_dept_expense": "dept_expenses.rooms",
    "fb_dept_expense": "dept_expenses.food_beverage",
    "other_dept_expense": "dept_expenses.other_operated",
    "administrative_general": "undistributed.administrative_general",
    "information_telecom": "undistributed.information_telecom",
    "sales_marketing": "undistributed.sales_marketing",
    "property_operations": "undistributed.property_operations",
    "utilities": "undistributed.utilities",
}
_UNDISTRIBUTED_LINES = (
    "administrative_general",
    "information_telecom",
    "sales_marketing",
    "property_operations",
    "utilities",
)
_YEAR_PATH = re.compile(r"^years\[(\d+)\]\.")
#: Days in the rooms-available year — the revenue engine's own convention
#: (``engines/revenue.py`` ``DAYS_PER_YEAR``).
_DAYS_PER_YEAR = 365

ProjectionMethodName = Literal["growth", "pct_revenue", "por", "par"]


class ProjectionMethod(BaseModel):
    """One analyst-selected projection driver for one expense line.

    ``growth``       Year-1 anchor * (1 + value)^(t-1); value None → the model
                     expense growth (``other_expense_growth`` for undistributed
                     lines when set).
    ``pct_revenue``  value * the relevant revenue (the department's own revenue
                     for departmental lines, total revenue for undistributed).
    ``por``          value * occupied rooms (keys * 365 * occupancy).
    ``par``          value * available rooms (keys * 365).

    For ``pct_revenue`` / ``por`` / ``par`` a None value holds the line's own
    Year-1 ratio (Year-1 anchor ÷ Year-1 driver) — derived from the model's
    Year-1 figure, never a benchmark constant.
    """

    model_config = ConfigDict(extra="forbid")

    method: ProjectionMethodName
    value: float | None = None


class LineMethodInfo(BaseModel):
    """The ACTIVE projection method for one line, as the engine ran it."""

    model_config = ConfigDict(extra="forbid")

    method: ProjectionMethodName
    # The driver value actually used (growth rate, share of revenue, $ per
    # occupied / available room). None only when it could not be resolved.
    value: float | None = None
    # ``override`` = analyst-selected; ``default`` = today's engine behaviour.
    source: Literal["default", "override"] = "default"
    note: str | None = None


class ExpenseEngineInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Sam, 2026-11-04 — model year → months open ÷ 12 for a year closed until the
    # opening. Those years' undistributed lines are prorated by it, so the closed
    # months carry no operating costs; departmental lines, fees and reserve follow
    # the revenue earned. Other years are untouched. Empty = no closure.
    open_shares_by_year: dict[int, float] = Field(default_factory=dict)
    # FON-122 — when a hotel closes at purchase, the day its T-12 ends (ISO) and
    # how many whole months before the close that is; the export calls a T-12
    # older than twelve months out of date. Move no number here.
    t12_period_end: str | None = None
    t12_months_before_close: int | None = None
    # The revenue the deal actually earns (closure and any displacement). Set with
    # the above; ``revenue`` is then the same deal without the closure.
    actual_revenue: FBRevenueOutput | None = None
    actual_occupancy_by_year: list[float] | None = None
    # Year 1 without its displacement or closure, set only when Year 1 has one. A
    # renovation year's revenue must not set the cost level every later year grows
    # from. Year 1's own figures are unchanged.
    seed_year_one: FBRevenueYear | None = None
    # FON-122 (Sam, 2026-11-23 / 2026-11-26) — the entry basis' revenue: the deal
    # with the closure and every displacement lever off AND Year 1's penetration
    # held at today's index (no ramp toward the stabilized target), set
    # whenever any of the three would move Year 1. The engine prices it once more
    # on this run's costs and publishes its Year-1 NOI before the FF&E reserve as
    # ``run_rate_noi_at_entry``. ``None`` when none applies — Year 1 itself is
    # then that figure.
    entry_revenue: FBRevenueOutput | None = None
    # FON-122 — the basis statement's own full-period NOI before the FF&E reserve
    # (its stated EBITDA); echoed for the in-place (T-12) cap. ``None`` unless stated.
    t12_ebitda: float | None = None
    # FON-130 — what the entry year was priced on and the T-12 behind it, for the
    # sentences under the Entry NOI. Moves no number.
    entry_context: EntryContext | None = None

    deal_id: UUID
    revenue: FBRevenueOutput
    hotel_type: Literal["limited", "select", "full", "lifestyle", "luxury"] = "full"
    mgmt_fee_pct: Annotated[float, Field(ge=0.0, le=0.10)] = 0.03
    ffe_reserve_pct: Annotated[float, Field(ge=0.0, le=0.10)] = 0.04
    expense_growth: Annotated[float, Field(ge=-0.5, le=0.5)] = 0.035
    # Opt-in separate inflation rate for the UNDISTRIBUTED operating
    # expense category (admin & general, IT, sales & marketing, property
    # operations, utilities) — the "Other expense inflation" knob on the
    # Financials Projections panel. When set, undistributed lines grow at
    # this rate in the ``grow_opex_independently`` path INSTEAD of the
    # blanket ``expense_growth``; departmental and fixed charges keep
    # growing at ``expense_growth``. When ``None`` (the default) the
    # undistributed category grows at ``expense_growth`` exactly as today,
    # so existing deals are byte-identical.
    other_expense_growth: Annotated[float, Field(ge=-0.5, le=0.5)] | None = None
    # Sam #9 — opt-in INCENTIVE management fee, distinct from the base fee
    # above (``mgmt_fee_pct`` × total revenue). A fraction of GOP after the
    # base fee: each year's incentive fee = max(0, GOP − base fee) × this
    # rate, deducted between the base fee and NOI. ``None`` (the default) =
    # no incentive fee: the engine emits ``incentive_mgmt_fee = None`` and
    # every NOI is byte-identical to before. No hurdle / owner's-priority
    # return is modelled — the fee is a straight share of GOP after the base
    # fee.
    incentive_mgmt_fee_pct_of_gop: Annotated[float, Field(ge=0.0, le=0.5)] | None = None
    # Sam finding 4 (2026-11) — the base management fee is contractual:
    # ``mgmt_fee_pct`` × projected total revenue in EVERY year, Year 1 included.
    # The T-12 ``mgmt_fee`` dollar line is historical and never drives the
    # projection. The one Year-1 dollar figure that wins is an analyst's
    # explicit override of the Year-1 fee (the runner passes it here only when
    # the analyst's value differs from what the deal resolved to); None → the
    # contractual % for Year 1 as for every other year.
    mgmt_fee_y1_override: Annotated[float, Field(ge=0.0)] | None = None
    # Review I-3 (2026-11) — the FF&E reserve is contractual in the same way:
    # ``ffe_reserve_pct`` × projected total revenue in every year, Year 1
    # included; the T-12 ``ffe_reserve`` dollars never drive the projection.
    # Only an analyst's explicit Year-1 reserve (a fixed dollar figure that
    # does not follow displacement) wins for Year 1.
    ffe_reserve_y1_override: Annotated[float, Field(ge=0.0)] | None = None
    # Review R3-I-1 (2026-11) — a management fee IN LIEU stated by the hotel
    # management agreement (the Angler HMA: "Base Fee: 3.25% of Hotel Gross
    # Revenues and $76,000 in Lieu Fee"): a fixed annual dollar amount on its
    # own line, deducted with the base fee before NOI. It escalates only at a
    # rate the agreement states (``mgmt_fee_in_lieu_escalation``); otherwise it
    # is flat and its trace says so. None (the default) → no line, and every
    # figure is byte-identical to before.
    mgmt_fee_in_lieu_usd: Annotated[float, Field(ge=0.0)] | None = None
    mgmt_fee_in_lieu_escalation: Annotated[float, Field(ge=-0.5, le=0.5)] | None = None
    overrides: dict[str, float] = Field(default_factory=dict)
    grow_opex_independently: bool = Field(
        default=False,
        description=(
            "When True, undistributed + fixed Y1 amounts are grown at "
            "``expense_growth`` for Y2..Yn. Departmental expense is always the "
            "department's Year-1 cost ratio × that year's department revenue, "
            "and mgmt fee and FF&E reserve always remain proportional to "
            "revenue. Use this for the standard hotel underwriting convention "
            "where undistributed opex grows ~3-3.5% while top line grows ~5%."
        ),
    )
    # Year-1 actuals lifted off the deal's extracted T-12. When present we
    # use these as the Y1 anchor instead of synthesizing from USALI ratios
    # — the synthesized numbers were Sam's QA #1 complaint (Insurance
    # $457K vs actual $1.16M; Utilities $905K vs actual $288K). Keys are
    # canonical USALI line names; missing keys still fall back to ratio
    # synthesis so partial extraction degrades gracefully.
    t12_actuals: dict[str, float] = Field(
        default_factory=dict,
        description=(
            "Year-1 actual expense lines extracted from the T-12. "
            "Recognized keys: rooms_dept_expense, fb_dept_expense, "
            "other_dept_expense, administrative_general, "
            "information_telecom, sales_marketing, property_operations, "
            "utilities, insurance, property_taxes. mgmt_fee and ffe_reserve "
            "lines are accepted but never drive the projection (both are "
            "contractual: mgmt_fee_pct / ffe_reserve_pct × revenue)."
        ),
    )
    # The T-12 revenue of each operated department, keyed by the revenue
    # field the department's expense is a share of (``rooms_revenue``,
    # ``fb_revenue``, ``other_revenue``). With a T-12 departmental expense it
    # fixes the department's cost ratio (expense ÷ that department's T-12
    # revenue), which then prices the department in EVERY year — Year 1
    # included — against the projected (possibly renovation-displaced)
    # department revenue. Absent → a T-12 departmental expense is the Year-1
    # dollar anchor and the ratio is those dollars ÷ the projected Year-1
    # department revenue.
    t12_dept_revenue: dict[str, float] = Field(
        default_factory=dict,
        description=(
            "T-12 revenue per operated department (rooms_revenue, fb_revenue, "
            "other_revenue) — the denominator of each T-12 departmental cost ratio."
        ),
    )
    # FON-41 / FON-59 #3 — the stabilized-year block. The expense engine is
    # the only engine that holds a projection's revenue AND its NOI on the same
    # year index, so it is where the stabilized year is published (see
    # ``engines/stabilization.py``). These four inputs are what it cannot
    # derive from its own output:
    #   • ``occupancy_by_year`` / ``adr_by_year`` — the revenue engine's
    #     projected paths, so the block can report the stabilized year's
    #     occupancy and ADR rather than making the UI re-read another engine.
    #   • ``stabilized_occupancy`` — the deal's post-ramp occupancy assumption
    #     (``starting_occupancy``), the primary derivation signal. Exactly what
    #     the debt engine is passed, so both resolve the SAME year.
    #   • ``stabilization_year`` — the analyst's 1-based model year. Wins over
    #     the derived signal; equal to it, it is not treated as an override.
    # All four default to None, so a caller that omits them gets a projection
    # byte-identical to before with ``stabilization`` resolved from the NOI
    # plateau alone (or left ``None``).
    occupancy_by_year: list[float] | None = None
    adr_by_year: list[float] | None = None
    stabilized_occupancy: Annotated[float, Field(ge=0.0, le=1.0)] | None = None
    stabilization_year: Annotated[int, Field(ge=1)] | None = None
    # FON-98 — the stabilization anchor inputs. ``reopening_date`` (ISO) is
    # the deal's reopening / re-flag date; with it the Year-3 default counts
    # from the first full operating year after reopening, placed on the
    # projection via ``acquisition_close_date`` (the same calendar anchor the
    # revenue engine uses). Both None → Year 3 after close, byte-identical.
    acquisition_close_date: str | None = None
    reopening_date: str | None = None
    # E-016 — analyst per-line projection methods, keyed by a
    # ``PROJECTION_METHOD_LINES`` name. A line with no entry runs exactly as
    # before (the Kimpton goldens depend on that). ``keys`` is needed only to
    # turn POR / PAR into dollars; the runner passes it alongside methods.
    projection_methods: dict[str, ProjectionMethod] = Field(default_factory=dict)
    keys: Annotated[int, Field(ge=1)] | None = None


class ExpenseYear(BaseModel):
    model_config = ConfigDict(extra="forbid")

    year: Annotated[int, Field(ge=1)]
    total_revenue: Annotated[float, Field(ge=0)]
    dept_expenses: DepartmentalExpenses
    undistributed: UndistributedExpenses
    mgmt_fee: Annotated[float, Field(ge=0)]
    # Sam #9 — the incentive management fee for the year, deducted after the
    # base ``mgmt_fee`` and before NOI. ``None`` when the deal carries no
    # ``incentive_mgmt_fee_pct_of_gop`` (no incentive fee modelled).
    incentive_mgmt_fee: Annotated[float, Field(ge=0)] | None = None
    # Review R3-I-1 — the agreement's fee in lieu for the year (None when the
    # deal carries none). Deducted after GOP with the base fee.
    mgmt_fee_in_lieu: Annotated[float, Field(ge=0)] | None = None
    ffe_reserve: Annotated[float, Field(ge=0)]
    fixed_charges: FixedCharges
    gop: float
    # `noi` here is GOP - Mgmt Fee - FF&E Reserve - Fixed Charges, i.e.
    # cash flow after reserves. That's what the returns engine consumes
    # for cap-rate math today. Renaming/changing the math would shift
    # every returns IRR/MOIC; we add `noi_institutional` instead.
    noi: float
    # NOI per institutional cap-rate convention: GOP minus Management
    # Fee minus Fixed Charges, BEFORE the FF&E reserve. This is what
    # Eshan / Rani expect on the P&L statement (cap-rate basis). UI
    # consumers should prefer this field for display labelled "NOI".
    # Legacy persisted rows have `None`; UI falls back to `noi` then.
    noi_institutional: float | None = None


#: Display names for the synthesized-line provenance (B3).
_LINE_DISPLAY: dict[str, str] = {
    "rooms_dept_expense": "Rooms department expense",
    "fb_dept_expense": "F&B department expense",
    "other_dept_expense": "Other operated department expense",
    "administrative_general": "Administrative & general",
    "information_telecom": "Information & telecommunications",
    "sales_marketing": "Sales & marketing",
    "property_operations": "Property operations & maintenance",
    "utilities": "Utilities",
    "property_taxes": "Property taxes",
    "insurance": "Insurance",
    "other_fixed": "Other fixed charges",
}


class SynthesizedLine(BaseModel):
    """B3 (go-live audit) — one Year-1 expense line the T-12 does not carry,
    synthesized at a ratio. ``source`` is ``seed`` when the ratio is the
    hotel-type default (``HOTEL_TYPE_DEFAULTS``) and ``ratio_override`` when
    the deal's ratio override (an applied benchmark / portfolio ratio) set
    it; ``reason`` is the sentence every export prints beside the line."""

    model_config = ConfigDict(extra="forbid")

    line: str
    label: str
    value: float
    #: The line's effective share of ``basis`` (for an undistributed / fixed
    #: line: the category ratio × the line's canonical weight).
    ratio: float
    #: The ratio key the line rides on (``rooms_dept_pct`` …).
    ratio_key: str
    basis: Literal["rooms_revenue", "fb_revenue", "other_revenue", "total_revenue"]
    source: Literal["seed", "ratio_override"]
    reason: str


def _ratio(actual: float, as_if_open: float) -> float:
    return actual / as_if_open if as_if_open else 0.0


def _read_path(row: BaseModel, path: str) -> float | None:
    value: object = row
    for part in path.split("."):
        value = getattr(value, part, None)
    return value if isinstance(value, (int, float)) else None


class ExpenseEngineOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deal_id: UUID
    years: list[ExpenseYear]
    noi_cagr: float
    # Lines whose Y1 came from the T-12 actuals rather than USALI ratios.
    # The web app surfaces this list as a footnote on the Operating
    # Statement so reviewers know which numbers are real vs synthesized.
    sourced_from_t12: list[str] = Field(default_factory=list)
    # FON-122 (Sam, 2026-11-23 / 2026-11-26) — the entry NOI the going-in cap is
    # struck on, for every deal: Year 1 at today's index to the benchmark (the
    # penetration held at today's index, no ramp), NO closure, NO displacement,
    # NOI before the FF&E reserve priced on this run's costs. A deal with none of
    # the three reads its own ``years[0].noi_institutional`` here. The field keeps
    # its name for payload compatibility. ``None`` only when the engine built no years.
    run_rate_noi_at_entry: float | None = None
    # Fix 2026-11-28 — WHICH rule ``run_rate_noi_at_entry`` was struck under:
    # :data:`ENTRY_NOI_BASIS_STAMP` whenever the figure above is published.
    # Absent on a run from before the stamp: the exports and the web then label
    # that figure "earlier run" and never claim the T-12-index basis for it.
    # ``None`` only when there is no entry NOI to stamp.
    run_rate_noi_basis: str | None = None
    # FON-122 — the basis statement's own full-period NOI before the FF&E
    # reserve (T-12 EBITDA, an input echo): the in-place cap's numerator.
    t12_ebitda: float | None = None
    # FON-130 (Sam, 2026-12-17) — why the entry NOI is not the T-12's NOI: the
    # management-fee basis beside the T-12's own fee, then the entry year's
    # occupancy and ADR beside the T-12's. Whole sentences without a final stop,
    # written once here and printed verbatim on every surface. Empty on an earlier run.
    entry_noi_disclosures: list[str] = Field(default_factory=list)
    # FON-130 — the statement's stated NOI against the lines read from it; ``None`` when they foot.
    t12_noi_disclosure: str | None = None
    # FON-122 — the T-12's period end and its age at the close (input echoes).
    t12_period_end: str | None = None
    t12_months_before_close: int | None = None
    # B3 (go-live audit) — the Year-1 lines the T-12 does NOT carry and the
    # engine synthesized at a ratio, each with its provenance and reason.
    # Empty when every line is an actual (or folded into a grounded category).
    synthesized_lines: list[SynthesizedLine] = Field(default_factory=list)
    # FON-25 — per-value provenance sidecar (see provenance.py). Keyed by
    # dotted output path, e.g. "years[0].noi". Empty by default.
    provenance: dict[str, ValueTrace] = Field(default_factory=dict)
    # FON-41 / FON-59 #3 — THE stabilized operating year. One block, read from
    # one year index, so Overview, the IC memo and Scenario Analysis cannot
    # print three different "stabilized" numbers. ``None`` when no year
    # resolves — every consumer then renders a dash with a reason, never a zero
    # and never the exit-year reversion.
    stabilization: StabilizedYear | None = None
    # E-016 — the active projection method per departmental / undistributed
    # line (default or analyst override) so the P&L can show it on each row.
    line_methods: dict[str, LineMethodInfo] = Field(default_factory=dict)


class ExpenseEngine(BaseEngine[ExpenseEngineInput, ExpenseEngineOutput]):
    """Compute departmental, undistributed, fixed expenses → GOP → NOI."""

    name = "expense"

    @staticmethod
    def _closed_year(
        payload: ExpenseEngineInput, row: ExpenseYear, actual: FBRevenueYear, as_open: FBRevenueYear, share: float
    ) -> ExpenseYear:
        """A year the closure touches, from the same deal's ``row`` without it."""
        i = row.year - 1
        occupied_share = None
        if payload.actual_occupancy_by_year and payload.occupancy_by_year and payload.occupancy_by_year[i]:
            occupied_share = payload.actual_occupancy_by_year[i] / payload.occupancy_by_year[i]
        revenue_share = _ratio(actual.total_revenue, as_open.total_revenue)

        def _by_method(line: str, default: float) -> float:
            """An analyst's projection method says what the line moves with."""
            spec = payload.projection_methods.get(line)
            if spec is None:
                return default
            if spec.method == "por" and occupied_share is not None:
                return occupied_share
            if spec.method == "pct_revenue":
                return default if line in _DEPARTMENTAL_LINES else revenue_share
            return share

        rooms = row.dept_expenses.rooms * _by_method(
            "rooms_dept_expense", _ratio(actual.rooms_revenue, as_open.rooms_revenue)
        )
        fb = row.dept_expenses.food_beverage * _by_method(
            "fb_dept_expense", _ratio(actual.fb_revenue, as_open.fb_revenue)
        )
        other = row.dept_expenses.other_operated * _by_method(
            "other_dept_expense", _ratio(actual.other_revenue, as_open.other_revenue)
        )
        dept_total = rooms + fb + other
        undist_lines = {
            line: getattr(row.undistributed, line) * _by_method(line, share) for line in _UNDISTRIBUTED_LINES
        }
        undist = row.undistributed.model_copy(update={**undist_lines, "total": sum(undist_lines.values())})
        # Sam, 2026-11-05: taxes and insurance don't stop when a hotel closes, on any
        # deal type until a carry line exists: left out, they would overstate returns.
        fixed = row.fixed_charges
        gop = actual.total_revenue - dept_total - undist.total
        # An analyst's Year-1 fee or reserve is fixed dollars for a full year: months open.
        mgmt = row.mgmt_fee * (share if row.year == 1 and payload.mgmt_fee_y1_override is not None else revenue_share)
        ffe = row.ffe_reserve * (share if row.year == 1 and payload.ffe_reserve_y1_override is not None else revenue_share)
        in_lieu = row.mgmt_fee_in_lieu * share if row.mgmt_fee_in_lieu is not None else None
        incentive = (
            max(0.0, gop - mgmt - (in_lieu or 0.0)) * payload.incentive_mgmt_fee_pct_of_gop
            if row.incentive_mgmt_fee is not None and payload.incentive_mgmt_fee_pct_of_gop is not None
            else None
        )
        noi_institutional = gop - mgmt - fixed.total - (in_lieu or 0.0) - (incentive or 0.0)
        return row.model_copy(
            update={
                "total_revenue": actual.total_revenue,
                "dept_expenses": row.dept_expenses.model_copy(
                    update={"rooms": rooms, "food_beverage": fb, "other_operated": other, "total": dept_total}
                ),
                "undistributed": undist,
                "fixed_charges": fixed,
                "mgmt_fee": mgmt,
                "ffe_reserve": ffe,
                "mgmt_fee_in_lieu": in_lieu,
                "incentive_mgmt_fee": incentive,
                "gop": gop,
                "noi": noi_institutional - ffe,
                "noi_institutional": noi_institutional,
            }
        )

    def _entry_year(self, payload: ExpenseEngineInput) -> ExpenseYear | None:
        """FON-122 — Year 1 (its NOI before the FF&E reserve is the entry NOI) priced on
        ``payload.entry_revenue`` (the deal with its closure and every
        displacement lever off, Year 1 at today's index) with this run's
        cost inputs: no closure share, no earned-revenue override and no seed (an
        undisplaced year seeds itself)."""
        entry = self.run(
            payload.model_copy(
                update={
                    "revenue": payload.entry_revenue,
                    "entry_revenue": None,
                    "entry_context": None,
                    "seed_year_one": None,
                    "open_shares_by_year": {},
                    "actual_revenue": None,
                    "actual_occupancy_by_year": None,
                }
            )
        )
        return entry.years[0] if entry.years else None

    def run(self, payload: ExpenseEngineInput) -> ExpenseEngineOutput:
        defaults = {
            **HOTEL_TYPE_DEFAULTS.get(payload.hotel_type, HOTEL_TYPE_DEFAULTS["full"]),
            **payload.overrides,
        }
        actuals = payload.t12_actuals or {}

        # Track which lines we sourced from the T-12 actuals so the UI
        # can show a per-line "from T-12" badge. We only mark Y1 — out-
        # years are always grown forward from the chosen Y1 anchor. The
        # management fee is contractual (% of revenue), so a T-12 fee line
        # grounds nothing and is not listed.
        sourced: list[str] = sorted(
            k for k in actuals if k not in ("mgmt_fee", "ffe_reserve")
        )

        # Undistributed canonical USALI bucket weights. Sales & Marketing
        # and Utilities used to share the same 0.24 multiplier, which
        # produced identical $ figures (Sam QA #1: "S&M and Utilities
        # both exactly $905K — clearly a benchmark formula error"). The
        # corrected mix below sums to 1.0 with realistic industry shares.
        UNDIST_WEIGHTS = {
            "administrative_general": 0.28,
            "information_telecom": 0.07,
            "sales_marketing": 0.20,
            "property_operations": 0.20,
            "utilities": 0.25,
        }
        # Fixed charges canonical mix.
        FIXED_WEIGHTS = {
            "property_taxes": 0.55,
            "insurance": 0.40,
            "other_fixed": 0.05,
        }
        # A category is treated as fully grounded by the T-12 (so omitted
        # sub-lines are folded, not ratio-synthesized) once its captured
        # lines cover at least this share of the canonical weight. Set high
        # enough that a comprehensive T-12 (Harbor Palms: 0.93 undist / 0.95
        # fixed) grounds, while a sparse extraction (one or two lines) does
        # not and keeps synthesizing the rest.
        _CATEGORY_GROUNDED_MIN_WEIGHT = 0.80

        def _undist_from_actuals_or_share(
            line: str, undist_total: float, *, category_grounded: bool
        ) -> float:
            # A line the T-12 itemized always takes its actual value. The
            # ``category_grounded`` flag only governs OMITTED lines: when the
            # T-12 comprehensively itemized the category, an omitted sub-line
            # (e.g. ``information_telecom`` folded into admin & general on a
            # smaller-hotel P&L) is treated as already captured (0) rather
            # than re-synthesized at a ratio. Injecting a phantom line there
            # double-counts cost and pushes Y1 NOI BELOW the T-12's own
            # stated NOI (Harbor Palms: a $236K phantom IT line understated
            # NOI by ~1.8pts). A sparse extraction is NOT grounded, so its
            # missing lines still synthesize from the weighted share.
            if line in actuals:
                return float(actuals[line])
            if category_grounded:
                return 0.0
            return undist_total * UNDIST_WEIGHTS[line]

        def _fixed_from_actuals_or_share(
            line: str, fixed_total: float, *, category_grounded: bool
        ) -> float:
            # Same contract as undistributed: a captured line always uses its
            # actual; once the T-12 comprehensively breaks out fixed charges
            # (property taxes + insurance), a missing ``other_fixed`` folds to
            # 0 instead of synthesizing a ratio share.
            if line in actuals:
                return float(actuals[line])
            if category_grounded:
                return 0.0
            return fixed_total * FIXED_WEIGHTS[line]

        years: list[ExpenseYear] = []
        # FON-25 — per-value provenance sidecar for the P&L waterfall.
        prov: dict[str, ValueTrace] = {}
        # E-016 — analyst per-line projection methods (recognized lines only).
        methods: dict[str, ProjectionMethod] = {
            k: v
            for k, v in payload.projection_methods.items()
            if k in PROJECTION_METHOD_LINES
        }
        resolved_value: dict[str, float] = {}
        unresolved: dict[str, str] = {}
        occupancy_path = payload.occupancy_by_year or []

        def _line_drivers(line: str, t: int, rev_year: object) -> dict[str, float | None]:
            if line in _DEPARTMENTAL_LINES:
                revenue_base = float(getattr(rev_year, _DEPT_REVENUE_FIELD[line]))
            else:
                revenue_base = float(rev_year.total_revenue)  # type: ignore[attr-defined]
            available = (
                float(payload.keys * _DAYS_PER_YEAR) if payload.keys else None
            )
            occupied = (
                available * float(occupancy_path[t])
                if available is not None and t < len(occupancy_path)
                else None
            )
            default_growth = (
                payload.other_expense_growth
                if line not in _DEPARTMENTAL_LINES
                and payload.other_expense_growth is not None
                else payload.expense_growth
            )
            return {
                "revenue": revenue_base,
                "occupied": occupied,
                "available": available,
                "growth": default_growth,
            }

        def _project_line(
            line: str,
            spec: ProjectionMethod,
            t: int,
            anchor: float,
            drivers: dict[str, float | None],
            y1_drivers: dict[str, float | None],
        ) -> tuple[float | None, float, str]:
            """(value, driver value used, formula) — value None if unresolvable."""
            if spec.method == "growth":
                g = spec.value if spec.value is not None else float(drivers["growth"] or 0.0)
                return (
                    anchor * (1.0 + g) ** t,
                    g,
                    f"{line} = year1_anchor * (1 + growth)^{t}",
                )
            key = {"pct_revenue": "revenue", "por": "occupied", "par": "available"}[
                spec.method
            ]
            label = {
                "pct_revenue": (
                    "department_revenue" if line in _DEPARTMENTAL_LINES
                    else "total_revenue"
                ),
                "por": "occupied_rooms",
                "par": "available_rooms",
            }[spec.method]
            driver = drivers[key]
            if driver is None:
                return (
                    None,
                    0.0,
                    f"{spec.method} needs {label}, which is unavailable "
                    "(no key count / occupancy) — default method kept",
                )
            ratio = spec.value
            if ratio is None:
                y1_driver = y1_drivers[key]
                if not y1_driver:
                    return (
                        None,
                        0.0,
                        f"{spec.method} with no value needs a Year-1 {label} "
                        "to hold the Year-1 ratio — default method kept",
                    )
                ratio = anchor / float(y1_driver)
            return (
                ratio * float(driver),
                ratio,
                f"{line} = {spec.method}_value * {label}",
            )

        # Year-1 anchors used when growing opex independently of revenue.
        y1_dept_rooms = y1_dept_fb = y1_dept_other = 0.0
        # Departmental cost ratio per line, fixed in Year 1 and carried every
        # year (Sam, Kimpton finding 2; review C-1 / I-2): line → (ratio,
        # basis). The ratio is always on UNDISPLACED revenue, so a displaced
        # year's expense is displaced with its revenue. basis, first that is
        # inside ``DEPT_RATIO_BAND``:
        #   ``t12_ratio``   T-12 expense ÷ T-12 revenue of the same statement
        #                   and period (``t12_dept_revenue``; the runner pairs);
        #   ``t12_dollars`` T-12 expense ÷ undisplaced projected Year-1
        #                   department revenue (no paired T-12 revenue);
        #   ``default``     the hotel-type / override / applied-benchmark ratio.
        # A T-12 basis rejected by the band is recorded in ``dept_review`` and
        # every year of the line carries ``needs_review``.
        dept_ratio: dict[str, tuple[float, str]] = {}
        dept_review: dict[str, str] = {}
        dept_y1_value: dict[str, float] = {}

        def _in_band(line: str, ratio: float) -> bool:
            lo, hi = DEPT_RATIO_BAND[line]
            return lo < ratio <= hi

        def _resolve_dept_ratio(line: str, y1_revenue: float, y1_factor: float) -> float:
            """Fix ``line``'s ratio from Year 1; return the Year-1 expense."""
            ratio_d = float(defaults[_DEPT_RATIO_KEY[line]])
            if line not in actuals:
                dept_ratio[line] = (ratio_d, "default")
                return y1_revenue * ratio_d
            actual = float(actuals[line])
            rev_field = _DEPT_REVENUE_FIELD[line]
            lo, hi = DEPT_RATIO_BAND[line]
            rejected: list[str] = []
            t12_rev = payload.t12_dept_revenue.get(rev_field)
            if t12_rev is not None and t12_rev > 0:
                ratio = actual / float(t12_rev)
                if _in_band(line, ratio):
                    dept_ratio[line] = (ratio, "t12_ratio")
                    return y1_revenue * ratio
                rejected.append(
                    f"the T-12 ratio {actual:,.0f} ÷ {float(t12_rev):,.2f} = {ratio:.2%}"
                )
            undisplaced = y1_revenue / y1_factor if y1_factor > 0 else 0.0
            if undisplaced > 0:
                ratio = actual / undisplaced
                if _in_band(line, ratio):
                    dept_ratio[line] = (ratio, "t12_dollars")
                    if rejected:
                        dept_review[line] = (
                            f"Needs review: {rejected[0]} is outside the plausible "
                            f"{lo:.0%}–{hi:.0%} band, so the T-12 expense is priced "
                            f"on projected Year-1 {rev_field.replace('_', ' ')} "
                            f"instead ({ratio:.2%})."
                        )
                    return y1_revenue * ratio
                rejected.append(
                    f"the T-12 expense ÷ projected Year-1 "
                    f"{rev_field.replace('_', ' ')} = {ratio:.2%}"
                )
            else:
                rejected.append(
                    f"no Year-1 {rev_field.replace('_', ' ')} to price the T-12 "
                    "expense against"
                )
            dept_ratio[line] = (ratio_d, "default")
            dept_review[line] = (
                f"Needs review: {' and '.join(rejected)} — outside the plausible "
                f"{lo:.0%}–{hi:.0%} band, so the line runs on the "
                f"{'ratio override' if _DEPT_RATIO_KEY[line] in payload.overrides else 'hotel-type default'} "
                f"{ratio_d:.2%} instead of the T-12 expense {actual:,.0f}."
            )
            return y1_revenue * ratio_d

        def _dept_trace(
            line: str,
            idx: int,
            revenue: float,
            value: float,
            ratio: float,
            basis: str,
        ) -> ValueTrace:
            """The trace of one departmental line in one year."""
            rev_field = _DEPT_REVENUE_FIELD[line]
            ratio_name = _DEPT_RATIO_KEY[line].replace("_pct", "_ratio")
            label = _LINE_DISPLAY[line]
            rev_input = ValueInput(
                name=rev_field, value=revenue, traces_to=f"fb.years[{idx}].{rev_field}"
            )
            if basis == "t12_ratio":
                t12_rev = float(payload.t12_dept_revenue[rev_field])
                return ValueTrace(
                    value=value,
                    formula=f"{line} = {rev_field} × {ratio_name}",
                    inputs=[
                        rev_input,
                        ValueInput(name=ratio_name, value=ratio),
                        ValueInput(
                            name=f"t12_{line}",
                            value=float(actuals[line]),
                            assumption_key=line,
                        ),
                        ValueInput(name=f"t12_{rev_field}", value=t12_rev),
                    ],
                    note=(
                        f"{label} at the T-12 cost ratio "
                        f"({float(actuals[line]):,.0f} ÷ {t12_rev:,.0f} = {ratio:.2%}) "
                        f"of this year's {rev_field.replace('_', ' ')}."
                    ),
                )
            if basis == "t12_dollars":
                return ValueTrace(
                    value=value,
                    formula=f"{line} = {rev_field} × {ratio_name}",
                    inputs=[
                        rev_input,
                        ValueInput(name=ratio_name, value=ratio),
                        ValueInput(
                            name=f"t12_{line}",
                            value=float(actuals[line]),
                            assumption_key=line,
                        ),
                    ],
                    note=(
                        f"{label}: the T-12 expense over projected, undisplaced "
                        f"Year-1 {rev_field.replace('_', ' ')} ({ratio:.2%}; no "
                        "T-12 revenue from the same statement to pair it with), "
                        "applied to this year's revenue."
                    ),
                )
            ratio_key = _DEPT_RATIO_KEY[line]
            from_override = ratio_key in payload.overrides
            return ValueTrace(
                value=value,
                formula=f"{line} = {rev_field} × {ratio_key}",
                inputs=[
                    rev_input,
                    ValueInput(
                        name=ratio_key,
                        value=ratio,
                        source=None if from_override else "seed",
                    ),
                ],
                note=(
                    f"{label} at the "
                    + (
                        "applied ratio override"
                        if from_override
                        else f"hotel-type default ({payload.hotel_type})"
                    )
                    + f" {ratio:.2%} of this year's {rev_field.replace('_', ' ')}."
                ),
            )

        def _dept_value(line: str, revenue: float) -> float:
            return revenue * dept_ratio[line][0]
        y1_undist_lines: dict[str, float] = {}
        y1_fixed_lines: dict[str, float] = {}
        y1_undist_total = y1_fixed_total = 0.0
        # B3 — line → (ratio, ratio_key, basis, Year-1 value) for each
        # Year-1 line synthesized at a ratio.
        y1_synth: dict[str, tuple[float, str, str, float]] = {}

        for idx, rev_year in enumerate(payload.revenue.years):
            rooms = rev_year.rooms_revenue
            fb = rev_year.fb_revenue
            other = rev_year.other_revenue
            total = rev_year.total_revenue
            is_y1 = idx == 0
            use_actuals = is_y1 and bool(actuals)

            # Departmental — the department's Year-1 cost ratio × this year's
            # department revenue, in every year and either growth mode.
            if is_y1:
                for _line, _rev in (
                    ("rooms_dept_expense", rooms),
                    ("fb_dept_expense", fb),
                    ("other_dept_expense", other),
                ):
                    dept_y1_value[_line] = _resolve_dept_ratio(
                        _line,
                        _rev,
                        float(getattr(rev_year, _DEPT_DISPLACEMENT_FIELD[_line])),
                    )
                dept_rooms = dept_y1_value["rooms_dept_expense"]
                dept_fb = dept_y1_value["fb_dept_expense"]
                dept_other = dept_y1_value["other_dept_expense"]
            else:
                dept_rooms = _dept_value("rooms_dept_expense", rooms)
                dept_fb = _dept_value("fb_dept_expense", fb)
                dept_other = _dept_value("other_dept_expense", other)
            for _line, _rev, _val in (
                ("rooms_dept_expense", rooms, dept_rooms),
                ("fb_dept_expense", fb, dept_fb),
                ("other_dept_expense", other, dept_other),
            ):
                _ratio, _basis = dept_ratio[_line]
                _review = dept_review.get(_line)
                if _basis == "default" and is_y1 and _review is None:
                    # The Year-1 seed / benchmark trace is published with the
                    # synthesized lines below.
                    continue
                _trace = _dept_trace(_line, idx, _rev, _val, _ratio, _basis)
                if _review is not None:
                    # Review C-1 — the analyst notice: the value's badge reads
                    # "Needs review" and the note names the rejected figure.
                    _trace.reason = ReasonCode.NEEDS_REVIEW
                    _trace.note = f"{_review} {_trace.note or ''}".strip()
                prov[f"years[{idx}].{_LINE_OUTPUT_PATH[_line]}"] = _trace

            if payload.grow_opex_independently and idx > 0:
                growth = (1.0 + payload.expense_growth) ** idx
                # Undistributed ("other") expenses grow at their own rate
                # when the analyst set ``other_expense_growth`` on the
                # Projections panel; otherwise they track ``expense_growth``
                # exactly as before (None → byte-identical out-years).
                other_growth = (
                    (1.0 + payload.other_expense_growth) ** idx
                    if payload.other_expense_growth is not None
                    else growth
                )
                undist_lines = {
                    k: v * other_growth for k, v in y1_undist_lines.items()
                }
                fixed_lines = {k: v * growth for k, v in y1_fixed_lines.items()}
                undist_total = y1_undist_total * other_growth
                fixed_total = y1_fixed_total * growth
            else:
                # Undistributed: build per-line first so actual overrides
                # take effect. A category counts as "grounded" only when the
                # T-12 captured most of its expected weight (>= 0.80 of the
                # USALI mix). Then omitted lines are folded (0), not
                # ratio-synthesized — the T-12 already accounts for them. A
                # sparse extraction (one or two lines) stays below the bar and
                # still synthesizes the missing lines, so we never zero out a
                # real cost just because it wasn't itemized.
                undist_captured = sum(
                    UNDIST_WEIGHTS[line]
                    for line in UNDIST_WEIGHTS
                    if line in actuals
                )
                undist_grounded = use_actuals and undist_captured >= _CATEGORY_GROUNDED_MIN_WEIGHT
                undist_pool_total = total * defaults["undistributed_pct_revenue"]
                undist_lines = {
                    line: _undist_from_actuals_or_share(
                        line, undist_pool_total, category_grounded=undist_grounded
                    )
                    for line in UNDIST_WEIGHTS
                }
                undist_total = sum(undist_lines.values())

                # Fixed charges: same weight-coverage gate.
                fixed_captured = sum(
                    FIXED_WEIGHTS[line]
                    for line in FIXED_WEIGHTS
                    if line in actuals
                )
                fixed_grounded = use_actuals and fixed_captured >= _CATEGORY_GROUNDED_MIN_WEIGHT
                fixed_pool_total = total * defaults["fixed_pct_revenue"]
                fixed_lines = {
                    line: _fixed_from_actuals_or_share(
                        line, fixed_pool_total, category_grounded=fixed_grounded
                    )
                    for line in FIXED_WEIGHTS
                }
                fixed_total = sum(fixed_lines.values())

                if is_y1:
                    # B3 — every Year-1 line the T-12 does not carry and the
                    # category did not fold is synthesized at a ratio.
                    for line, basis, ratio_key, value in (
                        ("rooms_dept_expense", "rooms_revenue", "rooms_dept_pct", dept_rooms),
                        ("fb_dept_expense", "fb_revenue", "fb_dept_pct", dept_fb),
                        ("other_dept_expense", "other_revenue", "other_dept_pct", dept_other),
                    ):
                        if not (use_actuals and line in actuals):
                            y1_synth[line] = (
                                float(defaults[ratio_key]), ratio_key, basis, value
                            )
                    for line, weight in UNDIST_WEIGHTS.items():
                        if line not in actuals and not undist_grounded:
                            y1_synth[line] = (
                                float(defaults["undistributed_pct_revenue"]) * weight,
                                "undistributed_pct_revenue",
                                "total_revenue",
                                undist_lines[line],
                            )
                    for line, weight in FIXED_WEIGHTS.items():
                        if line not in actuals and not fixed_grounded:
                            y1_synth[line] = (
                                float(defaults["fixed_pct_revenue"]) * weight,
                                "fixed_pct_revenue",
                                "total_revenue",
                                fixed_lines[line],
                            )
                    y1_dept_rooms, y1_dept_fb, y1_dept_other = dept_rooms, dept_fb, dept_other
                    y1_undist_lines = dict(undist_lines)
                    y1_undist_total = undist_total
                    y1_fixed_lines = dict(fixed_lines)
                    y1_fixed_total = fixed_total
                    if payload.seed_year_one is not None:
                        seed = payload.seed_year_one
                        y1_dept_rooms = _dept_value("rooms_dept_expense", seed.rooms_revenue)
                        y1_dept_fb = _dept_value("fb_dept_expense", seed.fb_revenue)
                        y1_dept_other = _dept_value("other_dept_expense", seed.other_revenue)
                        y1_undist_lines = {
                            line: _undist_from_actuals_or_share(
                                line,
                                seed.total_revenue * defaults["undistributed_pct_revenue"],
                                category_grounded=undist_grounded,
                            )
                            for line in UNDIST_WEIGHTS
                        }
                        y1_undist_total = sum(y1_undist_lines.values())
                        y1_fixed_lines = {
                            line: _fixed_from_actuals_or_share(
                                line,
                                seed.total_revenue * defaults["fixed_pct_revenue"],
                                category_grounded=fixed_grounded,
                            )
                            for line in FIXED_WEIGHTS
                        }
                        y1_fixed_total = sum(y1_fixed_lines.values())

            if methods:
                line_values = {
                    "rooms_dept_expense": dept_rooms,
                    "fb_dept_expense": dept_fb,
                    "other_dept_expense": dept_other,
                    **undist_lines,
                }
                y1_anchor = {
                    "rooms_dept_expense": y1_dept_rooms,
                    "fb_dept_expense": y1_dept_fb,
                    "other_dept_expense": y1_dept_other,
                    **y1_undist_lines,
                }
                undist_touched = False
                for line, spec in methods.items():
                    new_val, used, formula = _project_line(
                        line,
                        spec,
                        idx,
                        y1_anchor[line],
                        _line_drivers(line, idx, rev_year),
                        _line_drivers(line, 0, payload.revenue.years[0]),
                    )
                    if new_val is None:
                        # Unresolvable (e.g. POR without a key count) — the
                        # line keeps its default figure; recorded below.
                        unresolved[line] = formula
                        continue
                    line_values[line] = new_val
                    resolved_value[line] = used
                    if line not in _DEPARTMENTAL_LINES:
                        undist_touched = True
                    prov[f"years[{idx}].{_LINE_OUTPUT_PATH[line]}"] = ValueTrace(
                        value=new_val,
                        formula=formula,
                        inputs=[
                            ValueInput(
                                name=f"{spec.method}_value",
                                value=used,
                                assumption_key=f"projection_methods.{line}.value",
                            ),
                        ],
                        assumption_key=f"projection_methods.{line}.method",
                        note=(
                            f"Analyst projection method '{spec.method}' "
                            f"(value {used:.6g}) for {line}."
                        ),
                    )
                dept_rooms = line_values["rooms_dept_expense"]
                dept_fb = line_values["fb_dept_expense"]
                dept_other = line_values["other_dept_expense"]
                if undist_touched:
                    undist_lines = {k: line_values[k] for k in UNDIST_WEIGHTS}
                    undist_total = sum(undist_lines.values())

            dept_total = dept_rooms + dept_fb + dept_other
            undist = UndistributedExpenses(
                administrative_general=undist_lines["administrative_general"],
                information_telecom=undist_lines["information_telecom"],
                sales_marketing=undist_lines["sales_marketing"],
                property_operations=undist_lines["property_operations"],
                utilities=undist_lines["utilities"],
                total=undist_total,
            )

            gop = total - dept_total - undist_total
            # Sam finding 4 — contractual % × this year's (possibly displaced)
            # total revenue; only an analyst's explicit Year-1 fee overrides it.
            mgmt_from_override = is_y1 and payload.mgmt_fee_y1_override is not None
            mgmt_fee = (
                float(payload.mgmt_fee_y1_override)  # type: ignore[arg-type]
                if mgmt_from_override
                else total * payload.mgmt_fee_pct
            )
            # Review I-3 — reserve % × this year's (possibly displaced) total
            # revenue; only an analyst's explicit Year-1 reserve overrides it.
            ffe_from_override = is_y1 and payload.ffe_reserve_y1_override is not None
            ffe = (
                float(payload.ffe_reserve_y1_override)  # type: ignore[arg-type]
                if ffe_from_override
                else total * payload.ffe_reserve_pct
            )
            # Review M-1 — an analyst's Year-1 fee / reserve is a fixed dollar
            # figure; its trace says so (it does not follow displacement).
            for _key, _flag, _val, _pct in (
                ("mgmt_fee", mgmt_from_override, mgmt_fee, "mgmt_fee_pct"),
                ("ffe_reserve", ffe_from_override, ffe, "ffe_reserve_pct"),
            ):
                if _flag:
                    prov[f"years[{idx}].{_key}"] = ValueTrace(
                        value=_val,
                        formula=f"{_key} = analyst Year-1 override (fixed $)",
                        assumption_key=_key,
                        note=(
                            "Analyst Year-1 override: a fixed dollar amount, not a % "
                            "of revenue — it does not follow renovation displacement. "
                            f"Later years run at {_pct} × total revenue."
                        ),
                    )
            fixed = FixedCharges(
                property_taxes=fixed_lines["property_taxes"],
                insurance=fixed_lines["insurance"],
                rent=0.0,
                other_fixed=fixed_lines["other_fixed"],
                total=fixed_total,
            )
            # Sam #9 — the incentive management fee (opt-in). A share of GOP
            # after the base fee, never negative: a year whose GOP does not
            # cover the base fee earns the operator no incentive. Unset →
            # ``None`` and nothing below changes (``incentive_deduction`` 0.0
            # is never added, so NOI keeps its exact float arithmetic).
            idx = len(years)
            # Review R3-I-1 — the agreement's fee in lieu, its own line.
            in_lieu: float | None = None
            if payload.mgmt_fee_in_lieu_usd is not None:
                esc = payload.mgmt_fee_in_lieu_escalation
                in_lieu = (
                    payload.mgmt_fee_in_lieu_usd * (1.0 + esc) ** idx
                    if esc is not None
                    else payload.mgmt_fee_in_lieu_usd
                )
                in_lieu_inputs = [
                    ValueInput(
                        name="mgmt_fee_in_lieu_usd",
                        value=payload.mgmt_fee_in_lieu_usd,
                        assumption_key="mgmt_fee_in_lieu_usd",
                    )
                ]
                if esc is not None:
                    in_lieu_inputs.append(
                        ValueInput(
                            name="mgmt_fee_in_lieu_escalation",
                            value=esc,
                            assumption_key="mgmt_fee_in_lieu_escalation",
                        )
                    )
                prov[f"years[{idx}].mgmt_fee_in_lieu"] = ValueTrace(
                    value=in_lieu,
                    formula=(
                        f"mgmt_fee_in_lieu = mgmt_fee_in_lieu_usd × "
                        f"(1 + mgmt_fee_in_lieu_escalation)^{idx}"
                        if esc is not None
                        else "mgmt_fee_in_lieu = mgmt_fee_in_lieu_usd"
                    ),
                    inputs=in_lieu_inputs,
                    assumption_key="mgmt_fee_in_lieu_usd",
                    note=(
                        f"Management fee in lieu stated by the management agreement, "
                        f"escalated at the agreement's stated {esc:.2%} a year."
                        if esc is not None
                        else "Management fee in lieu stated by the management "
                        "agreement, held flat: the agreement states no escalation."
                    ),
                )
            incentive_pct = payload.incentive_mgmt_fee_pct_of_gop
            incentive_fee: float | None = None
            if incentive_pct is not None:
                incentive_base = max(
                    0.0, gop - mgmt_fee - (in_lieu if in_lieu is not None else 0.0)
                )
                incentive_fee = incentive_base * incentive_pct
                prov[f"years[{idx}].incentive_mgmt_fee"] = ValueTrace(
                    value=incentive_fee,
                    formula=(
                        "incentive_mgmt_fee = max(0, gop − management_fee) "
                        "× incentive_mgmt_fee_pct_of_gop"
                    ),
                    inputs=[
                        ValueInput(name="gop", value=gop, traces_to=f"years[{idx}].gop"),
                        ValueInput(
                            name="management_fee",
                            value=mgmt_fee,
                            assumption_key=(
                                "mgmt_fee" if mgmt_from_override else "mgmt_fee_pct"
                            ),
                        ),
                        ValueInput(
                            name="incentive_mgmt_fee_pct_of_gop",
                            value=incentive_pct,
                            assumption_key="incentive_mgmt_fee_pct_of_gop",
                        ),
                    ],
                    assumption_key="incentive_mgmt_fee_pct_of_gop",
                    note=(
                        "Incentive management fee — a share of GOP after the base "
                        "management fee, floored at zero when GOP does not cover the "
                        "base fee. No owner's-priority hurdle is modelled."
                    ),
                )

            # `noi` keeps its legacy meaning (after FF&E reserves) so
            # the returns engine cap-rate math is unchanged.
            noi = gop - mgmt_fee - ffe - fixed_total
            # Institutional NOI per US cap-rate convention: GOP minus
            # Management Fee minus Fixed Charges, BEFORE the FF&E
            # reserve. This is what UI consumers should label "NOI".
            noi_institutional = gop - mgmt_fee - fixed_total
            if in_lieu is not None:
                # Deducted only when the agreement states one (byte-identical
                # NOI otherwise).
                noi -= in_lieu
                noi_institutional -= in_lieu
            if incentive_fee is not None:
                # Deducted only when set, so an unset deal's NOI is the exact
                # same float expression as before (byte-identical goldens).
                noi -= incentive_fee
                noi_institutional -= incentive_fee

            # ─── Provenance for the two P&L waterfall values analysts most
            # want to explain: GOP and NOI (FON-25) ───
            # Which upstream value each of these two really came from. The
            # engine's revenue payload is the F&B engine's output (see
            # ``ExpenseEngineInput.revenue: FBRevenueOutput``), so the honest
            # cross-engine pointer is ``fb.*`` — the revenue engine's own
            # total_revenue is one hop further up, reached through fb's inputs.
            mgmt_from_actual = mgmt_from_override
            ffe_from_actual = ffe_from_override
            prov[f"years[{idx}].gop"] = ValueTrace(
                value=gop,
                formula="gop = total_revenue − departmental_expenses − undistributed_expenses",
                inputs=[
                    ValueInput(
                        name="total_revenue",
                        value=total,
                        traces_to=f"fb.years[{idx}].total_revenue",
                    ),
                    # Departmental / undistributed are each a sum over several
                    # USALI lines — some T-12 actuals, some ratio shares — so
                    # no single assumption owns either; none is asserted.
                    ValueInput(name="departmental_expenses", value=dept_total),
                    ValueInput(name="undistributed_expenses", value=undist_total),
                ],
                note=(
                    "Gross Operating Profit — USALI line above management fee. "
                    "departmental_expenses and undistributed_expenses are each a "
                    "sum over several USALI lines (T-12 actuals where extracted, "
                    "ratio shares otherwise), so neither names one assumption."
                ),
            )
            prov[f"years[{idx}].noi"] = ValueTrace(
                value=noi,
                formula="noi = gop − management_fee − ffe_reserve − fixed_charges",
                inputs=[
                    ValueInput(name="gop", value=gop, traces_to=f"years[{idx}].gop"),
                    # An analyst's explicit Year-1 fee IS the ``mgmt_fee``
                    # assumption; every other year (and Year 1 without one) is
                    # revenue × the ``mgmt_fee_pct`` assumption. Naming the
                    # right one is the whole point — the two ground to
                    # different evidence.
                    ValueInput(
                        name="management_fee",
                        value=mgmt_fee,
                        assumption_key="mgmt_fee" if mgmt_from_actual else "mgmt_fee_pct",
                    ),
                    ValueInput(
                        name="ffe_reserve",
                        value=ffe,
                        assumption_key=(
                            "ffe_reserve" if ffe_from_actual else "ffe_reserve_pct"
                        ),
                    ),
                    # Property taxes + insurance + other fixed — several lines,
                    # no single assumption.
                    ValueInput(name="fixed_charges", value=fixed_total),
                ],
                note=(
                    "NOI after FF&E reserve (legacy cap-rate convention). "
                    "noi_institutional excludes the FF&E reserve. "
                    "fixed_charges sums property taxes, insurance and other "
                    "fixed, so it names no single assumption."
                ),
            )
            if in_lieu is not None:
                # R3-I-1 — name the fee in lieu in the NOI trace only when set.
                noi_trace = prov[f"years[{idx}].noi"]
                prov[f"years[{idx}].noi"] = noi_trace.model_copy(
                    update={
                        "formula": noi_trace.formula.replace(
                            "management_fee −", "management_fee − management_fee_in_lieu −", 1
                        ),
                        "inputs": [
                            *noi_trace.inputs[:2],
                            ValueInput(
                                name="management_fee_in_lieu",
                                value=in_lieu,
                                traces_to=f"years[{idx}].mgmt_fee_in_lieu",
                            ),
                            *noi_trace.inputs[2:],
                        ],
                    }
                )
            if incentive_fee is not None:
                # Sam #9 — name the incentive fee in the NOI trace only when it
                # is modelled; an unset deal's trace is unchanged.
                noi_trace = prov[f"years[{idx}].noi"]
                prov[f"years[{idx}].noi"] = noi_trace.model_copy(
                    update={
                        "formula": noi_trace.formula.replace(
                            "− ffe_reserve", "− incentive_management_fee − ffe_reserve", 1
                        ),
                        "inputs": [
                            *noi_trace.inputs[: 3 if in_lieu is not None else 2],
                            ValueInput(
                                name="incentive_management_fee",
                                value=incentive_fee,
                                traces_to=f"years[{idx}].incentive_mgmt_fee",
                            ),
                            *noi_trace.inputs[3 if in_lieu is not None else 2 :],
                        ],
                    }
                )

            years.append(
                ExpenseYear(
                    year=rev_year.year,
                    total_revenue=total,
                    dept_expenses=DepartmentalExpenses(
                        rooms=dept_rooms,
                        food_beverage=dept_fb,
                        other_operated=dept_other,
                        total=dept_total,
                    ),
                    undistributed=undist,
                    mgmt_fee=mgmt_fee,
                    incentive_mgmt_fee=incentive_fee,
                    mgmt_fee_in_lieu=in_lieu,
                    ffe_reserve=ffe,
                    fixed_charges=fixed,
                    gop=gop,
                    noi=noi,
                    noi_institutional=noi_institutional,
                )
            )

        # CAGR math only makes sense between two same-sign positive endpoints.
        # Negative terminal NOI (which can happen when extracted T-12 actuals
        # land high and out-year expense growth eats into a thin margin)
        # would otherwise raise a negative number to a fractional power and
        # return a complex result Pydantic refuses to coerce to float.
        if len(years) >= 2 and years[0].noi > 0 and years[-1].noi > 0:
            n = len(years) - 1
            noi_cagr = (years[-1].noi / years[0].noi) ** (1 / n) - 1
        else:
            noi_cagr = 0.0

        # NOI CAGR above stays the open hotel's: a closed Year 1 has no growth to report.
        open_shares = payload.open_shares_by_year
        # FON-122 (Sam, 2026-11-23 / 2026-11-26) — the entry NOI: Year 1 at the
        # T-12's own occupancy and ADR, before the FF&E reserve, no closure, no
        # displacement. When a closure, a displacement or the penetration ramp
        # moves Year 1 it is priced once more from the entry revenue; otherwise
        # Year 1 (as projected, before any closure share) is that figure.
        entry_year: ExpenseYear | None = None
        if payload.entry_revenue is not None:
            entry_year = self._entry_year(payload)
        elif years:
            entry_year = years[0]
        run_rate_noi_at_entry = entry_year.noi_institutional if entry_year is not None else None
        # Fix 2026-11-28 — stamp the rule the figure was struck under, so no
        # reader has to infer the basis from the field being present.
        run_rate_noi_basis = ENTRY_NOI_BASIS_STAMP if run_rate_noi_at_entry is not None else None
        # FON-130 — the sentences that say why it is not the T-12's NOI.
        entry_noi_disclosures: list[str] = []
        if entry_year is not None and run_rate_noi_at_entry is not None:
            level = level_sentence(payload.entry_context)
            entry_noi_disclosures = [
                fee_sentence(
                    context=payload.entry_context,
                    fee_pct=payload.mgmt_fee_pct,
                    base_fee=entry_year.mgmt_fee,
                    in_lieu=entry_year.mgmt_fee_in_lieu,
                    incentive=entry_year.incentive_mgmt_fee,
                    incentive_pct=payload.incentive_mgmt_fee_pct_of_gop,
                    analyst_fee=payload.mgmt_fee_y1_override is not None,
                ),
                *([level] if level else []),
            ]
        if payload.actual_revenue is not None:
            actual_by_year = {row.year: row for row in payload.actual_revenue.years}
            open_by_year = {row.year: row for row in payload.revenue.years}
            years = [
                self._closed_year(payload, row, actual_by_year[row.year], open_by_year[row.year], open_shares[row.year])
                if row.year in open_shares
                else row
                for row in years
            ]

        # FON-41 / FON-59 #3 — publish the stabilized year off THIS projection.
        # Display-only: nothing below reads it, and no figure above depends on
        # it, so setting or changing ``stabilization_year`` cannot move NOI,
        # the exit, or any return.
        stabilization = build_stabilized_year(
            total_revenue_by_year=[y.total_revenue for y in years],
            noi_before_reserve_by_year=[y.noi_institutional for y in years],
            cash_noi_by_year=[y.noi for y in years],
            occupancy_by_year=payload.occupancy_by_year,
            adr_by_year=payload.adr_by_year,
            stabilized_occupancy=payload.stabilized_occupancy,
            stabilization_year=payload.stabilization_year,
            acquisition_close_date=payload.acquisition_close_date,
            reopening_date=payload.reopening_date,
        )

        # E-016 — publish the ACTIVE method per line (default or override).
        line_methods: dict[str, LineMethodInfo] = {}
        for line in PROJECTION_METHOD_LINES:
            spec = methods.get(line)
            if spec is not None and line not in unresolved:
                line_methods[line] = LineMethodInfo(
                    method=spec.method,
                    value=resolved_value.get(line, spec.value),
                    source="override",
                )
                continue
            is_dept = line in _DEPARTMENTAL_LINES
            note = unresolved.get(line)
            if is_dept and line in dept_ratio:
                d_ratio, d_basis = dept_ratio[line]
                line_methods[line] = LineMethodInfo(
                    method="pct_revenue",
                    value=d_ratio,
                    source="default",
                    note=note
                    or dept_review.get(line)
                    or {
                        "t12_ratio": "T-12 cost ratio (T-12 expense ÷ T-12 "
                        "department revenue, same statement) × each year's "
                        "department revenue.",
                        "t12_dollars": "T-12 expense ÷ projected, undisplaced "
                        "Year-1 department revenue (no T-12 revenue from the same "
                        "statement) × each year's department revenue.",
                        "default": "Ratio to the department's own revenue each year "
                        "(hotel-type default or applied benchmark).",
                    }[d_basis],
                )
                continue
            if payload.grow_opex_independently:
                growth_default = (
                    payload.other_expense_growth
                    if not is_dept and payload.other_expense_growth is not None
                    else payload.expense_growth
                )
                line_methods[line] = LineMethodInfo(
                    method="growth",
                    value=growth_default,
                    source="default",
                    note=note
                    or "Year-1 anchor (T-12 actual where extracted, else ratio "
                    "share) grown at the model expense growth.",
                )
            else:
                ratio = (
                    float(defaults[_DEPT_RATIO_KEY[line]])
                    if is_dept
                    else float(defaults["undistributed_pct_revenue"])
                    * UNDIST_WEIGHTS[line]
                )
                line_methods[line] = LineMethodInfo(
                    method="pct_revenue",
                    value=ratio,
                    source="default",
                    note=note
                    or "Share of revenue each year (Year 1 uses the T-12 actual "
                    "where extracted).",
                )

        # B3 — publish the synthesized Year-1 lines (a line an analyst
        # projection method re-drove in Year 1 is no longer a ratio default;
        # a ``growth`` method keeps the Year-1 anchor, so it still is) and
        # badge each one's Year-1 value in the provenance sidecar.
        synthesized: list[SynthesizedLine] = []
        for line, (ratio, ratio_key, basis, value) in y1_synth.items():
            spec = methods.get(line)
            if spec is not None and line not in unresolved and spec.method != "growth":
                continue
            label = _LINE_DISPLAY[line]
            from_override = ratio_key in payload.overrides
            reason = (
                f"no T-12 line for {label}; ratio override {ratio:.2%} of "
                f"{basis.replace('_', ' ')}"
                if from_override
                else f"no T-12 line for {label}; hotel-type default {ratio:.2%} "
                f"of {basis.replace('_', ' ')} ({payload.hotel_type})"
            )
            synthesized.append(
                SynthesizedLine(
                    line=line,
                    label=label,
                    value=(
                        _read_path(years[0], _LINE_OUTPUT_PATH.get(line) or f"fixed_charges.{line}") or 0.0
                        if payload.actual_revenue is not None
                        else value
                    ),
                    ratio=ratio,
                    ratio_key=ratio_key,
                    basis=basis,  # type: ignore[arg-type]
                    source="ratio_override" if from_override else "seed",
                    reason=reason,
                )
            )
            path = _LINE_OUTPUT_PATH.get(line) or f"fixed_charges.{line}"
            prov.setdefault(
                f"years[0].{path}",
                ValueTrace(
                    value=value,
                    formula=f"{line} = {basis} × {ratio:.6g}",
                    inputs=[
                        ValueInput(
                            name=ratio_key,
                            value=float(defaults[ratio_key]),
                            source="seed" if not from_override else None,
                        )
                    ],
                    source="seed" if not from_override else None,
                    note=reason,
                ),
            )

        if payload.actual_revenue is not None:
            for path, trace in prov.items():
                m = _YEAR_PATH.match(path)
                if m is None:
                    continue
                y = int(m.group(1)) + 1
                share = open_shares.get(y)
                if share is None:
                    continue
                value = _read_path(years[y - 1], path[m.end():])
                if value is not None:
                    trace.value = value
                trace.inputs.append(ValueInput(name="open_share", value=share))
                trace.note = (
                    f"{trace.note or ''} Priced on the deal without the closure (the inputs above), "
                    f"then to the {share * 12:g} of 12 months open."
                ).strip()

        return ExpenseEngineOutput(
            run_rate_noi_at_entry=run_rate_noi_at_entry,
            run_rate_noi_basis=run_rate_noi_basis,
            t12_ebitda=payload.t12_ebitda,
            entry_noi_disclosures=entry_noi_disclosures,
            t12_noi_disclosure=t12_gap_sentence(payload.entry_context, payload.t12_ebitda),
            t12_period_end=payload.t12_period_end,
            t12_months_before_close=payload.t12_months_before_close,
            deal_id=payload.deal_id,
            synthesized_lines=synthesized,
            line_methods=line_methods,
            years=years,
            noi_cagr=noi_cagr,
            sourced_from_t12=sourced,
            provenance=apply_states(prov),
            stabilization=stabilization,
        )


__all__ = [
    "HOTEL_TYPE_DEFAULTS",
    "PROJECTION_METHOD_LINES",
    "ExpenseEngine",
    "ExpenseEngineInput",
    "ExpenseEngineOutput",
    "ExpenseYear",
    "LineMethodInfo",
    "ProjectionMethod",
    "SynthesizedLine",
]
