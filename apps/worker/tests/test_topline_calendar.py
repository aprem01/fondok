"""Review I-4 (W5 topline fix) — where the model years sit on the calendar.

(a) The year placement follows the deal's REAL close date. Operating Year 1 is
    the calendar year holding the first operating month (close + 1 month,
    ``revenue.projection_start_year``, FON-41): Sam's deal closes 2025-09-30,
    so Year 1 = 2025 — the TTM benchmark's own year, used as reported — and
    Year 2 = 2026 is the first year grown by a forecast.
(b) A deal with NO close date still gets its CoStar / CBRE forecast when it
    has an underwriting as-of date: the growth is placed on a calendar
    assumed from that date, and the status says so.
(c) Review round 2 (R2-I1): with neither date the forecast is NOT placed on
    a guessed calendar — no comp-report date, never the run date (a deal must
    not move year to year with the clock). Growth is unavailable with its own
    reason ``calendar_unknown`` ("Set the acquisition close date to place the
    market forecast"), never "no market forecast" while one is on file.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import text

_TMP_DB = Path(tempfile.gettempdir()) / "fondok-tests-topline-calendar.db"
if _TMP_DB.exists():
    _TMP_DB.unlink()
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TMP_DB}"

from tests.fixtures.kimpton_docs_fixture import seed_kimpton_docs_deal  # noqa: E402


@pytest.fixture(autouse=True)
async def _reset_db() -> None:
    from app.database import get_session_factory
    from app.migrations import run_startup_migrations
    from app.tenants import reset_tenant_cache

    await run_startup_migrations()
    reset_tenant_cache()
    async with get_session_factory()() as session:
        for tbl in ("engine_outputs", "extraction_results", "documents", "deals", "tenants"):
            try:
                await session.execute(text(f"DELETE FROM {tbl}"))
            except Exception:  # noqa: BLE001
                pass
        await session.commit()
    yield


async def _docs_deal(**patch) -> tuple[str, str]:
    from app.database import get_session_factory

    async with get_session_factory()() as s:
        deal_id, tenant_id = await seed_kimpton_docs_deal(s)
        row = (await s.execute(text("SELECT field_overrides FROM deals WHERE id = :id"), {"id": deal_id})).first()
        ov = json.loads(row[0])
        # The defaults path: no analyst topline input, only the documents.
        for k in ("occupancy_growth_by_year", "adr_growth_by_year", "index_mpi_target", "index_ari_target",
                  "index_mpi_target_by_year", "index_ari_target_by_year"):
            ov.pop(k, None)
        for k, v in patch.items():
            if v is None:
                ov.pop(k, None)
            else:
                ov[k] = v
        await s.execute(text("UPDATE deals SET field_overrides = :ov WHERE id = :id"), {"ov": json.dumps(ov), "id": deal_id})
        await s.commit()
    return deal_id, tenant_id


async def _status(deal_id: str, tenant_id: str) -> dict:
    from app.database import get_session_factory
    from app.services.engine_runner import _load_engine_inputs

    async with get_session_factory()() as s:
        base = await _load_engine_inputs(s, deal_id, tenant_id=tenant_id)
    return base["__topline_status__"]


# ─────────────────────────── the anchor order ───────────────────────────


def test_calendar_anchor_is_the_close_else_the_as_of_else_none() -> None:
    import inspect

    from app.services.topline import calendar_anchor

    a = calendar_anchor(date(2025, 9, 30), underwriting_as_of=date(2025, 6, 30))
    assert (a.source, a.date, a.assumed) == ("acquisition_close", date(2025, 9, 30), False)
    a = calendar_anchor(None, underwriting_as_of=date(2025, 6, 30))
    assert (a.source, a.date, a.assumed) == ("underwriting_as_of", date(2025, 6, 30), True)
    y1 = calendar_anchor(None, underwriting_as_of=date(2025, 12, 15)).year1
    assert y1 is not None and y1.label == "Jan–Dec 2026"
    a = calendar_anchor(None, underwriting_as_of=None)
    assert (a.source, a.date) == (None, None)
    # R2-I1 — no clock and no comp-report date can place the forecast.
    params = inspect.signature(calendar_anchor).parameters
    assert "today" not in params and "comp_report_dates" not in params


def test_nothing_reads_the_clock_for_calendar_placement() -> None:
    import inspect

    from app.services import engine_runner, topline

    assert "today()" not in inspect.getsource(topline.calendar_anchor)
    assert "today()" not in inspect.getsource(engine_runner._apply_topline)


# ─────────────────────────── (b) no close date ───────────────────────────


@pytest.mark.asyncio
async def test_no_close_date_places_the_costar_forecast_on_the_underwriting_as_of() -> None:
    deal_id, tenant_id = await _docs_deal(acquisition_close_date=None, underwriting_as_of="2025-12-31")
    st = await _status(deal_id, tenant_id)
    anchor = st["calendar_anchor"]
    assert anchor["source"] == "underwriting_as_of" and anchor["assumed"] is True
    assert anchor["date"] == "2025-12-31"
    assert "Set the acquisition close date" in anchor["label"]
    assert st["calendar_known"] is True
    assert st["growth_state"] == "sourced"
    years = [r["deal_year"]["label"] for r in st["growth_by_year"]]
    assert years == [f"Jan–Dec {c}" for c in (2026, 2027, 2028, 2029, 2030)]
    assert st["growth_by_year"][0]["adr"]["source"] == "costar_submarket_forecast"
    labels = json.dumps(st)
    assert "cannot be placed on the model calendar" not in labels
    assert "No market" not in labels
    assert anchor["label"] in st["notes"]
    assert st["suggestions"] == []


@pytest.mark.asyncio
async def test_no_close_and_no_as_of_is_calendar_unknown_not_the_run_date() -> None:
    deal_id, tenant_id = await _docs_deal(acquisition_close_date=None)
    st = await _status(deal_id, tenant_id)
    assert st["calendar_anchor"]["source"] is None
    assert st["calendar_known"] is False
    assert st["calendar_unknown"] is True
    assert st["growth_state"] == "unavailable"
    for row in st["growth_by_year"]:
        assert row["deal_year"] is None
        for metric in ("occupancy", "adr"):
            g = row[metric]
            if metric == "occupancy" and row["year"] > st["stabilization_year"]:
                # Decision 1b — flat after stabilization, by rule.
                assert g["source"] == "held_at_stabilization" and g["value"] == 0.0
                continue
            assert g["value"] is None
            assert g["reason"] == "calendar_unknown"
            assert g["label"] == "Set the acquisition close date to place the market forecast"
    assert "No market" not in json.dumps(st["growth_by_year"])


@pytest.mark.asyncio
async def test_calendar_unknown_is_the_growth_reason_ranked_above_the_suggestion() -> None:
    from app.database import get_session_factory
    from app.services.engine_runner import _load_engine_inputs

    deal_id, tenant_id = await _docs_deal(acquisition_close_date=None)
    async with get_session_factory()() as s:
        base = await _load_engine_inputs(s, deal_id, tenant_id=tenant_id)
    reasons = base["__reasons__"]
    assert reasons["occupancy_growth"]["code"] == "calendar_unknown"
    assert reasons["adr_growth"]["code"] == "calendar_unknown"
    assert reasons["revpar_growth"]["code"] == "calendar_unknown"
    assert "Set the acquisition close date" in reasons["revpar_growth"]["detail"]


@pytest.mark.asyncio
async def test_no_close_date_and_no_forecast_keeps_the_calendar_unknown() -> None:
    """Nothing to place: no assumed calendar is invented for its own sake."""
    from app.database import get_session_factory
    from app.services.engine_runner import _load_engine_inputs

    from tests.fixtures.kimpton_seed import KIMPTON_FIXTURE_DEAL_ID, kimpton_seed

    async with get_session_factory()() as s:
        base = await _load_engine_inputs(s, KIMPTON_FIXTURE_DEAL_ID, tenant_id="t", assumptions=kimpton_seed())
    st = base["__topline_status__"]
    assert st["calendar_known"] is False
    assert st["calendar_anchor"]["source"] is None
    # Nothing on file to place: the reason is the absent forecast, not the date.
    assert st["calendar_unknown"] is False


# ─────────────────────────── (a) the real close date ───────────────────────────


@pytest.mark.usefixtures("topline_benchmark")  # FON-116 rollout: the benchmark topline
@pytest.mark.asyncio
async def test_real_close_date_puts_year_one_on_twelve_months_from_the_close() -> None:
    """FON-121: Year 1 = Oct 2025–Sep 2026. The CY-2025 benchmark (the STR
    TTM's own year) is grown to it month by month: 3 months at the 2025
    level, 9 months grown by CoStar's 2026 forecast."""
    deal_id, tenant_id = await _docs_deal(acquisition_close_date="2025-09-30")
    st = await _status(deal_id, tenant_id)
    anchor = st["calendar_anchor"]
    assert (anchor["source"], anchor["date"], anchor["assumed"]) == ("acquisition_close", "2025-09-30", False)
    assert anchor["year1"]["label"] == "Oct 2025–Sep 2026"
    assert "Year 1 = Oct 2025–Sep 2026" in anchor["label"]
    assert [r["deal_year"]["label"] for r in st["growth_by_year"]] == [
        f"Oct {c}–Sep {c + 1}" for c in (2025, 2026, 2027, 2028, 2029)
    ]
    assert st["growth_by_year"][0]["applied"] is True
    b1 = st["benchmark_by_year"][0]
    assert b1["deal_year"]["label"] == "Oct 2025–Sep 2026"
    assert b1["occupancy"] == pytest.approx(0.754959 * (3 / 12 + 9 / 12 * (1 - 0.012)), rel=1e-5)
    assert b1["adr"] == pytest.approx(310.7753 * (3 / 12 + 9 / 12 * 1.018), rel=1e-6)
    # Year 2 = Oct 2026–Sep 2027: ¼ × +1.8% (2026) + ¾ × −0.6% (2027) = 0.0%.
    b2 = st["benchmark_by_year"][1]
    assert b2["adr"] == pytest.approx(b1["adr"], rel=1e-9)


@pytest.mark.asyncio
async def test_fon130_the_exports_carry_the_runs_sentences_and_the_in_place_pair(tmp_path) -> None:
    """Documents to a run to the live payload to the workbook: the in-place sentence quotes
    the STR pair, and the Entry NOI note reaches the sheet wrapped, with the cover pointing at it."""
    from uuid import uuid4

    from openpyxl import load_workbook

    from app.database import get_session_factory
    from app.export.excel import build_excel
    from app.export.live_payload import load_live_payload
    from app.services.engine_runner import run_all_engines

    deal_id, tenant_id = await _docs_deal()
    async with get_session_factory()() as s:
        await run_all_engines(s, deal_id=deal_id, tenant_id=tenant_id, run_id=str(uuid4()))
        await s.commit()
        _deal, model, _memo = await load_live_payload(s, deal_id, tenant_id)

    assert model["trailing_12"]["basis"] == "str_ttm"
    assert any(h.endswith("at $233 ADR, per the STR TTM.") for h in model["memo_narrative"]["highlights"])
    sentences = model["investment_engine"]["entry_noi_disclosures"]
    assert len(sentences) == 2

    build_excel(deal_id, model, tmp_path / "x.xlsx")
    wb = load_workbook(tmp_path / "x.xlsx")
    cover = next(r for r in wb["Cover"].iter_rows() if str(r[0].value).startswith("Entry NOI"))
    assert cover[3].value == "Why it is not the T-12's NOI: see Assumptions"
    sheet = wb["Assumptions"]
    note = next(r for r in sheet.iter_rows() if str(r[0].value).startswith("Entry NOI"))[2]
    assert all(x in note.value for x in sentences)
    assert note.alignment.wrap_text and sheet.row_dimensions[note.row].height >= 45
