"""Cash Flow Statement — the distribution rows must tie to Net Cash Flow to
Equity by deal year (FON-66 review, 2026-11-29).

The LP / GP / Total Distributions rows are a view over the same levered cash
to equity the statement already prints. On a monthly waterfall the partner
flows are rolled up on the Returns engine's year boundaries
(``12k − acquisition_month_offset``); when they do not line up with the annual
statement — a different number of years, or a year whose LP + GP differs from
the levered row by more than a dollar — the rows are withheld with a reason
(``distributions_unavailable``) instead of printed misaligned.

Pure unit tests over ``CashFlowStatementEngine.run`` — no DB, no LLM; the
fixture helpers are the override-reconciliation test's (an all-equity deal, so
levered == unlevered).
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.engines.cash_flow import (
    DISTRIBUTIONS_NOT_TIED_REASON,
    CashFlowStatementEngine,
    CashFlowStatementInput,
    _distribution_tie_mismatch,
)
from app.engines.partnership import PartnershipOutputExt, _rollup_by_year
from fondok_schemas.partnership import PartnerReturn
from tests.test_cash_flow_override_reconciliation import (
    _EQUITY,
    _EXPENSE_NOI,
    _HOLD,
    _capital,
    _debt,
    _expense,
    _run_returns,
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


def _build(lp: list[float], gp: list[float]) -> CashFlowStatementInput:
    deal_id = uuid4()
    ret = _run_returns(_EXPENSE_NOI)
    return CashFlowStatementInput(
        deal_id=deal_id,
        capital=_capital(deal_id),
        expense=_expense(deal_id, _EXPENSE_NOI),
        debt=_debt(deal_id),
        returns=ret,
        partnership=_partnership(deal_id, lp, gp),
    )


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


def test_rows_withheld_when_the_partner_series_has_a_different_year_count() -> None:
    """A monthly waterfall rolled up on calendar-year boundaries (a 9/30 close
    on a calendar-year model: offset 9, hold 5) has a stub Year 1 and a
    trailing bucket — six rows against the statement's five — so it cannot be
    printed under the statement's year columns."""
    monthly = [-_EQUITY] + [100_000.0] * 60
    gp6 = _rollup_by_year([0.1 * x for x in monthly], 9)
    lp6 = _rollup_by_year([0.9 * x for x in monthly], 9)
    assert len(gp6) == 6 and _HOLD == 3  # the fixture's statement has 3 years
    out = CashFlowStatementEngine().run(_build(lp6, gp6))
    assert out.distributions == []
    assert out.distributions_unavailable is not None
    assert out.distributions_unavailable.startswith(DISTRIBUTIONS_NOT_TIED_REASON)
    assert "6 year(s)" in out.distributions_unavailable and "3" in out.distributions_unavailable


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
    assert "2 year(s)" in (_distribution_tie_mismatch([1.0, 2.0], [1.0, 2.0], [2.0]) or "")
