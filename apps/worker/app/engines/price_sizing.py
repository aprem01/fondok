"""Price re-sizing — what a different purchase price does to the deal.

A purchase price is not a field on the Returns input that can be swapped in
isolation. In the real pipeline the price feeds the Capital engine (closing
costs scale with it, the senior loan is sized from it under the deal's own
rule — LTV on price, LTC on cost, or an explicit pinned principal — and the
loan fee follows the loan), the Debt engine then amortizes THAT loan, and the
Returns engine levers the result. Total capitalization, the loan, the equity
cheque, debt service, any refinance and the payoff at exit all move together.

``PriceSizing`` reproduces exactly that for one price: it re-runs the Capital
and Debt engines on the deal's own inputs with the price replaced and maps
their outputs onto the Returns input through the same mapping the engine
runner uses (``returns_financing_inputs``). Every consumer that asks "what if
we paid X" — the purchase-price sensitivity grids, the max-price solver, the
max-price grid and the asking-vs-bid summary — goes through it, so a cell at
price X equals a full model run at price X.

What does NOT move with price, because the pipeline does not move it: the NOI
projection, the renovation budget and reserves, the exit value.

Pure: no DB, no I/O.
"""

from __future__ import annotations

from typing import Any

from .capital import CapitalEngine, CapitalEngineInput
from .debt import DebtEngine, DebtEngineInputExt, returns_debt_inputs
from .returns import ReturnsEngineInputExt

#: The one sentence every purchase-price tool shows for a deal whose equity is
#: called on a dated draw schedule. The schedule is absolute dollars per month
#: and drives the levered cash flows in place of the equity cheque, so a price
#: change that re-sizes the cheque would not reach the returns — and nothing
#: in the deal says how the draws themselves should scale. No tool guesses.
DRAW_SCHEDULE_UNAVAILABLE_MESSAGE: str = (
    "Not available: this deal uses a dated equity draw schedule, and the "
    "schedule's dollar amounts do not re-size with price."
)

#: The same deal on the Loan Amount x Loan Rate grids: the fixed draws stay
#: put while debt service and the payoff move, so the cells would not be a
#: deal financed with that loan.
DRAW_SCHEDULE_LOAN_UNAVAILABLE_MESSAGE: str = (
    "Not available: this deal uses a dated equity draw schedule, and the "
    "schedule's dollar amounts do not re-size with the loan."
)

SIZING_INPUTS_UNAVAILABLE_MESSAGE: str = (
    "Not available: this run has no capital and debt inputs saved. "
    "Re-run the model."
)

NOT_FINANCEABLE_UNAVAILABLE_MESSAGE: str = (
    "Not available: at one of this grid's prices the loan would exceed the "
    "total cost, so the deal cannot be sized."
)

#: Asking-vs-bid: the asking price itself is one the deal cannot be sized at.
ASKING_NOT_FINANCEABLE_MESSAGE: str = (
    "Not available: at this asking price the loan would exceed the total "
    "cost, so the deal cannot be sized."
)


class PriceResizeUnavailableError(ValueError):
    """The deal cannot be honestly re-priced at all (not just at one price).

    ``str(exc)`` is the client sentence. Every purchase-price consumer turns
    it into its own unavailable state: an omitted grid with the reason, a 422
    from the pricing routes, a status + message on asking-vs-bid, a stated
    reason in the exports. Never a number.
    """


def ensure_resizable(returns_input: ReturnsEngineInputExt) -> None:
    """Raise ``PriceResizeUnavailableError`` when ``returns_input`` cannot be
    re-priced. Call before any purchase-price flex, grid or solve."""
    if returns_input.equity_draw_schedule:
        raise PriceResizeUnavailableError(DRAW_SCHEDULE_UNAVAILABLE_MESSAGE)


class PriceNotFinanceableError(ValueError):
    """The deal cannot be capitalized at this price under its own terms —
    e.g. an explicit loan larger than the cost it funds leaves no equity.
    Callers show the cell as unavailable; they never substitute a number."""

    def __init__(self, price: float, reason: str) -> None:
        super().__init__(f"deal cannot be sized at purchase price {price:,.0f}: {reason}")
        self.price = price
        self.reason = reason


def returns_financing_inputs(capital_out: Any, debt_out: Any) -> dict[str, Any]:
    """The Capital + Debt outputs mapped onto the Returns input's financing
    fields — the ONE mapping the engine runner and ``PriceSizing`` share."""
    return {
        # Every loan funded at close — the senior plus any junior tranche.
        "loan_amount": capital_out.debt_amount
        + float(getattr(capital_out, "junior_debt_amount", 0.0) or 0.0),
        **returns_debt_inputs(debt_out, fallback_loan=capital_out.debt_amount),
        "equity": capital_out.equity_amount,
    }


def debt_sizing_inputs(capital_out: Any, purchase_price: float | None) -> dict[str, Any]:
    """The Capital output mapped onto the Debt input's deal-basis fields —
    shared by the engine runner and ``PriceSizing`` for the same reason."""
    return {
        "loan_amount": capital_out.debt_amount,
        "purchase_price_usd": purchase_price,
        "total_capital_usd": getattr(capital_out, "total_capital", None),
    }


class PriceSizing:
    """Re-size the deal at a purchase price from its own Capital / Debt inputs.

    Holds the deal's base Capital and Debt engine inputs. ``resize`` returns a
    Returns input carrying the loan, equity, debt service, refinance and exit
    balances of a deal bought at that price. Results are cached per price —
    the financing at a price does not depend on the exit cap or growth a grid
    flexes alongside it.
    """

    def __init__(
        self, capital_input: CapitalEngineInput, debt_input: DebtEngineInputExt
    ) -> None:
        self._capital_input = capital_input
        self._debt_input = debt_input
        self._capital_engine = CapitalEngine()
        self._debt_engine = DebtEngine()
        self._cache: dict[float, dict[str, Any]] = {}

    @property
    def base_price(self) -> float:
        return float(self._capital_input.purchase_price)

    def financing_at(self, price: float) -> dict[str, Any]:
        """Returns-input financing fields for a deal bought at ``price``."""
        key = float(price)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        if not key > 0:
            raise PriceNotFinanceableError(key, "price must be positive")
        try:
            capital_out = self._capital_engine.run(
                self._capital_input.model_copy(update={"purchase_price": key})
            )
        except ValueError as exc:  # pydantic.ValidationError is a ValueError
            raise PriceNotFinanceableError(key, "the capital stack does not close") from exc
        if not capital_out.equity_amount > 0:
            raise PriceNotFinanceableError(key, "no equity is required at this price")
        base_debt = self._debt_input
        debt_update = debt_sizing_inputs(capital_out, key)
        # A hand-built Debt input that never carried the deal basis keeps it
        # absent — re-sizing must not switch on basis-dependent behaviour the
        # base run did not have.
        if base_debt.purchase_price_usd is None:
            debt_update.pop("purchase_price_usd")
        if base_debt.total_capital_usd is None:
            debt_update.pop("total_capital_usd")
        try:
            debt_out = self._debt_engine.run(base_debt.model_copy(update=debt_update))
        except ValueError as exc:
            raise PriceNotFinanceableError(key, "the debt schedule cannot be built") from exc
        fields = returns_financing_inputs(capital_out, debt_out)
        self._cache[key] = fields
        return fields

    def resize(
        self, returns_input: ReturnsEngineInputExt, price: float
    ) -> ReturnsEngineInputExt:
        """``returns_input`` re-capitalized at ``price``.

        Only the financing fields and the price itself are replaced; whatever
        else the caller already flexed on ``returns_input`` (exit cap, NOI
        path) is kept. Raises :class:`PriceNotFinanceableError`, and
        :class:`PriceResizeUnavailableError` for a deal that cannot be
        re-priced at all (a dated equity draw schedule).
        """
        ensure_resizable(returns_input)
        fields = self.financing_at(price)
        return returns_input.model_copy(
            update={
                **fields,
                "assumptions": returns_input.assumptions.model_copy(
                    update={"purchase_price": float(price)}
                ),
                # FON-118 — a flexed run reads one metric; no exit table.
                "exit_schedule": False,
            }
        )


__all__ = [
    "ASKING_NOT_FINANCEABLE_MESSAGE",
    "DRAW_SCHEDULE_LOAN_UNAVAILABLE_MESSAGE",
    "DRAW_SCHEDULE_UNAVAILABLE_MESSAGE",
    "NOT_FINANCEABLE_UNAVAILABLE_MESSAGE",
    "SIZING_INPUTS_UNAVAILABLE_MESSAGE",
    "PriceNotFinanceableError",
    "PriceResizeUnavailableError",
    "PriceSizing",
    "debt_sizing_inputs",
    "ensure_resizable",
    "returns_financing_inputs",
]
