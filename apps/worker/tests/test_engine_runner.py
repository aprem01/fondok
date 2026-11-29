"""Tests for the engine orchestration service.

The Run Model button in the web app fans out to ``run_all_engines`` /
``run_single_engine``; these tests pin the contract:

* full chain on the Kimpton fixture completes with NOI/IRR in tolerance
* a single-engine call (returns) walks its dependencies and persists
* a synthetic failure in one engine doesn't sink independent engines
* every successful run lands one row in ``engine_outputs``
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.fixtures.kimpton_seed import KIMPTON_FIXTURE_DEAL_ID, kimpton_seed
from tests.fixtures.kimpton_seed import with_year1_rates  # Review I-5: test deals state their Year-1 rates

# Force a per-test SQLite DB BEFORE app modules import so the cached
# Settings/engine pick up the right DSN.
_TMP_DB = Path(tempfile.gettempdir()) / "fondok-tests-engine-runner.db"
if _TMP_DB.exists():
    _TMP_DB.unlink()
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TMP_DB}"


@pytest.fixture(autouse=True)
async def _reset_db() -> None:
    """Recreate the schema before each test."""
    from app.database import get_session_factory
    from app.migrations import run_startup_migrations

    await run_startup_migrations()
    factory = get_session_factory()
    async with factory() as session:
        try:
            await session.execute(text("DELETE FROM engine_outputs"))
            await session.commit()
        except Exception:  # noqa: BLE001
            pass
    yield


@pytest.mark.asyncio
async def test_run_all_engines_kimpton() -> None:
    """Full chain on the Kimpton fixture — every engine completes and
    headline numbers land within tolerance of the seeded UI."""
    from app.database import get_session_factory
    from app.services.engine_runner import ENGINE_NAMES, run_all_engines

    deal_id = KIMPTON_FIXTURE_DEAL_ID
    tenant_id = str(uuid4())
    run_id = str(uuid4())

    factory = get_session_factory()
    async with factory() as session:
        results = await run_all_engines(
            session,
            deal_id=deal_id,
            tenant_id=tenant_id,
            run_id=run_id,
            assumptions=kimpton_seed(),
        )

    assert set(results) == set(ENGINE_NAMES)
    for name, payload in results.items():
        assert payload["status"] == "complete", (
            f"engine {name} did not complete: {payload}"
        )
        assert payload["runtime_ms"] >= 0

    # Y1 NOI from the expense engine should be in the right neighbourhood.
    y1_noi = results["expense"]["outputs"]["years"][0]["noi"]
    assert 3_500_000 <= y1_noi <= 6_500_000, f"Y1 NOI out of band: {y1_noi}"

    # FON-124 — the engine card / run-panel headline reads Year 1 NOI BEFORE
    # the FF&E reserve (``noi_institutional``), the figure every other tab
    # labels "NOI"; never the after-reserve ``noi``.
    y1 = results["expense"]["outputs"]["years"][0]
    assert y1["ffe_reserve"] > 0  # the two figures must actually differ here
    assert results["expense"]["summary"] == f"Y1 NOI ${y1['noi_institutional'] / 1e6:.2f}M"
    assert results["expense"]["summary"] != f"Y1 NOI ${y1['noi'] / 1e6:.2f}M"

    # FON-116 / FON-117 (topline v2, re-checked 2026-11-02 — not loosened
    # silently): the seed fixture carries no documents and, since the growth
    # seeds were retired, no growth. Its rates are held flat for the hold (the
    # "no market forecast" state) while undistributed and fixed costs still
    # grow 3.5% a year, and the exit-year NOI is not grown. That is the point
    # of the fixture now, so the bands describe a flat hotel: levered IRR
    # 8.06% and multiple 1.38x on the 2026-11-02 baseline (they were 10–40% /
    # 1.5–3.5x on the seeded 0.8% / 4.0% / 4.5% growth).
    irr = results["returns"]["outputs"]["levered_irr"]
    assert 0.05 <= irr <= 0.15, f"levered IRR out of band: {irr}"
    em = results["returns"]["outputs"]["equity_multiple"]
    assert 1.2 <= em <= 1.6, f"equity multiple out of band: {em}"
    rev = results["revenue"]["outputs"]
    assert rev["topline_methodology_version"] == 7
    assert {y["occupancy"] for y in rev["years"]} == {0.762}
    assert {y["adr"] for y in rev["years"]} == {385.0}

    # Sensitivity grid is 5x5.
    cells = results["sensitivity"]["outputs"]["cells"]
    assert len(cells) == 25

    # Partnership engine emits both GP/LP IRR.
    lp_irr = results["partnership"]["outputs"]["lp"]["irr"]
    gp_irr = results["partnership"]["outputs"]["gp"]["irr"]
    assert lp_irr > 0
    assert gp_irr > 0


@pytest.mark.asyncio
async def test_run_single_engine_returns() -> None:
    """``run_single_engine('returns', ..., assumptions=kimpton_seed())`` walks its deps and lands
    a complete output row."""
    from app.database import get_session_factory
    from app.services.engine_runner import run_single_engine

    deal_id = KIMPTON_FIXTURE_DEAL_ID
    tenant_id = str(uuid4())

    factory = get_session_factory()
    async with factory() as session:
        result = await run_single_engine(
            session,
            deal_id=deal_id,
            tenant_id=tenant_id,
            engine_name="returns",
            assumptions=kimpton_seed(),
        )

    assert result["status"] == "complete"
    out = result["outputs"]
    for key in (
        "levered_irr", "unlevered_irr", "equity_multiple",
        "year_one_coc", "gross_sale_price", "selling_costs",
        "net_proceeds", "hold_years", "cash_flows",
    ):
        assert key in out, f"missing key {key!r} in returns output"
    assert out["hold_years"] == 5
    assert "IRR" in result["summary"]


@pytest.mark.asyncio
async def test_engine_failure_doesnt_block_independent_engines() -> None:
    """A bad ``ltv`` override blows up ``capital`` (which validates >=0
    <=1). Independent engines (revenue, fb, expense) should still run.

    revenue/fb/expense don't depend on capital — they should land
    'complete'. debt/returns/sensitivity/partnership all depend on
    capital (directly or transitively) and should land 'failed' with a
    skipped-upstream error.
    """
    from app.database import get_session_factory
    from app.services.engine_runner import run_all_engines

    deal_id = KIMPTON_FIXTURE_DEAL_ID
    tenant_id = str(uuid4())
    run_id = str(uuid4())

    factory = get_session_factory()
    async with factory() as session:
        results = await run_all_engines(
            session,
            deal_id=deal_id,
            tenant_id=tenant_id,
            run_id=run_id,
            overrides={"ltv": 1.5},  # invalid: ltv must be <= 1.0,
            assumptions=kimpton_seed(),
        )

    assert results["capital"]["status"] == "failed"
    # Independent engines unaffected.
    assert results["revenue"]["status"] == "complete"
    assert results["fb"]["status"] == "complete"
    assert results["expense"]["status"] == "complete"
    # Downstream of capital — every one should be skipped/failed.
    for downstream in ("debt", "returns", "sensitivity", "partnership"):
        assert results[downstream]["status"] == "failed", (
            f"expected {downstream} to be failed when capital fails, "
            f"got {results[downstream]['status']}"
        )


@pytest.mark.asyncio
async def test_an_exception_mid_chain_still_lands_a_terminal_row_for_every_engine(monkeypatch) -> None:
    """Review 2026-11-27 — an exception ESCAPING the chain (not an engine's own
    error, which ``run_single_engine`` catches) used to leave the engines after
    it with no row at all: the web polled until its 60 s timeout. Now every
    scheduled engine without a row lands ``failed`` with "run aborted before
    this engine (<Type>); the failure has been logged", the exception still
    propagates, and the run is terminal (no ``running`` row, one row per
    engine). Here the raise happens BEFORE expense's own row exists, so
    expense too is "before this engine"."""
    from app.database import get_session_factory
    from app.services import engine_runner
    from app.services.engine_runner import ENGINE_NAMES, get_run_status, run_all_engines

    real = engine_runner.run_single_engine

    async def boom_on_expense(session, **kw):
        if kw["engine_name"] == "expense":
            raise RuntimeError("database went away")
        return await real(session, **kw)

    monkeypatch.setattr(engine_runner, "run_single_engine", boom_on_expense)

    deal_id = KIMPTON_FIXTURE_DEAL_ID
    tenant_id = str(uuid4())
    run_id = str(uuid4())
    seen: dict[str, str] = {}

    factory = get_session_factory()
    async with factory() as session:
        with pytest.raises(RuntimeError, match="database went away"):
            await run_all_engines(
                session, deal_id=deal_id, tenant_id=tenant_id, run_id=run_id,
                assumptions=kimpton_seed(),
                on_complete=lambda name, result: seen.__setitem__(name, result["status"]),
            )
        rows = await get_run_status(session, deal_id=deal_id, run_id=run_id, tenant_id=tenant_id)

    by_engine = {r["engine"]: r for r in rows}
    assert sorted(by_engine) == sorted(ENGINE_NAMES), "one row per scheduled engine"
    assert len(rows) == len(ENGINE_NAMES), "no duplicate rows"
    assert by_engine["revenue"]["status"] == "complete"
    assert by_engine["fb"]["status"] == "complete"
    for name in ("expense", "capital", "debt", "returns", "sensitivity", "partnership", "cash_flow"):
        row = by_engine[name]
        assert row["status"] == "failed", (name, row["status"])
        assert row["error"] == (
            "run aborted before this engine (RuntimeError); the failure has been logged"
        ), name
        assert "database went away" not in row["error"], "raw exception text must not reach the row"
        assert row["failure"]["reason"] == "engine_error"
        assert row["failure"]["exception_type"] == "RuntimeError"
        assert row["completed_at"] is not None
    assert not any(r["status"] == "running" for r in rows), "the run is terminal"
    # The on_complete hook saw every engine reach a terminal state too.
    assert sorted(seen) == sorted(ENGINE_NAMES)
    assert {seen[n] for n in ("expense", "cash_flow")} == {"failed"}


@pytest.mark.asyncio
async def test_the_engine_that_raised_gets_its_own_aborted_message(monkeypatch) -> None:
    """Review 2026-11-27 (nit 3b) — when the chain dies AFTER an engine's
    ``running`` row exists (here: persisting expense's completed output
    raises), that row is failed with "run aborted while this engine was
    running (<Type>)…", and only the engines after it read "before this
    engine". Type only, never the exception text."""
    from app.database import get_session_factory
    from app.engines.expense import ExpenseEngineOutput
    from app.services import engine_runner
    from app.services.engine_runner import ENGINE_NAMES, get_run_status, run_all_engines

    real_complete = engine_runner._persist_complete

    async def boom_persisting_expense(session, **kw):
        if isinstance(kw.get("output"), ExpenseEngineOutput):
            raise RuntimeError("database went away: host=db.internal")
        return await real_complete(session, **kw)

    monkeypatch.setattr(engine_runner, "_persist_complete", boom_persisting_expense)

    deal_id = KIMPTON_FIXTURE_DEAL_ID
    tenant_id = str(uuid4())
    run_id = str(uuid4())
    factory = get_session_factory()
    async with factory() as session:
        with pytest.raises(RuntimeError, match="database went away"):
            await run_all_engines(
                session, deal_id=deal_id, tenant_id=tenant_id, run_id=run_id, assumptions=kimpton_seed(),
            )
        rows = await get_run_status(session, deal_id=deal_id, run_id=run_id, tenant_id=tenant_id)

    by_engine = {r["engine"]: r for r in rows}
    assert sorted(by_engine) == sorted(ENGINE_NAMES) and len(rows) == len(ENGINE_NAMES)
    assert by_engine["revenue"]["status"] == "complete"
    expense = by_engine["expense"]
    assert expense["status"] == "failed"
    assert expense["error"] == (
        "run aborted while this engine was running (RuntimeError); the failure has been logged"
    )
    for name in ("capital", "debt", "returns", "sensitivity", "partnership", "cash_flow"):
        assert by_engine[name]["status"] == "failed", name
        assert by_engine[name]["error"] == (
            "run aborted before this engine (RuntimeError); the failure has been logged"
        ), name
    blob = "\n".join(str(r["error"]) for r in rows)
    assert "db.internal" not in blob and "database went away" not in blob
    assert not any(r["status"] == "running" for r in rows), "the run is terminal"


@pytest.mark.asyncio
async def test_one_failed_abort_row_does_not_stop_the_later_engines_getting_rows(monkeypatch) -> None:
    """Review 2026-11-27 (nit 3a) — the first abort-row INSERT raises once.
    The failure is logged, the session is rolled back (on Postgres the failed
    statement aborted the transaction; nothing else could be written until
    then), and every LATER engine still lands its ``failed`` row. The engine
    whose own row write failed is the one gap — the original exception is
    still what propagates."""
    from app.database import get_session_factory
    from app.services import engine_runner
    from app.services.engine_runner import ENGINE_NAMES, get_run_status, run_all_engines

    real_single = engine_runner.run_single_engine
    real_failure_row = engine_runner._persist_failure_row
    events: list[str] = []

    async def boom_on_expense(session, **kw):
        if kw["engine_name"] == "expense":
            raise RuntimeError("database went away")
        return await real_single(session, **kw)

    async def failure_row_raises_once(session, **kw):
        if not any(e.startswith("persist-failed:") for e in events):
            events.append(f"persist-failed:{kw['failure'].engine}")
            raise RuntimeError("INSERT failed: current transaction is aborted")
        events.append(f"persisted:{kw['failure'].engine}")
        return await real_failure_row(session, **kw)

    monkeypatch.setattr(engine_runner, "run_single_engine", boom_on_expense)
    monkeypatch.setattr(engine_runner, "_persist_failure_row", failure_row_raises_once)

    deal_id = KIMPTON_FIXTURE_DEAL_ID
    tenant_id = str(uuid4())
    run_id = str(uuid4())
    factory = get_session_factory()
    async with factory() as session:
        real_rollback = session.rollback

        async def counting_rollback():
            events.append("rollback")
            await real_rollback()

        session.rollback = counting_rollback  # type: ignore[method-assign]
        with pytest.raises(RuntimeError, match="database went away"):
            await run_all_engines(
                session, deal_id=deal_id, tenant_id=tenant_id, run_id=run_id, assumptions=kimpton_seed(),
            )
        rows = await get_run_status(session, deal_id=deal_id, run_id=run_id, tenant_id=tenant_id)

    # expense's own abort row was the one that failed to write…
    assert events[events.index("persist-failed:expense") + 1] == "rollback", events
    by_engine = {r["engine"]: r for r in rows}
    assert "expense" not in by_engine
    # …and every engine after it still has a terminal row.
    for name in ("capital", "debt", "returns", "sensitivity", "partnership", "cash_flow"):
        assert by_engine[name]["status"] == "failed", (name, events)
        assert by_engine[name]["error"] == (
            "run aborted before this engine (RuntimeError); the failure has been logged"
        )
    assert sorted(by_engine) == sorted(n for n in ENGINE_NAMES if n != "expense")
    assert not any(r["status"] == "running" for r in rows)


@pytest.mark.asyncio
async def test_run_persists_to_db() -> None:
    """run_all → engine_outputs has one row per engine (9 incl. cash_flow),
    all 'complete', for the run."""
    from app.database import get_session_factory
    from app.services.engine_runner import (
        ENGINE_NAMES,
        _coerce_uuid,
        get_run_status,
        run_all_engines,
    )

    deal_id = KIMPTON_FIXTURE_DEAL_ID
    tenant_id = str(uuid4())
    run_id = str(uuid4())

    factory = get_session_factory()
    async with factory() as session:
        await run_all_engines(
            session,
            deal_id=deal_id,
            tenant_id=tenant_id,
            run_id=run_id,
            assumptions=kimpton_seed(),
        )

        rows = await get_run_status(
            session, deal_id=deal_id, run_id=run_id, tenant_id=tenant_id
        )

        # Direct count to confirm one row per engine, no dupes.
        # Producer coerces deal_id via _coerce_uuid before persisting,
        # so the raw query parameter must be coerced the same way.
        deal_id_db = str(_coerce_uuid(deal_id))
        count_row = (
            await session.execute(
                text(
                    "SELECT COUNT(*) AS n FROM engine_outputs "
                    "WHERE deal_id = :deal AND run_id = :run"
                ),
                {"deal": deal_id_db, "run": run_id},
            )
        ).first()
        assert count_row is not None
        assert int(count_row._mapping["n"]) == len(ENGINE_NAMES)

    assert len(rows) == len(ENGINE_NAMES)
    seen_engines = {r["engine"] for r in rows}
    assert seen_engines == set(ENGINE_NAMES)
    for r in rows:
        assert r["status"] == "complete", f"row not complete: {r}"
        assert r["outputs"] is not None
        assert r["completed_at"] is not None


@pytest.mark.asyncio
async def test_get_latest_outputs_returns_per_engine_map() -> None:
    """``GET /deals/{id}/engines`` shape — one entry per engine name."""
    from app.database import get_session_factory
    from app.services.engine_runner import (
        ENGINE_NAMES,
        get_latest_outputs,
        run_all_engines,
    )

    deal_id = KIMPTON_FIXTURE_DEAL_ID
    tenant_id = str(uuid4())
    run_id = str(uuid4())

    factory = get_session_factory()
    async with factory() as session:
        await run_all_engines(
            session,
            deal_id=deal_id,
            tenant_id=tenant_id,
            run_id=run_id,
            assumptions=kimpton_seed(),
        )
        outputs = await get_latest_outputs(
            session, deal_id=deal_id, tenant_id=tenant_id
        )

    assert set(outputs) == set(ENGINE_NAMES)
    for name, row in outputs.items():
        assert row["status"] == "complete"
        assert row["engine"] == name


@pytest.mark.asyncio
async def test_canonical_run_survives_single_engine_rerun() -> None:
    """FON-73 — the deal-wide read stays pinned to ONE run.

    A lone single-engine re-run stamps a fresh ``run_id`` on its own row
    (and its dependency rows), so ``get_latest_outputs`` — the old
    latest-row-per-engine read — mixes run_ids (returns from run B,
    sensitivity still from run A). That silent de-sync is the FON-54/69
    root cause. ``get_canonical_run_id`` must ignore the partial re-run
    and keep the full chain, and the run-scoped read must return one
    internally-consistent run.
    """
    from app.database import get_session_factory
    from app.services.engine_runner import (
        ENGINE_NAMES,
        get_canonical_run_id,
        get_latest_outputs,
        get_run_status,
        run_all_engines,
        run_single_engine,
    )

    deal_id = KIMPTON_FIXTURE_DEAL_ID
    tenant_id = str(uuid4())
    run_a = str(uuid4())
    run_b = str(uuid4())

    factory = get_session_factory()
    async with factory() as session:
        # Full chain — the canonical base-case run (all 8 engines).
        await run_all_engines(
            session, deal_id=deal_id, tenant_id=tenant_id, run_id=run_a,
            assumptions=kimpton_seed(),
        )
        # Later single-engine re-run of returns. It walks its deps, so it
        # persists revenue/fb/expense/capital/debt/returns under run_b —
        # 6 engines, NOT the full 8 (no sensitivity/partnership).
        await run_single_engine(
            session,
            deal_id=deal_id,
            tenant_id=tenant_id,
            engine_name="returns",
            run_id=run_b,
            assumptions=kimpton_seed(),
        )

        canonical = await get_canonical_run_id(
            session, deal_id=deal_id, tenant_id=tenant_id
        )
        assert canonical == run_a, "partial single-engine re-run hijacked canonical"

        # OLD behavior drifts: latest-per-engine straddles two runs.
        latest = await get_latest_outputs(
            session, deal_id=deal_id, tenant_id=tenant_id
        )
        assert latest["returns"]["run_id"] == run_b
        assert latest["sensitivity"]["run_id"] == run_a  # de-synced mix

        # NEW behavior: run-scoped read is one internally-consistent run.
        run_rows = await get_run_status(
            session, deal_id=deal_id, run_id=canonical, tenant_id=tenant_id
        )
        scoped = {r["engine"]: r for r in run_rows if r["engine"] in ENGINE_NAMES}
        assert set(scoped) == set(ENGINE_NAMES)
        assert {r["run_id"] for r in scoped.values()} == {run_a}


@pytest.mark.asyncio
async def test_canonical_run_none_without_full_chain() -> None:
    """FON-73 — no complete chain → None → caller falls back to latest."""
    from app.database import get_session_factory
    from app.services.engine_runner import (
        get_canonical_run_id,
        get_latest_outputs,
        run_single_engine,
    )

    deal_id = KIMPTON_FIXTURE_DEAL_ID
    tenant_id = str(uuid4())

    factory = get_session_factory()
    async with factory() as session:
        # Only revenue ever ran (no deps) — never a full chain.
        await run_single_engine(
            session,
            deal_id=deal_id,
            tenant_id=tenant_id,
            engine_name="revenue",
            run_id=str(uuid4()),
            assumptions=kimpton_seed(),
        )
        canonical = await get_canonical_run_id(
            session, deal_id=deal_id, tenant_id=tenant_id
        )
        assert canonical is None

        # Fallback still surfaces the partial output (no 404 / empty page).
        latest = await get_latest_outputs(
            session, deal_id=deal_id, tenant_id=tenant_id
        )
        assert "revenue" in latest


@pytest.mark.asyncio
async def test_canonical_run_excludes_non_base_scenario() -> None:
    """FON-73 — a non-base scenario's full run must not become canonical.

    Scenario runs share ``run_all_engines`` and write all-8-engine rows to
    ``engine_outputs`` with a fresh run_id, but carry scenario overrides.
    Even when a non-base scenario run is the MOST recent full chain, the
    deal-wide read must skip it (via ``scenarios.last_run_id``) and keep
    the base run.
    """
    from app.database import get_session_factory
    from app.services.engine_runner import (
        _coerce_uuid,
        get_canonical_run_id,
        run_all_engines,
    )

    deal_id = KIMPTON_FIXTURE_DEAL_ID
    tenant_id = str(uuid4())
    base_run = str(uuid4())
    scenario_run = str(uuid4())
    scenario_id = str(uuid4())

    factory = get_session_factory()
    async with factory() as session:
        # Base-case full chain first ...
        await run_all_engines(
            session, deal_id=deal_id, tenant_id=tenant_id, run_id=base_run,
            assumptions=kimpton_seed(),
        )
        # ... then a LATER non-base scenario full chain (would otherwise win
        # on recency).
        await run_all_engines(
            session, deal_id=deal_id, tenant_id=tenant_id, run_id=scenario_run,
            assumptions=kimpton_seed(),
        )
        # Record the scenario row pointing at its run (as run_scenario does).
        await session.execute(
            text(
                "INSERT INTO scenarios (id, deal_id, tenant_id, name, "
                "is_base, overrides, last_run_id) VALUES "
                "(:id, :deal, :tenant, :name, :is_base, :ov, :run)"
            ),
            {
                "id": scenario_id,
                "deal": str(_coerce_uuid(deal_id)),
                "tenant": tenant_id,
                "name": f"downside-{scenario_id[:8]}",
                "is_base": False,
                "ov": "[]",
                "run": scenario_run,
            },
        )
        await session.commit()

        canonical = await get_canonical_run_id(
            session, deal_id=deal_id, tenant_id=tenant_id
        )
        assert canonical == base_run, (
            "non-base scenario run must be excluded from canonical"
        )


@pytest.mark.asyncio
async def test_run_scoped_outputs_canonical_and_fallback() -> None:
    """FON-73 — ``get_run_scoped_outputs`` is the shared deal-wide read.

    Every deal-wide surface (the /engines list, IC Memo context,
    provenance, timeline) routes through it. It must return the canonical
    run's snapshot — all one run_id — after a desyncing single-engine
    re-run, and fall back to latest-per-engine only when no full chain
    exists.
    """
    from app.database import get_session_factory
    from app.services.engine_runner import (
        ENGINE_NAMES,
        get_run_scoped_outputs,
        run_all_engines,
        run_single_engine,
    )

    deal_id = KIMPTON_FIXTURE_DEAL_ID
    factory = get_session_factory()

    # Canonical path — full chain, then a desyncing single-engine re-run.
    tenant_a = str(uuid4())
    run_a = str(uuid4())
    async with factory() as session:
        await run_all_engines(
            session, deal_id=deal_id, tenant_id=tenant_a, run_id=run_a,
            assumptions=kimpton_seed(),
        )
        await run_single_engine(
            session,
            deal_id=deal_id,
            tenant_id=tenant_a,
            engine_name="returns",
            run_id=str(uuid4()),
            assumptions=kimpton_seed(),
        )
        scoped = await get_run_scoped_outputs(
            session, deal_id=deal_id, tenant_id=tenant_a
        )
    assert set(scoped) == set(ENGINE_NAMES)
    assert {v["run_id"] for v in scoped.values()} == {run_a}

    # Fallback path — only a single engine ever ran (no full chain).
    tenant_b = str(uuid4())
    async with factory() as session:
        await run_single_engine(
            session,
            deal_id=deal_id,
            tenant_id=tenant_b,
            engine_name="revenue",
            run_id=str(uuid4()),
            assumptions=kimpton_seed(),
        )
        scoped = await get_run_scoped_outputs(
            session, deal_id=deal_id, tenant_id=tenant_b
        )
    assert "revenue" in scoped
    assert set(scoped) <= set(ENGINE_NAMES)


async def _insert_engine_row(
    session,
    *,
    deal_id: str,
    tenant_id: str,
    run_id: str,
    engine_name: str,
    started_at: str,
) -> None:
    """Insert a minimal complete engine_outputs row (canonical-gating tests)."""
    from uuid import uuid4 as _uuid4

    from app.services.engine_runner import _coerce_uuid

    await session.execute(
        text(
            """
            INSERT INTO engine_outputs (
                id, deal_id, tenant_id, run_id, engine_name,
                status, inputs, outputs, error,
                started_at, completed_at, runtime_ms
            ) VALUES (
                :id, :deal, :tenant, :run, :engine,
                'complete', NULL, '{}', NULL,
                :started_at, :started_at, 1
            )
            """
        ),
        {
            "id": str(_uuid4()),
            "deal": str(_coerce_uuid(deal_id)),
            "tenant": tenant_id,
            "run": run_id,
            "engine": engine_name,
            "started_at": started_at,
        },
    )


@pytest.mark.asyncio
async def test_canonical_gates_on_base_engines_not_cashflow() -> None:
    """Move 2 — canonical gating counts the 8 BASE engines, ignoring cash_flow.

    * An existing 8-base-engine run (no cash_flow row — the pre-Move-2 shape)
      stays canonical with NO backfill.
    * A later LONE cash_flow re-run (1 row, not a base engine) can't hijack
      canonical — it has zero base engines (0 < 8).
    """
    from app.database import get_session_factory
    from app.services.engine_runner import CANONICAL_ENGINES, get_canonical_run_id

    deal_id = KIMPTON_FIXTURE_DEAL_ID
    tenant_id = str(uuid4())
    run_base = str(uuid4())
    run_cf = str(uuid4())

    factory = get_session_factory()
    async with factory() as session:
        # A full 8-base-engine run, no cash_flow row (legacy shape).
        for i, name in enumerate(CANONICAL_ENGINES):
            await _insert_engine_row(
                session, deal_id=deal_id, tenant_id=tenant_id, run_id=run_base,
                engine_name=name, started_at=f"2026-01-01T00:00:{i:02d}",
            )
        await session.commit()

        canonical = await get_canonical_run_id(
            session, deal_id=deal_id, tenant_id=tenant_id
        )
        assert canonical == run_base, "8-base-engine run must stay canonical"

        # A LATER lone cash_flow re-run — newest started_at, single row.
        await _insert_engine_row(
            session, deal_id=deal_id, tenant_id=tenant_id, run_id=run_cf,
            engine_name="cash_flow", started_at="2026-01-01T01:00:00",
        )
        await session.commit()

        canonical = await get_canonical_run_id(
            session, deal_id=deal_id, tenant_id=tenant_id
        )
        assert canonical == run_base, (
            "a lone cash_flow re-run must not become canonical"
        )


@pytest.mark.asyncio
async def test_nine_engine_run_is_canonical() -> None:
    """Move 2 — a real full chain (9 engines incl. cash_flow) is canonical, and
    the cash_flow row is present, complete, and served by the run-scoped read."""
    from app.database import get_session_factory
    from app.services.engine_runner import (
        ENGINE_NAMES,
        get_canonical_run_id,
        get_run_scoped_outputs,
        run_all_engines,
    )

    deal_id = KIMPTON_FIXTURE_DEAL_ID
    tenant_id = str(uuid4())
    run_id = str(uuid4())

    factory = get_session_factory()
    async with factory() as session:
        results = await run_all_engines(
            session, deal_id=deal_id, tenant_id=tenant_id, run_id=run_id,
            assumptions=kimpton_seed(),
        )
        assert "cash_flow" in results
        assert results["cash_flow"]["status"] == "complete"

        canonical = await get_canonical_run_id(
            session, deal_id=deal_id, tenant_id=tenant_id
        )
        assert canonical == run_id, "9-engine full chain must be canonical"

        scoped = await get_run_scoped_outputs(
            session, deal_id=deal_id, tenant_id=tenant_id
        )
        assert set(scoped) == set(ENGINE_NAMES)
        assert "cash_flow" in scoped
        assert {v["run_id"] for v in scoped.values()} == {run_id}


@pytest.mark.asyncio
async def test_unknown_engine_raises() -> None:
    """``run_single_engine`` rejects unknown engine names cleanly."""
    from app.database import get_session_factory
    from app.services.engine_runner import run_single_engine

    factory = get_session_factory()
    async with factory() as session:
        with pytest.raises(ValueError, match="unknown engine"):
            await run_single_engine(
                session,
                deal_id=KIMPTON_FIXTURE_DEAL_ID,
                tenant_id=str(uuid4()),
                engine_name="nope",
                assumptions=kimpton_seed(),
            )


# ─────────────── FON-44 (D2) — no universal soft-cost / contingency seed ───────────────
#
# Sam: "S&U separately includes Soft Costs = $528K, Contingency = $528K…
# expected Total Uses would be $43.6589M rather than the displayed $44.7149M."
# ``_default_assumptions()`` seeded 528K/528K on EVERY deal (a demo-fixture
# leftover); the capital engine emitted them as two extra uses and the returns
# basis carried them. The seed is now 0/0 (the demo export's own fixture in
# ``tests/fixtures/kimpton_export_payload.py`` is untouched); ``working_capital`` stays at 500K.


def test_kimpton_seed_carries_no_universal_soft_costs_or_contingency() -> None:
    from app.services.engine_runner import _default_assumptions

    seed = _default_assumptions()
    assert seed["soft_costs"] == 0.0
    assert seed["contingency"] == 0.0
    # Sam accepted working capital in her expected total — it stays.
    assert seed["working_capital"] == 500_000


@pytest.mark.asyncio
async def test_default_run_emits_no_soft_cost_or_contingency_uses() -> None:
    """A pure-seed run (non-UUID demo id → Kimpton defaults only) lists no
    Soft Costs / Contingency use lines and its total uses reconcile to the
    remaining lines exactly."""
    from app.database import get_session_factory
    from app.services.engine_runner import run_all_engines

    factory = get_session_factory()
    async with factory() as session:
        results = await run_all_engines(
            session,
            deal_id=KIMPTON_FIXTURE_DEAL_ID,
            tenant_id=str(uuid4()),
            run_id=str(uuid4()),
            assumptions=kimpton_seed(),
        )

    cap = results["capital"]["outputs"]
    labels = [u["label"] for u in cap["uses"]]
    assert "Soft Costs" not in labels
    assert "Contingency" not in labels
    line_total = sum(u["amount"] for u in cap["uses"] if u["label"] != "Total Uses")
    assert cap["total_capital"] == pytest.approx(line_total)
    # Kimpton seed: 36.4M + 2% closing + 5.28M reno + 500K WC + 1.5% loan fee
    # on the 65% LTV senior — no 528K/528K pair.
    expected = 36_400_000 * 1.02 + 5_280_000 + 500_000 + (36_400_000 * 0.65) * 0.015
    assert cap["total_capital"] == pytest.approx(expected)
    assert cap["total_capital"] == pytest.approx(43_262_900.0)


# ── FON-63 / FON-65 — shadow-override suppression ──────────────────────
# Sam, 2026-09-11: "clicking Save still causes Fondok to treat the value as an
# analyst Override, even though the value itself was unchanged… simply opening a
# field to inspect it should never change the model's data lineage."


def test_is_shadow_override_compares_numbers_strings_and_nulls() -> None:
    """The comparison the override loop and the audit trail share."""
    from app.services.engine_runner import _is_shadow_override

    # Same number, however it is spelled.
    assert _is_shadow_override(0.07, 0.07)
    assert _is_shadow_override(0.07, 0.07 + 1e-12)
    assert _is_shadow_override(23_660_000, 23_660_000.0)
    assert _is_shadow_override("0.07", 0.07)
    # A real change — including one just outside the tolerance floor.
    assert not _is_shadow_override(0.07, 0.075)
    assert not _is_shadow_override(0.07, 0.0701)
    assert not _is_shadow_override(23_660_000, 23_660_001)
    # Strings compare after strip; None on one side alone is a real change.
    assert _is_shadow_override("fixed", " fixed ")
    assert not _is_shadow_override("fixed", "floating")
    assert not _is_shadow_override(None, 0.07)
    assert not _is_shadow_override(0.07, None)
    assert _is_shadow_override(None, None)


@pytest.mark.asyncio
async def test_override_equal_to_its_source_keeps_the_underlying_badge() -> None:
    """An override whose value equals the resolved base leaves
    ``assumption_sources`` on the underlying source AND still feeds the engine.

    This is the whole shape of the fix: NON-destructive. ``field_overrides`` is
    untouched, ``base[path]`` still carries the value (so every engine output is
    byte-identical), only the provenance label stops claiming the analyst
    changed something. A neighbouring key that DID change still badges as an
    analyst override — the guard must not over-suppress.
    """
    import json
    from datetime import UTC, datetime

    from app.database import get_session_factory
    from app.services.engine_runner import (
        SOURCE_ANALYST_OVERRIDE,
        _default_assumptions,
        _load_engine_inputs,
    )

    seed = _default_assumptions()
    unchanged = seed["exit_cap_rate"]          # re-saved exactly as it was
    changed = seed["hold_years"] + 2           # a real edit

    deal_id = str(uuid4())
    tenant_id = str(uuid4())
    factory = get_session_factory()
    async with factory() as session:
        await session.execute(
            text(
                """
                INSERT INTO deals (id, tenant_id, name, status, keys, purchase_price, field_overrides,
                                   created_at, updated_at)
                VALUES (:id, :tenant, :name, 'Draft', 132, 36400000, :overrides, :now, :now)
                """
            ),
            {
                "id": deal_id,
                "tenant": tenant_id,
                "name": "Shadow Override Hotel",
                "overrides": json.dumps(
                    {
                        "exit_cap_rate": {
                            "value": unchanged,
                            "note": "Opened the field to look at it",
                        },
                        "hold_years": changed,
                    }
                ),
                "now": datetime.now(UTC),
            },
        )
        await session.commit()
        base = await _load_engine_inputs(session, deal_id, tenant_id=tenant_id)

    sources = base["__sources__"]
    # The shadow override is still APPLIED — the engine reads the same number.
    assert base["exit_cap_rate"] == unchanged
    # …but it no longer claims to be an analyst override.
    assert sources.get("exit_cap_rate") != SOURCE_ANALYST_OVERRIDE
    # The genuinely changed key is untouched by the guard.
    assert base["hold_years"] == changed
    assert sources["hold_years"] == SOURCE_ANALYST_OVERRIDE


# ── FON-63 — the senior origination fee has ONE owner: the Debt tab ────
# Sam, 2026-09-11 (FON-63): "Overview Sources & Uses shows Senior Loan Fee =
# $354,900 … However Debt Overview shows Origination Fee = 0.00% / $0 … These
# should reconcile to a single authoritative Debt assumption." The runner now
# seeds the senior tranche from the deal's ``loan_costs_pct`` and reads the
# RESOLVED tranche fee back into the capital engine.


async def _deal_with_overrides(session, overrides: dict) -> tuple[str, str]:
    """Insert a deal carrying ``overrides`` in ``field_overrides``."""
    import json
    from datetime import UTC, datetime

    deal_id, tenant_id = str(uuid4()), str(uuid4())
    await session.execute(
        text(
            """
            INSERT INTO deals (id, tenant_id, name, status, keys, purchase_price, field_overrides,
                               created_at, updated_at)
            VALUES (:id, :tenant, :name, 'Draft', 132, 36400000, :ov, :now, :now)
            """
        ),
        {
            "id": deal_id, "tenant": tenant_id, "name": "Wave 2b Hotel",
            "ov": json.dumps(with_year1_rates(overrides)), "now": datetime.now(UTC),
        },
    )
    await session.commit()
    return deal_id, tenant_id


def test_resolved_senior_origination_fee_prefers_the_tranche_edit() -> None:
    """Seed from ``loan_costs_pct``; an analyst edit on Debt wins. Both the int
    and the string tranche key are accepted (JSONB round-trips either way)."""
    from app.services.engine_runner import _resolved_senior_origination_fee_pct

    assert _resolved_senior_origination_fee_pct({"loan_costs_pct": 0.015}) == 1.50
    assert _resolved_senior_origination_fee_pct(
        {"loan_costs_pct": 0.015,
         "debt_stack_overrides": {"tranches": {0: {"upfront_fee_pct": 0.0}}}}
    ) == 0.0
    assert _resolved_senior_origination_fee_pct(
        {"loan_costs_pct": 0.015,
         "debt_stack_overrides": {"tranches": {"0": {"upfront_fee_pct": 2.25}}}}
    ) == 2.25
    # A junior tranche's fee is NOT the senior's.
    assert _resolved_senior_origination_fee_pct(
        {"loan_costs_pct": 0.015,
         "debt_stack_overrides": {"tranches": {1: {"upfront_fee_pct": 3.0}}}}
    ) == 1.50


@pytest.mark.asyncio
async def test_default_senior_tranche_carries_the_deals_loan_costs_pct() -> None:
    """Debt renders 1.50% / $354,900 on a $23,660,000 senior — not 0.00% / $0."""
    from app.database import get_session_factory
    from app.services.engine_runner import run_all_engines

    factory = get_session_factory()
    async with factory() as session:
        results = await run_all_engines(
            session, deal_id=KIMPTON_FIXTURE_DEAL_ID,
            tenant_id=str(uuid4()), run_id=str(uuid4()),
            assumptions=kimpton_seed(),
        )
    debt = results["debt"]["outputs"]
    assert debt["loan_amount"] == pytest.approx(23_660_000)
    assert debt["origination_fee_pct"] == pytest.approx(1.50)
    assert debt["origination_fee_usd"] == pytest.approx(354_900)
    # Same number, one owner: the S&U line equals the Debt tab fee.
    cap = results["capital"]["outputs"]
    assert cap["senior_loan_fee_usd"] == pytest.approx(debt["origination_fee_usd"])
    labels = [u["label"] for u in cap["uses"]]
    assert "Senior Loan Origination Fee" in labels
    assert "Senior Loan Fee" not in labels


@pytest.mark.asyncio
async def test_kimpton_su_still_foots_to_43_658_900_with_the_tranche_fee() -> None:
    """THE byte-identity pin (FON-44 / FON-67). Sam MVP Test 2 is the Kimpton
    seed with a 10% renovation contingency; her reconciled Total Uses is
    $43,658,900 and required equity $19,998,900. Surfacing the fee on Debt must
    not move either — a default flip to 0% would drop them to $43,304,000 /
    $19,644,000 and invalidate both reconciliations."""
    from app.database import get_session_factory
    from app.services.engine_runner import run_all_engines

    factory = get_session_factory()
    async with factory() as session:
        deal_id, tenant_id = await _deal_with_overrides(
            session, {"renovation_contingency_pct": 0.10}
        )
        results = await run_all_engines(
            session, deal_id=deal_id, tenant_id=tenant_id, run_id=str(uuid4())
        )
    cap = results["capital"]["outputs"]
    assert cap["total_capital"] == pytest.approx(43_658_900)
    assert cap["equity_amount"] == pytest.approx(19_998_900)
    assert cap["senior_loan_fee_usd"] == pytest.approx(354_900)
    assert results["debt"]["outputs"]["origination_fee_pct"] == pytest.approx(1.50)
    line_total = sum(u["amount"] for u in cap["uses"] if u["label"] != "Total Uses")
    assert line_total == pytest.approx(43_658_900)


@pytest.mark.asyncio
async def test_upfront_fee_pct_on_tranche_0_drives_capital_senior_loan_fee_usd() -> None:
    """The new wire: editing the Debt origination fee moves Sources & Uses,
    Total Uses, required equity and LTC — one authoritative number."""
    from app.database import get_session_factory
    from app.services.engine_runner import run_all_engines

    factory = get_session_factory()
    async with factory() as session:
        base_id, base_tenant = await _deal_with_overrides(session, {})
        base = await run_all_engines(
            session, deal_id=base_id, tenant_id=base_tenant, run_id=str(uuid4())
        )
        zero_id, zero_tenant = await _deal_with_overrides(
            session, {"debt_stack.tranches.0.upfront_fee_pct": 0.0}
        )
        zero = await run_all_engines(
            session, deal_id=zero_id, tenant_id=zero_tenant, run_id=str(uuid4())
        )
        two_id, two_tenant = await _deal_with_overrides(
            session, {"debt_stack.tranches.0.upfront_fee_pct": 2.0}
        )
        two = await run_all_engines(
            session, deal_id=two_id, tenant_id=two_tenant, run_id=str(uuid4())
        )

    b, z, t = base["capital"]["outputs"], zero["capital"]["outputs"], two["capital"]["outputs"]
    assert b["senior_loan_fee_usd"] == pytest.approx(354_900)
    # 0% removes the line and drops Total Uses by exactly the prior fee.
    assert z["senior_loan_fee_usd"] == 0.0
    assert "Senior Loan Origination Fee" not in [u["label"] for u in z["uses"]]
    assert z["total_capital"] == pytest.approx(b["total_capital"] - 354_900)
    assert z["equity_amount"] == pytest.approx(b["equity_amount"] - 354_900)
    assert z["ltc"] > b["ltc"]  # same loan over a smaller basis
    assert zero["debt"]["outputs"]["origination_fee_pct"] == pytest.approx(0.0)
    # 2.00% on the $23,660,000 senior = $473,200.
    assert t["senior_loan_fee_usd"] == pytest.approx(473_200)
    assert two["debt"]["outputs"]["origination_fee_usd"] == pytest.approx(473_200)


# ── FON-68 / FON-69 — the senior principal and the LTV lever ──────────


@pytest.mark.asyncio
async def test_principal_usd_mirrors_into_senior_loan_amount() -> None:
    """A pinned senior principal sizes BOTH engines. Without the mirror the
    capital engine kept sizing from ltv × purchase price while the debt engine
    was hard-pinned to the stored principal."""
    from app.database import get_session_factory
    from app.services.engine_runner import _load_engine_inputs, run_all_engines

    factory = get_session_factory()
    async with factory() as session:
        deal_id, tenant_id = await _deal_with_overrides(
            session, {"debt_stack.tranches.0.principal_usd": 20_000_000}
        )
        base = await _load_engine_inputs(session, deal_id, tenant_id=tenant_id)
        assert base["senior_loan_amount"] == pytest.approx(20_000_000)
        results = await run_all_engines(
            session, deal_id=deal_id, tenant_id=tenant_id, run_id=str(uuid4())
        )
    assert results["capital"]["outputs"]["debt_amount"] == pytest.approx(20_000_000)
    assert results["debt"]["outputs"]["loan_amount"] == pytest.approx(20_000_000)
    # The fee follows the loan it is charged on.
    assert results["capital"]["outputs"]["senior_loan_fee_usd"] == pytest.approx(300_000)


@pytest.mark.asyncio
async def test_kimpton_canonical_run_is_byte_identical_after_the_mirror() -> None:
    """On every existing deal the pinned principal already equals ltv ×
    purchase price ($23,660,000), so the mirror moves nothing."""
    from app.database import get_session_factory
    from app.services.engine_runner import run_all_engines

    factory = get_session_factory()
    async with factory() as session:
        plain_id, plain_tenant = await _deal_with_overrides(session, {})
        plain = await run_all_engines(
            session, deal_id=plain_id, tenant_id=plain_tenant, run_id=str(uuid4())
        )
        pinned_id, pinned_tenant = await _deal_with_overrides(
            session, {"debt_stack.tranches.0.principal_usd": 23_660_000}
        )
        pinned = await run_all_engines(
            session, deal_id=pinned_id, tenant_id=pinned_tenant, run_id=str(uuid4())
        )

    for engine, fields in (
        ("capital", ("total_capital", "equity_amount", "ltc", "debt_amount",
                     "senior_loan_fee_usd")),
        ("debt", ("loan_amount", "annual_debt_service", "year_one_dscr",
                  "year_one_debt_yield")),
        ("returns", ("levered_irr", "unlevered_irr", "equity_multiple",
                     "gross_sale_price")),
    ):
        for field in fields:
            assert plain[engine]["outputs"][field] == pytest.approx(
                pinned[engine]["outputs"][field]
            ), f"{engine}.{field} moved"


def test_release_pinned_senior_principal_keeps_junior_tranches_funded() -> None:
    """Only the SENIOR pin conflicts with the LTV lever — a funded PACE tranche
    keeps its principal, or the preview would silently de-fund it."""
    from app.services.engine_runner import _release_pinned_senior_principal

    base = {
        "senior_loan_amount": 23_660_000,
        "debt_stack_overrides": {
            "refi_test_year": 3,
            "tranches": {
                0: {"principal_usd": 23_660_000, "rate_pct": 0.068},
                1: {"principal_usd": 5_000_000, "rate_pct": 0.06},
            },
        },
    }
    _release_pinned_senior_principal(base)
    assert base["senior_loan_amount"] is None
    tranches = base["debt_stack_overrides"]["tranches"]
    assert "principal_usd" not in tranches[0]
    assert tranches[0]["rate_pct"] == 0.068       # other senior fields survive
    assert tranches[1]["principal_usd"] == 5_000_000
    assert base["debt_stack_overrides"]["refi_test_year"] == 3


@pytest.mark.asyncio
async def test_preview_with_ltv_over_a_pinned_principal_resizes_the_senior() -> None:
    """FON-68 §3 — Sam: "displayed Year-1 DSCR remained 0.78x … please confirm
    the sandbox is running the full Debt → Cash Flow → Returns chain."

    It was; a pinned ``principal_usd`` was overriding it. The capital engine
    sized from ``ltv × purchase_price`` while ``_apply_tranche_overrides``
    hard-pinned the debt engine to the stored principal, so the preview reported
    a levered IRR on one loan amount against another loan's debt service.
    """
    from app.database import get_session_factory
    from app.services.engine_runner import run_all_engines, run_returns_preview

    factory = get_session_factory()
    async with factory() as session:
        deal_id, tenant_id = await _deal_with_overrides(
            session, {"debt_stack.tranches.0.principal_usd": 23_660_000}
        )
        canonical = await run_all_engines(
            session, deal_id=deal_id, tenant_id=tenant_id, run_id=str(uuid4())
        )
        preview = await run_returns_preview(
            session, deal_id=deal_id, tenant_id=tenant_id, overrides={"ltv": 0.70}
        )

    canonical_dscr = canonical["debt"]["outputs"]["year_one_dscr"]
    # The flexed LTV resized the senior end-to-end: DSCR moved.
    assert preview["dscr_y1"] is not None
    assert abs(preview["dscr_y1"] - canonical_dscr) > 1e-6
    # 70% of the $36,400,000 purchase price.
    assert preview["loan_amount"] == pytest.approx(0.70 * 36_400_000)
    # THE invariant violated before the fix: returns levered the capital
    # engine's loan while debt service ran on the pinned principal.
    assert preview["loan_amount"] == pytest.approx(preview["total_debt"])


@pytest.mark.asyncio
async def test_returns_preview_persists_nothing() -> None:
    """A preview writes no ``engine_outputs`` row and leaves the deal's
    ``field_overrides`` exactly as stored — the pin release is in-memory only."""
    from app.database import get_session_factory
    from app.services.engine_runner import run_all_engines, run_returns_preview

    factory = get_session_factory()
    async with factory() as session:
        deal_id, tenant_id = await _deal_with_overrides(
            session, {"debt_stack.tranches.0.principal_usd": 23_660_000}
        )
        await run_all_engines(
            session, deal_id=deal_id, tenant_id=tenant_id, run_id=str(uuid4())
        )
        rows_before = (
            await session.execute(
                text("SELECT COUNT(*) FROM engine_outputs WHERE deal_id = :d"),
                {"d": deal_id},
            )
        ).scalar()
        ov_before = (
            await session.execute(
                text("SELECT field_overrides FROM deals WHERE id = :d"),
                {"d": deal_id},
            )
        ).scalar()

        await run_returns_preview(
            session, deal_id=deal_id, tenant_id=tenant_id, overrides={"ltv": 0.70}
        )

        rows_after = (
            await session.execute(
                text("SELECT COUNT(*) FROM engine_outputs WHERE deal_id = :d"),
                {"d": deal_id},
            )
        ).scalar()
        ov_after = (
            await session.execute(
                text("SELECT field_overrides FROM deals WHERE id = :d"),
                {"d": deal_id},
            )
        ).scalar()

    assert rows_after == rows_before
    assert ov_after == ov_before


@pytest.mark.asyncio
async def test_preview_that_does_not_move_ltv_keeps_the_pinned_senior() -> None:
    """The Returns tab posts all five slider keys on every drag, so the pin may
    only be released when the LTV lever ACTUALLY moved. An exit-cap-only preview
    must still run on the analyst's pinned senior loan."""
    from app.database import get_session_factory
    from app.services.engine_runner import run_all_engines, run_returns_preview

    # A pinned senior that deliberately DISAGREES with ltv x purchase price
    # (0.65 x 36,400,000 = 23,660,000), so a stray release would be visible.
    pinned = 20_000_000

    factory = get_session_factory()
    async with factory() as session:
        deal_id, tenant_id = await _deal_with_overrides(
            session, {"debt_stack.tranches.0.principal_usd": pinned}
        )
        canonical = await run_all_engines(
            session, deal_id=deal_id, tenant_id=tenant_id, run_id=str(uuid4())
        )
        same_ltv = await run_returns_preview(
            session, deal_id=deal_id, tenant_id=tenant_id,
            overrides={"ltv": 0.65, "exit_cap_rate": 0.08},
        )
        moved_ltv = await run_returns_preview(
            session, deal_id=deal_id, tenant_id=tenant_id,
            overrides={"ltv": 0.70, "exit_cap_rate": 0.08},
        )

    # LTV untouched → the pin stands and the sandbox levers the same loan.
    assert same_ltv["loan_amount"] == pytest.approx(pinned)
    assert same_ltv["total_debt"] == pytest.approx(pinned)
    assert canonical["capital"]["outputs"]["debt_amount"] == pytest.approx(pinned)
    # LTV moved → the pin is released and the senior resizes end-to-end.
    assert moved_ltv["loan_amount"] == pytest.approx(0.70 * 36_400_000)
    assert moved_ltv["loan_amount"] == pytest.approx(moved_ltv["total_debt"])


# ══════════════ FON-60 / FON-61 — analyst curation + STR provenance ══════════
#
# FON-60 (60.1): the Market tab persists which extracted transactions the
# analyst has INCLUDED AS COMPS under ``field_overrides['market.selected_comps']``.
# That is curation of a display set. It must never reach engine input — and the
# guarantee is the NAMED skip list, not the incidental fact that a list fails
# the scalar guard.
#
# FON-61 (61.2): ``str_forecast`` used to be stamped on three different
# provenances. Each seed path now stamps the id it actually took, and the
# VALUE is identical on every branch — labels and badges only.


async def _str_deal(session, *, overrides: dict, fields: list[dict]) -> tuple[str, str]:
    """A deal carrying ``overrides`` plus one STR_TREND extraction."""
    import json
    from datetime import UTC, datetime

    deal_id, tenant_id, doc_id = str(uuid4()), str(uuid4()), str(uuid4())
    now = datetime.now(UTC)
    await session.execute(
        text(
            """
            INSERT INTO deals (id, tenant_id, name, status, keys, purchase_price,
                               field_overrides, created_at, updated_at)
            VALUES (:id, :tenant, 'STR Provenance Hotel', 'Draft', 132, 36400000,
                    :ov, :now, :now)
            """
        ),
        {"id": deal_id, "tenant": tenant_id, "ov": json.dumps(overrides), "now": now},
    )
    await session.execute(
        text(
            """
            INSERT INTO documents (id, deal_id, tenant_id, filename, doc_type,
                                   status, uploaded_at)
            VALUES (:id, :deal, :tenant, 'str_trend.pdf', 'STR_TREND',
                    'EXTRACTED', :now)
            """
        ),
        {"id": doc_id, "deal": deal_id, "tenant": tenant_id, "now": now},
    )
    await session.execute(
        text(
            """
            INSERT INTO extraction_results (id, document_id, deal_id, tenant_id,
                                            fields, confidence_report,
                                            agent_version, created_at)
            VALUES (:id, :doc, :deal, :tenant, :f, '{}', 'test', :now)
            """
        ),
        {
            "id": str(uuid4()),
            "doc": doc_id,
            "deal": deal_id,
            "tenant": tenant_id,
            "f": json.dumps(fields),
            "now": now,
        },
    )
    await session.commit()
    return deal_id, tenant_id


# The subject property's OWN trailing twelve months — an actual.
_SUBJECT_TTM_FIELDS = [
    {"field_name": "ttm_performance.subject.occupancy_pct", "value": 78.5},
    {"field_name": "ttm_performance.subject.adr_usd", "value": 412.0},
]


@pytest.mark.asyncio
async def test_selected_comps_curation_never_reaches_engine_input() -> None:
    """``market.selected_comps`` is analyst curation, not an assumption.

    It is on ``_OVERRIDE_NON_ENGINE_KEYS`` so the skip is BY NAME: the day the
    selection serializes as something the scalar guard would accept, it still
    does not land on ``base``. A real assumption in the same blob still does.
    """
    from app.database import get_session_factory
    from app.services.engine_runner import (
        _OVERRIDE_NON_ENGINE_KEYS,
        _load_engine_inputs,
    )

    assert "market.selected_comps" in _OVERRIDE_NON_ENGINE_KEYS
    assert "worksheet_layout" in _OVERRIDE_NON_ENGINE_KEYS

    factory = get_session_factory()
    async with factory() as session:
        deal_id, tenant_id = await _deal_with_overrides(
            session,
            {
                "market.selected_comps": {
                    "value": ["The Betsy Hotel|2025-06|25010000"],
                    "note": "Included as comps",
                },
                "worksheet_layout": {"v": 1, "hidden": ["gop"]},
                "exit_cap_rate": {"value": 0.081, "note": "Broker guidance"},
            },
        )
        base = await _load_engine_inputs(session, deal_id, tenant_id=tenant_id)

    assert "market.selected_comps" not in base
    assert "worksheet_layout" not in base
    assert base["__sources__"].get("market.selected_comps") is None
    # The neighbouring real override still applies — the skip is by name only.
    assert base["exit_cap_rate"] == 0.081


@pytest.mark.usefixtures("topline_benchmark")  # FON-116 rollout: the benchmark topline
@pytest.mark.asyncio
async def test_retired_str_switch_moves_nothing_and_is_flagged() -> None:
    """FON-116 / FON-117 (topline v2): the "Use STR rates" switch and its seed
    are gone. The comp set is the benchmark on every deal; a stored switch
    changes no number and is reported in ``topline_status.legacy_flags``."""
    from app.database import get_session_factory
    from app.services.engine_runner import _load_engine_inputs

    factory = get_session_factory()
    async with factory() as session:
        deal_id, tenant_id = await _str_deal(session, overrides={}, fields=_INDEX_STR_FIELDS)
        plain = await _load_engine_inputs(session, deal_id, tenant_id=tenant_id)
        deal_id2, tenant_id2 = await _str_deal(
            session, overrides={"revenue_seed_from_str_forecast": True}, fields=_INDEX_STR_FIELDS
        )
        flagged = await _load_engine_inputs(session, deal_id2, tenant_id=tenant_id2)

    for key in ("starting_occupancy", "starting_adr", "revpar_growth"):
        assert flagged[key] == plain[key], key
    assert plain["__sources__"]["starting_adr"] == "topline_benchmark"
    flags = {f["key"]: f["treatment"] for f in flagged["__topline_status__"]["legacy_flags"]}
    assert flags["revenue_seed_from_str_forecast"] == "ignored"


# ─────────── FON-118 / FON-44 — deal_type hold default + exit-schedule forwarding ───────────


async def _deal_with_type(session, deal_type: str | None, overrides: dict | None = None) -> tuple[str, str]:
    """Insert a deal row carrying ``deal_type`` (and optional field_overrides)."""
    import json
    from datetime import UTC, datetime

    deal_id, tenant_id = str(uuid4()), str(uuid4())
    await session.execute(
        text(
            """
            INSERT INTO deals (id, tenant_id, name, status, keys, purchase_price, deal_type,
                               field_overrides, created_at, updated_at)
            VALUES (:id, :tenant, :name, 'Draft', 132, 36400000, :deal_type, :ov, :now, :now)
            """
        ),
        {
            "id": deal_id, "tenant": tenant_id, "name": "Typed Hotel",
            "deal_type": deal_type, "ov": json.dumps(with_year1_rates(overrides)),
            "now": datetime.now(UTC),
        },
    )
    await session.commit()
    return deal_id, tenant_id


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("deal_type", "expected_hold", "expected_source"),
    [
        ("development", 7, "deal_type_default"),
        ("adaptive_reuse", 6, "deal_type_default"),
        ("adaptive reuse", 6, "deal_type_default"),
        ("redevelopment", 6, "deal_type_default"),  # legacy wizard id → adaptive reuse
        ("acquisition", 5, "seed"),
        (None, 5, "seed"),
        ("something_else", 5, "seed"),
    ],
)
async def test_deal_type_hold_default_is_a_labelled_suggestion(
    deal_type: str | None, expected_hold: int, expected_source: str
) -> None:
    """Sam (2026-10-30): 5 years for acquisitions, 6–7 for development. The
    default is badged ``deal_type_default`` so the UI / exports show it as a
    suggestion; acquisitions (and an unknown type) keep the seed."""
    from app.database import get_session_factory
    from app.services.engine_runner import (
        DEAL_TYPE_KEY,
        SOURCE_DEAL_ROW,
        SOURCE_DEAL_TYPE_DEFAULT,
        _load_engine_inputs,
    )

    factory = get_session_factory()
    async with factory() as session:
        deal_id, tenant_id = await _deal_with_type(session, deal_type)
        base = await _load_engine_inputs(session, deal_id, tenant_id=tenant_id)

    sources = base["__sources__"]
    assert base["hold_years"] == expected_hold
    assert sources["hold_years"] == expected_source
    if expected_source == "deal_type_default":
        assert sources["hold_years"] == SOURCE_DEAL_TYPE_DEFAULT
    if deal_type:
        assert base[DEAL_TYPE_KEY] == deal_type
        assert sources[DEAL_TYPE_KEY] == SOURCE_DEAL_ROW
    else:
        assert DEAL_TYPE_KEY not in base


@pytest.mark.asyncio
async def test_analyst_hold_override_beats_the_deal_type_default() -> None:
    from app.database import get_session_factory
    from app.services.engine_runner import SOURCE_ANALYST_OVERRIDE, _load_engine_inputs

    factory = get_session_factory()
    async with factory() as session:
        deal_id, tenant_id = await _deal_with_type(
            session, "development", {"hold_years": 5}
        )
        base = await _load_engine_inputs(session, deal_id, tenant_id=tenant_id)

    assert base["hold_years"] == 5
    assert base["__sources__"]["hold_years"] == SOURCE_ANALYST_OVERRIDE


@pytest.mark.asyncio
async def test_development_hold_default_reaches_the_returns_engine() -> None:
    """The default is not a badge only: the chain runs a 7-year hold, the
    schedule has 7 rows, and the ``development_like`` flag reaches the engine
    without a stated construction window (so no row is dashed for it)."""
    from app.database import get_session_factory
    from app.services.engine_runner import run_all_engines

    factory = get_session_factory()
    async with factory() as session:
        deal_id, tenant_id = await _deal_with_type(session, "development")
        results = await run_all_engines(
            session, deal_id=deal_id, tenant_id=tenant_id, run_id=str(uuid4())
        )
    ret = results["returns"]["outputs"]
    assert results["returns"]["status"] == "complete"
    assert ret["hold_years"] == 7
    assert len(ret["exit_schedule"]) == 7
    assert ret["selected_exit_year"] == 7
    assert all(r["reason"] != "under_construction" for r in ret["exit_schedule"])


@pytest.mark.asyncio
async def test_stated_construction_window_dashes_the_development_rows_inside_it() -> None:
    """A development deal whose Investment timeline states a 24-month
    renovation window (from close) sells no earlier than month 24: Years 1–2
    are ``under_construction``; the same window on an acquisition dashes none."""
    from app.database import get_session_factory
    from app.services.engine_runner import run_all_engines

    window = {"renovation_start_offset_months": 0, "renovation_duration_months": 24}
    factory = get_session_factory()
    async with factory() as session:
        dev_id, dev_tenant = await _deal_with_type(session, "development", window)
        dev = await run_all_engines(
            session, deal_id=dev_id, tenant_id=dev_tenant, run_id=str(uuid4())
        )
        acq_id, acq_tenant = await _deal_with_type(session, "acquisition", window)
        acq = await run_all_engines(
            session, deal_id=acq_id, tenant_id=acq_tenant, run_id=str(uuid4())
        )
    dev_rows = dev["returns"]["outputs"]["exit_schedule"]
    assert [r["reason"] for r in dev_rows[:2]] == ["under_construction", "under_construction"]
    assert all(r["status"] == "computed" for r in dev_rows[2:])
    acq_rows = acq["returns"]["outputs"]["exit_schedule"]
    assert all(r["status"] == "computed" for r in acq_rows)


def test_deal_type_default_label_is_in_the_ontology_registry() -> None:
    from app.ontology.registry import get_registry
    from app.services.engine_runner import SOURCE_DEAL_TYPE_DEFAULT

    assert SOURCE_DEAL_TYPE_DEFAULT in set(get_registry().sources)


@pytest.mark.asyncio
async def test_returns_input_forwards_the_monthly_balances_and_the_refi_balance() -> None:
    """FON-118 — the returns input carries the debt engine's per-month senior
    balance (interim payoffs) and, only when a refinance is modelled, its
    ``balance_at_exit`` as ``refi_balance``. The scalar ``loan_balance_at_exit``
    the headline reads is untouched."""
    from app.database import get_session_factory
    from app.services.engine_runner import (
        ENGINE_REGISTRY,
        _build_input_for,
        _load_engine_inputs,
    )

    factory = get_session_factory()
    async with factory() as session:
        base = await _load_engine_inputs(
            session, KIMPTON_FIXTURE_DEAL_ID, tenant_id=str(uuid4()),
            assumptions=kimpton_seed(),
        )
    accumulated: dict = {}
    for name in ("revenue", "fb", "expense", "capital", "debt"):
        accumulated[name] = ENGINE_REGISTRY[name]().run(
            _build_input_for(name, KIMPTON_FIXTURE_DEAL_ID, base, accumulated)
        )
    debt_out = accumulated["debt"]
    returns_input = _build_input_for("returns", KIMPTON_FIXTURE_DEAL_ID, base, accumulated)

    assert returns_input.loan_balance_by_month == [
        m.ending_balance for m in debt_out.monthly_schedule
    ]
    assert len(returns_input.loan_balance_by_month) == 60
    assert returns_input.refi_balance is None  # no refinance on the seed
    assert returns_input.loan_balance_at_exit == debt_out.balance_at_exit
    assert returns_input.exit_schedule is True
    assert returns_input.development_like is False
    assert returns_input.construction_end_month is None

    # With a refinance on the debt output, its balance_at_exit is the refi balance.
    accumulated["debt"] = debt_out.model_copy(
        update={"refi_year": 3, "balance_at_exit": 50_000_000.0}
    )
    with_refi = _build_input_for("returns", KIMPTON_FIXTURE_DEAL_ID, base, accumulated)
    assert with_refi.refi_balance == 50_000_000.0
    assert with_refi.loan_balance_at_exit == 50_000_000.0


@pytest.mark.asyncio
async def test_partnership_input_runs_monthly_whenever_returns_publishes_monthly_flows() -> None:
    """FON-66 (Sam) — the partner IRRs run on the SAME monthly cash flows as
    the deal IRR: the partnership input is ``period="monthly"`` whenever the
    Returns engine published ``levered_monthly`` (the Kimpton seed has plain
    whole-year timing, so this is no longer gated on sub-annual timing). The
    ``waterfall_period`` override still forces annual, and annual is the
    fallback when no monthly series exists."""
    from app.database import get_session_factory
    from app.services.engine_runner import (
        ENGINE_REGISTRY,
        _build_input_for,
        _load_engine_inputs,
    )

    factory = get_session_factory()
    async with factory() as session:
        base = await _load_engine_inputs(
            session, KIMPTON_FIXTURE_DEAL_ID, tenant_id=str(uuid4()),
            assumptions=kimpton_seed(),
        )
    accumulated: dict = {}
    for name in ("revenue", "fb", "expense", "capital", "debt", "returns"):
        accumulated[name] = ENGINE_REGISTRY[name]().run(
            _build_input_for(name, KIMPTON_FIXTURE_DEAL_ID, base, accumulated)
        )
    returns_out = accumulated["returns"]
    assert len(returns_out.levered_monthly) == 61  # close + 60 months

    inp = _build_input_for("partnership", KIMPTON_FIXTURE_DEAL_ID, base, accumulated)
    assert inp.period == "monthly"
    assert inp.cash_flows_monthly == list(returns_out.levered_monthly)
    # The partner roll-up uses Returns' own year boundaries: the Kimpton seed
    # has a close date, so the offset is 0 (deal years from the close).
    assert inp.acquisition_month_offset == 0
    # Review 2026-11-29 (second pass): the hold rides along so the deal-year
    # roll-up has exactly one row per year of the Returns annual series.
    assert inp.hold_years == 5
    assert inp.cash_flows == list(returns_out.cash_flows[1:])  # the annual series rides along
    out = ENGINE_REGISTRY["partnership"]().run(inp)
    assert out.period == "monthly"
    # The partner IRRs now bracket the deal IRR on the same timing — the
    # Year N schedule keeps five hold-year buckets, the monthly stream is the
    # 61-month series the IRRs were solved on.
    assert len(out.gp_cash_flows) == 5 and len(out.gp_cash_flows_monthly) == 61
    assert abs(out.lp.irr - returns_out.levered_irr) < 0.005
    assert abs(out.gp.irr - returns_out.levered_irr) < 0.005

    # The override forces the legacy annual timing.
    forced = _build_input_for(
        "partnership", KIMPTON_FIXTURE_DEAL_ID, {**base, "waterfall_period": "annual"}, accumulated
    )
    assert forced.period == "annual"
    assert ENGINE_REGISTRY["partnership"]().run(forced).period == "annual"

    # No monthly series → annual is the fallback.
    accumulated["returns"] = returns_out.model_copy(update={"levered_monthly": []})
    fallback = _build_input_for("partnership", KIMPTON_FIXTURE_DEAL_ID, base, accumulated)
    assert fallback.period == "annual"
    assert fallback.cash_flows_monthly == []


def test_construction_end_month_reads_the_stated_window_only() -> None:
    from app.engines.timeline import RENOVATION_START_OFFSET_MONTHS
    from app.services.engine_runner import _construction_end_month

    assert _construction_end_month({}) is None
    assert _construction_end_month({"renovation_start_offset_months": 3}) is None
    assert _construction_end_month({"renovation_duration_months": 18}) == (
        RENOVATION_START_OFFSET_MONTHS + 18
    )
    assert _construction_end_month(
        {"renovation_start_offset_months": 6, "renovation_duration_months": 18}
    ) == 24
    assert _construction_end_month(
        {"renovation_start_offset_months": "6", "renovation_duration_months": 18.0}
    ) == 24
    assert _construction_end_month({"renovation_duration_months": -4}) is None
    assert _construction_end_month({"renovation_duration_months": "n/a"}) is None


def test_every_str_basis_id_is_in_the_ontology_registry() -> None:
    """A source id the web cannot label is a badge that renders as its own
    underscore-stripped id. The three STR basis ids and the refusal sibling all
    live in ``concepts.yaml``."""
    from app.ontology.registry import get_registry
    from app.services.engine_runner import (
        SOURCE_STR_UNAVAILABLE,
        STR_BASIS_SOURCES,
    )

    registry = get_registry()
    known = set(registry.sources)
    for source_id in {*STR_BASIS_SOURCES, SOURCE_STR_UNAVAILABLE}:
        assert source_id in known, source_id



# ─────────── FON-61 / E-028 — Index Analysis assumptions feed revenue ONLY with the STR toggle on ───────────

_INDEX_STR_FIELDS = [
    *_SUBJECT_TTM_FIELDS,
    {"field_name": "ttm_performance.indices.mpi_occupancy_index", "value": 103.2},
    {"field_name": "ttm_performance.indices.ari_adr_index", "value": 94.2},
]
_INDEX_OVERRIDES = {
    "index_methodology": "str_comp_set",
    "index_market_occupancy_growth": {"value": 0.012, "note": "Submarket demand recovery"},
    "index_market_adr_growth": {"value": 0.033, "note": "CBRE outlook"},
    "index_mpi_target": {"value": 110.0, "note": "Post-renovation share gain"},
}


@pytest.mark.usefixtures("topline_benchmark")  # FON-116 rollout: the benchmark topline
@pytest.mark.asyncio
async def test_index_assumptions_feed_the_topline_on_every_deal() -> None:
    """Topline v2: no toggle. The MPI target is the stabilized occupancy
    penetration, reached in a straight line from the published MPI by Year 3;
    the retired market-growth keys read as all-years growth with a legacy flag;
    ADR (no ARI target) lines up from the published ARI to the 100 default."""
    from app.database import get_session_factory
    from app.services.engine_runner import _load_engine_inputs

    factory = get_session_factory()
    async with factory() as session:
        deal_id, tenant_id = await _str_deal(session, overrides=dict(_INDEX_OVERRIDES), fields=_INDEX_STR_FIELDS)
        base = await _load_engine_inputs(session, deal_id, tenant_id=tenant_id)

    status = base["__topline_status__"]
    # No close date: the comp set is Year 1 as reported.
    assert base["starting_occupancy"] == pytest.approx(0.785 / 1.032 * (1.032 + (1.10 - 1.032) / 3), abs=1e-6)
    assert base["starting_adr"] == pytest.approx(412.0 / 0.942 * (0.942 + (1.0 - 0.942) / 3), rel=1e-5)  # blend rounds to 4 dp
    assert base["__sources__"]["starting_occupancy"] == "topline_benchmark"
    assert status["penetration_occ"] == 110.0 and status["penetration_occ_source"] == "analyst_override"
    assert status["penetration_adr_source"] == "default"
    # Through the Year-3 stabilization; occupancy flat after it (decision 1b).
    assert base["occupancy_growth_by_year"][1:] == [0.012, 0.012, 0.0, 0.0]
    assert base["adr_growth_by_year"][1:] == [0.033] * 4
    treatments = {f["key"]: f["treatment"] for f in status["legacy_flags"]}
    assert treatments["index_market_occupancy_growth"] == "read_as_all_years_growth"
    assert treatments["index_methodology"] == "read_as_comp_set_level"
    assert "starting_occupancy" not in base["__source_fields__"]


@pytest.mark.usefixtures("topline_benchmark")  # FON-116 rollout: the benchmark topline
@pytest.mark.asyncio
async def test_index_assumptions_respect_an_explicit_growth_override() -> None:
    from app.database import get_session_factory
    from app.services.engine_runner import _load_engine_inputs

    factory = get_session_factory()
    async with factory() as session:
        deal_id, tenant_id = await _str_deal(
            session,
            overrides={
                **_INDEX_OVERRIDES,
                "occupancy_growth": {"value": 0.002, "note": "IC asked for flat occupancy"},
            },
            fields=_INDEX_STR_FIELDS,
        )
        base = await _load_engine_inputs(session, deal_id, tenant_id=tenant_id)

    assert base["occupancy_growth"] == pytest.approx(0.002)
    assert base["__sources__"]["occupancy_growth"] == "analyst_override"
    # The analyst's all-years growth beats the legacy market-growth key (and,
    # like any all-years figure, stops at the Year-3 stabilization — 1b).
    assert base["occupancy_growth_by_year"][1:] == [0.002, 0.002, 0.0, 0.0]


# ─────────── FON-116 / FON-117 (topline v2) — the loader's revenue input ───────────


@pytest.mark.usefixtures("topline_benchmark")  # FON-116 rollout: the benchmark topline
@pytest.mark.asyncio
async def test_loader_feeds_the_topline_and_the_resolved_growth_lists() -> None:
    """The revenue input the loader builds carries the topline (methodology 2)
    and the RESOLVED per-year growth — on the seed fixture (no documents, no
    growth) every growth entry is ``None`` (held flat) and there is no
    benchmark."""
    from app.database import get_session_factory
    from app.services.engine_runner import _build_input_for, _load_engine_inputs

    async with get_session_factory()() as session:
        base = await _load_engine_inputs(
            session, KIMPTON_FIXTURE_DEAL_ID, tenant_id=str(uuid4()), assumptions=kimpton_seed()
        )
    revenue_input = _build_input_for("revenue", KIMPTON_FIXTURE_DEAL_ID, base, {})
    assert revenue_input.topline is not None
    assert revenue_input.topline.benchmark_level == "none"
    # Years 4–5 are past the Year-3 stabilization: occupancy held (1b).
    assert revenue_input.occupancy_growth_by_year == [None, None, None, 0.0, 0.0]
    assert revenue_input.adr_growth_by_year == [None] * 5
    assert revenue_input.occupancy_by_year_override is None
    assert revenue_input.index_drivers_by_year == []


# ─────────────── FON-124 — the expense engine's one-line headline ───────────────


def test_expense_headline_reads_noi_before_reserve() -> None:
    """Sam (QA of deal b67bfdee): the card said "Y1 NOI $1.15M" — NOI AFTER the
    $491,668 FF&E reserve — while Overview, Entry Valuation and the Cash Flow
    statement all show $1,646,245. The headline reads the before-reserve
    figure, from the live model and from the persisted JSON alike."""
    from app.services.engine_runner import _summary_for, _summary_from_dict

    years = [{"noi": 1_154_577.0, "noi_institutional": 1_646_245.0}]
    assert _summary_from_dict("expense", {"years": years}) == "Y1 NOI $1.65M"

    class _Year:
        noi = 1_154_577.0
        noi_institutional = 1_646_245.0

    class _Out:
        years = [_Year()]

    assert _summary_for("expense", _Out()) == "Y1 NOI $1.65M"  # type: ignore[arg-type]


def test_expense_headline_labels_a_legacy_after_reserve_figure() -> None:
    """A row persisted before ``noi_institutional`` existed carries only the
    after-reserve ``noi``: it is still shown, labelled for what it is — never
    passed off as "Y1 NOI"."""
    from app.services.engine_runner import _summary_for, _summary_from_dict

    assert (
        _summary_from_dict("expense", {"years": [{"noi": 1_154_577.0}]})
        == "Y1 NOI after reserve $1.15M"
    )
    assert (
        _summary_from_dict("expense", {"years": [{"noi": 1_154_577.0, "noi_institutional": None}]})
        == "Y1 NOI after reserve $1.15M"
    )

    class _Year:
        noi = 1_154_577.0
        noi_institutional = None

    class _Out:
        years = [_Year()]

    assert _summary_for("expense", _Out()) == "Y1 NOI after reserve $1.15M"  # type: ignore[arg-type]


def test_expense_headline_is_empty_without_years() -> None:
    """No years → no headline. "$0.00M" would be an invented figure."""
    from app.services.engine_runner import _summary_for, _summary_from_dict

    assert _summary_from_dict("expense", {"years": []}) == ""
    assert _summary_from_dict("expense", {}) == ""

    class _Out:
        years: list = []

    assert _summary_for("expense", _Out()) == ""  # type: ignore[arg-type]
