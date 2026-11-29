"""Cash Flow Statement — the distribution rows must add up to the levered cash
flow the waterfall ran on, by deal year (FON-66 review, 2026-11-29).

The LP / GP / Total Distributions rows are a view over the levered cash to
equity the partnership engine distributed. A monthly waterfall consumed
``returns.levered_monthly``, so its rows are checked against the deal-year
roll-up of that series on the Returns engine's year boundaries (``12k −
acquisition_month_offset``, as many years as the statement) — never against
the annual series, which on an off-cycle exit or a dated draw schedule
legitimately differs from the monthly sum (the Total row says so). An annual
waterfall consumed ``returns.cash_flows`` and ties to Net Cash Flow to Equity
itself. A series of a different length, or a year whose LP + GP differs by
more than a dollar, withholds the rows with a reason
(``distributions_unavailable``) instead of printing them wrong.

Pure unit tests over ``CashFlowStatementEngine.run`` — no DB, no LLM; the
fixture helpers are the override-reconciliation test's (an all-equity deal, so
levered == unlevered).
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.engines.cash_flow import (
    DISTRIBUTIONS_NOT_TIED_REASON,
    MONTHLY_DISTRIBUTIONS_BASIS_NOTE,
    CashFlowStatementEngine,
    CashFlowStatementInput,
    _distribution_tie_mismatch,
)
from app.engines.partnership import PartnershipOutputExt, _rollup_by_year
from app.engines.returns import ReturnsEngine, ReturnsEngineInputExt
from fondok_schemas.partnership import PartnerReturn
from tests.test_cash_flow_override_reconciliation import (
    _EQUITY,
    _EXPENSE_NOI,
    _HOLD,
    _assumptions,
    _capital,
    _debt,
    _expense,
    _run_returns,
)


def _run_returns_with(**timing):
    """The fixture's returns run with FON-67 timing inputs (offset, off-cycle
    exit, draw schedule) — the paths the monthly series diverges from the
    annual one on."""
    return ReturnsEngine().run(
        ReturnsEngineInputExt(
            deal_id=uuid4(),
            assumptions=_assumptions(),
            year_one_noi=_EXPENSE_NOI[0],
            noi_by_year=list(_EXPENSE_NOI),
            annual_debt_service=0.0,
            loan_amount=0.0,
            loan_balance_at_exit=0.0,
            equity=_EQUITY,
            **timing,
        )
    )


def _partnership(deal_id, lp: list[float], gp: list[float]) -> PartnershipOutputExt:
    leg = lambda p, d: PartnerReturn(  # noqa: E731
        partner=p, contributed_equity=_EQUITY / 2, distributions=d, irr=0.1, equity_multiple=1.5,
    )
    return PartnershipOutputExt(
        deal_id=deal_id,
        gp=leg("GP", sum(gp)),
        lp=leg("LP", sum(lp)),
        period="monthly",
        gp_cash_flows=list(gp),
        lp_cash_flows=list(lp),
        promote_amount=0.0,
    )


def _build(
    lp: list[float], gp: list[float], *, returns=None, offset: int = 0
) -> CashFlowStatementInput:
    deal_id = uuid4()
    ret = returns if returns is not None else _run_returns(_EXPENSE_NOI)
    return CashFlowStatementInput(
        deal_id=deal_id,
        capital=_capital(deal_id),
        expense=_expense(deal_id, _EXPENSE_NOI),
        debt=_debt(deal_id),
        returns=ret,
        partnership=_partnership(deal_id, lp, gp),
        acquisition_month_offset=offset,
    )


def _split(stream: list[float], offset: int = 0) -> tuple[list[float], list[float]]:
    """A 90 / 10 pro-rata waterfall over a monthly levered series, rolled up
    the way the partnership engine rolls its own output up."""
    lp = _rollup_by_year([0.9 * x for x in stream], offset, _HOLD)
    gp = _rollup_by_year([0.1 * x for x in stream], offset, _HOLD)
    return lp, gp


def _levered_years() -> list[float]:
    return [float(x) for x in _run_returns(_EXPENSE_NOI).cash_flows[1:]]


def test_rows_print_when_lp_plus_gp_ties_to_the_levered_row_every_year() -> None:
    lev = _levered_years()
    lp = [0.9 * v for v in lev]
    gp = [0.1 * v for v in lev]
    out = CashFlowStatementEngine().run(_build(lp, gp))
    assert out.distributions_unavailable is None
    labels = [r.label for r in out.distributions]
    assert labels == ["LP Distributions", "GP Distributions", "Total Distributions"]
    total = next(r for r in out.distributions if r.label == "Total Distributions")
    assert total.values == pytest.approx(lev, abs=0.01)


def test_rows_tolerate_rounding_within_a_dollar() -> None:
    lev = _levered_years()
    lp = [0.9 * v + 0.40 for v in lev]
    gp = [0.1 * v + 0.40 for v in lev]
    out = CashFlowStatementEngine().run(_build(lp, gp))
    assert out.distributions_unavailable is None and len(out.distributions) == 3


def test_rows_withheld_when_a_year_does_not_tie() -> None:
    lev = _levered_years()
    lp = [0.9 * v for v in lev]
    gp = [0.1 * v for v in lev]
    gp[1] += 250_000.0  # Year 2 no longer ties
    out = CashFlowStatementEngine().run(_build(lp, gp))
    assert out.distributions == []
    assert out.distributions_unavailable is not None
    assert out.distributions_unavailable.startswith(DISTRIBUTIONS_NOT_TIED_REASON)
    assert "Year 2" in out.distributions_unavailable
    # The statement itself still ran — nothing else is touched.
    assert [float(v) for v in out.levered_cash_flow] == pytest.approx(
        [float(x) for x in _run_returns(_EXPENSE_NOI).cash_flows], abs=0.01
    )


def test_offset_deal_rows_print_and_tie_to_the_monthly_rollup() -> None:
    """A legacy deal with no close date and a stored offset (a 9/30 close on a
    calendar-year model: offset 9) has a 3-month stub Year 1 and the sale
    folded into the final year — the SAME ``_HOLD`` rows as the statement, so
    the rows print and tie to the deal-year sum of the monthly series. (Review
    2026-11-29: an earlier cut gave such a deal ``hold + 1`` buckets, so its
    rows were withheld on every run.)"""
    ret = _run_returns_with(acquisition_month_offset=9)
    lp, gp = _split([float(x) for x in ret.levered_monthly], 9)
    assert len(lp) == len(gp) == _HOLD
    out = CashFlowStatementEngine().run(_build(lp, gp, returns=ret, offset=9))
    assert out.distributions_unavailable is None
    total = next(r for r in out.distributions if r.label == "Total Distributions")
    expected = _rollup_by_year([float(x) for x in ret.levered_monthly], 9, _HOLD)
    assert total.values == pytest.approx(expected, abs=0.01)
    assert MONTHLY_DISTRIBUTIONS_BASIS_NOTE in (total.note or "")
    # Fifth pass: the first clause names the basis the row actually ties to.
    assert "ties to the levered series the waterfall ran on" in (total.note or "")
    assert "ties to Net Cash Flow to Equity" not in (total.note or "")


def test_off_cycle_exit_rows_print_against_the_monthly_series_not_the_annual_one() -> None:
    """``exit_month_override`` past a year-end: the monthly series stops at the
    sale month while the annual series books a full final year plus the sale
    (returns.py says it overstates the distributions). The partner rows are
    the monthly roll-up, so they tie to it and print; they do NOT tie to Net
    Cash Flow to Equity, which is not a reason to withhold them."""
    ret = _run_returns_with(exit_month_override=30)  # 2.5 years of a 3-year hold
    monthly = [float(x) for x in ret.levered_monthly]
    assert len(monthly) == 31
    lp, gp = _split(monthly)
    out = CashFlowStatementEngine().run(_build(lp, gp, returns=ret))
    assert out.distributions_unavailable is None
    total = next(r for r in out.distributions if r.label == "Total Distributions")
    assert total.values == pytest.approx(_rollup_by_year(monthly, 0, _HOLD), abs=0.01)
    annual = [float(x) for x in ret.cash_flows[1:]]
    assert any(abs(a - b) > 1.0 for a, b in zip(total.values, annual))


def test_draw_schedule_rows_print_against_the_monthly_series() -> None:
    """An explicit equity draw schedule zeroes NOI in the draw months of the
    monthly series; the annual series spreads the full-year NOI. The partner
    rows follow the monthly series the waterfall ran on."""
    draws = [0.7 * _EQUITY, 0.1 * _EQUITY, 0.1 * _EQUITY, 0.1 * _EQUITY]
    ret = _run_returns_with(equity_draw_schedule=draws)
    monthly = [float(x) for x in ret.levered_monthly]
    lp, gp = _split(monthly)
    out = CashFlowStatementEngine().run(_build(lp, gp, returns=ret))
    assert out.distributions_unavailable is None
    total = next(r for r in out.distributions if r.label == "Total Distributions")
    assert total.values == pytest.approx(_rollup_by_year(monthly, 0, _HOLD), abs=0.01)


def test_corrupted_monthly_rollup_is_withheld_with_the_first_year_named() -> None:
    ret = _run_returns_with(acquisition_month_offset=9)
    lp, gp = _split([float(x) for x in ret.levered_monthly], 9)
    gp[2] -= 123_456.0  # Year 3 no longer adds up to the monthly roll-up
    out = CashFlowStatementEngine().run(_build(lp, gp, returns=ret, offset=9))
    assert out.distributions == []
    assert out.distributions_unavailable is not None
    assert out.distributions_unavailable.startswith(DISTRIBUTIONS_NOT_TIED_REASON)
    assert "Year 3" in out.distributions_unavailable
    assert "re-run" not in out.distributions_unavailable.lower()


def test_rows_withheld_when_the_partner_series_has_a_different_year_count() -> None:
    """A partner series rolled up without the hold (``years=None``) on an
    offset deal has ``hold + 1`` buckets — one more than the statement — and
    is withheld, naming both lengths."""
    monthly = [-_EQUITY] + [100_000.0] * 36
    gp4 = _rollup_by_year([0.1 * x for x in monthly], 9)
    lp4 = _rollup_by_year([0.9 * x for x in monthly], 9)
    assert len(gp4) == 4 and _HOLD == 3
    out = CashFlowStatementEngine().run(_build(lp4, gp4))
    assert out.distributions == []
    assert out.distributions_unavailable is not None
    assert out.distributions_unavailable.startswith(DISTRIBUTIONS_NOT_TIED_REASON)
    assert "partner series have 4 year(s), the levered series 3" in out.distributions_unavailable


def test_annual_waterfall_rows_tie_to_net_cash_flow_to_equity() -> None:
    """An annual run consumed ``returns.cash_flows``; its rows tie to the
    statement's own levered row and carry no monthly basis note."""
    lev = _levered_years()
    lp = [0.9 * v for v in lev]
    gp = [0.1 * v for v in lev]
    payload = _build(lp, gp)
    payload.partnership.period = "annual"
    out = CashFlowStatementEngine().run(payload)
    assert out.distributions_unavailable is None
    total = next(r for r in out.distributions if r.label == "Total Distributions")
    assert MONTHLY_DISTRIBUTIONS_BASIS_NOTE not in (total.note or "")
    assert "ties to Net Cash Flow to Equity" in (total.note or "")
    assert "the levered series the waterfall ran on" not in (total.note or "")


def test_no_waterfall_keeps_its_own_reason() -> None:
    from app.engines.partnership import NO_WATERFALL_REASON

    deal_id = uuid4()
    payload = CashFlowStatementInput(
        deal_id=deal_id,
        capital=_capital(deal_id),
        expense=_expense(deal_id, _EXPENSE_NOI),
        debt=_debt(deal_id),
        returns=_run_returns(_EXPENSE_NOI),
        partnership=None,
    )
    out = CashFlowStatementEngine().run(payload)
    assert out.distributions == [] and out.distributions_unavailable == NO_WATERFALL_REASON


def test_tie_mismatch_helper_names_the_first_difference() -> None:
    assert _distribution_tie_mismatch([1.0, 2.0], [1.0, 2.0], [2.0, 4.0]) is None
    assert _distribution_tie_mismatch([1.0, 2.0], [1.0, 2.0], [2.0, 4.9]) is None  # within $1
    assert "Year 2" in (_distribution_tie_mismatch([1.0, 2.0], [1.0, 2.0], [2.0, 5.5]) or "")
    assert "partner series have 2 year(s), the levered series 1" in (
        _distribution_tie_mismatch([1.0, 2.0], [1.0, 2.0], [2.0]) or ""
    )
    # An LP / GP skew is named as one, never as a partner-vs-levered mismatch.
    assert "LP series has 2 year(s), the GP series 1" in (
        _distribution_tie_mismatch([1.0, 2.0], [1.0], [2.0, 4.0]) or ""
    )
