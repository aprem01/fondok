"""Partnership engine — JV waterfall, promote tiers, GP/LP returns split.

Implements an annual European-style waterfall:

    Tier 0  Return of contributed capital, pro-rata
    Tier 1  Preferred return (e.g. 8%) on unreturned capital, pro-rata
    Tier 2+ Promote tiers — pari passu (FON-146): the GP takes the tier's
            promote share off the top and the rest goes to every member
            pro-rata to capital (the GP's co-invest earns what LP capital
            earns), until cumulative LP IRR meets the next hurdle, then
            move to the next tier

Annual cash flows are walked year-by-year so cumulative LP IRR controls
which tier the residual lands in.

FON-66: the same walk runs on the MONTHLY levered series when the Returns
engine publishes one (``period="monthly"``), on the SAME nominal ``t = m / 12``
month grid the Returns engine solves the deal IRR on — so a partner IRR and
the deal IRR share their timing and an LP can reconcile the two. The
preferred return then accrues ``pref / 12`` on the capital outstanding each
month: on a constant balance twelve months sum to the annual definition
(``unreturned × pref``); capital returned mid-year stops accruing from that
month, so the year's accrual is lower than the annual path's top-of-year
accrual on the opening balance. Only a deal whose flows all land at year-ends
reproduces the annual result exactly. The output carries the same rows (ROC,
pref, catch-up, promote tiers) plus the deal-year roll-up of the partner flows
— exactly as many years as the Returns engine's annual series — so the Year N
schedule and the cash-flow statement keep the annual shape.

FON-67 (D3): a deficit period on EITHER path is funded by a dated pro-rata
capital call (by ownership split) — a negative partner cash flow that adds to
unreturned capital (the pref accrues on it). The output reports the partner
``*_additional_contributions`` and ``total_contributions`` so Cash Flow →
Partnership → Returns carry one canonical treatment of additional equity.
"""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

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
    # The equity drawn AT CLOSE on the annual walk — the Returns annual
    # series' own Year 0 (``-returns.cash_flows[0]``). It is ``total_equity``
    # on most deals and less on a deal with deferred capital, whose year rows
    # in ``cash_flows`` already carry the later draws: charging the full
    # equity at close as well would count that capital twice. None → the
    # close draw is ``total_equity``. (The monthly walk reads its close draw
    # from ``cash_flows_monthly[0]``.)
    close_equity: Annotated[float, Field(ge=0)] | None = None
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
    # FON-66/67 — acquisition close date (ISO), carried for provenance only.
    # The monthly waterfall runs on the nominal ``t = m / 12`` month grid the
    # deal IRR is solved on (Returns), so the calendar does not move the
    # partner IRRs or the preferred-return accrual — a partner IRR and the deal
    # IRR differ by the waterfall alone, never by day counts.
    close_date: str | None = None
    # FON-67 — the Returns engine's acquisition month offset (0–11): the month
    # grid's year boundaries sit at ``12k − offset`` (a mid-year close on a
    # calendar-year model gets a stub Year 1), and the deal-year roll-up of
    # the partner flows uses the same boundaries so the Year N schedule and
    # the cash-flow statement's distribution rows line up with Returns' annual
    # series. 0 = hold years from the close (every deal with a close date).
    acquisition_month_offset: Annotated[int, Field(ge=0, le=11)] = 0
    # The hold in years — how many rows the Returns engine's annual series has.
    # Set by the runner; the deal-year roll-up of a monthly run then has
    # exactly this many rows (the sale folded into the last). None → the
    # count comes from the annual series the input carries (``cash_flows``,
    # one row per year). A ONE-element ``cash_flows`` is the runner's
    # placeholder for a Returns run that published no annual series, not a
    # one-year hold, so without ``hold_years`` it (and an empty series) makes
    # the roll-up run to the last month of the stream. A genuine one-year
    # monthly run must pass ``hold_years=1``; the runner always does.
    hold_years: Annotated[int, Field(ge=1)] | None = None

    @model_validator(mode="after")
    def _ownership_adds_up(self) -> PartnershipInputExt:
        """The two ownership shares are one split. A pair that does not add up
        to 100% is refused here so no step of the waterfall has to rescale it."""
        problem = ownership_sum_error(self.gp_equity_pct, self.lp_equity_pct)
        if problem is not None:
            raise ValueError(problem)
        return self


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
    # Partner flows by DEAL YEAR (index 0 = Year 1; the close draw excluded) on
    # both paths — the Year N schedule and the cash-flow statement read these.
    # On a monthly run they are the roll-up of ``*_monthly`` on the Returns
    # engine's year boundaries (``12k − acquisition_month_offset``), with as
    # many rows as Returns' annual series and the sale folded into the last.
    gp_cash_flows: list[float] = Field(default_factory=list)
    lp_cash_flows: list[float] = Field(default_factory=list)
    # FON-131 — the same deal years, GROSS: what each partner paid in (deficit
    # draws and capital calls, >= 0) and what the waterfall paid out (>= 0),
    # kept apart. ``*_cash_flows`` above is their NET (distribution less
    # contribution), which a year holding both a distribution and a call shows
    # as one smaller number; the Partner Cash Flows table reads these instead,
    # so its distribution columns sum to ``gp.distributions`` /
    # ``lp.distributions``. Same rows as ``*_cash_flows`` (the close draw
    # excluded), and row by row ``gross_distributions - gross_contributions ==
    # cash_flows``. The net streams stay for the IRRs and every other reader.
    gp_gross_contributions: list[float] = Field(default_factory=list)
    lp_gross_contributions: list[float] = Field(default_factory=list)
    gp_gross_distributions: list[float] = Field(default_factory=list)
    lp_gross_distributions: list[float] = Field(default_factory=list)
    # Review 2026-11-29 (third pass) — the deal year (1-based, a row index + 1
    # into ``gp_cash_flows`` / ``lp_cash_flows``) the sale lands in. On a
    # monthly run with an off-cycle exit the roll-up has zero rows AFTER the
    # sale (Returns' annual series keeps one row per hold year), so the last
    # row is not the exit; the Partnership tab's "Exit distributions" and the
    # "/ Exit" row read this instead. On an annual run it is the last row.
    # None when the series is empty.
    exit_year: Annotated[int, Field(ge=1)] | None = None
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
    # FON-141 — the deal-level equity multiple that TIES to this output's own
    # totals: ``total_distributable ÷ total_contributions``. It is the
    # Partnership tab's deal-level multiple. It is NOT the Returns engine's
    # headline ``equity_multiple``, which is struck on the deal's cash flow to
    # equity before the partnership split and can differ when the hold has
    # capital calls. None when nothing was contributed (no ratio to state).
    deal_equity_multiple: float | None = None
    # The rule this run split the promote tiers by, stamped by the engine on
    # every run. ``None`` only on an envelope saved before the stamp existed:
    # those were split by class (a tier's GP figure was the GP's whole take),
    # and the tab and the workbook keep the earlier wording beside them until a
    # re-run. Never inferred from which other fields an envelope carries.
    waterfall_convention: Literal["pari_passu"] | None = None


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
    deal_equity_multiple: float | None = None,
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
            formula="promote_earned = GP catch-up + Σ (tier cash x tier GP promote share)",
            note=(
                "GP carried interest, taken off the top of each promote tier "
                "before the rest is shared pro-rata to capital (pari passu). "
                "The GP's co-invest share of a tier is not promote."
            ),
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

    # FON-141 — the deal-level multiple on this output's own totals.
    if deal_equity_multiple is not None:
        prov["deal_equity_multiple"] = ValueTrace(
            value=deal_equity_multiple,
            formula="deal_equity_multiple = total_distributable ÷ total_contributions",
            inputs=[
                ValueInput(name="total_distributable", value=total_distributed, traces_to="total_distributable"),
                ValueInput(name="total_contributions", value=total_contributions, traces_to="total_contributions"),
            ],
            note=(
                "Total distributions divided by total contributions, the two totals "
                "of this waterfall. The Returns equity multiple is struck on the deal's "
                "cash flow to equity before the partnership split, so it can differ "
                "when the hold has capital calls."
            ),
        )

    # Dollar-waterfall rows ("Allocation of Projected Proceeds").
    for i, tier in enumerate(tier_allocations):
        prov[f"tier_allocations[{i}].gp_amount"] = ValueTrace(
            value=tier.gp_amount,
            formula=(
                f"gp_amount = GP promote + GP co-invest share of the '{tier.label}' tier's distributed cash"
                if tier.kind == "promote"
                else f"gp_amount = GP share of the '{tier.label}' tier's distributed cash"
            ),
            note=f"{tier.kind} tier.",
        )
        prov[f"tier_allocations[{i}].lp_amount"] = ValueTrace(
            value=tier.lp_amount,
            formula=(
                f"lp_amount = LP pro-rata share of the '{tier.label}' tier's cash after the GP promote"
                if tier.kind == "promote"
                else f"lp_amount = LP share of the '{tier.label}' tier's distributed cash"
            ),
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


# The promote-tier rule every run is computed under and stamped with (FON-146).
WATERFALL_CONVENTION: Literal["pari_passu"] = "pari_passu"

# The GP and LP ownership shares are one two-party split: they must add up to
# 100%. Anything past this rounding allowance is refused in words, never
# rescaled, so every step of the waterfall divides by the same shares.
OWNERSHIP_SUM_TOLERANCE = 0.0005


def ownership_sum_error(gp_pct: float, lp_pct: float) -> str | None:
    """The plain-English refusal when the two ownership shares do not add up to
    100% (beyond rounding), else ``None``. The one check the terms resolver and
    the engine input both use."""
    total = gp_pct + lp_pct
    if abs(total - 1.0) <= OWNERSHIP_SUM_TOLERANCE:
        return None
    shown = f"{total * 100:.2f}".rstrip("0").rstrip(".")
    return f"GP and LP ownership must add up to 100%. They add up to {shown}%."


def ownership_range_error(gp_pct: float | None, lp_pct: float | None) -> str | None:
    """The plain-English refusal when a stored ownership share is not a
    fraction between 0 and 1 (a share typed as 10 instead of 0.10 lands here),
    else ``None``. Checked before the sum so the analyst is told which value
    is out of range rather than that the pair adds up to 10000%."""
    problems = [
        f"{name} ownership must be between 0% and 100%."
        for name, value in (("GP", gp_pct), ("LP", lp_pct))
        if value is not None and not 0.0 <= value <= 1.0
    ]
    return " ".join(problems) or None


def _capital_shares(gp_pct: float, lp_pct: float) -> tuple[float, float]:
    """Each class's share of the members' capital (FON-146): the ownership
    split. The input is refused unless the two add up to 100%, so this only
    removes rounding dust (33.33% + 66.67% and the like); the SAME pair then
    drives the capital draws, the capital calls and every tier."""
    total = gp_pct + lp_pct
    if total == 1.0 or total <= 0.0:
        return gp_pct, lp_pct
    return gp_pct / total, lp_pct / total


def _pari_passu_split(
    dist: float, tier: WaterfallTier, gp_cap: float, lp_cap: float
) -> tuple[float, float, float]:
    """``(promote, gp_total, lp_total)`` of ``dist`` dollars run through a
    promote tier, pari passu (FON-146).

    The GP takes the tier's promote (``gp_split``) off the top; the remainder
    (``lp_split``) goes to all members pro-rata to capital, so the GP's
    co-invest earns exactly what LP capital earns. On an 80 / 20 tier with a
    10% co-invest the GP receives 20% + 10% of 80% = 28% and the LP 72%.
    ``gp_total`` already includes the promote; the three satisfy
    ``gp_total + lp_total == dist``.
    """
    promote = dist * tier.gp_split
    to_capital = dist * tier.lp_split
    lp_share = to_capital * lp_cap
    gp_share = promote + to_capital * gp_cap
    return promote, gp_share, lp_share


def _monthly_pref_accrual(pref_rate: float, n: int) -> list[float]:
    """Per-month preferred-return accrual rate on unreturned capital (FON-66):
    ``pref / 12`` every month after the close (index 0 accrues nothing).

    The annual path accrues ``unreturned × pref`` once a year, on the opening
    balance, and never compounds accrued-but-unpaid pref. The monthly path
    keeps that definition on the month grid with simple monthly accrual on the
    capital outstanding each month: twelve months on a constant balance sum to
    ``unreturned × pref`` exactly, whether or not the months carry cash flows,
    and unpaid pref never compounds. Capital returned mid-year stops accruing
    from that month, so such a year accrues less than the annual path's
    top-of-year figure. (An earlier cut accrued
    ``(1 + pref)^(days/365) − 1`` with the compounding base reset at every
    cash-flow month, so a deal paying a distribution every month accrued ~9.6%
    for a 10% pref and the shortfall was paid to the LP out of the GP's
    co-invest — review finding, 2026-11-29.)
    """
    if n <= 0:
        return []
    return [0.0] + [pref_rate / 12.0] * (n - 1)


def _rollup_by_year(stream: list[float], offset: int = 0, years: int | None = None) -> list[float]:
    """Deal-year buckets of a monthly partner stream (index 0 = close, excluded).

    Year boundaries sit at ``12k − offset`` — the same month → year mapping
    the Returns engine's annual series uses (``acquisition_month_offset``;
    FON-67): with offset 0, months 1–12 → Year 1, 13–24 → Year 2, …; with a
    mid-year close on a calendar-year model, Year 1 is the stub to the first
    year-end. ``years`` is the number of rows the Returns annual series has
    (the hold): the result has exactly that many entries — months past the
    last year-end (the sale month on an offset deal) fold into the final year,
    the way Returns books the sale in Year ``hold``, and a series that ends
    early (an off-cycle exit) leaves the later years at zero. Without
    ``years`` the buckets run to the last month. This is what the Year N
    schedule and the cash-flow statement read on a monthly run, so they keep
    the annual path's shape and sit beside Returns' columns one for one.
    (Review 2026-11-29: an earlier cut gave an offset deal ``hold + 1``
    buckets, so its distribution rows could never tie.)
    """
    off = max(0, min(11, int(offset)))
    out: list[float] = [0.0] * years if years and years > 0 else []
    last = len(out) - 1
    for m in range(1, len(stream)):
        y = (m + off - 1) // 12
        if last >= 0:
            y = min(y, last)
        while y >= len(out):
            out.append(0.0)
        out[y] += stream[m]
    return out


def _exit_deal_year(stream: list[float], offset: int = 0, years: int | None = None) -> int | None:
    """The deal year (1-based) the sale lands in, on the same ``12k − offset``
    boundaries as :func:`_rollup_by_year`: the last month of the monthly
    stream (index 0 = close) that carries cash — the sale month on every
    Returns series — clamped to the roll-up's row count. On an off-cycle exit
    (month 30 of a 5-year hold) that is Year 3, not the last row, which the
    roll-up leaves at zero. None when the stream has no month after the close.
    (Review 2026-11-29, third pass: the tab read the LAST row as the exit.)
    """
    if len(stream) < 2:
        return None
    last = len(stream) - 1
    for m in range(len(stream) - 1, 0, -1):
        if stream[m] != 0:
            last = m
            break
    off = max(0, min(11, int(offset)))
    year = (last + off - 1) // 12 + 1
    if years and years > 0:
        year = min(year, years)
    return max(1, year)


class PartnershipEngine(BaseEngine[PartnershipInputExt, PartnershipOutputExt]):
    """Distribute cash through a tiered preferred-return waterfall.

    One walk serves both periods (FON-66): the annual path runs it over the
    yearly series (period 0 = the close equity), the monthly path over the
    levered monthly series (period 0 = the close draw) with ``pref / 12``
    monthly accrual and IRRs solved on the same nominal ``m / 12`` month grid
    as the deal IRR. Every tier — return of capital, preferred return, GP
    catch-up, the IRR-hurdle promote bands — is the same code, so the two
    paths reproduce each other exactly wherever the timing is the same.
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
        # One pair of shares for the whole walk: draws, calls and tiers.
        gp_pct, lp_pct = _capital_shares(payload.gp_equity_pct, payload.lp_equity_pct)
        # FON-146 — pari passu. A tier's ``gp_split`` is the PROMOTE: it comes
        # off the top of the band, and the remainder (``lp_split``) goes to
        # every member pro-rata to capital, the GP's co-invest included. With
        # no GP co-invest the capital share is 100% LP and every figure equals
        # the class-split result exactly.
        gp_cap, lp_cap = gp_pct, lp_pct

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
        # FON-131 — the gross halves of ``gp_cf`` / ``lp_cf``, period by period:
        # what each partner paid in and what the waterfall paid out.
        gp_in: list[float] = []
        lp_in: list[float] = []
        gp_out: list[float] = []
        lp_out: list[float] = []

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
        # GP's promote share — the first tier that actually carries a promote
        # (the lowest hurdle is usually a 0% promote preferred band). Only used
        # when ``catch_up`` is set.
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
                gp_in.append(gp_c + gp_call)
                lp_in.append(lp_c + lp_call)
                gp_out.append(0.0)
                lp_out.append(0.0)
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
            # FON-146 left this target unchanged: the pari passu decision covers
            # the promote tiers, and the catch-up is still measured against the
            # LP's preferred return alone. (Measuring it against the pref paid
            # to ALL capital, the GP co-invest's included, would make the promote
            # exactly ``carry`` of all profit; that is a separate decision.)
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
                    in_progress = _lp_take + dist * _tier.lp_split * lp_cap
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
                tier_promote, gp_share, lp_share = _pari_passu_split(
                    dist, tier, gp_cap, lp_cap
                )
                promote_total += tier_promote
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
                tier_promote, gp_share, lp_share = _pari_passu_split(
                    remaining, top, gp_cap, lp_cap
                )
                promote_total += tier_promote
                gp_take += gp_share
                lp_take += lp_share
                remaining = 0.0
                _slot = alloc_promote.setdefault(top.label, [0.0, 0.0])
                _slot[0] += gp_share
                _slot[1] += lp_share

            gp_cf.append(gp_take - gp_call if gp_call else gp_take)
            lp_cf.append(lp_take - lp_call if lp_call else lp_take)
            gp_in.append(gp_call)
            lp_in.append(lp_call)
            gp_out.append(gp_take)
            lp_out.append(lp_take)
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
            "gp_in": gp_in,
            "lp_in": lp_in,
            "gp_out": gp_out,
            "lp_out": lp_out,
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
        accrued ``pref / 12`` a month and the partner IRRs solved on the same
        nominal ``t = m / 12`` month grid the Returns engine solves the deal
        IRR on (``monthly_cashflow.xirr``). The deal-year roll-up has one row
        per hold year — ``hold_years`` from the runner, else the row count of
        the annual series the input carries when it is a real series (more
        than one row; a one-row ``cash_flows`` is the runner's placeholder and
        the roll-up then runs to the last month of the stream)."""
        flows = [float(x) for x in payload.cash_flows_monthly]
        calls = list(payload.capital_calls_monthly)
        accrual = _monthly_pref_accrual(payload.pref_rate, len(flows))
        times = [m / 12.0 for m in range(len(flows))]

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
        # The Returns annual series has one row per hold year; the roll-up
        # sits beside it one for one. ``hold_years`` when the runner said it,
        # else the annual series the input already carries (``cash_flows`` is
        # that series — one row per year), so no caller can fall back to the
        # run-to-last-month shape by forgetting an optional field (review
        # 2026-11-29, third pass). A one-element ``cash_flows`` is the
        # runner's synthesized placeholder when Returns published no annual
        # series, not a row count: then the roll-up runs to the last month
        # rather than collapsing the whole stream into one row (fourth pass).
        years = payload.hold_years or (
            len(payload.cash_flows) if len(payload.cash_flows) > 1 else None
        )
        return self._assemble(
            payload,
            w,
            gp_irr=gp_irr,
            lp_irr=lp_irr,
            period="monthly",
            gp_cash_flows=_rollup_by_year(gp_cf, payload.acquisition_month_offset, years),
            lp_cash_flows=_rollup_by_year(lp_cf, payload.acquisition_month_offset, years),
            # FON-131 — the gross streams on the same year boundaries.
            gross_by_year={
                k: _rollup_by_year(w[k], payload.acquisition_month_offset, years)
                for k in ("gp_in", "lp_in", "gp_out", "lp_out")
            },
            exit_year=_exit_deal_year(flows, payload.acquisition_month_offset, years),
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
        close_draw = (
            payload.total_equity if payload.close_equity is None else payload.close_equity
        )
        # Named for what it is only when it is not the sized equity, so every
        # other deal's provenance is unchanged.
        close_is_total = close_draw == payload.total_equity
        close_name = "total_equity" if close_is_total else "close_equity"
        close_source = "capital.equity_amount" if close_is_total else "returns.cash_flows"
        flows = [-close_draw] + [float(x) for x in payload.cash_flows]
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
            ValueInput(name=close_name, value=close_draw, traces_to=close_source),
            ValueInput(
                name="gp_equity_pct",
                value=payload.gp_equity_pct,
                assumption_key="gp_equity_pct",
            ),
        ]
        contributed_inputs_lp = [
            ValueInput(name=close_name, value=close_draw, traces_to=close_source),
            ValueInput(
                name="lp_equity_pct",
                value=payload.lp_equity_pct,
                assumption_key="lp_equity_pct",
            ),
        ]
        if has_additional:
            contributed_formula = (
                f"contributed_equity = {close_name} × equity_pct + additional_contributions"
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
            contributed_formula = f"contributed_equity = {close_name} × equity_pct"
        return self._assemble(
            payload,
            w,
            gp_irr=gp_irr,
            lp_irr=lp_irr,
            period="annual",
            gp_cash_flows=gp_cf[1:],
            lp_cash_flows=lp_cf[1:],
            gross_by_year={k: w[k][1:] for k in ("gp_in", "lp_in", "gp_out", "lp_out")},
            # Year-end flows: the sale is the last year of the series.
            exit_year=len(payload.cash_flows) or None,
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
        gross_by_year: dict[str, list[float]],
        exit_year: int | None,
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
        # FON-141 — total distributions over total contributions, so the
        # Partnership tab's deal-level multiple ties to the totals beside it.
        total_contributed = gp_contributed + lp_contributed
        deal_equity_multiple = (
            total_distributed / total_contributed if total_contributed > 0 else None
        )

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
            deal_equity_multiple=deal_equity_multiple,
        )

        return PartnershipOutputExt(
            deal_id=payload.deal_id,
            gp=gp_return,
            lp=lp_return,
            promote_earned=promote_total,
            period=period,
            gp_cash_flows=gp_cash_flows,
            lp_cash_flows=lp_cash_flows,
            gp_gross_contributions=gross_by_year["gp_in"],
            lp_gross_contributions=gross_by_year["lp_in"],
            gp_gross_distributions=gross_by_year["gp_out"],
            lp_gross_distributions=gross_by_year["lp_out"],
            exit_year=exit_year,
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
            deal_equity_multiple=deal_equity_multiple,
            waterfall_convention=WATERFALL_CONVENTION,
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
