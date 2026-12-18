"""The two cap tiles — Entry Cap and In-place (T-12) cap — as plain text.

QA round 6 (Sam): the IC deck carried no entry cap and no in-place cap
anywhere, while the memo PDF's Executive Summary printed both. The tile
logic (which label, which definition line, "n/a, <reason>" cells, the NOI
figure under the percent) lived inside ``memo_pdf`` as HTML-escaping
helpers. It lives here now, in plain text, so the deck and the memo print
the SAME words off the same ``investment_engine`` keys: the memo's helpers
wrap these and escape; the deck's tiles call them directly.

Rule reference: ``labels.ENTRY_BASIS_RULE`` (a-d). Nothing here derives a
figure — a cap the payload lacks is a typed refusal glyph, a cap that was
refused by design prints its reason, never a dash.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fondok_schemas.reasons import ReasonCode

from .labels import (
    ENTRY_NOI_BASIS,
    ENTRY_NOI_EARLIER_RUN_LABEL,
    ENTRY_NOI_PROJECTED_LABEL,
    T12_NOI_MISSING,
    entry_basis_is_earlier_run,
    entry_basis_is_projected,
    entry_cap_sub,
    entry_noi_disclosures,
    entry_noi_present,
    t12_noi_disclosure,
)
from .refusals import refuse

#: FON-122 (Sam, 2026-11-23 / 2026-11-26) — the Executive Summary's two cap
#: tiles: the entry cap on Year 1 with no closure and no displacement, NOI before the FF&E reserve; and the in-place cap
#: on the T-12's own NOI before reserve. The entry sub-line is the ONE basis
#: string (``labels.ENTRY_NOI_BASIS``; the web prints the same words) in the
#: same "<numerator> ÷ price" shape as the T-12 tile beside it.
ENTRY_CAP_DEFINITION = f"{ENTRY_NOI_BASIS} ÷ price"
#: The entry tile's definition when the payload carries NO entry NOI and the
#: cap was not refused (a pre-upgrade cap without its numerator): the formula
#: alone — no basis is said of a figure that is not there (rule a / b).
ENTRY_CAP_BARE_DEFINITION = "Entry NOI ÷ price"
IN_PLACE_CAP_LABEL = "In-place Cap (T-12)"
IN_PLACE_CAP_DEFINITION = "T-12 NOI before reserve ÷ price"
#: Review 2026-11-27 (findings 1 / 2) — a closed hotel's REFUSED entry cap:
#: the figure line points where the web tile does.
ENTRY_CAP_REFUSED_SUB = "See Yield on Cost"
#: The short figure label under the entry tile ("Entry NOI $5.31M").
ENTRY_NOI_SHORT = "Entry NOI"
#: Why the in-place cap cell is a dash — the ONE refusal the T-12 tile records.
IN_PLACE_CAP_NO_T12 = "no T-12 NOI before reserve on the basis statement"
IN_PLACE_CAP_NO_PRICE = "no purchase price to divide the T-12 NOI by"

Formatter = Callable[[Any], str]


def entry_cap_refusal(inv: dict[str, Any]) -> str | None:
    """Why the entry cap reads "n/a": the dated T-12 flag (FON-122), "not yet
    open" or "no purchase price"; None when nothing refused it (a cap the
    payload simply lacks is a dash, not an n/a)."""
    out_of_date = inv.get("entry_cap_t12_out_of_date")
    if isinstance(out_of_date, str) and out_of_date:
        return out_of_date
    if inv.get("entry_cap_not_yet_open"):
        return "not yet open"
    if inv.get("entry_cap_no_price"):
        return "no purchase price"
    return None


def entry_cap_definition(inv: dict[str, Any]) -> str:
    """The entry tile's definition line — rule (b): the refusal reason first,
    else the projected / earlier-run sentence with the re-run ask, else the
    FON-122 basis ÷ price for a stamped entry NOI — and the bare "Entry NOI ÷
    price" when there is no figure to say a basis of."""
    return entry_cap_sub(inv, ENTRY_CAP_DEFINITION if entry_noi_present(inv) else ENTRY_CAP_BARE_DEFINITION)


def noi_behind(
    label: str, value: Any, concept: str, what: str, fmt_usd_m: Formatter, *, absent: str | None = None
) -> str:
    """The dollar figure a cap tile is struck on, under the percent ("Entry NOI
    $5.31M" / "T-12 NOI $4.18M") — never derived back from the cap.

    ``absent`` names an absence BY DESIGN (the cap was refused; the deal has
    no twelve-month statement): the short reason prints plainly and NO refusal
    is recorded — the cap cell beside it already carries the one that is right.
    Otherwise a figure the payload lacks is a dash recorded with the cap cell's
    own code (``no_source``; nothing was skipped, so never ``engine_skipped``)."""
    if absent is not None:
        return absent
    if value is None:
        return f"{label} " + refuse(ReasonCode.NO_SOURCE, f"no {what} on the export payload", concept)
    return f"{label} {fmt_usd_m(value)}"


def cap_disclosures(inv: dict[str, Any]) -> list[tuple[str, str]]:
    """FON-130 — ``(label, text)`` for the lines under the two cap tiles: why the
    entry NOI is not the T-12's, and where the T-12's own lines do not foot. The
    engine's sentences verbatim; empty on an earlier run."""
    out: list[tuple[str, str]] = []
    entry = entry_noi_disclosures(inv)
    if entry:
        out.append((ENTRY_NOI_SHORT, ". ".join(entry) + "."))
    gap = t12_noi_disclosure(inv)
    if gap:
        out.append(("T-12 NOI", gap + "."))
    return out


def entry_noi_behind(inv: dict[str, Any], fmt_usd_m: Formatter) -> str:
    """Under the entry-cap tile — rule (d): the entry NOI figure whenever it
    exists, named by its code, even when the cap beside it was refused; "See
    Yield on Cost" only when there is no figure and the cap was refused; else
    a ``no_source`` dash."""
    if entry_noi_present(inv):
        if entry_basis_is_projected(inv):
            label = ENTRY_NOI_PROJECTED_LABEL
        elif entry_basis_is_earlier_run(inv):
            label = ENTRY_NOI_EARLIER_RUN_LABEL
        else:
            label = ENTRY_NOI_SHORT
        return noi_behind(label, inv.get("entry_noi_usd"), "entry_noi", "entry NOI", fmt_usd_m)
    if entry_cap_refusal(inv) is not None:
        return noi_behind(ENTRY_NOI_SHORT, None, "entry_noi", "entry NOI", fmt_usd_m, absent=ENTRY_CAP_REFUSED_SUB)
    return noi_behind(ENTRY_NOI_SHORT, None, "entry_noi", "entry NOI", fmt_usd_m)


def t12_noi_behind(inv: dict[str, Any], fmt_usd_m: Formatter) -> str:
    """Under the in-place tile: the T-12's own NOI before reserve, or the plain
    "no twelve-month statement" (the cap cell beside it records the refusal)."""
    t12 = inv.get("t12_noi_before_reserve_usd")
    if t12 is None:
        return noi_behind("T-12 NOI", None, "t12_noi", "T-12 NOI before reserve", fmt_usd_m, absent=T12_NOI_MISSING)
    return noi_behind("T-12 NOI", t12, "t12_noi", "T-12 NOI before reserve", fmt_usd_m)


def entry_cap_cell(inv: dict[str, Any], fmt_pct: Formatter) -> str:
    """The entry-cap cell. FON-122: a closed hotel's ``entry_cap_rate_run_rate``
    or an open one's ``entry_cap_rate_year1_uw`` (the same basis under two
    keys); a refused cap prints "n/a, <reason>" in words, no refusal recorded.
    A cap the payload simply lacks is the formatter's ``no_source`` dash."""
    refused = entry_cap_refusal(inv)
    if refused is not None:
        return f"n/a, {refused}"
    if inv.get("entry_cap_rate_run_rate") is not None:
        return fmt_pct(inv.get("entry_cap_rate_run_rate"))
    return fmt_pct(inv.get("entry_cap_rate_year1_uw"))


def in_place_cap_cell(inv: dict[str, Any], fmt_pct: Formatter) -> str:
    """The in-place (T-12) cap cell: ``entry_cap_rate_t12`` or a reasoned dash —
    the basis statement states no NOI before reserve, or there is no price.
    This is the ONE refusal the T-12 tile records (``no_source``)."""
    cap = inv.get("entry_cap_rate_t12")
    if cap is None:
        detail = IN_PLACE_CAP_NO_T12 if inv.get("t12_noi_before_reserve_usd") is None else IN_PLACE_CAP_NO_PRICE
        return refuse(ReasonCode.NO_SOURCE, detail, "entry_cap_rate")
    return fmt_pct(cap)


__all__ = [
    "ENTRY_CAP_BARE_DEFINITION",
    "ENTRY_CAP_DEFINITION",
    "ENTRY_CAP_REFUSED_SUB",
    "ENTRY_NOI_SHORT",
    "IN_PLACE_CAP_DEFINITION",
    "IN_PLACE_CAP_LABEL",
    "IN_PLACE_CAP_NO_PRICE",
    "IN_PLACE_CAP_NO_T12",
    "cap_disclosures",
    "entry_cap_cell",
    "entry_cap_definition",
    "entry_cap_refusal",
    "entry_noi_behind",
    "in_place_cap_cell",
    "noi_behind",
    "t12_noi_behind",
]
