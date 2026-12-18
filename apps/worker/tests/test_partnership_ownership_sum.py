"""The GP and LP ownership shares are one split: they must add up to 100%.

Review follow-up (2026-12-17). The promote tiers used to rescale a pair that
did not add up while the capital draws and capital calls used it as entered, so
one run divided the same equity two ways. The pair is now checked once, where
the terms are resolved, and the engine is refused in plain words.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from fondok_schemas.partnership import WaterfallTier
from pydantic import ValidationError

from app.engines.partnership import (
    PartnershipEngine,
    PartnershipInputExt,
    ownership_sum_error,
)
from app.services.engine_runner import partnership_terms

_TIERS = {0: {"hurdle_rate": 0.12, "gp_split": 0.20, "lp_split": 0.80}}


def _base(**ownership: float) -> dict:
    return {"pref_rate": 0.08, "partnership_waterfall_overrides": _TIERS, **ownership}


def test_the_sentence_names_what_the_shares_add_up_to() -> None:
    assert ownership_sum_error(0.10, 0.80) == (
        "GP and LP ownership must add up to 100%. They add up to 90%."
    )
    assert ownership_sum_error(0.25, 0.80) == (
        "GP and LP ownership must add up to 100%. They add up to 105%."
    )
    assert ownership_sum_error(0.105, 0.80) == (
        "GP and LP ownership must add up to 100%. They add up to 90.5%."
    )


def test_rounding_is_not_a_refusal() -> None:
    assert ownership_sum_error(0.10, 0.90) is None
    assert ownership_sum_error(0.3333, 0.6667) is None
    assert ownership_sum_error(0.3333, 0.6666) is None  # 99.99%: rounding
    assert ownership_sum_error(0.333, 0.666) is not None  # 99.9%: a real gap


def test_terms_refuse_a_split_that_does_not_add_up() -> None:
    terms = partnership_terms(_base(gp_equity_pct=0.10, lp_equity_pct=0.80))
    assert not terms.applicable
    assert terms.carries_any  # the analyst has something to fix
    assert terms.missing == () and terms.incomplete == ()
    assert terms.refusal_message() == (
        "GP and LP ownership must add up to 100%. They add up to 90%."
    )


def test_terms_run_when_the_split_adds_up() -> None:
    terms = partnership_terms(_base(gp_equity_pct=0.10, lp_equity_pct=0.90))
    assert terms.applicable and terms.ownership_error is None


@pytest.mark.parametrize("side,other", [("gp_equity_pct", "lp_equity_pct"),
                                        ("lp_equity_pct", "gp_equity_pct")])
def test_one_stored_side_is_completed_by_its_complement(side: str, other: str) -> None:
    terms = partnership_terms(_base(**{side: 0.10}))
    assert terms.applicable
    assert getattr(terms, side) == 0.10
    assert getattr(terms, other) == pytest.approx(0.90)


def test_the_ownership_sentence_leads_when_other_terms_are_missing_too() -> None:
    terms = partnership_terms({"gp_equity_pct": 0.10, "lp_equity_pct": 0.80, "pref_rate": 0.08})
    assert terms.refusal_message() == (
        "GP and LP ownership must add up to 100%. They add up to 90%. "
        "Also, partnership terms incomplete on this deal: no promote tiers"
    )


def _payload(gp: float, lp: float) -> dict:
    return dict(
        deal_id=uuid4(),
        total_equity=1_000_000.0,
        gp_equity_pct=gp,
        lp_equity_pct=lp,
        pref_rate=0.08,
        waterfall=[WaterfallTier(label="Tier 1", hurdle_rate=0.12, gp_split=0.2, lp_split=0.8)],
        cash_flows=[-200_000.0, 2_000_000.0],
    )


def test_the_engine_input_refuses_the_same_pair_in_the_same_words() -> None:
    with pytest.raises(ValidationError) as err:
        PartnershipInputExt(**_payload(0.10, 0.80))
    assert "GP and LP ownership must add up to 100%. They add up to 90%." in str(err.value)


def test_every_step_of_the_walk_uses_one_pair_of_shares() -> None:
    """A deficit year (a capital draw) followed by a promote: the GP's share of
    the draw, of the capital returned and of the pro rata remainder is the one
    ownership share, so the two partners' contributions add up to the equity
    drawn and the distributions add up to the cash distributed."""
    out = PartnershipEngine().run(PartnershipInputExt(**_payload(0.3333, 0.6666)))
    drawn = 1_000_000.0 + 200_000.0
    assert out.gp.contributed_equity + out.lp.contributed_equity == pytest.approx(drawn, abs=0.01)
    assert out.gp.contributed_equity / out.lp.contributed_equity == pytest.approx(0.3333 / 0.6666)
    assert out.gp.distributions + out.lp.distributions == pytest.approx(2_000_000.0, abs=0.01)


# ─────────────── a share stored as a percent, not a fraction ───────────────


def test_percent_style_pair_is_refused_by_range_not_as_ten_thousand_percent() -> None:
    """GP 10 / LP 90 used to read "They add up to 10000%"."""
    terms = partnership_terms(_base(gp_equity_pct=10, lp_equity_pct=90))
    assert not terms.applicable and terms.carries_any
    assert terms.refusal_message() == (
        "GP ownership must be between 0% and 100%. LP ownership must be between 0% and 100%."
    )
    assert "10000" not in terms.refusal_message()
    assert terms.stored_ownership == (10.0, 90.0)


def test_one_percent_style_side_is_refused_and_no_negative_complement_is_derived() -> None:
    """GP 10 alone used to become LP -9 and fail as a run error."""
    terms = partnership_terms(_base(gp_equity_pct=10))
    assert not terms.applicable and terms.carries_any
    assert terms.refusal_message() == "GP ownership must be between 0% and 100%."
    assert terms.lp_equity_pct is None  # never 1 - 10
    assert terms.stored_ownership == (10.0, None)
    lp_only = partnership_terms(_base(lp_equity_pct=-0.2))
    assert lp_only.refusal_message() == "LP ownership must be between 0% and 100%."
    assert lp_only.gp_equity_pct is None


def test_a_valid_split_reports_no_stored_ownership() -> None:
    assert partnership_terms(_base(gp_equity_pct=0.10, lp_equity_pct=0.90)).stored_ownership is None
    assert partnership_terms(_base(gp_equity_pct=0.0, lp_equity_pct=1.0)).applicable
    # The values that fail to add up are reported as stored, not as a complement.
    assert partnership_terms(_base(gp_equity_pct=0.10, lp_equity_pct=0.85)).stored_ownership == (0.10, 0.85)
