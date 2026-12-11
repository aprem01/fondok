"""QA round 6 (Sam, 2026-12-11) — listed RENOVATION projects are not supply.

Deal b67bfdee, market document 9f4630fa ("Miami Beach-Hospitality-Submarket-
2025-12-10.pdf", CoStar). Its stored extraction lists nine projects under
``under_construction.<n>``: four from the p.19 table (status raw "UNDER
CONSTRUCTION") and five from the p.15 SENTENCE "Other high-profile
renovation projects include the 193-room Delano South Beach, the 140-room
SLS South Beach Miami …" — each with ``status = "planned"`` whose
``raw_text`` is that sentence (or its fragment). The report states Planned 0,
Final planning 1,300 (seven projects, none listed by name), Under
construction 1,326, and "Fifteen properties, totaling over 2,000 rooms, are
temporarily closed while undergoing major renovations".

Before: the five were bucketed ``planned``, the stated 0 was overridden by
their sum, and the Market tab printed "Planned 1,137 rooms · the report
states 0 rooms; the listed projects were summed instead". Those rooms are
EXISTING inventory. Locked here: the evidence rule (renovation language in
the status ref's ``raw_text``, or in the name / rooms refs' when there is no
status ref, or in the status value) buckets them ``renovation``; they are
out of every stage count and of the stated-0 → summed rule; Planned stays
the report's 0 (``reported``); they are exposed apart with their keys summed
and the stated temporarily-closed figure; and a genuine stated-0 Planned
list WITHOUT renovation language still sums (round 5 intact).

Pure unit tests — no DB, no LLM, no I/O.
"""

from __future__ import annotations

from typing import Any

from app.services.market_fields import FieldRow
from app.services.market_study_reader import (
    _bucket_for,
    read_supply_growth,
    renovation_excluded_sentence,
    stated_zero_summed_sentence,
)

AS_OF = 2026
DOC = "Miami Beach-Hospitality-Submarket-2025-12-10.pdf"
RENO_SENTENCE = (
    "Other high-profile renovation projects include the 193-room Delano South Beach, "
    "the 140-room SLS South Beach Miami, the 103-room Rosewood The Raleigh, "
    "the 308-room Shore Club and the 393-room Royal Palm."
)
EXCLUSION = "5 listed renovation projects (1,137 rooms) are existing inventory and are not counted as new supply."


def _row(
    name: str, value: Any, *, page: int = 3, raw: str | None = None, unit: str | None = None
) -> FieldRow:
    return FieldRow(
        field_name=name,
        value=value,
        unit=unit,
        page=page,
        doc_name=DOC,
        doc_id="doc-9f4630fa",
        extraction_id="ext-9f4630fa",
        doc_type="MARKET_STUDY",
        raw_text=raw,
    )


def _listed(
    n: int,
    *,
    name: str,
    rooms: int,
    status: str | None,
    page: int,
    status_raw: str | None,
    name_raw: str | None = None,
    rooms_raw: str | None = None,
) -> list[FieldRow]:
    p = f"under_construction.{n}"
    rows = [
        _row(f"{p}.name", name, page=page, raw=name_raw),
        _row(f"{p}.rooms", rooms, page=page, raw=rooms_raw),
    ]
    if status is not None:
        rows.append(_row(f"{p}.status", status, page=page, raw=status_raw))
    return rows


STATED_ROWS: list[FieldRow] = [
    _row("market_study.submarket", "Miami Beach", page=1),
    _row("market_study.market", "Miami, FL", page=1),
    _row(
        "market_study.supply.existing_rooms",
        23162,
        raw="Total | 23,162 | 71.6% | $288 | $206 | 0 | 1,326",
    ),
    _row(
        "market_study.supply.under_construction_rooms",
        1326,
        raw="Total | 23,162 | 71.6% | $288 | $206 | 0 | 1,326",
    ),
    _row(
        "under_construction.total_rooms",
        1326,
        raw="Total | 23,162 | 71.6% | $288 | $206 | 0 | 1,326",
    ),
    _row("market_study.supply.pipeline_hotel_count_under_construction", 4),
    _row("market_study.supply.planned_rooms", 0),
    _row(
        "market_study.supply.final_planning_rooms",
        1300,
        page=15,
        raw="nearly 1,300 hotel rooms are in final planning across seven projects.",
    ),
    _row("market_study.supply.final_planning_count", 7, page=15),
    _row("market_study.supply.pipeline_hotel_count_final_planning", 7, page=15),
    _row(
        "market_study.supply.renovation_rooms_temporarily_closed",
        2000,
        page=15,
        raw="Fifteen properties, totaling over 2,000 rooms, are temporarily closed while undergoing maj",
    ),
]

UC_ROWS: list[FieldRow] = [
    *_listed(
        1,
        name="Grand Hyatt Miami Beach",
        rooms=147,
        status="under_construction",
        page=19,
        status_raw="UNDER CONSTRUCTION",
    ),
    *_listed(
        2,
        name="Hilton Miami Beach",
        rooms=289,
        status="under_construction",
        page=19,
        status_raw="UNDER CONSTRUCTION",
    ),
    *_listed(
        3,
        name="Miami Beach Hotel",
        rooms=147,
        status="under_construction",
        page=19,
        status_raw="UNDER CONSTRUCTION",
    ),
    *_listed(
        4,
        name="Dolce",
        rooms=90,
        status="under_construction",
        page=19,
        status_raw="UNDER CONSTRUCTION",
    ),
]

RENO_ROWS: list[FieldRow] = [
    *_listed(
        5,
        name="Delano South Beach",
        rooms=193,
        status="planned",
        page=15,
        status_raw="Other high-profile renovation projects include the 193-room Delano South Beach",
    ),
    *_listed(
        6,
        name="SLS South Beach",
        rooms=140,
        status="planned",
        page=15,
        status_raw="the 140-room SLS South Beach Miami",
    ),
    *_listed(
        7,
        name="Rosewood The Raleigh",
        rooms=103,
        status="planned",
        page=15,
        status_raw="the 103-room Rosewood The Raleigh",
    ),
    *_listed(
        8,
        name="Shore Club",
        rooms=308,
        status="planned",
        page=15,
        status_raw="the 308-room Shore Club",
    ),
    *_listed(
        9,
        name="Royal Palm",
        rooms=393,
        status="planned",
        page=15,
        status_raw="the 393-room Royal Palm",
    ),
]

LIVE_ROWS: list[FieldRow] = [*STATED_ROWS, *UC_ROWS, *RENO_ROWS]


def test_qa6_live_shape_renovation_projects_are_not_planned_supply() -> None:
    s = read_supply_growth(
        LIVE_ROWS, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"]
    )
    # The three stage rows come out as the report states them — never 1,137.
    assert s.under_construction_rooms == 1326 and s.under_construction_rooms_basis == "reported"
    assert s.final_planning_rooms == 1300 and s.final_planning_rooms_basis == "reported"
    assert s.planned_rooms == 0 and s.planned_rooms_basis == "reported"
    assert s.planned_reason is None
    assert s.existing_rooms == 23162
    # No stage was summed; the round-5 "summed instead" sentence is absent.
    assert s.detail is not None
    assert "summed" not in s.detail
    assert stated_zero_summed_sentence("planned") not in s.detail
    # The five renovation projects are listed apart, with their keys summed.
    reno = s.renovation_hotels or []
    assert [h.name for h in reno] == [
        "Delano South Beach",
        "SLS South Beach",
        "Rosewood The Raleigh",
        "Shore Club",
        "Royal Palm",
    ]
    assert all(h.bucket == "renovation" for h in reno)
    assert all(h.status == "planned" for h in reno)  # the status as listed is kept
    # Evidence kept on every row: the sentence opener on the first, the fragments on its siblings.
    assert reno[0].evidence is not None and "renovation projects" in reno[0].evidence
    assert reno[1].evidence == "the 140-room SLS South Beach Miami"
    assert sum(h.keys or 0 for h in reno) == 1137
    assert s.renovation_rooms_listed == 1137
    assert s.renovation_rooms_temporarily_closed == 2000
    # The pipeline list holds only the four under-construction rows.
    hotels = s.pipeline_hotels or []
    assert len(hotels) == 4 and all(h.bucket == "under_construction" for h in hotels)
    # The exclusion sentence leads the detail.
    assert renovation_excluded_sentence(5, 1137) == EXCLUSION
    assert s.detail.startswith(EXCLUSION)
    # Traceability: the stated 0, the stated totals and the stated closed figure are inputs.
    names = [r.field_name for r in s.inputs]
    assert "market_study.supply.planned_rooms" in names
    assert "under_construction.total_rooms" in names
    assert "market_study.supply.final_planning_rooms" in names
    assert "market_study.supply.renovation_rooms_temporarily_closed" in names
    assert "under_construction.5.rooms" not in names  # renovation keys never feed a figure


def test_qa6_exclusion_sentence_cannot_be_routed_onto_a_stage_row_by_the_web() -> None:
    """MarketTab routes detail sentences by words (``ROW_SENTENCE``): a bare
    "planned" lands on the Planned dash, "existing submarket inventory" on the
    inventory row. The sentence must say neither."""
    for s in (renovation_excluded_sentence(5, 1137), renovation_excluded_sentence(1, None)):
        assert "planned" not in s.lower()
        assert "existing submarket inventory" not in s.lower()
        assert "under construction" not in s.lower() and "final planning" not in s.lower()
    assert renovation_excluded_sentence(1, 193) == (
        "1 listed renovation project (193 rooms) is existing inventory and is not counted as new supply."
    )
    assert renovation_excluded_sentence(2, None) == (
        "2 listed renovation projects are existing inventory and are not counted as new supply."
    )


def test_qa6_round5_rule_still_sums_a_genuine_stated_zero_planned_list() -> None:
    """The same list with status "planned" and NO renovation language anywhere
    in its evidence is Planned supply: the round-5 stated-0 → summed rule holds."""
    planned_rows = [
        *_listed(5, name="Project E", rooms=193, status="planned", page=15, status_raw="PLANNED"),
        *_listed(6, name="Project F", rooms=140, status="planned", page=15, status_raw="PLANNED"),
        *_listed(7, name="Project G", rooms=103, status="planned", page=15, status_raw=None),
        *_listed(8, name="Project H", rooms=308, status="planned", page=15, status_raw="Planned"),
        *_listed(9, name="Project I", rooms=393, status="planned", page=15, status_raw="PLANNED"),
    ]
    stated = [r for r in STATED_ROWS if "renovation" not in r.field_name]
    s = read_supply_growth(
        [*stated, *UC_ROWS, *planned_rows],
        has_documents=True,
        as_of_year=AS_OF,
        market_terms=["Miami Beach"],
    )
    assert s.renovation_hotels == []
    assert s.renovation_rooms_listed is None and s.renovation_rooms_temporarily_closed is None
    assert len([h for h in (s.pipeline_hotels or []) if h.bucket == "planned"]) == 5
    assert s.planned_rooms == 1137 and s.planned_rooms_basis == "summed"
    assert s.detail is not None and s.detail.startswith(stated_zero_summed_sentence("planned"))
    assert "renovation" not in s.detail
    assert s.under_construction_rooms == 1326 and s.final_planning_rooms == 1300


def test_qa6_bucket_rule_reads_the_status_value_and_the_evidence() -> None:
    # Status value says it.
    assert _bucket_for("renovation", default=None) == "renovation"
    assert _bucket_for("Temporarily closed", default="under_construction") == "renovation"
    assert _bucket_for("closed for renovation", default=None) == "renovation"
    assert _bucket_for("Reopening 2027", default=None) == "renovation"
    # The status ref's raw text says it, whatever stage word the extractor chose.
    assert (
        _bucket_for(
            "planned", default=None, evidence="Other high-profile renovation projects include …"
        )
        == "renovation"
    )
    assert (
        _bucket_for("under_construction", default=None, evidence="closed for a full refurbishment")
        == "renovation"
    )
    # No renovation language: the three stages are read as before.
    assert _bucket_for("planned", default=None, evidence="PLANNED") == "planned"
    assert (
        _bucket_for("Under Construction", default=None, evidence="UNDER CONSTRUCTION")
        == "under_construction"
    )
    assert _bucket_for("Final Planning", default=None, evidence=None) == "final_planning"
    assert _bucket_for(None, default="under_construction", evidence=None) == "under_construction"
    # "open" / "opened" alone is still not a pipeline status (not a re-opening).
    assert _bucket_for("Open", default=None) is None


def test_qa6_evidence_falls_back_to_name_and_rooms_only_without_a_status_ref() -> None:
    no_status = _listed(
        5,
        name="Delano South Beach",
        rooms=193,
        status=None,
        page=15,
        status_raw=None,
        name_raw="renovation projects include the 193-room Delano South Beach",
        rooms_raw="the 193-room Delano South Beach",
    )
    s = read_supply_growth(
        [*STATED_ROWS, *UC_ROWS, *no_status],
        has_documents=True,
        as_of_year=AS_OF,
        market_terms=["Miami Beach"],
    )
    reno = s.renovation_hotels or []
    assert [h.name for h in reno] == ["Delano South Beach"] and reno[0].bucket == "renovation"
    assert reno[0].evidence is not None and "renovation" in reno[0].evidence
    assert s.renovation_rooms_listed == 193
    assert s.detail is not None and s.detail.startswith(
        "1 listed renovation project (193 rooms) is existing inventory and is not counted as new supply."
    )
    # With a status ref present, the status ref's raw text decides — the name's sentence does not.
    with_status = _listed(
        5,
        name="Project E",
        rooms=193,
        status="planned",
        page=15,
        status_raw="PLANNED",
        name_raw="renovation projects include the 193-room Project E",
    )
    stated = [r for r in STATED_ROWS if "renovation" not in r.field_name]
    s2 = read_supply_growth(
        [*stated, *UC_ROWS, *with_status],
        has_documents=True,
        as_of_year=AS_OF,
        market_terms=["Miami Beach"],
    )
    assert s2.renovation_hotels == []
    assert [h.bucket for h in (s2.pipeline_hotels or []) if h.name == "Project E"] == ["planned"]


def test_qa6_sentence_siblings_inherit_only_with_the_evidence_for_it() -> None:
    """A sibling inherits the renovation bucket only when its status raw text
    is a stage-word-free prose fragment, on the same page, with the same status
    value, right after a renovation project. A printed "PLANNED", a missing raw
    text, another page or another status value stays what the extractor said."""
    opener = "Other high-profile renovation projects include the 193-room Delano South Beach"
    rows = [
        *STATED_ROWS,
        *UC_ROWS,
        *_listed(
            5, name="Delano South Beach", rooms=193, status="planned", page=15, status_raw=opener
        ),
        *_listed(
            6,
            name="SLS South Beach",
            rooms=140,
            status="planned",
            page=15,
            status_raw="the 140-room SLS South Beach Miami",
        ),
        # Printed status: a real Planned project the page also lists.
        *_listed(7, name="Project G", rooms=100, status="planned", page=15, status_raw="PLANNED"),
        # Fragment again, but the chain was broken by the printed row above.
        *_listed(
            8,
            name="Project H",
            rooms=50,
            status="planned",
            page=15,
            status_raw="the 50-room Project H",
        ),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert [h.name for h in (s.renovation_hotels or [])] == [
        "Delano South Beach",
        "SLS South Beach",
    ]
    assert [h.name for h in (s.pipeline_hotels or []) if h.bucket == "planned"] == [
        "Project G",
        "Project H",
    ]
    assert s.renovation_rooms_listed == 333
    assert (
        s.planned_rooms == 150 and s.planned_rooms_basis == "summed"
    )  # round-5 rule on the genuine list

    # Another page, a missing raw text, or another status value: no inheritance.
    rows2 = [
        *STATED_ROWS,
        *UC_ROWS,
        *_listed(
            5, name="Delano South Beach", rooms=193, status="planned", page=15, status_raw=opener
        ),
        *_listed(
            6,
            name="Other page",
            rooms=140,
            status="planned",
            page=16,
            status_raw="the 140-room Other page",
        ),
        *_listed(7, name="No raw", rooms=103, status="planned", page=15, status_raw=None),
        *_listed(
            8,
            name="Other status",
            rooms=308,
            status="final_planning",
            page=15,
            status_raw="the 308-room Other status",
        ),
    ]
    s2 = read_supply_growth(
        rows2, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"]
    )
    assert [h.name for h in (s2.renovation_hotels or [])] == ["Delano South Beach"]
    assert sorted(
        h.name or "" for h in (s2.pipeline_hotels or []) if h.bucket != "under_construction"
    ) == [
        "No raw",
        "Other page",
        "Other status",
    ]


def test_qa6_renovation_rows_pass_the_market_gate_like_any_listed_project() -> None:
    other = [
        *_listed(
            5,
            name="Fairmont Orlando",
            rooms=400,
            status="planned",
            page=15,
            status_raw="renovation projects include the 400-room Fairmont Orlando",
        ),
        _row("under_construction.5.market", "Orlando, FL", page=15),
    ]
    s = read_supply_growth(
        [*STATED_ROWS, *UC_ROWS, *other],
        has_documents=True,
        as_of_year=AS_OF,
        market_terms=["Miami Beach"],
    )
    assert s.renovation_hotels == []
    assert s.pipeline_filter is not None and s.pipeline_filter.other_market_rows == 1
    assert s.renovation_rooms_listed is None
    assert (
        s.renovation_rooms_temporarily_closed == 2000
    )  # the stated figure is the report's, not the list's


def test_qa6_api_block_carries_the_renovation_fields() -> None:
    from app.api.market import MarketSupplyGrowthBlock

    s = read_supply_growth(
        LIVE_ROWS, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"]
    )
    block = MarketSupplyGrowthBlock.of(s)
    assert block.planned_rooms == 0 and block.planned_rooms_basis == "reported"
    assert len(block.renovation_hotels) == 5 and all(
        h.bucket == "renovation" for h in block.renovation_hotels
    )
    assert len(block.pipeline_hotels) == 4
    assert block.renovation_rooms_listed == 1137
    assert block.renovation_rooms_temporarily_closed == 2000
    assert block.detail is not None and block.detail.startswith(EXCLUSION)
    dumped = block.model_dump()
    assert dumped["renovation_hotels"][0]["name"] == "Delano South Beach"
