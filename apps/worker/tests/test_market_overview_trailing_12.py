"""Overview "Trailing-12 Occupancy / ADR" reads the STR report's stated TTM
line (Sam QA round 5, 2026-12-07, deal b67bfdee / run a9ff1b5d).

The Overview printed 83.0% / $229 — the unweighted mean of the twelve STR
monthly rows (``str_forecast._trailing_avg``) — while Market → Index
Analysis printed the report's own TTM subject line, 82.9% / $233.45
(``ttm_performance.subject.occupancy_pct`` / ``adr_usd``, the same source
``index_methodology.read_subject_ttm`` reads). Two "trailing twelve" figures
for one hotel on two tabs.

Locked here: when the STR report carries a stated TTM line the Overview
uses it and names the basis ``str_ttm``; only a deal with monthly rows and
no TTM line falls back to the monthly mean, named ``monthly_average``; a
deal with neither renders nothing (None, never a fabricated 0). Pure unit
tests — no DB, no I/O.
"""

from __future__ import annotations

from dataclasses import replace

from fondok_schemas.str_forecast import STRMonth

from app.api.market import (
    MarketOverview,
    MarketTtmBlendBlock,
    complete_str_months,
    resolve_trailing_12,
    trailing_12_month_count,
    trailing_12_rows_on_file,
)
from app.services.market_comp_set import TtmBlend


def _month(period: str, occ: float, adr: float) -> STRMonth:
    return STRMonth(
        period=period, occupancy=occ, adr=adr, revpar=occ * adr,
        comp_set_revpar=occ * adr / 1.1, revpar_index=1.1, is_historical=True,
    )


# Twelve rows whose unweighted mean is 83.0% / $229 — the figures the
# Overview printed on the live deal — while the report's TTM line says
# 82.9% / $233.45 (room-night weighting and the report's own window).
KIMPTON_MONTHS = [
    _month(f"2024-{m:02d}" if m <= 12 else f"2025-{m - 12:02d}", occ, adr)
    for m, occ, adr in zip(
        range(11, 23),
        [0.86, 0.90, 0.92, 0.95, 0.93, 0.88, 0.80, 0.72, 0.70, 0.68, 0.78, 0.84],
        [240, 290, 330, 345, 300, 250, 190, 160, 150, 140, 160, 193],
        strict=True,
    )
]


def _blend(**over: object) -> TtmBlend:
    base = TtmBlend(
        occupancy_pct=75.5, adr_usd=212.0, revpar_usd=160.1,
        subject_occupancy_pct=82.9, subject_adr_usd=233.45, subject_revpar_usd=193.5,
        mpi=1.098, ari=1.101, rgi=1.209,
        period_start="2024-11", period_end="2025-10", months=12,
        period_basis="subject_monthly_series", report_year=2025,
        inputs=[], documents=["STR Trend - Kimpton Anglers - Oct 2025.xlsx"], method="",
    )
    return replace(base, **over)  # type: ignore[arg-type]


def test_fixture_monthly_mean_is_the_figure_the_overview_printed() -> None:
    occ = sum(m.occupancy for m in KIMPTON_MONTHS) / 12
    adr = sum(m.adr for m in KIMPTON_MONTHS) / 12
    assert round(occ, 3) == 0.830
    assert round(adr) == 229


def test_stated_ttm_line_wins_over_the_monthly_mean() -> None:
    occ, adr, basis = resolve_trailing_12(_blend(), KIMPTON_MONTHS)
    assert (round(occ, 4), round(adr, 2), basis) == (0.829, 233.45, "str_ttm")


def test_block_shape_is_read_the_same_way() -> None:
    """The endpoint hands the already-built response block, not the dataclass."""
    occ, adr, basis = resolve_trailing_12(MarketTtmBlendBlock.of(_blend()), KIMPTON_MONTHS)
    assert (round(occ, 4), round(adr, 2), basis) == (0.829, 233.45, "str_ttm")


def test_fraction_occupancy_on_the_ttm_line_is_not_divided_again() -> None:
    occ, _adr, basis = resolve_trailing_12(_blend(subject_occupancy_pct=0.829), KIMPTON_MONTHS)
    assert (round(occ, 4), basis) == (0.829, "str_ttm")


def test_monthly_rows_only_fall_back_to_the_mean_and_say_so() -> None:
    occ, adr, basis = resolve_trailing_12(None, KIMPTON_MONTHS)
    assert (round(occ, 3), round(adr), basis) == (0.830, 229, "monthly_average")


def test_a_half_stated_ttm_line_prints_the_stated_metric_and_dashes_the_other() -> None:
    """Review-2 nit E: Index Analysis (``read_subject_ttm``) prints each stated
    metric on its own; the Overview must agree. Occupancy from the stated line
    and ADR from the monthly mean would be a third figure nobody reported, so
    the missing half is None (the dash), never the mean."""
    occ, adr, basis = resolve_trailing_12(_blend(subject_adr_usd=None), KIMPTON_MONTHS)
    assert (round(occ, 4), adr, basis) == (0.829, None, "str_ttm")
    occ, adr, basis = resolve_trailing_12(_blend(subject_occupancy_pct=None), KIMPTON_MONTHS)
    assert (occ, round(adr, 2), basis) == (None, 233.45, "str_ttm")


def test_a_blend_with_neither_metric_stated_falls_back_to_the_mean() -> None:
    occ, adr, basis = resolve_trailing_12(_blend(subject_occupancy_pct=None, subject_adr_usd=None), KIMPTON_MONTHS)
    assert (round(occ, 3), round(adr), basis) == (0.830, 229, "monthly_average")


def test_fewer_than_twelve_monthly_rows_give_a_dash_not_a_shorter_average() -> None:
    """Review-4 important B: ``str_forecast._trailing_avg`` averages whatever
    rows exist (down to one month) and the label said "12-month average". A
    row headed Trailing-12 never prints a 5-month figure: five rows and no
    stated line → (None, None, None); the month count is reported separately
    so the Overview can say how short the history is."""
    five = KIMPTON_MONTHS[:5]
    assert resolve_trailing_12(None, five) == (None, None, None)
    assert resolve_trailing_12(_blend(subject_occupancy_pct=None, subject_adr_usd=None), five) == (None, None, None)
    assert trailing_12_month_count(five) == 5
    assert trailing_12_month_count(KIMPTON_MONTHS) == 12
    assert trailing_12_month_count([]) is None and trailing_12_month_count(None) is None
    # Eleven rows are still short; twelve are the window.
    assert resolve_trailing_12(None, KIMPTON_MONTHS[:11]) == (None, None, None)
    occ, adr, basis = resolve_trailing_12(None, KIMPTON_MONTHS)
    assert (round(occ, 3), round(adr), basis) == (0.830, 229, "monthly_average")
    # A stated TTM line is the report's own figure and does not need the rows.
    occ, adr, basis = resolve_trailing_12(_blend(), five)
    assert (round(occ, 4), round(adr, 2), basis) == (0.829, 233.45, "str_ttm")
    # Duplicate periods are one month, not two.
    assert trailing_12_month_count(five + five) == 5


def test_no_source_at_all_renders_nothing() -> None:
    assert resolve_trailing_12(None, []) == (None, None, None)
    assert resolve_trailing_12(_blend(subject_occupancy_pct=None, subject_adr_usd=None), []) == (None, None, None)
    # A half-stated line with no monthly rows still prints its stated half.
    occ, adr, basis = resolve_trailing_12(_blend(subject_adr_usd=None), [])
    assert (round(occ, 4), adr, basis) == (0.829, None, "str_ttm")


def test_the_source_describes_the_per_metric_rule_not_a_both_metrics_one() -> None:
    """Review-3 nit D: the docstring, the model's field comment and the
    endpoint's inline comment said the stated line wins "when it carries BOTH"
    metrics — the rule the code no longer has. Pin the wording to the code."""
    import inspect

    from app.api import market

    doc = resolve_trailing_12.__doc__ or ""
    assert "BOTH" not in doc and "half-stated" in doc
    # The two trailing-12 comments (model field, endpoint); the comps-table
    # comment's "carries both a BUYER and a SELLER column" is about something else.
    src = inspect.getsource(market)
    assert "when it carries both" not in src and "carries both metrics" not in src
    assert src.count("half-stated line") >= 2


def test_overview_model_carries_the_basis_additively() -> None:
    m = MarketOverview(deal_id="00000000-0000-0000-0000-000000000001")
    assert m.trailing_12_basis is None
    assert MarketOverview(
        deal_id="00000000-0000-0000-0000-000000000001", trailing_12_basis="str_ttm"
    ).trailing_12_basis == "str_ttm"
    assert m.trailing_12_months is None
    assert MarketOverview(deal_id="00000000-0000-0000-0000-000000000001", trailing_12_months=5).trailing_12_months == 5


# ── Review 8 (important A): a failed STR read is not an answer ───────────────


async def test_a_raising_str_read_is_reported_as_failed_with_every_figure_none(monkeypatch) -> None:
    """``read_failed=True`` and no basis / months — the web keeps a plain dash."""
    from app.api import market as market_api
    from app.services import str_forecast_loader

    async def boom(session, *, deal_id, tenant_id):  # noqa: ARG001
        raise RuntimeError("STR table unreachable")

    monkeypatch.setattr(str_forecast_loader, "load_str_history_for_deal", boom)
    read = await market_api.read_trailing_12(None, deal_id="deal-1", tenant_id="tenant-1", blend=_blend())  # type: ignore[arg-type]
    assert read == market_api.Trailing12Read(read_failed=True)
    assert read.occupancy is None and read.adr is None and read.basis is None and read.months is None


async def test_a_resolve_failure_after_the_load_also_clears_the_month_count(monkeypatch) -> None:
    """The loader produced rows (so ``months`` existed) and the resolve raised — months is still None."""
    from app.api import market as market_api
    from app.services import str_forecast_loader

    async def five_rows(session, *, deal_id, tenant_id):  # noqa: ARG001
        return KIMPTON_MONTHS[:5]

    def raise_resolve(blend, history):  # noqa: ARG001
        raise ValueError("bad blend")

    monkeypatch.setattr(str_forecast_loader, "load_str_history_for_deal", five_rows)
    monkeypatch.setattr(market_api, "resolve_trailing_12", raise_resolve)
    read = await market_api.read_trailing_12(None, deal_id="deal-1", tenant_id="tenant-1", blend=None)  # type: ignore[arg-type]
    assert read.read_failed is True
    assert read.months is None


async def test_a_successful_read_answers_with_the_basis_and_count_and_is_not_failed(monkeypatch) -> None:
    from app.api import market as market_api
    from app.services import str_forecast_loader

    async def twelve_rows(session, *, deal_id, tenant_id):  # noqa: ARG001
        return KIMPTON_MONTHS

    monkeypatch.setattr(str_forecast_loader, "load_str_history_for_deal", twelve_rows)
    read = await market_api.read_trailing_12(None, deal_id="deal-1", tenant_id="tenant-1", blend=None)  # type: ignore[arg-type]
    assert read.read_failed is False
    assert read.basis == "monthly_average" and read.months == 12
    assert read.occupancy is not None and read.adr is not None

    async def no_rows(session, *, deal_id, tenant_id):  # noqa: ARG001
        return []

    monkeypatch.setattr(str_forecast_loader, "load_str_history_for_deal", no_rows)
    answered = await market_api.read_trailing_12(None, deal_id="deal-1", tenant_id="tenant-1", blend=None)  # type: ignore[arg-type]
    # No STR source at all is an ANSWER: basis None, not failed — the only shape the web reads as "no STR report".
    assert answered == market_api.Trailing12Read()


def test_overview_model_carries_the_read_failed_flag_additively() -> None:
    m = MarketOverview(deal_id="00000000-0000-0000-0000-000000000001")
    assert m.trailing_12_read_failed is False
    assert "trailing_12_read_failed" in m.model_dump()
    assert MarketOverview(deal_id="00000000-0000-0000-0000-000000000001", trailing_12_read_failed=True).trailing_12_read_failed is True


# ── Review 9 (pre-existing B): RevPAR-only months are neither counted nor averaged ──


def _revpar_only(period: str, revpar: float) -> STRMonth:
    """What the loader materializes for a month with only RevPAR extracted: occupancy / ADR filled with 0.0."""
    return STRMonth(
        period=period, occupancy=0.0, adr=0.0, revpar=revpar,
        comp_set_revpar=revpar / 1.1, revpar_index=1.1, is_historical=True,
    )


def test_b_twelve_rows_with_two_revpar_only_months_are_the_short_history_shape_with_the_real_count() -> None:
    rows = KIMPTON_MONTHS[:10] + [_revpar_only("2025-09", 150.0), _revpar_only("2025-10", 160.0)]
    assert len(rows) == 12
    assert trailing_12_month_count(rows) == 10
    assert resolve_trailing_12(None, rows) == (None, None, None)
    assert resolve_trailing_12(_blend(subject_occupancy_pct=None, subject_adr_usd=None), rows) == (None, None, None)
    # The zeros never reach a mean: the complete rows are the ten real ones.
    assert [m.period for m in complete_str_months(rows)] == [m.period for m in KIMPTON_MONTHS[:10]]


def test_b_twelve_complete_rows_still_give_the_mean() -> None:
    occ, adr, basis = resolve_trailing_12(None, KIMPTON_MONTHS)
    assert basis == "monthly_average"
    assert round(occ, 3) == 0.830 and round(adr) == 229  # type: ignore[arg-type]


def test_b_incomplete_rows_beside_twelve_complete_ones_are_left_out_of_the_mean() -> None:
    """Fourteen rows, two of them RevPAR-only: the count is 12 and the mean is the mean of the twelve complete rows."""
    rows = [_revpar_only("2024-09", 140.0), _revpar_only("2024-10", 150.0)] + KIMPTON_MONTHS
    assert trailing_12_month_count(rows) == 12
    occ, adr, basis = resolve_trailing_12(None, rows)
    full_occ, full_adr, _ = resolve_trailing_12(None, KIMPTON_MONTHS)
    assert basis == "monthly_average" and occ == full_occ and adr == full_adr
    # A half-extracted month (occupancy without ADR) is incomplete too.
    half = KIMPTON_MONTHS[0].model_copy(update={"adr": 0.0, "revpar": 0.0})
    assert complete_str_months([half]) == []
    assert trailing_12_month_count([half]) == 0


def test_b_a_stated_ttm_line_is_unaffected_by_incomplete_months() -> None:
    rows = KIMPTON_MONTHS[:10] + [_revpar_only("2025-09", 150.0), _revpar_only("2025-10", 160.0)]
    occ, adr, basis = resolve_trailing_12(_blend(), rows)
    assert basis == "str_ttm" and round(occ, 3) == 0.829 and adr == 233.45  # type: ignore[arg-type]


# ── Review 10 (important C): both counts travel — complete AND on file ───────


def test_c_twelve_revpar_only_rows_count_zero_complete_but_twelve_on_file() -> None:
    rows = [_revpar_only(m.period, m.revpar) for m in KIMPTON_MONTHS]
    assert trailing_12_month_count(rows) == 0
    assert trailing_12_rows_on_file(rows) == 12
    assert resolve_trailing_12(None, rows) == (None, None, None)
    mixed = KIMPTON_MONTHS[:10] + [_revpar_only("2025-09", 150.0), _revpar_only("2025-10", 160.0)]
    assert (trailing_12_month_count(mixed), trailing_12_rows_on_file(mixed)) == (10, 12)
    assert trailing_12_rows_on_file([]) is None and trailing_12_rows_on_file(None) is None
    assert trailing_12_rows_on_file(KIMPTON_MONTHS + KIMPTON_MONTHS[:3]) == 12  # duplicate periods once


async def test_c_read_trailing_12_carries_both_counts(monkeypatch) -> None:
    from app.api import market as market_api
    from app.services import str_forecast_loader

    rows = [_revpar_only(m.period, m.revpar) for m in KIMPTON_MONTHS]

    async def loader(session, *, deal_id, tenant_id):  # noqa: ARG001
        return rows

    monkeypatch.setattr(str_forecast_loader, "load_str_history_for_deal", loader)
    read = await market_api.read_trailing_12(None, deal_id="deal-1", tenant_id="tenant-1", blend=None)  # type: ignore[arg-type]
    assert read.months == 0 and read.rows_on_file == 12 and read.basis is None and read.read_failed is False


def test_c_overview_model_carries_rows_on_file_additively() -> None:
    m = MarketOverview(deal_id="00000000-0000-0000-0000-000000000001")
    assert m.trailing_12_rows_on_file is None
    assert MarketOverview(deal_id="00000000-0000-0000-0000-000000000001", trailing_12_rows_on_file=12).trailing_12_rows_on_file == 12


# ── Review 11 (important A): a blend that could not be read is a failed read ──


def _str_lane(monkeypatch, market_api, *, inputs=object(), comp_set=None, blend="default") -> None:
    """One STR record in the lane; the derivations are stubbed per test."""
    async def records(session, *, deal_id, tenant_id, doc_types):  # noqa: ARG001
        return [{"id": "rec-1"}]

    monkeypatch.setattr(market_api, "_extraction_records", records)
    monkeypatch.setattr(market_api, "_partition_by_lane", lambda recs: {"STR": [object()], "MARKET_STUDY": []})
    monkeypatch.setattr(market_api, "build_str_inputs", lambda rows: inputs)
    monkeypatch.setattr(
        market_api, "derive_comp_set_from_inputs",
        comp_set if callable(comp_set) else (lambda inp: (_ for _ in ()).throw(RuntimeError("comp set boom"))),
    )
    monkeypatch.setattr(market_api, "derive_ttm_blend", (lambda inp: _blend()) if blend == "default" else blend)


async def test_r11a_read_trailing_12_reports_a_failed_blend_read_as_failed_not_as_the_mean(monkeypatch) -> None:
    from app.api import market as market_api
    from app.services import str_forecast_loader

    async def twelve_rows(session, *, deal_id, tenant_id):  # noqa: ARG001
        return KIMPTON_MONTHS

    monkeypatch.setattr(str_forecast_loader, "load_str_history_for_deal", twelve_rows)
    read = await market_api.read_trailing_12(None, deal_id="d", tenant_id="t", blend=None, blend_failed=True)  # type: ignore[arg-type]
    assert read == market_api.Trailing12Read(read_failed=True)
    assert read.basis is None and read.occupancy is None and read.adr is None and read.months is None


async def test_r11a_comp_set_derivation_raising_leaves_the_blend_intact_and_the_overview_on_the_stated_line(monkeypatch) -> None:
    """The reported shape: comp set raises → comp_set None, but the blend is read
    in its own try, so the trailing-12 is the stated line (as Index Analysis prints)."""
    from uuid import uuid4

    from app.api import market as market_api
    from app.services import str_forecast_loader

    _str_lane(monkeypatch, market_api)  # comp set raises, blend derives
    out = await market_api._market_blocks(None, deal_id=uuid4(), tenant_id=uuid4())  # type: ignore[arg-type]
    assert out["comp_set"] is None
    assert out["ttm_blend"] is not None and out["ttm_blend_failed"] is False

    async def twelve_rows(session, *, deal_id, tenant_id):  # noqa: ARG001
        return KIMPTON_MONTHS

    monkeypatch.setattr(str_forecast_loader, "load_str_history_for_deal", twelve_rows)
    read = await market_api.read_trailing_12(None, deal_id="d", tenant_id="t", blend=out["ttm_blend"], blend_failed=out["ttm_blend_failed"])  # type: ignore[arg-type]
    assert read.read_failed is False and read.basis == "str_ttm"
    assert read.occupancy is not None and round(read.occupancy, 3) == 0.829


async def test_r11a_str_inputs_raising_marks_the_blend_failed_and_the_trailing_12_failed(monkeypatch) -> None:
    from uuid import uuid4

    from app.api import market as market_api
    from app.services import str_forecast_loader

    def boom(rows):  # noqa: ARG001
        raise ValueError("unparsable STR rows")

    _str_lane(monkeypatch, market_api)
    monkeypatch.setattr(market_api, "build_str_inputs", boom)
    out = await market_api._market_blocks(None, deal_id=uuid4(), tenant_id=uuid4())  # type: ignore[arg-type]
    assert out["comp_set"] is None and out["ttm_blend"] is None
    assert out["ttm_blend_failed"] is True

    async def twelve_rows(session, *, deal_id, tenant_id):  # noqa: ARG001
        return KIMPTON_MONTHS

    monkeypatch.setattr(str_forecast_loader, "load_str_history_for_deal", twelve_rows)
    read = await market_api.read_trailing_12(None, deal_id="d", tenant_id="t", blend=out["ttm_blend"], blend_failed=out["ttm_blend_failed"])  # type: ignore[arg-type]
    assert read.read_failed is True and read.basis is None and read.occupancy is None  # never the mean


async def test_r11a_read_ttm_blend_answers_or_fails_in_its_own_try(monkeypatch) -> None:
    from uuid import uuid4

    from app.api import market as market_api

    d, t = str(uuid4()), str(uuid4())  # the helper coerces str ids to UUID — real ones, as the export passes
    _str_lane(monkeypatch, market_api, comp_set=lambda inp: None)
    ok = await market_api.read_ttm_blend(None, deal_id=d, tenant_id=t)  # type: ignore[arg-type]
    assert ok.read_failed is False and ok.blend is not None and ok.blend.occupancy_pct is not None

    def boom(inputs):  # noqa: ARG001
        raise RuntimeError("blend boom")

    monkeypatch.setattr(market_api, "derive_ttm_blend", boom)
    failed = await market_api.read_ttm_blend(None, deal_id=d, tenant_id=t)  # type: ignore[arg-type]
    assert failed == market_api.TtmBlendRead(read_failed=True)

    # No STR record in the lane is an answer, not a failure.
    monkeypatch.setattr(market_api, "_partition_by_lane", lambda recs: {"STR": [], "MARKET_STUDY": []})
    assert await market_api.read_ttm_blend(None, deal_id=d, tenant_id=t) == market_api.TtmBlendRead()  # type: ignore[arg-type]

    # Pre-fetched records skip the extraction read.
    async def never(session, *, deal_id, tenant_id, doc_types):  # noqa: ARG001
        raise AssertionError("records were passed in — no second read")

    monkeypatch.setattr(market_api, "_extraction_records", never)
    assert (await market_api.read_ttm_blend(None, deal_id=d, tenant_id=t, records=[])).read_failed is False  # type: ignore[arg-type]


async def test_r11a_extraction_read_failure_marks_the_blend_failed(monkeypatch) -> None:
    from uuid import uuid4

    from app.api import market as market_api

    async def boom(session, *, deal_id, tenant_id, doc_types):  # noqa: ARG001
        raise RuntimeError("db down")

    monkeypatch.setattr(market_api, "_extraction_records", boom)
    out = await market_api._market_blocks(None, deal_id=uuid4(), tenant_id=uuid4())  # type: ignore[arg-type]
    assert out["ttm_blend"] is None and out["ttm_blend_failed"] is True


def test_r11a_overview_model_carries_the_blend_failed_flag_additively() -> None:
    m = MarketOverview(deal_id="00000000-0000-0000-0000-000000000001")
    assert m.ttm_blend_failed is False
    assert "ttm_blend_failed" in m.model_dump()


# ── Review 11 (nit D): the worker is the single source of the basis label ────


def test_r11d_the_read_carries_the_basis_label_from_the_one_dict() -> None:
    from app.api.market import TRAILING_12_BASIS_LABEL, Trailing12Read

    assert Trailing12Read(basis="str_ttm").basis_label == TRAILING_12_BASIS_LABEL["str_ttm"]
    assert Trailing12Read(basis="monthly_average").basis_label == TRAILING_12_BASIS_LABEL["monthly_average"]
    assert Trailing12Read().basis_label is None
    assert Trailing12Read(read_failed=True).basis_label is None
    assert set(TRAILING_12_BASIS_LABEL) == {"str_ttm", "monthly_average"}


def test_r11d_overview_model_carries_the_basis_label_additively() -> None:
    m = MarketOverview(deal_id="00000000-0000-0000-0000-000000000001")
    assert m.trailing_12_basis_label is None
    with_label = MarketOverview(
        deal_id="00000000-0000-0000-0000-000000000001",
        trailing_12_basis="str_ttm",
        trailing_12_basis_label="STR TTM — the report's stated trailing-twelve-month subject line",
    )
    assert with_label.model_dump()["trailing_12_basis_label"].startswith("STR TTM")


# ── Review 12 (nit D): build once, log once ──────────────────────────────────


async def test_r12d_str_inputs_and_lanes_are_built_once_per_overview(monkeypatch) -> None:
    from uuid import uuid4

    from app.api import market as market_api

    calls = {"partition": 0, "build": 0, "records": 0}

    async def records(session, *, deal_id, tenant_id, doc_types):  # noqa: ARG001
        calls["records"] += 1
        return [{"id": "rec-1"}]

    def partition(recs):  # noqa: ARG001
        calls["partition"] += 1
        return {"STR": [object()], "MARKET_STUDY": []}

    def build(rows):  # noqa: ARG001
        calls["build"] += 1
        return object()

    monkeypatch.setattr(market_api, "_extraction_records", records)
    monkeypatch.setattr(market_api, "_partition_by_lane", partition)
    monkeypatch.setattr(market_api, "build_str_inputs", build)
    monkeypatch.setattr(market_api, "derive_comp_set_from_inputs", lambda inp: None)
    monkeypatch.setattr(market_api, "derive_ttm_blend", lambda inp: _blend())
    out = await market_api._market_blocks(None, deal_id=uuid4(), tenant_id=uuid4())  # type: ignore[arg-type]
    assert out["ttm_blend"] is not None and out["ttm_blend_failed"] is False
    assert calls == {"records": 1, "partition": 1, "build": 1}


async def test_r12d_read_ttm_blend_with_inputs_neither_reads_nor_builds(monkeypatch) -> None:
    from app.api import market as market_api

    def never(*args, **kwargs):  # noqa: ARG001
        raise AssertionError("inputs were passed in — nothing to read, partition or build")

    async def never_async(*args, **kwargs):  # noqa: ARG001
        raise AssertionError("inputs were passed in — no extraction read")

    monkeypatch.setattr(market_api, "_extraction_records", never_async)
    monkeypatch.setattr(market_api, "_partition_by_lane", never)
    monkeypatch.setattr(market_api, "build_str_inputs", never)
    monkeypatch.setattr(market_api, "derive_ttm_blend", lambda inp: _blend())
    read = await market_api.read_ttm_blend(None, deal_id="d", tenant_id="t", inputs=object())  # type: ignore[arg-type]
    assert read.read_failed is False and read.blend is not None


async def test_r12d_one_str_inputs_failure_logs_exactly_once(monkeypatch, caplog) -> None:
    """The build fails → one log line; the comp set is skipped silently, the blend
    is marked failed without a second line, and `read_trailing_12` adds none."""
    import logging
    from uuid import uuid4

    from app.api import market as market_api

    def boom(rows):  # noqa: ARG001
        raise ValueError("unparsable STR rows")

    _str_lane(monkeypatch, market_api)
    monkeypatch.setattr(market_api, "build_str_inputs", boom)
    with caplog.at_level(logging.WARNING, logger="app.api.market"):
        out = await market_api._market_blocks(None, deal_id=uuid4(), tenant_id=uuid4())  # type: ignore[arg-type]
        read = await market_api.read_trailing_12(None, deal_id="d", tenant_id="t", blend=out["ttm_blend"], blend_failed=out["ttm_blend_failed"])  # type: ignore[arg-type]
    assert out["comp_set"] is None and out["ttm_blend_failed"] is True
    assert read.read_failed is True
    failures = [r for r in caplog.records if r.levelno >= logging.WARNING and r.name == "app.api.market"]
    assert len(failures) == 1, [r.getMessage() for r in failures]
    assert "STR inputs could not be built" in failures[0].getMessage()


# ── Review 13 (nit C): the mean is of the latest 12 COMPLETE rows ─────────────


def test_r13c_the_two_newest_rows_revpar_only_do_not_enter_or_displace_the_mean() -> None:
    """Fourteen rows on file, the two NEWEST RevPAR-only: the mean is of the twelve
    complete rows (the older ones), not of the latest twelve on file — and the label
    says exactly that."""
    from app.api.market import TRAILING_12_BASIS_LABEL
    from app.engines.str_forecast import trailing_12_occ_adr

    rows = KIMPTON_MONTHS + [_revpar_only("2025-11", 170.0), _revpar_only("2025-12", 180.0)]
    assert trailing_12_month_count(rows) == 12 and trailing_12_rows_on_file(rows) == 14
    occ, adr, basis = resolve_trailing_12(None, rows)
    full_occ, full_adr, _ = resolve_trailing_12(None, KIMPTON_MONTHS)
    assert basis == "monthly_average" and (occ, adr) == (full_occ, full_adr)
    # The latest twelve ON FILE (two zero-filled) would have been a different, wrong figure.
    latest_on_file = trailing_12_occ_adr(rows)
    assert latest_on_file is not None and latest_on_file[0] != occ
    assert TRAILING_12_BASIS_LABEL["monthly_average"] == (
        "mean of the latest 12 monthly STR rows with both occupancy and ADR (no stated TTM line)"
    )
