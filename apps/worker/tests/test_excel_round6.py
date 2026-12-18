"""Sam QA round 6 (2026-12-10) — the Excel export and the exit-year schedule.

Four findings on the Kimpton workbook (deal b67bfdee) and the memo's
"Returns by Exit Year" table, each pinned on the Kimpton export fixture with
Sam's own figures:

    1. Assumptions C18 / C20 — the notes "= Entry NOI ÷ Purchase Price" and
       "= T-12 NOI ÷ Purchase Price" opened as ``#N/A`` with a repair prompt:
       openpyxl types any string that starts with "=" as a formula. Every
       prose cell is now written as TEXT (type ``s``); the three real formulas
       (the two cap ratios, the ``=SUM`` totals) stay formulas (type ``f``).
    2. "Exit fees" printed the LENDER exit fee alone ($0) while the selling
       costs the sale bears ($940,941) appeared nowhere, so the columns did not
       foot. The column is "Exit costs" = selling costs + transfer tax + lender
       exit fee, in the workbook and the memo, with a caption saying how the
       columns tie; Net proceeds stays the payload's own figure.
    3. "Net Sale Proceeds" meant two things: the workbook printed the engine's
       net-to-equity figure ($23.88M) under the name the web gives to
       gross - selling costs ($46.1M). The workbook now reads Gross Sale Price →
       Selling Costs → Net Sale Proceeds (the web's definition) → Loan payoff →
       Net exit proceeds (the web's name for the after-payoff figure).
    4. Partnership — the tier column "GP Promote" printed ``gp_split``, the GP's
       WHOLE share of the band (co-invest included); the promote is only the
       share above its pro-rata. The columns were "GP share of tier" / "LP share
       of tier" until FON-146 made the waterfall pari passu: ``gp_split`` is now
       the promote itself, off the top, and the rest goes to all capital pro
       rata. The columns are "GP promote" / "Pro rata to capital" with the
       sentence under the table.
"""

from __future__ import annotations

import copy
import re
import shutil
import tempfile
from pathlib import Path
from uuid import uuid4

import pytest

from app.export.labels import (
    EXIT_COSTS_NO_SELLING_COSTS,
    EXIT_COSTS_NOTE,
    EXIT_SCHEDULE_COLUMNS,
    PARTNERSHIP_TIER_SHARE_NOTE,
    exit_costs_usd,
    net_sale_proceeds_usd,
    selected_exit_loan_payoff_usd,
)

USD_FMT = "$#,##0;[Red]($#,##0)"
ENTRY_CAP = "Entry Cap (Year 1, undisplaced)"
IN_PLACE_CAP = "In-place Cap (T-12)"
ENTRY_CAP_NOTE = "= Entry NOI ÷ Purchase Price"
IN_PLACE_CAP_NOTE = "= T-12 NOI ÷ Purchase Price"

# Sam's live Kimpton exit (deal b67bfdee, 2026-12-10): gross $47,047,037.77,
# loan payoff $22,223,267.50, selling costs 2% = $940,940.7553, no transfer
# tax, no lender exit fee, net $23,882,829.51.
SAM_GROSS = 47_047_037.77
SAM_PAYOFF = 22_223_267.50
SAM_SELLING = 940_940.7553
SAM_NET = 23_882_829.51
SAM_NET_SALE_PROCEEDS = 46_106_097.01  # gross - selling, the web's "Net Sale Proceeds"


@pytest.fixture
def tmp_out() -> Path:
    d = Path(tempfile.mkdtemp(prefix="fondok-excel-round6-"))
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _kimpton() -> dict:
    from tests.fixtures.kimpton_export_payload import kimpton_model

    return copy.deepcopy(kimpton_model())


def _workbook(tmp_out: Path, model: dict):
    """Build and reopen (NOT read-only: cell types and number formats are read back)."""
    from openpyxl import load_workbook

    from app.export import build_excel

    out = tmp_out / f"{uuid4().hex}.xlsx"
    build_excel(model.get("deal_id", "qa-round6"), model, out)
    return load_workbook(out)


def _rows(ws) -> dict[str, int]:
    """Label → FIRST row carrying it (column A)."""
    out: dict[str, int] = {}
    for r in range(1, ws.max_row + 1):
        label = ws.cell(row=r, column=1).value
        if isinstance(label, str) and label not in out:
            out[label] = r
    return out


def _all_rows(ws, label: str) -> list[int]:
    return [r for r in range(1, ws.max_row + 1) if ws.cell(row=r, column=1).value == label]


def _with_sams_exit(model: dict) -> dict:
    """The Kimpton fixture with Sam's live figures on the headline and the
    selected exit-year row (the other rows keep the fixture's own figures)."""
    ret = dict(model["returns_engine"])
    ret.update(
        gross_sale_price_usd=SAM_GROSS,
        selling_costs_usd=round(SAM_SELLING, 2),
        net_sale_proceeds_usd=SAM_NET,
    )
    rows = []
    for r in ret["exit_schedule"]:
        r = dict(r)
        if r.get("is_selected"):
            r.update(
                gross_sale_price_usd=SAM_GROSS,
                selling_costs_usd=SAM_SELLING,
                transfer_tax_usd=0.0,
                loan_payoff_usd=SAM_PAYOFF,
                loan_exit_fee_usd=0.0,
                net_sale_proceeds_usd=SAM_NET,
            )
        rows.append(r)
    ret["exit_schedule"] = rows
    model["returns_engine"] = ret
    return model


# ═════════════════ 1. text cells never become formulas ═════════════════


def test_write_text_pins_a_leading_equals_string_as_text(tmp_out: Path) -> None:
    from openpyxl import Workbook, load_workbook

    from app.export.excel import _write_text

    wb = Workbook()
    ws = wb.active
    _write_text(ws, 1, 1, ENTRY_CAP_NOTE)
    _write_text(ws, 2, 1, 1234.5, fmt=USD_FMT)  # a number passes through untouched
    _write_text(ws, 3, 1, None)
    ws.cell(row=4, column=1, value="=A2*2")  # a real formula, written directly
    out = tmp_out / "t.xlsx"
    wb.save(out)
    ws2 = load_workbook(out).active
    assert ws2["A1"].data_type == "s" and ws2["A1"].value == ENTRY_CAP_NOTE
    assert ws2["A2"].data_type == "n" and ws2["A2"].value == 1234.5
    assert ws2["A2"].number_format == USD_FMT
    assert ws2["A3"].value is None
    assert ws2["A4"].data_type == "f" and ws2["A4"].value == "=A2*2"


def test_assumptions_c18_and_c20_are_text_with_the_same_words(tmp_out: Path) -> None:
    ws = _workbook(tmp_out, _kimpton())["Assumptions"]
    rows = _rows(ws)
    # Sam's cells: the entry-cap note on row 18, the in-place-cap note on row 20.
    assert rows[ENTRY_CAP] == 18 and rows[IN_PLACE_CAP] == 20
    c18, c20 = ws["C18"], ws["C20"]
    assert c18.data_type == "s" and c18.value == ENTRY_CAP_NOTE
    assert c20.data_type == "s" and c20.value == IN_PLACE_CAP_NOTE
    # The caps themselves ARE still formulas over the two cells they divide.
    assert ws["B18"].data_type == "f" and re.fullmatch(r"=B\d+/B\d+", str(ws["B18"].value))
    assert ws["B20"].data_type == "f" and re.fullmatch(r"=B\d+/B\d+", str(ws["B20"].value))


def test_no_prose_cell_is_typed_as_a_formula_across_the_workbook(tmp_out: Path) -> None:
    wb = _workbook(tmp_out, _kimpton())
    formulas: list[tuple[str, str, str]] = []
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if c.data_type != "f":
                    continue
                v = str(c.value)
                formulas.append((ws.title, c.coordinate, v))
                assert not re.match(r"^=\s", v), (ws.title, c.coordinate, v)
                assert "÷" not in v and "×" not in v, (ws.title, c.coordinate, v)  # noqa: RUF001
    # The real formulas are still formulas: the cap ratios on the cover and the
    # Assumptions sheet, and the =SUM totals of Sources & Uses / Debt Schedule.
    kinds = {(sheet, re.sub(r"\d+", "n", v)) for sheet, _, v in formulas}
    assert ("Cover", "=Bn/Bn") in kinds
    assert ("Assumptions", "=Bn/Bn") in kinds
    assert ("Sources & Uses", "=SUM(Bn:Bn)") in kinds
    assert any(sheet == "Debt Schedule" and v.startswith("=SUM(") for sheet, _, v in formulas)
    # Nothing else is a formula: every other cell on every sheet is a value or text.
    assert {sheet for sheet, _, _ in formulas} == {"Cover", "Assumptions", "Sources & Uses", "Debt Schedule"}
    # Both notes survive as text somewhere on the Assumptions sheet.
    strings = {c.value for row in wb["Assumptions"].iter_rows() for c in row if c.data_type == "s"}
    assert ENTRY_CAP_NOTE in strings and IN_PLACE_CAP_NOTE in strings


def test_loi_appendix_headings_that_begin_with_equals_stay_text(tmp_out: Path) -> None:
    """Review (round 6) — the LOI Appendix wrote each line with ``_write_text``
    and then, for a heading, assigned ``cell.value`` a second time to strip the
    "# ", which made openpyxl re-infer the type: a heading reading "= …" became
    a formula again. The cell is written once, with the final text."""
    model = _kimpton()
    model["loi_draft"] = {
        "rendered_markdown": "# = Letter of Intent\n## = Price\n### = Terms\n"
        "= Purchase price is $36,400,000\n---\nPlain line",
    }
    wb = _workbook(tmp_out, model)
    ws = wb["LOI Appendix"]
    cells = [ws.cell(row=r, column=1) for r in range(2, ws.max_row + 1)]
    assert [c.value for c in cells if c.value is not None] == [
        "= Letter of Intent", "= Price", "= Terms", "= Purchase price is $36,400,000", "Plain line",
    ]
    assert all(c.data_type == "s" for c in cells if c.value is not None)
    assert cells[0].font.bold and cells[0].font.size == 14
    assert cells[1].font.size == 12 and cells[2].font.size == 11
    assert not cells[3].font.bold
    assert not any(c.data_type == "f" for row in ws.iter_rows() for c in row)


# ═════════════════ 2. exit costs column ═════════════════


def test_exit_costs_helper_sums_the_stated_components_only() -> None:
    assert exit_costs_usd({"selling_costs_usd": SAM_SELLING, "transfer_tax_usd": 0.0, "loan_exit_fee_usd": 0.0}) == 940_940.76
    assert exit_costs_usd({"selling_costs_usd": 100.0, "transfer_tax_usd": 20.0, "loan_exit_fee_usd": 3.0}) == 123.0
    # Transfer tax / lender fee the row does not state are skipped, never read as 0 …
    assert exit_costs_usd({"selling_costs_usd": 0.0, "loan_exit_fee_usd": 123_456.0}) == 123_456.0
    assert exit_costs_usd({"selling_costs_usd": 100.0, "transfer_tax_usd": None, "loan_exit_fee_usd": 3.0}) == 103.0
    # … but QA round 6 review (F3): WITHOUT stated selling costs there is no sum —
    # an older row carrying the lender fee alone is None (the dash), never the fee.
    assert exit_costs_usd({"loan_exit_fee_usd": 123_456.0}) is None
    assert exit_costs_usd({"loan_exit_fee_usd": 123_456.0, "selling_costs_usd": None, "transfer_tax_usd": 0.0}) is None
    assert exit_costs_usd({"transfer_tax_usd": 50_000.0, "loan_exit_fee_usd": 123_456.0}) is None
    # … and a row stating none of the three is None (the dash), not $0.
    assert exit_costs_usd({"selling_costs_usd": None, "transfer_tax_usd": None, "loan_exit_fee_usd": None}) is None
    assert exit_costs_usd({}) is None
    assert exit_costs_usd(None) is None


def test_schedule_column_is_exit_costs_everywhere() -> None:
    from app.export.labels import EXIT_COSTS_LABEL

    # Review pass 9 (F55 / F57): one constant for the column's name, and the
    # columns read Gross sale → Exit costs → Loan payoff → Net proceeds — the
    # caption's order and the web table's (Sam compares them side by side).
    assert EXIT_COSTS_LABEL == "Exit costs"
    assert EXIT_SCHEDULE_COLUMNS[2:6] == ("Gross sale", EXIT_COSTS_LABEL, "Loan payoff", "Net proceeds")
    assert "Exit fees" not in EXIT_SCHEDULE_COLUMNS
    assert EXIT_COSTS_NOTE == (
        "Exit costs = selling costs + transfer tax + lender exit fee; "
        "Net proceeds = gross sale − exit costs − loan payoff."  # noqa: RUF001
    )


def test_excel_exit_costs_column_carries_sams_selling_costs_and_ties(tmp_out: Path) -> None:
    ws = _workbook(tmp_out, _with_sams_exit(_kimpton()))["Returns"]
    rows = _rows(ws)
    header_row = next(r for r in range(1, ws.max_row + 1) if ws.cell(row=r, column=1).value == "Exit")
    headers = [ws.cell(row=header_row, column=j).value for j in range(1, len(EXIT_SCHEDULE_COLUMNS) + 1)]
    assert headers == list(EXIT_SCHEDULE_COLUMNS)
    assert "Exit fees" not in headers
    r = rows["Year 5 · selected"]
    costs = ws.cell(row=r, column=4)  # F57: Exit costs sits right after Gross sale
    assert costs.value == pytest.approx(940_940.76, abs=0.005)
    assert costs.number_format == USD_FMT  # renders "$940,941"
    gross, payoff, net = (ws.cell(row=r, column=c).value for c in (3, 5, 6))
    assert gross == SAM_GROSS and payoff == SAM_PAYOFF
    assert net == SAM_NET  # the payload's own figure, not recomputed
    assert gross - costs.value - payoff == pytest.approx(net, abs=1.0)
    # The caption sits under the table and is text.
    note_row = rows[EXIT_COSTS_NOTE]
    assert note_row > r and ws.cell(row=note_row, column=1).data_type == "s"


def test_kimpton_rows_tie_gross_minus_exit_costs_minus_payoff_to_net(tmp_out: Path) -> None:
    model = _kimpton()
    ws = _workbook(tmp_out, model)["Returns"]
    header_row = next(r for r in range(1, ws.max_row + 1) if ws.cell(row=r, column=1).value == "Exit")
    computed = [r for r in model["returns_engine"]["exit_schedule"] if r.get("status") == "computed"]
    assert computed
    for i, row in enumerate(computed, start=1):
        r = header_row + i
        gross, costs, payoff, net = (ws.cell(row=r, column=c).value for c in (3, 4, 5, 6))  # F57 order
        assert costs == pytest.approx(exit_costs_usd(row), abs=0.005)
        assert costs > 0  # Kimpton pays 2% selling costs on every exit
        assert gross - costs - payoff == pytest.approx(net, abs=1.0), row["exit_year"]


def test_excel_exit_costs_is_not_available_when_no_component_is_stated(tmp_out: Path) -> None:
    model = _kimpton()
    ret = dict(model["returns_engine"])
    ret["exit_schedule"] = [
        {k: v for k, v in r.items() if k not in ("selling_costs_usd", "transfer_tax_usd", "loan_exit_fee_usd")}
        for r in ret["exit_schedule"]
    ]
    model["returns_engine"] = ret
    ws = _workbook(tmp_out, model)["Returns"]
    r = _rows(ws)["Year 5 · selected"]
    c = ws.cell(row=r, column=4)  # F57: the Exit costs column
    assert c.data_type == "s"
    assert str(c.value) == f"not available: {EXIT_COSTS_NO_SELLING_COSTS}"
    assert EXIT_COSTS_NO_SELLING_COSTS == "no selling costs on the exit-year row — exit costs are not summed without them"


def _lender_fee_only(model: dict) -> dict:
    """An older exit-year row: the lender fee stated, selling costs and transfer tax absent."""
    ret = dict(model["returns_engine"])
    ret["exit_schedule"] = [
        {**{k: v for k, v in r.items() if k not in ("selling_costs_usd", "transfer_tax_usd")}, "loan_exit_fee_usd": 400_000.0}
        for r in ret["exit_schedule"]
    ]
    model["returns_engine"] = ret
    return model


def test_review_f3_excel_exit_costs_refuses_when_only_the_lender_fee_is_stated(tmp_out: Path) -> None:
    """Review (F3): the column used to print the lender fee alone ($400,000)
    under a caption asserting selling + transfer + fee. Now the cell refuses."""
    ws = _workbook(tmp_out, _lender_fee_only(_kimpton()))["Returns"]
    rows = _rows(ws)
    r = rows["Year 5 · selected"]
    c = ws.cell(row=r, column=4)  # F57: the Exit costs column
    assert c.data_type == "s" and str(c.value) == f"not available: {EXIT_COSTS_NO_SELLING_COSTS}"
    assert 400_000.0 not in [ws.cell(row=r, column=j).value for j in range(1, 10)]
    # The caption is unchanged and still sits under the table.
    assert rows[EXIT_COSTS_NOTE] > r
    assert EXIT_COSTS_NOTE.startswith("Exit costs = selling costs + transfer tax + lender exit fee")


def test_review_f3_memo_exit_costs_is_the_glyph_when_only_the_lender_fee_is_stated() -> None:
    from fondok_schemas.reasons import REFUSAL_GLYPH

    from app.export.memo_pdf import _render_exit_schedule

    model = _lender_fee_only(_kimpton())
    html_out = _render_exit_schedule(model["returns_engine"], model.get("deal_years"))
    table = html_out.split("<tbody>", 1)[1].split("</tbody>", 1)[0]
    cells = re.findall(r"<td class='num'>([^<]*)<", table)
    assert cells
    # F57: Exit costs is the third numeric cell (Exit NOI, Gross sale, Exit costs, Loan payoff, …).
    for i in range(0, len(cells), 8):
        assert cells[i + 2] == REFUSAL_GLYPH, cells[i : i + 8]
    assert "$400,000" not in table
    # Caption unchanged.
    assert "Exit costs = selling costs + transfer tax + lender exit fee" in html_out


def test_memo_exit_table_prints_exit_costs_and_the_caption() -> None:
    from app.export.memo_pdf import _render_exit_schedule

    model = _with_sams_exit(_kimpton())
    html_out = _render_exit_schedule(model["returns_engine"], model.get("deal_years"))
    assert "Exit costs</th>" in html_out and "Exit fees" not in html_out
    assert "$940,941" in html_out
    assert "$47,047,038" in html_out and "$22,223,268" in html_out and "$23,882,830" in html_out
    assert "Exit costs = selling costs + transfer tax + lender exit fee" in html_out
    assert "Net proceeds = gross sale − exit costs − loan payoff." in html_out  # noqa: RUF001
    # The caption comes AFTER the table.
    assert html_out.index("</table>") < html_out.index("Exit costs = selling costs")


def test_memo_exit_table_dashes_exit_costs_when_no_component_is_stated() -> None:
    from fondok_schemas.reasons import REFUSAL_GLYPH

    from app.export.memo_pdf import _render_exit_schedule

    model = _kimpton()
    ret = dict(model["returns_engine"])
    ret["exit_schedule"] = [
        {k: v for k, v in r.items() if k not in ("selling_costs_usd", "transfer_tax_usd", "loan_exit_fee_usd")}
        for r in ret["exit_schedule"]
    ]
    html_out = _render_exit_schedule(ret, model.get("deal_years"))
    table = html_out.split("<tbody>", 1)[1].split("</tbody>", 1)[0]
    cells = re.findall(r"<td class='num'>([^<]*)<", table)
    # Column 4, Exit costs (index 2 among the numeric cells of a computed row; F57 order), is the glyph, never $0.
    for i in range(0, len(cells), 8):
        assert cells[i + 2] == REFUSAL_GLYPH, cells[i : i + 8]
    assert "$0<" not in table


# ═════════════════ 3. Net Sale Proceeds / Net exit proceeds ═════════════════


def test_net_sale_proceeds_helpers_read_the_payload_only() -> None:
    ret = {"gross_sale_price_usd": SAM_GROSS, "selling_costs_usd": round(SAM_SELLING, 2)}
    assert net_sale_proceeds_usd(ret) == SAM_NET_SALE_PROCEEDS
    assert net_sale_proceeds_usd({"gross_sale_price_usd": SAM_GROSS}) is None
    assert net_sale_proceeds_usd({"selling_costs_usd": 1.0}) is None
    assert net_sale_proceeds_usd({}) is None and net_sale_proceeds_usd(None) is None
    # Selling costs stated negative (a cost) are still subtracted, as on the web.
    assert net_sale_proceeds_usd({"gross_sale_price_usd": 100.0, "selling_costs_usd": -2.0}) == 98.0
    sched = {"exit_schedule": [
        {"is_selected": False, "status": "computed", "loan_payoff_usd": 1.0},
        {"is_selected": True, "status": "computed", "loan_payoff_usd": SAM_PAYOFF},
    ]}
    assert selected_exit_loan_payoff_usd(sched) == SAM_PAYOFF
    assert selected_exit_loan_payoff_usd({"exit_schedule": [{"is_selected": True, "status": "not_available"}]}) is None
    assert selected_exit_loan_payoff_usd({}) is None


@pytest.mark.parametrize("sheet", ["Returns", "Assumptions"])
def test_sheet_reads_gross_selling_net_sale_payoff_net_exit(tmp_out: Path, sheet: str) -> None:
    wb = _workbook(tmp_out, _with_sams_exit(_kimpton()))
    ws = wb[sheet]
    rows = _rows(ws)
    gross, selling, net_sale, payoff, net_exit = (
        rows[k] for k in ("Gross Sale Price", "Selling Costs", "Net Sale Proceeds", "Loan payoff", "Net exit proceeds")
    )
    assert [gross, selling, net_sale, payoff, net_exit] == list(range(gross, gross + 5)), sheet
    assert ws.cell(row=gross, column=2).value == SAM_GROSS
    assert ws.cell(row=selling, column=2).value == pytest.approx(940_940.76)
    assert ws.cell(row=net_sale, column=2).value == pytest.approx(SAM_NET_SALE_PROCEEDS, abs=0.005)
    assert ws.cell(row=payoff, column=2).value == SAM_PAYOFF
    assert ws.cell(row=net_exit, column=2).value == SAM_NET
    for r in (net_sale, payoff, net_exit):
        assert ws.cell(row=r, column=2).number_format == USD_FMT
    # The sentence beside each new row says what it is, as text.
    assert ws.cell(row=net_sale, column=3).value == "= Gross Sale Price − Selling Costs (before the loan payoff)"  # noqa: RUF001
    assert ws.cell(row=net_sale, column=3).data_type == "s"
    assert "after the loan payoff" in str(ws.cell(row=net_exit, column=3).value)
    # Nothing labelled "Net Sale Proceeds" holds the after-payoff figure, on any sheet.
    for w in wb.worksheets:
        for r in _all_rows(w, "Net Sale Proceeds"):
            assert w.cell(row=r, column=2).value != pytest.approx(SAM_NET), (w.title, r)


def test_net_sale_proceeds_and_payoff_refuse_when_the_payload_lacks_them(tmp_out: Path) -> None:
    model = _kimpton()
    ret = dict(model["returns_engine"])
    ret.pop("selling_costs_usd")
    for key in ("exit_schedule", "selected_exit_month", "selected_exit_year", "peak_levered_exit_year"):
        ret.pop(key, None)  # an old run: no schedule, so no selected row to read the payoff from
    model["returns_engine"] = ret
    for sheet in ("Returns", "Assumptions"):
        ws = _workbook(tmp_out, model)[sheet]
        rows = _rows(ws)
        ns = ws.cell(row=rows["Net Sale Proceeds"], column=2)
        assert ns.value == "not available: gross sale price or selling costs not on the deal's returns engine output", sheet
        lp = ws.cell(row=rows["Loan payoff"], column=2)
        assert str(lp.value).startswith("not available: no loan payoff on the selected exit-year row"), sheet
        # The engine's own figure is still printed, under its honest name.
        assert ws.cell(row=rows["Net exit proceeds"], column=2).value == 47_995_238


# ═════════════════ 4. Partnership tier headers ═════════════════


def test_partnership_tier_table_says_promote_and_pro_rata(tmp_out: Path) -> None:
    # The export payload carries each tier's lp_split since 23a4ce4e (review F4:
    # the sheet no longer derives the complement), so the tiers state it here.
    model = _kimpton()
    p = copy.deepcopy(model["partnership_engine"])
    p["waterfall_tiers"] = [
        {**t, "lp_split": round(1.0 - t["gp_split"], 6)} for t in p["waterfall_tiers"]
    ]
    p["waterfall_convention"] = "pari_passu"  # a run under the current rule
    model["partnership_engine"] = p
    ws = _workbook(tmp_out, model)["Partnership"]
    rows = _rows(ws)
    hdr = rows["Tier"]
    assert [ws.cell(row=hdr, column=j).value for j in range(1, 5)] == [
        "Tier", "IRR Hurdle", "GP promote", "Pro rata to capital",
    ]
    # The class-split headers are gone with the convention they described.
    cells = {c.value for row in ws.iter_rows() for c in row}
    assert "GP share of tier" not in cells and "LP share of tier" not in cells
    t1, t2 = hdr + 1, hdr + 2
    assert ws.cell(row=t1, column=1).value == "Tier 1 — Pref + Promote"
    assert ws.cell(row=t1, column=3).value == 0.20 and ws.cell(row=t1, column=4).value == 0.80
    assert ws.cell(row=t2, column=3).value == 0.30 and ws.cell(row=t2, column=4).value == 0.70
    assert ws.cell(row=t1, column=4).number_format == "0.00%"
    # The sentence under the table, as text, directly after the last tier.
    assert rows[PARTNERSHIP_TIER_SHARE_NOTE] == t2 + 1
    assert PARTNERSHIP_TIER_SHARE_NOTE == (
        "In each tier the GP promote comes off the top and the rest goes to all "
        "capital pro rata (pari passu), so the GP co-invest earns the same return "
        "as LP capital."
    )
    assert ws.cell(row=t2 + 1, column=1).data_type == "s"


def test_partnership_lp_share_prefers_the_payloads_own_split(tmp_out: Path) -> None:
    model = _kimpton()
    p = copy.deepcopy(model["partnership_engine"])
    p["waterfall_tiers"] = [
        {"label": "T1", "hurdle_rate": 0.10, "gp_split": 0.25, "lp_split": 0.75},
        {"label": "T2", "hurdle_rate": 0.15},  # no split at all: both say so, neither is 0
    ]
    p["waterfall_convention"] = "pari_passu"
    model["partnership_engine"] = p
    ws = _workbook(tmp_out, model)["Partnership"]
    hdr = _rows(ws)["Tier"]
    assert ws.cell(row=hdr + 1, column=3).value == 0.25 and ws.cell(row=hdr + 1, column=4).value == 0.75
    assert ws.cell(row=hdr + 2, column=3).value == "not available: tier carries no GP promote"
    assert ws.cell(row=hdr + 2, column=4).value == "not available: tier carries no pro rata share"


def test_review_f4_lp_share_is_never_the_complement_of_the_gp_split(tmp_out: Path) -> None:
    """Review (F4): a tier carrying ``gp_split`` but no ``lp_split`` used to print
    1 - GP (0.75). The payload carries lp_split since 23a4ce4e; without it the
    cell refuses with the existing reason — nothing is derived."""
    model = _kimpton()
    p = copy.deepcopy(model["partnership_engine"])
    p["waterfall_tiers"] = [{"label": "T1", "hurdle_rate": 0.10, "gp_split": 0.25}]
    p["waterfall_convention"] = "pari_passu"
    model["partnership_engine"] = p
    ws = _workbook(tmp_out, model)["Partnership"]
    hdr = _rows(ws)["Tier"]
    assert ws.cell(row=hdr + 1, column=3).value == 0.25
    lp = ws.cell(row=hdr + 1, column=4)
    assert lp.data_type == "s" and lp.value == "not available: tier carries no pro rata share"
    assert 0.75 not in [c.value for row in ws.iter_rows() for c in row]
