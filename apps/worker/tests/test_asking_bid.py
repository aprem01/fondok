"""R-051 — Asking vs Bidding price.

* The bid is the EXISTING max-price solver's IRR-constrained price: at the bid
  the returns engine's levered IRR lands on the deal's Target LIRR.
* The asking scenario at the modeled price IS the base case (same IRR as a
  straight engine run) and says so (``asking_is_model_price``).
* No target → ``no_target`` with every bidding number ``None`` — never a
  default hurdle.
* The endpoint reads the deal's ``target_irr``, labels the asking-price
  source, and 200s without a target.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from uuid import uuid4

import pytest

_TMP_DB = Path(tempfile.gettempdir()) / "fondok-tests-asking-bid.db"
if _TMP_DB.exists():
    _TMP_DB.unlink()
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TMP_DB}"


from app.engines.asking_bid import NO_TARGET_COPY, solve_asking_and_bid  # noqa: E402
from app.engines.price_solver import IRR_TOLERANCE_PCT, solve_max_price  # noqa: E402
from app.engines.price_sizing import PriceSizing  # noqa: E402
from app.engines.returns import ReturnsEngine, ReturnsEngineInputExt  # noqa: E402
from tests.price_sizing_helpers import sized_deal  # noqa: E402
from tests.fixtures.kimpton_seed import with_year1_rates  # Review I-5: test deals state their Year-1 rates


def _base_input() -> ReturnsEngineInputExt:
    """The returns input of the shared hand-built deal ($40M, 60% LTV)."""
    return sized_deal().returns_input


def _sizing() -> PriceSizing:
    """That deal's price re-sizing (its own Capital + Debt inputs)."""
    return sized_deal().sizing


def test_asking_at_model_price_is_the_base_case() -> None:
    base = _base_input()
    res = solve_asking_and_bid(base, sizing=_sizing(), asking_price=40_000_000.0, target_irr=None, rooms=200)
    direct = ReturnsEngine().run(base)
    assert res.asking_is_model_price is True
    assert res.asking.levered_irr == pytest.approx(direct.levered_irr)
    assert res.asking.unlevered_irr == pytest.approx(direct.unlevered_irr)
    assert res.asking.total_capitalization == pytest.approx(base.equity + base.loan_amount)
    assert res.asking.price_per_key == pytest.approx(200_000.0)


def test_no_target_leaves_bidding_empty() -> None:
    res = solve_asking_and_bid(_base_input(), sizing=_sizing(), asking_price=40_000_000.0, target_irr=None)
    assert res.bid_status == "no_target"
    assert res.bid_message == NO_TARGET_COPY
    b = res.bidding
    assert all(
        v is None
        for v in (
            b.purchase_price, b.total_capitalization, b.equity,
            b.levered_irr, b.unlevered_irr, b.equity_multiple,
        )
    )
    assert res.bid_vs_asking is None


def test_bid_is_the_solver_price_and_hits_target_irr() -> None:
    base = _base_input()
    target = 0.15
    res = solve_asking_and_bid(base, sizing=_sizing(), asking_price=40_000_000.0, target_irr=target)
    solver = solve_max_price(base, sizing=_sizing(), target_irr=target, target_em=None)
    assert res.bid_status == "converged"
    assert res.bidding.purchase_price == pytest.approx(solver.max_price_for_irr)
    # Solved backward: at the bid the engine's levered IRR is the target.
    assert res.bidding.levered_irr == pytest.approx(target, abs=2 * IRR_TOLERANCE_PCT + 0.002)
    # Capitalization identity: the bid is a re-sized deal — the loan follows
    # the deal's LTV on the bid price, closing costs and the loan fee follow
    # too, and equity is what is left (never "the old loan, equity ± Δprice").
    delta = res.bidding.purchase_price - 40_000_000.0
    bid = sized_deal(purchase_price=res.bidding.purchase_price).returns_input
    assert bid.loan_amount == pytest.approx(0.60 * res.bidding.purchase_price)
    assert res.bidding.equity == pytest.approx(bid.equity)
    assert res.bidding.total_capitalization == pytest.approx(bid.equity + bid.loan_amount)
    assert res.bid_vs_asking == pytest.approx(delta)


def test_higher_target_means_lower_bid() -> None:
    base = _base_input()
    lo = solve_asking_and_bid(base, sizing=_sizing(), asking_price=40e6, target_irr=0.12)
    hi = solve_asking_and_bid(base, sizing=_sizing(), asking_price=40e6, target_irr=0.18)
    assert lo.bid_status == hi.bid_status == "converged"
    assert hi.bidding.purchase_price < lo.bidding.purchase_price


def test_out_of_bracket_target_reports_status_not_a_price() -> None:
    # A hurdle that clears even at 2x the modeled price: the solver's bracket
    # end must never be dressed up as a bid.
    res = solve_asking_and_bid(_base_input(), sizing=_sizing(), asking_price=40e6, target_irr=-0.4)
    assert res.bid_status == "above_ceiling"
    assert res.bidding.purchase_price is None
    assert res.bid_message


def test_asking_off_model_price_is_repriced() -> None:
    base = _base_input()
    res = solve_asking_and_bid(base, sizing=_sizing(), asking_price=42_000_000.0, target_irr=None)
    assert res.asking_is_model_price is False
    assert res.asking.purchase_price == 42_000_000.0
    assert res.asking.levered_irr < ReturnsEngine().run(base).levered_irr


# ─────────────────────────── endpoint ────────────────────────────────


@pytest.fixture(autouse=True)
async def _migrated() -> None:
    from app.migrations import run_startup_migrations

    await run_startup_migrations()


def _client():
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _create(client, tenant: str, **extra) -> str:
    r = await client.post(
        "/deals",
        json={"name": "Asking", "city": "Miami", "keys": 132, **extra},
        headers={"X-Tenant-Id": tenant},
    )
    assert r.status_code == 201, r.text
    deal_id = r.json()["id"]
    # Review I-5 — the test deal states its Year-1 rates (no seeded rate).
    r = await client.patch(
        f"/deals/{deal_id}", json={"field_overrides": with_year1_rates()}, headers={"X-Tenant-Id": tenant}
    )
    assert r.status_code == 200, r.text
    return deal_id


async def test_endpoint_solves_bid_from_deal_target() -> None:
    tenant = str(uuid4())
    async with _client() as client:
        deal_id = await _create(client, tenant, target_irr=0.15, purchase_price=36_400_000)
        r = await client.get(
            f"/analysis/{deal_id}/pricing/asking-vs-bid", headers={"X-Tenant-Id": tenant}
        )
        assert r.status_code == 200, r.text
        body = r.json()
    assert body["target_irr"] == 0.15
    # No OM extracted → the asking column is the modeled price, labelled.
    assert body["om_asking_price"] is None
    assert body["asking_price_source"] == "model_purchase_price"
    assert body["asking_price_label"] == "Deal record purchase price"
    assert body["asking_is_model_price"] is True
    assert body["asking"]["purchase_price"] == pytest.approx(36_400_000)
    assert body["asking"]["renovation"] is not None
    assert body["bid_status"] in {"converged", "unreachable", "above_ceiling"}
    if body["bid_status"] == "converged":
        assert body["bidding"]["levered_irr"] == pytest.approx(0.15, abs=0.003)
        assert body["bidding"]["renovation"] == body["asking"]["renovation"]


async def test_endpoint_without_target_returns_no_target() -> None:
    tenant = str(uuid4())
    async with _client() as client:
        # A priced deal with no target: the asking column is modeled, the
        # bid column says "no target". (The price is the deal's own —
        # 2026-10-30: nothing is seeded for a deal without one; see the
        # next test.)
        deal_id = await _create(client, tenant, purchase_price=36_400_000)
        r = await client.get(
            f"/analysis/{deal_id}/pricing/asking-vs-bid", headers={"X-Tenant-Id": tenant}
        )
        assert r.status_code == 200, r.text
        body = r.json()
    assert body["target_irr"] is None
    assert body["bid_status"] == "no_target"
    assert body["bid_message"] == NO_TARGET_COPY
    assert body["bidding"]["purchase_price"] is None
    assert body["bidding"]["levered_irr"] is None
    assert body["bidding"]["renovation"] is None
    assert body["asking"]["levered_irr"] is not None


async def test_endpoint_refuses_a_deal_without_a_purchase_price() -> None:
    """No purchase price → no asking column to model. Until 2026-10-30 the
    pricing chain ran on the seeded $36.4M; it now answers 422 naming the
    missing input (the app-level ``MissingIdentityInputsError`` handler)."""
    tenant = str(uuid4())
    async with _client() as client:
        deal_id = await _create(client, tenant)  # keys only
        r = await client.get(
            f"/analysis/{deal_id}/pricing/asking-vs-bid", headers={"X-Tenant-Id": tenant}
        )
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "missing_identity_inputs"
    assert detail["missing"] == ["purchase_price"]
    assert "36" not in r.text.replace("422", "")  # no seeded price anywhere in the answer
