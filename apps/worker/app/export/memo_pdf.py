"""IC memo PDF builder.

Renders a 2-5 page Investment Committee memo PDF from a memo dict +
engine outputs dict. Uses WeasyPrint for clean HTML→PDF with CSS support
(see https://doc.courtbouillon.org/weasyprint/).

WeasyPrint requires system libraries: cairo, pango, gdk-pixbuf, and
libffi. On macOS:
    brew install cairo pango gdk-pixbuf libffi
On Debian/Ubuntu:
    apt-get install -y libcairo2 libpango-1.0-0 libpangoft2-1.0-0

──────────────────────────────────────────────────────────────────────
Wave 3 W3.4 — IC memo refresh.

The legacy memo (pre-Wave-2) only carried Executive Summary, Investment
Thesis, Highlights/Risks, Sources & Uses, Returns and Variance. Wave 2
shipped seven new analytical artifacts (revenue segmentation, structured
PIP displacement, three-bucket capex, op-ratio precedence, pricing
sensitivity grid, max-price solver and LOI draft) plus the 3-yr
historical baseline. None of those landed in the exported memo, so an
analyst clicking "Export memo" got a stale view.

This module now pulls every Wave 2 artifact into the memo. Each section
is **conditional** — it renders only when its data is present on the
``model`` dict, so a barebones deal still produces a clean memo.

Section catalog (in render order):

    1.  Header (recommendation chip, Model/Data Readiness, deal stage)
    2.  Executive Summary + Thesis + Recommendation paragraphs
    3.  KPI tiles (RevPAR, NOI, Cap Rate, IRR)
    4.  Highlights / Risks two-col
    5.  Revenue Mix              — when ``model["segments_by_year"]`` is set
    6.  Renovation Plan          — when ``model["pip_displacement"]`` is set
    7.  Historical Baseline Walk — when ``model["historical_baseline"]`` set
    8.  Sources & Uses + Returns Summary two-col
    9.  Capital Plan (3-bucket)  — when ``model["capex_schedule"]`` is set
    10. Op-Ratio Provenance      — when ``model["op_ratio_provenance"]`` set
    11. Pricing Sensitivity Grid — when ``model["sensitivity_grid"]`` set
    12. Max-Price Findings       — when ``model["max_price"]`` is set
    13. Variance Disclosure (existing section)
    14. LOI Draft Appendix       — when ``model["loi_draft"]`` is set
    15. Footer (documents reviewed, engines run, drafted-by stamp)

All new sections are pure HTML inline (no new files). Source-tagged where
the underlying data carries provenance (op-ratio precedence renders the
winning source chip per line; segments callout flags ≥15% OTA channel
cost).
"""

from __future__ import annotations

import html
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fondok_schemas.reasons import REFUSAL_GLYPH, ReasonCode

from .cap_tiles import (
    ENTRY_CAP_BARE_DEFINITION,
    ENTRY_CAP_DEFINITION,
    ENTRY_CAP_REFUSED_SUB,
    ENTRY_NOI_SHORT,
    IN_PLACE_CAP_DEFINITION,
    IN_PLACE_CAP_LABEL,
    IN_PLACE_CAP_NO_PRICE,
    IN_PLACE_CAP_NO_T12,
    entry_cap_cell,
    entry_cap_definition,
    entry_cap_refusal,
    entry_noi_behind,
    in_place_cap_cell,
    noi_behind,
    t12_noi_behind,
)
from .labels import (
    ENTRY_CAP_LABEL,
    EXIT_SCHEDULE_COLUMNS,
    EXIT_SCHEDULE_NO_RETURNS_NOTE,
    EXIT_SCHEDULE_STALE_NOTE,
    EXIT_SCHEDULE_TITLE,
    NOI_BEFORE_RESERVE_DEFINITION,
    NOI_HEADLINE_LABELS,
    SOLVER_STATUS_NOTE,
    entry_cap_label,
    exit_row_label,
    line_label,
    source_display,
)
from .memo_narrative import (
    NARRATIVE_EMPTY_DETAIL,
    fmt_currency,
    narrative_for,
    to_fixed,
)
from .memo_narrative import fmt_pct as fmt_pct_web
from .readiness import readiness_footer
from .refusals import (
    as_float,
    coerce_reason,
    collect_refusals,
    distinct_codes,
    fmt_int,
    fmt_mult,
    fmt_pct,
    fmt_usd,
    fmt_usd_m,
    reason_explanation,
    reason_label,
    refuse,
    sum_strict,
    unavailable,
)

# WeasyPrint must be importable. We import lazily inside build_memo_pdf
# so module import doesn't blow up when system libs are missing.


# Formatters / numeric helpers are the shared refusal-aware ones in
# :mod:`app.export.refusals` (memo precision: 2 dp percentages, $x.xxM).
_fmt_usd = fmt_usd
_fmt_usd_m = fmt_usd_m
_fmt_pct = fmt_pct
_fmt_mult = fmt_mult
_fmt_int = fmt_int


def _entry_cap_refusal(inv: dict[str, Any]) -> str | None:
    return entry_cap_refusal(inv)


def _entry_cap_definition(inv: dict[str, Any]) -> str:
    return entry_cap_definition(inv)


def _tile_usd_m(value: Any) -> str:
    return _fmt_usd_m(value)


def _tile_pct(value: Any) -> str:
    return _fmt_pct(value, code=ReasonCode.NO_SOURCE, concept="entry_cap_rate")


def _noi_behind(
    label: str, value: Any, concept: str, what: str, *, absent: str | None = None
) -> str:
    """HTML form of :func:`cap_tiles.noi_behind` (the refusal glyph and the
    figures carry no markup, so escaping the whole line is the same output)."""
    return html.escape(noi_behind(label, value, concept, what, _tile_usd_m, absent=absent))


def _entry_noi_behind(inv: dict[str, Any]) -> str:
    return html.escape(entry_noi_behind(inv, _tile_usd_m))


def _t12_noi_behind(inv: dict[str, Any]) -> str:
    return html.escape(t12_noi_behind(inv, _tile_usd_m))


def _entry_cap_cell(inv: dict[str, Any]) -> str:
    return html.escape(entry_cap_cell(inv, _tile_pct))


def _in_place_cap_cell(inv: dict[str, Any]) -> str:
    return html.escape(in_place_cap_cell(inv, _tile_pct))


_as_float = as_float
_sum_strict = sum_strict


CSS = """
@page {
    size: Letter;
    margin: 0.5in 0.6in;
    @bottom-left {
        content: "Fondok AI · Investment Committee Memorandum";
        font-size: 8pt;
        color: #6B7280;
    }
    @bottom-right {
        content: "Page " counter(page) " of " counter(pages);
        font-size: 8pt;
        color: #6B7280;
    }
}
* { box-sizing: border-box; }
body {
    font-family: -apple-system, "Helvetica Neue", Helvetica, Arial, sans-serif;
    font-size: 9.5pt;
    color: #111827;
    line-height: 1.45;
    margin: 0;
}
.header {
    background: #1F2937;
    color: white;
    padding: 14pt 16pt;
    margin: 0 0 14pt 0;
    border-radius: 4pt;
}
.header .label {
    font-size: 8pt;
    text-transform: uppercase;
    letter-spacing: 0.08em;
    color: #F59E0B;
    font-weight: 600;
}
.header h1 {
    font-size: 18pt;
    margin: 4pt 0 2pt 0;
    color: white;
}
.header .meta {
    font-size: 9pt;
    color: #D1D5DB;
}
.badges {
    margin-top: 6pt;
}
.badge {
    display: inline-block;
    background: rgba(255,255,255,0.12);
    color: white;
    padding: 2pt 8pt;
    border-radius: 99pt;
    font-size: 8pt;
    margin-right: 4pt;
    font-weight: 600;
}
.badge.ok { background: #10B981; }
.badge.warn { background: #F59E0B; }
.badge.amber { background: #F59E0B; }
.badge.red { background: #DC2626; }
.badge.muted { background: #6B7280; }
h2 {
    font-size: 11pt;
    color: #111827;
    border-bottom: 1pt solid #E5E7EB;
    padding-bottom: 3pt;
    margin: 14pt 0 6pt 0;
}
h3.sub {
    font-size: 10pt;
    color: #1F2937;
    margin: 10pt 0 4pt 0;
}
.exec p {
    margin: 0 0 6pt 0;
    color: #374151;
}
.metrics {
    display: flex;
    gap: 6pt;
    margin: 8pt 0 14pt 0;
}
.metric {
    flex: 1;
    border: 1pt solid #E5E7EB;
    border-radius: 4pt;
    padding: 8pt;
    text-align: center;
}
.metric .k { font-size: 7.5pt; color: #6B7280; text-transform: uppercase; letter-spacing: 0.06em; }
.metric .v { font-size: 14pt; font-weight: 700; color: #1F2937; margin-top: 3pt; }
.metric .d { font-size: 6.5pt; color: #9CA3AF; margin-top: 2pt; line-height: 1.3; }
.metric .s { font-size: 7pt; color: #6B7280; margin-top: 2pt; }
.two-col {
    display: flex;
    gap: 10pt;
    margin: 8pt 0;
}
.col {
    flex: 1;
    border-radius: 4pt;
    padding: 10pt 12pt;
}
.col.highlights {
    background: #ECFDF5;
    border-left: 3pt solid #10B981;
}
.col.risks {
    background: #FFFBEB;
    border-left: 3pt solid #F59E0B;
}
.col h3 {
    margin: 0 0 6pt 0;
    font-size: 10pt;
    color: #111827;
}
.col ul {
    margin: 0;
    padding-left: 14pt;
    font-size: 9pt;
}
.col li { margin-bottom: 3pt; color: #374151; }
table.mini {
    width: 100%;
    border-collapse: collapse;
    font-size: 9pt;
    margin: 6pt 0;
}
table.mini th, table.mini td {
    text-align: left;
    padding: 4pt 6pt;
    border-bottom: 1pt solid #E5E7EB;
}
/* QA round 6 (Sam): the exit-year table split a row across pages. */
table.mini tr { break-inside: avoid; page-break-inside: avoid; }
table.mini thead { display: table-header-group; }
table.mini th {
    background: #F3F4F6;
    color: #374151;
    font-weight: 600;
    font-size: 8pt;
    text-transform: uppercase;
    letter-spacing: 0.04em;
}
table.mini td.num { text-align: right; font-variant-numeric: tabular-nums; }
table.mini tr.total td {
    background: #FEF3C7;
    font-weight: 700;
}
table.mini tr.ota-flag td {
    background: #FEF3C7;
}
.footer-note {
    font-size: 8pt;
    color: #6B7280;
    margin-top: 10pt;
    border-top: 1pt solid #E5E7EB;
    padding-top: 6pt;
}
.cite { font-size: 7.5pt; color: #6B7280; margin-top: 2pt; }
.section-grid {
    display: flex;
    gap: 10pt;
    margin: 8pt 0;
}
.section-grid > div { flex: 1; }

/* ──────── Wave 2 section styling ──────── */
.callout {
    border-left: 3pt solid #2563EB;
    background: #EFF6FF;
    padding: 8pt 12pt;
    border-radius: 4pt;
    margin: 6pt 0 10pt 0;
    font-size: 9pt;
    color: #1E3A8A;
}
.callout strong { color: #1E3A8A; }
.callout.warn {
    border-left-color: #F59E0B;
    background: #FFFBEB;
    color: #92400E;
}
.callout.warn strong { color: #92400E; }
.callout.success {
    border-left-color: #10B981;
    background: #ECFDF5;
    color: #065F46;
}
.callout.success strong { color: #065F46; }

table.grid {
    border-collapse: collapse;
    margin: 6pt 0;
    font-size: 8.5pt;
    width: 100%;
}
table.grid th, table.grid td {
    border: 1pt solid #D1D5DB;
    padding: 4pt 5pt;
    text-align: center;
    font-variant-numeric: tabular-nums;
}
table.grid th {
    background: #1F2937;
    color: white;
    font-weight: 600;
    font-size: 7.5pt;
    text-transform: uppercase;
    letter-spacing: 0.04em;
}
table.grid td.axis {
    background: #F3F4F6;
    color: #374151;
    font-weight: 600;
}
table.grid td.cell-green { background: #BBF7D0; color: #065F46; font-weight: 600; }
table.grid td.cell-amber { background: #FDE68A; color: #92400E; font-weight: 600; }
table.grid td.cell-red { background: #FECACA; color: #991B1B; font-weight: 600; }
.source-tag {
    display: inline-block;
    background: #E0E7FF;
    color: #3730A3;
    border-radius: 99pt;
    padding: 1pt 6pt;
    font-size: 7.5pt;
    font-weight: 600;
    letter-spacing: 0.02em;
    text-transform: uppercase;
}
.source-tag.t12 { background: #DCFCE7; color: #166534; }
.source-tag.portfolio { background: #DBEAFE; color: #1E40AF; }
.source-tag.cbre { background: #FEF3C7; color: #92400E; }
.source-tag.host { background: #E5E7EB; color: #374151; }
.source-tag.override { background: #FCE7F3; color: #9D174D; }
.source-tag.seed { background: #F3F4F6; color: #6B7280; }

/* LOI appendix — markdown-rendered body */
.loi-appendix {
    border-top: 2pt dashed #9CA3AF;
    margin-top: 16pt;
    padding-top: 10pt;
    font-size: 9pt;
}
.loi-appendix h1 {
    font-size: 13pt;
    margin: 6pt 0 10pt 0;
    color: #1F2937;
}
.loi-appendix h2 {
    font-size: 10pt;
    border-bottom: 0;
    margin: 10pt 0 4pt 0;
    color: #1F2937;
}
.loi-appendix p { margin: 0 0 6pt 0; }
.loi-appendix ul { margin: 4pt 0; padding-left: 16pt; }
.loi-appendix hr {
    border: 0;
    border-top: 1pt solid #E5E7EB;
    margin: 8pt 0;
}
"""


# ───────────────────────────────────────────────────────────────────────
# Wave 2 aggregator + per-section renderers.
# ───────────────────────────────────────────────────────────────────────


def _aggregate_wave2_for_memo(model: dict[str, Any]) -> dict[str, Any]:
    """Read Wave 2 engine outputs off the ``model`` dict into a clean shape.

    The memo builder is the only consumer for now; this helper keeps the
    extraction logic out of the template so the same dict can be cached
    and re-used (e.g. by the future ``model["wave2_memo_cache"]`` slot).

    Returns a dict with one key per memo section. Each key holds either
    the section's data (dict / list) OR ``None`` when the underlying
    engine hasn't been run for this deal. Downstream renderers treat
    ``None`` as "skip the section entirely" — that's how we keep the
    barebones-deal memo backward-compatible.
    """
    # ── Revenue segments ─────────────────────────────────────────────
    segments = None
    rev = model.get("revenue_engine") or {}
    seg_by_year = (
        model.get("segments_by_year")
        or rev.get("segments_by_year")
        or rev.get("segment_breakdown")
    )
    # Accept either a flat list (single-year) or a list of years carrying
    # a ``segment_breakdown`` key.
    if isinstance(seg_by_year, list) and seg_by_year:
        first = seg_by_year[0]
        if isinstance(first, dict) and "segment_breakdown" in first:
            # Year 1 segment breakdown is what the memo shows.
            year_one = next(
                (y for y in seg_by_year if y.get("year") == 1), seg_by_year[0]
            )
            segs = year_one.get("segment_breakdown") or []
            if segs:
                segments = list(segs)
        else:
            segments = list(seg_by_year)
    # A9 — which segment figures are platform defaults (live_payload).
    segment_provenance = model.get("segment_provenance")
    if not isinstance(segment_provenance, dict):
        segment_provenance = None

    # ── PIP displacement ─────────────────────────────────────────────
    pip = model.get("pip_displacement")
    pip_summary = None
    if pip and isinstance(pip, dict):
        # Treat ``closure_strategy == "none"`` as no PIP displacement
        # for memo purposes; the analyst left it as a placeholder.
        if pip.get("closure_strategy") and pip.get("closure_strategy") != "none":
            pip_summary = {
                "closure_strategy": pip.get("closure_strategy"),
                "schedule": pip.get("pct_rooms_offline_by_month") or [],
                "brand": pip.get("brand"),
                "revpar_index_post_reno": pip.get("revpar_index_post_reno"),
                "occupancy_recovery_months": pip.get("occupancy_recovery_months"),
                "y1_displacement_usd": pip.get("y1_displacement_usd"),
                "y2_recovery_curve": pip.get("y2_recovery_curve") or [],
            }

    # ── Capex 3-bucket schedule ──────────────────────────────────────
    capex_schedule = model.get("capex_schedule")
    if not capex_schedule or not isinstance(capex_schedule, list):
        capex_schedule = None

    # ── Op-ratio provenance — B2: present whenever the payload carries the
    # block, including the all-seed case (the block then carries a note).
    op_prov = model.get("op_ratio_provenance")
    if not isinstance(op_prov, dict) or not (
        op_prov.get("lines") or op_prov.get("note") or op_prov.get("synthesized_lines")
    ):
        op_prov = None

    # ── Pricing sensitivity grid ─────────────────────────────────────
    grid = model.get("sensitivity_grid")
    if not grid or not isinstance(grid, dict) or not grid.get("cells"):
        grid = None

    # ── Max-price result ─────────────────────────────────────────────
    max_price = model.get("max_price")
    if not max_price or not isinstance(max_price, dict):
        max_price = None

    # ── A3: why the pricing section is absent, when it is ───────────
    pricing_unavailable = model.get("pricing_unavailable")
    if not isinstance(pricing_unavailable, str) or not pricing_unavailable.strip():
        pricing_unavailable = None
    # ── EM-only deal: the grid has no IRR hurdle to sweep; the max price
    # still renders (solved against the EM target).
    grid_unavailable = model.get("sensitivity_grid_unavailable")
    if not isinstance(grid_unavailable, str) or not grid_unavailable.strip():
        grid_unavailable = None

    # ── Historical baseline + walk ───────────────────────────────────
    baseline = model.get("historical_baseline")
    if not baseline or not isinstance(baseline, dict) or not baseline.get("years"):
        baseline = None
    else:
        coverage = _as_float(baseline.get("coverage_pct"))
        if coverage is None or coverage <= 0:
            # Coverage 0 means no docs uploaded → suppress the section.
            baseline = None

    # ── LOI draft ────────────────────────────────────────────────────
    loi = model.get("loi_draft")
    if not loi or not isinstance(loi, dict) or not loi.get("rendered_markdown"):
        loi = None

    return {
        "segments": segments,
        "segment_provenance": segment_provenance,
        "pip": pip_summary,
        "capex_schedule": capex_schedule,
        "op_ratio_provenance": op_prov,
        "sensitivity_grid": grid,
        "max_price": max_price,
        "pricing_unavailable": pricing_unavailable,
        "grid_unavailable": grid_unavailable,
        "historical_baseline": baseline,
        "loi": loi,
    }


def _render_revenue_mix(
    segments: list[dict[str, Any]] | None,
    provenance: dict[str, Any] | None = None,
) -> str:
    """Render the Year-1 demand-segment mix table.

    Highlights any segment whose ``channel_cost_pct`` >= 15% (the OTA-heavy
    flag Sam asks IC analysts to surface in the memo body). A9 — when any
    segment figure rides on a platform default, the ``provenance`` note
    ("Platform default — no segmentation data on file: …") prints under it.
    """
    if not segments:
        return ""

    rows: list[str] = []
    ota_flagged = False
    for seg in segments:
        name = html.escape(
            str(seg["name"])
            if "name" in seg
            else refuse(
                ReasonCode.NO_SOURCE, "revenue segment has no name", "segment.name"
            )
        )
        mix = _as_float(seg.get("mix_pct"))
        net_rev = _as_float(seg.get("net_revenue"))
        channel_cost = _as_float(seg.get("channel_cost_pct"))
        flag = "ota-flag" if channel_cost is not None and channel_cost >= 0.15 else ""
        if flag:
            ota_flagged = True
        rows.append(
            f"<tr class='{flag}'>"
            f"<td>{name}</td>"
            f"<td class='num'>{_fmt_pct(mix, concept='segment.mix_pct')}</td>"
            f"<td class='num'>{_fmt_usd(net_rev, concept='segment.net_revenue')}</td>"
            f"<td class='num'>{_fmt_pct(channel_cost, concept='segment.channel_cost_pct')}</td>"
            f"</tr>"
        )

    ota_note = (
        "<div class='callout warn'><strong>Distribution drag.</strong> "
        "One or more segments carry >=15% channel cost &mdash; flagged amber "
        "for IC review.</div>"
        if ota_flagged
        else ""
    )

    note = (provenance or {}).get("note")
    source_note = (
        f"<div class='callout'><strong>Source:</strong> {html.escape(str(note))}</div>"
        if note
        else ""
    )
    return (
        "<h2>Revenue Mix (Y1)</h2>"
        + ota_note
        + "<table class='mini'>"
        "<thead><tr><th>Segment</th><th style='text-align:right'>Mix %</th>"
        "<th style='text-align:right'>Net Revenue</th>"
        "<th style='text-align:right'>Channel Cost</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
        + source_note
    )


def _render_pip_plan(pip: dict[str, Any] | None) -> str:
    """Render the Renovation Plan section.

    Includes closure strategy chip + month-by-month offline schedule +
    Y1 displacement $ + Y2 recovery curve. The schedule is rendered as
    inline pct chips so the table fits in a single PDF column.
    """
    if not pip:
        return ""

    _closure = pip.get("closure_strategy") or ""
    strategy_label = {
        "rolling": "Rolling",
        "full_closure": "Full Closure",
        "wing_by_wing": "Wing-by-Wing",
    }.get(_closure) or (
        str(_closure)
        if _closure
        else refuse(
            ReasonCode.NO_SOURCE,
            "PIP spec carries no closure strategy",
            "pip.closure_strategy",
        )
    )

    sched = pip.get("schedule") or []
    sched_html = "".join(
        f"<td class='num'>{_fmt_pct(p)}</td>" for p in sched
    ) or "<td class='num'>—</td>"

    months_header = "".join(
        f"<th>M{i+1}</th>" for i in range(len(sched) or 12)
    )

    y1_disp = pip.get("y1_displacement_usd")
    y2_curve = pip.get("y2_recovery_curve") or []
    y2_curve_html = (
        "<ul>"
        + "".join(
            f"<li>Month {i+1}: {_fmt_pct(v)} of baseline</li>"
            for i, v in enumerate(y2_curve[:4])
        )
        + "</ul>"
        if y2_curve
        else ""
    )

    brand = pip.get("brand") or refuse(
        ReasonCode.NO_SOURCE, "PIP spec carries no brand", "pip.brand"
    )
    recovery_months = pip.get("occupancy_recovery_months")
    recovery_txt = (
        f"{recovery_months} months"
        if recovery_months is not None
        else refuse(
            ReasonCode.NO_SOURCE,
            "PIP spec carries no occupancy recovery period",
            "pip.occupancy_recovery_months",
        )
    )
    revpar_uplift = _as_float(pip.get("revpar_index_post_reno"))

    return (
        "<h2>Renovation Plan</h2>"
        f"<div class='callout'>"
        f"<strong>Strategy:</strong> {html.escape(strategy_label)} "
        f"&middot; <strong>Brand:</strong> {html.escape(str(brand))} "
        f"&middot; <strong>Recovery:</strong> {recovery_txt} "
        f"&middot; <strong>Y2+ RevPAR uplift:</strong> "
        f"{_fmt_pct(None if revpar_uplift is None else revpar_uplift - 1.0, concept='pip.revpar_index_post_reno')}</div>"
        "<h3 class='sub'>Y1 Monthly Offline Schedule</h3>"
        "<table class='mini'>"
        f"<thead><tr>{months_header}</tr></thead>"
        f"<tbody><tr>{sched_html}</tr></tbody></table>"
        f"<p><strong>Y1 displacement:</strong> {_fmt_usd(y1_disp)}</p>"
        + (
            "<h3 class='sub'>Y2 Recovery Curve (first 4 months)</h3>"
            + y2_curve_html
            if y2_curve_html
            else ""
        )
    )


def _render_capex_plan(schedule: list[dict[str, Any]] | None) -> str:
    """Render the three-bucket capex table with year-by-year phasing.

    Buckets: PIP / Non-PIP FF&E / ROI investments. The ROI lift column is
    shown alongside the investment column so analysts can see the lift
    materializing one year after each project lands.
    """
    if not schedule:
        return ""

    rows = []
    cols: dict[str, list[float | None]] = {
        "pip_usd": [], "non_pip_usd": [], "roi_investment_usd": [],
        "roi_noi_lift_usd": [], "total_capex_usd": [],
    }
    for y in schedule:
        pip_v = _as_float(y.get("pip_usd"))
        non_v = _as_float(y.get("non_pip_usd"))
        roi_inv = _as_float(y.get("roi_investment_usd"))
        roi_lift = _as_float(y.get("roi_noi_lift_usd"))
        total = _as_float(y.get("total_capex_usd"))
        if total is None:
            total = _sum_strict(*[pip_v, non_v, roi_inv])
        for key, val in (
            ("pip_usd", pip_v), ("non_pip_usd", non_v), ("roi_investment_usd", roi_inv),
            ("roi_noi_lift_usd", roi_lift), ("total_capex_usd", total),
        ):
            cols[key].append(val)
        rows.append(
            f"<tr><td>Year {y.get('year', '?')}</td>"
            f"<td class='num'>{_fmt_usd(pip_v, concept='capex.pip')}</td>"
            f"<td class='num'>{_fmt_usd(non_v, concept='capex.non_pip')}</td>"
            f"<td class='num'>{_fmt_usd(roi_inv, concept='capex.roi_investment')}</td>"
            f"<td class='num'>{_fmt_usd(roi_lift, concept='capex.roi_noi_lift')}</td>"
            f"<td class='num'>{_fmt_usd(total, concept='capex.total')}</td></tr>"
        )
    # Column totals only when every year's bucket is stated.
    rows.append(
        "<tr class='total'><td>Total</td>"
        + "".join(
            f"<td class='num'>{_fmt_usd(_sum_strict(*cols[key]), concept=f'capex.{key}.total')}</td>"
            for key in ("pip_usd", "non_pip_usd", "roi_investment_usd",
                        "roi_noi_lift_usd", "total_capex_usd")
        )
        + "</tr>"
    )

    return (
        "<h2>Capital Plan (Three-Bucket)</h2>"
        "<table class='mini'>"
        "<thead><tr><th>Year</th>"
        "<th style='text-align:right'>PIP</th>"
        "<th style='text-align:right'>Non-PIP FF&amp;E</th>"
        "<th style='text-align:right'>ROI Investment</th>"
        "<th style='text-align:right'>ROI NOI Lift</th>"
        "<th style='text-align:right'>Total Capex</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


#: Source code → CSS chip class. The display WORD comes from
#: :func:`app.export.labels.source_display` (full vocabulary, ``Other`` when
#: unknown); codes without their own colour render on the neutral seed chip.
_SOURCE_TAG_CLASS = {
    "analyst_override": "override",
    "t12_actual": "t12",
    "portfolio_pnl": "portfolio",
    "cbre_horizons": "cbre",
    "pnl_benchmark": "host",
    "seed": "seed",
}


def _source_chip(source: str) -> tuple[str, str]:
    return source_display(source), _SOURCE_TAG_CLASS.get(source, "seed")


def _render_op_ratio_provenance(op_prov: dict[str, Any] | None) -> str:
    """Render the per-line "which source won" callout for op-ratios.

    Each line has its winning source tag rendered as a coloured chip so
    IC reviewers can audit at-a-glance whether the underwriting is
    anchored on T-12 actuals (preferred), in-house portfolio, CBRE,
    HostStats, or the seed fallback.
    """
    if not op_prov:
        return ""
    lines = op_prov.get("lines") or []
    note = op_prov.get("note")
    synthesized = [s for s in (op_prov.get("synthesized_lines") or []) if isinstance(s, dict)]
    if not lines and not note and not synthesized:
        return ""

    rows = []
    for line in lines:
        field_name = html.escape(
            str(
                line.get("field")
                or refuse(
                    ReasonCode.NO_SOURCE,
                    "op-ratio provenance line has no field name",
                    "op_ratio.field",
                )
            )
        )
        value = line.get("value")
        source = str(line.get("source") or "seed")
        display, tag_class = _source_chip(source)
        doc = line.get("document_id")
        value_html = (
            _fmt_pct(value, concept="op_ratio.value")
            if isinstance(value, (int, float)) and 0 <= value <= 1
            else _fmt_usd(value, concept="op_ratio.value")
            if value is not None
            else refuse(
                ReasonCode.NO_SOURCE,
                "op-ratio provenance line carries no value",
                "op_ratio.value",
            )
        )
        cite = (
            f"<div class='cite'>doc: {html.escape(str(doc))}</div>"
            if doc
            else ""
        )
        rows.append(
            f"<tr><td>{field_name}</td>"
            f"<td class='num'>{value_html}</td>"
            f"<td><span class='source-tag {tag_class}'>{display}</span>{cite}</td>"
            "</tr>"
        )

    # B2 — when every ratio is a hotel-type seed (or none resolved), say so
    # in words on the page; the section is never silently omitted.
    note_html = (
        f"<div class='callout warn'><strong>Note:</strong> {html.escape(str(note))}</div>"
        if note
        else ""
    )
    table_html = (
        "<table class='mini'>"
        "<thead><tr><th>Expense Line</th>"
        "<th style='text-align:right'>Underwritten Value</th>"
        "<th>Winning Source</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
        if rows
        else ""
    )
    # B3 — every Year-1 expense line synthesized at a ratio (no T-12 line),
    # with its source chip and the reason.
    synth_rows = []
    for s in synthesized:
        display, tag_class = _source_chip(str(s.get("source") or "seed"))
        synth_rows.append(
            f"<tr><td>{html.escape(str(s.get('field') or s.get('line') or ''))}</td>"
            f"<td class='num'>{_fmt_usd(_as_float(s.get('value')), concept='expense.synthesized_line')}</td>"
            f"<td><span class='source-tag {tag_class}'>{display}</span>"
            f"<div class='cite'>{html.escape(str(s.get('reason') or ''))}</div></td></tr>"
        )
    synth_html = (
        "<h3>Year-1 expense lines synthesized from ratios</h3>"
        "<table class='mini'>"
        "<thead><tr><th>Expense Line</th>"
        "<th style='text-align:right'>Year-1 Value</th>"
        "<th>Source / Reason</th></tr></thead>"
        f"<tbody>{''.join(synth_rows)}</tbody></table>"
        if synth_rows
        else ""
    )
    return (
        "<h2>Operating Ratios &mdash; Provenance</h2>"
        "<div class='callout'><strong>Source precedence:</strong> Override &rarr; "
        "T-12 actuals &rarr; Portfolio P&amp;L &rarr; CBRE Horizons &rarr; HOST &rarr; Seed. "
        "Lower-tier sources are flagged for IC review.</div>"
        + note_html
        + table_html
        + synth_html
    )


def _cell_class(
    irr: float | None, target_irr: float | None, dscr_breach: bool
) -> str:
    """Map an IRR cell to a green/amber/red class against the target.

    Same scale as the UI: cell >= target -> green; within 200bp below ->
    amber; otherwise red. DSCR breach overrides to red regardless. With no
    target (or no IRR) the cell is left uncoloured — colour is a judgement
    against a hurdle, and there is no hurdle to judge against.
    """
    if dscr_breach:
        return "cell-red"
    if irr is None or target_irr is None:
        return ""
    delta = irr - target_irr
    if delta >= 0:
        return "cell-green"
    if delta >= -0.02:
        return "cell-amber"
    return "cell-red"


def _render_sensitivity_grid(
    grid: dict[str, Any] | None, unavailable_reason: str | None = None
) -> str:
    """Render the 5x5 pricing sensitivity grid with green/amber/red cells.

    Rows = NOI multiplier (high -> low, top-down). Columns = exit cap
    (low -> high, left-to-right). Each cell shows IRR over EM with the
    going-in cap rate as a subscript caption. With no grid but a stated
    reason (an EM-only deal), the section is that sentence.
    """
    cells = (grid or {}).get("cells") or []
    if not cells:
        if not unavailable_reason:
            return ""
        return (
            "<h2>Pricing Sensitivity</h2>"
            f"<div class='callout warn'>{html.escape(unavailable_reason)}</div>"
        )
    assert grid is not None

    # The deal's own IRR hurdle (the live payload sets it from the
    # Investment Profile); ``None`` leaves the cells uncoloured.
    target_irr = _as_float(grid.get("target_irr"))

    # Re-bucket the flat row-major list into a 2-D layout: NOI rows
    # (descending), cap-rate columns (ascending). Every grid cell carries
    # both axis keys (``SensitivityCell`` dataclass fields).
    cells = [
        c for c in cells
        if c.get("exit_cap_pct") is not None and c.get("noi_multiplier") is not None
    ]
    if not cells:
        return ""
    cap_axis = sorted({round(float(c["exit_cap_pct"]), 6) for c in cells})
    noi_axis = sorted(
        {round(float(c["noi_multiplier"]), 4) for c in cells},
        reverse=True,
    )
    cell_lookup = {
        (
            round(float(c["exit_cap_pct"]), 6),
            round(float(c["noi_multiplier"]), 4),
        ): c
        for c in cells
    }

    header = (
        "<tr><th>NOI &darr; / Cap &rarr;</th>"
        + "".join(f"<th>{_fmt_pct(c)}</th>" for c in cap_axis)
        + "</tr>"
    )

    body_rows = []
    for nm in noi_axis:
        row = [f"<td class='axis'>{nm:.2f}x</td>"]
        for cap in cap_axis:
            cell = cell_lookup.get((cap, nm))
            if cell is None:
                row.append("<td>&mdash;</td>")
                continue
            irr = _as_float(cell.get("levered_irr"))
            em = _as_float(cell.get("equity_multiple"))
            dscr_breach = bool(cell.get("breaches_dscr_floor"))
            cls = _cell_class(irr, target_irr, dscr_breach)
            warn = " !" if dscr_breach else ""
            row.append(
                f"<td class='{cls}'>{_fmt_pct(irr, concept='sensitivity.levered_irr')}<br/>"
                f"<span style='font-size:7pt'>{_fmt_mult(em, concept='sensitivity.equity_multiple')}{warn}</span></td>"
            )
        body_rows.append("<tr>" + "".join(row) + "</tr>")

    breakeven_cap = grid.get("breakeven_exit_cap_pct")
    breakeven_noi = grid.get("breakeven_noi_multiplier")
    colour_note = (
        f"Cells colored against the deal's target levered IRR "
        f"{_fmt_pct(target_irr)} (green &ge; target, amber within 200bp, red below). "
        if target_irr is not None
        else "Cells are not colored: no target levered IRR is set on this deal. "
    )
    legend = (
        f"<p class='cite'>{colour_note}! marks DSCR &lt; 1.0x. "
        f"Breakeven exit cap = "
        f"{_fmt_pct(breakeven_cap) if breakeven_cap is not None else 'outside grid'}; "
        f"breakeven NOI multiplier = "
        f"{f'{breakeven_noi:.2f}x' if breakeven_noi is not None else 'outside grid'}."
        "</p>"
    )

    return (
        "<h2>Pricing Sensitivity (5x5 Grid)</h2>"
        + f"<table class='grid'>{header}{''.join(body_rows)}</table>"
        + legend
    )


def _render_max_price_callout(max_price: dict[str, Any] | None) -> str:
    """Render the max-price-for-target-return callout with the binding chip."""
    if not max_price:
        return ""
    target_irr = _as_float(max_price.get("target_irr"))
    target_em = _as_float(max_price.get("target_em"))
    binding = max_price.get("binding_constraint")
    per_key = _as_float(max_price.get("final_price_per_key"))

    # One line per hurdle the deal actually set; a search that did not
    # converge says so rather than printing the bracket end.
    lines: list[str] = []
    for label, target, price_key, status_key, fmt in (
        ("IRR", target_irr, "max_price_for_irr", "irr_status", _fmt_pct),
        ("EM", target_em, "max_price_for_em", "em_status", _fmt_mult),
    ):
        if target is None:
            continue
        status = str(max_price.get(status_key) or "converged")
        price = _as_float(max_price.get(price_key))
        if status == "converged" and price is not None:
            value = _fmt_usd(price, concept=f"max_price.{label.lower()}")
        elif status in SOLVER_STATUS_NOTE:
            value = SOLVER_STATUS_NOTE[status]
        else:
            value = unavailable(
                ReasonCode.ENGINE_SKIPPED,
                f"the {label} search did not converge ({status})",
                f"max_price.{label.lower()}",
            )
        lines.append(f"<strong>Max price for {fmt(target)} {label}:</strong> {value}<br/>")
    if not lines:
        return ""

    binding_html = (
        f"<span class='badge warn'>{html.escape(str(binding).upper())}</span>"
        if binding
        else refuse(
            ReasonCode.NO_SOURCE,
            "max-price solve names no binding constraint",
            "max_price.binding_constraint",
        )
    )
    return (
        "<h2>Max-Price Findings</h2>"
        f"<div class='callout success'>"
        + "".join(lines)
        + f"<strong>Binding constraint:</strong> {binding_html} "
        f"&nbsp; <strong>Headline price/key:</strong> "
        f"{_fmt_usd(per_key, concept='max_price.per_key')}"
        "</div>"
    )


def _render_pricing_unavailable(reason: str | None) -> str:
    """A3 — the pricing section states why it has no numbers (no target)."""
    if not reason:
        return ""
    return (
        "<h2>Pricing to Target</h2>"
        f"<div class='callout warn'>{html.escape(reason)}</div>"
    )


def _render_historical_walk(baseline: dict[str, Any] | None) -> str:
    """Render the historical baseline + top YoY swings table."""
    if not baseline:
        return ""
    years = baseline.get("years") or []
    walk = baseline.get("walk") or []
    coverage = _as_float(baseline.get("coverage_pct"))

    if not years:
        return ""

    # Build a wide table: rows = walk lines, columns = fiscal years.
    fys = sorted({int(y.get("fiscal_year")) for y in years if y.get("fiscal_year")})
    line_keys = (
        "total_revenue", "noi", "rooms_revenue", "gop"
    )
    year_lookup = {int(y["fiscal_year"]): y for y in years if y.get("fiscal_year")}

    header = (
        "<tr><th>Line</th>"
        + "".join(f"<th>FY{fy}</th>" for fy in fys)
        + "</tr>"
    )
    body_rows = []
    for line in line_keys:
        cells = []
        for fy in fys:
            v = year_lookup.get(fy, {}).get(line)
            cells.append(f"<td class='num'>{_fmt_usd(v)}</td>")
        body_rows.append(
            f"<tr><td>{html.escape(line_label(line))}</td>"
            + "".join(cells)
            + "</tr>"
        )

    walk_chips = ""
    if walk:
        chips = []
        for d in walk[:6]:
            pct = d.get("yoy_pct")
            if pct is None:
                continue
            line = html.escape(line_label(d.get("line")))
            yr = d.get("year") or ""
            cls = "ok" if pct > 0 else "warn"
            chips.append(
                f"<span class='badge {cls}' style='margin-bottom:2pt'>"
                f"{line} FY{yr}: "
                f"{pct*100:+.1f}%</span>"
            )
        walk_chips = (
            "<h3 class='sub'>Top YoY Swings</h3>"
            + "<div>" + " ".join(chips) + "</div>"
            if chips
            else ""
        )

    return (
        "<h2>Historical Baseline Walk</h2>"
        f"<div class='callout'>"
        f"<strong>Coverage:</strong> {_fmt_pct(coverage, concept='historical.coverage')} of look-back "
        f"window ({len(years)} of {baseline.get('look_back_years') or 5} years)."
        "</div>"
        f"<table class='mini'>{header}{''.join(body_rows)}</table>"
        + walk_chips
    )


# ── Tiny markdown to HTML (LOI appendix) ──────────────────────────────


def _markdown_to_html(md: str) -> str:
    """Convert the LOI markdown body to inline HTML.

    Scope: just enough to render ``loi_generator.py`` output (headings,
    bold via ``**``, ordered/unordered lists, ``---`` hr, paragraphs).
    Avoids an external markdown dependency so the worker venv stays
    light - WeasyPrint already pulls in pyphen + Pillow.
    """
    lines = md.splitlines()
    out: list[str] = []
    in_list = False

    def close_list() -> None:
        nonlocal in_list
        if in_list:
            out.append("</ul>")
            in_list = False

    def render_inline(s: str) -> str:
        escaped = html.escape(s)
        # Bold: **text**
        escaped = re.sub(
            r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped
        )
        return escaped

    para_buf: list[str] = []

    def flush_para() -> None:
        if para_buf:
            out.append(f"<p>{render_inline(' '.join(para_buf))}</p>")
            para_buf.clear()

    for raw in lines:
        line = raw.rstrip()
        if not line.strip():
            close_list()
            flush_para()
            continue
        if line.strip() == "---":
            close_list()
            flush_para()
            out.append("<hr/>")
            continue
        if line.startswith("# "):
            close_list()
            flush_para()
            out.append(f"<h1>{render_inline(line[2:].strip())}</h1>")
            continue
        if line.startswith("## "):
            close_list()
            flush_para()
            out.append(f"<h2>{render_inline(line[3:].strip())}</h2>")
            continue
        if line.startswith("### "):
            close_list()
            flush_para()
            out.append(f"<h3>{render_inline(line[4:].strip())}</h3>")
            continue
        # Bulleted list (allow leading whitespace then "- ")
        stripped = line.lstrip()
        if stripped.startswith("- "):
            flush_para()
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{render_inline(stripped[2:])}</li>")
            continue
        # Paragraph continuation.
        close_list()
        para_buf.append(line.strip())

    close_list()
    flush_para()
    return "\n".join(out)


def _render_loi_appendix(loi: dict[str, Any] | None) -> str:
    """Render the LOI markdown body as the final appendix section."""
    if not loi:
        return ""
    md = loi.get("rendered_markdown") or ""
    if not md.strip():
        return ""
    body_html = _markdown_to_html(md)
    return (
        "<div class='loi-appendix'>"
        "<h2 style='border-bottom:2pt solid #1F2937'>Appendix &mdash; Draft Letter of Intent</h2>"
        f"{body_html}"
        "</div>"
    )


# ───────────────────────────────────────────────────────────────────────
# Main template entrypoint.
# ───────────────────────────────────────────────────────────────────────


def _render_exit_schedule(ret: dict[str, Any] | None, deal_years: Any = None) -> str:
    """FON-118 — "Returns by Exit Year": the same projection sold at each
    year-end. A row the engine did not price renders the glyph + its reason
    label (and records the refusal); a payload with no table says why.
    """
    # Sam QA round 6 — "Exit costs" is every cost the sale bears (selling
    # costs + transfer tax + lender exit fee), not the lender fee alone, and
    # the caption says how the columns tie. Local import: this function is the
    # one seam of the file this fix owns.
    from .labels import EXIT_COSTS_NOTE, exit_costs_usd

    title = f"<h2>{html.escape(EXIT_SCHEDULE_TITLE)}</h2>"
    if not ret:
        note = unavailable(
            ReasonCode.ENGINE_SKIPPED, EXIT_SCHEDULE_NO_RETURNS_NOTE, "returns.exit_schedule"
        )
        return f"{title}<p class='cite'>{html.escape(note)}</p>"
    rows = ret.get("exit_schedule")
    if not isinstance(rows, list) or not rows:
        note = unavailable(
            ReasonCode.STALE_RUN, EXIT_SCHEDULE_STALE_NOTE, "returns.exit_schedule"
        )
        return f"{title}<p class='cite'>{html.escape(note)}</p>"
    head = "".join(
        f"<th{'' if j == 0 else ' style=\'text-align:right\''}>{html.escape(c)}</th>"
        for j, c in enumerate(EXIT_SCHEDULE_COLUMNS)
    )
    body = ""
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        label = html.escape(exit_row_label(row, deal_years))
        concept = f"returns.exit_schedule[{i}]"
        if row.get("status") != "computed":
            code = coerce_reason(row.get("reason"))
            glyph = refuse(
                code,
                row.get("reason_detail") or reason_explanation(code),
                concept,
            )
            body += (
                f"<tr><td>{label}</td>"
                f"<td class='num' colspan='{len(EXIT_SCHEDULE_COLUMNS) - 1}'>"
                f"{html.escape(glyph)} {html.escape(reason_label(code))}</td></tr>"
            )
            continue
        basis = row.get("exit_noi_period_label")
        basis_html = (
            f"<br/><span style='font-size:7pt'>{html.escape(str(basis))}</span>" if basis else ""
        )
        body += (
            f"<tr><td>{label}</td>"
            f"<td class='num'>{_fmt_usd(row.get('terminal_noi_usd'), concept=f'{concept}.terminal_noi')}{basis_html}</td>"
            f"<td class='num'>{_fmt_usd(row.get('gross_sale_price_usd'), concept=f'{concept}.gross_sale_price')}</td>"
            f"<td class='num'>{_fmt_usd(row.get('loan_payoff_usd'), concept=f'{concept}.loan_payoff')}</td>"
            f"<td class='num'>{_fmt_usd(exit_costs_usd(row), concept=f'{concept}.exit_costs')}</td>"
            f"<td class='num'>{_fmt_usd(row.get('net_sale_proceeds_usd'), concept=f'{concept}.net_proceeds')}</td>"
            f"<td class='num'>{_fmt_pct(row.get('unlevered_irr'), concept=f'{concept}.unlevered_irr')}</td>"
            f"<td class='num'>{_fmt_pct(row.get('levered_irr'), concept=f'{concept}.levered_irr')}</td>"
            f"<td class='num'>{_fmt_mult(row.get('equity_multiple'), concept=f'{concept}.equity_multiple')}</td></tr>"
        )
    return (
        f"{title}<table class='mini'><thead><tr>{head}</tr></thead>"
        f"<tbody>{body}</tbody></table>"
        f"<p class='cite'>{html.escape(EXIT_COSTS_NOTE)}</p>"
        "<p class='cite'>Each row sells the same projection at that year-end: "
        "operating cash, draws, debt service and refinance timing are held fixed; "
        "only the sale date and the loan payoff move. The selected row is the "
        "deal's own exit and equals the Returns Summary above.</p>"
    )


def _render_refinance(refi: dict[str, Any]) -> str:
    """The refinance the model ran — year, new loan, balance retired, costs,
    and the cash-out OR the equity contribution it needs (the other is not
    applicable, never a $0). Without a refinance, one line says so."""
    title = "<h2>Refinance</h2>"
    if not refi:
        return f"{title}<p class='cite'>No refinance modelled on the deal's canonical run.</p>"
    rows = [
        ("Refinance Year", _fmt_int(refi.get("refi_year"), concept="refi_year")),
        ("New Loan Proceeds", _fmt_usd(refi.get("refi_proceeds_usd"), concept="refi_proceeds")),
        (
            "Balance Retired",
            _fmt_usd(refi.get("existing_balance_repaid_usd"), concept="refi_existing_balance_repaid"),
        ),
        ("Refinance Costs", _fmt_usd(refi.get("refi_costs_usd"), concept="refi_financing_costs")),
    ]
    if refi.get("equity_contribution_usd") is not None:
        rows.append(
            (
                "Refinance Equity Contribution",
                _fmt_usd(refi.get("equity_contribution_usd"), concept="refi_equity_contribution"),
            )
        )
    else:
        rows.append(
            ("Refinance Cash-Out", _fmt_usd(refi.get("cash_out_to_equity_usd"), concept="refi_cash_out"))
        )
    body = "".join(
        f"<tr><td>{html.escape(label)}</td><td class='num'>{val}</td></tr>" for label, val in rows
    )
    note = refi.get("equity_note")
    note_html = f"<p class='cite'>{html.escape(str(note))}</p>" if note else ""
    return (
        f"{title}<table class='mini'><thead><tr><th>Item</th>"
        f"<th style='text-align:right'>Value</th></tr></thead><tbody>{body}</tbody></table>"
        f"{note_html}"
    )


def _refusal_footnote(refusals: list[Any]) -> str:
    """Footnote listing the distinct reasons this memo printed a dash for.

    Phase 4.2: the memo already refused to invent numbers; now it says why.
    One line per distinct :class:`ReasonCode` the render hit, labelled and
    explained straight from ``REASON_META`` (never typed here), so the reader
    of a PDF has the same vocabulary as the app. Returns ``""`` when the memo
    printed no dash at all — a complete memo gains nothing.
    """
    codes = distinct_codes(refusals)
    if not codes:
        return ""
    items = "".join(
        f"<li><strong>{html.escape(REFUSAL_GLYPH)} {html.escape(reason_label(c))}</strong> "
        f"(<code>{html.escape(c.value)}</code>) — {html.escape(reason_explanation(c))}</li>"
        for c in codes
    )
    return (
        '<div class="footer-note" id="refusal-footnote">'
        "<strong>Why some figures show a dash.</strong> Fondok never fills a gap "
        "with a placeholder. Each dash in this memo is one of the following:"
        f'<ul style="margin:4px 0 0 14px;padding:0;">{items}</ul>'
        "</div>"
    )


_HIGHLIGHTS_BLOCK_MARKER = "\n\nKey highlights:\n"


def _strip_highlights_block(body: str) -> str:
    """The thesis body without the "Key highlights:" bullet block
    ``memo_overrides._thesis_body`` appends — the memo prints the highlights
    once, in their own list."""
    text = body or ""
    if text.startswith("Key highlights:\n"):
        return ""
    idx = text.find(_HIGHLIGHTS_BLOCK_MARKER)
    return text[:idx] if idx >= 0 else text


_SEVERITY_RANK = {"CRITICAL": 2, "WARN": 1, "INFO": 0}
DILIGENCE_TITLE = "Critical diligence items"
DILIGENCE_NONE = (
    "No broker-vs-actual variance flags on this deal — diligence items surface here once an "
    "OM proforma and an actuals statement have both been extracted."
)


def _diligence_sort_key(row: dict[str, Any]) -> tuple[int, float]:
    sev = _SEVERITY_RANK.get(str(row.get("severity", "")).upper(), 0)
    size = _as_float(row.get("variance_abs"))
    if size is None:
        broker, actual = _as_float(row.get("broker_value")), _as_float(row.get("t12_value"))
        size = broker - actual if broker is not None and actual is not None else 0.0
    return (-sev, -abs(size))


def _is_percent_flag(row: dict[str, Any]) -> bool:
    text = f"{row.get('concept', '')} {row.get('metric', '')}".lower()
    return "occupancy" in text


def _diligence_rows(flags: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The IC Memo tab's diligence items off the payload's ``variance_flags``:
    severity first, then the larger absolute variance, the top six — each with
    its label, one-line detail and the analyst's persisted status
    (``memo_diligence`` → ``diligence_status``; absent is Open)."""
    out: list[dict[str, str]] = []
    for row in sorted(flags, key=_diligence_sort_key)[:6]:
        label = str(row.get("metric") or "Broker vs actual")
        severity = "Critical" if str(row.get("severity", "")).upper() == "CRITICAL" else "Minor"
        broker, actual = _as_float(row.get("broker_value")), _as_float(row.get("t12_value"))
        pct = _as_float(row.get("variance_pct"))
        percent = _is_percent_flag(row)

        def fmt_v(v: float, *, percent: bool = percent) -> str:
            return fmt_pct_web(v, 1) if percent else fmt_currency(v, compact=True)

        if pct is not None:
            pct_text = f"{to_fixed(abs(pct) * 100, 1)} pts" if percent else fmt_pct_web(abs(pct), 1)
        elif row.get("variance_pct_pts") is not None:
            pct_text = f"{row['variance_pct_pts']} pts"
        else:
            pct_text = None
        if broker is not None and actual is not None:
            direction = "overstates" if broker > actual else "understates"
            title = f"{label} — broker {direction} the actual" + (f" by {pct_text}" if pct_text else "")
            where = str(row.get("actual_source") or "the actuals statement")
            detail = f"Broker materials report {fmt_v(broker)} against {fmt_v(actual)} in {where}."
        elif row.get("value") is not None and (row.get("threshold_min") is not None or row.get("threshold_max") is not None):
            title = label
            detail = (
                f"Reported {row['value']} against a {row.get('threshold_min', '')} to {row.get('threshold_max', '')} band."
            )
        else:
            title = label
            detail = str(row.get("recommended_action") or "")
        basis = str(row.get("impact_basis") or "")
        size = _as_float(row.get("variance_abs"))
        if basis == "noi" and size is not None and abs(size) > 0:
            impact = f"Estimated NOI impact {fmt_currency(abs(size), compact=True)}"
        elif basis == "revenue":
            impact = "Revenue-line variance — NOI impact not estimated"
        elif basis == "expense":
            impact = "Expense-line variance — NOI impact not estimated"
        else:
            impact = "NOI impact not estimated"
        status = str(row.get("diligence_status") or "Open")
        if row.get("diligence_note"):
            status = f"{status} — {row['diligence_note']}"
        out.append({"severity": severity, "title": title, "detail": f"{detail} {impact}.".strip(), "status": status})
    return out


def _render_diligence(flags: Any) -> str:
    """QA round 6 (Sam): the memo omitted the critical diligence items the IC
    Memo tab lists. Rendered from ``model["variance_flags"]`` (the same rows the
    Excel Variance sheet prints); one honest line when there are none."""
    rows = [f for f in (flags or []) if isinstance(f, dict)]
    if not rows:
        return f"<h2>{DILIGENCE_TITLE}</h2><p class='cite'>{html.escape(DILIGENCE_NONE)}</p>"
    body = "".join(
        f"<tr><td>{html.escape(r['severity'])}</td><td>{html.escape(r['title'])}</td>"
        f"<td>{html.escape(r['detail'])}</td><td>{html.escape(r['status'])}</td></tr>"
        for r in _diligence_rows(rows)
    )
    return (
        f"<h2>{DILIGENCE_TITLE}</h2>"
        '<table class="mini diligence">'
        "<thead><tr><th>Severity</th><th>Item</th><th>Detail</th><th>Status</th></tr></thead>"
        f"<tbody>{body}</tbody></table>"
    )


def _render_html(memo: dict[str, Any], model: dict[str, Any]) -> str:
    """Render the memo HTML, then append the refusal footnote it earned.

    The body render runs inside a refusal collector so every ``—`` a
    formatter wrote is typed; the footnote is appended afterwards, before
    ``</body>``. The body itself is byte-identical to the pre-Phase-4.2
    render — the footnote is an addition, never a rewrite.
    """
    with collect_refusals() as log:
        body = _render_html_body(memo, model)
    footnote = _refusal_footnote(log)
    if not footnote:
        return body
    return body.replace("\n</body>", f"\n{footnote}\n\n</body>", 1)


def _render_html_body(memo: dict[str, Any], model: dict[str, Any]) -> str:
    header = memo.get("header", {})
    sections = memo.get("sections", [])
    appendix = memo.get("appendix", {}) or {}

    def find_section(sid: str) -> dict[str, Any]:
        for s in sections:
            if s.get("section_id") == sid:
                return s
        return {}

    exec_summary = find_section("executive_summary")
    thesis = find_section("investment_thesis")
    recommendation = find_section("recommendation")
    variance_section = find_section("variance_disclosure")
    # QA round 6 (Sam): the thesis paragraph, Investment Highlights and Key
    # Risks are the IC Memo tab's effective narrative — the analyst's
    # persisted memo_* override per section, else the recommendation drafted
    # from the engine figures (memo_narrative) — never the ``key_insights`` /
    # ``risk_assessment`` sections nothing live writes.
    narrative = narrative_for(model)

    inv = model.get("investment_engine", {})
    ret = model.get("returns_engine", {})
    debt = model.get("debt_engine", {})
    pl = model.get("p_and_l_engine_proforma", {})
    lines = pl.get("lines", [])

    # Wave 2 aggregator — single pass, then conditional renderers.
    wave2 = _aggregate_wave2_for_memo(model)

    # Pull NOI from Y1 of the proforma if available. The headline row is the
    # BEFORE-FF&E-reserve basis (FON-59 #1), never the "Cash NOI" row below it.
    noi_y1 = _as_float(
        next((row.get("y1") for row in lines if row.get("label") in NOI_HEADLINE_LABELS), None)
    )

    # RevPAR — derived only when the deal states its key count and the
    # proforma its Year-1 room revenue (two real figures; never a default
    # key count).
    keys = _as_float(model.get("keys"))
    room_rev_y1 = _as_float(
        next((row.get("y1") for row in lines if row.get("label") == "Room Revenue"), None)
    )
    revpar_y1 = (
        room_rev_y1 * 1000 / (keys * 365)
        if room_rev_y1 is not None and keys is not None and keys > 0
        else None
    )

    title = header.get("title", "Investment Committee Memorandum")
    subject = header.get("subject_property") or unavailable(
        ReasonCode.NO_SOURCE, "no property name on the deal", "property_overview.name"
    )
    location = header.get("location", "")
    rec = header.get("recommendation", "")
    # FON-80 — the deal header shows Model/Data Readiness, not an "AI
    # Confidence" score; the memo badge prints the same line (export/readiness.py).
    confidence_badge = readiness_footer(appendix)
    keys_txt = (
        f"{int(keys):,} Keys"
        if keys is not None
        else refuse(ReasonCode.NO_SOURCE, "no key count on the deal row", "deal.keys") + " Keys"
    )

    # Highlights / risks: the effective lists in full (the tab shows up to six).
    highlight_items = "".join(f"<li>{html.escape(str(t))}</li>" for t in narrative.get("highlights") or [])
    risk_items = "".join(f"<li>{html.escape(str(t))}</li>" for t in narrative.get("risks") or [])
    if not highlight_items:
        highlight_items = "<li>" + html.escape(
            unavailable(ReasonCode.AWAITING_ANALYST, NARRATIVE_EMPTY_DETAIL, "memo_highlights")
        ) + "</li>"
    if not risk_items:
        risk_items = "<li>" + html.escape(
            unavailable(ReasonCode.AWAITING_ANALYST, NARRATIVE_EMPTY_DETAIL, "memo_risks")
        ) + "</li>"

    # Sources mini table — the capital engine's own line items; no fallback
    # rebuilt from scalar fields, and a total only when every line has an
    # amount.
    source_lines = [
        x for x in (model.get("sources") or []) if isinstance(x, dict) and not x.get("total")
    ]
    sources_rows = ""
    if not source_lines:
        sources_rows = (
            "<tr><td colspan='2'>"
            + html.escape(unavailable(
                ReasonCode.ENGINE_SKIPPED,
                "no sources on the deal's capital engine output",
                "sources",
            ))
            + "</td></tr>"
        )
    else:
        amounts = [_as_float(x.get("amount")) for x in source_lines]
        for x, amt in zip(source_lines, amounts, strict=True):
            sources_rows += (
                f"<tr><td>{html.escape(str(x.get('label', '')))}</td>"
                f"<td class='num'>{_fmt_usd(amt, concept='sources.amount')}</td></tr>"
            )
        sources_rows += (
            f"<tr class='total'><td>Total</td>"
            f"<td class='num'>{_fmt_usd(_sum_strict(*amounts), concept='sources.total')}</td></tr>"
        )

    # Returns mini table
    returns_rows = "".join([
        f"<tr><td>Levered IRR</td><td class='num'>{_fmt_pct(ret.get('levered_irr'), concept='levered_irr')}</td></tr>",
        f"<tr><td>Equity Multiple</td><td class='num'>{_fmt_mult(ret.get('equity_multiple'), concept='equity_multiple')}</td></tr>",
        f"<tr><td>Year 1 CoC</td><td class='num'>{_fmt_pct(ret.get('year1_cash_on_cash'), concept='year_one_coc')}</td></tr>",
        f"<tr><td>Hold Period</td><td class='num'>{_fmt_int(ret.get('hold_years'), concept='hold_years')} yrs</td></tr>",
        f"<tr><td>Year 1 DSCR</td><td class='num'>{_fmt_mult(debt.get('year1_dscr'), concept='dscr')}</td></tr>",
        f"<tr><td>Year 1 Debt Yield</td><td class='num'>{_fmt_pct(debt.get('year1_debt_yield'), concept='debt_yield')}</td></tr>",
    ])
    # FON-118 — returns by exit year, under the Returns Summary.
    exit_schedule_html = _render_exit_schedule(ret or None, model.get("deal_years"))
    # B9 — the flat-SOFR provenance note travels with the debt figures.
    benchmark_note = debt.get("benchmark_note")
    debt_note_html = (
        f"<p class='cite'>{html.escape(str(benchmark_note))}</p>" if benchmark_note else ""
    )
    refi_html = _render_refinance(model.get("refi_engine") or {})

    # Citations footer — every document on the deal (QA round 6: Sam's 21-file
    # deal listed six, the STR and CoStar reports among the missing).
    docs = appendix.get("documents_reviewed", [])
    docs_html = ", ".join(html.escape(str(d)) for d in docs)

    drafted_at = memo.get("drafted_at", datetime.now(UTC).isoformat())

    # Variance disclosure
    variance_html = ""
    if variance_section:
        variance_html = (
            f"<h2>Variance Disclosure</h2>"
            f"<p style='margin:0;color:#374151;'>{html.escape(variance_section.get('body', ''))}</p>"
        )

    # Combined exec summary text. The thesis paragraph is the effective
    # narrative's; with none, the Analyst's investment_thesis prose stands in
    # minus the "Key highlights:" block the override layer appends to it (the
    # list beside it already prints those).
    exec_para = html.escape(exec_summary.get("body", ""))
    thesis_para = html.escape(
        narrative.get("thesis") or _strip_highlights_block(thesis.get("body", ""))
    )
    rec_para = html.escape(recommendation.get("body", ""))
    diligence_html = _render_diligence(model.get("variance_flags"))

    rec_badge_class = "ok" if "PROCEED" in rec.upper() else "warn"

    # Wave 2 conditional section HTML.
    segments_html = _render_revenue_mix(wave2["segments"], wave2.get("segment_provenance"))
    pip_html = _render_pip_plan(wave2["pip"])
    capex_html = _render_capex_plan(wave2["capex_schedule"])
    op_ratio_html = _render_op_ratio_provenance(wave2["op_ratio_provenance"])
    sensitivity_html = _render_sensitivity_grid(
        wave2["sensitivity_grid"], wave2["grid_unavailable"]
    )
    max_price_html = _render_max_price_callout(wave2["max_price"])
    pricing_unavailable_html = _render_pricing_unavailable(wave2["pricing_unavailable"])
    historical_html = _render_historical_walk(wave2["historical_baseline"])
    loi_html = _render_loi_appendix(wave2["loi"])

    return f"""
<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<title>{html.escape(title)}</title>
<style>{CSS}</style>
</head>
<body>

<div class="header">
  <div class="label">Investment Committee Memorandum</div>
  <h1>{html.escape(subject)}</h1>
  <div class="meta">{html.escape(location)} · {keys_txt}</div>
  <div class="badges">
    <span class="badge {rec_badge_class}">{html.escape(rec or unavailable(ReasonCode.AWAITING_ANALYST, 'no IC recommendation confirmed by the analyst', 'ic_recommendation'))}</span>
    <span class="badge">{html.escape(confidence_badge)}</span>
    <span class="badge">{html.escape(header.get('deal_stage', ''))}</span>
  </div>
</div>

<h2>Executive Summary</h2>
<div class="exec">
  <p>{exec_para}</p>
  <p>{thesis_para}</p>
  <p>{rec_para}</p>
</div>

<div class="metrics">
  <div class="metric"><div class="k">RevPAR (Y1)</div><div class="v">{("$" + f"{revpar_y1:,.0f}") if revpar_y1 is not None else refuse(ReasonCode.ENGINE_SKIPPED, "no Year-1 RevPAR on the export payload (needs the key count and Year-1 room revenue)", "revpar")}</div></div>
  <div class="metric"><div class="k">NOI (Y1, before FF&amp;E reserve)</div><div class="d">{html.escape(NOI_BEFORE_RESERVE_DEFINITION)}</div><div class="v">{_fmt_usd_m(noi_y1 * 1000) if noi_y1 is not None else refuse(ReasonCode.ENGINE_SKIPPED, "no Year-1 NOI on the export payload", "noi")}</div></div>
  <div class="metric"><div class="k">{html.escape(entry_cap_label(inv))}</div><div class="d">{html.escape(_entry_cap_definition(inv))}</div><div class="v">{_entry_cap_cell(inv)}</div><div class="s">{_entry_noi_behind(inv)}</div></div>
  <div class="metric"><div class="k">{html.escape(IN_PLACE_CAP_LABEL)}</div><div class="d">{html.escape(IN_PLACE_CAP_DEFINITION)}</div><div class="v">{_in_place_cap_cell(inv)}</div><div class="s">{_t12_noi_behind(inv)}</div></div>
  <div class="metric"><div class="k">Levered IRR</div><div class="v">{_fmt_pct(ret.get('levered_irr'), code=ReasonCode.ENGINE_SKIPPED, concept='levered_irr')}</div></div>
</div>

<div class="two-col">
  <div class="col highlights">
    <h3>Investment Highlights</h3>
    <ul>{highlight_items}</ul>
  </div>
  <div class="col risks">
    <h3>Key Risks</h3>
    <ul>{risk_items}</ul>
  </div>
</div>

{segments_html}

{pip_html}

{historical_html}

<div class="section-grid">
  <div>
    <h2>Sources &amp; Uses</h2>
    <table class="mini">
      <thead><tr><th>Source</th><th style="text-align:right">Amount</th></tr></thead>
      <tbody>{sources_rows}</tbody>
    </table>
  </div>
  <div>
    <h2>Returns Summary</h2>
    <table class="mini">
      <thead><tr><th>Metric</th><th style="text-align:right">Value</th></tr></thead>
      <tbody>{returns_rows}</tbody>
    </table>
    {debt_note_html}
  </div>
</div>

{exit_schedule_html}

{refi_html}

{capex_html}

{op_ratio_html}

{pricing_unavailable_html}

{sensitivity_html}

{max_price_html}

{diligence_html}

{variance_html}

{loi_html}

<div class="footer-note">
  <strong>Documents reviewed:</strong> {docs_html or refuse(ReasonCode.NO_DOCUMENT, 'no documents uploaded to the deal', 'documents_reviewed')}<br/>
  <strong>Engines run:</strong> {", ".join(html.escape(e) for e in appendix.get("engines_run", []))}<br/>
  Drafted by Fondok AI · {html.escape(drafted_at)}
</div>

</body>
</html>
"""


def build_memo_pdf(memo: dict[str, Any], model: dict[str, Any], output_path: Path) -> Path:
    """Render the IC memo to PDF via WeasyPrint."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    html_str = _render_html(memo, model)

    # Lazy import to keep module import safe even when WeasyPrint's
    # native deps aren't installed.
    from weasyprint import HTML  # type: ignore[import-untyped]

    HTML(string=html_str).write_pdf(str(output_path))
    return output_path


__all__ = [
    # The cap-tile words, re-exported from ``cap_tiles`` for the tests and
    # readers that import them from the memo (QA round 6 moved them there).
    "ENTRY_CAP_BARE_DEFINITION",
    "ENTRY_CAP_DEFINITION",
    "ENTRY_CAP_LABEL",
    "ENTRY_CAP_REFUSED_SUB",
    "ENTRY_NOI_SHORT",
    "IN_PLACE_CAP_DEFINITION",
    "IN_PLACE_CAP_LABEL",
    "IN_PLACE_CAP_NO_PRICE",
    "IN_PLACE_CAP_NO_T12",
    "_aggregate_wave2_for_memo",
    "_markdown_to_html",
    "_refusal_footnote",
    "_render_capex_plan",
    "_render_historical_walk",
    "_render_html",
    "_render_html_body",
    "_render_loi_appendix",
    "_render_max_price_callout",
    "_render_op_ratio_provenance",
    "_render_pip_plan",
    "_render_pricing_unavailable",
    "_render_revenue_mix",
    "_render_sensitivity_grid",
    "build_memo_pdf",
]
