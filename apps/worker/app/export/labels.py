"""Canonical NOI row labels shared by the export builders.

The bare word "NOI" means NOI **before** the FF&E replacement reserve
(founder decision — FON-59 #1 / FON-67 #2): the engine field
``expense.years[].noi_institutional`` / registry concept ``ebitda``. The
after-reserve figure ``expense.years[].noi`` (registry concept ``noi``) is
"Cash NOI"; Debt uses it for DSCR / debt yield and Returns capitalises it at
the exit cap.

The proforma carries BOTH rows so the workbook foots (FON-54 #8):

    Total Revenue less Operating Expenses less the Management Fee
        = NOI (before FF&E reserve)
        less the FF&E Reserve
        = Cash NOI (after FF&E reserve)

These are display strings only — nothing here changes an engine value.
"""

from __future__ import annotations

from typing import Any

#: NOI before the FF&E reserve — the headline / entry-cap basis.
NOI_BEFORE_RESERVE = "NOI (before FF&E reserve)"

#: FON-44 / FON-82 (Sam, 2026-11-16) — the one-line definition every headline
#: before-reserve NOI carries IN PLAIN SIGHT beside its label (not only on
#: hover / in a comment). Same string as the web's
#: ``NOI_BEFORE_RESERVE_DEFINITION`` (apps/web/src/lib/engines/noi.ts).
NOI_BEFORE_RESERVE_DEFINITION = "After property tax and insurance, before the FF&E reserve"

#: FON-122 follow-up (Sam, 2026-11-26) — the entry cap's basis, the sub-line
#: under every "Entry Cap (Year 1, undisplaced)" tile: Year 1 priced at the
#: T-12's own occupancy and ADR (the penetration held at today's index, no
#: movement toward the stabilized target), no closure, no displacement, on
#: Year 1's cost structure, before the FF&E reserve. ONE string on this side
#: (the memo reads it here; ``services.engine_runner`` builds that revenue);
#: the web's ``ENTRY_NOI_BASIS`` (apps/web/src/lib/purchasePrice.ts) is the
#: same words.
ENTRY_NOI_BASIS = "Year 1 at T-12 occupancy and ADR · no displacement · before FF&E reserve"

#: Review 2026-11-27 — what the entry-cap tile says instead when the cap fell
#: back to the bare projected Year 1 ÷ price (an open hotel's run that predates
#: FON-122 published no ``run_rate_noi_at_entry``): the basis above is NOT
#: claimed for it. The web's ``ENTRY_CAP_PROJECTED_SUB`` is the same words.
ENTRY_CAP_PROJECTED_SUB = "Projected Year 1 NOI ÷ price · re-run the model for the entry basis"
#: The same honesty on the Entry NOI row itself (the workbook's Assumptions
#: sheet), where "÷ price" would mis-describe a dollar figure.
ENTRY_NOI_PROJECTED_NOTE = "Projected Year 1 NOI · re-run the model for the entry basis"

#: Sam QA 2026-11-27 — the Entry NOI row and the entry-cap row / tile labels
#: every export prints (workbook cover + Assumptions, memo Executive Summary).
ENTRY_NOI_LABEL = "Entry NOI (Year 1, undisplaced)"
ENTRY_CAP_LABEL = "Entry Cap (Year 1, undisplaced)"
#: Review 2026-11-27 (nit 4) — and what the pair is called INSTEAD when the cap
#: fell back to the bare projected Year 1 (``entry_noi_basis ==
#: "projected_year1"``): "undisplaced" is a claim about a figure that may still
#: carry the displacement, so the label names the figure. ONE rule on every
#: surface — the web's ``ENTRY_NOI_PROJECTED_LABEL`` / ``ENTRY_CAP_PROJECTED_LABEL``
#: (apps/web/src/lib/purchasePrice.ts) are the same words.
ENTRY_NOI_PROJECTED_LABEL = "Entry NOI (projected Year 1)"
ENTRY_CAP_PROJECTED_LABEL = "Entry Cap (projected Year 1)"
#: ``investment_engine.entry_noi_basis`` when the projected Year 1 stands in
#: (``live_payload.ENTRY_NOI_BASIS_PROJECTED_Y1`` writes the same code).
ENTRY_NOI_BASIS_PROJECTED = "projected_year1"
#: ``entry_noi_basis`` when the engine struck the entry NOI under the held-index
#: rule — the ONLY code the basis string above is printed for
#: (``live_payload.ENTRY_NOI_BASIS_RUN_RATE`` writes the same code).
ENTRY_NOI_BASIS_RUN_RATE = "run_rate"
#: Fix 2026-11-28 (live walk on deal b67bfdee) — ``entry_noi_basis`` when the
#: run published ``run_rate_noi_at_entry`` WITHOUT the engine's basis stamp
#: (``ENTRY_NOI_BASIS_STAMP``, below): a run from before the stamp. Between
#: 2026-11-24 and 2026-11-28 that field held an undisplaced-but-RAMPED Year 1,
#: so presence alone proves nothing about the basis; the figure is quoted as
#: what it is — an earlier run's — with the re-run ask, and never with the
#: basis string. A payload with an entry NOI and NO ``entry_noi_basis`` at all
#: is read the same way: nothing stamped it.
ENTRY_NOI_BASIS_EARLIER_RUN = "earlier_run"
#: The engine's stamp on ``expense.run_rate_noi_basis`` that earns ``run_rate``.
#: Defined here (``app.engines.expense`` imports it — the vocabulary lives with
#: the labels, not the other way round); the web's ``ENTRY_NOI_BASIS_STAMP`` is
#: the same word.
ENTRY_NOI_BASIS_STAMP = "year1_t12_index"
#: What the Entry NOI row / the tile's figure line says beside an earlier run's
#: figure, and what the entry-cap row / tile sub-line says. The web's
#: ``ENTRY_NOI_EARLIER_RUN_NOTE`` / ``ENTRY_CAP_EARLIER_RUN_SUB`` are the same words.
ENTRY_NOI_EARLIER_RUN_NOTE = "Entry NOI from a model run before the entry basis · re-run the model"
ENTRY_CAP_EARLIER_RUN_SUB = "Entry NOI ÷ price · from a model run before the entry basis · re-run the model"
#: ...and what the pair is CALLED then (never "undisplaced" — the figure may
#: carry the ramp). The web's ``ENTRY_NOI_EARLIER_RUN_LABEL`` /
#: ``ENTRY_CAP_EARLIER_RUN_LABEL`` are the same words.
ENTRY_NOI_EARLIER_RUN_LABEL = "Entry NOI (earlier run)"
ENTRY_CAP_EARLIER_RUN_LABEL = "Entry Cap (earlier run)"
#: Review 2026-11-27 (findings 1 / 2) — a closed hotel's REFUSED entry cap
#: (FON-122: the T-12 is out of date, or the hotel is not yet open with no
#: entry NOI). The memo tile's definition line and the workbook's Assumptions
#: notes then say why — never a basis, a formula or a re-run ask about a cap
#: that was not struck. ONE pair of strings for both exports.
ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION = "The T-12 is out of date for a going-in cap"
ENTRY_CAP_NOT_YET_OPEN_DEFINITION = "Closed at purchase: no entry NOI to quote a cap on"
#: The in-place pair's numerator row, and why it is absent.
T12_NOI_LABEL = "T-12 NOI (before FF&E reserve)"
T12_NOI_MISSING = "no twelve-month statement"


def entry_noi_present(inv: Any) -> bool:
    """True when the payload carries an entry NOI figure (``entry_noi_usd``).
    Every basis predicate below is false without one: a basis is a statement
    about a figure, and with no figure there is nothing to say (review
    2026-11-28, item 1 — a not-yet-open hotel's "n/a" row is not an earlier run)."""
    return isinstance(inv, dict) and inv.get("entry_noi_usd") is not None


def entry_basis_code(inv: Any) -> str | None:
    """The payload's ``investment_engine.entry_noi_basis`` code, or None — and
    None whenever the payload carries no entry NOI, whatever the key says."""
    if not entry_noi_present(inv):
        return None
    code = inv.get("entry_noi_basis")
    return code if isinstance(code, str) else None


def entry_cap_refusal_definition(inv: Any) -> str | None:
    """Why the entry cap was refused, as the definition / note line prints it
    (the dated T-12, or not yet open); None when nothing refused it. Checked
    BEFORE any basis code on every surface."""
    if not isinstance(inv, dict):
        return None
    out_of_date = inv.get("entry_cap_t12_out_of_date")
    if isinstance(out_of_date, str) and out_of_date:
        return ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION
    if inv.get("entry_cap_not_yet_open"):
        return ENTRY_CAP_NOT_YET_OPEN_DEFINITION
    return None


def entry_basis_is_projected(inv: Any) -> bool:
    """True when the payload says the entry NOI is the bare projected Year 1."""
    return entry_basis_code(inv) == ENTRY_NOI_BASIS_PROJECTED


def entry_basis_is_run_rate(inv: Any) -> bool:
    """True ONLY when the payload says the engine stamped the entry NOI with the
    held-index basis — the one case ``ENTRY_NOI_BASIS`` may be printed for."""
    return entry_basis_code(inv) == ENTRY_NOI_BASIS_RUN_RATE


def entry_basis_is_earlier_run(inv: Any) -> bool:
    """True when the payload carries an entry NOI that is an earlier run's:
    marked ``earlier_run``, or carrying no basis code at all (nothing stamped
    it). False without an entry NOI — presence is required, never inferred."""
    return entry_noi_present(inv) and not entry_basis_is_run_rate(inv) and not entry_basis_is_projected(inv)


def entry_noi_label(inv: Any) -> str:
    """The Entry NOI row label for this payload (nit 4: one rule everywhere);
    the plain label when there is no entry NOI to qualify, and when the cap was
    REFUSED (the refusal outranks any basis code: the row's note / the tile's
    definition carry the reason, the label stays plain)."""
    if entry_cap_refusal_definition(inv) is not None:
        return ENTRY_NOI_LABEL
    if entry_basis_is_projected(inv):
        return ENTRY_NOI_PROJECTED_LABEL
    if entry_basis_is_earlier_run(inv):
        return ENTRY_NOI_EARLIER_RUN_LABEL
    return ENTRY_NOI_LABEL


def entry_cap_label(inv: Any) -> str:
    """The entry-cap row / tile label for this payload (same rule as above)."""
    if entry_cap_refusal_definition(inv) is not None:
        return ENTRY_CAP_LABEL
    if entry_basis_is_projected(inv):
        return ENTRY_CAP_PROJECTED_LABEL
    if entry_basis_is_earlier_run(inv):
        return ENTRY_CAP_EARLIER_RUN_LABEL
    return ENTRY_CAP_LABEL


def entry_noi_note(inv: Any) -> str | None:
    """The sentence beside the Entry NOI figure: the basis string for a stamped
    entry NOI, else what the figure is and the re-run ask; None with no entry
    NOI (nothing to describe)."""
    if entry_basis_is_run_rate(inv):
        return ENTRY_NOI_BASIS
    if entry_basis_is_projected(inv):
        return ENTRY_NOI_PROJECTED_NOTE
    if entry_basis_is_earlier_run(inv):
        return ENTRY_NOI_EARLIER_RUN_NOTE
    return None


def entry_cap_fallback_sub(inv: Any) -> str | None:
    """The entry-cap row / tile sub-line when the cap is NOT on a stamped entry
    NOI (the projected or the earlier-run sentence); None when it is, so the
    caller prints its own formula / basis line; None too with no entry NOI."""
    if entry_basis_is_projected(inv):
        return ENTRY_CAP_PROJECTED_SUB
    if entry_basis_is_earlier_run(inv):
        return ENTRY_CAP_EARLIER_RUN_SUB
    return None

#: NOI net of the FF&E reserve.
CASH_NOI = "Cash NOI (after FF&E reserve)"

#: Pre-upgrade ``engine_outputs`` rows persist ``noi_institutional: null``
#: (apps/worker/app/engines/expense.py). The value then falls back to ``noi``,
#: and the label must NOT assert "before FF&E reserve" about it.
NOI_BASIS_UNCONFIRMED = "NOI (basis unconfirmed — pre-upgrade run)"

#: Every label that can carry the headline (before-reserve) NOI row, newest
#: first. Lookups over ``p_and_l_engine_proforma["lines"]`` should match this.
#: The export payload is assembled fresh from the engine snapshot on every
#: request, so there is no older persisted payload to accommodate.
NOI_HEADLINE_LABELS: tuple[str, ...] = (
    NOI_BEFORE_RESERVE,
    NOI_BASIS_UNCONFIRMED,
)

#: Printed beside every exported debt figure whose rate rides on the debt
#: engine's flat SOFR default (a floating tranche with no analyst index
#: assumption). Same words the Debt tab shows next to the Benchmark row.
BENCHMARK_DEFAULT_NOTE = (
    "Fondok’s flat SOFR assumption, not market data — enter the index you "  # noqa: RUF001 — the Debt tab's exact copy
    "underwrite to"
)

#: Op-Ratio Provenance note when every resolved ratio is a hotel-type seed.
OP_RATIO_ALL_SEED_NOTE = (
    "all operating ratios are hotel-type defaults; no T-12 was provided"
)

#: Pricing / solve-to-target sections when the deal carries no return target.
PRICING_NO_TARGET_NOTE = (
    "Pricing to target not available: no return target set on this deal"
)

#: The IRR sensitivity grid when the deal has an equity-multiple target only
#: (the grid's breakeven sweep is against the IRR hurdle). The max-price
#: block still renders — it is solved against the EM target.
IRR_GRID_NO_TARGET_NOTE = (
    "IRR sensitivity grid not available: no IRR target set on this deal"
)

#: The grid solver ran but produced no cells.
IRR_GRID_NO_CELLS_NOTE = "IRR sensitivity grid not available: the grid returned no cells"

#: FON-118 — the "Returns by Exit Year" block on a payload whose returns
#: engine ran before the schedule existed (an old run) / with no returns at all.
EXIT_SCHEDULE_STALE_NOTE = (
    "returns by exit year are produced by a model run made after 2026-10-30; "
    "run the model again"
)
EXIT_SCHEDULE_NO_RETURNS_NOTE = "no returns engine output on the export payload"
EXIT_SCHEDULE_TITLE = "Returns by Exit Year"
EXIT_SCHEDULE_COLUMNS: tuple[str, ...] = (
    "Exit",
    "Exit NOI",
    "Gross sale",
    "Loan payoff",
    "Exit fees",
    "Net proceeds",
    "Unlevered IRR",
    "Levered IRR",
    "Equity multiple",
)


def deal_year_label(deal_years: Any, year: int) -> str | None:
    """FON-121 — the span of model year ``year`` ("Oct 2025–Sep 2026") from
    the revenue engine's ``projection_deal_years`` (``model["deal_years"]``
    in the exports), or None without a close date."""
    if not isinstance(deal_years, (list, tuple)) or not (1 <= year <= len(deal_years)):
        return None
    span = deal_years[year - 1]
    label = span.get("label") if isinstance(span, dict) else None
    return label if isinstance(label, str) and label else None


def year_heading(year: int, deal_years: Any = None) -> str:
    """``Year 1`` or, with a close date, ``Year 1 · Oct 2025–Sep 2026``."""
    span = deal_year_label(deal_years, year)
    return f"Year {year} · {span}" if span else f"Year {year}"


def exit_row_label(row: dict, deal_years: Any = None) -> str:
    """``Year 3`` / ``Month 52`` (off-cycle) with ``· selected`` / ``· peak``
    markers — the first column of the exit-year table in every export. A
    year-end row names the sale year's span (FON-121) when the deal has a
    close date: ``Year 3 (Oct 2027–Sep 2028)``."""
    yr = row.get("exit_year")
    month = row.get("exit_month")
    span = deal_year_label(deal_years, yr) if isinstance(yr, int) else None
    label = (
        (f"Year {yr} ({span})" if span else f"Year {yr}") if isinstance(yr, int)
        else f"Month {month}" if isinstance(month, int)
        else "Exit"
    )
    if row.get("is_selected"):
        label += " · selected"
    if row.get("is_peak_levered"):
        label += " · peak"
    return label


#: The grid solver raised. ``error`` is the exception TYPE only (the message
#: may quote deal data; the full traceback is in the worker log).
IRR_GRID_ENGINE_ERROR_NOTE = (
    "IRR sensitivity grid not available: the grid solver failed ({error})"
)

#: What an export prints for a max-price search that did not converge
#: (``price_solver.SolveStatus``) — never the bracket end as a price.
SOLVER_STATUS_NOTE: dict[str, str] = {
    "unreachable": "no price down to half the basis clears this hurdle",
    "above_ceiling": "clears the hurdle even at twice the basis",
}


def noi_before_reserve_label(*, basis_confirmed: bool) -> str:
    """The proforma row label for a before-reserve NOI series."""
    return NOI_BEFORE_RESERVE if basis_confirmed else NOI_BASIS_UNCONFIRMED


# ─────────────────────── line + source display names ───────────────────────
#
# Historical-baseline and YoY-walk rows are keyed by ``HistoricalYear`` slugs
# (``noi``, ``gop``, ``fnb_revenue``). ``slug.replace("_", " ").title()`` turns
# those into ``Noi`` / ``Gop`` / ``Fnb Revenue`` in the IC memo PDF and the
# workbook, so every builder resolves them here instead.

LINE_LABELS: dict[str, str] = {
    "total_revenue": "Total Revenue",
    "rooms_revenue": "Rooms Revenue",
    "fnb_revenue": "F&B Revenue",
    "other_revenue": "Other Revenue",
    "other_operated_revenue": "Other Operated Revenue",
    "misc_income": "Miscellaneous Income",
    "resort_fees": "Resort Fees",
    "gop": "GOP",
    "noi": "NOI",
    "noi_institutional": NOI_BEFORE_RESERVE,
    "ebitda": "EBITDA",
    "ebitdar": "EBITDAR",
    "occupancy": "Occupancy",
    "adr": "ADR",
    "revpar": "RevPAR",
    "ffe_reserve": "FF&E Reserve",
    "mgmt_fee": "Management Fee",
    "total_expenses": "Total Expenses",
    "departmental_expenses": "Departmental Expenses",
    "undistributed_expenses": "Undistributed Expenses",
    "fixed_charges": "Fixed Charges",
}


def line_label(line: str | None) -> str:
    """Display name for a P&L line slug; title-cases an unknown slug."""
    if not line:
        return ""
    key = str(line)
    return LINE_LABELS.get(key, key.replace("_", " ").title())


#: Provenance source codes → the word a reviewer reads. Covers every
#: ``SOURCE_*`` constant the engine runner / analysis layer emits plus the
#: dossier field sources; an unknown code renders as ``Other``, never as the
#: title-cased code (``Deal_Row``, ``Om_Broker``).
SOURCE_DISPLAY: dict[str, str] = {
    "t12_actual": "T-12",
    "portfolio_pnl": "Portfolio",
    "cbre_horizons": "CBRE",
    "pnl_benchmark": "HOST",
    "analyst_override": "Override",
    "seed": "Seed",
    "deal_row": "Deal record",
    "deals_table": "Deal record",
    "om_broker": "OM",
    "om_comps": "OM comps",
    "pip_om": "OM (PIP)",
    "pip_user": "Analyst (PIP)",
    "pip_document": "PIP document",
    "roi_user": "Analyst (ROI)",
    "capex_ffe_default": "FF&E default",
    "deal_type_default": "Development hold default",
    "str_segmentation": "STR Segmentation report",
    # B3 — an expense line synthesized at the deal's ratio override.
    "ratio_override": "Ratio override",
    "platform_default_segmentation": "Platform default — no segmentation data on file",
    "platform_default_renovation_split": "Platform default split",
    # Legacy label (runs persisted before 2026-10-30, when every segment
    # field — platform defaults included — carried it). Not STR data.
    "str_segmentation_default": "Segment default (legacy run)",
    "str_forecast": "STR forecast",
    "str_subject_ttm": "STR (subject)",
    "str_comp_set": "STR (comp set)",
    "str_forecast_unavailable": "STR unavailable",
    "cbre_horizons_unavailable": "CBRE unavailable",
    "om_comps_unavailable": "OM comps unavailable",
    "derived_from_revpar_growth": "Derived",
    "partnership_doc": "Partnership document",
    "management_agreement": "Management agreement",
    "index_assumption": "Index assumption",
    # FON-116 / FON-117 — topline methodology v2.
    "topline_benchmark": "Benchmark × penetration",
    "costar_comp_set": "CoStar (comp set)",
    "costar_submarket": "CoStar (submarket)",
    "costar_market": "CoStar (market)",
    "market_benchmark": "Market benchmark",
    "costar_submarket_forecast": "CoStar forecast",
    "growth_carried_forward": "Past the forecast",
    "occupancy_held_at_stabilization": "Held after stabilization",
    "market_forecast_unavailable": "No market forecast",
    "costar_withheld_by_policy": "Withheld by data policy",
    "penetration_default": "Penetration default",
    "extraction": "Extracted",
    "engine_output": "Model",
    "computed": "Derived",
}

SOURCE_DISPLAY_FALLBACK = "Other"


def source_display(source: str | None) -> str:
    """Display name for a provenance source code (``Other`` when unknown)."""
    if not source:
        return SOURCE_DISPLAY_FALLBACK
    return SOURCE_DISPLAY.get(str(source), SOURCE_DISPLAY_FALLBACK)


#: ``comp_sales.derived_cap_rate_method`` / ``coverage_quality`` are codes.
COMP_CAP_METHOD_DISPLAY: dict[str, str] = {
    "none": "Not derived — fewer than 3 comparable sales",
    "median": "Median of comps",
    "weighted": "Size-weighted",
}
COMP_COVERAGE_DISPLAY: dict[str, str] = {
    "low": "Low",
    "medium": "Medium",
    "high": "High",
}
