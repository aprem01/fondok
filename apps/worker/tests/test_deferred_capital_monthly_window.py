"""Returns engine — deferred capital deploys in the same model year, and in
full, on the annual and the monthly streams.

The annual streams move ``deferred_capital`` from t=0 into index
``deferred_capital_year`` (index d = Year d). The monthly model spreads it
across that same year's months, ``(dy-1)*12 - offset + 1 .. dy*12 - offset``
(``returns._deferred_capital_window``), so the deal-year roll-up of
``levered_monthly`` is the annual series: the partnership waterfall (monthly)
and the cash-flow statement's Net Cash Flow to Equity (annual) carry the
deployment in the same year.

Before the fix the monthly window sat one year later (``dy*12 - offset + 1 ..
(dy+1)*12 - offset``): ``deferred_capital_year=2`` landed in Year 3 of the
monthly stream, and ``deferred_capital_year == hold_years`` gave an empty
window, so capital already taken out of the close never deployed at all.
"""

from __future__ import annotations

import pytest
from fondok_schemas.reasons import ReasonCode

from app.engines.partnership import _rollup_by_year
from app.engines.returns import _deferred_capital_window
from tests.test_exit_schedule import EQUITY, _input, _run

DC = 500_000.0
HOLD = 5


def _deal_year_rollup(out, offset: int = 0) -> list[float]:
    hold = len(out.cash_flows) - 1
    return _rollup_by_year([float(x) for x in out.levered_monthly], offset, hold)


def _year_of_month(month: int, offset: int = 0) -> int:
    """The model year a month belongs to — the roll-up's own mapping."""
    return (month + offset - 1) // 12 + 1


def test_without_deferred_capital_the_monthly_rollup_is_the_annual_series() -> None:
    """Control: on a plain deal the deal-year sums of ``levered_monthly`` ARE
    the annual levered series (within a dollar), so the partner rows tie."""
    out = _run()
    annual = [float(x) for x in out.cash_flows[1:]]
    assert _deal_year_rollup(out) == pytest.approx(annual, abs=1.0)


@pytest.mark.parametrize("dy", [1, 2, 3, 4, HOLD])
def test_deferred_capital_lands_in_the_same_deal_year_on_both_streams(dy: int) -> None:
    """Year 1, every middle year and the hold year: the annual stream books
    the deployment at index ``dy`` and the monthly roll-up agrees, year by
    year — and that year is ``dc`` below the plain deal's on both."""
    plain = _run()
    out = _run(deferred_capital=DC, deferred_capital_year=dy, equity=EQUITY)
    annual = [float(x) for x in out.cash_flows[1:]]
    monthly = _deal_year_rollup(out)
    assert monthly == pytest.approx(annual, abs=1.0)
    plain_monthly = _deal_year_rollup(plain)
    for y in range(1, HOLD + 1):
        moved = DC if y == dy else 0.0
        assert monthly[y - 1] == pytest.approx(plain_monthly[y - 1] - moved, abs=1.0), y
        assert out.cash_flows[y] == pytest.approx(plain.cash_flows[y] - moved, abs=1.0), y
    # The close carries the rest on both streams.
    assert out.cash_flows[0] == pytest.approx(-(EQUITY - DC))
    assert out.levered_monthly[0] == pytest.approx(-(EQUITY - DC))


@pytest.mark.parametrize("dy", [1, 2, 3, 4, HOLD])
def test_the_monthly_and_annual_totals_are_equal(dy: int) -> None:
    """Every dollar deferred deploys: both streams sum to the plain deal's
    total (deferral moves cash in time, it never removes it)."""
    plain = _run()
    out = _run(deferred_capital=DC, deferred_capital_year=dy, equity=EQUITY)
    assert sum(out.levered_monthly) == pytest.approx(sum(out.cash_flows), abs=1.0)
    assert sum(out.levered_monthly) == pytest.approx(sum(plain.levered_monthly), abs=1.0)
    assert sum(out.cash_flows_unlevered) == pytest.approx(
        sum(plain.cash_flows_unlevered), abs=1.0
    )
    # The deployment is the only thing in the window's months that changed.
    diff = [p - o for p, o in zip(plain.levered_monthly, out.levered_monthly, strict=True)]
    assert sum(diff[1:]) == pytest.approx(DC, abs=1e-6)
    for m in range(1, len(diff)):
        expected = DC / 12 if _year_of_month(m) == dy else 0.0
        assert diff[m] == pytest.approx(expected, abs=1e-6), m


def test_deferred_capital_in_the_hold_year_reaches_the_monthly_stream() -> None:
    """``deferred_capital_year == hold_years``: months 49-60 carry it (the
    window used to be ``hold*12 + 1 .. hold*12`` — empty)."""
    out = _run(deferred_capital=DC, deferred_capital_year=HOLD, equity=EQUITY)
    plain = _run()
    for m in range(49, 61):
        assert plain.levered_monthly[m] - out.levered_monthly[m] == pytest.approx(DC / 12)
    assert _deferred_capital_window(
        _input(deferred_capital=DC, deferred_capital_year=HOLD), HOLD
    ) == (49, 60)


@pytest.mark.parametrize("dy", [0, HOLD + 1, HOLD + 7])
def test_a_year_outside_the_hold_defers_nothing_on_either_stream(dy: int) -> None:
    """Year 0 or a year past the hold: the annual streams leave the capital in
    the close, and so does the monthly one — every figure is the plain
    deal's. (The monthly model used to take it out of the close and never
    deploy it, so its IRR ran on less equity than the deal has.)"""
    plain = _run()
    out = _run(deferred_capital=DC, deferred_capital_year=dy, equity=EQUITY)
    assert out.cash_flows == plain.cash_flows
    assert out.cash_flows_unlevered == plain.cash_flows_unlevered
    assert out.levered_monthly == plain.levered_monthly
    assert out.levered_monthly[0] == pytest.approx(-EQUITY)
    assert out.levered_irr == plain.levered_irr
    assert out.unlevered_irr == plain.unlevered_irr
    assert out.equity_multiple == plain.equity_multiple
    assert out.peak_equity == plain.peak_equity
    assert all(r.status == "computed" for r in out.exit_schedule)
    assert _deferred_capital_window(
        _input(deferred_capital=DC, deferred_capital_year=dy), HOLD
    ) is None


@pytest.mark.parametrize("dy", [None, 2])
def test_zero_deferred_capital_is_the_plain_deal(dy: int | None) -> None:
    plain = _run()
    out = _run(deferred_capital=0.0, deferred_capital_year=dy, equity=EQUITY)
    assert out.model_dump(exclude={"deal_id"}) == plain.model_dump(exclude={"deal_id"})
    assert _deferred_capital_window(
        _input(deferred_capital=0.0, deferred_capital_year=dy), HOLD
    ) is None


def test_an_amount_without_a_year_defers_nothing() -> None:
    plain = _run()
    out = _run(deferred_capital=DC, deferred_capital_year=None, equity=EQUITY)
    assert out.levered_monthly == plain.levered_monthly
    assert out.cash_flows == plain.cash_flows
    assert out.levered_irr == plain.levered_irr


@pytest.mark.parametrize(
    ("offset", "dy", "window"),
    [
        (0, 1, (1, 12)),
        (0, 2, (13, 24)),
        (0, 5, (49, 60)),
        # A 9/30 close on a calendar-year model: Year 1 is the 3-month stub.
        (9, 1, (1, 3)),
        (9, 2, (4, 15)),
        (9, 5, (40, 51)),
        (11, 1, (1, 1)),
        (3, 3, (22, 33)),
    ],
)
def test_the_window_is_that_years_own_months(
    offset: int, dy: int, window: tuple[int, int]
) -> None:
    inp = _input(
        deferred_capital=DC, deferred_capital_year=dy, acquisition_month_offset=offset
    )
    assert _deferred_capital_window(inp, HOLD) == window
    lo, hi = window
    # Every month of the window is in Year ``dy`` on the roll-up's boundaries,
    # and the months either side of it are not.
    assert {_year_of_month(m, offset) for m in range(lo, hi + 1)} == {dy}
    if lo > 1:
        assert _year_of_month(lo - 1, offset) == dy - 1
    if hi < HOLD * 12 - offset:
        assert _year_of_month(hi + 1, offset) == dy + 1


@pytest.mark.parametrize(("offset", "dy"), [(9, 1), (9, 2), (9, 4), (9, 5), (3, 3), (11, 1)])
def test_with_a_month_offset_the_deployment_rolls_up_into_its_own_year(
    offset: int, dy: int
) -> None:
    """A non-zero offset makes Year 1 a stub, so the roll-up of NOI does not
    equal the annual series; the DEPLOYMENT still lands in Year ``dy`` of the
    roll-up, in full — the year the annual stream books it in."""
    plain = _run(acquisition_month_offset=offset)
    out = _run(
        deferred_capital=DC,
        deferred_capital_year=dy,
        acquisition_month_offset=offset,
        equity=EQUITY,
    )
    moved_monthly = [
        p - o
        for p, o in zip(_deal_year_rollup(plain, offset), _deal_year_rollup(out, offset), strict=True)
    ]
    moved_annual = [p - o for p, o in zip(plain.cash_flows[1:], out.cash_flows[1:], strict=True)]
    expected = [DC if y == dy else 0.0 for y in range(1, HOLD + 1)]
    assert moved_monthly == pytest.approx(expected, abs=1e-6)
    assert moved_annual == pytest.approx(expected, abs=1e-6)
    assert sum(out.levered_monthly) == pytest.approx(sum(plain.levered_monthly), abs=1e-6)


@pytest.mark.parametrize(
    ("offset", "dy", "through"), [(0, 1, 12), (0, 3, 36), (0, 5, 60), (9, 2, 15), (9, 5, 51)]
)
def test_capital_deploying_flag_ends_with_the_window(offset: int, dy: int, through: int) -> None:
    """A year-end sale before the window's last month is refused, naming that
    month; the year the deployment completes in, and every later one, is
    computed."""
    out = _run(
        deferred_capital=DC,
        deferred_capital_year=dy,
        acquisition_month_offset=offset,
        equity=EQUITY,
    )
    for row in out.exit_schedule:
        if row.is_selected:
            continue
        if row.exit_month < through:
            assert row.status == "not_available", row.exit_month
            assert row.reason == ReasonCode.CAPITAL_DEPLOYING
            assert f"through month {through}" in (row.reason_detail or "")
        else:
            assert row.status == "computed", row.exit_month


def test_deferring_later_lifts_the_levered_irr() -> None:
    """Sanity on direction: the later the capital goes in, the higher the IRR,
    and Year 1 already beats funding it all at close."""
    irrs = [_run().levered_irr] + [
        _run(deferred_capital=DC, deferred_capital_year=dy, equity=EQUITY).levered_irr
        for dy in range(1, HOLD + 1)
    ]
    assert irrs == sorted(irrs)
    assert len(set(irrs)) == len(irrs)
