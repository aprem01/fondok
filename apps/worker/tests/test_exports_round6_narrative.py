"""QA round 6 (Sam, 2026-12) — the memo PDF and IC deck carry the IC Memo
tab's narrative, and say why when they cannot.

What Sam saw on the live build and what each test pins:

* memo PDF: "•—" under Investment Highlights / Key Risks, no Investment
  Thesis, no critical diligence items — because the exporters read memo
  sections (``key_insights`` / ``risk_assessment``) nothing live writes, while
  the web drafts the narrative in-browser (``buildRecommendation``);
* deck slide 2 "•—"; slide 7 "Risk Profile: not available: no risk
  assessment section on the memo"; slide 6 titled "3-Scenario Analysis" over
  one Base card; slide 3 printed the SUBJECT's T-12 as the submarket's; the
  readiness footer sat on slide 2 only; no entry cap / in-place cap in the deck;
* PDF exit-year rows split across pages; "Documents reviewed" listed 6 of 21.

Every expected string below is computed from the Kimpton FIXTURE's own
figures (``tests/fixtures/kimpton_export_payload.py``: $36.4M price, 132 keys,
23.48% levered IRR, 2.12x, 1.57x DSCR, $5,308,245 Year-1 NOI, $4.18M T-12
NOI, 77.5% / $298 Year-1 topline, 76.2% / $385 T-12, 5.0% revenue CAGR,
$5.28M renovation) through the SAME formatter the web uses (``fmt_currency`` /
``fmt_pct`` ports; parity against the TS is ``test_memo_narrative_parity``).
The fixture is NOT the parity fixture's deal, so the strings are pinned here
rather than copied from that JSON.

Hermetic: no DB, no LLM, no WeasyPrint (the memo is checked as HTML).
"""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

import pytest
from fondok_schemas.reasons import REFUSAL_GLYPH

from app.export.cap_tiles import (
    IN_PLACE_CAP_DEFINITION,
    IN_PLACE_CAP_LABEL,
    entry_cap_definition,
)
from app.export.diligence_rows import (
    MISMATCH_IMPACT,
    diligence_rows_from_payload,
    diligence_summary,
    open_critical_count,
)
from app.export.labels import ENTRY_NOI_BASIS_STAMP, entry_cap_label
from app.export.live_payload import (
    COMP_SET_NO_SOURCE_DETAIL,
    COMP_SET_PAIR_KEY,
    COMP_SET_T12_ADR_KEY,
    COMP_SET_T12_OCC_KEY,
    COMP_SET_T12_REVPAR_KEY,
    SUBJECT_T12_BASIS_KEY,
    SUBJECT_T12_OCC_KEY,
    _build_investment,
    _comp_set_rows,
)
from app.export.memo_narrative import (
    NARRATIVE_EMPTY_DETAIL,
    NO_PRICE_NA,
    effective_narrative,
    extract_metrics,
    narrative_for,
)
from app.export.memo_pdf import (
    DILIGENCE_NONE,
    DILIGENCE_TITLE,
    _render_html,
    _strip_highlights_block,
)
from app.export.presentation import (
    SCENARIO_BASE_ONLY_SUBTITLE,
    SCENARIO_NONE_SUBTITLE,
    build_pptx,
    readiness_footer_line,
    scenario_subtitle,
)
from app.export.refusals import NOT_AVAILABLE_PREFIX
from tests.fixtures.kimpton_export_payload import (
    kimpton_deal,
    kimpton_memo,
    kimpton_model,
)

# ───────────────────── the fixture's own narrative ──────────────────────
# Computed by hand from the fixture figures (see module docstring); any drift
# here is a formatter or metrics-mapping regression, not a fixture edit.
THESIS = (
    "At a $36.4M basis ($276K/key), the deal underwrites to a 23.5% levered IRR and a "
    "2.12x equity multiple over a 5-year hold, entering on a 14.6% entry cap against "
    "$5.3M of Year-1 NOI. No return target is set on the Investment Profile, so the model "
    "gives the figures without a verdict."
)
HIGHLIGHTS = [
    "Entry basis of $276K/key ($36.4M total).",
    "Year-1 DSCR of 1.57x covers debt service with a 57% cushion.",
    "Year 1 RevPAR of $231 at 78% occupancy ($298 ADR).",
    "In-place (T-12) occupancy of 76% at $385 ADR, per the T-12 P&L.",
    "Year-1 debt yield of 19.9% on the loan.",
]
RISKS = [
    "Business plan requires $5.3M of renovation — execution, timing, and displacement risk to the ramp.",
    "Pro forma assumes a 5.0% revenue CAGR — a softer demand environment compresses returns.",
    "Exit value depends on cap-rate assumptions at sale; cap-rate expansion would compress the equity multiple.",
]

ANALYST_HIGHLIGHTS = [
    {"t": "Analyst: brand conversion closes the 4-point RGI gap by Year 3.", "ai": False},
    {"t": "Analyst: $5.3M PIP is fully funded at close.", "ai": False},
]


def _empty_cache_memo() -> dict[str, Any]:
    """What the live memo cache holds on a deal whose memo engine never wrote
    the narrative sections — header and appendix, no sections at all."""
    memo = kimpton_memo()
    memo["sections"] = []
    return memo


def _html(memo: dict[str, Any], model: dict[str, Any]) -> str:
    return _render_html(memo, model)


def _list_items(html: str, css_class: str) -> list[str]:
    block = re.search(rf'<div class="col {css_class}">.*?<ul>(.*?)</ul>', html, re.S)
    assert block, f"no .col.{css_class} list in the memo HTML"
    return [_unescape(t) for t in re.findall(r"<li>(.*?)</li>", block.group(1), re.S)]


def _unescape(s: str) -> str:
    import html as _h

    return _h.unescape(s)


def _escape(s: str) -> str:
    import html as _h

    return _h.escape(s)


def _slides(path: Path) -> list[Any]:
    from pptx import Presentation

    return list(Presentation(str(path)).slides)


def _slide_text(slide: Any) -> str:
    return "\n".join(sh.text_frame.text for sh in slide.shapes if sh.has_text_frame)


def _bullets(slide: Any) -> list[str]:
    """Every bullet paragraph on the slide, in order, minus the bullet glyph."""
    out: list[str] = []
    for sh in slide.shapes:
        if not sh.has_text_frame:
            continue
        for p in sh.text_frame.paragraphs:
            if p.text.startswith("•  "):
                out.append(p.text[3:])
    return out


# ═══════════════ metrics → narrative off the fixture payload ═══════════════


def test_fixture_metrics_map_from_the_payload_blocks() -> None:
    m = extract_metrics(kimpton_model(), kimpton_deal())
    assert m["hasModel"] is True
    assert m["purchasePrice"] == 36_400_000
    assert m["pricePerKey"] == 275_758
    assert m["keys"] == 132
    assert m["noi"] == 5_308_245
    assert m["entryNoi"] == 5_308_245
    assert m["entryBasis"] == "held_index"
    assert m["capOnRunRate"] is False  # entry NOI == Year-1 NOI: nothing was normalized
    assert m["capRate"] == pytest.approx(5_308_245 / 36_400_000)
    assert m["inPlaceCap"] == pytest.approx(4_180_000 / 36_400_000)
    assert m["t12Ebitda"] == 4_180_000
    assert m["leveredIrr"] == 0.2348
    assert m["equityMultiple"] == 2.12
    assert m["dscr"] == 1.57
    assert m["debtYield"] == 0.1986
    assert m["revpar"] == pytest.approx(11_120_000 / (132 * 365))
    assert m["occupancy"] == 0.775
    assert m["t12Occupancy"] == 0.762 and m["t12Adr"] == 385.0
    assert m["revenueCagr"] == 0.05
    assert m["renovation"] == 5_280_000


def test_closed_no_price_hotel_prints_the_run_rate_basis_from_the_stamp() -> None:
    """Review pass 3 (F22): closed at purchase, a stamped entry NOI equal to the
    projected Year 1, no purchase price. The payload writes only
    ``entry_cap_no_price`` — a key an open hotel writes too — so the memo
    inferred "open" and, with |entry NOI - Year-1 NOI| = 0, dropped the
    run-rate basis note the tab prints. ``_build_investment`` now stamps
    ``closed_at_entry`` and ``extract_metrics`` reads it. The web side is pinned
    in ``__tests__/closedAtEntryNoPrice.test.ts`` and the narrative parity case
    ``closed_no_price_entry_noi_equals_year1_run_rate_note``."""
    inv = _build_investment({}, 120, 2_000_000.0, True, 2_000_000.0, run_rate_basis=ENTRY_NOI_BASIS_STAMP)
    assert inv["closed_at_entry"] is True
    assert inv["entry_cap_no_price"] is True
    assert "entry_cap_rate_run_rate" not in inv and "entry_cap_not_yet_open" not in inv
    m = extract_metrics({"investment_engine": inv, "keys": 120}, None)
    assert m["entryBasis"] == "held_index"
    assert m["capOnRunRate"] is True
    assert m["capNa"] == NO_PRICE_NA
    assert m["capRate"] is None and m["purchasePrice"] is None
    # An open hotel with the same figures: closure is stamped false, nothing normalized.
    open_inv = _build_investment({}, 120, 2_000_000.0, False, 2_000_000.0, run_rate_basis=ENTRY_NOI_BASIS_STAMP)
    assert open_inv["closed_at_entry"] is False
    assert extract_metrics({"investment_engine": open_inv, "keys": 120}, None)["capOnRunRate"] is False
    # A payload from before the stamp keeps the old inference, which cannot see this case.
    legacy = {k: v for k, v in inv.items() if k != "closed_at_entry"}
    assert extract_metrics({"investment_engine": legacy, "keys": 120}, None)["capOnRunRate"] is False


def test_fixture_narrative_is_drafted_from_its_own_figures() -> None:
    n = effective_narrative(kimpton_model(), None, kimpton_deal())
    assert n["thesis"] == THESIS
    assert n["highlights"] == HIGHLIGHTS
    assert n["risks"] == RISKS
    # FON-138: the fixture deal sets no return target, so there is no verdict.
    assert n["verdict"] is None and n["tone"] == "neutral"
    assert n["source"] == {"thesis": "generated", "highlights": "generated", "risks": "generated"}


def test_fon138_the_deals_own_targets_decide_the_verdict() -> None:
    met = effective_narrative(kimpton_model(), None, {**kimpton_deal(), "target_irr": 0.2, "target_moic": 2.0})
    assert met["verdict"] == "Proceed"
    assert met["thesis"].endswith("The deal meets its targets of a 20.0% levered IRR and a 2.00x equity multiple.")
    assert met["highlights"][:2] == [
        "Levered IRR of 23.5% meets the 20.0% target over a 5-year hold.",
        "Equity multiple of 2.12x meets the 2.00x target.",
    ]
    missed = effective_narrative(kimpton_model(), None, {**kimpton_deal(), "target_irr": 0.25})
    assert missed["verdict"] == "Do Not Proceed"
    assert missed["risks"][0] == "Levered IRR of 23.5% is below the 25.0% target."
    assert not any("Levered IRR" in h for h in missed["highlights"])


def test_fon130_the_in_place_sentence_quotes_the_payloads_trailing_twelve() -> None:
    model = kimpton_model()
    model["trailing_12"] = {"occupancy": 0.829, "adr": 233.4, "basis": "str_ttm"}
    n = effective_narrative(model, None, kimpton_deal())
    assert "In-place (T-12) occupancy of 83% at $233 ADR, per the STR TTM." in n["highlights"]
    # A line that states one figure only is not a pair: the P&L's, by name.
    model["trailing_12"] = {"occupancy": 0.829, "adr": None, "basis": "str_ttm"}
    assert effective_narrative(model, None, kimpton_deal())["highlights"] == HIGHLIGHTS


def test_analyst_override_wins_per_section_and_is_labelled() -> None:
    n = effective_narrative(
        kimpton_model(), {"memo_highlights": ANALYST_HIGHLIGHTS, "memo_thesis": "  "}, kimpton_deal()
    )
    assert n["highlights"] == [h["t"] for h in ANALYST_HIGHLIGHTS]
    assert n["thesis"] == THESIS  # a blank override is no override
    assert n["risks"] == RISKS
    assert n["source"] == {"thesis": "generated", "highlights": "analyst", "risks": "generated"}


def test_no_model_no_override_is_empty_not_invented() -> None:
    n = effective_narrative({}, None, {"name": "Nameless"})
    assert n == {
        "thesis": "",
        "highlights": [],
        "risks": [],
        "verdict": None,
        "tone": None,
        "flags": {},
        "source": {"thesis": None, "highlights": None, "risks": None},
    }


def test_narrative_for_prefers_the_payloads_memo_narrative() -> None:
    model = kimpton_model()
    model["memo_narrative"] = {"thesis": "T", "highlights": ["H"], "risks": ["R"]}
    assert narrative_for(model) == model["memo_narrative"]
    del model["memo_narrative"]
    assert narrative_for(model)["highlights"] == HIGHLIGHTS


# ═══════════════════════════ memo PDF (as HTML) ════════════════════════════


def test_pdf_from_an_empty_memo_cache_prints_the_drafted_narrative() -> None:
    """Sam's memo: "•—" under both lists and no thesis. With NO memo sections
    and NO overrides, the PDF carries the full drafted lists and thesis."""
    html = _html(_empty_cache_memo(), kimpton_model())
    assert _list_items(html, "highlights") == HIGHLIGHTS  # all of them, not [:4]
    assert _list_items(html, "risks") == RISKS
    assert _unescape(html).count(THESIS) == 1
    assert f"<li>{REFUSAL_GLYPH}</li>" not in html
    assert "no key insights" not in html and "no risk assessment" not in html


def _diligence_table_rows(html: str) -> list[tuple[str, str, str, str]]:
    table = re.search(r'<table class="mini diligence">(.*?)</table>', html, re.S)
    assert table, "no diligence table in the memo HTML"
    cells = re.findall(r"<tr><td>(.*?)</td><td>(.*?)</td><td>(.*?)</td><td>(.*?)</td></tr>", table.group(1), re.S)
    return [tuple(_unescape(c) for c in row) for row in cells]  # type: ignore[misc]


def test_pdf_diligence_section_prints_the_tabs_rows_in_the_tabs_order() -> None:
    """Review pass 1: the memo's rows are the IC Memo tab's — title, body +
    impact, status — from the Python port of the tab's rule, severity first
    then the larger |variance|, the top six, and the tab's own header count."""
    model = kimpton_model()
    html = _html(_empty_cache_memo(), model)
    assert f"<h2>{_escape(DILIGENCE_TITLE)}</h2>" in html
    expected = diligence_rows_from_payload(model["variance_flags"])
    assert len(expected) == min(6, len(model["variance_flags"]))
    rows = _diligence_table_rows(html)
    assert rows == [(e["severity"], e["title"], f"{e['body']}<br>{e['impact']}", e["status"]) for e in expected]
    severities = [r[0] for r in rows]
    assert severities == sorted(severities, key=lambda s: {"Critical": 0, "Minor": 1}[s])
    assert rows[0][:2] == ("Critical", "NOI — broker overstates the actual by 19.6%")
    # Review pass 4 (F29): the fixture's NOI row predates ``impact_basis``; the
    # adapter derives ``noi`` from the concept as the web does, so the PDF
    # prints the tab's estimated impact — not "NOI impact not estimated".
    assert rows[0][2].endswith("<br>Estimated NOI impact $1.0M · broker figure taken at face vs. the actual")
    assert all(r[3] == "Open" for r in rows)  # no analyst status recorded on the fixture
    # The fixture's Occupancy row (0.80 vs 0.762) prints percentages — the
    # tab's format rule, not a substring match — never "$0 against $0".
    # Review pass 5 (F33): the row id is the concept, resolved from the label
    # through ``concept_key`` as ``mapWorkerFlag`` resolves it.
    occupancy = next(e for e in expected if e["id"] == "occupancy")
    assert occupancy["body"] == "Occupancy: broker materials report 80.0% against 76.2% in the actuals statement."
    assert "$0 against $0" not in _unescape(html)
    # The heading count is the tab's: one CRITICAL flag on the fixture, Open.
    assert diligence_summary(open_critical_count(expected)) == "1 critical diligence item remains open"
    assert "<p class='cite'>1 critical diligence item remains open</p>" in html
    assert DILIGENCE_NONE not in html
    # Review pass 2 (F12): the fixture's two threshold-band rows (a value
    # against a band — no broker figure, no actual) state no direction: the
    # title is the label alone, the body the flag's own note. Re-read of the
    # VF-004 line the review quoted ("Insurance / Key — broker understates …").
    assert ("Minor", "Insurance / Key", "Acceptable for Miami Beach coastal exposure.<br>NOI impact not estimated", "Open") in rows
    assert ("Minor", "Utilities / Key", "Validate against energy audit; PIP retrofit may yield 15-20% savings.<br>NOI impact not estimated", "Open") in rows
    assert not any("the actual" in r[1] for r in rows if r[1].startswith(("Insurance", "Utilities")))
    # F15: the section carries the tab's card title (Minor rows print too).
    assert "<h2>Diligence &amp; open items</h2>" in html
    assert "Critical diligence items" not in html


def test_pdf_diligence_section_is_honest_with_no_flags() -> None:
    model = kimpton_model()
    model["variance_flags"] = []
    html = _html(_empty_cache_memo(), model)
    assert f"<h2>{_escape(DILIGENCE_TITLE)}</h2>" in html
    assert DILIGENCE_NONE in html


def test_pdf_diligence_rows_follow_the_tab_on_percent_mismatch_market_and_status() -> None:
    """The review's failures, on live-shaped payload rows (the fields
    ``_variance_flags_from_out`` stamps): a percent-format flag prints
    percentages and points; a basis mismatch is "needs review", Minor, with
    no variance severity; a ``_vs_market`` flag says "above the market
    forecast"; the NOI impact is the tab's ``noi_impact_usd``; a resolved
    critical row carries its status + note and leaves the header count."""
    model = kimpton_model()
    model["variance_flags"] = [
        {
            "flag_id": "VF-001", "severity": "WARN", "metric": "GOP margin", "field": "gop_margin",
            "field_label": "GOP margin", "format": "percent", "concept": "gop_margin", "impact_basis": "other",
            "broker_value": 0.42, "t12_value": 0.38, "variance_abs": 0.04, "variance_pct": 0.10526315789473684,
            "broker_overstates": True, "noi_impact_usd": 0, "explanation": "GOP margin: broker vs actual.",
            "actual_source": "T-12.xlsx", "diligence_status": "Open",
        },
        {
            "flag_id": "VF-002", "severity": "INFO", "metric": "Occupancy", "field": "occupancy",
            "field_label": "Occupancy", "format": "percent", "concept": "occupancy", "impact_basis": "revenue",
            "broker_value": 83, "t12_value": 0.716, "variance_abs": 82.284, "variance_pct": 114.93,
            "broker_overstates": True, "noi_impact_usd": 0, "basis_mismatch": True,
            "explanation": "Occupancy: the broker figure (8300.0%) and the actual (71.6%) are not on the same basis — needs review.",
            "diligence_status": "Open",
        },
        {
            "flag_id": "VF-003", "severity": "WARN", "metric": "Broker ADR growth vs market",
            "field": "broker_adr_growth_vs_market", "field_label": "Broker ADR growth vs market",
            "format": "currency", "concept": "broker_adr_growth_vs_market", "impact_basis": "other",
            "broker_value": 0.06, "t12_value": 0.03, "variance_abs": 0.03, "variance_pct": 1.0,
            "broker_overstates": True, "noi_impact_usd": 0,
            "explanation": "Broker projects 6.0% Y1 ADR growth vs CBRE 3.0%", "diligence_status": "Open",
        },
        {
            "flag_id": "VF-004", "severity": "CRITICAL", "metric": "NOI", "field": "noi", "field_label": "NOI",
            "format": "currency", "concept": "noi", "impact_basis": "noi",
            "broker_value": 5_200_000, "t12_value": 4_181_000, "variance_abs": 1_019_000, "variance_pct": 0.2437,
            "broker_overstates": True, "noi_impact_usd": 1_019_000, "explanation": "NOI: broker vs actual.",
            "actual_source": "T-12.xlsx", "diligence_status": "Resolved", "diligence_note": "Tied to the T-12",
        },
    ]
    html = _html(_empty_cache_memo(), model)
    rows = _diligence_table_rows(html)
    assert rows == [
        (
            "Critical",
            "NOI — broker overstates the actual by 24.4%",
            "NOI: broker materials report $5.2M against $4.2M in T-12.xlsx.<br>"
            "Estimated NOI impact $1.0M · broker figure taken at face vs. the actual",
            "Resolved — Tied to the T-12",
        ),
        # Both WARN: GOP margin (|0.04|) sorts before ADR growth (|0.03|) on |variance_abs|.
        (
            "Minor",
            "GOP margin — broker overstates the actual by 4.0 pts",  # review pass 18: 42% - 38%
            "GOP margin: broker materials report 42.0% against 38.0% in T-12.xlsx.<br>NOI impact not estimated",
            "Open",
        ),
        (
            "Minor",
            "Broker ADR growth vs market — broker projects 100.0% above the market forecast",
            "Broker projects 6.0% Y1 ADR growth vs CBRE 3.0%<br>Market-forecast variance — NOI impact not estimated",
            "Open",
        ),
        (
            "Minor",
            "Occupancy — basis mismatch, needs review",
            "Occupancy: the broker figure (8300.0%) and the actual (71.6%) are not on the same basis — needs review."
            f"<br>{MISMATCH_IMPACT}",
            "Open",
        ),
    ]
    text = _unescape(html)
    assert "$0 against $0" not in text
    assert "overstates the actual by 11493.0%" not in text  # the mismatch is never graded
    # The only CRITICAL row is resolved → the tab's header says so.
    assert "<p class='cite'>All critical diligence items resolved</p>" in html
    assert "critical diligence item" not in text.replace("All critical diligence items resolved", "")


def test_pdf_analyst_highlights_override_replaces_the_drafted_list() -> None:
    model = kimpton_model()
    model["memo_narrative"] = effective_narrative(model, {"memo_highlights": ANALYST_HIGHLIGHTS}, kimpton_deal())
    html = _html(_empty_cache_memo(), model)
    assert _list_items(html, "highlights") == [h["t"] for h in ANALYST_HIGHLIGHTS]
    assert HIGHLIGHTS[0] not in _unescape(html)
    assert _list_items(html, "risks") == RISKS


def test_pdf_highlights_print_once_when_the_override_layer_appended_them() -> None:
    """``apply_memo_overrides`` appends "Key highlights:\\n• …" to the thesis
    body; the memo prints the list in its own column, never twice."""
    model = kimpton_model()
    model["memo_narrative"] = effective_narrative(model, {"memo_highlights": ANALYST_HIGHLIGHTS}, kimpton_deal())
    memo = kimpton_memo()
    for s in memo["sections"]:
        if s["section_id"] == "investment_thesis":
            s["body"] += "\n\nKey highlights:\n" + "\n".join(f"• {h['t']}" for h in ANALYST_HIGHLIGHTS)
    text = _unescape(_html(memo, model))
    for h in ANALYST_HIGHLIGHTS:
        assert text.count(h["t"]) == 1
    assert "Key highlights:" not in text


def test_pdf_thesis_falls_back_to_the_memo_section_with_no_drafted_thesis() -> None:
    """A bare payload (no engines) has nothing to draft from: the analyst's
    thesis section stands in, minus the appended highlights block."""
    memo = kimpton_memo()
    body = next(s for s in memo["sections"] if s["section_id"] == "investment_thesis")["body"]
    for s in memo["sections"]:
        if s["section_id"] == "investment_thesis":
            s["body"] = body + "\n\nKey highlights:\n• one\n• two"
    html = _unescape(_html(memo, {"keys": 132}))
    assert body in html
    assert "Key highlights:" not in html
    assert f"{NOT_AVAILABLE_PREFIX}: {NARRATIVE_EMPTY_DETAIL}" in html  # the lists say why they are empty


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("Thesis.", "Thesis."),
        ("Thesis.\n\nKey highlights:\n• a\n• b", "Thesis."),
        ("Key highlights:\n• a", ""),
        ("", ""),
    ],
)
def test_strip_highlights_block(body: str, expected: str) -> None:
    assert _strip_highlights_block(body) == expected


def test_pdf_lists_every_document_reviewed() -> None:
    docs = [f"Doc_{i:02d}.pdf" for i in range(19)] + ["STR_Trend_Report_2025.pdf", "CoStar_Submarket_Report.pdf"]
    assert len(docs) == 21
    memo = _empty_cache_memo()
    memo["appendix"]["documents_reviewed"] = docs
    html = _html(memo, kimpton_model())
    for d in docs:
        assert d in html


def test_pdf_css_keeps_mini_table_rows_on_one_page() -> None:
    html = _html(_empty_cache_memo(), kimpton_model())
    assert "table.mini tr { break-inside: avoid; page-break-inside: avoid; }" in html
    assert "table.mini thead { display: table-header-group; }" in html


# ════════════════════════════════ IC deck ═════════════════════════════════


@pytest.fixture(scope="module")
def deck_slides(tmp_path_factory: pytest.TempPathFactory) -> list[Any]:
    path = tmp_path_factory.mktemp("deck") / "kimpton.pptx"
    return _slides(build_pptx(kimpton_deal(), kimpton_model(), _empty_cache_memo(), path))


def test_deck_has_eight_slides(deck_slides: list[Any]) -> None:
    assert len(deck_slides) == 8


def test_deck_slide_2_carries_the_thesis_and_the_highlights(deck_slides: list[Any]) -> None:
    s2 = _slide_text(deck_slides[1])
    assert "INVESTMENT THESIS" in s2 and THESIS in s2
    assert "INVESTMENT HIGHLIGHTS" in s2
    assert _bullets(deck_slides[1]) == HIGHLIGHTS
    assert f"•  {REFUSAL_GLYPH}" not in s2  # Sam's "•—"


def test_deck_slide_7_prints_key_risks_with_the_sensitivity_grid(deck_slides: list[Any]) -> None:
    s7 = _slide_text(deck_slides[6])
    assert "Key Risks" in s7
    assert _bullets(deck_slides[6]) == RISKS
    assert "Risk Profile" not in s7 and "no risk assessment section" not in s7
    assert "Sensitivity" in s7 or "IRR" in s7  # the grid (or its honest absence) is still there


def test_deck_readiness_footer_is_on_every_slide(deck_slides: list[Any]) -> None:
    footer = readiness_footer_line(_empty_cache_memo())
    assert footer == "Readiness: Model run · extraction 87%   ·   Engines: 6"
    for i, slide in enumerate(deck_slides):
        assert footer in _slide_text(slide), f"slide {i + 1} has no readiness footer"


def test_deck_slide_6_cap_tiles_match_the_memo_tiles(deck_slides: list[Any]) -> None:
    inv = kimpton_model()["investment_engine"]
    s6 = _slide_text(deck_slides[5])
    assert entry_cap_label(inv) in s6 and "14.6%" in s6 and "Entry NOI $5.3M" in s6
    assert IN_PLACE_CAP_LABEL in s6 and "11.5%" in s6 and "T-12 NOI $4.2M" in s6
    assert "Levered IRR" in s6 and "23.5%" in s6
    notes = deck_slides[5].notes_slide.notes_text_frame.text
    assert entry_cap_label(inv) in notes and IN_PLACE_CAP_LABEL in notes


def test_deck_slide_6_title_states_how_many_scenarios_have_runs(deck_slides: list[Any]) -> None:
    s6 = _slide_text(deck_slides[5])
    assert "SCENARIO ANALYSIS" in s6
    assert "3 scenarios with completed runs" in s6
    assert "3-Scenario Analysis" not in s6


def test_deck_slide_6_base_only_names_the_saved_scenarios_not_run(tmp_path: Path) -> None:
    """Sam's live deck: "3-Scenario Analysis" over one Base card."""
    model = kimpton_model()
    model["scenario_outputs"] = [sc for sc in model["scenario_outputs"] if sc.get("base")]
    model["scenarios_not_run"] = ["Downside", "Upside"]
    slides = _slides(build_pptx(kimpton_deal(), model, _empty_cache_memo(), tmp_path / "base.pptx"))
    s6 = _slide_text(slides[5])
    assert "SCENARIO ANALYSIS" in s6
    assert "Base case only — saved scenarios not yet run: Downside, Upside" in s6
    assert "3 scenarios" not in s6


@pytest.mark.parametrize(
    ("scenarios", "not_run", "expected"),
    [
        ([], None, SCENARIO_NONE_SUBTITLE),
        ([{"name": "Base Case", "base": True}], None, SCENARIO_BASE_ONLY_SUBTITLE),
        ([{"name": "Base Case", "base": True}], ["Downside"], "Base case only — saved scenarios not yet run: Downside"),
        ([{"name": "Base Case", "base": True}, {"name": "Upside"}], None, "2 scenarios with completed runs"),
        # Review pass 4 (F28): one non-base card reads in the singular.
        ([{"name": "Upside"}], None, "1 scenario with a completed run"),
        ([{"name": "Upside"}], ["Downside"], "1 scenario with a completed run — not yet run: Downside"),
        (
            [{"name": "Base Case", "base": True}, {"name": "Upside"}],
            ["Downside", ""],
            "2 scenarios with completed runs — not yet run: Downside",
        ),
    ],
)
def test_scenario_subtitle_never_claims_a_count_the_cards_do_not_show(scenarios, not_run, expected) -> None:
    assert scenario_subtitle(scenarios, not_run) == expected


def test_deck_slide_2_analyst_highlights_override_wins(tmp_path: Path) -> None:
    model = kimpton_model()
    model["memo_narrative"] = effective_narrative(model, {"memo_highlights": ANALYST_HIGHLIGHTS}, kimpton_deal())
    slides = _slides(build_pptx(kimpton_deal(), model, _empty_cache_memo(), tmp_path / "ovr.pptx"))
    assert _bullets(slides[1]) == [h["t"] for h in ANALYST_HIGHLIGHTS]
    assert HIGHLIGHTS[0] not in _slide_text(slides[1])


def test_deck_says_why_when_there_is_no_narrative_at_all(tmp_path: Path) -> None:
    model = kimpton_model()
    model["memo_narrative"] = effective_narrative({}, None, None)  # bare payload, no overrides
    slides = _slides(build_pptx(kimpton_deal(), model, _empty_cache_memo(), tmp_path / "none.pptx"))
    why = f"{NOT_AVAILABLE_PREFIX}: {NARRATIVE_EMPTY_DETAIL}"
    assert why in _slide_text(slides[1])
    assert why in _slide_text(slides[6])
    assert f"•  {REFUSAL_GLYPH}" not in _slide_text(slides[1])


# ─────────────── slide 3: comp set vs subject, each labelled ───────────────


def test_deck_slide_3_prints_the_comp_set_t12_then_the_subject_t12(deck_slides: list[Any]) -> None:
    """Sam: "Submarket KPIs" showed the subject's 82.9% / $233 as if it were
    the market's. The comp set (75.5% / $212 / $160) comes first under its own
    label; the subject's pair is labelled as the subject's, with its basis."""
    s3 = _slide_text(deck_slides[2])
    assert "Submarket KPIs" in s3
    for key, val in [
        (COMP_SET_T12_OCC_KEY, "75.5%"),
        (COMP_SET_T12_ADR_KEY, "$212"),
        (COMP_SET_T12_REVPAR_KEY, "$160"),
        (SUBJECT_T12_OCC_KEY, "82.9%"),
        (SUBJECT_T12_BASIS_KEY, "STR TTM (stated line)"),
        ("RGI (RevPAR index)", "120.9"),
    ]:
        assert key in s3 and val in s3, (key, val)
    assert s3.index(COMP_SET_T12_OCC_KEY) < s3.index(SUBJECT_T12_OCC_KEY)


def test_comp_set_rows_refuse_with_a_reason_when_no_blend_is_stated() -> None:
    kpis: dict[str, Any] = {}
    _comp_set_rows(kpis, None)
    assert kpis == {COMP_SET_PAIR_KEY: f"{NOT_AVAILABLE_PREFIX}: {COMP_SET_NO_SOURCE_DETAIL}"}
    assert COMP_SET_T12_OCC_KEY not in kpis


def test_deck_slide_3_prints_the_comp_set_refusal_not_a_bare_dash(tmp_path: Path) -> None:
    model = kimpton_model()
    kpis: dict[str, Any] = {"Submarket": "Miami Beach / South Beach, FL"}
    _comp_set_rows(kpis, None)
    kpis[SUBJECT_T12_OCC_KEY] = "82.9%"
    model["market"] = {"kpis": kpis}
    slides = _slides(build_pptx(kimpton_deal(), model, _empty_cache_memo(), tmp_path / "nocomp.pptx"))
    s3 = _slide_text(slides[2])
    assert COMP_SET_PAIR_KEY in s3
    assert COMP_SET_NO_SOURCE_DETAIL in s3 or COMP_SET_NO_SOURCE_DETAIL in slides[2].notes_slide.notes_text_frame.text
    assert "82.9%" in s3  # the subject's line still prints, as the subject's


# ───────────────────────── memo PDF cap tiles unchanged ─────────────────────


def test_pdf_and_deck_cap_tiles_share_one_label_and_definition() -> None:
    """One helper (``cap_tiles``) behind both surfaces: the same label, the
    same definition and refusal words; each prints at its own precision (the
    memo's 2-decimal tile is unchanged — byte-identical to the pre-round-6 memo)."""
    inv = kimpton_model()["investment_engine"]
    html = _unescape(_html(_empty_cache_memo(), kimpton_model()))
    assert entry_cap_label(inv) in html and IN_PLACE_CAP_LABEL in html
    assert entry_cap_definition(inv) in html and IN_PLACE_CAP_DEFINITION in html
    assert "14.58%" in html and "Entry NOI $5.31M" in html
    assert "11.48%" in html and "T-12 NOI $4.18M" in html


def test_fixture_copy_is_not_mutated_by_a_build(tmp_path: Path) -> None:
    model = kimpton_model()
    before = copy.deepcopy(model)
    build_pptx(kimpton_deal(), model, _empty_cache_memo(), tmp_path / "m.pptx")
    _html(_empty_cache_memo(), model)
    assert model == before


def _flagged_model() -> dict[str, Any]:
    """An unedited draft saved under the old rules, on a deal that now carries a target."""
    model = kimpton_model()
    model["memo_narrative"] = effective_narrative(
        model,
        {
            "memo_thesis": "Returns clear our institutional hurdles.", "memo_thesis_run_id": "run-1",
            "memo_risks": [{"t": "Old risk", "ai": True}], "memo_risks_run_id": "run-1|rules:2|targets:0.08/",
            "memo_highlights": [{"t": "Old highlight", "ai": True}],
        },
        {**kimpton_deal(), "target_irr": 0.08},
        run_ids=["run-1", "run-1", None],
    )
    return model


def test_an_earlier_draft_is_flagged_in_the_exports_like_the_tab(tmp_path: Path) -> None:
    from app.export.memo_narrative import FRESHNESS_STALE, FRESHNESS_UNKNOWN

    model = _flagged_model()
    # The risks were drafted under this run, these rules and this target.
    assert model["memo_narrative"]["flags"] == {
        "thesis": f"Earlier draft: {FRESHNESS_STALE}", "highlights": f"Run not recorded: {FRESHNESS_UNKNOWN}",
    }
    html_text = _html(kimpton_memo(), model)
    assert html_text.count("class='draft-flag'") == 2
    assert f"Earlier draft: {FRESHNESS_STALE}." in html_text
    build_pptx(kimpton_deal(), model, kimpton_memo(), tmp_path / "x.pptx")
    from pptx import Presentation

    text = "\n".join(
        sh.text_frame.text for s in Presentation(str(tmp_path / "x.pptx")).slides for sh in s.shapes if sh.has_text_frame
    )
    assert f"INVESTMENT THESIS · Earlier draft: {FRESHNESS_STALE}" in text
    assert f"INVESTMENT HIGHLIGHTS · Run not recorded: {FRESHNESS_UNKNOWN}" in text
    # Nothing saved: nothing to flag.
    assert effective_narrative(kimpton_model(), None, kimpton_deal())["flags"] == {}


def test_the_draft_signature_and_its_words_are_the_tabs() -> None:
    """The stamp is written by the tab and read here, so both spell it the same way."""
    from app.export.memo_narrative import DRAFT_RULES, FRESHNESS_STALE, FRESHNESS_UNKNOWN, draft_signature

    tab = (Path(__file__).parents[2] / "web/src/components/project/ICMemoTab.tsx").read_text()
    assert f"const DRAFT_RULES = '{DRAFT_RULES}';" in tab
    assert f"stale: '{FRESHNESS_STALE}'," in tab and f"unknown: '{FRESHNESS_UNKNOWN}'," in tab
    assert "stale: 'Earlier draft'," in tab and "unknown: 'Run not recorded'," in tab
    assert draft_signature(["b", "a", "b"], 0.15, None) == "a|b|rules:2|targets:0.15/"
    assert draft_signature(["a"], None, 2.0) == "a|rules:2|targets:/2"
    assert draft_signature(["a"], None, None) == "a|rules:2"
    assert draft_signature([None, " "], 0.15, 2.0) is None
