"""FON-141 — the Partnership summary's deal-level multiple must tie on the page.

On the QA deal the Partnership summary printed the Returns engine's multiple
(1.97x) beside $41,283,285 of distributions and $21,319,269 of total invested
equity (initial $20,622,900 + $696,369 of capital calls). Neither
$41,283,285 / $21,319,269 (1.94x) nor $41,283,285 / $20,622,900 (2.00x) is
1.97x: the Returns multiple is struck on the deal's cash flow to equity before
the partnership split, on its own basis.

The partnership engine now publishes ``deal_equity_multiple`` =
``total_distributable / total_contributions``, the figure that ties to the
totals on the same page. The Returns engine's headline is untouched.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from fondok_schemas.partnership import WaterfallTier

from app.engines.partnership import PartnershipEngine, PartnershipInputExt

_TIERS = [WaterfallTier(label="Tier 1 (to 12%)", hurdle_rate=0.12, gp_split=0.20, lp_split=0.80)]

# The QA deal's totals, as two cash flows: initial equity $20,622,900, one
# $696,369 deficit year, then $41,283,285 back.
_INITIAL = 20_622_900.0
_CALL = 696_369.0
_DISTRIBUTED = 41_283_285.0


def _run(cash_flows: list[float], **kw):
    fields: dict = dict(
        deal_id=uuid4(),
        total_equity=_INITIAL,
        gp_equity_pct=0.10,
        lp_equity_pct=0.90,
        pref_rate=0.08,
        waterfall=_TIERS,
        cash_flows=cash_flows,
    )
    fields.update(kw)
    return PartnershipEngine().run(PartnershipInputExt(**fields))


def test_deal_multiple_is_gross_distributions_over_total_invested_equity() -> None:
    out = _run([-_CALL, _DISTRIBUTED])
    assert out.total_distributable == pytest.approx(_DISTRIBUTED)
    assert out.total_contributions == pytest.approx(_INITIAL + _CALL)  # 21,319,269
    # 41,283,285 / 21,319,269 = 1.9364...  → 1.94x
    assert out.deal_equity_multiple == pytest.approx(41_283_285.0 / 21_319_269.0)
    assert f"{out.deal_equity_multiple:.2f}x" == "1.94x"
    # It ties to the published totals exactly, whatever they are.
    assert out.deal_equity_multiple == out.total_distributable / out.total_contributions
    # Not the Returns basis (net cash flow to equity over equity at close, 1.97x) ...
    returns_basis = (_DISTRIBUTED - _CALL) / _INITIAL
    assert f"{returns_basis:.2f}x" == "1.97x"
    assert out.deal_equity_multiple != pytest.approx(returns_basis, abs=0.005)
    # ... and not gross distributions over initial equity alone (2.00x).
    assert f"{_DISTRIBUTED / _INITIAL:.2f}x" == "2.00x"
    assert out.deal_equity_multiple != pytest.approx(_DISTRIBUTED / _INITIAL, abs=0.005)
    # The profit is the same on either basis: only the ratio differs.
    assert out.total_distributable - out.total_contributions == pytest.approx(19_964_016.0)


def test_partner_multiples_and_the_deal_multiple_share_one_basis() -> None:
    """LP and GP multiples are distributions over contributions; the deal
    multiple is the same ratio over both partners, so it always sits between
    them and equals their contribution-weighted average."""
    out = _run([-_CALL, _DISTRIBUTED])
    lo, hi = sorted((out.lp.equity_multiple, out.gp.equity_multiple))
    assert lo <= out.deal_equity_multiple <= hi
    weighted = (
        out.lp.equity_multiple * out.lp.contributed_equity
        + out.gp.equity_multiple * out.gp.contributed_equity
    ) / out.total_contributions
    assert out.deal_equity_multiple == pytest.approx(weighted)


def test_no_capital_call_the_deal_multiple_is_distributions_over_equity() -> None:
    """Without a call the gross basis and the Returns basis are the same number."""
    out = _run([1_000_000.0, 40_000_000.0])
    assert out.deal_equity_multiple == pytest.approx(41_000_000.0 / _INITIAL)


def test_monthly_run_with_deficit_months_ties_too() -> None:
    flows = [0.0] * 25
    flows[0] = -_INITIAL
    flows[5] = -400_000.0
    flows[9] = -296_369.0
    flows[12] = 1_283_285.0
    flows[24] = 40_000_000.0
    out = _run([1.0, 1.0], period="monthly", cash_flows_monthly=flows, hold_years=2)
    assert out.total_contributions == pytest.approx(_INITIAL + _CALL)
    assert out.deal_equity_multiple == pytest.approx(_DISTRIBUTED / (_INITIAL + _CALL))


def test_gross_capital_call_counts_as_invested_equity() -> None:
    """A gross call (refinance equity contribution) is invested equity and the
    operating cash it was netted against is a distribution."""
    out = _run([250_000.0, 41_000_000.0], capital_calls=[150_000.0, 0.0])
    assert out.total_contributions == pytest.approx(_INITIAL + 150_000.0)
    assert out.total_distributable == pytest.approx(400_000.0 + 41_000_000.0)
    assert out.deal_equity_multiple == pytest.approx(41_400_000.0 / (_INITIAL + 150_000.0))


def test_deal_multiple_carries_a_provenance_trace_to_the_two_totals() -> None:
    out = _run([-_CALL, _DISTRIBUTED])
    trace = out.provenance["deal_equity_multiple"]
    assert trace.value == out.deal_equity_multiple
    assert trace.formula == "deal_equity_multiple = total_distributable ÷ total_contributions"
    assert {i.name: i.value for i in trace.inputs} == {
        "total_distributable": out.total_distributable,
        "total_contributions": out.total_contributions,
    }


def test_the_provenance_note_names_the_two_totals_and_claims_no_returns_formula() -> None:
    """Review follow-up: the note said the Returns multiple "divides net cash
    flow to equity by the equity funded at close", which is not what every
    Returns path does. It now says only what this figure is."""
    note = _run([-_CALL, _DISTRIBUTED]).provenance["deal_equity_multiple"].note
    assert note == (
        "Total distributions divided by total contributions, the two totals of this "
        "waterfall. The Returns equity multiple is struck on the deal's cash flow to "
        "equity before the partnership split, so it can differ when the hold has "
        "capital calls."
    )
    assert "funded at close" not in note and "equity at close plus" not in note


def test_deferred_capital_the_multiple_divides_by_the_contributions_the_engine_reports() -> None:
    """Capital deferred past the close. The deal's equity is $17,040,000, of
    which $3,000,000 is spent over the first twelve months. The monthly series
    draws $14,040,000 at close; each of those months nets $50,000 of operating
    cash against a $250,000 spend, so the waterfall books a $200,000 draw.

      total contributions = 14,040,000 + 12 x 200,000 = 16,440,000
      (not 17,040,000: the $600,000 the property's own cash covered is no draw)

    The published multiple divides by that same 16,440,000, the figure the tab
    prints as Total Invested Equity, so card, label and division agree.
    """
    monthly = [-14_040_000.0] + [-200_000.0] * 12 + [100_000.0] * 47 + [25_900_000.0]
    out = _run(
        [1.0] * 5, total_equity=17_040_000.0, period="monthly",
        cash_flows_monthly=monthly, hold_years=5,
    )
    assert out.total_contributions == pytest.approx(16_440_000.0)
    assert out.gp.contributed_equity + out.lp.contributed_equity == pytest.approx(16_440_000.0)
    assert out.gp_additional_contributions + out.lp_additional_contributions == pytest.approx(2_400_000.0)
    assert out.total_distributable == pytest.approx(47 * 100_000.0 + 25_900_000.0)
    assert out.deal_equity_multiple == pytest.approx(30_600_000.0 / 16_440_000.0)
    assert out.deal_equity_multiple == pytest.approx(out.total_distributable / out.total_contributions)


def test_an_envelope_from_before_the_change_reports_the_field_missing() -> None:
    from app.services.run_freshness import missing_block_paths

    fresh = _run([-_CALL, _DISTRIBUTED]).model_dump(mode="json")
    assert missing_block_paths("partnership", fresh) == []
    legacy = {k: v for k, v in fresh.items() if k != "deal_equity_multiple"}
    assert missing_block_paths("partnership", legacy) == ["deal_equity_multiple"]
