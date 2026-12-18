# ruff: noqa: RUF001
"""IC presentation deck builder (PowerPoint .pptx).

8 slides following an institutional-investor template:
  1. Title
  2. Executive Summary
  3. Property & Market Overview
  4. Operating Performance
  5. Sources & Uses + Capital Stack
  6. Returns Summary (incl. the entry / in-place cap tiles) + scenario cards
  7. Key Risks + Sensitivities
  8. Recommendation

QA round 6 (Sam): slide 2 and slide 7 print the IC Memo tab's effective
narrative (``model["memo_narrative"]`` — the analyst's override per section,
else the recommendation drafted from the engine figures); slide 6 names how
many scenarios have runs instead of "3-Scenario"; the two cap tiles are the
memo's (``cap_tiles``); every slide carries the readiness footer.

No-fake-data contract (go-live rule 1): every figure on a slide comes off the
payload. A missing value renders as the refusal glyph (dense tables) or as
``not available: <reason>`` (headline cells / notes) — never a default, a
sample value or a synthesized grid. The sensitivity heat-map is the persisted
``sensitivity`` engine output (``model["sensitivity_engine"]``) or a sentence
saying why there is none.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fondok_schemas.reasons import ReasonCode
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN
from pptx.slide import Slide
from pptx.util import Inches, Pt

from .cap_tiles import IN_PLACE_CAP_DEFINITION as _IN_PLACE_CAP_DEFINITION
from .cap_tiles import (
    IN_PLACE_CAP_LABEL,
    cap_disclosures,
    entry_cap_cell,
    entry_cap_definition,
    entry_noi_behind,
    in_place_cap_cell,
    t12_noi_behind,
)
from .labels import entry_cap_label
from .memo_narrative import NARRATIVE_EMPTY_DETAIL, narrative_for
from .readiness import readiness_footer
from .refusals import (
    collect_refusals,
    fmt_int,
    fmt_mult,
    fmt_pct,
    fmt_usd,
    fmt_usd_m,
    refuse,
    unavailable,
)

logger = logging.getLogger(__name__)

# ─────────────────────────── palette ───────────────────────────
SLATE = RGBColor(0x1F, 0x29, 0x37)
AMBER = RGBColor(0xF5, 0x9E, 0x0B)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
INK = RGBColor(0x11, 0x18, 0x27)
INK_500 = RGBColor(0x6B, 0x72, 0x80)
INK_300 = RGBColor(0xD1, 0xD5, 0xDB)
GRAY_50 = RGBColor(0xF9, 0xFA, 0xFB)
GRAY_100 = RGBColor(0xF3, 0xF4, 0xF6)
GREEN_50 = RGBColor(0xEC, 0xFD, 0xF5)
GREEN_500 = RGBColor(0x10, 0xB9, 0x81)
AMBER_50 = RGBColor(0xFF, 0xFB, 0xEB)
RED_50 = RGBColor(0xFE, 0xE2, 0xE2)


# Formatters are the shared refusal-aware ones in :mod:`app.export.refusals`,
# bound to the deck's precision (1 dp percentages, $x.xM).


def _fmt_usd(v: float | int | None, concept: str | None = None) -> str:
    return fmt_usd(v, concept=concept)


def _fmt_usd_m(v: float | int | None, concept: str | None = None) -> str:
    return fmt_usd_m(v, decimals=1, concept=concept)


def _fmt_pct(v: float | None, concept: str | None = None) -> str:
    return fmt_pct(v, decimals=1, concept=concept)


def _fmt_mult(v: float | None, concept: str | None = None) -> str:
    return fmt_mult(v, concept=concept)


def _fmt_int(v: float | int | None, concept: str | None = None) -> str:
    return fmt_int(v, concept=concept)


def _fmt_thousands(v: float | int | None, concept: str | None = None) -> str:
    """Proforma cell (already in USD thousands)."""
    if v is None:
        return refuse(ReasonCode.NO_SOURCE, "year not projected on the proforma", concept)
    try:
        return f"{float(v):,.0f}"
    except (TypeError, ValueError):
        return refuse(ReasonCode.NO_SOURCE, f"value {v!r} is not a number", concept)


# ─────────────────────────── shared chrome ───────────────────────────


def _add_top_ribbon(slide: Slide, title: str, subtitle: str = "") -> None:
    """Slate ribbon at the top with brand-amber accent stripe."""
    # Ribbon background
    ribbon = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE, Inches(0), Inches(0), Inches(13.33), Inches(0.85)
    )
    ribbon.fill.solid()
    ribbon.fill.fore_color.rgb = SLATE
    ribbon.line.fill.background()

    # Amber stripe at bottom edge of ribbon
    stripe = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE, Inches(0), Inches(0.82), Inches(13.33), Inches(0.05)
    )
    stripe.fill.solid()
    stripe.fill.fore_color.rgb = AMBER
    stripe.line.fill.background()

    # Title
    tb = slide.shapes.add_textbox(Inches(0.35), Inches(0.10), Inches(11), Inches(0.8))
    tf = tb.text_frame
    tf.margin_top = Pt(0)
    tf.margin_bottom = Pt(0)
    p = tf.paragraphs[0]
    r = p.add_run()
    r.text = title
    r.font.size = Pt(20)
    r.font.bold = True
    r.font.color.rgb = WHITE
    if subtitle:
        p2 = tf.add_paragraph()
        r2 = p2.add_run()
        r2.text = subtitle
        r2.font.size = Pt(10)
        r2.font.color.rgb = INK_300

    # Brand mark — top right
    brand = slide.shapes.add_textbox(Inches(11.0), Inches(0.25), Inches(2.1), Inches(0.4))
    p = brand.text_frame.paragraphs[0]
    p.alignment = PP_ALIGN.RIGHT
    r = p.add_run()
    r.text = "FONDOK"
    r.font.size = Pt(10)
    r.font.bold = True
    r.font.color.rgb = AMBER


def _add_textbox(
    slide: Slide,
    x: float,
    y: float,
    w: float,
    h: float,
    text: str,
    font_size: int = 11,
    bold: bool = False,
    color: RGBColor = INK,
    align: int = PP_ALIGN.LEFT,
) -> None:
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_top = Pt(0)
    tf.margin_left = Pt(0)
    p = tf.paragraphs[0]
    p.alignment = align
    r = p.add_run()
    r.text = text
    r.font.size = Pt(font_size)
    r.font.bold = bold
    r.font.color.rgb = color


def _add_bullet_list(
    slide: Slide,
    x: float,
    y: float,
    w: float,
    h: float,
    items: list[str],
    font_size: int = 12,
) -> None:
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_top = Pt(0)
    for i, item in enumerate(items):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = Pt(6)
        r = p.add_run()
        r.text = "•  " + item
        r.font.size = Pt(font_size)
        r.font.color.rgb = INK


def _add_filled_box(
    slide: Slide,
    x: float,
    y: float,
    w: float,
    h: float,
    fill: RGBColor,
    line: RGBColor | None = None,
) -> None:
    box = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
    box.adjustments[0] = 0.04
    box.fill.solid()
    box.fill.fore_color.rgb = fill
    if line is None:
        box.line.fill.background()
    else:
        box.line.color.rgb = line
        box.line.width = Pt(0.75)


def _add_table(
    slide: Slide,
    x: float,
    y: float,
    w: float,
    h: float,
    header: list[str],
    rows: list[list[str]],
    bold_last_row: bool = False,
    bold_rows: set[int] | None = None,
) -> None:
    bold_rows = bold_rows or set()
    n_rows = len(rows) + 1
    n_cols = len(header)
    table_shape = slide.shapes.add_table(n_rows, n_cols, Inches(x), Inches(y), Inches(w), Inches(h))
    table = table_shape.table

    for j, h_text in enumerate(header):
        cell = table.cell(0, j)
        cell.text = ""
        cell.fill.solid()
        cell.fill.fore_color.rgb = SLATE
        p = cell.text_frame.paragraphs[0]
        r = p.add_run()
        r.text = h_text
        r.font.size = Pt(10)
        r.font.bold = True
        r.font.color.rgb = WHITE

    for i, row in enumerate(rows, start=1):
        for j, val in enumerate(row):
            cell = table.cell(i, j)
            cell.text = ""
            is_bold = (bold_last_row and i == len(rows)) or (i in bold_rows)
            if is_bold:
                cell.fill.solid()
                cell.fill.fore_color.rgb = GRAY_100
            else:
                cell.fill.solid()
                cell.fill.fore_color.rgb = WHITE if i % 2 else GRAY_50
            p = cell.text_frame.paragraphs[0]
            if j > 0:
                p.alignment = PP_ALIGN.RIGHT
            r = p.add_run()
            r.text = str(val)
            r.font.size = Pt(9)
            r.font.bold = is_bold
            r.font.color.rgb = INK


# ─────────────────────────── slide builders ───────────────────────────


def _slide_title(prs: Presentation, deal: dict[str, Any]) -> None:
    blank = prs.slide_layouts[6]
    slide = prs.slides.add_slide(blank)

    # Full-bleed slate background
    bg = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0), Inches(0), Inches(13.33), Inches(7.5))
    bg.fill.solid()
    bg.fill.fore_color.rgb = SLATE
    bg.line.fill.background()

    # Amber accent bar
    bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.6), Inches(2.4), Inches(0.18), Inches(2.6))
    bar.fill.solid()
    bar.fill.fore_color.rgb = AMBER
    bar.line.fill.background()

    # FONDOK wordmark
    _add_textbox(slide, 0.6, 0.6, 4, 0.5, "FONDOK", 14, True, AMBER)

    # Title block — the payload names the property or says it cannot.
    name = deal.get("name") or deal.get("subject_property") or unavailable(
        ReasonCode.NO_SOURCE, "no property name on the deal", "property_overview.name"
    )
    location = deal.get("city") or deal.get("location") or ""
    brand = deal.get("brand", "")
    keys = deal.get("keys", "")

    _add_textbox(slide, 1.0, 2.4, 11.5, 0.6, "INVESTMENT COMMITTEE MEMORANDUM", 12, True, AMBER)
    _add_textbox(slide, 1.0, 3.05, 11.5, 1.4, name, 40, True, WHITE)
    subtitle = location
    if brand:
        subtitle += f"   ·   {brand}"
    if keys:
        subtitle += f"   ·   {keys} Keys"
    _add_textbox(slide, 1.0, 4.5, 11.5, 0.5, subtitle, 16, False, INK_300)

    today = datetime.now(UTC).strftime("%B %d, %Y")
    _add_textbox(slide, 1.0, 6.6, 11.5, 0.4, f"Investment Committee Memo  ·  {today}", 11, False, INK_300)


def _draft_flag(narrative: dict[str, Any], section: str) -> str:
    """The tab's freshness flag beside a saved section's heading, or ``""``."""
    note = (narrative.get("flags") or {}).get(section)
    return f" · {note}" if note else ""


def _slide_exec_summary(prs: Presentation, memo: dict[str, Any], model: dict[str, Any]) -> None:
    """Slide 2 — the investment thesis and the highlights, as the IC Memo tab
    shows them (QA round 6: the slide was "•—" because it looked for a
    ``key_insights`` memo section nothing live writes). The narrative is the
    analyst's override per section, else the recommendation drafted from the
    engine figures; with neither, the slide says so and why."""
    blank = prs.slide_layouts[6]
    slide = prs.slides.add_slide(blank)
    _add_top_ribbon(slide, "Executive Summary", "Investment thesis and highlights")

    narrative = narrative_for(model, None)
    thesis = str(narrative.get("thesis") or "")
    highlights = [str(t) for t in (narrative.get("highlights") or []) if str(t).strip()]

    _add_textbox(slide, 0.8, 1.2, 11.5, 0.3, "INVESTMENT THESIS" + _draft_flag(narrative, "thesis"), 10, True, AMBER)
    if thesis:
        _add_textbox(slide, 0.8, 1.5, 11.5, 1.5, thesis, 13, False, INK)
    else:
        _add_textbox(
            slide, 0.8, 1.5, 11.5, 0.5,
            "Investment thesis " + unavailable(ReasonCode.AWAITING_ANALYST, NARRATIVE_EMPTY_DETAIL, "memo_thesis"),
            11, False, INK_500,
        )

    _add_textbox(slide, 0.8, 3.15, 11.5, 0.3, "INVESTMENT HIGHLIGHTS" + _draft_flag(narrative, "highlights"), 10, True, AMBER)
    if not highlights:
        highlights = [unavailable(ReasonCode.AWAITING_ANALYST, NARRATIVE_EMPTY_DETAIL, "memo_highlights")]
    _add_bullet_list(slide, 0.8, 3.5, 11.5, 3.4, highlights, font_size=12)


# ── Review 13 (nit B): the Submarket KPI panel's geometry, in inches ─────────
# The panel is a filled box; rows start KPI_ROW_TOP below the slide top and
# step KPI_ROW_STEP; each value box is KPI_VALUE_WIDTH x KPI_ROW_HEIGHT at
# 11pt bold. A value longer than one line (≈ KPI_VALUE_MAX_CHARS) would wrap
# into the next row, so it is printed smaller (9pt, two lines fit in the
# step); a value no two lines can hold is cut with an ellipsis and its full
# text goes to the slide notes, as does any row past KPI_PANEL_MAX_ROWS.
KPI_PANEL_TOP = 1.3
KPI_PANEL_HEIGHT = 5.6
KPI_ROW_TOP = 2.1
KPI_ROW_STEP = 0.42
KPI_ROW_HEIGHT = 0.32
KPI_VALUE_WIDTH = 3.0
KPI_VALUE_MAX_CHARS = 34  # one line at 11pt bold in 3.0in
KPI_VALUE_MAX_CHARS_SMALL = 84  # two lines at 9pt in 3.0in
KPI_PANEL_MAX_ROWS = int((KPI_PANEL_TOP + KPI_PANEL_HEIGHT - KPI_ROW_TOP - KPI_ROW_HEIGHT) // KPI_ROW_STEP) + 1


def kpi_panel_overflow(kpis: dict[str, Any]) -> list[str]:
    """What would not fit the Submarket KPI panel as laid out: rows past
    ``KPI_PANEL_MAX_ROWS`` and values no two 9pt lines can hold. Empty when the
    panel fits — the tests pin the live payload and the fixture to empty."""
    problems: list[str] = []
    if len(kpis) > KPI_PANEL_MAX_ROWS:
        problems.append(f"{len(kpis)} KPI rows; the panel holds {KPI_PANEL_MAX_ROWS}")
    for k, v in kpis.items():
        if len(str(v)) > KPI_VALUE_MAX_CHARS_SMALL:
            problems.append(f"{k!r}: value of {len(str(v))} chars exceeds {KPI_VALUE_MAX_CHARS_SMALL}")
    return problems


def _slide_property_market(prs: Presentation, deal: dict[str, Any], model: dict[str, Any]) -> None:
    blank = prs.slide_layouts[6]
    slide = prs.slides.add_slide(blank)
    _add_top_ribbon(slide, "Property & Market Overview")

    inv = model.get("investment_engine", {})
    market = model.get("market", {})

    # Left column — hotel facts
    _add_filled_box(slide, 0.5, 1.3, 6.0, 5.6, GRAY_50)
    _add_textbox(slide, 0.8, 1.5, 5.5, 0.4, "Hotel Facts", 14, True, INK)
    def fact(key: str, concept: str, what: str) -> str:
        v = deal.get(key)
        if v is None or v == "":
            return refuse(ReasonCode.NO_SOURCE, f"no {what} on the deal", concept)
        return str(v)

    facts = [
        ("Property", fact("name", "property_overview.name", "property name")),
        ("Brand", fact("brand", "deal.brand", "brand")),
        ("Location", fact("city", "deal.city", "city")),
        ("Keys", fact("keys", "deal.keys", "key count")),
        ("Year Built", fact("year_built", "property_overview.year_built", "year built")),
        ("Service Tier", fact("service", "deal.service", "service level")),
        ("Purchase Price", _fmt_usd(inv.get("purchase_price_usd"), "purchase_price")),
        ("Price / Key", _fmt_usd(inv.get("price_per_key_usd"), "price_per_key")),
        ("Total Capital", _fmt_usd(inv.get("total_capital_usd"), "total_capital")),
    ]
    y = 2.1
    for k, v in facts:
        _add_textbox(slide, 0.8, y, 2.5, 0.32, k, 10, False, INK_500)
        _add_textbox(slide, 3.3, y, 3.0, 0.32, v, 11, True, INK)
        y += 0.42

    # Right column — submarket KPIs
    _add_filled_box(slide, 6.85, KPI_PANEL_TOP, 6.0, KPI_PANEL_HEIGHT, GRAY_50)
    _add_textbox(slide, 7.15, 1.5, 5.5, 0.4, "Submarket KPIs", 14, True, INK)
    # Only what the payload states — never a sample submarket.
    kpis = market.get("kpis") or {
        "Submarket": unavailable(
            ReasonCode.NO_SOURCE, "no market data on the deal", "market.kpis"
        )
    }
    # Review 13 (nit B): the full-sentence companions of short slide values
    # (the trailing-12 basis), plus anything the panel could not hold.
    notes: list[str] = [f"{k}: {v}" for k, v in (market.get("kpi_notes") or {}).items()]
    overflow = kpi_panel_overflow(kpis)
    if overflow:
        logger.warning("deck Submarket KPIs: %s", "; ".join(overflow))
    y = KPI_ROW_TOP
    for i, (k, v) in enumerate(kpis.items()):
        text = str(v)
        if i >= KPI_PANEL_MAX_ROWS:
            notes.append(f"Not shown on the slide (panel full) — {k}: {text}")
            continue
        _add_textbox(slide, 7.15, y, 2.8, KPI_ROW_HEIGHT, str(k), 10, False, INK_500)
        if len(text) <= KPI_VALUE_MAX_CHARS:
            _add_textbox(slide, 9.95, y, KPI_VALUE_WIDTH, KPI_ROW_HEIGHT, text, 11, True, INK)
        else:
            if len(text) > KPI_VALUE_MAX_CHARS_SMALL:
                notes.append(f"{k}: {text}")
                text = text[: KPI_VALUE_MAX_CHARS_SMALL - 1] + "…"
            _add_textbox(slide, 9.95, y, KPI_VALUE_WIDTH, KPI_ROW_STEP - 0.04, text, 9, False, INK)
        y += KPI_ROW_STEP
    if notes:
        slide.notes_slide.notes_text_frame.text = "\n".join(notes)


def _slide_operating(prs: Presentation, model: dict[str, Any]) -> None:
    blank = prs.slide_layouts[6]
    slide = prs.slides.add_slide(blank)
    _add_top_ribbon(slide, "Operating Performance", "5-Year Underwritten Proforma  (USD thousands)")

    pl = model.get("p_and_l_engine_proforma", {})
    lines = pl.get("lines", [])

    header = ["Line Item", "Y1", "Y2", "Y3", "Y4", "Y5", "CAGR"]
    rows = []
    bold_rows: set[int] = set()
    for i, line in enumerate(lines, start=1):
        label = str(line.get("label", ""))
        cagr = line.get("cagr")
        row = [
            label,
            *[_fmt_thousands(line.get(f"y{n}"), f"proforma.{label}") for n in range(1, 6)],
            f"{float(cagr) * 100:.1f}%" if cagr is not None else "",
        ]
        rows.append(row)
        if line.get("bold"):
            bold_rows.add(i)

    if not rows:
        _add_textbox(
            slide, 0.5, 1.3, 12.3, 0.5,
            "Operating proforma "
            + unavailable(
                ReasonCode.ENGINE_SKIPPED,
                "no revenue / expense engine output on the deal's canonical run",
                "proforma",
            ),
            12, False, INK_500,
        )
        return
    _add_table(slide, 0.5, 1.3, 12.3, 5.6, header, rows, bold_rows=bold_rows)


def _su_rows(
    items: list[dict[str, Any]], total_label: str, concept: str, what: str
) -> list[list[str]]:
    """``[label, amount, %]`` rows plus a total — amounts only as stated.

    The total and the shares are computed only when every line carries an
    amount; otherwise the total cell says what is missing (no silent zero).
    """
    lines = [x for x in items if isinstance(x, dict) and not x.get("total")]
    if not lines:
        return [[
            unavailable(
                ReasonCode.ENGINE_SKIPPED,
                f"no {what} on the deal's capital engine output",
                concept,
            ),
            "",
            "",
        ]]
    amounts = [x.get("amount") for x in lines]
    complete = all(isinstance(a, (int, float)) for a in amounts)
    total = float(sum(amounts)) if complete else None  # type: ignore[arg-type]
    rows: list[list[str]] = []
    for x in lines:
        amt = x.get("amount")
        pct = (
            f"{float(amt) / total * 100:.1f}%"
            if total and isinstance(amt, (int, float))
            else refuse(ReasonCode.NO_SOURCE, f"{what} share needs every line's amount", concept)
        )
        rows.append([str(x.get("label", "")), _fmt_usd(amt, concept), pct])
    rows.append([
        total_label,
        _fmt_usd(total, concept) if total is not None else unavailable(
            ReasonCode.NO_SOURCE, f"a {what} line has no amount", concept
        ),
        "100.0%" if total else "",
    ])
    return rows


#: QA round 6 review (F5) — the readiness footer's top edge on every slide, and
#: the Sources & Uses capital-stack box, which must end above it (it ran to
#: 7.1in under a 7.08in footer). Inches; pinned by tests/test_export_deck_layout.py.
FOOTER_TOP_IN = 7.08
CAPITAL_STACK_BOX_TOP_IN = 6.2
CAPITAL_STACK_BOX_HEIGHT_IN = 0.85
CAPITAL_STACK_BOX_BOTTOM_IN = round(CAPITAL_STACK_BOX_TOP_IN + CAPITAL_STACK_BOX_HEIGHT_IN, 4)


def _slide_sources_uses(prs: Presentation, model: dict[str, Any]) -> None:
    blank = prs.slide_layouts[6]
    slide = prs.slides.add_slide(blank)
    _add_top_ribbon(slide, "Sources & Uses · Capital Stack")

    debt = model.get("debt_engine", {})
    # Sources / uses come from the capital engine's own line items. There is
    # no fallback that rebuilds them from scalar fields — a missing list is
    # stated as such.
    src_rows = _su_rows(model.get("sources") or [], "Total Sources", "sources", "sources")
    use_rows = _su_rows(model.get("uses") or [], "Total Uses", "uses", "uses")

    _add_textbox(slide, 0.5, 1.3, 5.5, 0.4, "Sources", 13, True, INK)
    _add_table(
        slide, 0.5, 1.7, 6.0, 4.0, ["Source", "Amount", "%"], src_rows, bold_last_row=True
    )

    _add_textbox(slide, 6.85, 1.3, 5.5, 0.4, "Uses", 13, True, INK)
    _add_table(
        slide, 6.85, 1.7, 6.0, 4.5, ["Use", "Amount", "%"], use_rows, bold_last_row=True
    )

    # Capital stack summary. QA round 6 review (F5): the box ends at
    # CAPITAL_STACK_BOX_BOTTOM_IN, above the readiness footer every slide
    # carries at FOOTER_TOP_IN (it used to run to 7.1in, under the footer).
    _add_filled_box(slide, 0.5, CAPITAL_STACK_BOX_TOP_IN, 12.3, CAPITAL_STACK_BOX_HEIGHT_IN, AMBER_50, AMBER)
    _add_textbox(slide, 0.8, 6.28, 4, 0.25, "CAPITAL STACK", 9, True, AMBER)
    stack_line = (
        # All-debt basis (senior + priced junior), the same as the Debt tab.
        f"LTC {_fmt_pct(debt.get('total_ltc', debt.get('ltc')), 'ltc')}"
        f"   ·   LTV {_fmt_pct(debt.get('total_ltv', debt.get('ltv_value')), 'ltv')} (all debt)"
        f"   ·   Rate {_fmt_pct(debt.get('interest_rate_pct'), 'interest_rate')}"
        f"   ·   DSCR Y1 {_fmt_mult(debt.get('year1_dscr'), 'dscr')}"
        f"   ·   Debt Yield Y1 {_fmt_pct(debt.get('year1_debt_yield'), 'debt_yield')}"
    )
    # B9 — the flat-SOFR provenance note travels with the debt figures.
    note = debt.get("benchmark_note")
    if note:
        stack_line += f"\n{note}"
    _add_textbox(slide, 0.8, 6.52, 12.0, 0.45, stack_line, 12 if not note else 10, True, INK)


#: Slide 6 KPI row — six tiles across the 12.33in content width.
TILE_WIDTH = 1.93
TILE_STEP = 2.08


def _fmt_pct_cap(v: Any) -> str:
    """The cap tiles' percent, at the deck's precision, with the memo tile's refusal code."""
    return fmt_pct(v, decimals=1, code=ReasonCode.NO_SOURCE, concept="entry_cap_rate")


SCENARIO_NONE_SUBTITLE = "No scenario has a completed run"
SCENARIO_BASE_ONLY_SUBTITLE = "Base case only — no other saved scenario has a completed run"


def scenario_subtitle(scenarios: list[dict[str, Any]], not_run: Any = None) -> str:
    """What the scenario block can honestly claim: how many scenarios carry a
    completed run, and — when the payload names them — which saved scenarios
    have not been run. Never a count the cards do not show."""
    shown = [sc for sc in scenarios if isinstance(sc, dict)]
    names = [str(n) for n in (not_run or []) if str(n).strip()]
    if not shown:
        return SCENARIO_NONE_SUBTITLE
    if len(shown) == 1 and shown[0].get("base"):
        if names:
            return f"Base case only — saved scenarios not yet run: {', '.join(names)}"
        return SCENARIO_BASE_ONLY_SUBTITLE
    # Review pass 4 (F28): one named scenario with a run reads in the singular.
    text = "1 scenario with a completed run" if len(shown) == 1 else f"{len(shown)} scenarios with completed runs"
    if names:
        text += f" — not yet run: {', '.join(names)}"
    return text


def _slide_returns(prs: Presentation, model: dict[str, Any]) -> None:
    blank = prs.slide_layouts[6]
    slide = prs.slides.add_slide(blank)
    _add_top_ribbon(slide, "Returns Summary · Scenarios")

    ret = model.get("returns_engine", {})
    inv = model.get("investment_engine", {}) or {}
    scenarios = model.get("scenario_outputs", [])

    # Top metrics tiles — QA round 6 (Sam): the deck carried no entry cap and
    # no in-place (T-12) cap anywhere. The two cap tiles are the memo's own
    # (``cap_tiles``: same label, same definition, same refusal words); their
    # definition lines go to the slide notes, the NOI behind each cap sits on
    # the tile.
    entry_pct = _fmt_pct_cap
    tiles: list[tuple[str, str, str]] = [
        ("Levered IRR", _fmt_pct(ret.get("levered_irr"), "levered_irr"), ""),
        ("Equity Multiple", _fmt_mult(ret.get("equity_multiple"), "equity_multiple"), ""),
        ("Year 1 CoC", _fmt_pct(ret.get("year1_cash_on_cash"), "year_one_coc"), ""),
        ("Hold (yrs)", _fmt_int(ret.get("hold_years"), "hold_years"), ""),
        (entry_cap_label(inv), entry_cap_cell(inv, entry_pct), entry_noi_behind(inv, _fmt_usd_m)),
        (IN_PLACE_CAP_LABEL, in_place_cap_cell(inv, entry_pct), t12_noi_behind(inv, _fmt_usd_m)),
    ]
    x = 0.5
    for label, value, sub in tiles:
        _add_filled_box(slide, x, 1.3, TILE_WIDTH, 1.6, GRAY_50, INK_300)
        _add_textbox(slide, x + 0.12, 1.38, TILE_WIDTH - 0.24, 0.45, label, 8, False, INK_500)
        size = 22 if len(value) <= 7 else (13 if len(value) <= 16 else 9)
        _add_textbox(slide, x + 0.12, 1.85, TILE_WIDTH - 0.24, 0.6, value, size, True, AMBER)
        if sub:
            _add_textbox(slide, x + 0.12, 2.5, TILE_WIDTH - 0.24, 0.36, sub, 7, False, INK_500)
        x += TILE_STEP
    slide.notes_slide.notes_text_frame.text = "\n".join([
        f"{entry_cap_label(inv)}: {entry_cap_definition(inv)}",
        f"{IN_PLACE_CAP_LABEL}: {_IN_PLACE_CAP_DEFINITION}",
        *(f"{label}: {text}" for label, text in cap_disclosures(inv)),
    ])

    # Scenario cards — QA round 6 (Sam): the title said "3-Scenario Analysis"
    # over a single Base card. The title is plain and the subtitle states how
    # many scenarios have completed runs, naming the saved ones that have none.
    _add_textbox(slide, 0.5, 3.05, 12, 0.3, "SCENARIO ANALYSIS", 11, True, AMBER)
    _add_textbox(slide, 0.5, 3.3, 12, 0.3, scenario_subtitle(scenarios, model.get("scenarios_not_run")), 9, False, INK_500)
    if not scenarios:
        _add_textbox(
            slide, 0.5, 3.7, 12, 0.4,
            "Scenario analysis "
            + unavailable(
                ReasonCode.ENGINE_SKIPPED,
                "no saved scenario has a completed run on this deal",
                "scenarios",
            ),
            11, False, INK_500,
        )
    if scenarios:
        x = 0.5
        for sc in scenarios:
            name = sc.get("name", "")
            tone = GREEN_50 if sc.get("base") else (AMBER_50 if "Up" in name else RED_50)
            line = GREEN_500 if sc.get("base") else (AMBER if "Up" in name else RGBColor(0xEF, 0x44, 0x44))
            _add_filled_box(slide, x, 3.7, 4.1, 3.2, tone, line)
            _add_textbox(slide, x + 0.25, 3.85, 3.7, 0.4, name.upper(), 11, True, INK)
            metrics = [
                ("IRR", _fmt_pct(sc.get("irr"), "scenario.levered_irr")),
                ("Unlev IRR", _fmt_pct(sc.get("unlevered_irr"), "scenario.unlevered_irr")),
                ("Multiple", _fmt_mult(sc.get("multiple"), "scenario.equity_multiple")),
                ("Avg CoC", _fmt_pct(sc.get("avg_coc"), "scenario.avg_coc")),
                ("Exit Value", _fmt_usd_m(sc.get("exit_value_usd"), "scenario.exit_value")),
            ]
            yy = 4.25
            for k, v in metrics:
                _add_textbox(slide, x + 0.25, yy, 2.0, 0.3, k, 10, False, INK_500)
                _add_textbox(slide, x + 2.2, yy, 1.8, 0.3, v, 11, True, INK)
                yy += 0.48
            x += 4.27


#: Display names for the sensitivity engine's axis variables / metrics
#: (``engines/sensitivity.py`` ``SensitivityVariable`` / ``SensitivityMetric``).
_SENS_VARIABLE_LABEL: dict[str, str] = {
    "exit_cap_rate": "Exit Cap",
    "revpar_growth": "RevPAR Growth",
    "ltv": "LTV",
    "interest_rate": "Interest Rate",
    "hold_years": "Hold (yrs)",
    "purchase_price": "Purchase Price",
    "loan_amount": "Loan Amount",
}
_SENS_METRIC_LABEL: dict[str, str] = {
    "levered_irr": "Levered IRR",
    "unlevered_irr": "Unlevered IRR",
    "equity_multiple": "Equity Multiple",
    "year_one_coc": "Year 1 CoC",
    "gross_sale_price": "Gross Sale Price",
}


def _fmt_sens_axis(variable: str | None, value: float | None) -> str:
    """Axis tick for a sensitivity variable, in that variable's own unit.

    Rates / LTV ticks are 50bp or finer apart, so they carry two decimals
    (``6.50%`` / ``6.75%``); growth ticks are whole points apart (one
    decimal); hold years are integers; prices / loans are $M.
    """
    if value is None:
        return refuse(ReasonCode.NO_SOURCE, "axis value missing on the sensitivity output", "sensitivity")
    if variable == "hold_years":
        return f"{value:.0f}"
    if variable in ("purchase_price", "loan_amount"):
        return f"${value / 1_000_000:.1f}M"
    if variable in ("exit_cap_rate", "interest_rate", "ltv"):
        return f"{value * 100:.2f}%"
    return f"{value * 100:.1f}%"


def _fmt_sens_metric(metric: str | None, value: float | None) -> str:
    if value is None:
        return refuse(ReasonCode.NO_SOURCE, "cell value missing on the sensitivity output", "sensitivity")
    if metric == "equity_multiple":
        return f"{value:.2f}x"
    if metric == "gross_sale_price":
        return f"${value / 1_000_000:.1f}M"
    return f"{value * 100:.1f}%"


def _render_sensitivity_grid(slide: Slide, sens: dict[str, Any]) -> None:
    """The persisted sensitivity engine grid, coloured relative to the base
    cell (green at/above base, amber within 2pp / 0.1x below, red further).
    Colouring is presentation only — every number is the engine's."""
    rows = [r for r in (sens.get("rows") or []) if r is not None]
    cols = [c for c in (sens.get("cols") or []) if c is not None]
    cells = sens.get("cells") or []
    row_var = sens.get("row_variable")
    col_var = sens.get("col_variable")
    metric = sens.get("metric")
    lookup: dict[tuple[float, float], dict[str, Any]] = {}
    for c in cells:
        rv, cv = c.get("row_value"), c.get("col_value")
        if rv is None or cv is None:
            continue
        lookup[(round(float(rv), 9), round(float(cv), 9))] = c
    base = next((c for c in cells if c.get("is_base")), None)
    base_val = base.get("value") if base else None
    # Amber band below base, in the metric's own unit: 2pp for the rate
    # metrics (IRRs, cash-on-cash), 0.1x for the multiple, 2% of the base
    # value for the sale price (a dollar figure has no absolute band).
    if metric == "equity_multiple":
        tolerance = 0.1
    elif metric == "gross_sale_price":
        tolerance = abs(base_val) * 0.02 if base_val is not None else 0.0
    else:
        tolerance = 0.02

    title = (
        f"{_SENS_METRIC_LABEL.get(str(metric), str(metric))} — "
        f"{_SENS_VARIABLE_LABEL.get(str(row_var), str(row_var))} × "
        f"{_SENS_VARIABLE_LABEL.get(str(col_var), str(col_var))}"
    )
    _add_textbox(slide, 6.85, 1.3, 5.5, 0.4, title, 13, True, INK)

    n_cols = len(cols) + 1
    n_rows = len(rows) + 1
    table_shape = slide.shapes.add_table(n_rows, n_cols, Inches(6.85), Inches(1.7), Inches(6.0), Inches(3.5))
    table = table_shape.table

    table.cell(0, 0).text = ""
    table.cell(0, 0).fill.solid()
    table.cell(0, 0).fill.fore_color.rgb = SLATE
    for j, cv in enumerate(cols, start=1):
        cell = table.cell(0, j)
        cell.fill.solid()
        cell.fill.fore_color.rgb = SLATE
        p = cell.text_frame.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER
        r = p.add_run()
        r.text = _fmt_sens_axis(col_var, cv)
        r.font.color.rgb = WHITE
        r.font.bold = True
        r.font.size = Pt(9)

    for i, rv in enumerate(rows):
        cell = table.cell(i + 1, 0)
        cell.fill.solid()
        cell.fill.fore_color.rgb = GRAY_100
        p = cell.text_frame.paragraphs[0]
        rr = p.add_run()
        rr.text = _fmt_sens_axis(row_var, rv)
        rr.font.bold = True
        rr.font.size = Pt(9)
        for j, cv in enumerate(cols):
            data = lookup.get((round(float(rv), 9), round(float(cv), 9)))
            val = data.get("value") if data else None
            cell = table.cell(i + 1, j + 1)
            cell.fill.solid()
            if val is None or base_val is None:
                cell.fill.fore_color.rgb = WHITE
            elif val >= base_val:
                cell.fill.fore_color.rgb = GREEN_50
            elif val >= base_val - tolerance:
                cell.fill.fore_color.rgb = AMBER_50
            else:
                cell.fill.fore_color.rgb = RED_50
            p = cell.text_frame.paragraphs[0]
            p.alignment = PP_ALIGN.CENTER
            r = p.add_run()
            r.text = _fmt_sens_metric(metric, val)
            r.font.size = Pt(9)
            r.font.bold = bool(data and data.get("is_base"))
            r.font.color.rgb = INK
    _add_textbox(
        slide, 6.85, 5.25, 6.0, 0.3,
        "Source: sensitivity engine (canonical run). Bold = base case; shading relative to base.",
        8, False, INK_500,
    )


def _slide_risk_sensitivity(prs: Presentation, memo: dict[str, Any], model: dict[str, Any]) -> None:
    blank = prs.slide_layouts[6]
    slide = prs.slides.add_slide(blank)
    _add_top_ribbon(slide, "Key Risks · Sensitivities")

    # Key Risks (left) — QA round 6 (Sam): the slide printed "Risk Profile:
    # not available: no risk assessment section on the memo". The risks are the
    # IC Memo tab's effective list (analyst override, else the drafted risks).
    narrative = narrative_for(model, None)
    risks = [str(t) for t in (narrative.get("risks") or []) if str(t).strip()]
    _add_textbox(slide, 0.5, 1.3, 5.5, 0.4, "Key Risks", 13, True, INK)
    if not risks:
        risks = [unavailable(ReasonCode.AWAITING_ANALYST, NARRATIVE_EMPTY_DETAIL, "memo_risks")]
    _add_bullet_list(slide, 0.5, 1.75, 6.0, 3.6, risks, font_size=11)
    if risk_flag := _draft_flag(narrative, "risks"):
        _add_textbox(slide, 0.5, 1.1, 6.0, 0.25, risk_flag.removeprefix(" · "), 9, False, AMBER)

    # Sensitivity heat-map (right) — A1: the sensitivity ENGINE's persisted
    # output, or a sentence saying why there is none. Never synthesized.
    sens = model.get("sensitivity_engine")
    if isinstance(sens, dict) and sens.get("cells") and sens.get("rows") and sens.get("cols"):
        _render_sensitivity_grid(slide, sens)
    else:
        reason = (
            str(sens.get("unavailable_reason"))
            if isinstance(sens, dict) and sens.get("unavailable_reason")
            else "no sensitivity engine output on the export payload"
        )
        refuse(ReasonCode.ENGINE_SKIPPED, reason, "sensitivity")
        _add_textbox(slide, 6.85, 1.3, 5.5, 0.4, "Sensitivities", 13, True, INK)
        _add_textbox(
            slide, 6.85, 1.7, 6.0, 1.0,
            f"Sensitivity analysis not available: {reason}",
            11, False, INK_500,
        )

    # Variance disclosure footer
    var_body = ""
    for s in memo.get("sections", []):
        if s.get("section_id") == "variance_disclosure":
            var_body = s.get("body", "")
            break
    if var_body:
        _add_filled_box(slide, 0.5, 5.5, 12.3, 1.5, AMBER_50, AMBER)
        _add_textbox(slide, 0.7, 5.6, 4, 0.3, "VARIANCE DISCLOSURE", 9, True, AMBER)
        _add_textbox(slide, 0.7, 5.85, 12.0, 1.1, var_body, 11, False, INK)


def _slide_recommendation(prs: Presentation, memo: dict[str, Any], model: dict[str, Any]) -> None:
    blank = prs.slide_layouts[6]
    slide = prs.slides.add_slide(blank)
    _add_top_ribbon(slide, "Recommendation")

    header = memo.get("header", {})
    # The analyst's confirmed IC verdict, or the fact that it is pending —
    # never a default verdict.
    rec_text = header.get("recommendation") or unavailable(
        ReasonCode.AWAITING_ANALYST,
        "no IC recommendation confirmed by the analyst",
        "ic_recommendation",
    )
    pending = not header.get("recommendation") or (
        header.get("recommendation_reason") == ReasonCode.AWAITING_ANALYST.value
    )

    # Big recommendation card
    _add_filled_box(slide, 0.5, 1.3, 12.3, 2.0, AMBER_50 if pending else GREEN_50, AMBER if pending else GREEN_500)
    _add_textbox(slide, 0.8, 1.45, 12, 0.4, "INVESTMENT COMMITTEE RECOMMENDATION", 11, True, AMBER if pending else GREEN_500)
    _add_textbox(slide, 0.8, 1.85, 12, 1.0, rec_text, 30 if not pending else 18, True, INK)

    # Pull rec body
    rec_body = ""
    for s in memo.get("sections", []):
        if s.get("section_id") == "recommendation":
            rec_body = s.get("body", "")
            break
    if rec_body:
        _add_textbox(slide, 0.8, 2.65, 12, 0.6, rec_body, 11, False, INK)

    # A2 — no "Next Steps" block: the deck carries no action list unless the
    # deal supplies one, and today no engine or table does. Nothing generic.

    # Footer signature line — the analyst's name only when the memo names one.
    today = datetime.now(UTC).strftime("%B %d, %Y")
    analyst = header.get("lead_analyst")
    footer = f"Prepared by Fondok AI · {analyst} · {today}" if analyst else f"Prepared by Fondok AI · {today}"
    _add_textbox(slide, 0.5, 6.55, 12.3, 0.3, footer, 9, False, INK_500)


# ─────────────────────────── public API ───────────────────────────


def readiness_footer_line(memo: dict[str, Any]) -> str:
    """The one footer line every slide carries."""
    appendix = memo.get("appendix") or {}
    return f"{readiness_footer(appendix)}   ·   Engines: {len(appendix.get('engines_run', []))}"


def build_pptx(
    deal: dict[str, Any],
    model: dict[str, Any],
    memo: dict[str, Any],
    output_path: Path,
) -> Path:
    """Build the 8-slide IC presentation deck.

    The build runs inside a refusal collector so every dash / not-available
    the slides write is typed; the deck itself has no refusals page — the
    collector keeps the channel consistent with the workbook and memo.
    """
    with collect_refusals():
        return _build_pptx_slides(deal, model, memo, output_path)


def _build_pptx_slides(
    deal: dict[str, Any],
    model: dict[str, Any],
    memo: dict[str, Any],
    output_path: Path,
) -> Path:
    prs = Presentation()
    # 16:9 slide
    prs.slide_width = Inches(13.33)
    prs.slide_height = Inches(7.5)

    _slide_title(prs, deal)
    _slide_exec_summary(prs, memo, model)
    _slide_property_market(prs, deal, model)
    _slide_operating(prs, model)
    _slide_sources_uses(prs, model)
    _slide_returns(prs, model)
    _slide_risk_sensitivity(prs, memo, model)
    _slide_recommendation(prs, memo, model)

    # Readiness footer (FON-80) on EVERY slide — QA round 6 (Sam): it was on
    # slide 2 only. The same Model/Data Readiness line the web deal header
    # prints (export/readiness.py); the extraction score only when recorded.
    footer = readiness_footer_line(memo)
    for i, slide in enumerate(prs.slides):
        _add_textbox(slide, 0.5, FOOTER_TOP_IN, 12.3, 0.3, footer, 8, False, INK_300 if i == 0 else INK_500)

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output_path))
    return output_path


__all__ = ["build_pptx", "readiness_footer_line", "scenario_subtitle"]
