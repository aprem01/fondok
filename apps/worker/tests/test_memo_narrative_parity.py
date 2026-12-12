"""The worker's memo narrative is the web's, byte for byte (QA round 6).

``tests/fixtures/memo_narrative_parity.json`` is generated from the
TypeScript rules (``apps/web/__tests__/memoNarrativeParity.test.ts``:
``buildRecommendation`` over seven ``DealMetrics`` cases, case 0 being the
Kimpton QA deal exactly as the live IC Memo tab rendered it on 2026-12-08).
The Python port in ``app.export.memo_narrative`` must reproduce every
``expected`` block — verdict, tone, thesis, highlights and risks — exactly.

The fixture is never edited to match the port: the TypeScript is the source
of truth, and a rule change regenerates the fixture first.

Hermetic: no DB, no LLM, no network.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.export.memo_narrative import (
    DEAL_METRICS_KEYS,
    build_recommendation,
    fmt_currency,
    fmt_pct,
    indefinite_article,
    js_number_str,
    to_fixed,
    with_article,
)

FIXTURE = Path(__file__).parent / "fixtures" / "memo_narrative_parity.json"
CASES = json.loads(FIXTURE.read_text())["cases"]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_port_reproduces_the_typescript_fixture(case: dict) -> None:
    assert set(case["metrics"]) == set(DEAL_METRICS_KEYS), "fixture keys drifted from DealMetrics"
    assert build_recommendation(case["metrics"]) == case["expected"]


def test_the_kimpton_case_is_the_one_the_live_tab_rendered() -> None:
    """Case 0 pins the QA deal: the strings Sam saw on the IC Memo tab."""
    kimpton = CASES[0]
    assert kimpton["name"] == "kimpton_b67_do_not_proceed_held_index"
    rec = build_recommendation(kimpton["metrics"])
    assert rec is not None
    assert rec["verdict"] == "Do Not Proceed"
    assert rec["thesis"].startswith("At a $36.4M basis ($276K/key), the deal underwrites to a 6.6% levered IRR")
    assert "entering on a 6.8% entry cap against $2.5M of entry NOI" in rec["thesis"]
    assert len(rec["highlights"]) == 6
    assert len(rec["risks"]) == 5
    assert rec["highlights"][-1] == "In-place (T-12) occupancy of 83% at $233 ADR, per the T-12 P&L."
    # Review pass 4 (F26): the live deal's hold is the engine's (5 years) —
    # the hold clause stays, and these strings are the 2026-12-08 ones.
    assert kimpton["metrics"]["holdYears"] == 5
    assert "equity multiple over a 5-year hold" in rec["thesis"]


def test_no_hold_omits_the_hold_clause_rather_than_inventing_one() -> None:
    """Review pass 4 (F26, no-invented-figures rule): with ``holdYears`` null
    on the payload the thesis and the IRR highlight carry no "over a N-year
    hold" — never a default 10. Same case the web test pins."""
    case = next(c for c in CASES if c["name"] == "irr_only_no_cap_no_basis_fallback_risks")
    assert case["metrics"]["holdYears"] is None
    rec = build_recommendation(case["metrics"])
    assert rec is not None
    assert rec["thesis"] == (
        "The deal underwrites to a 9.0% levered IRR. On the current underwriting the deal "
        "does not clear our return or coverage hurdles; it should be repriced or restructured "
        "before it can be advanced."
    )
    assert rec["highlights"][0] == "Levered IRR of 9.0% sits below a 15% target."
    assert "-year hold" not in json.dumps(rec)


def test_first_thesis_bit_is_capitalised_without_a_price() -> None:
    """Review pass 4 (F27): with no purchase price the sentence no longer opens
    "At a … basis, " — the first bit starts the sentence and is capitalised."""
    case = next(c for c in CASES if c["name"] == "adr_null_occupancy_null_revpar_only")
    rec = build_recommendation(case["metrics"])
    assert rec is not None
    assert rec["thesis"].startswith(
        "The deal underwrites to a 12.5% levered IRR and a 1.42x equity multiple over a 10-year hold. "
    )
    cap_only = build_recommendation(
        dict(case["metrics"], leveredIrr=None, equityMultiple=None, capRate=0.07)
    )
    assert cap_only is not None
    assert cap_only["thesis"].startswith("Entering on a 7.0% entry cap")


# ─────────────────────────── the JavaScript formatters ───────────────────────────


@pytest.mark.parametrize(
    ("value", "digits", "expected"),
    [
        (1.005, 2, "1.00"),  # the double is a hair under 1.005 — JS rounds down too
        (2.5, 0, "3"),  # exact tie → larger magnitude
        (-2.5, 0, "-3"),
        (0.125, 2, "0.13"),  # exact binary tie → half-up
        (1.358321363590246, 2, "1.36"),
        (0.6237767812183493, 2, "0.62"),
        (275.7575757575758, 0, "276"),
        (36.4, 1, "36.4"),
        (0, 1, "0.0"),
        (-0.0001, 0, "-0"),  # JavaScript keeps the sign of a negative zero
        (5, 0, "5"),
    ],
)
def test_to_fixed_matches_javascript(value: float, digits: int, expected: str) -> None:
    assert to_fixed(value, digits) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (36_400_000, "$36.4M"),
        (275_757.5757575758, "$276K"),
        (2_465_238.377908856, "$2.5M"),
        (1_645_780.2, "$1.6M"),
        (6_300_000, "$6.3M"),
        (81_000_000, "$81.0M"),
        (1_250_000_000, "$1.25B"),
        (999, "$999"),
        (0, "$0"),
        (-1_500_000, "$-1.5M"),  # the web's compact form puts the sign after the $ too
    ],
)
def test_fmt_currency_compact(value: float, expected: str) -> None:
    assert fmt_currency(value, compact=True) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (175.21, "$175"),
        (250.93, "$251"),
        (232.77, "$233"),
        (95.5, "$96"),  # exact tie → away from zero
        (1234567.4, "$1,234,567"),
        (-1234.6, "-$1,235"),
        # Review pass 3 (F17): the shortest-decimal rule and Intl's negative
        # zero, each pinned against node.
        (1234.5, "$1,235"),
        (-2.5, "-$3"),
        (2.4999999999999996, "$2"),
        (1.0000000000000002, "$1"),
        (36_400_000.5, "$36,400,001"),
        (-0.4, "-$0"),
        (0.49999999999999994, "$0"),
        (0, "$0"),
    ],
)
def test_fmt_currency_en_us(value: float, expected: str) -> None:
    assert fmt_currency(value) == expected


@pytest.mark.parametrize(
    ("value", "digits", "expected"),
    [
        (0.06596549323317713, 1, "6.6%"),
        (0.06772, 1, "6.8%"),
        (0.6982, 0, "70%"),
        (0.8321, 0, "83%"),
        (0.0834, 1, "8.3%"),
        (0.04879869545624088, 1, "4.9%"),
        (0.0, 1, "0.0%"),
        (0.09, 1, "9.0%"),
    ],
)
def test_fmt_pct(value: float, digits: int, expected: str) -> None:
    assert fmt_pct(value, digits) == expected


@pytest.mark.parametrize(
    ("phrase", "article"),
    [
        ("8.3%", "an"),
        ("11%", "an"),
        ("18-year hold", "an"),
        ("81.0M", "an"),
        ("$81.0M", "an"),
        ("85,000", "an"),
        ("1.5%", "a"),
        ("7%", "a"),
        ("$36.4M", "a"),
        ("15%", "a"),
        ("5-year hold", "a"),
        ("1.36x", "a"),
        ("entry cap", "an"),
        ("basis", "a"),
    ],
)
def test_indefinite_article(phrase: str, article: str) -> None:
    assert indefinite_article(phrase) == article
    assert with_article(phrase) == f"{article} {phrase}"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (5.0, "5"),  # the hold years the narrative prints
        (5, "5"),
        (123.456, "123.456"),
        (0.00001, "0.00001"),  # Python str gives "1e-05"
        (0.000001, "0.000001"),  # the last fixed-notation step down
        (1.5e-7, "1.5e-7"),  # JavaScript's exponent spelling, no zero-padding
        (1e16, "10000000000000000"),  # Python str gives "1e+16"
        (1e17, "100000000000000000"),
        (2e17, "200000000000000000"),
        (1e21, "1e+21"),  # the first exponent-form step up
        (2.5e22, "2.5e+22"),
        (-0.0, "0"),
        (-1234.5, "-1234.5"),
        (float("nan"), "NaN"),
        (float("inf"), "Infinity"),
    ],
)
def test_js_number_str_matches_javascript_string(value: float, expected: str) -> None:
    """Review pass 2 (F14): ``String(n)`` — fixed notation for -7 < e < 21."""
    assert js_number_str(value) == expected
