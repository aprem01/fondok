"""The IC memo's drafted narrative, ported from the web (QA round 6).

Sam's round-6 finding: the memo PDF printed "•—" under Investment Highlights
and Key Risks and no Investment Thesis, and deck slide 2 was "•—", while the
IC Memo tab showed six highlights, five risks and a thesis. The tab builds
that narrative IN THE BROWSER with a deterministic rule set
(``buildRecommendation`` in ``apps/web/src/components/project/ICMemoTab.tsx``)
over the engine outputs; the exports looked for ``key_insights`` /
``risk_assessment`` memo sections that nothing live ever writes.

This module is the worker-side port of that rule set, string for string:

* :func:`fmt_currency` / :func:`fmt_pct` / :func:`indefinite_article` /
  :func:`with_article` mirror ``apps/web/src/lib/format.ts`` — including
  JavaScript's ``toFixed`` rounding (half-up on the exact binary value) and
  ``toLocaleString('en-US', {currency: 'USD', maximumFractionDigits: 0})``;
* :func:`build_recommendation` mirrors ``buildRecommendation`` branch for
  branch, over a ``DealMetrics`` dict with the web's camelCase keys;
* :func:`extract_metrics` reads those metrics off the export payload
  (``model``), from the same engine outputs the web's ``extractMetrics``
  reads (the mapping table is on the function);
* :func:`effective_narrative` applies the tab's precedence — the analyst's
  persisted ``memo_thesis`` / ``memo_highlights`` / ``memo_risks`` override
  wins, else the generated recommendation, else nothing (the builders print
  "—" and say why).

``tests/fixtures/memo_narrative_parity.json`` is generated from the
TypeScript rules (``apps/web/__tests__/memoNarrativeParity.test.ts``) and
``tests/test_memo_narrative_parity.py`` asserts this port reproduces every
expected string byte for byte. The TypeScript is the source of truth: a rule
change lands there first, regenerates the fixture, and is then mirrored here.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Context, Decimal
from typing import Any

from .labels import ENTRY_NOI_BASIS, ENTRY_NOI_EARLIER_RUN_NOTE
from .labels import (
    ENTRY_NOI_BASIS_EARLIER_RUN as _CODE_EARLIER_RUN,
)
from .labels import (
    ENTRY_NOI_BASIS_PROJECTED as _CODE_PROJECTED,
)
from .labels import (
    ENTRY_NOI_BASIS_RUN_RATE as _CODE_RUN_RATE,
)

# ─────────────────────────── web constants mirrored ───────────────────────────

#: ``ICMemoTab.IN_PLACE_SOURCE`` — the in-place sentence names the source its figures came from.
IN_PLACE_SOURCE: dict[str, str] = {
    "str_ttm": ", per the STR TTM",
    "monthly_average": ", per the mean of 12 complete STR rows",
    "pnl": ", per the T-12 P&L",
}
#: ``purchasePrice.NOT_YET_OPEN`` / ``NO_PRICE_NA`` — what the web prints for the cap.
NOT_YET_OPEN = "n/a, not yet open"
NO_PRICE_NA = "n/a, no purchase price"

#: FON-138 / FON-139 — not hurdles and no part of the verdict, whose hurdles are the
#: deal's own targets: these decide whether a coverage figure is a strength or a risk.
DSCR_STRENGTH = 1.3
DEBT_YIELD_STRENGTH = 0.1
#: Where cash flow covers debt service: arithmetic, not a hurdle.
DSCR_BREAK_EVEN = 1.0

VERDICT_PROCEED = "Proceed"
VERDICT_CONDITIONS = "Proceed with Conditions"
VERDICT_DO_NOT = "Do Not Proceed"

_TONE = {VERDICT_PROCEED: "green", VERDICT_CONDITIONS: "amber", VERDICT_DO_NOT: "red"}

#: ``returns.ts`` — the monthly IRR solver's sentinels (10.0 with no outflow,
#: -0.9999 with no inflow) are never printed as a rate.
IRR_SENTINEL_HIGH = 10.0
IRR_SENTINEL_LOW = -0.9999

#: The DealMetrics keys, in the web's order (``ICMemoTab.DealMetrics``).
DEAL_METRICS_KEYS: tuple[str, ...] = (
    "propertyName", "location", "propertyType", "keys", "purchasePrice", "pricePerKey",
    "noi", "capRate", "capNa", "capOnRunRate", "entryBasis", "entryNoi", "inPlaceCap",
    "t12Ebitda", "t12OutOfDate", "revpar", "adr", "occupancy", "t12Occupancy", "t12Adr", "t12Source",
    "targetIrr", "targetMoic",
    "leveredIrr", "unleveredIrr", "equityMultiple", "dscr", "debtYield", "equity",
    "holdYears", "renovation", "revenueCagr", "totalRevenue", "totalCost", "loanAmount",
    "interestRate", "noiMargin", "exitValue", "hasModel",
)


# ─────────────────────────── JavaScript number formatting ───────────────────────────

_DECIMAL_CTX = Context(prec=60, rounding=ROUND_HALF_UP)


def to_fixed(x: float | int, digits: int) -> str:
    """``Number.prototype.toFixed`` — round the EXACT binary value half-up
    (ties toward the larger magnitude) to ``digits`` decimals.

    ``Decimal(x)`` is the exact binary value, so ``1.005`` rounds to ``1.00``
    exactly as JavaScript does (the double is a hair under 1.005). A negative
    value that rounds to zero keeps its sign (``"-0"``), as in JavaScript.
    """
    if not isinstance(x, Decimal) and not math.isfinite(float(x)):
        return js_number_str(x)  # toFixed returns String(n) for NaN / ±Infinity
    d = Decimal(x) if not isinstance(x, Decimal) else x
    q = _DECIMAL_CTX.quantize(d, Decimal(1).scaleb(-digits))
    text = f"{q:f}"
    if digits == 0 and "." in text:
        text = text.split(".")[0]
    return text


def js_number_str(v: float | int) -> str:
    """``String(n)`` — JavaScript's Number::toString.

    The shortest round-trip digits (``repr`` gives the same digits JavaScript
    does), laid out as JavaScript lays them out: fixed notation while the
    decimal exponent sits in -7 < e < 21 (``"0.00001"``, ``"100000000000000000"``),
    exponent form outside it with JavaScript's spelling (``"1e+21"``,
    ``"1.5e-7"``). Python's ``str(float)`` switches to exponent form at 1e16 and
    below 1e-4, which is why this is not ``str``. ``-0`` reads ``"0"``.
    """
    x = float(v)
    if x != x:
        return "NaN"
    if x in (float("inf"), float("-inf")):
        return "Infinity" if x > 0 else "-Infinity"
    if x == 0:
        return "0"
    sign = "-" if x < 0 else ""
    _, raw_digits, exp = Decimal(repr(abs(x))).as_tuple()
    digits = list(raw_digits)
    while len(digits) > 1 and digits[-1] == 0:
        digits.pop()
        exp += 1
    k = len(digits)
    n = k + exp  # value = 0.d1...dk x 10^n
    ds = "".join(str(d) for d in digits)
    if k <= n <= 21:
        s = ds + "0" * (n - k)
    elif 0 < n <= 21:
        s = f"{ds[:n]}.{ds[n:]}"
    elif -6 < n <= 0:
        s = "0." + "0" * (-n) + ds
    else:
        e = n - 1
        mantissa = ds[0] + (f".{ds[1:]}" if k > 1 else "")
        s = f"{mantissa}e{'+' if e >= 0 else '-'}{abs(e)}"
    return sign + s


def fmt_currency(n: float | int, *, compact: bool = False) -> str:
    """``format.ts`` ``fmtCurrency``."""
    if compact:
        if abs(n) >= 1e9:
            return f"${to_fixed(n / 1e9, 2)}B"
        if abs(n) >= 1e6:
            return f"${to_fixed(n / 1e6, 1)}M"
        if abs(n) >= 1e3:
            return f"${to_fixed(n / 1e3, 0)}K"
        return f"${to_fixed(n, 0)}"
    # toLocaleString('en-US', {style: 'currency', currency: 'USD', maximumFractionDigits: 0}):
    # half-expand on the exact value, thousands separators, "-$1,234" for negatives.
    # Review pass 3 (F17): Intl rounds the shortest round-trip decimal, not the
    # exact binary value, and keeps the sign of a negative value that rounds
    # to zero ("-$0") — as js_locale_number does.
    x = float(n)
    if not math.isfinite(x):  # Intl prints "$∞" / "-$∞" / "$NaN" rather than throwing
        return "$NaN" if x != x else ("-$∞" if x < 0 else "$∞")
    q = _DECIMAL_CTX.quantize(Decimal(repr(x)), Decimal(1))
    sign = "-" if q.is_signed() else ""
    return f"{sign}${abs(int(q)):,}"


def fmt_pct(n: float | int, decimals: int = 1) -> str:
    """``format.ts`` ``fmtPct`` — ``(n * 100).toFixed(decimals) + '%'``; the
    product is taken in double arithmetic first, as the browser does."""
    return f"{to_fixed(float(n) * 100, decimals)}%"


_LEADING_DIGITS = re.compile(r"^(\d+)")


def indefinite_article(phrase: str) -> str:
    """``format.ts`` ``indefiniteArticle`` — "an 8.3%", "an 11%", "an 18-year", "a 7%"."""
    s = re.sub(r"^[$€£]", "", phrase.strip())
    m = _LEADING_DIGITS.match(s)
    if m:
        digits = m.group(1)
        whole = int(digits)
        if whole in (11, 18):
            return "an"
        if digits.startswith("8"):
            return "an"
        return "a"
    return "an" if re.match(r"^[aeiou]", s, re.IGNORECASE) else "a"


def with_article(phrase: str) -> str:
    return f"{indefinite_article(phrase)} {phrase}"


# ─────────────────────────── the rule set ───────────────────────────


def _printed_pair(actual: float, target: float, kind: str, digits: int) -> tuple[str, str]:
    """``ICMemoTab.printedPair`` — both figures printed, with more decimals while
    they differ but read the same ("15.0% is below the 15.0% target")."""

    def show(v: float, d: int) -> str:
        return fmt_pct(v, d) if kind == "pct" else f"{to_fixed(v, d)}x"

    for d in range(digits, digits + 3):
        if show(actual, d) != show(target, d) or actual == target:
            return show(actual, d), show(target, d)
    return show(actual, digits), show(target, digits)


def target_checks(m: dict[str, Any]) -> list[dict[str, Any]]:
    """``ICMemoTab.targetChecks`` — every target the deal sets that the run has a figure for."""
    out: list[dict[str, Any]] = []
    for name, noun, actual, target, kind, digits in (
        ("Levered IRR", "levered IRR", m.get("leveredIrr"), m.get("targetIrr"), "pct", 1),
        ("Equity multiple", "equity multiple", m.get("equityMultiple"), m.get("targetMoic"), "multiple", 2),
    ):
        if actual is None or target is None:
            continue
        a, t = _printed_pair(actual, target, kind, digits)
        out.append({"name": name, "noun": noun, "actual": a, "target": t, "met": actual >= target or a == t})
    return out


def _target_phrase(checks: list[dict[str, Any]]) -> str:
    joined = " and ".join(with_article(f"{c['target']} {c['noun']}") for c in checks)
    return f"its target{'s' if len(checks) > 1 else ''} of {joined}"


def build_recommendation(m: dict[str, Any]) -> dict[str, Any] | None:
    """``ICMemoTab.buildRecommendation`` over a ``DealMetrics`` dict.

    Returns ``{"verdict", "tone", "thesis", "highlights", "risks"}`` or
    ``None`` when the deal has no model (``hasModel`` false). ``verdict`` is
    ``None`` and ``tone`` ``"neutral"`` when the deal sets no return target
    (FON-138) or the run has no figure for one. Every branch,
    threshold and sentence is the web's.
    """
    if not m.get("hasModel"):
        return None

    irr = m.get("leveredIrr")
    mult = m.get("equityMultiple")
    dscr = m.get("dscr")

    checks = target_checks(m)
    missed = [c for c in checks if not c["met"]]
    met_targets = [c for c in checks if c["met"]]
    targets_set = sum(m.get(k) is not None for k in ("targetIrr", "targetMoic"))
    coverage, break_even = (
        _printed_pair(dscr, DSCR_BREAK_EVEN, "multiple", 2) if dscr is not None else ("", "")
    )
    debt_yield = m.get("debtYield")
    loan = m.get("loanAmount")
    # The debt engine publishes no DSCR when Year-1 NOI is zero or negative: nothing
    # covers the debt service then, which is worse than a low ratio, never better.
    no_income = dscr is None and debt_yield is not None and debt_yield <= 0 and loan is not None and loan > 0
    uncovered = no_income or (dscr is not None and dscr < DSCR_BREAK_EVEN and coverage != break_even)
    # Strength or risk is decided on the figures as printed, so "1.30x is tight" never prints beside a 1.30x line.
    dscr_text, dscr_line = _printed_pair(dscr, DSCR_STRENGTH, "multiple", 2) if dscr is not None else ("", "")
    dscr_strong = dscr is not None and (dscr >= DSCR_STRENGTH or dscr_text == dscr_line)
    dy_text, dy_line = _printed_pair(debt_yield, DEBT_YIELD_STRENGTH, "pct", 1) if debt_yield is not None else ("", "")
    dy_strong = debt_yield is not None and (debt_yield >= DEBT_YIELD_STRENGTH or dy_text == dy_line)
    # Under 1.00x the equity does not come back: never a strength, whatever the target.
    mult_text_one, mult_one = _printed_pair(mult, 1.0, "multiple", 2) if mult is not None else ("", "")
    loses_equity = mult is not None and mult < 1 and mult_text_one != mult_one

    verdict: str | None
    if not checks:
        verdict = None
    elif not met_targets:
        verdict = VERDICT_DO_NOT
    elif missed or len(checks) < targets_set or uncovered:
        verdict = VERDICT_CONDITIONS
    else:
        verdict = VERDICT_PROCEED
    tone = _TONE[verdict] if verdict else "neutral"

    # Review pass 4 (F26): the hold is a deal fact from the returns engine. When
    # it published none, the clause is omitted — never a default year.
    hold = m.get("holdYears")
    hold_phrase = f" over {with_article(f'{js_number_str(hold)}-year hold')}" if hold is not None else ""
    price_per_key = m.get("pricePerKey")
    basis = f"{fmt_currency(price_per_key, compact=True)}/key" if price_per_key is not None else None

    purchase = m.get("purchasePrice")
    noi = m.get("noi")
    entry_noi = m.get("entryNoi")
    cap_rate = m.get("capRate")

    thesis_bits: list[str] = []
    if purchase is not None:
        amount = fmt_currency(purchase, compact=True)
        thesis_bits.append(f"At {with_article(amount)} basis{f' ({basis})' if basis else ''}")
    # The return as its target check printed it, so a near miss reads 14.96% in both sentences.
    printed = {c["name"]: c["actual"] for c in checks}
    missed_mult = any(c["name"] == "Equity multiple" for c in missed)
    irr_text = printed.get("Levered IRR") or (fmt_pct(irr, 1) if irr is not None else "")
    if irr is not None and mult is not None:
        mult_text = printed.get("Equity multiple") or f"{to_fixed(mult, 2)}x"
        if loses_equity and not missed_mult:
            # A met target under 1.00x takes the risk sentence's print: one figure, one spelling.
            mult_text = mult_text_one
        thesis_bits.append(
            f"the deal underwrites to {with_article(irr_text)} levered IRR and "
            f"{with_article(mult_text)} equity multiple{hold_phrase}"
        )
    elif irr is not None:
        thesis_bits.append(f"the deal underwrites to {with_article(irr_text)} levered IRR{hold_phrase}")
    if cap_rate is not None:
        cap = f"entering on {with_article(fmt_pct(cap_rate, 1))} entry cap"
        if m.get("capOnRunRate") and entry_noi is not None:
            not_the = (
                f", not the {fmt_currency(noi, compact=True)} projected Year-1 NOI" if noi is not None else ""
            )
            thesis_bits.append(
                f"{cap} against {fmt_currency(entry_noi, compact=True)} of entry NOI ({ENTRY_NOI_BASIS}){not_the}"
            )
        elif m.get("entryBasis") == "earlier_run" and entry_noi is not None:
            thesis_bits.append(
                f"{cap} against {fmt_currency(entry_noi, compact=True)} of entry NOI ({ENTRY_NOI_EARLIER_RUN_NOTE})"
            )
        elif entry_noi is not None or noi is not None:
            # `!= null`, not truthiness: an entry NOI of exactly $0 still prints "$0".
            figure = entry_noi if entry_noi is not None else noi
            thesis_bits.append(f"{cap} against {fmt_currency(figure, compact=True)} of Year-1 NOI")
        else:
            thesis_bits.append(cap)
    # Review pass 4 (F27): whichever bit opens the sentence is capitalised.
    if thesis_bits:
        thesis_bits[0] = thesis_bits[0][:1].upper() + thesis_bits[0][1:]
    thesis = f"{', '.join(thesis_bits)}. " if thesis_bits else ""
    if verdict is None:
        thesis += (
            "The run published no return to measure against the target on the Investment Profile, "
            "so the model gives no verdict."
            if targets_set
            else "No return target is set on the Investment Profile, "
            "so the model gives the figures without a verdict."
        )
    elif verdict == VERDICT_PROCEED:
        thesis += f"The deal meets {_target_phrase(checks)}."
    elif verdict == VERDICT_DO_NOT:
        thesis += (
            f"The deal misses {_target_phrase(checks)}; "
            "it should be repriced or restructured before it can be advanced."
        )
    else:
        still_open: list[str] = []
        if missed:
            still_open.append(f"misses {_target_phrase(missed)}")
        if len(checks) < targets_set:
            still_open.append("has no figure for its other target")
        if uncovered:
            still_open.append(f"does not cover Year-1 debt service{f' ({coverage})' if coverage else ''}")
        thesis += (
            f"The deal meets {_target_phrase(met_targets)} but {' and '.join(still_open)}; "
            "that should be resolved before committing."
        )

    # FON-139 — highlights are the case FOR the deal; a shortfall is said under
    # risks only, and no point sits in both lists.
    highlights: list[str] = []
    for c in met_targets:
        if c["name"] == "Equity multiple" and loses_equity:
            continue
        tail = hold_phrase if c["name"] == "Levered IRR" else ""
        highlights.append(f"{c['name']} of {c['actual']} meets the {c['target']} target{tail}.")
    if basis:
        total = f" ({fmt_currency(purchase, compact=True)} total)" if purchase is not None else ""
        highlights.append(f"Entry basis of {basis}{total}.")
    if dscr is not None and dscr_strong:
        highlights.append(
            f"Year-1 DSCR of {dscr_text} covers debt service with "
            f"{with_article(fmt_pct(dscr - 1, 0))} cushion."
        )
    revpar = m.get("revpar")
    occupancy = m.get("occupancy")
    adr = m.get("adr")
    # The occupancy clause is dropped when the risk list says it leaves no upside.
    full_house = occupancy is not None and occupancy >= 0.8
    if revpar is not None:
        occ_txt = f" at {fmt_pct(occupancy, 0)} occupancy" if occupancy is not None and not full_house else ""
        adr_txt = f" ({fmt_currency(adr)} ADR)" if adr is not None else ""
        highlights.append(f"Year 1 RevPAR of {fmt_currency(revpar)}{occ_txt}{adr_txt}.")
    t12_occ = m.get("t12Occupancy")
    t12_adr = m.get("t12Adr")
    if t12_occ is not None and t12_adr is not None:
        highlights.append(
            f"In-place (T-12) occupancy of {fmt_pct(t12_occ, 0)} at {fmt_currency(t12_adr)} ADR{IN_PLACE_SOURCE.get(m.get('t12Source') or '', '')}."
        )
    if dy_strong:
        highlights.append(f"Year-1 debt yield of {dy_text} on the loan.")

    risks: list[str] = []
    for c in missed:
        risks.append(f"{c['name']} of {c['actual']} is below the {c['target']} target.")
    if loses_equity and not missed_mult:
        risks.append(f"Equity multiple of {mult_text_one} returns less than the equity invested.")
    if no_income:
        risks.append(
            "Year-1 NOI after the FF&E reserve is zero or negative, so it covers none of the debt service; "
            "a reserve or more equity has to carry the gap."
        )
    elif uncovered:
        risks.append(
            f"Year-1 DSCR of {coverage} does not cover debt service; "
            "a reserve or more equity has to carry the gap."
        )
    elif dscr is not None and not dscr_strong:
        risks.append(f"Year-1 DSCR of {dscr_text} is tight; a NOI shortfall would pressure debt service.")
    if debt_yield is not None and not dy_strong and not no_income:
        risks.append(
            f"Debt yield of {dy_text} is thin — refinance risk if rates stay elevated at exit."
        )
    renovation = m.get("renovation")
    if renovation is not None and renovation > 0:
        risks.append(
            f"Business plan requires {fmt_currency(renovation, compact=True)} of renovation — "
            "execution, timing, and displacement risk to the ramp."
        )
    if full_house:
        risks.append(
            f"Year 1 occupancy of {fmt_pct(occupancy, 0)} leaves limited occupancy upside; "
            "RevPAR growth must come from ADR."
        )
    cagr = m.get("revenueCagr")
    if cagr is not None and cagr > 0:
        risks.append(
            f"Pro forma assumes {with_article(fmt_pct(cagr, 1))} revenue CAGR — "
            "a softer demand environment compresses returns."
        )
    if len(risks) < 3:
        risks.append(
            "Exit value depends on cap-rate assumptions at sale; cap-rate expansion would compress the equity multiple."
        )
    if len(risks) < 3:
        risks.append("Returns are levered to RevPAR performance; a demand or new-supply shock pressures the pro forma.")

    return {
        "verdict": verdict,
        "tone": tone,
        "thesis": thesis,
        "highlights": highlights,
        "risks": risks[:6],
    }


# ─────────────────────────── metrics off the export payload ───────────────────────────


def _num(v: Any) -> float | None:
    """The web's ``num``: a finite number or ``None`` (booleans are not numbers)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return f


def irr_value(v: Any) -> float | None:
    """``returns.ts`` ``irrValue`` — a finite, non-sentinel IRR or ``None``."""
    f = _num(v)
    if f is None or f >= IRR_SENTINEL_HIGH or f <= IRR_SENTINEL_LOW:
        return None
    return f


def _closed_at_entry(inv: dict[str, Any]) -> bool:
    """The payload's record of a closed-at-purchase hotel.

    Review pass 3 (F22): ``_build_investment`` stamps ``closed_at_entry`` (the
    web's ``closedAtEntry().closed``); read it when present. A payload from
    before the stamp falls back to the old inference — the cap written under
    ``entry_cap_rate_run_rate`` or one of the two closed-only refusals (the
    dated T-12, "not yet open") — which cannot see a closed hotel that wrote
    only ``entry_cap_no_price`` (an open hotel writes that key too).
    """
    stamped = inv.get("closed_at_entry")
    if isinstance(stamped, bool):
        return stamped
    return (
        inv.get("entry_cap_rate_run_rate") is not None
        or bool(inv.get("entry_cap_not_yet_open"))
        or bool(inv.get("entry_cap_t12_out_of_date"))
    )


def _in_place_pair(
    trailing: Any, pnl_occupancy: float | None, pnl_adr: float | None
) -> tuple[float | None, float | None, str | None]:
    """``ICMemoTab.inPlacePair`` — the STR trailing twelve when it states BOTH
    figures (FON-130: the Overview's own pair), else the run's T-12 P&L reference."""
    if isinstance(trailing, dict):
        occupancy, adr, basis = _num(trailing.get("occupancy")), _num(trailing.get("adr")), trailing.get("basis")
        if occupancy is not None and adr is not None and basis in ("str_ttm", "monthly_average"):
            return occupancy, adr, basis
    return pnl_occupancy, pnl_adr, "pnl" if pnl_occupancy is not None and pnl_adr is not None else None


def extract_metrics(model: dict[str, Any], deal: dict[str, Any] | None = None) -> dict[str, Any]:
    """The web's ``extractMetrics`` over the export payload.

    Every field is read from the block ``load_live_payload`` built from the
    same engine output the web reads — nothing is re-derived here beyond what
    the web itself derives (``noiMargin``, the price fallback):

    ======================  ==============================================  ==================================================
    web field               web source (engine output)                      payload source (``model`` / ``deal``)
    ======================  ==============================================  ==================================================
    propertyName            deal.name / project.name                        deal["name"] / model["deal_name"]
    location                deal.city                                       deal["city"] / model["location"]
    propertyType            deal.brand · deal.service                       deal["brand"] · deal["service"]
    keys                    deal.keys (> 0)                                 model["keys"] / deal["keys"]
    purchasePrice           capital.uses[/purchase/].amount                 investment_engine.purchase_price_usd
                            ?? price_per_key x keys                         ?? price_per_key_usd x keys
    pricePerKey             capital.price_per_key                           investment_engine.price_per_key_usd
    noi                     expense.years[0].noi_institutional ?? .noi      investment_engine.year1_noi_before_reserve_usd
    capRate                 closedAtEntry().cap ?? noi ÷ price              investment_engine.entry_cap_rate_run_rate
                                                                            ?? entry_cap_rate_year1_uw
    capNa                   closedAtEntry().na                              entry_cap_t12_out_of_date / _not_yet_open / _no_price
    capOnRunRate            closedAtEntry().normalized                      entry_noi_basis == run_rate and (closed or
                                                                            |entry NOI - Year-1 NOI| > 0.5); closed =
                                                                            investment_engine.closed_at_entry (stamp),
                                                                            else inferred from the closed-only cap keys
    entryBasis              closedAtEntry().entryBasis                      entry_noi_basis → held_index / earlier_run /
                                                                            projected; "closed" with no entry NOI
    entryNoi                expense.run_rate_noi_at_entry                   entry_noi_usd when basis is run_rate / earlier_run
    inPlaceCap              t12_ebitda ÷ price                              investment_engine.entry_cap_rate_t12
    t12Ebitda               expense.t12_ebitda                              investment_engine.t12_noi_before_reserve_usd
    t12OutOfDate            closedAtEntry().outOfDate                       investment_engine.entry_cap_t12_out_of_date
    revpar / adr /          revenue.years[0].revpar / adr / occupancy       revenue_engine.year1_revpar_usd / year1_adr_usd /
    occupancy               (adr null when occupancy is 0)                  year1_occupancy (same rule)
    t12Occupancy / t12Adr   /market/overview trailing_12_* when both are    model["trailing_12"] (same reader), else
    / t12Source             stated, else revenue.topline_by_year[0].t12_*   revenue_engine.t12_occupancy / t12_adr
    targetIrr / targetMoic  deal.target_irr / deal.target_moic              deal["target_irr"] / deal["target_moic"]
    leveredIrr/unleveredIrr headlineReturns(returns) (sentinel-free)         returns_engine.levered_irr / unlevered_irr
    equityMultiple          returns.equity_multiple                         returns_engine.equity_multiple
    holdYears               returns.hold_years                              returns_engine.hold_years
    exitValue               returns.gross_sale_price                        returns_engine.gross_sale_price_usd
    dscr / debtYield        debt.year_one_dscr / year_one_debt_yield        debt_engine.year1_dscr / year1_debt_yield
    interestRate            debt.interest_rate                              debt_engine.interest_rate_pct
    loanAmount              capital.debt_amount                             debt_engine.loan_amount_usd
    equity                  capital.equity_amount                           sources[label == Equity].amount
    renovation              capital.uses[/renovat/].amount                  investment_engine.renovation_budget_usd
    revenueCagr             revenue.total_revenue_cagr                      revenue_engine.total_revenue_cagr
    totalRevenue            revenue.years[0].total_revenue                  revenue_engine.year1_total_revenue_usd
    totalCost               capital.total_capital                           investment_engine.total_capital_usd
    noiMargin               noi ÷ totalRevenue                              same
    hasModel                leveredIrr ?? equityMultiple ?? revpar          same
    ======================  ==============================================  ==================================================

    Two readings the payload cannot separate are documented here rather than
    guessed: ``capNa`` prints "n/a, no purchase price" for ``entry_cap_no_price``
    whether the hotel is closed or open (the web says it only for a closed
    one); and the purchase-price fallback multiplies the payload's
    ``price_per_key_usd`` (the web multiplies ``capital.price_per_key``) —
    the same engine figure under its export name.
    """
    deal = deal or {}
    inv = model.get("investment_engine") or {}
    ret = model.get("returns_engine") or {}
    debt = model.get("debt_engine") or {}
    rev = model.get("revenue_engine") or {}

    keys_raw = model.get("keys") if model.get("keys") is not None else deal.get("keys")
    keys = int(keys_raw) if isinstance(keys_raw, (int, float)) and not isinstance(keys_raw, bool) and keys_raw > 0 else None

    price_per_key = _num(inv.get("price_per_key_usd"))
    purchase = _num(inv.get("purchase_price_usd"))
    if purchase is None and price_per_key is not None and keys is not None:
        purchase = price_per_key * keys

    noi = _num(inv.get("year1_noi_before_reserve_usd"))
    entry_noi_usd = _num(inv.get("entry_noi_usd"))
    code = inv.get("entry_noi_basis") if entry_noi_usd is not None else None
    closed = _closed_at_entry(inv)
    if code == _CODE_RUN_RATE:
        entry_basis = "held_index"
    elif code == _CODE_EARLIER_RUN or (entry_noi_usd is not None and code != _CODE_PROJECTED):
        # An entry NOI with no stamp at all is an earlier run's (``labels.entry_basis_is_earlier_run``).
        entry_basis = "earlier_run"
    elif entry_noi_usd is not None:
        entry_basis = "projected"
    else:
        entry_basis = "closed" if closed else "projected"
    # The web's ``entryNoi`` is the engine's ``run_rate_noi_at_entry`` only; the
    # projected fallback leaves it null and ``noi`` stands in downstream.
    entry_noi = entry_noi_usd if entry_basis in ("held_index", "earlier_run") else None

    cap_rate = _num(inv.get("entry_cap_rate_run_rate"))
    if cap_rate is None:
        cap_rate = _num(inv.get("entry_cap_rate_year1_uw"))
    out_of_date = inv.get("entry_cap_t12_out_of_date")
    out_of_date = out_of_date if isinstance(out_of_date, str) and out_of_date else None
    if out_of_date is not None:
        cap_na: str | None = f"n/a, {out_of_date}"
    elif inv.get("entry_cap_not_yet_open"):
        cap_na = NOT_YET_OPEN
    elif inv.get("entry_cap_no_price"):
        cap_na = NO_PRICE_NA
    else:
        cap_na = None
    cap_on_run_rate = (
        entry_basis == "held_index"
        and entry_noi is not None
        and (closed or (noi is not None and abs(entry_noi - noi) > 0.5))
    )

    levered = irr_value(ret.get("levered_irr"))
    unlevered = irr_value(ret.get("unlevered_irr"))
    equity_multiple = _num(ret.get("equity_multiple"))

    revpar = _num(rev.get("year1_revpar_usd"))
    occupancy = _num(rev.get("year1_occupancy"))
    adr = _num(rev.get("year1_adr_usd")) if occupancy != 0 else None
    total_revenue = _num(rev.get("year1_total_revenue_usd"))

    equity = None
    for row in model.get("sources") or []:
        if isinstance(row, dict) and str(row.get("label", "")).strip().lower() == "equity":
            equity = _num(row.get("amount"))
            break

    brand = deal.get("brand") or model.get("brand")
    service = deal.get("service")
    type_parts = [p for p in (brand, service) if isinstance(p, str) and p]
    property_type = " · ".join(type_parts) if type_parts else (service if isinstance(service, str) else None)

    t12_occupancy, t12_adr, t12_source = _in_place_pair(
        model.get("trailing_12"), _num(rev.get("t12_occupancy")), _num(rev.get("t12_adr"))
    )

    name = deal.get("name") or model.get("deal_name") or "Untitled deal"
    location = deal.get("city") or deal.get("location") or model.get("location")

    return {
        "propertyName": str(name),
        "location": str(location) if location else None,
        "propertyType": property_type,
        "keys": keys,
        "purchasePrice": purchase,
        "pricePerKey": price_per_key,
        "noi": noi,
        "capRate": cap_rate,
        "capNa": cap_na,
        "capOnRunRate": cap_on_run_rate,
        "entryBasis": entry_basis,
        "entryNoi": entry_noi,
        "inPlaceCap": _num(inv.get("entry_cap_rate_t12")),
        "t12Ebitda": _num(inv.get("t12_noi_before_reserve_usd")),
        "t12OutOfDate": out_of_date,
        "revpar": revpar,
        "adr": adr,
        "occupancy": occupancy,
        "t12Occupancy": t12_occupancy,
        "t12Adr": t12_adr,
        "t12Source": t12_source,
        "targetIrr": _num(deal.get("target_irr")),
        "targetMoic": _num(deal.get("target_moic")),
        "leveredIrr": levered,
        "unleveredIrr": unlevered,
        "equityMultiple": equity_multiple,
        "dscr": _num(debt.get("year1_dscr")),
        "debtYield": _num(debt.get("year1_debt_yield")),
        "equity": equity,
        "holdYears": _num(ret.get("hold_years")),
        "renovation": _num(inv.get("renovation_budget_usd")),
        "revenueCagr": _num(rev.get("total_revenue_cagr")),
        "totalRevenue": total_revenue,
        "totalCost": _num(inv.get("total_capital_usd")),
        "loanAmount": _num(debt.get("loan_amount_usd")),
        "interestRate": _num(debt.get("interest_rate_pct")),
        "noiMargin": noi / total_revenue if noi is not None and total_revenue else None,
        "exitValue": _num(ret.get("gross_sale_price_usd")),
        "hasModel": levered is not None or equity_multiple is not None or revpar is not None,
    }


# ─────────────────────────── the effective narrative ───────────────────────────

#: Why the narrative is empty — the one honest sentence every builder prints.
NARRATIVE_EMPTY_DETAIL = (
    "no analyst text recorded on the deal and no completed model run to draft one from"
)


#: ``DRAFT_RULES`` in ICMemoTab.tsx — the rule set a saved draft was written by.
DRAFT_RULES = "|rules:2"
#: ``FRESHNESS_NOTE`` in ICMemoTab.tsx.
FRESHNESS_STALE = "drafted against an earlier model run, return target or drafting rule"
FRESHNESS_UNKNOWN = "the run it was drafted against was never recorded"


def draft_signature(run_ids: Iterable[str | None], irr: float | None, moic: float | None) -> str | None:
    """``runSig`` (ICMemoTab): what a section drafted now would be stamped with."""
    run = "|".join(sorted({r.strip() for r in run_ids if isinstance(r, str) and r.strip()}))
    if not run:
        return None
    if irr is None and moic is None:
        return f"{run}{DRAFT_RULES}"
    targets = "/".join(js_number_str(t) if t is not None else "" for t in (irr, moic))
    return f"{run}{DRAFT_RULES}|targets:{targets}"


def freshness_note(stamp: Any, signature: str | None) -> str | None:
    """``freshnessOf`` for a saved section, as the tab's chip and note: ``None`` when it is this draft's."""
    text = stamp.strip() if isinstance(stamp, str) else ""
    if not text or not signature:
        return f"Run not recorded: {FRESHNESS_UNKNOWN}"
    return None if text == signature else f"Earlier draft: {FRESHNESS_STALE}"


def effective_narrative(
    model: dict[str, Any],
    overrides: dict[str, Any] | None,
    deal: dict[str, Any] | None = None,
    run_ids: Iterable[str | None] = (),
) -> dict[str, Any]:
    """The narrative the IC Memo tab shows, with its precedence.

    ``effThesis = thesisText ?? rec?.thesis``, ``effHighlights = highlights ??
    rec.highlights``, ``effRisks = risks ?? rec.risks`` (ICMemoTab): the
    analyst's persisted override wins per section, else the generated
    recommendation, else empty. ``source`` names which one each section is
    (``"analyst"`` / ``"generated"`` / ``None`` for empty) so a reader can
    tell drafted prose from the analyst's.
    """
    from ..memo_overrides import _clean_str, _points

    ovr = overrides if isinstance(overrides, dict) else {}
    metrics = extract_metrics(model, deal)
    rec = build_recommendation(metrics)

    thesis_override = _clean_str(ovr.get("memo_thesis"))
    highlights_override = _points(ovr.get("memo_highlights"))
    risks_override = _points(ovr.get("memo_risks"))

    thesis = thesis_override or (rec["thesis"] if rec else "")
    highlights = highlights_override or (list(rec["highlights"]) if rec else [])
    risks = risks_override or (list(rec["risks"]) if rec else [])

    signature = draft_signature(run_ids, metrics.get("targetIrr"), metrics.get("targetMoic"))
    flags = {
        name: freshness_note(ovr.get(f"memo_{name}_run_id"), signature)
        for name, saved in (("thesis", thesis_override), ("highlights", highlights_override), ("risks", risks_override))
        if saved
    }

    def src(override_present: bool, generated_present: bool) -> str | None:
        if override_present:
            return "analyst"
        return "generated" if generated_present else None

    return {
        "thesis": thesis,
        "highlights": highlights,
        "risks": risks,
        "verdict": rec["verdict"] if rec else None,
        "tone": rec["tone"] if rec else None,
        # Saved sections the tab flags, with the tab's words: an export never
        # prints an earlier draft as if it were this run's.
        "flags": {name: note for name, note in flags.items() if note},
        "source": {
            "thesis": src(thesis_override is not None, bool(rec and rec["thesis"])),
            "highlights": src(bool(highlights_override), bool(rec and rec["highlights"])),
            "risks": src(bool(risks_override), bool(rec and rec["risks"])),
        },
    }


def narrative_for(model: dict[str, Any], deal: dict[str, Any] | None = None) -> dict[str, Any]:
    """What a builder prints: the payload's ``memo_narrative`` when the live
    loader wrote one, else the generated narrative off the payload's own
    figures (no overrides are known on this path)."""
    narrative = model.get("memo_narrative")
    if isinstance(narrative, dict):
        return narrative
    return effective_narrative(model, None, deal)


__all__ = [
    "DEAL_METRICS_KEYS",
    "IN_PLACE_SOURCE",
    "NARRATIVE_EMPTY_DETAIL",
    "build_recommendation",
    "effective_narrative",
    "extract_metrics",
    "fmt_currency",
    "fmt_pct",
    "indefinite_article",
    "irr_value",
    "js_number_str",
    "narrative_for",
    "target_checks",
    "to_fixed",
    "with_article",
]
