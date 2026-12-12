"""FON-61 E-008 — the LIVE field names of the two production CoStar extractions.

Both reports on the tester's deal were routed MARKET_STUDY and extracted
by the generic extractor before ``market_study.md`` existed, so their data
sits under the closest prefixes the LLM knew — not the canonical
``market_study.trend.*`` / ``market_study.supply.*`` paths. The paths below
are verbatim from those two extractions (coordinator pull, Oct 2026):

* Document A — "Miami Beach-Hospitality-Submarket-2025-12-10" (submarket
  report): ``pnl_benchmark.market.(demand|supply)_change_<YYYY>_(annual|q[1-4]|forecast)``,
  ``property_overview.rooms_under_construction_{count,total}``,
  ``property_overview.under_construction_pct_of_(existing_)inventory``,
  ``property_overview.final_planning_rooms(_total)``,
  ``property_overview.pipeline_hotel_<n>_{name,keys,expected_open,tier,developer}``,
  ``ttm_performance.subject.rooms_under_construction``, per-segment
  ``ttm_performance.segment.<scale>.under_construction``.
* Document B — "Miami Beach Supply 12.10.25.xlsx" (pipeline export,
  MULTI-market): ``market_study.pipeline.<slug>.{name,market,submarket,keys,status,...}``.

Locked here: those paths resolve; the export is filtered to the deal's
market BEFORE any sum; the report's own "% of inventory" beats a computed
share; annual beats quarterly; a forecast is shown as forecast, never as
the value; no match → ``no_source`` naming the market and the file.

Pure unit tests — no DB, no LLM, no I/O.
"""

from __future__ import annotations

from typing import Any

from app.services.market_fields import FieldRow
from app.services.market_study_reader import (
    REASON_LISTED_WITHOUT_COUNTS,
    REASON_NO_DOCUMENT,
    REASON_NO_SOURCE,
    STAGE_ROW_KEY,
    market_terms_from_rows,
    multi_market_export_docs,
    read_demand_growth,
    read_supply_growth,
    stated_zero_summed_sentence,
)

AS_OF = 2026
DOC_A = "Miami Beach-Hospitality-Submarket-2025-12-10"
DOC_B = "Miami Beach Supply 12.10.25.xlsx"


def _row(name: str, value: Any, *, doc: str = DOC_A, unit: str | None = None, page: int | None = 3) -> FieldRow:
    doc_id = "doc-a" if doc == DOC_A else "doc-b"
    return FieldRow(
        field_name=name, value=value, unit=unit, page=page, doc_name=doc,
        doc_id=doc_id, extraction_id=f"ext-{doc_id}", doc_type="MARKET_STUDY",
    )


# ─────────────────────────── Document A, verbatim ───────────────────────────

DOC_A_ROWS: list[FieldRow] = [
    _row("property_overview.submarket", "Miami Beach", page=1),
    _row("property_overview.market", "Miami, FL", page=1),
    # Trend — fractions, annual / quarterly / forecast.
    _row("pnl_benchmark.market.demand_change_2020_annual", -0.35, page=6),
    _row("pnl_benchmark.market.demand_change_2021_annual", 0.40, page=6),
    _row("pnl_benchmark.market.demand_change_2021_q2", 0.80, page=6),
    _row("pnl_benchmark.market.demand_change_2021_q3", 0.30, page=6),
    _row("pnl_benchmark.market.demand_change_2021_q4", 0.20, page=6),
    _row("pnl_benchmark.market.demand_change_2022_annual", 0.25, page=6),
    _row("pnl_benchmark.market.demand_change_2026_forecast", 0.05, page=6),
    _row("pnl_benchmark.market.supply_change_2020_annual", 0.02, page=6),
    _row("pnl_benchmark.market.supply_change_2021_annual", 0.10, page=6),
    _row("pnl_benchmark.market.supply_change_2021_q4", 0.04, page=6),
    _row("pnl_benchmark.market.supply_change_2022_annual", 0.15, page=6),
    _row("pnl_benchmark.market.supply_change_2026_forecast", 0.05, page=6),
    # TTM levels (not growth by themselves).
    _row("ttm_performance.subject.demand_room_nights", 5_500_000, page=3),
    _row("ttm_performance.subject.supply_room_nights", 7_700_000, page=3),
    # Pipeline headline (p.3 and the p.15 repeat).
    _row("property_overview.rooms_under_construction_count", 1300, page=3),
    _row("property_overview.hotels_under_construction_count", 4, page=3),
    _row("property_overview.under_construction_pct_of_inventory", 0.057, page=3),
    _row("property_overview.final_planning_rooms", 1300, page=3),
    _row("property_overview.final_planning_projects_count", 7, page=3),
    _row("property_overview.rooms_under_construction_total", 1300, page=15),
    _row("property_overview.under_construction_pct_of_existing_inventory", 0.057, page=15),
    _row("property_overview.final_planning_rooms_total", 1300, page=15),
    _row("ttm_performance.subject.rooms_under_construction", 1326, page=4),
    _row("ttm_performance.segment.upscale.under_construction", 600, page=4),
    _row("ttm_performance.segment.luxury.under_construction", 726, page=4),
    # The report's own pipeline list (no status column).
    _row("property_overview.pipeline_hotel_1_name", "Shore Club Miami Beach", page=15),
    _row("property_overview.pipeline_hotel_1_keys", 100, page=15),
    _row("property_overview.pipeline_hotel_1_expected_open", "2026-06", page=15),
    _row("property_overview.pipeline_hotel_1_tier", "Luxury", page=15),
    _row("property_overview.pipeline_hotel_1_developer", "Witkoff", page=15),
    _row("property_overview.pipeline_hotel_2_name", "Aman Miami Beach", page=15),
    _row("property_overview.pipeline_hotel_2_keys", 56, page=15),
]

# ─────────────────────────── Document B, verbatim shape ───────────────────────────


def _export_hotel(slug: str, *, name: str, market: str, submarket: str, keys: int, status: str) -> list[FieldRow]:
    p = f"market_study.pipeline.{slug}"
    return [
        _row(f"{p}.name", name, doc=DOC_B, page=1),
        _row(f"{p}.market", market, doc=DOC_B, page=1),
        _row(f"{p}.submarket", submarket, doc=DOC_B, page=1),
        _row(f"{p}.keys", keys, doc=DOC_B, unit="keys", page=1),
        _row(f"{p}.brand", "Independent", doc=DOC_B, page=1),
        _row(f"{p}.scale", "Luxury", doc=DOC_B, page=1),
        _row(f"{p}.status", status, doc=DOC_B, page=1),
        _row(f"{p}.year_built", 2026, doc=DOC_B, page=1),
        _row(f"{p}.address", "1 Ocean Dr", doc=DOC_B, page=1),
        _row(f"{p}.stories", 12, doc=DOC_B, page=1),
    ]


DOC_B_ROWS: list[FieldRow] = [
    *_export_hotel("shore_club", name="Shore Club", market="Miami, FL", submarket="Miami Beach", keys=100, status="Under Construction"),
    *_export_hotel("aman_miami_beach", name="Aman Miami Beach", market="Miami, FL", submarket="Miami Beach", keys=56, status="Under Construction"),
    *_export_hotel("raleigh", name="The Raleigh", market="Miami, FL", submarket="Miami Beach", keys=60, status="Final Planning"),
    *_export_hotel("downtown_miami_x", name="Downtown Miami Hotel", market="Miami, FL", submarket="Downtown Miami", keys=300, status="Under Construction"),
    *_export_hotel("boston_seaport", name="Seaport Hotel", market="Boston, MA", submarket="Seaport", keys=400, status="Under Construction"),
    *_export_hotel("tampa_water", name="Water Street Hotel", market="Tampa Bay, FL", submarket="Downtown Tampa", keys=250, status="Final Planning"),
    *_export_hotel("san_diego_bay", name="Bayfront Hotel", market="San Diego, CA", submarket="Downtown San Diego", keys=500, status="Under Construction"),
]


# ─────────────────────────── demand (Document A) ───────────────────────────


def test_demand_growth_reads_pnl_benchmark_market_annual_and_shows_forecast_apart() -> None:
    g = read_demand_growth(DOC_A_ROWS, has_documents=True, as_of_year=AS_OF)
    assert g.value_pct == 25.0  # 0.25 fraction → +25.0%
    assert g.period_label == "2022"  # latest ANNUAL actual, not 2021 Q4
    assert g.basis == "reported" and g.reason is None
    assert g.inputs[0].field_name == "pnl_benchmark.market.demand_change_2022_annual"
    assert g.inputs[0].doc_name == DOC_A and g.inputs[0].page == 6
    assert g.forecast_pct == 5.0 and g.forecast_label == "2026 forecast"
    assert g.forecast_input is not None
    assert g.forecast_input.field_name == "pnl_benchmark.market.demand_change_2026_forecast"


def test_demand_growth_annual_beats_a_later_quarterly() -> None:
    rows = [
        _row("pnl_benchmark.market.demand_change_2021_annual", 0.40),
        _row("pnl_benchmark.market.demand_change_2022_q1", 0.12),
        _row("pnl_benchmark.market.demand_change_2022_q2", 0.09),
    ]
    g = read_demand_growth(rows, has_documents=True, as_of_year=AS_OF)
    assert g.value_pct == 40.0 and g.period_label == "2021"


def test_demand_growth_quarterly_is_used_when_no_annual_exists_and_labelled() -> None:
    rows = [
        _row("pnl_benchmark.market.demand_change_2021_q3", 0.30),
        _row("pnl_benchmark.market.demand_change_2021_q4", 0.20),
    ]
    g = read_demand_growth(rows, has_documents=True, as_of_year=AS_OF)
    assert g.value_pct == 20.0 and g.period_label == "2021 Q4"


def test_demand_growth_forecast_only_is_labelled_forecast_and_ttm_levels_are_not_growth() -> None:
    rows = [
        _row("pnl_benchmark.market.demand_change_2026_forecast", 0.05),
        _row("ttm_performance.subject.demand_room_nights", 5_500_000),
    ]
    g = read_demand_growth(rows, has_documents=True, as_of_year=AS_OF)
    # No actual: the series has one level only, so the value is None and the
    # forecast is carried separately — never promoted to the value.
    assert g.value_pct is None and g.reason == REASON_NO_SOURCE
    assert g.forecast_pct == 5.0 and g.forecast_label == "2026 forecast"


# ─────────────────────────── supply (Document A) ───────────────────────────


def test_supply_growth_doc_a_reported_share_wins_rooms_are_the_numerator() -> None:
    s = read_supply_growth(DOC_A_ROWS, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    # No explicit existing-inventory rooms field in the report → None, and
    # the share is the report's own 5.7% (not rooms ÷ anything).
    assert s.existing_rooms is None
    assert s.under_construction_rooms == 1300
    assert s.under_construction_pct == 5.7
    assert s.under_construction_pct_basis == "reported"
    assert s.final_planning_rooms == 1300
    assert s.final_planning_pct is None and s.final_planning_pct_basis is None
    # Review pass 18: the p.15 list's two projects print no status — shown,
    # counted in no stage, and said (they were dropped silently before).
    assert s.reason is None
    assert s.detail == (
        "Stage not read for 2 listed projects (no status): they are shown without a status and counted in no stage."
    )
    assert s.stage_unread_rows == 2
    names = [r.field_name for r in s.inputs]
    assert "property_overview.rooms_under_construction_count" in names  # p.3 headline first
    assert "property_overview.under_construction_pct_of_inventory" in names
    assert "property_overview.final_planning_rooms" in names
    # Counts of hotels / projects and the per-segment split never pose as rooms.
    assert "property_overview.hotels_under_construction_count" not in names
    assert "property_overview.final_planning_projects_count" not in names
    assert not any("segment" in n for n in names)
    # Reported supply change: latest annual actual + the forecast apart.
    assert s.reported_supply_change_pct == 15.0 and s.reported_supply_change_period == "2022"
    assert s.forecast_supply_change_pct == 5.0 and s.forecast_supply_change_period == "2026 forecast"
    # The report's own pipeline list is surfaced (no status → listed, not summed).
    listed = {h.name: h for h in (s.pipeline_hotels or [])}
    assert listed["Shore Club Miami Beach"].keys == 100
    assert listed["Shore Club Miami Beach"].expected_open == "2026-06"
    assert listed["Shore Club Miami Beach"].bucket is None
    assert s.pipeline_filter is None  # no export in this set


def test_supply_growth_doc_a_without_headline_falls_back_to_subject_rooms_under_construction() -> None:
    rows = [r for r in DOC_A_ROWS if "property_overview.rooms_under_construction" not in r.field_name]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.under_construction_rooms == 1326
    assert s.inputs[0].field_name == "ttm_performance.subject.rooms_under_construction"


def test_supply_growth_computed_share_when_report_states_inventory_but_no_pct() -> None:
    rows = [
        _row("property_overview.existing_inventory_rooms", 22_800),
        _row("property_overview.rooms_under_construction_total", 1300),
        _row("property_overview.final_planning_rooms_total", 1300),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF)
    assert s.existing_rooms == 22_800
    assert s.under_construction_pct == round(1300 / 22_800 * 100, 4)
    assert s.under_construction_pct_basis == "computed"
    assert s.final_planning_pct == round(1300 / 22_800 * 100, 4)
    assert s.final_planning_pct_basis == "computed"


def test_supply_growth_reported_share_beats_computed_when_both_exist() -> None:
    rows = [
        _row("property_overview.existing_inventory_rooms", 20_000),
        _row("property_overview.rooms_under_construction_total", 1300),
        _row("property_overview.under_construction_pct_of_inventory", 0.057),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF)
    assert s.under_construction_pct == 5.7  # not 6.5 (1300 ÷ 20,000)
    assert s.under_construction_pct_basis == "reported"


# ─────────────────────────── pipeline export (Document B) ───────────────────────────


def test_export_is_filtered_to_the_deal_market_before_summing() -> None:
    s = read_supply_growth(DOC_B_ROWS, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    # Only the Miami Beach rows: 100 + 56 under construction; 60 final planning.
    assert s.under_construction_rooms == 156
    assert s.final_planning_rooms == 60
    hotels = s.pipeline_hotels or []
    assert sorted(h.name for h in hotels) == ["Aman Miami Beach", "Shore Club", "The Raleigh"]
    assert all(h.submarket == "Miami Beach" for h in hotels)
    assert {h.bucket for h in hotels} == {"under_construction", "final_planning"}
    f = s.pipeline_filter
    assert f is not None
    assert (f.matched, f.total) == (3, 7)
    assert f.doc_name == DOC_B and f.terms == ["miami beach"] and f.note is None
    # Boston / Tampa / San Diego / Downtown Miami never reach a sum.
    assert all(r.doc_name == DOC_B for r in s.inputs if r.field_name.startswith("market_study.pipeline."))
    assert {r.field_name for r in s.inputs} == {
        "market_study.pipeline.shore_club.keys",
        "market_study.pipeline.aman_miami_beach.keys",
        "market_study.pipeline.raleigh.keys",
    }
    # No inventory in the export → the share is unavailable and says why.
    assert s.under_construction_pct is None and s.reason == REASON_NO_SOURCE
    assert "existing submarket inventory not in the uploaded reports" in (s.detail or "")


def test_export_market_filter_is_case_insensitive_and_matches_market_column_too() -> None:
    s = read_supply_growth(DOC_B_ROWS, has_documents=True, as_of_year=AS_OF, market_terms=["boston, ma"])
    assert s.under_construction_rooms == 400
    assert [h.name for h in (s.pipeline_hotels or [])] == ["Seaport Hotel"]


def test_export_with_no_matching_rows_reports_no_source_naming_market_and_file() -> None:
    s = read_supply_growth(DOC_B_ROWS, has_documents=True, as_of_year=AS_OF, market_terms=["Austin"])
    assert s.under_construction_rooms is None and s.pipeline_hotels == []
    assert s.reason == REASON_NO_SOURCE
    assert f"no pipeline rows for Austin in {DOC_B}" in (s.detail or "")
    assert s.pipeline_filter is not None and s.pipeline_filter.matched == 0


def test_export_is_never_summed_without_a_market_to_filter_by() -> None:
    s = read_supply_growth(DOC_B_ROWS, has_documents=True, as_of_year=AS_OF, market_terms=[])
    assert s.under_construction_rooms is None
    assert s.pipeline_filter is not None and s.pipeline_filter.matched == 0
    assert "No deal market to filter" in (s.detail or "")


def test_export_without_geo_columns_is_never_taken_as_the_deals_market() -> None:
    """FON-60 (Sam 2026-11-16) — an export row that names no market is not
    the deal's supply: nothing is listed or summed, and the filter line
    says the export names no market for its rows. (Before: "all N rows
    were taken as the deal's market" — which put Home2 Suites San Diego and
    Bally's Chicago in Miami Beach's pipeline.)"""
    rows = [
        _row("market_study.pipeline.a.name", "A", doc=DOC_B),
        _row("market_study.pipeline.a.keys", 120, doc=DOC_B),
        _row("market_study.pipeline.a.status", "Under Construction", doc=DOC_B),
        _row("market_study.pipeline.b.name", "B", doc=DOC_B),
        _row("market_study.pipeline.b.keys", 80, doc=DOC_B),
        _row("market_study.pipeline.b.status", "Final Planning", doc=DOC_B),
        _row("market_study.pipeline.c.name", "C (open)", doc=DOC_B),
        _row("market_study.pipeline.c.keys", 500, doc=DOC_B),
        _row("market_study.pipeline.c.status", "Completed", doc=DOC_B),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.under_construction_rooms is None and s.final_planning_rooms is None
    assert s.pipeline_hotels == []
    assert s.pipeline_filter is not None
    assert s.pipeline_filter.market_unknown_rows == 3 and s.pipeline_filter.matched == 0
    assert s.pipeline_filter.note == (
        f"{DOC_B} names no market for any of its 3 pipeline rows; none was counted as Miami Beach supply."
    )


# ─────────────────────────── both documents together ───────────────────────────


def test_both_documents_report_total_wins_and_export_rows_are_listed() -> None:
    rows = [*DOC_A_ROWS, *DOC_B_ROWS]
    terms = ["Miami Beach", *market_terms_from_rows(rows)]
    assert market_terms_from_rows(rows) == ["Miami Beach"]  # export columns are not terms
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=terms)
    # The submarket report's own totals are the headline; the export is the list.
    assert s.under_construction_rooms == 1300 and s.final_planning_rooms == 1300
    assert s.under_construction_pct == 5.7 and s.under_construction_pct_basis == "reported"
    assert s.reason is None
    names = {h.name for h in (s.pipeline_hotels or [])}
    assert {"Shore Club", "Aman Miami Beach", "The Raleigh", "Shore Club Miami Beach"} <= names
    assert "Seaport Hotel" not in names and "Downtown Miami Hotel" not in names
    assert s.pipeline_filter is not None and (s.pipeline_filter.matched, s.pipeline_filter.total) == (3, 7)


# ─────────────────────── unit guard: deltas are not rates ───────────────────────
#
# Live (2026-10-07): Demand growth showed "-35,997 · reported, 2025" from
# ``cbre_horizons.overall_supply.2025_ytd.demand_change = -35997`` (p.24) —
# a room-night delta ranked as the latest annual actual; supply change
# likewise showed 48,998. With the guard the document resolves to the 2022
# annual fractions and the deltas are surfaced as levels with provenance.

CBRE_DELTA_ROWS: list[FieldRow] = [
    _row("cbre_horizons.overall_supply.2025_ytd.demand_change", -35997, page=24),
    _row("cbre_horizons.overall_supply.2025_ytd.supply_change", 48998, page=24),
]


def test_room_night_deltas_are_levels_never_the_growth_rate() -> None:
    rows = [*DOC_A_ROWS, *CBRE_DELTA_ROWS]
    g = read_demand_growth(rows, has_documents=True, as_of_year=AS_OF)
    assert g.value_pct == 25.0 and g.period_label == "2022" and g.basis == "reported"
    assert g.inputs[0].field_name == "pnl_benchmark.market.demand_change_2022_annual"
    assert g.forecast_pct == 5.0 and g.forecast_label == "2026 forecast"
    assert g.forecast_input is not None
    assert g.forecast_input.field_name == "pnl_benchmark.market.demand_change_2026_forecast"
    assert g.demand_room_nights_change is not None
    assert g.demand_room_nights_change.field_name == "cbre_horizons.overall_supply.2025_ytd.demand_change"
    assert g.demand_room_nights_change.value == -35997
    assert g.demand_room_nights_change.page == 24 and g.demand_room_nights_change.doc_name == DOC_A
    # A ``2025_ytd`` row is a partial year — labelled "2025 YTD", never "2025".
    assert g.demand_room_nights_change_period == "2025 YTD"

    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.reported_supply_change_pct == 15.0 and s.reported_supply_change_period == "2022"
    assert s.forecast_supply_change_pct == 5.0 and s.forecast_supply_change_period == "2026 forecast"
    assert s.supply_rooms_change is not None
    assert s.supply_rooms_change.field_name == "cbre_horizons.overall_supply.2025_ytd.supply_change"
    assert s.supply_rooms_change.value == 48998 and s.supply_rooms_change.page == 24
    assert s.supply_rooms_change_period == "2025 YTD"
    # The delta row is never one of the rate's inputs.
    assert all(r.field_name != "cbre_horizons.overall_supply.2025_ytd.supply_change" for r in s.inputs)
    assert any(r.field_name == "pnl_benchmark.market.supply_change_2022_annual" for r in s.inputs)


def test_unit_guard_fraction_percent_hint_and_delta_boundaries() -> None:
    def demand(row: FieldRow) -> Any:
        return read_demand_growth([row], has_documents=True, as_of_year=AS_OF)

    # A fraction (|v| ≤ 1.5) is always a rate.
    assert demand(_row("pnl_benchmark.market.demand_change_2024_annual", 0.48)).value_pct == 48.0
    assert demand(_row("pnl_benchmark.market.demand_change_2024_annual", -0.35)).value_pct == -35.0
    # A percent-sized number is a rate only with a % / pct hint — unit, path or raw text.
    for row in (
        _row("pnl_benchmark.market.demand_change_2024_annual", 48, unit="pct"),
        _row("pnl_benchmark.market.demand_change_pct_2024_annual", 48),
        _row("pnl_benchmark.market.demand_change_2024_annual", "48%"),
    ):
        assert demand(row).value_pct == 48.0, row.field_name
    # Without a hint it is an absolute delta: no rate, the level surfaced instead.
    g = demand(_row("pnl_benchmark.market.demand_change_2024_annual", 48))
    assert g.value_pct is None and g.reason == REASON_NO_SOURCE
    assert g.demand_room_nights_change is not None and g.demand_room_nights_change.value == 48
    assert g.demand_room_nights_change_period == "2024"
    # Above 150 a hint does not rescue it.
    g = demand(_row("pnl_benchmark.market.demand_change_2024_annual", 480, unit="pct"))
    assert g.value_pct is None and g.demand_room_nights_change is not None
    # A forecast-tagged delta is not surfaced as the actual level either.
    g = demand(_row("pnl_benchmark.market.demand_change_2027_forecast", -35997))
    assert g.value_pct is None and g.forecast_pct is None and g.demand_room_nights_change is None


# ─────────────── the LIVE export: 30 rows, 3 with a market, 27 unknown ───────────────
#
# ``pipeline_filter.terms`` was ["miami beach", "miami beach hospitality
# capital submarket", "miami airport"] — "miami airport" came from the Supply
# export's OWN ``property_overview.submarket`` (a mis-read header on a
# multi-market file). Only 3 of its 30 rows carry a ``market`` ('Boston, MA',
# 'Tampa Bay, FL', 'Miami') / ``submarket`` ('Cambridge/Waltham', 'St
# Petersburg', 'Miami Airport'); the other 27 carry neither.


def _export_hotel_without_geo(slug: str, *, name: str, keys: int, status: str) -> list[FieldRow]:
    p = f"market_study.pipeline.{slug}"
    return [
        _row(f"{p}.name", name, doc=DOC_B, page=1),
        _row(f"{p}.keys", keys, doc=DOC_B, unit="keys", page=1),
        _row(f"{p}.status", status, doc=DOC_B, page=1),
    ]


LIVE_SUBMARKET_HEADER: list[FieldRow] = [
    _row("property_overview.submarket", "Miami Beach Hospitality Capital Submarket", page=1),
]
LIVE_EXPORT_ROWS: list[FieldRow] = [
    _row("property_overview.submarket", "Miami Airport", doc=DOC_B, page=1),  # the export's own header
    *_export_hotel("cambridge_x", name="Cambridge Hotel", market="Boston, MA", submarket="Cambridge/Waltham", keys=200, status="Under Construction"),
    *_export_hotel("st_pete_x", name="St Pete Hotel", market="Tampa Bay, FL", submarket="St Petersburg", keys=150, status="Final Planning"),
    *_export_hotel("airport_x", name="Airport Hotel", market="Miami", submarket="Miami Airport", keys=180, status="Under Construction"),
    *[
        r
        for i in range(27)
        for r in _export_hotel_without_geo(f"row_{i}", name=f"Project {i}", keys=100 + i, status="Under Construction")
    ],
]


def test_live_export_unknown_rows_are_reported_and_miami_airport_never_matches_miami_beach() -> None:
    rows = [*LIVE_SUBMARKET_HEADER, *LIVE_EXPORT_ROWS]
    # The export's self-stated submarket is NOT a term (multi-market file).
    assert multi_market_export_docs(rows) == {"doc-b"}
    assert market_terms_from_rows(rows) == ["Miami Beach Hospitality Capital Submarket"]
    terms = ["Miami Beach", *market_terms_from_rows(rows)]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=terms)
    f = s.pipeline_filter
    assert f is not None
    assert f.terms == ["miami beach", "miami beach hospitality capital submarket"]
    assert (f.matched, f.total, f.market_unknown_rows) == (0, 30, 27)
    assert f.doc_name == DOC_B
    assert f.note == (
        f"no pipeline rows for Miami Beach in {DOC_B} "
        "(27 of 30 rows carry no market or submarket and were not counted)"
    )
    assert s.pipeline_hotels == [] and s.under_construction_rooms is None
    assert s.reason == REASON_NO_SOURCE
    assert f"no pipeline rows for Miami Beach in {DOC_B}" in (s.detail or "") and "27 of 30" in (s.detail or "")


def test_live_export_unknown_rows_stay_uncounted_when_another_market_matches() -> None:
    s = read_supply_growth(LIVE_EXPORT_ROWS, has_documents=True, as_of_year=AS_OF, market_terms=["Boston, MA"])
    f = s.pipeline_filter
    assert f is not None and (f.matched, f.total, f.market_unknown_rows) == (1, 30, 27)
    assert [h.name for h in (s.pipeline_hotels or [])] == ["Cambridge Hotel"]
    assert s.under_construction_rooms == 200  # the 27 unknown rows are never summed
    assert f.note == f"27 of 30 rows carry no market or submarket and were not counted in {DOC_B}."


def test_single_market_export_keeps_its_own_submarket_as_a_term() -> None:
    rows = [
        _row("property_overview.submarket", "Miami Beach", doc=DOC_B, page=1),
        *_export_hotel("a", name="A", market="Miami, FL", submarket="Miami Beach", keys=10, status="Under Construction"),
        *_export_hotel("b", name="B", market="Miami, FL", submarket="Downtown Miami", keys=20, status="Under Construction"),
    ]
    assert multi_market_export_docs(rows) == set()
    assert market_terms_from_rows(rows) == ["Miami Beach"]


def test_filter_matches_the_whole_term_or_the_submarket_never_a_shared_token() -> None:
    rows = [
        *_export_hotel("airport", name="Airport Hotel", market="Miami", submarket="Miami Airport", keys=180, status="Under Construction"),
        *_export_hotel("plain", name="Plain Miami Hotel", market="Miami", submarket="", keys=70, status="Under Construction"),
        *_export_hotel("beach", name="Beach Hotel", market="Miami", submarket="Miami Beach/South Beach", keys=90, status="Under Construction"),
        *_export_hotel("exact", name="Exact Hotel", market="Miami, FL", submarket="Miami Beach", keys=60, status="Final Planning"),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert sorted(h.name for h in (s.pipeline_hotels or [])) == ["Beach Hotel", "Exact Hotel"]
    assert s.under_construction_rooms == 90 and s.final_planning_rooms == 60
    f = s.pipeline_filter
    assert f is not None and (f.matched, f.total, f.market_unknown_rows) == (2, 4, 0)


def test_canonical_paths_still_win_over_the_live_names() -> None:
    rows = [
        _row("market_study.trend.ttm.demand_change_pct", 0.042),
        _row("pnl_benchmark.market.demand_change_2022_annual", 0.25),
        _row("market_study.supply.existing_rooms", 12_000, unit="rooms"),
        _row("under_construction.total_rooms", 600, unit="rooms"),
        _row("property_overview.rooms_under_construction_total", 1300),
        _row("property_overview.under_construction_pct_of_inventory", 0.057),
    ]
    g = read_demand_growth(rows, has_documents=True, as_of_year=AS_OF)
    assert g.value_pct == 4.2 and g.period_label == "TTM"
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF)
    assert s.under_construction_rooms == 600  # canonical total before the property_overview one
    # … but a reported share still beats the computed one.
    assert s.under_construction_pct == 5.7 and s.under_construction_pct_basis == "reported"


# ───────────── FON-126 — the b67bfdee-shaped list (Sam QA 2026-11-27) ─────────────
#
# The live deal's submarket PDF listed nine projects with the extraction's
# snake_case statuses — four "under_construction", five "planned" — beside
# the report's own totals: 1,326 rooms under construction (the p.4 TTM
# figure) and 1,300 rooms in Final Planning (p.3, stated for 7 projects).
# The five "planned" projects are NOT the report's Final Planning set (five
# listed vs seven counted), so CoStar's "planned" stays in the ``planned``
# bucket; Final Planning stays the report's stated total, never a sum of
# those five. Locked here: the raw status is kept on the row, the bucket is
# read from it, each stage total names its basis. Keys other than Shore Club
# (100) and Aman (56) are synthetic test values.


def _report_hotel(n: int, *, name: str, keys: int, status: str) -> list[FieldRow]:
    p = f"property_overview.pipeline_hotel_{n}"
    return [
        _row(f"{p}_name", name, page=15),
        _row(f"{p}_keys", keys, page=15),
        _row(f"{p}_status", status, page=15),
    ]


B67_ROWS: list[FieldRow] = [
    _row("property_overview.submarket", "Miami Beach", page=1),
    _row("property_overview.market", "Miami, FL", page=1),
    _row("ttm_performance.subject.rooms_under_construction", 1326, page=4),
    _row("property_overview.final_planning_rooms", 1300, page=3),
    _row("property_overview.final_planning_projects_count", 7, page=3),
    *_report_hotel(1, name="Shore Club Miami Beach", keys=100, status="under_construction"),
    *_report_hotel(2, name="Aman Miami Beach", keys=56, status="under_construction"),
    *_report_hotel(3, name="Project C", keys=230, status="under_construction"),
    *_report_hotel(4, name="Project D", keys=940, status="under_construction"),
    *_report_hotel(5, name="Project E", keys=90, status="planned"),
    *_report_hotel(6, name="Project F", keys=150, status="planned"),
    *_report_hotel(7, name="Project G", keys=200, status="planned"),
    *_report_hotel(8, name="Project H", keys=275, status="planned"),
    *_report_hotel(9, name="Project I", keys=320, status="planned"),
]


def test_fon126_b67bfdee_shape_buckets_from_raw_status_and_keeps_the_report_totals() -> None:
    s = read_supply_growth(B67_ROWS, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    hotels = s.pipeline_hotels or []
    assert len(hotels) == 9
    # The bucket is read from the raw status; the status itself is kept as listed.
    by_bucket = {b: [h for h in hotels if h.bucket == b] for b in ("under_construction", "final_planning", "planned")}
    assert len(by_bucket["under_construction"]) == 4
    assert len(by_bucket["planned"]) == 5
    assert by_bucket["final_planning"] == []
    assert {h.status for h in by_bucket["under_construction"]} == {"under_construction"}
    assert {h.status for h in by_bucket["planned"]} == {"planned"}
    # The report's own totals, as stated — 1,326 / 1,300 — not sums of the list.
    assert s.under_construction_rooms == 1326 and s.under_construction_rooms_basis == "reported"
    assert s.final_planning_rooms == 1300 and s.final_planning_rooms_basis == "reported"
    # Planned has no stated total: the five "planned" projects' keys, summed.
    assert s.planned_rooms == 90 + 150 + 200 + 275 + 320 and s.planned_rooms_basis == "summed"
    # Final Planning never absorbs the "planned" list (7 counted ≠ 5 listed).
    assert s.final_planning_rooms != s.planned_rooms
    names = [r.field_name for r in s.inputs]
    assert "ttm_performance.subject.rooms_under_construction" in names
    assert "property_overview.final_planning_rooms" in names
    assert "property_overview.final_planning_projects_count" not in names


# ────── QA round 5 — a reported 0 never beats a non-empty list (Sam, 2026-12-07) ──────
#
# The live deal (run a9ff1b5d) read "Under construction 1,326 · Final planning
# 1,300 · Planned 0 rooms" beside a list of five Planned projects
# (193 + 140 + 103 + 308 + 393 = 1,137 keys) and four Under construction
# (147 + 289 + 147 + 90 = 673 keys). The report's planned total had been
# extracted as 0 and a reported figure always beat the listed projects. A
# reported 0 with a non-empty bucket is the extractor's blank, not a count:
# the bucket's listed keys are summed and the basis says so. A NON-ZERO
# reported figure still wins (1,326 stays "reported" with 673 listed), and a
# reported 0 with an EMPTY bucket is still the report's 0.

A9FF_ROWS: list[FieldRow] = [
    _row("property_overview.submarket", "Miami Beach", page=1),
    _row("property_overview.market", "Miami, FL", page=1),
    _row("ttm_performance.subject.rooms_under_construction", 1326, page=4),
    _row("property_overview.final_planning_rooms", 1300, page=3),
    _row("property_overview.planned_rooms", 0, page=3),
    *_report_hotel(1, name="Project A", keys=147, status="under_construction"),
    *_report_hotel(2, name="Project B", keys=289, status="under_construction"),
    *_report_hotel(3, name="Project C", keys=147, status="under_construction"),
    *_report_hotel(4, name="Project D", keys=90, status="under_construction"),
    *_report_hotel(5, name="Project E", keys=193, status="planned"),
    *_report_hotel(6, name="Project F", keys=140, status="planned"),
    *_report_hotel(7, name="Project G", keys=103, status="planned"),
    *_report_hotel(8, name="Project H", keys=308, status="planned"),
    *_report_hotel(9, name="Project I", keys=393, status="planned"),
]


def test_qa5_reported_zero_does_not_beat_a_listed_bucket() -> None:
    s = read_supply_growth(A9FF_ROWS, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    hotels = s.pipeline_hotels or []
    assert len([h for h in hotels if h.bucket == "under_construction"]) == 4
    assert len([h for h in hotels if h.bucket == "planned"]) == 5
    # A non-zero reported total still wins over the list (1,326 stated vs 673 listed).
    assert s.under_construction_rooms == 1326 and s.under_construction_rooms_basis == "reported"
    assert s.final_planning_rooms == 1300 and s.final_planning_rooms_basis == "reported"
    # The reported 0 yields to the five listed Planned projects, summed.
    assert s.planned_rooms == 193 + 140 + 103 + 308 + 393 == 1137
    assert s.planned_rooms_basis == "summed"
    names = [r.field_name for r in s.inputs]
    # Review 13 (nit E): the overridden stated 0 stays among the inputs (traceable),
    # and a sentence keyed to the Planned row says the report stated 0.
    assert "property_overview.planned_rooms" in names
    assert names.count("property_overview.planned_rooms") == 1
    assert s.detail is not None
    assert stated_zero_summed_sentence("planned") in s.detail
    assert s.detail.startswith("Planned: the report states 0 rooms; the listed projects were summed instead.")
    assert s.detail.count("states 0 rooms") == 1  # the two other stages are reported, not summed
    assert "property_overview.pipeline_hotel_5_keys" in names and "property_overview.pipeline_hotel_9_keys" in names
    assert "ttm_performance.subject.rooms_under_construction" in names
    assert "property_overview.pipeline_hotel_1_keys" not in names  # under construction stayed reported


def test_qa5_reported_zero_share_yields_with_the_reported_zero_rooms() -> None:
    """Review (important 3): the rooms flipped to the summed 673 while the
    report's 0% share still printed — "673 rooms · 0.0% of supply". When the
    reported rooms were 0 and the list won, a reported 0% share is the same
    blank: the share is computed from the summed rooms over existing inventory."""
    rows = [
        _row("property_overview.submarket", "Miami Beach", page=1),
        _row("property_overview.existing_inventory_rooms", 23_100, page=3),
        _row("property_overview.rooms_under_construction_count", 0, page=3),
        _row("property_overview.under_construction_pct_of_inventory", 0.0, page=3),
        *_report_hotel(1, name="Project A", keys=147, status="under_construction"),
        *_report_hotel(2, name="Project B", keys=289, status="under_construction"),
        *_report_hotel(3, name="Project C", keys=147, status="under_construction"),
        *_report_hotel(4, name="Project D", keys=90, status="under_construction"),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.under_construction_rooms == 673 and s.under_construction_rooms_basis == "summed"
    assert s.under_construction_pct is not None and round(s.under_construction_pct, 1) == 2.9  # 673 ÷ 23,100
    assert s.under_construction_pct_basis == "computed"
    names = [r.field_name for r in s.inputs]
    assert "property_overview.under_construction_pct_of_inventory" not in names
    # Review 13 (nit E): the overridden stated 0 STAYS among the inputs (traceable);
    # the keyed sentence says the report stated 0 and the list was summed.
    assert "property_overview.rooms_under_construction_count" in names
    assert stated_zero_summed_sentence("under_construction") in (s.detail or "")
    assert s.reason is None


def test_qa5_reported_nonzero_share_still_wins_beside_summed_rooms() -> None:
    """Only a 0% beside a 0 count is a blank; a stated non-zero share is the report's figure."""
    rows = [
        _row("property_overview.submarket", "Miami Beach", page=1),
        _row("property_overview.existing_inventory_rooms", 23_100, page=3),
        _row("property_overview.rooms_under_construction_count", 0, page=3),
        _row("property_overview.under_construction_pct_of_inventory", 0.031, page=3),
        *_report_hotel(1, name="Project A", keys=673, status="under_construction"),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.under_construction_rooms == 673 and s.under_construction_rooms_basis == "summed"
    assert s.under_construction_pct == 3.1 and s.under_construction_pct_basis == "reported"


def test_qa5_reported_zero_share_yields_whenever_the_rooms_were_summed() -> None:
    """Review 2 (important A): with NO stated total row the rooms are summed
    from the list, yet a stated 0% share still printed beside them — "673
    rooms · 0.0% of supply". A 0% share is the blank whenever the stage's
    rooms basis is summed, stated total or not; the share is computed."""
    rows = [
        _row("property_overview.submarket", "Miami Beach", page=1),
        _row("property_overview.existing_inventory_rooms", 23_100, page=3),
        _row("property_overview.under_construction_pct_of_inventory", 0.0, page=3),
        _row("property_overview.final_planning_pct_of_inventory", 0.0, page=3),
        *_report_hotel(1, name="Project A", keys=147, status="under_construction"),
        *_report_hotel(2, name="Project B", keys=289, status="under_construction"),
        *_report_hotel(3, name="Project C", keys=147, status="under_construction"),
        *_report_hotel(4, name="Project D", keys=90, status="under_construction"),
        *_report_hotel(5, name="Project E", keys=231, status="final_planning"),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.under_construction_rooms == 673 and s.under_construction_rooms_basis == "summed"
    assert s.under_construction_pct is not None and round(s.under_construction_pct, 1) == 2.9  # 673 ÷ 23,100
    assert s.under_construction_pct_basis == "computed"
    assert s.final_planning_rooms == 231 and s.final_planning_rooms_basis == "summed"
    assert s.final_planning_pct == 1.0 and s.final_planning_pct_basis == "computed"  # 231 ÷ 23,100
    names = [r.field_name for r in s.inputs]
    assert "property_overview.under_construction_pct_of_inventory" not in names
    assert "property_overview.final_planning_pct_of_inventory" not in names
    assert s.reason is None


def test_qa5_listed_hotels_without_keys_render_a_dash_not_the_reported_zero() -> None:
    """Review (nit 4 / review-2 nit D): five Planned hotels listed with no key
    counts cannot be summed, so the reported 0 would have printed "Planned 0
    rooms" again. Listed but unsummable → None (the UI's dash), never 0; the
    stated 0 stays among the inputs so the caption can say what the report
    stated, and the detail says the projects are listed without key counts."""
    rows = [
        _row("property_overview.submarket", "Miami Beach", page=1),
        _row("property_overview.planned_rooms", 0, page=3),
    ]
    for n, name in enumerate(["E", "F", "G", "H", "I"], start=5):
        p = f"property_overview.pipeline_hotel_{n}"
        rows += [_row(f"{p}_name", f"Project {name}", page=15), _row(f"{p}_status", "planned", page=15)]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert len([h for h in s.pipeline_hotels or [] if h.bucket == "planned"]) == 5
    assert all(h.keys is None for h in s.pipeline_hotels or [])
    assert s.planned_rooms is None and s.planned_rooms_basis is None
    assert "property_overview.planned_rooms" in [r.field_name for r in s.inputs]
    assert s.detail is not None
    assert "Planned projects are listed without key counts (the report states 0 rooms for the stage)" in s.detail


def test_qa5_unsummable_under_construction_is_not_called_missing_from_the_reports() -> None:
    """Review-2 nit D: the stage's reason/detail used to read "under-construction
    rooms not in the uploaded reports" — false when the report listed the
    projects and stated 0. Keep no_source (nothing to show) but say why."""
    rows = [
        _row("property_overview.submarket", "Miami Beach", page=1),
        _row("property_overview.existing_inventory_rooms", 23_100, page=3),
        _row("property_overview.rooms_under_construction_count", 0, page=3),
    ]
    for n, name in enumerate(["A", "B"], start=1):
        p = f"property_overview.pipeline_hotel_{n}"
        rows += [_row(f"{p}_name", f"Project {name}", page=15), _row(f"{p}_status", "under_construction", page=15)]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.under_construction_rooms is None and s.under_construction_pct is None
    # Review 4 (important C): the ontology text for no_source ("none of their
    # extracted fields resolves to this concept") would contradict the detail —
    # the projects ARE in the report. A code that fits: listed_without_counts.
    assert s.reason == REASON_LISTED_WITHOUT_COUNTS
    assert s.detail is not None
    assert "Under-construction projects are listed without key counts (the report states 0 rooms for the stage)" in s.detail
    assert "not in the uploaded reports" not in s.detail
    assert "property_overview.rooms_under_construction_count" in [r.field_name for r in s.inputs]


def test_qa5_reported_zero_with_an_empty_bucket_is_still_the_reports_zero() -> None:
    rows = [r for r in A9FF_ROWS if not r.field_name.startswith("property_overview.pipeline_hotel_")]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.pipeline_hotels == []
    assert s.planned_rooms == 0 and s.planned_rooms_basis == "reported"
    assert s.under_construction_rooms == 1326 and s.under_construction_rooms_basis == "reported"


def test_qa5_r3_stated_zero_share_yields_on_an_unsummable_stage_with_one_detail() -> None:
    """Review 3 (important A): with a stated count of 0, a stated 0% share and
    two listed under-construction hotels without key counts, the tile printed
    "0.0% of inventory as reported" while the pipeline row printed a dash. The
    0% yields like the rooms: both None, one consistent detail, no "not in the
    uploaded reports"."""
    rows = [
        _row("property_overview.submarket", "Miami Beach", page=1),
        _row("property_overview.existing_inventory_rooms", 23_100, page=3),
        _row("property_overview.rooms_under_construction_count", 0, page=3),
        _row("property_overview.under_construction_pct_of_inventory", 0.0, page=3),
    ]
    for n, name in enumerate(["A", "B"], start=1):
        p = f"property_overview.pipeline_hotel_{n}"
        rows += [_row(f"{p}_name", f"Project {name}", page=15), _row(f"{p}_status", "under_construction", page=15)]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.under_construction_rooms is None and s.under_construction_rooms_basis is None
    assert s.under_construction_pct is None and s.under_construction_pct_basis is None
    assert s.reason == REASON_LISTED_WITHOUT_COUNTS
    assert s.detail == (
        "Under-construction projects are listed without key counts (the report states 0 rooms for the stage)"
        " — no room total can be summed for them."
    )
    names = [r.field_name for r in s.inputs]
    assert "property_overview.rooms_under_construction_count" in names  # what the report stated
    assert "property_overview.under_construction_pct_of_inventory" not in names  # the blank 0% is not an input


def test_qa5_r4_unsummable_stage_without_inventory_still_names_the_missing_inventory() -> None:
    """Both are true at once: the stage is listed without counts AND the
    inventory is missing. The reason stays no_source for the missing inventory
    (that concept did not resolve) and the detail carries both sentences."""
    rows = [
        _row("property_overview.submarket", "Miami Beach", page=1),
        _row("property_overview.rooms_under_construction_count", 0, page=3),
    ]
    for n, name in enumerate(["A", "B"], start=1):
        p = f"property_overview.pipeline_hotel_{n}"
        rows += [_row(f"{p}_name", f"Project {name}", page=15), _row(f"{p}_status", "under_construction", page=15)]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.reason == REASON_NO_SOURCE
    assert s.detail is not None
    assert "Under-construction projects are listed without key counts" in s.detail
    assert "existing submarket inventory not in the uploaded reports." in s.detail


def test_qa5_r5_each_dashed_row_carries_its_own_reason_not_the_tiles() -> None:
    """Review 5 (important C): only Under construction is listed without key
    counts. The tile's reason is `listed_without_counts`; Final planning is
    stated (no reason); Planned and the supply change are simply not in the
    report (`no_source`); the inventory is present (no reason)."""
    rows = [
        _row("property_overview.submarket", "Miami Beach", page=1),
        _row("property_overview.existing_inventory_rooms", 23_100, page=3),
        _row("property_overview.rooms_under_construction_count", 0, page=3),
        _row("property_overview.final_planning_rooms", 1300, page=3),
    ]
    for n, name in enumerate(["A", "B"], start=1):
        p = f"property_overview.pipeline_hotel_{n}"
        rows += [_row(f"{p}_name", f"Project {name}", page=15), _row(f"{p}_status", "under_construction", page=15)]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.reason == REASON_LISTED_WITHOUT_COUNTS
    assert s.under_construction_rooms is None and s.under_construction_reason == REASON_LISTED_WITHOUT_COUNTS
    assert s.final_planning_rooms == 1300 and s.final_planning_reason is None
    assert s.planned_rooms is None and s.planned_reason == REASON_NO_SOURCE
    assert s.existing_rooms == 23_100 and s.existing_reason is None
    assert s.reported_supply_change_pct is None and s.supply_change_reason == REASON_NO_SOURCE


def test_qa5_r5_row_reasons_follow_the_figures_on_a_full_report_and_a_missing_one() -> None:
    s = read_supply_growth(A9FF_ROWS, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert (s.under_construction_reason, s.final_planning_reason, s.planned_reason) == (None, None, None)
    assert s.existing_reason == REASON_NO_SOURCE  # A9FF states no inventory row
    assert s.supply_change_reason == REASON_NO_SOURCE
    none = read_supply_growth([], has_documents=False, as_of_year=AS_OF)
    assert none.reason == REASON_NO_DOCUMENT
    assert {
        none.existing_reason, none.under_construction_reason, none.final_planning_reason,
        none.planned_reason, none.supply_change_reason,
    } == {REASON_NO_DOCUMENT}


def test_qa5_r3_stated_zero_share_beside_a_reported_count_is_computed() -> None:
    """Review 3 (pre-existing C): a non-zero stated count beside a stated 0%
    share printed "1,326 rooms (0.0%)" basis reported, though 1,326 ÷ 23,100 =
    5.7%. The rule is one rule: a stated 0% is a blank whenever the stage
    holds rooms — reported or summed — and the share is computed."""
    rows = [
        _row("property_overview.submarket", "Miami Beach", page=1),
        _row("property_overview.existing_inventory_rooms", 23_100, page=3),
        _row("property_overview.rooms_under_construction_count", 1326, page=3),
        _row("property_overview.under_construction_pct_of_inventory", 0.0, page=3),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.under_construction_rooms == 1326 and s.under_construction_rooms_basis == "reported"
    assert s.under_construction_pct == round(1326 / 23_100 * 100, 4) and round(s.under_construction_pct, 1) == 5.7
    assert s.under_construction_pct_basis == "computed"
    assert "property_overview.under_construction_pct_of_inventory" not in [r.field_name for r in s.inputs]
    assert s.reason is None


def test_qa5_r3_stated_zero_share_beside_a_reported_count_without_inventory_is_a_dash() -> None:
    """Same blank with no existing inventory to compute against: the share is
    None and the reason names the missing inventory, never the stated 0%."""
    rows = [
        _row("property_overview.submarket", "Miami Beach", page=1),
        _row("property_overview.rooms_under_construction_count", 1326, page=3),
        _row("property_overview.under_construction_pct_of_inventory", 0.0, page=3),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.under_construction_rooms == 1326 and s.under_construction_rooms_basis == "reported"
    assert s.under_construction_pct is None and s.under_construction_pct_basis is None
    assert s.reason == REASON_NO_SOURCE
    assert s.detail == "existing submarket inventory not in the uploaded reports."


def test_qa5_r3_a_stated_zero_share_beside_no_rooms_at_all_is_still_the_reports_zero() -> None:
    """The one place a stated 0% stands: the stage holds no rooms — a stated 0
    with no listed project (or no count of any kind)."""
    rows = [
        _row("property_overview.submarket", "Miami Beach", page=1),
        _row("property_overview.existing_inventory_rooms", 23_100, page=3),
        _row("property_overview.rooms_under_construction_count", 0, page=3),
        _row("property_overview.under_construction_pct_of_inventory", 0.0, page=3),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.under_construction_rooms == 0 and s.under_construction_rooms_basis == "reported"
    assert s.under_construction_pct == 0.0 and s.under_construction_pct_basis == "reported"


def test_fon126_snake_case_statuses_map_like_the_printed_ones() -> None:
    from app.services.market_study_reader import _bucket_for

    assert _bucket_for("under_construction", default=None) == "under_construction"
    assert _bucket_for("Under Construction", default=None) == "under_construction"
    assert _bucket_for("planned", default=None) == "planned"
    assert _bucket_for("Planned", default=None) == "planned"
    assert _bucket_for("final_planning", default=None) == "final_planning"
    assert _bucket_for("Final Planning", default=None) == "final_planning"


def test_qa5_r9_a_stated_inventory_of_zero_is_a_blank_not_zero_rooms() -> None:
    """Review 9 (pre-existing C): the stated-0-is-blank rule applies to the
    submarket inventory — a dash (``no_source``) with a detail that names the
    document, never "0 rooms"; the stated 0 stays among the inputs; no share is
    computed against it."""
    rows = [
        _row("property_overview.submarket", "Miami Beach", page=1),
        _row("property_overview.existing_inventory_rooms", 0, page=3),
        _row("property_overview.rooms_under_construction_count", 1326, page=3),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.existing_rooms is None and s.existing_period_label is None
    assert s.existing_reason == REASON_NO_SOURCE
    assert s.under_construction_rooms == 1326 and s.under_construction_reason is None
    assert s.under_construction_pct is None and s.under_construction_pct_basis is None
    assert s.reason == REASON_NO_SOURCE
    assert s.detail == f'Submarket inventory: stated as 0 in "{DOC_A}" — treated as not stated.'
    assert any(r.field_name == "property_overview.existing_inventory_rooms" and r.value == 0 for r in s.inputs)


def test_qa5_r9_a_stated_inventory_of_zero_beside_an_unsummable_stage_keeps_both_sentences() -> None:
    rows = [
        _row("property_overview.submarket", "Miami Beach", page=1),
        _row("property_overview.existing_inventory_rooms", 0, page=3),
        _row("property_overview.rooms_under_construction_count", 0, page=3),
        _row("property_overview.pipeline_hotel_1_name", "Project A", page=15),
        _row("property_overview.pipeline_hotel_1_status", "under_construction", page=15),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.existing_rooms is None and s.existing_reason == REASON_NO_SOURCE
    assert s.under_construction_rooms is None and s.under_construction_reason == REASON_LISTED_WITHOUT_COUNTS
    assert s.reason == REASON_LISTED_WITHOUT_COUNTS
    assert s.detail is not None
    assert "Submarket inventory: stated as 0" in s.detail
    assert "Under-construction projects are listed without key counts" in s.detail
    assert "not in the uploaded reports" not in s.detail


def test_qa5_r9_a_real_inventory_is_untouched_by_the_zero_rule() -> None:
    rows = [
        _row("property_overview.submarket", "Miami Beach", page=1),
        _row("property_overview.existing_inventory_rooms", 23_100, page=3),
        _row("property_overview.rooms_under_construction_count", 1326, page=3),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.existing_rooms == 23_100 and s.existing_reason is None
    assert s.under_construction_pct is not None and round(s.under_construction_pct, 1) == 5.7
    assert s.detail is None


def test_qa5_r10_a_stated_zero_header_yields_to_the_supply_series_inventory() -> None:
    """Review 10 (important B): a 0 header figure does not blank the row when the
    report carries the real inventory under another qualifying field — the
    latest actual year of the supply series wins, with its period label and a
    computed share; no stated-0 sentence."""
    rows = [
        _row("property_overview.submarket", "Miami Beach", page=1),
        _row("property_overview.existing_inventory_rooms", 0, page=3),
        _row("market_study.supply.rooms_2025", 23_100, page=6),
        _row("property_overview.rooms_under_construction_count", 1326, page=3),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.existing_rooms == 23_100 and s.existing_period_label == "2025"
    assert s.existing_reason is None
    assert s.under_construction_pct is not None and round(s.under_construction_pct, 1) == 5.7
    assert s.under_construction_pct_basis == "computed"
    assert s.reason is None and s.detail is None
    names = [r.field_name for r in s.inputs]
    assert "market_study.supply.rooms_2025" in names
    assert "property_overview.existing_inventory_rooms" not in names


def test_qa5_r10_a_stated_zero_market_study_figure_yields_to_the_header_inventory() -> None:
    rows = [
        _row("property_overview.submarket", "Miami Beach", page=1),
        _row("market_study.supply.existing_rooms", 0, unit="rooms", page=6),
        _row("property_overview.existing_inventory_rooms", 22_800, page=3),
        _row("property_overview.rooms_under_construction_count", 1326, page=3),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.existing_rooms == 22_800 and s.existing_reason is None and s.detail is None


def test_qa5_r10_only_zero_candidates_still_take_the_stated_zero_rule() -> None:
    rows = [
        _row("property_overview.submarket", "Miami Beach", page=1),
        _row("market_study.supply.existing_rooms", 0, unit="rooms", page=6),
        _row("property_overview.existing_inventory_rooms", 0, page=3),
        _row("property_overview.rooms_under_construction_count", 1326, page=3),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.existing_rooms is None and s.existing_reason == REASON_NO_SOURCE
    assert s.detail is not None and "stated as 0" in s.detail


def test_qa5_r10_f_stated_zero_sentence_leads_with_the_row_key_whatever_the_document_is_called() -> None:
    """Review 10 (nit F): the inventory sentence starts with "Submarket
    inventory:" and the document name sits after it, so a report called
    "CoStar Planned & Under Construction Pipeline.xlsx" cannot be mistaken for
    a Planned / Under-construction sentence by the web's router."""
    doc = "CoStar Planned & Under Construction Pipeline.xlsx"
    rows = [
        _row("property_overview.submarket", "Miami Beach", page=1),
        _row("property_overview.existing_inventory_rooms", 0, page=3, doc=doc),
        _row("property_overview.rooms_under_construction_count", 1326, page=3, doc=doc),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.existing_rooms is None and s.existing_reason == REASON_NO_SOURCE
    assert s.detail == f'Submarket inventory: stated as 0 in "{doc}" — treated as not stated.'
    assert s.detail.startswith("Submarket inventory:")


def test_qa5_r11_b_the_document_name_is_quoted_so_a_period_inside_it_cannot_split_the_sentence() -> None:
    """Review 11 (important B): "CoStar Pipeline Rev. 2 Planned & UC.xlsx" carries
    ". " — quoted, the web never splits inside the quotes."""
    doc = "CoStar Pipeline Rev. 2 Planned & UC.xlsx"
    rows = [
        _row("property_overview.submarket", "Miami Beach", page=1),
        _row("property_overview.existing_inventory_rooms", 0, page=3, doc=doc),
        _row("property_overview.rooms_under_construction_count", 1326, page=3, doc=doc),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.detail == f'Submarket inventory: stated as 0 in "{doc}" — treated as not stated.'
    assert s.detail.count('"') == 2


def test_qa5_r12_a_a_straight_quote_inside_the_document_name_is_written_as_u201d() -> None:
    """Review 12 (important A): 'CoStar 12" Submarket Report.xlsx' must not unbalance
    the quoted name — the inner quote becomes ” and the sentence carries exactly
    two straight quotes, so the UC sentence after it still splits off."""
    from app.services.market_study_reader import quoted_doc_name

    doc = 'CoStar 12" Submarket Report.xlsx'
    assert quoted_doc_name(doc) == "CoStar 12\u201d Submarket Report.xlsx"
    assert quoted_doc_name(None) == "the market study"
    rows = [
        _row("property_overview.submarket", "Miami Beach", page=1),
        _row("property_overview.existing_inventory_rooms", 0, page=3, doc=doc),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.detail is not None
    assert 'Submarket inventory: stated as 0 in "CoStar 12\u201d Submarket Report.xlsx" — treated as not stated.' in s.detail
    # Exactly the two quotes around the name (the pipeline-filter note, which the web
    # strips before splitting, would otherwise carry the raw name — none here).
    assert s.detail.count('"') == 2
    # The under-construction sentence follows on its own.
    assert "under-construction rooms not in the uploaded reports." in s.detail


# ── Review 13 (nit E): the stated-0 → summed override is said, keyed to its row ──


def test_r13e_summed_without_a_stated_zero_carries_no_stated_zero_sentence() -> None:
    """The same a9ff1b5d shape with no stated Planned total: the five listed
    projects are summed as before, no stated 0 enters the inputs and no
    "states 0 rooms" sentence is written."""
    rows = [r for r in A9FF_ROWS if r.field_name != "property_overview.planned_rooms"]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.planned_rooms == 1137 and s.planned_rooms_basis == "summed"
    assert "property_overview.planned_rooms" not in [r.field_name for r in s.inputs]
    assert "states 0 rooms" not in (s.detail or "")


def test_r13e_each_stage_sentence_leads_with_the_web_row_key() -> None:
    """The sentence's key is the Market tab's ROW_KEY wording, so the web routes
    it by the key (never by the words after it)."""
    assert STAGE_ROW_KEY == {
        "under_construction": "Under construction", "final_planning": "Final planning", "planned": "Planned",
    }
    for key, label in STAGE_ROW_KEY.items():
        assert stated_zero_summed_sentence(key) == (
            f"{label}: the report states 0 rooms; the listed projects were summed instead."
        )
    # Under construction stated 0 over four listed projects (673 summed): keyed to that row.
    rows = [
        _row("property_overview.submarket", "Miami Beach", page=1),
        _row("property_overview.existing_inventory_rooms", 23_100, page=3),
        _row("property_overview.rooms_under_construction_count", 0, page=3),
        *_report_hotel(1, name="Project A", keys=147, status="under_construction"),
        *_report_hotel(2, name="Project B", keys=526, status="under_construction"),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.under_construction_rooms == 673 and s.under_construction_rooms_basis == "summed"
    assert stated_zero_summed_sentence("under_construction") in (s.detail or "")
    assert "Planned:" not in (s.detail or "")
    assert "property_overview.rooms_under_construction_count" in [r.field_name for r in s.inputs]
