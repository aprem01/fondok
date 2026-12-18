"""FON-146 — the promote tiers are pari passu by default.

Decision (QA lead, 2026-12-17): in every promote tier the GP takes its promote
share off the top and the remainder goes to ALL members pro-rata to their
capital, so the GP's co-invest earns exactly what LP capital earns. Until this
change a tier's GP share was the GP's whole take of the band (class split), so
a 10% co-invest earned nothing beside a 20% promote.

Every expected figure below is worked by hand in the comments, not copied from
engine output.
"""

from __future__ import annotations

import random
from uuid import uuid4

import pytest
from fondok_schemas.partnership import WaterfallTier

from app.engines.partnership import (
    PartnershipEngine,
    PartnershipInputExt,
    _capital_shares,
    _pari_passu_split,
)


def _tier(label: str, hurdle: float, promote: float) -> WaterfallTier:
    return WaterfallTier(
        label=label, hurdle_rate=hurdle, gp_split=promote, lp_split=round(1.0 - promote, 6)
    )


_ONE_TIER = [_tier("Tier 1 (to 12%)", 0.12, 0.20)]
_TWO_TIERS = [_tier("Tier 1 (to 12%)", 0.12, 0.20), _tier("Tier 2 (>12%)", 0.20, 0.40)]


def _run(*, gp: float, tiers=None, catch_up: bool = False, **kw):
    fields: dict = dict(
        deal_id=uuid4(),
        total_equity=1_000_000.0,
        gp_equity_pct=gp,
        lp_equity_pct=round(1.0 - gp, 6),
        pref_rate=0.08,
        waterfall=tiers or _ONE_TIER,
        cash_flows=[1_500_000.0],
        catch_up=catch_up,
    )
    fields.update(kw)
    return PartnershipEngine().run(PartnershipInputExt(**fields))


def _rows(out) -> dict[str, tuple[float, float]]:
    return {t.label: (t.gp_amount, t.lp_amount) for t in out.tier_allocations}


# ─────────────────────────── the split itself ───────────────────────────


def test_pari_passu_split_of_one_band() -> None:
    """$100 through an 80 / 20 tier with a 10% co-invest: promote $20 off the
    top, then $80 pro-rata to capital → GP $8, LP $72. GP total $28."""
    promote, gp, lp = _pari_passu_split(100.0, _ONE_TIER[0], 0.10, 0.90)
    assert promote == pytest.approx(20.0)
    assert gp == pytest.approx(28.0)
    assert lp == pytest.approx(72.0)
    assert gp + lp == pytest.approx(100.0)


def test_capital_shares_are_the_ownership_split() -> None:
    assert _capital_shares(0.10, 0.90) == (0.10, 0.90)
    assert _capital_shares(0.0, 1.0) == (0.0, 1.0)
    # Rounding dust only (a pair that is off by more is refused before the walk).
    gp, lp = _capital_shares(0.3333, 0.6666)
    assert gp + lp == pytest.approx(1.0, abs=1e-12)
    assert gp / lp == pytest.approx(0.3333 / 0.6666)


# ───────────────── hand-computed waterfall, 10% co-invest ─────────────────


def test_single_tier_ten_pct_coinvest_hand_computed() -> None:
    """$1.0M equity (GP 10%), 8% pref, one 20% promote tier, $1.5M back in Year 1.

    Return of capital  1,000,000 → GP 100,000 / LP 900,000
    Preferred return      80,000 → GP   8,000 / LP  72,000
    Residual             420,000 → promote 84,000 to the GP; the other 336,000
                                   pro-rata → GP 33,600 / LP 302,400
    GP 225,600 (28% of the residual), LP 1,274,400, promote 84,000.
    """
    out = _run(gp=0.10)
    rows = _rows(out)
    assert rows["Return of Capital"] == pytest.approx((100_000.0, 900_000.0))
    assert rows["Preferred Return"] == pytest.approx((8_000.0, 72_000.0))
    assert rows["Tier 1 (to 12%)"] == pytest.approx((117_600.0, 302_400.0))
    assert out.gp.distributions == pytest.approx(225_600.0)
    assert out.lp.distributions == pytest.approx(1_274_400.0)
    assert out.promote_amount == pytest.approx(84_000.0)
    assert out.promote_earned == pytest.approx(84_000.0)
    # 28% of the residual, not 20%: the co-invest is paid beside the promote.
    assert rows["Tier 1 (to 12%)"][0] / 420_000.0 == pytest.approx(0.28)
    assert out.gp.equity_multiple == pytest.approx(2.256)
    assert out.lp.equity_multiple == pytest.approx(1.416)
    assert out.reconciles is True


def test_zero_coinvest_hand_computed() -> None:
    """No GP capital: ROC and pref are all LP, and the residual splits 20 / 80
    (promote 84,000 / LP 336,000) — the class split and pari passu coincide."""
    out = _run(gp=0.0)
    rows = _rows(out)
    assert rows["Return of Capital"] == (0.0, 1_000_000.0)
    assert rows["Preferred Return"] == (0.0, 80_000.0)
    assert rows["Tier 1 (to 12%)"] == pytest.approx((84_000.0, 336_000.0))
    assert out.gp.distributions == pytest.approx(84_000.0)
    assert out.lp.distributions == pytest.approx(1_416_000.0)
    assert out.promote_amount == pytest.approx(84_000.0)


def test_catch_up_ten_pct_coinvest_hand_computed() -> None:
    """The catch-up target is unchanged by FON-146: 20 / 80 of the LP's pref.

    ROC 1,000,000 (GP 100,000 / LP 900,000); pref 80,000 (GP 8,000 / LP 72,000).
    Catch-up target = 20 / 80 of the 72,000 LP pref = 18,000 → GP.
    Residual 402,000 → promote 80,400; 321,600 pro-rata → GP 32,160 / LP 289,440.
    Promote 98,400. GP 238,560, LP 1,261,440.
    """
    out = _run(gp=0.10, catch_up=True)
    rows = _rows(out)
    assert rows["GP Catch-Up"] == pytest.approx((18_000.0, 0.0))
    assert rows["Tier 1 (to 12%)"] == pytest.approx((112_560.0, 289_440.0))
    assert out.catch_up_amount == pytest.approx(18_000.0)
    assert out.promote_amount == pytest.approx(98_400.0)
    assert out.gp.distributions == pytest.approx(238_560.0)
    assert out.lp.distributions == pytest.approx(1_261_440.0)


def test_catch_up_zero_coinvest_hand_computed() -> None:
    """No co-invest: the catch-up base is the LP pref alone (80,000 → 20,000),
    then 400,000 splits 80,000 / 320,000. GP 100,000, LP 1,400,000."""
    out = _run(gp=0.0, catch_up=True)
    assert out.catch_up_amount == pytest.approx(20_000.0)
    assert out.gp.distributions == pytest.approx(100_000.0)
    assert out.lp.distributions == pytest.approx(1_400_000.0)
    assert out.promote_amount == pytest.approx(100_000.0)


def test_multi_tier_hurdle_is_tested_on_the_lp_irr_hand_computed() -> None:
    """Two tiers (20% promote to a 12% LP IRR, 40% above), 10% co-invest.

    After ROC + pref the LP holds 972,000 on 900,000. A 12% one-year LP IRR is
    1,008,000, so the LP needs 36,000 more; the LP keeps 0.80 * 0.90 = 72% of a
    Tier-1 dollar, so Tier 1 is 50,000: promote 10,000, GP co-invest 4,000,
    LP 36,000. The other 370,000 is Tier 2: promote 148,000; 222,000 pro-rata
    → GP 22,200 / LP 199,800. GP 292,200, LP 1,207,800, promote 158,000.
    """
    out = _run(gp=0.10, tiers=_TWO_TIERS)
    rows = _rows(out)
    assert rows["Tier 1 (to 12%)"] == pytest.approx((14_000.0, 36_000.0), abs=1.0)
    assert rows["Tier 2 (>12%)"] == pytest.approx((170_200.0, 199_800.0), abs=1.0)
    assert out.gp.distributions == pytest.approx(292_200.0, abs=1.0)
    assert out.lp.distributions == pytest.approx(1_207_800.0, abs=1.0)
    assert out.promote_amount == pytest.approx(158_000.0, abs=1.0)
    assert out.reconciles is True


def test_zero_promote_band_pays_all_capital_pro_rata() -> None:
    """A leading band with no promote ("preferred to 10%") is capital's alone,
    so it is shared by capital: the GP's co-invest takes its 10%, and with no
    promote anywhere the GP and the LP earn the same return."""
    tiers = [_tier("Preferred (to 10%)", 0.10, 0.0)]
    out = _run(gp=0.10, tiers=tiers)
    gp_amt, lp_amt = _rows(out)["Preferred (to 10%)"]
    assert gp_amt == pytest.approx(42_000.0)
    assert lp_amt == pytest.approx(378_000.0)
    assert out.promote_amount == 0.0
    assert out.gp.irr == pytest.approx(out.lp.irr)
    assert out.gp.equity_multiple == pytest.approx(out.lp.equity_multiple)


def test_coinvest_earns_what_lp_capital_earns() -> None:
    """The defining property: strip the promote out of the GP's cash and what
    is left is the co-invest's return, dollar for dollar the LP's per unit of
    capital (10% co-invest → one ninth of the LP's distributions)."""
    for catch_up in (False, True):
        out = _run(gp=0.10, tiers=_TWO_TIERS, catch_up=catch_up)
        coinvest = out.gp.distributions - out.promote_amount
        assert coinvest == pytest.approx(out.lp.distributions / 9.0, abs=0.01)


# ───────────── 0% co-invest equals the class-split result exactly ─────────────


def _class_split_reference(flows: list[float], pref: float, tiers, catch_up: bool):
    """An independent class-split walk for an ALL-LP capital stack, one period
    per year, single open-ended tier: the arithmetic the engine ran before
    FON-146, restated plainly so the equality below is not circular."""
    unreturned = -flows[0]
    accrued = 0.0
    pref_paid = 0.0
    caught = 0.0
    carry = tiers[0].gp_split
    gp_total = lp_total = 0.0
    for cash in flows[1:]:
        accrued += unreturned * pref
        roc = min(cash, unreturned)
        unreturned -= roc
        cash -= roc
        pay = min(cash, accrued)
        accrued -= pay
        cash -= pay
        pref_paid += pay
        cu = 0.0
        if catch_up:
            cu = min(cash, max(0.0, carry / (1.0 - carry) * pref_paid - caught))
            caught += cu
            cash -= cu
        gp_total += cu + cash * tiers[0].gp_split
        lp_total += roc + pay + cash * tiers[0].lp_split
    return gp_total, lp_total


@pytest.mark.parametrize("catch_up", [False, True])
def test_zero_coinvest_equals_the_class_split_exactly(catch_up: bool) -> None:
    """GP co-invest of 0% must equal the pre-change numbers exactly (no
    tolerance): with no GP capital the pro-rata remainder is 100% LP."""
    flows = [300_000.0, 250_000.0, 400_000.0, 1_900_000.0]
    out = _run(gp=0.0, catch_up=catch_up, cash_flows=flows)
    gp_ref, lp_ref = _class_split_reference([-1_000_000.0, *flows], 0.08, _ONE_TIER, catch_up)
    assert out.gp.distributions == gp_ref
    assert out.lp.distributions == lp_ref
    assert out.promote_amount == gp_ref
    assert out.gp.contributed_equity == 0.0


def test_zero_coinvest_multi_tier_is_the_tier_split() -> None:
    """All-LP capital on a multi-tier stack: every promote row is exactly the
    tier's stated split of the row's dollars, and the promote is every GP
    dollar."""
    out = _run(gp=0.0, tiers=_TWO_TIERS, cash_flows=[200_000.0, 2_400_000.0])
    for tier in _TWO_TIERS:
        row = next(t for t in out.tier_allocations if t.label == tier.label)
        assert row.gp_amount == row.total_amount * tier.gp_split or row.gp_amount == pytest.approx(
            row.total_amount * tier.gp_split, rel=1e-12
        )
    assert out.promote_amount == pytest.approx(out.gp.distributions, rel=1e-12)


# ─────────────────────── conservation of cash, every month ───────────────────────


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("gp", [0.0, 0.10, 0.35])
def test_every_month_distributes_exactly_the_cash_available(seed: int, gp: float) -> None:
    """Each month, GP + LP equals that month's levered cash flow: a positive
    month is distributed in full, a deficit month is called in full, and a
    month with a gross capital call nets to the flow. Nothing is created or
    lost by the pari passu split."""
    rng = random.Random(seed)
    months = 60
    flows = [-1_000_000.0]
    calls = [0.0]
    for m in range(1, months + 1):
        if m == months:
            flows.append(rng.uniform(1_200_000.0, 4_000_000.0))
            calls.append(0.0)
        elif rng.random() < 0.15:
            flows.append(-rng.uniform(1_000.0, 60_000.0))  # deficit month
            calls.append(0.0)
        elif rng.random() < 0.05:
            call = rng.uniform(10_000.0, 80_000.0)  # gross call, netted in the flow
            flows.append(rng.uniform(0.0, 30_000.0) - call)
            calls.append(call)
        else:
            flows.append(rng.uniform(0.0, 45_000.0))
            calls.append(0.0)
    out = _run(
        gp=gp,
        tiers=_TWO_TIERS,
        catch_up=bool(seed % 2),
        period="monthly",
        cash_flows=[1.0] * 5,
        cash_flows_monthly=flows,
        capital_calls_monthly=calls,
        hold_years=5,
    )
    assert len(out.gp_cash_flows_monthly) == len(flows)
    for m, cash in enumerate(flows):
        got = out.gp_cash_flows_monthly[m] + out.lp_cash_flows_monthly[m]
        assert got == pytest.approx(cash, abs=1e-6), (m, cash, got)
    # Paid out in total = every positive month plus the gross calls added back.
    paid = sum(max(0.0, f + c) for f, c in zip(flows, calls, strict=True))
    assert out.gp.distributions + out.lp.distributions == pytest.approx(paid, abs=1e-4)
    assert out.total_distributable == pytest.approx(paid, abs=1e-4)
    assert out.reconciles is True
    # Pari passu: net of promote, the co-invest earns the LP's dollars per unit of capital.
    if gp > 0:
        coinvest = out.gp.distributions - out.promote_amount
        assert coinvest / gp == pytest.approx(out.lp.distributions / (1.0 - gp), rel=1e-9)


def test_deficit_call_is_pro_rata_and_returned_pro_rata() -> None:
    """A deficit year is still called by ownership split, and that capital is
    returned pro-rata before any promote (unchanged by FON-146)."""
    out = _run(gp=0.10, cash_flows=[-200_000.0, 1_900_000.0])
    assert out.gp_additional_contributions == pytest.approx(20_000.0)
    assert out.lp_additional_contributions == pytest.approx(180_000.0)
    assert _rows(out)["Return of Capital"] == pytest.approx((120_000.0, 1_080_000.0))
    # Pref: 80,000 in Year 1 on 1.0M, 96,000 in Year 2 on 1.2M = 176,000.
    assert _rows(out)["Preferred Return"] == pytest.approx((17_600.0, 158_400.0))
    # Residual 1,900,000 - 1,200,000 - 176,000 = 524,000 → 28% / 72%.
    assert _rows(out)["Tier 1 (to 12%)"] == pytest.approx((146_720.0, 377_280.0))
    assert out.promote_amount == pytest.approx(104_800.0)
