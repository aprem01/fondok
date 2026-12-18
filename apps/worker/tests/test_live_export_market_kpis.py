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


def _never_called(name: str):
    def boom(*args, **kwargs):
        raise AssertionError(f"{name} must not run for the deck's Submarket KPIs")

    return boom


async def _never_awaited(*args, **kwargs):
    raise AssertionError("_market_blocks must not run for the deck's Submarket KPIs")


def _patch(monkeypatch, *, rows, blend, blend_failed: bool = False) -> None:
    """Review 11 (nit E): the deck reads ONLY the two STR helpers — the whole
    Market tab (``_market_blocks``) and the market-study reader are off limits."""
    async def ttm_blend(session, *, deal_id, tenant_id, records=None, inputs=None, caller="market_overview"):
        return market_api.TtmBlendRead(blend=blend, read_failed=blend_failed)

    async def history(session, *, deal_id, tenant_id):
        return rows

    monkeypatch.setattr(market_api, "read_ttm_blend", ttm_blend)
    monkeypatch.setattr(str_forecast_loader, "load_str_history_for_deal", history)
    monkeypatch.setattr(market_api, "_market_blocks", _never_awaited)
    monkeypatch.setattr(market_api, "read_supply_growth", _never_called("read_supply_growth"))
    monkeypatch.setattr(market_api, "read_demand_growth", _never_called("read_demand_growth"))
    monkeypatch.setattr(market_api, "derive_comp_set_from_inputs", _never_called("derive_comp_set_from_inputs"))


async def test_deck_kpis_equal_the_overview_figure_on_a_stated_line_with_a_revpar_only_month(monkeypatch) -> None:
    rows = [*KIMPTON_MONTHS[:11], _revpar_only("2025-10", 160.0)]
    blend = market_api.MarketTtmBlendBlock.of(_blend())
    _patch(monkeypatch, rows=rows, blend=blend)

    kpis = await live_payload._market_kpis(None, DEAL, TENANT, city="Miami Beach")  # type: ignore[arg-type]

    occ, adr, basis = market_api.resolve_trailing_12(blend, rows)
    assert basis == "str_ttm"
    assert kpis["Subject T-12 occupancy"] == f"{occ * 100:.1f}%" == "82.9%"  # type: ignore[operator]
    assert kpis["Subject T-12 ADR"] == f"${adr:,.0f}" == "$233"
    assert kpis["Subject T-12 basis"] == market_api.TRAILING_12_BASIS_DECK_LABEL["str_ttm"]
    # The old raw mean (eleven real months + one zero-filled) was a different figure.
    raw = trailing_12_occ_adr(rows)
    assert raw is not None and f"{raw[0] * 100:.1f}%" != kpis["Subject T-12 occupancy"]


async def test_fon130_the_memo_takes_the_same_trailing_pair_the_slide_prints(monkeypatch) -> None:
    """``trailing_pair`` carries the read's unrounded figures and basis, and stays empty with no basis."""
    blend = market_api.MarketTtmBlendBlock.of(_blend())
    _patch(monkeypatch, rows=KIMPTON_MONTHS, blend=blend)
    pair: dict = {}
    await live_payload._market_kpis(None, DEAL, TENANT, city="Miami Beach", trailing_pair=pair)  # type: ignore[arg-type]
    occ, adr, basis = market_api.resolve_trailing_12(blend, KIMPTON_MONTHS)
    assert pair == {"occupancy": occ, "adr": adr, "basis": basis} and basis == "str_ttm"
    _patch(monkeypatch, rows=[], blend=None)
    none: dict = {}
    await live_payload._market_kpis(None, DEAL, TENANT, city="Miami Beach", trailing_pair=none)  # type: ignore[arg-type]
    assert none == {}


async def test_deck_kpis_use_the_complete_month_mean_when_no_line_is_stated(monkeypatch) -> None:
    rows = [_revpar_only("2024-09", 140.0), _revpar_only("2024-10", 150.0), *KIMPTON_MONTHS]
    _patch(monkeypatch, rows=rows, blend=None)
    kpis = await live_payload._market_kpis(None, DEAL, TENANT, city="Miami Beach")  # type: ignore[arg-type]
    occ, adr, basis = market_api.resolve_trailing_12(None, rows)
    assert basis == "monthly_average"
    assert kpis["Subject T-12 occupancy"] == f"{occ * 100:.1f}%" == "83.0%"  # type: ignore[operator]
    assert kpis["Subject T-12 ADR"] == f"${adr:,.0f}" == "$229"
    assert kpis["Subject T-12 basis"] == market_api.TRAILING_12_BASIS_DECK_LABEL["monthly_average"]


async def test_deck_kpis_refuse_the_pair_with_a_reason_when_the_basis_is_none(monkeypatch) -> None:
    """Review 13 (nit A): short history → `short_history`; no STR source → `no_source`;
    both land in the Refusals sheet. Only a FAILED read is a plain omission."""
    from fondok_schemas.reasons import ReasonCode

    from app.export.presentation import KPI_VALUE_MAX_CHARS_SMALL, kpi_panel_overflow
    from app.export.refusals import collect_refusals

    # Short history (ten complete months, two RevPAR-only) and no stated line.
    _patch(monkeypatch, rows=[*KIMPTON_MONTHS[:10], _revpar_only("2025-09", 150.0), _revpar_only("2025-10", 160.0)], blend=None)
    with collect_refusals() as log:
        kpis = await live_payload._market_kpis(None, DEAL, TENANT, city="Miami Beach")  # type: ignore[arg-type]
    # QA round 6: with no STR blend the comp set is a reasoned refusal row too.
    assert kpis == {
        "Submarket": "Miami Beach",
        live_payload.COMP_SET_PAIR_KEY: f"not available: {live_payload.COMP_SET_NO_SOURCE_DETAIL}",
        live_payload.TRAILING_12_PAIR_KEY: "not available: 10 of 12 monthly STR rows carry both occupancy and ADR",
    }
    assert [(r.code, r.concept) for r in log] == [
        (ReasonCode.NO_SOURCE, "market.comp_set_t12"),
        (ReasonCode.SHORT_HISTORY, "market.trailing_12"),
    ]
    assert log[1].detail == "10 of 12 monthly STR rows carry both occupancy and ADR"
    # Review 14 (important A): the refusal fits the panel — no cut cell, no notes spill, no overflow warning.
    assert kpi_panel_overflow(kpis) == []
    assert len("not available: " + live_payload.trailing_12_short_history_detail(11, 999)) <= KPI_VALUE_MAX_CHARS_SMALL

    # No history at all: answered, no basis → no STR source.
    _patch(monkeypatch, rows=[], blend=None)
    with collect_refusals() as log:
        kpis = await live_payload._market_kpis(None, DEAL, TENANT, city="Miami Beach")  # type: ignore[arg-type]
    assert kpis == {
        "Submarket": "Miami Beach",
        live_payload.COMP_SET_PAIR_KEY: f"not available: {live_payload.COMP_SET_NO_SOURCE_DETAIL}",
        live_payload.TRAILING_12_PAIR_KEY: f"not available: {live_payload.TRAILING_12_NO_SOURCE_DETAIL}",
    }
    assert [(r.code, r.concept) for r in log] == [
        (ReasonCode.NO_SOURCE, "market.comp_set_t12"),
        (ReasonCode.NO_SOURCE, "market.trailing_12"),
    ]
    assert "Subject T-12 basis" not in kpis
    # Review 14 (important A): 85 chars was one over the two-line budget; the no-source cell now fits.
    assert kpi_panel_overflow(kpis) == []
    assert len(kpis[live_payload.TRAILING_12_PAIR_KEY]) <= KPI_VALUE_MAX_CHARS_SMALL
    assert kpis[live_payload.TRAILING_12_PAIR_KEY] == "not available: no STR report — no stated TTM line and no monthly rows"

    # The detail helper: plain count when an older read carries no on-file count.
    assert live_payload.trailing_12_short_history_detail(5, None) == "5 monthly STR rows on file"
    assert live_payload.trailing_12_short_history_detail(1, None) == "1 monthly STR row on file"
    # Review 14 (nit F): singular when ONE row is on file, as the web helper reads.
    assert live_payload.trailing_12_short_history_detail(1, 1) == "1 of 1 monthly STR row carries both occupancy and ADR"
    assert live_payload.trailing_12_short_history_detail(1, 5) == "1 of 5 monthly STR rows carry both occupancy and ADR"


async def test_deck_kpis_omit_the_pair_on_a_failed_read(monkeypatch, caplog) -> None:
    import logging

    from fondok_schemas.reasons import ReasonCode

    async def boom(session, *, deal_id, tenant_id):
        raise RuntimeError("STR table unreachable")

    from app.export.refusals import collect_refusals

    _patch(monkeypatch, rows=[], blend=None)
    monkeypatch.setattr(str_forecast_loader, "load_str_history_for_deal", boom)
    with caplog.at_level(logging.DEBUG), collect_refusals() as log:
        kpis = await live_payload._market_kpis(None, DEAL, TENANT, city="Miami Beach")  # type: ignore[arg-type]
    # The subject pair is the one plain omission (review 13, nit A); the comp set
    # was ANSWERED (no blend) before the history read failed, so its refusal stands.
    assert kpis == {"Submarket": "Miami Beach", live_payload.COMP_SET_PAIR_KEY: f"not available: {live_payload.COMP_SET_NO_SOURCE_DETAIL}",}
    assert [(r.code, r.concept) for r in log] == [(ReasonCode.NO_SOURCE, "market.comp_set_t12")]
    # Review 11 (nit E): the failure is filed under the export caller, not "market_overview".
    messages = [r.getMessage() for r in caplog.records if "trailing-12" in r.getMessage()]
    assert messages and all(m.startswith(live_payload._MARKET_KPI_CALLER) for m in messages)
    assert not any(m.startswith("market_overview") for m in messages)


async def test_deck_kpis_log_a_programming_error_at_warning_not_debug(monkeypatch, caplog) -> None:
    """Review 14 (pre-existing D): the broad except around the trailing-12 block
    logged at DEBUG, so a programming error silently dropped the pair. An injected
    AttributeError now produces ONE WARNING record with the traceback, filed under
    the export caller; the pair is still omitted (never a refusal — nothing was read)."""
    import logging

    from app.export.refusals import collect_refusals

    _patch(monkeypatch, rows=KIMPTON_MONTHS, blend=None)

    async def broken(session, *, deal_id, tenant_id, blend=None, blend_failed=False, caller="market_overview"):
        raise AttributeError("type object 'ReasonCode' has no attribute 'SHORT_HISTORY'")

    monkeypatch.setattr(market_api, "read_trailing_12", broken)
    with caplog.at_level(logging.DEBUG), collect_refusals() as log:
        kpis = await live_payload._market_kpis(None, DEAL, TENANT, city="Miami Beach")  # type: ignore[arg-type]
    # The comp-set row was answered (no blend) before the injected error; the subject pair is omitted.
    assert kpis == {"Submarket": "Miami Beach", live_payload.COMP_SET_PAIR_KEY: f"not available: {live_payload.COMP_SET_NO_SOURCE_DETAIL}",}
    assert [r.concept for r in log] == ["market.comp_set_t12"]
    recs = [r for r in caplog.records if r.name.endswith("live_payload") and "trailing-12" in r.getMessage()]
    assert len(recs) == 1
    assert recs[0].levelno == logging.WARNING
    assert recs[0].getMessage().startswith(live_payload._MARKET_KPI_CALLER)
    assert recs[0].exc_info is not None and recs[0].exc_info[0] is AttributeError


async def test_deck_kpis_omit_the_pair_when_the_blend_could_not_be_read(monkeypatch) -> None:
    """Review 11 (important A, seen from the deck): a failed blend read is never the mean —
    and (review 13, nit A) never a `no_source` / `short_history` refusal either."""
    from app.export.refusals import collect_refusals

    _patch(monkeypatch, rows=KIMPTON_MONTHS, blend=None, blend_failed=True)
    with collect_refusals() as log:
        assert await live_payload._market_kpis(None, DEAL, TENANT, city="Miami Beach") == {"Submarket": "Miami Beach"}  # type: ignore[arg-type]
    assert log == []


async def test_deck_kpis_run_only_the_two_str_reads_not_the_market_tab(monkeypatch) -> None:
    """Review 11 (nit E): with the whole Market tab and the market-study reader
    rigged to raise, the deck still gets its pair — it never calls them."""
    blend = market_api.MarketTtmBlendBlock.of(_blend())
    _patch(monkeypatch, rows=KIMPTON_MONTHS, blend=blend)
    kpis = await live_payload._market_kpis(None, DEAL, TENANT, city="Miami Beach")  # type: ignore[arg-type]
    assert kpis["Subject T-12 occupancy"] == "82.9%" and kpis["Subject T-12 ADR"] == "$233"
    assert kpis["Subject T-12 basis"] == market_api.Trailing12Read(basis="str_ttm").basis_deck_label


def _kpi_slide(path: Path):
    from pptx import Presentation

    prs = Presentation(str(path))
    for slide in prs.slides:
        texts = [sh.text_frame.text for sh in slide.shapes if sh.has_text_frame]
        if any("Submarket KPIs" in t for t in texts):
            return slide, "\n".join(texts)
    raise AssertionError("no Submarket KPIs slide in the deck")


def _kpi_slide_text(path: Path) -> str:
    return _kpi_slide(path)[1]


def _kpi_slide_notes(path: Path) -> str:
    slide, _ = _kpi_slide(path)
    return slide.notes_slide.notes_text_frame.text if slide.has_notes_slide else ""


TRAILING_12_KEYS = ("Subject T-12 occupancy", "Subject T-12 ADR", "Subject T-12 basis")


async def test_kimpton_deck_submarket_kpi_slide_follows_the_overview_rule(monkeypatch, tmp_path: Path) -> None:
    """Review 12 (nit E): the KPI slide is rendered from a REAL `_market_kpis`
    call (patched STR reads: the Kimpton stated line + twelve monthly rows) —
    not from the fixture's hand-typed dict — so drift in the live payload fails
    here. The fixture's own Trailing-12 entries must equal the live ones, so
    the fixture cannot drift either; its other KPIs (RGI, pipeline …) ride along."""
    from app.export import build_pptx
    from tests.fixtures.kimpton_export_payload import kimpton_deal, kimpton_memo, kimpton_model

    _patch(monkeypatch, rows=KIMPTON_MONTHS, blend=market_api.MarketTtmBlendBlock.of(_blend()))
    model = kimpton_model()
    fixture_kpis = dict(model["market"]["kpis"])
    fixture_notes = dict(model["market"]["kpi_notes"])
    live_notes: dict[str, str] = {}
    live = await live_payload._market_kpis(None, DEAL, TENANT, city=fixture_kpis["Submarket"], notes=live_notes)  # type: ignore[arg-type]

    # The live payload's trailing-twelve: the stated line; the slide form of the
    # basis on the row, the worker's full sentence in the notes (review 13, nit B).
    assert live["Subject T-12 occupancy"] == "82.9%" and live["Subject T-12 ADR"] == "$233"
    assert live["Subject T-12 basis"] == market_api.TRAILING_12_BASIS_DECK_LABEL["str_ttm"]
    assert live_notes == {"Subject T-12 basis": market_api.TRAILING_12_BASIS_LABEL["str_ttm"]}
    # The fixture mirrors both exactly (keys and values).
    assert {k: fixture_kpis[k] for k in TRAILING_12_KEYS} == {k: live[k] for k in TRAILING_12_KEYS}
    assert fixture_notes == live_notes

    model["market"]["kpis"] = {**live, **{k: v for k, v in fixture_kpis.items() if k not in live}}
    model["market"]["kpi_notes"] = live_notes
    from app.export.presentation import kpi_panel_overflow

    assert kpi_panel_overflow(model["market"]["kpis"]) == []
    out = build_pptx(kimpton_deal(), model, kimpton_memo(), tmp_path / "presentation.pptx")
    text = _kpi_slide_text(Path(out))
    assert "Subject T-12 occupancy" in text and "82.9%" in text
    assert "Subject T-12 ADR" in text and "$233" in text
    assert "Subject T-12 basis" in text and market_api.TRAILING_12_BASIS_DECK_LABEL["str_ttm"] in text
    assert market_api.TRAILING_12_BASIS_LABEL["str_ttm"] not in text  # the long sentence is not on the slide
    assert market_api.TRAILING_12_BASIS_LABEL["str_ttm"] in _kpi_slide_notes(Path(out))
    # QA round 6: the comp set leads the panel and the indices close it (the fixture mirrors the live shape).
    assert live[live_payload.COMP_SET_T12_OCC_KEY] == "75.5%" and live[live_payload.COMP_SET_T12_ADR_KEY] == "$212"
    assert live[live_payload.COMP_SET_T12_REVPAR_KEY] == "$160"
    assert "Comp set T-12 occupancy" in text and "75.5%" in text and "$212" in text and "$160" in text
    assert "RGI (RevPAR index)" in text and "120.9" in text
    assert fixture_kpis == live
    assert "76.2%" not in text and "$312" not in text and "$238" not in text


def test_kimpton_fixture_deck_renders_its_kpi_slide(tmp_path: Path) -> None:
    """The renderer alone: the static fixture round-trips through `build_pptx`
    (kept separate from the live-payload test above)."""
    from app.export import build_pptx
    from tests.fixtures.kimpton_export_payload import kimpton_deal, kimpton_memo, kimpton_model

    out = build_pptx(kimpton_deal(), kimpton_model(), kimpton_memo(), tmp_path / "presentation.pptx")
    text = _kpi_slide_text(Path(out))
    assert "Subject T-12 occupancy" in text and "82.9%" in text
    assert "Subject T-12 ADR" in text and "$233" in text
    assert "Subject T-12 basis" in text and market_api.TRAILING_12_BASIS_DECK_LABEL["str_ttm"] in text
    assert market_api.TRAILING_12_BASIS_LABEL["str_ttm"] in _kpi_slide_notes(Path(out))


# ── Review 13 (nit B): the KPI panel's geometry is checked, not assumed ──────


def test_kpi_panel_geometry_rows_times_step_stay_inside_the_panel() -> None:
    from app.export import presentation as pp

    bottom = pp.KPI_PANEL_TOP + pp.KPI_PANEL_HEIGHT
    last_row_bottom = pp.KPI_ROW_TOP + (pp.KPI_PANEL_MAX_ROWS - 1) * pp.KPI_ROW_STEP + pp.KPI_ROW_HEIGHT
    assert last_row_bottom <= bottom < last_row_bottom + pp.KPI_ROW_STEP  # max rows is the most that fit
    assert pp.KPI_PANEL_MAX_ROWS == 11
    # The deck forms fit one line; the full sentences would not.
    for short in market_api.TRAILING_12_BASIS_DECK_LABEL.values():
        assert len(short) <= pp.KPI_VALUE_MAX_CHARS
    for long in market_api.TRAILING_12_BASIS_LABEL.values():
        assert len(long) > pp.KPI_VALUE_MAX_CHARS
    # Review 14 (important B): neither form claims a twelve-MONTH window — the
    # mean is over a count of rows (review 7, nit E).
    import re

    for label in (*market_api.TRAILING_12_BASIS_DECK_LABEL.values(), *market_api.TRAILING_12_BASIS_LABEL.values()):
        assert not re.search(r"\d+-month", label), label
    # Review 15 (nit B): the short form keeps the "complete rows" qualifier the
    # long label, the web label and the methodology carry.
    short_mean = market_api.TRAILING_12_BASIS_DECK_LABEL["monthly_average"]
    assert short_mean == "mean of 12 complete STR rows"
    assert re.search(r"complete|both", short_mean)
    assert short_mean != market_api.TRAILING_12_BASIS_LABEL["monthly_average"]
    assert set(market_api.TRAILING_12_BASIS_DECK_LABEL) == set(market_api.TRAILING_12_BASIS_LABEL)
    fits = {f"K{i}": "v" for i in range(pp.KPI_PANEL_MAX_ROWS)}
    assert pp.kpi_panel_overflow(fits) == []
    assert pp.kpi_panel_overflow({**fits, "one more": "v"}) == [f"{pp.KPI_PANEL_MAX_ROWS + 1} KPI rows; the panel holds {pp.KPI_PANEL_MAX_ROWS}"]
    assert pp.kpi_panel_overflow({"K": "x" * (pp.KPI_VALUE_MAX_CHARS_SMALL + 1)})[0].startswith("'K': value of")


def test_kpi_panel_overflow_rows_and_overlong_values_go_to_the_notes(tmp_path: Path) -> None:
    from app.export import build_pptx
    from app.export import presentation as pp
    from tests.fixtures.kimpton_export_payload import kimpton_deal, kimpton_memo, kimpton_model

    model = kimpton_model()
    long_value = "L" * (pp.KPI_VALUE_MAX_CHARS_SMALL + 20)
    kpis = {f"Row {i}": f"v{i}" for i in range(pp.KPI_PANEL_MAX_ROWS)}
    kpis["Row long"] = long_value  # the 12th row — past the panel
    kpis["Row 0"] = long_value  # an overlong value on a visible row
    model["market"] = {"kpis": kpis, "kpi_notes": {}}
    out = build_pptx(kimpton_deal(), model, kimpton_memo(), tmp_path / "presentation.pptx")
    text, notes = _kpi_slide_text(Path(out)), _kpi_slide_notes(Path(out))
    assert "Row long" not in text and f"Not shown on the slide (panel full) — Row long: {long_value}" in notes
    assert long_value not in text and f"Row 0: {long_value}" in notes
    assert "L" * (pp.KPI_VALUE_MAX_CHARS_SMALL - 1) + "…" in text
    assert "76.2%" not in text and "$312" not in text and "RevPAR (TTM)" not in text


# ── Review 12 (nit C): a half-stated TTM line refuses the missing metric with a reason ──


async def test_deck_kpis_on_a_half_stated_line_refuse_the_missing_metric_with_its_reason(monkeypatch) -> None:
    no_adr = market_api.MarketTtmBlendBlock.of(_blend(subject_adr_usd=None))
    _patch(monkeypatch, rows=KIMPTON_MONTHS, blend=no_adr)
    kpis = await live_payload._market_kpis(None, DEAL, TENANT, city="Miami Beach")  # type: ignore[arg-type]
    assert kpis["Subject T-12 occupancy"] == "82.9%"
    assert kpis["Subject T-12 ADR"] == f"not available: {live_payload.TRAILING_12_HALF_STATED['adr']}" == "not available: the TTM line states no ADR"
    assert kpis["Subject T-12 basis"] == market_api.Trailing12Read(basis="str_ttm").basis_deck_label
    assert "$229" not in str(kpis)  # never the monthly mean for the missing half

    no_occ = market_api.MarketTtmBlendBlock.of(_blend(subject_occupancy_pct=None))
    _patch(monkeypatch, rows=KIMPTON_MONTHS, blend=no_occ)
    kpis = await live_payload._market_kpis(None, DEAL, TENANT, city="Miami Beach")  # type: ignore[arg-type]
    assert kpis["Subject T-12 occupancy"] == "not available: the TTM line states no occupancy"
    assert kpis["Subject T-12 ADR"] == "$233"
    # QA round 6: comp set first, the subject's pair labelled as such, the indices last.
    assert list(kpis) == [
        "Submarket",
        live_payload.COMP_SET_T12_OCC_KEY, live_payload.COMP_SET_T12_ADR_KEY, live_payload.COMP_SET_T12_REVPAR_KEY,
        "Subject T-12 occupancy", "Subject T-12 ADR", "Subject T-12 basis",
        *live_payload.PENETRATION_KEYS.values(),
    ]

    # A fully stated line and the monthly-average basis carry no SUBJECT refusal.
    def subject_refusals(kpis: dict) -> list[str]:
        return [k for k, v in kpis.items() if k.startswith("Subject") and "not available" in str(v)]

    _patch(monkeypatch, rows=KIMPTON_MONTHS, blend=market_api.MarketTtmBlendBlock.of(_blend()))
    assert "not available" not in str(await live_payload._market_kpis(None, DEAL, TENANT, city="Miami Beach"))  # type: ignore[arg-type]
    _patch(monkeypatch, rows=KIMPTON_MONTHS, blend=None)
    assert subject_refusals(await live_payload._market_kpis(None, DEAL, TENANT, city="Miami Beach")) == []  # type: ignore[arg-type]


async def test_deck_slide_prints_the_half_stated_note(monkeypatch, tmp_path: Path) -> None:
    from app.export import build_pptx
    from tests.fixtures.kimpton_export_payload import kimpton_deal, kimpton_memo, kimpton_model

    _patch(monkeypatch, rows=KIMPTON_MONTHS, blend=market_api.MarketTtmBlendBlock.of(_blend(subject_adr_usd=None)))
    kpis = await live_payload._market_kpis(None, DEAL, TENANT, city="Miami Beach / South Beach, FL")  # type: ignore[arg-type]
    model = kimpton_model()
    model["market"]["kpis"] = kpis
    out = build_pptx(kimpton_deal(), model, kimpton_memo(), tmp_path / "presentation.pptx")
    text = _kpi_slide_text(Path(out))
    assert "82.9%" in text
    assert "not available: the TTM line states no ADR" in text
    assert market_api.TRAILING_12_BASIS_DECK_LABEL["str_ttm"] in text
    assert "$233" not in text and "$229" not in text
