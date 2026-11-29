"""Returns engine — deferred capital deploys in the same deal year on both
streams (pinned open; review 2026-11-29, third pass).

The annual streams move ``deferred_capital`` from t=0 into index ``dy``
(``levered_flows[dy] -= dc``, index d = year d, so ``deferred_capital_year=2``
is Year 2), while the monthly model is handed the window
``dy*12 − offset + 1 .. (dy+1)*12 − offset`` — months 25–36, Year 3 — so the
deal-year roll-up of ``levered_monthly`` and the annual series disagree by
``dc`` in two years. The partnership waterfall runs on the monthly series and
the cash-flow statement's Net Cash Flow to Equity is the annual one, so a
deferred-capital deal shows the two rows apart (the Total Distributions note
names deferred capital as a cause). The same window never fires at all when
``deferred_capital_year == hold_years`` (months 61..60 on a 5-year hold), so
capital the annual stream books in the hold year never reaches the monthly
stream.

returns.py deferred-capital monthly window off by one deal-year (FON ticket
to be filed by Prem; see docs/REGRESSION_BASELINE.md 2026-11-29 FON-66
section). Fixing it moves Returns goldens. When ``returns.py`` aligns the
window to ``(dy−1)*12 − offset + 1 .. dy*12 − offset``, ``_capital_deploying_through``
(returns.py ~831, the deferred-equity flag that uses the same end month) must move
with it, and both xfails below turn green and must be un-xfailed.
"""

from __future__ import annotations

import pytest

from app.engines.partnership import _rollup_by_year
from tests.test_exit_schedule import EQUITY, _run


def _deal_year_rollup(out) -> list[float]:
    hold = len(out.cash_flows) - 1
    return _rollup_by_year([float(x) for x in out.levered_monthly], 0, hold)


def test_without_deferred_capital_the_monthly_rollup_is_the_annual_series() -> None:
    """Control: on a plain deal the deal-year sums of ``levered_monthly`` ARE
    the annual levered series (within a dollar), so the partner rows tie."""
    out = _run()
    annual = [float(x) for x in out.cash_flows[1:]]
    assert _deal_year_rollup(out) == pytest.approx(annual, abs=1.0)


_XFAIL_REASON = (
    "returns.py deferred-capital monthly window off by one deal-year (FON ticket "
    "to be filed by Prem; see docs/REGRESSION_BASELINE.md 2026-11-29 FON-66 section)"
)


@pytest.mark.xfail(strict=True, reason=_XFAIL_REASON)
def test_deferred_capital_lands_in_the_same_deal_year_on_both_streams() -> None:
    dc = 500_000.0
    out = _run(deferred_capital=dc, deferred_capital_year=2, equity=EQUITY)
    annual = [float(x) for x in out.cash_flows[1:]]
    monthly = _deal_year_rollup(out)
    # The annual stream books the deployment in Year 2 (index 2 of the
    # t=0-based series); the monthly roll-up must agree.
    assert monthly == pytest.approx(annual, abs=1.0)


@pytest.mark.xfail(strict=True, reason=_XFAIL_REASON)
def test_deferred_capital_in_the_hold_year_reaches_the_monthly_stream() -> None:
    """``deferred_capital_year == hold_years``: the annual stream books ``dc``
    in Year ``hold``; the monthly window is ``hold*12 + 1 .. hold*12`` — empty —
    so the monthly stream carries no deployment at all."""
    dc = 500_000.0
    out = _run(deferred_capital=dc, deferred_capital_year=5, equity=EQUITY)
    annual = [float(x) for x in out.cash_flows[1:]]
    monthly = _deal_year_rollup(out)
    assert monthly == pytest.approx(annual, abs=1.0)
