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
    stage_unread,
    stated_zero_summed_sentence,
)

AS_OF = 2026
DOC = "Miami Beach-Hospitality-Submarket-2025-12-10.pdf"
RENO_SENTENCE = (
    "Other high-profile renovation projects include the 193-room Delano South Beach, "
    "the 140-room SLS South Beach Miami, the 103-room Rosewood The Raleigh, "
    "the 308-room Shore Club and the 393-room Royal Palm."
)
EXCLUSION = (
    "5 listed renovation projects (1,137 rooms) are existing inventory and are not counted as new supply "
    "(4 read from the same sentence as a named renovation project)."
)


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
    # Review (F1a): the opener is stated; its four sentence siblings are inferred — and said so.
    assert [h.basis for h in reno] == ["stated", "inferred", "inferred", "inferred", "inferred"]
    assert all(h.basis is None for h in (s.pipeline_hotels or []))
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
    assert renovation_excluded_sentence(5, 1137, inferred=4) == EXCLUSION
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
    for s in (
        renovation_excluded_sentence(5, 1137),
        renovation_excluded_sentence(1, None),
        renovation_excluded_sentence(5, 1137, inferred=4),
    ):
        assert "planned" not in s.lower()
        assert "existing submarket inventory" not in s.lower()
        assert "under construction" not in s.lower() and "final planning" not in s.lower()
    assert renovation_excluded_sentence(1, 193) == (
        "1 listed renovation project (193 rooms) is existing inventory and is not counted as new supply."
    )
    assert renovation_excluded_sentence(2, None) == (
        "2 listed renovation projects are existing inventory and are not counted as new supply."
    )
    # Nothing inferred → nothing disclosed (no "(0 read from …)").
    assert renovation_excluded_sentence(2, 300, inferred=0) == (
        "2 listed renovation projects (300 rooms) are existing inventory and are not counted as new supply."
    )
    assert renovation_excluded_sentence(2, 300, inferred=1) == (
        "2 listed renovation projects (300 rooms) are existing inventory and are not counted as new supply "
        "(1 read from the same sentence as a named renovation project)."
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
    assert [h["basis"] for h in dumped["renovation_hotels"]] == ["stated"] + ["inferred"] * 4
    assert all(h["basis"] is None for h in dumped["pipeline_hotels"])


# ───────────── QA round 6 review — F1a / F1b / F2 regressions ─────────────


def test_review_f1a_a_development_fragment_on_the_same_page_is_not_a_renovation_sibling() -> None:
    """CoStar prose: "Other high-profile renovation projects include the 193-room
    Delano… Separately, the 300-room XYZ is slated to break ground in 2027." The
    old rule read XYZ (same page, same status, stage-word-free raw text) as a
    renovation sibling and 300 rooms vanished from Planned. Development language
    in the fragment keeps it the extractor's "planned": the 300 rooms count."""
    rows = [
        *STATED_ROWS,
        *UC_ROWS,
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
            name="XYZ",
            rooms=300,
            status="planned",
            page=15,
            status_raw="the 300-room XYZ is slated to break ground in 2027",
        ),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    reno = s.renovation_hotels or []
    assert [(h.name, h.basis) for h in reno] == [("Delano South Beach", "stated")]
    xyz = [h for h in (s.pipeline_hotels or []) if h.name == "XYZ"]
    assert len(xyz) == 1 and xyz[0].bucket == "planned" and xyz[0].basis is None
    # The report states Planned 0 beside a genuine planned project → the round-5 rule sums it.
    assert s.planned_rooms == 300 and s.planned_rooms_basis == "summed"
    assert s.renovation_rooms_listed == 193
    assert s.detail is not None and s.detail.startswith(
        "1 listed renovation project (193 rooms) is existing inventory and is not counted as new supply."
    )
    assert "read from the same sentence" not in s.detail


def test_review_f1a_every_development_phrase_blocks_inheritance() -> None:
    opener = "Other high-profile renovation projects include the 193-room Delano South Beach"
    phrases = [
        "the 300-room XYZ will break ground in 2027",
        "the 300-room XYZ, a groundbreaking set for 2027",
        "the 300-room XYZ being developed by ABC",
        "the 300-room XYZ proposed for the site",
        "the 300-room XYZ slated for 2027",
        "a new-build 300-room XYZ",
        "a new hotel, the 300-room XYZ",
        "the 300-room XYZ to be constructed in 2027",
        "the 300-room XYZ to deliver in 2027",
        "the 300-room XYZ to open in 2027",
        "the 300-room XYZ opening 2027",
        "the 300-room XYZ scheduled for 2027",
        "the 300-room XYZ planned to start in 2027",
    ]
    for phrase in phrases:
        rows = [
            *STATED_ROWS,
            *UC_ROWS,
            *_listed(5, name="Delano South Beach", rooms=193, status="planned", page=15, status_raw=opener),
            *_listed(6, name="XYZ", rooms=300, status="planned", page=15, status_raw=phrase),
        ]
        s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
        assert [h.name for h in (s.renovation_hotels or [])] == ["Delano South Beach"], phrase
        assert s.planned_rooms == 300, phrase


def test_review_f1a_a_long_fragment_or_an_index_gap_breaks_the_chain() -> None:
    opener = "Other high-profile renovation projects include the 193-room Delano South Beach"
    long_fragment = (
        "the 140-room SLS South Beach Miami whose owners have said very little about "
        "what the next few years hold for it"
    )
    assert len(long_fragment.split()) > 12
    rows = [
        *STATED_ROWS,
        *UC_ROWS,
        *_listed(5, name="Delano South Beach", rooms=193, status="planned", page=15, status_raw=opener),
        *_listed(6, name="SLS South Beach", rooms=140, status="planned", page=15, status_raw=long_fragment),
        # Index 8 right after 6: a gap in the extractor's list, so no sentence continuity.
        *_listed(8, name="Shore Club", rooms=308, status="planned", page=15, status_raw="the 308-room Shore Club"),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert [h.name for h in (s.renovation_hotels or [])] == ["Delano South Beach"]
    assert sorted(h.name or "" for h in (s.pipeline_hotels or []) if h.bucket == "planned") == [
        "SLS South Beach",
        "Shore Club",
    ]
    assert s.planned_rooms == 448 and s.planned_rooms_basis == "summed"
    # Consecutive indices (5, 6, 7) still chain, and the chain runs through an inferred row.
    rows2 = [
        *STATED_ROWS,
        *UC_ROWS,
        *_listed(5, name="Delano South Beach", rooms=193, status="planned", page=15, status_raw=opener),
        *_listed(6, name="SLS South Beach", rooms=140, status="planned", page=15, status_raw="the 140-room SLS South Beach Miami"),
        *_listed(7, name="Shore Club", rooms=308, status="planned", page=15, status_raw="the 308-room Shore Club"),
    ]
    s2 = read_supply_growth(rows2, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert [(h.name, h.basis) for h in (s2.renovation_hotels or [])] == [
        ("Delano South Beach", "stated"),
        ("SLS South Beach", "inferred"),
        ("Shore Club", "inferred"),
    ]
    assert s2.planned_rooms == 0 and s2.planned_rooms_basis == "reported"
    assert s2.detail is not None and "(2 read from the same sentence as a named renovation project)" in s2.detail


def test_review_f1b_a_printed_stage_cell_wins_over_renovation_words_in_the_same_cell() -> None:
    """Status "under_construction", raw "UNDER CONSTRUCTION — adaptive reuse /
    renovation of the former bank tower": a printed stage cell. The old rule let
    the renovation regex override it and an under-construction hotel left the
    supply count. The printed stage wins; the regex reads the status VALUE only."""
    bank = "UNDER CONSTRUCTION — adaptive reuse / renovation of the former bank tower"
    assert _bucket_for("under_construction", default=None, evidence=bank) is None
    assert stage_unread("under_construction", bank)  # review pass 18: disclosed, not counted
    assert _bucket_for("Planned", default=None, evidence="PLANNED — full renovation and re-opening") is None
    assert stage_unread("Planned", "PLANNED — full renovation and re-opening")  # review pass 18: disclosed, not counted
    assert _bucket_for("Final Planning", default=None, evidence="FINAL PLANNING (refurbishment)") is None
    assert stage_unread("Final Planning", "FINAL PLANNING (refurbishment)")  # review pass 18: disclosed, not counted
    # The status VALUE still decides when it is the one saying renovation.
    assert _bucket_for("Closed for renovation", default=None, evidence="UNDER CONSTRUCTION") == "renovation"
    # Prose evidence without a stage word still does (round-6 rule intact).
    assert _bucket_for("under_construction", default=None, evidence="closed for a full refurbishment") == "renovation"

    rows = [
        *STATED_ROWS,
        *UC_ROWS,
        *_listed(5, name="Bank Tower Hotel", rooms=200, status="under_construction", page=19, status_raw=bank),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.renovation_hotels == [] and s.renovation_rooms_listed is None
    # Review pass 18 (F1b decided): the renovation-noted stage cell is listed
    # in no stage and disclosed — neither counted nor set apart as renovation.
    uc = [h for h in (s.pipeline_hotels or []) if h.bucket == "under_construction"]
    assert "Bank Tower Hotel" not in [h.name for h in uc] and len(uc) == 4
    bank_row = [h for h in (s.pipeline_hotels or []) if h.name == "Bank Tower Hotel"]
    assert len(bank_row) == 1 and bank_row[0].bucket is None
    assert s.stage_unread_rows == 1
    assert s.detail is not None and 'Renovation noted beside the stage for 1 listed project ("Bank Tower Hotel")' in s.detail
    assert "Stage not read" not in s.detail
    # The stated UC total stays the report's.
    assert s.under_construction_rooms == 1326 and s.under_construction_rooms_basis == "reported"


def test_review_f2_renovated_rooms_is_not_the_temporarily_closed_figure() -> None:
    stated = [r for r in STATED_ROWS if "renovation" not in r.field_name]
    rows = [
        *stated,
        _row("market_study.supply.renovated_rooms", 450, page=15, raw="450 rooms were renovated in 2024"),
        *UC_ROWS,
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.renovation_rooms_temporarily_closed is None
    assert "market_study.supply.renovated_rooms" not in [r.field_name for r in s.inputs]
    # The exact live leaf is still read.
    s2 = read_supply_growth(LIVE_ROWS, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s2.renovation_rooms_temporarily_closed == 2000
    # So is a closed / temporarily spelling that is not the exact leaf.
    rows3 = [
        *stated,
        _row("market_study.supply.rooms_closed_for_renovation", 1800, page=15),
        *UC_ROWS,
    ]
    s3 = read_supply_growth(rows3, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s3.renovation_rooms_temporarily_closed == 1800


def test_review_f8_prose_with_everyday_stage_words_is_still_read_by_the_renovation_regex() -> None:
    """Review pass 2 (F8): the F1b printed-cell rule fired on everyday words
    ("planned", "open", "existing"), so a renovation written as PROSE with an
    extractor-guessed status "planned" skipped the regex and was summed into
    Planned supply. Prose is a cell only when it reads like one."""
    from app.services.market_study_reader import _is_printed_stage_cell

    delano = "The 193-room Delano South Beach closed for renovation in 2024 and is planned to re-open in 2026"
    assert not _is_printed_stage_cell(delano)
    assert _bucket_for("planned", default=None, evidence=delano) == "renovation"
    # Short prose that merely contains a stage word is not a cell either.
    short = "Delano closed for renovation, planned to re-open 2026"
    assert not _is_printed_stage_cell(short)
    assert _bucket_for("planned", default=None, evidence=short) == "renovation"
    assert _bucket_for("under_construction", default=None, evidence="existing hotel closed for a refurbishment") == "renovation"
    # The printed cells still win (F1b intact): led by a stage token, or upper-case cell style.
    bank = "UNDER CONSTRUCTION — adaptive reuse / renovation of the former bank tower"
    assert _is_printed_stage_cell(bank)
    assert _bucket_for("under_construction", default=None, evidence=bank) is None
    assert stage_unread("under_construction", bank)  # review pass 18: disclosed, not counted
    assert _is_printed_stage_cell("Planned") and _is_printed_stage_cell("FINAL PLANNING")
    assert _bucket_for("Planned", default=None, evidence="PLANNED — full renovation and re-opening") is None
    assert stage_unread("Planned", "PLANNED — full renovation and re-opening")  # review pass 18: disclosed, not counted
    # An upper-case cell that itself says renovation is not a stage cell.
    assert not _is_printed_stage_cell("CLOSED FOR RENOVATION")
    assert _bucket_for("planned", default=None, evidence="CLOSED FOR RENOVATION") == "renovation"
    # The original round-6 case is unchanged.
    assert _bucket_for("under_construction", default=None, evidence="closed for a full refurbishment") == "renovation"

    # End to end: the Delano prose beside the stated Planned 0 → renovation, Planned stays 0.
    rows = [
        *STATED_ROWS,
        *UC_ROWS,
        *_listed(5, name="Delano South Beach", rooms=193, status="planned", page=15, status_raw=delano),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert [(h.name, h.basis) for h in (s.renovation_hotels or [])] == [("Delano South Beach", "stated")]
    assert s.planned_rooms == 0 and s.planned_rooms_basis == "reported"
    assert s.renovation_rooms_listed == 193
    # The live b67bfdee shape still holds.
    live = read_supply_growth(LIVE_ROWS, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert (live.under_construction_rooms, live.final_planning_rooms, live.planned_rooms) == (1326, 1300, 0)
    assert len(live.renovation_hotels or []) == 5
    assert [h.basis for h in live.renovation_hotels or []] == ["stated"] + ["inferred"] * 4


def test_review_f16_a_supply_stage_phrase_lead_is_printed_whatever_its_case_or_length() -> None:
    """Review pass 3 (F16): only an UPPER-CASE lead won "whatever its note
    says"; a Title Case lead with a renovation phrase after it fell to the
    renovation regex. A SUPPLY-stage PHRASE lead is a printed stage regardless
    of case and length."""
    from app.services.market_study_reader import _is_printed_stage_cell

    title_bank = "Under Construction — adaptive reuse / renovation of the former bank tower"
    final = "Final planning – repositioning of the former office tower"  # noqa: RUF001 — en dash, as CoStar prints it
    long_caps = (
        "UNDER CONSTRUCTION — ADAPTIVE REUSE / RENOVATION OF THE FORMER BANK TOWER "
        "WITH A NEW ROOFTOP BAR AND TWO HUNDRED ADDITIONAL KEYS"
    )
    assert len(long_caps.split()) > 12
    for cell in (title_bank, final, long_caps, "under development — renovation of the old wing", "UC"):
        assert _is_printed_stage_cell(cell), cell
    assert _bucket_for("under_construction", default=None, evidence=title_bank) is None
    assert stage_unread("under_construction", title_bank)  # review pass 18: disclosed, not counted
    assert _bucket_for("final_planning", default=None, evidence=final) is None
    assert stage_unread("final_planning", final)  # review pass 18: disclosed, not counted
    assert _bucket_for("under_construction", default=None, evidence=long_caps) is None
    assert stage_unread("under_construction", long_caps)  # review pass 18: disclosed, not counted
    # A single supply-stage word standing as the cell, any case.
    for cell in ("Planned", "proposed", "PLANNED — full renovation and re-opening", "Proposed (2027)", "Planned: renovation"):
        assert _is_printed_stage_cell(cell), cell
    assert _bucket_for("planned", default=None, evidence="Planned: renovation of the 100-room X") is None
    assert stage_unread("planned", "Planned: renovation of the 100-room X")  # review pass 18: disclosed, not counted
    # The Delano prose and the everyday-word leads stay renovation.
    delano = "The 193-room Delano South Beach closed for renovation in 2024 and is planned to re-open in 2026"
    assert _bucket_for("planned", default=None, evidence=delano) == "renovation"
    assert _bucket_for("planned", default=None, evidence="planned to re-open after renovation") == "renovation"
    assert _bucket_for("under_construction", default=None, evidence="existing hotel closed for a refurbishment") == "renovation"
    assert _bucket_for("under_construction", default=None, evidence="closed for a full refurbishment") == "renovation"
    # Live b67bfdee shape.
    live = read_supply_growth(LIVE_ROWS, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert (live.under_construction_rooms, live.final_planning_rooms, live.planned_rooms) == (1326, 1300, 0)
    assert [h.basis for h in live.renovation_hotels or []] == ["stated"] + ["inferred"] * 4


def test_review_f20_an_upper_case_everyday_lead_never_overrides_the_renovation_phrase() -> None:
    """Review pass 3 (F20): "OPEN - CLOSED FOR RENOVATION UNTIL 2026" with
    status "open" was read as a printed cell → bucket None → the 200-room closed
    hotel vanished from the pipeline AND the footnote. The upper-case override
    applies to SUPPLY-stage leads only; open / existing / operating never."""
    from app.services.market_study_reader import _is_printed_stage_cell

    for cell in (
        "OPEN - CLOSED FOR RENOVATION UNTIL 2026",
        "EXISTING — TEMPORARILY CLOSED FOR RENOVATION",
        "Operating; closed for refurbishment Q3",
    ):
        assert not _is_printed_stage_cell(cell), cell
    assert _bucket_for("open", default=None, evidence="OPEN - CLOSED FOR RENOVATION UNTIL 2026") == "renovation"
    assert _bucket_for("existing", default=None, evidence="EXISTING — TEMPORARILY CLOSED FOR RENOVATION") == "renovation"
    # A bare everyday-word cell is still read as the status says (not a pipeline stage).
    assert _is_printed_stage_cell("OPEN") and _bucket_for("open", default=None, evidence="OPEN") is None
    # End to end: the closed hotel is listed apart with its 200 keys, and in the footnote.
    rows = [
        *STATED_ROWS,
        *UC_ROWS,
        *_listed(5, name="Closed Hotel", rooms=200, status="open", page=19, status_raw="OPEN - CLOSED FOR RENOVATION UNTIL 2026"),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert [(h.name, h.keys, h.basis) for h in (s.renovation_hotels or [])] == [("Closed Hotel", 200, "stated")]
    assert s.renovation_rooms_listed == 200
    assert s.detail is not None and s.detail.startswith(
        "1 listed renovation project (200 rooms) is existing inventory and is not counted as new supply."
    )
    assert len(s.pipeline_hotels or []) == 4


def test_review_f25_only_an_explicit_supply_stage_lead_is_a_printed_cell() -> None:
    """Review pass 4 (F25): the lead set inherited "opening", "delivered",
    "deferred", "abandoned" from PIPELINE_TOKENS and a bare hyphen counted as a
    cell separator, so "Opening (2026) after renovation" and "Under-Renovation
    2026" were printed cells and the renovation test was skipped (→ planned)."""
    from app.services.market_study_reader import _is_printed_stage_cell

    for probe in ("Opening (2026) after renovation", "Under-Renovation 2026", "Delivered - renovation complete 2027"):
        assert not _is_printed_stage_cell(probe), probe
    assert _bucket_for("planned", default=None, evidence="Opening (2026) after renovation") == "renovation"
    assert _bucket_for("planned", default=None, evidence="Under-Renovation 2026") == "renovation"
    # Bare cells keep the bucket they had: the status value decides.
    # Review pass 14: "Deferred" is a shelved project — a printed cell, disclosed rather than summed.
    assert _is_printed_stage_cell("Deferred") and _bucket_for("Deferred", default=None, evidence="Deferred") is None
    assert _is_printed_stage_cell("Abandoned") and _bucket_for("Abandoned", default=None, evidence="Abandoned") is None
    assert _bucket_for("deferred", default=None, evidence="Deferred") == _bucket_for("deferred", default=None)
    assert _bucket_for("abandoned", default=None, evidence="Abandoned") == _bucket_for("abandoned", default=None)
    # The explicit leads.
    assert _is_printed_stage_cell("UC") and _bucket_for("UC", default=None, evidence="UC") == "under_construction"
    assert _is_printed_stage_cell("Proposed (2027)") and _bucket_for("proposed", default=None, evidence="Proposed (2027)") == "planned"
    assert _is_printed_stage_cell("Planned - 2027") and _bucket_for("planned", default=None, evidence="Planned - 2027") == "planned"
    for lead in ("prospective", "unentitled"):
        assert _is_printed_stage_cell(f"{lead.title()} — renovation note"), lead
    # Review pass 15: "early" alone is a timing, never a stage lead; "Early Planning" is.
    assert not _is_printed_stage_cell("Early — renovation note")
    assert _is_printed_stage_cell("Early Planning — renovation note")
    # A spaced hyphen is a separator; one inside a word is not.
    assert _is_printed_stage_cell("Planned - renovation of the old wing")
    assert not _is_printed_stage_cell("Planned-renovation of the old wing")
    # The pass-3 cases are unchanged.
    assert _is_printed_stage_cell("Under Construction — adaptive reuse / renovation of the former bank tower")
    assert _is_printed_stage_cell("Final planning – repositioning of the former office tower")  # noqa: RUF001
    assert not _is_printed_stage_cell("OPEN - CLOSED FOR RENOVATION UNTIL 2026")
    delano = "The 193-room Delano South Beach closed for renovation in 2024 and is planned to re-open in 2026"
    assert _bucket_for("planned", default=None, evidence=delano) == "renovation"
    live = read_supply_growth(LIVE_ROWS, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert (live.under_construction_rooms, live.final_planning_rooms, live.planned_rooms) == (1326, 1300, 0)
    assert [h.basis for h in live.renovation_hotels or []] == ["stated"] + ["inferred"] * 4


# ───────────── QA round 6 review pass 5 — F34 / F35 / F36 ─────────────


def _live_shape_holds() -> None:
    live = read_supply_growth(LIVE_ROWS, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert (live.under_construction_rooms, live.final_planning_rooms, live.planned_rooms) == (1326, 1300, 0)
    assert [h.basis for h in live.renovation_hotels or []] == ["stated"] + ["inferred"] * 4
    assert live.stage_unread_rows == 0
    assert live.detail is not None and live.detail.startswith(EXCLUSION) and "Stage not read" not in live.detail


def test_review_f34_u_slash_c_is_one_stage_token() -> None:
    """Review pass 5 (F34): ``_SPLIT_RE`` splits on "/", so CoStar's "U/C" cell
    tokenised to ["u", "c"] — no stage token, the default bucket (None → the
    project fell out of every stage) and a "sentence fragment" that could
    inherit a renovation sibling."""
    from app.services.market_study_reader import (
        _is_printed_stage_cell,
        _is_sentence_fragment,
        _tokens,
    )

    assert _tokens("U/C") == ["uc"] and _tokens("u / c") == ["uc"]
    for cell in ("U/C", "u/c", "U/C — 2027", "U/C (opens 2027)"):
        assert _is_printed_stage_cell(cell), cell
        assert not _is_sentence_fragment(cell), cell
    for cell in ("U/C", "u/c", "U/C — 2027"):
        assert _bucket_for(cell, default=None) == "under_construction", cell
    # Review pass 14: a stage with an opening / delivery date may lie in the past — disclosed, never summed.
    assert _bucket_for("U/C (opens 2027)", default=None) is None
    # A status of "U/C" beside renovation prose in the name's sentence stays a
    # printed stage (the cell decides), and never inherits a renovation sibling.
    rows = [
        *STATED_ROWS,
        *_listed(1, name="Closed Hotel", rooms=200, status="closed for renovation", page=9,
                 status_raw="closed for renovation"),
        *_listed(2, name="Tower Hotel", rooms=300, status="U/C", page=9, status_raw="U/C"),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert [(h.name, h.bucket) for h in s.pipeline_hotels or []] == [("Tower Hotel", "under_construction")]
    assert [(h.name, h.basis) for h in s.renovation_hotels or []] == [("Closed Hotel", "stated")]
    _live_shape_holds()


def test_review_f35_only_final_planning_is_final_planning() -> None:
    """Review pass 5 (F35): ``"planning" in s`` was tested before PLANNED_TOKENS,
    so "Early Planning", "Pre-Planning", "In Planning", "Late Planning" all read
    as final_planning. A planning cell is final planning only with "final"."""
    for cell in ("Early Planning", "Pre-Planning", "In Planning", "Planning", "EARLY PLANNING"):
        assert _bucket_for(cell, default=None) == "planned", cell
    # Review pass 13: "Late Planning" is not a stage name in the vocabulary — disclosed, never summed.
    assert _bucket_for("Late Planning", default=None) is None
    for cell in ("Final Planning", "FINAL PLANNING", "final_planning", "Final", "Planning — Final"):
        assert _bucket_for(cell, default=None) == "final_planning", cell
    rows = [
        *STATED_ROWS,
        *_listed(1, name="Early Hotel", rooms=100, status="Early Planning", page=9, status_raw="Early Planning"),
        *_listed(2, name="Pre Hotel", rooms=110, status="Pre-Planning", page=9, status_raw="Pre-Planning"),
        *_listed(3, name="In Hotel", rooms=120, status="In Planning", page=9, status_raw="In Planning"),
        *_listed(4, name="Late Hotel", rooms=130, status="Late Planning", page=9, status_raw="Late Planning"),
        *_listed(5, name="Final Hotel", rooms=140, status="Final Planning", page=9, status_raw="Final Planning"),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert {h.name: h.bucket for h in s.pipeline_hotels or []} == {
        "Early Hotel": "planned", "Pre Hotel": "planned", "In Hotel": "planned", "Late Hotel": None,
        "Final Hotel": "final_planning",
    }
    # The stated totals still stand (FP 1,300 reported; Planned 0 overridden by the four summed).
    assert s.final_planning_rooms == 1300 and s.final_planning_rooms_basis == "reported"
    assert s.planned_rooms == 330 and s.planned_rooms_basis == "summed"
    # The live b67 FP 1,300 is the report's STATED total (market_study.supply.
    # final_planning_rooms), not a sum of listed "Final Planning" rows — F35
    # cannot move it.
    _live_shape_holds()


def test_review_f36_abbreviated_and_dated_statuses_are_read_and_an_unread_one_is_counted() -> None:
    """Review pass 5 (F36): "Under Const." / "Under Const", "Entitled" and
    "Opening 2026" passed ``_is_printed_stage_cell`` but fell to the default
    bucket — silently dropped from every stage. A status the reader still cannot
    map is counted in ``stage_unread_rows`` and said in the detail sentence."""
    from app.services.market_study_reader import (
        _is_printed_stage_cell,
        stage_unread,
        stage_unread_sentence,
    )

    for cell in ("Under Const.", "Under Const", "UNDER CONST.", "Under Const. — adaptive reuse / renovation"):
        assert _is_printed_stage_cell(cell), cell
    for cell in ("Under Const.", "Under Const", "UNDER CONST."):
        assert _bucket_for(cell, default=None) == "under_construction", cell
    # As EVIDENCE the abbreviated cell wins over renovation words after it (F1b, like "Under Construction — …").
    assert _bucket_for("under_construction", default=None, evidence="Under Const. — adaptive reuse / renovation") is None
    assert stage_unread("under_construction", "Under Const. — adaptive reuse / renovation")  # review pass 18: disclosed, not counted
    assert _bucket_for("Entitled", default=None) == "planned"
    assert _bucket_for("Unentitled", default=None) == "planned"
    # Review pass 6 (F43): a dated opening states no stage either — CoStar
    # prints an expected-opening year on proposed / planning rows too. With a
    # stage token the token decides; without one the row is unread (disclosed).
    for cell in ("Opening 2026", "Opening Q2 2026", "opening in 2027", "Opening - 2026", "Opening", "Opening soon", "Coming soon", "TBD"):
        assert _bucket_for(cell, default=None) is None, cell
        assert stage_unread(cell), cell
    # Review pass 14: a stage with an opening / delivery date may lie in the past — disclosed, never summed.
    for cell in ("Planned — opening 2027", "Under Construction — opening 2026"):
        assert _bucket_for(cell, default=None) is None, cell
        assert stage_unread(cell), cell
    # A readable status, a blank one, renovation language and a not-pipeline
    # outcome are not "unread".
    for cell in (None, "", "  ", "Planned", "U/C", "closed for renovation", "Delivered", "Abandoned", "Open"):
        assert not stage_unread(cell), cell
    # "Opening (2026) after renovation" — the renovation phrase decides (F25 unchanged).
    assert _bucket_for("Opening (2026) after renovation", default=None) == "renovation"

    assert stage_unread_sentence(["Opening"]) == (
        'Stage not read for 1 listed project ("Opening"): it is shown with the status as printed and counted in no stage.'
    )
    assert stage_unread_sentence(["Opening", "Coming soon", "Opening"]) == (
        'Stage not read for 3 listed projects ("Opening", "Coming soon"): '
        "they are shown with the status as printed and counted in no stage."
    )
    assert '"Rev” 2"' in stage_unread_sentence(['Rev" 2'])

    # The submarket report's own list (``property_overview.pipeline_hotel_<n>_*``)
    # has NO default stage — these are the rows that used to drop silently. (The
    # canonical ``under_construction.<n>`` list defaults to under construction
    # and is unchanged.)
    def report_listed(n: int, name: str, rooms: int, status: str) -> list[FieldRow]:
        p = f"property_overview.pipeline_hotel_{n}"
        return [
            _row(f"{p}_name", name, page=9, raw=name),
            _row(f"{p}_rooms", rooms, page=9, raw=str(rooms)),
            _row(f"{p}_status", status, page=9, raw=status),
        ]

    rows = [
        *STATED_ROWS,
        *report_listed(1, "Const Hotel", 100, "Under Const."),
        *report_listed(2, "Entitled Hotel", 110, "Entitled"),
        *report_listed(3, "Dated Hotel", 120, "Opening 2026"),
        *report_listed(4, "Undated Hotel", 130, "Opening"),
        *report_listed(5, "Soon Hotel", 140, "Coming soon"),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert {h.name: h.bucket for h in s.pipeline_hotels or []} == {
        "Const Hotel": "under_construction", "Entitled Hotel": "planned", "Dated Hotel": None,
        "Undated Hotel": None, "Soon Hotel": None,
    }
    # The unread rows stay listed (status as printed) but are in no count or sum.
    assert s.planned_rooms == 110 and s.planned_rooms_basis == "summed"
    assert s.under_construction_rooms == 1326  # the stated total, not a sum
    assert s.stage_unread_rows == 3
    stage_sentence = (
        'Stage not read for 3 listed projects ("Opening 2026", "Opening", "Coming soon"): '
        "they are shown with the status as printed and counted in no stage."
    )
    assert s.detail is not None and stage_sentence in s.detail
    # Review pass 6 (F38): emitted BEFORE the keyed "Planned: …" sentence, so
    # the web never glues it onto the Planned tooltip.
    assert s.detail.index(stage_sentence) < s.detail.index("Planned: the report states 0 rooms")
    from app.api.market import MarketSupplyGrowthBlock

    block = MarketSupplyGrowthBlock.of(s)
    assert block.stage_unread_rows == 3 and block.model_dump()["stage_unread_rows"] == 3
    # Without an unread row: 0, and no such sentence.
    clean = read_supply_growth(rows[: len(STATED_ROWS) + 6], has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert clean.stage_unread_rows == 0 and "Stage not read" not in (clean.detail or "")
    _live_shape_holds()


def test_review_f38_stage_unread_sentence_precedes_the_keyed_sentences_in_the_live_shape() -> None:
    """Review pass 6 (F38): the live b67 shape is stated-0 → summed Planned; a
    stage-unread row beside it used to put the stage sentence LAST, right after
    "Planned: the report states 0 rooms; …", where the web glued it onto the
    Planned tooltip and printed it twice."""
    rows = [
        *LIVE_ROWS,
        _row("property_overview.pipeline_hotel_1_name", "Dated Hotel", page=9, raw="Dated Hotel"),
        _row("property_overview.pipeline_hotel_1_rooms", 120, page=9, raw="120"),
        _row("property_overview.pipeline_hotel_1_status", "Opening 2026", page=9, raw="Opening 2026"),
        _row("property_overview.pipeline_hotel_2_name", "Listed Hotel", page=9, raw="Listed Hotel"),
        _row("property_overview.pipeline_hotel_2_rooms", 90, page=9, raw="90"),
        _row("property_overview.pipeline_hotel_2_status", "Planned", page=9, raw="Planned"),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.planned_rooms == 90 and s.planned_rooms_basis == "summed"
    assert s.stage_unread_rows == 1
    stage = 'Stage not read for 1 listed project ("Opening 2026"): it is shown with the status as printed and counted in no stage.'
    planned = "Planned: the report states 0 rooms; the listed projects were summed instead."
    assert s.detail is not None
    assert s.detail.startswith(EXCLUSION + " " + stage + " ")
    assert s.detail.endswith(planned)
    _live_shape_holds()


def test_review_f41_entitled_and_planning_lead_a_printed_cell_like_planned() -> None:
    """Review pass 6 (F41): "entitled" / bare "planning" became planned-stage
    tokens (F35, F36) but were not printed-cell leads, so "Entitled — conversion
    / renovation of former office tower" read as prose → renovation while
    "Planned — …" was a printed lead → planned."""
    from app.services.market_study_reader import _is_printed_stage_cell

    tail = " — conversion / renovation of former office tower"
    for lead, status, bucket in (
        ("Entitled", "entitled", "planned"),
        ("Planning", "planning", "planned"),
        ("Planned", "planned", "planned"),
        ("Unentitled", "unentitled", "planned"),
        ("Final Planning", "final_planning", "final_planning"),
    ):
        cell = lead + tail
        assert _is_printed_stage_cell(cell), cell
        assert _bucket_for(status, default=None, evidence=cell) is None, cell
        assert stage_unread(status, cell)  # review pass 18: disclosed, not counted
        # Without the renovation note the printed lead still reads as its stage.
        assert _bucket_for(status, default=None, evidence=lead + " — 2027") == bucket, lead
    # Prose that merely carries the word is still read by the renovation regex.
    assert not _is_printed_stage_cell("the entitled 200-room tower closed for renovation")
    assert _bucket_for("planned", default=None, evidence="the entitled 200-room tower closed for renovation") == "renovation"
    _live_shape_holds()


def test_review_f45_under_development_and_bare_construction_are_under_construction() -> None:
    """Review pass 7 (F45): "Under Development" and a bare "Construction" were
    printed stage cells that mapped to no stage — reported as "Stage not read …"
    — and "Under Development — conversion / renovation of former office tower"
    was neither renovation nor a stage (the printed cell wins over the regex)."""
    from app.services.market_study_reader import _is_printed_stage_cell, stage_unread

    for cell in ("Under Development", "UNDER DEVELOPMENT", "under_development", "Construction", "CONSTRUCTION"):
        assert _is_printed_stage_cell(cell), cell
        assert _bucket_for(cell, default=None) == "under_construction", cell
        assert not stage_unread(cell), cell
    # The renovation-note variant: the printed stage wins, as for the bank tower (F1b).
    note = "Under Development — conversion / renovation of former office tower"
    assert _is_printed_stage_cell(note)
    assert _bucket_for("Under Development", default=None, evidence=note) is None
    assert stage_unread("Under Development", note)  # review pass 18: disclosed, not counted
    # Review pass 8 (F49): a bare "Construction" is a printed cell only when the
    # WHOLE cell is the word — with a note after it the renovation regex reads it.
    assert _bucket_for("Construction", default=None, evidence="Construction") == "under_construction"
    # Review pass 9 (F53): the extracted status names a stage and the cell leads
    # with the construction word then a dash — the status decides.
    assert _bucket_for("Construction", default=None, evidence="Construction — adaptive reuse / renovation") is None
    assert stage_unread("Construction", "Construction — adaptive reuse / renovation")  # review pass 18: disclosed, not counted
    assert _bucket_for(None, default=None, evidence="Construction — adaptive reuse / renovation") == "renovation"
    # Not under construction: a project before construction stays unread (disclosed, not inflated).
    assert _bucket_for("Pre-Construction", default=None) is None and stage_unread("Pre-Construction")

    def report_listed(n: int, name: str, rooms: int, status: str) -> list[FieldRow]:
        p = f"property_overview.pipeline_hotel_{n}"
        return [
            _row(f"{p}_name", name, page=9, raw=name),
            _row(f"{p}_rooms", rooms, page=9, raw=str(rooms)),
            _row(f"{p}_status", status, page=9, raw=status),
        ]

    rows = [
        *[r for r in STATED_ROWS if "under_construction" not in r.field_name and "total_rooms" not in r.field_name],
        *report_listed(1, "Dev Hotel", 100, "Under Development"),
        *report_listed(2, "Build Hotel", 120, "Construction"),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert {h.name: h.bucket for h in s.pipeline_hotels or []} == {
        "Dev Hotel": "under_construction", "Build Hotel": "under_construction",
    }
    assert s.under_construction_rooms == 220 and s.under_construction_rooms_basis == "summed"
    assert s.stage_unread_rows == 0 and "Stage not read" not in (s.detail or "")
    _live_shape_holds()


def test_review_f47_f48_f49_a_bare_construction_cell_is_a_stage_only_when_it_is_the_stage() -> None:
    """Review pass 8: F45's bare-"construction" clause ran before the
    not-pipeline test (F47: "Construction Completed" → under construction),
    took any cell containing the word (F48: "Construction start 2027" summed
    into UC) and, as a printed-cell lead, silenced the renovation regex on
    prose opening with the word (F49: the Raleigh sentence → planned)."""
    from app.services.market_study_reader import _is_printed_stage_cell, stage_unread

    # F47 — a not-pipeline outcome wins over the word.
    for cell in ("Construction Completed", "Construction Abandoned", "Construction Canceled", "CONSTRUCTION COMPLETED"):
        assert _bucket_for(cell, default=None) is None, cell
        assert not stage_unread(cell), cell  # delivered / abandoned: read, not "unread"
    # F48 — a cell that merely contains the word states no stage: unread, disclosed.
    for cell in (
        "Construction start 2027", "Construction pending", "Construction financing secured",
        "Awaiting construction financing", "Pre-Construction",
    ):
        assert _bucket_for(cell, default=None) is None, cell
        assert stage_unread(cell), cell
    # … while the cell that IS the stage reads as under construction.
    for cell in (
        "Construction", "CONSTRUCTION", "Const.", "Construction 2026", "Construction - 2027",
    ):
        assert _bucket_for(cell, default=None) == "under_construction", cell
        assert not stage_unread(cell), cell
    # Review pass 13: a stage cell carrying a free-text note is not a stage name — disclosed, never summed.
    for cell in ("Construction — adaptive reuse of the former bank tower", "Construction: tower crane up"):
        assert _bucket_for(cell, default=None) is None, cell
        assert stage_unread(cell), cell
    # F49 — prose opening with the word is NOT a printed cell; the regex reads it.
    raleigh = "Construction, renovation and reopening of the Raleigh slated for 2027"
    assert not _is_printed_stage_cell(raleigh)
    assert _bucket_for("planned", default=None, evidence=raleigh) == "renovation"
    assert not _is_printed_stage_cell("Construction — adaptive reuse / renovation of the former bank tower")
    # Without a stage in the status the regex decides; with one (F53) the status does.
    assert _bucket_for(None, default=None, evidence="Construction — adaptive reuse / renovation of the former bank tower") == "renovation"
    assert _bucket_for("construction", default=None, evidence="Construction — adaptive reuse / renovation of the former bank tower") is None
    assert stage_unread("construction", "Construction — adaptive reuse / renovation of the former bank tower")  # review pass 18: disclosed, not counted
    # The whole-word cell (optionally with a year) is printed; the phrase leads still win over a renovation note.
    for cell in ("Construction", "CONSTRUCTION", "Const.", "Construction 2026"):
        assert _is_printed_stage_cell(cell), cell
    assert _bucket_for("under_construction", default=None, evidence="Under Construction — adaptive reuse / renovation of the former bank tower") is None
    assert stage_unread("under_construction", "Under Construction — adaptive reuse / renovation of the former bank tower")  # review pass 18: disclosed, not counted
    assert _bucket_for("Under Development", default=None, evidence="Under Development — conversion / renovation of former office tower") is None
    assert stage_unread("Under Development", "Under Development — conversion / renovation of former office tower")  # review pass 18: disclosed, not counted

    def report_listed(n: int, name: str, rooms: int, status: str) -> list[FieldRow]:
        p = f"property_overview.pipeline_hotel_{n}"
        return [
            _row(f"{p}_name", name, page=9, raw=name),
            _row(f"{p}_rooms", rooms, page=9, raw=str(rooms)),
            _row(f"{p}_status", status, page=9, raw=status),
        ]

    no_uc_total = [r for r in STATED_ROWS if "under_construction" not in r.field_name and "total_rooms" not in r.field_name]
    # F47 live probe: two finished / dead projects, no stated UC total → nothing is summed into UC.
    s = read_supply_growth(
        [*no_uc_total, *report_listed(1, "Done Hotel", 250, "Construction Completed"), *report_listed(2, "Dead Hotel", 180, "Construction Abandoned")],
        has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"],
    )
    assert s.under_construction_rooms is None
    assert {h.name: h.bucket for h in s.pipeline_hotels or []} == {"Done Hotel": None, "Dead Hotel": None}
    assert s.stage_unread_rows == 0  # outcomes the reader READ, not unread stages
    # F48 live probe: four cells that merely contain the word → unread and named, never 730 rooms of UC.
    s = read_supply_growth(
        [
            *no_uc_total,
            *report_listed(1, "Start Hotel", 200, "Construction start 2027"),
            *report_listed(2, "Pending Hotel", 180, "Construction pending"),
            *report_listed(3, "Financed Hotel", 170, "Construction financing secured"),
            *report_listed(4, "Awaiting Hotel", 180, "Awaiting construction financing"),
        ],
        has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"],
    )
    assert s.under_construction_rooms is None and s.stage_unread_rows == 4
    assert s.detail is not None and (
        'Stage not read for 4 listed projects ("Construction start 2027", "Construction pending", '
        '"Construction financing secured", "Awaiting construction financing"): '
        "they are shown with the status as printed and counted in no stage."
    ) in s.detail
    # F49 live probe: the Raleigh sentence as the status evidence of a "planned" row → renovation, not Planned supply.
    s = read_supply_growth(
        [*STATED_ROWS, *_listed(1, name="The Raleigh", rooms=103, status="planned", page=9, status_raw=raleigh)],
        has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"],
    )
    assert [(h.name, h.bucket, h.basis) for h in s.renovation_hotels or []] == [("The Raleigh", "renovation", "stated")]
    assert s.planned_rooms == 0 and s.planned_rooms_basis == "reported"
    _live_shape_holds()


def test_review_f52_f53_f54_construction_notes_str_phase_names_and_the_status_deciding() -> None:
    """Review pass 9 — F52: a note after the separator can say the work is not
    under way ("Construction (on hold)" summed into UC while "Construction on
    hold" was unread). F53: with a status already extracted as a stage, a
    dash-led "Construction — … / renovation …" cell let the regex override it.
    F54: STR's own phase name "In Construction" mapped to no stage."""
    from app.services.market_study_reader import _is_printed_stage_cell, stage_unread

    # F52 — held / stalled / not yet started: no live stage, disclosed as unread.
    for cell in (
        "Construction (on hold)", "Construction — stalled", "Construction, start 2027", "Construction — paused",
        "Construction: halted", "Construction (suspended)", "Construction start 2027", "Construction pending",
        "Construction financing secured", "Awaiting construction financing",
    ):
        assert _bucket_for(cell, default=None) is None, cell
        assert stage_unread(cell), cell
    # … "complete" is a delivered outcome, like "completed": None and not unread.
    for cell in ("Construction: complete", "Construction complete", "Complete"):
        assert _bucket_for(cell, default=None) is None, cell
        assert not stage_unread(cell), cell
    # … and a note that says nothing of the kind keeps the stage.
    assert _bucket_for("Construction 2026", default=None) == "under_construction"
    # Review pass 13: a stage cell carrying a free-text note is not a stage name — disclosed, never summed.
    for cell in ("Construction — tower crane up", "Construction (podium topped out)"):
        assert _bucket_for(cell, default=None) is None, cell
        assert stage_unread(cell), cell

    # F53 — the extracted status names a stage; a dash / colon / bracket-led cell
    # is the printed stage with a note: the status decides.
    bank_tower = "Construction — adaptive reuse / renovation of the former bank tower"
    assert _bucket_for("under_construction", default=None, evidence=bank_tower) is None
    assert stage_unread("under_construction", bank_tower)  # review pass 18: disclosed, not counted
    assert _bucket_for("under_construction", default=None, evidence="Construction: adaptive reuse / renovation") is None
    assert stage_unread("under_construction", "Construction: adaptive reuse / renovation")  # review pass 18: disclosed, not counted
    assert _bucket_for("under_construction", default=None, evidence="Construction (renovation of the tower)") is None
    assert stage_unread("under_construction", "Construction (renovation of the tower)")  # review pass 18: disclosed, not counted
    assert _bucket_for("planned", default=None, evidence=bank_tower) is None
    assert stage_unread("planned", bank_tower)  # review pass 18: disclosed, not counted
    # … no stage in the status, or a comma-led sentence: the regex still reads it.
    assert _bucket_for(None, default=None, evidence=bank_tower) == "renovation"
    assert _bucket_for("", default=None, evidence=bank_tower) == "renovation"
    raleigh = "Construction, renovation and reopening of the Raleigh slated for 2027"
    assert _bucket_for("planned", default=None, evidence=raleigh) == "renovation"
    assert _bucket_for("under_construction", default=None, evidence=raleigh) == "renovation"
    # The status value itself carrying renovation words still wins (F1b rule unchanged).
    assert _bucket_for("Construction — renovation", default=None, evidence="Construction — renovation") == "renovation"

    # F54 — STR's phase names.
    for cell in ("In Construction", "IN CONSTRUCTION", "in_construction"):
        assert _bucket_for(cell, default=None) == "under_construction", cell
        assert _is_printed_stage_cell(cell), cell
        assert not stage_unread(cell), cell
    # Review pass 13: the note makes it no stage name — still a printed cell, disclosed.
    assert _is_printed_stage_cell("In Construction — Moxy 160 keys")
    assert _bucket_for("In Construction — Moxy 160 keys", default=None) is None
    assert _bucket_for("under_construction", default=None, evidence="In Construction — renovation of the Moxy") is None
    assert stage_unread("under_construction", "In Construction — renovation of the Moxy")  # review pass 18: disclosed, not counted
    assert _bucket_for("Pre-Planning", default=None) == "planned"
    assert _bucket_for("Planning", default=None) == "planned"
    assert _bucket_for("Final Planning", default=None) == "final_planning"
    # "in" alone is not a stage word: "Awaiting construction financing in 2027" stays unread.
    assert _bucket_for("Awaiting construction financing in 2027", default=None) is None

    def report_listed(n: int, name: str, rooms: int, status: str) -> list[FieldRow]:
        p = f"property_overview.pipeline_hotel_{n}"
        return [
            _row(f"{p}_name", name, page=9, raw=name),
            _row(f"{p}_rooms", rooms, page=9, raw=str(rooms)),
            _row(f"{p}_status", status, page=9, raw=status),
        ]

    no_uc_total = [r for r in STATED_ROWS if "under_construction" not in r.field_name and "total_rooms" not in r.field_name]
    s = read_supply_growth(
        [
            *no_uc_total,
            *report_listed(1, "Moxy", 160, "In Construction"),
            *report_listed(2, "Hold Hotel", 200, "Construction (on hold)"),
            *report_listed(3, "Done Hotel", 250, "Construction: complete"),
            *report_listed(4, "Crane Hotel", 120, "Construction — tower crane up"),
        ],
        has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"],
    )
    assert {h.name: h.bucket for h in s.pipeline_hotels or []} == {
        "Moxy": "under_construction", "Hold Hotel": None, "Done Hotel": None, "Crane Hotel": None,
    }
    assert s.under_construction_rooms == 160 and s.under_construction_rooms_basis == "summed"
    assert s.stage_unread_rows == 2
    assert s.detail is not None and (
        'Stage not read for 2 listed projects ("Construction (on hold)", "Construction — tower crane up"): '
        "they are shown with the status as printed and counted in no stage."
    ) in s.detail
    _live_shape_holds()


def test_review_f58_f59_f60_f61_held_stage_cells_in_construction_lead_shared_tokens_and_complete() -> None:
    """Review pass 10 — F58: the F52 hold / not-started guard protected only the
    bare "Construction" path ("Under Construction (on hold)", "U/C — start
    2027" summed into UC). F59: the ("in", "construction") pair matched
    anywhere ("Final Planning — in construction documents", "Not in
    construction" → UC). F60: ``stage_unread`` tokenised past no separator, so
    "Construction (completed)" was None AND unread. F61: "complete" in the
    shared not-pipeline set made prose a stage word / a printed cell."""
    from app.services.market_study_reader import (
        NOT_PIPELINE_STATUS_TOKENS,
        _is_printed_stage_cell,
        _is_sentence_fragment,
        stage_unread,
    )

    # F58 — a construction-stage cell whose note says the work is not under way.
    for cell in (
        "Under Construction (on hold)", "U/C — start 2027", "U/C — on hold", "In Construction — paused",
        "Under Development (on hold)", "Under Construction - start 2027", "Under Const. (stalled)",
        "Under Construction, pending financing",
    ):
        assert _bucket_for(cell, default=None) is None, cell
        assert stage_unread(cell), cell
    # … the delivered outcome still wins over the stage words (None, not unread) …
    for cell in ("Under Construction (complete)", "Under Construction — completed", "U/C: delivered"):
        assert _bucket_for(cell, default=None) is None, cell
        assert not stage_unread(cell), cell
    # … and the plain cells keep their stage.
    for cell in ("Under Construction", "UNDER CONSTRUCTION", "U/C", "Under Const.", "Under Development"):
        assert _bucket_for(cell, default=None) == "under_construction", cell
        assert not stage_unread(cell), cell
    # Review pass 13: a stage cell carrying a free-text note is not a stage name — disclosed, never summed.
    assert _bucket_for("Under Construction — tower crane up", default=None) is None

    # F59 — "in construction" only as the cell's lead.
    # Review pass 13: a stage name with a free-text note is disclosed, never read as either stage.
    assert _bucket_for("Final Planning — in construction documents", default=None) is None
    assert stage_unread("Final Planning — in construction documents")
    assert _bucket_for("Not in construction", default=None) is None
    assert stage_unread("Not in construction")
    # Review pass 12: a negated stage is ambiguous — never summed, whatever list it sits in.
    assert _bucket_for("Not in construction", default="under_construction") is None
    for cell in ("In Construction", "IN CONSTRUCTION", "in_construction"):
        assert _bucket_for(cell, default=None) == "under_construction", cell

    # F60 — one tokeniser: bucket None AND not unread.
    for cell in ("Construction (completed)", "Construction (complete)", "Construction (delivered)",
                 "Construction (abandoned)", "Construction: canceled"):
        assert _bucket_for(cell, default=None) is None, cell
        assert not stage_unread(cell), cell
    # Review pass 13: a DATED outcome may lie in the future — disclosed, never dismissed.
    assert _bucket_for("Construction — opened 2025", default=None) is None
    assert stage_unread("Construction — opened 2025")

    # F61 — "complete" is read in the status only, never as a shared stage word.
    assert "complete" not in NOT_PIPELINE_STATUS_TOKENS
    assert _is_sentence_fragment("the complete 140-room SLS South Beach")
    assert not _is_printed_stage_cell("Complete gut rehab of the tower")
    assert not _is_printed_stage_cell("complete renovation of the Shore Club")
    for cell in ("Construction: complete", "Construction complete", "Complete"):
        assert _bucket_for(cell, default=None) is None, cell
        assert not stage_unread(cell), cell

    def report_listed(n: int, name: str, rooms: int, status: str) -> list[FieldRow]:
        p = f"property_overview.pipeline_hotel_{n}"
        return [
            _row(f"{p}_name", name, page=9, raw=name),
            _row(f"{p}_rooms", rooms, page=9, raw=str(rooms)),
            _row(f"{p}_status", status, page=9, raw=status),
        ]

    no_uc_total = [r for r in STATED_ROWS if "under_construction" not in r.field_name and "total_rooms" not in r.field_name]
    s = read_supply_growth(
        [
            *no_uc_total,
            *report_listed(1, "Moxy", 160, "Under Construction"),
            *report_listed(2, "Hold Hotel", 200, "Under Construction (on hold)"),
            *report_listed(3, "Start Hotel", 180, "U/C — start 2027"),
            *report_listed(4, "Done Hotel", 250, "Construction (completed)"),
            *report_listed(5, "Docs Hotel", 140, "Final Planning — in construction documents"),
            *report_listed(6, "Crane Hotel", 120, "Under Construction — tower crane up"),
        ],
        has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"],
    )
    assert {h.name: h.bucket for h in s.pipeline_hotels or []} == {
        "Moxy": "under_construction", "Hold Hotel": None, "Start Hotel": None, "Done Hotel": None,
        "Docs Hotel": None, "Crane Hotel": None,
    }
    assert s.under_construction_rooms == 160 and s.under_construction_rooms_basis == "summed"
    assert s.stage_unread_rows == 4
    assert s.detail is not None and (
        'Stage not read for 4 listed projects ("Under Construction (on hold)", "U/C — start 2027", '
        '"Final Planning — in construction documents", "Under Construction — tower crane up"): '
        "they are shown with the status as printed and counted in no stage."
    ) in s.detail
    _live_shape_holds()


def test_review_pass13_closed_status_vocabulary_counts_everything_else_disclosed() -> None:
    """Review passes 11 to 13 — every word-position rule over free-text status
    cells mis-read some plausible cell, either summing an unsourced stage or
    dismissing a live project without saying so. A status now counts ONLY when
    it IS a known stage name (``_STAGE_CELLS``, optionally with a date and an
    opening word) or an undated outcome word; every other non-blank status is
    disclosed by ``stage_unread`` and never summed — whatever list the row sits
    in. The list's stage fills in only a BLANK status."""
    from app.services.market_study_reader import _is_sentence_fragment, stage_unread

    def disclosed(cell: str) -> None:
        assert _bucket_for(cell, default=None) is None, cell
        assert _bucket_for(cell, default="under_construction") is None, cell
        assert stage_unread(cell), cell

    def outcome(cell: str) -> None:
        assert _bucket_for(cell, default=None) is None, cell
        assert _bucket_for(cell, default="under_construction") is None, cell
        assert not stage_unread(cell), cell

    # The stage names, with a label word, a date or an expected opening.
    for cell, stage in (
        ("Under Construction", "under_construction"), ("U/C", "under_construction"),
        ("Under Const.", "under_construction"), ("In Construction", "under_construction"),
        ("Under Development", "under_construction"), ("Construction", "under_construction"),
        ("Construction 2026", "under_construction"), ("(Construction)", "under_construction"),
        ("Currently under construction", "under_construction"), ("Planning — Final", "final_planning"),
        ("Status: Under Construction", "under_construction"), ("Under Construction (est. Q2 2026)", "under_construction"),
        ("Final Planning", "final_planning"), ("Final", "final_planning"), ("Const.", "under_construction"),
        ("Planned", "planned"), ("Proposed (2027)", "planned"),
        ("Early Planning", "planned"), ("Entitled", "planned"),
    ):
        assert _bucket_for(cell, default=None) == stage, cell
        assert _bucket_for(cell, default="under_construction") == stage, cell
        assert not stage_unread(cell), cell
    # Undated outcomes, alone or right after the construction stage.
    for cell in ("Delivered", "Existing", "Open", "Opened", "Complete", "(Complete)", "Now open",
                 "Project cancelled", "Since delivered", "Status: Delivered", "Construction Completed",
                 "Construction (completed)", "Construction: canceled", "Under Construction (complete)",
                 "U/C: delivered"):
        outcome(cell)
    # Everything else is disclosed — a dated outcome may lie in the future, and a
    # note can say anything.
    for cell in (
        "Opened 2025", "Open Q3 2026", "Delivered 2027", "To be delivered Q2 2027", "Will be completed 2026",
        "Expected to be completed in 2026", "Existing office — hotel conversion 2027",
        "Under Construction - completed in 2026 (expected)", "Construction complete 2027 (est.)",
        "Under construction; delivered phase 1", "Under Construction — conversion of existing office building",
        "Tower B — Under Construction", "Under Construction (on hold)", "U/C — start 2027",
        "Under Construction — construction start Q1 2025", "Under Construction - financing secured",
        "Under construction (Early 2026)", "Under construction - final stages", "Planned (no date)",
        "Final Planning — no change", "Planned (under development review)", "Not in construction",
        "In construction documents", "Demolished", "Converted", "Closed", "Sold", "Pre-construction",
        "Construction financing secured", "Expected to open 2026", "Opening 2026", "TBD",
        # Review pass 14: an opening / delivery date may already have passed; "Early" is a
        # timing and "Deferred" a shelved project.
        "U/C (opens 2027)", "Under Construction — delivery Q2 2026", "Final Planning — opening 2028",
        "Planned — opening 2027", "Under Construction — open 2024", "UC — 2024 delivery", "Early 2027",
        "Early", "Deferred",
    ):
        disclosed(cell)
    # The renovation reading never overrides a STATED status on a printed or
    # construction-led cell: a label word does not hide the phrase lead, and a
    # held new-build is disclosed, not called an existing hotel.
    from app.services.market_study_reader import _is_printed_stage_cell

    labelled = "Status: Under Construction — adaptive reuse / renovation of the former bank tower"
    assert _is_printed_stage_cell(labelled)
    assert _bucket_for("Under Construction", default=None, evidence=labelled) is None
    assert stage_unread("Under Construction", labelled)  # review pass 18: disclosed, not counted
    bank_tower = "Construction — adaptive reuse / renovation of the former bank tower"
    assert _bucket_for("Under Construction (on hold)", default=None, evidence=bank_tower) is None
    assert stage_unread("Under Construction (on hold)")
    assert _bucket_for(None, default=None, evidence=bank_tower) == "renovation"
    # An outcome cell is a printed status, never a prose fragment.
    for raw in ("Complete", "COMPLETE", "(Complete)", "Complete, 2025", "Delivered", "Opened 2025"):
        assert not _is_sentence_fragment(raw), raw
    assert _is_sentence_fragment("the complete 140-room SLS South Beach")

    def report_listed(n: int, name: str, rooms: int, status: str) -> list[FieldRow]:
        p = f"property_overview.pipeline_hotel_{n}"
        return [
            _row(f"{p}_name", name, page=9, raw=name),
            _row(f"{p}_rooms", rooms, page=9, raw=str(rooms)),
            _row(f"{p}_status", status, page=9, raw=status),
        ]

    no_uc_total = [r for r in STATED_ROWS if "under_construction" not in r.field_name and "total_rooms" not in r.field_name]
    s = read_supply_growth(
        [
            *no_uc_total,
            *report_listed(1, "Moxy", 210, "Under Construction"),
            *report_listed(2, "Q3 Hotel", 150, "U/C (opens 2027)"),
            *report_listed(6, "Est Hotel", 120, "Under Construction (est. Q2 2026)"),
            *report_listed(3, "Note Hotel", 130, "Under Construction — conversion of existing office building"),
            *report_listed(4, "Future Hotel", 110, "To be delivered Q2 2027"),
            *report_listed(5, "Gone Hotel", 90, "Project cancelled"),
        ],
        has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"],
    )
    assert {h.name: h.bucket for h in s.pipeline_hotels or []} == {
        "Moxy": "under_construction", "Q3 Hotel": None, "Est Hotel": "under_construction",
        "Note Hotel": None, "Future Hotel": None, "Gone Hotel": None,
    }
    assert s.under_construction_rooms == 330 and s.under_construction_rooms_basis == "summed"
    assert s.stage_unread_rows == 3
    assert s.detail is not None and (
        'Stage not read for 3 listed projects ("U/C (opens 2027)", '
        '"Under Construction — conversion of existing office building", "To be delivered Q2 2027")'
    ) in s.detail
    _live_shape_holds()


def test_review_pass14_label_words_short_cells_only_outcome_status_keeps_renovation_dated_outcome_cell() -> None:
    """Review pass 14 — (1) a label word before a stage phrase hid the renovation
    regex from a whole SENTENCE ("Currently under construction is a full
    renovation of the Delano …" → 193 existing rooms summed as UC); it is
    skipped for short cells only, for both kinds of lead. (2) The F53
    construction-dash rule deferred to an OUTCOME status, dropping an existing
    hotel closed for renovation from every list. (3) A dated outcome cell
    ("Complete, 2025") read as a prose fragment and inherited a renovation
    sibling."""
    from app.services.market_study_reader import (
        _is_printed_stage_cell,
        _is_sentence_fragment,
        stage_unread,
    )

    delano = (
        "Currently under construction is a full renovation of the 193-room Delano South Beach, "
        "closed since 2024 and set to reopen in 2026"
    )
    assert not _is_printed_stage_cell(delano)
    assert _bucket_for("Under Construction", default=None, evidence=delano) == "renovation"
    labelled_planned = "Status: Planned — full renovation and re-opening"
    assert _is_printed_stage_cell(labelled_planned) and _is_printed_stage_cell("PLANNED — full renovation and re-opening")
    assert _bucket_for("Planned", default=None, evidence=labelled_planned) is None
    assert stage_unread("Planned", labelled_planned)  # review pass 18: disclosed, not counted
    assert _bucket_for("Planned", default=None, evidence="PLANNED — full renovation and re-opening") is None
    assert stage_unread("Planned", "PLANNED — full renovation and re-opening")  # review pass 18: disclosed, not counted

    raleigh = "Construction — renovation of the 375-room Raleigh, temporarily closed"
    for status in ("Existing", "Open", "Delivered"):
        assert _bucket_for(status, default=None, evidence=raleigh) == "renovation", status
    assert _bucket_for("Under Construction", default=None, evidence=raleigh) is None
    assert stage_unread("Under Construction", raleigh)  # review pass 18: disclosed, not counted
    assert _bucket_for("Under Construction (on hold)", default=None, evidence=raleigh) is None
    assert stage_unread("Under Construction (on hold)")

    for raw in ("Complete, 2025", "Opened 2025", "(Complete)"):
        assert not _is_sentence_fragment(raw), raw
    sentence = "Other high-profile renovation projects include the 193-room Delano South Beach"
    s = read_supply_growth(
        [
            *[r for r in STATED_ROWS if "under_construction" not in r.field_name and "total_rooms" not in r.field_name],
            *_listed(1, name="Delano", rooms=193, status="Complete, 2025", page=9, status_raw=sentence),
            *_listed(2, name="Tower Hotel", rooms=210, status="Complete, 2025", page=9, status_raw="Complete, 2025"),
        ],
        has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"],
    )
    assert [(h.name, h.basis) for h in s.renovation_hotels or []] == [("Delano", "stated")]
    assert {h.name: h.bucket for h in s.pipeline_hotels or []}.get("Tower Hotel") is None
    assert s.stage_unread_rows == 1
    _live_shape_holds()


def test_review_pass15_outcome_fragment_early_lead_deferred_total_and_stage_led_sentences() -> None:
    """Review pass 15 — (1) a renovation fragment opening with "complete" ("complete
    gut rehab of the 140-room SLS South Beach") was read as a printed outcome and
    could not inherit its renovation sibling, so its rooms were summed as Planned.
    (2) "Early — closed for renovation …" was a printed stage cell. (3) A stated
    "deferred" room total was read as the Planned total. (4) A sentence led by a
    stage phrase and a comma or running text was a printed cell, so a renovation
    was summed as under construction."""
    from app.services.market_study_reader import _is_printed_stage_cell, _is_sentence_fragment

    # (1)
    assert _is_sentence_fragment("complete gut rehab of the 140-room SLS South Beach")
    assert not _is_sentence_fragment("Complete, 2025")
    sentence = "Other high-profile renovation projects include the 193-room Delano South Beach"
    s = read_supply_growth(
        [
            *STATED_ROWS,
            *_listed(1, name="Delano", rooms=193, status="planned", page=9, status_raw=sentence),
            *_listed(2, name="SLS", rooms=140, status="planned", page=9,
                     status_raw="complete gut rehab of the 140-room SLS South Beach"),
        ],
        has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"],
    )
    assert sorted(h.name for h in s.renovation_hotels or []) == ["Delano", "SLS"]
    assert not any(h.bucket == "planned" for h in s.pipeline_hotels or [])
    # (2)
    for evidence in ("Early — closed for renovation and reopening 2026", "Early: renovation of the Delano"):
        assert not _is_printed_stage_cell(evidence), evidence
        assert _bucket_for("planned", default=None, evidence=evidence) == "renovation", evidence
    # (3)
    s = read_supply_growth(
        [_row("market_study.supply.existing_rooms", 20000), _row("market_study.supply.deferred_rooms", 450)],
        has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"],
    )
    assert s.planned_rooms != 450
    # (4)
    for evidence in (
        "Currently under construction is the renovation of the 193-room Delano",
        "Currently under construction, the renovation of the 193-room Delano South Beach will reopen in 2026",
        "Under construction is the renovation of the 193-room Delano",
        "Under construction, the renovation of the 193-room Delano",
    ):
        assert not _is_printed_stage_cell(evidence), evidence
        assert _bucket_for("Under Construction", default=None, evidence=evidence) == "renovation", evidence
    for evidence in (
        "UNDER CONSTRUCTION — adaptive reuse / renovation of the former bank tower",
        "Status: Under Construction — adaptive reuse / renovation of the former bank tower",
        "In Construction — renovation of the Moxy", "Under Construction (2026): renovation of the podium",
    ):
        assert _is_printed_stage_cell(evidence), evidence
        assert _bucket_for("Under Construction", default=None, evidence=evidence) is None, evidence
        assert stage_unread("Under Construction", evidence)  # review pass 18: disclosed, not counted
    _live_shape_holds()


def test_review_pass16_stage_totals_never_from_renovation_or_shelved_paths_and_comma_date_lead() -> None:
    """Review pass 16 — (1) a stated room total on a renovation / temporarily
    closed path ("planned_renovation_rooms") or a shelved one ("deferred_planned
    _rooms", "abandoned_proposed_rooms") was read as a stage total — Sam's
    round-6 "Planned 1,137 rooms" through a stated path. (2) "early_planning_rooms"
    and other planning paths are the report's Planned total. (3) A comma between
    the stage and its date ("Under Construction, est. 2026 — …") broke the
    printed phrase lead."""
    from app.services.market_study_reader import _is_printed_stage_cell

    def read(*rows: FieldRow, listed: list[FieldRow] | None = None):  # type: ignore[no-untyped-def]
        return read_supply_growth(
            [_row("market_study.supply.existing_rooms", 23100), *rows, *(listed or [])],
            has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"],
        )

    for path in ("market_study.supply.deferred_planned_rooms", "market_study.supply.abandoned_proposed_rooms",
                 "market_study.supply.planned_renovation_rooms", "market_study.supply.planned_rooms_temporarily_closed"):
        assert read(_row(path, 500)).planned_rooms is None, path
    for path in ("market_study.supply.under_construction_renovation_rooms",
                 "market_study.supply.under_construction_deferred_rooms"):
        assert read(_row(path, 1137)).under_construction_rooms is None, path
    assert read(_row("market_study.supply.final_planning_renovation_rooms", 900)).final_planning_rooms is None
    s = read(
        _row("market_study.supply.early_planning_rooms", 500),
        listed=_listed(1, name="Early Hotel", rooms=200, status="Early Planning", page=9, status_raw="Early Planning"),
    )
    assert s.planned_rooms == 500 and s.planned_rooms_basis == "reported"
    assert read(_row("market_study.supply.planned_rooms", 700)).planned_rooms == 700

    cell = "Under Construction, est. 2026 — renovation and conversion of the former office tower into a 200-room hotel"
    assert _is_printed_stage_cell(cell)
    assert _bucket_for("Under Construction", default=None, evidence=cell) is None
    assert stage_unread("Under Construction", cell)  # review pass 18: disclosed, not counted
    assert _bucket_for(
        "Under Construction", default=None,
        evidence="Under construction, the renovation of the 193-room Delano South Beach",
    ) == "renovation"
    _live_shape_holds()


def test_review_pass17_stage_totals_refuse_counts_holds_works_and_other_stages() -> None:
    """Review pass 17 — the pass-16 "planning" admission let project COUNTS
    ("pipeline_hotel_count_planning = 3") and non-supply figures be printed as
    the Planned rooms; the refused-path list missed works / hold words the
    renovation regex and status reader already know; the UC total could be read
    from another stage's figure filed under the under-construction namespace;
    a count path listed first won over the rooms path."""

    def read(*rows: FieldRow):  # type: ignore[no-untyped-def]
        return read_supply_growth(
            [_row("market_study.supply.existing_rooms", 23100), *rows],
            has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"],
        )

    for path in ("market_study.supply.pipeline_hotel_count_planning", "market_study.supply.planning_delivered_rooms",
                 "market_study.supply.pipeline_total_excluding_planning_rooms", "market_study.supply.planning_existing_rooms",
                 "market_study.supply.planned_reopening_rooms", "market_study.supply.planned_repositioning_rooms",
                 "market_study.supply.planned_refurbished_rooms", "market_study.supply.planned_reno_rooms",
                 "market_study.supply.planned_suspended_rooms", "market_study.supply.planned_count"):
        assert read(_row(path, 800)).planned_rooms is None, path
    assert read(_row("market_study.supply.under_construction_on_hold_rooms", 1137)).under_construction_rooms is None
    s = read(_row("market_study.supply.final_planning_count", 7), _row("market_study.supply.final_planning_rooms", 1300))
    assert s.final_planning_rooms == 1300
    s = read(_row("market_study.supply.under_construction_count", 4), _row("market_study.supply.under_construction_rooms", 1326))
    assert s.under_construction_rooms == 1326
    s = read(_row("under_construction.final_planning_total_rooms", 1300), _row("under_construction.total_rooms", 1326))
    assert s.under_construction_rooms == 1326 and s.final_planning_rooms == 1300
    assert read(_row("market_study.supply.planning_or_under_construction_rooms", 800)).under_construction_rooms is None
    assert read(_row("market_study.supply.early_planning_rooms", 500)).planned_rooms == 500
    _live_shape_holds()


def test_review_pass18_renovation_noted_cells_blank_statuses_and_refused_totals_are_disclosed() -> None:
    """Review pass 18 (Prem 2026-12-12, "fix all") — three silent paths now
    say what they did: (1) a stage cell whose own text names a renovation is
    listed in no stage and disclosed (F1b decided); (2) a report-list project
    with NO status is listed in no stage and disclosed ("no status"); (3) a
    stated stage figure refused for a not-supply word is named with its value.
    Sam's live shape is unchanged."""
    from app.services.market_study_reader import (
        refused_total_sentence,
        renovation_noted_sentence,
        stage_unread_sentence,
    )

    bank = "UNDER CONSTRUCTION — adaptive reuse / renovation of the former bank tower"
    rows = [
        *STATED_ROWS,
        *UC_ROWS,
        *_listed(5, name="Bank Tower Hotel", rooms=200, status="under_construction", page=19, status_raw=bank),
        _row("property_overview.pipeline_hotel_9_name", "Statusless Hotel", page=15),
        _row("property_overview.pipeline_hotel_9_keys", 120, page=15),
        _row("market_study.supply.planned_on_hold_rooms", 300, page=15),
    ]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    by_name = {h.name: h for h in s.pipeline_hotels or []}
    assert by_name["Bank Tower Hotel"].bucket is None and by_name["Statusless Hotel"].bucket is None
    assert s.stage_unread_rows == 2
    # Stated totals are unchanged: the refused on-hold figure never replaces the stated Planned 0.
    assert (s.under_construction_rooms, s.final_planning_rooms, s.planned_rooms) == (1326, 1300, 0)
    assert s.detail is not None
    # (1) its own sentence, naming the project, never quoting the readable status.
    assert renovation_noted_sentence(["Bank Tower Hotel"]) in s.detail
    assert '"under_construction"' not in s.detail
    # (2) the status-less project.
    assert stage_unread_sentence([""]) in s.detail
    # (3) the refused figure, labelled from its whole path, worded as a qualified figure.
    assert refused_total_sentence([("supply planned on hold rooms", 300)]) in s.detail
    assert (
        'Not read as a stage total: "supply planned on hold rooms" (300); it is a qualified figure '
        "(renovation, closed, on hold, shelved, delivered, existing or excluding), not the stage's own room total."
    ) in s.detail
    # An "excluding" figure is described as qualified, never as renovation rooms;
    # a parent-segment qualifier is kept; the same leaf with two values is two figures.
    rows2 = [
        *STATED_ROWS,
        *UC_ROWS,
        _row("market_study.supply.under_construction_rooms_excluding_renovations", 900, page=15),
        _row("market_study.on_hold.planned_rooms", 300, page=15),
        _row("property_overview.on_hold.planned_rooms", 250, page=15),
    ]
    s2 = read_supply_growth(rows2, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s2.planned_rooms == 0 and s2.under_construction_rooms == 1326
    assert s2.detail is not None and refused_total_sentence(
        [
            ("supply under construction rooms excluding renovations", 900),
            ("on hold planned rooms", 300),
            ("on hold planned rooms", 250),
        ]
    ) in s2.detail
    # Blank-only wording.
    assert stage_unread_sentence([""]) == (
        "Stage not read for 1 listed project (no status): it is shown without a status and counted in no stage."
    )
    # A renovation figure is left to the renovation sentence when renovation
    # projects are listed (Sam's live "planned renovation rooms"): no
    # refused-total sentence on the live shape.
    live = read_supply_growth(LIVE_ROWS, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert live.detail is not None and "Not read as a stage total" not in live.detail
    _live_shape_holds()


def test_review_pass19_namespace_stage_figures_twins_across_documents_and_counts() -> None:
    """Review pass 19 — (1) a refused figure whose stage is its namespace
    ("under_construction.total_rooms_on_hold") is named too; (2) a project
    listed in two documents is ONE project, as the web merges it: a status-less
    copy whose twin carries a stage is not disclosed, and a renovation-noted
    project listed twice is named and counted once."""
    from app.services.market_study_reader import refused_total_sentence, renovation_noted_sentence

    rows = [*STATED_ROWS, *UC_ROWS, _row("under_construction.total_rooms_on_hold", 300, page=19)]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.under_construction_rooms == 1326
    assert s.detail is not None
    assert refused_total_sentence([("under construction total rooms on hold", 300)]) in s.detail

    def doc_b(name: str, keys: int) -> list[FieldRow]:
        return [
            FieldRow(field_name="property_overview.pipeline_hotel_7_name", value=name, unit=None, page=15,
                     doc_name="Other report.pdf", doc_id="doc-b", extraction_id="ext-b"),
            FieldRow(field_name="property_overview.pipeline_hotel_7_keys", value=keys, unit=None, page=15,
                     doc_name="Other report.pdf", doc_id="doc-b", extraction_id="ext-b"),
        ]

    # (2a) the status-less copy of a project the other document stages.
    uc_name = next(r.value for r in UC_ROWS if r.field_name.endswith(".name"))
    uc_keys = next(r.value for r in UC_ROWS if r.field_name.endswith(".rooms"))
    s2 = read_supply_growth([*STATED_ROWS, *UC_ROWS, *doc_b(uc_name, uc_keys)], has_documents=True,
                            as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s2.stage_unread_rows == 0
    assert s2.detail is None or "Stage not read" not in s2.detail

    # (2b) a renovation-noted project listed in two documents: named once, counted once.
    bank = "UNDER CONSTRUCTION — adaptive reuse / renovation of the former bank tower"
    twice = [
        *STATED_ROWS, *UC_ROWS,
        *_listed(5, name="Bank Tower Hotel", rooms=200, status="under_construction", page=19, status_raw=bank),
        *_listed(6, name="Bank Tower Hotel", rooms=200, status="under_construction", page=20, status_raw=bank),
    ]
    s3 = read_supply_growth(twice, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s3.stage_unread_rows == 1
    assert s3.detail is not None and renovation_noted_sentence(["Bank Tower Hotel"]) in s3.detail
    _live_shape_holds()


def test_review_pass20_disclosure_follows_the_web_merge_and_the_refused_scan_matches_the_pickers() -> None:
    """Review pass 20 — (1) the disclosure is built from the rows the web shows
    (``mergePipelineHotels``: greedy, keys carried forward, first non-blank
    status, first bucket); (2) a slug-keyed listed project is never a "refused
    total"; (3) a refused "supply" figure is named like a "rooms" one, a
    project count never; (4) an unnamed renovation-noted project is not
    quoted; (5) the API carries the renovation-noted flag."""
    from app.api.market import PipelineHotelOut
    from app.services.market_study_reader import refused_total_sentence, renovation_noted_sentence

    def listed(n: int, name: str, keys: int | None, status: str | None) -> list[FieldRow]:
        rows = [_row(f"property_overview.pipeline_hotel_{n}_name", name, page=15)]
        if keys is not None:
            rows.append(_row(f"property_overview.pipeline_hotel_{n}_keys", keys, page=15))
        if status is not None:
            rows.append(_row(f"property_overview.pipeline_hotel_{n}_status", status, page=15))
        return rows

    # (1a) three "Bay Hotel" rows: the web shows Bay 100 (Under construction) and a
    # separate Bay 200 "Opening 2028", counted in no stage — which is said.
    rows = [*STATED_ROWS, *UC_ROWS, *listed(1, "Bay Hotel", None, "Under Construction"),
            *listed(2, "Bay Hotel", 100, "Opening 2027"), *listed(3, "Bay Hotel", 200, "Opening 2028")]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.stage_unread_rows == 1
    assert s.detail is not None and 'Stage not read for 1 listed project ("Opening 2028")' in s.detail
    # (1b) a status-less copy merged with a copy that prints "Opening 2027": the web
    # row shows "Opening 2027", and the sentence quotes it — never "no status".
    rows = [*STATED_ROWS, *UC_ROWS, *listed(1, "Bay Hotel", 100, None), *listed(2, "Bay Hotel", None, "Opening 2027")]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.stage_unread_rows == 1
    assert s.detail is not None and '("Opening 2027")' in s.detail and "no status" not in s.detail

    # (2) a slug-keyed project is listed and counted, never a refused figure.
    rows = [*STATED_ROWS, *UC_ROWS, _row("under_construction.bank_tower_renovation.name", "Bank Tower", page=19),
            _row("under_construction.bank_tower_renovation.rooms", 150, page=19)]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.detail is None or "Not read as a stage total" not in s.detail

    # (3) "supply"-worded refused figures are named; a project count is not.
    rows = [*STATED_ROWS, *UC_ROWS, _row("market_study.supply.under_construction_on_hold", 300, page=15),
            _row("market_study.supply.planned_renovation_count", 4, page=15)]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.detail is not None
    assert refused_total_sentence([("supply under construction on hold", 300)]) in s.detail

    # (4) unnamed, unquoted.
    assert renovation_noted_sentence([""]) == (
        "Renovation noted beside the stage for 1 listed project (unnamed project): it is shown and counted "
        "in no stage, as the note may describe works on an existing hotel rather than new rooms."
    )

    # (5) the flag reaches the API.
    bank = "UNDER CONSTRUCTION — adaptive reuse / renovation of the former bank tower"
    rows = [*STATED_ROWS, *UC_ROWS,
            *_listed(5, name="Bank Tower Hotel", rooms=200, status="Under Construction", page=19, status_raw=bank)]
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    [bank_row] = [h for h in s.pipeline_hotels or [] if h.name == "Bank Tower Hotel"]
    assert bank_row.bucket is None and bank_row.renovation_noted
    assert PipelineHotelOut.of(bank_row).renovation_noted is True
    assert all(not h.renovation_noted for h in s.pipeline_hotels or [] if h.bucket is not None)
    _live_shape_holds()


# ───────────── 2026-12-13: the deferred market-reader items ─────────────

#: A submarket with stated inventory and NO stated stage totals, so each
#: stage is summed from its listed projects.
_BARE: list[FieldRow] = [
    _row("market_study.submarket", "Miami Beach", page=1),
    _row("market_study.supply.existing_rooms", 23162),
]


def _read(rows: list[FieldRow]):
    return read_supply_growth(rows, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])


def test_dec13_a_duration_is_never_a_room_figure() -> None:
    """Pass-21 finding — a duration whose name carries a stage and a qualifier
    ("supply under construction delivered months") is not named as a refused
    room figure, and a stage-worded duration is never read as the stage's
    rooms. A figure that names rooms AND a duration is still a room figure."""
    from app.services.market_study_reader import refused_total_sentence

    rows = [*STATED_ROWS, *UC_ROWS, _row("market_study.supply.under_construction_delivered_months", 18, page=15)]
    s = _read(rows)
    assert s.under_construction_rooms == 1326
    assert s.detail is None or "delivered months" not in s.detail

    rows = [*STATED_ROWS, *UC_ROWS,
            _row("market_study.supply.under_construction_rooms_on_hold_12_months", 300, page=15)]
    s = _read(rows)
    assert s.detail is not None
    assert refused_total_sentence([("supply under construction rooms on hold 12 months", 300)]) in s.detail
    _live_shape_holds()


def test_dec13_a_nameless_on_hold_group_is_a_refused_figure_not_a_project() -> None:
    """Pass-21 finding — ``under_construction.on_hold.rooms = 300`` with no
    name is a figure the report states for projects on hold: named with the
    refused figures, never listed, never summed into under construction."""
    from app.services.market_study_reader import refused_total_sentence

    rows = [*_BARE, *UC_ROWS, _row("under_construction.on_hold.rooms", 300, page=19)]
    s = _read(rows)
    assert s.under_construction_rooms == 147 + 289 + 147 + 90
    assert all(h.keys != 300 for h in s.pipeline_hotels or [])
    assert s.detail is not None
    assert refused_total_sentence([("under construction on hold", 300)]) in s.detail


def test_dec13_indexed_groups_say_what_the_report_files_the_project_under() -> None:
    """The "named qualifier groups" item — a project listed under a hold group
    (``under_construction.on_hold.1.*``) is shown, named and counted in no
    stage; under a renovation group it is a renovation listing; under a final
    planning / planned group that stage is its default. A named project's own
    slug ("bank_tower_renovation") still says nothing."""
    from app.services.market_study_reader import filed_under_sentence

    def grp(prefix: str, name: str, rooms: int, status: str | None = None) -> list[FieldRow]:
        rows = [_row(f"{prefix}.name", name, page=19), _row(f"{prefix}.rooms", rooms, page=19)]
        if status is not None:
            rows.append(_row(f"{prefix}.status", status, page=19))
        return rows

    rows = [
        *_BARE, *UC_ROWS,
        *grp("under_construction.on_hold.1", "Bay Tower", 210, status="Under Construction"),
        *grp("under_construction.renovations.1", "Old Pier Inn", 80),
        *grp("under_construction.final_planning.1", "Ocean Terrace", 120),
        *grp("under_construction.planned.1", "Collins Park Hotel", 60),
    ]
    s = _read(rows)
    assert s.under_construction_rooms == 673
    assert s.final_planning_rooms == 120
    assert s.planned_rooms == 60
    [bay] = [h for h in s.pipeline_hotels or [] if h.name == "Bay Tower"]
    assert bay.bucket is None and bay.filed_under == "on hold"
    assert [h.name for h in s.renovation_hotels or []] == ["Old Pier Inn"]
    assert s.stage_unread_rows == 1
    assert s.detail is not None and filed_under_sentence([("on hold", "Bay Tower")]) in s.detail
    assert "Stage not read" not in s.detail

    rows = [*_BARE, *grp("under_construction.bank_tower_renovation", "Bank Tower", 150)]
    assert _read(rows).under_construction_rooms == 150


def test_dec13_a_project_listed_twice_is_counted_once_with_one_copys_stage_and_status() -> None:
    """The cross-stage double count and the merged stage/status mix — a project
    listed in two places is one project: summed once, with the stage and the
    status of the same copy, and a copy disagreement is said."""
    from app.services.market_study_reader import merge_listed_projects, stage_conflict_sentence

    def report(n: int, name: str, keys: int, status: str | None) -> list[FieldRow]:
        rows = [_row(f"property_overview.pipeline_hotel_{n}_name", name, page=15),
                _row(f"property_overview.pipeline_hotel_{n}_keys", keys, page=15)]
        if status is not None:
            rows.append(_row(f"property_overview.pipeline_hotel_{n}_status", status, page=15))
        return rows

    # Same stage twice: once.
    rows = [*_BARE, *UC_ROWS, *report(1, "Hilton Miami Beach", 289, "Under Construction")]
    assert _read(rows).under_construction_rooms == 673

    # Two stages: once, in the stage of the first copy with a status, and said.
    rows = [*_BARE, *report(1, "Ocean Terrace", 120, "Planned"),
            *_listed(1, name="Ocean Terrace", rooms=120, status="Under Construction", page=19, status_raw=None)]
    s = _read(rows)
    assert (s.under_construction_rooms, s.planned_rooms) == (None, 120)
    assert s.detail is not None and stage_conflict_sentence(["Ocean Terrace"]) in s.detail

    # A status-less copy (defaulted to under construction) and a copy that
    # prints "Planned": the merged row is Planned with the status "Planned".
    rows = [*_BARE, *_listed(1, name="Ocean Terrace", rooms=120, status=None, page=19, status_raw=None),
            *report(1, "Ocean Terrace", 120, "Planned")]
    s = _read(rows)
    merged, _ = merge_listed_projects(s.pipeline_hotels or [])
    [row] = merged
    assert (row.status, row.bucket) == ("Planned", "planned")
    assert (s.under_construction_rooms, s.planned_rooms) == (None, 120)
    _live_shape_holds()


def test_dec13_a_multi_market_export_states_no_figure_for_the_submarket() -> None:
    """The spreadsheet-gating item — a pipeline export that lists projects in
    other markets is not the submarket's report: its stated totals are not
    read, and the detail says so. A single-market export still counts."""
    from app.services.market_study_reader import foreign_figures_sentence

    def xrow(name: str, value: Any, doc: str = "CoStar US Pipeline.xlsx") -> FieldRow:
        return FieldRow(field_name=name, value=value, unit=None, page=1, doc_name=doc,
                        doc_id=f"doc-{doc}", extraction_id=f"ext-{doc}", doc_type="MARKET_STUDY")

    export = [
        xrow("market_study.supply.under_construction_rooms", 5000),
        xrow("under_construction.1.name", "Fairmont Orlando"), xrow("under_construction.1.rooms", 300),
        xrow("under_construction.1.market", "Orlando"),
        xrow("under_construction.2.name", "Hilton Miami Beach"), xrow("under_construction.2.rooms", 289),
        xrow("under_construction.2.market", "Miami Beach"),
    ]
    s = _read([*_BARE, *export])
    assert s.under_construction_rooms == 289
    assert s.detail is not None and foreign_figures_sentence([("CoStar US Pipeline.xlsx", [])]) in s.detail

    single = [
        xrow("market_study.supply.under_construction_rooms", 700, doc="Miami Beach Pipeline.xlsx"),
        xrow("under_construction.1.name", "Hilton Miami Beach", doc="Miami Beach Pipeline.xlsx"),
        xrow("under_construction.1.rooms", 289, doc="Miami Beach Pipeline.xlsx"),
        xrow("under_construction.1.market", "Miami Beach", doc="Miami Beach Pipeline.xlsx"),
    ]
    s = _read([*_BARE, *single])
    assert s.under_construction_rooms == 700
    assert s.detail is None or "Figures stated in" not in s.detail
    _live_shape_holds()


def test_dec13_review_a_window_figure_a_keyless_group_held_copies_and_workbook_scope() -> None:
    """Review of ce179d6e — (1) a figure over a counted window ("next 12
    months") is still the stage's rooms; (2) a nameless hold group with no
    room figure is still shown and named, never dropped; (3) a held copy of a
    project never hands its rooms to a staged copy without the disagreement
    being said, and leads when it is listed first; (4) a PDF report is never
    foreign, a workbook only when it covers more than one market or only
    others; (5) figures under any prefix of a foreign workbook are named."""
    from app.api.market import PipelineHotelOut
    from app.services.market_study_reader import (
        filed_under_sentence,
        foreign_figures_sentence,
        stage_conflict_sentence,
    )

    # (1)
    s = _read([*_BARE, _row("market_study.supply.under_construction_next_12_months", 800, page=15)])
    assert s.under_construction_rooms == 800
    s = _read([*_BARE, _row("market_study.supply.planned_supply_next_24_months", 500, page=15)])
    assert s.planned_rooms == 500

    # (2)
    s = _read([*_BARE, _row("under_construction.on_hold.status", "3 projects paused", page=19)])
    assert s.stage_unread_rows == 1
    assert s.detail is not None
    assert filed_under_sentence([("on hold", "")]) in s.detail
    [row] = s.pipeline_hotels or []
    assert row.bucket is None and PipelineHotelOut.of(row).filed_under == "on hold"

    # (3) held copy first: it leads; staged copy first: staged leads; both said.
    held = [_row("under_construction.on_hold.1.name", "Hotel X", page=19),
            _row("under_construction.on_hold.1.rooms", 200, page=19)]
    staged = [_row("under_construction.2.name", "Hotel X", page=19),
              _row("under_construction.2.rooms", 200, page=19)]
    s = _read([*_BARE, *held, *staged])
    assert s.under_construction_rooms is None
    assert s.detail is not None and stage_conflict_sentence(["Hotel X"]) in s.detail
    s = _read([*_BARE, *staged, *held])
    assert s.under_construction_rooms == 200
    assert s.detail is not None and stage_conflict_sentence(["Hotel X"]) in s.detail

    # (4) the deal's own PDF report listing one project in a neighbouring market.
    pdf = [
        _row("market_study.supply.under_construction_rooms", 1326),
        _row("market_study.pipeline.a.name", "Hotel A"), _row("market_study.pipeline.a.rooms", 100),
        _row("market_study.pipeline.a.market", "Miami Beach"),
        _row("market_study.pipeline.b.name", "Hotel B"), _row("market_study.pipeline.b.rooms", 90),
        _row("market_study.pipeline.b.market", "Sunny Isles"),
    ]
    s = _read([*_BARE, *pdf])
    assert (s.existing_rooms, s.under_construction_rooms) == (23162, 1326)
    assert s.detail is None or "Figures stated in" not in s.detail

    # (5) a foreign workbook's growth figure is named with it.
    def xrow(name: str, value: Any) -> FieldRow:
        return FieldRow(field_name=name, value=value, unit=None, page=1, doc_name="Pipe.xlsx",
                        doc_id="doc-pipe", extraction_id="ext-pipe", doc_type="MARKET_STUDY")

    foreign = [xrow("cbre_horizons.supply.growth_pct_2025", 2.1),
               xrow("under_construction.1.name", "Fairmont Orlando"), xrow("under_construction.1.rooms", 300),
               xrow("under_construction.1.market", "Orlando")]
    s = _read([*_BARE, *foreign])
    assert s.detail is not None and foreign_figures_sentence([("Pipe.xlsx", [])]) in s.detail
    _live_shape_holds()


def test_dec13_review_b_an_unstaged_copy_never_takes_rooms_and_word_windows_count() -> None:
    """Second review of the merge — a copy printing "Open" or "TBD" never takes
    a staged copy's rooms away; the disagreement is named. A window written in
    words is still a room figure."""
    from app.services.market_study_reader import refused_total_sentence, stage_conflict_sentence

    def report(status: str) -> list[FieldRow]:
        return [_row("property_overview.pipeline_hotel_1_name", "Ocean Tower", page=15),
                _row("property_overview.pipeline_hotel_1_status", status, page=15)]

    staged = _listed(1, name="Ocean Tower", rooms=200, status="Under Construction", page=19, status_raw=None)
    for status in ("Open", "TBD"):
        s = _read([*_BARE, *report(status), *staged])
        assert s.under_construction_rooms == 200, status
        assert s.detail is not None and stage_conflict_sentence(["Ocean Tower"]) in s.detail, status

    s = _read([*_BARE, _row("market_study.supply.under_construction_supply_next_twelve_months", 650, page=15)])
    assert s.under_construction_rooms == 650
    s = _read([*_BARE, _row("market_study.supply.planned_supply_next_two_years", 900, page=15)])
    assert s.planned_rooms == 900

    # A renovation group figure equal to the listed renovation rooms is stated once.
    reno = _listed(9, name="Royal Palm", rooms=80, status="planned", page=15,
                   status_raw="Other high-profile renovation projects include the 80-room Royal Palm")
    s = _read([*_BARE, *reno, _row("under_construction.renovations.rooms", 80, page=19)])
    assert s.detail is not None
    assert refused_total_sentence([("under construction renovations", 80)]) not in s.detail
    _live_shape_holds()


def test_dec13_parity_the_lead_copy_keeps_its_own_status() -> None:
    """Parity review — a deciding copy with no printed status never borrows
    another copy's ("Open"); the conflict sentence never names a stage."""
    from app.services.market_study_reader import merge_listed_projects, stage_conflict_sentence

    rows = [*_BARE, _row("property_overview.pipeline_hotel_1_name", "Ocean Tower", page=15),
            _row("property_overview.pipeline_hotel_1_status", "Open", page=15),
            *_listed(1, name="Ocean Tower", rooms=200, status=None, page=19, status_raw=None)]
    s = _read(rows)
    [row] = merge_listed_projects(s.pipeline_hotels or [])[0]
    assert (row.status, row.bucket, row.keys) == (None, "under_construction", 200)
    assert s.under_construction_rooms == 200
    assert s.detail is not None and stage_conflict_sentence(["Ocean Tower"]) in s.detail
    assert "in the stage of" not in s.detail


def test_dec13_methodology_review_workbook_header_terms_windows_and_group_status() -> None:
    """Methodology review — (1) a workbook whose own header names another
    market is not the submarket's report (live: "Miami Beach Supply
    12.10.25.xlsx" states "Inland Empire" / "Palm Springs" and a Planned 0),
    and its header is never a deal market term; (2) a number before a
    duration is not a window ("avg_delay_6_months"); (3) a printed status
    still decides over a planned group's default."""
    from app.services.market_study_reader import (
        foreign_figures_sentence,
        foreign_stage_sentence,
        market_terms_from_rows,
    )

    def xrow(name: str, value: Any) -> FieldRow:
        return FieldRow(field_name=name, value=value, unit=None, page=1, doc_name="Miami Beach Supply 12.10.25.xlsx",
                        doc_id="doc-x", extraction_id="ext-x", doc_type="MARKET_STUDY")

    workbook = [xrow("market_study.market", "Inland Empire"), xrow("market_study.submarket", "Palm Springs"),
                xrow("market_study.supply.planned_rooms", 0), xrow("under_construction.1.name", "Bally's Chicago"),
                xrow("under_construction.1.rooms", 500)]
    rows = [*LIVE_ROWS, *workbook]
    rows = [r for r in rows if r.field_name != "market_study.supply.planned_rooms" or r.doc_id == "doc-x"]
    assert "Palm Springs" not in market_terms_from_rows(rows)
    s = read_supply_growth(rows, has_documents=True, as_of_year=AS_OF,
                           market_terms=["Miami Beach", *market_terms_from_rows(rows)])
    assert (s.under_construction_rooms, s.final_planning_rooms, s.planned_rooms) == (1326, 1300, None)
    assert s.detail is not None
    assert foreign_figures_sentence(
        [("Miami Beach Supply 12.10.25.xlsx", ["Inland Empire", "Palm Springs"])]
    ) in s.detail
    # The blank Planned row says what the workbook stated and why it was not read.
    assert foreign_stage_sentence(
        "planned", 0, "Miami Beach Supply 12.10.25.xlsx", ["Inland Empire", "Palm Springs"]
    ) in s.detail

    # The stage pickers keep production's reading of a number + duration and of
    # a window word (final review: a duration rule there dropped real totals).
    s = _read([*_BARE, _row("market_study.supply_under_construction_24_months", 800, page=15)])
    assert s.under_construction_rooms == 800
    s = _read([*_BARE, _row("market_study.supply_planned_12_month_forward", 500, page=15)])
    assert s.planned_rooms == 500

    s = _read([*_BARE, _row("under_construction.planned.1.name", "Collins Park Hotel", page=19),
               _row("under_construction.planned.1.rooms", 60, page=19),
               _row("under_construction.planned.1.status", "Opening 2027", page=19)])
    assert s.planned_rooms is None and s.stage_unread_rows == 1
    _live_shape_holds()


def test_dec13_final_review_own_workbook_group_words_and_documents_without_an_id() -> None:
    """Final review — (1) a workbook whose rows name the deal's market is the
    deal's, whatever its header says; (2) "excluding renovations" says what a
    list is not; an opened / completed group counts in no stage; (3) a
    reopening-group figure equal to the listed renovation rooms is stated
    once; (4) a workbook row without a document id is still its workbook's."""
    from app.services.market_study_reader import foreign_figures_sentence, refused_total_sentence

    def xrow(name: str, value: Any, *, doc: str = "P.xlsx", doc_id: str | None = "doc-p") -> FieldRow:
        return FieldRow(field_name=name, value=value, unit=None, page=1, doc_name=doc,
                        doc_id=doc_id, extraction_id="ext-p", doc_type="MARKET_STUDY")

    own = [xrow("market_study.submarket", "South Beach"), xrow("market_study.supply.existing_rooms", 10000),
           xrow("market_study.supply.under_construction_rooms", 900),
           xrow("under_construction.1.name", "A"), xrow("under_construction.1.rooms", 100),
           xrow("under_construction.1.market", "Miami Beach")]
    s = read_supply_growth(own, has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert (s.existing_rooms, s.under_construction_rooms) == (10000, 900)
    assert s.detail is None or "Figures stated in" not in s.detail

    def grp(prefix: str, name: str, rooms: int) -> list[FieldRow]:
        return [_row(f"{prefix}.name", name, page=19), _row(f"{prefix}.rooms", rooms, page=19),
                _row(f"{prefix}.status", "Under Construction", page=19)]

    s = _read([*_BARE, *grp("under_construction.excluding_renovations.1", "Hotel A", 200)])
    assert s.under_construction_rooms == 200 and not s.renovation_hotels
    s = _read([*_BARE, *UC_ROWS, *grp("under_construction.recently_opened.1", "Hotel B", 250)])
    assert s.under_construction_rooms == 673

    reno = _listed(9, name="Royal Palm", rooms=80, status="planned", page=15,
                   status_raw="Other high-profile renovation projects include the 80-room Royal Palm")
    s = _read([*_BARE, *reno, _row("under_construction.reopening.rooms", 80, page=19)])
    assert s.detail is not None
    assert refused_total_sentence([("under construction reopening", 80)]) not in s.detail

    orlando = [xrow("market_study.market", "Orlando", doc="O.xlsx", doc_id=None),
               xrow("market_study.supply.existing_rooms", 5000, doc="O.xlsx", doc_id=None),
               xrow("under_construction.1.name", "Fairmont Orlando", doc="O.xlsx", doc_id=None),
               xrow("under_construction.1.rooms", 300, doc="O.xlsx", doc_id=None),
               xrow("under_construction.1.market", "Orlando", doc="O.xlsx", doc_id=None)]
    s = _read([*_BARE, *orlando])
    assert s.existing_rooms == 23162
    assert s.detail is not None and foreign_figures_sentence([("O.xlsx", ["Orlando"])]) in s.detail
    _live_shape_holds()


def test_dec13_release_review_a_spreadsheet_report_without_projects_stays_the_deals() -> None:
    """Release review — the deal's only market report is a spreadsheet whose
    header names a wider submarket and which lists no projects: its figures
    are the deal's. A workbook that does list projects under another
    market's header is set aside, and a stage it stated is never also called
    "not in the uploaded reports"; a group slug with "open" in it is not a
    hold."""
    def xrow(name: str, value: Any, doc: str = "Coachella Valley.xlsx") -> FieldRow:
        return FieldRow(field_name=name, value=value, unit=None, page=1, doc_name=doc,
                        doc_id=f"doc-{doc}", extraction_id="ext-x", doc_type="MARKET_STUDY")

    report = [xrow("market_study.market", "Inland Empire"), xrow("market_study.submarket", "Palm Springs"),
              xrow("market_study.supply.existing_rooms", 12450),
              xrow("market_study.supply.under_construction_rooms", 640),
              xrow("market_study.supply.final_planning_rooms", 300)]
    s = read_supply_growth(report, has_documents=True, as_of_year=AS_OF, market_terms=["La Quinta"])
    assert (s.existing_rooms, s.under_construction_rooms, s.final_planning_rooms) == (12450, 640, 300)

    export = [*report, xrow("under_construction.1.name", "Hotel Z"), xrow("under_construction.1.rooms", 90)]
    s = read_supply_growth([*_BARE, *export], has_documents=True, as_of_year=AS_OF, market_terms=["Miami Beach"])
    assert s.under_construction_rooms is None and s.detail is not None
    assert "Under construction: stated as 640" in s.detail
    assert "not in the uploaded reports" not in s.detail

    s = _read([*_BARE, _row("under_construction.open_2026.1.name", "Hotel Q", page=19),
               _row("under_construction.open_2026.1.rooms", 120, page=19),
               _row("under_construction.open_2026.1.status", "Under Construction", page=19)])
    assert s.under_construction_rooms == 120
    _live_shape_holds()
