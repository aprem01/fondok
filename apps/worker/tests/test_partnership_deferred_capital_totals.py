"""Deferred capital: the partnership totals still reconcile under pari passu.

The Returns series draws the equity at close net of the deferred capital, and
the later spend lands in the periods it is drawn in. The waterfall books a
contribution only for a period whose cash flow to equity is negative, so the
part of the deferred spend the property's own cash covers is in neither total.

On this deal: equity $19,602,900, of which $3,000,000 is deferred.
  close draw           16,602,900  (equity less the deferred capital)
  later draws           1,003,315  (periods the spend exceeded operating cash)
  total contributions  17,606,215  (not 19,602,900)
The partners' profit is the deal's profit either way.
"""

from __future__ import annotations

import pytest

from tests.test_refi_equity_and_exit_fees import _run_kimpton

DC = 3_000_000.0


@pytest.mark.asyncio
@pytest.mark.parametrize("period", ["annual", "monthly"])
async def test_deferred_capital_contributions_distributions_and_multiple_tie(period: str) -> None:
    run = await _run_kimpton(waterfall_period=period, deferred_capital=DC)
    out = run["partnership"]["outputs"]
    ret = run["returns"]["outputs"]
    equity = run["capital"]["outputs"]["equity_amount"]
    assert run["partnership"]["inputs"]["period"] == period
    assert out["waterfall_convention"] == "pari_passu"

    additional = out["gp_additional_contributions"] + out["lp_additional_contributions"]
    close_draw = out["total_contributions"] - additional
    # The close draw is the Returns series' own Year 0: equity less the deferral.
    assert close_draw == pytest.approx(equity - DC, abs=0.01)
    assert close_draw == pytest.approx(-ret["cash_flows"][0], abs=0.01)
    # Contributions: the partners' sum is the total, and it is below the sized
    # equity by the deferred spend that operating cash covered.
    assert out["gp"]["contributed_equity"] + out["lp"]["contributed_equity"] == pytest.approx(
        out["total_contributions"], abs=0.01
    )
    assert 0.0 < additional < DC
    assert out["total_contributions"] < equity
    # The gross yearly streams carry exactly the later draws and every distribution.
    gross_in = sum(out["gp_gross_contributions"]) + sum(out["lp_gross_contributions"])
    gross_out = sum(out["gp_gross_distributions"]) + sum(out["lp_gross_distributions"])
    assert gross_in == pytest.approx(additional, abs=0.01)
    assert gross_out == pytest.approx(out["total_distributable"], abs=0.01)
    assert out["gp"]["distributions"] + out["lp"]["distributions"] == pytest.approx(
        out["total_distributable"], abs=0.01
    )
    # Distributions less contributions is the deal's net cash to equity.
    assert out["total_distributable"] - out["total_contributions"] == pytest.approx(
        sum(ret["cash_flows"]), abs=1.0
    )
    assert out["deal_equity_multiple"] == pytest.approx(
        out["total_distributable"] / out["total_contributions"]
    )
    assert out["reconciles"] is True


@pytest.mark.asyncio
async def test_deferred_capital_totals_are_the_same_on_both_calendars() -> None:
    annual = (await _run_kimpton(waterfall_period="annual", deferred_capital=DC))["partnership"]["outputs"]
    monthly = (await _run_kimpton(waterfall_period="monthly", deferred_capital=DC))["partnership"]["outputs"]
    for key in ("total_contributions", "total_distributable"):
        assert annual[key] == pytest.approx(monthly[key], abs=1.0), key
