"""Monthly IRR-hurdle waterfall (FON-66/67)."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.engines.partnership import (
    PartnershipEngine,
    PartnershipInputExt,
    _exit_deal_year,
    _monthly_pref_accrual,
    _rollup_by_year,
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

    FON-146 (2026-12-18): the promote bands are pari passu. In each band the
    GP promote comes off the top and the rest goes to all capital by
    ownership, so the GP's 10% co-invest also takes 10% of each band's
    remainder. Hurdles are still tested on the LP IRR. On these flows the
    bands now split (GP / LP, per band total):
      Pref to 10%  (0% promote)   31,483 / 283,351   GP 10.0%  (was 0%)
      T2 to 15%    (20% promote)  871,661 / 2,241,414  GP 28.0%  (was 20%)
      T3, T4, T5   (25% promote)  GP 32.5% of each band (was 25%)
      T6           (50% promote)  3,610,190 / 2,953,792  GP 55.0%  (was 50%)
    Return of capital ($19,852,216) and the preferred return ($4,197,674)
    are split 10 / 90 as before. The four partner figures moved to
    LP IRR 0.328305 / 2.086497x and GP IRR 0.782805 / 5.948068x (from the
    2026-11-29 pins below). Every deal-level assertion is unchanged.

    Earlier pro-rata figures (engine output on these flows, 2026-11-29, to six
    decimals): LP IRR 0.342411 / 2.149027x, GP IRR 0.714665 / 5.385292x. The
    GP's co-invest shares the ROC and the pref (LP ~2 pts below the source
    split) while its promote dollars are unchanged (GP ~14 pts above). A move
    in these four numbers means the convention moved — not a tolerance to
    widen. (2026-11-27 → 2026-11-29: LP 0.342280 / 2.149904x, GP 0.712407 /
    5.377404x moved to these when the pref accrual became ``pref / 12`` a
    month and the partner IRRs moved onto the deal IRR's nominal m/12 grid —
    the review fixes of 2026-11-29.)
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
            # The annual series Returns publishes beside this stream — a
            # 5-year hold (the sale at month 60; the months after it are
            # zero) — so the roll-up has five rows, one per annual row.
            cash_flows=[1.0] * 5,
            cash_flows_monthly=cf,
            close_date="2025-09-30",
        )
    )
    assert out.period == "monthly"

    # Pari passu promote bands (FON-146), pinned to four decimals. Re-pinned
    # 2026-12-18 from the pro-rata / class-split figures LP 0.3424 / 2.1490x,
    # GP 0.7147 / 5.3853x (see the docstring for the band-by-band derivation).
    assert out.lp.irr == pytest.approx(0.3283, abs=5e-5), out.lp.irr
    assert out.lp.equity_multiple == pytest.approx(2.0865, abs=5e-5), out.lp.equity_multiple
    assert out.gp.irr == pytest.approx(0.7828, abs=5e-5), out.gp.irr
    assert out.gp.equity_multiple == pytest.approx(5.9481, abs=5e-5), out.gp.equity_multiple
    # Each promote band: GP = promote + 10% of the rest (the pari passu rule).
    for row, promote in zip(out.tier_allocations[2:], (0.0, 0.20, 0.25, 0.25, 0.25, 0.50), strict=True):
        assert row.gp_amount == pytest.approx(
            (promote + 0.10 * (1.0 - promote)) * row.total_amount, rel=1e-9
        ), row.label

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
    assert len(out.gp_cash_flows) == 5  # one row per annual row, not ceil(69 / 12)
    assert out.exit_year == 5  # the sale (month 60) is the last row; the zero months after it fold in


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
        cash_flows=list(annual_cf), period="monthly", cash_flows_monthly=mcf,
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


def test_rollup_by_year_buckets_hold_years():
    stream = [-100.0] + [1.0] * 12 + [2.0] * 12 + [5.0] * 3
    assert _rollup_by_year(stream) == [12.0, 24.0, 15.0]
    assert _rollup_by_year([-1.0]) == []
    assert _rollup_by_year([]) == []


def test_rollup_by_year_uses_returns_year_boundaries_with_an_offset():
    """Review finding (2026-11-29): the Year N schedule and the cash-flow
    statement's distribution rows must use the SAME year boundaries as Returns'
    annual series — ``12k − acquisition_month_offset`` — so a 9/30 close on a
    calendar-year model (offset 9) gives a 3-month stub Year 1, full years
    after, and a trailing 9-month bucket; not hold years."""
    stream = [-100.0] + [1.0] * 60
    assert _rollup_by_year(stream, 9) == [3.0, 12.0, 12.0, 12.0, 12.0, 9.0]
    assert _rollup_by_year(stream, 0) == [12.0] * 5
    assert _rollup_by_year(stream, 0) == _rollup_by_year(stream)


def test_rollup_by_year_has_exactly_the_hold_rows_with_the_sale_in_the_last():
    """Review (2026-11-29, second pass): the Returns annual series has one row
    per hold year with the sale in Year ``hold``; the roll-up must sit beside
    it one for one. Months past the last year-end (``12·hold − offset``) fold
    into the final year; a series that ends early leaves later years at zero."""
    stream = [-100.0] + [1.0] * 60
    assert _rollup_by_year(stream, 9, 5) == [3.0, 12.0, 12.0, 12.0, 21.0]
    assert _rollup_by_year(stream, 0, 5) == [12.0] * 5
    assert sum(_rollup_by_year(stream, 9, 5)) == sum(stream[1:])
    # An off-cycle exit at month 30 of a 5-year hold: Years 4–5 are zero rows.
    assert _rollup_by_year([-100.0] + [1.0] * 30, 0, 5) == [12.0, 12.0, 6.0, 0.0, 0.0]


def test_offset_deal_yearly_series_has_the_hold_rows_and_ties_to_the_levered_rollup():
    """A legacy deal with a stored offset and no close date (offset 9, hold 5)
    gets five yearly partner rows — the stub Year 1 and the sale folded into
    Year 5 — that add up to the deal-year roll-up of the levered series."""
    monthly = [-10_000_000.0] + [60_000.0] * 59 + [11_500_000.0]
    payload = _mk(
        total_equity=10_000_000.0,
        period="monthly",
        cash_flows_monthly=monthly,
        hold_years=5,  # Returns' five annual rows
        acquisition_month_offset=9,
    )
    out = PartnershipEngine().run(payload)
    assert out.period == "monthly"
    assert len(out.gp_cash_flows) == len(out.lp_cash_flows) == 5
    total = [g + l for g, l in zip(out.gp_cash_flows, out.lp_cash_flows)]
    assert total == pytest.approx(_rollup_by_year(monthly, 9, 5), abs=0.01)


# ─────────────── Review findings 2026-11-29 — accrual and the deal IRR's grid ───────────────
#
# (1) the preferred return accrues ``pref / 12`` a month: a year always sums to
#     the pref rate whatever the cash-flow timing (the earlier actual/365
#     compounding reset its base at every cash-flow month, so a deal paying
#     monthly accrued ~9.6% for a 10% pref);
# (2) the partner IRRs are solved on the nominal ``t = m / 12`` grid the deal
#     IRR uses, with or without a close date — a pref-only stack reproduces the
#     deal IRR exactly for both partners.


def test_monthly_pref_accrual_sums_to_the_annual_rate_every_year():
    rates = _monthly_pref_accrual(0.10, 25)
    assert rates[0] == 0.0
    assert abs(sum(rates[1:13]) - 0.10) < 1e-12
    assert abs(sum(rates[13:25]) - 0.10) < 1e-12
    assert all(abs(r - 0.10 / 12.0) < 1e-15 for r in rates[1:])
    assert _monthly_pref_accrual(0.08, 0) == [] and _monthly_pref_accrual(0.08, 1) == [0.0]


_PREF_ONLY_MONTHLY = [-10_000_000.0] + [50_000.0] * 59 + [10_800_000.0]


@pytest.mark.parametrize("close_date", [None, "2025-09-30", "2025-10-01", "2025-09-15"])
def test_pref_only_stack_with_monthly_flows_pays_both_partners_the_deal_irr(close_date):
    """Pro-rata co-invest: on a deal that never clears the preferred return,
    every dollar is return of capital or pref, paid pro-rata, so the GP's
    co-invest earns exactly the LP's IRR — and both equal the deal IRR, because
    the partner IRRs are solved on the deal IRR's own month grid. The close
    date must not move any of it."""
    from app.engines.monthly_cashflow import xirr as _xirr_tuples

    deal_irr = _xirr_tuples([(m / 12.0, v) for m, v in enumerate(_PREF_ONLY_MONTHLY)])
    out = PartnershipEngine().run(
        _mk(
            total_equity=10_000_000,
            period="monthly",
            cash_flows_monthly=_PREF_ONLY_MONTHLY,
            close_date=close_date,
        )
    )
    assert out.promote_earned == 0.0
    assert [t.kind for t in out.tier_allocations] == ["return_of_capital", "preferred"]
    assert out.gp.irr == pytest.approx(out.lp.irr, abs=1e-9)
    assert out.lp.irr == pytest.approx(deal_irr, abs=1e-6)
    assert out.gp.irr == pytest.approx(deal_irr, abs=1e-6)


def test_close_date_never_moves_the_monthly_result():
    """The calendar is provenance only: the same monthly flows give the same
    partner figures with any close date (nominal m/12 grid, pref / 12 accrual)."""
    ref = PartnershipEngine().run(
        _mk(period="monthly", cash_flows_monthly=_KIMPTON_LEVERED_CF, total_equity=19_852_216)
    )
    for cd in ("2025-09-30", "2025-10-01", "2025-09-15", "2024-02-29"):
        out = PartnershipEngine().run(
            _mk(
                period="monthly",
                cash_flows_monthly=_KIMPTON_LEVERED_CF,
                total_equity=19_852_216,
                close_date=cd,
            )
        )
        assert out.lp.irr == ref.lp.irr and out.gp.irr == ref.gp.irr
        assert out.promote_earned == ref.promote_earned
        assert out.gp_cash_flows == ref.gp_cash_flows


def test_first_band_without_a_promote_is_shared_by_capital_on_both_paths():
    """A stack whose first band carries no promote up to a 10% LP IRR (the
    Kimpton terms) is applied AFTER return of capital and the pro-rata pref —
    on the annual path and the monthly path alike. FON-146 (pari passu): a
    band with no promote goes to all capital pro-rata, so the GP's 10%
    co-invest takes 10% of it and the GP never earns less than the LP. (Until
    FON-146 the band paid the LP alone and the GP IRR sat below the LP IRR on
    this series.)"""
    monthly = [-10_000_000.0] + [60_000.0] * 59 + [11_500_000.0]
    annual = [720_000.0] * 4 + [60_000.0 * 11 + 11_500_000.0]
    a = PartnershipEngine().run(_mk(total_equity=10_000_000, cash_flows=annual))
    m = PartnershipEngine().run(
        _mk(total_equity=10_000_000, period="monthly", cash_flows_monthly=monthly)
    )
    for out in (a, m):
        band = next(t for t in out.tier_allocations if t.label == "Pref")
        assert band.lp_amount > 0.0
        assert band.gp_amount == pytest.approx(0.10 * band.total_amount, rel=1e-9)
        assert out.gp.irr >= out.lp.irr - 1e-9  # equal here: the series never reaches a promote


# ─────────────── Review 2026-11-29 (third pass) — the exit's deal year ───────────────


def test_exit_year_is_the_sale_months_deal_year_not_the_last_row():
    """An off-cycle exit at month 30 of a 5-year hold: the roll-up keeps five
    rows (Years 4–5 zero) and the sale sits in Year 3 — the output says so, so
    the tab's "Exit distributions" and "/ Exit" row do not read a zero row."""
    monthly = [-10_000_000.0] + [60_000.0] * 29 + [11_500_000.0]
    out = PartnershipEngine().run(
        _mk(total_equity=10_000_000.0, period="monthly", cash_flows_monthly=monthly, hold_years=5)
    )
    assert len(out.gp_cash_flows) == len(out.lp_cash_flows) == 5
    assert out.exit_year == 3
    sale_row = out.gp_cash_flows[2] + out.lp_cash_flows[2]
    assert sale_row == pytest.approx(60_000.0 * 5 + 11_500_000.0, abs=0.01)
    assert out.gp_cash_flows[3] == out.lp_cash_flows[3] == 0.0
    assert out.gp_cash_flows[4] == out.lp_cash_flows[4] == 0.0
    # A clean 5-year exit and the annual path: the last row.
    full = [-10_000_000.0] + [60_000.0] * 59 + [11_500_000.0]
    assert PartnershipEngine().run(
        _mk(total_equity=10_000_000.0, period="monthly", cash_flows_monthly=full, hold_years=5)
    ).exit_year == 5
    assert PartnershipEngine().run(_mk(cash_flows=[1.0, 1.0, 1.0])).exit_year == 3


def test_exit_deal_year_uses_the_returns_year_boundaries():
    # Offset 9: month 60 (the sale) lands past the last year-end → clamped to Year 5.
    stream = [-100.0] + [1.0] * 59 + [50.0]
    assert _exit_deal_year(stream, 9, 5) == 5
    assert _exit_deal_year(stream, 0, 5) == 5
    # Month 30, offset 0 → Year 3; offset 9 → (30 + 9 − 1) // 12 + 1 = Year 4.
    short = [-100.0] + [1.0] * 29 + [50.0]
    assert _exit_deal_year(short, 0, 5) == 3
    assert _exit_deal_year(short, 9, 5) == 4
    # Trailing zero months do not move the exit; an empty stream has none.
    assert _exit_deal_year(short + [0.0] * 12, 0, 5) == 3
    assert _exit_deal_year([-100.0], 0, 5) is None
    assert _exit_deal_year([], 0, 5) is None


def test_rollup_row_count_falls_back_to_the_annual_series_without_hold_years():
    """Review (third pass): ``hold_years`` is optional on the input, so a
    caller that forgets it must not get the run-to-last-month shape (six rows
    on an offset-9 / 5-year deal). The annual series the input carries —
    ``cash_flows``, one row per year — sets the count."""
    monthly = [-10_000_000.0] + [60_000.0] * 59 + [11_500_000.0]
    out = PartnershipEngine().run(
        _mk(
            total_equity=10_000_000.0,
            period="monthly",
            cash_flows=[1.0] * 5,
            cash_flows_monthly=monthly,
            acquisition_month_offset=9,
        )
    )
    assert len(out.gp_cash_flows) == len(out.lp_cash_flows) == 5
    assert out.exit_year == 5
    total = [g + l for g, l in zip(out.gp_cash_flows, out.lp_cash_flows)]
    assert total == pytest.approx(_rollup_by_year(monthly, 9, 5), abs=0.01)


def test_one_element_placeholder_series_does_not_collapse_the_rollup():
    """Review (fourth pass): when Returns published no annual series the
    runner hands the engine a one-element placeholder ``cash_flows`` and no
    ``hold_years``. That is not a row count — the roll-up must keep the
    run-to-last-month shape, not fold 60 months into one row."""
    monthly = [-10_000_000.0] + [60_000.0] * 59 + [11_500_000.0]
    out = PartnershipEngine().run(
        _mk(
            total_equity=10_000_000.0,
            period="monthly",
            cash_flows=[1.0],
            cash_flows_monthly=monthly,
            acquisition_month_offset=9,
        )
    )
    assert len(out.gp_cash_flows) == len(out.lp_cash_flows) == 6
    total = [g + l for g, l in zip(out.gp_cash_flows, out.lp_cash_flows)]
    assert total == pytest.approx(_rollup_by_year(monthly, 9), abs=0.01)
    assert out.exit_year == 6
