"""A small hand-built deal for the purchase-price tests.

The price solver, the max-price grid, the asking-vs-bid summary and the
purchase-price sensitivity grids all re-size the deal at a trial price from
its Capital + Debt inputs (``app.engines.price_sizing``). A test therefore
needs a returns input that was BUILT from those inputs, the way the engine
runner builds it — not three unrelated numbers. ``sized_deal`` does that.
"""

from __future__ import annotations

from typing import Any, NamedTuple
from uuid import UUID

from fondok_schemas.financial import ModelAssumptions

from app.engines.capital import CapitalEngine, CapitalEngineInput
from app.engines.debt import DebtEngine, DebtEngineInputExt
from app.engines.price_sizing import (
    PriceSizing,
    debt_sizing_inputs,
    returns_financing_inputs,
)
from app.engines.returns import ReturnsEngineInputExt

DEAL_ID = UUID("12912912-9129-4129-8129-129129129129")


class SizedDeal(NamedTuple):
    returns_input: ReturnsEngineInputExt
    sizing: PriceSizing
    capital_input: CapitalEngineInput
    debt_input: DebtEngineInputExt


def returns_input_at(
    capital_input: CapitalEngineInput,
    debt_input: DebtEngineInputExt,
    *,
    exit_cap: float,
    growth: float,
    noi_by_year: list[float],
) -> ReturnsEngineInputExt:
    """Capital → Debt → the returns input, mapped exactly as the runner maps
    them. Run it on a capital input at another price for an independent
    "full model run at that price"."""
    capital_out = CapitalEngine().run(capital_input)
    debt_out = DebtEngine().run(
        debt_input.model_copy(
            update=debt_sizing_inputs(capital_out, capital_input.purchase_price)
        )
    )
    return ReturnsEngineInputExt(
        deal_id=capital_input.deal_id,
        assumptions=ModelAssumptions(
            purchase_price=capital_input.purchase_price,
            ltv=capital_input.ltv,
            interest_rate=debt_input.interest_rate,
            amortization_years=debt_input.amortization_years,
            loan_term_years=debt_input.term_years,
            hold_years=len(noi_by_year),
            exit_cap_rate=exit_cap,
            revpar_growth=growth,
            expense_growth=0.03,
            selling_costs_pct=0.02,
            closing_costs_pct=capital_input.closing_costs_pct,
        ),
        year_one_noi=noi_by_year[0],
        noi_by_year=list(noi_by_year),
        **returns_financing_inputs(capital_out, debt_out),
    )


def sized_deal(
    *,
    purchase_price: float = 40_000_000.0,
    ltv: float = 0.60,
    y1_noi: float = 3_500_000.0,
    exit_cap: float = 0.075,
    growth: float = 0.03,
    hold_years: int = 5,
    debt_stack_overrides: dict[str, Any] | None = None,
    **capital_kw: Any,
) -> SizedDeal:
    """$40M / 200 keys / 60% LTV on price / 6% 30-year senior, by default.

    ``capital_kw`` reaches ``CapitalEngineInput`` — ``debt_basis="cost"`` for
    a loan-to-cost deal, ``senior_loan_amount=...`` for a pinned principal.
    """
    noi = [y1_noi * ((1 + growth) ** i) for i in range(hold_years)]
    capital_input = CapitalEngineInput(
        deal_id=DEAL_ID,
        purchase_price=purchase_price,
        keys=200,
        ltv=ltv,
        closing_costs_pct=0.02,
        loan_costs_pct=0.01,
        **capital_kw,
    )
    debt_input = DebtEngineInputExt(
        deal_id=DEAL_ID,
        loan_amount=1.0,  # placeholder: replaced by the capital engine's sizing
        ltv=ltv,
        interest_rate=0.06,
        term_years=10,
        amortization_years=30,
        interest_only_years=0,
        noi_by_year=noi,
        hold_years=hold_years,
        debt_stack_overrides=debt_stack_overrides,
    )
    returns_input = returns_input_at(
        capital_input, debt_input, exit_cap=exit_cap, growth=growth, noi_by_year=noi
    )
    # The debt input the sizing holds is the BASE run's (its own loan filled in).
    base_debt = debt_input.model_copy(
        update=debt_sizing_inputs(CapitalEngine().run(capital_input), purchase_price)
    )
    return SizedDeal(
        returns_input, PriceSizing(capital_input, base_debt), capital_input, base_debt
    )
