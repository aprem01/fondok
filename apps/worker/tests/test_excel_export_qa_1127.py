"""Sam QA 2026-11-27 — the Excel export of deal b67bfdee (Kimpton, $36.4M).

Five findings on the acquisition-model workbook, each pinned here on the
Kimpton export fixture (label, value, formula string, number format) and —
where the fix is in the live payload — on a real capital / debt engine run,
so "the engine emits it" is proved rather than assumed:

    1. Assumptions — Soft Costs / Contingency said "not available" while the
       Investment tab showed Hard $4.725M / Soft $945K / Fees $630K. The sheet
       now reads the capital engine's own ``renovation_breakdown`` and
       contingency fold-in: Hard Costs, Soft Costs, Professional Fees,
       Contingency, Renovation Total.
    2. Assumptions — "LTV (cost)" (a key no engine emits, always "not
       available") sat two rows above "LTC 53.4%". One LTC row per block.
    3. Cover — Year 1 NOI printed $1,646,000 for $1,646,245: it was read back
       off the $000 proforma rows. The live payload carries the whole-dollar
       figure and the cover prefers it.
    4. Cover — "Model Version" read the placeholder "fondok-engine-live". It is
       the worker build SHA (``/health.build_sha``) plus the canonical run, or
       "not available" when no SHA is set.
    5. Cover — the entry cap was a bare number and the entry NOI appeared
       nowhere. Each NOI is its own row and each cap is the Excel FORMULA
       NOI ÷ Purchase Price over the sheet's cells, on the cover and on the
       Assumptions sheet; "not available: no twelve-month statement" when the
       T-12 figure is absent.
"""

from __future__ import annotations

import copy
import os
import shutil
import tempfile
from pathlib import Path
from uuid import uuid4

from app.export.labels import ENTRY_NOI_BASIS

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./fondok.db")

USD_FMT = "$#,##0;[Red]($#,##0)"
PCT_FMT = "0.00%"

ENTRY_NOI = "Entry NOI (Year 1, undisplaced)"
ENTRY_CAP = "Entry Cap (Year 1, undisplaced)"
#: Rule (a), 2026-11-28 — the labels when the payload carries NO entry NOI at all.
ENTRY_NOI_BARE = "Entry NOI"
ENTRY_CAP_BARE = "Entry Cap"
T12_NOI = "T-12 NOI (before FF&E reserve)"
IN_PLACE_CAP = "In-place Cap (T-12)"
NO_T12 = "not available: no twelve-month statement"


@pytest.fixture
def tmp_out() -> Path:
    d = Path(tempfile.mkdtemp(prefix="fondok-excel-qa1127-"))
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _workbook(tmp_out: Path, model: dict):
    """Build and reopen (NOT read-only: formulas and number formats are read back)."""
    from openpyxl import load_workbook

    from app.export import build_excel

    out = tmp_out / f"{uuid4().hex}.xlsx"
    build_excel(model.get("deal_id", "qa-1127"), model, out)
    return load_workbook(out)


def _rows(ws) -> dict[str, int]:
    """Label → FIRST row carrying it (column A)."""
    out: dict[str, int] = {}
    for r in range(1, ws.max_row + 1):
        label = ws.cell(row=r, column=1).value
        if isinstance(label, str) and label not in out:
            out[label] = r
    return out


def _labels(ws) -> list[str]:
    return [
        ws.cell(row=r, column=1).value
        for r in range(1, ws.max_row + 1)
        if isinstance(ws.cell(row=r, column=1).value, str)
    ]


def _block(ws, heading: str) -> list[str]:
    """Labels of one Assumptions section: from its heading to the blank row."""
    labels: list[str] = []
    started = False
    for r in range(1, ws.max_row + 1):
        label = ws.cell(row=r, column=1).value
        if label == heading and not started:
            started = True
            continue
        if started:
            if label is None:
                break
            labels.append(str(label))
    return labels


def _cell(ws, label: str, col: int = 2):
    return ws.cell(row=_rows(ws)[label], column=col)


def _kimpton() -> dict:
    from tests.fixtures.kimpton_export_payload import kimpton_model

    return kimpton_model()


def _sam_capital():
    """Sam's deal: $36.4M, 132 keys, a $6.3M PIP with a 5% contingency on hard
    costs — the platform split gives Hard $4.725M / Soft $945K / Fees $630K."""
    from app.engines.capital import CapitalEngine, CapitalEngineInput

    return CapitalEngine().run(
        CapitalEngineInput(
            deal_id=uuid4(), purchase_price=36_400_000, keys=132,
            closing_costs_pct=0.02, renovation_budget=6_300_000,
            renovation_contingency_pct=0.05, working_capital=500_000,
            ltv=0.65, loan_costs_pct=0.015,
        )
    )


# ═══════════════ 1. renovation breakdown reads the capital engine ═══════════════


def test_live_investment_block_carries_the_capital_engines_renovation_breakdown() -> None:
    """The live payload reads ``renovation_breakdown`` (hard / soft / fees), the
    contingency fold-in and the total straight off the capital engine output —
    the same fields the Investment tab reads — never re-splitting the budget."""
    from app.export.live_payload import _build_investment

    cap = _sam_capital()
    inv = _build_investment(cap.model_dump(mode="json"), 132, 1_646_245.0)

    assert inv["renovation_hard_costs_usd"] == pytest.approx(4_725_000)
    assert inv["renovation_soft_costs_usd"] == pytest.approx(945_000)
    assert inv["renovation_professional_fees_usd"] == pytest.approx(630_000)
    assert inv["renovation_base_usd"] == pytest.approx(6_300_000)
    assert inv["renovation_contingency_pct"] == pytest.approx(0.05)
    assert inv["renovation_contingency_usd"] == pytest.approx(0.05 * 4_725_000)
    assert inv["renovation_total_usd"] == pytest.approx(6_300_000 + 0.05 * 4_725_000)
    # ...and they are the engine's own numbers, field for field.
    assert inv["renovation_hard_costs_usd"] == cap.renovation_breakdown.hard
    assert inv["renovation_soft_costs_usd"] == cap.renovation_breakdown.soft
    assert inv["renovation_professional_fees_usd"] == cap.renovation_breakdown.fees
    assert inv["renovation_contingency_usd"] == cap.renovation_contingency_usd
    assert inv["renovation_total_usd"] == cap.renovation_total_usd
    # The Renovation use line IS the total (budget + contingency).
    assert inv["renovation_budget_usd"] == pytest.approx(inv["renovation_total_usd"])
    # The engine's provenance badge for the split travels with the values.
    assert inv["renovation_split_note"] == cap.renovation_breakdown.note
    assert "75% hard costs" in inv["renovation_split_note"]


NO_RENO = "not available: no renovation budget on this deal"
RENO_ROWS = (
    "Renovation Budget (before contingency)", "Hard Costs", "Soft Costs", "Professional Fees",
    "Contingency", "Renovation Total (incl. contingency)",
)


def _no_renovation_capital():
    """The REAL capital engine on a deal with no renovation budget. Its pydantic
    defaults still publish ``renovation_base_usd`` / ``_total_usd`` /
    ``_contingency_usd`` as 0.0 (not None) with no Renovation use line and no
    breakdown — the shape the review (2026-11-27) caught printing $0."""
    from app.engines.capital import CapitalEngine, CapitalEngineInput

    cap = CapitalEngine().run(
        CapitalEngineInput(deal_id=uuid4(), purchase_price=36_400_000, keys=132, renovation_budget=0)
    )
    raw = cap.model_dump(mode="json")
    assert cap.renovation_breakdown is None
    assert raw["renovation_base_usd"] == 0.0 and raw["renovation_total_usd"] == 0.0
    assert raw["renovation_contingency_usd"] == 0.0
    assert not any("renovation" in u["label"].lower() for u in raw["uses"])
    return cap


def test_live_investment_block_omits_the_breakdown_the_engine_did_not_emit(tmp_out: Path) -> None:
    """No renovation budget → the engine publishes no breakdown → the payload
    carries none (the sheet then says why), never a $0 split — and (review
    2026-11-27) none of the fold-in fields either, although the engine emits
    them as 0.0: the Assumptions sheet prints "not available: no renovation
    budget on this deal" on every renovation row, not $0 and not the
    "run the model again" reason meant for a pre-split run."""
    from app.export.excel import _renovation_part_missing
    from app.export.live_payload import _build_investment

    cap = _no_renovation_capital()
    inv = _build_investment(cap.model_dump(mode="json"), 132, 1_646_245.0)
    for key in ("renovation_hard_costs_usd", "renovation_soft_costs_usd",
                "renovation_professional_fees_usd", "renovation_split_note", "renovation_budget_usd",
                "renovation_base_usd", "renovation_total_usd", "renovation_contingency_usd",
                "renovation_contingency_pct", "renovation_per_key_usd"):
        assert key not in inv, key
    assert _renovation_part_missing(inv) == "no renovation budget on this deal"
    # A payload that still says total == 0 (an older worker) names the same reason.
    assert _renovation_part_missing({"renovation_total_usd": 0.0}) == "no renovation budget on this deal"
    assert _renovation_part_missing({"renovation_total_usd": 5_280_000.0}).startswith("no renovation breakdown")

    model = _kimpton()
    model["investment_engine"] = inv
    ws = _workbook(tmp_out, model)["Assumptions"]
    for label in (*RENO_ROWS, "Renovation / Key"):
        cell = _cell(ws, label)
        assert cell.value == NO_RENO, (label, cell.value)
        assert cell.value != 0
    # The rest of the Acquisition block is the engine's own figures.
    assert _cell(ws, "Purchase Price").value == 36_400_000
    assert _cell(ws, "Total Capital").value == pytest.approx(cap.total_capital)


def test_live_investment_block_falls_back_to_the_renovation_line_for_a_pre_fon71_run() -> None:
    """A run persisted before the fold-in fields: base and total are the
    Renovation use line (the Investment tab's own fallback)."""
    from app.export.live_payload import _build_investment

    legacy = {
        "uses": [
            {"label": "Purchase Price", "amount": 36_400_000.0},
            {"label": "Renovation", "amount": 5_280_000.0},
            {"label": "Total Uses", "amount": 41_680_000.0, "is_total": True},
        ],
        "total_capital": 41_680_000.0,
    }
    inv = _build_investment(legacy, 132, None)
    assert inv["renovation_base_usd"] == 5_280_000.0
    assert inv["renovation_total_usd"] == 5_280_000.0
    assert "renovation_hard_costs_usd" not in inv


def test_assumptions_sheet_prints_hard_soft_fees_contingency_and_total(tmp_out: Path) -> None:
    model = _kimpton()
    # A deal-level S&U Soft Costs line (the fixture itself carries none — its
    # investment block foots to its uses lines).
    model["investment_engine"]["soft_costs_usd"] = 528_000
    ws = _workbook(tmp_out, model)["Assumptions"]
    acquisition = _block(ws, "Acquisition")

    want = [
        ("Renovation Budget (before contingency)", 5_280_000),
        ("Hard Costs", 3_960_000),
        ("Soft Costs", 792_000),
        ("Professional Fees", 528_000),
        ("Contingency", 0),
        ("Renovation Total (incl. contingency)", 5_280_000),
    ]
    # In this order, consecutively.
    labels = [w[0] for w in want]
    start = acquisition.index(labels[0])
    assert acquisition[start:start + len(labels)] == labels
    for label, value in want:
        c = _cell(ws, label)
        assert c.value == value, label
        assert c.number_format == USD_FMT, label
    # The engine's split badge sits beside each split part; the contingency
    # row names its rule.
    for label in ("Hard Costs", "Soft Costs", "Professional Fees"):
        assert _cell(ws, label, 3).value.startswith("Platform default split — 75% hard costs")
    assert _cell(ws, "Contingency", 3).value == "0.00% of renovation hard costs"
    assert _cell(ws, "Renovation Total (incl. contingency)", 3).value == (
        "Budget + contingency; the Renovation line in Sources & Uses"
    )
    # The retired single "Renovation Budget" row is gone; the deal-level S&U
    # lines keep a label that says what they are.
    assert "Renovation Budget" not in acquisition
    assert "Soft Costs (Sources & Uses line, outside renovation)" in acquisition
    assert _cell(ws, "Soft Costs (Sources & Uses line, outside renovation)").value == 528_000


def test_assumptions_sheet_prints_sams_numbers_off_a_real_engine_run(tmp_out: Path) -> None:
    """End to end: the engine run → live investment block → the cells Sam read."""
    from app.export.live_payload import _build_investment

    model = _kimpton()
    model["investment_engine"] = _build_investment(_sam_capital().model_dump(mode="json"), 132, 1_646_245.0)
    ws = _workbook(tmp_out, model)["Assumptions"]
    assert _cell(ws, "Hard Costs").value == pytest.approx(4_725_000)
    assert _cell(ws, "Soft Costs").value == pytest.approx(945_000)
    assert _cell(ws, "Professional Fees").value == pytest.approx(630_000)
    assert _cell(ws, "Contingency").value == pytest.approx(236_250)
    assert _cell(ws, "Contingency", 3).value == "5.00% of renovation hard costs"
    assert _cell(ws, "Renovation Total (incl. contingency)").value == pytest.approx(6_536_250)
    # No deal-level S&U Soft Costs / Contingency were entered → no such rows.
    acquisition = _block(ws, "Acquisition")
    assert "Soft Costs (Sources & Uses line, outside renovation)" not in acquisition
    assert "Contingency (Sources & Uses line, outside renovation)" not in acquisition


def test_assumptions_sheet_says_why_when_the_engine_emitted_no_breakdown(tmp_out: Path) -> None:
    model = _kimpton()
    inv = model["investment_engine"]
    # (a) a run predating the split fields: budget known, parts not.
    for key in ("renovation_hard_costs_usd", "renovation_soft_costs_usd",
                "renovation_professional_fees_usd", "renovation_contingency_usd",
                "renovation_contingency_pct", "renovation_split_note"):
        inv.pop(key)
    ws = _workbook(tmp_out, model)["Assumptions"]
    for label in ("Hard Costs", "Soft Costs", "Professional Fees", "Contingency"):
        assert _cell(ws, label).value == (
            "not available: no renovation breakdown on the deal's capital engine output — run the model again"
        ), label
    assert _cell(ws, "Contingency", 3).value == "Percent of renovation hard costs"
    # (b) no renovation budget at all.
    for key in ("renovation_budget_usd", "renovation_base_usd", "renovation_total_usd", "renovation_per_key_usd"):
        inv.pop(key)
    ws = _workbook(tmp_out, model)["Assumptions"]
    for label in ("Renovation Budget (before contingency)", "Hard Costs", "Renovation Total (incl. contingency)"):
        assert _cell(ws, label).value == NO_RENO, label


# ═══════════════ 2. one LTC row, reading what the engine emits ═══════════════


def test_live_debt_block_ltc_is_the_capital_engines_senior_ltc() -> None:
    """``debt_engine.ltc`` ← ``capital.senior_ltc`` (senior ÷ total uses; equal
    to ``capital.ltc`` without a junior tranche). No engine emits ``ltv_cost``."""
    from app.engines.debt import DebtEngine, DebtEngineInputExt
    from app.export.live_payload import _build_debt

    cap = _sam_capital()
    debt = DebtEngine().run(
        DebtEngineInputExt(
            deal_id=uuid4(), loan_amount=cap.debt_amount, ltv=0.65, interest_rate=0.068,
            term_years=5, amortization_years=30, interest_only_years=0,
            noi_by_year=[3_000_000, 3_100_000, 3_200_000, 3_300_000, 3_400_000],
        )
    )
    cap_json = cap.model_dump(mode="json")
    block = _build_debt(debt.model_dump(mode="json"), cap_json)
    assert cap.senior_ltc is not None
    assert block["ltc"] == pytest.approx(cap.senior_ltc)
    assert block["ltc"] == pytest.approx(cap.debt_amount / cap.total_capital)
    assert block["total_ltc"] == pytest.approx(cap.ltc)
    assert "ltv_cost" not in block
    assert "ltv_cost" not in cap_json and "ltv_cost" not in debt.model_dump()


def test_assumptions_senior_debt_block_has_one_ltc_row_and_no_ltv_cost(tmp_out: Path) -> None:
    ws = _workbook(tmp_out, _kimpton())["Assumptions"]
    senior = _block(ws, "Senior Debt")
    assert senior == [
        "Loan Amount", "LTV (value)", "LTC", "Interest Rate",
        "Amortization (yrs)", "Term (yrs)", "IO Period (months)",
    ]
    assert "LTV (cost)" not in _labels(ws)
    assert senior.count("LTC") == 1
    c = _cell(ws, "LTC")
    assert c.value == 0.547
    assert c.number_format == PCT_FMT
    assert _cell(ws, "LTC", 3).value == "Senior loan ÷ total uses"
    # The all-debt block keeps its own LTC (a different basis), once.
    assert _block(ws, "All Debt (senior + priced junior tranches)").count("LTC") == 1
    # Nothing in the Senior Debt block says "not available" for this complete deal.
    for label in senior:
        assert not str(_cell(ws, label).value).startswith("not available"), label


# ═══════════════ 3. the cover's Year 1 NOI is the exact dollar figure ═══════════════


def test_live_investment_block_carries_the_whole_dollar_year1_noi() -> None:
    from app.export.live_payload import _build_investment

    inv = _build_investment(_sam_capital().model_dump(mode="json"), 132, 1_646_245.0)
    assert inv["year1_noi_before_reserve_usd"] == 1_646_245.0
    assert "year1_noi_before_reserve_usd" not in _build_investment({"uses": []}, 132, None)


def test_cover_year1_noi_is_not_rounded_to_thousands(tmp_out: Path) -> None:
    model = _kimpton()
    model["investment_engine"]["year1_noi_before_reserve_usd"] = 1_646_245
    # The proforma row is in $000s — what the cover used to read back.
    for line in model["p_and_l_engine_proforma"]["lines"]:
        if line["label"] == "Net Operating Income (before FF&E reserve)":
            line["y1"] = 1646
    ws = _workbook(tmp_out, model)["Cover"]
    c = _cell(ws, "Year 1 NOI (before FF&E reserve)")
    assert c.value == 1_646_245
    assert c.value != 1_646_000
    assert c.number_format == USD_FMT

    # Every other dollar cell on the cover is the payload's exact figure too —
    # none is read off the $000 proforma rows.
    inv, ret, debt = model["investment_engine"], model["returns_engine"], model["debt_engine"]
    assert _cell(ws, "Purchase Price").value == inv["purchase_price_usd"]
    assert _cell(ws, "$ / Key").value == inv["price_per_key_usd"]
    assert _cell(ws, "Total Capital").value == inv["total_capital_usd"]
    assert _cell(ws, "Senior Loan Amount").value == debt["loan_amount_usd"]
    assert _cell(ws, ENTRY_NOI).value == inv["entry_noi_usd"]
    assert _cell(ws, T12_NOI).value == inv["t12_noi_before_reserve_usd"]
    assert _cell(ws, "Levered IRR").value == ret["levered_irr"]
    for label in ("Purchase Price", "$ / Key", "Total Capital", "Senior Loan Amount", ENTRY_NOI, T12_NOI):
        assert _cell(ws, label).number_format == USD_FMT, label


def test_cover_year1_noi_falls_back_to_the_proforma_row_only_without_the_exact_figure(tmp_out: Path) -> None:
    model = _kimpton()
    model["investment_engine"].pop("year1_noi_before_reserve_usd")
    ws = _workbook(tmp_out, model)["Cover"]
    assert _cell(ws, "Year 1 NOI (before FF&E reserve)").value == 5_308 * 1000


# ═══════════════ 4. Model Version = build SHA · run ═══════════════


def test_cover_model_version_is_the_build_sha_and_run(tmp_out: Path) -> None:
    model = _kimpton()
    model["build_sha"] = "84f2281b9c0d4e5f6a7b8c9d0e1f2a3b4c5d6e7f"
    model["run_id"] = "5d8ebae8-1111-4222-8333-444455556666"
    ws = _workbook(tmp_out, model)["Cover"]
    assert ws["A8"].value == "Model Version"
    assert ws["B8"].value == "84f2281b · run 5d8ebae8"
    # The "Generated" stamp no longer carries a version placeholder.
    assert ws["B7"].value.startswith("Generated by Fondok · ")
    assert "fondok-engine" not in ws["B7"].value

    # SHA without a run: the SHA alone.
    model.pop("run_id")
    assert _workbook(tmp_out, model)["Cover"]["B8"].value == "84f2281b"


def test_cover_model_version_is_not_available_without_a_build_sha(tmp_out: Path) -> None:
    """The fixture carries no SHA (it was never a worker build): the cell says
    so, and no placeholder string appears anywhere on the cover."""
    model = _kimpton()
    assert "build_sha" not in model and "model_version" not in model
    ws = _workbook(tmp_out, model)["Cover"]
    assert ws["B8"].value == (
        "not available: no build SHA in the worker environment "
        "(RAILWAY_GIT_COMMIT_SHA / FONDOK_BUILD_SHA unset)"
    )
    blob = " ".join(str(c.value) for row in ws.iter_rows() for c in row if c.value is not None)
    assert "fondok-engine" not in blob
    # A blank SHA is "unset" too — never printed as an empty version.
    model["build_sha"] = "   "
    assert _workbook(tmp_out, model)["Cover"]["B8"].value.startswith("not available: no build SHA")


def test_model_version_reads_the_same_source_as_health_build_sha(monkeypatch: pytest.MonkeyPatch) -> None:
    """``build_info()`` is what ``/health`` reports; the cover label is built
    from it (RAILWAY_GIT_COMMIT_SHA first, else FONDOK_BUILD_SHA, else null)."""
    from app.api.health import build_info
    from app.export.excel import _model_version_label

    monkeypatch.delenv("RAILWAY_GIT_COMMIT_SHA", raising=False)
    monkeypatch.delenv("FONDOK_BUILD_SHA", raising=False)
    assert build_info()["build_sha"] is None
    assert _model_version_label({"build_sha": build_info()["build_sha"]}) is None

    monkeypatch.setenv("FONDOK_BUILD_SHA", "84f2281b9c0d4e5f6a7b8c9d0e1f2a3b4c5d6e7f")
    sha = build_info()["build_sha"]
    assert sha == "84f2281b9c0d4e5f6a7b8c9d0e1f2a3b4c5d6e7f"
    assert _model_version_label({"build_sha": sha, "run_id": "5d8ebae8-1111-4222-8333-444455556666"}) == (
        "84f2281b · run 5d8ebae8"
    )
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", "deadbeefcafe")
    assert _model_version_label({"build_sha": build_info()["build_sha"]}) == "deadbeef"


# ═══════════════ 5. entry NOI row + formula caps ═══════════════


def test_live_investment_block_carries_the_entry_noi_and_t12_noi() -> None:
    from app.export.live_payload import _build_investment

    cap = _sam_capital().model_dump(mode="json")
    # Open, displaced deal: the undisplaced entry NOI (run-rate) beats Year 1.
    inv = _build_investment(cap, 132, 1_500_000.0, False, 1_646_245.0, t12_ebitda=1_420_000.0)
    assert inv["entry_noi_usd"] == 1_646_245.0
    assert inv["year1_noi_before_reserve_usd"] == 1_500_000.0
    assert inv["t12_noi_before_reserve_usd"] == 1_420_000.0
    # The published caps ARE those NOIs over the price — what the formulas reproduce.
    assert inv["entry_cap_rate_year1_uw"] == pytest.approx(1_646_245.0 / 36_400_000)
    assert inv["entry_cap_rate_t12"] == pytest.approx(1_420_000.0 / 36_400_000)
    # Nothing without a statement.
    bare = _build_investment(cap, 132, 1_500_000.0)
    assert "t12_noi_before_reserve_usd" not in bare
    assert "entry_cap_rate_t12" not in bare
    assert bare["entry_noi_usd"] == 1_500_000.0
    # A closed hotel with no entry NOI has none to print.
    closed = _build_investment(cap, 132, -200_000.0, True)
    assert "entry_noi_usd" not in closed
    assert closed["entry_cap_not_yet_open"] is True


def test_live_investment_block_says_which_noi_the_entry_cap_is_on() -> None:
    """Review 2026-11-27 — ``entry_noi_basis``: ``run_rate`` when the engine
    published the FON-122 entry NOI, ``projected_year1`` when an open hotel's
    pre-FON-122 run fell back to the bare Year 1, absent with no entry NOI at
    all. The exports print the T-12-index basis only for the first."""
    from app.engines.expense import ENTRY_NOI_BASIS_STAMP
    from app.export.live_payload import (
        ENTRY_NOI_BASIS_EARLIER_RUN,
        ENTRY_NOI_BASIS_PROJECTED_Y1,
        ENTRY_NOI_BASIS_RUN_RATE,
        _build_investment,
    )

    cap = _sam_capital().model_dump(mode="json")
    # Fix 2026-11-28 — ``run_rate`` needs the engine's STAMP beside the figure;
    # the figure alone (a run from before the stamp) is ``earlier_run``.
    stamped = _build_investment(cap, 132, 1_500_000.0, False, 1_646_245.0, run_rate_basis=ENTRY_NOI_BASIS_STAMP)
    assert stamped["entry_noi_basis"] == ENTRY_NOI_BASIS_RUN_RATE
    assert ENTRY_NOI_BASIS_RUN_RATE == "run_rate" and ENTRY_NOI_BASIS_STAMP == "year1_t12_index"
    unstamped = _build_investment(cap, 132, 1_500_000.0, False, 1_646_245.0)
    assert unstamped["entry_noi_basis"] == ENTRY_NOI_BASIS_EARLIER_RUN == "earlier_run"
    assert unstamped["entry_noi_usd"] == stamped["entry_noi_usd"] == 1_646_245.0  # the figure itself is untouched
    assert _build_investment(cap, 132, 1_500_000.0, False, 1_646_245.0, run_rate_basis="something_else")["entry_noi_basis"] == "earlier_run"
    fallback = _build_investment(cap, 132, 1_500_000.0)
    assert fallback["entry_noi_basis"] == ENTRY_NOI_BASIS_PROJECTED_Y1 == "projected_year1"
    assert fallback["entry_noi_usd"] == 1_500_000.0
    assert fallback["entry_cap_rate_year1_uw"] == pytest.approx(1_500_000.0 / 36_400_000)
    # A Year 1 of exactly $0 is still an entry NOI (and a projected one).
    zero = _build_investment(cap, 132, 0.0)
    assert zero["entry_noi_usd"] == 0.0 and zero["entry_noi_basis"] == "projected_year1"
    assert "entry_noi_basis" not in _build_investment(cap, 132, -200_000.0, True)
    assert "entry_noi_basis" not in _build_investment(cap, 132, None)


def test_assumptions_entry_noi_note_does_not_claim_the_basis_for_a_projected_fallback(tmp_out: Path) -> None:
    from app.export.labels import ENTRY_NOI_PROJECTED_NOTE

    from app.export.labels import ENTRY_CAP_PROJECTED_LABEL, ENTRY_CAP_PROJECTED_SUB, ENTRY_NOI_PROJECTED_LABEL

    model = _kimpton()
    model["investment_engine"]["entry_noi_basis"] = "projected_year1"
    wb = _workbook(tmp_out, model)
    ws = wb["Assumptions"]
    # Review 2026-11-27 round 2 (nit 4): the pair is LABELLED projected on both
    # sheets — "undisplaced" is never said about the bare projected Year 1 —
    # and the cap row's note is the one sentence every surface prints for it.
    for sheet in ("Cover", "Assumptions"):
        rows = _rows(wb[sheet])
        assert ENTRY_NOI not in rows and ENTRY_CAP not in rows, sheet
        assert ENTRY_NOI_PROJECTED_LABEL in rows and ENTRY_CAP_PROJECTED_LABEL in rows, sheet
        # The NOI row still sits directly above its cap.
        assert rows[ENTRY_CAP_PROJECTED_LABEL] == rows[ENTRY_NOI_PROJECTED_LABEL] + 1, sheet
    assert ENTRY_NOI_PROJECTED_LABEL == "Entry NOI (projected Year 1)"
    assert ENTRY_CAP_PROJECTED_LABEL == "Entry Cap (projected Year 1)"
    assert _cell(ws, ENTRY_NOI_PROJECTED_LABEL, 3).value == ENTRY_NOI_PROJECTED_NOTE
    assert ENTRY_NOI_PROJECTED_NOTE == "Projected Year 1 NOI · re-run the model for the entry basis"
    assert _cell(ws, ENTRY_NOI_PROJECTED_LABEL, 3).value != ENTRY_NOI_BASIS
    assert _cell(ws, ENTRY_CAP_PROJECTED_LABEL, 3).value == ENTRY_CAP_PROJECTED_SUB
    # The figure and the formula are unchanged — only the words are honest.
    assert _cell(ws, ENTRY_NOI_PROJECTED_LABEL).value == 5_308_245
    cap_formula = str(_cell(ws, ENTRY_CAP_PROJECTED_LABEL).value)
    assert cap_formula == f"=B{_rows(ws)[ENTRY_NOI_PROJECTED_LABEL]}/B{_rows(ws)['Purchase Price']}"
    assert str(_cell(wb["Cover"], ENTRY_CAP_PROJECTED_LABEL).value).startswith("=")
    # The engine's own (stamped) entry NOI keeps the basis and the labels.
    model["investment_engine"]["entry_noi_basis"] = "run_rate"
    ws = _workbook(tmp_out, model)["Assumptions"]
    assert _cell(ws, ENTRY_NOI, 3).value == ENTRY_NOI_BASIS
    assert _cell(ws, ENTRY_CAP, 3).value == "= Entry NOI ÷ Purchase Price"
    assert ENTRY_NOI_PROJECTED_LABEL not in _rows(ws)
    # Fix 2026-11-28 — a payload with NO marker claims nothing: the basis is
    # never inferred from the figure being there (it reads as an earlier run's).
    from app.export.labels import ENTRY_NOI_EARLIER_RUN_LABEL, ENTRY_NOI_EARLIER_RUN_NOTE

    del model["investment_engine"]["entry_noi_basis"]
    ws = _workbook(tmp_out, model)["Assumptions"]
    assert ENTRY_NOI not in _rows(ws)
    assert _cell(ws, ENTRY_NOI_EARLIER_RUN_LABEL, 3).value == ENTRY_NOI_EARLIER_RUN_NOTE


def test_an_unstamped_entry_noi_is_an_earlier_run_on_the_cover_and_assumptions(tmp_out: Path) -> None:
    """Fix 2026-11-28 — the live scenario on deal b67bfdee (last run 2026-11-24
    22:15): the expense output carries ``run_rate_noi_at_entry`` ($3,028,877,
    the OLD ramped figure) but no ``run_rate_noi_basis`` stamp, because the run
    predates the stamp. The live payload marks it ``earlier_run``; the workbook
    labels the pair "(earlier run)", prints the earlier-run note and sub, keeps
    the formula caps — and the basis string appears on neither sheet. With the
    stamp, the current assertions hold unchanged."""
    from app.engines.expense import ENTRY_NOI_BASIS_STAMP
    from app.export.labels import (
        ENTRY_CAP_EARLIER_RUN_LABEL,
        ENTRY_CAP_EARLIER_RUN_SUB,
        ENTRY_NOI_EARLIER_RUN_LABEL,
        ENTRY_NOI_EARLIER_RUN_NOTE,
    )
    from app.export.live_payload import _build_investment

    cap = _sam_capital().model_dump(mode="json")
    expense_output = {"run_rate_noi_at_entry": 3_028_877.0, "years": [{"noi_institutional": 1_646_245.0}]}
    assert "run_rate_noi_basis" not in expense_output  # the live row
    model = _kimpton()
    model["investment_engine"] = _build_investment(
        cap, 132, 1_646_245.0, False, expense_output["run_rate_noi_at_entry"],
        run_rate_basis=expense_output.get("run_rate_noi_basis"),
    )
    assert model["investment_engine"]["entry_noi_basis"] == "earlier_run"
    assert model["investment_engine"]["entry_cap_rate_year1_uw"] == pytest.approx(3_028_877 / 36_400_000)  # 8.32%

    wb = _workbook(tmp_out, model)
    for sheet in ("Cover", "Assumptions"):
        rows = _rows(wb[sheet])
        assert ENTRY_NOI not in rows and ENTRY_CAP not in rows, sheet
        assert ENTRY_NOI_EARLIER_RUN_LABEL in rows and ENTRY_CAP_EARLIER_RUN_LABEL in rows, sheet
        assert rows[ENTRY_CAP_EARLIER_RUN_LABEL] == rows[ENTRY_NOI_EARLIER_RUN_LABEL] + 1, sheet
        assert _cell(wb[sheet], ENTRY_NOI_EARLIER_RUN_LABEL).value == 3_028_877
        assert str(_cell(wb[sheet], ENTRY_CAP_EARLIER_RUN_LABEL).value) == (
            f"=B{rows[ENTRY_NOI_EARLIER_RUN_LABEL]}/B{rows['Purchase Price']}"
        )
        for r in range(1, wb[sheet].max_row + 1):
            for c in range(1, 4):
                assert wb[sheet].cell(row=r, column=c).value != ENTRY_NOI_BASIS, (sheet, r, c)
    ws = wb["Assumptions"]
    assert _cell(ws, ENTRY_NOI_EARLIER_RUN_LABEL, 3).value == ENTRY_NOI_EARLIER_RUN_NOTE
    assert _cell(ws, ENTRY_CAP_EARLIER_RUN_LABEL, 3).value == ENTRY_CAP_EARLIER_RUN_SUB
    assert ENTRY_NOI_EARLIER_RUN_LABEL == "Entry NOI (earlier run)"
    assert ENTRY_CAP_EARLIER_RUN_LABEL == "Entry Cap (earlier run)"
    assert ENTRY_NOI_EARLIER_RUN_NOTE == "Entry NOI from a model run before the entry basis · re-run the model"
    assert ENTRY_CAP_EARLIER_RUN_SUB == "Entry NOI ÷ price · from a model run before the entry basis · re-run the model"

    # The same figure WITH the engine's stamp: the basis, the "undisplaced" labels, nothing says earlier run.
    expense_output["run_rate_noi_basis"] = ENTRY_NOI_BASIS_STAMP
    model["investment_engine"] = _build_investment(
        cap, 132, 1_646_245.0, False, expense_output["run_rate_noi_at_entry"],
        run_rate_basis=expense_output["run_rate_noi_basis"],
    )
    assert model["investment_engine"]["entry_noi_basis"] == "run_rate"
    wb = _workbook(tmp_out, model)
    ws = wb["Assumptions"]
    assert _cell(ws, ENTRY_NOI, 3).value == ENTRY_NOI_BASIS
    assert _cell(ws, ENTRY_CAP, 3).value == "= Entry NOI ÷ Purchase Price"
    assert _cell(ws, ENTRY_NOI).value == 3_028_877
    for sheet in ("Cover", "Assumptions"):
        assert ENTRY_NOI_EARLIER_RUN_LABEL not in _rows(wb[sheet]) and ENTRY_CAP_EARLIER_RUN_LABEL not in _rows(wb[sheet])


def _assert_formula_caps(ws, *, price_label: str = "Purchase Price") -> None:
    rows = _rows(ws)
    price_row, entry_noi_row, t12_row = rows[price_label], rows[ENTRY_NOI], rows[T12_NOI]
    assert ws.cell(row=price_row, column=2).value == 36_400_000

    entry_noi = ws.cell(row=entry_noi_row, column=2)
    assert entry_noi.value == 5_308_245
    assert entry_noi.number_format == USD_FMT
    entry_cap = ws.cell(row=rows[ENTRY_CAP], column=2)
    assert entry_cap.value == f"=B{entry_noi_row}/B{price_row}"
    assert entry_cap.number_format == PCT_FMT

    t12 = ws.cell(row=t12_row, column=2)
    assert t12.value == 4_180_000
    assert t12.number_format == USD_FMT
    in_place = ws.cell(row=rows[IN_PLACE_CAP], column=2)
    assert in_place.value == f"=B{t12_row}/B{price_row}"
    assert in_place.number_format == PCT_FMT

    # The NOI row sits directly above its cap; the two pairs are adjacent.
    assert rows[ENTRY_CAP] == entry_noi_row + 1
    assert rows[T12_NOI] == rows[ENTRY_CAP] + 1
    assert rows[IN_PLACE_CAP] == t12_row + 1


def test_cover_entry_noi_row_and_formula_caps(tmp_out: Path) -> None:
    ws = _workbook(tmp_out, _kimpton())["Cover"]
    _assert_formula_caps(ws)
    # The cover's price cell is the Quick Read one (B11).
    assert _rows(ws)["Purchase Price"] == 11
    assert _cell(ws, ENTRY_CAP).value == f"=B{_rows(ws)[ENTRY_NOI]}/B11"


def test_assumptions_entry_noi_row_and_formula_caps(tmp_out: Path) -> None:
    ws = _workbook(tmp_out, _kimpton())["Assumptions"]
    _assert_formula_caps(ws)
    assert _cell(ws, ENTRY_CAP, 3).value == "= Entry NOI ÷ Purchase Price"
    assert _cell(ws, IN_PLACE_CAP, 3).value == "= T-12 NOI ÷ Purchase Price"
    assert _cell(ws, ENTRY_NOI, 3).value == ENTRY_NOI_BASIS  # one basis string, shared with the web and the memo


def test_formula_caps_reproduce_the_engines_caps() -> None:
    """The formula divides the same two numbers the engine divided."""
    inv = _kimpton()["investment_engine"]
    assert inv["entry_noi_usd"] / inv["purchase_price_usd"] == pytest.approx(inv["entry_cap_rate_year1_uw"])
    assert inv["t12_noi_before_reserve_usd"] / inv["purchase_price_usd"] == pytest.approx(inv["entry_cap_rate_t12"])


def test_in_place_cap_says_no_twelve_month_statement_when_the_t12_is_absent(tmp_out: Path) -> None:
    model = _kimpton()
    model["investment_engine"].pop("t12_noi_before_reserve_usd")
    model["investment_engine"].pop("entry_cap_rate_t12")
    wb = _workbook(tmp_out, model)
    for sheet in ("Cover", "Assumptions"):
        ws = wb[sheet]
        assert _cell(ws, T12_NOI).value == NO_T12, sheet
        assert _cell(ws, IN_PLACE_CAP).value == NO_T12, sheet
        # The entry pair beside it is untouched.
        assert _cell(ws, ENTRY_NOI).value == 5_308_245, sheet
        assert str(_cell(ws, ENTRY_CAP).value).startswith("="), sheet


def test_entry_cap_keeps_its_refusal_in_words_when_the_engine_refused_it(tmp_out: Path) -> None:
    """A closed hotel on a stale T-12 (FON-122): no formula, the dated reason."""
    model = _kimpton()
    inv = model["investment_engine"]
    inv.pop("entry_cap_rate_year1_uw")
    inv.pop("entry_noi_usd")
    inv.pop("entry_noi_basis")  # no entry NOI → the live builder writes no basis code
    inv["entry_cap_t12_out_of_date"] = "T-12 ends Mar 2025, 14 months before close"
    wb = _workbook(tmp_out, model)
    for sheet in ("Cover", "Assumptions"):
        ws = wb[sheet]
        # No figure → the bare labels (rule a); the reason in the cells.
        assert _cell(ws, ENTRY_CAP_BARE).value == "not available: n/a, T-12 ends Mar 2025, 14 months before close", sheet
        assert _cell(ws, ENTRY_NOI_BARE).value == "not available: n/a, T-12 ends Mar 2025, 14 months before close", sheet
        # The in-place pair still traces.
        assert str(_cell(ws, IN_PLACE_CAP).value).startswith("="), sheet


def test_a_cap_without_its_noi_row_is_written_as_the_engines_value(tmp_out: Path) -> None:
    """A payload that carries the cap but not the NOI (pre-upgrade worker):
    the cap is still the engine's number, not a formula over a missing cell."""
    model = _kimpton()
    inv = model["investment_engine"]
    inv.pop("entry_noi_usd")
    inv.pop("entry_noi_basis")  # a pre-upgrade worker wrote neither
    cap = inv["entry_cap_rate_year1_uw"]
    wb = _workbook(tmp_out, model)
    for sheet in ("Cover", "Assumptions"):
        ws = wb[sheet]
        # No figure → the bare labels (rule a), never "undisplaced" about a cap with no numerator.
        assert _cell(ws, ENTRY_NOI_BARE).value == "not available: no entry NOI on the deal's expense engine output", sheet
        c = _cell(ws, ENTRY_CAP_BARE)
        assert c.value == pytest.approx(cap), sheet
        assert c.number_format == PCT_FMT, sheet


def _sheet_strings(ws) -> list[str]:
    return [
        ws.cell(row=r, column=c).value
        for r in range(1, ws.max_row + 1)
        for c in range(1, ws.max_column + 1)
        if isinstance(ws.cell(row=r, column=c).value, str)
    ]


def test_no_entry_noi_shapes_print_plain_labels_and_no_basis_or_rerun_note(tmp_out: Path) -> None:
    """Review 2026-11-28 (item 1) — payloads with NO entry NOI, built by the live
    builder (no ``entry_noi_basis`` code): a closed hotel not yet open, and an
    open hotel whose run has no Year 1 NOI. Neither is an "earlier run": the
    cover and Assumptions keep the plain labels, the refused pair's notes carry
    the refusal reason, and no basis / earlier-run / projected sentence appears
    on either sheet."""
    from app.export.labels import (
        ENTRY_CAP_EARLIER_RUN_LABEL,
        ENTRY_CAP_EARLIER_RUN_SUB,
        ENTRY_CAP_NOT_YET_OPEN_DEFINITION,
        ENTRY_CAP_PROJECTED_LABEL,
        ENTRY_CAP_PROJECTED_SUB,
        ENTRY_NOI_EARLIER_RUN_LABEL,
        ENTRY_NOI_EARLIER_RUN_NOTE,
        ENTRY_NOI_PROJECTED_NOTE,
    )
    from app.export.live_payload import _build_investment

    cap = _sam_capital().model_dump(mode="json")
    never = {ENTRY_NOI_BASIS, ENTRY_CAP_EARLIER_RUN_LABEL, ENTRY_CAP_EARLIER_RUN_SUB, ENTRY_NOI_EARLIER_RUN_LABEL,
             ENTRY_NOI_EARLIER_RUN_NOTE, ENTRY_CAP_PROJECTED_LABEL, ENTRY_CAP_PROJECTED_SUB, ENTRY_NOI_PROJECTED_NOTE}

    # (a) closed at purchase, no entry NOI: both rows "n/a, not yet open", notes say why.
    model = _kimpton()
    model["investment_engine"] = _build_investment(cap, 132, -200_000.0, True)
    assert "entry_noi_usd" not in model["investment_engine"] and "entry_noi_basis" not in model["investment_engine"]
    wb = _workbook(tmp_out, model)
    for sheet in ("Cover", "Assumptions"):
        ws = wb[sheet]
        rows = _rows(ws)
        # Rule (a): no figure → the BARE labels, never "(Year 1, undisplaced)".
        assert ENTRY_NOI_BARE in rows and ENTRY_CAP_BARE in rows, sheet
        assert ENTRY_NOI not in rows and ENTRY_CAP not in rows, sheet
        assert _cell(ws, ENTRY_NOI_BARE).value == "not available: n/a, not yet open: see yield on cost", sheet
        assert _cell(ws, ENTRY_CAP_BARE).value == "not available: n/a, not yet open: see yield on cost", sheet
        assert not never & set(_sheet_strings(ws)), sheet
        assert not any("earlier run" in v or "re-run" in v for v in _sheet_strings(ws)), sheet
    ws = wb["Assumptions"]
    # Rule (a) / (b): the figure's note is empty (no figure); the CAP's note is the refusal.
    assert not _cell(ws, ENTRY_NOI_BARE, 3).value
    assert _cell(ws, ENTRY_CAP_BARE, 3).value == ENTRY_CAP_NOT_YET_OPEN_DEFINITION

    # (b) open hotel, no Year 1 NOI: bare labels, the Entry NOI note is empty, the cap note is the formula.
    model["investment_engine"] = _build_investment(cap, 132, None)
    wb = _workbook(tmp_out, model)
    for sheet in ("Cover", "Assumptions"):
        ws = wb[sheet]
        assert ENTRY_NOI_BARE in _rows(ws) and ENTRY_CAP_BARE in _rows(ws), sheet
        assert _cell(ws, ENTRY_NOI_BARE).value == "not available: no entry NOI on the deal's expense engine output", sheet
        assert not never & set(_sheet_strings(ws)), sheet
    ws = wb["Assumptions"]
    assert not _cell(ws, ENTRY_NOI_BARE, 3).value
    assert _cell(ws, ENTRY_CAP_BARE, 3).value == "= Entry NOI ÷ Purchase Price"


def test_refused_cap_notes_carry_the_refusal_not_the_basis_or_formula(tmp_out: Path) -> None:
    """Review 2026-11-28 (item 4, then THE RULE) — a closed deal on a T-12 that
    ended 14 months before the close, with the engine's entry NOI on the run:
    the live builder keeps ``entry_noi_usd`` and codes it, but the cap is
    refused. Rule (a): the FIGURE's label and note come from its code
    (undisplaced + basis when stamped; "(earlier run)" + the earlier-run note
    when not), refused cap or not. Rule (b): the CAP's note is the refusal —
    the same words as the memo tile — never the formula, never the basis; the
    cap cell carries the dated reason."""
    from app.export.labels import ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION, ENTRY_NOI_EARLIER_RUN_NOTE
    from app.export.memo_pdf import _entry_cap_definition
    from fondok_schemas.entry_basis import ENTRY_NOI_BASIS_STAMP

    cap = _sam_capital().model_dump(mode="json")
    model = _kimpton()
    model["investment_engine"] = _build_investment_stale(cap, ENTRY_NOI_BASIS_STAMP)
    inv = model["investment_engine"]
    assert inv["entry_noi_basis"] == "run_rate" and inv["entry_noi_usd"] == 3_028_877.0
    assert inv["entry_cap_t12_out_of_date"] == "T-12 ends Mar 2025, 14 months before close"
    ws = _workbook(tmp_out, model)["Assumptions"]
    assert _cell(ws, ENTRY_NOI).value == 3_028_877
    assert _cell(ws, ENTRY_CAP).value == "not available: n/a, T-12 ends Mar 2025, 14 months before close"
    assert _cell(ws, ENTRY_NOI, 3).value == ENTRY_NOI_BASIS  # the figure's note: its basis (rule a)
    assert _cell(ws, ENTRY_CAP, 3).value == ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION  # the cap's note: the refusal (rule b)
    assert ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION == "The T-12 is out of date for a going-in cap"
    assert "= Entry NOI ÷ Purchase Price" not in _sheet_strings(ws)
    # The memo tile's definition is the same sentence (one source: labels).
    assert _entry_cap_definition(inv) == ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION
    # Unstamped on the same refused deal: the "(earlier run)" labels and the earlier-run
    # note on the figure (rule a), the refusal on the cap row (rule b).
    model["investment_engine"] = _build_investment_stale(cap, None)
    assert model["investment_engine"]["entry_noi_basis"] == "earlier_run"
    ws = _workbook(tmp_out, model)["Assumptions"]
    assert ENTRY_NOI not in _rows(ws) and ENTRY_CAP not in _rows(ws)
    assert _cell(ws, "Entry NOI (earlier run)", 3).value == ENTRY_NOI_EARLIER_RUN_NOTE
    assert _cell(ws, "Entry Cap (earlier run)", 3).value == ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION
    assert _cell(ws, "Entry Cap (earlier run)").value == "not available: n/a, T-12 ends Mar 2025, 14 months before close"
    assert ENTRY_NOI_BASIS not in _sheet_strings(ws)


def _build_investment_stale(cap: dict, stamp: str | None) -> dict:
    from app.export.live_payload import _build_investment

    return _build_investment(cap, 132, -200_000.0, True, 3_028_877.0, "2025-03-31", 14, run_rate_basis=stamp)


def test_no_formula_divides_by_a_missing_or_zero_price(tmp_out: Path) -> None:
    model = copy.deepcopy(_kimpton())
    inv = model["investment_engine"]
    inv.pop("purchase_price_usd")
    wb = _workbook(tmp_out, model)
    for sheet in ("Cover", "Assumptions"):
        ws = wb[sheet]
        # The caps the payload still carries are written as values, never as
        # a formula over a "not available" price cell.
        assert isinstance(_cell(ws, ENTRY_CAP).value, float), sheet
        assert isinstance(_cell(ws, IN_PLACE_CAP).value, float), sheet
