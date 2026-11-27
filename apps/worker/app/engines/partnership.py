"""Partnership engine — JV waterfall, promote tiers, GP/LP returns split.

Implements an annual European-style waterfall:

    Tier 0  Return of contributed capital, pro-rata
    Tier 1  Preferred return (e.g. 8%) on unreturned capital, pro-rata
    Tier 2+ Promote tiers — distribute residual at GP/LP split until
            cumulative LP IRR meets the next hurdle, then move to the
            next tier

Annual cash flows are walked year-by-year so cumulative LP IRR controls
which tier the residual lands in.

FON-66: the same walk runs on the MONTHLY levered series when the Returns
engine publishes one (``period="monthly"``), so the partner IRRs are XIRRs on
the same month-end dates as the deal IRR and an LP can reconcile the two. The
preferred return then accrues actual/365 between cash-flow dates (a whole year
of accrual equals ``unreturned × pref`` exactly, the annual definition) and the
output carries the same rows (ROC, pref, catch-up, promote tiers) plus the
hold-year roll-up of the partner flows so the Year N schedule keeps its shape.

FON-67 (D3): a deficit period on EITHER path is funded by a dated pro-rata
capital call (by ownership split) — a negative partner cash flow that adds to
unreturned capital (the pref accrues on it). The output reports the partner
``*_additional_contributions`` and ``total_contributions`` so Cash Flow →
Partnership → Returns carry one canonical treatment of additional equity.
"""

from __future__ import annotations

import calendar
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from fondok_schemas.partnership import (
    PartnerReturn,
    PartnershipInput,
    PartnershipOutput,
    WaterfallTier,
)
from fondok_schemas.provenance import ValueInput, ValueTrace, apply_states

from .base import BaseEngine
from .returns import irr, xirr


# ─────────── C3 / B5 (go-live audit) — no default partnership terms ───────────
#
# Until 2026-10-30 three copies of partnership defaults disagreed (this module
# defaulted the pref to 8%, the runner seeded 10% and a 10 / 90 split, the web
# carried its own stack) and the runner ran EVERY deal's waterfall on the
# Kimpton Angler JV stack, unbadged. There are no partnership defaults or
# suggestions anywhere now: the engine runs only on terms the deal carries (an
# analyst entry or an extracted partnership document) and reports
# ``not_applicable`` with :data:`NO_PARTNERSHIP_TERMS_REASON` otherwise. The
# Kimpton terms live only in the test fixture.
#: Why the partnership engine did not run on a deal without terms.
NO_PARTNERSHIP_TERMS_REASON = "no partnership terms on this deal"
#: What a view over the waterfall (the cash-flow statement's distribution
#: lines) prints when the engine did not run — covers "no terms" and
#: "incomplete terms" alike.
NO_WATERFALL_REASON = (
    "no partnership waterfall: the deal does not carry a complete set of "
    "partnership terms"
)


def promote_tier_label(
    position: int, *, hurdle: float, gp_split: float, prev_hurdle: float | None, is_top: bool
) -> str:
    """The display label of the promote tier at 0-based ``position`` in the
    built stack: the first tier with no GP share is the preferred return
    ("Preferred (to 10%)"); the top tier of a multi-tier stack is open-ended
    above the previous hurdle ("Tier 6 (>30%)"); every other tier runs to its
    hurdle ("Tier 2 (to 15%)")."""
    if position == 0 and gp_split == 0:
        return f"Preferred (to {hurdle:.0%})"
    if is_top and prev_hurdle is not None:
        return f"Tier {position + 1} (>{prev_hurdle:.0%})"
    return f"Tier {position + 1} (to {hurdle:.0%})"


class PartnershipInputExt(BaseModel):
    """Self-contained input — bypasses the canonical PartnershipInput when the
    caller already has a flat cash flow series rather than a ReturnsEngineOutput.
    """

    model_config = ConfigDict(extra="forbid")

    deal_id: UUID
    total_equity: Annotated[float, Field(gt=0)]
    # C3 — no defaults: the engine runs only on the deal's own terms.
    gp_equity_pct: Annotated[float, Field(ge=0.0, le=1.0)]
    lp_equity_pct: Annotated[float, Field(ge=0.0, le=1.0)]
    pref_rate: Annotated[float, Field(ge=0.0, le=0.30)]
    waterfall: list[WaterfallTier] = Field(min_length=1)
    cash_flows: list[float] = Field(
        min_length=1,
        description="Annual project distributable cash; index 0 = Year 1.",
    )
    catch_up: bool = False
    # FON-66/67 — monthly waterfall. ``period='monthly'`` runs an institutional
    # monthly IRR-hurdle waterfall over ``cash_flows_monthly`` (the levered
    # monthly series: month 0 = close, negative = equity draw, positive =
    # distribution). ``'annual'`` keeps the legacy annual waterfall. The caller
    # auto-selects monthly for deals with sub-annual timing (mid-year close,
    # off-cycle exit, or a refi), else annual — so existing deals are unchanged.
    period: Literal["annual", "monthly"] = "annual"
    cash_flows_monthly: list[float] = Field(default_factory=list)
    # A GROSS capital call per period (≥ 0), aligned with ``cash_flows``
    # (index 0 = Year 1) / ``cash_flows_monthly`` (index 0 = close): the
    # refinance equity contribution. The period's cash flow above already nets
    # it; the waterfall books the call as a pro-rata GP / LP contribution
    # (accruing the preferred return) and distributes the period's operating
    # cash on its own, so the contributions equal the amount charged. Empty →
    # no calls (every other deal unchanged).
    capital_calls: list[Annotated[float, Field(ge=0)]] = Field(default_factory=list)
    capital_calls_monthly: list[Annotated[float, Field(ge=0)]] = Field(
        default_factory=list
    )
    # FON-66/67 — acquisition close date (ISO). The monthly waterfall accrues
    # the preferred return on an actual/365 fractional-year basis between the
    # real month-end dates — Begin*(1+pref)^(days/365)-Begin — matching an
    # institutional model. None falls back to nominal 365/12-day periods.
    close_date: str | None = None


class TierAllocation(BaseModel):
    """One row of the "Allocation of Projected Proceeds" dollar waterfall
    (FON-72 Partnership tab).

    Each tier reports the dollars that flowed to the GP and LP through that
    step, plus the row total. The tab renders these as the dollar waterfall and
    checks that ``Σ total_amount == total_distributable`` for its "Reconciles"
    badge. ``kind`` groups the four canonical steps; ``label`` is the display
    string (the hurdle label for promote tiers).
    """

    model_config = ConfigDict(extra="forbid")

    label: str
    kind: Literal["return_of_capital", "preferred", "catch_up", "promote"]
    gp_amount: float = 0.0
    lp_amount: float = 0.0
    total_amount: float = 0.0


class PartnershipOutputExt(PartnershipOutput):
    model_config = ConfigDict(extra="forbid")

    # FON-66 — which calendar the waterfall ran on. ``monthly`` whenever the
    # Returns engine published its levered monthly series (partner IRRs then
    # share the deal IRR's timing); ``annual`` is the fallback (year-end flows,
    # annual IRR) and the two can differ by timing — the tabs footnote it.
    period: Literal["annual", "monthly"] = "annual"
    # Partner flows by HOLD YEAR (index 0 = Year 1; the close draw excluded) on
    # both paths — the Year N schedule and the cash-flow statement read these.
    # On a monthly run they are the hold-year roll-up of ``*_monthly``.
    gp_cash_flows: list[float] = Field(default_factory=list)
    lp_cash_flows: list[float] = Field(default_factory=list)
    # The monthly partner streams (index 0 = close) the monthly IRRs are solved
    # on; empty on an annual run.
    gp_cash_flows_monthly: list[float] = Field(default_factory=list)
    lp_cash_flows_monthly: list[float] = Field(default_factory=list)
    promote_amount: Annotated[float, Field(ge=0)] = 0.0
    # FON-72 — per-tier DOLLAR allocation ("Allocation of Projected Proceeds")
    # so the tab renders the dollar waterfall without re-deriving it, plus a
    # reconciliation check. ``total_distributable`` is the total cash actually
    # distributed to both partners; ``reconciles`` is true when the tier totals
    # sum to it (to the cent). ``catch_up_amount`` is the GP catch-up dollars
    # (0 unless ``catch_up`` was set on the input).
    tier_allocations: list[TierAllocation] = Field(default_factory=list)
    total_distributable: Annotated[float, Field(ge=0)] = 0.0
    reconciles: bool = False
    catch_up_amount: Annotated[float, Field(ge=0)] = 0.0
    # FON-67 (D3) — additional equity. A deficit period (negative project
    # cash) is funded by a dated PRO-RATA capital call on both the annual and
    # monthly paths, so Cash Flow ("Additional equity required") →
    # Partnership ("Additional contributions") → Returns carry ONE canonical
    # treatment. These are the partner draws AFTER the initial equity;
    # ``total_contributions`` is initial equity + every additional draw (GP +
    # LP) — the peak equity funded into the deal. All 0 on an all-positive
    # series (the default deal), so existing numbers are unchanged.
    gp_additional_contributions: Annotated[float, Field(ge=0)] = 0.0
    lp_additional_contributions: Annotated[float, Field(ge=0)] = 0.0
    total_contributions: Annotated[float, Field(ge=0)] = 0.0


def _lp_irr_to_date(
    lp_contributed: float, lp_distributions_so_far: list[float]
) -> float:
    flows = [-lp_contributed] + lp_distributions_so_far
    return irr(flows)


def _reconciles(tiers: list["TierAllocation"], distributed: float) -> bool:
    """True when the tier totals sum to the distributed cash (to the cent).

    Powers the Partnership tab's "Reconciles" badge — the dollar waterfall must
    account for every distributed dollar. Dollar tolerance so large deals don't
    fail on floating-point dust.
    """
    s = sum(t.total_amount for t in tiers)
    return abs(s - distributed) < max(1.0, 1e-6 * abs(distributed))


def _partnership_provenance(
    *,
    gp: PartnerReturn,
    lp: PartnerReturn,
    gp_irr_flows: list[float],
    lp_irr_flows: list[float],
    promote: float,
    tier_allocations: list["TierAllocation"],
    total_distributed: float,
    contributed_formula: str,
    contributed_inputs_gp: list[ValueInput],
    contributed_inputs_lp: list[ValueInput],
    period_label: str,
    gp_additional: float = 0.0,
    lp_additional: float = 0.0,
    total_contributions: float = 0.0,
) -> dict[str, ValueTrace]:
    """Shared per-value provenance for the Partnership tab (FON-25/65).

    Every figure the tab renders — GP/LP contributed equity, distributions,
    IRR, equity multiple, the promote, the total distributable, and each
    dollar-waterfall tier row — is a computed value, so each reads as
    ``calculated``. The IRRs use the formula-as-definition form (no closed
    form; solved iteratively) and list the exact flow stream the solver ran
    over, mirroring the Returns engine's IRR traces.
    """

    def _flow_inputs(flows: list[float]) -> list[ValueInput]:
        return [
            ValueInput(name=f"cash_flow_{period_label}_{i}", value=float(cf))
            for i, cf in enumerate(flows)
        ]

    prov: dict[str, ValueTrace] = {
        "gp.contributed_equity": ValueTrace(
            value=gp.contributed_equity,
            formula=contributed_formula,
            inputs=contributed_inputs_gp,
            note="GP share of invested equity.",
        ),
        "lp.contributed_equity": ValueTrace(
            value=lp.contributed_equity,
            formula=contributed_formula,
            inputs=contributed_inputs_lp,
            note="LP share of invested equity.",
        ),
        "gp.distributions": ValueTrace(
            value=gp.distributions,
            formula="gp_distributions = Σ GP tier proceeds across the hold",
            note="Total cash distributed to the GP through the waterfall.",
        ),
        "lp.distributions": ValueTrace(
            value=lp.distributions,
            formula="lp_distributions = Σ LP tier proceeds across the hold",
            note="Total cash distributed to the LP through the waterfall.",
        ),
        "gp.irr": ValueTrace(
            value=gp.irr,
            formula="gp_irr = rate r where Σ CFₜ ÷ (1 + r)ᵗ = 0",
            inputs=_flow_inputs(gp_irr_flows),
            note=(
                "Calculated, not sourced — solved iteratively over the GP cash "
                "flow stream (period 0 = −GP contributed equity)."
            ),
        ),
        "lp.irr": ValueTrace(
            value=lp.irr,
            formula="lp_irr = rate r where Σ CFₜ ÷ (1 + r)ᵗ = 0",
            inputs=_flow_inputs(lp_irr_flows),
            note=(
                "Calculated, not sourced — solved iteratively over the LP cash "
                "flow stream (period 0 = −LP contributed equity)."
            ),
        ),
        "gp.equity_multiple": ValueTrace(
            value=gp.equity_multiple,
            formula="gp_equity_multiple = gp_distributions ÷ gp_contributed_equity",
            inputs=[
                ValueInput(name="gp_distributions", value=gp.distributions, traces_to="gp.distributions"),
                ValueInput(name="gp_contributed_equity", value=gp.contributed_equity, traces_to="gp.contributed_equity"),
            ],
        ),
        "lp.equity_multiple": ValueTrace(
            value=lp.equity_multiple,
            formula="lp_equity_multiple = lp_distributions ÷ lp_contributed_equity",
            inputs=[
                ValueInput(name="lp_distributions", value=lp.distributions, traces_to="lp.distributions"),
                ValueInput(name="lp_contributed_equity", value=lp.contributed_equity, traces_to="lp.contributed_equity"),
            ],
        ),
        "promote_earned": ValueTrace(
            value=promote,
            formula="promote_earned = Σ (GP tier share − GP pro-rata share)",
            note="GP carried interest above its pro-rata equity share.",
        ),
        "total_distributable": ValueTrace(
            value=total_distributed,
            formula="total_distributable = gp_distributions + lp_distributions",
            inputs=[
                ValueInput(name="gp_distributions", value=gp.distributions, traces_to="gp.distributions"),
                ValueInput(name="lp_distributions", value=lp.distributions, traces_to="lp.distributions"),
            ],
        ),
    }
    # promote_amount mirrors promote_earned on the Ext output — trace both so
    # whichever the tab reads carries a state badge.
    prov["promote_amount"] = ValueTrace(
        value=promote,
        formula="promote_amount = promote_earned",
        inputs=[ValueInput(name="promote_earned", value=promote, traces_to="promote_earned")],
    )

    # FON-67 (D3) — additional equity (deficit-period capital calls) and the
    # total contributed, so the Partnership tab's "Additional contributions"
    # row is traceable to the pro-rata draw math rather than a blank $0.
    prov["gp_additional_contributions"] = ValueTrace(
        value=gp_additional,
        formula="gp_additional_contributions = Σ deficit-period equity draws × gp_equity_pct",
        note=(
            "GP share of every capital call funded pro-rata by ownership split "
            "when a period's project cash is negative."
        ),
    )
    prov["lp_additional_contributions"] = ValueTrace(
        value=lp_additional,
        formula="lp_additional_contributions = Σ deficit-period equity draws × lp_equity_pct",
        note=(
            "LP share of every capital call funded pro-rata by ownership split "
            "when a period's project cash is negative."
        ),
    )
    prov["total_contributions"] = ValueTrace(
        value=total_contributions,
        formula="total_contributions = gp_contributed_equity + lp_contributed_equity",
        inputs=[
            ValueInput(name="gp_contributed_equity", value=gp.contributed_equity, traces_to="gp.contributed_equity"),
            ValueInput(name="lp_contributed_equity", value=lp.contributed_equity, traces_to="lp.contributed_equity"),
        ],
        note="Initial equity plus every additional contribution — the peak equity funded.",
    )

    # Dollar-waterfall rows ("Allocation of Projected Proceeds").
    for i, tier in enumerate(tier_allocations):
        prov[f"tier_allocations[{i}].gp_amount"] = ValueTrace(
            value=tier.gp_amount,
            formula=f"gp_amount = GP split of the '{tier.label}' tier's distributed cash",
            note=f"{tier.kind} tier.",
        )
        prov[f"tier_allocations[{i}].lp_amount"] = ValueTrace(
            value=tier.lp_amount,
            formula=f"lp_amount = LP split of the '{tier.label}' tier's distributed cash",
            note=f"{tier.kind} tier.",
        )
        prov[f"tier_allocations[{i}].total_amount"] = ValueTrace(
            value=tier.total_amount,
            formula="total_amount = gp_amount + lp_amount",
            inputs=[
                ValueInput(name="gp_amount", value=tier.gp_amount, traces_to=f"tier_allocations[{i}].gp_amount"),
                ValueInput(name="lp_amount", value=tier.lp_amount, traces_to=f"tier_allocations[{i}].lp_amount"),
            ],
        )
    return prov


def _monthly_period_days(close_iso: str | None, n: int) -> list[float]:
    """Actual days in each monthly accrual period (index 0 = close, no accrual).

    Dates are the acquisition close date followed by successive month-ends, so
    the preferred return compounds over the true day count between cash-flow
    dates. Falls back to nominal 365/12-day periods when no close date is set.
    """
    if n <= 0:
        return []
    days = [0.0] * n
    close: date | None = None
    if isinstance(close_iso, str) and close_iso.strip():
        try:
            close = date.fromisoformat(close_iso.strip()[:10])
        except ValueError:
            close = None
    if close is None:
        for k in range(1, n):
            days[k] = 365.0 / 12.0
        return days
    prev = close
    year, month = close.year, close.month
    for k in range(1, n):
        month += 1
        if month > 12:
            month = 1
            year += 1
        cur = date(year, month, calendar.monthrange(year, month)[1])
        days[k] = float((cur - prev).days)
        prev = cur
    return days


def _monthly_pref_accrual_rates(
    pref_rate: float,
    period_days: list[float],
    flows: list[float],
    calls: list[float],
) -> list[float]:
    """Per-month preferred-return accrual rate on unreturned capital (FON-66).

    The annual path accrues ``unreturned × pref_rate`` once a year and never
    compounds accrued-but-unpaid pref. The monthly path keeps that definition
    on a monthly calendar: between cash-flow dates the pref accrues on an
    actual/365 basis, ``U × ((1 + pref)^(days/365) − 1)``, compounding within
    the stretch so that twelve months of accrual on constant capital equals
    ``U × pref`` exactly. The compounding base resets at every period that
    carries a cash flow (draw, distribution or capital call) and at every
    twelve-month anniversary of the close, so unpaid pref never compounds
    across years — the annual convention. Index 0 (the close) accrues nothing.
    """
    n = len(period_days)
    rates = [0.0] * n
    cum = 0.0
    for k in range(1, n):
        new_cum = cum + period_days[k] / 365.0
        rates[k] = (1.0 + pref_rate) ** new_cum - (1.0 + pref_rate) ** cum
        cum = new_cum
        call = calls[k] if k < len(calls) else 0.0
        if flows[k] != 0.0 or call > 1e-9 or k % 12 == 0:
            cum = 0.0
    return rates


def _rollup_by_year(stream: list[float]) -> list[float]:
    """Hold-year buckets of a monthly partner stream (index 0 = close, excluded):
    months 1–12 → Year 1, 13–24 → Year 2, … (a trailing partial year is its own
    bucket). This is what the Year N schedule and the cash-flow statement read
    on a monthly run, so they keep the annual path's shape."""
    out: list[float] = []
    for m in range(1, len(stream)):
        y = (m - 1) // 12
        if y >= len(out):
            out.append(0.0)
        out[y] += stream[m]
    return out


class PartnershipEngine(BaseEngine[PartnershipInputExt, PartnershipOutputExt]):
    """Distribute cash through a tiered preferred-return waterfall.

    One walk serves both periods (FON-66): the annual path runs it over the
    yearly series (period 0 = the close equity), the monthly path over the
    levered monthly series (period 0 = the close draw) with actual/365 pref
    accrual and date-based XIRRs. Every tier — return of capital, preferred
    return, GP catch-up, the IRR-hurdle promote bands — is the same code, so
    the two paths reproduce each other exactly wherever the timing is the same.
    """

    name = "partnership"

    def _walk(
        self,
        payload: PartnershipInputExt,
        *,
        flows: list[float],
        calls: list[float],
        accrual: list[float],
        lp_irr_to_date,
    ) -> dict:
        """Walk ``flows`` (period 0 included) through the waterfall.

        ``accrual[k]`` is the preferred-return rate accrued on unreturned
        capital at the start of period ``k``; ``lp_irr_to_date(stream)`` is the
        cumulative LP IRR over a partner stream that starts at period 0.
        """
        gp_pct = payload.gp_equity_pct
        lp_pct = payload.lp_equity_pct

        gp_unreturned = 0.0
        lp_unreturned = 0.0
        gp_pref_accrued = 0.0
        lp_pref_accrued = 0.0
        promote_total = 0.0
        # The period-0 draw is the initial equity; later draws (deficit periods
        # and gross capital calls) are additional contributions (FON-67 D3).
        gp_initial = 0.0
        lp_initial = 0.0
        gp_additional = 0.0
        lp_additional = 0.0

        gp_cf: list[float] = []
        lp_cf: list[float] = []

        # Sort waterfall tiers by hurdle ascending — we step up tiers as the
        # cumulative LP IRR clears each hurdle.
        tiers_sorted = sorted(payload.waterfall, key=lambda t: t.hurdle_rate)

        # FON-72 — dollar-waterfall accumulators ("Allocation of Projected
        # Proceeds"). Bucketed straight from the flows the loop already computes,
        # so the decomposition never diverges from gp_cf / lp_cf.
        alloc_roc = [0.0, 0.0]  # [gp, lp]
        alloc_pref = [0.0, 0.0]
        alloc_catchup = 0.0     # GP-only
        alloc_promote: dict[str, list[float]] = {}
        gp_catchup_paid = 0.0
        lp_pref_paid_cum = 0.0
        # Full GP catch-up target ratio = carry / (1 − carry), where carry is the
        # GP's promote share — the first tier that actually carries a GP split
        # (the lowest hurdle is usually 100% LP preferred). Only used when
        # ``catch_up`` is set.
        _carry = next((t.gp_split for t in tiers_sorted if t.gp_split > 0.0), 0.0)

        gp_dist_total = 0.0
        lp_dist_total = 0.0
        for idx, cash in enumerate(flows):
            gp_take = 0.0
            lp_take = 0.0

            # Accrue preferred return on unreturned capital (annual compounding;
            # the monthly path spreads a year's accrual over its months).
            gp_pref_accrued += gp_unreturned * accrual[idx]
            lp_pref_accrued += lp_unreturned * accrual[idx]

            # A gross capital call (the refinance equity contribution) is a
            # pro-rata contribution in full — added to unreturned capital like
            # a deficit draw — and the period's operating cash (the flow with
            # the call added back) runs through the waterfall on its own.
            call = calls[idx] if idx < len(calls) else 0.0
            gp_call = lp_call = 0.0
            if call > 1e-9:
                gp_call = call * gp_pct
                lp_call = call * lp_pct
                gp_unreturned += gp_call
                lp_unreturned += lp_call
                if idx > 0:
                    gp_additional += gp_call
                    lp_additional += lp_call
                else:
                    gp_initial += gp_call
                    lp_initial += lp_call
                cash = cash + call
            remaining = cash

            # FON-67 (D3) — a deficit period is an additional equity call,
            # funded pro-rata by ownership split. The draw is a NEGATIVE
            # partner cash flow (so the partner IRRs / multiples carry it) and
            # adds to unreturned capital, so the preferred return accrues on
            # it from the following period. Nothing is distributable in a
            # deficit period, so no tier allocation happens. Period 0 is the
            # close: its draw is the initial equity.
            if cash < -1e-9:
                draw = -cash
                gp_c = draw * gp_pct
                lp_c = draw * lp_pct
                gp_unreturned += gp_c
                lp_unreturned += lp_c
                if idx > 0:
                    gp_additional += gp_c
                    lp_additional += lp_c
                else:
                    gp_initial += gp_c
                    lp_initial += lp_c
                gp_cf.append(-gp_c - gp_call)
                lp_cf.append(-lp_c - lp_call)
                continue

            # Tier 0 — return of capital, pro-rata
            total_unreturned = gp_unreturned + lp_unreturned
            if remaining > 0 and total_unreturned > 0:
                ret = min(remaining, total_unreturned)
                gp_share = ret * (gp_unreturned / total_unreturned)
                lp_share = ret - gp_share
                gp_unreturned -= gp_share
                lp_unreturned -= lp_share
                gp_take += gp_share
                lp_take += lp_share
                remaining -= ret
                alloc_roc[0] += gp_share
                alloc_roc[1] += lp_share

            # Tier 1 — preferred return, pro-rata until pref accruals are paid
            total_pref = gp_pref_accrued + lp_pref_accrued
            if remaining > 0 and total_pref > 0:
                pay = min(remaining, total_pref)
                gp_share = pay * (gp_pref_accrued / total_pref) if total_pref else 0.0
                lp_share = pay - gp_share
                gp_pref_accrued -= gp_share
                lp_pref_accrued -= lp_share
                gp_take += gp_share
                lp_take += lp_share
                remaining -= pay
                alloc_pref[0] += gp_share
                alloc_pref[1] += lp_share
                lp_pref_paid_cum += lp_share

            # GP catch-up (FON-72) — only when the input opts in. 100% to the GP
            # until it has caught up to its carry share of the profit distributed
            # above return of capital: target = carry/(1−carry) × LP pref paid.
            # No-op unless the deal sets ``catch_up``.
            if payload.catch_up and remaining > 0 and 0.0 < _carry < 1.0:
                target = _carry / (1.0 - _carry) * lp_pref_paid_cum
                cu = min(remaining, max(0.0, target - gp_catchup_paid))
                if cu > 0:
                    gp_take += cu
                    remaining -= cu
                    gp_catchup_paid += cu
                    alloc_catchup += cu
                    promote_total += cu  # catch-up is promote to the GP

            # Promote tiers — climb tiers as cumulative LP IRR clears hurdles.
            #
            # FON-66 (Sam, 9-14 — MVP blocker): each band is paid only until
            # the cumulative LP IRR reaches the band's hurdle, then the split
            # steps to the next band; the residual above the top hurdle lands
            # in the top band. Byte-identical for a deal that never reaches
            # the promote tiers (all return of capital).
            for tier in tiers_sorted:
                if remaining <= 0:
                    break

                def _lp_irr_if(dist: float, _tier=tier, _lp_take=lp_take) -> float:
                    """Cumulative LP IRR to date if ``dist`` more dollars run
                    through this band this period (net of this period's capital
                    call, which the LP funded)."""
                    in_progress = _lp_take + dist * _tier.lp_split
                    if lp_call:
                        in_progress -= lp_call
                    return lp_irr_to_date(list(lp_cf) + [in_progress])

                hurdle = tier.hurdle_rate
                if _lp_irr_if(remaining) <= hurdle + 1e-6:
                    # The whole residual does not clear this hurdle: it all
                    # runs through this band and no higher band is reached.
                    dist = remaining
                elif _lp_irr_if(0.0) >= hurdle - 1e-9:
                    # Already past this hurdle before any dollar — skip up.
                    continue
                else:
                    # Bisection on the band's dollars for the point where the
                    # LP IRR meets the hurdle (IRR is monotone in ``dist``).
                    lo, hi = 0.0, remaining
                    for _ in range(200):
                        mid = (lo + hi) / 2.0
                        if _lp_irr_if(mid) < hurdle:
                            lo = mid
                        else:
                            hi = mid
                        if hi - lo <= 0.005:
                            break
                    dist = hi
                gp_share = dist * tier.gp_split
                lp_share = dist * tier.lp_split
                promote_total += max(0.0, gp_share - dist * gp_pct)
                gp_take += gp_share
                lp_take += lp_share
                remaining -= dist
                _slot = alloc_promote.setdefault(tier.label, [0.0, 0.0])
                _slot[0] += gp_share
                _slot[1] += lp_share
                if remaining <= 1e-9:
                    remaining = 0.0
                    break

            # If we still have residual, it goes to the highest tier
            if remaining > 0:
                top = tiers_sorted[-1]
                gp_share = remaining * top.gp_split
                lp_share = remaining * top.lp_split
                promote_total += max(0.0, gp_share - remaining * gp_pct)
                gp_take += gp_share
                lp_take += lp_share
                remaining = 0.0
                _slot = alloc_promote.setdefault(top.label, [0.0, 0.0])
                _slot[0] += gp_share
                _slot[1] += lp_share

            gp_cf.append(gp_take - gp_call if gp_call else gp_take)
            lp_cf.append(lp_take - lp_call if lp_call else lp_take)
            gp_dist_total += gp_take
            lp_dist_total += lp_take

        # FON-72 — assemble the dollar waterfall ("Allocation of Projected
        # Proceeds"): Return of Capital → Preferred → GP Catch-Up (when opted
        # in) → promote tiers in hurdle order. Every row is bucketed from the
        # flows above, so Σ rows == total distributed (the reconcile check).
        tier_allocations: list[TierAllocation] = []
        if alloc_roc[0] or alloc_roc[1]:
            tier_allocations.append(
                TierAllocation(
                    label="Return of Capital",
                    kind="return_of_capital",
                    gp_amount=alloc_roc[0],
                    lp_amount=alloc_roc[1],
                    total_amount=alloc_roc[0] + alloc_roc[1],
                )
            )
        if alloc_pref[0] or alloc_pref[1]:
            tier_allocations.append(
                TierAllocation(
                    label="Preferred Return",
                    kind="preferred",
                    gp_amount=alloc_pref[0],
                    lp_amount=alloc_pref[1],
                    total_amount=alloc_pref[0] + alloc_pref[1],
                )
            )
        # The catch-up row is present whenever catch_up is set (even at $0), so
        # the tab can always render the tier when the structure has one.
        if payload.catch_up:
            tier_allocations.append(
                TierAllocation(
                    label="GP Catch-Up",
                    kind="catch_up",
                    gp_amount=alloc_catchup,
                    lp_amount=0.0,
                    total_amount=alloc_catchup,
                )
            )
        for tier in tiers_sorted:
            slot = alloc_promote.get(tier.label)
            if slot and (slot[0] or slot[1]):
                tier_allocations.append(
                    TierAllocation(
                        label=tier.label,
                        kind="promote",
                        gp_amount=slot[0],
                        lp_amount=slot[1],
                        total_amount=slot[0] + slot[1],
                    )
                )

        return {
            "gp_cf": gp_cf,
            "lp_cf": lp_cf,
            "gp_initial": gp_initial,
            "lp_initial": lp_initial,
            "gp_additional": gp_additional,
            "lp_additional": lp_additional,
            "gp_dist_total": gp_dist_total,
            "lp_dist_total": lp_dist_total,
            "promote_total": promote_total,
            "catch_up_amount": alloc_catchup,
            "tier_allocations": tier_allocations,
        }

    def _run_monthly(self, payload: PartnershipInputExt) -> PartnershipOutputExt:
        """Monthly waterfall (FON-66): the same walk as the annual path over the
        levered monthly series (month 0 = close), with the preferred return
        accrued actual/365 between the real month-end dates and partner IRRs
        solved as XIRRs on those dates — the deal IRR's own timing."""
        flows = [float(x) for x in payload.cash_flows_monthly]
        calls = list(payload.capital_calls_monthly)
        # Actual/365 day counts between the real month-end cash-flow dates.
        period_days = _monthly_period_days(payload.close_date, len(flows))
        accrual = _monthly_pref_accrual_rates(payload.pref_rate, period_days, flows, calls)

        # Elapsed years at each month-end — the cumulative day count from
        # ``period_days`` — matching the source model's date-based XIRR (a
        # nominal m/12 grid drifts ~0.5 pt on the more-levered GP leg). With
        # no close date the nominal periods reduce exactly to m/12.
        times: list[float] = []
        _cum = 0.0
        for m in range(len(flows)):
            _cum += period_days[m]
            times.append(_cum / 365.0)

        def _lp_irr_to_date(stream: list[float]) -> float:
            return xirr(times[: len(stream)], stream)

        w = self._walk(
            payload, flows=flows, calls=calls, accrual=accrual, lp_irr_to_date=_lp_irr_to_date
        )
        gp_cf, lp_cf = w["gp_cf"], w["lp_cf"]
        gp_irr = xirr(times, gp_cf)
        lp_irr = xirr(times, lp_cf)
        gp_pct = payload.gp_equity_pct
        lp_pct = payload.lp_equity_pct
        return self._assemble(
            payload,
            w,
            gp_irr=gp_irr,
            lp_irr=lp_irr,
            period="monthly",
            gp_cash_flows=_rollup_by_year(gp_cf),
            lp_cash_flows=_rollup_by_year(lp_cf),
            gp_cash_flows_monthly=gp_cf,
            lp_cash_flows_monthly=lp_cf,
            contributed_formula="contributed_equity = Σ pro-rata monthly equity draws",
            contributed_inputs_gp=[
                ValueInput(name="gp_equity_pct", value=gp_pct, assumption_key="gp_equity_pct")
            ],
            contributed_inputs_lp=[
                ValueInput(name="lp_equity_pct", value=lp_pct, assumption_key="lp_equity_pct")
            ],
            period_label="month",
        )

    def run(self, payload: PartnershipInputExt) -> PartnershipOutputExt:
        if payload.period == "monthly" and payload.cash_flows_monthly:
            return self._run_monthly(payload)
        # Annual walk: period 0 is the close (the sized equity as a draw), then
        # one period per year. The pref accrues ``unreturned × pref_rate`` at
        # the top of every year.
        flows = [-payload.total_equity] + [float(x) for x in payload.cash_flows]
        calls = [0.0] + list(payload.capital_calls)
        accrual = [0.0] + [payload.pref_rate] * len(payload.cash_flows)
        w = self._walk(payload, flows=flows, calls=calls, accrual=accrual, lp_irr_to_date=irr)
        gp_cf, lp_cf = w["gp_cf"], w["lp_cf"]
        gp_irr = irr(gp_cf)
        lp_irr = irr(lp_cf)

        has_additional = (w["gp_additional"] + w["lp_additional"]) > 0.0
        contributed_inputs_gp = [
            # total_equity is the capital engine's sized equity; the split is
            # the deal's ownership assumption. Both asserted here so the
            # Partnership tab's contributed-equity rows walk back on their own.
            ValueInput(
                name="total_equity",
                value=payload.total_equity,
                traces_to="capital.equity_amount",
            ),
            ValueInput(
                name="gp_equity_pct",
                value=payload.gp_equity_pct,
                assumption_key="gp_equity_pct",
            ),
        ]
        contributed_inputs_lp = [
            ValueInput(
                name="total_equity",
                value=payload.total_equity,
                traces_to="capital.equity_amount",
            ),
            ValueInput(
                name="lp_equity_pct",
                value=payload.lp_equity_pct,
                assumption_key="lp_equity_pct",
            ),
        ]
        if has_additional:
            contributed_formula = (
                "contributed_equity = total_equity × equity_pct + additional_contributions"
            )
            contributed_inputs_gp.append(
                ValueInput(
                    name="gp_additional_contributions",
                    value=w["gp_additional"],
                    traces_to="gp_additional_contributions",
                )
            )
            contributed_inputs_lp.append(
                ValueInput(
                    name="lp_additional_contributions",
                    value=w["lp_additional"],
                    traces_to="lp_additional_contributions",
                )
            )
        else:
            contributed_formula = "contributed_equity = total_equity × equity_pct"
        return self._assemble(
            payload,
            w,
            gp_irr=gp_irr,
            lp_irr=lp_irr,
            period="annual",
            gp_cash_flows=gp_cf[1:],
            lp_cash_flows=lp_cf[1:],
            gp_cash_flows_monthly=[],
            lp_cash_flows_monthly=[],
            contributed_formula=contributed_formula,
            contributed_inputs_gp=contributed_inputs_gp,
            contributed_inputs_lp=contributed_inputs_lp,
            period_label="year",
        )

    def _assemble(
        self,
        payload: PartnershipInputExt,
        w: dict,
        *,
        gp_irr: float,
        lp_irr: float,
        period: str,
        gp_cash_flows: list[float],
        lp_cash_flows: list[float],
        gp_cash_flows_monthly: list[float],
        lp_cash_flows_monthly: list[float],
        contributed_formula: str,
        contributed_inputs_gp: list[ValueInput],
        contributed_inputs_lp: list[ValueInput],
        period_label: str,
    ) -> PartnershipOutputExt:
        gp_additional = w["gp_additional"]
        lp_additional = w["lp_additional"]
        # Distributions are what the waterfall PAID (identical to Σ positive
        # flows when there is no call); a draw or call is a contribution.
        gp_distributions_total = w["gp_dist_total"]
        lp_distributions_total = w["lp_dist_total"]
        gp_contributed = w["gp_initial"] + gp_additional
        lp_contributed = w["lp_initial"] + lp_additional
        gp_em = gp_distributions_total / gp_contributed if gp_contributed else 0.0
        lp_em = lp_distributions_total / lp_contributed if lp_contributed else 0.0
        tier_allocations = w["tier_allocations"]
        total_distributed = gp_distributions_total + lp_distributions_total
        reconciles = _reconciles(tier_allocations, total_distributed)
        promote_total = w["promote_total"]

        gp_return = PartnerReturn(
            partner="GP",
            contributed_equity=gp_contributed,
            distributions=gp_distributions_total,
            irr=gp_irr,
            equity_multiple=gp_em,
        )
        lp_return = PartnerReturn(
            partner="LP",
            contributed_equity=lp_contributed,
            distributions=lp_distributions_total,
            irr=lp_irr,
            equity_multiple=lp_em,
        )
        prov = _partnership_provenance(
            gp=gp_return,
            lp=lp_return,
            gp_irr_flows=w["gp_cf"],
            lp_irr_flows=w["lp_cf"],
            promote=promote_total,
            tier_allocations=tier_allocations,
            total_distributed=total_distributed,
            contributed_formula=contributed_formula,
            contributed_inputs_gp=contributed_inputs_gp,
            contributed_inputs_lp=contributed_inputs_lp,
            period_label=period_label,
            gp_additional=gp_additional,
            lp_additional=lp_additional,
            total_contributions=gp_contributed + lp_contributed,
        )

        return PartnershipOutputExt(
            deal_id=payload.deal_id,
            gp=gp_return,
            lp=lp_return,
            promote_earned=promote_total,
            period=period,
            gp_cash_flows=gp_cash_flows,
            lp_cash_flows=lp_cash_flows,
            gp_cash_flows_monthly=gp_cash_flows_monthly,
            lp_cash_flows_monthly=lp_cash_flows_monthly,
            promote_amount=promote_total,
            tier_allocations=tier_allocations,
            total_distributable=total_distributed,
            reconciles=reconciles,
            catch_up_amount=w["catch_up_amount"],
            gp_additional_contributions=gp_additional,
            lp_additional_contributions=lp_additional,
            total_contributions=gp_contributed + lp_contributed,
            provenance=apply_states(prov),
        )


__all__ = [
    "NO_PARTNERSHIP_TERMS_REASON",
    "NO_WATERFALL_REASON",
    "PartnershipEngine",
    "PartnershipInputExt",
    "PartnershipOutputExt",
    "TierAllocation",
    "promote_tier_label",
]


# Keep canonical types importable from this module.
_ = (PartnershipInput,)
