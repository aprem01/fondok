"""The memo PDF's diligence rows are the IC Memo tab's, byte for byte (QA round 6, review pass 1).

``tests/fixtures/diligence_rows_parity.json`` is generated from the
TypeScript rules (``apps/web/__tests__/diligenceRowsParity.test.ts``):

* ``cases`` — ``buildDiligenceRows`` over web-shaped ``VarianceFlag`` lists
  and a ``memo_diligence`` status map (case 0 being the six flags behind the
  rows the live tab rendered for the Kimpton QA deal on 2026-12-08);
* ``mapped`` — ``mapWorkerFlag`` over raw ``/analysis/{id}/variance`` rows,
  i.e. how the web derives ``format`` / ``field_label`` / ``concept`` /
  ``impact_basis`` / ``noi_impact_usd`` / ``explanation``.

The Python port in ``app.export.diligence_rows`` must reproduce every
``expected`` block exactly. The fixture is never edited to match the port:
the TypeScript is the source of truth, and a rule change regenerates the
fixture first.

Hermetic: no DB, no LLM, no network.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.export.diligence_rows import (
    build_diligence_rows,
    diligence_rows_from_payload,
    diligence_summary,
    js_locale_number,
    js_round,
    map_worker_flag,
    open_critical_count,
    payload_flag_to_web,
)

FIXTURE = Path(__file__).parent / "fixtures" / "diligence_rows_parity.json"
_DOC = json.loads(FIXTURE.read_text())
CASES = _DOC["cases"]
MAPPED = _DOC["mapped"]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_port_reproduces_the_typescript_rows(case: dict) -> None:
    rows = build_diligence_rows(case["flags"], case["status"])
    assert rows == case["expected"]["rows"]
    n = open_critical_count(rows)
    assert n == case["expected"]["open_critical"]
    assert diligence_summary(n) == case["expected"]["summary"]


@pytest.mark.parametrize("case", MAPPED, ids=[m["name"] for m in MAPPED])
def test_port_maps_a_worker_row_as_the_web_does(case: dict) -> None:
    assert map_worker_flag(case["input"], case["index"], case["deal_id"]) == case["expected"]


def test_the_kimpton_case_is_the_one_the_live_tab_rendered() -> None:
    kimpton = CASES[0]
    assert kimpton["name"] == "kimpton_b67_six_critical_all_open"
    rows = build_diligence_rows(kimpton["flags"], kimpton["status"])
    assert [r["title"] for r in rows] == [
        "Total revenue — broker overstates the actual by 15.3%",
        "Other revenue — broker understates the actual by 98.6%",
        "F&B dept expense — broker overstates the actual by 41.5%",
        "NOI — broker overstates the actual by 43.0%",
        "Departmental expenses — broker overstates the actual by 15.5%",
        "Rooms dept expense — broker understates the actual by 8.1%",
    ]
    assert (
        rows[3]["impact"]
        == "Estimated NOI impact $1.0M · broker figure taken at face vs. the actual"
    )
    assert rows[0]["body"] == (
        "Total revenue: broker materials report $15.9M against $13.8M in "
        "Copy of The Angler_s - March 2025 Financials.xlsx."
    )
    assert diligence_summary(open_critical_count(rows)) == "6 critical diligence items remain open"


def test_the_review_failures_are_gone() -> None:
    """The two failure modes the review named: a percent flag is not "$0 against
    $0"; a basis mismatch is not graded Critical with a 900% overstatement."""
    percent = next(c for c in CASES if c["name"] == "percent_format_gop_margin")
    [row] = build_diligence_rows(percent["flags"], {})
    assert "42.0% against 38.0%" in row["body"]
    assert "$0" not in row["body"]
    assert row["title"].endswith("by 10.5 pts")

    mismatch = next(c for c in CASES if c["name"] == "basis_mismatch_occupancy_no_severity")
    [row] = build_diligence_rows(mismatch["flags"], {})
    assert row["title"] == "Occupancy — basis mismatch, needs review"
    assert row["severity"] == "Minor"
    assert "overstates" not in row["title"]
    assert row["impact"].startswith("Basis mismatch")


# ─────────────────────────── the payload adapter ───────────────────────────


def test_payload_rows_round_trip_through_the_adapter() -> None:
    """A live payload row (``metric`` = label, ``raw_fields`` = paths, the web
    fields stamped by ``_variance_flags_from_out``) reads as the web flag."""
    web = {k: v for k, v in MAPPED[3]["expected"].items()}
    payload_row = {
        "flag_id": "VF-004",
        "severity": "CRITICAL",
        "metric": web["field_label"],
        "field": web["metric"],
        "field_label": web["field_label"],
        "format": web["format"],
        "concept": web["concept"],
        "impact_basis": web["impact_basis"],
        "broker_value": web["broker_value"],
        "t12_value": web["t12_value"],
        "variance_abs": web["variance_abs"],
        "variance_pct": web["variance_pct"],
        "broker_overstates": web["broker_overstates"],
        "noi_impact_usd": web["noi_impact_usd"],
        "explanation": web["explanation"],
        "basis_mismatch": web["basis_mismatch"],
        "unit_note": web["unit_note"],
        "source_doc_type": web["source_doc_type"],
        "actual_source": web["actual_source"],
        "actual_basis": web["actual_basis"],
        "source_documents": web["source_documents"],
        "raw_fields": [r["field"] for r in web["raw_fields"]],
        "raw_rows": web["raw_fields"],
        "rule_id": web["rule_id"],
        "recommended_action": "a worker note",
        "diligence_status": "Accepted",
        "diligence_note": "Known OM rounding",
    }
    adapted = payload_flag_to_web(payload_row)
    for key in (
        "rule_id",
        "severity",
        "metric",
        "field_label",
        "broker_value",
        "t12_value",
        "variance_abs",
        "variance_pct",
        "format",
        "broker_overstates",
        "noi_impact_usd",
        "explanation",
        "source_documents",
        "concept",
        "impact_basis",
        "raw_fields",
        "basis_mismatch",
        "unit_note",
        "source_doc_type",
        "actual_source",
        "actual_basis",
    ):
        assert adapted[key] == web[key], key

    [row] = diligence_rows_from_payload([payload_row])
    [from_web] = build_diligence_rows(
        [web], {web["concept"]: {"status": "Accepted", "note": "Known OM rounding"}}
    )
    assert row == from_web
    assert row["status"] == "Accepted" and row["note"] == "Known OM rounding"
    assert row["headline"].endswith("— variance accepted")


def test_legacy_payload_row_derives_format_from_the_concept_like_the_web() -> None:
    """A row that predates the stamping (the Kimpton export fixture's
    ``Occupancy`` 0.80 vs 0.762) prints percentages, never "$0 against $0"."""
    row = {
        "flag_id": "VF-002",
        "severity": "WARN",
        "metric": "Occupancy",
        "broker_value": 0.80,
        "t12_value": 0.762,
        "variance_pct_pts": 3.8,
        "recommended_action": "Cap base case occupancy at 77.5 percent.",
    }
    [item] = diligence_rows_from_payload([row])
    assert item["title"] == "Occupancy — broker overstates the actual"
    assert (
        item["body"]
        == "Occupancy: broker materials report 80.0% against 76.2% in the actuals statement."
    )
    assert item["severity"] == "Minor"
    assert item["status"] == "Open"


# ─────────────────────────── the JavaScript formatters ───────────────────────────


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (2.5, 3),
        (-2.5, -2),
        (0.4999, 0),
        (15_911_400.0, 15_911_400),
        (-223_560.4, -223_560),
        (0.5, 1),
        (-0.5, 0),
    ],
)
def test_js_round(value: float, expected: int) -> None:
    assert js_round(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1_019_000, "1,019,000"),
        (1_019_000.0, "1,019,000"),
        (0.038, "0.038"),
        (0.03, "0.03"),
        (-650_000.5, "-650,000.5"),
        (0.0005, "0.001"),
        (1234.56789, "1,234.568"),
        # Review pass 3 (F17): Intl rounds the shortest decimal, not the exact
        # binary — each pinned against node (1.0005 is a hair under in binary).
        (1.0005, "1.001"),
        (-1.0005, "-1.001"),
        (2.0005, "2.001"),
        (1234.5675, "1,234.568"),
        (123456.7895, "123,456.79"),
        (0.3335, "0.334"),
        (0.0125, "0.013"),
        (2.5, "2.5"),
        (1.125, "1.125"),
        (1000000.0005, "1,000,000.001"),
        (0, "0"),
    ],
)
def test_js_locale_number(value: float, expected: str) -> None:
    assert js_locale_number(value) == expected
