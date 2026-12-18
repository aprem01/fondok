"""B5 / C3 (go-live audit) — the partnership waterfall runs only on terms the
deal carries; no default or suggested partnership term exists anywhere, and
``assumption_sources`` publishes only the carried terms."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.fixtures.kimpton_seed import kimpton_partnership_field_overrides
from tests.fixtures.kimpton_seed import with_year1_rates  # Review I-5: test deals state their Year-1 rates

_TMP_DB = Path(tempfile.gettempdir()) / "fondok-tests-partnership-terms-b5.db"
if _TMP_DB.exists():
    _TMP_DB.unlink()
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TMP_DB}"


@pytest.fixture(autouse=True)
async def _migrate() -> None:
    from app.migrations import run_startup_migrations

    await run_startup_migrations()
    yield


async def _deal(session, overrides: dict) -> tuple[str, str]:
    deal_id, tenant_id = str(uuid4()), str(uuid4())
    await session.execute(
        text(
            """
            INSERT INTO deals (id, tenant_id, name, status, keys, purchase_price,
                               field_overrides, created_at, updated_at)
            VALUES (:id, :tenant, 'Partnership Terms Hotel', 'Draft', 132, 36400000,
                    :ov, :now, :now)
            """
        ),
        {"id": deal_id, "tenant": tenant_id, "ov": json.dumps(with_year1_rates(overrides)),
         "now": datetime.now(UTC)},
    )
    await session.commit()
    return deal_id, tenant_id


async def _run(overrides: dict) -> tuple[dict, str, str]:
    from app.database import get_session_factory
    from app.services.engine_runner import run_all_engines

    async with get_session_factory()() as session:
        deal_id, tenant_id = await _deal(session, overrides)
        results = await run_all_engines(
            session, deal_id=deal_id, tenant_id=tenant_id, run_id=str(uuid4())
        )
    return results, deal_id, tenant_id


# ─────────────────────────── one definition (C3) ───────────────────────────


def test_no_partnership_default_or_suggestion_exists() -> None:
    import inspect

    import app.engines.partnership as partnership
    import app.services.engine_runner as runner
    from app.engines.partnership import PartnershipInputExt

    defaults = runner._default_assumptions()
    for key in ("gp_equity_pct", "lp_equity_pct", "pref_rate"):
        assert key not in defaults
        # The engine input carries no default of its own either.
        assert PartnershipInputExt.model_fields[key].is_required()
    assert not hasattr(runner, "_KIMPTON_WATERFALL_REFERENCE")
    assert not [n for n in dir(partnership) if n.startswith("SUGGESTED")]
    assert "Kimpton" not in inspect.getsource(runner._build_partnership_waterfall)


# ─────────────────────── not applicable without terms (B5) ──────────────────


@pytest.mark.asyncio
async def test_no_terms_partnership_not_applicable_cash_flow_still_runs() -> None:
    from app.services.engine_runner import failures_of, get_run_scoped_outputs

    results, deal_id, tenant_id = await _run({})
    part = results["partnership"]
    # Not a failure: its own status, typed record, no ``failure`` key.
    assert part["status"] == "not_applicable"
    assert "failure" not in part
    assert part["not_applicable"]["reason"] == "not_applicable"
    assert part["not_applicable"]["message"] == "no partnership terms on this deal"
    assert part["not_applicable"]["missing"] == ["split", "pref_rate", "tiers"]
    assert failures_of(results) == []
    # Readable back off the persisted row (what GET …/engines serves).
    from app.database import get_session_factory

    async with get_session_factory()() as session:
        rows = await get_run_scoped_outputs(session, deal_id=deal_id, tenant_id=tenant_id)
    row = rows["partnership"]
    assert row["status"] == "not_applicable"
    assert row["failure"] is None
    assert row["error"] is None
    assert row["not_applicable"]["reason"] == "not_applicable"
    assert failures_of(rows) == []
    cf = results["cash_flow"]
    assert cf["status"] == "complete"
    assert cf["outputs"]["distributions"] == []
    assert cf["outputs"]["distributions_unavailable"].startswith("no partnership waterfall")
    for name in ("revenue", "fb", "expense", "capital", "debt", "returns", "sensitivity"):
        assert results[name]["status"] == "complete", name


@pytest.mark.asyncio
async def test_partial_terms_name_what_is_missing() -> None:
    results, *_ = await _run({"pref_rate": 0.08})
    assert results["partnership"]["status"] == "not_applicable"
    failure = results["partnership"]["not_applicable"]
    # Some terms carried → the analyst has to finish them.
    assert failure["reason"] == "awaiting_analyst"
    assert failure["missing"] == ["split", "tiers"]
    assert failure["message"] == (
        "partnership terms incomplete on this deal: no GP / LP equity split; no promote tiers"
    )


@pytest.mark.asyncio
async def test_carried_terms_run_the_waterfall() -> None:
    results, *_ = await _run(kimpton_partnership_field_overrides())
    part = results["partnership"]
    assert part["status"] == "complete", part
    assert part["outputs"]["promote_amount"] >= 0
    assert results["cash_flow"]["outputs"]["distributions"]
    assert results["cash_flow"]["outputs"]["distributions_unavailable"] is None


@pytest.mark.asyncio
async def test_not_applicable_run_is_complete_in_the_run_list() -> None:
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    _results, deal_id, tenant_id = await _run({})
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test",
        headers={"X-Tenant-Id": tenant_id},
    ) as client:
        r = await client.get(f"/deals/{deal_id}/engines/runs")
    assert r.status_code == 200, r.text
    runs = r.json()["runs"]
    assert runs and runs[0]["status"] == "complete"
    assert runs[0]["is_full_chain"] is True


# ───────────────────── published suggestions (C3) ────────────────────────


@pytest.mark.asyncio
async def test_assumption_sources_publish_only_carried_terms() -> None:
    from uuid import UUID

    from app.api.deals import _compute_assumption_sources
    from app.database import get_session_factory

    async with get_session_factory()() as session:
        deal_id, tenant_id = await _deal(session, {"pref_rate": 0.08})
        resp = await _compute_assumption_sources(
            session, deal_id=UUID(deal_id), tenant_id=UUID(tenant_id)
        )
        bare_id, _ = await _deal(session, {})
        bare = await _compute_assumption_sources(
            session, deal_id=UUID(bare_id), tenant_id=UUID(tenant_id)
        )
    v, s, r = resp.values, resp.sources, resp.reasons
    # Carried term: the deal's own value and label.
    assert v["partnership.pref_rate"] == 0.08
    assert s["partnership.pref_rate"] == "analyst_override"
    # Not carried: ABSENT — no suggested value, no source, no reason.
    for key in (
        "partnership.gp_equity_pct",
        "partnership.lp_equity_pct",
        "partnership.waterfall.tier_count",
        "partnership.waterfall.0.hurdle_rate",
    ):
        assert key not in v and key not in s and key not in r
    assert not any(k.startswith("partnership.") for k in bare.values)
    assert not any(k.startswith("partnership.") for k in bare.sources)


@pytest.mark.asyncio
async def test_lp_is_published_as_the_complement_only_when_gp_is_carried() -> None:
    from uuid import UUID

    from app.api.deals import _compute_assumption_sources
    from app.database import get_session_factory

    async with get_session_factory()() as session:
        deal_id, tenant_id = await _deal(session, {"gp_equity_pct": 0.2})
        resp = await _compute_assumption_sources(
            session, deal_id=UUID(deal_id), tenant_id=UUID(tenant_id)
        )
    assert resp.values["partnership.gp_equity_pct"] == 0.2
    assert resp.values["partnership.lp_equity_pct"] == pytest.approx(0.8)
    assert resp.sources["partnership.lp_equity_pct"] == "analyst_override"


@pytest.mark.asyncio
async def test_assumption_sources_publish_carried_tiers_with_their_labels() -> None:
    from uuid import UUID

    from app.api.deals import _compute_assumption_sources
    from app.database import get_session_factory

    overrides = kimpton_partnership_field_overrides()
    overrides["partnership.waterfall.2.removed"] = True
    async with get_session_factory()() as session:
        deal_id, tenant_id = await _deal(session, overrides)
        resp = await _compute_assumption_sources(
            session, deal_id=UUID(deal_id), tenant_id=UUID(tenant_id)
        )
    v, s = resp.values, resp.sources
    assert s["partnership.waterfall.1.hurdle_rate"] == "analyst_override"
    assert v["partnership.waterfall.2.removed"] is True
    assert "partnership.waterfall.2.label" not in v  # removed tier: no label
    assert v["partnership.waterfall.1.label"] == "Tier 2 (to 15%)"
    assert v["partnership.waterfall.3.label"] == "Tier 3 (to 25%)"
    assert s["partnership.pref_rate"] == "analyst_override"
    assert not any(src == "seed" for k, src in s.items() if k.startswith("partnership."))


# ─────────────────────────── exports state it ────────────────────────────


def test_excel_partnership_sheet_states_not_applicable() -> None:
    from openpyxl import Workbook

    from app.export.excel import _build_partnership
    from app.export.live_payload import _partnership_unavailable

    snapshot = {
        "partnership": {
            "status": "not_applicable",
            "outputs": None,
            "failure": None,
            "not_applicable": {
                "engine": "partnership",
                "reason": "not_applicable",
                "message": "no partnership terms on this deal",
            },
        }
    }
    unavailable = _partnership_unavailable(snapshot)
    assert unavailable == {
        "code": "not_applicable",
        "reason": "no partnership terms on this deal",
    }
    wb = Workbook()
    _build_partnership(wb, {"partnership_unavailable": unavailable})
    cells = [str(c.value) for row in wb["Partnership"].iter_rows() for c in row if c.value]
    assert any("no partnership terms on this deal" in c for c in cells)
    assert not any("engine output on the deal's canonical run" in c for c in cells)


@pytest.mark.asyncio
async def test_not_applicable_is_not_counted_as_an_engine_failure() -> None:
    from app.api import admin_health
    from app.database import get_session_factory

    async with get_session_factory()() as session:
        await session.execute(text("DELETE FROM engine_outputs"))
        await session.commit()
    await _run({})
    async with get_session_factory()() as session:
        n_rows = (
            await session.execute(
                text("SELECT engine_name FROM engine_outputs WHERE status = 'not_applicable'")
            )
        ).scalars().all()
        counts = await admin_health.failure_counts_last_hour(session)
    assert n_rows == ['partnership'], n_rows
    assert counts["engine_failures_last_hour"] == 0


@pytest.mark.asyncio
async def test_engines_endpoint_exposes_the_not_applicable_record() -> None:
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    _results, deal_id, tenant_id = await _run({})
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test",
        headers={"X-Tenant-Id": tenant_id},
    ) as client:
        r = await client.get(f"/deals/{deal_id}/engines")
    assert r.status_code == 200, r.text
    body = r.json()
    part = body["engines"]["partnership"]
    assert part["status"] == "not_applicable"
    assert part["failure"] is None
    assert part["not_applicable"]["message"] == "no partnership terms on this deal"
    assert all(f["engine"] != "partnership" for f in body.get("failures", []))


# ───────── review fix 2 — a half-entered tier blocks the run, by name ─────────


@pytest.mark.asyncio
async def test_a_half_entered_tier_blocks_the_waterfall_and_is_named() -> None:
    overrides = kimpton_partnership_field_overrides()
    overrides["partnership.waterfall.6.gp_split"] = 0.6  # Tier 7: split, no hurdle
    results, *_ = await _run(overrides)
    part = results["partnership"]
    assert part["status"] == "not_applicable"
    rec = part["not_applicable"]
    assert rec["reason"] == "awaiting_analyst"
    assert rec["incomplete"] == ["Tier 7 has a GP promote but no hurdle"]
    assert rec["missing"] == []
    assert rec["message"] == (
        "partnership terms incomplete on this deal: Tier 7 has a GP promote but no hurdle"
    )


@pytest.mark.asyncio
async def test_ownership_that_does_not_add_up_blocks_the_waterfall_in_plain_words() -> None:
    """Both sides stored and they add up to 90%: the engine is refused through
    the same record a half-entered tier uses, so the tab prints the reason."""
    overrides = kimpton_partnership_field_overrides()
    overrides["lp_equity_pct"] = round(0.90 - overrides["gp_equity_pct"], 6)
    results, *_ = await _run(overrides)
    part = results["partnership"]
    assert part["status"] == "not_applicable"
    rec = part["not_applicable"]
    assert rec["reason"] == "awaiting_analyst"
    assert rec["message"] == "GP and LP ownership must add up to 100%. They add up to 90%."
    # The record carries the two shares as stored, so the tab can show them.
    assert rec["ownership"] == {"gp": overrides["gp_equity_pct"], "lp": overrides["lp_equity_pct"]}
    # The rest of the model still runs.
    assert results["returns"]["status"] == "complete"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ownership,message,stored",
    [
        (
            {"gp_equity_pct": 10, "lp_equity_pct": 90},
            "GP ownership must be between 0% and 100%. LP ownership must be between 0% and 100%.",
            {"gp": 10.0, "lp": 90.0},
        ),
        ({"gp_equity_pct": 10}, "GP ownership must be between 0% and 100%.", {"gp": 10.0, "lp": None}),
    ],
)
async def test_percent_style_ownership_is_a_terms_refusal_not_a_run_error(
    ownership: dict, message: str, stored: dict
) -> None:
    overrides = kimpton_partnership_field_overrides()
    overrides.pop("gp_equity_pct", None)
    overrides.pop("lp_equity_pct", None)
    overrides.update(ownership)
    results, *_ = await _run(overrides)
    part = results["partnership"]
    assert part["status"] == "not_applicable", part
    rec = part["not_applicable"]
    assert rec["reason"] == "awaiting_analyst"
    assert rec["message"] == message
    assert rec["ownership"] == stored
    assert results["returns"]["status"] == "complete"


def test_no_complete_tier_names_every_half_entered_tier() -> None:
    from app.services.engine_runner import partnership_terms

    terms = partnership_terms(
        {
            "gp_equity_pct": 0.1,
            "pref_rate": 0.08,
            "partnership_waterfall_overrides": {
                0: {"hurdle_rate": 0.10},
                2: {"lp_split": 0.8},
                3: {"hurdle_rate": 0.2, "gp_split": 0.5, "lp_split": 0.6},
            },
        }
    )
    assert not terms.applicable
    assert terms.missing == ("tiers",)
    assert terms.refusal_message() == (
        "partnership terms incomplete on this deal: no complete promote tier; "
        "Tier 1 has a hurdle but no GP promote; "
        "Tier 3 has a pro rata share but no hurdle; "
        "Tier 4's terms are not valid (the hurdle must be 0–100% and the GP "
        "promote and the pro rata share must sum to 100%)"
    )


def test_removed_tier_with_stale_terms_does_not_block() -> None:
    from app.services.engine_runner import partnership_terms

    terms = partnership_terms(
        {
            "gp_equity_pct": 0.1,
            "pref_rate": 0.08,
            "partnership_waterfall_overrides": {
                0: {"hurdle_rate": 0.10, "gp_split": 0.0},
                1: {"gp_split": 0.3, "removed": True},
            },
        }
    )
    assert terms.applicable


# ───────── FON-125 — the run panel's poll sees the skipped engine, by reason ─────────


@pytest.mark.asyncio
async def test_run_status_carries_the_skipped_partnership_row_with_its_reason() -> None:
    """Sam (QA of deal b67bfdee): the progress panel listed 9 steps and the
    toast said "8 engines". ``GET …/engines/run/{run_id}`` — what the panel
    polls — must serve ALL nine rows: eight ``complete`` and one explicit
    ``not_applicable`` row for Partnership carrying the engine's own reason
    sentence, so the panel can mark the step skipped and both counts agree
    (8 ran + 1 skipped = 9 steps)."""
    from httpx import ASGITransport, AsyncClient

    from app.database import get_session_factory
    from app.main import app
    from app.services.engine_runner import ENGINE_NAMES, run_all_engines

    run_id = str(uuid4())
    async with get_session_factory()() as session:
        deal_id, tenant_id = await _deal(session, {})
        await run_all_engines(session, deal_id=deal_id, tenant_id=tenant_id, run_id=run_id)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test",
        headers={"X-Tenant-Id": tenant_id},
    ) as client:
        r = await client.get(f"/deals/{deal_id}/engines/run/{run_id}")
    assert r.status_code == 200, r.text
    body = r.json()
    rows = {e["engine"]: e for e in body["engines"]}
    assert set(rows) == set(ENGINE_NAMES)
    assert len(rows) == 9

    by_status: dict[str, list[str]] = {}
    for name, row in rows.items():
        by_status.setdefault(row["status"], []).append(name)
    assert by_status.get("not_applicable") == ["partnership"]
    assert sorted(by_status["complete"]) == sorted(set(ENGINE_NAMES) - {"partnership"})
    assert len(by_status["complete"]) == 8
    assert body["failures"] == []

    part = rows["partnership"]
    assert part["failure"] is None
    assert part["error"] is None
    assert part["not_applicable"]["engine"] == "partnership"
    assert part["not_applicable"]["reason"] == "not_applicable"
    assert part["not_applicable"]["message"] == "no partnership terms on this deal"
