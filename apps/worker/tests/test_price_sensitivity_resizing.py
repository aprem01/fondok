"""A purchase-price flex re-sizes the deal — it is not a field swap.

Defect: the sensitivity grids with purchase price on the row axis printed the
same levered IRR / equity multiple on every price row. The grid replaced
``purchase_price`` on the Returns assumptions, but the Returns engine levers
the deal from the Capital engine's equity and the Debt engine's loan, which
the flex never touched.

The rule now (``app.engines.price_sizing``): a price cell is a deal bought at
that price — closing costs scale with it, the senior loan follows the deal's
own sizing rule (LTV on price, LTC on cost, or a pinned principal that does
not move), the loan fee follows the loan, and equity, debt service and the
exit payoff follow from those. The NOI path, the renovation budget and the
sale value do not move. A cell equals a full model run at that price; the max
price solver and the asking-vs-bid summary use the same re-sizing.
"""

from __future__ import annotations

import os
import tempfile
from itertools import pairwise
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

_TMP_DB = Path(tempfile.gettempdir()) / "fondok-tests-price-sensitivity-resizing.db"
if _TMP_DB.exists():
    _TMP_DB.unlink()
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TMP_DB}"

from app.engines.asking_bid import solve_asking_and_bid  # noqa: E402
from app.engines.max_price_grid import run_max_price_grid  # noqa: E402
from app.engines.price_sizing import (  # noqa: E402
    DRAW_SCHEDULE_UNAVAILABLE_MESSAGE,
    PriceNotFinanceableError,
    PriceResizeUnavailableError,
    PriceSizing,
)
from app.engines.price_solver import (  # noqa: E402
    IRR_CAP,
    IRR_TOLERANCE_PCT,
    _flex_price,
    solve_max_price,
)
from app.engines.returns import ReturnsEngine  # noqa: E402
from app.engines.sensitivity import (  # noqa: E402
    SensitivityEngine,
    SensitivityInput,
    SensitivitySpec,
)
from tests.fixtures.kimpton_seed import KIMPTON_FIXTURE_DEAL_ID, kimpton_seed  # noqa: E402
from tests.price_sizing_helpers import SizedDeal, returns_input_at, sized_deal  # noqa: E402

PRICES = [38_000_000.0, 39_000_000.0, 40_000_000.0, 41_000_000.0, 42_000_000.0]
CAPS = [0.07, 0.075, 0.08]
BASE_PRICE, BASE_CAP = 40_000_000.0, 0.075


def _spec(metric: str, key: str = "g") -> SensitivitySpec:
    return SensitivitySpec(
        key=key, label=key,
        row_variable="purchase_price", row_values=PRICES,
        col_variable="exit_cap_rate", col_values=CAPS,
        metric=metric,  # type: ignore[arg-type]
    )


def _grid(deal: SizedDeal, metric: str, **input_kw: Any) -> dict[tuple[float, float], Any]:
    kw: dict[str, Any] = dict(
        base_debt_input=deal.debt_input, base_capital_input=deal.capital_input
    )
    kw.update(input_kw)
    out = SensitivityEngine().run(
        SensitivityInput(
            deal_id=deal.returns_input.deal_id,
            base_returns_input=deal.returns_input,
            row_variable="exit_cap_rate", row_values=CAPS,
            col_variable="revpar_growth", col_values=[0.02, 0.03],
            metric="levered_irr",
            specs=[_spec(metric)],
            **kw,
        )
    )
    matrix = next((m for m in out.matrices if m.key == "g"), None)
    assert matrix is not None, "the purchase-price grid was omitted"
    return {(c.row_value, c.col_value): c for c in matrix.cells}


def _full_run(deal: SizedDeal, price: float, exit_cap: float = BASE_CAP):
    """An independent full model run at ``price``: Capital → Debt → Returns
    from the deal's inputs, never through ``PriceSizing``."""
    ri = deal.returns_input
    rerun = returns_input_at(
        deal.capital_input.model_copy(update={"purchase_price": price}),
        deal.debt_input,
        exit_cap=exit_cap,
        growth=ri.assumptions.revpar_growth,
        noi_by_year=list(ri.noi_by_year),
    )
    return rerun, ReturnsEngine().run(rerun)


# ─────────────────────────── the defect ───────────────────────────────


@pytest.mark.parametrize("metric", ["levered_irr", "equity_multiple", "year_one_coc"])
def test_rows_differ_across_purchase_price(metric: str) -> None:
    cells = _grid(sized_deal(), metric)
    column = [cells[(p, BASE_CAP)].value for p in PRICES]
    # Paying more for the same NOI and the same sale lowers every return.
    assert all(a > b for a, b in pairwise(column)), column
    assert len({round(v, 9) for v in column}) == len(PRICES)


@pytest.mark.parametrize("metric", ["levered_irr", "equity_multiple", "unlevered_irr"])
def test_base_cell_is_exactly_the_base_run(metric: str) -> None:
    deal = sized_deal()
    cell = _grid(deal, metric)[(BASE_PRICE, BASE_CAP)]
    assert cell.is_base is True
    assert cell.value == getattr(ReturnsEngine().run(deal.returns_input), metric)


# ─────────────── a cell is a full model run at that price ─────────────


#: The deal's loan sizing rule → the loan a deal bought at ``price`` carries.
#: Closing costs are 2% of price; the LTC deal has a $4M renovation.
_RULES: dict[str, tuple[dict[str, Any], Any]] = {
    "ltv_on_price": ({}, lambda price: 0.60 * price),
    "ltc_on_cost": (
        {"debt_basis": "cost", "renovation_budget": 4_000_000.0},
        lambda price: 0.60 * (price * 1.02 + 4_000_000.0),
    ),
    "pinned_principal": ({"senior_loan_amount": 23_000_000.0}, lambda price: 23_000_000.0),
}


@pytest.mark.parametrize("rule", sorted(_RULES))
@pytest.mark.parametrize("metric", ["levered_irr", "equity_multiple"])
def test_flexed_cell_equals_a_full_run_at_that_price(rule: str, metric: str) -> None:
    capital_kw, loan_at = _RULES[rule]
    deal = sized_deal(**capital_kw)
    cells = _grid(deal, metric)
    for price in PRICES:
        for cap in CAPS:
            rerun, out = _full_run(deal, price, cap)
            # The loan is the deal's own rule applied at THIS price…
            assert rerun.loan_amount == pytest.approx(loan_at(price), abs=1e-6)
            # …and the cell is that deal's return, to the last digit.
            assert cells[(price, cap)].value == pytest.approx(
                getattr(out, metric), abs=1e-12
            ), (rule, price, cap)


def test_ltv_and_ltc_deals_size_differently_at_the_same_price() -> None:
    ltv = sized_deal().sizing.financing_at(42_000_000.0)
    ltc = sized_deal(debt_basis="cost").sizing.financing_at(42_000_000.0)
    assert ltv["loan_amount"] == pytest.approx(0.60 * 42_000_000.0)
    assert ltc["loan_amount"] == pytest.approx(0.60 * 42_000_000.0 * 1.02)
    assert ltc["equity"] < ltv["equity"]


def test_resizing_moves_loan_equity_and_debt_service_with_price() -> None:
    deal = sized_deal()
    base = deal.sizing.financing_at(BASE_PRICE)
    up = deal.sizing.financing_at(42_000_000.0)
    # LTV on price: +$2.0M price → +$1.2M loan.
    assert up["loan_amount"] - base["loan_amount"] == pytest.approx(1_200_000.0)
    # Uses grow by the price, its 2% closing costs and the 1% fee on the extra
    # loan; equity funds what the extra loan does not.
    assert up["equity"] - base["equity"] == pytest.approx(
        2_000_000.0 * 1.02 + 0.01 * 1_200_000.0 - 1_200_000.0
    )
    assert up["annual_debt_service"] / base["annual_debt_service"] == pytest.approx(
        up["loan_amount"] / base["loan_amount"]
    )
    assert up["loan_balance_at_exit"] > base["loan_balance_at_exit"]
    # At the deal's own price the re-sizing IS the base run's financing.
    for field in ("loan_amount", "equity", "annual_debt_service", "loan_balance_at_exit"):
        assert base[field] == getattr(deal.returns_input, field)


def test_price_does_not_move_noi_or_the_sale_value() -> None:
    deal = sized_deal()
    sale = _grid(deal, "gross_sale_price")
    for cap in CAPS:
        assert len({sale[(p, cap)].value for p in PRICES}) == 1
    resized = deal.sizing.resize(deal.returns_input, 42_000_000.0)
    assert resized.noi_by_year == deal.returns_input.noi_by_year
    assert resized.assumptions.purchase_price == 42_000_000.0
    assert resized.assumptions.exit_cap_rate == deal.returns_input.assumptions.exit_cap_rate


# ─────────────────────── unavailable, never guessed ───────────────────


@pytest.mark.parametrize("missing", ["base_capital_input", "base_debt_input"])
def test_price_grid_is_omitted_without_the_sizing_inputs(missing: str) -> None:
    deal = sized_deal()
    out = SensitivityEngine().run(
        SensitivityInput(
            deal_id=deal.returns_input.deal_id,
            base_returns_input=deal.returns_input,
            row_variable="exit_cap_rate", row_values=CAPS,
            col_variable="revpar_growth", col_values=[0.02, 0.03],
            metric="levered_irr",
            specs=[
                _spec("levered_irr"),
                SensitivitySpec(
                    key="kept", label="kept",
                    row_variable="exit_cap_rate", row_values=CAPS,
                    col_variable="revpar_growth", col_values=[0.02, 0.03],
                ),
            ],
            **{
                "base_capital_input": deal.capital_input,
                "base_debt_input": deal.debt_input,
                missing: None,
            },
        )
    )
    assert [m.key for m in out.matrices] == ["kept"]


def test_price_grid_is_omitted_when_the_stack_does_not_close() -> None:
    # A pinned $41M loan against a $38M price ($38.76M cost, + fee): the loan
    # exceeds the cost it funds, so there is no equity and no return to print.
    deal = sized_deal(senior_loan_amount=41_000_000.0, purchase_price=44_000_000.0)
    with pytest.raises(PriceNotFinanceableError):
        deal.sizing.financing_at(38_000_000.0)
    out = SensitivityEngine().run(
        SensitivityInput(
            deal_id=deal.returns_input.deal_id,
            base_returns_input=deal.returns_input,
            row_variable="exit_cap_rate", row_values=CAPS,
            col_variable="revpar_growth", col_values=[0.02, 0.03],
            metric="levered_irr",
            specs=[_spec("levered_irr")],
            base_capital_input=deal.capital_input,
            base_debt_input=deal.debt_input,
        )
    )
    assert all(m.key != "g" for m in out.matrices)


# ─────────────── the pricing tool is the same calculation ─────────────


@pytest.mark.parametrize("rule", sorted(_RULES))
def test_solver_price_flex_is_the_grid_cell(rule: str) -> None:
    deal = sized_deal(**_RULES[rule][0])
    irr = _grid(deal, "levered_irr")
    em = _grid(deal, "equity_multiple")
    for price in PRICES:
        out = ReturnsEngine().run(_flex_price(deal.returns_input, price, deal.sizing))
        assert out.levered_irr == pytest.approx(irr[(price, BASE_CAP)].value, abs=1e-12)
        assert out.equity_multiple == pytest.approx(em[(price, BASE_CAP)].value, abs=1e-12)


@pytest.mark.parametrize("rule", sorted(_RULES))
@pytest.mark.parametrize("price", [38_000_000.0, 42_000_000.0])
def test_max_price_for_a_grid_cells_irr_is_that_rows_price(rule: str, price: float) -> None:
    """Read the levered IRR off a grid row, ask the solver for the price that
    earns it: the answer is that row's price (within the solver's tolerance)."""
    deal = sized_deal(**_RULES[rule][0])
    irr_at_row = _grid(deal, "levered_irr")[(price, BASE_CAP)].value
    res = solve_max_price(
        deal.returns_input, sizing=deal.sizing, target_irr=irr_at_row, target_em=None
    )
    assert res.irr_status == "converged"
    solved = ReturnsEngine().run(
        _flex_price(deal.returns_input, res.max_price_for_irr, deal.sizing)
    )
    assert solved.levered_irr == pytest.approx(irr_at_row, abs=IRR_TOLERANCE_PCT)
    # 5bp of IRR is worth well under 0.5% of price on this deal.
    assert res.max_price_for_irr == pytest.approx(price, rel=0.005)


def test_asking_scenario_off_the_model_price_is_the_grid_row() -> None:
    deal = sized_deal()
    res = solve_asking_and_bid(
        deal.returns_input, sizing=deal.sizing, asking_price=42_000_000.0,
        target_irr=None, rooms=200,
    )
    _rerun, out = _full_run(deal, 42_000_000.0)
    assert res.asking.levered_irr == pytest.approx(out.levered_irr, abs=1e-12)
    assert res.asking.levered_irr == pytest.approx(
        _grid(deal, "levered_irr")[(42_000_000.0, BASE_CAP)].value, abs=1e-12
    )
    assert res.asking.equity == pytest.approx(_rerun.equity)
    assert res.asking.total_capitalization == pytest.approx(
        _rerun.equity + _rerun.loan_amount
    )


def test_solver_never_reports_a_price_the_deal_cannot_be_sized_at() -> None:
    # Pinned $30M loan on a $40M deal: at the 50% floor ($20M) the loan covers
    # the whole cost. The search treats "no equity" as "any hurdle clears" and
    # walks up to a real price; it must not crash or report the floor.
    deal = sized_deal(senior_loan_amount=30_000_000.0)
    with pytest.raises(PriceNotFinanceableError):
        deal.sizing.financing_at(20_000_000.0)
    res = solve_max_price(
        deal.returns_input, sizing=deal.sizing, target_irr=0.15, target_em=None
    )
    assert res.irr_status == "converged"
    solved = ReturnsEngine().run(
        _flex_price(deal.returns_input, res.max_price_for_irr, deal.sizing)
    )
    assert solved.levered_irr == pytest.approx(0.15, abs=IRR_TOLERANCE_PCT)


# ───────────── the real pipeline: Kimpton, grid vs full re-runs ───────


_PRICE_GRIDS = {
    "irr_price_exit": ("levered_irr", "exit_cap_rate"),
    "em_price_exit": ("equity_multiple", "exit_cap_rate"),
    "irr_price_revpar": ("levered_irr", "revpar_growth"),
    "em_price_revpar": ("equity_multiple", "revpar_growth"),
}


async def _run_kimpton(**overrides: object) -> dict:
    from app.database import get_session_factory
    from app.migrations import run_startup_migrations
    from app.services.engine_runner import get_run_scoped_outputs, run_all_engines

    await run_startup_migrations()
    seed = kimpton_seed()
    seed.update(overrides)
    tenant_id = str(uuid4())
    async with get_session_factory()() as session:
        await run_all_engines(
            session, deal_id=KIMPTON_FIXTURE_DEAL_ID, tenant_id=tenant_id,
            run_id=str(uuid4()), assumptions=seed,
        )
        return await get_run_scoped_outputs(
            session, deal_id=KIMPTON_FIXTURE_DEAL_ID, tenant_id=tenant_id
        )


def _matrix(rows: dict, key: str) -> dict:
    return next(m for m in rows["sensitivity"]["outputs"]["matrices"] if m["key"] == key)


def _cell(matrix: dict, row: float, col: float) -> dict:
    return next(
        c for c in matrix["cells"] if c["row_value"] == row and c["col_value"] == col
    )


@pytest.mark.asyncio
async def test_kimpton_price_grids_equal_full_pipeline_runs_at_each_price() -> None:
    base = await _run_kimpton()
    headline = base["returns"]["outputs"]
    seed = kimpton_seed()
    base_price = float(seed["purchase_price"])
    prices = _matrix(base, "irr_price_exit")["rows"]
    assert base_price in prices and len(set(prices)) == 5

    reruns = {p: await _run_kimpton(purchase_price=p) for p in prices if p != base_price}
    reruns[base_price] = base

    for key, (metric, col_var) in _PRICE_GRIDS.items():
        matrix = _matrix(base, key)
        assert matrix["col_variable"] == col_var
        # The deal's own value on the column axis (the base cell's column).
        base_col = next(c for c in matrix["cells"] if c["is_base"])["col_value"]
        column = [_cell(matrix, p, base_col)["value"] for p in prices]
        # The defect: every row printed the same number.
        assert all(a > b for a, b in pairwise(column)), (key, column)
        for p in prices:
            full = reruns[p]
            # Loan and equity are the full run's at that price (65% LTV here).
            assert full["capital"]["outputs"]["debt_amount"] == pytest.approx(0.65 * p)
            assert _cell(matrix, p, base_col)["value"] == pytest.approx(
                full["returns"]["outputs"][metric], abs=1e-12
            ), (key, p)
        # The base cell is the headline, exactly.
        base_cell = _cell(matrix, base_price, base_col)
        assert base_cell["is_base"] is True
        assert base_cell["value"] == headline[metric]

    # NOI and the sale value do not move with the price in the real pipeline.
    for p in prices:
        out = reruns[p]["returns"]["outputs"]
        assert out["noi_by_year"] == headline["noi_by_year"]
        assert out["gross_sale_price"] == headline["gross_sale_price"]


@pytest.mark.asyncio
async def test_kimpton_off_axis_cell_equals_a_full_run_with_both_flexed() -> None:
    base = await _run_kimpton()
    matrix = _matrix(base, "irr_price_exit")
    price, cap = matrix["rows"][0], matrix["cols"][-1]
    full = await _run_kimpton(purchase_price=price, exit_cap_rate=cap)
    assert _cell(matrix, price, cap)["value"] == pytest.approx(
        full["returns"]["outputs"]["levered_irr"], abs=1e-12
    )
    em = _matrix(base, "em_price_exit")
    assert _cell(em, price, cap)["value"] == pytest.approx(
        full["returns"]["outputs"]["equity_multiple"], abs=1e-12
    )


@pytest.mark.asyncio
async def test_kimpton_pricing_tool_agrees_with_the_grid_and_the_pipeline() -> None:
    """The max-price solver's trial at a grid price is the grid's cell, and
    the price it solves for a hurdle earns that hurdle in a full pipeline run."""
    from app.database import get_session_factory
    from app.services.engine_runner import (
        ENGINE_REGISTRY,
        _build_input_for,
        _load_engine_inputs,
    )

    base = await _run_kimpton()
    async with get_session_factory()() as session:
        inputs = await _load_engine_inputs(
            session, KIMPTON_FIXTURE_DEAL_ID, tenant_id=str(uuid4()),
            assumptions=kimpton_seed(),
        )
    acc: dict[str, Any] = {}
    for name in ("revenue", "fb", "expense", "capital", "debt"):
        acc[name] = ENGINE_REGISTRY[name]().run(
            _build_input_for(name, KIMPTON_FIXTURE_DEAL_ID, inputs, acc)
        )
    returns_input = _build_input_for("returns", KIMPTON_FIXTURE_DEAL_ID, inputs, acc)
    sizing = PriceSizing(
        _build_input_for("capital", KIMPTON_FIXTURE_DEAL_ID, inputs, acc),
        _build_input_for("debt", KIMPTON_FIXTURE_DEAL_ID, inputs, acc),
    )

    matrix = _matrix(base, "irr_price_exit")
    base_cap = float(kimpton_seed()["exit_cap_rate"])
    for price in matrix["rows"]:
        trial = ReturnsEngine().run(_flex_price(returns_input, price, sizing))
        assert trial.levered_irr == pytest.approx(
            _cell(matrix, price, base_cap)["value"], abs=1e-12
        )

    target = 0.10
    res = solve_max_price(returns_input, sizing=sizing, target_irr=target, target_em=None)
    assert res.irr_status == "converged"
    full = await _run_kimpton(purchase_price=res.max_price_for_irr)
    assert full["returns"]["outputs"]["levered_irr"] == pytest.approx(
        target, abs=IRR_TOLERANCE_PCT
    )
    # Monotone and consistent with the grid: 10% lies between the grid rows
    # whose IRRs bracket it, and so does the solved price.
    column = [(_cell(matrix, p, base_cap)["value"], p) for p in matrix["rows"]]
    above = min(p for v, p in column if v < target)
    below = max(p for v, p in column if v > target)
    assert below < res.max_price_for_irr < above


# ───────── a dated equity draw schedule: unavailable, never a guess ────
#
# The schedule is absolute dollars per month and drives the levered cash
# flows in place of the equity cheque. Re-sizing the cheque at another price
# would not reach the returns (a pinned loan gave the same IRR at every price;
# an LTV loan "converged" at an absurd price), and nothing says how the draws
# should scale. So every purchase-price tool is unavailable for such a deal.


_DRAW_RULES = {
    "ltv_on_price": {},
    "pinned_principal": {"senior_loan_amount": 23_000_000.0},
}


def _with_draws(deal: SizedDeal) -> SizedDeal:
    equity = deal.returns_input.equity
    draws = [0.6 * equity, 0.0, 0.0, 0.25 * equity, 0.0, 0.15 * equity]
    return deal._replace(
        returns_input=deal.returns_input.model_copy(update={"equity_draw_schedule": draws})
    )


@pytest.mark.parametrize("rule", sorted(_DRAW_RULES))
def test_draw_schedule_price_grid_is_omitted_with_the_reason(rule: str) -> None:
    deal = _with_draws(sized_deal(**_DRAW_RULES[rule]))
    out = SensitivityEngine().run(
        SensitivityInput(
            deal_id=deal.returns_input.deal_id,
            base_returns_input=deal.returns_input,
            row_variable="exit_cap_rate", row_values=CAPS,
            col_variable="revpar_growth", col_values=[0.02, 0.03],
            metric="levered_irr",
            specs=[
                _spec("levered_irr", "irr_price"),
                _spec("equity_multiple", "em_price"),
                SensitivitySpec(
                    key="kept", label="kept",
                    row_variable="exit_cap_rate", row_values=CAPS,
                    col_variable="revpar_growth", col_values=[0.02, 0.03],
                ),
            ],
            base_capital_input=deal.capital_input,
            base_debt_input=deal.debt_input,
        )
    )
    # Not a flat grid, not a grid at all: the price grids are gone…
    assert [m.key for m in out.matrices] == ["kept"]
    # …and each is listed with the plain reason.
    assert [(u.key, u.reason) for u in out.unavailable_matrices] == [
        ("irr_price", DRAW_SCHEDULE_UNAVAILABLE_MESSAGE),
        ("em_price", DRAW_SCHEDULE_UNAVAILABLE_MESSAGE),
    ]
    assert out.price_basis == "resized"


def test_the_draw_schedule_reason_is_the_agreed_sentence() -> None:
    assert DRAW_SCHEDULE_UNAVAILABLE_MESSAGE == (
        "Not available: this deal uses a dated equity draw schedule, and the "
        "schedule's dollar amounts do not re-size with price."
    )


@pytest.mark.parametrize("rule", sorted(_DRAW_RULES))
def test_draw_schedule_solver_grid_and_flex_refuse(rule: str) -> None:
    deal = _with_draws(sized_deal(**_DRAW_RULES[rule]))
    with pytest.raises(PriceResizeUnavailableError) as exc:
        solve_max_price(
            deal.returns_input, sizing=deal.sizing, target_irr=0.12, target_em=1.5
        )
    assert str(exc.value) == DRAW_SCHEDULE_UNAVAILABLE_MESSAGE
    with pytest.raises(PriceResizeUnavailableError):
        run_max_price_grid(
            deal.returns_input, sizing=deal.sizing, target_irr=0.12, target_em=None
        )
    with pytest.raises(PriceResizeUnavailableError):
        _flex_price(deal.returns_input, 42_000_000.0, deal.sizing)


@pytest.mark.parametrize("rule", sorted(_DRAW_RULES))
def test_draw_schedule_asking_vs_bid_shows_no_number(rule: str) -> None:
    deal = _with_draws(sized_deal(**_DRAW_RULES[rule]))
    res = solve_asking_and_bid(
        deal.returns_input, sizing=deal.sizing, asking_price=42_000_000.0,
        target_irr=0.12, rooms=200,
    )
    # Asking off the modeled price: its price, and no returns.
    assert res.asking.purchase_price == 42_000_000.0
    assert res.asking.levered_irr is None and res.asking.unlevered_irr is None
    assert res.asking.equity is None and res.asking.total_capitalization is None
    assert res.asking_message == DRAW_SCHEDULE_UNAVAILABLE_MESSAGE
    # No bid.
    assert res.bid_status == "not_available"
    assert res.bid_message == DRAW_SCHEDULE_UNAVAILABLE_MESSAGE
    assert res.bidding.purchase_price is None and res.bid_vs_asking is None

    # Asking AT the modeled price is the base case itself: still shown.
    at_model = solve_asking_and_bid(
        deal.returns_input, sizing=deal.sizing, asking_price=BASE_PRICE,
        target_irr=0.12, rooms=200,
    )
    assert at_model.asking.levered_irr == pytest.approx(
        ReturnsEngine().run(deal.returns_input).levered_irr
    )
    assert at_model.asking_message is None
    assert at_model.bid_status == "not_available"


def test_a_deal_without_a_draw_schedule_is_not_refused() -> None:
    deal = sized_deal()
    res = solve_asking_and_bid(
        deal.returns_input, sizing=deal.sizing, asking_price=42_000_000.0,
        target_irr=0.12, rooms=200,
    )
    assert res.bid_status == "converged" and res.asking_message is None


@pytest.mark.asyncio
async def test_kimpton_with_a_draw_schedule_publishes_no_price_grid() -> None:
    base = await _run_kimpton()
    equity = base["capital"]["outputs"]["equity_amount"]
    rows = await _run_kimpton(
        equity_draw_schedule=[0.7 * equity, 0.0, 0.0, 0.3 * equity]
    )
    sens = rows["sensitivity"]["outputs"]
    keys = [m["key"] for m in sens["matrices"]]
    assert not any(k in keys for k in _PRICE_GRIDS)
    assert "irr_exit_revpar" in keys and "irr_loan_rate" in keys
    assert {u["key"]: u["reason"] for u in sens["unavailable_matrices"]} == {
        k: DRAW_SCHEDULE_UNAVAILABLE_MESSAGE for k in _PRICE_GRIDS
    }
    # The base deal publishes all four, and lists nothing as unavailable.
    base_sens = base["sensitivity"]["outputs"]
    assert set(_PRICE_GRIDS) <= {m["key"] for m in base_sens["matrices"]}
    assert base_sens["unavailable_matrices"] == []
    assert base_sens["price_basis"] == "resized"


# ── the pricing routes and the exports say the sentence, with no number ──


@pytest.fixture
def _draw_schedule_chain(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.api.analysis as analysis

    async def _fake(session, *, deal_id, tenant_id):
        deal = _with_draws(sized_deal())
        return deal.returns_input, deal.sizing

    monkeypatch.setattr(analysis, "_build_priced_input_for_deal", _fake)


def _client():
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
@pytest.mark.usefixtures("_draw_schedule_chain")
@pytest.mark.parametrize("route", ["max-price", "max-price-grid", "loi"])
async def test_pricing_routes_refuse_a_draw_schedule_deal_with_the_reason(route: str) -> None:
    from app.migrations import run_startup_migrations

    await run_startup_migrations()
    tenant = str(uuid4())
    async with _client() as client:
        r = await client.post(
            "/deals",
            json={"name": "Draws", "city": "Miami", "keys": 200,
                  "target_irr": 0.12, "target_moic": 1.5},
            headers={"X-Tenant-Id": tenant},
        )
        assert r.status_code == 201, r.text
        r = await client.post(
            f"/analysis/{r.json()['id']}/pricing/{route}",
            json={}, headers={"X-Tenant-Id": tenant},
        )
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == DRAW_SCHEDULE_UNAVAILABLE_MESSAGE
    assert "max_price" not in r.text  # no numbers ride along


@pytest.mark.asyncio
async def test_export_pricing_block_states_the_reason_and_keeps_the_irr_grid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.api.analysis as analysis
    from app.export.live_payload import _pricing_sheets

    async def _fake(session, *, deal_id, tenant_id):
        deal = _with_draws(sized_deal())
        return deal.returns_input, deal.sizing

    async def _targets(session, *, deal_id, tenant_id):
        return 0.12, 1.5

    monkeypatch.setattr(analysis, "_build_priced_input_for_deal", _fake)
    monkeypatch.setattr(analysis, "_deal_return_targets", _targets)
    grid, max_price, pricing_unavailable, grid_unavailable, mp_unavailable = (
        await _pricing_sheets(None, str(uuid4()), str(uuid4()), rooms=200)  # type: ignore[arg-type]
    )
    assert max_price is None
    assert mp_unavailable == DRAW_SCHEDULE_UNAVAILABLE_MESSAGE
    # The exit-cap by NOI grid does not flex the price: it still prints.
    assert grid is not None and grid["cells"]
    assert pricing_unavailable is None and grid_unavailable is None


def test_workbook_pricing_sheet_prints_the_reason_not_a_price() -> None:
    from openpyxl import Workbook

    from app.export.excel import _build_sensitivity_grid

    wb = Workbook()
    assert _build_sensitivity_grid(
        wb, None, None, None, "no IRR grid here", DRAW_SCHEDULE_UNAVAILABLE_MESSAGE
    )
    ws = wb["Pricing Sensitivity"]
    text = [str(c.value) for row in ws.iter_rows() for c in row if c.value is not None]
    assert any(DRAW_SCHEDULE_UNAVAILABLE_MESSAGE in t for t in text)
    assert not any(isinstance(c.value, (int, float)) for row in ws.iter_rows() for c in row)

    # With an IRR grid present the max-price block reads "—" plus the reason.
    wb = Workbook()
    cells = [
        {"exit_cap_pct": cap, "noi_multiplier": nm, "levered_irr": 0.1,
         "equity_multiple": 1.5, "going_in_cap_rate": 0.08, "dscr_y1": 1.4,
         "breaches_dscr_floor": False}
        for nm in (1.1, 1.0, 0.9) for cap in (0.07, 0.075, 0.08)
    ]
    grid = {"cells": cells, "target_irr": 0.12, "base_exit_cap_pct": 0.075,
            "base_stabilized_noi": 3_500_000.0, "breakeven_exit_cap_pct": None,
            "breakeven_noi_multiplier": None}
    assert _build_sensitivity_grid(
        wb, grid, None, None, None, DRAW_SCHEDULE_UNAVAILABLE_MESSAGE
    )
    ws = wb["Pricing Sensitivity"]
    head = [[c.value for c in row] for row in ws.iter_rows(min_row=1, max_row=3)]
    assert head[1][0] == "Max Price" and head[1][1] == "—"
    assert DRAW_SCHEDULE_UNAVAILABLE_MESSAGE in str(head[2][0])


def test_memo_max_price_section_prints_the_reason_not_a_price() -> None:
    from app.export.memo_pdf import _render_max_price_callout

    html = _render_max_price_callout(None, DRAW_SCHEDULE_UNAVAILABLE_MESSAGE)
    assert "Max-Price Findings" in html and "—" in html
    assert "dated equity draw schedule" in html
    assert "$" not in html
    assert _render_max_price_callout(None, None) == ""


# ───────────── stored runs from before the re-sizing are stale ─────────


@pytest.mark.asyncio
async def test_a_stored_sensitivity_run_without_the_price_basis_is_stale() -> None:
    from app.services.run_freshness import stale_engines

    rows = await _run_kimpton()
    assert "sensitivity" not in stale_engines(rows)
    old = {**rows["sensitivity"], "outputs": dict(rows["sensitivity"]["outputs"])}
    del old["outputs"]["price_basis"]
    del old["outputs"]["unavailable_matrices"]
    assert stale_engines({**rows, "sensitivity": old})["sensitivity"] == [
        "price_basis", "unavailable_matrices",
    ]


# ───────────── the IRR ceiling is not a return to converge on ──────────


@pytest.mark.parametrize("target", [IRR_CAP, IRR_CAP + 2.0])
def test_a_target_at_or_beyond_the_irr_ceiling_is_unreachable(target: float) -> None:
    # Pinned $30M loan on a $40M deal: as the price falls toward the loan the
    # equity cheque vanishes and the engine's IRR saturates at its ceiling, so
    # a naive search "meets" a 1000% hurdle at the saturation boundary.
    deal = sized_deal(senior_loan_amount=30_000_000.0)
    res = solve_max_price(
        deal.returns_input, sizing=deal.sizing, target_irr=target, target_em=None
    )
    assert res.irr_status == "unreachable"
    assert res.max_price is None
    bid = solve_asking_and_bid(
        deal.returns_input, sizing=deal.sizing, asking_price=BASE_PRICE,
        target_irr=target,
    )
    assert bid.bid_status == "unreachable" and bid.bidding.purchase_price is None


def test_a_saturated_irr_is_never_the_converged_answer() -> None:
    deal = sized_deal(senior_loan_amount=30_000_000.0)
    just_under = IRR_CAP - IRR_TOLERANCE_PCT / 2
    res = solve_max_price(
        deal.returns_input, sizing=deal.sizing, target_irr=just_under, target_em=None
    )
    if res.irr_status == "converged":
        solved = ReturnsEngine().run(
            _flex_price(deal.returns_input, res.max_price_for_irr, deal.sizing)
        )
        assert solved.levered_irr < IRR_CAP
