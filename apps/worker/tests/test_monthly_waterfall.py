"""Monthly IRR-hurdle waterfall (FON-66/67)."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.engines.partnership import (
    PartnershipEngine,
    PartnershipInputExt,
    _monthly_period_days,
)
from fondok_schemas.partnership import WaterfallTier

_TIERS = [
    WaterfallTier(label="Pref", hurdle_rate=0.10, gp_split=0.0, lp_split=1.0),
    WaterfallTier(label="T2", hurdle_rate=0.15, gp_split=0.20, lp_split=0.80),
    WaterfallTier(label="T3", hurdle_rate=0.20, gp_split=0.25, lp_split=0.75),
    WaterfallTier(label="T4", hurdle_rate=0.25, gp_split=0.25, lp_split=0.75),
    WaterfallTier(label="T5", hurdle_rate=0.30, gp_split=0.25, lp_split=0.75),
    WaterfallTier(label="T6", hurdle_rate=0.50, gp_split=0.50, lp_split=0.50),
]


def _mk(**kw):
    base = dict(
        deal_id=uuid4(), total_equity=19_968_776, gp_equity_pct=0.10,
        lp_equity_pct=0.90, pref_rate=0.10, waterfall=_TIERS, cash_flows=[1, 1, 1, 1, 1],
    )
    base.update(kw)
    return PartnershipInputExt(**base)


def test_annual_default_is_used_without_monthly_flows():
    out = PartnershipEngine().run(_mk(cash_flows=[5e6, 5e6, 5e6, 5e6, 40e6]))
    assert out.gp.contributed_equity > 0 and out.lp.contributed_equity > 0


def test_monthly_pref_subordinates_gp_below_hurdle():
    # A deal that just clears the 10% pref: the GP (0/100 pref tier) earns
    # nothing until the LP is past pref, so promote is small / zero.
    mcf = [-19_968_776.0] + [0.0] * 59 + [22_000_000.0]
    out = PartnershipEngine().run(_mk(period="monthly", cash_flows_monthly=mcf))
    # LP got its capital + ~pref; GP promote is minimal.
    assert out.lp.equity_multiple > 1.0
    assert out.promote_earned >= 0.0
    assert out.gp.contributed_equity == 19_968_776 * 0.10


def test_monthly_promote_grows_with_upside():
    low = PartnershipEngine().run(
        _mk(period="monthly", cash_flows_monthly=[-19_968_776.0] + [0.0] * 59 + [30e6])
    )
    high = PartnershipEngine().run(
        _mk(period="monthly", cash_flows_monthly=[-19_968_776.0] + [0.0] * 59 + [60e6])
    )
    # More upside → more promote to the GP and a higher GP multiple.
    assert high.promote_earned > low.promote_earned
    assert high.gp.equity_multiple > low.gp.equity_multiple


def test_actual_365_period_days_from_month_end_close():
    # A 9/30 close → successive month-ends: Oct 31 (31d), Nov 30 (30d), Dec 31 (31d)…
    days = _monthly_period_days("2025-09-30", 6)
    assert days[0] == 0.0
    assert days[1:6] == [31.0, 30.0, 31.0, 31.0, 28.0]


def test_actual_365_pref_matches_institutional_convention():
    # Begin*(1+10%)^(31/365)-Begin on $13.305M ≈ $108.1K (the Kimpton model's
    # actual/365 accrual), materially below a naive 10%/12 = ~$110.9K.
    days = _monthly_period_days("2025-09-30", 2)
    bal = 13_305_000.0
    accr = bal * (1.10) ** (days[1] / 365.0) - bal
    assert abs(accr - 108_139) < 5
    assert accr < bal * (0.10 / 12)  # strictly less than simple monthly


def test_no_close_date_falls_back_to_nominal_months():
    days = _monthly_period_days(None, 4)
    assert days[0] == 0.0
    assert all(abs(d - 365.0 / 12.0) < 1e-9 for d in days[1:])


def test_monthly_contributions_fund_pro_rata():
    # Two equity draws (close + a later renovation draw) split 90/10.
    mcf = [-14_000_000.0] + [0.0] * 5 + [-6_000_000.0] + [0.0] * 53 + [45e6]
    out = PartnershipEngine().run(_mk(period="monthly", cash_flows_monthly=mcf))
    assert round(out.gp.contributed_equity) == round(20_000_000 * 0.10)
    assert round(out.lp.contributed_equity) == round(20_000_000 * 0.90)


# FON-67 — the Kimpton Angler's source model's actual levered cash flow (its
# Waterfall tab, row 24: a 9/30/2025 close, front-loaded 2026 renovation draws,
# a month-30 refinance cash-out, second-phase draws, and a month-52 sale). The
# source model's own reported DEAL-level returns are the golden targets: Deal
# Levered 39.5855% / 2.4727x. Its partner split (LP 36.236% / 2.192x, GP
# 57.671% / 5.00x) is NOT a target — see ``test_kimpton_source_model_reconciles``.
_KIMPTON_LEVERED_CF = [
    -14783049.1, 126557.56, 111906.6, 103035.4, -568556.76, -608617.82,
    -607140.53, -617000.57, -629189.81, -574184.26, -553565.51, -478990.93,
    262457.56, 309944.49, 284896.12, 264609.11, 176409.75, 110239.05,
    110996.97, 92929.91, 71858.51, 156015.64, 188274.29, 308635.24, 289564.19,
    339920.74, 312875.43, 290016.12, 195354.4, 124323.88, 27666058.85,
    -74629.93, -97540.19, -7896.74, 26217.77, 154620.29, 129212.54, 182200.02,
    153353.86, 128960.64, 28580.97, -46777.62, -46407.66, -67242.43, -91426.02,
    3502.66, 39646.0, 175521.2, 171181.05, 192061.34, 160173.07, 133183.66,
    15512362.32, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
    0.0, 0.0, 0.0, 0.0, 0.0,
]


def test_kimpton_source_model_reconciles():
    """The Kimpton source model's levered flows through the monthly waterfall,
    under the PRO-RATA co-invest convention Sam decided on 2026-11-27.

    Convention (Sam, 2026-11-27): return of capital and the preferred return go
    to ALL contributed equity pro-rata — the GP co-invest is pari passu with the
    LP — and the promote is paid on top through the IRR-hurdle bands. The same
    ``_walk`` serves the annual and the monthly path, so this is also the
    annual rule on monthly timing.

    The source model (Sam's Kimpton workbook) used a different co-invest
    convention: it paid the GP's 10% co-invest ONLY through the promote bands
    (its "LP" balance was the 90% and the GP earned nothing in the band to
    10%), reporting LP 36.2362% / 2.192x and GP 57.6714% / 5.00x. Until
    2026-11-27 this test pinned those figures; the pro-rata figures below
    replace them. The deal-level IRR / EM / peak equity are convention-free and
    still reconcile to the source model.

    Pinned pro-rata figures (engine output on these flows, 2026-11-27, to six
    decimals): LP IRR 0.342280 / 2.149904x, GP IRR 0.712407 / 5.377404x. The
    GP's co-invest shares the ROC and the pref (LP ~2 pts below the source
    split) while its promote dollars are unchanged (GP ~14 pts above). A move
    in these four numbers means the convention moved — not a tolerance to
    widen.
    """
    from app.engines.monthly_cashflow import xirr as _xirr_tuples

    cf = _KIMPTON_LEVERED_CF
    draws = sum(-x for x in cf if x < 0)
    dist = sum(x for x in cf if x > 0)

    # Deal-level levered IRR (nominal m/12 — the engine's own basis) and EM /
    # peak reconcile to the source model within a rounding error.
    deal_irr = _xirr_tuples([(m / 12.0, v) for m, v in enumerate(cf)])
    assert abs(deal_irr - 0.395855) < 0.001, deal_irr
    assert abs(dist / draws - 2.472654) < 0.001
    assert abs(draws - 19_852_216) < 1.0  # peak equity == sum of the draws

    out = PartnershipEngine().run(
        _mk(
            total_equity=draws,
            period="monthly",
            cash_flows_monthly=cf,
            close_date="2025-09-30",
        )
    )
    assert out.period == "monthly"

    # The pro-rata convention, pinned to four decimals (replaces the source
    # model's LP 36.2362% / 2.192x, GP 57.6714% / 5.00x — see the docstring).
    assert out.lp.irr == pytest.approx(0.3423, abs=5e-5), out.lp.irr
    assert out.lp.equity_multiple == pytest.approx(2.1499, abs=5e-5), out.lp.equity_multiple
    assert out.gp.irr == pytest.approx(0.7124, abs=5e-5), out.gp.irr
    assert out.gp.equity_multiple == pytest.approx(5.3774, abs=5e-5), out.gp.equity_multiple

    # Ordering the convention implies: the LP sits below the deal, the GP above.
    assert out.lp.irr < deal_irr < out.gp.irr, (out.lp.irr, deal_irr, out.gp.irr)
    assert out.lp.equity_multiple < dist / draws < out.gp.equity_multiple
    # Contributions are the actual draws (close + later draws), by ownership.
    assert abs(out.gp.contributed_equity - draws * 0.10) < 1.0
    assert abs(out.lp.contributed_equity - draws * 0.90) < 1.0
    # Pari passu: the GP co-invest takes its 10% of the return of capital and
    # of the preferred return — the pro-rata rule, visible in the tier rows.
    roc, pref = out.tier_allocations[0], out.tier_allocations[1]
    assert (roc.kind, pref.kind) == ("return_of_capital", "preferred")
    assert roc.gp_amount == pytest.approx(0.10 * roc.total_amount, rel=1e-9)
    assert pref.gp_amount == pytest.approx(0.10 * pref.total_amount, rel=1e-9)
    assert roc.total_amount == pytest.approx(draws, abs=1.0)
    # Then the promote bands, in hurdle order — the same rows the annual path reports.
    kinds = [t.kind for t in out.tier_allocations]
    assert all(k == "promote" for k in kinds[2:]) and len(kinds) > 2
    # Conservation: every distributed dollar lands with exactly one of LP/GP.
    assert out.reconciles
    assert abs((out.lp.distributions + out.gp.distributions) - dist) < 1.0
    # The hold-year roll-up and the monthly stream carry the same dollars.
    assert len(out.gp_cash_flows_monthly) == len(cf)
    assert abs(sum(out.gp_cash_flows) - sum(out.gp_cash_flows_monthly[1:])) < 1e-6
    assert len(out.gp_cash_flows) == (len(cf) - 1 + 11) // 12


# ─────────────── FON-66 — monthly ≡ annual where the timing is the same ───────────────
#
# The proof the two paths agree where they should: on a deal with whole-year
# timing and flows only at year-ends, the monthly walk (nominal 365/12-day
# months, so twelve months are exactly one year) must reproduce the annual
# path's partner totals to the cent, its dollar-waterfall rows, its hold-year
# flows, and its IRRs within 1e-4.


def _year_end_pair(annual_cf, *, catch_up=False, calls=None, close_date=None, pref=0.10):
    """The annual input and the equivalent monthly input (close draw at month
    0, each year's flow at month 12·k, zeros between)."""
    n = len(annual_cf)
    mcf = [0.0] * (12 * n + 1)
    mcf[0] = -10_000_000.0
    for i, v in enumerate(annual_cf):
        mcf[12 * (i + 1)] = float(v)
    mcalls = [0.0] * (12 * n + 1)
    for i, c in enumerate(calls or []):
        mcalls[12 * (i + 1)] = float(c)
    kw = dict(
        deal_id=uuid4(), total_equity=10_000_000, gp_equity_pct=0.10, lp_equity_pct=0.90,
        pref_rate=pref, waterfall=_TIERS, catch_up=catch_up,
    )
    annual = PartnershipInputExt(cash_flows=list(annual_cf), capital_calls=list(calls or []), **kw)
    monthly = PartnershipInputExt(
        cash_flows=[1.0], period="monthly", cash_flows_monthly=mcf,
        capital_calls_monthly=mcalls if calls else [], close_date=close_date, **kw,
    )
    return annual, monthly


def _assert_parity(a, m, *, cents=0.01, irr_tol=1e-4) -> None:
    assert a.period == "annual" and m.period == "monthly"
    # Partner totals to the cent.
    assert abs(m.gp.distributions - a.gp.distributions) < cents
    assert abs(m.lp.distributions - a.lp.distributions) < cents
    assert abs(m.gp.contributed_equity - a.gp.contributed_equity) < cents
    assert abs(m.lp.contributed_equity - a.lp.contributed_equity) < cents
    assert abs(m.promote_earned - a.promote_earned) < cents
    assert abs(m.catch_up_amount - a.catch_up_amount) < cents
    assert abs(m.gp_additional_contributions - a.gp_additional_contributions) < cents
    assert abs(m.lp_additional_contributions - a.lp_additional_contributions) < cents
    assert abs(m.total_distributable - a.total_distributable) < cents
    # IRRs and multiples.
    assert abs(m.gp.irr - a.gp.irr) < irr_tol
    assert abs(m.lp.irr - a.lp.irr) < irr_tol
    assert abs(m.gp.equity_multiple - a.gp.equity_multiple) < 1e-6
    assert abs(m.lp.equity_multiple - a.lp.equity_multiple) < 1e-6
    # The same dollar-waterfall rows, in the same order, to the cent.
    assert [t.label for t in m.tier_allocations] == [t.label for t in a.tier_allocations]
    assert [t.kind for t in m.tier_allocations] == [t.kind for t in a.tier_allocations]
    for tm, ta in zip(m.tier_allocations, a.tier_allocations):
        assert abs(tm.gp_amount - ta.gp_amount) < cents, tm.label
        assert abs(tm.lp_amount - ta.lp_amount) < cents, tm.label
    assert m.reconciles and a.reconciles
    # The hold-year roll-up IS the annual schedule.
    assert len(m.gp_cash_flows) == len(a.gp_cash_flows)
    for x, y in zip(m.gp_cash_flows, a.gp_cash_flows):
        assert abs(x - y) < cents
    for x, y in zip(m.lp_cash_flows, a.lp_cash_flows):
        assert abs(x - y) < cents


_PARITY_SERIES = [1_000_000.0, 1_500_000.0, 2_000_000.0, 2_500_000.0, 25_000_000.0]


def test_parity_year_end_flows_reproduce_annual_path():
    a_in, m_in = _year_end_pair(_PARITY_SERIES)
    a, m = PartnershipEngine().run(a_in), PartnershipEngine().run(m_in)
    _assert_parity(a, m)
    # Sanity: this series climbs several promote bands, so the parity covers
    # the IRR-hurdle bisection, not just return of capital.
    assert sum(1 for t in a.tier_allocations if t.kind == "promote") >= 3
    # Annual carries no monthly stream; monthly carries the full one.
    assert a.gp_cash_flows_monthly == [] and a.lp_cash_flows_monthly == []
    assert len(m.gp_cash_flows_monthly) == 61 and m.gp_cash_flows_monthly[0] == -1_000_000.0


def test_parity_with_catch_up():
    a_in, m_in = _year_end_pair(_PARITY_SERIES, catch_up=True)
    a, m = PartnershipEngine().run(a_in), PartnershipEngine().run(m_in)
    _assert_parity(a, m)
    assert a.catch_up_amount > 0  # the catch-up actually fired on both paths
    assert any(t.kind == "catch_up" for t in m.tier_allocations)


def test_parity_with_deficit_year_and_capital_call():
    deficit = [1_200_000.0, -1_868_774.0, 1_500_000.0, 2_000_000.0, 15_000_000.0]
    a_in, m_in = _year_end_pair(deficit)
    _assert_parity(PartnershipEngine().run(a_in), PartnershipEngine().run(m_in))
    # A gross refinance capital call in year 3 (the flow carries it netted).
    with_call = [1_000_000.0, 1_500_000.0, -500_000.0, 2_500_000.0, 25_000_000.0]
    a_in, m_in = _year_end_pair(with_call, calls=[0, 0, 3_000_000.0, 0, 0])
    a, m = PartnershipEngine().run(a_in), PartnershipEngine().run(m_in)
    _assert_parity(a, m)
    assert a.gp_additional_contributions > 0


def test_parity_pref_only_deal_pays_no_promote_on_either_path():
    # A deal that never clears the pref: all return of capital + pref, pro-rata.
    weak = [500_000.0, 500_000.0, 500_000.0, 500_000.0, 10_500_000.0]
    a_in, m_in = _year_end_pair(weak)
    a, m = PartnershipEngine().run(a_in), PartnershipEngine().run(m_in)
    _assert_parity(a, m)
    assert a.promote_earned < 1.0 and m.promote_earned < 1.0
    # Pro-rata: the GP co-invest earns the LP's IRR when no promote is paid.
    assert abs(a.gp.irr - a.lp.irr) < 1e-9 and abs(m.gp.irr - m.lp.irr) < 1e-6


def test_real_close_date_differs_only_by_actual_day_counts():
    # With a real calendar the month-ends carry actual/365 day counts (a leap
    # year is 366/365 of a year), so the monthly path differs from the annual
    # path by true timing only — a few basis points, never a different tier.
    a_in, m_in = _year_end_pair(_PARITY_SERIES, close_date="2025-12-31")
    a, m = PartnershipEngine().run(a_in), PartnershipEngine().run(m_in)
    assert [t.label for t in m.tier_allocations] == [t.label for t in a.tier_allocations]
    assert abs(m.gp.irr - a.gp.irr) < 0.001 and abs(m.lp.irr - a.lp.irr) < 0.001
    assert abs(m.gp.distributions - a.gp.distributions) < 1_000.0


def test_monthly_pref_accrual_sums_to_annual_rate_and_resets():
    from app.engines.partnership import _monthly_pref_accrual_rates

    days = _monthly_period_days(None, 25)
    flows = [-1.0] + [0.0] * 24
    rates = _monthly_pref_accrual_rates(0.10, days, flows, [])
    assert rates[0] == 0.0
    # Twelve nominal months compound to exactly the annual rate …
    assert abs(sum(rates[1:13]) - 0.10) < 1e-12
    # … and the base resets at the anniversary, so year 2 accrues the same
    # (unpaid pref never compounds across years — the annual convention).
    assert abs(sum(rates[13:25]) - 0.10) < 1e-12
    # A month that carries a cash flow resets the base: each month then
    # accrues (1+p)^(1/12) − 1 on its own — the actual/365 convention.
    flows2 = [-1.0] + [1.0] * 24
    rates2 = _monthly_pref_accrual_rates(0.10, days, flows2, [])
    assert all(abs(r - (1.10 ** (1.0 / 12.0) - 1.0)) < 1e-12 for r in rates2[1:])
    assert sum(rates2[1:13]) < 0.10  # simple-summed stretches, below the annual rate


def test_rollup_by_year_buckets_hold_years():
    from app.engines.partnership import _rollup_by_year

    stream = [-100.0] + [1.0] * 12 + [2.0] * 12 + [5.0] * 3
    assert _rollup_by_year(stream) == [12.0, 24.0, 15.0]
    assert _rollup_by_year([-1.0]) == []
    assert _rollup_by_year([]) == []
