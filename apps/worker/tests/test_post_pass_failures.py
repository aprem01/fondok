"""FON-77 — a document says which post-extraction pass FAILED on it.

Four best-effort passes run in a row on one session after an extraction:
verification report, critic report, USALI score, as-of date. Each swallows its
own exception (they are additive, never a gate), so an upload whose USALI
scoring crashed looked identical to one where everything landed.

What these tests pin:

* a pass that RAISES records its name on the document, after rolling back,
  and hands the next pass a usable session;
* a later run of that pass that does not fail removes the record, and only
  its own;
* a pass that ran and had nothing to write (no stated date, a document type
  USALI does not apply to, nothing to critique, no pages to verify against)
  records NO failure: "found nothing" is not "failed";
* a document with no record (everything processed before this shipped, and
  anything still in flight) reports none: unknown is not failed;
* the documents API carries the list.

SQLite does not abort a transaction on a failed statement; Postgres does, and
every later statement raises until someone rolls back. ``_PostgresLike``
gives a SQLite session that behaviour, so the ORDER (roll back, then write
the record) is proven here and not only in production.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.api import documents as docs
from app.database import get_session_factory

_PAGES_BLOB = {
    "filename": "t12.pdf",
    "total_pages": 1,
    "parser": "pymupdf",
    "content_hash": "0" * 64,
    "pages": [{"page_num": 1, "text": "Total Revenue 1,000,000", "tables": []}],
}


def _fields(*pairs: tuple[str, object]) -> list[dict[str, object]]:
    return [{"field_name": name, "value": value} for name, value in pairs]


_T12_FIELDS = _fields(("p_and_l_usali.period_ending", "2025-05-31"))


async def _seed_doc(
    doc_type: str = "T12",
    *,
    extraction_data: dict[str, Any] | str | None = None,
    tenant_id: str | None = None,
) -> tuple[str, str, str]:
    """Insert a minimal deal + documents row; return (deal, doc, tenant)."""
    deal_id, doc_id = str(uuid4()), str(uuid4())
    tenant_id = tenant_id or str(uuid4())
    blob = (
        json.dumps(extraction_data)
        if isinstance(extraction_data, dict)
        else extraction_data
    )
    factory = get_session_factory()
    async with factory() as session:
        await session.execute(
            text(
                "INSERT INTO deals (id, tenant_id, name, status, "
                "created_at, updated_at) "
                "VALUES (:id, :tenant, :name, 'Draft', :ts, :ts)"
            ),
            {
                "id": deal_id,
                "tenant": tenant_id,
                "name": "Post-pass Test Hotel",
                "ts": "2026-12-01 00:00:00",
            },
        )
        await session.execute(
            text(
                "INSERT INTO documents (id, deal_id, tenant_id, filename, "
                "doc_type, status, uploaded_at, extraction_data) "
                "VALUES (:id, :deal, :tenant, :fn, :dt, 'EXTRACTED', :ts, :blob)"
            ),
            {
                "id": doc_id,
                "deal": deal_id,
                "tenant": tenant_id,
                "fn": f"post_pass_{doc_type.lower()}.pdf",
                "dt": doc_type,
                "ts": "2026-12-01 00:00:00",
                "blob": blob,
            },
        )
        await session.commit()
    return deal_id, doc_id, tenant_id


async def _blob(doc_id: str, tenant_id: str) -> Any:
    factory = get_session_factory()
    async with factory() as session:
        row = (
            await session.execute(
                text(
                    "SELECT extraction_data FROM documents "
                    "WHERE id = :id AND tenant_id = :tenant"
                ),
                {"id": doc_id, "tenant": tenant_id},
            )
        ).first()
    assert row is not None
    return row._mapping["extraction_data"]


async def _failed(doc_id: str, tenant_id: str) -> list[str]:
    return docs.failed_post_passes(await _blob(doc_id, tenant_id))


class _SimulatedDbError(RuntimeError):
    """Stands in for the driver error a failed statement raises."""


class _PostgresLike:
    """Give a SQLite session Postgres's failed-transaction behaviour.

    Once a statement fails (or ``abort()`` is called from inside a pass, the
    way a database error would), every later ``execute`` and ``commit``
    raises until ``rollback`` runs. ``fail_when`` makes chosen statements
    fail. ``events`` is the ordered log the ordering assertions read.
    """

    def __init__(self, session: Any) -> None:
        self.session = session
        self.aborted = False
        self.events: list[str] = []
        self.fail_when: Any = None
        self._execute = session.execute
        self._commit = session.commit
        self._rollback = session.rollback
        session.execute = self.execute
        session.commit = self.commit
        session.rollback = self.rollback

    def abort(self) -> None:
        self.aborted = True
        self.events.append("ABORTED")

    async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
        sql = " ".join(str(statement).split())
        if self.aborted:
            self.events.append(f"REFUSED {sql[:60]}")
            raise _SimulatedDbError(
                "current transaction is aborted, commands ignored until end "
                "of transaction block"
            )
        if self.fail_when is not None and self.fail_when(sql):
            self.abort()
            raise _SimulatedDbError(f"simulated statement failure: {sql[:60]}")
        try:
            result = await self._execute(statement, *args, **kwargs)
        except Exception:
            self.abort()
            raise
        self.events.append(f"OK {sql[:60]}")
        return result

    async def commit(self) -> None:
        if self.aborted:
            self.events.append("REFUSED COMMIT")
            raise _SimulatedDbError("current transaction is aborted")
        await self._commit()

    async def rollback(self) -> None:
        self.events.append("ROLLBACK")
        self.aborted = False
        await self._rollback()


# ───────────────────── each pass, failing like a DB error ─────────────────────


def _boom_with(pg: _PostgresLike):
    def _boom(*_a: object, **_k: object) -> None:
        pg.abort()
        raise _SimulatedDbError("simulated database failure inside the pass")

    return _boom


async def _run_failing_pass(
    name: str,
    session: Any,
    pg: _PostgresLike,
    monkeypatch: pytest.MonkeyPatch,
    *,
    deal_id: str,
    doc_id: str,
    tenant_id: str,
) -> None:
    """Run one pass with its core made to fail the way a database error does."""
    boom = _boom_with(pg)
    if name == docs.POST_PASS_VERIFICATION:
        import app.verification as verification_mod

        monkeypatch.setattr(verification_mod, "verify_citations", boom)
        await docs._persist_verification_report(
            session,
            deal_id=deal_id,
            tenant_id=tenant_id,
            doc_id=doc_id,
            fields=_T12_FIELDS,
            extraction_data=_PAGES_BLOB,
        )
    elif name == docs.POST_PASS_CRITIC:

        async def _aboom(*_a: object, **_k: object) -> None:
            boom()

        monkeypatch.setattr(docs, "_load_critic_inputs", _aboom)
        await docs._persist_critic_report(
            session, deal_id=deal_id, tenant_id=tenant_id, doc_id=doc_id
        )
    elif name == docs.POST_PASS_USALI:
        import app.services.usali_scorer as scorer_mod

        monkeypatch.setattr(scorer_mod, "score_extraction", boom)
        await docs._persist_usali_score(
            session,
            deal_id=deal_id,
            doc_id=doc_id,
            tenant_id=tenant_id,
            doc_type="T12",
            fields=_T12_FIELDS,
        )
    elif name == docs.POST_PASS_AS_OF:
        import app.services.as_of as as_of_mod

        monkeypatch.setattr(as_of_mod, "derive_report_as_of", boom)
        result = await docs._persist_report_as_of(
            session,
            deal_id=deal_id,
            doc_id=doc_id,
            tenant_id=tenant_id,
            doc_type="T12",
            fields=_T12_FIELDS,
        )
        assert result == (None, None)
    else:  # pragma: no cover
        raise AssertionError(name)
    monkeypatch.undo()


@pytest.mark.parametrize("pass_name", docs.POST_EXTRACTION_PASSES)
async def test_a_failing_pass_records_its_name_and_leaves_the_session_usable(
    pass_name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    deal_id, doc_id, tenant_id = await _seed_doc("T12", extraction_data=_PAGES_BLOB)
    factory = get_session_factory()
    async with factory() as session:
        pg = _PostgresLike(session)
        await _run_failing_pass(
            pass_name,
            session,
            pg,
            monkeypatch,
            deal_id=deal_id,
            doc_id=doc_id,
            tenant_id=tenant_id,
        )

        # Order: the transaction was aborted, then rolled back, and only then
        # was the record written. A write before the rollback is REFUSED.
        aborted_at = pg.events.index("ABORTED")
        rollback_at = pg.events.index("ROLLBACK", aborted_at)
        write_at = next(
            i
            for i, e in enumerate(pg.events)
            if e.startswith("OK UPDATE documents SET extraction_data")
        )
        assert aborted_at < rollback_at < write_at, pg.events
        assert not [e for e in pg.events if e.startswith("REFUSED")], pg.events
        assert not pg.aborted, "the pass handed back an aborted transaction"

        # The proof that matters: the NEXT pass on this session works.
        assert await docs._persist_report_as_of(
            session,
            deal_id=deal_id,
            doc_id=doc_id,
            tenant_id=tenant_id,
            doc_type="T12",
            fields=_T12_FIELDS,
        ) == (date(2025, 5, 31), "day")

    expected = [] if pass_name == docs.POST_PASS_AS_OF else [pass_name]
    # (the as-of pass just ran cleanly above, which clears its own record)
    assert await _failed(doc_id, tenant_id) == expected
    # The parse payload the record shares a blob with is untouched.
    stored = docs._extraction_blob(await _blob(doc_id, tenant_id))
    assert stored is not None and stored["pages"] == _PAGES_BLOB["pages"]


async def test_the_recorded_failure_carries_when_and_what_but_no_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deal_id, doc_id, tenant_id = await _seed_doc("T12", extraction_data=_PAGES_BLOB)
    factory = get_session_factory()
    async with factory() as session:
        pg = _PostgresLike(session)
        await _run_failing_pass(
            docs.POST_PASS_AS_OF,
            session,
            pg,
            monkeypatch,
            deal_id=deal_id,
            doc_id=doc_id,
            tenant_id=tenant_id,
        )
    stored = docs._extraction_blob(await _blob(doc_id, tenant_id))
    assert stored is not None
    entry = stored[docs.POST_PASS_FAILURES_KEY][docs.POST_PASS_AS_OF]
    assert entry["error"] == "_SimulatedDbError"
    assert entry["failed_at"]
    assert set(entry) == {"failed_at", "error"}
    assert await _failed(doc_id, tenant_id) == [docs.POST_PASS_AS_OF]


async def test_a_usali_crash_does_not_take_the_as_of_pass_down_with_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The chain as the pipeline runs it. The USALI handler used to follow its
    rollback with an UPDATE of ``documents.error_kind``, a column that does
    not exist: on Postgres that statement aborted the transaction again and
    the as-of pass, next in line, lost its date to someone else's failure."""
    deal_id, doc_id, tenant_id = await _seed_doc("T12", extraction_data=_PAGES_BLOB)
    factory = get_session_factory()
    async with factory() as session:
        pg = _PostgresLike(session)
        await _run_failing_pass(
            docs.POST_PASS_USALI,
            session,
            pg,
            monkeypatch,
            deal_id=deal_id,
            doc_id=doc_id,
            tenant_id=tenant_id,
        )
        assert not pg.aborted
        assert await docs._persist_report_as_of(
            session,
            deal_id=deal_id,
            doc_id=doc_id,
            tenant_id=tenant_id,
            doc_type="T12",
            fields=_T12_FIELDS,
        ) == (date(2025, 5, 31), "day")
        assert not [e for e in pg.events if e.startswith("REFUSED")], pg.events
    # USALI is missing; the date is not.
    assert await _failed(doc_id, tenant_id) == [docs.POST_PASS_USALI]


async def test_a_failed_confidence_promote_is_not_a_failed_verification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The verification report is committed before the confidence promote
    runs. A promote that dies on the database is swallowed, so it must roll
    back like the rest: the report landed (no marker) and the next pass runs."""
    deal_id, doc_id, tenant_id = await _seed_doc("T12", extraction_data=_PAGES_BLOB)
    factory = get_session_factory()
    async with factory() as session:
        pg = _PostgresLike(session)
        boom = _boom_with(pg)

        async def _aboom(*_a: object, **_k: object) -> None:
            boom()

        monkeypatch.setattr(docs, "_apply_verification_to_confidence", _aboom)
        await docs._persist_verification_report(
            session,
            deal_id=deal_id,
            tenant_id=tenant_id,
            doc_id=doc_id,
            fields=[],
            extraction_data=_PAGES_BLOB,
        )
        monkeypatch.undo()
        assert not pg.aborted, "the swallowed promote failure was not rolled back"
        assert not [e for e in pg.events if e.startswith("REFUSED")], pg.events
        assert await docs._persist_report_as_of(
            session,
            deal_id=deal_id,
            doc_id=doc_id,
            tenant_id=tenant_id,
            doc_type="T12",
            fields=_T12_FIELDS,
        ) == (date(2025, 5, 31), "day")
        reports = (
            await session.execute(
                text(
                    "SELECT COUNT(*) FROM verification_reports "
                    "WHERE deal_id = :deal AND tenant_id = :tenant"
                ),
                {"deal": deal_id, "tenant": tenant_id},
            )
        ).scalar()
    assert reports == 1
    assert await _failed(doc_id, tenant_id) == []


async def test_a_failed_record_write_does_not_poison_the_next_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The record is best-effort too. If writing it fails, it rolls back: the
    document keeps no marker, but the next pass still runs."""
    deal_id, doc_id, tenant_id = await _seed_doc("T12", extraction_data=_PAGES_BLOB)
    factory = get_session_factory()
    async with factory() as session:
        pg = _PostgresLike(session)
        pg.fail_when = lambda sql: sql.startswith(
            "UPDATE documents SET extraction_data"
        )
        await _run_failing_pass(
            docs.POST_PASS_USALI,
            session,
            pg,
            monkeypatch,
            deal_id=deal_id,
            doc_id=doc_id,
            tenant_id=tenant_id,
        )
        assert not pg.aborted, "the failed record write was not rolled back"
        pg.fail_when = None
        assert await docs._persist_report_as_of(
            session,
            deal_id=deal_id,
            doc_id=doc_id,
            tenant_id=tenant_id,
            doc_type="T12",
            fields=_T12_FIELDS,
        ) == (date(2025, 5, 31), "day")
    assert await _failed(doc_id, tenant_id) == []


async def test_a_failed_clear_does_not_poison_the_next_pass() -> None:
    deal_id, doc_id, tenant_id = await _seed_doc(
        "T12",
        extraction_data={
            **_PAGES_BLOB,
            docs.POST_PASS_FAILURES_KEY: {docs.POST_PASS_AS_OF: {"error": "X"}},
        },
    )
    factory = get_session_factory()
    async with factory() as session:
        pg = _PostgresLike(session)
        pg.fail_when = lambda sql: sql.startswith(
            "UPDATE documents SET extraction_data"
        )
        # The date itself is written and returned; only the clear fails.
        assert await docs._persist_report_as_of(
            session,
            deal_id=deal_id,
            doc_id=doc_id,
            tenant_id=tenant_id,
            doc_type="T12",
            fields=_T12_FIELDS,
        ) == (date(2025, 5, 31), "day")
        assert not pg.aborted, "the failed clear was not rolled back"
        pg.fail_when = None
        await docs._persist_usali_score(
            session,
            deal_id=deal_id,
            doc_id=doc_id,
            tenant_id=tenant_id,
            doc_type="OM",
            fields=_T12_FIELDS,
        )
        assert not [e for e in pg.events if e.startswith("REFUSED")], pg.events


# ───────────────────────── a later success clears it ─────────────────────────


async def test_a_later_successful_run_clears_that_pass_and_only_that_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deal_id, doc_id, tenant_id = await _seed_doc("T12", extraction_data=_PAGES_BLOB)
    factory = get_session_factory()
    async with factory() as session:
        pg = _PostgresLike(session)
        for name in (docs.POST_PASS_USALI, docs.POST_PASS_AS_OF):
            await _run_failing_pass(
                name,
                session,
                pg,
                monkeypatch,
                deal_id=deal_id,
                doc_id=doc_id,
                tenant_id=tenant_id,
            )
    assert await _failed(doc_id, tenant_id) == [
        docs.POST_PASS_USALI,
        docs.POST_PASS_AS_OF,
    ]

    async with factory() as session:
        assert await docs._persist_report_as_of(
            session,
            deal_id=deal_id,
            doc_id=doc_id,
            tenant_id=tenant_id,
            doc_type="T12",
            fields=_T12_FIELDS,
        ) == (date(2025, 5, 31), "day")
    assert await _failed(doc_id, tenant_id) == [docs.POST_PASS_USALI]

    async with factory() as session:
        await docs._persist_usali_score(
            session,
            deal_id=deal_id,
            doc_id=doc_id,
            tenant_id=tenant_id,
            doc_type="T12",
            fields=_T12_FIELDS,
        )
    assert await _failed(doc_id, tenant_id) == []
    stored = docs._extraction_blob(await _blob(doc_id, tenant_id))
    # No empty husk left behind, and the parse payload survives both writes.
    assert stored is not None and docs.POST_PASS_FAILURES_KEY not in stored
    assert stored["pages"] == _PAGES_BLOB["pages"]


@pytest.mark.parametrize("pass_name", docs.POST_EXTRACTION_PASSES)
async def test_each_pass_clears_its_own_record_when_it_next_runs_cleanly(
    pass_name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = {
        **_PAGES_BLOB,
        docs.POST_PASS_FAILURES_KEY: {
            name: {"failed_at": "2026-12-01T00:00:00+00:00", "error": "X"}
            for name in docs.POST_EXTRACTION_PASSES
        },
    }
    deal_id, doc_id, tenant_id = await _seed_doc("T12", extraction_data=seeded)
    factory = get_session_factory()
    async with factory() as session:
        if pass_name == docs.POST_PASS_VERIFICATION:
            await docs._persist_verification_report(
                session,
                deal_id=deal_id,
                tenant_id=tenant_id,
                doc_id=doc_id,
                fields=[],
                extraction_data=_PAGES_BLOB,
            )
        elif pass_name == docs.POST_PASS_CRITIC:
            # Nothing on the deal to critique: ran, wrote nothing, not failed.
            await docs._persist_critic_report(
                session, deal_id=deal_id, tenant_id=tenant_id, doc_id=doc_id
            )
        elif pass_name == docs.POST_PASS_USALI:
            await docs._persist_usali_score(
                session,
                deal_id=deal_id,
                doc_id=doc_id,
                tenant_id=tenant_id,
                doc_type="T12",
                fields=_T12_FIELDS,
            )
        else:
            await docs._persist_report_as_of(
                session,
                deal_id=deal_id,
                doc_id=doc_id,
                tenant_id=tenant_id,
                doc_type="T12",
                fields=_T12_FIELDS,
            )
    assert await _failed(doc_id, tenant_id) == [
        n for n in docs.POST_EXTRACTION_PASSES if n != pass_name
    ]


# ─────────────────── "found nothing" is not "failed" ───────────────────


async def test_passes_that_find_nothing_record_no_failure() -> None:
    deal_id, doc_id, tenant_id = await _seed_doc("OM", extraction_data=_PAGES_BLOB)
    factory = get_session_factory()
    async with factory() as session:
        # No pages to verify against.
        await docs._persist_verification_report(
            session,
            deal_id=deal_id,
            tenant_id=tenant_id,
            doc_id=doc_id,
            fields=[],
            extraction_data={"pages": []},
        )
        # Nothing on the deal to critique.
        await docs._persist_critic_report(
            session, deal_id=deal_id, tenant_id=tenant_id, doc_id=doc_id
        )
        # USALI scoring does not apply to an OM.
        await docs._persist_usali_score(
            session,
            deal_id=deal_id,
            doc_id=doc_id,
            tenant_id=tenant_id,
            doc_type="OM",
            fields=_fields(("property_overview.keys", 132)),
        )
        # The document states no date: (None, None) is the honest answer.
        assert await docs._persist_report_as_of(
            session,
            deal_id=deal_id,
            doc_id=doc_id,
            tenant_id=tenant_id,
            doc_type="OM",
            fields=_fields(("property_overview.keys", 132)),
        ) == (None, None)
    assert await _failed(doc_id, tenant_id) == []
    stored = docs._extraction_blob(await _blob(doc_id, tenant_id))
    assert stored == _PAGES_BLOB, "a clean document's blob must not be rewritten"


async def test_usali_no_longer_applying_clears_a_stale_usali_failure() -> None:
    """Scored as a P&L, crashed, then re-typed to an OM: the document is not
    missing a USALI score, it never gets one."""
    deal_id, doc_id, tenant_id = await _seed_doc(
        "OM",
        extraction_data={
            **_PAGES_BLOB,
            docs.POST_PASS_FAILURES_KEY: {docs.POST_PASS_USALI: {"error": "X"}},
        },
    )
    factory = get_session_factory()
    async with factory() as session:
        await docs._persist_usali_score(
            session,
            deal_id=deal_id,
            doc_id=doc_id,
            tenant_id=tenant_id,
            doc_type="OM",
            fields=_fields(("property_overview.keys", 132)),
        )
    assert await _failed(doc_id, tenant_id) == []


# ─────────────── the critic is deal-level: its clear is deal-wide ───────────────


def _with_failures(*names: str) -> dict[str, Any]:
    return {
        **_PAGES_BLOB,
        docs.POST_PASS_FAILURES_KEY: {n: {"error": "X"} for n in names},
    }


async def _add_doc(
    deal_id: str, tenant_id: str, extraction_data: dict[str, Any] | None
) -> str:
    doc_id = str(uuid4())
    factory = get_session_factory()
    async with factory() as session:
        await session.execute(
            text(
                "INSERT INTO documents (id, deal_id, tenant_id, filename, "
                "doc_type, status, uploaded_at, extraction_data) "
                "VALUES (:id, :deal, :tenant, :fn, 'T12', 'EXTRACTED', :ts, :blob)"
            ),
            {
                "id": doc_id,
                "deal": deal_id,
                "tenant": tenant_id,
                "fn": f"{doc_id}.pdf",
                "ts": "2026-12-01 00:00:00",
                "blob": json.dumps(extraction_data) if extraction_data else None,
            },
        )
        await session.commit()
    return doc_id


async def test_a_critic_run_that_does_not_fail_clears_every_document_of_the_deal() -> None:
    """The critic failed while A, B and C uploaded. D uploads and the critic
    runs cleanly: A, B and C are no longer missing the deal's review, and
    nobody has to re-extract them one by one."""
    deal_id, doc_a, tenant_id = await _seed_doc(
        "T12",
        extraction_data=_with_failures(docs.POST_PASS_CRITIC, docs.POST_PASS_USALI),
    )
    doc_b = await _add_doc(deal_id, tenant_id, _with_failures(docs.POST_PASS_CRITIC))
    doc_c = await _add_doc(deal_id, tenant_id, _with_failures(docs.POST_PASS_CRITIC))
    doc_d = await _add_doc(deal_id, tenant_id, dict(_PAGES_BLOB))
    doc_null = await _add_doc(deal_id, tenant_id, None)
    # Another deal of the same tenant, and the same shape in another tenant.
    _other_deal, other_doc, _ = await _seed_doc(
        "T12",
        tenant_id=tenant_id,
        extraction_data=_with_failures(docs.POST_PASS_CRITIC),
    )
    foreign_tenant = str(uuid4())
    foreign_doc = await _add_doc(
        deal_id, foreign_tenant, _with_failures(docs.POST_PASS_CRITIC)
    )

    factory = get_session_factory()
    async with factory() as session:
        pg = _PostgresLike(session)
        await docs._persist_critic_report(
            session, deal_id=deal_id, tenant_id=tenant_id, doc_id=doc_d
        )
        assert not pg.aborted
        # Only the rows that carry a record are rewritten.
        writes = [e for e in pg.events if e.startswith("OK UPDATE documents")]
        assert len(writes) == 3, pg.events

    assert await _failed(doc_a, tenant_id) == [docs.POST_PASS_USALI]
    assert await _failed(doc_b, tenant_id) == []
    assert await _failed(doc_c, tenant_id) == []
    assert await _failed(doc_d, tenant_id) == []
    assert await _blob(doc_null, tenant_id) is None
    assert await _failed(other_doc, tenant_id) == [docs.POST_PASS_CRITIC]
    assert await _failed(foreign_doc, foreign_tenant) == [docs.POST_PASS_CRITIC]
    stored = docs._extraction_blob(await _blob(doc_b, tenant_id))
    assert stored == _PAGES_BLOB


async def test_a_failed_deal_wide_critic_clear_does_not_poison_the_next_pass() -> None:
    deal_id, doc_a, tenant_id = await _seed_doc(
        "T12", extraction_data=_with_failures(docs.POST_PASS_CRITIC)
    )
    doc_b = await _add_doc(deal_id, tenant_id, _with_failures(docs.POST_PASS_CRITIC))
    factory = get_session_factory()
    async with factory() as session:
        pg = _PostgresLike(session)
        seen = {"n": 0}

        def _second_write_fails(sql: str) -> bool:
            if not sql.startswith("UPDATE documents SET extraction_data"):
                return False
            seen["n"] += 1
            return seen["n"] == 2

        pg.fail_when = _second_write_fails
        await docs._persist_critic_report(
            session, deal_id=deal_id, tenant_id=tenant_id, doc_id=doc_a
        )
        assert not pg.aborted, "the failed deal-wide clear was not rolled back"
        pg.fail_when = None
        assert await docs._persist_report_as_of(
            session,
            deal_id=deal_id,
            doc_id=doc_a,
            tenant_id=tenant_id,
            doc_type="T12",
            fields=_T12_FIELDS,
        ) == (date(2025, 5, 31), "day")
    # One transaction: the first row's clear went back with the second's.
    assert await _failed(doc_a, tenant_id) == [docs.POST_PASS_CRITIC]
    assert await _failed(doc_b, tenant_id) == [docs.POST_PASS_CRITIC]


# ─────────────── a superseded extraction attempt says nothing ───────────────


async def _add_extraction(doc_id: str, deal_id: str, tenant_id: str, ts: str) -> str:
    ext_id = str(uuid4())
    factory = get_session_factory()
    async with factory() as session:
        await session.execute(
            text(
                "INSERT INTO extraction_results (id, document_id, deal_id, "
                "tenant_id, fields, confidence_report, agent_version, created_at) "
                "VALUES (:id, :doc, :deal, :tenant, :fields, '{}', 'test', :ts)"
            ),
            {
                "id": ext_id,
                "doc": doc_id,
                "deal": deal_id,
                "tenant": tenant_id,
                "fields": json.dumps(_T12_FIELDS),
                "ts": ts,
            },
        )
        await session.commit()
    return ext_id


@pytest.mark.parametrize("pass_name", docs.POST_EXTRACTION_PASSES)
async def test_a_superseded_job_cannot_stamp_its_failure_on_the_newer_extraction(
    pass_name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Job 1 is inside a slow pass when the analyst re-runs the document.
    Job 2 extracts and finishes its passes cleanly. Job 1's pass then fails:
    that failure belongs to an extraction nobody reads any more."""
    deal_id, doc_id, tenant_id = await _seed_doc("T12", extraction_data=_PAGES_BLOB)
    job_1 = await _add_extraction(doc_id, deal_id, tenant_id, "2026-12-01 10:00:00")
    job_2 = await _add_extraction(doc_id, deal_id, tenant_id, "2026-12-01 10:05:00")

    async def _fail(attempt_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            pg = _PostgresLike(session)
            boom = _boom_with(pg)

            async def _aboom(*_a: object, **_k: object) -> None:
                boom()

            common = {"deal_id": deal_id, "tenant_id": tenant_id, "doc_id": doc_id}
            if pass_name == docs.POST_PASS_VERIFICATION:
                import app.verification as verification_mod

                monkeypatch.setattr(verification_mod, "verify_citations", boom)
                await docs._persist_verification_report(
                    session,
                    fields=_T12_FIELDS,
                    extraction_data=_PAGES_BLOB,
                    attempt_id=attempt_id,
                    **common,
                )
            elif pass_name == docs.POST_PASS_CRITIC:
                monkeypatch.setattr(docs, "_load_critic_inputs", _aboom)
                await docs._persist_critic_report(
                    session, attempt_id=attempt_id, **common
                )
            elif pass_name == docs.POST_PASS_USALI:
                import app.services.usali_scorer as scorer_mod

                monkeypatch.setattr(scorer_mod, "score_extraction", boom)
                await docs._persist_usali_score(
                    session,
                    doc_type="T12",
                    fields=_T12_FIELDS,
                    attempt_id=attempt_id,
                    **common,
                )
            else:
                import app.services.as_of as as_of_mod

                monkeypatch.setattr(as_of_mod, "derive_report_as_of", boom)
                await docs._persist_report_as_of(
                    session,
                    doc_type="T12",
                    fields=_T12_FIELDS,
                    attempt_id=attempt_id,
                    **common,
                )
            monkeypatch.undo()
            assert not pg.aborted
            assert not [e for e in pg.events if e.startswith("REFUSED")], pg.events

    await _fail(job_1)
    assert await _failed(doc_id, tenant_id) == [], "stale marker from a superseded job"
    assert docs._extraction_blob(await _blob(doc_id, tenant_id)) == _PAGES_BLOB

    # The current attempt's failure is, of course, recorded.
    await _fail(job_2)
    assert await _failed(doc_id, tenant_id) == [pass_name]


async def test_a_superseded_job_cannot_clear_the_newer_extractions_failure() -> None:
    """The mirror case: job 2's pass really failed; job 1's same pass then
    finishes late and fine. Job 1 knows nothing about job 2's extraction."""
    deal_id, doc_id, tenant_id = await _seed_doc(
        "T12",
        extraction_data=_with_failures(
            docs.POST_PASS_AS_OF, docs.POST_PASS_USALI, docs.POST_PASS_VERIFICATION
        ),
    )
    job_1 = await _add_extraction(doc_id, deal_id, tenant_id, "2026-12-01 10:00:00")
    job_2 = await _add_extraction(doc_id, deal_id, tenant_id, "2026-12-01 10:05:00")
    everything = [
        docs.POST_PASS_VERIFICATION,
        docs.POST_PASS_USALI,
        docs.POST_PASS_AS_OF,
    ]

    async def _run_all(attempt_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            common = {"deal_id": deal_id, "tenant_id": tenant_id, "doc_id": doc_id}
            await docs._persist_verification_report(
                session,
                fields=[],
                extraction_data=_PAGES_BLOB,
                attempt_id=attempt_id,
                **common,
            )
            await docs._persist_usali_score(
                session,
                doc_type="T12",
                fields=_T12_FIELDS,
                attempt_id=attempt_id,
                **common,
            )
            assert await docs._persist_report_as_of(
                session,
                doc_type="T12",
                fields=_T12_FIELDS,
                attempt_id=attempt_id,
                **common,
            ) == (date(2025, 5, 31), "day")

    await _run_all(job_1)
    assert await _failed(doc_id, tenant_id) == everything
    await _run_all(job_2)
    assert await _failed(doc_id, tenant_id) == []


async def test_the_first_attempt_and_callers_outside_the_pipeline_are_not_guarded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No extraction_results row yet, or no attempt id at all (rescore-usali):
    nothing can have superseded the caller, so the record is written."""
    deal_id, doc_id, tenant_id = await _seed_doc("T12", extraction_data=_PAGES_BLOB)
    factory = get_session_factory()
    async with factory() as session:
        await docs._record_post_pass_failure(
            session,
            doc_id=doc_id,
            tenant_id=tenant_id,
            pass_name=docs.POST_PASS_USALI,
            attempt_id=str(uuid4()),
        )
    assert await _failed(doc_id, tenant_id) == [docs.POST_PASS_USALI]
    await _add_extraction(doc_id, deal_id, tenant_id, "2026-12-01 10:00:00")
    async with factory() as session:
        await docs._record_post_pass_failure(
            session,
            doc_id=doc_id,
            tenant_id=tenant_id,
            pass_name=docs.POST_PASS_AS_OF,
        )
    assert await _failed(doc_id, tenant_id) == [
        docs.POST_PASS_USALI,
        docs.POST_PASS_AS_OF,
    ]


# ───────────────────────── legacy / unknown / odd blobs ─────────────────────────


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "{}",
        {},
        {"pages": []},
        json.dumps({"error_kind": "timeout", "error_message": "x"}),
        "not json",
        "[1, 2]",
        {"post_pass_failures": None},
        {"post_pass_failures": ["usali_score"]},
        {"post_pass_failures": {}},
    ],
)
def test_a_document_with_no_record_reports_no_failed_pass(raw: Any) -> None:
    """Every document processed before FON-77 looks like one of these."""
    assert docs.failed_post_passes(raw) == []


def test_failed_passes_come_back_in_pipeline_order_and_ignore_unknown_names() -> None:
    raw = {
        "post_pass_failures": {
            "report_as_of": {},
            "something_else": {},
            "verification_report": {},
            "usali_score": {},
        }
    }
    assert docs.failed_post_passes(raw) == [
        "verification_report",
        "usali_score",
        "report_as_of",
    ]
    assert docs.failed_post_passes(json.dumps(raw)) == [
        "verification_report",
        "usali_score",
        "report_as_of",
    ]


async def test_a_blob_we_cannot_read_is_never_overwritten() -> None:
    _deal_id, doc_id, tenant_id = await _seed_doc("T12", extraction_data="not json")
    factory = get_session_factory()
    async with factory() as session:
        await docs._record_post_pass_failure(
            session,
            doc_id=doc_id,
            tenant_id=tenant_id,
            pass_name=docs.POST_PASS_USALI,
            exc=RuntimeError("x"),
        )
        await docs._clear_post_pass_failure(
            session,
            doc_id=doc_id,
            tenant_id=tenant_id,
            pass_name=docs.POST_PASS_USALI,
        )
    assert await _blob(doc_id, tenant_id) == "not json"


async def test_recording_is_scoped_to_the_tenant() -> None:
    _deal_id, doc_id, tenant_id = await _seed_doc("T12", extraction_data=_PAGES_BLOB)
    factory = get_session_factory()
    async with factory() as session:
        await docs._record_post_pass_failure(
            session,
            doc_id=doc_id,
            tenant_id=str(uuid4()),
            pass_name=docs.POST_PASS_USALI,
            exc=RuntimeError("x"),
        )
    assert await _failed(doc_id, tenant_id) == []


# ───────────────────────────── the API ─────────────────────────────


async def test_the_documents_api_carries_failed_passes() -> None:
    from httpx import ASGITransport, AsyncClient

    from app.config import get_settings
    from app.main import app

    tenant = str(get_settings().DEFAULT_TENANT_ID)
    deal_id, failed_doc, _ = await _seed_doc(
        "T12",
        tenant_id=tenant,
        extraction_data={
            **_PAGES_BLOB,
            docs.POST_PASS_FAILURES_KEY: {
                docs.POST_PASS_AS_OF: {"error": "X"},
                docs.POST_PASS_USALI: {"error": "X"},
            },
        },
    )
    factory = get_session_factory()
    clean_doc, legacy_doc = str(uuid4()), str(uuid4())
    async with factory() as session:
        for doc_id, blob in ((clean_doc, json.dumps(_PAGES_BLOB)), (legacy_doc, None)):
            await session.execute(
                text(
                    "INSERT INTO documents (id, deal_id, tenant_id, filename, "
                    "doc_type, status, uploaded_at, extraction_data) "
                    "VALUES (:id, :deal, :tenant, :fn, 'T12', 'EXTRACTED', :ts, :blob)"
                ),
                {
                    "id": doc_id,
                    "deal": deal_id,
                    "tenant": tenant,
                    "fn": f"{doc_id}.pdf",
                    "ts": "2026-12-01 00:00:00",
                    "blob": blob,
                },
            )
        await session.commit()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        r = await client.get(f"/deals/{deal_id}/documents")
    assert r.status_code == 200, r.text
    by_id = {d["id"]: d for d in r.json()}
    assert by_id[failed_doc]["failed_passes"] == ["usali_score", "report_as_of"]
    assert by_id[clean_doc]["failed_passes"] == []
    assert by_id[legacy_doc]["failed_passes"] == []
    # A failed PASS is not a failed EXTRACTION: no typed extraction error.
    assert by_id[failed_doc]["status"] == "EXTRACTED"
    assert by_id[failed_doc]["error_kind"] is None


async def test_rescore_usali_clears_a_recorded_usali_failure() -> None:
    """``POST .../rescore-usali`` writes the score itself (it does not go
    through ``_persist_usali_score``), so it clears the record itself."""
    from httpx import ASGITransport, AsyncClient

    from app.config import get_settings
    from app.main import app

    tenant = str(get_settings().DEFAULT_TENANT_ID)
    deal_id, doc_id, _ = await _seed_doc(
        "T12",
        tenant_id=tenant,
        extraction_data={
            **_PAGES_BLOB,
            docs.POST_PASS_FAILURES_KEY: {
                docs.POST_PASS_USALI: {"error": "X"},
                docs.POST_PASS_CRITIC: {"error": "X"},
            },
        },
    )
    factory = get_session_factory()
    async with factory() as session:
        await session.execute(
            text(
                "INSERT INTO extraction_results (id, document_id, deal_id, "
                "tenant_id, fields, confidence_report, agent_version, created_at) "
                "VALUES (:id, :doc, :deal, :tenant, :fields, '{}', 'test', :ts)"
            ),
            {
                "id": str(uuid4()),
                "doc": doc_id,
                "deal": deal_id,
                "tenant": tenant,
                "fields": json.dumps(_T12_FIELDS),
                "ts": "2026-12-01 00:00:00",
            },
        )
        await session.commit()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        r = await client.post(f"/deals/{deal_id}/documents/{doc_id}/rescore-usali")
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True, r.json()
    # USALI and the as-of date both ran cleanly; the critic did not run.
    assert await _failed(doc_id, tenant) == [docs.POST_PASS_CRITIC]
