"""Sensitivity engine — 2-D tables across ADR, occupancy, exit cap, debt cost.

Builds a 5x5 (or NxM) matrix by flexing two assumption variables and
re-running the returns engine for each cell. Pure deterministic — no
random sampling.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from fondok_schemas.provenance import ValueInput, ValueTrace, apply_states

from .base import BaseEngine
from .capital import CapitalEngineInput
from .debt import DebtEngine, DebtEngineInputExt, returns_debt_inputs
from .price_sizing import (
    DRAW_SCHEDULE_LOAN_UNAVAILABLE_MESSAGE,
    NOT_FINANCEABLE_UNAVAILABLE_MESSAGE,
    SIZING_INPUTS_UNAVAILABLE_MESSAGE,
    PriceNotFinanceableError,
    PriceResizeUnavailableError,
    PriceSizing,
)
from .returns import ReturnsEngine, ReturnsEngineInputExt


SensitivityVariable = Literal[
    "exit_cap_rate",
    "revpar_growth",
    "ltv",
    "interest_rate",
    "hold_years",
    "purchase_price",
    "loan_amount",
]

SensitivityMetric = Literal[
    "levered_irr",
    "unlevered_irr",
    "equity_multiple",
    "year_one_coc",
    "gross_sale_price",
]


class SensitivitySpec(BaseModel):
    """One named sensitivity: a metric flexed across two assumption axes.

    FON-53 — the Scenario Analysis tab lets the investor pick from several of
    these. Each spec re-runs the returns engine across its own row×col grid.
    """

    model_config = ConfigDict(extra="forbid")

    key: str
    label: str
    row_variable: SensitivityVariable
    row_values: list[float] = Field(min_length=2, max_length=11)
    col_variable: SensitivityVariable
    col_values: list[float] = Field(min_length=2, max_length=11)
    metric: SensitivityMetric = "levered_irr"
    # "returns" (default) flexes assumptions on the returns input directly.
    # "financing" re-sizes the senior loan per cell: it re-runs the Debt engine
    # (row = loan_amount, col = interest_rate/spread), recomputes equity from the
    # fixed total capital, and feeds the fresh debt service into the returns
    # engine — so leverage sensitivities are real, not the flat grid you get
    # from flexing LTV on the returns input alone.
    mode: Literal["returns", "financing"] = "returns"


class SensitivityInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deal_id: UUID
    base_returns_input: ReturnsEngineInputExt
    row_variable: SensitivityVariable
    row_values: list[float] = Field(min_length=2, max_length=11)
    col_variable: SensitivityVariable
    col_values: list[float] = Field(min_length=2, max_length=11)
    metric: SensitivityMetric = "levered_irr"
    # FON-53 — when provided, the engine computes each spec into ``matrices``.
    # The top-level row/col/metric above still mirror the primary matrix so the
    # existing single-matrix consumers keep working.
    specs: list[SensitivitySpec] | None = None
    # Required only when any spec uses mode="financing" — the base debt terms to
    # re-size per cell, and the deal's total capitalization (debt + equity) so
    # equity can be backed out as total_capital − loan_amount.
    base_debt_input: DebtEngineInputExt | None = None
    total_capital: float | None = None
    # Required by any grid with ``purchase_price`` on an axis — together with
    # ``base_debt_input`` it is what re-sizes the deal at each price (closing
    # costs, the loan under the deal's own sizing rule, equity, debt service).
    # Without both, a purchase-price grid is omitted rather than guessed.
    base_capital_input: CapitalEngineInput | None = None


class SensitivityCell(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row_value: float
    col_value: float
    value: float
    is_base: bool = False


class SensitivityMatrix(BaseModel):
    """A single named grid — one entry in the Scenario Analysis dropdown."""

    model_config = ConfigDict(extra="forbid")

    key: str
    label: str
    metric: SensitivityMetric
    row_variable: SensitivityVariable
    col_variable: SensitivityVariable
    rows: list[float]
    cols: list[float]
    cells: list[SensitivityCell]


class SensitivityUnavailable(BaseModel):
    """A requested grid the engine did not compute, with the plain reason.

    The grid is absent from ``matrices`` (never flat, never guessed); this
    entry is what lets a reader see that it was asked for and why it is not
    there."""

    model_config = ConfigDict(extra="forbid")

    key: str
    label: str
    reason: str


#: The basis every purchase-price grid in this output was computed on: each
#: price is a re-sized deal (``price_sizing``). A stored run WITHOUT this key
#: predates the re-sizing — its price grids swapped the price on the returns
#: input alone (flat rows) — and ``run_freshness`` reports it as stale.
PRICE_BASIS_RESIZED: Literal["resized"] = "resized"


class SensitivityOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deal_id: UUID
    row_variable: SensitivityVariable
    col_variable: SensitivityVariable
    metric: SensitivityMetric
    rows: list[float]
    cols: list[float]
    cells: list[SensitivityCell]
    # FON-53 — the full set of named sensitivities (includes the primary one).
    matrices: list[SensitivityMatrix] = Field(default_factory=list)
    # How this run's purchase-price grids were computed. Always "resized" on a
    # run of this engine; ABSENT from a stored run that predates re-sizing.
    price_basis: Literal["resized"] = PRICE_BASIS_RESIZED
    # Requested grids that were not computed, each with its reason.
    unavailable_matrices: list[SensitivityUnavailable] = Field(default_factory=list)
    # FON-25/65 — per-value provenance sidecar (see provenance.py). Keyed by
    # dotted output path (e.g. "cells[0].value", "matrices[0].cells[3].value").
    # Every grid cell is a re-run of the Returns engine over a flexed
    # assumption pair → ``calculated``. Empty by default.
    provenance: dict[str, ValueTrace] = Field(default_factory=dict)


@dataclass
class _BaseSnapshot:
    exit_cap_rate: float
    revpar_growth: float
    ltv: float
    interest_rate: float
    hold_years: int
    purchase_price: float


def _snapshot(payload: ReturnsEngineInputExt) -> _BaseSnapshot:
    a = payload.assumptions
    return _BaseSnapshot(
        exit_cap_rate=a.exit_cap_rate,
        revpar_growth=a.revpar_growth,
        ltv=a.ltv,
        interest_rate=a.interest_rate,
        hold_years=a.hold_years,
        purchase_price=a.purchase_price,
    )


class PriceSizingUnavailableError(ValueError):
    """A purchase-price flex was asked for without the Capital + Debt inputs
    that turn a price into a loan and an equity cheque."""


def _flex(
    base: ReturnsEngineInputExt,
    variable: SensitivityVariable,
    value: float,
    sizing: PriceSizing | None = None,
) -> ReturnsEngineInputExt:
    """Return a new ReturnsEngineInputExt with one assumption replaced.

    ``purchase_price`` is not a field swap: the deal is re-sized at the new
    price (``PriceSizing`` re-runs the Capital and Debt engines), so the loan,
    equity, debt service and exit payoff of the cell are those of a deal
    bought at that price. Raises ``PriceSizingUnavailableError`` without a sizing,
    ``PriceNotFinanceableError`` when the stack does not close at the price.
    """
    if variable == "purchase_price":
        if sizing is None:
            raise PriceSizingUnavailableError(
                "a purchase-price sensitivity needs the deal's capital and debt inputs"
            )
        return sizing.resize(base, value)
    a = base.assumptions
    new_assumptions = a.model_copy(update={variable: value if variable != "hold_years" else int(value)})
    # FON-118 — a grid cell reads one metric; the per-exit-year table is not
    # requested (a typed input, not a special case inside the engine).
    return base.model_copy(update={"assumptions": new_assumptions, "exit_schedule": False})


def _cell_trace(
    cell: SensitivityCell,
    metric: SensitivityMetric,
    row_variable: SensitivityVariable,
    col_variable: SensitivityVariable,
) -> ValueTrace:
    """Provenance for one grid cell — a re-run of the Returns engine over a
    flexed (row, col) assumption pair, so the cell reads as ``calculated``."""
    return ValueTrace(
        value=cell.value,
        formula=(
            f"{metric} = ReturnsEngine(flex {row_variable}={cell.row_value}, "
            f"{col_variable}={cell.col_value}).{metric}"
        ),
        inputs=[
            # Only the BASE cell runs at the deal's actual assumptions; every
            # other cell is a deliberate departure from them, so naming the
            # assumption there would claim the grid's flexed value IS the
            # underwriting input, which it is not.
            ValueInput(
                name=row_variable,
                value=cell.row_value,
                assumption_key=row_variable if cell.is_base else None,
            ),
            ValueInput(
                name=col_variable,
                value=cell.col_value,
                assumption_key=col_variable if cell.is_base else None,
            ),
        ],
        note=(
            "Base-case cell (matches the deal's headline metric)."
            if cell.is_base
            else (
                "Scenario cell — the metric recomputed at this assumption pair. "
                f"{row_variable} / {col_variable} are flexed away from the deal's "
                "assumptions here, so neither is chained to an assumption badge."
            )
        )
        + (
            " The deal is re-sized at this purchase price: closing costs, the "
            "loan (the deal's own sizing rule), equity, debt service and the "
            "exit payoff are those of a deal bought at this price."
            if "purchase_price" in (row_variable, col_variable) and not cell.is_base
            else ""
        ),
    )


class SensitivityEngine(BaseEngine[SensitivityInput, SensitivityOutput]):
    """Flex two assumptions across a grid; re-run ReturnsEngine per cell.

    A ``purchase_price`` axis re-sizes the deal per price (Capital + Debt
    engines re-run) before the Returns engine runs — see ``price_sizing``.
    """

    name = "sensitivity"

    def _compute_cells(
        self,
        returns_engine: ReturnsEngine,
        base_input: ReturnsEngineInputExt,
        snap: _BaseSnapshot,
        row_variable: SensitivityVariable,
        row_values: list[float],
        col_variable: SensitivityVariable,
        col_values: list[float],
        metric: SensitivityMetric,
        sizing: PriceSizing | None = None,
    ) -> list[SensitivityCell]:
        base_row_value = getattr(snap, row_variable)
        base_col_value = getattr(snap, col_variable)
        cells: list[SensitivityCell] = []
        for r in row_values:
            for c in col_values:
                trial = _flex(base_input, row_variable, r, sizing)
                trial = _flex(trial, col_variable, c, sizing)
                result = returns_engine.run(trial)
                cells.append(
                    SensitivityCell(
                        row_value=r,
                        col_value=c,
                        value=getattr(result, metric),
                        is_base=(
                            abs(r - base_row_value) < 1e-9
                            and abs(c - base_col_value) < 1e-9
                        ),
                    )
                )
        return cells

    def _compute_financing_cells(
        self,
        returns_engine: ReturnsEngine,
        debt_engine: DebtEngine,
        base_input: ReturnsEngineInputExt,
        base_debt_input: DebtEngineInputExt,
        total_capital: float,
        loan_values: list[float],
        rate_values: list[float],
        metric: SensitivityMetric,
    ) -> list[SensitivityCell]:
        """Leverage sensitivity — re-size the loan (rows) and reprice it (cols).

        For each cell we re-run the Debt engine with the flexed loan amount and
        interest rate, back equity out of the fixed total capital, and feed the
        fresh debt (``returns_debt_inputs``: debt service, phased refi debt
        service, refi cash-out and year, the monthly / refi / exit balances)
        into a copy of the returns input — the cell must carry ITS loan's
        debt, never the base deal's.
        """
        base_loan = base_debt_input.loan_amount
        base_rate = base_debt_input.interest_rate
        cells: list[SensitivityCell] = []
        for loan in loan_values:
            for rate in rate_values:
                debt_out = debt_engine.run(
                    base_debt_input.model_copy(
                        update={"loan_amount": loan, "interest_rate": rate}
                    )
                )
                # Funded junior tranches (PACE) are sources alongside the
                # flexed senior: equity is what neither covers.
                junior = sum(
                    t.loan_amount for t in (getattr(debt_out, "junior_tranches", None) or [])
                )
                equity = max(1.0, total_capital - loan - junior)
                # The cell's OWN debt — balances, phased debt service, refi
                # cash-out and refi year — through the same mapping the runner
                # uses, so the cell at the deal's own loan IS the headline.
                trial = base_input.model_copy(
                    update={
                        **returns_debt_inputs(debt_out, fallback_loan=loan),
                        "loan_amount": loan + junior,
                        "equity": equity,
                        "assumptions": base_input.assumptions.model_copy(
                            update={"interest_rate": rate}
                        ),
                        "exit_schedule": False,  # FON-118 — one metric per cell
                    }
                )
                result = returns_engine.run(trial)
                cells.append(
                    SensitivityCell(
                        row_value=loan,
                        col_value=rate,
                        value=getattr(result, metric),
                        is_base=(
                            abs(loan - base_loan) < 1.0
                            and abs(rate - base_rate) < 1e-9
                        ),
                    )
                )
        return cells

    def run(self, payload: SensitivityInput) -> SensitivityOutput:
        returns_engine = ReturnsEngine()
        snap = _snapshot(payload.base_returns_input)
        # One sizing for the whole run: the financing at a price is the same
        # in every grid, so each price is capitalized once.
        sizing = (
            PriceSizing(payload.base_capital_input, payload.base_debt_input)
            if payload.base_capital_input is not None
            and payload.base_debt_input is not None
            else None
        )

        # Primary matrix — the top-level fields the legacy consumers read.
        primary_cells = self._compute_cells(
            returns_engine, payload.base_returns_input, snap,
            payload.row_variable, payload.row_values,
            payload.col_variable, payload.col_values, payload.metric,
            sizing,
        )

        # FON-53 — full set of named matrices for the Scenario Analysis dropdown.
        matrices: list[SensitivityMatrix] = []
        unavailable: list[SensitivityUnavailable] = []
        specs = payload.specs or []
        debt_engine = DebtEngine()
        for spec in specs:
            if spec.mode == "financing":
                # Skip if the caller didn't supply the debt basis needed to
                # re-size the loan — better an omitted grid than a wrong one.
                if payload.base_debt_input is None or payload.total_capital is None:
                    continue
                # A dated equity draw schedule is absolute dollars: the cell's
                # loan would move debt service and the payoff while the draws
                # stayed put, which is not a deal financed with that loan.
                if payload.base_returns_input.equity_draw_schedule:
                    unavailable.append(
                        SensitivityUnavailable(
                            key=spec.key,
                            label=spec.label,
                            reason=DRAW_SCHEDULE_LOAN_UNAVAILABLE_MESSAGE,
                        )
                    )
                    continue
                cells = self._compute_financing_cells(
                    returns_engine, debt_engine, payload.base_returns_input,
                    payload.base_debt_input, payload.total_capital,
                    spec.row_values, spec.col_values, spec.metric,
                )
            else:
                try:
                    cells = self._compute_cells(
                        returns_engine, payload.base_returns_input, snap,
                        spec.row_variable, spec.row_values,
                        spec.col_variable, spec.col_values, spec.metric,
                        sizing,
                    )
                except (
                    PriceSizingUnavailableError,
                    PriceNotFinanceableError,
                    PriceResizeUnavailableError,
                ) as exc:
                    # Same rule as the financing grids: a purchase-price grid
                    # that cannot be re-sized (no capital / debt basis, the
                    # stack does not close at one of its prices, or the deal's
                    # equity is on a dated draw schedule) is omitted and
                    # listed with its reason. Never a flat or guessed grid.
                    unavailable.append(
                        SensitivityUnavailable(
                            key=spec.key,
                            label=spec.label,
                            reason=(
                                str(exc)
                                if isinstance(exc, PriceResizeUnavailableError)
                                else NOT_FINANCEABLE_UNAVAILABLE_MESSAGE
                                if isinstance(exc, PriceNotFinanceableError)
                                else SIZING_INPUTS_UNAVAILABLE_MESSAGE
                            ),
                        )
                    )
                    continue
            matrices.append(
                SensitivityMatrix(
                    key=spec.key,
                    label=spec.label,
                    metric=spec.metric,
                    row_variable=spec.row_variable,
                    col_variable=spec.col_variable,
                    rows=list(spec.row_values),
                    cols=list(spec.col_values),
                    cells=cells,
                )
            )
        # Even with no specs, expose the primary as a matrix so the UI has a
        # uniform surface to render.
        if not matrices:
            matrices.append(
                SensitivityMatrix(
                    key="primary",
                    label="Levered IRR — Exit Cap × RevPAR Growth",
                    metric=payload.metric,
                    row_variable=payload.row_variable,
                    col_variable=payload.col_variable,
                    rows=list(payload.row_values),
                    cols=list(payload.col_values),
                    cells=primary_cells,
                )
            )

        # ─── FON-25/65 provenance sidecar — one trace per grid cell (top-level
        # primary grid + every named matrix). Cells are Returns-engine re-runs
        # → ``calculated``. Metadata only; no cell value changes. ───
        prov: dict[str, ValueTrace] = {}
        for j, cell in enumerate(primary_cells):
            prov[f"cells[{j}].value"] = _cell_trace(
                cell, payload.metric, payload.row_variable, payload.col_variable
            )
        for m, matrix in enumerate(matrices):
            for j, cell in enumerate(matrix.cells):
                prov[f"matrices[{m}].cells[{j}].value"] = _cell_trace(
                    cell, matrix.metric, matrix.row_variable, matrix.col_variable
                )

        return SensitivityOutput(
            deal_id=payload.deal_id,
            row_variable=payload.row_variable,
            col_variable=payload.col_variable,
            metric=payload.metric,
            rows=list(payload.row_values),
            cols=list(payload.col_values),
            cells=primary_cells,
            matrices=matrices,
            unavailable_matrices=unavailable,
            provenance=apply_states(prov),
        )


__all__ = [
    "SensitivityEngine",
    "SensitivityInput",
    "SensitivityOutput",
    "SensitivityCell",
    "SensitivityMatrix",
    "SensitivityUnavailable",
    "SensitivitySpec",
    "SensitivityVariable",
    "SensitivityMetric",
]
