"""Assemble the export payload for a *live* (real UUID) deal.

The export builders (:mod:`app.export.excel` / ``memo_pdf`` / ``presentation``)
consume a ``(deal, model, memo)`` triple. This module is the ONLY source of
that triple in production (the test fixture under ``tests/fixtures``
mirrors the shape for builder tests) — assembled from a live deal by reading:

    * the deal row (name / city / keys / brand / service / stage / confidence),
    * the extracted subject-property name (OM-first; distinct from the project
      name — see ``reference_fondok_property_name``),
    * the deal's *canonical-run* engine snapshot
      (:func:`app.services.engine_runner.get_run_scoped_outputs`), and
    * the generated IC memo from the in-process ``MemoCache`` with the analyst's
      persisted ``memo_*`` overrides layered on
      (:func:`app.memo_overrides.apply_memo_overrides`), plus the real uploaded
      documents for the appendix.

No-fake-data contract (see ``feedback_no_fake_data``)
----------------------------------------------------
Every field is mapped from a genuine live source. Where the live deal lacks a
value, the key is **omitted** (or carried as ``None``) so the builders render
``—`` / ``not available: <reason>`` / an empty section — never a zero and never
a default. A handful of standard display ratios (entry cap on Y1 UW NOI,
Y1 yield-on-cost, per-key figures, annual cash-flow-after-debt) are derived
arithmetically from two live engine outputs; these are presentation-layer
aggregations, not new engine math.

Typed refusals (Phase 4.2)
--------------------------
The dashes this module writes itself — the deck's property / city / brand /
service / keys / year-built strings, the submarket KPI, a scenario with no
name — go through :func:`app.export.refusals.refuse`, which returns the same
glyph as before *and* records why. The distinct set lands on the payload as
``model["refusals"]``: a ``list[Refusal]``, the machine-readable twin of every
dash the payload carries. Every pre-existing key, and every rendered value,
is byte-identical to before — ``tests/test_export_refusals.py`` pins that
against a snapshot captured from the pre-change tree.

Phase 4.3 adds one more: ``memo["header"]["recommendation_reason"]``, the bare
``ReasonCode`` beside the header's IC recommendation. It is exactly what
``GET /deals/{id}/memo`` carries as ``recommendation_reason`` — the label
"Pending analyst decision" is a refusal wearing prose, and a consumer holding
this header should never have to re-derive the decision state from the deal's
``field_overrides``.

The engine-output field names differ from the fixture's ``model`` keys (e.g.
returns emits ``net_proceeds`` / ``year_one_coc`` / ``exit_cap_rate``, debt emits
``year_one_dscr`` / ``year_one_debt_yield``, capital emits ``uses[]`` line items
rather than scalar ``*_usd`` costs). The mapping below is the single translation
seam between the two.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict
from typing import Any
from uuid import UUID

from fondok_schemas.reasons import REASON_META, ReasonCode
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..engines.timeline import parse_iso_date
from .labels import (
    BENCHMARK_DEFAULT_NOTE,
    CASH_NOI,
    ENTRY_NOI_BASIS_STAMP,
    IRR_GRID_ENGINE_ERROR_NOTE,
    IRR_GRID_NO_CELLS_NOTE,
    IRR_GRID_NO_TARGET_NOTE,
    OP_RATIO_ALL_SEED_NOTE,
    PRICING_NO_TARGET_NOTE,
    noi_before_reserve_label,
)
from .labels import (
    ENTRY_NOI_BASIS_EARLIER_RUN as _LABEL_EARLIER_RUN,
)
from .labels import (
    ENTRY_NOI_BASIS_PROJECTED as _LABEL_PROJECTED,
)
from .labels import (
    ENTRY_NOI_BASIS_RUN_RATE as _LABEL_RUN_RATE,
)
from .refusals import (
    as_float,
    coerce_reason,
    collect_refusals,
    dedupe,
    refuse,
    sum_strict,
    unavailable,
)

logger = logging.getLogger(__name__)


# ─────────────────────────── small helpers ───────────────────────────


_num = as_float


def _outputs(snapshot: dict[str, dict[str, Any]], engine: str) -> dict[str, Any]:
    """The serialized ``outputs`` dict for one engine, or ``{}``."""
    row = snapshot.get(engine) or {}
    out = row.get("outputs")
    return out if isinstance(out, dict) else {}


def _inputs(snapshot: dict[str, dict[str, Any]], engine: str) -> dict[str, Any]:
    """The serialized ``inputs`` the engine actually ran on, or ``{}``.

    An engine's persisted inputs are deal facts the run used (the partnership
    pref rate and waterfall tiers, for instance) — stating them in an export
    is stating what the model ran on, not inventing a term.
    """
    row = snapshot.get(engine) or {}
    inp = row.get("inputs")
    return inp if isinstance(inp, dict) else {}


_sum_strict = sum_strict


def _set(target: dict[str, Any], key: str, value: Any) -> None:
    """Assign ``key`` only when ``value`` is present — omit otherwise.

    Omitting (rather than writing 0 / None) is what makes the builders render
    ``—`` for a genuinely-missing live value instead of a fabricated zero.
    """
    if value is not None:
        target[key] = value


def _use_amount(uses: list[dict[str, Any]], *needles: str) -> float | None:
    """Amount of the first ``uses[]`` line whose label matches a needle.

    The capital engine emits acquisition costs as ``uses[]`` line items
    (``label`` / ``amount``), not scalar fields, and drops zero-value lines.
    Match is case-insensitive substring so ``"renovation"`` hits the
    ``"Renovation"`` line.
    """
    for row in uses or []:
        if not isinstance(row, dict):
            continue
        if row.get("is_total"):
            continue
        label = str(row.get("label", "")).lower()
        if any(n in label for n in needles):
            return _num(row.get("amount"))
    return None


# ─────────────────────────── model assembly ───────────────────────────

#: FON-122 — a T-12 that ends more than this many whole months before the
#: close is out of date for a going-in cap. Exactly twelve months is NOT:
#: a close in June 2026 on a T-12 to June 2025 is the newest full year a
#: seller can hand over, and the rule is "more than twelve months".
T12_MAX_MONTHS_BEFORE_CLOSE = 12


def t12_out_of_date(period_end: str | None, months_before_close: int | None) -> str | None:
    """FON-122 — the dated flag for a T-12 older than a year at the close
    ("T-12 ends Mar 2025, 14 months before close"); ``None`` when it is
    current, or when either date is unknown."""
    if months_before_close is None or months_before_close <= T12_MAX_MONTHS_BEFORE_CLOSE:
        return None
    end = parse_iso_date(period_end)
    ends = f"ends {end.strftime('%b %Y')}" if end is not None else "ends"
    return f"T-12 {ends}, {months_before_close} months before close"

#: ``investment_engine.entry_noi_basis`` — which NOI ``entry_noi_usd`` is:
#: the engine's FON-122 entry NOI STAMPED with the held-index rule
#: (``run_rate``); the same field from a run that predates the stamp
#: (``earlier_run`` — fix 2026-11-28: never inferred from presence, the
#: 11-24 → 11-28 runs held a ramped Year 1 there); or the bare projected
#: Year 1 an open hotel's pre-FON-122 run falls back to (``projected_year1``).
#: The codes are ``labels``' (one vocabulary for the builders and the readers).
ENTRY_NOI_BASIS_RUN_RATE = _LABEL_RUN_RATE
ENTRY_NOI_BASIS_EARLIER_RUN = _LABEL_EARLIER_RUN
ENTRY_NOI_BASIS_PROJECTED_Y1 = _LABEL_PROJECTED


def _build_investment(
    capital: dict[str, Any],
    keys: int | None,
    noi_y1: float | None,
    closed_at_entry: bool = False,
    run_rate_noi: float | None = None,
    t12_period_end: str | None = None,
    t12_months_before_close: int | None = None,
    cash_noi_y1: float | None = None,
    stabilized_cash_noi: float | None = None,
    t12_ebitda: float | None = None,
    run_rate_basis: str | None = None,
    entry_noi_disclosures: list[str] | None = None,
    t12_noi_disclosure: str | None = None,
) -> dict[str, Any]:
    """``investment_engine`` block from the capital engine + a derived cap/yield.

    ``noi_y1`` is the projection's Year-1 NOI BEFORE the FF&E reserve;
    ``run_rate_noi`` (FON-122, Sam 2026-11-23) is the same Year 1 with no closure
    and no displacement — the entry-cap basis for every deal, preferred over
    ``noi_y1`` whenever the engine published it. ``t12_ebitda`` is the basis
    statement's own NOI before reserve: the in-place (T-12) cap's numerator.
    ``cash_noi_y1`` / ``stabilized_cash_noi`` are AFTER the reserve — the
    yield-on-cost basis since FON-82 (Sam, 2026-11-11: "same for yield on cost").
    ``run_rate_basis`` is the engine's ``run_rate_noi_basis`` stamp: only
    ``labels.ENTRY_NOI_BASIS_STAMP`` makes ``entry_noi_basis`` ``run_rate``.
    """
    out: dict[str, Any] = {}
    uses = capital.get("uses") if isinstance(capital.get("uses"), list) else []

    purchase = _use_amount(uses, "purchase price")
    total_capital = _num(capital.get("total_capital"))
    renovation = _use_amount(uses, "renovation")
    # FON-63 — the S&U line is "Senior Loan Origination Fee"; the older
    # "Senior Loan Fee" spelling is still matched so historical runs export.
    loan_costs = _use_amount(uses, "origination fee", "senior loan fee", "loan fee")
    if loan_costs is None:
        loan_costs = _num(capital.get("senior_loan_fee_usd"))

    _set(out, "purchase_price_usd", purchase)
    _set(out, "price_per_key_usd", _num(capital.get("price_per_key")))
    _set(out, "closing_costs_usd", _use_amount(uses, "closing"))
    _set(out, "renovation_budget_usd", renovation)
    _set(out, "soft_costs_usd", _use_amount(uses, "soft cost"))
    _set(out, "contingency_usd", _use_amount(uses, "contingency"))
    _set(out, "working_capital_usd", _use_amount(uses, "working capital"))
    _set(out, "loan_costs_usd", loan_costs)
    _set(out, "total_capital_usd", total_capital)

    if keys and keys > 0:
        if total_capital is not None:
            out["total_capital_per_key_usd"] = round(total_capital / keys)
        if renovation is not None:
            out["renovation_per_key_usd"] = round(renovation / keys)

    # Sam QA 2026-11-27 — the renovation breakdown the Investment tab shows
    # (Hard / Soft / Professional Fees off ``renovation_breakdown``, FON-71) and
    # the contingency fold-in (``renovation_base_usd`` + ``renovation_contingency_usd``
    # = ``renovation_total_usd``, the Renovation use line). Read straight from the
    # capital engine, never re-split here; absent when the engine did not emit
    # them (no renovation budget → breakdown is null), so the sheet says so.
    # ``renovation_split_note`` is the engine's own provenance badge (platform
    # default 75/15/10 vs. an itemized budget) so the sheet can print it.
    breakdown = capital.get("renovation_breakdown")
    breakdown = breakdown if isinstance(breakdown, dict) else {}
    _set(out, "renovation_hard_costs_usd", _num(breakdown.get("hard")))
    _set(out, "renovation_soft_costs_usd", _num(breakdown.get("soft")))
    _set(out, "renovation_professional_fees_usd", _num(breakdown.get("fees")))
    split_note = breakdown.get("note")
    if isinstance(split_note, str) and split_note:
        out["renovation_split_note"] = split_note
    # A run persisted before FON-71's fold-in has no base/total fields; with no
    # contingency base == total == the Renovation use line (the same fallback
    # the Investment tab applies), so the line stands in for both.
    reno_base = _num(capital.get("renovation_base_usd"))
    reno_total = _num(capital.get("renovation_total_usd"))
    legacy_reno = "renovation_base_usd" not in capital and "renovation_total_usd" not in capital
    # Review 2026-11-27 — with ``renovation_budget=0`` the engine's pydantic
    # defaults still publish ``renovation_base_usd`` / ``_total_usd`` /
    # ``_contingency_usd`` as 0.0 while emitting NO Renovation use line and
    # NO breakdown. That is "no renovation on this deal", not a $0 budget:
    # the fold-in fields are omitted too, so the sheet says why instead of
    # printing $0 three times (and the split parts name the right reason).
    no_renovation = renovation is None and not breakdown and not reno_base and not reno_total
    if not no_renovation:
        _set(out, "renovation_base_usd", reno_base if not legacy_reno else renovation)
        _set(out, "renovation_total_usd", reno_total if not legacy_reno else renovation)
        _set(out, "renovation_contingency_pct", _num(capital.get("renovation_contingency_pct")))
        _set(out, "renovation_contingency_usd", _num(capital.get("renovation_contingency_usd")))

    # Sam QA 2026-11-27 — the whole-dollar NOI figures the cover and the
    # Assumptions sheet print and divide by the price: the proforma rows are in
    # $000s, so a cover that read them back printed $1,646,000 for $1,646,245.
    _set(out, "year1_noi_before_reserve_usd", noi_y1)
    _set(out, "t12_noi_before_reserve_usd", t12_ebitda)
    if t12_ebitda is not None:
        _set(out, "t12_noi_disclosure", t12_noi_disclosure)

    # Derived display ratios (two real engine outputs each; not engine math):
    #   entry cap (Y1 UW) = Y1 underwritten NOI / purchase price
    #   Y1 yield on cost         = Y1 Cash NOI (after FF&E reserve) / all-in total capital
    #   stabilized yield on cost = stabilized-year Cash NOI (after FF&E reserve) / total capital
    # FON-82 (Sam, 2026-11-11): yield on cost rides on NOI AFTER the FF&E
    # reserve — the exit-NOI basis and how a lender reads it. The entry cap
    # keeps the before-reserve basis (FON-59 #1).
    # FON-122 (Sam, 2026-11-23 / 2026-11-26): every deal's entry cap is struck
    # on Year 1 at today's index to the benchmark (no ramp), NOI before the
    # FF&E reserve with no closure and no displacement
    # (``run_rate_noi``; a run before this rule published it only for a closed
    # hotel, so an open hotel's bare Year 1 stands in — a closed Year 1 never
    # does). A closed hotel keeps its two refusals:
    # a T-12 that ends more than twelve months before the close is out of date
    # ("n/a" with the dated flag), and with no entry NOI at all it has no entry
    # cap (yield on cost is the measure). Beside it, the in-place cap: the
    # T-12's own NOI before reserve ÷ price — absent (never invented) without both.
    entry_noi = run_rate_noi if run_rate_noi is not None else (None if closed_at_entry else noi_y1)
    # The entry NOI itself, in whole dollars — the numerator the workbook's
    # entry-cap FORMULA divides by the purchase price cell, so the cap traces.
    _set(out, "entry_noi_usd", entry_noi)
    # Review 2026-11-27 — and WHICH figure it is: ``run_rate`` ONLY when the
    # engine published the entry NOI AND stamped it with the held-index rule
    # (fix 2026-11-28: a run from before the stamp carries the figure without
    # it — ``earlier_run``, the 11-24 → 11-28 runs held a ramped Year 1 there);
    # ``projected_year1`` when an open hotel's run predates the rule and the
    # bare projected Year 1 stands in. The memo, the workbook and the web print
    # the T-12-index basis only for ``run_rate`` — a cap never claims a basis it
    # was not struck on, and presence of the field is not a basis.
    if entry_noi is not None:
        if run_rate_noi is None:
            out["entry_noi_basis"] = ENTRY_NOI_BASIS_PROJECTED_Y1
        elif run_rate_basis == ENTRY_NOI_BASIS_STAMP:
            out["entry_noi_basis"] = ENTRY_NOI_BASIS_RUN_RATE
            # FON-130 — the engine's sentences about THIS figure, verbatim.
            if entry_noi_disclosures:
                out["entry_noi_disclosures"] = entry_noi_disclosures
        else:
            out["entry_noi_basis"] = ENTRY_NOI_BASIS_EARLIER_RUN
    # Rule (c), 2026-11-28 (``labels.ENTRY_BASIS_RULE``): ``not_yet_open`` is
    # said ONLY when there is no entry NOI; a present entry NOI with no / zero
    # purchase price gets its own reason, ``entry_cap_no_price``. The dated
    # T-12 outranks both for a closed hotel.
    has_price = bool(purchase and purchase > 0)
    if closed_at_entry:
        out_of_date = t12_out_of_date(t12_period_end, t12_months_before_close)
        if out_of_date is not None:
            out["entry_cap_t12_out_of_date"] = out_of_date
        elif entry_noi is None:
            out["entry_cap_not_yet_open"] = True
        elif has_price:
            out["entry_cap_rate_run_rate"] = entry_noi / purchase
        else:
            out["entry_cap_no_price"] = True
    elif entry_noi is not None and has_price:
        out["entry_cap_rate_year1_uw"] = entry_noi / purchase
    elif entry_noi is not None:
        out["entry_cap_no_price"] = True
    if t12_ebitda is not None and purchase and purchase > 0:
        out["entry_cap_rate_t12"] = t12_ebitda / purchase
    if cash_noi_y1 is not None and total_capital and total_capital > 0:
        out["year1_yield_on_cost"] = cash_noi_y1 / total_capital
    if stabilized_cash_noi is not None and total_capital and total_capital > 0:
        out["stabilized_yield_on_cost"] = stabilized_cash_noi / total_capital
    # Review pass 3 (F22): the closed-at-purchase fact itself, so a reader
    # (memo_narrative.extract_metrics) never infers it from WHICH cap key was
    # written — a closed hotel with an entry NOI and no price writes only
    # ``entry_cap_no_price``, which an open hotel writes too. Stamped on a
    # block that has content; a deal with no investment data keeps no block.
    if out:
        out["closed_at_entry"] = bool(closed_at_entry)
    return out


def _year_one_cash_noi(expense: dict[str, Any]) -> float | None:
    """Year-1 Cash NOI (AFTER the FF&E reserve) — ``expense.years[0].noi``."""
    years = expense.get("years") if isinstance(expense.get("years"), list) else []
    first = next(
        (y for y in years if isinstance(y, dict) and _num(y.get("year")) == 1),
        years[0] if years and isinstance(years[0], dict) else None,
    )
    return _num(first.get("noi")) if first else None


def _build_stabilization(expense: dict[str, Any]) -> dict[str, Any]:
    """``stabilization`` block for the exports, in USD, from the expense
    engine's published stabilized-year block (FON-41 / FON-59 #3).

    FON-82: ``stabilized_cash_noi_usd`` (after the FF&E reserve) is THE
    Stabilized NOI the workbook / memo print; the before-reserve figure rides
    along, labelled, so nothing downstream loses it. Empty when the run
    published no block — the builders then print a reasoned "not available",
    never a figure borrowed from another year.
    """
    block = expense.get("stabilization")
    if not isinstance(block, dict):
        return {}
    out: dict[str, Any] = {}
    year = block.get("stabilized_year")
    if isinstance(year, int) and not isinstance(year, bool):
        out["stabilized_year"] = year
    _set(out, "stabilized_cash_noi_usd", _num(block.get("stabilized_cash_noi")))
    _set(
        out,
        "stabilized_noi_before_reserve_usd",
        _num(block.get("stabilized_noi_before_reserve")),
    )
    _set(out, "stabilized_cash_noi_margin", _num(block.get("stabilized_cash_noi_margin")))
    _set(out, "stabilized_revenue_usd", _num(block.get("stabilized_revenue")))
    return out


def _build_proforma_and_cf(
    revenue: dict[str, Any],
    expense: dict[str, Any],
    debt: dict[str, Any],
    horizon: int = 5,
) -> tuple[dict[str, Any], dict[str, Any], float | None]:
    """Build ``p_and_l_engine_proforma`` + ``cash_flow_engine`` from live years.

    Returns ``(proforma, cash_flow_engine, y1_noi_usd)``. Values in the proforma
    are in USD **thousands** (the fixture/builder scale); ``y1_noi_usd`` is the
    Year-1 NOI in whole dollars for the entry-cap derivation. Returns empty
    dicts when revenue+expense years aren't both present (barebones deal).
    """
    rev_years = revenue.get("years") if isinstance(revenue.get("years"), list) else []
    exp_years = expense.get("years") if isinstance(expense.get("years"), list) else []
    if not rev_years or not exp_years:
        return {}, {}, None

    rev_by = {int(y.get("year")): y for y in rev_years if y.get("year") is not None}
    exp_by = {int(y.get("year")): y for y in exp_years if y.get("year") is not None}

    ds_series: list[float | None]
    raw_ds = debt.get("debt_service_by_year")
    if isinstance(raw_ds, list) and raw_ds:
        ds_series = [_num(v) for v in raw_ds]
    else:
        sched = debt.get("schedule")
        if isinstance(sched, list) and sched:
            ds_series = [_num(r.get("debt_service")) for r in sched]
        else:
            ann = _num(debt.get("annual_debt_service"))
            # No debt engine output at all → every debt-service cell is
            # unknown (``None``), never a silent zero.
            ds_series = [ann] * horizon

    def k(v: float | None) -> float | None:
        """USD → USD thousands, rounded (builder scale); ``None`` stays ``None``."""
        return None if v is None else round(v / 1000.0)

    years = sorted(set(rev_by) & set(exp_by))[:horizon]
    if not years:
        return {}, {}, None

    room: dict[int, float | None] = {}
    fb: dict[int, float | None] = {}
    other: dict[int, float | None] = {}
    total_rev: dict[int, float | None] = {}
    opex: dict[int, float | None] = {}
    mgmt: dict[int, float | None] = {}
    # Sam #9 — the opt-in incentive management fee; empty when the run
    # modelled none, and then no row is emitted.
    incentive: dict[int, float | None] = {}
    # Review R3-I-1 — the agreement's fee in lieu; empty when none is stated.
    in_lieu: dict[int, float | None] = {}
    ffe: dict[int, float | None] = {}
    noi: dict[int, float | None] = {}
    noi_before_reserve: dict[int, float | None] = {}
    cfad: dict[int, float | None] = {}
    noi_y1_usd: float | None = None
    # False when NO year carried ``noi_institutional`` — a pre-upgrade run,
    # whose before-reserve row is really an after-reserve number.
    noi_basis_confirmed = False

    for n in years:
        r = rev_by[n]
        e = exp_by[n]
        dept = (e.get("dept_expenses") or {}).get("total")
        undist = (e.get("undistributed") or {}).get("total")
        fixed = (e.get("fixed_charges") or {}).get("total")
        noi_usd = _num(e.get("noi"))
        # Two distinct USALI bases (FON-59 #1 / FON-67 #2): ``noi_institutional``
        # is NOI BEFORE the FF&E reserve (headline / entry-cap basis), ``noi`` is
        # Cash NOI after it. The proforma emits both rows so the workbook foots.
        noi_inst_usd = _num(e.get("noi_institutional"))
        if noi_inst_usd is not None:
            noi_basis_confirmed = True
        if n == 1:
            noi_y1_usd = noi_inst_usd if noi_inst_usd is not None else noi_usd
        ds = ds_series[n - 1] if n - 1 < len(ds_series) else (ds_series[-1] if ds_series else None)
        ds = _num(ds)

        room[n] = k(_num(r.get("rooms_revenue")))
        fb[n] = k(_num(r.get("fb_revenue")))
        other[n] = k(_sum_strict(_num(r.get("other_revenue")), _num(r.get("resort_fees"))))
        total_rev[n] = k(_num(r.get("total_revenue")))
        opex[n] = k(_sum_strict(_num(dept), _num(undist), _num(fixed)))
        mgmt[n] = k(_num(e.get("mgmt_fee")))
        incentive_usd = _num(e.get("incentive_mgmt_fee"))
        if incentive_usd is not None:
            incentive[n] = k(incentive_usd)
        in_lieu_usd = _num(e.get("mgmt_fee_in_lieu"))
        if in_lieu_usd is not None:
            in_lieu[n] = k(in_lieu_usd)
        ffe[n] = k(_num(e.get("ffe_reserve")))
        noi[n] = k(noi_usd)
        noi_before_reserve[n] = k(noi_inst_usd if noi_inst_usd is not None else noi_usd)
        cfad[n] = k(None if noi_usd is None or ds is None else noi_usd - ds)

    def row(label: str, src: dict[int, float | None], **extra: Any) -> dict[str, Any]:
        """One proforma line. A year the run did not project is ``None`` —
        the builders print a dash / not-available for it, never 0."""
        d: dict[str, Any] = {"label": label}
        for n in range(1, horizon + 1):
            d[f"y{n}"] = src.get(n)
        d.update(extra)
        return d

    ds_row: dict[int, float | None] = {}
    for n in years:
        idx = n - 1
        ds_val = ds_series[idx] if idx < len(ds_series) else (ds_series[-1] if ds_series else None)
        ds_row[n] = k(_num(ds_val))

    lines = [
        row("Room Revenue", room),
        row("F&B Revenue", fb),
        row("Other Revenue", other),
        row("Total Revenue", total_rev, cagr=_num(revenue.get("total_revenue_cagr")), bold=True),
        row("Operating Expenses", opex),
        row("Management Fee", mgmt),
        *([row("Management Fee in Lieu", in_lieu)] if in_lieu else []),
        # Sam #9 — deducted between the base fee and NOI, so the workbook
        # still foots when an incentive fee is modelled; absent otherwise.
        *([row("Incentive Management Fee", incentive)] if incentive else []),
        # FON-54 #8 — BOTH bases, in waterfall order, so the workbook foots:
        # Total Revenue less Operating Expenses less the Management Fee = NOI
        # (before FF&E reserve); less the FF&E Reserve = Cash NOI. The headline KPI
        # (``noi_y1_usd`` above) is the before-reserve figure.
        row(
            noi_before_reserve_label(basis_confirmed=noi_basis_confirmed),
            noi_before_reserve,
            cagr=_num(expense.get("noi_cagr")),
            bold=True,
        ),
        row("FF&E Reserve", ffe),
        row(CASH_NOI, noi, bold=True),
        row("Debt Service", ds_row),
        row("Cash Flow After Debt", cfad, bold=True),
    ]
    proforma: dict[str, Any] = {"lines": lines}

    cash_flow_engine: dict[str, Any] = {}
    cumulative = 0.0
    for n in range(1, horizon + 1):
        val_k = cfad.get(n)
        if val_k is None:
            continue
        usd = val_k * 1000.0
        cash_flow_engine[f"year{n}_cf_after_debt_usd"] = usd
        cumulative += usd
    if cash_flow_engine:
        cash_flow_engine["cumulative_cf_5yr_usd"] = cumulative

    return proforma, cash_flow_engine, noi_y1_usd


def _build_debt(debt: dict[str, Any], capital: dict[str, Any]) -> dict[str, Any]:
    """``debt_engine`` block from the debt engine (+ capital LTC)."""
    out: dict[str, Any] = {}
    stack = debt.get("debt_stack") if isinstance(debt.get("debt_stack"), dict) else {}

    # One basis per block. The SENIOR keys (``loan_amount_usd`` / ``ltv_value``
    # / ``ltc``) describe the senior loan alone; the ALL-DEBT keys
    # (``total_debt_usd`` / ``total_ltv`` / ``total_ltc``) every loan the deal
    # is funded with (senior + priced junior tranches). Without a junior the
    # two are the same numbers. An unpriced junior principal is
    # ``pending_debt_usd`` — never inside either.
    loan = _num(debt.get("loan_amount"))
    if loan is None:
        loan = _num(stack.get("total_debt"))
    junior = _num(capital.get("junior_debt_amount")) or 0.0
    senior = _num(capital.get("debt_amount")) if junior > 0 else loan
    _set(out, "loan_amount_usd", senior)

    ltv_value = _num(stack.get("ltv"))
    if ltv_value is None:
        for cov in debt.get("covenants") or []:
            if isinstance(cov, dict) and cov.get("name") == "ltv":
                ltv_value = _num(cov.get("current"))
                break
    total_ltv = ltv_value
    if junior > 0:
        price = _num(capital.get("purchase_price"))
        if price is None:
            price = next(
                (
                    _num(u.get("amount"))
                    for u in capital.get("uses") or []
                    if isinstance(u, dict) and u.get("label") == "Purchase Price"
                ),
                None,
            )
        ltv_value = senior / price if senior is not None and price else None
    _set(out, "ltv_value", ltv_value)

    ltc = _num(capital.get("senior_ltc"))
    if ltc is None:
        ltc = _num(capital.get("ltc"))
    if ltc is None:
        ltc = _num(stack.get("ltc"))
    _set(out, "ltc", ltc)

    total_ltc = _num(capital.get("ltc"))
    if total_ltc is None:
        total_ltc = _num(stack.get("ltc"))
    _set(out, "total_debt_usd", loan)
    _set(out, "total_ltv", total_ltv)
    _set(out, "total_ltc", total_ltc)
    pending = _num(stack.get("pending_debt")) or 0.0
    if pending > 0:
        out["pending_debt_usd"] = pending

    _set(out, "interest_rate_pct", _num(debt.get("interest_rate")))
    _set(out, "amortization_years", _num(debt.get("amortization_years")))
    _set(out, "term_years", _num(debt.get("term_years")))
    _set(out, "interest_only_period_months", _num(debt.get("interest_only_months")))
    _set(out, "annual_debt_service_usd", _num(debt.get("annual_debt_service")))
    _set(out, "year1_dscr", _num(debt.get("year_one_dscr")))
    _set(out, "year1_debt_yield", _num(debt.get("year_one_debt_yield")))

    # The engine's own month-by-month schedule — the workbook prints THIS,
    # it never re-derives a schedule from headline terms.
    schedule = debt.get("monthly_schedule")
    if isinstance(schedule, list) and schedule:
        rows = [
            {
                "month": int(m["month"]),
                "interest": _num(m.get("interest")),
                "principal": _num(m.get("principal")),
                "payment": _num(m.get("payment")),
                "ending_balance": _num(m.get("ending_balance")),
            }
            for m in schedule
            if isinstance(m, dict) and m.get("month") is not None
        ]
        if rows:
            out["monthly_schedule"] = rows

    # B9 — a priced floating tranche whose index is the engine's flat SOFR
    # default carries the same provenance note the Debt tab shows, so every
    # exported debt figure that rides on that rate says so.
    note = _benchmark_default_note(stack)
    if note:
        out["benchmark_note"] = note
    return out


def _build_refi(debt: dict[str, Any]) -> dict[str, Any]:
    """``refi_engine`` block — the refinance the debt engine ran, or ``{}``
    when none is modelled (the exports then say so). Only one of
    ``cash_out_to_equity_usd`` / ``equity_contribution_usd`` is present: the
    other is not applicable, never a $0."""
    if _int(debt.get("refi_year")) is None:
        return {}
    out: dict[str, Any] = {}
    _set(out, "refi_year", _int(debt.get("refi_year")))
    _set(out, "refi_ltv", _num(debt.get("refi_ltv")))
    _set(out, "refi_rate_pct", _num(debt.get("refi_new_interest_rate")))
    _set(out, "refi_proceeds_usd", _num(debt.get("refi_new_loan_proceeds")))
    _set(out, "existing_balance_repaid_usd", _num(debt.get("refi_existing_balance_repaid")))
    fee = _num(debt.get("refi_financing_costs"))
    exit_fee = _num(debt.get("refi_exit_fee_usd"))
    if fee is not None:
        _set(out, "refi_costs_usd", fee + (exit_fee or 0.0))
    call = _num(debt.get("refi_equity_contribution")) or 0.0
    if call > 0:
        out["equity_contribution_usd"] = call
    else:
        _set(out, "cash_out_to_equity_usd", _num(debt.get("refi_cash_out")))
    note = debt.get("refi_equity_note")
    if isinstance(note, str) and note.strip():
        out["equity_note"] = note.strip()
    return out


def _benchmark_default_note(stack: dict[str, Any]) -> str | None:
    """``"Benchmark SOFR 4.30% is Fondok's flat SOFR assumption, ..."`` when a
    priced floating tranche ran on the engine's default index; else ``None``.

    Reads the tranche echo the debt engine persists (``benchmark_is_default``
    / ``benchmark_name`` / ``benchmark_rate``) — the rate printed is the one
    the model actually used, never a literal.
    """
    tranches = stack.get("tranches") if isinstance(stack.get("tranches"), list) else []
    for t in tranches:
        if not isinstance(t, dict) or t.get("terms_pending"):
            continue
        if t.get("benchmark_is_default") is not True:
            continue
        name = str(t.get("benchmark_name") or "SOFR")
        rate = _num(t.get("benchmark_rate"))
        rate_txt = f" {rate * 100:.2f}%" if rate is not None else ""
        return f"Benchmark {name}{rate_txt} is {BENCHMARK_DEFAULT_NOTE}"
    return None


def _build_returns(returns: dict[str, Any]) -> dict[str, Any]:
    """``returns_engine`` block — note the live field renames."""
    out: dict[str, Any] = {}
    _set(out, "hold_years", _num(returns.get("hold_years")))
    _set(out, "exit_cap_rate_pct", _num(returns.get("exit_cap_rate")))
    _set(out, "terminal_noi_usd", _num(returns.get("terminal_noi")))
    _set(out, "gross_sale_price_usd", _num(returns.get("gross_sale_price")))
    _set(out, "selling_costs_usd", _num(returns.get("selling_costs")))
    _set(out, "net_sale_proceeds_usd", _num(returns.get("net_proceeds")))
    _set(out, "levered_irr", _num(returns.get("levered_irr")))
    _set(out, "unlevered_irr", _num(returns.get("unlevered_irr")))
    _set(out, "equity_multiple", _num(returns.get("equity_multiple")))
    _set(out, "year1_cash_on_cash", _num(returns.get("year_one_coc")))
    _set(out, "avg_cash_on_cash", _num(returns.get("avg_coc")))
    # FON-118 — returns by exit year (live renames: ``*_usd``). A row the
    # engine did not price keeps its ``status`` / ``reason`` and carries no
    # numbers; the refusal is recorded so ``model["refusals"]`` lists it.
    rows_out: list[dict[str, Any]] = []
    for i, row in enumerate(returns.get("exit_schedule") or []):
        if not isinstance(row, dict):
            continue
        r: dict[str, Any] = {
            "is_selected": bool(row.get("is_selected")),
            "is_peak_levered": bool(row.get("is_peak_levered")),
            "status": row.get("status") or "not_available",
            "refi_included": bool(row.get("refi_included")),
        }
        _set(r, "exit_year", _int(row.get("exit_year")))
        _set(r, "exit_month", _int(row.get("exit_month")))
        _set(r, "reason", row.get("reason"))
        _set(r, "reason_detail", row.get("reason_detail"))
        _set(r, "exit_noi_basis", row.get("exit_noi_basis"))
        _set(r, "exit_noi_period_label", row.get("exit_noi_period_label") or None)
        _set(r, "terminal_noi_usd", _num(row.get("terminal_noi")))
        _set(r, "gross_sale_price_usd", _num(row.get("gross_sale_price")))
        _set(r, "selling_costs_usd", _num(row.get("selling_costs")))
        _set(r, "transfer_tax_usd", _num(row.get("transfer_tax")))
        _set(r, "loan_payoff_usd", _num(row.get("loan_payoff")))
        # Lender exit fees this sale paid (already inside net sale proceeds).
        _set(r, "loan_exit_fee_usd", _num(row.get("loan_exit_fee")))
        _set(r, "net_sale_proceeds_usd", _num(row.get("net_proceeds")))
        _set(r, "levered_irr", _num(row.get("levered_irr")))
        _set(r, "unlevered_irr", _num(row.get("unlevered_irr")))
        _set(r, "equity_multiple", _num(row.get("equity_multiple")))
        if r["status"] != "computed":
            code = coerce_reason(row.get("reason"))
            refuse(
                code,
                row.get("reason_detail") or REASON_META[code]["explanation"],
                f"returns.exit_schedule[{i}]",
            )
        rows_out.append(r)
    if rows_out:
        out["exit_schedule"] = rows_out
    _set(out, "selected_exit_month", _int(returns.get("selected_exit_month")))
    _set(out, "selected_exit_year", _int(returns.get("selected_exit_year")))
    _set(out, "peak_levered_exit_year", _int(returns.get("peak_levered_exit_year")))
    return out


def _int(value: Any) -> int | None:
    """A whole number from the payload, or ``None`` — never a coerced 0."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _build_partnership(
    partnership: dict[str, Any], partnership_inputs: dict[str, Any] | None = None
) -> dict[str, Any]:
    """``partnership_engine`` block (Excel-only) from the partnership engine.

    Returns from the engine OUTPUT (equity, IRR, multiple, distributions per
    partner); the waterfall terms — pref rate and promote tiers — from the
    engine's persisted INPUTS, i.e. the terms this run actually used. Total
    equity is stated only when both partners' equity is present (D5): a
    missing component is named, never summed as zero.
    """
    lp = partnership.get("lp") if isinstance(partnership.get("lp"), dict) else {}
    gp = partnership.get("gp") if isinstance(partnership.get("gp"), dict) else {}
    if not lp and not gp:
        return {}
    inputs = partnership_inputs or {}
    out: dict[str, Any] = {"structure": "GP/LP waterfall"}
    lp_eq = _num(lp.get("contributed_equity"))
    gp_eq = _num(gp.get("contributed_equity"))
    _set(out, "lp_equity_usd", lp_eq)
    _set(out, "gp_equity_usd", gp_eq)
    total = _sum_strict(lp_eq, gp_eq)
    if total is not None:
        out["total_equity_usd"] = total
    else:
        missing = [n for n, v in (("LP", lp_eq), ("GP", gp_eq)) if v is None]
        out["total_equity_missing"] = (
            f"{' and '.join(missing)} contributed equity not on the partnership engine output"
        )
    _set(out, "lp_irr_after_promote", _num(lp.get("irr")))
    _set(out, "gp_irr_after_promote", _num(gp.get("irr")))
    _set(out, "lp_equity_multiple", _num(lp.get("equity_multiple")))
    _set(out, "gp_equity_multiple", _num(gp.get("equity_multiple")))
    _set(out, "lp_distributions_usd", _num(lp.get("distributions")))
    _set(out, "gp_distributions_usd", _num(gp.get("distributions")))
    _set(out, "lp_pref_pct", _num(inputs.get("pref_rate")))
    tiers_in = inputs.get("waterfall") if isinstance(inputs.get("waterfall"), list) else []
    tiers: list[dict[str, Any]] = []
    for t in sorted(
        (t for t in tiers_in if isinstance(t, dict)),
        key=lambda t: _num(t.get("hurdle_rate")) or 0.0,
    ):
        tier: dict[str, Any] = {}
        _set(tier, "label", t.get("label"))
        _set(tier, "hurdle_rate", _num(t.get("hurdle_rate")))
        _set(tier, "gp_split", _num(t.get("gp_split")))
        # QA round 6 — the LP share as the engine stated it (WaterfallTier
        # validates gp_split + lp_split == 1), so the workbook never derives it.
        _set(tier, "lp_split", _num(t.get("lp_split")))
        if tier:
            tiers.append(tier)
    if tiers:
        out["waterfall_tiers"] = tiers
    # The engine's own stamp of the rule the tiers were split by. Absent on a
    # run saved before it existed; the sheet then keeps the earlier wording.
    _set(out, "waterfall_convention", partnership.get("waterfall_convention"))
    return out


def _build_sources_uses(capital: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Non-total ``sources`` / ``uses`` rows as ``{label, amount}``.

    The builders recompute their own totals, so the engine's ``is_total`` rows
    are dropped (leaving them in would double-count).
    """
    def rows(items: Any) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for r in items or []:
            if not isinstance(r, dict) or r.get("is_total"):
                continue
            amt = _num(r.get("amount"))
            if amt is None:
                continue
            out.append({"label": r.get("label", ""), "amount": amt})
        return out

    return rows(capital.get("sources")), rows(capital.get("uses"))


def _build_revenue_headline(revenue: dict[str, Any]) -> dict[str, Any]:
    """``revenue_engine`` block — the Year-1 topline the IC Memo tab's
    ``extractMetrics`` reads (QA round 6: the exports draft the same narrative).

    ``revenue.years[0]`` RevPAR / ADR / occupancy / total revenue (the PROJECTED
    Year 1 — displaced where the plan displaces), ``total_revenue_cagr``, and
    the run's T-12 reference pair off ``topline_by_year[0]`` (the T-12 P&L
    actuals; absent on a run that published none). Nothing derived: a figure
    the engine did not publish is omitted.
    """
    out: dict[str, Any] = {}
    years = revenue.get("years") if isinstance(revenue.get("years"), list) else []
    y1 = next(
        (y for y in years if isinstance(y, dict) and _num(y.get("year")) == 1),
        years[0] if years and isinstance(years[0], dict) else None,
    )
    if y1:
        _set(out, "year1_revpar_usd", _num(y1.get("revpar")))
        _set(out, "year1_adr_usd", _num(y1.get("adr")))
        _set(out, "year1_occupancy", _num(y1.get("occupancy")))
        _set(out, "year1_total_revenue_usd", _num(y1.get("total_revenue")))
    _set(out, "total_revenue_cagr", _num(revenue.get("total_revenue_cagr")))
    topline = revenue.get("topline_by_year") if isinstance(revenue.get("topline_by_year"), list) else []
    t1 = topline[0] if topline and isinstance(topline[0], dict) else None
    if t1:
        _set(out, "t12_occupancy", _num(t1.get("t12_occupancy")))
        _set(out, "t12_adr", _num(t1.get("t12_adr")))
    return out


def _build_segments_by_year(revenue: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Revenue-mix source for the memo/Excel (per-year ``segment_breakdown``)."""
    years = revenue.get("years") if isinstance(revenue.get("years"), list) else []
    out: list[dict[str, Any]] = []
    for y in years:
        segs = y.get("segment_breakdown")
        if isinstance(segs, list) and segs:
            out.append({"year": y.get("year"), "segment_breakdown": segs})
    return out or None


# ─────────────────────────── memo assembly ───────────────────────────


_LIVE_TO_EXEC = "deal_overview"  # live "Property" section seeds the exec summary


def _build_memo(
    *,
    live_sections: list[dict[str, Any]],
    overrides: dict[str, Any],
    property_name: str | None,
    deal_name: str,
    location: str | None,
    keys: int | None,
    deal_stage: str | None,
    ai_confidence: float | None,
    engines_run: list[str],
    documents_reviewed: list[str],
    state: str | None = None,
) -> dict[str, Any]:
    """Translate the live memo (overrides applied) into the builder memo shape.

    The Analyst emits six prose sections (``investment_thesis``,
    ``market_analysis``, ``deal_overview``, ``financial_analysis``,
    ``risk_factors``, ``recommendation``); the builders read ``executive_summary``
    / ``investment_thesis`` / ``recommendation`` prose plus (when present)
    ``key_insights`` / ``risk_assessment`` / ``variance_disclosure`` structured
    sections. We pass every live section through (unknown ids are ignored) and
    additionally alias ``deal_overview`` → ``executive_summary`` so the exec
    block leads with real prose. The structured highlight/risk/variance sections
    have no reliable live source and are intentionally omitted (rendered ``—``)
    rather than fabricated.
    """
    from ..memo_overrides import apply_memo_overrides

    sections = list(apply_memo_overrides(live_sections, overrides))

    # Alias deal_overview → executive_summary (copy, not move) when the builder's
    # exec section isn't already present.
    have_ids = {s.get("section_id") for s in sections}
    if "executive_summary" not in have_ids:
        for s in sections:
            if s.get("section_id") == _LIVE_TO_EXEC and (s.get("body") or "").strip():
                alias = dict(s)
                alias["section_id"] = "executive_summary"
                alias["title"] = "Executive Summary"
                sections.append(alias)
                break

    # Verdict (FON-54a): the analyst's persisted AND confirmed IC verdict, else
    # the canonical "Pending analyst decision" — never the model's inferred
    # verdict, never a selected-but-unconfirmed one, never the pptx builder's
    # "PROCEED TO LOI" default. Same helper the memo body uses.
    #
    # Phase 4.3: the reason code travels beside the label, so a consumer that
    # holds this header never has to re-derive the decision state from the
    # deal's ``field_overrides``. ``None`` once the verdict is confirmed;
    # the bare ``"awaiting_analyst"`` code while it is pending — the same
    # value ``GET /deals/{id}/memo`` carries as ``recommendation_reason``.
    from ..memo_overrides import ic_recommendation_label, ic_recommendation_reason

    recommendation = ic_recommendation_label(overrides)
    _rec_reason = ic_recommendation_reason(overrides)

    header: dict[str, Any] = {
        "title": "Investment Committee Memorandum",
        "subject_property": property_name
        or deal_name
        or refuse(
            ReasonCode.NO_SOURCE,
            "no extracted property name and no project name on the deal",
            "property_overview.name",
        ),
        "location": location or "",
        "recommendation": recommendation,
        "recommendation_reason": _rec_reason.value if _rec_reason is not None else None,
        "deal_stage": deal_stage or "",
    }

    appendix: dict[str, Any] = {
        "documents_reviewed": documents_reviewed,
        "engines_run": engines_run,
    }
    if ai_confidence is not None:
        appendix["ai_confidence"] = ai_confidence
    # FON-80 — the deal state lets the export footers reach "Validated"
    # (export/readiness.py). ONBOARDING is the column default and carries no
    # readiness information, so it is omitted: payloads captured before the
    # key existed (tests/fixtures/live_payload_snapshot.json) keep their shape.
    if state and state != "ONBOARDING":
        appendix["state"] = state

    return {"header": header, "sections": sections, "appendix": appendix}


# ─────────────────────────── DB reads ───────────────────────────


async def _deal_row(session: AsyncSession, deal_id: str, tenant_id: str) -> dict[str, Any] | None:
    row = (
        await session.execute(
            text(
                # tenant-scope predicate required by tenant_middleware
                """
                SELECT name, city, keys, brand, service, status, deal_stage,
                       ai_confidence, field_overrides, state,
                       target_irr, target_moic
                  FROM deals
                 WHERE id = :id AND tenant_id = :tenant
                 LIMIT 1
                """
            ),
            {"id": deal_id, "tenant": tenant_id},
        )
    ).first()
    return dict(row._mapping) if row is not None else None


async def _documents_reviewed(session: AsyncSession, deal_id: str, tenant_id: str) -> list[str]:
    """Real uploaded filenames for the appendix (empty on any read failure)."""
    try:
        rows = await session.execute(
            text(
                # tenant-scope predicate required by tenant_middleware
                """
                SELECT filename
                  FROM documents
                 WHERE deal_id = :id AND tenant_id = :tenant
                 ORDER BY uploaded_at ASC
                """
            ),
            {"id": deal_id, "tenant": tenant_id},
        )
    except Exception:  # degrade gracefully
        return []
    return [r._mapping["filename"] for r in rows.fetchall()]


async def _market_kpis(
    session: AsyncSession, deal_id: str, tenant_id: str, *, city: str | None,
    notes: dict[str, str] | None = None,
    trailing_pair: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A small, real submarket-KPI dict for the deck.

    Always non-empty (at least ``Submarket``) so the pptx builder never falls
    back to its hard-coded Miami Beach sample.

    QA round 6 (Sam): the slide titled "Submarket KPIs" printed the SUBJECT
    hotel's T-12 (82.9% / $233) as if it were the market. The panel now leads
    with the COMP SET's T-12 occupancy / ADR / RevPAR off the STR report's
    blend (``read_ttm_blend``: ``occupancy_pct`` / ``adr_usd`` / ``revpar_usd``
    — the Market tab's own tiles), says so when the report states no comp
    set, labels the subject's pair "Subject T-12 …" with its basis, and adds
    the penetration indices (MPI / ARI / RGI, in index points) when the
    report carries them.

    Review 10 (important A): the subject's trailing-twelve pair is the
    Overview's own reading — ``api.market.read_trailing_12`` (the STR report's
    stated TTM line first, else the mean of twelve complete monthly rows,
    RevPAR-only months excluded) — not a raw mean over the loader history, so
    the deck and the Overview row can never print two "trailing twelve" figures
    for one hotel. The pair is omitted when the basis is None (no STR source, a
    short history, or a failed read), and the basis label travels with it.

    Review 11 (nit E): only the two STR reads run here — ``read_ttm_blend``
    (the stated TTM line) and ``read_trailing_12`` — never the whole Market
    tab (no pipeline / demand / comp-set derivation, no market-study reader),
    and their log lines carry this caller's label, not ``market_overview``.

    Review 13 (nit B): the slide's basis row is the one-line deck form; the
    full basis sentence is written into ``notes`` (when a dict is passed) and
    the builder puts it in the slide notes.

    FON-130: ``trailing_pair`` (when a dict is passed) takes the same read's
    unrounded figures and basis, so the memo's in-place sentence quotes the
    pair this slide and the Overview print.
    """
    kpis: dict[str, Any] = {
        "Submarket": city
        or refuse(ReasonCode.NO_SOURCE, "no city on the deal row", "deal.city")
    }
    try:
        from ..api.market import read_trailing_12, read_ttm_blend

        blend = await read_ttm_blend(session, deal_id=deal_id, tenant_id=tenant_id, caller=_MARKET_KPI_CALLER)
        # ── Comp set (QA round 6). A failed blend read is a plain omission, as
        # ── for the subject pair; an ANSWER with no comp-set figures is a
        # ── reasoned refusal — never the subject's own numbers under a market label.
        if not blend.read_failed:
            _comp_set_rows(kpis, blend.blend)
        trailing = await read_trailing_12(
            session, deal_id=deal_id, tenant_id=tenant_id,
            blend=blend.blend, blend_failed=blend.read_failed, caller=_MARKET_KPI_CALLER,
        )
        if trailing_pair is not None and not trailing.read_failed and trailing.basis is not None:
            trailing_pair.update(occupancy=trailing.occupancy, adr=trailing.adr, basis=trailing.basis)
        if trailing.read_failed:
            # A failed read is not an answer (reviews 8 / 11): plain omission, no refusal.
            pass
        elif trailing.basis is not None:
            # Review 12 (nit C): a half-stated STR TTM line prints the stated
            # metric and a REASONED refusal for the other — as the Overview row
            # does ("ADR not stated on the TTM line") — never a silent omission
            # beside a basis label that claims the stated line.
            half_stated = trailing.basis == "str_ttm" and (trailing.occupancy is None) != (trailing.adr is None)
            if trailing.occupancy is not None:
                kpis[SUBJECT_T12_OCC_KEY] = f"{trailing.occupancy * 100:.1f}%"
            elif half_stated:
                kpis[SUBJECT_T12_OCC_KEY] = unavailable(
                    ReasonCode.NO_SOURCE, TRAILING_12_HALF_STATED["occupancy"], "market.trailing_12_occupancy"
                )
            if trailing.adr is not None:
                kpis[SUBJECT_T12_ADR_KEY] = f"${trailing.adr:,.0f}"
            elif half_stated:
                kpis[SUBJECT_T12_ADR_KEY] = unavailable(
                    ReasonCode.NO_SOURCE, TRAILING_12_HALF_STATED["adr"], "market.trailing_12_adr"
                )
            if trailing.basis_deck_label:
                kpis[SUBJECT_T12_BASIS_KEY] = trailing.basis_deck_label
                if notes is not None and trailing.basis_label:
                    notes[SUBJECT_T12_BASIS_KEY] = trailing.basis_label
        elif trailing.months is not None and trailing.months < 12:
            # Review 13 (nit A): a short history is a REASONED refusal — on the
            # slide and in the Refusals sheet — not a silent omission.
            kpis[TRAILING_12_PAIR_KEY] = unavailable(
                ReasonCode.SHORT_HISTORY,
                trailing_12_short_history_detail(trailing.months, trailing.rows_on_file),
                "market.trailing_12",
            )
        else:
            # Answered with no basis and no monthly rows: no STR source on the deal.
            kpis[TRAILING_12_PAIR_KEY] = unavailable(
                ReasonCode.NO_SOURCE, TRAILING_12_NO_SOURCE_DETAIL, "market.trailing_12"
            )
        if not blend.read_failed:
            _penetration_rows(kpis, blend.blend)
    except Exception:  # the KPI panel must never fail the export
        # Review 14 (pre-existing D): the two read helpers log their own read
        # failures and return a failed read, so anything that reaches here is a
        # programming error in this block (a missing enum member, a renamed
        # field). A WARNING with the traceback — never a DEBUG line that
        # silently drops the pair.
        logger.warning("%s: trailing-12 KPI block failed", _MARKET_KPI_CALLER, exc_info=True)
    return kpis


#: QA round 6 — the Submarket KPI rows. The SUBJECT rows say so (Sam: the
#: subject's 82.9% / $233 printed under "Submarket KPIs"); the comp-set rows
#: are the STR report's blend, the Market tab's own tiles.
COMP_SET_T12_OCC_KEY = "Comp set T-12 occupancy"
COMP_SET_T12_ADR_KEY = "Comp set T-12 ADR"
COMP_SET_T12_REVPAR_KEY = "Comp set T-12 RevPAR"
#: The one row a refused comp set occupies (no STR report / no comp-set line).
COMP_SET_PAIR_KEY = "Comp set T-12 occupancy / ADR / RevPAR"
COMP_SET_NO_SOURCE_DETAIL = "no STR report states a comp-set TTM line"
SUBJECT_T12_OCC_KEY = "Subject T-12 occupancy"
SUBJECT_T12_ADR_KEY = "Subject T-12 ADR"
SUBJECT_T12_BASIS_KEY = "Subject T-12 basis"
#: The STR penetration indices, printed in index points (100 = parity).
PENETRATION_KEYS = {"mpi": "MPI (occupancy index)", "ari": "ARI (ADR index)", "rgi": "RGI (RevPAR index)"}
#: Which comp-set metric the blend states nothing for (half-stated comp set).
COMP_SET_HALF_STATED = {
    "occupancy": "the comp-set TTM line states no occupancy",
    "adr": "the comp-set TTM line states no ADR",
    "revpar": "the comp-set TTM line states no RevPAR",
}


def _comp_set_rows(kpis: dict[str, Any], blend: Any) -> None:
    """The comp set's T-12 occupancy / ADR / RevPAR off the STR blend
    (``MarketTtmBlendBlock.occupancy_pct`` in whole percent, ``adr_usd`` /
    ``revpar_usd`` in dollars). With no blend, or a blend stating none of the
    three, ONE reasoned refusal row; a half-stated comp set prints what is
    stated and refuses the rest with its reason."""
    occ = _num(_attr(blend, "occupancy_pct")) if blend is not None else None
    adr = _num(_attr(blend, "adr_usd")) if blend is not None else None
    revpar = _num(_attr(blend, "revpar_usd")) if blend is not None else None
    if occ is None and adr is None and revpar is None:
        kpis[COMP_SET_PAIR_KEY] = unavailable(
            ReasonCode.NO_SOURCE, COMP_SET_NO_SOURCE_DETAIL, "market.comp_set_t12"
        )
        return
    kpis[COMP_SET_T12_OCC_KEY] = (
        f"{occ:.1f}%" if occ is not None
        else unavailable(ReasonCode.NO_SOURCE, COMP_SET_HALF_STATED["occupancy"], "market.comp_set_t12_occupancy")
    )
    kpis[COMP_SET_T12_ADR_KEY] = (
        f"${adr:,.0f}" if adr is not None
        else unavailable(ReasonCode.NO_SOURCE, COMP_SET_HALF_STATED["adr"], "market.comp_set_t12_adr")
    )
    kpis[COMP_SET_T12_REVPAR_KEY] = (
        f"${revpar:,.0f}" if revpar is not None
        else unavailable(ReasonCode.NO_SOURCE, COMP_SET_HALF_STATED["revpar"], "market.comp_set_t12_revpar")
    )


def _penetration_rows(kpis: dict[str, Any], blend: Any) -> None:
    """MPI / ARI / RGI as the STR report states them (ratios on the blend,
    printed as index points); an index the report lacks is simply not a row —
    the comp-set refusal above already says when there is no report."""
    if blend is None:
        return
    for attr, label in PENETRATION_KEYS.items():
        ratio = _num(_attr(blend, attr))
        if ratio is not None:
            kpis[label] = f"{ratio * 100:.1f}"


#: Review 13 (nit A) — the one KPI row a refused subject trailing-twelve pair occupies.
TRAILING_12_PAIR_KEY = "Subject T-12 occupancy / ADR"
# Review 14 (important A): "not available: " + this detail must fit the KPI
# panel's two-line budget (presentation.KPI_VALUE_MAX_CHARS_SMALL, 84) — the
# previous wording was one character over, so every deal without an STR report
# printed a cut cell, pushed the text to the notes and logged an overflow.
TRAILING_12_NO_SOURCE_DETAIL = "no STR report — no stated TTM line and no monthly rows"


def trailing_12_short_history_detail(months: int, rows_on_file: int | None) -> str:
    """Review 13 (nit A): the deck's mirror of the Overview's short-history line —
    "N of M monthly STR rows carry both occupancy and ADR" (plain count when an
    older read carries no on-file count)."""
    if rows_on_file is not None and rows_on_file >= months:
        # Review 14 (nit F): the verb agrees with the on-file count, as the
        # web's trailing12ShortHistoryLabel does ("1 of 1 … row carries").
        verb = "row carries" if rows_on_file == 1 else "rows carry"
        return f"{months} of {rows_on_file} monthly STR {verb} both occupancy and ADR"
    return f"{months} monthly STR {'row' if months == 1 else 'rows'} on file"


#: Review 11 (nit E) — the label the STR reads log under when the IC deck calls them.
_MARKET_KPI_CALLER = "live export (Submarket KPIs)"

#: Review 12 (nit C) — the refusal detail for the metric a half-stated STR TTM
#: line lacks (the deck's mirror of the Overview's "… not stated on the TTM line").
TRAILING_12_HALF_STATED: dict[str, str] = {
    "occupancy": "the TTM line states no occupancy",
    "adr": "the TTM line states no ADR",
}


# ─────────────────── Wave 2/3 conditional sheets (FON-54 follow-up) ───────────────────
#
# Each helper below sources ONE conditional Excel sheet (or the PPTX scenario
# cards) from the live deal and returns ``None`` / ``[]`` when the deal has no
# data for it. The caller then omits the key, so the builder skips the sheet —
# never a fixture row, never a fabricated zero. Every helper is best-effort:
# a read failure logs at debug and omits that sheet rather than failing the
# whole export.
#
# Live source per sheet (same source the UI surface reads):
#   variance_flags      GET /analysis/{id}/variance  (Financials variance chips)
#   market_comps        GET /market/{id}/transaction-comps  (Market tab comps table)
#   comp_sales          GET /deals/{id}/comp-sales  (Comparable Sales engine)
#   named_scenarios /   scenarios table + each scenario's own run, Base pinned to
#   scenario_outputs      the canonical run (as ``compare_scenarios`` does)
#   historical_baseline GET /deals/{id}/historical-baseline  (P&L docs → baseline)
#   str_forecast        GET /deals/{id}/str-forecast  (STR_TREND history → 24-mo fcst)
#   capex_schedule      capital ``uses`` Renovation line + expense ``ffe_reserve``
#                         (+ persisted ``capex_plan.*`` overrides when set)
#   op_ratio_provenance ``_load_engine_inputs`` ``__sources__`` map (AssumptionBadge)
#   sensitivity_grid /  POST /analysis/{id}/pricing/{sensitivity,max-price,loi}
#   max_price / loi_draft  — the Pricing panel's read-only in-memory chain walk
#
# Deliberately NOT wired (no live source that avoids a fabricated value):
#   pip_displacement    the revenue engine carries the PIP spec on its INPUTS
#                       but emits no displacement-dollar output, and the
#                       Renovation Plan sheet headlines ``Y1 Displacement`` —
#                       it would print a fabricated $0. Omitted.


_SEVERITY_LABELS: dict[str, str] = {
    "critical": "CRITICAL",
    "warn": "WARN",
    "warning": "WARN",
    "info": "INFO",
}

_ACRONYMS: dict[str, str] = {
    "noi": "NOI", "adr": "ADR", "revpar": "RevPAR", "gop": "GOP",
    "fb": "F&B", "ag": "A&G", "ffe": "FF&E", "cbre": "CBRE", "t12": "T-12",
    "y1": "Y1", "usd": "USD", "pct": "%",
}


def _attr(obj: Any, key: str) -> Any:
    """Read ``key`` off a pydantic model / dataclass / dict alike."""
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key, None)


def _humanize_field(field: str) -> str:
    """``broker_adr_growth_vs_market`` → ``Broker ADR Growth vs Market``."""
    words = str(field or "").replace(".", " ").replace("_", " ").split()
    out: list[str] = []
    for w in words:
        lw = w.lower()
        if lw in _ACRONYMS:
            out.append(_ACRONYMS[lw])
        elif lw == "vs":
            out.append("vs")
        else:
            out.append(w.capitalize())
    return " ".join(out) or refuse(
        ReasonCode.NO_SOURCE,
        "variance flag carries no field path to label",
        "variance.field",
    )


def _variance_flags_from_out(
    flags: list[Any],
    diligence: dict[str, dict[str, Any]] | None = None,
    *,
    deal_id: str | None = None,
) -> list[dict[str, Any]]:
    """Map ``VarianceFlagOut`` rows onto the builder's ``variance_flags`` shape.

    Input is the ``/analysis/{id}/variance`` flag list (the same rows the
    Financials variance chips render): ``field`` / ``severity`` / ``broker`` /
    ``actual`` / ``delta_pct`` / ``note`` / ``rule_id``. Output keys match the
    fixture rows the Variance sheet reads (``flag_id`` / ``severity`` /
    ``metric`` / ``broker_value`` / ``t12_value`` / ``variance_pct`` /
    ``recommended_action``). Absent numbers are omitted, not zeroed.

    FON-54a: consolidated flags carry ``concept`` / ``concept_label`` /
    ``impact_basis`` — the Metric column prefers the business-readable
    ``concept_label`` over a humanised raw path — and the row carries the
    analyst's persisted diligence status for that concept
    (``diligence_status`` / ``diligence_note``) read from the same
    ``memo_diligence`` override the IC Memo tab writes. Absent → ``Open``.

    QA round 6 (review pass 1): every row also carries the web ``VarianceFlag``
    fields the IC Memo tab's diligence rule reads, derived exactly as
    ``useVariance.mapWorkerFlag`` derives them (``diligence_rows.map_worker_flag``,
    parity-tested): ``field`` (the raw path), ``field_label``, ``format``,
    ``concept``, ``impact_basis``, ``broker_overstates``, ``noi_impact_usd``,
    ``explanation``, ``basis_mismatch``, ``source_documents``, ``unit_note`` /
    ``source_doc_type`` / ``actual_basis`` when present, and ``raw_rows`` (the
    web-shaped raw comparisons; ``raw_fields`` stays the path list the Excel
    Variance sheet prints). ``deal_id`` is the ``document_id`` the web puts on
    ``source_documents``.
    """
    from .diligence_rows import finite_num, map_worker_flag

    diligence = diligence or {}
    out: list[dict[str, Any]] = []
    for i, f in enumerate(flags, start=1):
        sev_raw = str(_attr(f, "severity") or "info").lower()
        field = str(_attr(f, "field") or "")
        concept_label = _attr(f, "concept_label")
        # QA round 6 (review pass 1): the IC Memo tab derives the concept key,
        # the impact basis, the label, the display format, the NOI impact and
        # the explanation IN THE BROWSER (``useVariance.mapWorkerFlag``). The
        # row carries the web's own values (Python port, parity-tested) so the
        # memo's diligence section never recomputes any of them.
        web = map_worker_flag(f, i - 1, deal_id or "")
        row: dict[str, Any] = {
            "flag_id": f"VF-{i:03d}",
            "severity": _SEVERITY_LABELS.get(sev_raw, "INFO"),
            "metric": (
                str(concept_label) if concept_label else _humanize_field(field)
            ),
        }
        _set(row, "rule_id", _attr(f, "rule_id"))
        row["concept"] = web["concept"]
        row["impact_basis"] = web["impact_basis"]
        # Review pass 4 (F30): numbers come through ``finite_num`` — a NaN /
        # ±inf delta on an engine row is omitted like an absent one, never
        # written to the sheet or fed to the memo's formatters.
        _set(row, "broker_value", finite_num(_attr(f, "broker")))
        _set(row, "t12_value", finite_num(_attr(f, "actual")))
        # QA round 6 — the memo's diligence section orders flags the way the
        # IC Memo tab does (severity, then the larger absolute variance) and
        # names the statement the actual is from (FON-22); both ride along.
        _set(row, "variance_abs", finite_num(_attr(f, "delta")))
        _set(row, "actual_source", _attr(f, "actual_source"))
        _set(row, "variance_pct", finite_num(_attr(f, "delta_pct")))
        _set(row, "recommended_action", _attr(f, "note"))
        raw_fields = _attr(f, "raw_fields") or []
        raw_paths = [str(_attr(r, "field") or "") for r in raw_fields]
        raw_paths = [p for p in raw_paths if p]
        if raw_paths:
            row["raw_fields"] = raw_paths
        # The web flag's fields, under the web's names, so the memo prints the
        # tab's rows from them. ``raw_fields`` stays the path list the Variance
        # sheet prints; the web-shaped rows (with their numbers, sources and
        # exclusion reasons) ride under ``raw_rows``.
        row["field"] = web["metric"]
        row["field_label"] = web["field_label"]
        row["format"] = web["format"]
        row["broker_overstates"] = web["broker_overstates"]
        row["noi_impact_usd"] = web["noi_impact_usd"]
        row["explanation"] = web["explanation"]
        row["basis_mismatch"] = web["basis_mismatch"]
        row["source_documents"] = web["source_documents"]
        _set(row, "unit_note", web["unit_note"])
        _set(row, "source_doc_type", web["source_doc_type"])
        _set(row, "actual_basis", web["actual_basis"])
        if web["raw_fields"]:
            row["raw_rows"] = web["raw_fields"]
        # The analyst's persisted status is keyed by the web's concept — the
        # same key the IC Memo tab writes under ``memo_diligence``.
        entry = diligence.get(str(web["concept"])) or {}
        row["diligence_status"] = entry.get("status") or "Open"
        _set(row, "diligence_note", entry.get("note"))
        out.append(row)
    return out


async def _variance_flags(
    session: AsyncSession,
    deal_id: str,
    tenant_id: str,
    *,
    diligence: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Live variance flags — the deterministic broker-vs-T-12 (+ broker-vs-CBRE)
    rule pass behind ``GET /analysis/{id}/variance``. Empty until both an
    OM/broker proforma and a T-12 have been extracted on the deal.
    ``diligence`` is the normalised ``memo_diligence`` override map
    (:func:`app.memo_overrides.diligence_status`)."""
    try:
        from ..api.analysis import get_variance

        resp = await get_variance(
            deal_id=UUID(deal_id), session=session, tenant_id=UUID(tenant_id)
        )
    except Exception:  # sheet is best-effort
        logger.debug("live export: variance read failed", exc_info=True)
        return []
    return _variance_flags_from_out(list(resp.flags or []), diligence=diligence, deal_id=deal_id)


def _fmt_money_compact(value: float | None) -> str:
    """``245_000_000`` → ``$245M``; ``392_000`` → ``$392k`` (fixture style)."""
    if value is None:
        return ""
    v = float(value)
    a = abs(v)
    if a >= 1_000_000:
        s = f"{v / 1_000_000:.1f}".rstrip("0").rstrip(".")
        return f"${s}M"
    if a >= 1_000:
        return f"${v / 1_000:.0f}k"
    return f"${v:,.0f}"


def _market_comps_from_entries(entries: list[Any]) -> list[dict[str, Any]]:
    """Map ``TransactionCompEntry`` rows onto the Market Comps sheet rows.

    The sheet's columns are display strings (``price`` / ``per_key`` / ``cap``
    carry no number format), so they're rendered fixture-style; the numeric
    originals ride along under their API names for any numeric consumer.
    ``keys`` is ``None`` (blank cell) when the OM row didn't carry it — never 0.
    """
    out: list[dict[str, Any]] = []
    for c in entries:
        name = _attr(c, "name")
        if not name:
            continue
        keys = _attr(c, "keys")
        price = _num(_attr(c, "sale_price_usd"))
        per_key = _num(_attr(c, "price_per_key_usd"))
        cap = _num(_attr(c, "cap_rate_pct"))
        row: dict[str, Any] = {
            "name": str(name),
            "keys": int(keys) if keys is not None else None,
            "date": _attr(c, "sale_date") or "",
            "price": _fmt_money_compact(price),
            "per_key": _fmt_money_compact(per_key),
            "cap": f"{cap:.1f}%" if cap is not None else "",
            "buyer": _attr(c, "buyer_name") or _attr(c, "buyer_type") or "",
        }
        _set(row, "sale_price_usd", price)
        _set(row, "price_per_key_usd", per_key)
        _set(row, "cap_rate_pct", cap)
        _set(row, "market", _attr(c, "market"))
        _set(row, "seller", _attr(c, "seller"))
        _set(row, "source_document_id", _attr(c, "source_document_id"))
        out.append(row)
    return out


async def _market_comps(
    session: AsyncSession, deal_id: str, tenant_id: str
) -> list[dict[str, Any]]:
    """Live transaction comps — the OM's ``transaction_comps.<n>.*`` extraction
    rows behind ``GET /market/{id}/transaction-comps`` (the Market tab table).
    The STR/CoStar comp-set endpoint (``/market/{id}/comps``) is still a stub
    that returns ``[]``, so transaction comps are the only live comp source."""
    try:
        from ..api.market import transaction_comps

        resp = await transaction_comps(
            deal_id=UUID(deal_id), session=session, tenant_id=UUID(tenant_id)
        )
    except Exception:
        logger.debug("live export: transaction comps read failed", exc_info=True)
        return []
    return _market_comps_from_entries(list(resp.comps or []))


async def _comp_sales(
    session: AsyncSession, deal_id: str, tenant_id: str
) -> dict[str, Any] | None:
    """Live Comparable Sales set (W3.1) — the same in-memory engine run behind
    ``GET /deals/{id}/comp-sales`` (analyst exclude-list applied). ``None``
    when the deal's OM carries no comp table."""
    try:
        from ..api.deals import _load_subject_market_and_chain
        from ..services.engine_runner import _build_comp_sales_set

        market, chain = await _load_subject_market_and_chain(
            session, deal_id=UUID(deal_id), tenant_id=UUID(tenant_id)
        )
        comp_set = await _build_comp_sales_set(
            session,
            deal_id=deal_id,
            tenant_id=tenant_id,
            subject_market=market,
            subject_chain_scale=chain,
        )
    except Exception:
        logger.debug("live export: comp sales read failed", exc_info=True)
        return None
    if not hasattr(comp_set, "model_dump"):
        return None
    data = comp_set.model_dump(mode="json")
    if not data.get("transactions"):
        return None
    return data


def _scenario_kpis(engines: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Named-Scenarios KPI row from one run's engine envelopes.

    Year-1 NOI is the first projected year's ``noi`` (Cash NOI, after the
    FF&E reserve). Stabilized NOI is the stabilized year's Cash NOI off the
    expense engine's published block (``expense.stabilization``, FON-41 /
    FON-59 #3; after the FF&E reserve per FON-82) — the same figure the
    Overview, IC memo and Scenario Analysis print. A run with no block
    carries no stabilized KPI (a reasoned dash), never another year's NOI.
    """
    returns = _outputs(engines, "returns")
    expense = _outputs(engines, "expense")
    debt = _outputs(engines, "debt")
    kpis: dict[str, Any] = {}
    _set(kpis, "levered_irr", _num(returns.get("levered_irr")))
    _set(kpis, "equity_multiple", _num(returns.get("equity_multiple")))
    years = expense.get("years") if isinstance(expense.get("years"), list) else []
    by_year: dict[int, dict[str, Any]] = {}
    for y in years:
        if isinstance(y, dict) and y.get("year") is not None:
            try:
                by_year[int(y["year"])] = y
            except (TypeError, ValueError):
                continue
    if by_year:
        _set(kpis, "year1_noi_usd", _num(by_year[min(by_year)].get("noi")))
    stab = expense.get("stabilization")
    if isinstance(stab, dict):
        _set(kpis, "stabilized_noi_usd", _num(stab.get("stabilized_cash_noi")))
    _set(kpis, "exit_cap_pct", _num(returns.get("exit_cap_rate")))
    _set(kpis, "year1_dscr", _num(debt.get("year_one_dscr")))
    return kpis


def _scenario_output_row(
    name: str, engines: dict[str, dict[str, Any]], *, is_base: bool
) -> dict[str, Any]:
    """PPTX scenario card (``scenario_outputs`` row) from one run's returns."""
    returns = _outputs(engines, "returns")
    row: dict[str, Any] = {"name": name}
    _set(row, "irr", _num(returns.get("levered_irr")))
    _set(row, "unlevered_irr", _num(returns.get("unlevered_irr")))
    _set(row, "multiple", _num(returns.get("equity_multiple")))
    _set(row, "avg_coc", _num(returns.get("avg_coc")))
    _set(row, "exit_value_usd", _num(returns.get("gross_sale_price")))
    if is_base:
        row["base"] = True
    return row


async def _scenarios(
    session: AsyncSession,
    deal_id: str,
    tenant_id: str,
    canonical: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """``(named_scenarios, scenario_outputs, scenarios_not_run)`` from the
    deal's saved scenarios.

    Read-only reuse of the ``compare_scenarios`` read path: each scenario's
    column is its OWN run (``scenarios.last_run_id``), and the Base column is
    pinned to the deal's canonical run (``get_canonical_run_id``) — never the
    base scenario's possibly-stale ``last_run_id``. Scenarios that have never
    been run are skipped (an export never triggers an engine run) and NAMED in
    the third element (QA round 6: the deck says which saved scenarios are
    missing instead of a "3-Scenario" title over one card). When the deal
    predates base-scenario rows, the canonical snapshot itself is the Base Case.
    """
    named: list[dict[str, Any]] = []
    outputs: list[dict[str, Any]] = []
    not_run: list[str] = []
    try:
        from ..services.engine_runner import (
            ENGINE_NAMES,
            get_canonical_run_id,
            get_run_status,
        )
    except Exception:
        logger.debug("live export: engine_runner import failed", exc_info=True)
        return named, outputs, not_run

    try:
        rows = (
            await session.execute(
                text(
                    # tenant-scope predicate required by tenant_middleware
                    """
                    SELECT id, name, description, is_base, last_run_id
                      FROM scenarios
                     WHERE deal_id = :deal AND tenant_id = :tenant
                     ORDER BY is_base DESC, created_at ASC
                    """
                ),
                {"deal": deal_id, "tenant": tenant_id},
            )
        ).fetchall()
    except Exception:  # scenarios table absent on old DBs
        logger.debug("live export: scenarios read failed", exc_info=True)
        rows = []

    canonical_run: str | None = None
    try:
        canonical_run = await get_canonical_run_id(
            session, deal_id=deal_id, tenant_id=tenant_id
        )
    except Exception:
        canonical_run = None

    seen_base = False
    for r in rows:
        m = r._mapping
        is_base = bool(m.get("is_base"))
        last_run = str(m["last_run_id"]) if m.get("last_run_id") else None
        run_id = (canonical_run or last_run) if is_base else last_run
        if run_id is None:
            name = m.get("name")
            if isinstance(name, str) and name.strip():
                not_run.append(name.strip())
            continue
        try:
            run_rows = await get_run_status(
                session, deal_id=deal_id, run_id=run_id, tenant_id=tenant_id
            )
        except Exception:
            continue
        engines = {
            e["engine"]: e for e in run_rows if e.get("engine") in ENGINE_NAMES
        }
        kpis = _scenario_kpis(engines)
        if not kpis:
            continue
        entry: dict[str, Any] = {
            "name": str(
                m.get("name")
                or refuse(
                    ReasonCode.NO_SOURCE,
                    "saved scenario has no name",
                    "scenario.name",
                )
            ),
            "is_base": is_base,
            "kpis": kpis,
        }
        _set(entry, "description", m.get("description"))
        named.append(entry)
        if is_base:
            seen_base = True
        out_row = _scenario_output_row(entry["name"], engines, is_base=is_base)
        if "irr" in out_row:
            outputs.append(out_row)

    if not seen_base and _outputs(canonical, "returns"):
        kpis = _scenario_kpis(canonical)
        if kpis:
            named.insert(0, {"name": "Base Case", "is_base": True, "kpis": kpis})
            out_row = _scenario_output_row("Base Case", canonical, is_base=True)
            if "irr" in out_row:
                outputs.insert(0, out_row)
    return named, outputs, not_run


async def _historical_baseline(
    session: AsyncSession, deal_id: str, tenant_id: str
) -> dict[str, Any] | None:
    """Live 5-year historical baseline + YoY walk — the engine behind
    ``GET /deals/{id}/historical-baseline`` (extracted T12/PNL docs with a
    fiscal year). ``None`` when coverage is zero. The walk keeps only rows with
    a computable YoY % (first-year / zero-prior rows carry none)."""
    try:
        from ..engines.historical_baseline import (
            baseline_to_dict,
            build_historical_baseline,
            walk_to_list,
            walk_yoy,
        )

        baseline = await build_historical_baseline(
            session, deal_id=deal_id, tenant_id=tenant_id
        )
    except Exception:
        logger.debug("live export: historical baseline read failed", exc_info=True)
        return None
    if not baseline.years or float(baseline.coverage_pct or 0) <= 0:
        return None
    data = baseline_to_dict(baseline)
    data["walk"] = [
        d for d in walk_to_list(walk_yoy(baseline)) if d.get("yoy_pct") is not None
    ]
    return data


async def _str_forecast(
    session: AsyncSession, deal_id: str, tenant_id: str
) -> dict[str, Any] | None:
    """Live STR forward forecast (W3.3) — ``GET /deals/{id}/str-forecast``:
    the deal's STR_TREND history through the forecast engine with the default
    downside / base / upside scenarios. ``None`` with no STR history on file."""
    try:
        from ..engines.str_forecast import build_str_forecast
        from ..services.str_forecast_loader import load_str_history_for_deal

        history = await load_str_history_for_deal(
            session, deal_id=deal_id, tenant_id=tenant_id
        )
        if not history:
            return None
        forecast = build_str_forecast(deal_id=deal_id, historical_months=history)
    except Exception:
        logger.debug("live export: STR forecast read failed", exc_info=True)
        return None
    data = forecast.model_dump(mode="json")
    if not data.get("historical_months"):
        return None
    return data


async def _engine_base_inputs(
    session: AsyncSession, deal_id: str, tenant_id: str
) -> dict[str, Any]:
    """The resolved assumption set (+ ``__sources__`` provenance map and the
    routed ``capex_plan_overrides``) — ``engine_runner._load_engine_inputs``,
    the same read the ``assumption_sources`` endpoint does. ``{}`` on failure."""
    try:
        from ..services.engine_runner import _load_engine_inputs

        base = await _load_engine_inputs(session, deal_id, tenant_id=tenant_id)
    except Exception:
        logger.debug("live export: engine inputs read failed", exc_info=True)
        return {}
    return base if isinstance(base, dict) else {}


def _build_capex_schedule(
    *,
    capital: dict[str, Any],
    expense: dict[str, Any],
    revenue: dict[str, Any],
    returns: dict[str, Any],
    keys: int | None,
    capex_overrides: Any,
) -> list[dict[str, Any]] | None:
    """Capital Plan (3-bucket) rows from LIVE outputs — no default plan.

    * **PIP** — the capital engine's Renovation ``uses`` line. The model books
      it as a closing-day cost, so it lands in Year 1 unless a persisted
      ``capex_plan.pip.timing_pct_by_year`` phases it; an explicit
      ``capex_plan.pip.total_usd`` override wins over the line.
    * **Non-PIP FF&E** — the expense engine's per-year ``ffe_reserve`` (what
      the Operating Proforma actually deducts). When the analyst persisted a
      ``capex_plan.non_pip`` plan (% of revenue / per-key floor), that plan's
      ``max(pct x revenue, floor x keys)`` is used instead — the CapexPlanPanel
      formula with the analyst's own inputs.
    * **ROI** — persisted ``capex_plan.roi_projects`` through the shared pure
      :func:`app.engines.capex_plan.build_capex_schedule` helper; zero otherwise.

    Returns ``None`` when every bucket is zero, so a deal with no renovation,
    no FF&E reserve and no plan gets no sheet (never a table of zeros).
    """
    rev_years = revenue.get("years") if isinstance(revenue.get("years"), list) else []
    exp_years = expense.get("years") if isinstance(expense.get("years"), list) else []
    hold = int(_num(returns.get("hold_years")) or 0) or len(rev_years)
    if hold <= 0:
        return None

    revenue_by_year = [_num(y.get("total_revenue")) for y in rev_years if isinstance(y, dict)]
    ffe_by_year: dict[int, float | None] = {}
    for y in exp_years:
        if isinstance(y, dict) and y.get("year") is not None:
            try:
                ffe_by_year[int(y["year"])] = _num(y.get("ffe_reserve"))
            except (TypeError, ValueError):
                continue

    ovr = capex_overrides if isinstance(capex_overrides, dict) else {}
    pip_ovr = ovr.get("pip") if isinstance(ovr.get("pip"), dict) else {}
    non_pip_ovr = ovr.get("non_pip") if isinstance(ovr.get("non_pip"), dict) else {}
    roi_ovr = ovr.get("roi_projects") if isinstance(ovr.get("roi_projects"), list) else []

    pip_total = _num(pip_ovr.get("total_usd"))
    if pip_total is None:
        uses = capital.get("uses") if isinstance(capital.get("uses"), list) else []
        pip_total = _use_amount(uses, "renovation", "pip")
    timing_raw = pip_ovr.get("timing_pct_by_year")
    timing: list[float] = [1.0]
    if isinstance(timing_raw, list) and timing_raw:
        parsed = [_num(t) for t in timing_raw]
        if all(t is not None for t in parsed):
            timing = [float(t) for t in parsed]  # type: ignore[arg-type]

    # Non-PIP plan (analyst-persisted) — schema defaults fill any field the
    # override map didn't carry, exactly as the engine would construct it.
    plan_non_pip: Any = None
    if non_pip_ovr:
        try:
            from fondok_schemas.underwriting import NonPIPCapex

            plan_non_pip = NonPIPCapex(
                **{k: v for k, v in non_pip_ovr.items() if k in NonPIPCapex.model_fields}
            )
        except Exception:  # malformed override → fall back to ffe_reserve
            plan_non_pip = None

    # ROI bucket via the shared pure helper (PIP / non-PIP zeroed here — they
    # are sourced above).
    roi_rows: dict[int, Any] = {}
    if roi_ovr:
        try:
            from fondok_schemas.underwriting import CapexPlan, NonPIPCapex, ROICapex

            from ..engines.capex_plan import build_capex_schedule

            projects = [
                ROICapex(**{k: v for k, v in p.items() if k in ROICapex.model_fields})
                for p in roi_ovr
                if isinstance(p, dict)
            ]
            plan = CapexPlan(
                pip=None,
                non_pip=NonPIPCapex(annual_pct_of_revenue=0.0, minimum_per_key_per_year=0.0),
                roi_projects=projects,
            )
            roi_rows = {
                r.year: r
                for r in build_capex_schedule(
                    plan, hold_years=hold, revenue_by_year=[0.0] * hold, room_count=0
                )
            }
        except Exception:
            logger.debug("live export: ROI capex plan build failed", exc_info=True)
            roi_rows = {}

    schedule: list[dict[str, Any]] = []
    any_nonzero = False
    for y in range(1, hold + 1):
        share = timing[y - 1] if y - 1 < len(timing) else 0.0
        # No renovation line on the run → the PIP bucket is genuinely zero
        # (the capital engine drops zero-value uses), not unknown.
        pip_usd = (pip_total if pip_total is not None else 0.0) * share
        rev_y = revenue_by_year[y - 1] if y - 1 < len(revenue_by_year) else None
        non_pip: float | None
        if plan_non_pip is not None:
            # The analyst's plan formula needs the year's revenue; without
            # it the bucket is unknown, not zero.
            non_pip = (
                None
                if rev_y is None
                else max(
                    max(0.0, rev_y) * float(plan_non_pip.annual_pct_of_revenue),
                    max(0, keys or 0) * float(plan_non_pip.minimum_per_key_per_year),
                )
            )
        else:
            non_pip = ffe_by_year.get(y)
        roi = roi_rows.get(y)
        # No ROI projects persisted → the ROI bucket is genuinely zero.
        roi_inv = float(roi.roi_investment_usd) if roi is not None else 0.0
        roi_lift = float(roi.roi_noi_lift_usd) if roi is not None else 0.0
        total = _sum_strict(pip_usd, non_pip, roi_inv)
        if (total is not None and total > 0) or roi_lift > 0:
            any_nonzero = True
        schedule.append(
            {
                "year": y,
                "pip_usd": pip_usd,
                "non_pip_usd": non_pip,
                "roi_investment_usd": roi_inv,
                "roi_noi_lift_usd": roi_lift,
                "total_capex_usd": total,
            }
        )
    return schedule if any_nonzero else None


# Op-ratio keys the engine loader resolves (``base['overrides']`` for the
# per-line ratios, top-level for mgmt fee / FF&E) — both the ``pnl_benchmark``
# and ``portfolio_pnl`` maps in engine_runner land on these names.
_OP_RATIO_CATALOG: tuple[tuple[str, str], ...] = (
    ("rooms_dept_pct", "Rooms Dept Exp %"),
    ("fb_dept_pct", "F&B Dept Exp %"),
    ("other_dept_pct", "Other Dept Exp %"),
    ("other_ops_dept_pct", "Other Ops Dept Exp %"),
    ("admin_pct", "A&G %"),
    ("undistributed_pct_revenue", "Undistributed %"),
    ("sales_marketing_pct", "Sales & Marketing %"),
    ("sales_pct", "Sales %"),
    ("marketing_pct", "Marketing %"),
    ("prop_ops_pct", "Property Ops & Maintenance %"),
    ("utilities_pct", "Utilities %"),
    ("fixed_pct_revenue", "Fixed Charges %"),
    ("property_taxes_pct", "Property Tax %"),
    ("property_tax_pct", "Property Tax %"),
    ("insurance_pct", "Insurance %"),
    ("mgmt_fee_pct", "Management Fee %"),
    ("ffe_reserve_pct", "FF&E Reserve %"),
    ("gop_margin", "GOP Margin"),
    ("noi_margin", "NOI Margin"),
)


def _build_op_ratio_provenance(
    base: dict[str, Any], expense: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Op-Ratio Provenance rows from the loader's ``__sources__`` map.

    One line per catalog ratio that the loader resolved AND tagged with a
    source (``t12_actual`` / ``portfolio_pnl`` / ``cbre_horizons`` /
    ``pnl_benchmark`` / ``analyst_override`` / ``seed``). Untagged values are
    skipped rather than guessed.

    B2 — ALWAYS emitted for a modelled deal. When every resolved ratio is a
    hotel-type seed the block says so in words (``note``) instead of being
    omitted: a reader must learn that the operating ratios are defaults, not
    be left to infer it from a missing sheet.
    """
    sources = base.get("__sources__") if isinstance(base.get("__sources__"), dict) else {}
    overrides = base.get("overrides") if isinstance(base.get("overrides"), dict) else {}
    lines: list[dict[str, Any]] = []
    non_seed = False
    for key, label in _OP_RATIO_CATALOG:
        value = _num(overrides.get(key)) if key in overrides else _num(base.get(key))
        if value is None or key not in sources:
            continue
        source = str(sources[key] or "seed")
        if source != "seed":
            non_seed = True
        lines.append({"field": label, "value": value, "source": source, "document_id": None})
    out: dict[str, Any] = {"lines": lines, "all_seed": bool(lines) and not non_seed}
    # B3 — the Year-1 expense lines the T-12 does not carry, synthesized at a
    # ratio, each with its provenance (``seed`` = hotel-type default) and the
    # reason ("no T-12 line for <name>; hotel-type default <ratio> …").
    synthesized = [
        {
            "field": str(s.get("label") or s.get("line")),
            "line": s.get("line"),
            "value": _num(s.get("value")),
            "ratio": _num(s.get("ratio")),
            "source": str(s.get("source") or "seed"),
            "reason": str(s.get("reason") or ""),
        }
        for s in ((expense or {}).get("synthesized_lines") or [])
        if isinstance(s, dict)
    ]
    if synthesized:
        out["synthesized_lines"] = synthesized
    if not lines:
        reason = "no operating ratio resolved with a source on this deal's run"
        refuse(ReasonCode.ENGINE_SKIPPED, reason, "op_ratio.lines")
        out["note"] = reason
    elif not non_seed:
        out["note"] = OP_RATIO_ALL_SEED_NOTE
    return out


#: A9 — the segment model's fields, in the order the exports name them.
_SEGMENT_ORDER: tuple[str, ...] = (
    "transient_bar", "transient_ota", "corporate", "group", "contract",
)
_SEGMENT_FIELD_LABELS: dict[str, str] = {
    "mix_pct": "mix",
    "adr": "ADR",
    "channel_cost_pct": "channel cost",
}
SEGMENT_PLATFORM_DEFAULT_BADGE = "Platform default — no segmentation data on file"


def _build_segment_provenance(base: dict[str, Any]) -> dict[str, Any] | None:
    """A9 — which revenue-segment figures the deal's STR Segmentation report
    states and which a platform default filled, from the loader's
    ``__sources__`` (``segments.<name>.<field>``). ``None`` when the run has
    no segment model. ``note`` is the sentence the Revenue Mix sheet and the
    memo print under the table whenever any figure is a platform default."""
    sources = base.get("__sources__") if isinstance(base.get("__sources__"), dict) else {}
    defaults: list[str] = []
    grounded: list[str] = []
    for seg in _SEGMENT_ORDER:
        for field, label in _SEGMENT_FIELD_LABELS.items():
            src = sources.get(f"segments.{seg}.{field}")
            if src is None:
                continue
            name = f"{seg.replace('_', ' ')} {label}"
            if src in ("platform_default_segmentation", "str_segmentation_default"):
                defaults.append(name)
            elif src == "str_segmentation":
                grounded.append(name)
    if not defaults and not grounded:
        return None
    out: dict[str, Any] = {
        "platform_default_fields": defaults,
        "str_segmentation_fields": grounded,
        "note": None,
    }
    if defaults:
        out["note"] = f"{SEGMENT_PLATFORM_DEFAULT_BADGE}: " + ", ".join(defaults) + "."
    return out


async def _pricing_sheets(
    session: AsyncSession,
    deal_id: str,
    tenant_id: str,
    *,
    rooms: int | None,
) -> tuple[
    dict[str, Any] | None, dict[str, Any] | None, str | None, str | None, str | None
]:
    """``(sensitivity_grid, max_price, pricing_unavailable, grid_unavailable,
    max_price_unavailable)`` — the Pricing panel's math, solved ONLY against
    the deal's own targets.

    ``max_price_unavailable`` is the stated reason a deal WITH a target has no
    max-price solve: today, a dated equity draw schedule (the deal cannot be
    re-priced; see ``engines.price_sizing``). The IRR grid does not flex the
    price, so it still prints.

    Targets come from :func:`app.api.analysis._deal_return_targets` — the
    same Investment Profile read the in-app ``/pricing/*`` routes resolve
    through before they refuse. With neither hurdle set the grid and the
    solve are skipped and ``unavailable_reason`` carries the canonical
    sentence (:data:`PRICING_NO_TARGET_NOTE`); there is no default hurdle
    (FON-68 / A3). The grid additionally needs the levered-IRR hurdle (its
    breakeven sweep is against it) — with only an equity-multiple target
    ``max_price`` solves the EM constraint alone and ``grid_unavailable``
    carries :data:`IRR_GRID_NO_TARGET_NOTE` so every export states why the
    grid is missing instead of dropping it.

    The LOI is never shipped in an LP-facing export: its parties / EMD / DD
    terms are template placeholders, not deal data.
    """
    try:
        from ..api.analysis import _build_priced_input_for_deal, _deal_return_targets
        from ..engines.price_sizing import PriceResizeUnavailableError
        from ..engines.price_solver import solve_max_price
        from ..engines.pricing_sensitivity import run_sensitivity_grid

        target_irr, target_em = await _deal_return_targets(
            session, deal_id=UUID(deal_id), tenant_id=UUID(tenant_id)
        )
    except Exception:
        logger.debug("live export: return-target read failed", exc_info=True)
        return None, None, "Pricing to target not available: the deal's return targets could not be read", None, None

    if target_irr is None and target_em is None:
        refuse(
            ReasonCode.AWAITING_ANALYST,
            "no return target set on this deal",
            "pricing.return_target",
        )
        return None, None, PRICING_NO_TARGET_NOTE, None, None

    try:
        base_input, sizing = await _build_priced_input_for_deal(
            session, deal_id=UUID(deal_id), tenant_id=UUID(tenant_id)
        )
    except Exception:
        logger.debug("live export: pricing base input failed", exc_info=True)
        return None, None, "Pricing to target not available: the engine chain could not be built for this deal", None, None

    grid_d: dict[str, Any] | None = None
    grid_unavailable: str | None = None
    if target_irr is None:
        refuse(
            ReasonCode.AWAITING_ANALYST,
            "no IRR target set on this deal — the sensitivity grid needs one",
            "pricing.target_irr",
        )
        grid_unavailable = IRR_GRID_NO_TARGET_NOTE
    else:
        # Every way the grid can be missing states its own reason — never
        # the no-target sentence for a deal that HAS an IRR target.
        try:
            grid = run_sensitivity_grid(base_input, target_irr=target_irr)
            grid_d = asdict(grid)
            grid_d["target_irr"] = target_irr
            if not grid_d.get("cells"):
                grid_d = None
                grid_unavailable = IRR_GRID_NO_CELLS_NOTE
        except Exception as exc:
            logger.debug("live export: sensitivity grid failed", exc_info=True)
            grid_d = None
            # Exception type only — the message may quote deal data.
            grid_unavailable = IRR_GRID_ENGINE_ERROR_NOTE.format(error=type(exc).__name__)
        if grid_unavailable:
            refuse(ReasonCode.ENGINE_SKIPPED, grid_unavailable, "pricing.sensitivity_grid")

    mp_d: dict[str, Any] | None = None
    mp_unavailable: str | None = None
    try:
        mpr = solve_max_price(
            base_input,
            sizing=sizing,
            target_irr=target_irr,
            target_em=target_em,
            rooms=rooms,
        )
        mp_d = asdict(mpr)
        # The solver reports 0.0 per key when it has no room count; the
        # export states "not available" for that instead.
        if rooms is None or rooms <= 0:
            mp_d["final_price_per_key"] = None
        if mp_d.get("max_price") is None:
            mp_d["final_price_per_key"] = None
    except PriceResizeUnavailableError as exc:
        mp_d = None
        mp_unavailable = str(exc)
        refuse(ReasonCode.ENGINE_SKIPPED, mp_unavailable, "pricing.max_price")
    except Exception:
        logger.debug("live export: max-price solve failed", exc_info=True)
        mp_d = None

    return grid_d, mp_d, None, grid_unavailable, mp_unavailable


def _partnership_unavailable(snapshot: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """B5 — when the canonical run's partnership row has the
    ``not_applicable`` status (the deal carries no complete partnership
    terms), its reason code and the engine's own sentence, so the Partnership
    sheet states it instead of an "engine skipped". ``None`` otherwise."""
    row = snapshot.get("partnership")
    if not isinstance(row, dict) or row.get("status") != "not_applicable":
        return None
    record = row.get("not_applicable") if isinstance(row.get("not_applicable"), dict) else {}
    message = str(record.get("message") or "").strip() or "no partnership terms on this deal"
    code = coerce_reason(record.get("reason"), ReasonCode.NOT_APPLICABLE)
    refuse(code, message, "partnership")
    return {"code": code.value, "reason": message}


def _build_sensitivity_engine(snapshot: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The persisted ``sensitivity`` engine output for the deck heat-map.

    The row is the canonical run's ``engine_outputs`` envelope. A complete
    row with cells passes through as-is (``row_variable`` / ``col_variable``
    / ``metric`` / ``rows`` / ``cols`` / ``cells`` / ``matrices``). Anything
    else — no row, a failed or still-running row, an empty grid — yields
    ``{"unavailable_reason": ...}`` and records a typed refusal, so the slide
    reads "Sensitivity analysis not available: <reason>" (A1).
    """
    row = snapshot.get("sensitivity")
    if not isinstance(row, dict):
        reason = "the sensitivity engine has not run on this deal's canonical run"
        refuse(ReasonCode.ENGINE_SKIPPED, reason, "sensitivity")
        return {"unavailable_reason": reason}
    status = str(row.get("status") or "")
    if status != "complete":
        err = str(row.get("error") or "").strip()
        reason = f"the sensitivity engine run is {status or 'incomplete'}"
        if err:
            reason += f" — {err}"
        refuse(ReasonCode.ENGINE_SKIPPED, reason, "sensitivity")
        return {"unavailable_reason": reason}
    out = row.get("outputs")
    cells = out.get("cells") if isinstance(out, dict) else None
    if not isinstance(cells, list) or not cells:
        reason = "the sensitivity engine output carries no grid cells"
        refuse(ReasonCode.ENGINE_SKIPPED, reason, "sensitivity")
        return {"unavailable_reason": reason}
    assert isinstance(out, dict)
    block: dict[str, Any] = {
        "row_variable": out.get("row_variable"),
        "col_variable": out.get("col_variable"),
        "metric": out.get("metric"),
        "rows": [_num(v) for v in (out.get("rows") or [])],
        "cols": [_num(v) for v in (out.get("cols") or [])],
        "cells": [
            {
                "row_value": _num(c.get("row_value")),
                "col_value": _num(c.get("col_value")),
                "value": _num(c.get("value")),
                "is_base": bool(c.get("is_base")),
            }
            for c in cells
            if isinstance(c, dict)
        ],
    }
    matrices = out.get("matrices")
    if isinstance(matrices, list) and matrices:
        block["matrices"] = matrices
    return block


# ─────────────────────────── public entrypoint ───────────────────────────


async def load_live_payload(
    session: AsyncSession, deal_id: str, tenant_id: str
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Return ``(deal, model, memo)`` for a live deal in the builder shape.

    Degrades gracefully: a deal with no completed engine run yields empty engine
    blocks (builders render ``—`` / empty sections); a deal with no cached memo
    yields a header-only memo. Never raises for missing data.

    Phase 4.2: the assembly runs inside a refusal collector, so every dash this
    module writes is recorded as a typed :class:`Refusal` and the distinct set
    is published on ``model["refusals"]``. Purely additive — the ``deal`` /
    ``model`` / ``memo`` values themselves are unchanged.
    """
    with collect_refusals() as log:
        deal, model, memo = await _assemble_live_payload(session, deal_id, tenant_id)
    model["refusals"] = dedupe(log)
    return deal, model, memo


async def _assemble_live_payload(
    session: AsyncSession, deal_id: str, tenant_id: str
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """The assembly itself — see :func:`load_live_payload`, which wraps it."""
    from ..api.health import build_info
    from ..api.market import _extracted_property_meta
    from ..services.engine_runner import get_canonical_run_id, get_run_scoped_outputs

    row = await _deal_row(session, deal_id, tenant_id)
    deal_name = str((row or {}).get("name") or "")
    city = (row or {}).get("city")
    brand = (row or {}).get("brand")
    service = (row or {}).get("service")
    deal_stage = (row or {}).get("deal_stage") or (row or {}).get("status")
    ai_confidence = _num((row or {}).get("ai_confidence"))
    deal_state = (row or {}).get("state")
    keys_val = (row or {}).get("keys")
    try:
        keys = int(keys_val) if keys_val is not None else None
    except (TypeError, ValueError):
        keys = None

    # field_overrides blob (memo_* verdict/thesis/highlights/risks live here).
    raw_ovr = (row or {}).get("field_overrides")
    if isinstance(raw_ovr, str):
        try:
            overrides = json.loads(raw_ovr)
        except json.JSONDecodeError:
            overrides = {}
    elif isinstance(raw_ovr, dict):
        overrides = raw_ovr
    else:
        overrides = {}

    # Extracted subject-property name (OM-first) — the hotel's real name, used as
    # the export title; distinct from the project name (deal_name).
    property_name: str | None = None
    year_built: Any = None
    try:
        meta = await _extracted_property_meta(
            session, deal_id=UUID(deal_id), tenant_id=UUID(tenant_id)
        )
        property_name = meta.get("name")
        year_built = meta.get("year_built")
    except Exception:  # property meta is best-effort
        logger.debug("live export: property meta read failed", exc_info=True)

    # Canonical-run engine snapshot ({engine: {"outputs": {...}}}).
    snapshot = await get_run_scoped_outputs(
        session, deal_id=deal_id, tenant_id=tenant_id
    )
    revenue = _outputs(snapshot, "revenue")
    expense = _outputs(snapshot, "expense")
    capital = _outputs(snapshot, "capital")
    debt = _outputs(snapshot, "debt")
    returns = _outputs(snapshot, "returns")
    partnership = _outputs(snapshot, "partnership")
    partnership_inputs = _inputs(snapshot, "partnership")

    proforma, cash_flow_engine, noi_y1 = _build_proforma_and_cf(revenue, expense, debt)

    # Sam QA 2026-11-27 — the cover's "Model Version" is the worker build that
    # produced the workbook (the same ``build_sha`` ``/health`` reports:
    # RAILWAY_GIT_COMMIT_SHA, else FONDOK_BUILD_SHA, else null) plus the
    # canonical run the figures came from. Absent (never ``null``) when no SHA
    # is set — the cover then says "not available" rather than a placeholder.
    model: dict[str, Any] = {
        "deal_id": deal_id,
        "deal_name": deal_name,
    }
    _set(model, "build_sha", build_info()["build_sha"])
    try:
        canonical_run_id = await get_canonical_run_id(
            session, deal_id=deal_id, tenant_id=tenant_id
        )
    except Exception:  # the run id is a label; never block the export
        logger.debug("live export: canonical run id read failed", exc_info=True)
        canonical_run_id = None
    if canonical_run_id:
        model["run_id"] = str(canonical_run_id)
    if keys is not None:
        model["keys"] = keys
    if brand:
        model["brand"] = brand
    if city:
        model["location"] = city

    t12_months = expense.get("t12_months_before_close")
    # FON-82 — the stabilized-year block (after-reserve Stabilized NOI) and the
    # Year-1 Cash NOI feed both yields on cost; the entry cap is on the
    # before-reserve entry NOI (FON-122: undisplaced, unclosed Year 1).
    stabilization = _build_stabilization(expense)
    investment = _build_investment(
        capital,
        keys,
        noi_y1,
        (revenue.get("closed_months") or 0) > 0,
        _num(expense.get("run_rate_noi_at_entry")),
        expense.get("t12_period_end") if isinstance(expense.get("t12_period_end"), str) else None,
        int(t12_months) if isinstance(t12_months, (int, float)) and not isinstance(t12_months, bool) else None,
        cash_noi_y1=_year_one_cash_noi(expense),
        stabilized_cash_noi=stabilization.get("stabilized_cash_noi_usd"),
        t12_ebitda=_num(expense.get("t12_ebitda")),
        run_rate_basis=expense.get("run_rate_noi_basis") if isinstance(expense.get("run_rate_noi_basis"), str) else None,
        entry_noi_disclosures=expense.get("entry_noi_disclosures")
        if isinstance(expense.get("entry_noi_disclosures"), list) else None,
        t12_noi_disclosure=expense.get("t12_noi_disclosure")
        if isinstance(expense.get("t12_noi_disclosure"), str) else None,
    )
    if investment:
        model["investment_engine"] = investment
    if stabilization:
        model["stabilization"] = stabilization
    if proforma:
        model["p_and_l_engine_proforma"] = proforma
    # FON-121 — every export names each model year's span (twelve months
    # from the close); absent without a close date.
    spans = revenue.get("projection_deal_years") if isinstance(revenue, dict) else None
    if isinstance(spans, list) and spans:
        model["deal_years"] = spans
    debt_block = _build_debt(debt, capital)
    if debt_block:
        model["debt_engine"] = debt_block
    refi_block = _build_refi(debt)
    if refi_block:
        model["refi_engine"] = refi_block
    returns_block = _build_returns(returns)
    if returns_block:
        model["returns_engine"] = returns_block
    # QA round 6 — the Year-1 topline the memo narrative is drafted from.
    revenue_block = _build_revenue_headline(revenue)
    if revenue_block:
        model["revenue_engine"] = revenue_block
    if cash_flow_engine:
        model["cash_flow_engine"] = cash_flow_engine
    partnership_block = _build_partnership(partnership, partnership_inputs)
    if partnership_block:
        model["partnership_engine"] = partnership_block
    else:
        unavailable = _partnership_unavailable(snapshot)
        if unavailable:
            model["partnership_unavailable"] = unavailable

    # A1 — the IC deck's heat-map reads the sensitivity ENGINE's persisted
    # output for this run, or states why there is none. Never synthesized.
    model["sensitivity_engine"] = _build_sensitivity_engine(snapshot)

    sources, uses = _build_sources_uses(capital)
    if sources:
        model["sources"] = sources
    if uses:
        model["uses"] = uses

    segments = _build_segments_by_year(revenue)
    if segments:
        model["segments_by_year"] = segments

    kpi_notes: dict[str, str] = {}
    trailing_12: dict[str, Any] = {}
    model["market"] = {
        "kpis": await _market_kpis(
            session, deal_id, tenant_id, city=city, notes=kpi_notes, trailing_pair=trailing_12
        ),
        # Review 13 (nit B): the full basis sentence for the slide notes.
        "kpi_notes": kpi_notes,
    }
    if trailing_12:
        model["trailing_12"] = trailing_12

    # ── Wave 2/3 conditional sheets + PPTX scenario cards. Each key is set
    # ── only when the live deal has data for it (see the helper block above);
    # ── the builders skip absent sheets. The modeled sheets (scenarios, capex,
    # ── pricing) additionally require a completed run so they stay consistent
    # ── with the Returns / Proforma sheets exported from the same snapshot.
    # FON-54a: the Variance sheet reads the analyst's persisted diligence
    # status from the same ``memo_diligence`` override the IC Memo tab
    # writes — one source of truth, no export-side copy.
    from ..memo_overrides import diligence_status

    variance_flags = await _variance_flags(
        session, deal_id, tenant_id, diligence=diligence_status(overrides)
    )
    if variance_flags:
        model["variance_flags"] = variance_flags

    market_comps = await _market_comps(session, deal_id, tenant_id)
    if market_comps:
        model["market_comps"] = market_comps

    comp_sales = await _comp_sales(session, deal_id, tenant_id)
    if comp_sales:
        model["comp_sales"] = comp_sales

    historical = await _historical_baseline(session, deal_id, tenant_id)
    if historical:
        model["historical_baseline"] = historical

    str_forecast = await _str_forecast(session, deal_id, tenant_id)
    if str_forecast:
        model["str_forecast"] = str_forecast

    if returns:
        named_scenarios, scenario_outputs, scenarios_not_run = await _scenarios(
            session, deal_id, tenant_id, snapshot
        )
        if named_scenarios:
            model["named_scenarios"] = named_scenarios
        if scenario_outputs:
            model["scenario_outputs"] = scenario_outputs
        # QA round 6 (Sam): the deck said "3-Scenario Analysis" over one card.
        # The saved scenarios that have never been run are named, so the slide
        # can say which ones are missing instead of claiming a count.
        if scenarios_not_run:
            model["scenarios_not_run"] = scenarios_not_run

        engine_base = await _engine_base_inputs(session, deal_id, tenant_id)
        capex = _build_capex_schedule(
            capital=capital,
            expense=expense,
            revenue=revenue,
            returns=returns,
            keys=keys,
            capex_overrides=engine_base.get("capex_plan_overrides"),
        )
        if capex:
            model["capex_schedule"] = capex
        # B2 — always present for a modelled deal (says so when all-seed).
        model["op_ratio_provenance"] = _build_op_ratio_provenance(engine_base, expense)
        # A9 — the segment model's platform defaults are badged in words.
        segment_provenance = _build_segment_provenance(engine_base)
        if segment_provenance:
            model["segment_provenance"] = segment_provenance

        (
            grid, max_price, pricing_unavailable, grid_unavailable, max_price_unavailable,
        ) = await _pricing_sheets(session, deal_id, tenant_id, rooms=keys)
        if grid:
            model["sensitivity_grid"] = grid
        if max_price:
            model["max_price"] = max_price
        if pricing_unavailable:
            model["pricing_unavailable"] = pricing_unavailable
        if grid_unavailable:
            model["sensitivity_grid_unavailable"] = grid_unavailable
        if max_price_unavailable:
            model["max_price_unavailable"] = max_price_unavailable

    # ── Deal dict (title + property/market slides). String-safe values with
    # ── "—" for absent fields so the deck never shows "None" or a fixture
    # ── default (e.g. the pptx "Lifestyle Boutique" service fallback). Each
    # ── dash goes through ``refuse`` — same glyph, now with a reason code.
    _city = city or refuse(
        ReasonCode.NO_SOURCE, "no city on the deal row", "deal.city"
    )
    deal: dict[str, Any] = {
        "id": deal_id,
        "name": property_name
        or deal_name
        or refuse(
            ReasonCode.NO_SOURCE,
            "no extracted property name and no project name on the deal",
            "property_overview.name",
        ),
        "city": _city,
        "location": _city,
        "brand": brand
        or refuse(ReasonCode.NO_SOURCE, "no brand on the deal row", "deal.brand"),
        "keys": keys
        if keys is not None
        else refuse(ReasonCode.NO_SOURCE, "no key count on the deal row", "deal.keys"),
        "year_built": year_built
        if year_built is not None
        else refuse(
            ReasonCode.NO_SOURCE,
            "year built not extracted from the offering documents",
            "property_overview.year_built",
        ),
        "service": service
        or refuse(
            ReasonCode.NO_SOURCE, "no service level on the deal row", "deal.service"
        ),
    }

    # ── QA round 6: the narrative the IC Memo tab shows — the analyst's
    # ── persisted memo_thesis / memo_highlights / memo_risks override per
    # ── section, else the deterministic recommendation drafted from the same
    # ── engine figures the tab reads (memo_narrative.build_recommendation),
    # ── else empty. The memo PDF (thesis paragraph, highlights, risks) and the
    # ── deck (slides 2 and 7) print THIS; the Analyst's memo-cache prose keeps
    # ── feeding the other sections.
    from .memo_narrative import effective_narrative

    model["memo_narrative"] = effective_narrative(
        model,
        overrides,
        {
            "name": property_name or deal_name, "city": city, "brand": brand, "service": service, "keys": keys,
            # FON-138 — the hurdles are the deal's own (Overview → Investment Profile).
            "target_irr": _num((row or {}).get("target_irr")),
            "target_moic": _num((row or {}).get("target_moic")),
        },
        run_ids=[env.get("run_id") for env in snapshot.values()],
    )

    # ── Memo (cache snapshot + analyst overrides + real docs).
    from ..streaming.broadcast import get_memo_cache

    snapshot_memo = await get_memo_cache().get(deal_id)
    live_sections = (snapshot_memo or {}).get("sections") or []
    documents_reviewed = await _documents_reviewed(session, deal_id, tenant_id)
    engines_run = [name for name in snapshot if _outputs(snapshot, name)]

    memo = _build_memo(
        live_sections=live_sections,
        overrides=overrides,
        property_name=property_name,
        deal_name=deal_name,
        location=city,
        keys=keys,
        deal_stage=deal_stage,
        ai_confidence=ai_confidence,
        engines_run=engines_run,
        documents_reviewed=documents_reviewed,
        state=str(deal_state) if deal_state is not None else None,
    )

    return deal, model, memo


__all__ = ["load_live_payload"]
