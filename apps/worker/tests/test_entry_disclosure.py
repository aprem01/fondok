"""FON-130 — the sentences under the Entry NOI and on the T-12 NOI.

The figures are the ticket's own (Sam's Kimpton copy, run a9ff1b5d): a T-12 NOI of
$2,346,714 that its lines miss by $13,310, and a T-12 fee of $638,924 against a
contractual 3.25% + $76,000 in lieu.
"""

from __future__ import annotations

import pytest

from app.engines.entry_disclosure import (
    EntryContext,
    fee_sentence,
    level_sentence,
    t12_gap_sentence,
)

LINES = {
    "rooms_dept_expense": 3_000_000.0, "fb_dept_expense": 2_311_430.0,
    "administrative_general": 1_300_000.0, "information_telecom": 200_000.0, "sales_marketing": 900_000.0,
    "property_operations": 700_000.0, "utilities": 433_433.0,
    "mgmt_fee": 638_924.0, "property_taxes": 1_000_000.0, "insurance": 998_133.0,
    "ffe_reserve": 552_613.0,
}
KIMPTON = EntryContext(
    entry_occupancy=0.8214, entry_adr=236.60, t12_occupancy=0.8321, t12_adr=232.77,
    index_occ=109.8, index_adr=75.1, benchmark="comp set", benchmark_grown=True, fee_contractual=True,
    t12_statement=True, t12_total_revenue=13_815_324.0, t12_fb_revenue=3_000_000.0, t12_lines=LINES,
)
FEE = dict(fee_pct=0.0325, base_fee=448_824.0, in_lieu=76_000.0, incentive=None, incentive_pct=None, analyst_fee=False)


def test_the_fee_sentence_names_the_basis_the_dollars_and_the_t12_fee() -> None:
    assert fee_sentence(context=KIMPTON, **FEE) == (
        "Management fee at the contractual 3.25% of revenue + $76,000 in lieu ($524,824); the T-12 fee was $638,924"
    )


def test_contractual_is_said_only_of_a_management_agreement() -> None:
    model = KIMPTON.model_copy(update={"fee_contractual": False})
    assert fee_sentence(context=model, **{**FEE, "fee_pct": 0.03, "in_lieu": None}).startswith(
        "Management fee at the model's 3% of revenue ($448,824);"
    )
    analyst = fee_sentence(context=KIMPTON, **{**FEE, "analyst_fee": True, "base_fee": 500_000.0})
    assert analyst == (
        "Management fee at the analyst's Year 1 figure + $76,000 in lieu ($576,000); the T-12 fee was $638,924"
    )


def test_an_incentive_fee_is_in_the_total() -> None:
    s = fee_sentence(context=KIMPTON, **{**FEE, "incentive": 50_000.0, "incentive_pct": 0.1})
    assert "+ $50,000 incentive fee (10% of GOP after the base and in-lieu fees) ($574,824)" in s


def test_an_unread_t12_fee_is_said_and_no_statement_says_nothing_of_one() -> None:
    unread = KIMPTON.model_copy(update={"t12_lines": {k: v for k, v in LINES.items() if k != "mgmt_fee"}})
    assert fee_sentence(context=unread, **FEE).endswith("; no management fee was read from the T-12")
    for context in (None, EntryContext()):
        assert "T-12" not in fee_sentence(context=context, **FEE)


def test_the_level_sentence_claims_the_index_only_when_it_was_held() -> None:
    assert level_sentence(KIMPTON) == (
        "Occupancy and ADR hold today's index to the comp set (109.8 / 75.1) on the comp set's Year 1 level, "
        "the market's change into Year 1 included: 82.1% at $236.60, against 83.2% at $232.77 in the T-12"
    )
    ungrown = level_sentence(KIMPTON.model_copy(update={"benchmark_grown": False}))
    assert ungrown is not None and "change into Year 1" not in ungrown
    free = KIMPTON.model_copy(update={"index_occ": None, "index_adr": None, "benchmark": None})
    assert level_sentence(free) == "The entry year runs 82.1% at $236.60, against 83.2% at $232.77 in the T-12"
    same = free.model_copy(update={"entry_occupancy": 0.8321, "entry_adr": 232.77})
    assert level_sentence(same) == "Occupancy and ADR are the T-12's own (83.2% at $232.77)"
    assert level_sentence(free.model_copy(update={"t12_adr": None})) is None
    assert level_sentence(None) is None


def test_the_t12_gap_is_the_tickets_13310_and_the_reserve_is_not_a_line_of_it() -> None:
    assert sum(v for k, v in LINES.items() if k != "ffe_reserve") == 11_481_920.0
    assert t12_gap_sentence(KIMPTON, 2_346_714.0) == (
        "The statement's own NOI is $13,310 above its revenue less the expense lines read from it"
    )
    assert t12_gap_sentence(KIMPTON, 2_333_404.0 - 500) == (
        "The statement's own NOI is $500 below its revenue less the expense lines read from it"
    )
    assert t12_gap_sentence(KIMPTON, 2_333_404.0) is None


def test_an_unread_line_is_named_in_the_gap() -> None:
    short = KIMPTON.model_copy(
        update={"t12_lines": {k: v for k, v in LINES.items() if k not in ("insurance", "fb_dept_expense")}}
    )
    s = t12_gap_sentence(short, 2_346_714.0)
    assert s is not None and s.endswith("; no line was read for insurance, food & beverage department expense")


@pytest.mark.parametrize(
    "update", [{"t12_statement": False}, {"t12_total_revenue": None}, {"t12_lines": {}}]
)
def test_no_gap_is_claimed_without_a_statement_to_foot(update: dict) -> None:
    assert t12_gap_sentence(KIMPTON.model_copy(update=update), 2_346_714.0) is None
    assert t12_gap_sentence(KIMPTON, None) is None


def test_an_unread_it_line_is_named() -> None:
    lines = {k: v for k, v in LINES.items() if k != "information_telecom"}
    s = t12_gap_sentence(KIMPTON.model_copy(update={"t12_lines": lines}), 2_346_714.0)
    assert s is not None and s.endswith("; no line was read for information & telecom")


def test_the_fee_rate_names_who_set_it_and_is_not_rounded() -> None:
    analyst = KIMPTON.model_copy(update={"fee_contractual": False, "fee_pct_analyst": True})
    s = fee_sentence(context=analyst, **{**FEE, "fee_pct": 0.03125, "in_lieu": None})
    assert s.startswith("Management fee at the analyst's 3.125% of revenue ($448,824);")


def test_the_t12_pair_is_a_twelve_month_statements_in_either_topline_mode() -> None:
    """No drivers (growth-only) still discloses the level; a shorter statement is never called the T-12."""
    from types import SimpleNamespace

    from app.services.engine_runner import T12_STATEMENT_KEY, _entry_context, _t12_reference

    year = SimpleNamespace(occupancy=0.70, adr=250.0)
    level = _t12_reference({"occupancy": 0.829, "adr": 233.45}, {})
    stated = _entry_context({T12_STATEMENT_KEY: {"lines": {}, "level": level}}, None, year)  # type: ignore[arg-type]
    assert level_sentence(stated) == "The entry year runs 70.0% at $250.00, against 82.9% at $233.45 in the T-12"
    assert level_sentence(_entry_context({}, None, year)) is None  # type: ignore[arg-type]


def test_a_portfolio_rate_is_not_the_models() -> None:
    ctx = KIMPTON.model_copy(update={"fee_contractual": False, "fee_pct_portfolio": True})
    s = fee_sentence(context=ctx, **{**FEE, "fee_pct": 0.035, "in_lieu": None})
    assert s.startswith("Management fee at the portfolio P&L's 3.5% of revenue")
