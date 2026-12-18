"""The annual partnership waterfall charges deferred capital once.

The annual walk's series is a close draw followed by the Returns annual
levered rows. With deferred capital those rows carry the later draws, so the
close draw must be the annual stream's own Year 0 (the equity at close net of
what is deferred). It used to be the full sized equity, so the deferred amount
was charged twice and the partners' profit sat below the deal's by exactly
that amount. The monthly walk never had the problem: it reads its close draw
from the monthly series.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from fondok_schemas.partnership import WaterfallTier

from app.engines.partnership import PartnershipEngine, PartnershipInputExt
from tests.test_refi_equity_and_exit_fees import _run_kimpton

DC = 3_000_000.0


def _partner_net(part: dict) -> float:
    return (
        part["gp"]["distributions"] + part["lp"]["distributions"] - part["total_contributions"]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("dy", [None, 0, 2])
async def test_annual_partner_profit_is_the_deal_profit_and_the_monthly_paths(
    dy: int | None,
) -> None:
    deferred: dict[str, object] = {"deferred_capital": DC}
    if dy is not None:
        deferred["deferred_capital_year"] = dy
    annual = await _run_kimpton(waterfall_period="annual", **deferred)
    monthly = await _run_kimpton(waterfall_period="monthly", **deferred)
    assert annual["partnership"]["inputs"]["period"] == "annual"
    assert monthly["partnership"]["inputs"]["period"] == "monthly"
    ret = annual["returns"]["outputs"]
    equity = annual["capital"]["outputs"]["equity_amount"]
    # The deal really defers: the close is lighter than the sized equity.
    assert ret["cash_flows"][0] == pytest.approx(-(equity - DC), abs=0.01)
    deal_net = sum(ret["cash_flows"])
    assert deal_net == pytest.approx(sum(monthly["returns"]["outputs"]["levered_monthly"]), abs=1.0)

    pin = annual["partnership"]["inputs"]
    assert pin["total_equity"] == equity
    assert pin["close_equity"] == pytest.approx(equity - DC, abs=0.01)
    annual_net = _partner_net(annual["partnership"]["outputs"])
    monthly_net = _partner_net(monthly["partnership"]["outputs"])
    assert annual_net == pytest.approx(deal_net, abs=1.0)
    assert annual_net == pytest.approx(monthly_net, abs=1.0)
    assert annual["partnership"]["outputs"]["reconciles"] is True
    assert annual["cash_flow"]["status"] == "complete", annual["cash_flow"]
    assert annual["cash_flow"]["outputs"]["distributions_unavailable"] is None

    # Without the fix: the full equity at close beside the same rows loses
    # exactly the deferred amount.
    legacy = PartnershipEngine().run(
        PartnershipInputExt.model_validate({**pin, "close_equity": None})
    )
    legacy_net = (
        legacy.gp.distributions + legacy.lp.distributions - legacy.total_contributions
    )
    assert legacy_net == pytest.approx(deal_net - DC, abs=1.0)


@pytest.mark.asyncio
async def test_without_deferred_capital_the_annual_waterfall_is_unchanged() -> None:
    rows = await _run_kimpton(waterfall_period="annual")
    pin = rows["partnership"]["inputs"]
    # The close draw IS the sized equity, bit for bit ...
    assert pin["close_equity"] == pin["total_equity"]
    assert pin["total_equity"] == rows["capital"]["outputs"]["equity_amount"]
    # ... so the run is the run the engine gives with no close draw stated
    # (what the runner passed before), provenance included.
    built = PartnershipEngine().run(PartnershipInputExt.model_validate(pin))
    legacy = PartnershipEngine().run(
        PartnershipInputExt.model_validate({**pin, "close_equity": None})
    )
    assert built.model_dump() == legacy.model_dump()
    part = rows["partnership"]["outputs"]
    assert part["gp"]["irr"] == legacy.gp.irr and part["lp"]["irr"] == legacy.lp.irr
    assert part["total_contributions"] == legacy.total_contributions
    assert _partner_net(part) == pytest.approx(sum(rows["returns"]["outputs"]["cash_flows"]), abs=1.0)
    trace = built.provenance["gp.contributed_equity"]
    assert trace.formula.startswith("contributed_equity = total_equity ")
    assert {i.name for i in trace.inputs} == {"total_equity", "gp_equity_pct"}


def _engine_input(**kw: object) -> PartnershipInputExt:
    base: dict[str, object] = dict(
        deal_id=uuid4(),
        total_equity=10_000_000.0,
        gp_equity_pct=0.1,
        lp_equity_pct=0.9,
        pref_rate=0.08,
        waterfall=[
            WaterfallTier(label="Pref", hurdle_rate=0.08, gp_split=0.1, lp_split=0.9),
            WaterfallTier(label="Promote", hurdle_rate=1.0, gp_split=0.3, lp_split=0.7),
        ],
        # Year 2 carries a 3,000,000 deferred draw netted into its cash.
        cash_flows=[800_000.0, -2_200_000.0, 900_000.0, 16_000_000.0],
        period="annual",
    )
    base.update(kw)
    return PartnershipInputExt(**base)  # type: ignore[arg-type]


def test_the_annual_walk_draws_the_stated_close_equity() -> None:
    """Engine level: period 0 is ``close_equity`` when given, so the partner
    flows add up to the series the walk was handed; None keeps the sized
    equity (and the provenance that names it)."""
    flows = _engine_input().cash_flows
    out = PartnershipEngine().run(_engine_input(close_equity=7_000_000.0))
    net = out.gp.distributions + out.lp.distributions - out.total_contributions
    assert net == pytest.approx(sum(flows) - 7_000_000.0, abs=0.01)
    # 7.0M at close + the 2.2M Year-2 call, pro-rata.
    assert out.total_contributions == pytest.approx(9_200_000.0, abs=0.01)
    trace = out.provenance["gp.contributed_equity"]
    assert "close_equity" in trace.formula
    assert next(i for i in trace.inputs if i.name == "close_equity").value == 7_000_000.0

    legacy = PartnershipEngine().run(_engine_input())
    legacy_net = legacy.gp.distributions + legacy.lp.distributions - legacy.total_contributions
    assert legacy_net == pytest.approx(sum(flows) - 10_000_000.0, abs=0.01)
    assert "total_equity" in legacy.provenance["gp.contributed_equity"].formula
    same = PartnershipEngine().run(_engine_input(close_equity=10_000_000.0))
    assert same.model_dump(exclude={"deal_id"}) == legacy.model_dump(exclude={"deal_id"})
