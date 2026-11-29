"""THE RULE for the entry NOI and the entry cap, pinned as a matrix (2026-11-28).

``labels.ENTRY_BASIS_RULE`` is the one statement; this module walks every
shape the live builder can produce — {stamped, unstamped, no figure} ×
{open, closed-ok, closed-dated-T12, closed-no-price} — and asserts, per
shape, the workbook's cover + Assumptions labels / notes (openpyxl on a built
workbook) and the memo tile's label / definition / figure line. Every payload
is built through ``live_payload._build_investment`` — never by hand — so a
shape the builder cannot write cannot be pinned here.

Hermetic: no DB, no LLM, no network.
"""

from __future__ import annotations

import html
import os
import re
import shutil
import tempfile
from pathlib import Path
from uuid import uuid4

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./fondok.db")

from fondok_schemas.entry_basis import ENTRY_NOI_BASIS_STAMP
from fondok_schemas.reasons import REFUSAL_GLYPH

from app.engines.capital import CapitalEngine, CapitalEngineInput
from app.export import build_excel
from app.export.labels import (
    ENTRY_BASIS_RULE,
    ENTRY_CAP_BARE_LABEL,
    ENTRY_CAP_EARLIER_RUN_LABEL,
    ENTRY_CAP_EARLIER_RUN_SUB,
    ENTRY_CAP_LABEL,
    ENTRY_CAP_NO_PRICE_DEFINITION,
    ENTRY_CAP_NO_PRICE_NA,
    ENTRY_CAP_NOT_YET_OPEN_DEFINITION,
    ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION,
    ENTRY_NOI_BARE_LABEL,
    ENTRY_NOI_BASIS,
    ENTRY_NOI_EARLIER_RUN_LABEL,
    ENTRY_NOI_EARLIER_RUN_NOTE,
    ENTRY_NOI_LABEL,
)
from app.export.live_payload import _build_investment
from app.export.memo_pdf import (
    ENTRY_CAP_BARE_DEFINITION,
    ENTRY_CAP_DEFINITION,
    ENTRY_CAP_REFUSED_SUB,
    _render_html,
)
from tests.fixtures.kimpton_export_payload import kimpton_memo, kimpton_model

FIGURE = 3_028_877.0  # the live b67bfdee entry NOI
PRICE = 36_400_000
DATED = "T-12 ends Mar 2025, 14 months before close"
FORMULA_NOTE = "= Entry NOI ÷ Purchase Price"
NOT_YET_OPEN_CELL = "not available: n/a, not yet open: see yield on cost"

FIGURES = ("stamped", "unstamped", "none")
DEALS = ("open", "closed_ok", "closed_dated_t12", "closed_no_price")


def _capital(with_price: bool) -> dict:
    if with_price:
        return CapitalEngine().run(CapitalEngineInput(deal_id=uuid4(), purchase_price=PRICE, keys=132)).model_dump(mode="json")
    return {"uses": [], "total_capital": 45_000_000.0}


def build(figure: str, deal: str) -> dict:
    """The live builder's ``investment_engine`` block for one shape."""
    run_rate = None if figure == "none" else FIGURE
    stamp = ENTRY_NOI_BASIS_STAMP if figure == "stamped" else None
    closed = deal != "open"
    noi_y1 = None if figure == "none" else (1_646_245.0 if not closed else -200_000.0)
    period_end, months = (("2025-03-31", 14) if deal == "closed_dated_t12" else (None, None))
    return _build_investment(
        _capital(with_price=deal != "closed_no_price"), 132, noi_y1, closed, run_rate,
        period_end, months, t12_ebitda=4_180_000.0, run_rate_basis=stamp,
    )


# ─────────────────────── the expected words, per the rule ───────────────────────

LABELS = {  # rule (a) / (b): from the figure's code; bare without a figure
    "stamped": (ENTRY_NOI_LABEL, ENTRY_CAP_LABEL, "Entry NOI"),
    "unstamped": (ENTRY_NOI_EARLIER_RUN_LABEL, ENTRY_CAP_EARLIER_RUN_LABEL, ENTRY_NOI_EARLIER_RUN_LABEL),
    "none": (ENTRY_NOI_BARE_LABEL, ENTRY_CAP_BARE_LABEL, "Entry NOI"),
}
FIGURE_NOTE = {"stamped": ENTRY_NOI_BASIS, "unstamped": ENTRY_NOI_EARLIER_RUN_NOTE, "none": None}  # rule (a)


def expected_refusal(figure: str, deal: str) -> str | None:
    """Rule (c): the dated T-12 first; not yet open ONLY without a figure; no price only with one."""
    if deal == "closed_dated_t12":
        return ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION
    if figure == "none" and deal != "open":
        return ENTRY_CAP_NOT_YET_OPEN_DEFINITION
    if deal == "closed_no_price":
        return ENTRY_CAP_NO_PRICE_DEFINITION
    return None


def expected_cap_sub(figure: str, deal: str, formula: str) -> str:
    """Rule (b): refusal, else the fallback for an earlier run, else the formula."""
    refusal = expected_refusal(figure, deal)
    if refusal:
        return refusal
    if figure == "unstamped":
        return ENTRY_CAP_EARLIER_RUN_SUB
    return formula


def expected_cap_cell_reason(figure: str, deal: str) -> str | None:
    if deal == "closed_dated_t12":
        return f"n/a, {DATED}"
    if figure == "none" and deal != "open":
        return "n/a, not yet open"
    if deal == "closed_no_price":
        return ENTRY_CAP_NO_PRICE_NA
    return None


# ─────────────────────────────── helpers ───────────────────────────────


@pytest.fixture(scope="module")
def out_dir() -> Path:
    d = Path(tempfile.mkdtemp(prefix="fondok-entry-basis-matrix-"))
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _rows(ws) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in range(1, ws.max_row + 1):
        label = ws.cell(row=r, column=1).value
        if isinstance(label, str) and label not in out:
            out[label] = r
    return out


def _strings(ws) -> set[str]:
    return {
        ws.cell(row=r, column=c).value
        for r in range(1, ws.max_row + 1)
        for c in range(1, ws.max_column + 1)
        if isinstance(ws.cell(row=r, column=c).value, str)
    }


def _tiles(html_text: str) -> dict[str, list[str]]:
    """Executive Summary metric tiles: label → [label, definition, value, figure line]."""
    out: dict[str, list[str]] = {}
    for chunk in html_text.split('<div class="metric">')[1:]:
        parts = [
            html.unescape(re.sub(r"<[^>]+>", "", text)).strip()
            for text in re.findall(r'<div class="[kvds]">(.*?)</div>', chunk, re.S)
        ]
        out[parts[0]] = parts
    return out


ALL_ENTRY_LABELS = {
    ENTRY_NOI_LABEL, ENTRY_CAP_LABEL, ENTRY_NOI_EARLIER_RUN_LABEL, ENTRY_CAP_EARLIER_RUN_LABEL,
    ENTRY_NOI_BARE_LABEL, ENTRY_CAP_BARE_LABEL,
}


# ─────────────────────────────── the matrix ───────────────────────────────


def test_the_rule_is_written_down_once() -> None:
    assert "(a)" in ENTRY_BASIS_RULE and "(b)" in ENTRY_BASIS_RULE and "(c)" in ENTRY_BASIS_RULE and "(d)" in ENTRY_BASIS_RULE
    assert "entry_cap_no_price" in ENTRY_BASIS_RULE and "See Yield on Cost" in ENTRY_BASIS_RULE


@pytest.mark.parametrize("deal", DEALS)
@pytest.mark.parametrize("figure", FIGURES)
def test_payload_flags_follow_rule_c(figure: str, deal: str) -> None:
    inv = build(figure, deal)
    if figure == "none":
        assert "entry_noi_usd" not in inv and "entry_noi_basis" not in inv
    else:
        assert inv["entry_noi_usd"] == FIGURE
        assert inv["entry_noi_basis"] == ("run_rate" if figure == "stamped" else "earlier_run")
    flags = {k for k in ("entry_cap_t12_out_of_date", "entry_cap_not_yet_open", "entry_cap_no_price") if inv.get(k)}
    refusal = expected_refusal(figure, deal)
    if figure == "none" and deal == "open":
        # An open hotel whose run has no Year 1 NOI: no figure, no cap, no refusal flag —
        # the exports print a reasoned ``no_source`` dash, not a refusal.
        assert flags == set() and "entry_cap_rate_year1_uw" not in inv and "entry_cap_rate_run_rate" not in inv
    elif refusal is None:
        assert flags == set(), (figure, deal, flags)
        key = "entry_cap_rate_run_rate" if deal != "open" else "entry_cap_rate_year1_uw"
        assert inv[key] == pytest.approx(FIGURE / PRICE)
    else:
        assert len(flags) == 1, (figure, deal, flags)
        assert "entry_cap_rate_run_rate" not in inv and "entry_cap_rate_year1_uw" not in inv
    # not_yet_open is said ONLY of a payload with no figure.
    assert not (inv.get("entry_cap_not_yet_open") and "entry_noi_usd" in inv)


@pytest.mark.parametrize("deal", DEALS)
@pytest.mark.parametrize("figure", FIGURES)
def test_workbook_cover_and_assumptions_follow_the_rule(figure: str, deal: str, out_dir: Path) -> None:
    from openpyxl import load_workbook

    model = kimpton_model()
    model["investment_engine"] = build(figure, deal)
    path = out_dir / f"{figure}-{deal}.xlsx"
    build_excel(f"matrix-{figure}-{deal}", model, path)
    wb = load_workbook(path)
    noi_label, cap_label, _ = LABELS[figure]
    reason = expected_cap_cell_reason(figure, deal)

    for sheet in ("Cover", "Assumptions"):
        ws = wb[sheet]
        rows = _rows(ws)
        # One pair of labels, the figure's (rule a / b) — none of the other four.
        assert noi_label in rows and cap_label in rows, (sheet, figure, deal, sorted(rows))
        assert not (ALL_ENTRY_LABELS - {noi_label, cap_label}) & set(rows), (sheet, figure, deal)
        assert rows[cap_label] == rows[noi_label] + 1, (sheet, figure, deal)
        noi_cell = ws.cell(row=rows[noi_label], column=2).value
        cap_cell = ws.cell(row=rows[cap_label], column=2).value
        if figure == "none":
            assert isinstance(noi_cell, str) and noi_cell.startswith("not available: "), (sheet, figure, deal, noi_cell)
        else:
            assert noi_cell == int(FIGURE), (sheet, figure, deal, noi_cell)
        if figure == "none" and deal == "open":
            assert str(cap_cell).startswith("not available: "), (sheet, figure, deal, cap_cell)  # no cap at all
        elif reason is None:
            assert str(cap_cell).startswith("=B"), (sheet, figure, deal, cap_cell)  # the formula over the two cells
        else:
            assert cap_cell == f"not available: {reason}" or (
                reason == "n/a, not yet open" and cap_cell == NOT_YET_OPEN_CELL
            ), (sheet, figure, deal, cap_cell)
        # The basis string appears on a sheet ONLY beside a stamped figure.
        assert (ENTRY_NOI_BASIS in _strings(ws)) == (figure == "stamped" and sheet == "Assumptions"), (sheet, figure, deal)

    ws = wb["Assumptions"]
    rows = _rows(ws)
    figure_note = ws.cell(row=rows[noi_label], column=3).value
    cap_note = ws.cell(row=rows[cap_label], column=3).value
    assert (figure_note or None) == FIGURE_NOTE[figure], (figure, deal, figure_note)  # rule (a)
    assert cap_note == expected_cap_sub(figure, deal, FORMULA_NOTE), (figure, deal, cap_note)  # rule (b)


@pytest.mark.parametrize("deal", DEALS)
@pytest.mark.parametrize("figure", FIGURES)
def test_memo_tile_follows_the_rule(figure: str, deal: str) -> None:
    model = kimpton_model()
    model["investment_engine"] = build(figure, deal)
    tiles = _tiles(_render_html(kimpton_memo(), model))
    _, cap_label, short = LABELS[figure]
    assert not (ALL_ENTRY_LABELS - {cap_label}) & set(tiles), (figure, deal, sorted(tiles))
    label, definition, value, behind = tiles[cap_label]
    assert label == cap_label
    # Rule (b): refusal, else the earlier-run sub, else the basis ÷ price — bare without a figure.
    formula = ENTRY_CAP_DEFINITION if figure != "none" else ENTRY_CAP_BARE_DEFINITION
    assert definition == expected_cap_sub(figure, deal, formula), (figure, deal, definition)
    # The cap cell.
    reason = expected_cap_cell_reason(figure, deal)
    if figure == "none" and deal == "open":
        assert value == REFUSAL_GLYPH, (figure, deal, value)  # no cap at all: a no_source dash
    elif reason is None:
        assert value == "8.32%", (figure, deal, value)
    else:
        assert value == reason, (figure, deal, value)
    # Rule (d): the figure whenever it exists, named by its code; "See Yield on Cost" only without one.
    if figure != "none":
        assert behind == f"{short} $3.03M", (figure, deal, behind)
    elif reason is not None:
        assert behind == ENTRY_CAP_REFUSED_SUB, (figure, deal, behind)
    else:
        assert behind.startswith(f"Entry NOI {REFUSAL_GLYPH}"), (figure, deal, behind)
    # The basis string appears on the tile ONLY for a stamped figure whose cap was not refused.
    tile_text = " ".join(tiles[cap_label])
    assert (ENTRY_NOI_BASIS in tile_text) == (figure == "stamped" and expected_refusal(figure, deal) is None), (figure, deal)
