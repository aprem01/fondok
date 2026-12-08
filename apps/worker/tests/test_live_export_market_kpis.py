"""The IC deck's Submarket KPIs read the SAME trailing-twelve as the Overview.

Review 10 (important A). ``live_payload._market_kpis`` called
``trailing_12_occ_adr(history)`` on the raw loader history — a mean over
whatever rows the loader kept, RevPAR-only months (occupancy / ADR filled as
0.0) included — while the Overview row reads ``resolve_trailing_12``: the STR
report's stated TTM line first, else the mean of twelve COMPLETE monthly rows.
One hotel, two "trailing twelve" figures. Locked here: the deck KPI equals the
Overview's figure, names its basis, and is omitted when the basis is None.
"""
from __future__ import annotations

import uuid
from pathlib import Path

from app.api import market as market_api
from app.engines.str_forecast import trailing_12_occ_adr
from app.export import live_payload
from app.services import str_forecast_loader
from tests.test_market_overview_trailing_12 import KIMPTON_MONTHS, _blend, _revpar_only

DEAL = str(uuid.uuid4())
TENANT = str(uuid.uuid4())


def _patch(monkeypatch, *, rows, blend) -> None:
    async def blocks(session, *, deal_id, tenant_id, city=None):  # noqa: ARG001
        return {"comp_set": None, "ttm_blend": blend, "demand_growth": None, "supply_growth": None}

    async def history(session, *, deal_id, tenant_id):  # noqa: ARG001
        return rows

    monkeypatch.setattr(market_api, "_market_blocks", blocks)
    monkeypatch.setattr(str_forecast_loader, "load_str_history_for_deal", history)


async def test_deck_kpis_equal_the_overview_figure_on_a_stated_line_with_a_revpar_only_month(monkeypatch) -> None:
    rows = KIMPTON_MONTHS[:11] + [_revpar_only("2025-10", 160.0)]
    blend = market_api.MarketTtmBlendBlock.of(_blend())
    _patch(monkeypatch, rows=rows, blend=blend)

    kpis = await live_payload._market_kpis(None, DEAL, TENANT, city="Miami Beach")  # type: ignore[arg-type]

    occ, adr, basis = market_api.resolve_trailing_12(blend, rows)
    assert basis == "str_ttm"
    assert kpis["Trailing-12 Occupancy"] == f"{occ * 100:.1f}%" == "82.9%"  # type: ignore[operator]
    assert kpis["Trailing-12 ADR"] == f"${adr:,.0f}" == "$233"
    assert kpis["Trailing-12 basis"] == market_api.TRAILING_12_BASIS_LABEL["str_ttm"]
    # The old raw mean (eleven real months + one zero-filled) was a different figure.
    raw = trailing_12_occ_adr(rows)
    assert raw is not None and f"{raw[0] * 100:.1f}%" != kpis["Trailing-12 Occupancy"]


async def test_deck_kpis_use_the_complete_month_mean_when_no_line_is_stated(monkeypatch) -> None:
    rows = [_revpar_only("2024-09", 140.0), _revpar_only("2024-10", 150.0)] + KIMPTON_MONTHS
    _patch(monkeypatch, rows=rows, blend=None)
    kpis = await live_payload._market_kpis(None, DEAL, TENANT, city="Miami Beach")  # type: ignore[arg-type]
    occ, adr, basis = market_api.resolve_trailing_12(None, rows)
    assert basis == "monthly_average"
    assert kpis["Trailing-12 Occupancy"] == f"{occ * 100:.1f}%" == "83.0%"  # type: ignore[operator]
    assert kpis["Trailing-12 ADR"] == f"${adr:,.0f}" == "$229"
    assert kpis["Trailing-12 basis"] == market_api.TRAILING_12_BASIS_LABEL["monthly_average"]


async def test_deck_kpis_omit_the_pair_when_the_basis_is_none(monkeypatch) -> None:
    # Short history (ten complete months, two RevPAR-only) and no stated line.
    _patch(monkeypatch, rows=KIMPTON_MONTHS[:10] + [_revpar_only("2025-09", 150.0), _revpar_only("2025-10", 160.0)], blend=None)
    kpis = await live_payload._market_kpis(None, DEAL, TENANT, city="Miami Beach")  # type: ignore[arg-type]
    assert kpis == {"Submarket": "Miami Beach"}

    # No history at all.
    _patch(monkeypatch, rows=[], blend=None)
    assert await live_payload._market_kpis(None, DEAL, TENANT, city="Miami Beach") == {"Submarket": "Miami Beach"}  # type: ignore[arg-type]


async def test_deck_kpis_omit_the_pair_on_a_failed_read(monkeypatch) -> None:
    async def blocks(session, *, deal_id, tenant_id, city=None):  # noqa: ARG001
        return {"comp_set": None, "ttm_blend": None, "demand_growth": None, "supply_growth": None}

    async def boom(session, *, deal_id, tenant_id):  # noqa: ARG001
        raise RuntimeError("STR table unreachable")

    monkeypatch.setattr(market_api, "_market_blocks", blocks)
    monkeypatch.setattr(str_forecast_loader, "load_str_history_for_deal", boom)
    assert await live_payload._market_kpis(None, DEAL, TENANT, city="Miami Beach") == {"Submarket": "Miami Beach"}  # type: ignore[arg-type]


def _kpi_slide_text(path: Path) -> str:
    from pptx import Presentation

    prs = Presentation(str(path))
    for slide in prs.slides:
        texts = [sh.text_frame.text for sh in slide.shapes if sh.has_text_frame]
        if any("Submarket KPIs" in t for t in texts):
            return "\n".join(texts)
    raise AssertionError("no Submarket KPIs slide in the deck")


def test_kimpton_deck_submarket_kpi_slide_follows_the_overview_rule(tmp_path: Path) -> None:
    """The Kimpton fixture deck, regenerated: the KPI slide prints the Overview's
    trailing-twelve (the stated STR TTM line) with its basis — not a raw mean,
    not the old sample "Occupancy 76.2%" / "ADR (TTM) $312"."""
    from app.export import build_pptx
    from tests.fixtures.kimpton_export_payload import kimpton_deal, kimpton_memo, kimpton_model

    out = build_pptx(kimpton_deal(), kimpton_model(), kimpton_memo(), tmp_path / "presentation.pptx")
    text = _kpi_slide_text(Path(out))
    assert "Trailing-12 Occupancy" in text and "82.9%" in text
    assert "Trailing-12 ADR" in text and "$233" in text
    assert "Trailing-12 basis" in text and market_api.TRAILING_12_BASIS_LABEL["str_ttm"] in text
    assert "76.2%" not in text and "$312" not in text and "RevPAR (TTM)" not in text
