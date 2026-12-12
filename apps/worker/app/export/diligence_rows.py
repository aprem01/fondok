"""The IC Memo tab's diligence rows, ported from the web (QA round 6, review pass 1).

The tab's "Diligence & open items" card is built in the browser by
``buildDiligenceRows`` (``apps/web/src/lib/diligenceRows.ts``) over the
worker's variance flags as ``useVariance.mapWorkerFlag`` shapes them. The
memo PDF's "Critical diligence items" section had re-implemented that rule
over fields the export payload did not carry, and printed different — and
sometimes wrong — lines: a percent-format flag as "$0 against $0", a basis
mismatch (which the tab refuses to grade) as "Critical · overstates by
900.0%", the NOI impact off ``variance_abs`` instead of ``noi_impact_usd``.

This module is the worker-side port, string for string:

* :func:`map_worker_flag` mirrors ``mapWorkerFlag`` — how the web derives
  ``format`` / ``field_label`` / ``concept`` / ``impact_basis`` /
  ``noi_impact_usd`` / ``explanation`` from a ``/analysis/{id}/variance``
  row. ``live_payload._variance_flags_from_out`` stamps those fields on every
  payload row so no export recomputes them;
* :func:`build_diligence_rows` mirrors ``buildDiligenceRows`` — sort
  (severity, then |variance_abs| with a missing variance read as 0, stable),
  slice, and every string the tab renders (title, body, impact, Technical
  detail, headline, status);
* :func:`open_critical_count` / :func:`diligence_summary` mirror the card's
  header count;
* :func:`payload_flag_to_web` adapts a payload ``variance_flags`` row (whose
  ``metric`` is the Excel Metric column — the label — and whose
  ``raw_fields`` are the path strings the Variance sheet prints) back to the
  web flag shape the rule reads; :func:`diligence_rows_from_payload` is the
  one call the memo PDF makes.

``tests/fixtures/diligence_rows_parity.json`` is generated from the
TypeScript (``apps/web/__tests__/diligenceRowsParity.test.ts``) and
``tests/test_diligence_rows_parity.py`` asserts this port reproduces every
expected string byte for byte. The TypeScript is the source of truth: a rule
change lands there first, regenerates the fixture, and is then mirrored here.
Every printed figure or word comes from the flag or the analyst's persisted
status; nothing is invented.
"""

from __future__ import annotations

import math
import re
from decimal import ROUND_HALF_UP, Context, Decimal
from typing import Any

from .memo_narrative import fmt_currency, fmt_pct, js_number_str, to_fixed

# ─────────────────────────── useVariance.ts mirrored ───────────────────────────

#: ``useVariance.FIELD_LABELS`` — the local label catalog for a raw path.
FIELD_LABELS: dict[str, str] = {
    "noi": "NOI",
    "noi_usd": "NOI",
    "rooms_revenue": "Rooms Revenue",
    "fb_revenue": "F&B Revenue",
    "total_revenue": "Total Revenue",
    "occupancy": "Occupancy",
    "occupancy_pct": "Occupancy",
    "adr": "ADR",
    "revpar": "RevPAR",
    "gop": "GOP",
    "mgmt_fee": "Management Fee",
    "ffe_reserve": "FF&E Reserve",
    "fixed_charges": "Fixed Charges",
    "insurance": "Insurance",
    "departmental_expenses": "Departmental Expenses",
    "undistributed_expenses": "Undistributed Expenses",
}
#: ``useVariance.PERCENT_FIELDS`` — the only concepts the web formats as percent.
PERCENT_FIELDS = frozenset({"occupancy", "occupancy_pct"})
#: ``useVariance.PERCENT_TAIL_RE`` (review pass 18/19) — a path ENDING in a
#: fraction word (margin / share / occupancy / growth[_vs_market] / _pct /
#: _percent) is a percent; ``occupancy_tax`` and DSCR (a ``ratio``) are not,
#: nor a bare "rate" (the ADR is a rate in dollars).
PERCENT_TAIL_RE = re.compile(r"(^|_)(pct|percent|margin|share|occupancy)$|(^|_)growth(_vs_market)?$")
#: ``useVariance.NOI_CONCEPTS`` — concepts whose dollar delta IS an NOI delta.
NOI_CONCEPTS = frozenset({"noi", "gop"})
DEFAULT_RULE_ID = "BROKER_VS_T12_NOI_VARIANCE"
RECOMMENDED_ACTION = "Review the cited actual line and re-underwrite the broker assumption."

_UNIT_SUFFIX = re.compile(r"_(usd|pct)$")


def _attr(obj: Any, key: str) -> Any:
    """Read ``key`` off a pydantic model / dataclass / dict alike."""
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key, None)


def concept_key(field: str) -> str:
    """``conceptKey`` — strip the extractor's namespace prefix + unit suffix."""
    tail = field[field.rfind(".") + 1 :] if "." in field else field
    return _UNIT_SUFFIX.sub("", tail.lower())


def humanize(key: str) -> str:
    """``humanize`` — ``broker_adr_growth_vs_market`` → ``Broker Adr Growth Vs Market``."""
    return " ".join(s[:1].upper() + s[1:] for s in key.split("_"))


def field_label(field: str) -> str:
    key = concept_key(field)
    return FIELD_LABELS.get(key) or humanize(key)


def detect_format(field: str) -> str:
    """``detectFormat`` — ``currency`` for a ``_usd`` path; ``percent`` for an
    occupancy path or a fraction field (``PERCENT_TAIL_RE``); else
    ``currency`` (the web has no per-key fields from the worker yet)."""
    tail = (field[field.rfind(".") + 1 :] if "." in field else field).lower()
    if tail.endswith("_usd"):
        return "currency"
    return "percent" if concept_key(field) in PERCENT_FIELDS or PERCENT_TAIL_RE.search(tail) else "currency"


def normalize_severity(s: str) -> str:
    upper = str(s or "").upper()
    if upper == "CRITICAL":
        return "CRITICAL"
    if upper == "WARN":
        return "WARN"
    return "INFO"


# ─────────────────────────── JavaScript number formatting ───────────────────────────

_HALF_UP = Context(prec=60, rounding=ROUND_HALF_UP)


def js_round(v: float) -> int:
    """``Math.round`` — half toward +∞ (``Math.round(-2.5)`` is ``-2``)."""
    f = math.floor(v)
    return int(f) if v - f < 0.5 else int(f) + 1


def js_locale_number(v: float | int) -> str:
    """``Number.prototype.toLocaleString()`` with the en-US default options —
    grouping separators, at most three fraction digits, half-expand rounding.

    Review pass 3 (F17): Intl rounds the SHORTEST round-trip decimal of the
    double, not its exact binary value — ``(1.0005).toLocaleString('en-US')`` is
    ``"1.001"`` although the double sits a hair under 1.0005. So the quantize
    runs on ``Decimal(repr(float(v)))`` (``to_fixed`` stays exact-binary: that
    is ``toFixed``'s rule, verified separately).
    """
    x = float(v)
    if not math.isfinite(x):  # Intl prints "∞" / "-∞" / "NaN" rather than throwing
        return "NaN" if x != x else ("-∞" if x < 0 else "∞")
    q = _HALF_UP.quantize(Decimal(repr(x)), Decimal("0.001")).normalize()
    # Intl keeps the sign of a negative value that rounds to zero ("-0").
    sign = "-" if q.is_signed() else ""
    q = abs(q)
    whole = int(q)
    frac = q - whole
    text = f"{whole:,}"
    if frac:
        frac_text = f"{frac:f}".split(".", 1)[1].rstrip("0")
        if frac_text:
            text = f"{text}.{frac_text}"
    return f"{sign}{text}"


def _js_or_null(v: Any) -> str:
    """``${v}`` for a value that may be ``null``."""
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return js_number_str(v)
    return str(v)


# ─────────────────────────── mapWorkerFlag ───────────────────────────


def finite_num(v: Any) -> float | None:
    """A finite number or ``None`` — booleans are not numbers; NaN / ±inf read
    as absent (review pass 4, F30: an inf delta from an engine row must not
    500 the export; JSON cannot carry one to the web, which never sees it).
    ``live_payload._variance_flags_from_out`` reads its numbers through this
    too, so a non-finite delta never lands on the payload row either."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        out: float | int = v
    else:
        try:
            out = float(v)
        except (TypeError, ValueError):
            return None
    if not math.isfinite(float(out)):
        return None
    return out


_num = finite_num


def _nonblank(v: Any) -> str | None:
    """``(s && s.trim()) || …`` — the trimmed string when it has content."""
    if isinstance(v, str) and v.strip():
        return v.strip()
    return None


def map_worker_flag(f: Any, index: int, deal_id: str) -> dict[str, Any]:
    """``useVariance.mapWorkerFlag`` — one ``/analysis/{id}/variance`` row
    (``VarianceFlagOut`` or its dict) → the web ``VarianceFlag``.

    Keys the web leaves ``undefined`` (``broker_value`` / ``t12_value`` /
    ``variance_abs`` / ``variance_pct`` with no number) are omitted, as
    ``JSON.stringify`` omits them; keys the web sets to ``null`` are present.
    """
    field = str(_attr(f, "field") or "")
    rule_id = _attr(f, "rule_id")
    broker_value = _num(_attr(f, "broker"))
    t12_value = _num(_attr(f, "actual"))
    delta = _num(_attr(f, "delta"))
    delta_pct = _num(_attr(f, "delta_pct"))
    concept = _nonblank(_attr(f, "concept")) or concept_key(field)
    impact_basis = _attr(f, "impact_basis")
    if impact_basis is None:
        impact_basis = "noi" if concept in NOI_CONCEPTS else "other"
    noi_impact_usd = abs(delta if delta is not None else 0) if impact_basis == "noi" else 0
    label = _nonblank(_attr(f, "concept_label")) or field_label(field)
    note = _attr(f, "note")
    actual_source = _attr(f, "actual_source")
    if note is None:
        broker_text = js_number_str(broker_value) if broker_value is not None else "—"
        actual_text = js_number_str(t12_value) if t12_value is not None else "—"
        delta_text = js_locale_number(delta) if delta is not None else "—"
        source_text = f" ({actual_source})" if actual_source else ""
        explanation = (
            f"Broker pro forma {broker_text} vs the actual{source_text} {actual_text} on {label}. "
            f"Delta {delta_text}."
        )
    else:
        explanation = str(note)
    source_page = _attr(f, "source_page")
    out: dict[str, Any] = {
        "flag_id": f"{rule_id if rule_id is not None else 'flag'}-{index}",
        "rule_id": rule_id if rule_id is not None else DEFAULT_RULE_ID,
        "severity": normalize_severity(str(_attr(f, "severity") or "")),
        "metric": field,
        "field_label": label,
    }
    if broker_value is not None:
        out["broker_value"] = broker_value
    if t12_value is not None:
        out["t12_value"] = t12_value
    if delta is not None:
        out["variance_abs"] = delta
    if delta_pct is not None:
        out["variance_pct"] = delta_pct
    out.update(
        {
            "format": detect_format(field),
            "broker_overstates": (broker_value if broker_value is not None else 0)
            > (t12_value if t12_value is not None else 0),
            "noi_impact_usd": noi_impact_usd,
            "explanation": explanation,
            "recommended_action": RECOMMENDED_ACTION,
            "source_documents": (
                [{"document_id": deal_id, "page": source_page, "field": field}]
                if source_page
                else []
            ),
            "concept": concept,
            "impact_basis": impact_basis,
            "basis_mismatch": _attr(f, "basis_mismatch") is True,
            "unit_note": _attr(f, "unit_note"),
            "source_doc_type": _attr(f, "source_doc_type"),
            "actual_source": actual_source,
            "actual_basis": _attr(f, "actual_basis"),
            "raw_fields": [
                {
                    "field": _attr(r, "field"),
                    "rule_id": _attr(r, "rule_id"),
                    "severity": _attr(r, "severity"),
                    "broker": _num(_attr(r, "broker")),
                    "actual": _num(_attr(r, "actual")),
                    "delta": _num(_attr(r, "delta")),
                    "delta_pct": _num(_attr(r, "delta_pct")),
                    "source_page": _attr(r, "source_page"),
                    "source_doc_type": _attr(r, "source_doc_type"),
                    "source_document": _attr(r, "source_document"),
                    "unit_note": _attr(r, "unit_note"),
                    "excluded_reason": _attr(r, "excluded_reason"),
                    "basis_mismatch": _attr(r, "basis_mismatch") is True,
                }
                for r in (_attr(f, "raw_fields") or [])
            ],
        }
    )
    return out


# ─────────────────────────── buildDiligenceRows ───────────────────────────

SEVERITY_RANK = {"CRITICAL": 2, "WARN": 1, "INFO": 0}
DILIGENCE_LIMIT = 6
MISMATCH_IMPACT = "Basis mismatch — the broker and actual figures are not on the same basis; no variance severity assigned"
IMPACT_BY_BASIS = {
    "revenue": "Revenue-line variance — NOI impact not estimated",
    "expense": "Expense-line variance — NOI impact not estimated",
}
MARKET_IMPACT = "Market-forecast variance — NOI impact not estimated"
NO_IMPACT = "NOI impact not estimated"


def _sort_key(f: dict[str, Any]) -> tuple[int, float]:
    v = f.get("variance_abs")
    return (-SEVERITY_RANK.get(str(f.get("severity")), 0), -abs(v if v is not None else 0))


def _truthy(v: Any) -> bool:
    """JavaScript truthiness for the values that reach these rules."""
    return bool(v) and v == v  # NaN is falsy


def _fmt_v(v: float, percent: bool) -> str:
    return fmt_pct(v, 1) if percent else fmt_currency(v, compact=True)


def _fmt_raw(v: Any, percent: bool) -> str:
    if v is None:
        return "—"
    return fmt_pct(v, 1) if percent else f"${js_round(v):,}"


def _src(r: dict[str, Any]) -> str:
    doc_type, document = r.get("source_doc_type"), r.get("source_document")
    if _truthy(doc_type) or _truthy(document):
        return " · source " + " ".join(str(p) for p in (doc_type, document) if _truthy(p))
    return ""


def _one_row(f: dict[str, Any], status: dict[str, dict[str, Any]]) -> dict[str, Any]:
    critical = f.get("severity") == "CRITICAL"
    concept = f.get("concept")
    row_id = str(concept if concept is not None else f.get("metric"))
    label = f.get("field_label") if _truthy(f.get("field_label")) else "Broker vs actual"
    basis = f.get("impact_basis") if f.get("impact_basis") is not None else "other"
    is_percent = f.get("format") == "percent"
    is_market = row_id.endswith("_vs_market")
    variance_pct = f.get("variance_pct")
    # Review pass 18 (``diligenceRows.ts`` twin): a percent row's gap is in
    # POINTS — |broker - actual| * 100 from ``variance_abs``, never the
    # relative change; ``variance_pct`` only when no absolute is published.
    pts_base = f.get("variance_abs") if f.get("variance_abs") is not None else variance_pct
    if is_percent:
        pct_text = f"{to_fixed(abs(pts_base) * 100, 1)} pts" if pts_base is not None else None
    elif variance_pct is not None:
        pct_text = fmt_pct(abs(variance_pct), 1)
    else:
        pct_text = None

    mismatch = f.get("basis_mismatch") is True
    actual_in = (
        f.get("actual_source") if f.get("actual_source") is not None else "the actuals statement"
    )
    derived_note = f" ({f['actual_basis']})" if _truthy(f.get("actual_basis")) else ""
    overstates = _truthy(f.get("broker_overstates"))

    broker_value, t12_value = f.get("broker_value"), f.get("t12_value")
    # Review pass 2 (F12): no broker figure or no actual → no direction to
    # state; the title is the label alone (the web's ``noFigures`` branch).
    no_figures = broker_value is None or t12_value is None

    if mismatch:
        title = f"{label} — basis mismatch, needs review"
    elif is_market:
        title = (
            f"{label} — broker projects {pct_text + ' ' if pct_text else ''}"
            f"{'above' if overstates else 'below'} the market forecast"
        )
    elif no_figures:
        title = str(label)
    else:
        title = (
            f"{label} — broker {'overstates' if overstates else 'understates'} the actual"
            f"{' by ' + pct_text if pct_text else ''}"
        )

    if mismatch or is_market or no_figures:
        body = f.get("explanation")
    else:
        body = (
            f"{label}: broker materials report {_fmt_v(broker_value, is_percent)} against "
            f"{_fmt_v(t12_value, is_percent)}{derived_note} in {actual_in}."
        )

    noi_impact = f.get("noi_impact_usd")
    if mismatch:
        impact = MISMATCH_IMPACT
    elif basis == "noi" and noi_impact is not None and abs(noi_impact) > 0:
        impact = (
            f"Estimated NOI impact {fmt_currency(abs(noi_impact), compact=True)} · "
            "broker figure taken at face vs. the actual"
        )
    elif basis in IMPACT_BY_BASIS:
        impact = IMPACT_BY_BASIS[basis]
    elif is_market:
        impact = MARKET_IMPACT
    else:
        impact = NO_IMPACT

    raw_fields = f.get("raw_fields")
    if raw_fields:
        all_rows = list(raw_fields)
    else:
        docs = f.get("source_documents") or []
        first_page = docs[0].get("page") if docs and isinstance(docs[0], dict) else None
        all_rows = [
            {
                "field": f.get("metric"),
                "rule_id": f.get("rule_id"),
                "severity": f.get("severity"),
                "broker": broker_value,
                "actual": t12_value,
                "source_page": first_page,
            }
        ]
    admitted = [r for r in all_rows if not _truthy(r.get("excluded_reason"))]
    excluded = [r for r in all_rows if _truthy(r.get("excluded_reason"))]
    raw_lines = []
    for r in admitted:
        rule = r.get("rule_id") if r.get("rule_id") is not None else f.get("rule_id")
        line = (
            f"rule {_js_or_null(rule)} · field {_js_or_null(r.get('field'))} · "
            f"broker {_fmt_raw(r.get('broker'), is_percent)} vs actual {_fmt_raw(r.get('actual'), is_percent)}"
        )
        if _truthy(r.get("source_page")):
            line += f" · p.{_js_or_null(r.get('source_page'))}"
        line += _src(r)
        if _truthy(r.get("unit_note")):
            line += f" · {r['unit_note']}"
        if _truthy(r.get("basis_mismatch")):
            line += " · basis mismatch"
        raw_lines.append(line)
    excluded_lines = []
    for r in excluded:
        line = f"excluded · field {_js_or_null(r.get('field'))}"
        if r.get("broker") is not None:
            line += f" · value {_fmt_raw(r.get('broker'), is_percent)}"
        line += f"{_src(r)} · {r['excluded_reason']}"
        excluded_lines.append(line)
    header = (
        f"concept {row_id} · impact basis {basis} · {len(admitted)} raw field"
        f"{'' if len(admitted) == 1 else 's'} consolidated"
        f"{' · ' + str(len(excluded)) + ' excluded' if excluded else ''}"
    )
    raw_parts = [header]
    if _truthy(f.get("actual_source")):
        raw_parts.append(
            f"actual from {f['actual_source']}"
            + (f" · {f['actual_basis']}" if _truthy(f.get("actual_basis")) else "")
        )
    raw = "\n".join(raw_parts + raw_lines + excluded_lines)

    st = status.get(row_id) or {}
    row_status = st.get("status") if st.get("status") is not None else "Open"
    if row_status == "Open":
        headline = title
    elif row_status == "Accepted":
        headline = f"{title} — variance accepted"
    else:
        headline = f"{title} — resolved"
    return {
        "id": row_id,
        "severity": "Critical" if critical else "Minor",
        "title": title,
        "body": body,
        "impact": impact,
        "raw": raw,
        "status": row_status,
        "note": st.get("note") if st.get("note") is not None else None,
        "headline": headline,
    }


def build_diligence_rows(
    flags: list[dict[str, Any]],
    status: dict[str, dict[str, Any]] | None = None,
    limit: int = DILIGENCE_LIMIT,
) -> list[dict[str, Any]]:
    """``buildDiligenceRows`` — the tab's rows, in the tab's order, over web-shaped flags."""
    ordered = sorted(flags, key=_sort_key)  # stable, as Array.prototype.sort is
    return [_one_row(f, status or {}) for f in ordered[:limit]]


def open_critical_count(rows: list[dict[str, Any]]) -> int:
    return sum(1 for d in rows if d["severity"] == "Critical" and d["status"] == "Open")


def diligence_summary(open_critical: int) -> str:
    if open_critical:
        return f"{open_critical} critical diligence item{' remains' if open_critical == 1 else 's remain'} open"
    return "All critical diligence items resolved"


# ─────────────────────────── the export payload's rows ───────────────────────────


def payload_flag_to_web(row: dict[str, Any]) -> dict[str, Any]:
    """A payload ``variance_flags`` row → the web flag shape the rule reads.

    The live payload (``live_payload._variance_flags_from_out``) stamps the
    web-derived fields on every row; this adapter only renames what the Excel
    Variance sheet needs under other keys (``metric`` is the label there,
    ``raw_fields`` the path strings) and derives the two the web derives for a
    row that predates the stamping — the format the way ``detectFormat`` does,
    off the concept/metric, and the NOI impact the way ``mapWorkerFlag`` does.
    """
    field = str(row.get("field") or row.get("metric") or "")
    # Review pass 5 (F33): the concept resolves exactly as ``mapWorkerFlag``
    # does — the trimmed stamp when it has content, else ``conceptKey(field)``
    # (a blank string falls through too).
    concept = _nonblank(row.get("concept")) or concept_key(field)
    broker = _num(row.get("broker_value"))
    actual = _num(row.get("t12_value"))
    # F33: ``variance_abs`` is the engine's ``delta`` or absent — never derived
    # here. The web sorts an absent delta as 0 and prints no NOI impact for
    # it; deriving broker - actual would put the two surfaces in a different
    # order (and a figure the tab never shows on the page).
    variance_abs = _num(row.get("variance_abs"))
    # Review pass 4 (F29): a row that predates the stamping carries no
    # ``impact_basis``; the web derives it from the concept
    # (``mapWorkerFlag``: 'noi' for NOI_CONCEPTS, else 'other') — the same list,
    # pinned by the mapped fixture.
    basis = row.get("impact_basis")
    if basis is None:
        basis = "noi" if concept in NOI_CONCEPTS else "other"
    noi_impact = _num(row.get("noi_impact_usd"))
    if noi_impact is None:
        noi_impact = abs(variance_abs if variance_abs is not None else 0) if basis == "noi" else 0
    overstates = row.get("broker_overstates")
    if overstates is None:
        overstates = (broker if broker is not None else 0) > (actual if actual is not None else 0)
    raw_rows = [r for r in (row.get("raw_rows") or []) if isinstance(r, dict)]
    return {
        "flag_id": str(row.get("flag_id") or ""),
        "rule_id": row.get("rule_id"),
        "severity": normalize_severity(str(row.get("severity") or "")),
        "metric": field,
        "field_label": str(row.get("field_label") or row.get("metric") or ""),
        "broker_value": broker,
        "t12_value": actual,
        "variance_abs": variance_abs,
        "variance_pct": _num(row.get("variance_pct")),
        "format": row.get("format") or detect_format(field),
        "broker_overstates": bool(overstates),
        "noi_impact_usd": noi_impact,
        "explanation": str(row.get("explanation") or row.get("recommended_action") or ""),
        "source_documents": [d for d in (row.get("source_documents") or []) if isinstance(d, dict)],
        "concept": concept,
        "impact_basis": basis,
        "raw_fields": raw_rows,
        "basis_mismatch": row.get("basis_mismatch") is True,
        "unit_note": row.get("unit_note"),
        "source_doc_type": row.get("source_doc_type"),
        "actual_source": row.get("actual_source"),
        "actual_basis": row.get("actual_basis"),
    }


def diligence_rows_from_payload(
    rows: list[dict[str, Any]], limit: int = DILIGENCE_LIMIT
) -> list[dict[str, Any]]:
    """The memo PDF's one call: payload ``variance_flags`` (each carrying the
    analyst's ``diligence_status`` / ``diligence_note`` for its concept) → the
    tab's rows."""
    web = [payload_flag_to_web(r) for r in rows if isinstance(r, dict)]
    status: dict[str, dict[str, Any]] = {}
    for src, flag in zip((r for r in rows if isinstance(r, dict)), web, strict=True):
        if src.get("diligence_status"):
            concept = flag.get("concept")
            row_id = str(concept if concept is not None else flag.get("metric"))
            entry: dict[str, Any] = {"status": str(src["diligence_status"])}
            if src.get("diligence_note"):
                entry["note"] = str(src["diligence_note"])
            status[row_id] = entry
    return build_diligence_rows(web, status, limit)
