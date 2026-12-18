"""FON-130 (Sam, 2026-12-17) — why the Entry NOI is not the T-12's NOI, in words.

The entry NOI and the T-12 NOI sit side by side on the Overview, the memo and the
workbook, and on the Kimpton copy they differ by $118,524. Nothing said why. The
reasons are facts of the run: the entry year pays the deal's own management fee
(not the T-12's historical fee line), it runs at the T-12's index on the
benchmark's YEAR 1 level (market growth included), and the statement's stated NOI
need not equal the lines read from it.

The sentences are written HERE, once, by the engine. Every surface (Overview,
CAPEX, P&L, memo, workbook, PDF, deck) prints them verbatim, so no two can
disagree. A fact the run does not have is left out, never assumed.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

#: The T-12 lines an NOI before the FF&E reserve is struck from, as engine
#: canonicals. A department only counts as unread when the statement carries its
#: revenue, so F&B and other are never asked for of a hotel without them.
_NOI_LINES: tuple[tuple[str, str], ...] = (
    ("rooms_dept_expense", "rooms department expense"),
    ("administrative_general", "administrative & general"),
    ("information_telecom", "information & telecom"),
    ("sales_marketing", "sales & marketing"),
    ("property_operations", "property operations"),
    ("utilities", "utilities"),
    ("mgmt_fee", "management fee"),
    ("property_taxes", "property taxes"),
    ("insurance", "insurance"),
)
_DEPARTMENT_LINES: tuple[tuple[str, str, str], ...] = (
    ("fb_dept_expense", "fb_revenue", "food & beverage department expense"),
    ("other_dept_expense", "other_revenue", "other department expense"),
)


class EntryContext(BaseModel):
    """What the expense engine cannot see about its own entry year: the topline
    it was priced on and the twelve-month statement behind it."""

    model_config = ConfigDict(extra="forbid")

    entry_occupancy: float | None = None
    entry_adr: float | None = None
    #: The T-12's own occupancy and ADR, off a twelve-month statement only.
    t12_occupancy: float | None = None
    t12_adr: float | None = None
    #: Today's index, only when the entry year runs BOTH metrics at it.
    index_occ: float | None = None
    index_adr: float | None = None
    #: "comp set" / "submarket" / "market" — whose Year 1 level the index is held on.
    benchmark: str | None = None
    #: That level was grown to reach Year 1.
    benchmark_grown: bool = False
    #: The fee % came off the management agreement.
    fee_contractual: bool = False
    #: The analyst set the fee %.
    fee_pct_analyst: bool = False
    #: The fee % is a portfolio P&L ratio (the firm's library or a deal document).
    fee_pct_portfolio: bool = False
    #: The basis statement covers twelve months; its lines follow (never a fill
    #: from another statement, never a model default).
    t12_statement: bool = False
    t12_total_revenue: float | None = None
    t12_fb_revenue: float | None = None
    t12_other_revenue: float | None = None
    t12_lines: dict[str, Annotated[float, Field()]] = Field(default_factory=dict)


def _usd(value: float) -> str:
    return f"${value:,.0f}"


def _pct(fraction: float) -> str:
    """"3.125%" / "3%": the rate as agreed, without trailing zeros."""
    return f"{fraction * 100:.3f}".rstrip("0").rstrip(".") + "%"


def _level(occupancy: float, adr: float) -> str:
    return f"{occupancy * 100:.1f}% at ${adr:,.2f}"


def fee_sentence(
    *,
    context: EntryContext | None,
    fee_pct: float,
    base_fee: float,
    in_lieu: float | None,
    incentive: float | None,
    incentive_pct: float | None,
    analyst_fee: bool,
) -> str:
    """The entry year's management fee: its basis, its dollars, the T-12's own."""
    contractual = context is not None and context.fee_contractual
    if analyst_fee:
        basis = "Management fee at the analyst's Year 1 figure"
    elif contractual:
        basis = f"Management fee at the contractual {_pct(fee_pct)} of revenue"
    else:
        whose = "model's"
        if context is not None and context.fee_pct_analyst:
            whose = "analyst's"
        elif context is not None and context.fee_pct_portfolio:
            whose = "portfolio P&L's"
        basis = f"Management fee at the {whose} {_pct(fee_pct)} of revenue"
    if in_lieu:
        basis += f" + {_usd(in_lieu)} in lieu"
    if incentive:
        basis += f" + {_usd(incentive)} incentive fee"
        if incentive_pct:
            before = "base and in-lieu fees" if in_lieu else "base fee"
            basis += f" ({_pct(incentive_pct)} of GOP after the {before})"
    sentence = f"{basis} ({_usd(base_fee + (in_lieu or 0.0) + (incentive or 0.0))})"
    if context is None or not context.t12_statement:
        return sentence
    t12_fee = context.t12_lines.get("mgmt_fee")
    if t12_fee is None:
        # The loader keeps positive lines only, so a stated $0 and no line read alike.
        return f"{sentence}; no management fee was read from the T-12"
    return f"{sentence}; the T-12 fee was {_usd(t12_fee)}"


def level_sentence(context: EntryContext | None) -> str | None:
    """The entry year's occupancy and ADR against the T-12's, and what moved them.
    ``None`` unless all four figures are known."""
    if context is None:
        return None
    occ, adr, t_occ, t_adr = (
        context.entry_occupancy, context.entry_adr, context.t12_occupancy, context.t12_adr,
    )
    if occ is None or adr is None or t_occ is None or t_adr is None:
        return None
    entry, t12 = _level(occ, adr), _level(t_occ, t_adr)
    if context.index_occ is not None and context.index_adr is not None and context.benchmark:
        growth = ", the market's change into Year 1 included" if context.benchmark_grown else ""
        return (
            f"Occupancy and ADR hold today's index to the {context.benchmark} "
            f"({context.index_occ:.1f} / {context.index_adr:.1f}) on the {context.benchmark}'s Year 1 level{growth}: "
            f"{entry}, against {t12} in the T-12"
        )
    if entry == t12:
        return f"Occupancy and ADR are the T-12's own ({t12})"
    return f"The entry year runs {entry}, against {t12} in the T-12"


def t12_gap_sentence(context: EntryContext | None, t12_noi: float | None) -> str | None:
    """Where the statement's stated NOI (before the FF&E reserve) is not its
    revenue less the lines read from it. ``None`` when they foot, or when the
    statement states no revenue to foot from."""
    if context is None or not context.t12_statement or t12_noi is None or context.t12_total_revenue is None:
        return None
    lines = {k: v for k, v in context.t12_lines.items() if k != "ffe_reserve"}
    if not lines:
        return None
    gap = t12_noi - (context.t12_total_revenue - sum(lines.values()))
    if abs(gap) < 1.0:
        return None
    unread = [label for key, label in _NOI_LINES if key not in lines]
    for key, revenue_key, label in _DEPARTMENT_LINES:
        if key not in lines and getattr(context, f"t12_{revenue_key}"):
            unread.append(label)
    sentence = (
        f"The statement's own NOI is {_usd(abs(gap))} {'above' if gap > 0 else 'below'} "
        "its revenue less the expense lines read from it"
    )
    return f"{sentence}; no line was read for {', '.join(unread)}" if unread else sentence


__all__ = ["EntryContext", "fee_sentence", "level_sentence", "t12_gap_sentence"]
