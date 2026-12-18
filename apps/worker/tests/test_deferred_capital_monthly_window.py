"""Returns engine — deferred capital is booked in the same model years, and
in full, on the annual and the monthly streams.

``deferred_capital_year`` counts calendar years after the acquisition year
(0 = the acquisition year), so the monthly model deploys the amount across
months ``dy*12 - offset + 1 .. (dy+1)*12 - offset``. That monthly timing is
the reconciled one (the FON-67 source-model reconciliation runs on it) and it
is unchanged. The annual streams used to book the whole amount at index
``dy`` — one model year EARLIER than those months — so the deal-year roll-up
of ``levered_monthly`` (what the partnership waterfall runs on) and the annual
series (the cash-flow statement's Net Cash Flow to Equity) sat apart by the
amount in two years. The annual streams now book each model year's share of
the monthly deployment (``returns.deferred_capital_by_year``).

A second defect on the same inputs: months scheduled after the sale (a window
wholly past the hold, or cut by an off-cycle exit) were taken out of the close
equity and never deployed, so the monthly IRR ran on less equity than the deal
has. That share is no longer deferred: it stays in the close on every stream.

(The ticket proposed moving the MONTHLY window a year earlier instead; that
would have moved a reconciled deal's IRR away from its source. See
docs/REGRESSION_BASELINE.md, 2026-12-17.)
"""

from __future__ import annotations

import pytest
from fondok_schemas.reasons import ReasonCode

from app.engines.cash_flow import MONTHLY_DISTRIBUTIONS_BASIS_NOTE, CashFlowStatementEngine
from app.engines.partnership import _rollup_by_year
from app.engines.returns import (
    ReturnsEngine,
    deferred_capital_by_year,
    deferred_capital_deployment,
)
from tests.test_cash_flow_distribution_tie import _build, _run_returns_with, _split
from tests.test_exit_schedule import EQUITY, _fon67_input, _run

DC = 500_000.0
HOLD = 5


def _rollup(out, offset: int = 0) -> list[float]:
    hold = len(out.cash_flows) - 1
    return _rollup_by_year([float(x) for x in out.levered_monthly], offset, hold)


def _year_of_month(month: int, offset: int = 0, hold: int = HOLD) -> int:
    """The model year a month belongs to — the roll-up's own mapping."""
    return min((month + offset - 1) // 12 + 1, hold)


def _moved(plain, out, offset: int = 0) -> tuple[list[float], list[float], list[float]]:
    """What deferral moved, per model year 1..hold: on the monthly roll-up, on
    the annual levered series and on the annual unlevered series."""
    monthly = [p - o for p, o in zip(_rollup(plain, offset), _rollup(out, offset), strict=True)]
    annual = [p - o for p, o in zip(plain.cash_flows[1:], out.cash_flows[1:], strict=True)]
    unlev = [
        p - o
        for p, o in zip(plain.cash_flows_unlevered[1:], out.cash_flows_unlevered[1:], strict=True)
    ]
    return monthly, annual, unlev


# ───────────────────────── the one invariant ─────────────────────────

# (deferred_capital_year, acquisition_month_offset, exit_month_override)
_CASES = [
    (0, 0, None),  # the acquisition year
    (1, 0, None),  # a middle year
    (2, 0, None),
    (3, 0, None),
    (4, 0, None),  # the last window that fits the hold
    (5, 0, None),  # wholly past the hold
    (9, 0, None),
    (None, 0, None),  # no year: the first twelve months
    (0, 9, None),  # 9/30 close: the 3-month stub
    (1, 9, None),  # the FON-67 timing, months 4-15
    (4, 9, None),
    (5, 9, None),  # months 52-63: cut by the hold
    (None, 9, None),  # months 1-12 straddle Years 1 and 2
    (2, 3, None),
    (0, 11, None),
    (4, 0, 52),  # an off-cycle sale inside the window
    (4, 0, 48),  # ... and just before it
    (3, 0, 52),  # ... and after it
    (1, 9, 52),
    (4, 9, 45),
]


@pytest.mark.parametrize(("dy", "offset", "exit_month"), _CASES)
def test_annual_and_monthly_book_the_same_amount_in_the_same_years(
    dy: int | None, offset: int, exit_month: int | None
) -> None:
    timing: dict[str, object] = {"acquisition_month_offset": offset}
    if exit_month is not None:
        timing["exit_month_override"] = exit_month
    plain = _run(**timing)
    out = _run(deferred_capital=DC, deferred_capital_year=dy, equity=EQUITY, **timing)
    sale = out.selected_exit_month
    expected = deferred_capital_by_year(
        amount=DC, year=dy, offset=offset, hold=HOLD, exit_month=sale
    )
    monthly, annual, unlev = _moved(plain, out, offset)
    # Every year: annual deployment = the sum of that year's monthly deployment.
    assert monthly == pytest.approx(expected[1:], abs=1e-6)
    assert annual == pytest.approx(expected[1:], abs=1e-6)
    assert unlev == pytest.approx(expected[1:], abs=1e-6)
    # The close gives up exactly what deploys later, on both streams.
    assert expected[0] == pytest.approx(sum(expected[1:]), abs=1e-6)
    assert out.cash_flows[0] == pytest.approx(-(EQUITY - expected[0]), abs=1e-6)
    assert out.levered_monthly[0] == pytest.approx(-(EQUITY - expected[0]), abs=1e-6)
    assert out.cash_flows_unlevered[0] - plain.cash_flows_unlevered[0] == pytest.approx(
        expected[0], abs=1e-6
    )
    # Nothing lost: deferral moves cash in time, never out of the deal.
    assert sum(out.levered_monthly) == pytest.approx(sum(plain.levered_monthly), abs=1e-6)
    assert sum(out.cash_flows) == pytest.approx(sum(plain.cash_flows), abs=1e-6)
    assert sum(out.cash_flows_unlevered) == pytest.approx(
        sum(plain.cash_flows_unlevered), abs=1e-6
    )
    # Month by month: the scheduled rate in the scheduled months before the
    # sale, and nothing anywhere else.
    dep = deferred_capital_deployment(amount=DC, year=dy, offset=offset, exit_month=sale)
    for m in range(1, len(out.levered_monthly)):
        rate = dep[2] if dep is not None and dep[0] <= m <= dep[1] else 0.0
        assert plain.levered_monthly[m] - out.levered_monthly[m] == pytest.approx(rate, abs=1e-6), m


@pytest.mark.parametrize("dy", [0, 1, 2, 3, 4, 5, None])
def test_the_deal_year_rollup_of_the_monthly_series_is_the_annual_series(
    dy: int | None,
) -> None:
    """The two tests pinned open as strict xfails, on their real invariant: on
    a whole-year deal the deal-year sums of ``levered_monthly`` ARE the annual
    levered series with deferred capital too, so the partner distribution rows
    tie to Net Cash Flow to Equity."""
    out = _run(deferred_capital=DC, deferred_capital_year=dy, equity=EQUITY)
    assert _rollup(out) == pytest.approx([float(x) for x in out.cash_flows[1:]], abs=1.0)
    assert sum(out.levered_monthly) == pytest.approx(sum(out.cash_flows), abs=1.0)


def test_without_deferred_capital_the_monthly_rollup_is_the_annual_series() -> None:
    out = _run()
    assert _rollup(out) == pytest.approx([float(x) for x in out.cash_flows[1:]], abs=1.0)


# ───────────────────────── where it lands ─────────────────────────


@pytest.mark.parametrize(
    ("dy", "offset", "window", "years"),
    [
        (0, 0, (1, 12), {1: 12}),
        (1, 0, (13, 24), {2: 12}),
        (4, 0, (49, 60), {5: 12}),
        (None, 0, (1, 12), {1: 12}),
        # A 9/30 close on a calendar-year model: Year 1 is the 3-month stub.
        (0, 9, (1, 3), {1: 3}),
        (1, 9, (4, 15), {2: 12}),
        (4, 9, (40, 51), {5: 12}),
        (None, 9, (1, 12), {1: 3, 2: 9}),
        (2, 3, (22, 33), {3: 12}),
        (0, 11, (1, 1), {1: 1}),
    ],
)
def test_the_window_and_the_model_years_it_falls_in(
    dy: int | None, offset: int, window: tuple[int, int], years: dict[int, int]
) -> None:
    dep = deferred_capital_deployment(amount=DC, year=dy, offset=offset, exit_month=HOLD * 12)
    assert dep is not None
    lo, hi, per_month, deployed = dep
    n = window[1] - window[0] + 1
    assert (lo, hi) == window
    assert per_month == pytest.approx(DC / n)
    assert deployed == DC
    by_year = deferred_capital_by_year(
        amount=DC, year=dy, offset=offset, hold=HOLD, exit_month=HOLD * 12
    )
    assert by_year[0] == DC
    for y in range(1, HOLD + 1):
        assert by_year[y] == pytest.approx(DC * years.get(y, 0) / n), y
    assert {_year_of_month(m, offset) for m in range(lo, hi + 1)} == set(years)


def test_a_window_one_year_after_the_stated_year_index() -> None:
    """Calendar year ``dy`` after the acquisition year is model Year
    ``dy + 1``: year 1 deploys in months 13-24 and the annual series books it
    in Year 2 (it used to book it in Year 1, twelve months before the cash)."""
    plain = _run()
    out = _run(deferred_capital=DC, deferred_capital_year=1, equity=EQUITY)
    assert out.cash_flows[1] == plain.cash_flows[1]
    assert out.cash_flows[2] == pytest.approx(plain.cash_flows[2] - DC)
    assert out.cash_flows_unlevered[2] == pytest.approx(plain.cash_flows_unlevered[2] - DC)
    assert sum(plain.levered_monthly[13:25]) - sum(out.levered_monthly[13:25]) == pytest.approx(DC)
    assert out.levered_monthly[1:13] == plain.levered_monthly[1:13]


# ───────────────────────── after the sale ─────────────────────────


@pytest.mark.parametrize("dy", [HOLD, HOLD + 1, HOLD + 7])
def test_capital_scheduled_wholly_after_the_sale_stays_in_the_close(dy: int) -> None:
    """Nothing deploys before the sale, so nothing is deferred: every figure
    is the plain deal's. (The monthly model used to take the amount out of the
    close and never deploy it, so its IRR ran on less equity than the deal
    has; the year rows were all refused as "capital still deploying".)"""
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
    assert deferred_capital_deployment(amount=DC, year=dy, offset=0, exit_month=60) is None
    assert deferred_capital_by_year(
        amount=DC, year=dy, offset=0, hold=HOLD, exit_month=60
    ) == [0.0] * (HOLD + 1)


def test_an_off_cycle_sale_inside_the_window_keeps_the_undeployed_share_in_the_close() -> None:
    """Window months 49-60, sale at month 52: four months deploy at the
    scheduled rate and the other eight months' share is never deferred — the
    equity base is the whole equity on both streams."""
    plain = _run(exit_month_override=52)
    out = _run(
        deferred_capital=DC, deferred_capital_year=4, equity=EQUITY, exit_month_override=52
    )
    deployed = DC * 4 / 12
    assert out.levered_monthly[0] == pytest.approx(-(EQUITY - deployed))
    assert out.cash_flows[0] == pytest.approx(-(EQUITY - deployed))
    for m in range(49, 53):
        assert plain.levered_monthly[m] - out.levered_monthly[m] == pytest.approx(DC / 12)
    assert out.cash_flows[5] == pytest.approx(plain.cash_flows[5] - deployed)
    assert sum(out.levered_monthly) == pytest.approx(sum(plain.levered_monthly))
    # Deferring four months of it can only help, and only a little.
    assert plain.levered_irr < out.levered_irr < plain.levered_irr + 0.002


def test_a_window_cut_by_the_hold_keeps_the_undeployed_share_in_the_close() -> None:
    """9/30 close, year 5 → months 52-63 on a 60-month hold: nine months
    deploy at the twelve-month rate, three months' share stays in the close."""
    out = _run(
        deferred_capital=DC, deferred_capital_year=5, equity=EQUITY, acquisition_month_offset=9
    )
    assert deferred_capital_deployment(amount=DC, year=5, offset=9, exit_month=60) == (
        52,
        60,
        DC / 12,
        DC / 12 * 9,
    )
    assert out.levered_monthly[0] == pytest.approx(-(EQUITY - DC * 9 / 12))
    assert out.cash_flows[0] == pytest.approx(-(EQUITY - DC * 9 / 12))


# ───────────────────────── nothing to defer ─────────────────────────


@pytest.mark.parametrize("dy", [None, 0, 2])
def test_zero_deferred_capital_is_the_plain_deal(dy: int | None) -> None:
    plain = _run()
    out = _run(deferred_capital=0.0, deferred_capital_year=dy, equity=EQUITY)
    assert out.model_dump(exclude={"deal_id"}) == plain.model_dump(exclude={"deal_id"})
    assert deferred_capital_deployment(amount=0.0, year=dy, offset=0, exit_month=60) is None
    assert deferred_capital_by_year(
        amount=0.0, year=dy, offset=0, hold=HOLD, exit_month=60
    ) == [0.0] * (HOLD + 1)


# ───────────────────────── the capital-deploying flag ─────────────────────────


@pytest.mark.parametrize(
    ("dy", "offset", "exit_month", "through"),
    [
        (0, 0, None, 12),
        (1, 0, None, 24),
        (4, 0, None, 60),
        (None, 0, None, 12),
        (1, 9, None, 15),
        (4, 9, None, 51),
        (5, 9, None, 60),
        (4, 0, 52, 52),  # the sale ends the deployment
        (5, 0, None, None),  # wholly after the sale: not deploying
        (4, 0, 48, None),
    ],
)
def test_capital_deploying_flag_ends_with_the_deployment(
    dy: int | None, offset: int, exit_month: int | None, through: int | None
) -> None:
    timing: dict[str, object] = {"acquisition_month_offset": offset}
    if exit_month is not None:
        timing["exit_month_override"] = exit_month
    out = _run(deferred_capital=DC, deferred_capital_year=dy, equity=EQUITY, **timing)
    checked = 0
    for row in out.exit_schedule:
        if row.is_selected:
            continue
        checked += 1
        if through is not None and row.exit_month < through:
            assert row.status == "not_available", row.exit_month
            assert row.reason == ReasonCode.CAPITAL_DEPLOYING
            assert f"through month {through}" in (row.reason_detail or "")
        else:
            assert row.status == "computed", row.exit_month
    assert checked >= 4


# ───────────────────────── the FON-67 shape ─────────────────────────

# The run of ``tests.test_exit_schedule._fon67_input`` (9/30 close, offset 9,
# deferred 4,943,400 in year 1, 52-month exit) on base b80ae197.
_FON67_BASE_LEVERED_IRR = 0.4005344765958955
_FON67_BASE_UNLEVERED_IRR = 0.19200865608551887
_FON67_BASE_EQUITY_MULTIPLE = 2.4066877115538454
_FON67_BASE_CASH_FLOWS = [-14_561_636, -5_478_422, 1_477_885, 29_988_879, 310_825, 15_989_903]
_FON67_CASH_FLOWS = [-14_561_636, -535_022, -3_465_515, 29_988_879, 310_825, 15_989_903]
_FON67_DEFERRED = 4_943_400.0


def test_fon67_shape_keeps_its_monthly_returns_and_books_the_annual_year_2() -> None:
    inp = _fon67_input()
    assert inp.deferred_capital == _FON67_DEFERRED
    assert inp.deferred_capital_year == 1 and inp.acquisition_month_offset == 9
    out = ReturnsEngine().run(inp)
    # The monthly model — the reconciled one — is untouched, to the last bit.
    assert out.levered_irr == _FON67_BASE_LEVERED_IRR
    assert out.unlevered_irr == _FON67_BASE_UNLEVERED_IRR
    assert out.equity_multiple == _FON67_BASE_EQUITY_MULTIPLE
    # Months 4-15 (calendar 2026) are model Year 2 on the 9/30 stub calendar.
    plain = ReturnsEngine().run(inp.model_copy(update={"deferred_capital": 0.0}))
    for m in range(1, 53):
        rate = _FON67_DEFERRED / 12 if 4 <= m <= 15 else 0.0
        assert plain.levered_monthly[m] - out.levered_monthly[m] == pytest.approx(rate, abs=1e-6)
    # The annual Net Cash Flow to Equity now books it there too (it sat in
    # Year 1, the three-month stub, before).
    assert [round(x) for x in out.cash_flows] == _FON67_CASH_FLOWS
    moved = [b - a for b, a in zip(_FON67_BASE_CASH_FLOWS, _FON67_CASH_FLOWS, strict=True)]
    assert moved == [0, -_FON67_DEFERRED, _FON67_DEFERRED, 0, 0, 0]
    monthly, annual, unlev = _moved(plain, out, 9)
    expected = [0.0, _FON67_DEFERRED, 0.0, 0.0, 0.0]
    assert monthly == pytest.approx(expected, abs=1e-6)
    assert annual == pytest.approx(expected, abs=1e-6)
    assert unlev == pytest.approx(expected, abs=1e-6)
    assert out.cash_flows[0] == pytest.approx(-(inp.equity - _FON67_DEFERRED))


# ───────────────────────── the cash-flow statement ─────────────────────────


def _statement(**timing):
    ret = _run_returns_with(**timing)
    offset = int(timing.get("acquisition_month_offset", 0) or 0)
    lp, gp = _split([float(x) for x in ret.levered_monthly], offset)
    payload = _build(lp, gp, returns=ret, offset=offset)
    payload.deferred_capital = float(timing.get("deferred_capital", 0.0) or 0.0)
    payload.deferred_capital_year = timing.get("deferred_capital_year")
    return ret, CashFlowStatementEngine().run(payload)


def _row(lines, label: str):
    return next((r for r in lines if r.label == label), None)


@pytest.mark.parametrize(
    ("timing", "years", "note"),
    [
        ({"deferred_capital_year": 1}, {2: DC}, "Deferred capital funded in year 2."),
        ({"deferred_capital_year": 0}, {1: DC}, "Deferred capital funded in year 1."),
        (
            {"deferred_capital_year": None, "acquisition_month_offset": 9},
            {1: DC * 3 / 12, 2: DC * 9 / 12},
            "Deferred capital funded in years 1 and 2.",
        ),
        (
            # Window months 25-36 on this 3-year fixture, sold at month 28.
            {"deferred_capital_year": 2, "exit_month_override": 28},
            {3: DC * 4 / 12},
            "Deferred capital funded in year 3.",
        ),
    ],
)
def test_the_statement_books_deferred_capital_in_the_years_the_months_fall_in(
    timing: dict[str, object], years: dict[int, float], note: str
) -> None:
    """The statement reads the returns engine's own split, so its unlevered
    and levered rows reconcile (the engine raises otherwise) and the monthly
    distribution rows print."""
    ret, out = _statement(deferred_capital=DC, **timing)
    hold = len(ret.cash_flows) - 1
    held = _row(out.unlevered, "Deferred Capital Held at Close")
    deployed = _row(out.unlevered, "Deferred Capital Deployed")
    assert held is not None and deployed is not None
    assert held.values[0] == pytest.approx(sum(years.values()))
    assert held.values[1:] == [None] * hold
    assert [v or 0.0 for v in deployed.values] == pytest.approx(
        [0.0] + [-years.get(y, 0.0) for y in range(1, hold + 1)]
    )
    # A year with no deployment is blank, not a zero.
    assert [y for y in range(1, hold + 1) if deployed.values[y] is not None] == sorted(years)
    assert deployed.note == note
    assert out.distributions_unavailable is None


def test_the_statement_has_no_deferred_rows_when_nothing_deploys_before_the_sale() -> None:
    _ret, out = _statement(deferred_capital=DC, deferred_capital_year=9)
    assert _row(out.unlevered, "Deferred Capital Held at Close") is None
    assert _row(out.unlevered, "Deferred Capital Deployed") is None
    assert out.distributions_unavailable is None


def test_distribution_rows_tie_to_net_cash_flow_to_equity_with_deferred_capital() -> None:
    """Why the basis note no longer names deferred capital: on a whole-year
    deal the monthly distribution rows equal the annual levered row."""
    ret, out = _statement(deferred_capital=DC, deferred_capital_year=1)
    total = _row(out.distributions, "Total Distributions")
    assert total is not None
    assert total.values == pytest.approx([float(x) for x in ret.cash_flows[1:]], abs=1.0)
    assert "deferred capital" not in MONTHLY_DISTRIBUTIONS_BASIS_NOTE.lower()
