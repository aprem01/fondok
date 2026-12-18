"""The engine stamps each run with the rule it split the promote tiers by.

Review follow-up (2026-12-17). A run saved before the waterfall moved to pari
passu was split by class. Nothing on the envelope said which rule produced it,
so the tab and the workbook described old figures in the new words. The engine
now publishes ``waterfall_convention``; a saved run without it is reported
stale and keeps the earlier wording until it is re-run.
"""

from __future__ import annotations

import copy
from pathlib import Path
from uuid import uuid4

import openpyxl
import pytest
from fondok_schemas.partnership import WaterfallTier

from app.engines.partnership import (
    WATERFALL_CONVENTION,
    PartnershipEngine,
    PartnershipInputExt,
    PartnershipOutputExt,
)
from app.export import build_excel
from app.export.labels import PARTNERSHIP_LEGACY_WATERFALL_NOTICE
from app.export.live_payload import _build_partnership
from app.services.run_freshness import missing_block_paths
from tests.fixtures.kimpton_export_payload import kimpton_model

_NOTICE = (
    "This run was saved before the waterfall moved to pari passu. Its figures "
    "split each tier by class. Re-run the model to apply the current rule. "
    "After a re-run each tier's GP share is read as promote paid before the "
    "split by ownership, so check the tier terms first."
)


def _run(period_kw: dict | None = None) -> PartnershipOutputExt:
    fields: dict = dict(
        deal_id=uuid4(),
        total_equity=1_000_000.0,
        gp_equity_pct=0.10,
        lp_equity_pct=0.90,
        pref_rate=0.08,
        waterfall=[WaterfallTier(label="Tier 1", hurdle_rate=0.12, gp_split=0.2, lp_split=0.8)],
        cash_flows=[100_000.0, 1_600_000.0],
    )
    fields.update(period_kw or {})
    return PartnershipEngine().run(PartnershipInputExt(**fields))


def test_every_run_is_stamped_on_both_calendars() -> None:
    assert WATERFALL_CONVENTION == "pari_passu"
    assert _run().waterfall_convention == "pari_passu"
    monthly = _run({
        "period": "monthly",
        "cash_flows_monthly": [-1_000_000.0] + [10_000.0] * 23 + [1_600_000.0],
        "hold_years": 2,
    })
    assert monthly.period == "monthly" and monthly.waterfall_convention == "pari_passu"


def test_a_saved_envelope_without_the_stamp_is_never_read_as_pari_passu() -> None:
    """The stamp is written by the engine, not defaulted by the model: parsing
    an older envelope leaves it empty rather than claiming the current rule."""
    saved = _run().model_dump(mode="json")
    del saved["waterfall_convention"]
    assert PartnershipOutputExt.model_validate(saved).waterfall_convention is None


def test_run_freshness_reports_a_run_without_the_stamp() -> None:
    fresh = _run().model_dump(mode="json")
    assert missing_block_paths("partnership", fresh) == []
    saved = {k: v for k, v in fresh.items() if k != "waterfall_convention"}
    assert missing_block_paths("partnership", saved) == ["waterfall_convention"]


def test_the_export_payload_carries_the_stamp_only_when_the_run_has_it() -> None:
    fresh = _run().model_dump(mode="json")
    assert _build_partnership(fresh)["waterfall_convention"] == "pari_passu"
    saved = {k: v for k, v in fresh.items() if k != "waterfall_convention"}
    assert "waterfall_convention" not in _build_partnership(saved)


# ───────────────────────────── the workbook ─────────────────────────────


def _sheet(tmp_path: Path, *, stamped: bool):
    model = copy.deepcopy(kimpton_model())
    p = copy.deepcopy(model["partnership_engine"])
    p["waterfall_tiers"] = [
        {**t, "lp_split": round(1.0 - t["gp_split"], 6)} for t in p["waterfall_tiers"]
    ]
    p.pop("waterfall_convention", None)
    if stamped:
        p["waterfall_convention"] = "pari_passu"
    model["partnership_engine"] = p
    out = tmp_path / "model.xlsx"
    build_excel("stamp-test", model, out)
    return openpyxl.load_workbook(out)["Partnership"]


def _cells(ws) -> list[str]:
    return [c.value for row in ws.iter_rows() for c in row if isinstance(c.value, str)]


def test_workbook_keeps_the_earlier_wording_on_a_run_without_the_stamp(tmp_path: Path) -> None:
    cells = _cells(_sheet(tmp_path, stamped=False))
    assert "GP share of tier" in cells and "LP share of tier" in cells
    assert "GP promote" not in cells and "Pro rata to capital" not in cells
    assert PARTNERSHIP_LEGACY_WATERFALL_NOTICE == _NOTICE
    assert _NOTICE in cells
    # No pari passu sentence describes figures that were split by class.
    assert not any("pari passu)" in c or "comes off the top" in c for c in cells)


def test_workbook_uses_the_current_wording_on_a_stamped_run(tmp_path: Path) -> None:
    cells = _cells(_sheet(tmp_path, stamped=True))
    assert "GP promote" in cells and "Pro rata to capital" in cells
    assert "GP share of tier" not in cells and _NOTICE not in cells
    assert any("comes off the top" in c for c in cells)


@pytest.mark.parametrize("stamped", [True, False])
def test_missing_tier_cells_refuse_in_the_wording_of_their_run(tmp_path: Path, stamped: bool) -> None:
    model = copy.deepcopy(kimpton_model())
    p = copy.deepcopy(model["partnership_engine"])
    p["waterfall_tiers"] = [{"label": "T1", "hurdle_rate": 0.10}]
    p.pop("waterfall_convention", None)
    if stamped:
        p["waterfall_convention"] = "pari_passu"
    model["partnership_engine"] = p
    out = tmp_path / "model.xlsx"
    build_excel("stamp-test", model, out)
    cells = _cells(openpyxl.load_workbook(out)["Partnership"])
    expected = (
        ["not available: tier carries no GP promote", "not available: tier carries no pro rata share"]
        if stamped
        else ["not available: tier carries no GP split", "not available: tier carries no LP split"]
    )
    for text in expected:
        assert text in cells
