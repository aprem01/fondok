"""FON-131 — the yearly partner streams hid capital calls.

The worker nets a deficit-period capital call against the same period's
distribution before it rolls the partner streams up by deal year, so a year
holding both reached the web as ONE net number: Partnership > Cash Flows showed
a smaller distribution and a dash in the contribution column, and the GP / LP
distribution columns no longer summed to the Total row.

The engine now also publishes the GROSS halves per deal year, per partner
(``*_gross_contributions`` / ``*_gross_distributions``); the net streams are
unchanged for the IRRs and every other reader.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from fondok_schemas.partnership import WaterfallTier

from app.engines.partnership import PartnershipEngine, PartnershipInputExt

_TIERS = [WaterfallTier(label="Tier 1 (to 12%)", hurdle_rate=0.12, gp_split=0.20, lp_split=0.80)]


def _input(**kw) -> PartnershipInputExt:
    fields: dict = dict(
        deal_id=uuid4(),
        total_equity=1_000_000.0,
        gp_equity_pct=0.10,
        lp_equity_pct=0.90,
        pref_rate=0.08,
        waterfall=_TIERS,
        cash_flows=[1.0] * 3,
    )
    fields.update(kw)
    return PartnershipInputExt(**fields)


def _ticket_repro_monthly() -> list[float]:
    """Year 1: four months of $100k distributions and one $150k deficit call;
    Years 2-3 quiet, then a sale at month 36."""
    flows = [0.0] * 37
    flows[0] = -1_000_000.0
    for m in (1, 2, 3, 4):
        flows[m] = 100_000.0
    flows[6] = -150_000.0
    flows[36] = 2_000_000.0
    return flows


def _assert_gross_invariants(out) -> None:
    rows = len(out.gp_cash_flows)
    for stream in (
        out.lp_cash_flows,
        out.gp_gross_contributions,
        out.lp_gross_contributions,
        out.gp_gross_distributions,
        out.lp_gross_distributions,
    ):
        assert len(stream) == rows
    for y in range(rows):
        assert out.gp_gross_contributions[y] >= 0.0 and out.gp_gross_distributions[y] >= 0.0
        assert out.lp_gross_contributions[y] >= 0.0 and out.lp_gross_distributions[y] >= 0.0
        # Row by row the net stream is exactly gross out less gross in.
        assert out.gp_gross_distributions[y] - out.gp_gross_contributions[y] == pytest.approx(
            out.gp_cash_flows[y], abs=1e-6
        )
        assert out.lp_gross_distributions[y] - out.lp_gross_contributions[y] == pytest.approx(
            out.lp_cash_flows[y], abs=1e-6
        )
    # The distribution columns sum to the Total row; the calls to the additional equity.
    assert sum(out.gp_gross_distributions) == pytest.approx(out.gp.distributions, abs=1e-6)
    assert sum(out.lp_gross_distributions) == pytest.approx(out.lp.distributions, abs=1e-6)
    assert sum(out.gp_gross_contributions) == pytest.approx(out.gp_additional_contributions, abs=1e-6)
    assert sum(out.lp_gross_contributions) == pytest.approx(out.lp_additional_contributions, abs=1e-6)


def test_ticket_repro_year_with_a_distribution_and_a_call_is_published_gross() -> None:
    """The ticket's repro: $400k of distributions and one $150k deficit call in
    the same deal year. The net stream still reads $250,000; the gross streams
    read $400,000 out and $150,000 in, split 10 / 90."""
    out = PartnershipEngine().run(
        _input(period="monthly", cash_flows_monthly=_ticket_repro_monthly(), hold_years=3)
    )
    # Unchanged net stream (what the IRRs and the cash-flow statement read).
    assert out.gp_cash_flows[0] + out.lp_cash_flows[0] == pytest.approx(250_000.0)
    # Gross: the year's distributions and its call, kept apart.
    assert out.gp_gross_distributions[0] + out.lp_gross_distributions[0] == pytest.approx(400_000.0)
    assert out.gp_gross_contributions[0] == pytest.approx(15_000.0)
    assert out.lp_gross_contributions[0] == pytest.approx(135_000.0)
    # The first $400k is return of capital, pro-rata 10 / 90.
    assert out.gp_gross_distributions[0] == pytest.approx(40_000.0)
    assert out.lp_gross_distributions[0] == pytest.approx(360_000.0)
    # A quiet year is zero on both sides; the sale year has no call.
    assert out.gp_gross_contributions[1] == out.gp_gross_distributions[1] == 0.0
    assert out.gp_gross_contributions[2] == out.lp_gross_contributions[2] == 0.0
    assert out.gp_gross_distributions[2] + out.lp_gross_distributions[2] == pytest.approx(2_000_000.0)
    _assert_gross_invariants(out)
    # The distribution columns now sum to the Total row's gross distributions.
    assert sum(out.gp_gross_distributions) + sum(out.lp_gross_distributions) == pytest.approx(
        out.total_distributable
    )
    assert out.total_distributable == pytest.approx(2_400_000.0)
    # ... which the net streams could not: they are short by the netted call.
    net_positive = sum(v for v in out.gp_cash_flows + out.lp_cash_flows if v > 0)
    assert net_positive == pytest.approx(out.total_distributable - 150_000.0)


def test_annual_gross_capital_call_in_a_distributing_year() -> None:
    """Annual path: a year whose flow nets a gross capital call (the refinance
    equity contribution). Operating cash $400k, call $150k, so the flow is
    $250k; gross shows $400k distributed and $150k contributed."""
    out = PartnershipEngine().run(
        _input(cash_flows=[250_000.0, 0.0, 2_000_000.0], capital_calls=[150_000.0, 0.0, 0.0])
    )
    assert out.period == "annual"
    assert out.gp_cash_flows[0] + out.lp_cash_flows[0] == pytest.approx(250_000.0)
    assert out.gp_gross_distributions[0] + out.lp_gross_distributions[0] == pytest.approx(400_000.0)
    assert out.gp_gross_contributions[0] == pytest.approx(15_000.0)
    assert out.lp_gross_contributions[0] == pytest.approx(135_000.0)
    _assert_gross_invariants(out)


def test_annual_deficit_year_is_all_contribution() -> None:
    out = PartnershipEngine().run(_input(cash_flows=[100_000.0, -200_000.0, 2_000_000.0]))
    assert out.gp_gross_contributions == pytest.approx([0.0, 20_000.0, 0.0])
    assert out.lp_gross_contributions == pytest.approx([0.0, 180_000.0, 0.0])
    assert out.gp_gross_distributions[1] == out.lp_gross_distributions[1] == 0.0
    _assert_gross_invariants(out)


def test_no_calls_gross_distributions_equal_the_net_stream() -> None:
    """A deal with no deficit and no call: nothing to un-net, so the gross
    distributions are the net stream and the contributions are all zero."""
    out = PartnershipEngine().run(_input(cash_flows=[100_000.0, 120_000.0, 2_000_000.0]))
    assert out.gp_gross_distributions == out.gp_cash_flows
    assert out.lp_gross_distributions == out.lp_cash_flows
    assert out.gp_gross_contributions == [0.0, 0.0, 0.0]
    assert out.lp_gross_contributions == [0.0, 0.0, 0.0]


def test_close_draw_is_not_in_the_yearly_gross_contributions() -> None:
    """The close draw is the Close row (initial equity), not a Year-1 call."""
    out = PartnershipEngine().run(
        _input(period="monthly", cash_flows_monthly=_ticket_repro_monthly(), hold_years=3)
    )
    assert out.gp.contributed_equity == pytest.approx(100_000.0 + 15_000.0)
    assert sum(out.gp_gross_contributions) == pytest.approx(15_000.0)


def test_an_envelope_from_before_the_change_reports_the_gross_streams_missing() -> None:
    """``run_freshness`` names the new fields on a persisted run that predates
    them (the keys are absent), so the stale-run notice suggests a re-run; a
    fresh run carries them and is not stale."""
    from app.services.run_freshness import missing_block_paths

    out = PartnershipEngine().run(_input(cash_flows=[100_000.0, -200_000.0, 2_000_000.0]))
    fresh = out.model_dump(mode="json")
    assert missing_block_paths("partnership", fresh) == []
    legacy = {
        k: v
        for k, v in fresh.items()
        if k
        not in {
            "gp_gross_contributions",
            "lp_gross_contributions",
            "gp_gross_distributions",
            "lp_gross_distributions",
        }
    }
    assert missing_block_paths("partnership", legacy) == [
        "gp_gross_contributions",
        "lp_gross_contributions",
        "gp_gross_distributions",
        "lp_gross_distributions",
    ]
