"""FON-66 — partnership waterfall terms + per-tier override wiring.

Slice A makes the promote waterfall editable from the Partnership tab via
indexed scalar overrides (``partnership.waterfall.<idx>.<field>``). These
tests cover the split-derivation that keeps a single-field edit valid, the
path parser, tier count / tombstones, and the dollar waterfall.

B5 (go-live audit, 2026-10-30): production no longer seeds the Kimpton Angler
promote stack. These tests build on the Kimpton DEAL's own tier terms (the
test fixture ``KIMPTON_PARTNERSHIP_TERMS``) with each test's per-index entries
layered on top — the shape a partnership document plus analyst edits give the
builder (``_build``).
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.engines.partnership import PartnershipEngine, PartnershipInputExt
from app.services.engine_runner import (
    _MAX_PARTNERSHIP_TIERS,
    _build_partnership_waterfall,
    _coerce_override_flag,
    _parse_partnership_override_path,
    _parse_partnership_tombstone_path,
    _resolve_partnership_tier_count,
    _tier_is_tombstoned,
)
from tests.fixtures.kimpton_seed import KIMPTON_PARTNERSHIP_TERMS

_KIMPTON_TIERS: dict[int, dict[str, float]] = KIMPTON_PARTNERSHIP_TERMS[
    "partnership_waterfall_overrides"
]
_KIMPTON_WATERFALL_REFERENCE = tuple(_KIMPTON_TIERS[i] for i in sorted(_KIMPTON_TIERS))


def _with_kimpton(overrides: dict | None) -> dict[int, dict]:
    """The Kimpton deal's tier terms with ``overrides`` layered per index (a
    single-side split entry replaces the pair, as an analyst edit does)."""
    merged = {i: dict(t) for i, t in _KIMPTON_TIERS.items()}
    for idx, ov in (overrides or {}).items():
        tier = merged.setdefault(idx, {})
        if "gp_split" in ov and "lp_split" not in ov:
            tier.pop("lp_split", None)
        if "lp_split" in ov and "gp_split" not in ov:
            tier.pop("gp_split", None)
        tier.update(ov)
    return merged


def _build(overrides: dict | None = None, tier_count=None):
    return _build_partnership_waterfall(_with_kimpton(overrides), tier_count)


def test_default_stack_is_kimpton_benchmark() -> None:
    wf = _build(None)
    assert len(wf) == len(_KIMPTON_WATERFALL_REFERENCE) == 6
    # Preferred tier: 0% GP / 100% LP at the 10% hurdle.
    assert (wf[0].hurdle_rate, wf[0].gp_split, wf[0].lp_split) == (0.10, 0.0, 1.0)
    # Top promote band: 50/50 above 30%.
    assert (wf[5].gp_split, wf[5].lp_split) == (0.50, 0.50)
    # Every tier's splits sum to 1.0 (WaterfallTier validator invariant).
    for t in wf:
        assert round(t.gp_split + t.lp_split, 6) == 1.0


def test_gp_split_override_derives_lp_split() -> None:
    wf = _build({1: {"gp_split": 0.30}})
    assert wf[1].gp_split == 0.30
    assert wf[1].lp_split == 0.70  # derived, keeps the sum at 1.0


def test_lp_split_override_derives_gp_split() -> None:
    wf = _build({2: {"lp_split": 0.60}})
    assert wf[2].lp_split == 0.60
    assert wf[2].gp_split == 0.40


def test_hurdle_override_leaves_splits_at_seed() -> None:
    wf = _build({3: {"hurdle_rate": 0.22}})
    assert wf[3].hurdle_rate == 0.22
    assert (wf[3].gp_split, wf[3].lp_split) == (0.25, 0.75)


def test_both_splits_override_uses_analyst_values() -> None:
    wf = _build({4: {"gp_split": 0.35, "lp_split": 0.65}})
    assert (wf[4].gp_split, wf[4].lp_split) == (0.35, 0.65)


def test_parse_override_path() -> None:
    assert _parse_partnership_override_path(
        "partnership.waterfall.3.gp_split"
    ) == (3, "gp_split")
    assert _parse_partnership_override_path("partnership.waterfall.3.bogus") is None
    assert _parse_partnership_override_path("debt_stack.tranches.0.rate_pct") is None
    assert _parse_partnership_override_path("partnership.waterfall.x.gp_split") is None


def test_engine_runs_on_default_stack() -> None:
    eng = PartnershipEngine()
    out = eng.run(
        PartnershipInputExt(
            deal_id=uuid4(),
            total_equity=10_000_000,
            gp_equity_pct=0.10,
            lp_equity_pct=0.90,
            pref_rate=0.10,
            waterfall=_build(None),
            cash_flows=[1_000_000, 1_500_000, 2_000_000, 2_500_000, 15_000_000],
        )
    )
    # GP earns a promote above its pro-rata; LP clears its preferred.
    assert out.gp.irr > out.lp.irr
    assert out.promote_amount > 0
    assert out.gp.contributed_equity == pytest.approx(1_000_000)
    assert out.lp.contributed_equity == pytest.approx(9_000_000)


# ─────────────── FON-72 dollar waterfall + GP catch-up ───────────────


def _annual_input(catch_up: bool = False) -> PartnershipInputExt:
    return PartnershipInputExt(
        deal_id=uuid4(),
        total_equity=10_000_000,
        gp_equity_pct=0.10,
        lp_equity_pct=0.90,
        pref_rate=0.08,
        waterfall=_build(None),
        cash_flows=[1_000_000, 1_500_000, 2_000_000, 2_500_000, 15_000_000],
        catch_up=catch_up,
    )


def test_dollar_tiers_reconcile_to_total() -> None:
    """The 'Allocation of Projected Proceeds' rows must sum to every dollar
    distributed — the tab's 'Reconciles' badge reads this."""
    out = PartnershipEngine().run(_annual_input())
    assert out.tier_allocations, "no dollar tiers emitted"
    tier_sum = sum(t.total_amount for t in out.tier_allocations)
    distributed = out.gp.distributions + out.lp.distributions
    assert tier_sum == pytest.approx(distributed, rel=1e-9, abs=1.0)
    assert out.total_distributable == pytest.approx(distributed)
    assert out.reconciles is True
    # Each row's total equals gp + lp.
    for t in out.tier_allocations:
        assert t.total_amount == pytest.approx(t.gp_amount + t.lp_amount)
    # Return of Capital + Preferred rows are present (annual path decomposes them).
    kinds = {t.kind for t in out.tier_allocations}
    assert "return_of_capital" in kinds
    assert "preferred" in kinds


def test_catch_up_tier_present_when_set() -> None:
    """catch_up=True adds a GP Catch-Up tier row (100% to GP) and still
    reconciles to the total distributed."""
    out = PartnershipEngine().run(_annual_input(catch_up=True))
    catchup_rows = [t for t in out.tier_allocations if t.kind == "catch_up"]
    assert len(catchup_rows) == 1, "catch-up tier row missing when catch_up set"
    cu = catchup_rows[0]
    assert cu.label == "GP Catch-Up"
    assert cu.lp_amount == pytest.approx(0.0)  # catch-up is GP-only
    assert cu.gp_amount > 0
    assert out.catch_up_amount == pytest.approx(cu.gp_amount)
    # Still fully reconciled.
    assert out.reconciles is True


def test_catch_up_absent_by_default() -> None:
    """No catch-up row when catch_up is unset — default deals are unchanged."""
    out = PartnershipEngine().run(_annual_input(catch_up=False))
    assert not any(t.kind == "catch_up" for t in out.tier_allocations)
    assert out.catch_up_amount == pytest.approx(0.0)


# ─────────────── FON-66 Part A — variable promote-tier count ───────────────

_CASH_FLOWS = [1_000_000, 1_500_000, 2_000_000, 2_500_000, 15_000_000]


def _run_with(waterfall: list) -> "object":
    return PartnershipEngine().run(
        PartnershipInputExt(
            deal_id=uuid4(),
            total_equity=10_000_000,
            gp_equity_pct=0.10,
            lp_equity_pct=0.90,
            pref_rate=0.08,
            waterfall=waterfall,
            cash_flows=list(_CASH_FLOWS),
        )
    )


def _tier_tuples(wf: list) -> list[tuple]:
    return [(t.label, t.hurdle_rate, t.gp_split, t.lp_split) for t in wf]


def _terms(wf: list) -> list[tuple]:
    """A tier's terms without its label — labels are POSITIONAL (B5:
    ``promote_tier_label``), so a stack that loses a tier relabels the
    survivors while their terms stay put."""
    return [(t.hurdle_rate, t.gp_split, t.lp_split) for t in wf]


def test_resolve_tier_count_clamps() -> None:
    seed_len = len(_KIMPTON_WATERFALL_REFERENCE)
    assert _resolve_partnership_tier_count(None, _KIMPTON_TIERS) == seed_len  # carried
    assert _resolve_partnership_tier_count(None) == 0  # B5 — no terms, no tiers
    assert _resolve_partnership_tier_count(seed_len) == seed_len
    assert _resolve_partnership_tier_count(0) == 1  # floor
    assert _resolve_partnership_tier_count(-3) == 1
    assert _resolve_partnership_tier_count(999) == _MAX_PARTNERSHIP_TIERS  # ceil
    assert _resolve_partnership_tier_count("not-a-number", _KIMPTON_TIERS) == seed_len


def test_no_tier_count_is_byte_identical_default() -> None:
    """(a) No tier_count override → the seed-length default, unchanged.

    Passing ``None``, omitting the arg, or passing exactly the seed length all
    build the identical tier list AND the identical GP/LP dollar allocation.
    """
    seed_len = len(_KIMPTON_WATERFALL_REFERENCE)
    base = _build(None)  # legacy single-arg call
    assert _tier_tuples(_build(None, None)) == _tier_tuples(base)
    assert _tier_tuples(_build({}, seed_len)) == _tier_tuples(base)
    assert len(base) == seed_len

    # And the engine output is identical (same GP/LP dollars, same reconcile).
    out_default = _run_with(_build(None))
    out_count = _run_with(_build({}, seed_len))
    assert out_count.gp.distributions == pytest.approx(out_default.gp.distributions)
    assert out_count.lp.distributions == pytest.approx(out_default.lp.distributions)
    assert out_count.promote_amount == pytest.approx(out_default.promote_amount)
    assert out_count.reconciles is True and out_default.reconciles is True


def test_add_tier_builds_n_plus_one_and_reconciles() -> None:
    """(b) tier_count=N+1 with a complete new tier → N+1 tiers that reconcile."""
    seed_len = len(_KIMPTON_WATERFALL_REFERENCE)
    new_idx = seed_len  # first index beyond the seed
    overrides = {
        new_idx: {"hurdle_rate": 0.55, "gp_split": 0.60, "lp_split": 0.40},
    }
    wf = _build(overrides, seed_len + 1)
    assert len(wf) == seed_len + 1
    added = wf[-1]
    assert (added.hurdle_rate, added.gp_split, added.lp_split) == (0.55, 0.60, 0.40)
    assert round(added.gp_split + added.lp_split, 6) == 1.0

    out = _run_with(wf)
    distributed = out.gp.distributions + out.lp.distributions
    assert sum(t.total_amount for t in out.tier_allocations) == pytest.approx(
        distributed, rel=1e-9, abs=1.0
    )
    assert out.reconciles is True


def test_add_tier_derives_complement_from_single_split() -> None:
    """A beyond-seed tier with only a GP split derives its LP split (no fabrication
    of the whole tier — the analyst supplied hurdle + one split)."""
    seed_len = len(_KIMPTON_WATERFALL_REFERENCE)
    wf = _build(
        {seed_len: {"hurdle_rate": 0.60, "gp_split": 0.30}}, seed_len + 1
    )
    assert len(wf) == seed_len + 1
    assert (wf[-1].gp_split, wf[-1].lp_split) == (0.30, 0.70)


def test_remove_tier_drops_top_and_reconciles() -> None:
    """(c) tier_count=N-1 → the highest seed tier is dropped; still reconciles."""
    seed_len = len(_KIMPTON_WATERFALL_REFERENCE)
    full = _build(None)
    wf = _build(None, seed_len - 1)
    assert len(wf) == seed_len - 1
    # It is exactly the lowest N-1 tiers — the top tier is gone; the new top
    # tier is open-ended above the one below it.
    assert _terms(wf) == _terms(full)[: seed_len - 1]
    assert wf[-1].label == "Tier 5 (>25%)"

    out = _run_with(wf)
    distributed = out.gp.distributions + out.lp.distributions
    assert sum(t.total_amount for t in out.tier_allocations) == pytest.approx(
        distributed, rel=1e-9, abs=1.0
    )
    assert out.reconciles is True


def test_removal_ignores_orphaned_overrides() -> None:
    """Dropping the top tier ignores any override still sitting on that index —
    a lower count never revives it."""
    seed_len = len(_KIMPTON_WATERFALL_REFERENCE)
    top = seed_len - 1
    wf = _build({top: {"gp_split": 0.90}}, seed_len - 1)
    assert len(wf) == seed_len - 1
    # The 0.90-GP override lived on the now-dropped index; nothing carries it.
    assert all(t.gp_split != 0.90 for t in wf)


def test_incomplete_added_tier_is_omitted_not_fabricated() -> None:
    """A tier_count bump with an incomplete new tier does NOT invent values —
    the tier is omitted, so the built stack falls back to the completed tiers.

    Missing hurdle, missing both splits, or no overrides at all for the new
    index each yield a stack of exactly the seed length (the added index is a
    no-op until the analyst completes it)."""
    seed_len = len(_KIMPTON_WATERFALL_REFERENCE)
    new_idx = seed_len
    # No overrides at all for the new index.
    assert len(_build({}, seed_len + 1)) == seed_len
    # Hurdle present but no split → incomplete → omitted.
    assert (
        len(_build({new_idx: {"hurdle_rate": 0.55}}, seed_len + 1))
        == seed_len
    )
    # Split present but no hurdle → incomplete → omitted.
    assert (
        len(_build({new_idx: {"gp_split": 0.5}}, seed_len + 1))
        == seed_len
    )


def test_partial_incomplete_among_added_tiers() -> None:
    """Two added tiers where only the first is complete → seed_len + 1 tiers
    (the incomplete second index is omitted; no gap is fabricated)."""
    seed_len = len(_KIMPTON_WATERFALL_REFERENCE)
    overrides = {
        seed_len: {"hurdle_rate": 0.55, "gp_split": 0.60, "lp_split": 0.40},
        seed_len + 1: {"hurdle_rate": 0.60},  # incomplete — no split
    }
    wf = _build(overrides, seed_len + 2)
    assert len(wf) == seed_len + 1  # only the complete added tier is emitted


def test_invalid_added_tier_splits_omitted_not_crashed() -> None:
    """A beyond-seed tier whose explicit splits don't sum to 1.0 is omitted
    (WaterfallTier would reject it) rather than crashing the whole build."""
    seed_len = len(_KIMPTON_WATERFALL_REFERENCE)
    wf = _build(
        {seed_len: {"hurdle_rate": 0.55, "gp_split": 0.6, "lp_split": 0.6}},
        seed_len + 1,
    )
    assert len(wf) == seed_len  # bad tier dropped, seed intact


def test_tier_count_path_not_parsed_as_field() -> None:
    """The count key must not be mistaken for a per-tier field path, and any
    tier index (including beyond the seed) must parse as a field path."""
    assert _parse_partnership_override_path("partnership.waterfall.tier_count") is None
    assert _parse_partnership_override_path("partnership.waterfall.6.gp_split") == (
        6,
        "gp_split",
    )


# ─────────── FON-66 follow-up — remove ANY tier via per-index tombstones ───────────


def _hurdles(wf: list) -> list[float]:
    return [t.hurdle_rate for t in wf]


def _alloc_rows(out: "object") -> list[tuple]:
    return [(t.label, t.kind, t.gp_amount, t.lp_amount) for t in out.tier_allocations]  # type: ignore[attr-defined]


def test_no_tombstones_is_byte_identical_default() -> None:
    """(a) No tombstones → the identical tier list AND identical GP/LP dollars.

    Covers the pure default, an explicit ``removed: False`` (a cleared
    tombstone), an empty per-index dict, and the shipped Part A tier_count
    mechanism — none of them move by a byte."""
    seed_len = len(_KIMPTON_WATERFALL_REFERENCE)
    base = _build(None)
    assert _tier_tuples(_build({})) == _tier_tuples(base)
    assert _tier_tuples(_build({2: {}})) == _tier_tuples(base)
    assert _tier_tuples(_build({2: {"removed": False}})) == _tier_tuples(base)
    # Shipped tier_count deals are untouched by the tombstone work.
    assert _terms(_build({}, seed_len - 1)) == _terms(base)[: seed_len - 1]
    added = {seed_len: {"hurdle_rate": 0.55, "gp_split": 0.60, "lp_split": 0.40}}
    assert len(_build(added, seed_len + 1)) == seed_len + 1

    out_default = _run_with(base)
    out_cleared = _run_with(_build({2: {"removed": False}}))
    # Same inputs → bit-for-bit the same dollars (exact, not approx).
    assert out_cleared.gp.distributions == out_default.gp.distributions
    assert out_cleared.lp.distributions == out_default.lp.distributions
    assert out_cleared.promote_amount == out_default.promote_amount
    assert _alloc_rows(out_cleared) == _alloc_rows(out_default)
    assert out_default.reconciles is True


def test_remove_middle_tier_drops_exactly_that_tier_and_reconciles() -> None:
    """(b) Tombstone a MIDDLE seed tier → exactly that tier is gone; every
    survivor keeps its OWN hurdle/split (nothing shifts onto a neighbour's
    seed); hurdles stay ascending for the engine's sort; the dollar
    waterfall recomputes and still reconciles."""
    full = _tier_tuples(_build(None))
    wf = _build({1: {"removed": True}})
    assert len(wf) == len(full) - 1
    assert _terms(wf) == [t[1:] for t in full[:1] + full[2:]]
    assert full[1][1:] not in _terms(wf)
    assert _hurdles(wf) == sorted(_hurdles(wf))

    # A survivor's own override still applies at its new position — the
    # tier kept its identity (seed idx 3 → position 2) rather than being
    # re-seeded from the index it now occupies.
    wf2 = _build(
        {1: {"gp_split": 0.30}, 2: {"removed": True}, 3: {"hurdle_rate": 0.27}}
    )
    assert (wf2[1].hurdle_rate, wf2[1].gp_split, wf2[1].lp_split) == (0.15, 0.30, 0.70)
    assert (wf2[2].label, wf2[2].hurdle_rate, wf2[2].gp_split) == ("Tier 3 (to 27%)", 0.27, 0.25)
    assert len(wf2) == len(full) - 1

    out = _run_with(wf)
    distributed = out.gp.distributions + out.lp.distributions
    assert sum(t.total_amount for t in out.tier_allocations) == pytest.approx(
        distributed, rel=1e-9, abs=1.0
    )
    assert out.reconciles is True
    # The removed band never appears in the dollar waterfall …
    assert all(t.label != "Tier 2 (to 15%)" for t in out.tier_allocations)
    # … and the removal had a real effect: the 10–20% band now pays the GP
    # 25% instead of 20%, so the GP takes more than on the default stack.
    out_default = _run_with(_build(None))
    assert out.gp.distributions > out_default.gp.distributions
    assert out.lp.distributions < out_default.lp.distributions


def test_tombstone_at_or_beyond_tier_count_bound_is_inert() -> None:
    """tier_count stays the upper bound — a tombstone on an index the builder
    never visits changes nothing."""
    seed_len = len(_KIMPTON_WATERFALL_REFERENCE)
    trimmed = _tier_tuples(_build(None, seed_len - 1))
    assert _tier_tuples(
        _build({seed_len - 1: {"removed": True}}, seed_len - 1)
    ) == trimmed
    assert _tier_tuples(_build({40: {"removed": True}})) == _tier_tuples(
        _build(None)
    )


def test_remove_then_readd_never_resurrects_stale_values() -> None:
    """(c) Remove a mid tier, then +Add → the added tier is a NEW index at the
    bound; the tombstoned index stays out even when stale numeric overrides
    linger on it, and none of those values leak onto any survivor."""
    seed_len = len(_KIMPTON_WATERFALL_REFERENCE)
    overrides = {
        2: {"removed": True, "gp_split": 0.90, "hurdle_rate": 0.21},  # stale + tombstoned
        seed_len: {"hurdle_rate": 0.55, "gp_split": 0.60, "lp_split": 0.40},  # re-added
    }
    wf = _build(overrides, seed_len + 1)
    assert len(wf) == seed_len  # 6 seed − 1 removed + 1 added
    assert all(t.gp_split != 0.90 and t.hurdle_rate != 0.21 for t in wf)
    assert _tier_tuples(wf)[-1] == ("Tier 6 (>50%)", 0.55, 0.60, 0.40)
    assert "Tier 3 (to 20%)" not in [t.label for t in wf]
    assert _hurdles(wf) == sorted(_hurdles(wf))
    out = _run_with(wf)
    assert out.reconciles is True


def test_clearing_tombstone_restores_tier_explicitly() -> None:
    """Un-removing (``removed: False`` or the key gone) rebuilds the tier from
    its seed plus whatever overrides sit on that index — explicit, never a
    surprise. With the numeric overrides cleared (what the UI does on Remove)
    it is the pure seed tier again; an override deliberately left on the
    index applies once un-removed."""
    full = _tier_tuples(_build(None))
    assert _tier_tuples(_build({2: {"removed": False}})) == full
    assert _tier_tuples(_build({2: {"removed": "false"}})) == full
    wf = _build({2: {"removed": False, "gp_split": 0.30}})
    assert len(wf) == len(full)
    assert (wf[2].gp_split, wf[2].lp_split) == (0.30, 0.70)


def test_tombstoning_every_tier_keeps_floor_of_one() -> None:
    """The stack is never empty (``WaterfallTier`` list min_length=1 — the
    same floor tier_count has): tombstoning every index keeps exactly the
    lowest tier. Nothing is invented — it is the seed preferred tier."""
    seed_len = len(_KIMPTON_WATERFALL_REFERENCE)
    wf = _build({i: {"removed": True} for i in range(seed_len)})
    assert _tier_tuples(wf) == _tier_tuples(_build(None))[:1]
    assert _run_with(wf).reconciles is True


def test_tombstone_path_not_parsed_as_numeric_field() -> None:
    """(d) ``<idx>.removed`` is never a numeric tier field; the numeric fields
    and the count key are never tombstones; the flag coercion is strict enough
    that an unreadable value never removes a tier."""
    assert _parse_partnership_override_path("partnership.waterfall.2.removed") is None
    assert _parse_partnership_tombstone_path("partnership.waterfall.2.removed") == 2
    assert _parse_partnership_tombstone_path("partnership.waterfall.11.removed") == 11
    for p in (
        "partnership.waterfall.2.gp_split",
        "partnership.waterfall.2.hurdle_rate",
        "partnership.waterfall.2.lp_split",
        "partnership.waterfall.tier_count",
        "partnership.waterfall.x.removed",
        "partnership.waterfall.removed",
        "partnership.waterfall.2.removed.extra",
        "debt_stack.tranches.0.removed",
    ):
        assert _parse_partnership_tombstone_path(p) is None, p
    # Flag coercion.
    assert _coerce_override_flag(True) is True
    assert _coerce_override_flag("true") is True
    assert _coerce_override_flag(1) is True
    assert _coerce_override_flag(False) is False
    assert _coerce_override_flag("false") is False
    assert _coerce_override_flag(0) is False
    assert _coerce_override_flag("maybe") is None
    assert _coerce_override_flag(None) is None
    assert _coerce_override_flag([True]) is None
    assert _tier_is_tombstoned({"removed": True})
    assert not _tier_is_tombstoned({"removed": "no"})
    assert not _tier_is_tombstoned({"gp_split": 0.3})
    assert not _tier_is_tombstoned({})


# ─────────────── FON-67 (D3) — partner deficits are pro-rata capital calls ───────────────
#
# Sam: "Cash Flow identifies Additional equity required = ($1,868,774)…
# Partnership shows Additional contributions = $0." The annual waterfall gated
# every allocation on ``remaining > 0``, so a negative year appended $0 to both
# partners and the deficit vanished (partner IRR / EM overstated). Now a deficit
# year is funded by a dated pro-rata draw (by ownership split), added to
# unreturned capital (pref accrues on it) — mirroring ``_run_monthly``.
#
# The all-positive pins below are the EXACT floats the engine produces on the
# default (all-positive) path, so any arithmetic drift fails loudly.
#
# Re-pinned for FON-66 (Sam, 9-14 — MVP blocker): the previous pins captured
# the broken promote loop, which poured the ENTIRE exit-year residual through
# the first band a one-slice test did not clear ("Tier 2 (to 15%)" took every
# residual dollar; the preferred band and Tier 3 never appeared). The loop
# now pays each band only until the cumulative LP IRR reaches its hurdle and
# steps up, so the Year-5 residual walks Preferred (to 10%) → Tier 2 (to 15%)
# → Tier 3 (to 20%), where the LP IRR (19.7%) lands. Years 1–4 (all return
# of capital) and the structural rows are unchanged from the old pins.

_PIN_ALL_POSITIVE_PREF_08 = {
    "gp_irr": 0.2909951246245746,
    "lp_irr": 0.19685731394332207,
    "gp_em": 3.0294951361782654,
    "lp_em": 2.1078338737579703,
    "gp_dist": 3029495.1361782653,
    "lp_dist": 18970504.863821734,
    "promote": 980200.136377643,
    "gp_cf": [100000.0, 150000.0, 200000.0, 250000.0, 2329495.1361782653],
    "lp_cf": [900000.0, 1350000.0, 1800000.0, 2250000.0, 12670504.863821734],
    "tiers": [
        ("Return of Capital", 1000000.0, 9000000.0),
        ("Preferred Return", 280000.0, 2520000.0),
        ("Preferred (to 10%)", 0.0, 1507050.0019937754),
        ("Tier 2 (to 15%)", 694969.4532931626, 2779877.8131726505),
        ("Tier 3 (to 20%)", 1054525.682885103, 3163577.048655309),
    ],
}

_PIN_KIMPTON_REF_PREF_10 = {
    "gp_irr": 0.2955204044917759,
    "lp_irr": 0.19614502941165612,
    "gp_em": 3.0819951363837634,
    "lp_em": 2.102000540401804,
    "gp_dist": 3081995.1363837635,
    "lp_dist": 18918004.863616236,
    "promote": 969700.1365011849,
    "gp_cf": [100000.0, 150000.0, 200000.0, 250000.0, 2381995.1363837635],
    "lp_cf": [900000.0, 1350000.0, 1800000.0, 2250000.0, 12618004.863616236],
    "tiers": [
        ("Return of Capital", 1000000.0, 9000000.0),
        ("Preferred Return", 350000.0, 3150000.0),
        ("Preferred (to 10%)", 0.0, 877050.0011742115),
        ("Tier 2 (to 15%)", 694969.453290734, 2779877.813162936),
        ("Tier 3 (to 20%)", 1037025.6830930298, 3111077.049279089),
    ],
}


def _assert_pinned(out: object, pin: dict) -> None:
    # Exact equality on purpose — these are byte-identical pins, not tolerances.
    assert out.gp.irr == pin["gp_irr"]
    assert out.lp.irr == pin["lp_irr"]
    assert out.gp.equity_multiple == pin["gp_em"]
    assert out.lp.equity_multiple == pin["lp_em"]
    assert out.gp.distributions == pin["gp_dist"]
    assert out.lp.distributions == pin["lp_dist"]
    assert out.promote_amount == pin["promote"]
    assert out.gp_cash_flows == pin["gp_cf"]
    assert out.lp_cash_flows == pin["lp_cf"]
    assert [(t.label, t.gp_amount, t.lp_amount) for t in out.tier_allocations] == pin["tiers"]
    assert out.gp.contributed_equity == 1_000_000.0
    assert out.lp.contributed_equity == 9_000_000.0
    # Additive fields: zero on an all-positive series.
    assert out.gp_additional_contributions == 0.0
    assert out.lp_additional_contributions == 0.0
    assert out.total_contributions == 10_000_000.0
    assert out.reconciles is True


def test_all_positive_series_is_byte_identical_to_pre_deficit_fix() -> None:
    """(1) Exact-equality pin of the pre-change outputs on an all-positive
    annual series (pref 8%) — the default deal path is unchanged."""
    _assert_pinned(PartnershipEngine().run(_annual_input()), _PIN_ALL_POSITIVE_PREF_08)


def test_kimpton_reference_all_positive_annual_unchanged() -> None:
    """(3) Kimpton benchmark stack + 10% pref on an all-positive annual series
    — exact pre-change pin (the FON-67 reference deal is all-positive on the
    annual path)."""
    out = PartnershipEngine().run(
        PartnershipInputExt(
            deal_id=uuid4(),
            total_equity=10_000_000,
            gp_equity_pct=0.10,
            lp_equity_pct=0.90,
            pref_rate=0.10,
            waterfall=_build(None),
            cash_flows=list(_CASH_FLOWS),
        )
    )
    _assert_pinned(out, _PIN_KIMPTON_REF_PREF_10)


_DEFICIT = 1_868_774.0  # Sam's "Additional equity required" figure
_DEFICIT_SERIES = [1_200_000.0, -_DEFICIT, 1_500_000.0, 2_000_000.0, 15_000_000.0]


def test_deficit_year_is_funded_pro_rata_and_agrees_with_monthly() -> None:
    """(2) A negative year is a pro-rata capital call: the draw lands on both
    partners by ownership split, is reported as additional contributions, and
    the annual and monthly paths agree on the contributions."""
    wf = _build(None)
    annual = PartnershipEngine().run(
        PartnershipInputExt(
            deal_id=uuid4(),
            total_equity=10_000_000,
            gp_equity_pct=0.10,
            lp_equity_pct=0.90,
            pref_rate=0.10,
            waterfall=wf,
            cash_flows=list(_DEFICIT_SERIES),
        )
    )
    # The draw is split by ownership (10 / 90) and shows up as a NEGATIVE
    # partner cash flow in the deficit year — the deficit no longer vanishes.
    assert annual.gp_cash_flows[1] == pytest.approx(-_DEFICIT * 0.10)
    assert annual.lp_cash_flows[1] == pytest.approx(-_DEFICIT * 0.90)
    assert annual.gp_additional_contributions == pytest.approx(_DEFICIT * 0.10)
    assert annual.lp_additional_contributions == pytest.approx(_DEFICIT * 0.90)
    assert annual.total_contributions == pytest.approx(10_000_000 + _DEFICIT)
    # Contributed equity carries the draw; distributions are the positive flows only.
    assert annual.gp.contributed_equity == pytest.approx(1_000_000 + _DEFICIT * 0.10)
    assert annual.lp.contributed_equity == pytest.approx(9_000_000 + _DEFICIT * 0.90)
    assert annual.gp.distributions == pytest.approx(sum(v for v in annual.gp_cash_flows if v > 0))
    assert annual.lp.distributions == pytest.approx(sum(v for v in annual.lp_cash_flows if v > 0))
    assert annual.gp.equity_multiple == pytest.approx(
        annual.gp.distributions / annual.gp.contributed_equity
    )
    # Every distributed dollar is still accounted for by the tier rows.
    assert annual.reconciles is True
    assert annual.total_distributable == pytest.approx(
        annual.gp.distributions + annual.lp.distributions
    )
    # Provenance traces the additive fields and the contributed-equity chain.
    prov = annual.provenance
    assert prov["gp_additional_contributions"].value == pytest.approx(_DEFICIT * 0.10)
    assert prov["lp_additional_contributions"].value == pytest.approx(_DEFICIT * 0.90)
    assert prov["total_contributions"].value == pytest.approx(annual.total_contributions)
    assert any(
        i.traces_to == "lp_additional_contributions" for i in prov["lp.contributed_equity"].inputs
    )

    # Carrying the deficit MUST lower the partner returns vs. the old
    # "deficit vanished" treatment (same series with the deficit year zeroed).
    vanished = PartnershipEngine().run(
        PartnershipInputExt(
            deal_id=uuid4(),
            total_equity=10_000_000,
            gp_equity_pct=0.10,
            lp_equity_pct=0.90,
            pref_rate=0.10,
            waterfall=wf,
            cash_flows=[1_200_000.0, 0.0, 1_500_000.0, 2_000_000.0, 15_000_000.0],
        )
    )
    assert annual.lp.irr < vanished.lp.irr
    assert annual.gp.irr < vanished.gp.irr
    assert annual.lp.equity_multiple < vanished.lp.equity_multiple

    # Monthly path on the same dated flows: same draw, same split, same totals.
    mcf = [0.0] * 61
    mcf[0] = -10_000_000.0
    mcf[12] = 1_200_000.0
    mcf[24] = -_DEFICIT
    mcf[36] = 1_500_000.0
    mcf[48] = 2_000_000.0
    mcf[60] = 15_000_000.0
    monthly = PartnershipEngine().run(
        PartnershipInputExt(
            deal_id=uuid4(),
            total_equity=10_000_000,
            gp_equity_pct=0.10,
            lp_equity_pct=0.90,
            pref_rate=0.10,
            waterfall=wf,
            cash_flows=list(_DEFICIT_SERIES),
            period="monthly",
            cash_flows_monthly=mcf,
        )
    )
    assert monthly.gp_additional_contributions == pytest.approx(annual.gp_additional_contributions)
    assert monthly.lp_additional_contributions == pytest.approx(annual.lp_additional_contributions)
    assert monthly.total_contributions == pytest.approx(annual.total_contributions)
    assert monthly.gp.contributed_equity == pytest.approx(annual.gp.contributed_equity)
    assert monthly.lp.contributed_equity == pytest.approx(annual.lp.contributed_equity)
    # FON-66 — the monthly stream carries the dated draw at month 24; the
    # ``gp_cash_flows`` field is the hold-year roll-up on both paths, so the
    # Year 2 bucket is the same draw.
    assert monthly.gp_cash_flows_monthly[24] == pytest.approx(annual.gp_cash_flows[1])
    assert monthly.lp_cash_flows_monthly[24] == pytest.approx(annual.lp_cash_flows[1])
    assert monthly.gp_cash_flows[1] == pytest.approx(annual.gp_cash_flows[1])
    assert monthly.lp_cash_flows[1] == pytest.approx(annual.lp_cash_flows[1])
    assert monthly.period == "monthly" and annual.period == "annual"
