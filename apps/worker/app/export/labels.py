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

from fondok_schemas.entry_basis import ENTRY_NOI_BASIS_STAMP

#: NOI before the FF&E reserve — the headline / entry-cap basis.
NOI_BEFORE_RESERVE = "NOI (before FF&E reserve)"

#: FON-44 / FON-82 (Sam, 2026-11-16) — the one-line definition every headline
#: before-reserve NOI carries IN PLAIN SIGHT beside its label (not only on
#: hover / in a comment). Same string as the web's
#: ``NOI_BEFORE_RESERVE_DEFINITION`` (apps/web/src/lib/engines/noi.ts).
NOI_BEFORE_RESERVE_DEFINITION = "After property tax and insurance, before the FF&E reserve"

#: FON-122 follow-up (Sam, 2026-11-26) — the entry cap's basis, the sub-line
#: under every "Entry Cap (Year 1, undisplaced)" tile: Year 1 with no closure
#: and no displacement, on Year 1's cost structure, before the FF&E reserve.
#: FON-130 (Sam, 2026-12-17) — it used to say "at T-12 occupancy and ADR", but
#: what is held is today's INDEX, on the benchmark's Year 1 level (Kimpton:
#: 82.1% at $236.60 against a T-12 of 83.2% at $232.77), and a deal with no
#: index holds none. So the string says only what is true of every deal, and the
#: level this deal ran at is the run's own sentence (``entry_noi_disclosures``).
#: ONE string on this side
#: (the memo reads it here; ``services.engine_runner`` builds that revenue);
#: the web's ``ENTRY_NOI_BASIS`` (apps/web/src/lib/purchasePrice.ts) is the
#: same words.
ENTRY_NOI_BASIS = "Year 1 with no closure or displacement · before FF&E reserve"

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
#: The engine's stamp on ``expense.run_rate_noi_basis`` that earns ``run_rate``
#: — ``fondok_schemas.entry_basis.ENTRY_NOI_BASIS_STAMP`` (a leaf module the
#: engine and the exports both read; re-exported here for the builders). The
#: web's ``ENTRY_NOI_BASIS_STAMP`` is the same word.
ENTRY_NOI_BASIS_STAMP = ENTRY_NOI_BASIS_STAMP  # re-export under the same name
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
#: Review 2026-11-27 (findings 1 / 2) / 2026-11-28 (rule c) — WHY a cap was
#: refused, as the cap's sub-line prints it on every surface (the memo tile's
#: definition, the workbook's Assumptions note, the web's label-sub). The web's
#: ``ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION`` / ``ENTRY_CAP_NOT_YET_OPEN_DEFINITION``
#: / ``ENTRY_CAP_NO_PRICE_DEFINITION`` are the same words.
ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION = "The T-12 is out of date for an entry cap"
ENTRY_CAP_NOT_YET_OPEN_DEFINITION = "Closed at purchase: no entry NOI to quote a cap on"
ENTRY_CAP_NO_PRICE_DEFINITION = "No purchase price to strike a cap on"
#: ...and the cap CELL for the no-price refusal (``entry_cap_no_price``; the
#: dated T-12 prints its flag, not-yet-open its own words). Web ``NO_PRICE_NA``.
ENTRY_CAP_NO_PRICE_NA = "n/a, no purchase price"
#: The Entry NOI / Entry Cap labels when the payload carries NO entry NOI at
#: all: nothing to qualify, so neither "undisplaced" nor "earlier run" nor
#: "projected" is said. The web's ``ENTRY_NOI_BARE_LABEL`` / ``ENTRY_CAP_BARE_LABEL``.
ENTRY_NOI_BARE_LABEL = "Entry NOI"
ENTRY_CAP_BARE_LABEL = "Entry Cap"
#: The in-place pair's numerator row, and why it is absent.
T12_NOI_LABEL = "T-12 NOI (before FF&E reserve)"
T12_NOI_MISSING = "no twelve-month statement"

ENTRY_BASIS_RULE = """THE RULE for the entry NOI and the entry cap, on every surface (2026-11-28).

The payload is ``investment_engine``: ``entry_noi_usd`` (the figure),
``entry_noi_basis`` (its code: ``run_rate`` / ``earlier_run`` /
``projected_year1``, written only beside a figure), and the cap's refusal
flags ``entry_cap_t12_out_of_date`` / ``entry_cap_not_yet_open`` /
``entry_cap_no_price``. The web reads the same facts off the engine outputs
(``apps/web/src/lib/purchasePrice.ts`` mirrors this rule word for word).

(a) The FIGURE's label and note describe the figure and come from its code
    whenever ``entry_noi_usd`` is present: ``run_rate`` -> "Entry NOI (Year 1,
    undisplaced)" + ENTRY_NOI_BASIS; ``earlier_run`` -> "Entry NOI (earlier
    run)" + ENTRY_NOI_EARLIER_RUN_NOTE; ``projected_year1`` -> "Entry NOI
    (projected Year 1)" + ENTRY_NOI_PROJECTED_NOTE. A refused cap does NOT
    change the figure's label or note. With NO figure the labels are the bare
    "Entry NOI" / "Entry Cap" and the figure's note is None.
(b) The CAP's sub / note describes the cap: the refusal reason first (not yet
    open / T-12 out of date / no purchase price), else the fallback sub for
    ``earlier_run`` / ``projected_year1``, else the formula / basis sub. The
    cap's LABEL follows the figure's code (run_rate -> undisplaced,
    earlier_run -> earlier run, projected_year1 -> projected, none -> bare).
(c) ``entry_cap_not_yet_open`` is set ONLY when there is no entry NOI. A present
    entry NOI with no / zero purchase price gets ``entry_cap_no_price``
    ("No purchase price to strike a cap on"). A T-12 more than twelve months
    before a closed hotel's close outranks both (``entry_cap_t12_out_of_date``).
(d) The memo tile prints "Entry NOI $X" whenever the figure exists, even when
    the cap is refused; "See Yield on Cost" only when there is no figure.
"""


def entry_noi_present(inv: Any) -> bool:
    """True when the payload carries an entry NOI figure (``entry_noi_usd``).
    Every basis predicate below is false without one: a basis is a statement
    about a figure (rule a)."""
    return isinstance(inv, dict) and inv.get("entry_noi_usd") is not None


def entry_basis_code(inv: Any) -> str | None:
    """The payload's ``investment_engine.entry_noi_basis`` code, or None — and
    None whenever the payload carries no entry NOI, whatever the key says."""
    if not entry_noi_present(inv):
        return None
    code = inv.get("entry_noi_basis")
    return code if isinstance(code, str) else None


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
    """Rule (a): the figure's label, from its code; bare without a figure. A
    refused cap does not change it."""
    if entry_basis_is_run_rate(inv):
        return ENTRY_NOI_LABEL
    if entry_basis_is_projected(inv):
        return ENTRY_NOI_PROJECTED_LABEL
    if entry_basis_is_earlier_run(inv):
        return ENTRY_NOI_EARLIER_RUN_LABEL
    return ENTRY_NOI_BARE_LABEL


def entry_cap_label(inv: Any) -> str:
    """Rule (b): the cap's label follows the figure's code; bare without a figure."""
    if entry_basis_is_run_rate(inv):
        return ENTRY_CAP_LABEL
    if entry_basis_is_projected(inv):
        return ENTRY_CAP_PROJECTED_LABEL
    if entry_basis_is_earlier_run(inv):
        return ENTRY_CAP_EARLIER_RUN_LABEL
    return ENTRY_CAP_BARE_LABEL


def entry_noi_note(inv: Any) -> str | None:
    """Rule (a): the sentence beside the Entry NOI figure, from its code — the
    basis string for a stamped entry NOI, else what the figure is and the
    re-run ask; None with no figure. A refused cap does not change it."""
    if entry_basis_is_run_rate(inv):
        return ENTRY_NOI_BASIS
    if entry_basis_is_projected(inv):
        return ENTRY_NOI_PROJECTED_NOTE
    if entry_basis_is_earlier_run(inv):
        return ENTRY_NOI_EARLIER_RUN_NOTE
    return None


def entry_noi_disclosures(inv: Any) -> list[str]:
    """FON-130 — the engine's own sentences on why the entry NOI is not the T-12's
    (the management-fee basis, the occupancy and ADR it ran at), verbatim. Only
    beside a stamped entry NOI: a projected or earlier-run figure is not theirs."""
    if not entry_basis_is_run_rate(inv):
        return []
    raw = inv.get("entry_noi_disclosures")
    return [s for s in raw if isinstance(s, str) and s] if isinstance(raw, list) else []


def t12_noi_disclosure(inv: Any) -> str | None:
    """FON-130 — the engine's sentence on a T-12 NOI its own lines do not foot to."""
    if not isinstance(inv, dict) or inv.get("t12_noi_before_reserve_usd") is None:
        return None
    raw = inv.get("t12_noi_disclosure")
    return raw if isinstance(raw, str) and raw else None


def entry_cap_refusal_definition(inv: Any) -> str | None:
    """Rule (b), first clause: why the cap was refused, as its sub-line prints
    it (the dated T-12, not yet open, no purchase price); None when nothing
    refused it."""
    if not isinstance(inv, dict):
        return None
    out_of_date = inv.get("entry_cap_t12_out_of_date")
    if isinstance(out_of_date, str) and out_of_date:
        return ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION
    if inv.get("entry_cap_not_yet_open"):
        return ENTRY_CAP_NOT_YET_OPEN_DEFINITION
    if inv.get("entry_cap_no_price"):
        return ENTRY_CAP_NO_PRICE_DEFINITION
    return None


def entry_cap_fallback_sub(inv: Any) -> str | None:
    """Rule (b), second clause: the cap's sub when it is on the bare projected
    Year 1 or on an earlier run's unstamped entry NOI; None otherwise."""
    if entry_basis_is_projected(inv):
        return ENTRY_CAP_PROJECTED_SUB
    if entry_basis_is_earlier_run(inv):
        return ENTRY_CAP_EARLIER_RUN_SUB
    return None


def entry_cap_sub(inv: Any, formula: str) -> str:
    """Rule (b) in one call: the refusal reason, else the fallback sub, else the
    caller's own formula / basis sub."""
    return entry_cap_refusal_definition(inv) or entry_cap_fallback_sub(inv) or formula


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
#: Review pass 9 (F55) — the column's name, one constant the web's
#: ``lib/engines/returns.EXIT_COSTS_LABEL`` is parity-pinned against.
EXIT_COSTS_LABEL = "Exit costs"
#: Review pass 9 (F57) — the ONE order of the columns on every surface: this
#: tuple drives the memo PDF and the Excel Returns tab (both resolve cell
#: positions from it) and matches the web table — Gross sale → Exit costs →
#: Loan payoff → Net proceeds, the order the caption reads in
#: ("gross sale - exit costs - loan payoff"). Sam compares them side by side.
EXIT_SCHEDULE_COLUMNS: tuple[str, ...] = (
    "Exit",
    "Exit NOI",
    "Gross sale",
    EXIT_COSTS_LABEL,
    "Loan payoff",
    "Net proceeds",
    "Unlevered IRR",
    "Levered IRR",
    "Equity multiple",
)
#: Sam QA round 6 (2026-12-10) — the schedule's fifth column read "Exit fees"
#: and printed the LENDER exit fee alone ($0 on Kimpton) while the selling
#: costs it subtracts ($940,941) appeared nowhere, so gross - payoff - fees did
#: not foot to net. The column is now every cost the sale bears, and the
#: caption under the table (Excel and memo) says how the columns tie.
EXIT_COST_COMPONENTS: tuple[str, ...] = ("selling_costs_usd", "transfer_tax_usd", "loan_exit_fee_usd")
#: QA round 6 review (F3) — why an "Exit costs" cell is refused: the row states
#: no selling costs, so the sum the caption asserts cannot be printed.
EXIT_COSTS_NO_SELLING_COSTS = "no selling costs on the exit-year row — exit costs are not summed without them"
EXIT_COSTS_NOTE = (
    "Exit costs = selling costs + transfer tax + lender exit fee; "
    "Net proceeds = gross sale − exit costs − loan payoff."  # noqa: RUF001 — typographic minus, as on the web
)
#: Excel Partnership sheet (Sam QA round 6) — the tier table's share columns
#: and the sentence under it. FON-146 (pari passu): ``gp_split`` is the GP
#: PROMOTE, taken off the top of the band; ``lp_split`` is the rest, which goes
#: to all capital pro rata, the GP co-invest included.
PARTNERSHIP_TIER_GP_SHARE = "GP promote"
PARTNERSHIP_TIER_LP_SHARE = "Pro rata to capital"
PARTNERSHIP_TIER_SHARE_NOTE = (
    "In each tier the GP promote comes off the top and the rest goes to all "
    "capital pro rata (pari passu), so the GP co-invest earns the same return "
    "as LP capital."
)
#: The same table on a run saved BEFORE the waterfall moved to pari passu (the
#: partnership output carries no ``waterfall_convention`` stamp): its figures
#: split each tier by class, so the sheet keeps the wording that describes
#: them and says a re-run applies the current rule.
PARTNERSHIP_TIER_GP_SHARE_LEGACY = "GP share of tier"
PARTNERSHIP_TIER_LP_SHARE_LEGACY = "LP share of tier"
PARTNERSHIP_TIER_SHARE_NOTE_LEGACY = (
    "The GP's tier share includes its co-invest; "
    "the promote is the GP share above its pro-rata."
)
PARTNERSHIP_LEGACY_WATERFALL_NOTICE = (
    "This run was saved before the waterfall moved to pari passu. Its figures "
    "split each tier by class. Re-run the model to apply the current rule. "
    "After a re-run each tier's GP share is read as promote paid before the "
    "split by ownership, so check the tier terms first."
)
#: Excel Returns / Assumptions (Sam QA round 6) — the web's two names for the
#: two sale figures: "Net Sale Proceeds" is gross sale - selling costs (before
#: the loan payoff, the Returns tab's definition); "Net exit proceeds" is the
#: engine's ``net_proceeds``, net to equity after the payoff.
NET_SALE_PROCEEDS_LABEL = "Net Sale Proceeds"
NET_SALE_PROCEEDS_NOTE = "= Gross Sale Price − Selling Costs (before the loan payoff)"  # noqa: RUF001
NET_SALE_PROCEEDS_MISSING = "gross sale price or selling costs not on the deal's returns engine output"
NET_EXIT_PROCEEDS_LABEL = "Net exit proceeds"
NET_EXIT_PROCEEDS_NOTE = "Net to equity after the loan payoff (the engine's net proceeds)"
EXIT_LOAN_PAYOFF_LABEL = "Loan payoff"
EXIT_LOAN_PAYOFF_NOTE = "Balance repaid at the selected exit (Returns by Exit Year)"
EXIT_LOAN_PAYOFF_MISSING = "no loan payoff on the selected exit-year row of the deal's returns engine output"


def exit_costs_usd(row: Any) -> float | None:
    """Every cost an exit-year row's sale bears — selling costs + transfer tax
    + lender exit fee — rounded to cents. QA round 6 review (F3): the caption
    asserts that sum, so a row that does NOT state ``selling_costs_usd`` gets
    ``None`` (the dash / "not available") rather than a partial figure — an
    older row carrying only the lender fee must not print the fee alone under
    "Exit costs". Transfer tax and the lender fee are added when stated; a
    missing one is never read as 0."""
    if not isinstance(row, dict):
        return None
    selling = _stated_cost(row.get("selling_costs_usd"))
    if selling is None:
        return None
    total = selling
    for key in EXIT_COST_COMPONENTS[1:]:
        v = _stated_cost(row.get(key))
        if v is not None:
            total += v
    return round(total, 2)


def _stated_cost(v: Any) -> float | None:
    """A stated cost component as a non-negative float; None when absent or unreadable."""
    if v is None or v == "":
        return None
    try:
        return abs(float(v))
    except (TypeError, ValueError):
        return None


def net_sale_proceeds_usd(ret: Any) -> float | None:
    """The web Returns tab's "Net Sale Proceeds": gross sale price - |selling
    costs| (transfer tax is NOT subtracted there), from the payload's own two
    figures; ``None`` when either is absent."""
    if not isinstance(ret, dict):
        return None
    gross, selling = ret.get("gross_sale_price_usd"), ret.get("selling_costs_usd")
    if gross is None or selling is None or gross == "" or selling == "":
        return None
    try:
        return round(float(gross) - abs(float(selling)), 2)
    except (TypeError, ValueError):
        return None


def selected_exit_loan_payoff_usd(ret: Any) -> float | None:
    """The loan payoff of the deal's OWN exit: ``loan_payoff_usd`` on the
    selected, computed row of ``returns_engine.exit_schedule``; ``None`` when
    the payload has no such row (an old run) or the row carries no payoff."""
    if not isinstance(ret, dict):
        return None
    rows = ret.get("exit_schedule")
    if not isinstance(rows, list):
        return None
    for r in rows:
        if isinstance(r, dict) and r.get("is_selected") and r.get("status") == "computed":
            v = r.get("loan_payoff_usd")
            if v is None or v == "":
                return None
            try:
                return float(v)
            except (TypeError, ValueError):
                return None
    return None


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
