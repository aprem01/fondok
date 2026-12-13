"""Demand growth + supply growth from MARKET_STUDY extractions (FON-61 E-008).

Two CoStar reports uploaded under "STR / Comp Set" were routed to the
MARKET_STUDY lane and extracted by the GENERIC extractor (no market_study
schema existed), so the LLM put the data under the closest canonical
prefixes it knew. The live paths on the tester's deal are:

* Submarket report ("Miami Beach-Hospitality-Submarket-2025-12-10"):
  - trend: ``pnl_benchmark.market.(demand|supply)_change_<YYYY>_(annual|q[1-4]|forecast)``
    (fractions: 0.25 = +25%),
  - pipeline headline: ``property_overview.rooms_under_construction_{count,total}``,
    ``property_overview.under_construction_pct_of_(existing_)inventory``,
    ``property_overview.final_planning_rooms(_total)``,
    ``ttm_performance.subject.rooms_under_construction``,
  - pipeline list: ``property_overview.pipeline_hotel_<n>_{name,keys,expected_open,tier,developer}``,
  - TTM levels ``ttm_performance.subject.(demand|supply)_room_nights`` (not growth).
* Pipeline export ("Miami Beach Supply 12.10.25.xlsx", MULTI-market):
  ``market_study.pipeline.<slug>.{name,market,submarket,keys,status,...}`` with
  ``status`` in {"Under Construction", "Final Planning", ...} and rows for
  Boston / Tampa / San Diego alongside Miami Beach — it MUST be filtered to
  the deal's market before anything is summed.

The canonical ``market_study.*`` / ``under_construction.*`` paths
(``extraction_schemas/market_study.md``) and the CBRE-style
``cbre_horizons.*`` rows are read first; the live names above are read next.
Every figure names its document and field (``FieldRef``).

Precedence
----------
Demand growth: (1) a REPORTED figure — TTM actual, then the latest actual
annual year, then an undated figure, then the latest quarterly; a
forecast-tagged row never ranks as actual and the earliest forecast is
surfaced separately (``forecast_pct`` / ``forecast_label``); (2) derived
from two years of a demand room-night series (``latest ÷ prior - 1``);
(3) ``no_source``.

Supply growth (pipeline over inventory, under construction and final
planning kept separate):
* under-construction ROOMS: canonical total → ``property_overview`` total /
  count → ``ttm_performance.subject.rooms_under_construction`` → pipeline
  rows summed by status (canonical rows + the market-filtered export);
* existing ROOMS: canonical → ``property_overview.*{inventory|existing}*``
  → latest actual year of the supply series;
* under-construction SHARE: the report's own ``…under_construction_pct_of_
  inventory`` (``basis="reported"``) → rooms ÷ existing (``"computed"``);
  final planning likewise (``final_planning_rooms`` / a reported share);
* reported supply change: same ranking as demand, forecast surfaced apart.
A missing piece yields ``no_source`` with a "not in the uploaded reports"
detail; when the export has rows but none match the deal's market the
detail says "no pipeline rows for <market> in <file>". ``no_document`` when
the deal has no MARKET_STUDY at all.

Export filter rules (live export: 30 rows, 3 with a ``market`` /
``submarket``, 27 with neither):
* a row matches when the FULL normalised term equals its market or
  submarket, or appears in one as a whole phrase — never on a shared token
  ("Miami" / "Miami Airport" rows do not match a "Miami Beach" deal);
* a row with neither a market nor a submarket is ``market_unknown_rows``
  in the filter record and is not counted either way;
* a report's own ``submarket`` is a filter term only when the report is the
  subject's submarket report — a multi-market export (rows carrying ≥ 2
  distinct ``market`` values) mis-reads its own header ("Miami Airport"),
  so its self-stated submarket is never a term.

Renovation projects (QA round 6, Sam 2026-12-11): a listed project whose
EVIDENCE — the ``raw_text`` of its status ref, or of its name / rooms refs
when it has no status ref — or whose status value carries renovation
language (renovat*, refurbish*, repositioning, "temporarily closed",
"closed for", re-open) is an existing hotel, not pipeline supply: bucket
``renovation``, never in a stage count or the stated-0 → summed rule,
listed apart as ``renovation_hotels`` with ``renovation_rooms_listed`` and
the report's own stated ``renovation_rooms_temporarily_closed``.

Performance by class (FON-116, ``read_class_forecast``): the appendix series
``market_study.class.<bucket>.<YYYY>.*`` / ``market_study.trend.<YYYY>.*``
(occupancy, ADR, RevPAR, their YoY changes, the class supply / demand
changes, a ``.period`` tag per year) as one series per bucket for the
topline growth resolver — fractions as printed, the page on every figure, a
blank cell ``None``; a report without class tables serves the overall
series and says so; a bucket's missing year is never patched from the
overall series. See the section comment above ``read_class_forecast``.

Unit guard on growth (``*_change*``) candidates: a value is a rate only when
it is a fraction (|v| ≤ 1.5) or a plausible percent (|v| ≤ 150 with a
``%`` / ``pct`` hint on the unit, in the path or in the raw text). Anything
larger is an absolute delta (live: ``cbre_horizons.overall_supply.2025_ytd.
demand_change = -35997`` room nights) — surfaced as
``demand_room_nights_change`` / ``supply_rooms_change`` with provenance,
never as the rate.

Pure functions — no DB, no I/O.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Literal

from .market_fields import FieldRef, FieldRow, coerce_float, coerce_int, pct_points

REASON_NO_DOCUMENT = "no_document"
REASON_NO_SOURCE = "no_source"
#: QA round 5 (review 4, important C) — a pipeline stage whose projects the
#: report lists (and states 0 for) without any key counts: the concept DID
#: resolve, there is just nothing to sum. ``no_source`` ("none of their
#: extracted fields resolves to this concept") would be false here.
REASON_LISTED_WITHOUT_COUNTS = "listed_without_counts"

#: Review I-3 — the extraction pipeline version that started reading the
#: CoStar class-bucket performance / forecast tables (``market_study.class.*``,
#: ``api.documents.EXTRACTION_PIPELINE_VERSION`` v9). A MARKET_STUDY extraction
#: stamped earlier carries none of them even when the PDF prints the tables.
CLASS_SERIES_PIPELINE_VERSION = 9
REEXTRACT_PHRASE = "extracted before class forecasts were read — re-extract"


def reextract_detail(doc_name: str | None, label: str | None = None) -> str:
    """"Report on file but extracted before class forecasts were read —
    re-extract" (plan §6), naming the file and the series it would read."""
    what = f" to read the {label} series" if label else ""
    return f"CoStar report on file ({doc_name or 'market study'}) but {REEXTRACT_PHRASE} it{what}."

# Namespaces read INSIDE a MARKET_STUDY document for growth figures.
GROWTH_PREFIXES = ("market_study.", "cbre_horizons.", "pnl_benchmark.market.", "property_overview.")
# Kept for callers that import the older name.
MARKET_STUDY_PREFIXES = (*GROWTH_PREFIXES, "under_construction.")
UNDER_CONSTRUCTION_PREFIX = "under_construction."
PIPELINE_EXPORT_PREFIX = "market_study.pipeline."
PIPELINE_HOTEL_RE = re.compile(r"^property_overview\.pipeline_hotel_(\d+)_(.+)$", re.IGNORECASE)
# Namespace prefixes stripped before a path is tokenised, so the words of
# the namespace ("property" in ``property_overview``, "subject" in
# ``ttm_performance.subject``, "market" in ``pnl_benchmark.market``) never
# collide with the exclusion vocabulary below.
_NAMESPACE_PREFIXES = (
    "pnl_benchmark.market.", "ttm_performance.subject.", "ttm_performance.segment.", "property_overview.",
    "market_study.", "cbre_horizons.", "under_construction.",
)

_YEAR_RE = re.compile(r"^(19|20)\d{2}$")
_QUARTER_RE = re.compile(r"^q([1-4])$")
_SPLIT_RE = re.compile(r"[._\-\s/]+")

GROWTH_TOKENS = frozenset({"growth", "change", "chg", "yoy", "delta", "var", "variance"})
FORECAST_TOKENS = frozenset(
    {"forecast", "forecasted", "forecasts", "projected", "projection", "projections", "proj", "outlook", "f"}
)
TTM_TOKENS = frozenset({"ttm", "t12", "trailing", "trailing12", "12mo", "12m", "l12m", "last12", "current"})
# Year-to-date path tokens (``2025_ytd``) — a partial year, labelled "2025 YTD".
YTD_TOKENS = frozenset({"ytd", "yeartodate"})
PIPELINE_TOKENS = frozenset(
    {
        "under", "construction", "uc", "planning", "planned", "proposed", "pipeline",
        "delivered", "deliveries", "delivery", "openings", "opening", "prospective",
        "deferred", "abandoned", "unentitled", "entitled",
    }
)
ROOMS_TOKENS = frozenset({"rooms", "keys", "units", "supply", "inventory"})
EXISTING_TOKENS = frozenset({"existing", "inventory", "total", "current"})
SHARE_TOKENS = frozenset({"pct", "percent", "share", "ratio"})
NOT_SUBMARKET_TOKENS = frozenset(
    {
        "subject", "compset", "comp", "competitive", "property", "properties", "hotels",
        "projects", "share", "pct", "percent",
    }
)
FINAL_PLANNING_TOKENS = frozenset({"final"})
#: Review pass 5 (F36): "entitled" — an approved project not yet under
#: construction — is a planned-stage status (CoStar lists "Unentitled" and
#: "Entitled" side by side; neither is construction).
PLANNED_TOKENS = frozenset({"planned", "proposed", "unentitled", "entitled", "prospective", "early", "deferred"})
NOT_PIPELINE_STATUS_TOKENS = frozenset(
    {"abandoned", "canceled", "cancelled", "completed", "delivered", "open", "opened", "existing", "operating"}
)
#: Review pass 10 (F61): "complete" is a delivered outcome in a STATUS cell
#: ("Construction: complete") but an everyday word in prose ("the complete
#: 140-room SLS South Beach", "Complete gut rehab of the tower"), so it is
#: kept out of ``NOT_PIPELINE_STATUS_TOKENS``, which also feeds the
#: printed-cell and sentence-fragment word sets.
STATUS_ONLY_NOT_PIPELINE_TOKENS = frozenset({"complete"})
#: The outcome words a status cell can BE ("Delivered", "Existing", "Open",
#: "Complete" — ``_read_status``): the project is not pipeline.
STATUS_OUTCOME_TOKENS = NOT_PIPELINE_STATUS_TOKENS | STATUS_ONLY_NOT_PIPELINE_TOKENS
#: The completion words that can follow a construction stage name ("Under
#: Construction (complete)", "U/C: delivered", "Construction Completed").
NOTE_OUTCOME_TOKENS = frozenset(
    {"complete", "completed", "delivered", "opened", "abandoned", "canceled", "cancelled"}
)
#: QA round 6 (Sam, 2026-12-11, deal b67bfdee, doc 9f4630fa) — renovation
#: language in a listed project's EVIDENCE (the status ref's ``raw_text``, or
#: the name / rooms refs' when the project has no status ref) or in its status
#: value. The CoStar submarket PDF listed five hotels (Delano, SLS, Raleigh,
#: Shore Club, Royal Palm — 1,137 rooms) from the sentence "Other high-profile
#: renovation projects include the 193-room Delano South Beach …" with status
#: "planned"; the stated-0 → summed rule then printed "Planned 1,137 rooms".
#: Those rooms are EXISTING inventory closed for renovation, not new supply:
#: such a project is bucketed ``renovation``, kept out of every stage count
#: and of the summing rule, and listed apart.
RENOVATION_EVIDENCE_RE = re.compile(
    r"renovat|refurbish|repositioning|temporarily closed|closed for|\bre-?open", re.IGNORECASE
)
#: Path tokens of the report's own stated renovation figure (live:
#: ``market_study.supply.renovation_rooms_temporarily_closed = 2000``).
RENOVATION_PATH_TOKENS = frozenset({"renovation", "renovations", "renovated", "renovating", "refurbishment"})
#: QA round 6 review (F2) — the stated figure is the CLOSED-for-renovation room
#: count, so its path must also say closed / temporarily: a bare
#: ``supply.renovated_rooms = 450`` (rooms already renovated) is not it.
RENOVATION_CLOSED_TOKENS = frozenset({"closed", "temporarily"})
#: QA round 6 review (F1a) — development language in a status fragment: the
#: project is NEW supply the sentence describes ("the 300-room XYZ is slated to
#: break ground in 2027"), never a renovation sibling.
DEVELOPMENT_LANGUAGE_RE = re.compile(
    r"break\s+ground|groundbreak|develop|propos|slated|new-?build|new\s+hotel|construct|deliver"
    r"|open\s+in|opening|scheduled|planned\s+to",
    re.IGNORECASE,
)
#: The most words a status ``raw_text`` may carry and still be read as a
#: fragment of the sentence a renovation sibling opened.
SIBLING_FRAGMENT_MAX_WORDS = 12
#: Words that make a stated figure, or a listed group the report files a
#: project under, something other than the stage's own new rooms: works on an
#: existing hotel, a hold, a shelved project, delivered or existing rooms
#: (review passes 16-17; shared by the stage pickers, the refused-figure scan
#: and the listed-group rule since 2026-12-13).
NOT_SUPPLY_TOKENS = RENOVATION_PATH_TOKENS | RENOVATION_CLOSED_TOKENS | frozenset(
    {
        "deferred", "abandoned", "canceled", "cancelled", "hold", "suspended", "shelved", "stalled",
        "paused", "halted", "reopen", "reopening", "reopened", "repositioning", "reposition",
        "refurbish", "refurbished", "reno", "delivered", "existing", "excluding", "excl",
    }
)
#: The words that make a path a ROOM figure outright.
ROOM_UNIT_TOKENS = frozenset({"rooms", "keys", "units"})
#: 2026-12-13 (pass-21 finding) — a duration ("under_construction_delivered_
#: months = 18", "supply_under_construction_avg_months") is never a room
#: count, so the refused-figure DISCLOSURE never names one as rooms. Final
#: review: the stage pickers are unchanged (a duration rule there dropped
#: real totals — "supply_under_construction_24_months = 800"); only a path
#: with a duration word and no room word, no number and no window word is
#: left out of the disclosure.
DURATION_TOKENS = frozenset(
    {"months", "month", "mos", "weeks", "week", "days", "day", "years", "duration", "timeline"}
)


#: A window over which rooms are counted ("next twelve months", "past 2
#: years"): a window word anywhere in the path.
_WINDOW_WORDS = frozenset(
    {"next", "last", "past", "coming", "following", "within", "trailing", "forward", "upcoming", "ahead",
     "one", "two", "three", "four", "five", "six", "twelve", "eighteen", "twenty", "thirty"}
)


def _is_duration_path(toks: Sequence[str]) -> bool:
    tokset = set(toks)
    if tokset & ROOM_UNIT_TOKENS or tokset & _WINDOW_WORDS or any(tok.isdigit() for tok in toks):
        return False
    return bool(tokset & DURATION_TOKENS)


def _is_renovation(text: str | None) -> bool:
    return bool(text) and RENOVATION_EVIDENCE_RE.search(text) is not None  # type: ignore[arg-type]


#: ``renovation`` is not a pipeline stage: a listed project in it is an existing
#: hotel under renovation / temporarily closed (QA round 6), never summed.
Bucket = Literal["under_construction", "final_planning", "planned", "renovation"]
ShareBasis = Literal["reported", "computed"]
#: FON-126 — where a pipeline ROOM total came from: ``"reported"`` = the
#: report's own stated total row (``under_construction.total_rooms``,
#: ``property_overview.rooms_under_construction_total`` …); ``"summed"`` =
#: the listed projects' keys added up by status, used only when the report
#: states no total.
RoomsBasis = Literal["reported", "summed"]

# Unit guard for ``*_change*`` growth candidates. The live CBRE Horizons
# rows ``cbre_horizons.overall_supply.2025_ytd.demand_change = -35997`` and
# ``…supply_change = 48998`` are room-night / room DELTAS, not rates — and,
# ranked as the latest annual actual, they were shown as "-35,997%" demand
# growth. A candidate is a rate only when it is a fraction (|v| ≤ 1.5) or a
# plausible percent (|v| ≤ 150 with a % / pct hint on the unit, in the path
# or in the raw text); anything larger is an absolute change, surfaced as a
# level with provenance, never as a rate.
RATE_FRACTION_MAX = 1.5
RATE_PERCENT_MAX = 150.0
_PCT_HINT_TOKENS = frozenset({"pct", "percent", "percentage"})
_PCT_UNITS = frozenset({"pct", "percent", "%"})
_SUBJECTS = frozenset({"demand", "supply"})


#: Review pass 5 (F34) — CoStar's "U/C" cell: ``_SPLIT_RE`` splits on "/", so
#: it tokenised to ["u", "c"] (no stage token → the project fell to the default
#: bucket, and the cell read as a sentence fragment that could inherit a
#: renovation sibling). It is normalised to the single token "uc" first.
_UC_SLASH_RE = re.compile(r"\bu\s*/\s*c\b")


def _stage_text(name: str) -> str:
    """Lower-cased, with "u/c" written as "uc" (F34) — applied before any split."""
    return _UC_SLASH_RE.sub("uc", name.lower())


def _tokens(name: str) -> list[str]:
    return [t for t in _SPLIT_RE.split(_stage_text(name)) if t]


def _status_tokens(status: str) -> list[str]:
    """The tokens of a status cell with the cell separators (dashes, colons,
    brackets, slashes, pipes, commas) read as spaces (F52 / F60)."""
    return _tokens(_CELL_SEPARATOR_RE.sub(" ", _stage_text(status)))


#: Review pass 13 — a status cell is counted ONLY when it IS a known stage
#: name or a known outcome. Passes 9-13 tried word-position rules over free
#: text; every one of them mis-read some plausible cell, either summing an
#: unsourced stage or dismissing a live project without saying so. The counted
#: set is now this closed vocabulary (after the separators, a leading label
#: word and date / estimate words are set aside); ANY other non-blank status is
#: disclosed in the "Stage not read" sentence and counted in no stage.
_STAGE_CELLS: dict[tuple[str, ...], Bucket] = {
    ("under", "construction"): "under_construction",
    ("under", "const"): "under_construction",
    ("uc",): "under_construction",
    ("in", "construction"): "under_construction",
    ("under", "development"): "under_construction",
    ("construction",): "under_construction",
    ("const",): "under_construction",
    ("final", "planning"): "final_planning",
    ("planning", "final"): "final_planning",
    ("final",): "final_planning",
    ("planning",): "planned",
    ("early", "planning"): "planned",
    ("pre", "planning"): "planned",
    ("preplanning",): "planned",
    ("in", "planning"): "planned",
    # Review pass 14: never "Early" or "Deferred" alone — "Early 2027" is a
    # timing, and a deferred project is shelved (like "Under Construction (on
    # hold)", disclosed rather than summed).
    **{(t,): "planned" for t in PLANNED_TOKENS - {"early", "deferred"}},
}
#: The construction stages a completion word can follow ("Under Construction
#: (complete)", "U/C: delivered", "Construction Completed") — a delivered project.
_CONSTRUCTION_CELLS = tuple(k for k, v in _STAGE_CELLS.items() if v == "under_construction")
#: A label word that can precede the status ("Status: Delivered", "Now open",
#: "Project cancelled", "Currently under construction").
_STATUS_FILLER = frozenset({"status", "currently", "now", "project", "since"})
#: Date / estimate words set aside before the vocabulary lookup ("Under
#: Construction (est. Q2 2026)", "Construction 2026"). An OUTCOME with one is
#: not an outcome: "Open Q3 2026" / "Delivered 2027" may be in the future.
#: Review pass 14 / 15: a bare date beside a stage name is set aside — the
#: report printed the stage. A stage with an opening / delivery NOTE ("U/C
#: (opens 2027)", "UC — 2024 delivery") is not a stage name, so it is
#: disclosed like any other note.
_STATUS_DATE_RE = re.compile(r"^(?:(?:19|20)\d{2}|q[1-4]|h[12]|est|estimated|expected)$")

StatusReading = Literal["under_construction", "final_planning", "planned", "outcome"]


def _status_words(status: str) -> tuple[list[str], bool]:
    """The cell's words with a leading label word removed and the date /
    estimate words set aside; and whether any date word was set aside."""
    toks = _status_tokens(status)
    while toks and toks[0] in _STATUS_FILLER:
        toks = toks[1:]
    words = [t for t in toks if not _STATUS_DATE_RE.match(t)]
    return words, len(words) != len(toks)


def _read_status(status: str) -> StatusReading | None:
    """The ONE reading of a status cell, shared by ``_bucket_for`` and
    ``stage_unread`` (F60): a supply stage when the cell IS a stage name
    (``_STAGE_CELLS``); ``outcome`` when it IS an undated outcome word
    ("Delivered", "Existing", "Complete") or a construction stage followed by a
    completion word ("Under Construction (complete)"); otherwise None — a
    status the reader does not count, which ``stage_unread`` discloses."""
    words, dated = _status_words(status)
    key = tuple(words)
    if key in _STAGE_CELLS:
        return _STAGE_CELLS[key]  # type: ignore[return-value]
    if dated:
        return None
    if len(key) == 1 and key[0] in STATUS_OUTCOME_TOKENS:
        return "outcome"
    for stage in _CONSTRUCTION_CELLS:
        if len(key) == len(stage) + 1 and key[: len(stage)] == stage and key[-1] in NOTE_OUTCOME_TOKENS:
            return "outcome"
    return None


def _path_tokens(field_name: str) -> list[str]:
    """Tokens of a field path with its namespace prefix stripped."""
    lname = field_name.strip().lower()
    for prefix in _NAMESPACE_PREFIXES:
        if lname.startswith(prefix):
            lname = lname[len(prefix):]
            break
    return _tokens(lname)


def _year_of(tokens: Iterable[str]) -> int | None:
    for t in tokens:
        if _YEAR_RE.match(t):
            return int(t)
    return None


def _quarter_of(tokens: Iterable[str]) -> int | None:
    for t in tokens:
        m = _QUARTER_RE.match(t)
        if m:
            return int(m.group(1))
    return None


def _period_tags(rows: Sequence[FieldRow]) -> dict[str, str]:
    """``<parent path>`` → the ``.period`` sibling's value (CBRE convention)."""
    out: dict[str, str] = {}
    for r in rows:
        lname = r.lname
        if lname.endswith(".period") and isinstance(r.value, str):
            out.setdefault(lname[: -len(".period")], r.value.strip().lower())
    return out


def _is_forecast(row: FieldRow, tokens: list[str], tags: dict[str, str], as_of_year: int) -> bool:
    if set(tokens) & FORECAST_TOKENS:
        return True
    if row.period and "forecast" in row.period:
        return True
    parent = row.lname.rsplit(".", 1)[0]
    if "forecast" in tags.get(parent, ""):
        return True
    year = _year_of(tokens)
    return year is not None and year > as_of_year


# ───────────────────────────── readings ─────────────────────────────


@dataclass(frozen=True)
class GrowthReading:
    value_pct: float | None
    period_label: str | None
    basis: Literal["reported", "derived_from_series"] | None
    inputs: list[FieldRef]
    reason: str | None
    detail: str | None
    #: The report's forecast for the same series, shown AS forecast — never
    #: in place of an actual.
    forecast_pct: float | None = None
    forecast_label: str | None = None
    forecast_input: FieldRef | None = None
    #: An absolute demand change the report states (room nights, as
    #: printed) that the unit guard kept OUT of the rate — a level with
    #: provenance, never shown as a percentage.
    demand_room_nights_change: FieldRef | None = None
    demand_room_nights_change_period: str | None = None


@dataclass(frozen=True)
class PipelineHotel:
    """One pipeline project row (canonical, submarket-report list or export)."""

    name: str | None
    keys: int | None
    #: The status as printed ("Under Construction", "Final Planning", …).
    status: str | None
    bucket: Bucket | None
    market: str | None
    submarket: str | None
    expected_open: str | None
    doc_name: str | None
    doc_id: str | None
    page: int | None
    source_prefix: str
    keys_ref: FieldRef | None = None
    #: QA round 6 — the extractor's raw text the stage was decided from (the
    #: status ref's ``raw_text``; the name / rooms refs' when there is no
    #: status ref). None when the extraction carries no raw text.
    evidence: str | None = None
    #: QA round 6 review (F1a) — for a ``renovation`` project only: ``"stated"``
    #: when its own evidence / status carries the renovation language,
    #: ``"inferred"`` when it was read from the same sentence as a named
    #: renovation project (the sibling rule). None on every supply-stage row.
    basis: Literal["stated", "inferred"] | None = None
    #: Review pass 20 — True when the row is counted in no stage ONLY because
    #: its own cell notes a renovation beside a readable stage (or beside no
    #: status); the web labels it "Not counted" whatever its status wording.
    renovation_noted: bool = False
    #: 2026-12-13 — the qualifier the report files this project under
    #: ("on hold" for ``under_construction.on_hold.1.*``): the project is
    #: counted in no stage and named in the detail; the web labels it.
    filed_under: str | None = None


@dataclass(frozen=True)
class _GroupReading:
    """What a listed group's own path says about it (``_group_reading``)."""

    label: str
    kind: Literal["renovation", "held", "final_planning", "planned"]
    #: A nameless group with no project index is a stated FIGURE the report
    #: filed under the namespace, not a project.
    figure: bool


#: Methodology review: every works-on-an-existing-hotel word in
#: ``NOT_SUPPLY_TOKENS`` makes a renovation group, not a hold.
_RENOVATION_GROUP_TOKENS = frozenset(
    {"reno", "refurbish", "refurbished", "repositioning", "reposition", "reopen", "reopening", "reopened"}
)


def _group_reading(segs: Sequence[str] | None, *, named: bool) -> _GroupReading | None:
    """2026-12-13 (pass-21 finding + the "named qualifier groups" item) — the
    group path between ``under_construction.`` and the attribute
    ("on_hold.1" in ``under_construction.on_hold.1.name``) is a GROUPING only
    when it carries a project index or the group has no name; a named group
    with no index ("bank_tower_renovation") is the project's own slug and says
    nothing. A grouping that names works on an existing hotel is a renovation
    listing; one that names a hold, a shelved project or delivered / existing
    rooms counts in no stage; one that names final planning or a planned
    stage is that stage's default (a printed status still decides)."""
    if not segs:
        return None
    indexed = any(s.isdigit() for s in segs)
    if named and not indexed:
        return None
    words = [w for s in segs if not s.isdigit() for w in re.split(r"[_\-\s]+", s.lower()) if w]
    if not words:
        return None
    toks = set(words)
    if toks & {"excluding", "excl", "excluded", "except", "non", "ex"}:
        return None  # "excluding_renovations" says what the list is NOT
    kind: Literal["renovation", "held", "final_planning", "planned"]
    if toks & (RENOVATION_PATH_TOKENS | RENOVATION_CLOSED_TOKENS | _RENOVATION_GROUP_TOKENS):
        kind = "renovation"
    elif toks & (NOT_SUPPLY_TOKENS | (STATUS_OUTCOME_TOKENS - {"open"})):
        kind = "held"  # incl. opened / completed / operating groups (final review)
    elif {"final", "planning"} <= toks:
        kind = "final_planning"
    elif toks & (PLANNED_TOKENS - {"early", "deferred"}) or "planning" in toks:
        kind = "planned"
    else:
        return None
    return _GroupReading(" ".join(words), kind, figure=not named and not indexed)


def merge_listed_projects(
    hotels: Sequence[PipelineHotel],
) -> tuple[list[PipelineHotel], list[str]]:
    """The listed projects as the Market tab shows them
    (``MarketTab.mergePipelineHotels``): copies with the same normalised name
    and compatible keys (greedy, in list order, keys carried forward) are ONE
    project. 2026-12-13 — its status, stage and renovation note come from ONE
    copy (the first whose printed status decides — a stage, a hold group, a
    renovation note — else the first that decides at all, else the first with
    a printed status), so a
    merged row never shows one copy's stage beside another copy's status; its
    keys are the first stated. Every stage sum is made from these rows, so a
    project listed twice is counted once. Returns the merged rows and the
    names of projects whose copies carried different stages."""

    def norm(name: str | None) -> str:
        return re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).strip()

    groups: list[tuple[str, list[PipelineHotel], list[int | None]]] = []
    for h in hotels:
        nm = norm(h.name)
        found = None
        if nm:
            for g in groups:
                keys = g[2][0]
                if g[0] == nm and (keys is None or h.keys is None or keys == h.keys):
                    found = g
                    break
        if found is None:
            groups.append((nm, [h], [h.keys]))
            continue
        found[1].append(h)
        if found[2][0] is None:
            found[2][0] = h.keys
    merged: list[PipelineHotel] = []
    conflicts: list[str] = []
    for _nm, copies, _keys in groups:
        if len(copies) == 1:
            merged.append(copies[0])
            continue
        def decided(c: PipelineHotel) -> bool:
            return c.bucket is not None or bool(c.filed_under) or c.renovation_noted

        # Review d13b: a copy whose printed status DECIDES (a stage, a hold
        # group, a renovation note) leads; then any deciding copy (a list's
        # default stage); then a printed status; then the first copy. A copy
        # printing "Open" or "TBD" never takes a staged copy's rooms away.
        lead = (
            next((c for c in copies if (c.status or "").strip() and decided(c)), None)
            or next((c for c in copies if decided(c)), None)
            or next((c for c in copies if (c.status or "").strip()), None)
            or copies[0]
        )
        keyed = next((c for c in copies if c.keys is not None), None)
        first = copies[0]
        merged.append(
            replace(
                first,
                keys=keyed.keys if keyed else None,
                keys_ref=keyed.keys_ref if keyed else first.keys_ref,
                # Parity review: the lead copy's own status, never another copy's.
                status=lead.status,
                bucket=lead.bucket,
                renovation_noted=lead.renovation_noted,
                filed_under=lead.filed_under,
                evidence=lead.evidence,
                expected_open=next(
                    (c.expected_open for c in copies if (c.expected_open or "").strip()), first.expected_open
                ),
                market=next((c.market for c in copies if c.market is not None), None),
                submarket=next((c.submarket for c in copies if c.submarket is not None), None),
            )
        )
        # A copy filed under a hold is a different stage reading from a staged
        # copy: either way the disagreement is said.
        # Every copy that says something — a stage, a hold group, a renovation
        # note, or a printed status that gives no stage ("Open", "TBD").
        readings = {
            c.bucket or (f"filed:{c.filed_under}" if c.filed_under else None)
            or ("renovation_noted" if c.renovation_noted else None)
            or f"status:{(c.status or '').strip().lower()}"
            for c in copies
            if decided(c) or (c.status or "").strip()
        }
        if len(readings) > 1:
            conflicts.append(first.name or "")
    return merged, conflicts


@dataclass(frozen=True)
class PipelineFilter:
    """How the multi-market export was narrowed to the deal's market."""

    terms: list[str]
    matched: int
    total: int
    doc_name: str | None
    note: str | None
    #: Export rows carrying neither a ``market`` nor a ``submarket`` — not
    #: counted as matched or unmatched (live: 27 of 30). FON-60: also every
    #: export row when the export names no market at all — such a row is
    #: never taken as the deal's supply (no market is invented for it).
    market_unknown_rows: int = 0
    #: Submarket-report list rows (canonical ``under_construction.<n>`` /
    #: ``pipeline_hotel_<n>``) that themselves name a market or submarket
    #: which is not the deal's — never listed. Export rows naming another
    #: market are the unmatched remainder of ``total`` - ``matched``.
    other_market_rows: int = 0
    #: FON-126 — the projects that ARE listed (from any source) and the
    #: documents they came from, so the note and the table can say where the
    #: listed hotels come from when the export contributed none of them
    #: (live: 9 projects from the CoStar submarket PDF under a note about the
    #: Supply workbook's 45 market-less rows).
    listed_count: int = 0
    listed_docs: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SupplyReading:
    existing_rooms: int | None
    existing_period_label: str | None
    under_construction_rooms: int | None
    final_planning_rooms: int | None
    planned_rooms: int | None
    #: under-construction share of inventory, percent points.
    under_construction_pct: float | None
    #: final-planning share of inventory, percent points.
    final_planning_pct: float | None
    reported_supply_change_pct: float | None
    reported_supply_change_period: str | None
    inputs: list[FieldRef]
    reason: str | None
    detail: str | None
    under_construction_pct_basis: ShareBasis | None = None
    final_planning_pct_basis: ShareBasis | None = None
    forecast_supply_change_pct: float | None = None
    forecast_supply_change_period: str | None = None
    #: Pipeline projects IN the deal's market (export rows that passed the
    #: filter, canonical rows, and the submarket report's own list).
    pipeline_hotels: list[PipelineHotel] | None = None
    pipeline_filter: PipelineFilter | None = None
    #: An absolute supply change the report states (rooms, as printed) that
    #: the unit guard kept OUT of ``reported_supply_change_pct``.
    supply_rooms_change: FieldRef | None = None
    supply_rooms_change_period: str | None = None
    #: FON-126 — whether each room total is the report's own stated figure
    #: ("reported") or the listed projects summed by status ("summed").
    #: None when the figure is unavailable.
    under_construction_rooms_basis: RoomsBasis | None = None
    final_planning_rooms_basis: RoomsBasis | None = None
    planned_rooms_basis: RoomsBasis | None = None
    #: QA round 5 (review 5, important C) — each dashed row's OWN reason code,
    #: None where the figure is present: ``no_document`` with no market study
    #: on the deal, ``listed_without_counts`` for a stage the report lists
    #: without key counts, else ``no_source``. The top-level ``reason`` is the
    #: tile's (the under-construction share); a stage-specific code there must
    #: not be read onto the other rows.
    existing_reason: str | None = None
    under_construction_reason: str | None = None
    final_planning_reason: str | None = None
    planned_reason: str | None = None
    supply_change_reason: str | None = None
    #: QA round 6 — listed projects whose evidence is renovation language
    #: (existing hotels closed / being renovated): bucket ``renovation``, kept
    #: out of ``pipeline_hotels`` and of every stage count; their listed keys
    #: summed; and the report's own stated temporarily-closed-for-renovation
    #: room count when it prints one (None when it does not).
    renovation_hotels: list[PipelineHotel] | None = None
    renovation_rooms_listed: int | None = None
    renovation_rooms_temporarily_closed: int | None = None
    #: Review pass 5 (F36) — listed projects (in the deal's market) whose
    #: stated status the reader maps to no stage ("Opening", "Coming soon"):
    #: still listed in ``pipeline_hotels`` with their status as printed, but in
    #: no stage count or sum. Said in ``detail`` so nothing drops silently.
    stage_unread_rows: int = 0


# ───────────────────────────── growth candidates ─────────────────────────────


@dataclass(frozen=True)
class _GrowthCandidate:
    rank: tuple[int, int, int]
    order: int
    value: float
    label: str
    ref: FieldRef
    is_forecast: bool


def _rank(is_ttm: bool, year: int | None, quarter: int | None, is_forecast: bool) -> tuple[int, int, int]:
    """Lower sorts first: TTM actual, latest annual actual, undated, latest
    quarterly, earliest forecast."""
    if is_forecast:
        return (4, year or 9999, 0)
    if is_ttm:
        return (0, 0, 0)
    if year is not None and quarter is not None:
        return (3, -year, -quarter)
    if year is not None:
        return (1, -year, 0)
    return (2, 0, 0)


def _label(
    is_ttm: bool, year: int | None, quarter: int | None, is_forecast: bool, is_ytd: bool = False
) -> str:
    """``TTM`` / ``2025 Q1`` / ``2025 YTD`` / ``2025`` (+ `` forecast``) / ``as reported``.

    A year-to-date row (``cbre_horizons.overall_supply.2025_ytd.demand_pct_change``)
    is a partial year and must never be labelled as the full year.
    """
    if is_ttm:
        return "TTM"
    suffix = " forecast" if is_forecast else ""
    if year is not None and quarter is not None:
        return f"{year} Q{quarter}{suffix}"
    if year is not None and is_ytd:
        return f"{year} YTD{suffix}"
    if year is not None:
        return f"{year}{suffix}"
    if is_ytd:
        return f"YTD{suffix}"
    return "forecast" if is_forecast else "as reported"


def _rate_points(row: FieldRow, tokset: set[str]) -> tuple[float | None, float | None]:
    """``(percent points, raw value)`` for a ``*_change*`` candidate.

    Points are None when the unit guard says the value is an absolute
    delta (|v| > 1.5 without a % / pct hint, or |v| > 150 regardless);
    the raw value is None when the cell isn't numeric at all.
    """
    raw = coerce_float(row.value)
    if raw is None:
        return None, None
    if abs(raw) <= RATE_FRACTION_MAX:
        return pct_points(row.value), raw
    hinted = (
        row.unit in _PCT_UNITS
        or bool(tokset & _PCT_HINT_TOKENS)
        or (isinstance(row.value, str) and "%" in row.value)
    )
    if abs(raw) <= RATE_PERCENT_MAX and hinted:
        return raw, raw
    return None, raw


def _growth_candidates(
    rows: Sequence[FieldRow], subject: str, *, as_of_year: int
) -> tuple[list[_GrowthCandidate], list[_GrowthCandidate]]:
    """``(rates, absolute changes)`` for ``demand`` / ``supply``, each
    sorted best-first. Absolute changes carry the raw value as printed."""
    tags = _period_tags(rows)
    rates: list[_GrowthCandidate] = []
    deltas: list[_GrowthCandidate] = []
    for order, r in enumerate(rows):
        if not r.lname.startswith(GROWTH_PREFIXES) or r.lname.startswith(PIPELINE_EXPORT_PREFIX):
            continue
        toks = _path_tokens(r.field_name)
        tokset = set(toks)
        if subject not in tokset or not (tokset & GROWTH_TOKENS):
            continue
        # When the leaf names a subject it must be THIS one: the CBRE row
        # ``overall_supply.2025_ytd.demand_change`` is a demand figure even
        # though "supply" sits in its parent path.
        leaf_subjects = set(_tokens(r.lname.rsplit(".", 1)[-1])) & _SUBJECTS
        if leaf_subjects and subject not in leaf_subjects:
            continue
        if tokset & (NOT_SUBMARKET_TOKENS - SHARE_TOKENS):
            continue
        points, raw = _rate_points(r, tokset)
        if raw is None:
            continue
        is_ttm = bool(tokset & TTM_TOKENS)
        is_ytd = bool(tokset & YTD_TOKENS)
        year = _year_of(toks)
        quarter = _quarter_of(toks)
        fc = _is_forecast(r, toks, tags, as_of_year)
        cand = _GrowthCandidate(
            rank=_rank(is_ttm, year, quarter, fc), order=order,
            value=points if points is not None else raw,
            label=_label(is_ttm, year, quarter, fc, is_ytd), ref=FieldRef.of(r), is_forecast=fc,
        )
        (rates if points is not None else deltas).append(cand)
    key = lambda c: (c.rank, c.order)  # noqa: E731
    return sorted(rates, key=key), sorted(deltas, key=key)


def _pick_reported_growth(
    rows: Sequence[FieldRow], subject: str, *, as_of_year: int
) -> tuple[_GrowthCandidate | None, _GrowthCandidate | None, _GrowthCandidate | None]:
    """(best actual rate, earliest forecast rate, best actual absolute
    change) for ``demand`` / ``supply``."""
    rates, deltas = _growth_candidates(rows, subject, as_of_year=as_of_year)
    actual = next((c for c in rates if not c.is_forecast), None)
    forecast = next((c for c in rates if c.is_forecast), None)
    level = next((c for c in deltas if not c.is_forecast), None)
    return actual, forecast, level


def _pick_year_series(
    rows: Sequence[FieldRow], subject: str, *, as_of_year: int, forbid: frozenset[str]
) -> dict[int, tuple[float, FieldRef]]:
    """``{year: (value, ref)}`` of a level (not growth) series — actual years only."""
    tags = _period_tags(rows)
    out: dict[int, tuple[float, FieldRef]] = {}
    for r in rows:
        if not r.lname.startswith(GROWTH_PREFIXES) or r.lname.startswith(PIPELINE_EXPORT_PREFIX):
            continue
        toks = _path_tokens(r.field_name)
        tokset = set(toks)
        if subject not in tokset or (tokset & GROWTH_TOKENS) or (tokset & forbid):
            continue
        year = _year_of(toks)
        if year is None or _quarter_of(toks) is not None or _is_forecast(r, toks, tags, as_of_year):
            continue
        if r.unit in {"pct", "percent", "%", "ratio"}:
            continue
        v = coerce_float(r.value)
        if v is None or v <= 0:
            continue
        out.setdefault(year, (v, FieldRef.of(r)))
    return out


def read_demand_growth(
    rows: Sequence[FieldRow], *, has_documents: bool, as_of_year: int | None = None
) -> GrowthReading:
    as_of = as_of_year or date.today().year
    if not has_documents:
        return GrowthReading(
            value_pct=None, period_label=None, basis=None, inputs=[],
            reason=REASON_NO_DOCUMENT,
            detail="No market study / CoStar submarket report is on the deal.",
        )
    actual, forecast, level = _pick_reported_growth(rows, "demand", as_of_year=as_of)
    fc_kwargs: dict[str, Any] = (
        {"forecast_pct": round(forecast.value, 4), "forecast_label": forecast.label, "forecast_input": forecast.ref}
        if forecast
        else {}
    )
    if level is not None:
        fc_kwargs["demand_room_nights_change"] = level.ref
        fc_kwargs["demand_room_nights_change_period"] = level.label
    if actual is not None:
        return GrowthReading(
            value_pct=round(actual.value, 4), period_label=actual.label, basis="reported",
            inputs=[actual.ref], reason=None, detail=None, **fc_kwargs,
        )
    series = _pick_year_series(
        rows, "demand", as_of_year=as_of, forbid=NOT_SUBMARKET_TOKENS | PIPELINE_TOKENS
    )
    if len(series) >= 2:
        years = sorted(series)
        latest, prior = years[-1], years[-2]
        v_latest, ref_latest = series[latest]
        v_prior, ref_prior = series[prior]
        growth = (v_latest / v_prior - 1.0) * 100.0
        return GrowthReading(
            value_pct=round(growth, 4),
            period_label=f"{prior}→{latest}",
            basis="derived_from_series",
            inputs=[ref_prior, ref_latest],
            reason=None,
            detail=f"Derived from the demand series: {latest} ÷ {prior} - 1.",
            **fc_kwargs,
        )
    return GrowthReading(
        value_pct=None, period_label=None, basis=None, inputs=[],
        reason=REASON_NO_SOURCE,
        detail="Demand growth (or a two-year demand series) is not in the uploaded reports.",
        **fc_kwargs,
    )


# ───────────────────────────── rooms + shares ─────────────────────────────


def _pick_rooms(
    rows: Sequence[FieldRow],
    *,
    prefixes: tuple[str, ...],
    require_all: frozenset[str] = frozenset(),
    require_any: frozenset[str] = ROOMS_TOKENS,
    forbid: frozenset[str] = frozenset(),
    year_mode: Literal["undated", "dated"] = "undated",
    as_of_year: int,
) -> tuple[int, str | None, FieldRef] | None:
    """A room count whose path tokens satisfy the rule.

    ``year_mode="undated"`` → the first (newest) figure with no year in its
    path; ``"dated"`` → the latest ACTUAL year of a year-keyed series (the
    period label is that year). A non-integral value (a 0.057 share the
    LLM filed under a rooms-ish name) never counts as rooms.
    """
    tags = _period_tags(rows)
    dated: dict[int, tuple[int, FieldRef]] = {}
    for r in rows:
        if not r.lname.startswith(prefixes) or r.lname.startswith(PIPELINE_EXPORT_PREFIX):
            continue
        if PIPELINE_HOTEL_RE.match(r.lname):
            continue
        toks = _path_tokens(r.field_name)
        tokset = set(toks)
        if require_all and not require_all <= tokset:
            continue
        if require_any and not (tokset & require_any):
            continue
        if tokset & (forbid | GROWTH_TOKENS):
            continue
        if r.unit in {"pct", "percent", "%", "ratio", "usd"}:
            continue
        year = _year_of(toks)
        if (year is None) != (year_mode == "undated"):
            continue
        f = coerce_float(r.value)
        if f is None or f < 0 or abs(f - round(f)) > 1e-9:
            continue
        v = round(f)
        if year is None:
            return (v, None, FieldRef.of(r))
        if not _is_forecast(r, toks, tags, as_of_year):
            dated.setdefault(year, (v, FieldRef.of(r)))
    if dated:
        latest = max(dated)
        v, ref = dated[latest]
        return (v, str(latest), ref)
    return None


def quoted_doc_name(name: str | None) -> str:
    """A document name safe to interpolate between straight double quotes.

    Review 12 (important A): any straight ``"`` inside the name becomes U+201D
    (”) so the web's quote-aware sentence splitter sees exactly one opening
    and one closing quote around the name.
    """
    return (name or "the market study").replace('"', "\u201d")


def _pick_existing_rooms(
    rows: Sequence[FieldRow], *, as_of_year: int
) -> tuple[int, str | None, FieldRef] | None:
    """The submarket's existing inventory.

    1. An undated ``market_study.*`` figure whose path says existing /
       inventory / total / current rooms (``market_study.supply.existing_rooms``).
    2. An undated ``property_overview.*`` figure that says inventory / existing
       rooms (the generic extractor's home for the report header).
    3. Otherwise the latest actual year of the supply series.
    Pipeline, subject-hotel and comp-set room counts never qualify.

    Review 10 (important B): a candidate of 0 is the extractor's blank, not a
    count — it is treated like a bare "rooms" figure and the search goes on
    through the later candidates (the header figure, the latest actual year of
    the supply series). The 0 is returned only when NO qualifying candidate is
    non-zero, so the caller's stated-0-is-blank rule applies to a report that
    states 0 and nothing else, never to one that also states the inventory.
    """
    forbid = PIPELINE_TOKENS | NOT_SUBMARKET_TOKENS
    zero: tuple[int, str | None, FieldRef] | None = None
    for cand in _existing_rooms_candidates(rows, forbid=forbid, as_of_year=as_of_year):
        if cand[0] != 0:
            return cand
        zero = zero or cand
    return zero


def _existing_rooms_candidates(
    rows: Sequence[FieldRow], *, forbid: frozenset[str], as_of_year: int
) -> Iterator[tuple[int, str | None, FieldRef]]:
    """Every qualifying existing-inventory figure, best source first."""
    remaining = list(rows)
    while True:
        undated = _pick_rooms(
            remaining, prefixes=("market_study.",), require_any=ROOMS_TOKENS, forbid=forbid,
            year_mode="undated", as_of_year=as_of_year,
        )
        if undated is None:
            break
        if set(_path_tokens(undated[2].field_name)) & EXISTING_TOKENS:
            yield undated
        # A bare undated "rooms" figure that doesn't say what it is (or a
        # candidate already yielded) — drop it and look for the next one.
        remaining = [
            r for r in remaining
            if not (r.field_name == undated[2].field_name and r.doc_id == undated[2].doc_id)
        ]
    header_rows = list(rows)
    while True:
        header = _pick_rooms(
            header_rows, prefixes=("property_overview.",), require_all=frozenset(), require_any=ROOMS_TOKENS,
            forbid=forbid, year_mode="undated", as_of_year=as_of_year,
        )
        if header is None:
            break
        if set(_path_tokens(header[2].field_name)) & frozenset({"inventory", "existing"}):
            yield header
        header_rows = [
            r for r in header_rows
            if not (r.field_name == header[2].field_name and r.doc_id == header[2].doc_id)
        ]
    dated = _pick_rooms(
        rows, prefixes=("market_study.",), require_any=ROOMS_TOKENS, forbid=forbid,
        year_mode="dated", as_of_year=as_of_year,
    )
    if dated is not None:
        yield dated


def _pick_reported_share(
    rows: Sequence[FieldRow], require_all: frozenset[str]
) -> tuple[float, FieldRef] | None:
    """The report's own "<stage> as % of inventory" figure, percent points."""
    for r in rows:
        if not r.lname.startswith(("market_study.", "property_overview.")) or r.lname.startswith(PIPELINE_EXPORT_PREFIX):
            continue
        tokset = set(_path_tokens(r.field_name))
        if not require_all <= tokset or not (tokset & SHARE_TOKENS):
            continue
        if tokset & GROWTH_TOKENS or tokset & {"hotels", "projects", "subject"}:
            continue
        v = pct_points(r.value)
        if v is None or v < 0 or v > 100:
            continue
        return round(v, 4), FieldRef.of(r)
    return None


# ───────────────────────────── pipeline rows ─────────────────────────────


def _bucket_for(status: str | None, *, default: Bucket | None, evidence: str | None = None) -> Bucket | None:
    """The stage a listed project belongs to.

    QA round 6: renovation language in the project's evidence (the raw text
    its status — or, without one, its name / rooms — was read from) or in the
    status value itself makes it a ``renovation`` project — an existing hotel,
    not pipeline supply — when that language is in a SENTENCE. When the
    evidence is a printed stage cell (``_is_printed_stage_cell``: the stage
    phrase is everything before the first dash / colon / bracket, or a short
    cell led by a stage word) the printed stage wins and the renovation regex
    is consulted on the status VALUE only (F1b / F8 / F16). The three supply
    stages are read from the status against the closed vocabulary
    (``_read_status``).
    """
    if _is_renovation(status):
        return "renovation"
    # Review pass 9 (F53) / 13 / 14: a "Construction — adaptive reuse /
    # renovation of the former bank tower" cell is prose for the regex (F49),
    # but when the extractor STATED a status that is a stage or one the reader
    # discloses as unread ("Under Construction (on hold)") — never an outcome
    # word, which would drop an existing hotel closed for renovation from every
    # list — and the cell leads with the construction word then a dash / colon
    # / bracket (not the comma-led Raleigh sentence), the status decides, as
    # "Under Construction — …" does by its printed phrase lead (F1b / F16).
    stated = bool(status and status.strip())
    if (
        evidence
        and not _is_printed_stage_cell(evidence)
        and _is_renovation(evidence)
        and not (_CONSTRUCTION_DASH_LEAD_RE.match(evidence) and stated and _read_status(status) != "outcome")  # type: ignore[arg-type]
    ):
        return "renovation"
    # Review pass 18 (F1b decided, Prem 2026-12-12): a project whose OWN text
    # carries renovation language ("UNDER CONSTRUCTION — adaptive reuse /
    # renovation of the former bank tower", "Construction — renovation of …")
    # but is not read as a renovation sentence above is ambiguous — new supply
    # or works on an existing hotel. It is never counted in a stage from its
    # status: bucket None, shown as printed and disclosed (``stage_unread`` /
    # the blank-status sentence).
    if evidence and _is_renovation(evidence):
        return None
    if not stated:
        return default
    # Review pass 13: a stated status is read against the closed vocabulary
    # only — the list the row sits in never fills in a stage the status does
    # not name (``default`` applies to a BLANK status, above). An outcome is
    # not pipeline; any other status is disclosed by ``stage_unread``.
    reading = _read_status(status)  # type: ignore[arg-type]
    if reading is None or reading == "outcome":
        return None
    return reading  # type: ignore[return-value]


def stage_unread(status: str | None, evidence: str | None = None) -> bool:
    """Review pass 5 (F36) — the row states a status the reader maps to NO
    stage and to no not-pipeline outcome ("Opening", "Opening 2026", "Coming
    soon", "TBD"):
    neither counted in a stage nor dismissed as delivered / abandoned. Such a
    row is reported in ``SupplyReading.stage_unread_rows`` and the detail
    sentence, never dropped silently. False for a blank status (nothing was
    stated), for every readable stage, for renovation language and for the
    not-pipeline statuses."""
    if not status or not status.strip():
        return False
    if _bucket_for(status, default=None, evidence=evidence) is not None:
        return False
    # Review pass 10 (F60) / 11: the very reading ``_bucket_for`` used —
    # "Construction (completed)" is a delivered outcome, not unread.
    return _read_status(status) != "outcome"


def _is_renovation_noted(bucket: Bucket | None, status: str | None, evidence: str | None) -> bool:
    """Review pass 18/20 — counted in no stage ONLY because the project's own
    cell notes a renovation beside a readable stage (or beside no status)."""
    if bucket is not None or not evidence or not _is_renovation(evidence):
        return False
    st = (status or "").strip()
    return not st or _read_status(st) not in (None, "outcome")


_KEYS_ATTRS = frozenset({"rooms", "keys", "units", "room_count", "key_count"})
_STATUS_ATTRS = frozenset({"status", "stage", "phase", "pipeline_status"})
_OPEN_ATTRS = frozenset(
    {"expected_open", "expected_opening", "opening", "open_date", "delivery", "expected_delivery", "completion", "year_built"}
)


def _norm_term(s: str) -> str:
    """Lower-cased, commas and slashes read as separators ("Boston, MA" →
    "boston ma", "Miami Beach/South Beach" → "miami beach south beach")."""
    return " ".join(s.lower().replace(",", " ").replace("/", " ").split())


def _geo_matches(term: str, geo: str) -> bool:
    """The FULL normalised term equals the geo or appears in it as a whole
    phrase (token-aligned) — never a shared token: "miami beach" does not
    match "miami airport" or "miami"."""
    if term == geo:
        return True
    t, g = term.split(), geo.split()
    return bool(t) and any(g[i:i + len(t)] == t for i in range(len(g) - len(t) + 1))


def _matches_market(hotel_market: str | None, hotel_submarket: str | None, terms: Sequence[str]) -> bool:
    geo = [_norm_term(g) for g in (hotel_submarket, hotel_market) if isinstance(g, str) and g.strip()]
    return any(_geo_matches(t, g) for t in terms if t for g in geo)


def _renovation_evidence(g: Mapping[str, object]) -> str | None:
    """QA round 6 — the raw text a listed project's stage is decided from: the
    status ref's ``raw_text`` when the project has a status ref (the status
    decides, whatever its name's sentence says); otherwise the name / rooms
    refs' ``raw_text``. None when the extraction carries no raw text."""
    if "status" in g:
        raw = g.get("status_raw")
        return raw.strip() if isinstance(raw, str) and raw.strip() else None
    parts = [t.strip() for t in (g.get("name_raw"), g.get("keys_raw")) if isinstance(t, str) and t.strip()]
    return " ".join(dict.fromkeys(parts)) or None


#: Every word a PRINTED stage / status cell carries ("UNDER CONSTRUCTION",
#: "PLANNED", "Final Planning", "Open", "temporarily closed" …).
_STAGE_WORD_TOKENS = (
    PIPELINE_TOKENS | FINAL_PLANNING_TOKENS | PLANNED_TOKENS | NOT_PIPELINE_STATUS_TOKENS
    | RENOVATION_PATH_TOKENS | frozenset({"closed", "reopening", "reopen"})
)
#: The SUPPLY-stage words alone (no renovation / closed words): a printed stage
#: cell leads with one ("UNDER CONSTRUCTION", "Final Planning", "Planned").
_PRINTED_STAGE_TOKENS = PIPELINE_TOKENS | FINAL_PLANNING_TOKENS | PLANNED_TOKENS | NOT_PIPELINE_STATUS_TOKENS
#: Review pass 3 / 4 (F16, F20, F25) — the EXPLICIT supply-stage leads that make
#: a printed stage cell by themselves (never open / existing / operating, and —
#: F25 — never the everyday pipeline words "opening", "delivered", "deferred",
#: "abandoned" that ride along in PIPELINE_TOKENS).
#: Review pass 6 (F41): "entitled" and a bare "planning" are planned-stage
#: statuses (F35 / F36), so they lead a printed cell like "planned" does —
#: "Entitled — conversion / renovation of former office tower" is a cell.
#: Review pass 8 (F49): NOT the bare "construction" — as a lead it made prose
#: opening with the word ("Construction, renovation and reopening of the
#: Raleigh slated for 2027") a printed cell and silenced the renovation regex.
#: The ("under", "construction") phrase lead covers real cells; a single-word
#: "Construction" cell is printed only when the WHOLE cell is that word
#: (``_CONSTRUCTION_CELL_RE``, optionally with a year).
_SUPPLY_STAGE_LEADS = frozenset(
    {"uc", "planned", "proposed", "prospective", "unentitled", "entitled", "planning"}
)
#: Review pass 15: never "early" alone ("Early — closed for renovation …" is
#: not a stage) — "Early Planning" / "Pre-Planning" are phrase leads below.
#: Review pass 8 (F48 / F49) — the bare construction cell: the whole cell is
#: the word ("Construction", "CONSTRUCTION", "Const.", "Construction 2026") …
_CONSTRUCTION_CELL_RE = re.compile(r"^\s*const(?:ruction)?\.?(?:\s+(?:19|20)\d{2})?\s*$", re.IGNORECASE)
#: Review pass 9 (F53) — the construction word then a dash / colon / bracket
#: (NOT a comma: "Construction, renovation and reopening of the Raleigh …" is a
#: sentence). With an extracted status that names a stage, the status decides.
_CONSTRUCTION_DASH_LEAD_RE = re.compile(
    "^\\s*const(?:ruction)?\\.?\\s*(?:[—–:;()/|]|-\\s|\\s-)", re.IGNORECASE  # noqa: RUF001
)
#: Multi-token supply-stage phrases a printed cell leads with.
_STAGE_LEAD_PHRASES: tuple[tuple[str, ...], ...] = (
    ("under", "construction"),
    ("under", "const"),
    ("in", "construction"),
    ("final", "planning"),
    ("under", "development"),
    ("early", "planning"),
    ("pre", "planning"),
    ("in", "planning"),
)
#: Cell separators: em / en dash, a SPACED hyphen, colon, semicolon, brackets,
#: slash, pipe, comma. F25: a hyphen inside a word ("Under-Renovation") is not
#: a separator.
_CELL_SEPARATOR_RE = re.compile("[—–:;()/|,]|\\s-\\s|\\s-(?=\\S)|(?<=\\S)-\\s")  # noqa: RUF001 — the dashes CoStar prints
#: Review pass 15 — the separators that END a printed stage (dash, colon,
#: semicolon, bracket, slash, pipe): NOT a comma — "Currently under
#: construction, the renovation of the Delano …" is a sentence (as F49 found
#: for "Construction, renovation and reopening of the Raleigh …").
_STAGE_END_RE = re.compile("[—–:;()/|]|\\s-\\s|\\s-(?=\\S)|(?<=\\S)-\\s")  # noqa: RUF001
#: A leading label word and its punctuation ("Status: ", "Currently ").
_LABEL_PREFIX_RE = re.compile(r"^\s*(?:(?:status|currently|now|project|since)\b[\s:;,]*)+", re.IGNORECASE)
#: The first word, then a cell separator ("PLANNED — …", "Proposed (2027)", "Planned: …", "Planned - 2027").
_LEAD_THEN_SEPARATOR_RE = re.compile("^\\s*[^\\s—–:;()/|,]+\\s*(?:[—–:;()/|]|-\\s|\\s-)")  # noqa: RUF001


def _is_printed_stage_cell(text: str) -> bool:
    """Review pass 2 (F8) / 15 — evidence is a PRINTED stage cell only when it
    reads like one: a supply-stage phrase that is everything before the first
    dash / colon / bracket, a date beside it allowed, whatever the length
    after it ("UNDER CONSTRUCTION — adaptive reuse / renovation of the former
    bank tower", "Under Construction, est. 2026 — …"); a single stage word
    standing as the cell or before a separator ("Planned", "Proposed (2027)");
    or a SHORT (≤ ``SIBLING_FRAGMENT_MAX_WORDS`` words) cell led by an
    everyday status word or set in upper-case cell style with a stage token
    and no renovation phrase ("FINAL PLANNING"). Prose that merely
    contains an everyday stage word — "The 193-room Delano South Beach closed
    for renovation in 2024 and is planned to re-open in 2026" — is NOT a cell:
    the renovation regex reads it (F1b narrowed)."""
    # Cell separators (dashes, colons, brackets …) are not word characters:
    # "Planned: renovation" leads with the token "planned".
    toks = _tokens(_CELL_SEPARATOR_RE.sub(" ", _stage_text(text)))
    words = text.split()
    if not toks or not words:
        return False
    # Review pass 3 (F16) — a SUPPLY-stage PHRASE lead ("Under Construction —
    # adaptive reuse / renovation of the former bank tower", "Final planning -
    # repositioning …", "UC") is a printed stage whatever its case, its length
    # or the note after it. A single stage word standing as the cell ("Planned",
    # "PLANNED — full renovation and re-opening", "Proposed (2027)") is one too.
    # Review pass 13 / 14: a leading label word ("Status: Under Construction —
    # …", "Status: Planned — …") does not hide the lead of a short cell, or of
    # a cell whose stage is followed by a separator — the status reader skips
    # it too. A long sentence that opens with one
    # ("Currently under construction is a full renovation of the Delano …") is
    # prose for the renovation regex.
    lead_text = _LABEL_PREFIX_RE.sub("", text)
    head = _STAGE_END_RE.split(_stage_text(lead_text), maxsplit=1)[0]
    if not (len(words) <= SIBLING_FRAGMENT_MAX_WORDS or (head != _stage_text(lead_text) and len(head.split()) <= 3)):
        lead_text = text
        head = _STAGE_END_RE.split(_stage_text(text), maxsplit=1)[0]
    lead_toks = _tokens(_CELL_SEPARATOR_RE.sub(" ", _stage_text(lead_text))) or toks
    lead_words = lead_text.split() or words
    # Review pass 15: the phrase is the stage only when it is everything before
    # the first dash / colon / bracket (a date beside it allowed, after a comma
    # too: "Under Construction, est. 2026 — …") — "Under construction is the
    # renovation of the 193-room Delano" is a sentence.
    head_toks = tuple(t for t in _tokens(head.replace(",", " ")) if not _STATUS_DATE_RE.match(t))
    if head_toks in _STAGE_LEAD_PHRASES:
        return True
    if lead_toks[0] in _SUPPLY_STAGE_LEADS and (len(lead_words) == 1 or _LEAD_THEN_SEPARATOR_RE.match(lead_text)):
        return True
    # Review pass 8 (F49): a single-word "Construction" cell (optionally with a
    # year) is printed; "Construction, renovation and reopening of the Raleigh
    # …" is prose for the renovation regex.
    if _CONSTRUCTION_CELL_RE.match(text):
        return True
    # Everything else must be short to be a cell at all.
    if len(words) > SIBLING_FRAGMENT_MAX_WORDS:
        return False
    if toks[0] in _PRINTED_STAGE_TOKENS:
        # A single everyday-word lead (open / existing / planned / closed …,
        # F20: never an override, whatever its case): prose when a renovation
        # phrase follows it ("OPEN - CLOSED FOR RENOVATION UNTIL 2026",
        # "existing hotel closed for a refurbishment").
        return not _is_renovation(text)
    upper_style = text == text.upper() and any(c.isalpha() for c in text)
    return upper_style and bool(set(toks) & _SUPPLY_STAGE_LEADS) and not _is_renovation(text)


def _is_sentence_fragment(raw: str) -> bool:
    """A short prose fragment of a sentence ("the 140-room SLS South Beach
    Miami"): at most ``SIBLING_FRAGMENT_MAX_WORDS`` words, no stage word of any
    kind, and no development language (a fragment that says the project is
    slated to break ground describes NEW supply, whatever sentence it sits in)."""
    words = raw.split()
    if not words or len(words) > SIBLING_FRAGMENT_MAX_WORDS:
        return False
    if set(_tokens(raw)) & _STAGE_WORD_TOKENS:
        return False
    # Review pass 11 / 14 / 15: a cell that IS an outcome word, dated or not —
    # "Complete", "(Complete)", "Complete, 2025" (F61: "complete" is a
    # status-only word, kept out of the shared stage-word set) — is a printed
    # status, not a prose fragment: it never inherits a renovation sibling.
    # "complete gut rehab of the SLS" and "the complete 140-room SLS South
    # Beach" are still fragments.
    cell_words, _dated = _status_words(raw)
    if len(cell_words) == 1 and cell_words[0] in STATUS_OUTCOME_TOKENS:
        return False
    return DEVELOPMENT_LANGUAGE_RE.search(raw) is None


def _status_is_inferred(g: Mapping[str, object]) -> bool:
    """QA round 6 — the extractor stored a status whose ``raw_text`` is a prose
    fragment with NO stage word in it ("the 140-room SLS South Beach Miami"):
    the stage was inferred from the sentence the fragment belongs to, not
    printed for this project. False without a status ref or without raw text
    (no evidence either way), for a printed cell ("UNDER CONSTRUCTION"), for a
    long fragment, and for one carrying development language (review F1a)."""
    raw = g.get("status_raw")
    if "status" not in g or not isinstance(raw, str) or not raw.strip():
        return False
    return _is_sentence_fragment(raw)


_TRAILING_INDEX_RE = re.compile(r"(\d+)$")


def _extractor_index(prefix: str) -> int | None:
    """The extractor's list index of a project (``under_construction.5`` → 5,
    ``property_overview.pipeline_hotel_5`` → 5); None for an export slug."""
    m = _TRAILING_INDEX_RE.search(prefix)
    return int(m.group(1)) if m else None


def _collect_pipeline_hotels(
    rows: Sequence[FieldRow], market_terms: Sequence[str]
) -> tuple[
    list[PipelineHotel], list[PipelineHotel], PipelineFilter | None, list[tuple[str, int]], set[str]
]:
    """Every pipeline project row, with the export narrowed to the market.

    Returns the hotels that count for this deal, the listed RENOVATION
    projects (QA round 6 — existing hotels whose evidence is renovation
    language, bucket ``renovation``; they pass the same market gate but never
    count as supply), plus the filter record for the export. Which rows count
    (FON-61 E-008, FON-60 Sam 2026-11-16):

    * A row that names a market / submarket which is not the deal's is never
      listed, whatever document it came from (``other_market_rows``).
    * An EXPORT row counts only when it names the deal's market / submarket.
      An export is a ``market_study.pipeline.<slug>.*`` row, or any pipeline
      row extracted from a spreadsheet (the CoStar pipeline workbook — live:
      "Miami Beach Supply 12.10.25.xlsx" came through as 45
      ``under_construction.<n>.*`` rows naming no market, among them Home2
      Suites San Diego, Bally's Chicago and Fairmont Orlando). A row the
      export names no market for is counted in ``market_unknown_rows`` and
      the filter note, and is never taken as the deal's supply — no market
      is invented for it.
    * A submarket REPORT's own list (``under_construction.<n>.*`` /
      ``property_overview.pipeline_hotel_<n>_*`` from a non-spreadsheet
      document) is the submarket's by construction and is listed as it is.
    """
    terms = list(dict.fromkeys(_norm_term(t) for t in market_terms if isinstance(t, str) and t.strip()))
    grouped: dict[tuple[str, str | None], dict[str, object]] = {}
    for r in rows:
        lname = r.lname
        key: tuple[str, str | None] | None = None
        attr: str | None = None
        kind: str | None = None
        if lname.startswith(UNDER_CONSTRUCTION_PREFIX):
            rest = lname[len(UNDER_CONSTRUCTION_PREFIX):]
            parts = rest.split(".")
            if len(parts) < 2 or parts[0] in {"total", "totals", "summary"}:
                continue
            key, attr, kind = (f"{UNDER_CONSTRUCTION_PREFIX}{'.'.join(parts[:-1])}", r.doc_id), parts[-1], "canonical"
            segs: list[str] | None = parts[:-1]
        elif lname.startswith(PIPELINE_EXPORT_PREFIX):
            rest = lname[len(PIPELINE_EXPORT_PREFIX):]
            parts = rest.split(".")
            if len(parts) < 2:
                continue
            key, attr, kind = (f"{PIPELINE_EXPORT_PREFIX}{'.'.join(parts[:-1])}", r.doc_id), parts[-1], "export"
        else:
            m = PIPELINE_HOTEL_RE.match(lname)
            if m:
                key, attr, kind = (f"property_overview.pipeline_hotel_{m.group(1)}", r.doc_id), m.group(2), "report_list"
        if key is None or attr is None:
            continue
        if kind != "export" and is_spreadsheet_doc(r.doc_name):
            kind = "export"
        g = grouped.setdefault(key, {"kind": kind, "doc_name": r.doc_name, "doc_id": r.doc_id, "page": r.page})
        if lname.startswith(UNDER_CONSTRUCTION_PREFIX):
            g.setdefault("group_segs", segs)
        if attr == "name" and isinstance(r.value, str):
            if "name" not in g:
                g["name"] = r.value.strip()
                g["name_raw"] = r.raw_text
        elif attr in _KEYS_ATTRS:
            v = coerce_int(r.value)
            if v is not None and v > 0 and "keys" not in g:
                g["keys"] = v
                g["keys_ref"] = FieldRef.of(r)
                g["keys_raw"] = r.raw_text
        elif attr in _STATUS_ATTRS and isinstance(r.value, str):
            if "status" not in g:
                g["status"] = r.value.strip()
                g["status_raw"] = r.raw_text
        elif attr == "market" and isinstance(r.value, str):
            g.setdefault("market", r.value.strip())
        elif attr == "submarket" and isinstance(r.value, str):
            g.setdefault("submarket", r.value.strip())
        elif attr in _OPEN_ATTRS and r.value not in (None, ""):
            g.setdefault("expected_open", str(r.value).strip())

    hotels: list[PipelineHotel] = []
    renovations: list[PipelineHotel] = []
    group_figures: list[tuple[str, int]] = []
    #: 2026-12-13 — pipeline WORKBOOKS (by file type) that list projects in
    #: more than one market, or only in other markets: not this submarket's
    #: report. A PDF report is the submarket's whatever its list names.
    geo_by_doc: dict[str, set[str]] = {}
    other_geo_docs: set[str] = set()
    matched_docs: set[str | None] = set()
    project_docs: set[str | None] = {
        _doc_key(g.get("doc_id"), g.get("doc_name")) for g in grouped.values()  # type: ignore[arg-type]
    }
    export_total = 0
    export_matched = 0
    export_unknown = 0
    other_market = 0
    export_docs: list[str] = []
    export_has_geo = any(
        g["kind"] == "export" and (g.get("market") or g.get("submarket")) for g in grouped.values()
    )
    built: list[tuple[str, PipelineHotel, bool]] = []
    for (prefix, _doc), g in grouped.items():
        kind = str(g["kind"])
        default: Bucket | None = "under_construction" if kind == "canonical" or prefix.startswith(UNDER_CONSTRUCTION_PREFIX) else None
        evidence = _renovation_evidence(g)
        group = _group_reading(g.get("group_segs"), named=bool(g.get("name")))  # type: ignore[arg-type]
        filed_under: str | None = None
        if (
            group is not None and group.figure and group.kind in {"renovation", "held"}
            and kind != "export" and g.get("keys")
        ):
            # A nameless "under_construction.on_hold.rooms = 300": a figure the
            # report states for the qualifier, never a project — named with the
            # refused figures, never summed into a stage.
            # Without a room figure (a status, a non-keys attribute) it stays a
            # listed row below — shown and named, never dropped.
            group_figures.append((f"under construction {group.label}", int(g["keys"])))  # type: ignore[call-overload]
            continue
        if group is not None and group.kind in {"final_planning", "planned"}:
            default = group.kind  # type: ignore[assignment]
        bucket = _bucket_for(g.get("status"), default=default, evidence=evidence)  # type: ignore[arg-type]
        renovation_basis: Literal["stated", "inferred"] | None = "stated" if bucket == "renovation" else None
        if group is not None and group.kind == "renovation":
            bucket, renovation_basis = "renovation", "stated"
        elif group is not None and group.kind == "held":
            bucket, filed_under = None, group.label
        hotel = PipelineHotel(
            name=g.get("name"),  # type: ignore[arg-type]
            keys=g.get("keys"),  # type: ignore[arg-type]
            status=g.get("status"),  # type: ignore[arg-type]
            bucket=bucket,
            basis=renovation_basis,
            market=g.get("market"),  # type: ignore[arg-type]
            submarket=g.get("submarket"),  # type: ignore[arg-type]
            expected_open=g.get("expected_open"),  # type: ignore[arg-type]
            doc_name=g.get("doc_name"),  # type: ignore[arg-type]
            doc_id=g.get("doc_id"),  # type: ignore[arg-type]
            page=g.get("page"),  # type: ignore[arg-type]
            source_prefix=prefix,
            keys_ref=g.get("keys_ref"),  # type: ignore[arg-type]
            evidence=evidence,
            renovation_noted=(
                filed_under is None and _is_renovation_noted(bucket, g.get("status"), evidence)  # type: ignore[arg-type]
            ),
            filed_under=filed_under,
        )
        built.append((kind, hotel, _status_is_inferred(g)))
    # QA round 6 — sentence siblings. The live extraction split ONE sentence
    # ("Other high-profile renovation projects include the 193-room Delano
    # South Beach, the 140-room SLS South Beach Miami, …") into five projects:
    # only the first carries the renovation words in its status raw text; the
    # next four carry prose fragments with no stage word at all ("the 140-room
    # SLS South Beach Miami") and the same extracted status, on the same page,
    # in report order. Such a fragment's stage was inferred from the sentence
    # its renovation sibling opened, so it inherits the sibling's bucket. Review
    # (F1a) — the chain is tight: same document, same page, same status value,
    # the NEXT extractor index (n + 1), and the fragment is short (≤ 12 words)
    # with no stage word and no development language. "Separately, the
    # 300-room XYZ is slated to break ground in 2027" on the same page stays
    # what the extractor said. An inherited row carries ``basis="inferred"``.
    # A printed status ("PLANNED"), a missing raw text, another page, another
    # status value or a gap in the index breaks the chain.
    prev: PipelineHotel | None = None
    for i, (kind, hotel, inferred) in enumerate(built):
        if (
            hotel.bucket != "renovation"
            and inferred
            and prev is not None
            and prev.bucket == "renovation"
            and prev.doc_id == hotel.doc_id
            and prev.page is not None
            and prev.page == hotel.page
            and (hotel.status or "").strip().lower() == (prev.status or "").strip().lower()
            and _extractor_index(prev.source_prefix) is not None
            and _extractor_index(hotel.source_prefix) == _extractor_index(prev.source_prefix) + 1  # type: ignore[operator]
        ):
            hotel = replace(hotel, bucket="renovation", basis="inferred", renovation_noted=False)
            built[i] = (kind, hotel, inferred)
        prev = hotel
    for kind, hotel, _inferred in built:
        # QA round 6 — a renovation project passes the same market gate but is
        # listed apart: never a stage's project, never summed.
        target = renovations if hotel.bucket == "renovation" else hotels
        names_geo = bool(hotel.market or hotel.submarket)
        if kind != "export":
            # The submarket report's own list — unless the row itself names
            # another market (then it is not this submarket's project).
            if names_geo and terms and not _matches_market(hotel.market, hotel.submarket, terms):
                other_market += 1
                continue
            target.append(hotel)
            continue
        export_total += 1
        if hotel.doc_name and hotel.doc_name not in export_docs:
            export_docs.append(hotel.doc_name)
        if not names_geo:
            # The export names no market for this row (a blank cell, or no
            # market column at all) — unknown market, counted neither as
            # matched nor as unmatched, and never taken as the deal's supply.
            export_unknown += 1
            continue
        if terms and _matches_market(hotel.market, hotel.submarket, terms):
            export_matched += 1
            target.append(hotel)
            matched_docs.add(_doc_key(hotel.doc_id, hotel.doc_name))
        if _doc_key(hotel.doc_id, hotel.doc_name) is not None and is_spreadsheet_doc(hotel.doc_name):
            dk = _doc_key(hotel.doc_id, hotel.doc_name)
            geo_by_doc.setdefault(dk, set()).add(_norm_term(hotel.market or hotel.submarket or ""))  # type: ignore[arg-type]
            if not (terms and _matches_market(hotel.market, hotel.submarket, terms)):
                other_geo_docs.add(dk)  # type: ignore[arg-type]
        # An export row naming another market is simply unmatched — the
        # "N of M rows … are in <market>" line already says so.

    listed_docs = list(dict.fromkeys(h.doc_name for h in hotels if h.doc_name))
    pfilter: PipelineFilter | None = None
    if export_total or other_market:
        doc_label = ", ".join(export_docs) if export_docs else "the pipeline export"
        deal_market = market_terms[0] if market_terms else "the deal's market"
        unknown_note = (
            f"{export_unknown} of {export_total} rows carry no market or submarket and were not counted"
            if export_unknown
            else None
        )
        other_note = (
            f"{other_market} listed project{'s' if other_market != 1 else ''} name{'' if other_market != 1 else 's'} "
            f"another market and {'were' if other_market != 1 else 'was'} left out"
            if other_market
            else None
        )
        if export_total and not export_has_geo:
            note = (
                f"{doc_label} names no market for any of its {export_total} pipeline rows; "
                f"none was counted as {deal_market} supply."
            )
        elif export_total and not terms:
            note = f"No deal market to filter {doc_label} by — its {export_total} rows were not summed."
        elif export_total and export_matched == 0:
            note = f"no pipeline rows for {deal_market} in {doc_label}"
            if unknown_note:
                note += f" ({unknown_note})"
        elif unknown_note:
            note = f"{unknown_note} in {doc_label}."
        else:
            note = None
        if other_note:
            note = f"{_end_sentence(note)} {other_note.capitalize()}." if note else f"{other_note.capitalize()}."
        if hotels and export_total and not export_matched:
            # FON-126 (Sam QA 2026-11-23) — the listed projects are NOT the
            # export's rows (none of those matched); say which document they
            # are from so the table above and this note agree.
            n = len(hotels)
            listed_label = " and ".join(listed_docs) if listed_docs else "the submarket report's own list"
            listed_note = (
                f"The {n} project{'s' if n != 1 else ''} listed {'are' if n != 1 else 'is'} from "
                f"{listed_label}, not from {doc_label}."
            )
            note = f"{_end_sentence(note)} {listed_note}" if note else listed_note
        pfilter = PipelineFilter(
            terms=list(terms), matched=export_matched, total=export_total,
            doc_name=export_docs[0] if export_docs else None, note=note,
            market_unknown_rows=export_unknown, other_market_rows=other_market,
            listed_count=len(hotels), listed_docs=listed_docs,
        )
    # Methodology review: a workbook whose own header names a market (its
    # ``market_study.market`` / ``.submarket``) that is not the deal's is
    # another market's export too (live: "Miami Beach Supply 12.10.25.xlsx"
    # states "Inland Empire" / "Palm Springs").
    header_geo: dict[str, list[str]] = {}
    for r in rows:
        if (
            _doc_key(r.doc_id, r.doc_name) is not None and is_spreadsheet_doc(r.doc_name)
            and r.lname in {"market_study.market", "market_study.submarket"}
            and isinstance(r.value, str) and r.value.strip()
        ):
            header_geo.setdefault(_doc_key(r.doc_id, r.doc_name), []).append(r.value.strip())  # type: ignore[arg-type]
    # Final review: never when the workbook's own rows name the deal's market
    # (a "South Beach" or "Miami" header over Miami Beach rows is the deal's).
    foreign_header = {
        d for d, names in header_geo.items()
        if terms and not any(_matches_market(n, None, terms) for n in names)
        and d not in matched_docs
        # Release review: only a workbook that LISTS pipeline projects is an
        # export; a spreadsheet market report with no project rows (the deal's
        # only report, its header a wider submarket) stays the deal's.
        and d in project_docs
    }
    foreign_docs = foreign_header | {
        d for d, geos in geo_by_doc.items()
        if d in other_geo_docs and (len(geos) > 1 or (bool(terms) and all(
            not _matches_market(g, None, terms) for g in geos
        )))
    }
    return hotels, renovations, pfilter, group_figures, foreign_docs


def _doc_key(doc_id: str | None, doc_name: str | None) -> str | None:
    """A document's identity for the foreign-workbook rule: its id, else its
    name (final review: a row without a ``doc_id`` is still its workbook's)."""
    return doc_id if doc_id is not None else (f"name:{doc_name}" if doc_name else None)


def _end_sentence(s: str) -> str:
    s = s.rstrip()
    return s if s.endswith((".", "!", "?")) else f"{s}."


_SPREADSHEET_SUFFIXES = (".xlsx", ".xlsm", ".xls", ".csv")


def is_spreadsheet_doc(doc_name: str | None) -> bool:
    """A pipeline workbook (CoStar's multi-market export) rather than a
    submarket report — by the document's own file type, nothing inferred
    from its rows."""
    return isinstance(doc_name, str) and doc_name.strip().lower().endswith(_SPREADSHEET_SUFFIXES)


@dataclass(frozen=True)
class _StageRooms:
    rooms: int | None
    basis: RoomsBasis | None
    #: The report stated 0 for this stage while projects in it were listed — the
    #: stated figure was treated as a blank (so a stated 0% share is one too).
    reported_zero_overridden: bool = False
    #: Projects in this stage are listed but none carries a key count, so there
    #: was nothing to sum: the stage is unknown, not "not in the reports".
    listed_unsummable: bool = False


#: Review 13 (nit E): the row keys the Market tab routes detail sentences by
#: (``ROW_KEY`` in MarketTab.tsx) — a sentence that LEADS with one belongs to
#: that row alone, whatever words follow.
STAGE_ROW_KEY: dict[str, str] = {
    "under_construction": "Under construction",
    "final_planning": "Final planning",
    "planned": "Planned",
}


def stated_zero_summed_sentence(stage_key: str) -> str:
    """Review 13 (nit E): the keyed detail sentence for a stage whose stated 0
    was overridden by the listed projects' sum — so the row that prints the sum
    (and the card's footer) says the report stated 0."""
    return f"{STAGE_ROW_KEY[stage_key]}: the report states 0 rooms; the listed projects were summed instead."


def stage_unread_sentence(statuses: Sequence[str]) -> str:
    """Review pass 5 (F36): the detail sentence for listed projects whose stated
    status the reader could not map to a stage — the count and the statuses as
    printed (deduplicated, in list order), quoted like a document name so the
    web's sentence splitter never breaks inside them."""
    n = len(statuses)
    # Review pass 18: a blank status is shown as "no status", unquoted (it is
    # not text from the document).
    shown = ", ".join(
        f'"{quoted_doc_name(st)}"' if st.strip() else "no status"
        for st in dict.fromkeys(st if st.strip() else "" for st in statuses)
    )
    blanks = sum(1 for st in statuses if not st.strip())
    as_shown = (
        "without a status" if blanks == n
        else "with the status as printed" if blanks == 0
        else "with the status as printed (or none)"
    )
    return (
        f"Stage not read for {n} listed project{'s' if n != 1 else ''} ({shown}): "
        f"{'they are' if n != 1 else 'it is'} shown {as_shown} and counted in no stage."
    )


def renovation_excluded_sentence(count: int, rooms: int | None, inferred: int = 0) -> str:
    """QA round 6 — the detail sentence for listed projects whose evidence is
    renovation language: they are existing inventory and are kept out of every
    stage row. Unkeyed on purpose (it is about no one row) and worded so the
    Market tab's word-routing never drags it onto a row: it says neither
    "planned" nor "existing submarket inventory"; it leads the detail so a
    keyed sentence after it cannot absorb it (``mergeKeyedFragments``).
    Review (F1a): when any of them was read from the same sentence as a named
    renovation project (``basis="inferred"``), the sentence discloses how many."""
    many = count != 1
    verb = "are" if many else "is"
    rooms_part = f" ({rooms:,} rooms)" if rooms else ""
    inferred_part = (
        f" ({inferred} read from the same sentence as a named renovation project)" if inferred > 0 else ""
    )
    return (
        f"{count} listed renovation project{'s' if many else ''}{rooms_part} {verb} existing inventory "
        f"and {verb} not counted as new supply{inferred_part}."
    )


def renovation_noted_sentence(names: Sequence[str]) -> str:
    """Review pass 18 (F1b decided) — the detail sentence for listed projects
    whose own cell notes a renovation beside the stage ("UNDER CONSTRUCTION —
    adaptive reuse / renovation of the former bank tower"): named, shown in
    the table and counted in no stage, because the note may describe works on
    an existing hotel rather than new rooms. Opens with "Renovation noted" — a
    worker sentence opener on the web — and names projects, never the cell,
    so no stage word in it routes it onto a stage row."""
    n = len(names)
    # Every project is named (the caller passes each once), so the count and
    # the list always agree.
    shown = ", ".join(f'"{quoted_doc_name(nm)}"' if nm.strip() else "unnamed project" for nm in names)
    return (
        f"Renovation noted beside the stage for {n} listed project{'s' if n != 1 else ''} ({shown}): "
        f"{'they are' if n != 1 else 'it is'} shown and counted in no stage, as the note may describe "
        "works on an existing hotel rather than new rooms."
    )


def filed_under_sentence(projects: Sequence[tuple[str, str]]) -> str:
    """2026-12-13 — listed projects the report files under a hold, a shelved
    or delivered group ("under_construction.on_hold.1.*"): named with the
    group as the report words it, shown and counted in no stage. Opens with
    "Filed under" — a worker sentence opener on the web."""
    n = len(projects)
    groups = ", ".join(f'"{quoted_doc_name(g)}"' for g in dict.fromkeys(g for g, _ in projects))
    names = ", ".join(f'"{quoted_doc_name(nm)}"' if nm.strip() else "unnamed project" for _, nm in projects)
    return (
        f"Filed under {groups} in the report: {n} listed project{'s' if n != 1 else ''} ({names}) "
        f"{'are' if n != 1 else 'is'} shown and counted in no stage."
    )


def stage_conflict_sentence(names: Sequence[str]) -> str:
    """2026-12-13 — a project listed more than once with different stages is
    one project (``merge_listed_projects``), counted once, in the stage of the
    copy whose status the table shows. Names no stage, so the web's word
    routing never drags it onto a stage row; opens with "Listed more than
    once" — a worker sentence opener on the web."""
    n = len(names)
    shown = ", ".join(f'"{quoted_doc_name(nm)}"' if nm.strip() else "unnamed project" for nm in names)
    return (
        f"Listed more than once with different stages: {shown} — "
        f"{'each is' if n != 1 else 'it is'} shown once and counted at most once, as its row in the table reads."
    )


def _workbook_scope(headers: Sequence[str]) -> str:
    if headers:
        return "its header names " + ", ".join(f'"{quoted_doc_name(h)}"' for h in headers)
    return "its rows name projects in other markets"


def _quoted_or_unnamed(name: str) -> str:
    return f'"{quoted_doc_name(name)}"' if name.strip() else "an unnamed document"


def foreign_figures_sentence(docs: Sequence[tuple[str, Sequence[str]]]) -> str:
    """2026-12-13 — the figures a pipeline workbook for another market (or for
    several) states are not read as the deal's submarket figures; the reason
    names what the workbook's header says, so it can be checked. Opens with
    "Figures stated in" — a worker sentence opener on the web. Every name is
    quoted, so the web's sentence splitter never breaks inside one."""
    parts = [f"{_quoted_or_unnamed(n)} ({_workbook_scope(h)})" for n, h in docs]
    return f"Figures stated in {'; '.join(parts)} were not read as this submarket's."


def foreign_stage_sentence(stage_key: str, value: int, doc_name: str, headers: Sequence[str]) -> str:
    """Live-render review — keyed to the stage row: the figure a foreign
    workbook stated for it, and why it was not read."""
    return (
        f"{STAGE_ROW_KEY[stage_key]}: stated as {value:,} in {_quoted_or_unnamed(doc_name)}, not read as this submarket's "
        f"figure ({_workbook_scope(headers)})."
    )


def refused_total_sentence(figures: Sequence[tuple[str, int]]) -> str:
    """Review pass 18 — the detail sentence for stated stage figures the
    stage pickers refused ("planned on hold rooms", "under construction
    suspended rooms"): named with their value so a refusal is never silent.
    It opens with "Not read as a stage total" — a worker sentence opener on
    the web, so it is never glued onto a keyed sentence before it."""
    shown = ", ".join(f'"{quoted_doc_name(label)}" ({value:,})' for label, value in figures)
    many = len(figures) != 1
    return (
        f"Not read as a stage total: {shown}; "
        f"{'each is' if many else 'it is'} a qualified figure (renovation, closed, on hold, shelved, "
        "delivered, existing or excluding), not the stage's own room total."
    )


def _stage_rooms(
    reported: tuple[int, str | None, FieldRef] | None,
    summed: tuple[int, list[FieldRef]] | None,
    listed: int,
    inputs: list[FieldRef],
) -> _StageRooms:
    """One pipeline stage's room count and its basis; appends the rows read.

    The report's own stated total wins over the listed projects (``reported``);
    without one, the bucket's listed keys are summed (``summed``). QA round 5
    (Sam, 2026-12-07, run a9ff1b5d): a stated total of 0 beside a NON-EMPTY
    bucket — "Planned 0 rooms" over five listed Planned projects — is the
    extractor's blank, not a count, so the listed keys are summed instead;
    when the listed projects carry no key counts there is nothing to sum and
    the stage is unknown (None → the UI's dash), never 0. A stated 0 with an
    empty bucket is still the report's 0, and any non-zero stated figure still
    wins (1,326 under construction stays reported with 673 listed).
    """
    if reported is not None and not (reported[0] == 0 and listed > 0):
        inputs.append(reported[2])
        return _StageRooms(reported[0], "reported")
    overridden = reported is not None
    if summed is not None and summed[0] > 0:
        # Review 13 (nit E): the overridden 0 stays among the inputs — the
        # reading is traceable to what the report stated, not only to the list.
        if overridden:
            inputs.append(reported[2])
        inputs.extend(summed[1])
        return _StageRooms(summed[0], "summed", overridden)
    if listed > 0:
        # Listed, but no project carries a key count. The stated 0 (when there
        # is one) stays among the inputs so the caption can say what the report
        # stated; the figure itself is unknown, never 0.
        if reported is not None:
            inputs.append(reported[2])
        return _StageRooms(None, None, overridden, listed_unsummable=True)
    return _StageRooms(None, None, overridden)


def _stated_zero_share_is_blank(stage: _StageRooms, stated_pct: float) -> bool:
    """A report's stated 0% share is a blank, not a figure, whenever the stage
    holds rooms: a positive total (reported or summed) or projects listed
    without key counts. Only a 0% beside no rooms at all is the report's 0%."""
    return stated_pct == 0 and (bool(stage.rooms) or stage.listed_unsummable)


def _sum_by_bucket(hotels: Sequence[PipelineHotel]) -> dict[str, tuple[int, list[FieldRef]]]:
    out: dict[str, tuple[int, list[FieldRef]]] = {}
    for h in hotels:
        if h.bucket is None or not h.keys:
            continue
        total, refs = out.get(h.bucket, (0, []))
        out[h.bucket] = (total + h.keys, [*refs, *( [h.keys_ref] if h.keys_ref else [] )])
    return out


def multi_market_export_docs(rows: Sequence[FieldRow]) -> set[str | None]:
    """Documents whose ``market_study.pipeline.<slug>.market`` rows carry
    ≥ 2 distinct values — multi-market pipeline exports."""
    markets_by_doc: dict[str | None, set[str]] = {}
    for r in rows:
        lname = r.lname
        if not lname.startswith(PIPELINE_EXPORT_PREFIX) or lname.rsplit(".", 1)[-1] != "market":
            continue
        if isinstance(r.value, str) and r.value.strip():
            markets_by_doc.setdefault(r.doc_id, set()).add(_norm_term(r.value))
    return {doc for doc, markets in markets_by_doc.items() if len(markets) >= 2}


def market_terms_from_rows(rows: Sequence[FieldRow]) -> list[str]:
    """Submarket names the MARKET_STUDY reports state about themselves
    (``property_overview.submarket``, ``market_study.submarket``, …).

    A report's own submarket is a term only when the report IS the
    subject's submarket report: a multi-market pipeline export (its rows
    carry ≥ 2 distinct ``market`` values) mis-reads its own header — the
    live Supply export filed ``property_overview.submarket = "Miami
    Airport"`` — so its self-stated submarket is never a term. The export's
    per-row ``market`` / ``submarket`` columns are never terms either.
    """
    skip_docs = multi_market_export_docs(rows)
    row_geo: dict[str | None, list[str]] = {}
    for r in rows:
        lname = r.lname
        if (
            lname.startswith((PIPELINE_EXPORT_PREFIX, UNDER_CONSTRUCTION_PREFIX))
            and lname.rsplit(".", 1)[-1] in {"market", "submarket"}
            and isinstance(r.value, str) and r.value.strip()
        ):
            row_geo.setdefault(r.doc_id, []).append(r.value.strip())
    out: list[str] = []
    for r in rows:
        lname = r.lname
        if lname.startswith(PIPELINE_EXPORT_PREFIX) or not lname.startswith(GROWTH_PREFIXES):
            continue
        if lname.rsplit(".", 1)[-1] not in {"submarket", "submarket_name"}:
            continue
        if r.doc_id in skip_docs:
            continue
        # 2026-12-13: a pipeline WORKBOOK's header is a term only when its own
        # project rows name that market — live, "Miami Beach Supply
        # 12.10.25.xlsx" states "Palm Springs" over 45 rows naming no market,
        # which made Palm Springs a deal term.
        if is_spreadsheet_doc(r.doc_name) and isinstance(r.value, str) and not any(
            _matches_market(g, None, [_norm_term(r.value)]) for g in row_geo.get(r.doc_id, ())
        ):
            continue
        if isinstance(r.value, str) and r.value.strip() and r.value.strip() not in out:
            out.append(r.value.strip())
    return out


def read_supply_growth(
    rows: Sequence[FieldRow],
    *,
    has_documents: bool,
    as_of_year: int | None = None,
    market_terms: Sequence[str] = (),
) -> SupplyReading:
    as_of = as_of_year or date.today().year
    empty = SupplyReading(
        existing_rooms=None, existing_period_label=None, under_construction_rooms=None,
        final_planning_rooms=None, planned_rooms=None, under_construction_pct=None,
        final_planning_pct=None, reported_supply_change_pct=None,
        reported_supply_change_period=None, inputs=[], reason=None, detail=None,
    )
    if not has_documents:
        return replace(
            empty,
            reason=REASON_NO_DOCUMENT,
            detail="No market study / CoStar submarket report is on the deal.",
            existing_reason=REASON_NO_DOCUMENT,
            under_construction_reason=REASON_NO_DOCUMENT,
            final_planning_reason=REASON_NO_DOCUMENT,
            planned_reason=REASON_NO_DOCUMENT,
            supply_change_reason=REASON_NO_DOCUMENT,
        )
    inputs: list[FieldRef] = []

    hotels, renovations, pfilter, group_figures, foreign_docs = _collect_pipeline_hotels(rows, market_terms)
    # 2026-12-13 — a pipeline export that lists projects in other markets is
    # not this submarket's report: no figure it states (inventory, a stage
    # total, a share, a growth rate) is read as the deal's. Said in the detail.
    foreign_figure_docs = [
        name for name in dict.fromkeys(
            r.doc_name for r in rows
            if _doc_key(r.doc_id, r.doc_name) in foreign_docs
            and not r.lname.startswith(PIPELINE_EXPORT_PREFIX)
            and not PIPELINE_HOTEL_RE.match(r.lname)
            and not (
                r.lname.startswith(UNDER_CONSTRUCTION_PREFIX)
                and r.lname[len(UNDER_CONSTRUCTION_PREFIX):].split(".")[0] not in {"total", "totals", "summary"}
                and len(r.lname[len(UNDER_CONSTRUCTION_PREFIX):].split(".")) >= 2
            )
            and coerce_float(r.value) is not None
            and bool(
                set(_path_tokens(r.field_name))
                & (ROOMS_TOKENS | SHARE_TOKENS | GROWTH_TOKENS | {"occupancy", "adr", "revpar", "demand", "total"})
            )
        )
    ]
    # Live-render review: the sentence names what the header says, so the
    # reader can check it (live: "Inland Empire, Palm Springs").
    foreign_headers: dict[str | None, list[str]] = {}
    for r in rows:
        if (
            _doc_key(r.doc_id, r.doc_name) in foreign_docs
            and r.lname in {"market_study.market", "market_study.submarket"}
            and isinstance(r.value, str) and r.value.strip()
        ):
            names = foreign_headers.setdefault(r.doc_name, [])
            if r.value.strip() not in names:
                names.append(r.value.strip())
    foreign_rows = [r for r in rows if _doc_key(r.doc_id, r.doc_name) in foreign_docs]
    if foreign_docs:
        rows = [r for r in rows if _doc_key(r.doc_id, r.doc_name) not in foreign_docs]
    # 2026-12-13 — every stage sum and listed count is made from the rows the
    # Market tab shows (``merge_listed_projects``): a project listed twice, in
    # one stage or in two, is counted once.
    merged, stage_conflicts = merge_listed_projects(hotels)
    sums = _sum_by_bucket(merged)

    existing = _pick_existing_rooms(rows, as_of_year=as_of)
    existing_rooms = existing[0] if existing else None
    existing_label = existing[1] if existing else None
    if existing:
        inputs.append(existing[2])
    # Review 9 (pre-existing C): the stated-0-is-blank rule applies to the
    # inventory too. A submarket's existing inventory is never 0 — a stated 0
    # is the extractor's blank — so the row is a dash (``no_source``), no share
    # is computed against it, and the detail says so; the stated-0 FieldRef
    # stays among the inputs so the reading is traceable.
    inventory_stated_zero = existing is not None and existing[0] == 0
    if inventory_stated_zero:
        existing_rooms = None
        existing_label = None

    # Review pass 16: a stated stage total never comes from a renovation /
    # temporarily-closed path ("planned_renovation_rooms" is the 1,137 existing
    # rooms of Sam's round 6, not supply) nor from a shelved one (deferred /
    # abandoned / cancelled).
    # Review pass 17: the same words the renovation regex and the status reader
    # treat as works or as a hold, and never a project COUNT or a figure that
    # is not the stage's own rooms (existing / delivered / excluding).
    not_supply = NOT_SUPPLY_TOKENS
    # A project COUNT ("final_planning_count", "pipeline_hotel_count_planning")
    # is never a room total; a path that names rooms / keys / units
    # ("rooms_under_construction_count") is.
    room_unit = ROOM_UNIT_TOKENS
    def stage_picks(source: Sequence[FieldRow]) -> tuple[
        tuple[int, str | None, FieldRef] | None,
        tuple[int, str | None, FieldRef] | None,
        tuple[int, str | None, FieldRef] | None,
    ]:
        room_rows = [
            r for r in source
            if not ((t := set(_path_tokens(r.field_name))) & {"count", "counts", "number", "num"} and not t & room_unit)
        ]
        uc_forbid = NOT_SUBMARKET_TOKENS | FINAL_PLANNING_TOKENS | PLANNED_TOKENS | not_supply | frozenset({"planning"})
        uc = (
            _pick_rooms(
                # Review pass 17: never another stage's figure filed under the
                # under-construction namespace ("final_planning_total_rooms").
                room_rows, prefixes=(UNDER_CONSTRUCTION_PREFIX,), require_all=frozenset({"total"}),
                forbid=not_supply | FINAL_PLANNING_TOKENS | PLANNED_TOKENS | frozenset({"planning"}), as_of_year=as_of,
            )
            or _pick_rooms(
                room_rows, prefixes=("market_study.", "property_overview."),
                require_all=frozenset({"under", "construction"}), forbid=uc_forbid, as_of_year=as_of,
            )
            or _pick_rooms(
                room_rows, prefixes=("ttm_performance.subject.",), require_all=frozenset({"under", "construction"}),
                forbid=(uc_forbid - {"subject"}) | frozenset({"segment"}), as_of_year=as_of,
            )
        )
        fp = _pick_rooms(
            room_rows, prefixes=("market_study.", "property_overview.", UNDER_CONSTRUCTION_PREFIX),
            require_all=frozenset({"final", "planning"}), forbid=NOT_SUBMARKET_TOKENS | not_supply, as_of_year=as_of,
        )
        planned = _pick_rooms(
            # Review pass 15 / 16: a Planned path names a planned word or
            # "planning" without "final" ("early_planning_rooms"); never a bare
            # "early" timing, never a shelved / renovation path (``not_supply``).
            [
                r for r in room_rows
                if (toks := set(_path_tokens(r.field_name))) & (PLANNED_TOKENS - {"early", "deferred"})
                or ("planning" in toks and "final" not in toks and toks & room_unit)
            ],
            prefixes=("market_study.", "property_overview."), require_any=ROOMS_TOKENS,
            forbid=NOT_SUBMARKET_TOKENS | frozenset({"under", "construction", "final"}) | not_supply, as_of_year=as_of,
        )
        return uc, fp, planned

    uc, fp, planned = stage_picks(rows)
    listed = {b: sum(1 for h in merged if h.bucket == b) for b in ("under_construction", "final_planning", "planned")}
    uc_stage = _stage_rooms(uc, sums.get("under_construction"), listed["under_construction"], inputs)
    uc_rooms, uc_rooms_basis = uc_stage.rooms, uc_stage.basis

    fp_stage = _stage_rooms(fp, sums.get("final_planning"), listed["final_planning"], inputs)
    fp_rooms, fp_rooms_basis = fp_stage.rooms, fp_stage.basis

    planned_stage = _stage_rooms(planned, sums.get("planned"), listed["planned"], inputs)
    planned_rooms, planned_rooms_basis = planned_stage.rooms, planned_stage.basis

    # QA round 6 — the listed renovation projects are not in ``hotels``, so no
    # stage above counted or summed them (a stated Planned 0 beside five of
    # them stays the report's 0). Their keys are summed for the sentence and
    # the API; the report's own stated temporarily-closed figure is passed
    # through when it prints one (live: ``market_study.supply.
    # renovation_rooms_temporarily_closed = 2000``, "Fifteen properties,
    # totaling over 2,000 rooms, are temporarily closed …").
    renovation_rooms_listed = sum(h.keys for h in renovations if h.keys) or None
    # Review (F2): the path must say renovation AND closed / temporarily — a
    # bare ``supply.renovated_rooms`` (rooms already renovated) is not the
    # temporarily-closed figure and is never reported as it.
    renovation_stated = _pick_rooms(
        [
            r for r in rows
            if set(_path_tokens(r.field_name)) & RENOVATION_PATH_TOKENS
            and set(_path_tokens(r.field_name)) & RENOVATION_CLOSED_TOKENS
        ],
        prefixes=("market_study.", "property_overview."),
        forbid=NOT_SUBMARKET_TOKENS | PLANNED_TOKENS | frozenset({"under", "construction", "final", "planning", "pipeline"}),
        as_of_year=as_of,
    )
    if renovation_stated is not None:
        inputs.append(renovation_stated[2])

    # Review pass 18: a stated figure that names a stage AND rooms but was
    # refused for a not-supply word (on hold, shelved, delivered, renovation …)
    # is named in the detail — never dropped silently. A renovation figure is
    # left to the renovation sentence when renovation projects are listed.
    refused_totals: list[tuple[str, int]] = []
    for r in rows:
        lname = r.lname
        if not lname.startswith(("market_study.", "property_overview.", UNDER_CONSTRUCTION_PREFIX)):
            continue
        if lname.startswith(PIPELINE_EXPORT_PREFIX) or PIPELINE_HOTEL_RE.match(lname):
            continue
        if lname.startswith(UNDER_CONSTRUCTION_PREFIX):
            uc_parts = lname[len(UNDER_CONSTRUCTION_PREFIX):].split(".")
            if len(uc_parts) >= 2 and uc_parts[0] not in {"total", "totals", "summary"}:
                continue  # a listed project's own field (``_collect_pipeline_hotels``), not a stated total
        ptoks = _path_tokens(r.field_name)
        t = set(ptoks)
        # The room vocabulary the stage pickers accept (``ROOMS_TOKENS``: a
        # "supply" figure is rooms too), never a project count (``room_rows``).
        if not t & (ROOMS_TOKENS - {"inventory"}) or t & (NOT_SUBMARKET_TOKENS | GROWTH_TOKENS):
            continue
        if t & {"count", "counts", "number", "num"} and not t & room_unit:
            continue
        if _is_duration_path(ptoks):
            continue  # 2026-12-13: a duration is never named as a room figure
        if _year_of(ptoks) is not None:
            continue
        # Review pass 19: the stage may be in the namespace itself
        # ("under_construction.total_rooms_on_hold"), which ``_path_tokens``
        # strips — read it from the whole path.
        full = set(re.split(r"[._]+", lname))
        names_stage = (
            {"under", "construction"} <= full
            or "planning" in full
            or bool(full & (PLANNED_TOKENS - {"early", "deferred"}))
        )
        if not names_stage or not t & not_supply:
            continue
        if (
            t & RENOVATION_PATH_TOKENS
            and renovation_rooms_listed is not None
            and coerce_float(r.value) == renovation_rooms_listed
        ):
            # The listed renovation projects' sentence states exactly these
            # rooms ("5 listed renovation projects (1,137 rooms) …").
            continue
        if r.unit in {"pct", "percent", "%", "ratio", "usd"}:
            continue
        f = coerce_float(r.value)
        if f is None or f <= 0 or abs(f - round(f)) > 1e-9:
            continue
        # The whole path after its namespace ("supply on hold planned rooms"),
        # so a qualifier in a parent segment is never lost; dedup on the pair.
        rest = (
            r.field_name
            if lname.startswith(UNDER_CONSTRUCTION_PREFIX)
            else (r.field_name.split(".", 1)[1] if "." in r.field_name else r.field_name)
        )
        label = " ".join(w for w in re.split(r"[._]+", rest) if w)
        if (label, round(f)) not in refused_totals:
            refused_totals.append((label, round(f)))

    for label, value in group_figures:
        if (
            set(label.split()) & (RENOVATION_PATH_TOKENS | RENOVATION_CLOSED_TOKENS | _RENOVATION_GROUP_TOKENS)
            and renovation_rooms_listed == value
        ):
            continue
        if (label, value) not in refused_totals:
            refused_totals.append((label, value))

    def share(n: int | None) -> float | None:
        if n is None or not existing_rooms or existing_rooms <= 0:
            return None
        return round(n / existing_rooms * 100.0, 4)

    # A stated share is the report's own figure — except a stated 0% where the
    # stage holds rooms (QA round 5, reviews 1-3): beside a non-zero stated
    # total ("1,326 rooms (0.0%)" when 1,326 ÷ 23,100 = 5.7%), beside rooms
    # summed from the list ("673 rooms · 0.0% of supply"), or beside projects
    # listed without key counts (the tile would print "0.0% of inventory as
    # reported" over a dashed row). In each the 0% is the extractor's blank,
    # not a figure: the share is computed from the rooms over existing
    # inventory (None, like the rooms, when nothing could be summed). A stated
    # 0% stands only where the stage holds no rooms at all.
    uc_share = _pick_reported_share(rows, frozenset({"under", "construction"}))
    if uc_share is not None and not _stated_zero_share_is_blank(uc_stage, uc_share[0]):
        uc_pct: float | None = uc_share[0]
        uc_basis: ShareBasis | None = "reported"
        inputs.append(uc_share[1])
    else:
        uc_pct = share(uc_rooms)
        uc_basis = "computed" if uc_pct is not None else None

    fp_share = _pick_reported_share(rows, frozenset({"final", "planning"}))
    if fp_share is not None and not _stated_zero_share_is_blank(fp_stage, fp_share[0]):
        fp_pct: float | None = fp_share[0]
        fp_basis: ShareBasis | None = "reported"
        inputs.append(fp_share[1])
    else:
        fp_pct = share(fp_rooms)
        fp_basis = "computed" if fp_pct is not None else None

    actual, forecast, level = _pick_reported_growth(rows, "supply", as_of_year=as_of)
    if actual:
        inputs.append(actual.ref)
    if forecast:
        inputs.append(forecast.ref)

    # Review pass 5 (F36) — rows in the market whose stated status maps to no
    # stage: counted and said, never dropped silently.
    # Review pass 18: a listed project with NO status that no list default
    # placed (a report list / export row, or a renovation-noted cell) is in
    # no stage too — said the same way, shown as "no status".
    # Review pass 20: the web merges a project listed more than once into ONE
    # row (``MarketTab.mergePipelineHotels``: greedy in list order, keys
    # carried forward, the first non-blank status, the first bucket). The
    # disclosure is made of the rows the web will show, merged the same way,
    # so a no-stage row the user sees is always said — and said once.
    unbucketed = [h for h in merged if h.bucket is None]
    renovation_noted = [h for h in unbucketed if h.renovation_noted]
    filed = [h for h in unbucketed if h.filed_under and not h.renovation_noted]
    unread_statuses = [
        h.status or ""
        for h in unbucketed
        if not h.renovation_noted
        and not h.filed_under
        and (not (h.status or "").strip() or stage_unread(h.status, h.evidence))
    ]

    reason: str | None = None
    details: list[str] = []
    # QA round 6 — first, so no keyed sentence after it can absorb it on the web.
    if renovations:
        details.append(
            renovation_excluded_sentence(
                len(renovations),
                renovation_rooms_listed,
                inferred=sum(1 for h in renovations if h.basis == "inferred"),
            )
        )
    # Review pass 6 (F38): the stage-unread sentence sits here for the same
    # reason — the web glues an unknown fragment after a keyed sentence onto
    # that sentence (an older worker's split document name), so emitted last,
    # after "Planned: the report states 0 rooms; …", it rode into the Planned
    # tooltip and printed twice.
    if unread_statuses:
        details.append(stage_unread_sentence(unread_statuses))
    if renovation_noted:
        details.append(renovation_noted_sentence([h.name or "" for h in renovation_noted]))
    if filed:
        details.append(filed_under_sentence([(h.filed_under or "", h.name or "") for h in filed]))
    if stage_conflicts:
        details.append(stage_conflict_sentence(list(dict.fromkeys(stage_conflicts))))
    if refused_totals:
        details.append(refused_total_sentence(refused_totals))
    if foreign_figure_docs:
        details.append(
            foreign_figures_sentence([(n or "", foreign_headers.get(n, [])) for n in foreign_figure_docs])
        )
    # Live-render review: a stage left blank while a foreign workbook stated a
    # figure for it says so on that row (keyed), so its dash does not read as
    # "nothing found".
    foreign_stated: set[str] = set()
    if foreign_rows:
        f_uc, f_fp, f_planned = stage_picks(foreign_rows)
        for key, stage, picked in (
            ("under_construction", uc_stage, f_uc), ("final_planning", fp_stage, f_fp),
            ("planned", planned_stage, f_planned),
        ):
            if stage.rooms is None and picked is not None:
                foreign_stated.add(key)
                details.append(
                    foreign_stage_sentence(key, picked[0], picked[2].doc_name or "",
                                           foreign_headers.get(picked[2].doc_name, []))
                )
    # Review (QA round 5, nit D): a stage whose projects are listed without key
    # counts is not "not in the uploaded reports" — the report listed them (and
    # may have stated 0). Say that instead, naming what the report stated.
    unsummable = [
        (label, stage)
        for label, stage in (
            ("Under-construction", uc_stage), ("Final-planning", fp_stage), ("Planned", planned_stage),
        )
        if stage.listed_unsummable
    ]
    for label, stage in unsummable:
        details.append(
            f"{label} projects are listed without key counts"
            + (" (the report states 0 rooms for the stage)" if stage.reported_zero_overridden else "")
            + " — no room total can be summed for them."
        )
    # Review 13 (nit E): a stated 0 that the listed projects' sum overrode is
    # said out loud, keyed to its row ("Planned: the report states 0 rooms; the
    # listed projects were summed instead.") — the Market tab routes it to that
    # row's value and prints it in the card's footer.
    for key, stage in (
        ("under_construction", uc_stage), ("final_planning", fp_stage), ("planned", planned_stage),
    ):
        if stage.basis == "summed" and stage.reported_zero_overridden:
            details.append(stated_zero_summed_sentence(key))
    if inventory_stated_zero and existing is not None:
        # Review 10 (nit F): the sentence leads with the row's stable key
        # ("Submarket inventory:") so the web routes it to that row by the key,
        # not by words — a document named "CoStar Planned & Under Construction
        # Pipeline.xlsx" must not drag it onto the Planned / Under construction
        # dashes.
        # Review 11 (important B): the document name is quoted (straight
        # double quotes) — the web's sentence splitter never breaks inside
        # quotes, so a name with ". " in it ("CoStar Pipeline Rev. 2 …") cannot
        # split the keyed sentence and leak its tail onto another row.
        # Review 12 (important A): a straight double quote INSIDE the name
        # ('CoStar 12" Submarket Report.xlsx') would unbalance the quoting, so
        # it is written as U+201D before the name is interpolated.
        details.append(
            f'Submarket inventory: stated as 0 in "{quoted_doc_name(existing[2].doc_name)}"'
            " — treated as not stated."
        )
    if uc_pct is None:
        missing = []
        # Release review: a stage a set-aside workbook stated already says so on
        # its row — never also "not in the uploaded reports".
        if uc_rooms is None and not uc_stage.listed_unsummable and "under_construction" not in foreign_stated:
            missing.append("under-construction rooms")
        if not existing_rooms and not inventory_stated_zero:
            missing.append("existing submarket inventory")
        if missing:
            reason = REASON_NO_SOURCE
            details.append(f"{' and '.join(missing)} not in the uploaded reports.")
        elif uc_stage.listed_unsummable:
            # Review 4 (important C): the under-construction projects ARE in the
            # report (listed, stated 0) — only their key counts are not. The
            # code's ontology text must fit that, not "no matching field".
            reason = REASON_LISTED_WITHOUT_COUNTS
        else:
            reason = REASON_NO_SOURCE
            # Review 9 (pre-existing C): a stated-0 inventory already has its sentence.
            if not inventory_stated_zero and "under_construction" not in foreign_stated:
                details.append("Supply pipeline not in the uploaded reports.")
    if pfilter is not None and pfilter.note:
        details.append(pfilter.note)

    # Review 5 (important C): a reason per dashed row. ``listed_without_counts``
    # is a statement about ONE stage (its projects are listed without key
    # counts), so each row carries its own code and the web never reads the
    # tile's onto the others.
    def row_reason(value: object, stage: _StageRooms | None = None) -> str | None:
        if value is not None:
            return None
        if stage is not None and stage.listed_unsummable:
            return REASON_LISTED_WITHOUT_COUNTS
        return REASON_NO_SOURCE

    return SupplyReading(
        existing_reason=row_reason(existing_rooms),
        under_construction_reason=row_reason(uc_rooms, uc_stage),
        final_planning_reason=row_reason(fp_rooms, fp_stage),
        planned_reason=row_reason(planned_rooms, planned_stage),
        supply_change_reason=row_reason(actual),
        existing_rooms=existing_rooms,
        existing_period_label=existing_label,
        under_construction_rooms=uc_rooms,
        final_planning_rooms=fp_rooms,
        planned_rooms=planned_rooms,
        under_construction_pct=uc_pct,
        final_planning_pct=fp_pct,
        reported_supply_change_pct=round(actual.value, 4) if actual else None,
        reported_supply_change_period=actual.label if actual else None,
        inputs=inputs,
        reason=reason,
        detail=" ".join(details) if details else None,
        under_construction_pct_basis=uc_basis,
        final_planning_pct_basis=fp_basis,
        forecast_supply_change_pct=round(forecast.value, 4) if forecast else None,
        forecast_supply_change_period=forecast.label if forecast else None,
        pipeline_hotels=hotels,
        pipeline_filter=pfilter,
        supply_rooms_change=level.ref if level else None,
        supply_rooms_change_period=level.label if level else None,
        under_construction_rooms_basis=uc_rooms_basis,
        final_planning_rooms_basis=fp_rooms_basis,
        planned_rooms_basis=planned_rooms_basis,
        renovation_hotels=renovations,
        renovation_rooms_listed=renovation_rooms_listed,
        stage_unread_rows=len(unread_statuses) + len(renovation_noted) + len(filed),
        renovation_rooms_temporarily_closed=renovation_stated[0] if renovation_stated else None,
    )


def market_study_rows(rows: Sequence[FieldRow]) -> list[FieldRow]:
    """Only the rows that belong to MARKET_STUDY documents."""
    return [r for r in rows if (r.doc_type or "") == "MARKET_STUDY"]


# ─────────────────── performance by class bucket (FON-116) ───────────────────
#
# The CoStar submarket appendix prints a supply & demand table and a
# performance table (occupancy / ADR / RevPAR, each with its YoY change) for
# the whole submarket and for three class buckets. ``market_study.md`` asks
# for them as ``market_study.class.<bucket>.<YYYY>.<attr>`` rows plus one
# ``.period`` tag per year; the overall tables are ``market_study.trend.
# <YYYY>.<attr>``. ``read_class_forecast`` turns one report into a series per
# bucket for the topline growth resolver: the resolver asks for the bucket
# that matches the deal's positioning and gets, per calendar year, the
# fractions as printed, the period tag, and the page — or ``None`` for a
# blank cell (a blank is never 0).
#
# Overall fallback: a report with no class tables serves the overall series
# for ANY requested bucket, saying so (``fallback_reason``). A bucket that IS
# in the report but lacks a year is never silently patched from the overall
# series — that year is simply absent (``ClassSeries.year`` → None); the
# resolver decides whether to carry forward or declare the year unavailable.

ClassBucket = Literal["luxury_upper_upscale", "upscale_upper_midscale", "midscale_economy", "all"]
CLASS_BUCKETS: tuple[str, ...] = ("luxury_upper_upscale", "upscale_upper_midscale", "midscale_economy")
CLASS_BUCKET_LABELS: dict[str, str] = {
    "luxury_upper_upscale": "Luxury & Upper Upscale",
    "upscale_upper_midscale": "Upscale & Upper Midscale",
    "midscale_economy": "Midscale & Economy",
    "all": "All classes",
}
_CLASS_ROW_RE = re.compile(
    r"^market_study\.class\.(?P<bucket>luxury_upper_upscale|upscale_upper_midscale|midscale_economy)"
    r"\.(?P<year>(?:19|20)\d{2})\.(?P<attr>[a-z_]+)$"
)
_TREND_ROW_RE = re.compile(r"^market_study\.trend\.(?P<year>(?:19|20)\d{2})\.(?P<attr>[a-z_]+)$")
_CLASS_LEVEL_ATTRS = ("occupancy_pct", "adr_usd", "revpar_usd", "supply_rooms", "demand_room_nights")
_CLASS_CHANGE_ATTRS = (
    "occupancy_change_pct", "adr_change_pct", "revpar_change_pct", "supply_change_pct", "demand_change_pct",
)
#: The order in which a year's page / document are taken from its figures:
#: the performance table first (that is what the growth resolver reads).
_CLASS_PAGE_ORDER = (
    "occupancy_pct", "adr_usd", "revpar_usd", "occupancy_change_pct", "adr_change_pct", "revpar_change_pct",
    "supply_change_pct", "demand_change_pct", "supply_rooms", "demand_room_nights",
)
_FORECAST_FIRST_YEAR = "market_study.forecast.first_year"
#: FON-121 decision 2 — the report's PUBLISHED forecast average per metric
#: (CoStar's overview "Average Trend" table, "Forecast Average" column; the
#: submarket as a whole, all classes).
_PUBLISHED_AVG_RE = re.compile(
    r"^market_study\.performance\.forecast_avg_(?P<metric>occupancy|adr|revpar)_change_pct$"
)
#: The pipeline version whose MARKET_STUDY contract asks for the published
#: forecast average (an older extraction never read it).
PUBLISHED_AVERAGE_PIPELINE_VERSION = 11
_FORECAST_LAST_YEAR = "market_study.forecast.last_year"


@dataclass(frozen=True)
class ClassYear:
    """One calendar year of one bucket's series, as the report prints it.

    Percentages are fractions (``-0.012`` for -1.2%); a blank cell is
    ``None``. ``refs`` names the row behind every figure present.
    """

    bucket: str
    year: int
    period: Literal["actual", "forecast"] | None
    occupancy_pct: float | None = None
    adr_usd: float | None = None
    revpar_usd: float | None = None
    occupancy_change_pct: float | None = None
    adr_change_pct: float | None = None
    revpar_change_pct: float | None = None
    supply_change_pct: float | None = None
    demand_change_pct: float | None = None
    supply_rooms: int | None = None
    demand_room_nights: int | None = None
    page: int | None = None
    doc_name: str | None = None
    doc_id: str | None = None
    refs: Mapping[str, FieldRef] = field(default_factory=dict)


@dataclass(frozen=True)
class ClassSeries:
    """The years served for a requested bucket, ascending by year."""

    requested_bucket: str
    bucket: str
    label: str
    years: tuple[ClassYear, ...]
    #: Set only when the requested bucket is not in the report and the
    #: overall series is served instead.
    fallback_reason: str | None = None

    def year(self, year: int) -> ClassYear | None:
        return next((y for y in self.years if y.year == year), None)

    @property
    def forecast_years(self) -> tuple[ClassYear, ...]:
        return tuple(y for y in self.years if y.period == "forecast")

    @property
    def actual_years(self) -> tuple[ClassYear, ...]:
        return tuple(y for y in self.years if y.period == "actual")

    @property
    def first_year(self) -> int | None:
        return self.years[0].year if self.years else None

    @property
    def last_year(self) -> int | None:
        return self.years[-1].year if self.years else None


@dataclass(frozen=True)
class PublishedAverage:
    """A forecast average the report itself prints (decision 2), with its
    page. ``scope`` is the series it describes — ``all`` = the submarket
    overall (CoStar's Average Trend table), never a class bucket."""

    metric: str
    value: float
    page: int | None
    doc_name: str | None
    scope: str = "all"


@dataclass(frozen=True)
class ClassForecastReading:
    """One report's class-bucket and overall series.

    ``buckets`` holds each bucket the report carries (``"all"`` = the overall
    ``market_study.trend`` series). ``reason`` is ``no_document`` when the
    deal has no MARKET_STUDY rows, ``no_source`` when it has a market study
    but no performance / supply & demand series; ``detail`` names the files.
    """

    buckets: Mapping[str, tuple[ClassYear, ...]]
    doc_name: str | None = None
    doc_id: str | None = None
    extraction_id: str | None = None
    submarket: str | None = None
    market: str | None = None
    report_date: str | None = None
    first_forecast_year: int | None = None
    last_forecast_year: int | None = None
    reason: str | None = None
    detail: str | None = None
    #: Review I-3 — the report read was extracted under a pipeline older than
    #: :data:`CLASS_SERIES_PIPELINE_VERSION` and carries no class table: a
    #: bucket it lacks is "not read yet", never "not in the report".
    predates_class_series: bool = False
    #: Decision 2 — the report's published forecast averages, by metric.
    published_averages: Mapping[str, PublishedAverage] = field(default_factory=dict)
    #: The pipeline version of the extraction read (None = unknown).
    pipeline_version: int | None = None

    def published_average(self, metric: str) -> PublishedAverage | None:
        return self.published_averages.get(metric)

    @property
    def predates_published_average(self) -> bool:
        """The extraction read predates the published-average contract."""
        return self.pipeline_version is not None and self.pipeline_version < PUBLISHED_AVERAGE_PIPELINE_VERSION

    def series(self, bucket: str | None) -> ClassSeries:
        """The requested bucket's years; the overall series, flagged, when the
        report has no table for that bucket; an empty series (with the reason)
        when it has neither."""
        wanted = (bucket or "all").strip().lower()
        label = CLASS_BUCKET_LABELS.get(wanted, wanted.replace("_", " "))
        if wanted in self.buckets:
            return ClassSeries(requested_bucket=wanted, bucket=wanted, label=label, years=self.buckets[wanted])
        if self.predates_class_series and wanted != "all":
            # The table may well be in the PDF; the old extraction never read
            # it. Serving the overall series under a "not in the report" label
            # would state a falsehood — the bucket's growth waits for the
            # re-extract.
            return ClassSeries(
                requested_bucket=wanted, bucket=wanted, label=label, years=(),
                fallback_reason=reextract_detail(self.doc_name, label),
            )
        if "all" in self.buckets and wanted != "all":
            return ClassSeries(
                requested_bucket=wanted,
                bucket="all",
                label=CLASS_BUCKET_LABELS["all"],
                years=self.buckets["all"],
                fallback_reason=(
                    f"{label} series not in the report ({self.doc_name or 'market study'}) — "
                    "the overall submarket series is used instead"
                ),
            )
        why = self.detail or (
            "No market study on this deal." if self.reason == REASON_NO_DOCUMENT
            else "No class or overall performance series in the market study."
        )
        return ClassSeries(requested_bucket=wanted, bucket="all", label=CLASS_BUCKET_LABELS["all"], years=(), fallback_reason=why)


def _class_scope(rows: Sequence[FieldRow]) -> list[FieldRow]:
    """MARKET_STUDY-lane rows plus any row already in the ``market_study.`` namespace."""
    return [r for r in rows if (r.doc_type or "") == "MARKET_STUDY" or r.lname.startswith("market_study.")]


def _series_match(row: FieldRow) -> tuple[str, int, str] | None:
    """``(bucket, year, attr)`` for a class or overall series row, else None."""
    m = _CLASS_ROW_RE.match(row.lname)
    if m:
        return m.group("bucket"), int(m.group("year")), m.group("attr")
    m = _TREND_ROW_RE.match(row.lname)
    if m:
        return "all", int(m.group("year")), m.group("attr")
    return None


def _first_text(rows: Iterable[FieldRow], name: str) -> str | None:
    for r in rows:
        if r.lname == name and isinstance(r.value, str) and r.value.strip():
            return r.value.strip()
    return None


def _first_int(rows: Iterable[FieldRow], name: str) -> int | None:
    for r in rows:
        if r.lname == name:
            v = coerce_int(r.value)
            if v is not None and 1900 <= v <= 2100:
                return v
    return None


def _class_period(value: Any) -> Literal["actual", "forecast"] | None:
    if not isinstance(value, str):
        return None
    v = value.strip().lower()
    if v.startswith(("forecast", "proj", "outlook")):
        return "forecast"
    if v.startswith(("actual", "hist")):
        return "actual"
    return None


def _class_level(attr: str, row: FieldRow) -> float | int | None:
    v = coerce_float(row.value)
    if v is None or v <= 0:
        return None
    if attr == "occupancy_pct":
        # 68.1 (whole percent) → 0.681; a fraction stays. 1.0 is 100%.
        return round(v / 100.0, 6) if v > 1.0 else v
    if attr in {"supply_rooms", "demand_room_nights"}:
        return coerce_int(row.value)
    return v


def change_fraction(row: FieldRow) -> float | None:
    """A ``*_change_pct`` cell as a FRACTION (``-0.012`` for -1.2%) under the
    growth readers' unit guard — shared with the topline growth resolver,
    which reads CBRE Horizons change rows the same way."""
    return _class_change(row)


def _class_change(row: FieldRow) -> float | None:
    """A ``*_change_pct`` cell as a FRACTION — the unit guard of the growth
    readers applies (an absolute delta in a change column is not a rate)."""
    points, raw = _rate_points(row, set(_path_tokens(row.field_name)))
    if points is None or raw is None:
        return None
    return round(points / 100.0, 6)


def _build_class_year(
    bucket: str,
    year: int,
    cells: Mapping[str, FieldRow],
    *,
    tag: str | None,
    first_forecast: int | None,
    last_forecast: int | None,
) -> ClassYear | None:
    values: dict[str, float | int | None] = {}
    refs: dict[str, FieldRef] = {}
    for attr in _CLASS_LEVEL_ATTRS:
        row = cells.get(attr)
        v = _class_level(attr, row) if row is not None else None
        values[attr] = v
        if v is not None and row is not None:
            refs[attr] = FieldRef.of(row, v)
    for attr in _CLASS_CHANGE_ATTRS:
        row = cells.get(attr)
        v = _class_change(row) if row is not None else None
        values[attr] = v
        if v is not None and row is not None:
            refs[attr] = FieldRef.of(row, v)
    if not refs:
        return None  # a year with no figure at all is not a year
    anchor = next(cells[a] for a in _CLASS_PAGE_ORDER if a in refs)
    period = _class_period(tag)
    if period is None and first_forecast is not None:
        in_window = year >= first_forecast and (last_forecast is None or year <= last_forecast)
        period = "forecast" if in_window else ("actual" if year < first_forecast else None)
    return ClassYear(
        bucket=bucket,
        year=year,
        period=period,
        occupancy_pct=values["occupancy_pct"],
        adr_usd=values["adr_usd"],
        revpar_usd=values["revpar_usd"],
        occupancy_change_pct=values["occupancy_change_pct"],
        adr_change_pct=values["adr_change_pct"],
        revpar_change_pct=values["revpar_change_pct"],
        supply_change_pct=values["supply_change_pct"],
        demand_change_pct=values["demand_change_pct"],
        supply_rooms=values["supply_rooms"],
        demand_room_nights=values["demand_room_nights"],
        page=anchor.page,
        doc_name=anchor.doc_name,
        doc_id=anchor.doc_id,
        refs=refs,
    )


def read_class_forecast(rows: Sequence[FieldRow]) -> ClassForecastReading:
    """The class-bucket performance / supply & demand series of the deal's
    CoStar submarket report.

    One report is read: among the MARKET_STUDY extractions that carry a class
    or overall series, the one with class tables, then the newest by its own
    ``market_study.report_date`` (else the document's ``report_as_of``, else
    the extraction time), then the fullest. Within it the first row per
    (bucket, year, attribute) wins — rows arrive newest first.
    """
    scope = _class_scope(rows)
    if not scope:
        return ClassForecastReading(buckets={}, reason=REASON_NO_DOCUMENT, detail="No market study on this deal.")

    by_ext: dict[str | None, list[FieldRow]] = {}
    for r in scope:
        by_ext.setdefault(r.extraction_id, []).append(r)

    def _rank(ext_rows: list[FieldRow]) -> tuple[int, str, str, int] | None:
        matches = [m for m in (_series_match(r) for r in ext_rows) if m is not None]
        if not matches:
            return None
        has_class = any(b != "all" for b, _y, _a in matches)
        dated = _first_text(ext_rows, "market_study.report_date") or next(
            (r.report_as_of for r in ext_rows if r.report_as_of), None
        ) or ""
        created = next((r.created_at for r in ext_rows if r.created_at), None) or ""
        return (int(has_class), dated, created, len(matches))

    ranked = [(rank, ext_rows) for ext_rows in by_ext.values() if (rank := _rank(ext_rows)) is not None]
    submarket_any = _first_text(scope, "market_study.submarket")
    market_any = _first_text(scope, "market_study.market")
    if not ranked:
        names = sorted({r.doc_name for r in scope if r.doc_name})
        versions = {r.pipeline_version for r in scope}
        if versions and None not in versions and max(versions) < CLASS_SERIES_PIPELINE_VERSION:
            return ClassForecastReading(
                buckets={},
                doc_name=names[0] if len(names) == 1 else None,
                submarket=submarket_any,
                market=market_any,
                report_date=_first_text(scope, "market_study.report_date"),
                reason=REASON_NO_SOURCE,
                detail=reextract_detail(", ".join(names) if names else None),
                predates_class_series=True,
            )
        return ClassForecastReading(
            buckets={},
            doc_name=names[0] if len(names) == 1 else None,
            submarket=submarket_any,
            market=market_any,
            report_date=_first_text(scope, "market_study.report_date"),
            reason=REASON_NO_SOURCE,
            detail=(
                "No class or overall performance series in "
                + (", ".join(names) if names else "the uploaded market study")
                + " — the appendix performance / supply & demand tables were not extracted."
            ),
        )
    ranked.sort(key=lambda item: item[0], reverse=True)
    chosen = ranked[0][1]

    tables: dict[str, dict[int, dict[str, FieldRow]]] = {}
    tags: dict[tuple[str, int], str | None] = {}
    for r in chosen:
        m = _series_match(r)
        if m is None:
            continue
        bucket, year, attr = m
        if attr == "period":
            tags.setdefault((bucket, year), r.value if isinstance(r.value, str) else None)
            continue
        tables.setdefault(bucket, {}).setdefault(year, {}).setdefault(attr, r)

    first_forecast = _first_int(chosen, _FORECAST_FIRST_YEAR)
    last_forecast = _first_int(chosen, _FORECAST_LAST_YEAR)
    buckets: dict[str, tuple[ClassYear, ...]] = {}
    tagged_forecast: list[int] = []
    for bucket, years in tables.items():
        built: list[ClassYear] = []
        for year in sorted(years):
            cy = _build_class_year(
                bucket, year, years[year],
                tag=tags.get((bucket, year)), first_forecast=first_forecast, last_forecast=last_forecast,
            )
            if cy is not None:
                built.append(cy)
                if cy.period == "forecast":
                    tagged_forecast.append(year)
        if built:
            buckets[bucket] = tuple(built)
    if not buckets:
        names = sorted({r.doc_name for r in chosen if r.doc_name})
        return ClassForecastReading(
            buckets={},
            doc_name=names[0] if len(names) == 1 else None,
            submarket=submarket_any,
            market=market_any,
            reason=REASON_NO_SOURCE,
            detail="The market study's performance series carries no readable figure.",
        )
    anchor = next(iter(next(iter(buckets.values()))))
    chosen_pv = next((r.pipeline_version for r in chosen if r.pipeline_version is not None), None)
    predates = (
        chosen_pv is not None
        and chosen_pv < CLASS_SERIES_PIPELINE_VERSION
        and not any(b != "all" for b in buckets)
    )
    published: dict[str, PublishedAverage] = {}
    for r in chosen:
        m = _PUBLISHED_AVG_RE.match(r.lname)
        if m is None or m.group("metric") in published:
            continue
        v = _class_change(r)
        if v is not None:
            published[m.group("metric")] = PublishedAverage(
                metric=m.group("metric"), value=v, page=r.page, doc_name=r.doc_name,
            )
    return ClassForecastReading(
        buckets=buckets,
        published_averages=published,
        pipeline_version=chosen_pv,
        doc_name=anchor.doc_name,
        doc_id=anchor.doc_id,
        extraction_id=chosen[0].extraction_id,
        submarket=_first_text(chosen, "market_study.submarket") or submarket_any,
        market=_first_text(chosen, "market_study.market") or market_any,
        report_date=_first_text(chosen, "market_study.report_date") or next(
            (r.report_as_of for r in chosen if r.report_as_of), None
        ),
        first_forecast_year=first_forecast if first_forecast is not None else (min(tagged_forecast) if tagged_forecast else None),
        last_forecast_year=last_forecast if last_forecast is not None else (max(tagged_forecast) if tagged_forecast else None),
        predates_class_series=predates,
    )


__all__ = [
    "CLASS_BUCKETS",
    "CLASS_BUCKET_LABELS",
    "CLASS_SERIES_PIPELINE_VERSION",
    "GROWTH_PREFIXES",
    "MARKET_STUDY_PREFIXES",
    "PIPELINE_EXPORT_PREFIX",
    "PUBLISHED_AVERAGE_PIPELINE_VERSION",
    "RATE_FRACTION_MAX",
    "RATE_PERCENT_MAX",
    "REASON_NO_DOCUMENT",
    "REASON_NO_SOURCE",
    "REEXTRACT_PHRASE",
    "ClassBucket",
    "ClassForecastReading",
    "ClassSeries",
    "ClassYear",
    "GrowthReading",
    "PipelineFilter",
    "PipelineHotel",
    "PublishedAverage",
    "SupplyReading",
    "change_fraction",
    "market_study_rows",
    "market_terms_from_rows",
    "multi_market_export_docs",
    "read_class_forecast",
    "read_demand_growth",
    "read_supply_growth",
    "reextract_detail",
]
