// Lightweight typed fetch wrapper around the Fondok worker (FastAPI).
// All endpoints documented in apps/worker/app/api/*.py.
//
// When NEXT_PUBLIC_WORKER_URL is unset, `isWorkerConnected()` returns false
// and every data surface renders the "Worker not configured" state
// (components/WorkerNotConfigured) — there is no fixture fallback.

import { supportHeaderFor } from './supportAccess';
import type { DealYearSpan } from '@/lib/dealYears';
import { getCurrentOrgId, getClerkSessionToken, waitForClerkTokenFn } from './auth';
import type { ReasonCode } from './ontology/reasons.generated';
import type { SourceId } from './ontology/concepts.generated';
import { wizardDocSubtype, type DocSubtype } from './docSubtype';
import type { DraftWizardPayload } from './wizardDraft';
import type { ManualDealStatus } from './catalogs';
import type { MethodologyLevel, MethodologyLevelResponse } from './methodology/types';

const BASE = (process.env.NEXT_PUBLIC_WORKER_URL ?? '').replace(/\/+$/, '');

export const isWorkerConnected = (): boolean => BASE.length > 0;
export const workerUrl = (): string => BASE;

// ─────────────────────────── Worker types ───────────────────────────
// These mirror the Pydantic response models in apps/worker/app/api.
// Kept narrow on purpose — only fields the web app reads.

/** POST /deals/{id}/duplicate body — mirrors ``DuplicateDealRequest``. */
export interface DuplicateDealRequest {
  /** Also copy the P&L cell comments (default false; Sam picks per copy). */
  include_cell_comments: boolean;
}

/** POST /deals/{id}/duplicate — mirrors ``DuplicateDealResponse``. */
export interface DuplicateDealResponse {
  deal: WorkerDeal;
  source_deal_id: string;
  /** Rows copied per table (deals, documents, extraction_results, …). */
  copied: Record<string, number>;
  /** Tables intentionally not copied (engine_outputs, audit_log, …;
   *  cell_comments when the request did not ask for them). */
  skipped: string[];
  /** Echo of the request choice. */
  include_cell_comments: boolean;
}

export interface WorkerDeal {
  id: string;
  tenant_id: string;
  name: string;
  city: string | null;
  keys: number | null;
  service: string | null;
  // FON-46 / R-047 — deal classification (acquisition / development / adaptive_reuse; legacy "redevelopment" reads as adaptive_reuse — see lib/dealTypes).
  deal_type?: string | null;
  // FON-59 — Investment Profile captured in the onboarding wizard (return
  // strategy id e.g. "value-add", positioning-tier id). Persisted by the
  // worker; surfaced on the Overview's Investment Profile tile.
  return_profile?: string | null;
  positioning?: string | null;
  /** Sam 2026-10-15 — where `positioning` came from: `om_brand_str_scale`
   *  (the OM's brand matched the brand catalog → its STR chain scale, filled
   *  while the deal had no tier), `analyst` (wizard / Overview), or null
   *  (Default / legacy). Absent on older workers. */
  positioning_source?: string | null;
  /** The OM route's evidence. Absent / null for any other source. */
  positioning_source_detail?: PositioningSourceDetail | null;
  /** EXISTING brand — analyst-typed, or filled from the OM's
   *  `property_overview.brand` only when empty. */
  brand: string | null;
  /** FON-59 / R-048 — the analyst's PROPOSED brand. Optional; never written
   *  by a document. Absent on older workers. */
  proposed_brand?: string | null;
  /** R-025 — intended operating model (`owner_operated` / `third_party` /
   *  `brand_managed`). Descriptive only. Absent on older workers. */
  operating_model?: string | null;
  /** FON-98 — ISO date (YYYY-MM-DD) the hotel reopens / re-flags after a
   *  material repositioning. When set, the stabilization default counts
   *  Year 3 from the first full operating year after it instead of from the
   *  acquisition close. NULL = no reopening; absent on older workers. */
  reopening_date?: string | null;
  /** Sam #6 / FON-96 — the picked market's taxonomy key (a Fondok key minted
   *  from the CoStar market name — never shown as a vendor id); NULL for a
   *  typed market. Absent on older workers. */
  str_market_id?: string | null;
  /** Sam #6 — the deal's market and submarket (names). `city` is separate. */
  market?: string | null;
  submarket?: string | null;
  /** FON-96 — the picked submarket's taxonomy key; NULL for a typed one. */
  submarket_id?: string | null;
  /** FON-96 — `metro` | `regional` for a picked market (joined, read-only). */
  market_type?: string | null;
  /** FON-96 — `analyst` | `om_exact_match` | null: where market / submarket came from. */
  market_source?: string | null;
  market_source_detail?: Record<string, unknown> | null;
  status: string;
  deal_stage: string | null;
  risk: string | null;
  ai_confidence: number | null;
  // Per-field analyst overrides keyed by extractor field path
  // (e.g. `property_overview.year_built`) → primitive value. May be
  // omitted on older worker builds — always default to {} on read.
  field_overrides?: Record<string, unknown>;
  // Wave 3 W3.5 — analyst-declared target levered IRR (fraction). NULL
  // when no opinion is set. Surfaced on the Pipeline view's "meeting
  // target" badge + summary KPI.
  target_irr?: number | null;
  // FON-68 — analyst-declared target MOIC (raw multiple, e.g. 1.8). NULL when
  // unset. With target_irr these are the Max Price Solver's hurdles — the
  // Investment Profile is the source of truth; the solver never defaults one.
  target_moic?: number | null;
  // Count of uploaded documents (any status). Populated by the deal-list
  // endpoint so the projects grid only shows "No documents uploaded" when a
  // deal genuinely has none (FON-35). Omitted on older worker builds → 0.
  document_count?: number;
  /** FON-79 — ``'draft'`` while the New Deal wizard has not pressed Finish;
   *  ``'active'`` for an underwriting. Orthogonal to ``status``. ABSENT on a
   *  worker that cannot hold drafts — the web feature-detects on it. */
  lifecycle?: DealLifecycle;
  /** FON-79 — when Finish was pressed; null for a draft and for a direct
   *  active create. */
  activated_at?: string | null;
  /** FON-79 — the wizard's resume payload. Returned by the create response
   *  and by ``GET /deals/{id}?include=draft_wizard`` only; null / absent
   *  everywhere else and on an active deal. */
  draft_wizard?: DraftWizardPayload | null;
  /** Onboarding lifecycle (Eshan): ``ONBOARDING`` → ``VALIDATING`` →
   *  ``READY``. Absent on older workers. */
  state?: string;
  /** FON-80 — who started the deal: the Clerk user id on its create audit
   *  row. Null for a header-only create (no signed-in user); absent on older
   *  workers. Resolved to a name through the workspace roster. */
  created_by?: string | null;
  /** FON-80 — the hotel's name as its documents call it (analyst override,
   *  else the OM's extracted name). Distinct from the project ``name`` and
   *  never a fallback to it. Null until a document carries one; absent on
   *  older workers. */
  property_name?: string | null;
  created_at: string;
  updated_at: string;
}

/** FON-79 — a deal is either the wizard's server-side draft or an underwriting. */
export type DealLifecycle = 'draft' | 'active';

export interface WorkerDealStatus {
  id: string;
  status: string;
  deal_stage: string | null;
  last_event: string | null;
}

/**
 * Per-assumption provenance label.
 *
 * Phase 1.4: this is the generated registry's ``SourceId`` — one entry per
 * ``SOURCE_*`` constant in ``apps/worker/app/services/engine_runner.py``,
 * generated from ``concepts.yaml`` and CI-gated, so the union cannot fall
 * behind the worker again. It used to be a hand-written 12-label union while
 * the worker emitted 18; the six it did not know
 * (``str_segmentation_default``, ``pip_om``, ``pip_user``,
 * ``capex_ffe_default``, ``roi_user``, ``partnership_doc``) fell back to the
 * ``seed`` badge, so a PIP read off the OM rendered as "Seed".
 *
 * Each label's human name, badge text, explanation and kind live in
 * ``SOURCES`` (``lib/ontology/concepts.generated``); the web's colour mapping
 * is in ``lib/provenance``.
 */
export type AssumptionSource = SourceId;

/** Multi-deal pipeline row (Wave 3 W3.5). One per active deal in the
 *  current tenant, enriched with the LATEST engine-output snapshot per
 *  engine. Numbers carry natural units: prices in USD, IRR + cap rate as
 *  fractions (0.18 = 18%), EM as a raw multiple. NULL fields are
 *  meaningful: "no engine run yet" — the UI dashes those cells.
 */
export interface PipelineDealRow {
  deal_id: string;
  name: string;
  state: string; // ONBOARDING / VALIDATING / READY
  status: string; // one of the seven deal statuses (drafts are excluded)
  city: string | null;
  brand: string | null;
  deal_stage: string | null;
  keys: number | null;
  purchase_price: number | null;
  price_per_key: number | null;
  noi_y1: number | null;
  noi_stabilized: number | null;
  exit_cap_rate: number | null;
  levered_irr: number | null;
  equity_multiple: number | null;
  dscr_y1: number | null;
  document_count: number;
  last_engine_run_at: string | null;
  last_activity_at: string;
  pip_total_usd: number | null;
  target_irr: number | null;
  target_irr_met: boolean | null;
}

export interface PipelineSummary {
  deal_count: number;
  /** FON-79 — lifecycle drafts in the tenant, counted BESIDE the rows (a
   *  draft has no run, no target and no state). Absent on a worker that
   *  cannot hold drafts. */
  draft_count?: number;
  median_irr: number | null;
  p25_irr: number | null;
  p75_irr: number | null;
  median_em: number | null;
  median_per_key: number | null;
  median_cap_rate: number | null;
  deals_meeting_target_irr: number;
  deals_with_target_irr: number;
  deals_by_state: Record<string, number>;
}

export interface PipelineResponse {
  deals: PipelineDealRow[];
  summary: PipelineSummary;
  total_count: number;
  limit: number;
  offset: number;
}

export type PipelineSort =
  | 'irr_desc' | 'irr_asc'
  | 'em_desc' | 'em_asc'
  | 'per_key_asc' | 'per_key_desc'
  | 'cap_rate_asc' | 'cap_rate_desc'
  | 'noi_y1_desc' | 'noi_y1_asc'
  | 'name_asc' | 'name_desc'
  | 'last_activity_desc' | 'last_activity_asc';

export interface PipelineQuery {
  sort?: PipelineSort;
  state?: string;
  deal_stage?: string;
  min_irr?: number;
  max_irr?: number;
  min_per_key?: number;
  max_per_key?: number;
  target_met?: boolean;
  limit?: number;
  offset?: number;
}

// ─── Saved pipeline views + digests (Wave 4 W4.5) ────────────────────
// Mirrors apps/worker/app/api/pipeline_filters.py.

export interface PipelineFilterBody {
  state?: string[] | null;
  min_irr?: number | null;
  max_irr?: number | null;
  min_per_key?: number | null;
  max_per_key?: number | null;
  max_cap_rate?: number | null;
  chain_scales?: string[] | null;
  sort?: PipelineSort | string;
}

export interface SavedViewRecord {
  id: string;
  tenant_id: string;
  name: string;
  description: string | null;
  filter: PipelineFilterBody;
  is_owner_default: boolean;
  created_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface CreateSavedViewBody {
  name: string;
  description?: string | null;
  filter: PipelineFilterBody;
  is_owner_default?: boolean;
  created_by?: string | null;
}

export interface UpdateSavedViewBody {
  name?: string;
  description?: string | null;
  filter?: PipelineFilterBody;
  is_owner_default?: boolean;
}

export type DigestCadence = 'daily' | 'weekly' | 'monthly';
export type DigestDelivery = 'slack' | 'email' | 'both';

export interface DigestScheduleRecord {
  id: string;
  tenant_id: string;
  name: string;
  saved_view_id: string | null;
  cadence: DigestCadence;
  weekday: number | null;
  hour_utc: number;
  delivery: DigestDelivery;
  slack_webhook_url: string | null;
  email_recipients: string[];
  include_kpi_summary: boolean;
  include_recently_mutated: boolean;
  include_deals_meeting_target: boolean;
  include_full_table: boolean;
  is_active: boolean;
  last_run_at: string | null;
  next_run_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface CreateDigestScheduleBody {
  name: string;
  saved_view_id?: string | null;
  cadence?: DigestCadence;
  weekday?: number | null;
  hour_utc?: number;
  delivery?: DigestDelivery;
  slack_webhook_url?: string | null;
  email_recipients?: string[];
  include_kpi_summary?: boolean;
  include_recently_mutated?: boolean;
  include_deals_meeting_target?: boolean;
  include_full_table?: boolean;
  is_active?: boolean;
}

export interface UpdateDigestScheduleBody extends Partial<CreateDigestScheduleBody> {}

export interface RunNowResponse {
  schedule_id: string;
  dispatched_at: string;
  slack_attempted: boolean;
  slack_succeeded: boolean;
  slack_error: string | null;
  email_attempted: boolean;
  email_succeeded: boolean;
  email_error: string | null;
  no_op_reason: string | null;
  deal_count: number;
}

export interface AssumptionSourcesResponse {
  id: string;
  sources: Record<string, AssumptionSource | string>;
  values: Record<string, number | string | boolean | null>;
  /** Per-assumption document-id provenance (Sam P3). Maps the
   *  canonical key to the document_id that most likely contributed
   *  the value. Only populated for source labels backed by an
   *  uploaded doc; seed / deal_row / analyst_override are omitted. */
  source_documents?: Record<string, string>;
  /** Phase 2.4 — per-assumption field + page locator ("read off the
   *  `Rooms revenue` line, page 4"). OPTIONAL: absent on worker builds
   *  that predate lineage, in which case the ledger renders exactly as
   *  it did before. */
  source_fields?: Record<string, AssumptionSourceField>;
  /** Phase 2.4 — per-assumption refusal code explaining a dash. Indexes
   *  ``REASONS`` in ``lib/ontology/reasons.generated``. OPTIONAL, same
   *  degrade rule as ``source_fields``. */
  reasons?: Record<string, ReasonCode>;
  /** W5 — the earlier reason code(s) a ``needs_review`` notice joined on the
   *  same key (an as-of caveat, say), so both stay visible. OPTIONAL. */
  reasons_also?: Record<string, ReasonCode[]>;
  /** FON-89 — what the worker's Year-1 displacement gate decided and why,
   *  computed AFTER every override is applied. OPTIONAL / null on a worker
   *  whose loader does not emit it; the UI then prints nothing. */
  displacement_status?: DisplacementStatus | null;
  /** FON-116 / FON-117 — how the topline (Year-1 and out-year occupancy / ADR)
   *  was resolved: benchmark × penetration × ramp, market growth by year, and
   *  every gap with its reason. Computed by the loader after every override
   *  (`services/topline.py::_status`). OPTIONAL / null on a worker that
   *  predates topline v2; the UI then prints nothing about it. */
  topline_status?: ToplineStatus | null;
}

export type ToplineBenchmarkLevel = 'comp_set' | 'submarket' | 'market' | 'none';
export type ToplineGrowthState = 'sourced' | 'partially_sourced' | 'override' | 'unavailable' | 'withheld';
export type ToplineGrowthSource =
  | 'analyst_override'
  | 'cbre_horizons'
  | 'costar_submarket_forecast'
  | 'carried_forward'
  | 'held_at_stabilization'
  | 'withheld_by_policy'
  | 'unavailable';

/** One metric's growth INTO one model year (`topline_status.growth_by_year[i].occupancy|adr`). */
export interface ToplineMetricGrowth {
  value: number | null;
  source: ToplineGrowthSource | string;
  source_id?: string | null;
  label: string;
  doc_name?: string | null;
  page?: number | null;
  report_date?: string | null;
  bucket?: string | null;
  bucket_label?: string | null;
  reason?: string | null;
  /** Decision 3 (2026-11-03) — the visible source chip, e.g. "CoStar p.26". */
  chip?: string | null;
  /** Decision 2 — a post-forecast figure: the report's own average or a computed one. */
  average_basis?: 'published_average' | 'computed_average' | null;
  /** FON-121 — the deal year this growth is INTO, and the calendar years it blends. */
  deal_year?: DealYearSpan | null;
  calendar_parts?: {
    calendar_year: number;
    months: number;
    value: number | null;
    source: string;
    page?: number | null;
    label: string;
  }[];
}

export interface ToplineGrowthRow {
  year: number;
  /** FON-121 — twelve months from the close; null without a close date. */
  deal_year: DealYearSpan | null;
  /** False for Year 1 when the benchmark's own period already is Year 1. */
  applied: boolean;
  occupancy: ToplineMetricGrowth;
  adr: ToplineMetricGrowth;
}

/** The benchmark level for one model year (`topline_status.benchmark_by_year[i]`). */
export interface ToplineBenchmarkYear {
  year: number;
  deal_year?: DealYearSpan | null;
  occupancy?: number | null;
  adr?: number | null;
  revpar?: number | null;
  basis?: 'actual' | 'forecast' | 'assumption' | null;
  level: ToplineBenchmarkLevel;
  label: string;
  doc_name?: string | null;
  page?: number | null;
}

export interface ToplineCurrentIndex {
  value: number | null;
  label: string;
  basis: 'str_published' | 't12_over_benchmark' | null;
}

export interface ToplineSuggestion {
  key: string;
  value: number;
  label: string;
  note_prefill: string;
}

export interface ToplineLegacyFlag {
  key: string;
  value: unknown;
  treatment: string;
  reason: string;
  detail: string;
}

export interface ToplineCalendarAnchor {
  /** `acquisition_close` | `underwriting_as_of`; null = no calendar (never the run date — R2-I1). */
  source: string | null;
  date: string | null;
  assumed: boolean;
  /** FON-121 — Year 1's span ("Oct 2025–Sep 2026"). */
  year1: DealYearSpan | null;
  /** A topline-v2 status (before FON-121): Year 1's calendar year. Read only
   *  to word an older run; never derived from. */
  first_model_year?: number | null;
  label: string;
}

export interface ToplineRevenueBasis {
  state: 'missing' | 'present';
  missing: string[];
  message: string | null;
}

export interface ToplineStatus {
  methodology_version: number;
  /**
   * FON-116 staged rollout (temporary — removed once FON-117 is on in
   * production): `growth_only` = Year 1 is the subject's own rates (T-12 /
   * your values) and only the market growth by year applies; the benchmark,
   * penetration and ramp keys are published empty and not in use.
   * `benchmark` = benchmark × penetration × ramp. Absent on an older worker
   * (read as `benchmark`).
   */
  topline_mode?: 'growth_only' | 'benchmark';
  /** Which source set each Year-1 rate (`sources.starting_*`). */
  year1_sources?: { occupancy?: string | null; adr?: string | null } | null;
  benchmark?: Record<string, unknown> | null;
  benchmark_level: ToplineBenchmarkLevel;
  benchmark_label: string;
  benchmark_fallback_reason: string | null;
  benchmark_by_year: ToplineBenchmarkYear[];
  class_bucket?: string | null;
  bucket_label?: string | null;
  bucket_note?: string | null;
  calendar_known: boolean;
  /** R2-I1 — a market forecast is on file but no close date / as-of date
   *  places it; every year's growth carries reason `calendar_unknown`. */
  calendar_unknown?: boolean;
  growth_state: ToplineGrowthState | string;
  growth_by_year: ToplineGrowthRow[];
  stabilization_year: number;
  stabilization_source: string;
  /** `null` under the growth-only topline (not in use). */
  penetration_occ: number | null;
  penetration_adr: number | null;
  penetration_occ_source: 'default' | 'analyst_override' | 'hold_index' | string;
  penetration_adr_source: 'default' | 'analyst_override' | string;
  penetration_occ_by_year: (number | null)[];
  penetration_adr_by_year: (number | null)[];
  current_mpi: ToplineCurrentIndex;
  current_ari: ToplineCurrentIndex;
  /** Fractions for years 1..S−1 (the ramp the worker APPLIED). */
  ramp_by_year: (number | null)[];
  /** `default` | `analyst_override` | `straight_line` | `by_year`. */
  ramp_source: string;
  ramp_state: 'defined' | 'undefined_for_stabilization_year' | 'stabilization_after_hold' | string;
  /** `operating` | `new_or_reopened`; `null` when the benchmark is not in use. */
  ramp_mode?: 'operating' | 'new_or_reopened' | null;
  /** Why the ramp is not counted the way its mode normally counts it. */
  ramp_flag?: string | null;
  /** A new hotel with no opening date: the page asks for one. */
  opening_date_missing?: boolean;
  closed_months?: number;
  start_index_occ?: number | null;
  start_index_adr?: number | null;
  explicit_metrics: ('occupancy' | 'adr')[];
  t12_reference: {
    occupancy?: number | null;
    adr?: number | null;
    revpar?: number | null;
    period_label?: string | null;
    doc_name?: string | null;
  } | null;
  terminal_revpar_growth: {
    value: number;
    source_id: string;
    basis?: string;
    label?: string;
    /** Decision 3 — "CoStar p.4". */
    chip?: string | null;
    average_basis?: 'published_average' | 'computed_average' | null;
  };
  suggestions: ToplineSuggestion[];
  legacy_flags: ToplineLegacyFlag[];
  problems: string[];
  notes: string[];
  reextract_needed: string[];
  data_policy?: Record<string, string> | null;
  calendar_anchor?: ToplineCalendarAnchor | null;
  revenue_basis?: ToplineRevenueBasis | null;
}

/**
 * FON-89 — the Year-1 renovation-impact verdict (`engine_runner._displacement_status`).
 * `state` is the worker's closed vocabulary; `detail` is the sentence the CAPEX
 * Renovation row and the Future P&L Year-1 basis line print VERBATIM — every
 * number in it (the percentages the revenue engine applies) is the loader's
 * own, never composed in the browser.
 *
 * Sam, 2026-10-15: Year 1 is displaced ONLY by explicit assumptions — the
 * analyst's `y1_*_displacement_pct` (`on_analyst`), a structured PIP closure
 * schedule (`on_pip_schedule`), or the explicit renovation displacement
 * SCHEDULE — periods in months from close × rooms offline × rate discount
 * (`on_schedule`; it wins over the other two inside the engine, never stacked).
 * A renovation budget never displaces by itself, whatever its source
 * (`off_no_assumption`).
 */
export type DisplacementState =
  | 'on_schedule'
  | 'on_analyst'
  | 'on_pip_schedule'
  | 'on'
  | 'off_analyst'
  | 'off_no_assumption';

/** One period of the renovation displacement schedule
 *  (`field_overrides.renovation_displacement_schedule[i]`); months are
 *  1-based from the acquisition close, inclusive; shares are fractions. */
export interface RenovationDisplacementPeriod {
  start_month: number;
  end_month: number;
  rooms_offline_pct: number;
  rate_discount_pct: number;
  note?: string | null;
}

/** The revenue engine's own per-model-year result of the schedule
 *  (`revenue.renovation_displacement_by_year[i]`, echoed on the status). */
export interface RenovationDisplacementYear {
  year: number;
  entries: number[];
  months_in_period: number;
  rooms_offline_share: number;
  occupancy_factor: number;
  adr_factor: number;
}

export interface DisplacementStatus {
  active: boolean;
  state: DisplacementState | string;
  /** `assumption_sources.sources.renovation_budget` at the time of the verdict
   *  (context only — it never decides the state). */
  source: string;
  detail: string;
  renovation_budget: number;
  renovation_budget_per_key: number;
  y1_occupancy_displacement_pct: number;
  y1_adr_displacement_pct: number;
  /** The explicit schedule the loader materialized (absent on a worker that
   *  predates it; `[]` when none is set). */
  schedule?: RenovationDisplacementPeriod[] | null;
  /** The engine's per-year factors for that schedule — the numbers it runs on. */
  schedule_by_year?: RenovationDisplacementYear[] | null;
}

/** Where one assumption was read from inside its source document. Every
 *  member is optional — the ledger shows whichever half it is given. */
export interface AssumptionSourceField {
  /** Extracted field / line label, e.g. "Rooms revenue". */
  field?: string | null;
  /** 1-based page number in the source document. */
  page?: number | null;
  document_id?: string | null;
  filename?: string | null;
  /** FON-41 #4 — the PERIOD behind the value, which the worker has always
   *  sent (``SourceField.as_dict``: ``scope`` / ``basis`` / ``as_of``) and
   *  this type used to drop on the floor. ``scope`` is ``registry.Scope``
   *  (annual | ttm | ytd | quarterly | monthly | weekly | unknown),
   *  ``as_of`` the ISO period end. Rendered as "T-12 ending Mar 31, 2025". */
  scope?: string | null;
  basis?: string | null;
  as_of?: string | null;
  /** The classified document type behind the value (``T12`` / ``PNL`` / …). */
  doc_type?: string | null;
}

/**
 * FON-101 — one figure the model's renovation budget could ground on.
 * `kind` is the source id the model carries when this candidate is selected.
 * `value_usd` is null for a PIP / CapEx document whose extraction has no PIP
 * total — listed with its `reason`, never a placeholder.
 */
export interface RenovationBudgetCandidate {
  id: string;
  kind: 'analyst_override' | 'pip_document' | 'om_broker';
  label: string;
  value_usd: number | null;
  per_key_usd?: number | null;
  document_id?: string | null;
  filename?: string | null;
  page?: number | null;
  field_name?: string | null;
  /** ISO date the precedence rule ordered this candidate on. */
  date?: string | null;
  /** `plan_date` (the document's own) · `report_as_of` · `uploaded_at`. */
  date_basis?: 'plan_date' | 'report_as_of' | 'uploaded_at' | string | null;
  status?: string | null;
  status_label?: string | null;
  prepared_by?: string | null;
  /** The analyst's justification when `kind === 'analyst_override'`. */
  note?: string | null;
  selected: boolean;
  reason: string;
  hard_usd?: number | null;
  soft_usd?: number | null;
  contingency_usd?: number | null;
  contingency_pct?: number | null;
  completion_quarter?: string | null;
  scope_items?: Array<{ index?: number; name?: string | null; usd?: number | null; category?: string | null; page?: number | null }>;
}

/** FON-101 — a Future or Historic CapEx document: reference only, never in
 *  the model. Each lane exposes only its own namespace (`future_capex.*` /
 *  `historic_capex.*`); a PIP total the extractor also found rides along as
 *  `pip_total_usd` with a re-tag hint in `reason`. */
export interface RenovationBudgetReferenceDoc {
  id: string;
  /** Which reference-only lane the document is filed under. */
  lane?: 'future' | 'historic' | string;
  lane_label?: string;
  document_id: string;
  filename: string;
  date?: string | null;
  date_basis?: string | null;
  prepared_by?: string | null;
  total_usd?: number | null;
  items: Array<{ index?: number; name?: string | null; year?: number | null; usd?: number | null; category?: string | null; timing?: string | null }>;
  /** Historic CapEx only — `historic_capex.by_year.<YYYY>.total_usd` as printed. */
  by_year?: Record<string, number>;
  extracted: boolean;
  pip_total_usd?: number | null;
  reason: string;
}

/** `GET /deals/{id}/renovation-budget-candidates` (apps/worker/app/api/deals.py). */
export interface RenovationBudgetCandidatesResponse {
  id: string;
  /** The loader's source id for `renovation_budget` right now. */
  selected_source: 'analyst_override' | 'pip_document' | 'om_broker' | 'seed' | string | null;
  selected_value_usd: number | null;
  keys: number | null;
  candidates: RenovationBudgetCandidate[];
  reference_only: RenovationBudgetReferenceDoc[];
  precedence: string;
}

/** FON-109 — one P&L benchmark ratio the analyst may apply
 *  (`GET /deals/{id}/benchmark-suggestions`, apps/worker/app/api/deals.py).
 *  The benchmark never reaches the model by itself: `suggested_value` lands
 *  only when the analyst applies it as a `field_overrides` entry with a note. */
export interface BenchmarkSuggestion {
  /** The `field_overrides` key an applied suggestion writes. */
  key: 'rooms_dept_pct' | 'fb_dept_pct' | 'mgmt_fee_pct' | 'ffe_reserve_pct' | string;
  label: string;
  /** A fraction (0.246 = 24.6%). */
  suggested_value: number;
  benchmark_line?: string | null;
  benchmark_line_label?: string | null;
  ratio_source?: string | null;
  field_name?: string | null;
  peer_set_size?: number | null;
  document_id?: string | null;
  extraction_result_id?: string | null;
  filename?: string | null;
  page?: number | null;
  /** What the model runs on now (fraction) and its source id. */
  current_value?: number | null;
  current_source?: 'analyst_override' | 'portfolio_pnl' | 'seed' | string | null;
  current_note?: string | null;
  /** True when the override in use equals this suggestion. */
  applied: boolean;
  /** The T-12 states this line for Year 1 (that amount wins for Year 1). */
  year1_from_t12?: boolean;
  /** "Applied CBRE benchmark <line> <value> from <doc> p.<n>" — editable before save. */
  suggested_note: string;
}

export interface BenchmarkSuggestionsResponse {
  id: string;
  peer_set_size?: number | null;
  suggestions: BenchmarkSuggestion[];
  policy?: string;
}

/** FON-61 / E-028 — one extraction row an Index Analysis figure was read from. */
export interface IndexFieldRef {
  field_name: string;
  value?: number | string | boolean | null;
  doc_name?: string | null;
  doc_id?: string | null;
  page?: number | null;
}
/** One Index Analysis figure and its source (`null` source = none; see detail).
 *  `ignored_override` = a stored analyst value the model does NOT apply (a
 *  legacy out-of-range MPI / ARI target); no value, `detail` says why. */
export interface IndexFigure {
  value: number | null;
  source: 'document' | 'computed' | 'override' | 'ignored_override' | null;
  inputs: IndexFieldRef[];
  detail?: string | null;
  period_label?: string | null;
  /** Sam #6 (2026-10-15) — actual history vs projected benchmark: the kind of
   *  number this benchmark figure is and its one-line label ("Actual · STR TTM
   *  May 2025 · <doc>", "Forecast · CBRE Horizons 2027 · <doc> p.4",
   *  "Assumption · grown at market growth"). Absent on an older worker. */
  basis?: 'actual' | 'forecast' | 'assumption' | null;
  basis_label?: string | null;
  /** Reporting period end of an actual (ISO). */
  period_end?: string | null;
  /** Report / publication date of a forecast's document (CBRE Horizons). */
  report_date?: string | null;
}
export type IndexMethodId = 'str_comp_set' | 'market_benchmark' | 'costar_comp_set';
export interface IndexMethod {
  method: IndexMethodId;
  label: string;
  available: boolean;
  disabled_reason?: string | null;
  occupancy: IndexFigure;
  adr: IndexFigure;
  documents: string[];
  segment?: string | null;
  segments_available: string[];
}
/** FON-95 part 2 — one model year's effective MPI / ARI target: the by-year
 *  entry where set, else the scalar all-years target, else none. */
export interface IndexTargetAPI {
  value: number | null;
  source: 'by_year' | 'scalar' | null;
  note?: string | null;
  /** A stored target for this year that is IGNORED (outside 25–250 index
   *  points / 0.25–2.5 ratio — a legacy value), and why. Never applied. */
  problem?: string | null;
}
/** One model year of the STR comp set as the `str_comp_set` method indexes
 *  against it: TTM level in Year 1, grown at the market growth ASSUMPTION
 *  after it; `value` null + `detail` = the reason. */
export interface IndexCompSetYear {
  year: number;
  deal_year?: DealYearSpan | null;
  occupancy: IndexFigure;
  adr: IndexFigure;
}
export type IndexDriverStatus = 'driven' | 'no_target' | 'benchmark_unavailable' | 'scalar_year1_only';
/** FON-95 part 2 — one row of the by-year penetration grid. */
export interface IndexYearRow {
  year: number;
  deal_year?: DealYearSpan | null;
  benchmark_occupancy: IndexFigure;
  benchmark_adr: IndexFigure;
  mpi_target: IndexTargetAPI;
  ari_target: IndexTargetAPI;
  /** MPI × ARI ÷ 100 — derived, never an input. */
  rgi_derived?: number | null;
  /** benchmark × target ÷ 100 (before Year-1 displacement); null when not driven. */
  occupancy?: number | null;
  adr?: number | null;
  occupancy_status: IndexDriverStatus;
  adr_status: IndexDriverStatus;
  reason?: string | null;
  /** What the last model run actually ran for this year, when it carried a driver. */
  engine_occupancy?: number | null;
  engine_adr?: number | null;
}
/** `GET /market/{deal_id}/index-methodology` (apps/worker/app/api/market.py). */
export interface IndexMethodologyResponse {
  deal_id: string;
  selected: IndexMethodId;
  selected_source: 'override' | 'default';
  methods: IndexMethod[];
  subject_occupancy: IndexFigure;
  subject_adr: IndexFigure;
  subject_period_label?: string | null;
  /** Sam #6 — the STR TTM reporting period end (ISO) and the CBRE Horizons
   *  report date. Null when the documents do not state them. */
  subject_period_end?: string | null;
  cbre_report_date?: string | null;
  assumptions: Record<string, IndexFigure>;
  toggle_on: boolean;
  /** FON-95 part 2 — one row per model year (1..hold); absent on an older worker. */
  by_year?: IndexYearRow[];
  hold_years?: number;
  calendar_known?: boolean;
  by_year_applies?: boolean;
  by_year_disabled_reason?: string | null;
  /** The STR comp set by model year (TTM grown at market growth — an
   *  assumption), whichever method is selected; absent on an older worker. */
  comp_set_by_year?: IndexCompSetYear[];
  /** FON-116 / FON-117 — what the model actually runs on (the same block as
   *  `assumption_sources.topline_status`). Absent on an older worker. */
  topline_status?: ToplineStatus | null;
}

/** One named input that fed a modeled value's formula (FON-25/27).
 *  Mirrors fondok_schemas.provenance.ValueInput. */
export interface ValueInput {
  name: string;
  /** null when the input had no figure (a growth year held flat because no
   *  market forecast exists) — the trace then carries the reason, never 0. */
  value: number | null;
  /** __sources__ key when the input is an underwriting assumption —
   *  lets the UI chain a computed value back to its assumption badge. */
  assumption_key?: string | null;
  /** Terminal SOURCE_* label when known directly for this input. */
  source?: string | null;
  /** Dotted path to another ValueTrace in the same engine map when this
   *  input is itself a computed value. */
  traces_to?: string | null;
}

/** Per-value grounding classification (FON-65). Mirrors
 *  fondok_schemas.provenance.State — a single consistent badge across engines. */
export type ValueState =
  | 'document_sourced'
  | 'linked'
  | 'assumption'
  | 'calculated'
  | 'awaiting_data'
  | 'needs_review';

/** Provenance + calculation rationale for one modeled output value. */
export interface ValueTrace {
  /** null when the figure was refused — the trace then carries `reason`. */
  value: number | null;
  /** Human formula, e.g. "noi = gop − management_fee − ffe_reserve". */
  formula?: string | null;
  inputs: ValueInput[];
  /** SOURCE_* label for values read straight from a source (not computed). */
  source?: string | null;
  note?: string | null;
  /** How grounded the value is — derived server-side (FON-65). */
  state?: ValueState | null;
  /** Phase 0.4 — why this value is a dash, when it is one. Mirrors
   *  fondok_schemas.provenance.ValueTrace.reason; absent on older traces. */
  reason?: ReasonCode | null;
}

/** GET /deals/{id}/provenance — per-value calculation provenance for the
 *  deal's latest engine outputs, keyed engine → dotted output path → trace. */
export interface DealProvenanceResponse {
  deal_id: string;
  engines: Record<string, Record<string, ValueTrace>>;
}

/* ─── Value lineage (Phase 2.4) ────────────────────────────────────────
 * GET /deals/{id}/lineage — the walkable graph behind every headline
 * number: KPI → engine value → assumption / normalized line → extracted
 * field → document page. One record per deal run, so an analyst can walk
 * any figure down to the page it was read off.
 *
 * The endpoint is additive and may not exist yet on a given worker build:
 * ``api.deals.lineage`` resolves ``null`` on 404/405/501 so every consumer
 * degrades to the pre-lineage behaviour instead of surfacing an error.
 */

/** What a lineage node stands for. */
export type LineageNodeKind =
  | 'kpi'
  | 'engine_value'
  | 'assumption'
  | 'normalized_line'
  | 'extracted_field'
  | 'document'
  | 'page'
  | 'override'
  | 'seed'
  | 'benchmark'
  | 'memo_section';

/** How one node depends on the next one down the chain. Read as
 *  "``src`` <rel> ``dst``" — e.g. a KPI is `computed_from` an engine value,
 *  an extracted field is `located_on` a page. */
export type LineageEdgeRel =
  | 'computed_from'
  | 'seeded_from'
  | 'normalized_from'
  | 'extracted_from'
  | 'located_on'
  | 'overridden_by'
  | 'cited_in';

/**
 * One node in the lineage graph.
 *
 * Ids are namespaced by kind so a walk can start from any surface:
 *   ``kpi:<engine>.<path>`` · ``engine:<engine>.<path>`` ·
 *   ``assumption:<key>`` · ``field:<extraction_result_id>:<field_name>`` ·
 *   ``doc:<document_id>`` · ``page:<document_id>:<n>`` ·
 *   ``override:<key>`` · ``seed:<key>`` · ``memo:<section_id>``.
 */
export interface LineageNode {
  id: string;
  kind: LineageNodeKind;
  label: string;
  value: number | string | null;
  unit: string | null;
  concept: string | null;
  /** SOURCE_* label when the node carries one (see ``lib/provenance``). */
  source: string | null;
  /** ``ValueState`` when the node carries one. */
  state: string | null;
  /** Refusal code when this node is a dash rather than a number. */
  reason: string | null;
  meta: Record<string, unknown>;
}

/** One dependency link. ``formula`` is the human expression behind a
 *  `computed_from` edge, null everywhere else. */
export interface LineageEdge {
  src: string;
  dst: string;
  rel: LineageEdgeRel;
  formula: string | null;
}

/** Why a link in the chain is a dash. ``code`` indexes ``REASONS`` in
 *  ``lib/ontology/reasons.generated``. */
export interface LineageRefusal {
  code: ReasonCode;
  detail?: string | null;
  /** Concept (or node id) the refusal applies to. */
  concept?: string | null;
  /** Document the refusal applies to, when it is document-scoped. */
  document_id?: string | null;
  since?: string | null;
}

/** GET /deals/{id}/lineage — one deal's lineage graph for the latest run. */
export interface LineageRecord {
  deal_id: string;
  run_id: string | null;
  registry_version: number;
  pipeline_version: string;
  generated_at: string;
  /** Node ids a walk can start from (the deal's headline figures). */
  roots: string[];
  nodes: LineageNode[];
  edges: LineageEdge[];
  unresolved: LineageRefusal[];
  /** True when the run predates the deal's latest document or override. */
  stale: boolean;
}

/** Sam 2026-10-15 — evidence for an OM-brand → STR chain scale positioning. */
export interface PositioningSourceDetail {
  /** FON-107 — the analyst's justification for a tier they chose. */
  note?: string | null;
  document_id?: string | null;
  document_filename?: string | null;
  page?: number | null;
  doc_type?: string | null;
  /** The brand text as the OM states it (e.g. "Kimpton"). */
  om_brand?: string | null;
  /** The catalog brand it matched (e.g. "Kimpton Hotels & Restaurants"). */
  catalog_brand?: string | null;
  catalog_family?: string | null;
  /** STR's published chain scale (e.g. "Upper Upscale"). */
  str_scale?: string | null;
  /** exact | alias | short_form | leading_brand_mark */
  match?: string | null;
}

export interface NewDealBody {
  name: string;
  city?: string | null;
  keys?: number | null;
  service?: string | null;
  // FON-46 — deal classification set in the onboarding wizard.
  deal_type?: string | null;
  /** Acquisition stage chosen on the wizard's first step (Teaser / Under NDA / LOI / PSA). */
  deal_stage?: string | null;
  // FON-59 / R-048 — existing brand (blank → sourced from the OM) and the
  // analyst's proposed brand, as two separate fields.
  brand?: string | null;
  proposed_brand?: string | null;
  // R-025 — intended operating model captured in the wizard.
  operating_model?: string | null;
  return_profile?: string | null;
  positioning?: string | null;
  sourcing_channel?: string | null;
  /** FON-99 — the wizard's parsed Purchase / Indicative Price, whole dollars
   *  (a range sends its midpoint). `null` when blank or unparseable. */
  purchase_price?: number | null;
  /** FON-98 — ISO date of the reopening / re-flag, when the deal has one. */
  reopening_date?: string | null;
  /** Sam #6 / FON-96 — market / submarket; the keys only for a pick from the list. */
  str_market_id?: string | null;
  market?: string | null;
  submarket?: string | null;
  submarket_id?: string | null;
  /** FON-79 — ``'draft'`` creates the wizard's server-side draft (the row
   *  cannot be run, exported or memo'd until ``activate``); default active. */
  lifecycle?: DealLifecycle;
  /** FON-79 — the wizard's resume payload; accepted only with ``lifecycle: 'draft'``. */
  draft_wizard?: DraftWizardPayload | null;
}

/** FON-79 — ``GET /deals`` filter. The web passes nothing (``all``) for the
 *  Projects list and splits client-side; ``draft`` for the wizard's chip. */
export interface ListDealsOpts {
  lifecycle?: DealLifecycle | 'all';
  signal?: AbortSignal;
}

/** Sam #6 / FON-96 — one row of the market / submarket taxonomy list
 *  (`GET /reference/str-markets`). `[]` until a list is loaded, or while the
 *  list is withheld from this workspace (licensing). The FON-96 fields are
 *  optional: an older worker omits them (feature-detected). */
export interface StrMarketRecord {
  str_market_id: string;
  market_name: string;
  submarket_id: string | null;
  submarket_name: string | null;
  state: string | null;
  country: string | null;
  /** `metro` | `regional`; null on legacy rows / older workers. */
  market_type?: string | null;
  /** Alias of `str_market_id` under its real name (a Fondok taxonomy key). */
  market_key?: string;
  /** Alias of `submarket_id`. */
  submarket_key?: string | null;
  /** Display text — never the key. */
  label?: string;
}

/** FON-22 — a document's part in the worker's statement choice. */
export type StatementRole = 'year_one_primary' | 'period_primary' | 'supplemental' | 'not_a_statement';

export interface WorkerDocument {
  id: string;
  deal_id: string;
  tenant_id: string;
  filename: string;
  doc_type: string | null;
  status: string; // UPLOADED | CLASSIFYING | EXTRACTING | EXTRACTED | FAILED | PARSE_FAILED
  uploaded_at: string;
  content_hash: string | null;
  storage_key: string | null;
  size_bytes: number | null;
  page_count: number | null;
  parser: string | null;
  /** Typed failure kind for FAILED rows (billing | auth | rate_limit | parse | empty_envelope | other). */
  error_kind: string | null;
  /** Friendly explanation the UI surfaces for FAILED docs. */
  error_message: string | null;
  /** FON-22 — true on the single financial statement the model grounds
   *  Year-1 on: the chosen statement of the Year-1 basis period in the
   *  worker loader's own per-period choice (``statement_roles``). Derived
   *  server-side on every list; the DataRoom badges it "Primary source". */
  primary_financial_source?: boolean;
  /** FON-22 — this document's part in that same choice (P&L-family docs with
   *  an extraction): ``year_one_primary`` | ``period_primary`` (the chosen
   *  statement of another period) | ``supplemental`` (another statement of a
   *  period, never blended in) | ``not_a_statement``. Absent / null on other
   *  documents, older workers, or when the worker could not read the rows. */
  statement_role?: StatementRole | null;
  /** The worker loader's exact-period identity — opaque; two documents share
   *  it only when the model treats them as one period. */
  statement_period?: string | null;
  /** That period in words ("FY2024"). */
  statement_period_words?: string | null;
  /** 0 = the period's chosen statement, then its siblings in fill order. */
  statement_period_rank?: number | null;
  /** The chosen statement of this document's period. */
  period_primary_document_id?: string | null;
  /** USALI compliance score (0-100). NULL → inconclusive (< 5 applicable
   *  rules) or "no P&L data on this doc" — UI surfaces them differently. */
  usali_score?: number | null;
  /** Either the full ``USALIScore`` shape (``{inconclusive, applicable_count,
   *  passed_count, deviations}``) or just the flat deviation list. The badge
   *  + accordion normalize both. */
  usali_deviations?: WorkerUsaliPayload | WorkerUsaliDeviation[] | null;
  /** FON-77 — post-extraction checks that FAILED on this document:
   *  ``verification_report`` | ``critic_report`` | ``usali_score`` |
   *  ``report_as_of``. Listed only when the check raised; a check that found
   *  nothing, one that has not run yet, and every document processed before
   *  the worker kept this record are all absent / empty (lib/missingPasses). */
  failed_passes?: string[] | null;
  /** Guided-onboarding wizard signals (ROADMAP #1).
   *  - ``user_provided_doc_type`` — analyst's tag at upload time (T12, PNL_MONTHLY, …).
   *  - ``fiscal_year`` — optional year the file represents (2025, 2024, …).
   *  - ``misclassified`` — true when the Router disagrees with the user tag. The
   *    DataRoomTab surfaces a MisclassificationBanner with "Use Fondok's
   *    classification" / "Keep mine" choices.
   *  - ``ai_proposed_doc_type`` — Sam QA Bug #2 v2 (June 2026): the Router's
   *    proposal at extraction time, kept SEPARATE from ``doc_type`` (which
   *    stays equal to the analyst tag when ``misclassified=true``). The banner
   *    reads this column for ``aiLabel`` — without it both sides resolved from
   *    ``doc_type`` and rendered "T-12 vs T-12". NULL on non-misclassified
   *    rows and on pre-v2 legacy data (a one-time migration clears stale
   *    ``misclassified=true`` flags so the banner stays hidden until a
   *    re-extraction populates the v2 columns).
   *  - ``year_mismatch`` — Wave 1 #4: true when the Extractor's
   *    ``period_ending`` year disagrees with the analyst's ``fiscal_year``.
   *    The Data Room surfaces a sibling YearMismatchBanner with the same
   *    "Use Fondok's year" / "Keep mine" UX.
   *  - ``extracted_period_year`` — Fondok's read of the period_ending year
   *    so the banner can render both values without a second fetch. */
  user_provided_doc_type?: string | null;
  fiscal_year?: number | null;
  misclassified?: boolean;
  ai_proposed_doc_type?: string | null;
  year_mismatch?: boolean;
  extracted_period_year?: number | null;
  /** FON-41 / R-036 — subcategory inside ``doc_type``. Only CAPEX carries
   *  one — its lane: ``pip`` (PIP / renovation budget — feeds the model),
   *  ``historic`` or ``future`` (both reference only). ``null`` / absent =
   *  not stated (pre-FON-41 uploads, legacy bulk drop, or a worker whose
   *  schema lacks the column) — classifier-assigned, so the loader treats it
   *  like ``pip`` and the Data Room files it under PIP / Renovation Budget. */
  doc_subtype?: DocSubtype | null;
}

// FON-41 / R-036 — CAPEX subcategory helpers live in ./docSubtype (kept out
// of this module so tests that mock '@/lib/api' still get the real grouping).
export {
  DOC_SUBTYPES_BY_DOC_TYPE,
  WIZARD_CATEGORY_DOC_SUBTYPE,
  effectiveDocSubtype,
  wizardDocSubtype,
} from './docSubtype';
export type { DocSubtype } from './docSubtype';
export type { DraftWizardPayload } from './wizardDraft';

/** Wizard-step file payload — what the new-project guided onboarding hands to
 *  ``api.documents.upload``. The category drives the right-rail checklist; the
 *  worker only reads ``user_doc_type`` + ``fiscal_year``. */
/**
 * Wave 1 expansion (June 2026) — 11 wizard sub-stages, one per IC-grade
 * doc category. The wizard collapses the legacy four-bucket pattern
 * (`om | financials | str | other`) into the 11 below; the worker reads
 * ``user_doc_type`` directly, so the category id is purely a UI grouping
 * and the worker treats every entry the same. ``surveys`` is the only
 * category marked "recommended" rather than "required for IC" — it is
 * left out of the readiness percentage, but its status colour matches
 * every other slot (R-031).
 */
export type WizardCategory =
  | 'om'
  // 'financials' is the merged wizard staging bucket (FON-34); 't12' and
  // 'historical_pnl' remain as the worker's separate COVERAGE ids that the
  // readiness scorecard still reads (and collapses for display).
  | 'financials'
  | 't12'
  | 'historical_pnl'
  | 'str'
  // FON-41 decision 5 — wizard-only display slots over existing doc types:
  // 'comp_set' uploads as STR_TREND; the three CapEx slots all upload as
  // CAPEX and differ only by doc_subtype (FON-41 / R-036 + the PIP lane):
  // 'pip_capex' → 'pip' (feeds the model), 'capex' → 'historic',
  // 'future_capex' → 'future' (both reference only).
  | 'comp_set'
  | 'insurance'
  | 'property_tax'
  | 'room_mix'
  | 'capex'
  | 'future_capex'
  | 'pip_capex'
  | 'property_info'
  | 'leases'
  | 'surveys'
  // R-026 — the "Drop everything here" zone. Not a slot: files staged here
  // go up with NO user tag (``user_doc_types[i] = ''``) and the Router
  // assigns the category; the Data Room then lists each one under the
  // category it landed in, flagged "Classified automatically — confirm".
  | 'auto';

export type WizardUserDocType =
  | 'OM'
  | 'T12'
  | 'PNL'
  | 'PNL_MONTHLY'
  | 'PNL_YTD'
  | 'PNL_BENCHMARK'
  | 'STR_TREND'
  | 'STR'
  | 'INSURANCE'
  | 'PROPERTY_TAX'
  | 'ROOM_MIX'
  | 'CAPEX'
  | 'PROPERTY_INFO'
  | 'LEASES'
  | 'SURVEYS';

export interface WizardFile {
  file: File;
  category: WizardCategory;
  /** Analyst's pre-categorization. ``null`` when the analyst picked
   *  "Not sure" — the worker falls back to filename + Router. */
  user_doc_type?: WizardUserDocType | null;
  /** Fiscal year for financials. Optional even for the financials category
   *  (year prompt is OPTIONAL per locked Wave 1 product decision). */
  fiscal_year?: number | null;
  /** FON-41 — explicit subtype; when absent the slot's default
   *  (``WIZARD_CATEGORY_DOC_SUBTYPE``) applies. */
  doc_subtype?: DocSubtype | null;
}

// ─── USALI compliance ─────────────────────────────────────────────────
// Mirrors ``services.usali_scorer.USALIDeviation`` + ``USALIScore`` JSON.

export type UsaliSeverity = 'CRITICAL' | 'WARN' | 'INFO';

export interface WorkerUsaliDeviation {
  rule_id: string;
  rule_name: string;
  severity: UsaliSeverity;
  message: string;
  actual_value: number | null;
  threshold_min: number | null;
  threshold_max: number | null;
  requires_market_context?: boolean;
}

export interface WorkerUsaliPayload {
  inconclusive?: boolean;
  applicable_count?: number;
  passed_count?: number;
  deviations?: WorkerUsaliDeviation[];
}

export interface ExtractionField {
  field_name: string;
  value: unknown | null;
  unit: string | null;
  source_page: number | null;
  confidence: number | null;
  raw_text: string | null;
  /** FON-23: "accepted" / "edited" once an analyst has reviewed the field. */
  reviewed?: string | null;
  /** FON-74 — the analyst's justification when `reviewed === 'edited'`. */
  review_note?: string | null;
  /** One-sentence provenance / review note the worker attached (Summary
   *  reconciler, plausibility critic, trailing-twelve pass, or the W5
   *  display-string repair's "Needs review: …"). Rendered verbatim. */
  note?: string | null;
}

export interface ExtractionConfidenceReport {
  overall: number;
  by_field: Record<string, number>;
  low_confidence_fields: string[];
  requires_human_review: boolean;
  /** Template-extractor name when a deterministic template handled the file
   *  (e.g. ``str_trend``); absent on LLM extractions. */
  template?: string | null;
  /** Template extractor's coverage note. The STR template leads with
   *  ``variant=<monthly_star_xlsx|weekly_star_xlsx|daily_star_xlsx|
   *  custom_trend_xls>;`` — the Data Room reads it for the detected STR
   *  report type (R-034). */
  coverage_note?: string | null;
}

export interface ExtractionResult {
  document_id: string;
  status: string;
  fields: ExtractionField[];
  confidence_report: ExtractionConfidenceReport | null;
  agent_version: string | null;
  created_at: string | null;
  /** Per-page text from the parser cache, keyed by page number string. */
  parsed_pages?: Record<string, string>;
  page_count?: number | null;
}

export interface ExtractionStartResponse {
  document_id: string;
  job_id: string;
  status: string;
}

// ─── Engines ────────────────────────────────────────────────────────
// Mirrors apps/worker/app/api/model.py engines_router responses.

export type EngineName =
  | 'revenue'
  | 'fb'
  | 'expense'
  | 'capital'
  | 'debt'
  | 'returns'
  | 'sensitivity'
  | 'partnership'
  // Move 2 — the composed cash-flow statement view (levered/unlevered +
  // distributions), reconciled server-side to the returns engine.
  | 'cash_flow';

/** `not_applicable` (Wave 3, B5): the engine does not apply to the deal as
 *  configured (Partnership without complete partnership terms). Not a
 *  failure — never in `failures`; the row carries `not_applicable`. */
export type EngineStatus = 'queued' | 'running' | 'complete' | 'failed' | 'not_applicable';

/** An engine row that will not change any more: done, failed, or not
 *  applicable to the deal. Run polling stops once every row is terminal. */
export function isTerminalEngineStatus(status: string | null | undefined): boolean {
  return status === 'complete' || status === 'failed' || status === 'not_applicable';
}

/** Why an engine row is `not_applicable` (worker `EngineNotApplicable`).
 *  `reason` is `not_applicable` (the deal carries none of the terms) or
 *  `awaiting_analyst` (some are entered; `incomplete` names each half-entered
 *  item, e.g. "Tier 3 has a GP promote but no hurdle"). `message` is the
 *  sentence the UI prints verbatim. */
export interface EngineNotApplicable {
  engine: string;
  reason: string;
  message: string;
  missing: string[];
  incomplete: string[];
  /** Set only when the stored GP / LP ownership is what blocks the engine
   *  (the pair does not add up to 100%, or a share is outside 0% to 100%):
   *  the two shares exactly as the deal stores them, `null` when not stored. */
  ownership?: { gp: number | null; lp: number | null } | null;
}

// ─────────────────── Cash Flow Statement (Move 2) ───────────────────
//
// Mirrors fondok_schemas.underwriting.CashFlowStatementOutput /
// CashFlowStatementLine + apps/worker/app/engines/cash_flow.py. This is a
// COMPOSED VIEW over the canonical engine outputs — the worker assembles the
// line-itemized levered/unlevered statement and distribution waterfall and
// reconciles every bottom line to the returns engine to the cent. The Cash
// Flow tab reads this straight from the ``cash_flow`` engine output rather
// than re-deriving it in the browser.

/** ``linked`` = a value pulled straight from another engine; ``calc`` = a
 *  bottom line this view composes by summing its component rows. */
export type CashFlowLineKind = 'linked' | 'calc';

/** One row of the statement. ``values`` is indexed by period: index 0 = at
 *  close (Year 0), indices 1..N = operating years 1..N. ``null`` marks a
 *  period the row doesn't touch (rendered as an em-dash). */
export interface CashFlowStatementLine {
  label: string;
  values: (number | null)[];
  kind: CashFlowLineKind;
  note?: string | null;
}

/** GET engine output for ``cash_flow``. ``unlevered`` / ``levered`` line
 *  values are indexed 0..hold (index 0 = close); ``distributions`` values are
 *  indexed by operating period (year 1..hold). ``unlevered_cash_flow`` /
 *  ``levered_cash_flow`` are the canonical returns arrays. ``provenance`` is
 *  keyed by dotted row path (e.g. "levered.net_cash_flow_to_equity"); each
 *  trace carries a ``state`` emitted from the row's linked/calc kind. */
export interface CashFlowStatementOutput {
  deal_id: string;
  hold_years: number;
  unlevered: CashFlowStatementLine[];
  levered: CashFlowStatementLine[];
  distributions: CashFlowStatementLine[];
  /** B5 — the worker's own sentence for why ``distributions`` is empty: the
   *  partnership engine reported ``not_applicable`` (the deal carries no
   *  complete set of partnership terms), so the statement ran without LP /
   *  GP / Total Distribution lines. ``null`` when they were emitted; absent
   *  on a run from before the field existed. */
  distributions_unavailable?: string | null;
  unlevered_cash_flow: number[];
  levered_cash_flow: number[];
  provenance: Record<string, ValueTrace>;
}

// ─────────────────────── revenue segmentation (Wave 2 P2.1) ───────────
//
// Mirrors fondok_schemas.underwriting.RevenueSegment / SegmentYear.
// Empty `segment_breakdown` arrays mean the deal is on the legacy
// single-line revenue path and the PLTab hides the segmentation
// sub-section. When populated, the engine ran the 5-segment model
// and `rooms_revenue` is NET of channel cost.

export type RevenueSegmentName =
  | 'transient_bar'
  | 'transient_ota'
  | 'corporate'
  | 'group'
  | 'contract';

export interface RevenueSegmentInput {
  name: RevenueSegmentName;
  mix_pct: number;
  adr: number;
  channel_cost_pct: number;
  adr_growth: number | null;
}

export interface SegmentYearOutput {
  name: RevenueSegmentName;
  mix_pct: number;
  occupied_rooms: number;
  /** Post-growth, post-Y1-displacement effective ADR for this year. */
  adr: number;
  channel_cost_pct: number;
  gross_revenue: number;
  net_revenue: number;
}

export interface EngineOutputResponse {
  deal_id: string;
  engine: EngineName;
  status: EngineStatus;
  /** One-line headline (e.g. "IRR 23.0% · Multiple 2.37x"). */
  summary: string;
  outputs: Record<string, unknown> | null;
  inputs: Record<string, unknown> | null;
  error: string | null;
  /** The typed reason a `failed` row has no outputs (worker `EngineFailure`);
   *  null on complete rows and on failed rows written before the column. */
  failure?: EngineFailure | null;
  /** Set only on a `not_applicable` row; absent on older workers. */
  not_applicable?: EngineNotApplicable | null;
  runtime_ms: number | null;
  started_at: string | null;
  completed_at: string | null;
  run_id: string | null;
}

/**
 * FON-75 — this snapshot predates part of the model that produced it.
 *
 * `missing_blocks` maps an engine name to the dotted paths of output fields
 * the engine now publishes but this persisted run does not carry. A field the
 * run carries with value `null` is never listed: the engine ran with it and
 * honestly resolved no value, which is a refusal rather than staleness.
 * Derived at read time by the worker (app/services/run_freshness.py).
 */
export interface StaleRun {
  reason: 'stale_run';
  missing_blocks: Record<string, string[]>;
}

/**
 * One engine the run could not complete, as the worker reports it on the run
 * and engine-outputs payloads (go-live Wave 0, D4). `reason` is a stable
 * machine code (e.g. `missing_input`, `validation_error`, `upstream_failed`);
 * `message` is the sentence the analyst reads. The tabs that read this
 * engine's figures render a banner naming the engine and reason instead of a
 * blank or a zero.
 */
export interface EngineFailure {
  engine: EngineName | string;
  reason: string;
  message: string;
  /** On `missing_identity_inputs`: the deal inputs the engine needs and the
   *  deal does not carry (`keys` / `purchase_price`). */
  missing?: string[];
  /** On `load_error` / `engine_error`: the exception class name. */
  exception_type?: string | null;
}

/** Wave 5 — the worker's gate for IC Ready / IC Approved / IC Not Approved:
 *  the latest canonical run finished with no base engine failed. */
export interface IcStatusGate {
  ok: boolean;
  /** `no_run` | `in_flight` | `failed_engines` | `nothing_computed`. */
  reason: string | null;
  failed_engines: string[];
}

export interface EngineOutputsResponse {
  deal_id: string;
  engines: Record<EngineName, EngineOutputResponse>;
  /** Wave 5 — the IC-status run gate, computed by the worker (absent on an
   *  older worker: the web then treats the gate as closed). */
  ic_status_gate?: IcStatusGate | null;
  /** Null (or absent, on an older worker) whenever the run is current. */
  stale_run?: StaleRun | null;
  /** Engines that did not complete on this run; empty / absent when all did. */
  failures?: EngineFailure[] | null;
}

export interface EngineRunKickoffResponse {
  deal_id: string;
  run_id: string;
  started_at: string;
  engines: { name: EngineName; status: EngineStatus }[];
}

export interface EngineRunStatusResponse {
  deal_id: string;
  run_id: string;
  engines: EngineOutputResponse[];
  /** Engines that did not complete on this run; empty / absent when all did. */
  failures?: EngineFailure[] | null;
}

// ── Regression baselines: run list + run compare (2026-10-16) ─────────
export interface EngineRunSummary {
  run_id: string;
  started_at: string | null;
  completed_at: string | null;
  engines: string[];
  status: 'complete' | 'partial' | 'failed' | 'running';
  is_full_chain: boolean;
  is_canonical: boolean;
  scenario: { id: string; name: string; is_base: boolean } | null;
}

export interface EngineRunListResponse {
  deal_id: string;
  canonical_run_id: string | null;
  baseline_before: string | null;
  baseline_run_id: string | null;
  runs: EngineRunSummary[];
}

export interface RunCompareProvenance {
  state?: string | null;
  source?: unknown;
  formula?: string | null;
  note?: string | null;
  reason?: string | null;
  assumption_key?: string | null;
  inputs?: { name: string | null; value: unknown; source: unknown; assumption_key: string | null }[];
}

export type RunCompareUnit = 'usd' | 'pct' | 'x' | 'year' | 'text';

export interface RunCompareField {
  key: string;
  engine: string;
  group: string;
  label: string;
  unit: RunCompareUnit | string;
  status: 'changed' | 'added' | 'removed' | 'unchanged';
  base_value: number | string | null;
  head_value: number | string | null;
  delta_abs: number | null;
  delta_pct: number | null;
  delta_reason: string | null;
  base_provenance: RunCompareProvenance | null;
  head_provenance: RunCompareProvenance | null;
}

export interface RunCompareSide {
  run_id: string;
  started_at: string | null;
  completed_at: string | null;
  engines: Record<string, string>;
  /** Plan §6 — the topline method the run's revenue engine used (1 = before
   *  topline v2); null with no revenue output; absent on an older worker. */
  topline_methodology_version?: number | null;
  /** FON-116 staged rollout — `growth_only` / `benchmark`; null before the field. */
  topline_mode?: 'growth_only' | 'benchmark' | null;
}

export interface RunCompareResponse {
  deal_id: string;
  base: RunCompareSide;
  head: RunCompareSide;
  include_unchanged: boolean;
  fields_compared: number;
  fields_changed: number;
  tolerance: { rel: number; abs: number };
  /** Plan §6 — the two runs used different topline methods. */
  topline_methodology_changed?: boolean;
  fields: RunCompareField[];
}

// ── Transaction timeline (FON-71) ───────────────────────────────────
export interface TimelineEvent {
  event: string;
  start: string | null;          // ISO date, null until close date is set
  duration_months: number | null;
  finish: string | null;
  /** Mirrors ``apps/worker/app/engines/timeline.py::TimelineEvent.basis``.
   *  FON-44 §2 added ``linked``: the milestone CONSUMES an editable Investment
   *  assumption (Hotel Purchase is the Acquisition Date itself) rather than
   *  being computed from one. */
  basis: 'derived' | 'linked' | 'assumption' | 'pending';
}

export interface TimelineResponse {
  deal_id: string;
  close_date: string | null;
  exit_date: string | null;
  stabilization_date: string | null;  // FTM (forward-twelve-month) date
  events: TimelineEvent[];
}

// ─────────────────────────── scenarios (Wave 3 W3.2) ────────────────
//
// Mirrors apps/worker/app/api/scenarios.py. A scenario is a named
// what-if layer of overrides on top of the deal's persisted
// ``field_overrides`` — engines run with the scenario applied without
// disturbing the base deal.

export interface ScenarioOverride {
  field_path: string;
  value: unknown;
  source?: string;
}

export interface ScenarioRecord {
  id: string;
  deal_id: string;
  tenant_id: string;
  name: string;
  description: string | null;
  is_base: boolean;
  /** Durable membership of the IC-memo scenario comparison set. */
  in_memo: boolean;
  overrides: ScenarioOverride[];
  last_run_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface CreateScenarioBody {
  name: string;
  description?: string | null;
  overrides: ScenarioOverride[];
}

export interface UpdateScenarioBody {
  name?: string;
  description?: string | null;
  overrides?: ScenarioOverride[];
  in_memo?: boolean;
}

export interface ScenarioRunResponse {
  scenario_id: string;
  deal_id: string;
  run_id: string;
  started_at: string;
  engines: Record<string, EngineOutputResponse>;
}

export interface ScenarioCompareCell {
  scenario_id: string;
  scenario_name: string;
  is_base: boolean;
  last_run_id: string | null;
  /** FON-69 — when this column's run started, and whether it predates the
   *  deal's current Base run (a saved scenario computed against an older
   *  Base). Absent on a worker build that predates it. */
  run_started_at?: string | null;
  stale?: boolean;
  engines: Record<string, EngineOutputResponse>;
}

export interface ScenarioCompareResponse {
  deal_id: string;
  base_scenario_id: string | null;
  /** FON-69 — the current Base run every column is dated against. */
  base_run_id?: string | null;
  base_run_started_at?: string | null;
  scenarios: ScenarioCompareCell[];
}

// ─────────────────────────── audit feed (Wave 4 W4.3) ───────────────
//
// Mirrors apps/worker/app/api/audit.py. One row = one append-only event
// in the audit log. The per-deal Activity Feed surfaces the deal-scoped
// slice; the Compliance Explorer surfaces the tenant-wide search.

export type AuditSeverity = 'info' | 'warning' | 'critical';

export interface AuditEntry {
  id: string;
  tenant_id: string;
  deal_id: string | null;
  actor_id: string | null;
  actor_email: string | null;
  actor_ip: string | null;
  user_agent: string | null;
  action: string;
  resource_type: string;
  resource_id: string | null;
  severity: AuditSeverity;
  diff_summary: string | null;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
  tags: string[] | null;
  payload: Record<string, unknown> | null;
  input_hash: string | null;
  output_hash: string | null;
  created_at: string;
}

export interface DealAuditResponse {
  deal_id: string;
  limit: number;
  offset: number;
  total: number;
  entries: AuditEntry[];
}

export interface ExplorerResponse {
  limit: number;
  offset: number;
  total: number;
  entries: AuditEntry[];
}

export interface DealAuditQuery {
  action?: string;
  entity_type?: string;
  severity?: AuditSeverity;
  since?: string;
  until?: string;
  limit?: number;
  offset?: number;
}

export interface ExplorerQuery {
  q?: string;
  actor?: string;
  entity_type?: string;
  severity?: AuditSeverity;
  since?: string;
  until?: string;
  limit?: number;
  offset?: number;
}

// ─── Portfolio Library — Wave 4 W4.1 ────────────────────────────────
// Mirrors apps/worker/app/api/portfolio_library.py PortfolioLibraryEntryRecord.

export interface PortfolioLibraryEntry {
  id: string;
  tenant_id: string;
  name: string;
  description: string | null;
  vintage_year: number;
  asset_count: number;
  total_rooms_modeled: number;
  chain_scales_covered: string[];
  msa_coverage: string[] | null;
  expense_ratios: Record<string, number>;
  revenue_mix: Record<string, number> | null;
  source_document_id: string | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface CreatePortfolioLibraryEntryBody {
  name: string;
  description?: string | null;
  vintage_year: number;
  asset_count: number;
  total_rooms_modeled: number;
  chain_scales_covered: string[];
  msa_coverage?: string[] | null;
  expense_ratios: Record<string, number>;
  revenue_mix?: Record<string, number> | null;
  source_document_id?: string | null;
}

export interface UpdatePortfolioLibraryEntryBody {
  name?: string;
  description?: string | null;
  vintage_year?: number;
  asset_count?: number;
  total_rooms_modeled?: number;
  chain_scales_covered?: string[];
  msa_coverage?: string[] | null;
  expense_ratios?: Record<string, number>;
  revenue_mix?: Record<string, number> | null;
  is_active?: boolean;
}

export interface PortfolioLibraryListQuery {
  is_active?: boolean;
  chain_scale?: string;
}

// ─────────────────────────── core fetcher ───────────────────────────

interface RequestOpts {
  formData?: FormData;
  signal?: AbortSignal;
  /** Override the per-method default timeout (ms). Pass 0 to disable
   *  the client-side timeout entirely — only do this for explicitly
   *  long-running streams (none today). */
  timeoutMs?: number;
}

/** ``GET /deals/{deal}/documents/{doc}/download-url`` — a short-lived link a
 *  browser tab can open with no session (FON-41 / R-040). ``url`` is absolute
 *  for ``s3_presigned`` and root-relative for ``signed_path``. ``filename`` +
 *  ``content_type`` are echoed so callers can decide whether a ``#page=N``
 *  PDF fragment applies without guessing from the id. */
export interface DocumentDownloadUrl {
  url: string;
  /** Seconds the link stays valid (300 today). */
  expires_in: number;
  kind: 's3_presigned' | 'signed_path';
  filename: string;
  content_type: string;
}

export class WorkerError extends Error {
  status: number;
  body: string;
  constructor(message: string, status: number, body: string) {
    super(message);
    this.name = 'WorkerError';
    this.status = status;
    this.body = body;
  }
}

/**
 * The plain sentence an analyst reads when a request to Fondok's service
 * fails. ``WorkerError.message`` is the request line ("GET /audit → 500") and
 * ``WorkerError.body`` is the raw response text — neither belongs in a toast
 * or an error card. This maps the failure to copy a client can act on; the
 * raw line stays available for a collapsed "Technical detail" disclosure via
 * ``technicalDetail()``.
 */
export function userMessage(err: unknown): string {
  const e = err as { name?: string; status?: unknown; message?: string } | null | undefined;
  if (!e) return 'Something failed on our side and has been reported.';
  if (e.name === 'TimeoutError') return "Fondok's service didn't respond. Try again.";
  if (err instanceof WorkerError || e.name === 'WorkerError') {
    const status = typeof e.status === 'number' ? e.status : 0;
    const body = err instanceof WorkerError ? err.body : '';
    if (status === 0) return "Fondok's service didn't respond. Try again.";
    if (status === 401 || status === 403) return "You don't have access to this deal.";
    if (status === 404) return 'This record was deleted or moved.';
    if (status === 409) return workerDetail(body) ?? 'Someone else changed this — refresh and try again.';
    if (status === 422) return workerDetail(body) ?? 'The change was not accepted. Check the values and try again.';
    if (status >= 500) return 'Something failed on our side and has been reported.';
    return workerDetail(body) ?? 'The request could not be completed. Try again.';
  }
  if (err instanceof TypeError && /fetch|network/i.test(String(e.message))) {
    return "Fondok's service didn't respond. Try again.";
  }
  return 'Something failed on our side and has been reported.';
}

/**
 * The worker's own ``detail`` sentence, when a response body carries one —
 * a string, or ``{code, message}`` — with any trailing parenthetical
 * diagnostics stripped. ``null`` when the body is not a worker detail.
 */
export function workerDetail(body: string | null | undefined): string | null {
  if (!body) return null;
  try {
    const parsed = JSON.parse(body) as { detail?: unknown };
    const d = parsed?.detail;
    let text: string | null = null;
    if (typeof d === 'string') text = d;
    else if (d && typeof d === 'object' && typeof (d as { message?: unknown }).message === 'string') {
      text = (d as { message: string }).message;
    }
    if (!text) return null;
    // "… (deal 3f2a… not found; traceback …)" → "…"
    text = text.replace(/\s*\([^()]*(?:traceback|uuid|id=|[0-9a-f]{8}-[0-9a-f]{4})[^()]*\)\s*$/i, '').trim();
    return text || null;
  } catch {
    return null;
  }
}

/**
 * The worker's machine-readable refusal code (``detail.code`` — e.g.
 * ``deal_is_draft``, ``deal_not_draft``, ``documents_in_flight``), or null
 * when the error carries none. Branch on this, never on the sentence.
 */
export function workerErrorCode(err: unknown): string | null {
  const name = (err as { name?: string } | null)?.name;
  if (!(err instanceof WorkerError) && name !== 'WorkerError') return null;
  try {
    const parsed = JSON.parse((err as WorkerError).body) as { detail?: { code?: unknown } };
    const code = parsed?.detail?.code;
    return typeof code === 'string' && code ? code : null;
  } catch {
    return null;
  }
}

/**
 * What a save / action toast says when the worker refused it: the worker's
 * ``detail`` sentence when it sent one, else a plain fallback. Never the raw
 * JSON body and never the request line.
 */
export function workerErrorMessage(
  err: unknown,
  fallback = 'The change could not be saved. Try again.',
): string {
  const name = (err as { name?: string } | null)?.name;
  if (err instanceof WorkerError || name === 'WorkerError') {
    return workerDetail((err as WorkerError).body) ?? userMessage(err);
  }
  if (name === 'TimeoutError') return userMessage(err);
  return fallback;
}

/**
 * The raw request line + body for a collapsed "Technical detail" disclosure.
 * ``null`` when the error carries nothing beyond its plain message.
 */
export function technicalDetail(err: unknown): string | null {
  const name = (err as { name?: string } | null)?.name;
  if (err instanceof WorkerError || name === 'WorkerError') {
    const w = err as WorkerError;
    return `${w.message}${w.body ? `\n${w.body}` : ''}`;
  }
  if (err instanceof Error) return err.message || null;
  return null;
}

/** Thrown when the request exceeds the configured client-side timeout.
 *
 *  Wave 4 reliability fix (Bug #3): the worker can hang under
 *  extraction load (Bug #2 root cause), and an un-timed fetch leaves
 *  the UI stuck on a skeleton forever. ``TimeoutError`` lets hooks /
 *  pages render a "worker is busy" affordance instead of swallowing
 *  the failure.
 *
 *  ``name === 'TimeoutError'`` is the contract — callers should check
 *  the name string and not ``instanceof`` (the constructor isn't
 *  re-exported on every codepath, and Next's RSC boundary can break
 *  prototype identity).
 */
export class TimeoutError extends Error {
  timeoutMs: number;
  method: string;
  path: string;
  constructor(message: string, method: string, path: string, timeoutMs: number) {
    super(message);
    this.name = 'TimeoutError';
    this.method = method;
    this.path = path;
    this.timeoutMs = timeoutMs;
  }
}

// Per-method client-side timeout defaults (ms). Reads small enough
// that an analyst notices a stuck worker before they switch tabs;
// writes/uploads get more headroom because file uploads + extraction
// kickoff legitimately take longer.
const DEFAULT_TIMEOUT_GET_MS = 20_000;
const DEFAULT_TIMEOUT_WRITE_MS = 60_000;
// File uploads need much more headroom than other writes — the body
// transmission itself takes real time on residential/office upload
// speeds. Sam QA 2026-06-30: the 19.7 MB OM uploads in 2.2s on a
// fast pipe but would silently abort at 60s on a 2-Mbps connection
// (~80s transmission). 5 min covers a 50 MB upload on a 1.5 Mbps
// link with headroom, while still failing fast enough that a
// genuinely stuck server doesn't make the analyst wait forever.
const DEFAULT_TIMEOUT_UPLOAD_MS = 300_000;

function _defaultTimeoutFor(method: string, hasFormData: boolean): number {
  if (hasFormData) return DEFAULT_TIMEOUT_UPLOAD_MS;
  return method === 'GET' ? DEFAULT_TIMEOUT_GET_MS : DEFAULT_TIMEOUT_WRITE_MS;
}

/**
 * Combine an optional caller signal with the timeout signal so either
 * abort path triggers ``fetch``'s cancellation. Prefers the native
 * ``AbortSignal.any`` (Node 20+ / modern browsers) and falls back to a
 * manual fan-in for older runtimes.
 */
function _combineSignals(
  caller: AbortSignal | undefined,
  timeoutSignal: AbortSignal,
): AbortSignal {
  if (!caller) return timeoutSignal;
  // Modern path — keeps reason propagation correct on either side.
  const anyFn = (
    AbortSignal as unknown as { any?: (sigs: AbortSignal[]) => AbortSignal }
  ).any;
  if (typeof anyFn === 'function') {
    return anyFn.call(AbortSignal, [caller, timeoutSignal]);
  }
  const ctrl = new AbortController();
  const onAbort = (reason: unknown) => {
    if (!ctrl.signal.aborted) ctrl.abort(reason);
  };
  if (caller.aborted) onAbort(caller.reason);
  else caller.addEventListener('abort', () => onAbort(caller.reason), { once: true });
  if (timeoutSignal.aborted) onAbort(timeoutSignal.reason);
  else
    timeoutSignal.addEventListener(
      'abort',
      () => onAbort(timeoutSignal.reason),
      { once: true },
    );
  return ctrl.signal;
}

async function request<T>(
  method: string,
  path: string,
  body?: unknown,
  opts?: RequestOpts,
): Promise<T> {
  if (!BASE) {
    throw new WorkerError(
      'NEXT_PUBLIC_WORKER_URL is not configured',
      0,
      'worker not connected',
    );
  }
  const url = `${BASE}${path}`;
  const headers: Record<string, string> = {};
  // Wave 5 RBAC: attach Clerk session JWT when configured. Backend
  // contract is ``Authorization: Bearer <clerk_session_jwt>`` on every
  // worker request; the backend also continues to accept the legacy
  // ``X-Tenant-Id`` header for backwards compat. Attached BEFORE the
  // org-id lookup so both headers travel together when Clerk is
  // active. Returns null in demo mode (no Clerk) — the worker's
  // header-trust fallback keeps the demo flow working.
  // Do not race the token bridge: the worker refuses tenant-scoped requests
  // without a verified JWT (2026-10-06), so a request fired before the bridge
  // installs the getter must wait for it (bounded) rather than go out
  // tokenless and 401. No-op in demo mode and once the getter exists.
  await waitForClerkTokenFn();
  const token = await getClerkSessionToken();
  if (token) headers['Authorization'] = `Bearer ${token}`;
  // Multi-tenant header: when an active Clerk org is set, scope every
  // request to it. Worker falls back to DEFAULT_TENANT_ID when absent.
  const orgId = getCurrentOrgId();
  if (orgId) headers['X-Tenant-Id'] = orgId;
  // Fondok staff support access: served as the firm, read-only (lib/supportAccess.ts).
  Object.assign(headers, supportHeaderFor(path));

  // ─── Client-side timeout (Wave 4 reliability fix — Bug #3) ───────
  // Every fetch is wrapped in an AbortController that fires after the
  // per-method default (overridable via ``opts.timeoutMs``). If the
  // caller also passed a signal (e.g. ``useDeal`` unmount cleanup),
  // we combine both so either abort path cancels the fetch.
  const hasFormData = !!opts?.formData;
  const timeoutMs =
    opts?.timeoutMs ?? _defaultTimeoutFor(method, hasFormData);
  const timeoutCtrl = new AbortController();
  let timeoutFired = false;
  const timeoutHandle =
    timeoutMs > 0
      ? setTimeout(() => {
          timeoutFired = true;
          timeoutCtrl.abort(
            new TimeoutError(
              `Request timed out after ${timeoutMs}ms: ${method} ${path}`,
              method,
              path,
              timeoutMs,
            ),
          );
        }, timeoutMs)
      : null;
  const signal = _combineSignals(opts?.signal, timeoutCtrl.signal);

  const init: RequestInit = { method, headers, signal };
  if (opts?.formData) {
    init.body = opts.formData;
  } else if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  try {
    const res = await fetch(url, init);
    if (!res.ok) {
      const text = await res.text().catch(() => '');
      throw new WorkerError(
        `${method} ${path} → ${res.status}`,
        res.status,
        text,
      );
    }
    // Some 204s have no body
    if (res.status === 204) return undefined as T;
    return (await res.json()) as T;
  } catch (err) {
    // Distinguish our timeout from caller-driven aborts. ``fetch``
    // raises a ``DOMException`` of name ``AbortError`` on either, so
    // we use the captured flag to decide which one to surface.
    if (timeoutFired) {
      throw new TimeoutError(
        `Request timed out after ${timeoutMs}ms: ${method} ${path}`,
        method,
        path,
        timeoutMs,
      );
    }
    throw err;
  } finally {
    if (timeoutHandle !== null) clearTimeout(timeoutHandle);
  }
}

/**
 * Authenticated GET that returns the raw response body as a ``Blob`` — for
 * file downloads (Excel model / IC memo PDF / deck PPTX). Mirrors
 * ``request``'s auth headers (Bearer session JWT + ``X-Tenant-Id``) so a
 * live multi-tenant deal's export resolves the right tenant, then streams the
 * binary instead of parsing JSON. Exports render server-side (WeasyPrint /
 * python-pptx) so the default timeout is generous.
 */
async function requestBlob(
  path: string,
  opts?: { timeoutMs?: number },
): Promise<Blob> {
  if (!BASE) {
    throw new WorkerError(
      'NEXT_PUBLIC_WORKER_URL is not configured',
      0,
      'worker not connected',
    );
  }
  const url = `${BASE}${path}`;
  const headers: Record<string, string> = {};
  // Do not race the token bridge: the worker refuses tenant-scoped requests
  // without a verified JWT (2026-10-06), so a request fired before the bridge
  // installs the getter must wait for it (bounded) rather than go out
  // tokenless and 401. No-op in demo mode and once the getter exists.
  await waitForClerkTokenFn();
  const token = await getClerkSessionToken();
  if (token) headers['Authorization'] = `Bearer ${token}`;
  const orgId = getCurrentOrgId();
  if (orgId) headers['X-Tenant-Id'] = orgId;
  // Fondok staff support access: served as the firm, read-only (lib/supportAccess.ts).
  Object.assign(headers, supportHeaderFor(path));

  const timeoutMs = opts?.timeoutMs ?? 120_000;
  const ctrl = new AbortController();
  let timedOut = false;
  const handle =
    timeoutMs > 0
      ? setTimeout(() => {
          timedOut = true;
          ctrl.abort(
            new TimeoutError(
              `Request timed out after ${timeoutMs}ms: GET ${path}`,
              'GET',
              path,
              timeoutMs,
            ),
          );
        }, timeoutMs)
      : null;
  try {
    const res = await fetch(url, { method: 'GET', headers, signal: ctrl.signal });
    if (!res.ok) {
      const text = await res.text().catch(() => '');
      throw new WorkerError(`GET ${path} → ${res.status}`, res.status, text);
    }
    return await res.blob();
  } catch (err) {
    if (timedOut) {
      throw new TimeoutError(
        `Request timed out after ${timeoutMs}ms: GET ${path}`,
        'GET',
        path,
        timeoutMs,
      );
    }
    throw err;
  } finally {
    if (handle !== null) clearTimeout(handle);
  }
}

// ─────────────────────────── public api ───────────────────────────

// ────────────────────────────── admin cost ──────────────────────────────
// Response shape of GET /admin/cost — mirrors the FastAPI model on the
// worker (apps/worker/app/api/admin_cost.py). Kept narrow: only fields
// the dashboard renders.

export interface AdminCostWindow {
  calls: number;
  cost_usd: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_creation_tokens: number;
  cache_hit_rate: number;
}
export interface AdminCostByAgent {
  agent: string;
  calls: number;
  cost_usd: number;
  cache_hit_rate: number;
}
export interface AdminCostByModel {
  model: string;
  calls: number;
  cost_usd: number;
}
export interface AdminCostByDeal {
  deal_id: string;
  calls: number;
  cost_usd: number;
}
/** `GET /observability/cache-stats?n=N` — the caller's tenant only. */
export interface CacheStatsResponse {
  cache_hit_rate: number;
  samples: number;
  totals: {
    input_tokens: number;
    cache_read_tokens: number;
    cache_creation_tokens: number;
    output_tokens: number;
    estimated_cost_usd: number;
  };
}

/** One agent's row in `GET /observability/agent-costs`. */
export interface AgentCostEntry {
  agent_id?: string;
  agent_name?: string;
  model?: string;
  total_cost_usd?: number;
  input_tokens?: number;
  output_tokens?: number;
  cache_read_tokens?: number;
  ts?: string;
  [key: string]: unknown;
}

/** `GET /observability/agent-costs?days=N` — the caller's tenant only. */
export interface AgentCostsResponse {
  samples?: number;
  window?: string;
  total_cost_usd?: number;
  by_agent?: AgentCostEntry[];
}

/** FON-116 / FON-96 — per-tenant data policies (the CoStar licensing gate).
 *  ``allow`` = market defaults derived from a CoStar report may be offered to
 *  the workspace; ``withhold`` = they are refused with reason
 *  ``license_withheld`` until licensing is confirmed. A policy row, not a
 *  code fork — flipping a workspace is data. */
export type DataPolicyChoice = 'allow' | 'withhold';
export interface TenantDataPolicies {
  costar_derived_defaults: DataPolicyChoice;
}
/** One row of the FON-93 tenant registry (``GET /admin/tenants``). */
export interface RegisteredTenant {
  id: string;
  clerk_org_id: string;
  name: string;
  kind: 'internal' | 'external';
  status: 'active' | 'suspended' | 'pending_review';
  created_at: string | null;
  /** Absent on a worker that predates FON-116 — the Settings card hides itself. */
  data_policies?: TenantDataPolicies;
  /** Set when the stored policy row could not be read; the worker then reads
   *  every key as ``withhold`` (fail closed) and says why here. */
  data_policies_error?: string | null;
}
export interface AdminTenantsResponse {
  /** ``all`` for an internal tenant's admin, ``own`` for anyone else. */
  scope: 'all' | 'own';
  caller_tenant_id: string;
  tenants: RegisteredTenant[];
}
export interface TenantDataPoliciesResponse {
  tenant_id: string;
  data_policies: TenantDataPolicies;
}

// ─────────────────────────── platform overview ───────────────────────────
// GET /admin/platform?days=… (apps/worker/app/api/admin_platform.py) —
// every firm's usage, AI cost, failures and quality. Internal admins only.
export type PlatformDays = 7 | 30 | 90;
export interface SupportGrant {
  id: string;
  tenant_id: string;
  staff_user_id: string;
  reason: string;
  created_at: string | null;
  expires_at: string;
  ended_at: string | null;
  firm: string | null;
  reused?: boolean;
}
export type DailySeries = Record<string, number>;
export interface PlatformSignal {
  kind: 'bad' | 'good';
  area: 'access' | 'extraction' | 'model' | 'ai' | 'quality' | 'adoption' | 'collaboration';
  tenant_id: string;
  firm: string;
  text: string;
}
export interface PlatformFirm {
  tenant_id: string;
  clerk_org_id: string;
  name: string;
  kind: RegisteredTenant['kind'];
  status: RegisteredTenant['status'];
  created_at: string | null;
  attention: number;
  deals: {
    total: number;
    created: number;
    touched: number;
    by_status: { status: string; count: number }[];
    daily: DailySeries;
  };
  documents: {
    uploaded: number;
    extracted: number;
    failed: number;
    stuck: number;
    pages: number;
    failure_rate: number | null;
    by_type: { doc_type: string; count: number; failed: number }[];
  };
  ai: {
    calls: number;
    errors: number;
    error_rate: number | null;
    cost_usd: number;
    cost_per_deal_usd: number | null;
    deals_with_ai: number;
    cache_hit_rate: number | null;
    avg_latency_ms: number | null;
    tokens: { input: number; cache_read: number; cache_creation: number; output: number };
    by_agent: { agent: string; calls: number; errors: number; cost_usd: number }[];
    by_model: { model: string; calls: number; cost_usd: number }[];
    daily_cost_usd: DailySeries;
    daily_calls: DailySeries;
  };
  engines: {
    model_runs: number;
    outputs: number;
    failed: number;
    failure_rate: number | null;
    by_engine: { engine: string; runs: number; failed: number; avg_runtime_ms: number | null; last_failed_at: string | null }[];
  };
  activity: {
    events: number;
    active_people: number;
    last_activity_at: string | null;
    top_actions: { action: string; count: number }[];
    daily_events: DailySeries;
    daily_people: DailySeries;
    people: { actor_id: string; events: number; last_at: string | null }[];
  };
  collaboration: { memo_edits: number; comments_created: number; comments_open: number };
  quality: {
    verification_reports: number;
    avg_pass_rate: number | null;
    min_pass_rate: number | null;
    critic_findings: Record<string, number>;
  };
}
export interface PlatformOverview {
  generated_at: string;
  days: PlatformDays;
  since: string;
  totals: {
    firms: number;
    firms_active: number;
    firms_pending: number;
    deals_total: number;
    deals_created: number;
    documents_uploaded: number;
    documents_failed: number;
    documents_stuck: number;
    document_failure_rate: number | null;
    pages_processed: number;
    ai_calls: number;
    ai_errors: number;
    ai_error_rate: number | null;
    ai_cost_usd: number;
    model_runs: number;
    engine_failure_rate: number | null;
    active_people: number;
    events: number;
    memo_edits: number;
    comments_created: number;
  };
  daily: { cost_usd: DailySeries; events: DailySeries; deals_created: DailySeries };
  cost_by_model: { model: string; calls: number; cost_usd: number }[];
  cost_by_agent: { agent: string; calls: number; errors: number; cost_usd: number }[];
  signals: PlatformSignal[];
  firms: PlatformFirm[];
}

export interface AdminCostResponse {
  tenant_id: string;
  generated_at: string;
  windows: Record<'24h' | '7d' | '30d', AdminCostWindow>;
  by_agent: AdminCostByAgent[];
  by_model: AdminCostByModel[];
  by_deal: AdminCostByDeal[];
}

/** FON-59 — the document-extracted property name + where it came from. */
export interface PropertyNameOriginal {
  value: string;
  doc_name?: string | null;
  page?: number | null;
}

/**
 * GET /market/{deal_id}/overview. `property_name` resolves analyst override
 * (`field_overrides["property_overview.name"]`) > extracted (OM first) > null —
 * never the deal's project `name`. `property_name_original` keeps the extracted
 * value (+ source doc) while an override is active so it can be restored.
 * FON-59 fields are additive (older workers omit them).
 */
export interface MarketOverviewResult {
  deal_id?: string;
  market?: string | null;
  keys?: number | null;
  brand?: string | null;
  service?: string | null;
  property_name?: string | null;
  property_name_original?: PropertyNameOriginal | null;
  property_name_source?: 'analyst_override' | 'document' | null;
  year_built?: number | null;
  gba_sf?: number | null;
  labor_type?: string | null;
  /** FON-59 R-054 — the OM's own asset classification
   *  (`property_overview.property_type`, e.g. "Boutique Lifestyle Full-Service").
   *  Read-only from the extraction; null when no document stated it. There is
   *  no `floors` field — the extraction catalog has no floors / stories concept. */
  property_type?: string | null;
  trailing_12_occupancy?: number | null;
  trailing_12_adr?: number | null;
  /** QA round 5 — which trailing-twelve the pair is: the STR report's stated
   *  TTM subject line (`str_ttm`, the figure Index Analysis reads) or the
   *  mean of the monthly STR rows (`monthly_average`, only when no stated
   *  line exists). Absent on an older worker; null with no source. */
  trailing_12_basis?: 'str_ttm' | 'monthly_average' | null;
  /** Review 11 — the basis worded for a reader, from the worker's one dict; the
   *  web prints it and falls back to its own copy only on an older worker. */
  trailing_12_basis_label?: string | null;
  /** Review 4 — distinct monthly STR rows on file. Fewer than 12 (and no
   *  stated TTM line) leave the pair null; the row then says how many rows
   *  there were instead of printing a shorter average under "Trailing-12". */
  trailing_12_months?: number | null;
  /** Review 10 — monthly STR rows on file, complete or not, so the short-history
   *  line can say "N of M rows carry both occupancy and ADR". */
  trailing_12_rows_on_file?: number | null;
  /** Review 8 — true when the worker's STR read RAISED: not an answer, so the
   *  row keeps a plain dash (never "no STR report" / "short history"). */
  trailing_12_read_failed?: boolean | null;
  occupancy_index?: number | null;
  adr_index?: number | null;
  revpar_index?: number | null;
  /** FON-61 Market-tab blocks (E-009 / E-007 / E-008). Additive — older
   *  workers omit them, and the tab falls back to its `/market-data` read. */
  comp_set?: MarketCompSetBlock | null;
  ttm_blend?: MarketTtmBlendBlock | null;
  /** Review 11/12 — true when the worker could not READ the STR lane's TTM blend
   *  (an error), as opposed to the deal having no stated TTM line. */
  ttm_blend_failed?: boolean | null;
  demand_growth?: MarketGrowthBlock | null;
  supply_growth?: MarketSupplyGrowthBlock | null;
}

/** One extraction row a Market figure was read from — mirrors
 *  apps/worker/app/api/market.py FieldRefOut. */
export interface MarketFieldRef {
  field_name: string;
  value?: number | string | boolean | null;
  doc_name?: string | null;
  doc_id?: string | null;
  page?: number | null;
}

/** FON-61 E-009 — one STR comp-set hotel. `status` is "closed" ONLY when the
 *  extraction says so (`status_source`: an explicit status field, or STR's own
 *  "Closed - <name>" roster label); a 0-key row with no marker stays active. */
export interface MarketCompSetHotel {
  index: number;
  name: string;
  name_as_reported: string;
  keys?: number | null;
  status: 'active' | 'closed';
  status_source?: 'extracted_status_field' | 'str_closed_label' | null;
  /** STR's property id when extracted — the union key across reports. */
  str_id?: string | null;
  /** The document that carried the closed marker. */
  status_doc_name?: string | null;
  status_doc_id?: string | null;
  status_page?: number | null;
  /** The (newest) document the key count was read from. */
  keys_doc_name?: string | null;
  /** Every STR roster document that lists this hotel, newest first. */
  reports?: string[];
  /** Other roster names this hotel was merged under across reports (by STR
   *  id or the worker's alias rule) — "The Betsy Hotel" for "The Betsy South Beach". */
  merged_names?: string[];
}

/** The ONE comp-set derivation: `active_count` and `active_keys` are both over
 *  the active hotels of the roster — never the report's rollup when a roster
 *  exists (`reported_*` are surfaced for transparency only). */
export interface MarketCompSetBlock {
  hotels: MarketCompSetHotel[];
  active_count?: number | null;
  active_keys?: number | null;
  closed_count: number;
  closed_names: string[];
  count_basis: 'active_roster' | 'reported_rollup' | 'none';
  keys_basis: 'active_roster' | 'reported_rollup' | 'none';
  status_available: boolean;
  reported_comp_set_size?: number | null;
  reported_total_keys?: number | null;
  source_doc_name?: string | null;
  source_doc_id?: string | null;
  source_page?: number | null;
  note: string;
  /** Every STR roster document unioned, most recent report period first. */
  documents?: string[];
  /** Every STR extraction in the order the union read them (most recent
   *  report period first) with the period end each resolved to. */
  ordering?: MarketStrReportOrder[];
}

/** How one STR extraction's report period end was resolved — mirrors
 *  apps/worker/app/services/market_comp_set.StrReportOrder. The Market blocks
 *  order STR reports by this, never by upload / extraction time. */
export type MarketPeriodEndBasis =
  | 'extracted_period_end'
  | 'subject_monthly_series'
  | 'period_start_plus_months'
  | 'document_report_as_of'
  | 'filename_token'
  | 'report_year'
  | 'created_at';

export interface MarketStrReportOrder {
  extraction_id?: string | null;
  doc_name?: string | null;
  doc_id?: string | null;
  /** ISO period end at the precision the source stated: YYYY-MM-DD / YYYY-MM / YYYY. */
  period_end?: string | null;
  period_end_basis: MarketPeriodEndBasis;
  /** The field path / document attribute / filename the period end came from. */
  period_end_source?: string | null;
  created_at?: string | null;
}

/** FON-61 E-007 — what "TTM · comp-set blend" is: the rows and period behind it. */
export interface MarketTtmBlendBlock {
  occupancy_pct?: number | null;
  adr_usd?: number | null;
  revpar_usd?: number | null;
  subject_occupancy_pct?: number | null;
  subject_adr_usd?: number | null;
  subject_revpar_usd?: number | null;
  mpi?: number | null;
  ari?: number | null;
  rgi?: number | null;
  period_start?: string | null;
  period_end?: string | null;
  months?: number | null;
  period_basis: 'subject_monthly_series' | 'report_year' | 'none';
  /** `str_trend.report_year` of the report that supplied the inputs. */
  report_year?: number | null;
  inputs: MarketFieldRef[];
  /** The document that supplied the inputs — one report, never a per-field mix. */
  documents: string[];
  method: string;
  /** Which STR report supplied the subject TTM and the indices, the period
   *  end it resolved to and how; `ordering` is every STR extraction in the
   *  order the worker read them (most recent report period first). */
  source_doc_name?: string | null;
  source_doc_id?: string | null;
  source_extraction_id?: string | null;
  period_end_used?: string | null;
  ordering_basis?: MarketPeriodEndBasis | null;
  ordering?: MarketStrReportOrder[];
}

/** FON-61 E-008 — Demand Growth read off the MARKET_STUDY extraction. */
export interface MarketGrowthBlock {
  value_pct?: number | null;
  period_label?: string | null;
  basis?: 'reported' | 'derived_from_series' | null;
  inputs: MarketFieldRef[];
  /** Shared ReasonCode (`no_document` / `no_source`) when there is no value. */
  reason?: string | null;
  detail?: string | null;
  /** The report's forecast for the same series — shown as forecast, never as the value. */
  forecast_pct?: number | null;
  forecast_label?: string | null;
  forecast_input?: MarketFieldRef | null;
  /** An absolute demand change the report states (room nights, as printed) that the
   *  worker's unit guard kept out of `value_pct` — a level, never a rate. */
  demand_room_nights_change?: MarketFieldRef | null;
  demand_room_nights_change_period?: string | null;
}

/** One pipeline project in the deal's market (export row filtered to the
 *  market, canonical row, or the submarket report's own list). */
export interface MarketPipelineHotel {
  name?: string | null;
  keys?: number | null;
  status?: string | null;
  bucket?: 'under_construction' | 'final_planning' | 'planned' | null;
  market?: string | null;
  submarket?: string | null;
  expected_open?: string | null;
  doc_name?: string | null;
  doc_id?: string | null;
  page?: number | null;
  /** Review pass 20 — counted in no stage only because its own cell notes a
   *  renovation beside its stage. Absent on an older worker. */
  renovation_noted?: boolean | null;
  /** 2026-12-13 — the group the report files the project under ("on hold"):
   *  counted in no stage. Absent on an older worker. */
  filed_under?: string | null;
}

/** QA round 6 (Sam, 2026-12-11) — a listed project the worker read as an
 *  EXISTING hotel under renovation / temporarily closed (bucket `renovation`):
 *  not pipeline supply, never in a stage row. Same shape as a pipeline hotel. */
export type MarketRenovationHotel = Omit<MarketPipelineHotel, 'bucket'> & {
  bucket?: 'renovation' | null;
  /** QA round 6 review — "stated": its own evidence carries the renovation
   *  language; "inferred": read from the same sentence as a named renovation
   *  project (the worker's sibling rule). Absent on an older worker. */
  basis?: 'stated' | 'inferred' | null;
};

/** How a multi-market pipeline export was narrowed to the deal's market. */
export interface MarketPipelineFilter {
  terms: string[];
  matched: number;
  total: number;
  doc_name?: string | null;
  note?: string | null;
  /** Export rows with neither a market nor a submarket — counted neither way,
   *  never taken as the deal's supply (no market is invented for them). */
  market_unknown_rows?: number;
  /** FON-60 — rows of any source naming a market that is not the deal's. */
  other_market_rows?: number;
  /** FON-126 — the projects that ARE listed (any source) and the documents
   *  they come from. Absent on an older worker. */
  listed_count?: number;
  listed_docs?: string[];
}

/** FON-61 E-008 — Supply Growth = pipeline rooms ÷ existing inventory, or the
 *  report's own "% of inventory" when it states one (`*_pct_basis`). */
export interface MarketSupplyGrowthBlock {
  existing_rooms?: number | null;
  existing_period_label?: string | null;
  under_construction_rooms?: number | null;
  final_planning_rooms?: number | null;
  planned_rooms?: number | null;
  under_construction_pct?: number | null;
  final_planning_pct?: number | null;
  reported_supply_change_pct?: number | null;
  reported_supply_change_period?: string | null;
  inputs: MarketFieldRef[];
  reason?: string | null;
  detail?: string | null;
  under_construction_pct_basis?: 'reported' | 'computed' | null;
  final_planning_pct_basis?: 'reported' | 'computed' | null;
  forecast_supply_change_pct?: number | null;
  forecast_supply_change_period?: string | null;
  pipeline_hotels?: MarketPipelineHotel[];
  pipeline_filter?: MarketPipelineFilter | null;
  /** An absolute supply change the report states (rooms, as printed) that the
   *  worker's unit guard kept out of `reported_supply_change_pct`. */
  supply_rooms_change?: MarketFieldRef | null;
  supply_rooms_change_period?: string | null;
  /** FON-126 — "reported" = the report's own stated room total; "summed" =
   *  the listed projects' keys added up by status (only when no total is
   *  stated). Absent on an older worker; null when the figure is unavailable. */
  under_construction_rooms_basis?: 'reported' | 'summed' | null;
  final_planning_rooms_basis?: 'reported' | 'summed' | null;
  planned_rooms_basis?: 'reported' | 'summed' | null;
  /** QA round 5 (review 5, important C) — each dashed row's OWN reason code
   *  (`no_document` / `no_source` / `listed_without_counts`), null where the
   *  figure is present. The top-level `reason` is the tile's; a stage-specific
   *  code there (listed_without_counts, set for under construction) must not
   *  be read onto the other rows. Absent on an older worker. */
  existing_reason?: string | null;
  under_construction_reason?: string | null;
  final_planning_reason?: string | null;
  planned_reason?: string | null;
  supply_change_reason?: string | null;
  /** QA round 6 (Sam, 2026-12-11, deal b67bfdee) — listed projects that are
   *  existing inventory under renovation, kept out of every stage row above
   *  and of the stated-0 → summed rule; their listed keys summed; the
   *  report's own stated temporarily-closed room count when it prints one.
   *  Absent on an older worker. */
  renovation_hotels?: MarketRenovationHotel[];
  renovation_rooms_listed?: number | null;
  renovation_rooms_temporarily_closed?: number | null;
  /** QA round 6 review pass 5 (F36) — listed projects in the market whose
   *  stated status the worker maps to no stage ("Opening", "Coming soon"):
   *  listed with the status as printed, in no stage count; said in `detail`.
   *  Absent on an older worker. */
  stage_unread_rows?: number | null;
}

// ─────────────── FON-41 E-011 / E-013 / E-017 — P&L comments + round-trip ───────────────

/** One comment on a P&L cell. ``cell_key`` is ``hist:<doc>::<field>`` or
 *  ``proj:<engine>.years[<i>].<path>`` (see ``lib/cellComments.ts``). */
export interface CellComment {
  id: string;
  deal_id: string;
  cell_key: string;
  cell_label: string | null;
  body: string;
  author_id: string | null;
  author_email: string | null;
  created_at: string;
  resolved_at: string | null;
  resolved_by: string | null;
  /** Set when "Duplicate deal" copied this comment: the source deal's id. */
  copied_from_deal_id?: string | null;
}

export interface HistImportChange {
  cell_ref: string;
  cell_id: string;
  document_id: string;
  field_name: string;
  line_id: string | null;
  line_label: string;
  period_label: string;
  filename?: string | null;
  old_value: number | string | null;
  new_value: number;
}

export interface ImportIssue {
  cell_ref: string;
  reason: string;
  detail?: string | null;
  raw?: string;
  cell_id?: string | null;
  key?: string | null;
  label?: string;
  line_label?: string;
  period_label?: string;
  old_value?: number | string | null;
  new_value?: number | string | null;
}

export interface HistImportPreview {
  format: string;
  changes: HistImportChange[];
  mapping_errors: ImportIssue[];
  non_numeric: ImportIssue[];
  unchanged: number;
}

export interface ProjImportChange {
  cell_ref: string;
  key: string;
  label: string;
  // E-016 projection-method rows carry a method code (growth | pct_revenue | por | par).
  old_value: number | string | null;
  new_value: number | string;
  note: string;
  note_required: boolean;
}

export interface ProjImportPreview {
  format: string;
  changes: ProjImportChange[];
  rejected: ImportIssue[];
  mapping_errors: ImportIssue[];
  non_numeric: ImportIssue[];
  computed_edits: ImportIssue[];
  unchanged: number;
}

export interface ImportApplyResult {
  applied: Array<Record<string, unknown>>;
  skipped: Array<{ reason: string; cell_id?: string; key?: string; detail?: unknown }>;
  rerun_required?: boolean;
}

/** Save a Blob through a temporary object URL (browser download). */
function saveBlob(blob: Blob, filename: string): void {
  const objectUrl = URL.createObjectURL(blob);
  try {
    const a = document.createElement('a');
    a.href = objectUrl;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
  } finally {
    setTimeout(() => URL.revokeObjectURL(objectUrl), 1_000);
  }
}

export const api = {
  health: () =>
    request<{
      status: string;
      version: string;
      db: string;
      // FON-93 — "owner" when the worker runs startup DDL on a dedicated
      // owner DSN (DATABASE_URL_MIGRATIONS), "same" otherwise. Optional so
      // a web bundle deployed ahead of the worker still types the old body.
      db_migrations_dsn?: 'owner' | 'same';
      // 2026-10-30 — which commit the worker is serving (RAILWAY_GIT_COMMIT_SHA,
      // else the Dockerfile ARG) and when the image was built; null when unknown.
      build_sha?: string | null;
      build_time?: string | null;
    }>('GET', '/health'),
  admin: {
    /** Tenant-scoped LLM cost + cache hit-rate rollup. Requires
     *  ``org:admin`` role on the worker side (gated via require_role). */
    cost: (signal?: AbortSignal) =>
      request<AdminCostResponse>('GET', '/admin/cost', undefined, { signal }),
    /** Fondok staff support access: time-limited, read-only, logged in the firm's log. */
    support: {
      open: (body: { tenant_id: string; reason: string; hours: 1 | 4 | 24 | 2160 }) =>
        request<SupportGrant>('POST', '/admin/support-access', body),
      list: (signal?: AbortSignal) =>
        request<{ grants: SupportGrant[] }>('GET', '/admin/support-access', undefined, { signal }),
      end: (grantId: string) =>
        request<{ ended: boolean; id: string }>('DELETE', `/admin/support-access/${encodeURIComponent(grantId)}`),
      /** For a firm's own admins: Fondok's live sessions on their firm, and ending one. */
      onMyFirm: (signal?: AbortSignal) =>
        request<{ grants: Omit<SupportGrant, 'staff_user_id' | 'firm'>[] }>(
          'GET',
          '/admin/support-access/on-my-firm',
          undefined,
          { signal },
        ),
      endOnMyFirm: (grantId: string) =>
        request<{ ended: boolean; id: string }>(
          'DELETE',
          `/admin/support-access/on-my-firm/${encodeURIComponent(grantId)}`,
        ),
    },
    /** Every firm's usage, AI cost, failures and quality (internal admins only). */
    platform: (days: PlatformDays, signal?: AbortSignal) =>
      request<PlatformOverview>('GET', `/admin/platform?days=${days}`, undefined, { signal }),
    /** FON-93 / FON-116 tenant registry (apps/worker/app/api/admin_tenants.py).
     *  ``list`` returns every row for an internal tenant's admin, only the
     *  caller's own row otherwise; ``setDataPolicies`` is internal-admin only
     *  (403 for an external admin, 404 for an unregistered tenant). */
    tenants: {
      list: (signal?: AbortSignal) =>
        request<AdminTenantsResponse>('GET', '/admin/tenants', undefined, { signal }),
      /** Approve, suspend or rename a firm (internal admins only; upsert). */
      register: (body: {
        clerk_org_id: string;
        name: string;
        kind: RegisteredTenant['kind'];
        status: RegisteredTenant['status'];
      }) => request<RegisteredTenant>('POST', '/admin/tenants', body),
      setDataPolicies: (tenantId: string, patch: Partial<TenantDataPolicies>) =>
        request<TenantDataPoliciesResponse>(
          'PATCH',
          `/admin/tenants/${encodeURIComponent(tenantId)}/data_policies`,
          patch,
        ),
    },
  },
  /** ``GET /methodology?level=…`` (apps/worker/app/api/methodology.py, FON-120).
   *  ``conceptual`` needs a signed-in session; ``detailed`` and ``engineering``
   *  need an admin of an internal tenant and 403 otherwise. The detailed
   *  level is deliberately NOT in the web bundle — /methodology/detail reads
   *  it from here at runtime. */
  methodology: {
    level: (level: MethodologyLevel, signal?: AbortSignal) =>
      request<MethodologyLevelResponse>('GET', `/methodology?level=${level}`, undefined, { signal }),
  },
  /** ``/observability/*`` (apps/worker/app/api/observability.py). Both
   *  endpoints require a signed-in session (``get_current_auth``) and scope
   *  to the CALLER's tenant, so they MUST go through ``request`` for the
   *  Bearer token — a raw ``fetch`` 401s in production (review finding). */
  observability: {
    /** Cache hit rate over the caller's last ``n`` model calls. */
    cacheStats: (n = 100, signal?: AbortSignal) =>
      request<CacheStatsResponse>('GET', `/observability/cache-stats?n=${Math.trunc(n)}`, undefined, { signal }),
    /** Per-agent token spend + cache hit rate over the caller's last ``days``. */
    agentCosts: (days = 7, signal?: AbortSignal) =>
      request<AgentCostsResponse>('GET', `/observability/agent-costs?days=${Math.trunc(days)}`, undefined, { signal }),
  },
  deals: {
    /** Every deal on the tenant, newest first. Accepts the legacy bare
     *  ``AbortSignal`` or ``{ lifecycle, signal }`` (FON-79). */
    list: (opts?: AbortSignal | ListDealsOpts) => {
      const o: ListDealsOpts = opts && 'aborted' in opts ? { signal: opts } : (opts ?? {});
      const qs = o.lifecycle && o.lifecycle !== 'all' ? `?lifecycle=${o.lifecycle}` : '';
      return request<WorkerDeal[]>('GET', `/deals${qs}`, undefined, { signal: o.signal });
    },
    /** Multi-deal Pipeline view (Wave 3 W3.5) — sortable / filterable
     *  table of every active deal in the tenant, enriched with the
     *  latest engine-output snapshot per deal + portfolio-level KPIs
     *  (median IRR, p25/p75, deals meeting target). Backed by a 60s
     *  per-tenant cache so analyst click-storms don't hammer the DB. */
    pipeline: (q: PipelineQuery = {}, signal?: AbortSignal) => {
      const params = new URLSearchParams();
      if (q.sort) params.set('sort', q.sort);
      if (q.state) params.set('state', q.state);
      if (q.deal_stage) params.set('deal_stage', q.deal_stage);
      if (q.min_irr != null) params.set('min_irr', String(q.min_irr));
      if (q.max_irr != null) params.set('max_irr', String(q.max_irr));
      if (q.min_per_key != null) params.set('min_per_key', String(q.min_per_key));
      if (q.max_per_key != null) params.set('max_per_key', String(q.max_per_key));
      if (q.target_met != null) params.set('target_met', String(q.target_met));
      if (q.limit != null) params.set('limit', String(q.limit));
      if (q.offset != null) params.set('offset', String(q.offset));
      const qs = params.toString();
      return request<PipelineResponse>(
        'GET',
        `/deals/pipeline${qs ? `?${qs}` : ''}`,
        undefined,
        { signal },
      );
    },
    create: (deal: NewDealBody) => request<WorkerDeal>('POST', '/deals', deal),
    get: (id: string, signal?: AbortSignal) =>
      request<WorkerDeal>('GET', `/deals/${id}`, undefined, { signal }),
    /** FON-79 — the resume read: one deal WITH its ``draft_wizard`` payload
     *  (``?include=draft_wizard``; the plain get never carries it). */
    getDraft: (id: string, signal?: AbortSignal) =>
      request<WorkerDeal>('GET', `/deals/${id}?include=draft_wizard`, undefined, { signal }),
    /** FON-79 — Finish: a draft becomes an underwriting (``lifecycle='active'``,
     *  ``status='In Progress'``). 409 ``deal_not_draft`` if already active; 422
     *  ``deal_name_required`` on a blank name. */
    activate: (id: string) =>
      request<WorkerDeal>('POST', `/deals/${id}/activate`),
    /** FON-79 — Discard a draft: the deal, its documents, extractions and
     *  stored files go. 409 ``deal_not_draft`` on an active deal (this route
     *  can never delete an underwriting); 409 ``documents_in_flight`` (with
     *  ``count``) while extraction still owns one of its documents. */
    discardDraft: (id: string) =>
      request<void>('DELETE', `/deals/${id}/draft`),
    status: (id: string, signal?: AbortSignal) =>
      request<WorkerDealStatus>('GET', `/deals/${id}/status`, undefined, { signal }),
    /** Wave 5 — set a manual status (In Progress, Ready for Review, IC Ready,
     *  IC Approved, IC Not Approved). The only way a status is written: PATCH
     *  refuses it. 409 ``model_run_required`` for the three IC statuses before
     *  a completed run; 409 ``deal_archived`` unless restoring an archived
     *  deal to In Progress; 409 ``deal_is_draft``; 422
     *  ``status_not_settable`` for Draft / Archived; 409 ``status_changed``
     *  when ``expectedStatus`` (the status the caller was showing) is no
     *  longer current — a stale page never overwrites a newer status.
     *  Audited with from → to. Call through ``setDealStatus`` (lib/dealStatus),
     *  which re-reads the deal everywhere on the page afterwards. */
    setStatus: (id: string, status: ManualDealStatus, expectedStatus?: string | null) =>
      request<WorkerDeal>(
        'POST',
        `/deals/${id}/status`,
        expectedStatus != null ? { status, expected_status: expectedStatus } : { status },
      ),
    /** Per-category coverage score for the workspace CompletenessCard
     *  + wizard right-rail (Wave 1 #1). Returns the 11 canonical
     *  categories with covered/doc_count/required_for_ic. The percent
     *  is over 10 required-for-IC items (SURVEYS excluded). */
    completeness: (id: string, signal?: AbortSignal) =>
      request<CompletenessResponse>(
        'GET',
        `/deals/${id}/completeness`,
        undefined,
        { signal },
      ),
    /** Per-assumption provenance map — which numbers came from
     *  Kimpton seed vs T-12 actual vs CBRE vs analyst override.
     *  Sam v2 #11. */
    assumptionSources: (id: string, signal?: AbortSignal) =>
      request<AssumptionSourcesResponse>(
        'GET',
        `/deals/${id}/assumption_sources`,
        undefined,
        { signal },
      ),
    /** Per-VALUE provenance — the formula + inputs behind each modeled
     *  output (NOI, GOP, DSCR, equity multiple …), keyed engine → dotted
     *  output path → ValueTrace. Powers the <Traced> hover on computed
     *  numbers (FON-25/27). */
    provenance: (id: string, signal?: AbortSignal) =>
      request<DealProvenanceResponse>(
        'GET',
        `/deals/${id}/provenance`,
        undefined,
        { signal },
      ),
    /** FON-101 — every figure the renovation budget could ground on (analyst
     *  override · each PIP / CapEx document with its plan date and status ·
     *  the OM broker figure), which one the model is on and why, plus the
     *  Future CapEx documents that are reference only. */
    /** FON-109 — the P&L benchmark's suggested ratios (rooms / F&B
     *  departmental, management fee, FF&E reserve) beside the value in use.
     *  Read-only; applying one is a `field_overrides` PATCH with a note. */
    benchmarkSuggestions: (id: string, signal?: AbortSignal) =>
      request<BenchmarkSuggestionsResponse>(
        'GET',
        `/deals/${id}/benchmark-suggestions`,
        undefined,
        { signal },
      ),
    renovationBudgetCandidates: (id: string, signal?: AbortSignal) =>
      request<RenovationBudgetCandidatesResponse>(
        'GET',
        `/deals/${id}/renovation-budget-candidates`,
        undefined,
        { signal },
      ),
    /** Walkable lineage graph for the deal's latest run — every headline
     *  number down to the document page it came from (Phase 2.4).
     *
     *  ADDITIVE + OPTIONAL: resolves ``null`` when the worker build has no
     *  lineage route (404 / 405 / 501) or returns an empty body, so callers
     *  degrade to the pre-lineage UI instead of raising. Every other failure
     *  (network, 5xx, timeout) still throws so a real outage is visible. */
    lineage: async (
      id: string,
      signal?: AbortSignal,
    ): Promise<LineageRecord | null> => {
      try {
        const r = await request<LineageRecord | null>(
          'GET',
          `/deals/${id}/lineage`,
          undefined,
          { signal },
        );
        return r ?? null;
      } catch (e) {
        const status = (e as WorkerError | undefined)?.status;
        if (e instanceof WorkerError && (status === 404 || status === 405 || status === 501)) {
          return null;
        }
        throw e;
      }
    },
    /** Per-deal LLM cost report. MUST go through the authed client — the
     *  endpoint is tenant-scoped, so a raw fetch (no Authorization /
     *  X-Tenant-Id) resolves the wrong tenant and 404s. */
    costs: (id: string, signal?: AbortSignal) =>
      request<unknown>('GET', `/deals/${id}/costs`, undefined, { signal }),
    /** Patch one-or-more deal fields (keys override, brand fix, etc.). */
    update: (
      id: string,
      patch: Partial<Pick<WorkerDeal,
        'name' | 'city' | 'keys' | 'service' | 'brand' | 'proposed_brand' | 'operating_model'
        | 'deal_type' | 'return_profile' | 'positioning'
        | 'target_irr' | 'target_moic' | 'reopening_date'
        | 'str_market_id' | 'market' | 'submarket' | 'submarket_id' | 'deal_stage'>>
      & Partial<Pick<NewDealBody, 'sourcing_channel' | 'purchase_price'>> & {
        field_overrides?: Record<string, unknown>;
        /** Topline review I-6 — the analyst's justification for a CHANGED
         *  reopening date on a non-draft deal (it moves the default
         *  stabilization year, which ends the penetration ramp). The worker
         *  answers 422 `override_note_required` without it. */
        reopening_date_note?: string;
        /** FON-107 — the analyst's justification for choosing a positioning tier
         *  on a non-draft deal (it sets the class the benchmark is read for).
         *  The worker answers 422 `override_note_required` without it. */
        positioning_note?: string;
        /** FON-79 — the wizard's resume payload; 409 ``deal_not_draft`` on an active deal. */
        draft_wizard?: DraftWizardPayload | null;
      },
    ) =>
      request<WorkerDeal>('PATCH', `/deals/${id}`, patch),
    /** Wave 3 W3.1 — full Comparable Sales set for the deal:
     *  the raw extracted comp rows + the derived median/weighted cap
     *  rate + analyst-readable weighting notes. The Investment tab's
     *  "Comps" sub-panel renders this. */
    compSales: (id: string, signal?: AbortSignal) =>
      request<CompSalesSetResponse>(
        'GET',
        `/deals/${id}/comp-sales`,
        undefined,
        { signal },
      ),
    /** Wave 3 W3.1 — mark a specific comp row as excluded from the
     *  derived cap rate. Idempotent — re-submitting the same id is a
     *  no-op. Returns the refreshed CompSalesSet so the UI can
     *  re-render the derivation without a second round-trip. */
    excludeComp: (id: string, transactionId: string) =>
      request<CompSalesSetResponse>(
        'POST',
        `/deals/${id}/comp-sales/exclude`,
        { transaction_id: transactionId },
      ),
    /** Soft-archive a deal (DELETE /deals/{id}). Flips status to
     *  ``Archived``; ``setStatus(id, 'In Progress')`` restores it. The
     *  Pipeline view hides archived deals; the Projects list files them
     *  under the Archived filter. */
    archive: (id: string) =>
      request<WorkerDeal>('DELETE', `/deals/${id}`),
    /** HARD-delete a deal (DELETE /deals/{id}/hard). Cascades:
     *  documents, extraction_results, broker_questions, broker_qa_pairs,
     *  scenarios, engine_outputs. Object-store blobs are NOT deleted
     *  (orphan-tolerant). Audit-logged at severity=warning. Irreversible. */
    delete: (id: string) =>
      request<void>('DELETE', `/deals/${id}/hard`),
    /** Duplicate a deal (POST /deals/{id}/duplicate) into the same
     *  workspace as "<name> (copy YYYY-MM-DD)". Copies the deal fields,
     *  assumptions (with their notes), scenarios and the documents with
     *  their latest reviewed extractions — the stored files are shared, not
     *  re-uploaded. Cell comments travel only when
     *  ``body.include_cell_comments`` is true (default false). Model runs
     *  are NOT copied: the new deal must be re-run. */
    duplicate: (id: string, body: DuplicateDealRequest = { include_cell_comments: false }) =>
      request<DuplicateDealResponse>('POST', `/deals/${id}/duplicate`, body),
  },
  documents: {
    list: (dealId: string, signal?: AbortSignal) =>
      request<WorkerDocument[]>('GET', `/deals/${dealId}/documents`, undefined, { signal }),
    /** Upload one-or-more files. Accepts the legacy ``File[]`` payload
     *  (Data Room bulk drop) and the wizard ``WizardFile[]`` payload
     *  (guided onboarding). Wizard items carry an analyst-picked
     *  ``user_doc_type`` ("Annual / T-12", "Monthly", …) and an optional
     *  ``fiscal_year``; both are sent as positionally-aligned form
     *  arrays so the worker can map ``files[i] → user_doc_types[i] →
     *  fiscal_years[i] → user_doc_subtypes[i]`` (FON-41: CAPEX files carry
     *  ``pip`` / ``future`` / ``historic`` from their wizard slot or the
     *  row's lane pick). */
    upload: (dealId: string, files: File[] | WizardFile[]) => {
      const fd = new FormData();
      const isWizard = files.length > 0 && 'file' in (files[0] as object);
      if (isWizard) {
        for (const w of files as WizardFile[]) {
          fd.append('files', w.file, w.file.name);
          // Send empty strings for nullables so the index alignment
          // holds — the worker treats "" the same as missing. Sending
          // ``undefined`` here would drop the slot and shift every
          // subsequent file's metadata one to the left.
          fd.append('user_doc_types', w.user_doc_type ?? '');
          fd.append(
            'fiscal_years',
            w.fiscal_year != null ? String(w.fiscal_year) : '',
          );
          fd.append('user_doc_subtypes', wizardDocSubtype(w));
        }
      } else {
        (files as File[]).forEach((f) => fd.append('files', f, f.name));
      }
      return request<WorkerDocument[]>(
        'POST',
        `/deals/${dealId}/documents/upload`,
        undefined,
        { formData: fd },
      );
    },
    /** Resolve a misclassification banner (Wave 1 #1).
     *  ``use_ai`` true accepts Fondok's classification; false keeps the
     *  analyst's wizard tag. Either way, ``misclassified`` is cleared. */
    acceptClassification: (
      dealId: string,
      docId: string,
      useAi: boolean,
    ) =>
      request<WorkerDocument>(
        'POST',
        `/deals/${dealId}/documents/${docId}/accept_classification`,
        { use_ai_classification: useAi },
      ),
    /** Resolve a year-mismatch banner (Wave 1 #4).
     *  ``useAi=true`` overwrites ``fiscal_year`` with Fondok's
     *  ``extracted_period_year``; ``false`` keeps the analyst's tag.
     *  Either way, ``year_mismatch`` is cleared. */
    acceptYear: (dealId: string, docId: string, useAi: boolean) =>
      request<WorkerDocument>(
        'POST',
        `/deals/${dealId}/documents/${docId}/accept_year`,
        { use_ai_year: useAi },
      ),
    /** Kick off (re-)extraction. `force` bypasses the worker's content-hash
     *  extraction cache AND sibling-template reuse for this run, so the
     *  document goes through the full router/template/LLM path (then the
     *  Summary reconciler and critic as normal). Default: unchanged. */
    extract: (dealId: string, docId: string, opts?: { force?: boolean }) =>
      request<ExtractionStartResponse>(
        'POST',
        `/deals/${dealId}/documents/${docId}/extract${
          opts?.force ? '?force=true' : ''
        }`,
      ),
    /** Re-run parse + extract for a FAILED or PARSE_FAILED document.
     *  Pulls bytes back from storage on the worker; user doesn't re-upload. */
    reprocess: (dealId: string, docId: string) =>
      request<ExtractionStartResponse>(
        'POST',
        `/deals/${dealId}/documents/${docId}/reprocess`,
      ),
    extraction: (dealId: string, docId: string, signal?: AbortSignal) =>
      request<ExtractionResult>(
        'GET',
        `/deals/${dealId}/documents/${docId}/extraction`,
        undefined,
        { signal },
      ),
    /** FON-23: accept / edit / reject a low-confidence extracted field.
     *  ``value`` is required only for ``edit``. Returns the updated
     *  extraction result (recomputed confidence report). */
    reviewField: (
      dealId: string,
      docId: string,
      body: { field_name: string; action: 'accept' | 'edit' | 'reject'; value?: unknown; note?: string },
    ) =>
      request<ExtractionResult>(
        'PATCH',
        `/deals/${dealId}/documents/${docId}/fields`,
        body,
      ),
    /** FON-18 / FON-22: reclassify a document post-upload from the
     *  DocumentCoverage dropdowns. Sets doc_type (T12 / PNL / PNL_MONTHLY
     *  / PNL_YTD…) and/or fiscal_year; clears the misclassification flags.
     *  Re-buckets the doc for coverage + ranking on next load. */
    reclassify: (
      dealId: string,
      docId: string,
      // FON-41: ``doc_subtype`` omitted = unchanged; ``null`` clears it.
      body: { doc_type?: string; fiscal_year?: number; doc_subtype?: DocSubtype | null },
    ) =>
      request<WorkerDocument>(
        'PATCH',
        `/deals/${dealId}/documents/${docId}/classification`,
        body,
      ),
    /** FON-41 / R-040: mint a short-lived link for opening the raw file in a
     *  NEW TAB. A top-level navigation carries no Authorization header, so a
     *  tab can't hit ``/download`` directly any more (the worker refuses
     *  header-only tenant requests). This authenticated call returns a link
     *  the tab can follow on its own: a presigned S3 GET in production
     *  (``kind: 's3_presigned'``, absolute) or an HMAC-signed worker path on
     *  the local store (``kind: 'signed_path'``, root-relative — resolve it
     *  against ``workerUrl()``). See ``lib/openDocument`` for the open flow. */
    downloadUrlSigned: (dealId: string, docId: string) =>
      request<DocumentDownloadUrl>(
        'GET',
        `/deals/${dealId}/documents/${docId}/download-url`,
      ),
    /** Authenticated save-to-disk of the raw uploaded file (Data Room ⬇).
     *  Streams ``/download`` with the session JWT and hands the bytes to the
     *  browser under the original filename — no unauthenticated navigation.
     *  Throws WorkerError/TimeoutError so the caller can toast it. */
    download: async (
      dealId: string,
      docId: string,
      filename: string,
    ): Promise<void> => {
      const blob = await requestBlob(`/deals/${dealId}/documents/${docId}/download`);
      const objectUrl = URL.createObjectURL(blob);
      try {
        const a = document.createElement('a');
        a.href = objectUrl;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
      } finally {
        setTimeout(() => URL.revokeObjectURL(objectUrl), 1_000);
      }
    },
    /** Hard-delete one document. Cascades extraction_results + object-
     *  store blob (best-effort on storage). Audit-logged. Irreversible. */
    delete: (dealId: string, docId: string) =>
      request<void>(
        'DELETE',
        `/deals/${dealId}/documents/${docId}`,
      ),
  },
  engines: {
    /** Run all 8 engines in dependency order (background task on the worker). */
    runAll: (dealId: string, assumptions?: Record<string, unknown>) =>
      request<EngineRunKickoffResponse>(
        'POST',
        `/deals/${dealId}/engines/run`,
        assumptions ? { assumptions } : undefined,
      ),
    /** Run a single engine synchronously; returns the persisted row. */
    runOne: (
      dealId: string,
      name: EngineName,
      assumptions?: Record<string, unknown>,
    ) =>
      request<EngineOutputResponse>(
        'POST',
        `/deals/${dealId}/engines/${name}/run`,
        assumptions ? { assumptions } : undefined,
      ),
    /** Latest persisted output per engine for a deal. */
    getAll: (dealId: string, signal?: AbortSignal) =>
      request<EngineOutputsResponse>(
        'GET',
        `/deals/${dealId}/engines`,
        undefined,
        { signal },
      ),
    /** Dated transaction timeline (FON-71) — close date + derived schedule. */
    timeline: (dealId: string, signal?: AbortSignal) =>
      request<TimelineResponse>(
        'GET',
        `/deals/${dealId}/engines/timeline`,
        undefined,
        { signal },
      ),
    /** R-073 — Investment Bridge (equity invested → equity returned by leg),
     *  derived from the canonical run. Read-only. */
    investmentBridge: (dealId: string, signal?: AbortSignal) =>
      request<InvestmentBridgeResponse>(
        'GET',
        `/deals/${dealId}/engines/investment-bridge`,
        undefined,
        { signal },
      ),
    /** Latest persisted output for a single engine. */
    getOne: (dealId: string, name: EngineName, signal?: AbortSignal) =>
      request<EngineOutputResponse>(
        'GET',
        `/deals/${dealId}/engines/${name}`,
        undefined,
        { signal },
      ),
    /** All engine rows for a specific run_id (kickoff polling). */
    getRun: (dealId: string, runId: string, signal?: AbortSignal) =>
      request<EngineRunStatusResponse>(
        'GET',
        `/deals/${dealId}/engines/run/${runId}`,
        undefined,
        { signal },
      ),
    /** Every persisted run on the deal, newest first. With ``before`` the
     *  response also names the default baseline: the newest complete,
     *  full-chain, non-scenario run completed before that instant. */
    runs: (dealId: string, before?: string, signal?: AbortSignal) =>
      request<EngineRunListResponse>(
        'GET',
        `/deals/${dealId}/engines/runs${before ? `?before=${encodeURIComponent(before)}` : ''}`,
        undefined,
        { signal },
      ),
    /** Field-level diff of two runs' headline outputs (read-only). ``head``
     *  defaults to ``latest`` (the canonical run). */
    compare: (
      dealId: string,
      base: string,
      head = 'latest',
      opts: { all?: boolean; signal?: AbortSignal } = {},
    ) => {
      const qs = new URLSearchParams({ base, head });
      if (opts.all) qs.set('all', '1');
      return request<RunCompareResponse>(
        'GET',
        `/deals/${dealId}/engines/compare?${qs.toString()}`,
        undefined,
        { signal: opts.signal },
      );
    },
    /** The same comparison as an .xlsx workbook, saved by the browser. */
    downloadCompareXlsx: async (
      dealId: string,
      base: string,
      head: string,
      filename: string,
      all = false,
    ): Promise<void> => {
      const qs = new URLSearchParams({ base, head });
      if (all) qs.set('all', '1');
      const blob = await requestBlob(
        `/deals/${dealId}/engines/compare/xlsx?${qs.toString()}`,
      );
      saveBlob(blob, filename);
    },
    /** FON-68 step 3 — ephemeral Returns sandbox preview. Runs the chain in
     *  memory under slider overrides and returns IRR/EM/CoC/exit/DSCR (+ an
     *  optional sensitivity grid). NEVER persists to engine_outputs. */
    returnsPreview: (
      dealId: string,
      body: ReturnsPreviewBody,
      signal?: AbortSignal,
    ) =>
      request<ReturnsPreviewResponse>(
        'POST',
        `/deals/${dealId}/engines/returns/preview`,
        body,
        { signal },
      ),
  },
  exports: {
    /** Download an export deliverable with worker auth and trigger a browser
     *  save. ``path`` is one of the worker export routes
     *  (``excel`` | ``memo.pdf`` | ``presentation.pptx``). Resolves once the
     *  file has been handed to the browser; throws WorkerError/TimeoutError on
     *  failure so the caller can toast it. */
    download: async (
      dealId: string,
      path: 'excel' | 'memo.pdf' | 'presentation.pptx',
      filename: string,
    ): Promise<void> => {
      const blob = await requestBlob(`/deals/${dealId}/export/${path}`);
      const objectUrl = URL.createObjectURL(blob);
      try {
        const a = document.createElement('a');
        a.href = objectUrl;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
      } finally {
        // Revoke after a tick so the click has time to start the download.
        setTimeout(() => URL.revokeObjectURL(objectUrl), 1_000);
      }
    },
  },
  /** FON-41 E-011 — per-cell comment threads on the P&L views. */
  comments: {
    list: (dealId: string, signal?: AbortSignal) =>
      request<CellComment[]>('GET', `/deals/${dealId}/comments`, undefined, { signal }),
    create: (dealId: string, body: { cell_key: string; body: string; cell_label?: string | null }) =>
      request<CellComment>('POST', `/deals/${dealId}/comments`, body),
    resolveThread: (dealId: string, cellKey: string, resolved: boolean) =>
      request<{ cell_key: string; resolved: boolean; updated: number }>(
        'POST', `/deals/${dealId}/comments/resolve`, { cell_key: cellKey, resolved },
      ),
  },
  /** FON-41 E-013 / E-017 — editable P&L workbooks (export → edit → validated import). */
  plRoundTrip: {
    download: async (dealId: string, kind: 'historicals' | 'projections', filename: string) => {
      const blob = await requestBlob(`/deals/${dealId}/exports/${kind}.xlsx`);
      saveBlob(blob, filename);
    },
    previewHistoricals: (dealId: string, file: File) => {
      const fd = new FormData();
      fd.append('file', file, file.name);
      return request<HistImportPreview>('POST', `/deals/${dealId}/imports/historicals`, undefined, { formData: fd });
    },
    applyHistoricals: (dealId: string, changes: Array<{ cell_id: string; new_value: number; old_value: unknown; note: string }>) =>
      request<ImportApplyResult>('POST', `/deals/${dealId}/imports/historicals/apply`, { changes }),
    previewProjections: (dealId: string, file: File) => {
      const fd = new FormData();
      fd.append('file', file, file.name);
      return request<ProjImportPreview>('POST', `/deals/${dealId}/imports/projections`, undefined, { formData: fd });
    },
    applyProjections: (
      dealId: string,
      changes: Array<{ key: string; new_value: number | string; note: string; old_value: number | string | null }>,
    ) => request<ImportApplyResult>('POST', `/deals/${dealId}/imports/projections/apply`, { changes }),
  },
  analysis: {
    /** Deterministic broker-vs-T12 variance flags for a deal. */
    variance: (dealId: string, signal?: AbortSignal) =>
      request<VarianceReportResult>(
        'GET',
        `/analysis/${dealId}/variance`,
        undefined,
        { signal },
      ),
    /** Wave 2 P2.8 — Pricing sensitivity / max-price / LOI draft.
     *
     * All three are read-only with respect to the deal: they walk the
     * engine chain in memory, flex parameters, return data. None persist
     * to ``engine_outputs`` or mutate the deal row.
     */
    pricing: {
      sensitivity: (
        dealId: string,
        body: PricingSensitivityBody,
        signal?: AbortSignal,
      ) =>
        request<PricingSensitivityResponse>(
          'POST',
          `/analysis/${dealId}/pricing/sensitivity`,
          body,
          { signal },
        ),
      maxPrice: (
        dealId: string,
        body: PricingMaxPriceBody,
        signal?: AbortSignal,
      ) =>
        request<PricingMaxPriceResponse>(
          'POST',
          `/analysis/${dealId}/pricing/max-price`,
          body,
          { signal },
        ),
      /** R-051 — the deal at the seller's asking price and at the bid price
       *  solved backward from Target LIRR (existing max-price solver). */
      askingVsBid: (dealId: string, signal?: AbortSignal) =>
        request<AskingVsBidResponse>(
          'GET',
          `/analysis/${dealId}/pricing/asking-vs-bid`,
          undefined,
          { signal },
        ),
      /** FON-68 — max purchase price clearing both hurdles per exit cap ×
       *  NOI-growth cell (targets resolve exactly like `maxPrice`). */
      maxPriceGrid: (
        dealId: string,
        body: PricingMaxPriceGridBody,
        signal?: AbortSignal,
      ) =>
        request<PricingMaxPriceGridResponse>(
          'POST',
          `/analysis/${dealId}/pricing/max-price-grid`,
          body,
          { signal },
        ),
      loi: (
        dealId: string,
        body: PricingLOIBody,
        signal?: AbortSignal,
      ) =>
        request<PricingLOIResponse>(
          'POST',
          `/analysis/${dealId}/pricing/loi`,
          body,
          { signal },
        ),
    },
  },
  /** Wave 1 Validation surface — gap chips, USALI compliance, broker
   *  questions, comp-set drift. The four endpoints below back the
   *  ValidationTab + DataRoomTab badges. */
  validation: {
    /** Document coverage gap audit (ROADMAP #7).
     *  ``lookback_years`` defaults to 5 server-side. */
    coverage: (dealId: string, lookbackYears?: number, signal?: AbortSignal) => {
      const qs =
        lookbackYears && lookbackYears > 0
          ? `?lookback_years=${lookbackYears}`
          : '';
      return request<CoverageResponse>(
        'GET',
        `/deals/${dealId}/document_coverage${qs}`,
        undefined,
        { signal },
      );
    },
    brokerQuestions: {
      /** ``state`` filters to one of pending/sent/answered/dismissed. */
      list: (
        dealId: string,
        state?: BrokerQuestionState,
        signal?: AbortSignal,
      ) => {
        const qs = state ? `?state=${state}` : '';
        return request<BrokerQuestion[]>(
          'GET',
          `/analysis/${dealId}/broker_questions${qs}`,
          undefined,
          { signal },
        );
      },
      patch: (
        dealId: string,
        questionId: string,
        body: BrokerQuestionPatchBody,
      ) =>
        request<BrokerQuestion>(
          'PATCH',
          `/analysis/${dealId}/broker_questions/${questionId}`,
          body,
        ),
      /** Re-runs the deterministic detector against current P&L
       *  extractions and returns the up-to-date list. */
      refresh: (dealId: string) =>
        request<BrokerQuestion[]>(
          'POST',
          `/analysis/${dealId}/broker_questions/refresh`,
          {},
        ),
    },
    /** Wave 1 #5 — Seller Q&A re-ingestion loop.
     *
     * Analyst pastes the broker's emailed reply → ``submit`` runs the
     * QA Resolver agent and persists the round-trip row. The agent's
     * proposed overrides do NOT auto-apply: the analyst confirms a
     * subset via ``apply``. ``list`` returns every QA pair on the deal
     * for the history panel.
     */
    brokerQA: {
      /** POST a broker reply + run the QA Resolver agent.
       *  Returns 402 when the per-deal budget is exhausted. */
      submit: (
        dealId: string,
        body: SubmitBrokerResponseBody,
      ) =>
        request<BrokerQAPair>(
          'POST',
          `/analysis/${dealId}/broker_responses`,
          body,
        ),
      /** List Q&A pairs for a deal, newest first. ``state`` filters on
       *  the resolver verdict (resolved / partially_resolved /
       *  still_concerning). */
      list: (
        dealId: string,
        state?: BrokerQAVerdict,
        signal?: AbortSignal,
      ) => {
        const qs = state ? `?state=${state}` : '';
        return request<BrokerQAPair[]>(
          'GET',
          `/analysis/${dealId}/qa_history${qs}`,
          undefined,
          { signal },
        );
      },
      /** Analyst confirms the subset of proposed overrides to apply.
       *  Empty list ``[]`` is the explicit "skip all" choice (different
       *  from never having called this endpoint). */
      apply: (
        dealId: string,
        qaPairId: string,
        body: ApplyOverridesBody,
      ) =>
        request<BrokerQAPair>(
          'PATCH',
          `/analysis/${dealId}/broker_responses/${qaPairId}/apply`,
          body,
        ),
    },
    compSetDrift: (dealId: string, signal?: AbortSignal) =>
      request<CompSetDriftResponse>(
        'GET',
        `/deals/${dealId}/comp_set_drift`,
        undefined,
        { signal },
      ),
    /** Wave 2 P2.6 — 3-5 year historical baseline (Sam's ask).
     *
     *  Returns the per-year P&L roll-up + the YoY walk (sorted by
     *  abs(yoy_pct) DESC with a 0.5% noise floor). The UI hides the
     *  panel when ``coverage_pct === 0`` (no historical docs uploaded).
     */
    historicalBaseline: (dealId: string, signal?: AbortSignal) =>
      request<HistoricalBaselineResponse>(
        'GET',
        `/deals/${dealId}/historical-baseline`,
        undefined,
        { signal },
      ),
    /** Wave 3 W3.3 — STR forward forecast (24 months × 3 scenarios).
     *  GET pulls the engine result computed from the deal's STR_TREND
     *  monthly extractions. POST overrides one or more scenarios'
     *  knobs and returns the recomputed forecast.
     */
    strForecast: (dealId: string, signal?: AbortSignal) =>
      request<STRForecastResponse>(
        'GET',
        `/deals/${dealId}/str-forecast`,
        undefined,
        { signal },
      ),
    updateStrForecastScenarios: (
      dealId: string,
      body: STRForecastScenariosRequest,
    ) =>
      request<STRForecastResponse>(
        'POST',
        `/deals/${dealId}/str-forecast/scenarios`,
        body,
      ),
  },
  /** Sam #6 — shared reference data (auth required, not tenant-scoped). */
  reference: {
    /** STR's market / submarket definition list. `[]` until STR's file is
     *  loaded (`apps/worker/scripts/load_str_markets.py`). */
    strMarkets: (
      params: {
        q?: string; str_market_id?: string; market_key?: string;
        kind?: 'market' | 'submarket'; limit?: number;
      } = {},
      signal?: AbortSignal,
    ) => {
      const qs = new URLSearchParams();
      if (params.q && params.q.trim()) qs.set('q', params.q.trim());
      // FON-96 — `market_key` is the new name; the older `str_market_id` is
      // sent too so a pre-FON-96 worker still narrows.
      const key = params.market_key ?? params.str_market_id;
      if (key) { qs.set('market_key', key); qs.set('str_market_id', key); }
      if (params.kind) qs.set('kind', params.kind);
      if (params.limit != null) qs.set('limit', String(params.limit));
      const tail = qs.toString();
      return request<StrMarketRecord[]>(
        'GET',
        `/reference/str-markets${tail ? `?${tail}` : ''}`,
        undefined,
        { signal },
      );
    },
  },
  /** Market intelligence — submarket overview, comp set, transaction comps. */
  market: {
    transactionComps: (dealId: string, signal?: AbortSignal) =>
      request<TransactionCompsResult>(
        'GET',
        `/market/${dealId}/transaction-comps`,
        undefined,
        { signal },
      ),
    /** FON-47 — aggregated STR/CoStar market data. Routed through the authed
     *  request() (attaches Authorization + X-Tenant-Id); a raw fetch resolved
     *  the wrong tenant on the deployed app and returned empty. */
    data: (dealId: string, signal?: AbortSignal) =>
      request<unknown>('GET', `/deals/${dealId}/market-data`, undefined, { signal }),
    /** Market overview (submarket label / indices). Authed like `data` — the
     *  old raw fetch resolved the wrong tenant on the deployed app. */
    overview: (dealId: string, signal?: AbortSignal) =>
      request<unknown>('GET', `/market/${dealId}/overview`, undefined, { signal }),
    /** FON-61 / E-028 — Index Analysis methodology: the selected method, what
     *  each method reads (with document + page), and the editable assumptions. */
    indexMethodology: (dealId: string, signal?: AbortSignal) =>
      request<IndexMethodologyResponse>(
        'GET',
        `/market/${dealId}/index-methodology`,
        undefined,
        { signal },
      ),
  },
  /** AI-generated broker due-diligence question packet. */
  dueDiligence: {
    list: (dealId: string, signal?: AbortSignal) =>
      request<DueDiligencePacket>(
        'GET',
        `/deals/${dealId}/due-diligence`,
        undefined,
        { signal },
      ),
    generate: (dealId: string) =>
      request<{ deal_id: string; generated: number; error: string | null }>(
        'POST',
        `/deals/${dealId}/due-diligence/generate`,
      ),
    updateStatus: (
      dealId: string,
      questionId: string,
      status: 'pending' | 'sent' | 'answered',
    ) =>
      request<DueDiligenceQuestion>(
        'PATCH',
        `/deals/${dealId}/due-diligence/${questionId}`,
        { status },
      ),
  },
  /** Context Data Product surface — deal dossier + grounded Q&A. */
  dossier: {
    get: (dealId: string, signal?: AbortSignal) =>
      request<unknown>('GET', `/deals/${dealId}/dossier`, undefined, { signal }),
    ask: (dealId: string, question: string, signal?: AbortSignal) =>
      request<AskAnswerResult>(
        'POST',
        `/deals/${dealId}/ask`,
        { question },
        { signal },
      ),
  },
  /** Wave 4 W4.5 — saved pipeline filters. Named filter + sort
   *  presets the analyst recalls from the pipeline page.
   *  ``is_owner_default`` pins as the actor's landing filter. */
  pipelineViews: {
    list: (signal?: AbortSignal) =>
      request<SavedViewRecord[]>('GET', '/pipeline-views', undefined, { signal }),
    create: (body: CreateSavedViewBody) =>
      request<SavedViewRecord>('POST', '/pipeline-views', body),
    get: (id: string, signal?: AbortSignal) =>
      request<SavedViewRecord>('GET', `/pipeline-views/${id}`, undefined, { signal }),
    update: (id: string, patch: UpdateSavedViewBody) =>
      request<SavedViewRecord>('PATCH', `/pipeline-views/${id}`, patch),
    delete: (id: string) =>
      request<void>('DELETE', `/pipeline-views/${id}`),
    setDefault: (id: string) =>
      request<SavedViewRecord>('POST', `/pipeline-views/${id}/set-default`),
  },
  /** Wave 4 W4.5 — recurring Slack/email pipeline digests. */
  pipelineDigests: {
    list: (signal?: AbortSignal) =>
      request<DigestScheduleRecord[]>('GET', '/pipeline-digests', undefined, { signal }),
    create: (body: CreateDigestScheduleBody) =>
      request<DigestScheduleRecord>('POST', '/pipeline-digests', body),
    update: (id: string, patch: UpdateDigestScheduleBody) =>
      request<DigestScheduleRecord>('PATCH', `/pipeline-digests/${id}`, patch),
    delete: (id: string) =>
      request<void>('DELETE', `/pipeline-digests/${id}`),
    runNow: (id: string) =>
      request<RunNowResponse>('POST', `/pipeline-digests/${id}/run-now`),
  },
  /** Wave 3 W3.2 — named what-if scenarios per deal. */
  scenarios: {
    list: (dealId: string, signal?: AbortSignal) =>
      request<ScenarioRecord[]>(
        'GET',
        `/deals/${dealId}/scenarios`,
        undefined,
        { signal },
      ),
    create: (dealId: string, body: CreateScenarioBody) =>
      request<ScenarioRecord>(
        'POST',
        `/deals/${dealId}/scenarios`,
        body,
      ),
    get: (dealId: string, scenarioId: string, signal?: AbortSignal) =>
      request<ScenarioRecord>(
        'GET',
        `/deals/${dealId}/scenarios/${scenarioId}`,
        undefined,
        { signal },
      ),
    update: (dealId: string, scenarioId: string, patch: UpdateScenarioBody) =>
      request<ScenarioRecord>(
        'PATCH',
        `/deals/${dealId}/scenarios/${scenarioId}`,
        patch,
      ),
    /** Durably toggle a scenario's membership in the IC-memo comparison set
     *  (the "Add to memo" action). Thin wrapper over the PATCH route so the
     *  intent reads clearly at the call site. */
    setInMemo: (dealId: string, scenarioId: string, inMemo: boolean) =>
      request<ScenarioRecord>(
        'PATCH',
        `/deals/${dealId}/scenarios/${scenarioId}`,
        { in_memo: inMemo },
      ),
    delete: (dealId: string, scenarioId: string) =>
      request<ScenarioRecord>(
        'DELETE',
        `/deals/${dealId}/scenarios/${scenarioId}`,
      ),
    run: (dealId: string, scenarioId: string) =>
      request<ScenarioRunResponse>(
        'POST',
        `/deals/${dealId}/scenarios/${scenarioId}/run`,
      ),
    compare: (dealId: string, scenarioIds: string[], signal?: AbortSignal) =>
      request<ScenarioCompareResponse>(
        'POST',
        `/deals/${dealId}/scenarios/compare`,
        { scenario_ids: scenarioIds },
        { signal },
      ),
  },
  /** Wave 4 W4.3 — Activity Feed (per-deal) + Compliance Explorer
   *  (tenant-wide). Surfaces the existing append-only audit log to the
   *  analyst UI so "who changed what when" is one click away. */
  audit: {
    deal: (dealId: string, q: DealAuditQuery = {}, signal?: AbortSignal) => {
      const params = new URLSearchParams();
      if (q.action) params.set('action', q.action);
      if (q.entity_type) params.set('entity_type', q.entity_type);
      if (q.severity) params.set('severity', q.severity);
      if (q.since) params.set('since', q.since);
      if (q.until) params.set('until', q.until);
      if (q.limit != null) params.set('limit', String(q.limit));
      if (q.offset != null) params.set('offset', String(q.offset));
      const qs = params.toString();
      return request<DealAuditResponse>(
        'GET',
        `/deals/${dealId}/audit${qs ? `?${qs}` : ''}`,
        undefined,
        { signal },
      );
    },
    explorer: (q: ExplorerQuery = {}, signal?: AbortSignal) => {
      const params = new URLSearchParams();
      if (q.q) params.set('q', q.q);
      if (q.actor) params.set('actor', q.actor);
      if (q.entity_type) params.set('entity_type', q.entity_type);
      if (q.severity) params.set('severity', q.severity);
      if (q.since) params.set('since', q.since);
      if (q.until) params.set('until', q.until);
      if (q.limit != null) params.set('limit', String(q.limit));
      if (q.offset != null) params.set('offset', String(q.offset));
      const qs = params.toString();
      return request<ExplorerResponse>(
        'GET',
        `/audit/explorer${qs ? `?${qs}` : ''}`,
        undefined,
        { signal },
      );
    },
  },
  /** Wave 4 W4.1 — firm-level Portfolio P&L Library. Tenant-scoped via
   *  the X-Tenant-Id header (mirrors the active Clerk org). The engine
   *  pulls every active entry whose ``chain_scales_covered`` overlaps
   *  the subject deal's chain scale within the 3-year vintage look-back
   *  and feeds the per-ratio median as the portfolio_pnl candidate. */
  portfolioLibrary: {
    list: (q: PortfolioLibraryListQuery = {}, signal?: AbortSignal) => {
      const params = new URLSearchParams();
      if (q.is_active !== undefined) params.set('is_active', String(q.is_active));
      if (q.chain_scale) params.set('chain_scale', q.chain_scale);
      const qs = params.toString();
      const path = qs ? `/portfolio-library?${qs}` : '/portfolio-library';
      return request<PortfolioLibraryEntry[]>('GET', path, undefined, { signal });
    },
    create: (body: CreatePortfolioLibraryEntryBody) =>
      request<PortfolioLibraryEntry>('POST', '/portfolio-library', body),
    get: (id: string, signal?: AbortSignal) =>
      request<PortfolioLibraryEntry>(
        'GET',
        `/portfolio-library/${id}`,
        undefined,
        { signal },
      ),
    update: (id: string, patch: UpdatePortfolioLibraryEntryBody) =>
      request<PortfolioLibraryEntry>(
        'PATCH',
        `/portfolio-library/${id}`,
        patch,
      ),
    deactivate: (id: string) =>
      request<PortfolioLibraryEntry>(
        'POST',
        `/portfolio-library/${id}/deactivate`,
      ),
    activate: (id: string) =>
      request<PortfolioLibraryEntry>(
        'POST',
        `/portfolio-library/${id}/activate`,
      ),
    delete: (id: string) =>
      request<PortfolioLibraryEntry>('DELETE', `/portfolio-library/${id}`),
    upload: (form: FormData) =>
      request<PortfolioLibraryEntry>(
        'POST',
        '/portfolio-library/upload',
        undefined,
        { formData: form },
      ),
  },
};

// ─── Ask / Researcher ───────────────────────────────────────────────
// Mirrors AskResponse in apps/worker/app/api/dossier.py.

export interface AskCitationResult {
  document_id: string | null;
  page: number | null;
  field: string | null;
  excerpt: string | null;
  /** FON-120 — set when the answer rests on the Methodology block rather
   *  than a document: the section id (`/methodology#<id>`). */
  methodology_section?: string | null;
}

export interface AskAnswerResult {
  deal_id: string;
  question: string;
  answer: string;
  citations: AskCitationResult[];
  confidence: number;
  note: string | null;
}

// ─── Analysis ───────────────────────────────────────────────────────
// Mirrors apps/worker/app/api/analysis.py VarianceReportResponse shape.

/** FON-54a — one raw broker-field comparison folded into a consolidated flag. */
export interface VarianceRawFieldResult {
  field: string;
  rule_id?: string | null;
  severity: string;
  actual?: number | null;
  broker?: number | null;
  delta?: number | null;
  delta_pct?: number | null;
  source_page?: number | null;
  /** FON-54a input honesty: where the row came from / what was done to it. */
  source_doc_type?: string | null;
  source_document?: string | null;
  unit_note?: string | null;
  /** Set ⇒ the row was NOT admitted as the broker's claim (and why). */
  excluded_reason?: string | null;
  /** |delta_pct| beyond the plausibility guard — not on the same basis. */
  basis_mismatch?: boolean;
}

/**
 * FON-54a — what a dollar delta on a flag *is*. Only `'noi'` (NOI / GOP
 * concepts) may be read as an estimated NOI impact; a revenue- or
 * expense-line delta is never printed as an NOI impact.
 */
export type VarianceImpactBasis = 'noi' | 'revenue' | 'expense' | 'other';

export interface VarianceFlagResult {
  field: string;
  rule_id: string | null;
  /** Title-cased severity per fondok_schemas Severity enum. */
  severity: 'Critical' | 'Warn' | 'Info' | string;
  actual: number | null;
  broker: number | null;
  delta: number | null;
  delta_pct: number | null;
  source_page: number | null;
  note: string | null;
  /** FON-54a consolidation (additive; absent on older worker builds). */
  concept?: string | null;
  concept_label?: string | null;
  impact_basis?: VarianceImpactBasis | null;
  raw_fields?: VarianceRawFieldResult[];
  source_doc_type?: string | null;
  source_document?: string | null;
  unit_note?: string | null;
  /** Every admitted row failed the plausibility guard — "Basis mismatch — needs review". */
  basis_mismatch?: boolean;
  /** FON-22 — the statement the actual is from (the one the model uses). */
  actual_source?: string | null;
  /** FON-22 — "derived: RevPAR × 132 keys × 366 days; …" when the actual is
   *  computed from stated lines rather than stated itself. */
  actual_basis?: string | null;
}

export interface VarianceReportResult {
  deal_id: string;
  flags: VarianceFlagResult[];
  critical_count: number;
  warn_count: number;
  info_count: number;
  /** Set when no flags can be computed yet (e.g. only one of broker/T-12 is extracted). */
  note: string | null;
}

// ─── Returns preview — FON-68 step 3 ────────────────────────────────
// Ephemeral, non-persisting sandbox behind the Returns tab's Live
// Assumptions card. Mirrors apps/worker/app/api/model.py
// ``POST /deals/{id}/engines/returns/preview``. Never writes engine_outputs.

export interface ReturnsPreviewBody {
  /** Slider overrides: exit_cap_rate, revpar_growth, hold_years, ltv,
   *  interest_rate. Only recognized keys are applied server-side. */
  overrides?: Record<string, number>;
  /** FON-69 — an unsaved scenario's full override map, routed server-side
   *  exactly as a saved scenario's run routes it (every catalog key), so the
   *  editor's Preview equals the full run for the same overrides. */
  scenario_overrides?: Record<string, unknown>;
  include_sensitivity?: boolean;
}

export interface ReturnsPreviewResponse {
  deal_id: string;
  levered_irr: number | null;
  unlevered_irr: number | null;
  equity_multiple: number | null;
  year_one_coc: number | null;
  exit_value: number | null;
  net_proceeds: number | null;
  dscr_y1: number | null;
  hold_years: number | null;
  exit_cap_rate: number | null;
  /** The loan the sandbox ran on: `loan_amount` is what the capital engine
   *  sized (what the returns engine levered), `total_debt` the debt engine's
   *  whole stack. Equal on a senior-only deal. */
  loan_amount?: number | null;
  total_debt?: number | null;
  /** The rest of the Returns Summary headline under the sandbox case. */
  avg_coc?: number | null;
  total_capital?: number | null;
  noi_by_year?: number[] | null;
  cash_flows?: number[] | null;
  /** FON-118 — the sandbox case's own returns by exit year, so a dragged hold
   *  slider shows its own table. Absent on a worker build that predates it. */
  exit_schedule?: ReturnsExitScheduleRow[] | null;
  /** Serialized sensitivity engine grid — present only when requested. */
  sensitivity: Record<string, unknown> | null;
}

// ─── Pricing — Wave 2 P2.8 ──────────────────────────────────────────
// Mirrors apps/worker/app/api/analysis.py pricing endpoints.

export interface PricingSensitivityBody {
  target_irr?: number;
  target_em?: number;
  cap_axis?: number[];
  noi_axis?: number[];
}

export interface PricingSensitivityCell {
  exit_cap_pct: number;
  noi_multiplier: number;
  levered_irr: number;
  equity_multiple: number;
  going_in_cap_rate: number;
  dscr_y1: number;
  breaches_dscr_floor: boolean;
}

export interface PricingSensitivityResponse {
  deal_id: string;
  base_exit_cap_pct: number;
  base_stabilized_noi: number;
  cells: PricingSensitivityCell[];
  breakeven_exit_cap_pct: number | null;
  breakeven_noi_multiplier: number | null;
}

/** FON-68 — both hurdles optional with NO default: an omitted field is read
 *  from the deal's Investment Profile (`target_irr` / `target_moic`). When
 *  neither the body nor the deal carries a target the worker answers 422
 *  ("No return target set — …") instead of inventing one. */
export interface PricingMaxPriceBody {
  target_irr?: number | null;
  target_em?: number | null;
}

/** Outcome of one bisection: `unreachable` = no price ≥ 50% of the basis
 *  clears the hurdle; `above_ceiling` = it clears even at 2× the basis;
 *  `not_requested` = that hurdle is unset. */
export type PricingSolveStatus = 'converged' | 'unreachable' | 'above_ceiling' | 'not_requested';
export type PricingTargetSource = 'deal' | 'request' | 'mixed';

/** R-051 — one priced summary (asking or bidding). Null = not computed. */
export interface PriceScenario {
  purchase_price: number | null;
  price_per_key: number | null;
  /** Equity + loan at this price (the deal re-sized at this price: loan by its own sizing rule). */
  total_capitalization: number | null;
  equity: number | null;
  /** Price-invariant; null on a scenario that was not priced. */
  renovation: number | null;
  levered_irr: number | null;
  unlevered_irr: number | null;
  equity_multiple: number | null;
}

/** R-051 — GET /analysis/{id}/pricing/asking-vs-bid. */
export interface AskingVsBidResponse {
  deal_id: string;
  target_irr: number | null;
  model_purchase_price: number;
  model_price_source: string;
  om_asking_price: number | null;
  asking_price_source: 'om_asking_price' | 'model_purchase_price';
  asking_price_label: string;
  /** True when the asking price IS the modeled price — the canonical run's
   *  figures stand for the Asking set. */
  asking_is_model_price: boolean;
  asking: PriceScenario;
  bidding: PriceScenario;
  bid_status: 'converged' | 'no_target' | 'unreachable' | 'above_ceiling' | 'not_available';
  bid_message: string | null;
  /** Why the asking set carries no returns (the deal cannot be re-priced). */
  asking_message?: string | null;
  bid_vs_asking: number | null;
  rooms: number | null;
}

/** R-073 — one figure inside a bridge leg, with the engine field it reads. */
export interface InvestmentBridgeComponent {
  label: string;
  value: number;
  source: string;
}

export type InvestmentBridgeLegKey = 'acquisition' | 'renovation' | 'operations' | 'financing' | 'exit';

export interface InvestmentBridgeLeg {
  key: InvestmentBridgeLegKey;
  label: string;
  /** Null when unavailable (or the deal has no such item) — never zero. */
  value: number | null;
  status: 'ok' | 'none' | 'unavailable';
  formula: string;
  components: InvestmentBridgeComponent[];
  reason: string | null;
}

/** R-073 — GET /deals/{id}/engines/investment-bridge. */
export interface InvestmentBridgeResponse {
  deal_id: string;
  available: boolean;
  reason: string | null;
  equity_invested: number | null;
  equity_invested_source: string;
  equity_returned: number | null;
  equity_returned_source: string;
  equity_profit: number | null;
  hold_years: number | null;
  legs: InvestmentBridgeLeg[];
  unavailable: string[];
  computed_equity_returned: number | null;
  residual: number | null;
  reconciles: boolean;
}

export interface PricingMaxPriceResponse {
  deal_id: string;
  target_irr: number | null;
  target_em: number | null;
  target_source: PricingTargetSource;
  /** Solved price per constraint — null unless that search converged. */
  max_price_for_irr: number | null;
  max_price_for_em: number | null;
  /** The offerable headline: lower of the converged requested prices. */
  max_price: number | null;
  binding_constraint: 'irr' | 'em' | 'both';
  irr_status: PricingSolveStatus;
  em_status: PricingSolveStatus;
  final_price_per_key: number;
  /** Context from the same returns input the solver bisected on. */
  base_purchase_price: number;
  rooms: number | null;
  exit_cap_rate: number;
  ltv: number;
  interest_rate: number;
  hold_years: number;
  iters: number;
}

/** FON-68 — max purchase price per (exit cap × NOI growth) cell. Axes are
 *  absolute; omitted → ±100bp exit cap / ±2pp NOI growth around the deal's
 *  base assumptions. ≤ 25 cells (≤ 5 per axis). */
export interface PricingMaxPriceGridBody {
  target_irr?: number | null;
  target_em?: number | null;
  cap_axis?: number[];
  noi_growth_axis?: number[];
}

export interface PricingMaxPriceGridCell {
  exit_cap_pct: number;
  noi_growth_pct: number;
  max_price_for_irr: number | null;
  max_price_for_em: number | null;
  /** Lower of the converged prices — null = no price clears the hurdles here. */
  max_price: number | null;
  binding_constraint: 'irr' | 'em' | 'both';
  irr_status: PricingSolveStatus;
  em_status: PricingSolveStatus;
  price_per_key: number | null;
  is_base: boolean;
}

export interface PricingMaxPriceGridResponse {
  deal_id: string;
  target_irr: number | null;
  target_em: number | null;
  target_source: PricingTargetSource;
  base_exit_cap_pct: number;
  base_noi_growth_pct: number;
  base_purchase_price: number;
  rooms: number | null;
  cap_axis: number[];
  noi_growth_axis: number[];
  cells: PricingMaxPriceGridCell[];
}

export interface PricingLOIBody {
  target_irr?: number;
  target_em?: number;
  buyer?: string;
  seller?: string;
  earnest_money_pct?: number;
  due_diligence_days?: number;
  closing_days_from_pa?: number;
  financing_contingency?: string;
  exclusivity_days?: number;
  representation?: string;
  valid_until?: string;
  contingencies?: string[];
  proposed_price_override?: number;
}

export interface PricingLOIResponse {
  deal_id: string;
  buyer: string;
  seller: string;
  asset_name: string;
  asset_address: string;
  rooms: number;
  proposed_price: number;
  proposed_price_per_key: number;
  earnest_money_pct: number;
  deposit_at_pa: number;
  due_diligence_days: number;
  closing_days_from_pa: number;
  financing_contingency: string;
  exclusivity_days: number;
  representation: string;
  valid_until: string;
  contingencies: string[];
  rendered_markdown: string;
}

// ─── Comparable Sales (Wave 3 W3.1) ─────────────────────────────────
// Mirrors apps/worker/app/api/deals.py CompSalesSetOut.

export interface CompTransactionRow {
  property_name: string | null;
  city: string | null;
  state: string | null;
  sale_date: string | null;
  keys: number | null;
  sale_price_usd: number | null;
  sale_price_per_key_usd: number | null;
  noi_usd: number | null;
  cap_rate_pct: number | null;
  chain_scale: string | null;
  brand_family: string | null;
  flag: string | null;
  /** FON-72 — BUYER / SELLER columns from the design comps table. */
  buyer: string | null;
  seller: string | null;
  source_document_id: string;
  source_page_number: number | null;
  note: string | null;
  transaction_id: string | null;
}

export interface CompSalesSetResponse {
  deal_id: string;
  transactions: CompTransactionRow[];
  total_count: number;
  derived_cap_rate_median: number | null;
  derived_cap_rate_weighted: number | null;
  derived_cap_rate_method: 'median' | 'weighted' | 'none';
  weighting_notes: string[];
  coverage_quality: 'high' | 'medium' | 'low';
  subject_market: string | null;
  subject_chain_scale: string | null;
  lookback_years: number;
}

// ─── Transaction Comps ──────────────────────────────────────────────
// Mirrors apps/worker/app/api/market.py TransactionCompsResponse.

export interface TransactionCompEntry {
  name: string;
  market: string | null;
  sale_date: string | null;
  keys: number | null;
  sale_price_usd: number | null;
  price_per_key_usd: number | null;
  cap_rate_pct: number | null;
  buyer_name: string | null;
  buyer_type: string | null;
  /** FON-72 Market Tab — SELLER column. Null (renders "—") when the OM row
   *  doesn't disclose a seller. */
  seller: string | null;
  /** R-064 — ownership interest conveyed, only when the OM states it.
   *  Null renders "—"; never inferred. Optional for older workers. */
  interest?: 'Fee Simple' | 'Ground Lease' | null;
  source_document_id: string | null;
  source_page: number | null;
}

/** E-020 — disclosed comp cap rates (percent, 7.25 = 7.25%). */
export interface CompCapRateRange {
  low_pct: number;
  high_pct: number;
  median_pct: number;
  n: number;
}

export interface TransactionCompsResult {
  deal_id: string;
  comps: TransactionCompEntry[];
  median_price_per_key: number | null;
  median_cap_rate_pct: number | null;
  /** E-020 — null when fewer than two comps disclose a cap rate. */
  cap_rate_range?: CompCapRateRange | null;
  note: string | null;
}

// ─── Debt fees + covenants (FON-72) ─────────────────────────────────
// Additive fields on the `debt` engine output (read via getEngineField).
// Mirrors apps/worker/app/engines/debt.py DebtEngineOutputExt.

/** One covenant test with its live Current reading + Headroom vs threshold.
 *  LTV/LTC are ceilings (kind='max'); DSCR/debt_yield are floors (kind='min').
 *  headroom is signed room toward a breach: max → threshold−current,
 *  min → current−threshold. All null when the metric can't be computed yet. */
export interface DebtCovenantStatus {
  name: 'ltv' | 'ltc' | 'dscr' | 'debt_yield';
  label: string;
  kind: 'max' | 'min';
  current: number | null;
  threshold: number | null;
  headroom: number | null;
  passes: boolean | null;
}

/** Additive fee/covenant fields on the debt engine output. Not a full mirror
 *  of DebtEngineOutputExt — just the FON-72 Wave-0 additions the Debt tab reads
 *  so it stops hardcoding fees + covenants. */
export interface DebtEngineOutputExtras {
  /** FON-63 (Wave 2) — the interest-only stub (months before principal
   *  starts) the senior schedule actually ran on; the full term when the loan
   *  is interest-only throughout. Pairs with `interest_rate` /
   *  `amortization_years`, which echo the RESOLVED senior tranche (analyst
   *  Debt-tab edits included), not the deal seed. */
  interest_only_months: number | null;
  /** Senior tranche fee percentages (0..10 percent, e.g. 1.0 = 1.00%). */
  origination_fee_pct: number | null;
  exit_fee_pct: number | null;
  /** Fee dollars aggregated across priced tranches. */
  origination_fee_usd: number | null;
  exit_fee_usd: number | null;
  /** LTV / LTC / DSCR / debt-yield covenants with current + headroom. */
  covenants: DebtCovenantStatus[];
  /** FON-72 follow-up — refinance detail (all null on a single-phase deal).
   *  Every value is one the refi model already computed. */
  refi_value_at_refinance: number | null;
  /** Sizing LTV when LTV-sized, else implied proceeds ÷ value (fraction). */
  refi_ltv: number | null;
  refi_new_loan_proceeds: number | null;
  refi_existing_balance_repaid: number | null;
  refi_new_interest_rate: number | null;
  refi_financing_costs: number | null;
  /** FON-72 follow-up — entry credit metrics alias the Year-1 metrics. The
   *  stabilized pair are the stabilized-year metrics (first year occupancy
   *  reaches the stabilized assumption, else the NOI plateau); null only when
   *  no stabilized year can be determined. */
  entry_debt_yield: number | null;
  entry_dscr: number | null;
  stabilized_debt_yield: number | null;
  stabilized_dscr: number | null;
  /** FON-72 follow-up — Completion Guarantee covenant status (qualitative).
   *  Analyst-set via the debt.completion_guarantee override; null → "—". */
  completion_guarantee: 'required' | 'in_place' | 'not_required' | null;
}

// ─── Negative NOI (FON-63) + exit NOI basis (FON-44, R-059) ─────────
// Additive fields. Runs persisted before these shipped carry none of them, so
// every reader treats them as optional and degrades to the prior rendering.

/** One annual debt-schedule row's FON-63 additions. `dscr` is null when NOI
 *  ≤ 0 or there is no debt service (DSCR not meaningful — render "N/A");
 *  `shortfall_usd` is the debt service NOI did not cover (0 when covered). */
export interface DebtYearNoiFields {
  year: number;
  dscr: number | null;
  shortfall_usd?: number;
}

/** FON-63 negative-NOI summary on the debt engine output. */
export interface DebtNoiShortfallExtras {
  /** Σ shortfall_usd across the schedule. */
  total_shortfall_usd?: number;
  /** 1-based years whose NOI is negative. Absent on older runs. */
  negative_noi_years?: number[];
  /** The engine's one-line warning; rendered verbatim when present. */
  noi_warning?: string | null;
  /** The loan matures before the sale (term < hold) and no refinance
   *  replaces it; the engine's one sentence, rendered verbatim on Debt. */
  maturity_warning?: string | null;
  /** A refinance the model does not run (set in or after the sale year);
   *  rendered verbatim as a warning. */
  refi_warning?: string | null;
  /** A refinance short of the balance retired + costs: the shortfall is
   *  charged to equity at the refinance; the engine's factual sentence. */
  refi_equity_note?: string | null;
  /** The equity that refinance needs (0 for a cash-out refinance). */
  refi_equity_contribution?: number;
  /** The retired senior's exit fee, paid at the refinance. */
  refi_exit_fee_usd?: number | null;
}

/** FON-44 — which NOI the reversion capitalizes. `sale_year` (FON-118) is
 *  the exit year's own Cash NOI, not grown. */
export type ExitNoiBasis = 'forward_12m' | 'stabilized' | 'sale_year' | 'override';

/** The analyst-selectable subset, saved as `field_overrides.exit_noi_basis`. */
export type ExitNoiBasisChoice = Exclude<ExitNoiBasis, 'override'>;

/** One row of the returns engine's schedule by exit year (FON-118 / FON-44).
 *  Mirrors `fondok_schemas.underwriting.ExitYearReturn` field-for-field. A
 *  `not_available` row carries `reason` (+ `reason_detail`) and null figures —
 *  it is rendered as a dash with the reason, never as 0. */
export interface ReturnsExitScheduleRow {
  /** 1..hold; null for an off-cycle selected row (a mid-year disposition). */
  exit_year: number | null;
  exit_month: number;
  /** The deal's own exit — the headline. */
  is_selected: boolean;
  is_peak_levered: boolean;
  status: 'computed' | 'not_available';
  /** A `ReasonCode`; typed loosely so a code this bundle's registry predates
   *  still renders (as its raw code) rather than failing the row. */
  reason: ReasonCode | string | null;
  reason_detail: string | null;
  exit_noi_basis: ExitNoiBasis | null;
  exit_noi_period_label: string;
  terminal_noi: number | null;
  gross_sale_price: number | null;
  selling_costs: number | null;
  transfer_tax: number | null;
  loan_payoff: number | null;
  /** Lender exit fees this sale paid (inside net_proceeds). Absent on older runs. */
  loan_exit_fee?: number | null;
  refi_included: boolean;
  net_proceeds: number | null;
  levered_irr: number | null;
  unlevered_irr: number | null;
  equity_multiple: number | null;
}

/** FON-44 / FON-118 additions on the returns engine output. */
export interface ReturnsExitNoiExtras {
  exit_noi_basis?: ExitNoiBasis;
  /** The basis AND the period, e.g. "forward 12-month, Year 6". */
  exit_noi_period_label?: string;
  /** Every projection year-end evaluated as a sale date, plus the selected
   *  exit when it is off-cycle. Absent on a run that predates it. */
  exit_schedule?: ReturnsExitScheduleRow[];
  /** The headline's exit, so no consumer derives "Exit Year = hold". */
  selected_exit_month?: number | null;
  /** Null when the selected exit is off-cycle (not a projection year-end). */
  selected_exit_year?: number | null;
  /** Max levered IRR among computed rows (earliest on ties); null if none. */
  peak_levered_exit_year?: number | null;
}

/** One priced/pending tranche in the debt stack (subset the Debt tab reads).
 *  Mirrors apps/worker/app/engines/tranche_stack.py TrancheResult. */
export interface DebtTrancheResult {
  kind: string;
  rate_type: string;
  all_in_rate: number | null;
  /** FON-72 follow-up — floating-rate build-up echoed from the input tranche.
   *  All null on a fixed-rate tranche (no benchmark → the tab renders "—"). */
  benchmark_name: string | null;
  benchmark_rate: number | null;
  spread: number | null;
}

// ─── Partnership dollar waterfall (FON-72) ──────────────────────────
// Additive fields on the `partnership` engine output (read via getEngineField).
// Mirrors apps/worker/app/engines/partnership.py PartnershipOutputExt.

/** One row of the "Allocation of Projected Proceeds" dollar waterfall. */
export interface PartnershipTierAllocation {
  label: string;
  kind: 'return_of_capital' | 'preferred' | 'catch_up' | 'promote';
  gp_amount: number;
  lp_amount: number;
  total_amount: number;
}

/** Additive dollar-waterfall fields on the partnership engine output. */
export interface PartnershipOutputExtras {
  /** Per-tier dollar allocation; Σ total_amount === total_distributable. */
  tier_allocations: PartnershipTierAllocation[];
  /** Total cash distributed to both partners (the reconcile target). */
  total_distributable: number;
  /** True when the tier totals reconcile to total_distributable. */
  reconciles: boolean;
  /** GP catch-up dollars (0 unless the deal opts into a catch-up). */
  catch_up_amount: number;
  /** FON-66 — the calendar the waterfall ran on: `monthly` whenever the Returns
   *  engine published its levered monthly series (partner IRRs share the deal
   *  IRR's timing), `annual` as the fallback. Absent on runs predating it. */
  period?: 'annual' | 'monthly';
  /** The deal year (1-based row of `gp_cash_flows` / `lp_cash_flows`) the sale
   *  lands in. On a monthly run with an off-cycle exit the roll-up keeps one
   *  row per hold year with zeros after the sale, so this — not the last row —
   *  is the exit. Absent on runs predating it (the tab then takes the last row
   *  that carries cash). */
  exit_year?: number | null;
  /** The monthly GP stream the monthly IRR is solved on (index 0 = close);
   *  empty on an annual run. `gp_cash_flows` is its deal-year roll-up on the
   *  Returns engine's year boundaries, one row per year of the annual series. */
  gp_cash_flows_monthly?: number[];
  /** The monthly LP stream (index 0 = close); empty on an annual run. */
  lp_cash_flows_monthly?: number[];
  /** FON-131 — GROSS partner streams by deal year (same rows as
   *  `gp_cash_flows` / `lp_cash_flows`, the close draw excluded): what each
   *  partner paid in (deficit draws and capital calls) and what the waterfall
   *  paid out, each >= 0. Row by row, distributions less contributions equals
   *  the net stream. Absent on runs predating them: the tab then splits the
   *  net stream by sign, and the stale-run notice suggests a re-run. */
  gp_gross_contributions?: number[];
  lp_gross_contributions?: number[];
  gp_gross_distributions?: number[];
  lp_gross_distributions?: number[];
  /** FON-141 — the deal-level equity multiple that ties to this output's own
   *  totals: `total_distributable ÷ total_contributions`. The Partnership
   *  tab's deal-level MOIC. Not the Returns `equity_multiple` (struck on the
   *  deal's cash flow to equity before the partnership split). Null when nothing was
   *  contributed; absent on runs predating it. */
  deal_equity_multiple?: number | null;
  /** The rule the engine split the promote tiers by, stamped on every run
   *  (`'pari_passu'`). Absent on a run saved before the stamp: that run was
   *  split by class and keeps the earlier wording until it is re-run. */
  waterfall_convention?: 'pari_passu' | null;
}

// ─── Document Coverage (ROADMAP #7) ─────────────────────────────────
// Mirrors apps/worker/app/api/documents.py DocumentCoverageResponse.

export type CoverageGapType =
  | 'year_missing'
  | 'month_partial'
  | 'annual_no_detail'
  | 'summary_only';

/** Worker emits lowercase ``error|warn|info``. */
export type CoverageGapSeverity = 'error' | 'warn' | 'info';

export interface CoverageGap {
  gap_type: CoverageGapType | string;
  year: number;
  message: string;
  severity: CoverageGapSeverity | string;
  months_missing: number[] | null;
  dismissible: boolean;
}

export interface CoverageDoc {
  doc_id: string | null;
  doc_type: string | null;
  period_type: string | null;
  period_ending: string | null;
}

export interface CoverageResponse {
  deal_id: string;
  /** year → contributing docs (object keys are stringified ints on the wire). */
  year_coverage: Record<string, CoverageDoc[]>;
  gaps: CoverageGap[];
  lookback_years: number;
}

// ─── Broker Questions (ROADMAP #4) ──────────────────────────────────
// Mirrors apps/worker/app/api/analysis.py BrokerQuestionOut + UpdateStateBody.

export type BrokerQuestionState =
  | 'pending'
  | 'dismissed'
  | 'sent'
  | 'answered';

export type BrokerQuestionSeverity = 'CRITICAL' | 'WARN' | 'INFO';

export interface BrokerQuestion {
  id: string;
  deal_id: string;
  line_item: string;
  period_key: string;
  variance_pct: number;
  actual_prior: number | null;
  actual_current: number | null;
  threshold_pct: number;
  severity: BrokerQuestionSeverity;
  question_text: string;
  state: BrokerQuestionState;
  dismissal_reason: string | null;
  broker_response: string | null;
  created_at: string;
  updated_at: string;
}

export interface BrokerQuestionPatchBody {
  next_state: BrokerQuestionState;
  dismissal_reason?: string;
  broker_response?: string;
}

// ─── Broker Q&A re-ingestion (Wave 1 #5) ──────────────────────────────
//
// Mirrors:
//   - apps/worker/app/api/analysis.BrokerQAPairOut
//   - apps/worker/app/api/analysis.ProposedOverrideOut
//   - apps/worker/app/api/analysis.SubmitBrokerResponseBody
//   - apps/worker/app/api/analysis.ApplyOverridesBody
//
// Wire-shape only — UI helpers (verdict tone, badge label, etc.) live
// next to the QAResolutionInline component, not here.

export type BrokerQAVerdict =
  | 'resolved'
  | 'partially_resolved'
  | 'still_concerning';

export type ProposedOverrideConfidence = 'high' | 'medium' | 'low';

export interface ProposedOverride {
  field_path: string;
  value: number | string;
  rationale: string;
  confidence: ProposedOverrideConfidence;
}

export interface BrokerQAPair {
  id: string;
  deal_id: string;
  tenant_id: string;
  broker_question_id: string;
  analyst_question: string;
  broker_response: string;
  resolver_verdict: BrokerQAVerdict | null;
  resolver_summary: string | null;
  proposed_overrides: ProposedOverride[];
  /** ``null`` = pending decision; ``[]`` = analyst reviewed + skipped all;
   *  non-empty list = chosen subset that landed in
   *  ``deals.field_overrides``. */
  applied_overrides: ProposedOverride[] | null;
  audit_note: string | null;
  created_at: string;
  updated_at: string;
}

export interface SubmitBrokerResponseBody {
  broker_question_id: string;
  broker_response: string;
}

export interface ApplyOverridesBody {
  override_indexes_to_apply: number[];
}

// ─── Comp Set Drift (ROADMAP #8) ────────────────────────────────────
// Mirrors apps/worker/app/services/comp_set_drift.CompSetDriftReportOut.

export interface CompSetEntry {
  name: string;
  keys: number | null;
}

export interface CompSetUncertainMatch {
  from_name: string;
  to_name: string;
  /** 0–1, ≥ 0.80 by construction. */
  similarity: number;
}

export interface CompSetDrift {
  year_from: number;
  year_to: number;
  added: CompSetEntry[];
  removed: CompSetEntry[];
  unchanged: CompSetEntry[];
  uncertain_matches: CompSetUncertainMatch[];
}

export interface CompSetDriftResponse {
  deal_id: string;
  drifts: CompSetDrift[];
}

// ─── Historical Baseline (Wave 2 P2.6) ──────────────────────────────
// Mirrors apps/worker/app/api/documents.py HistoricalBaselineResponse +
// HistoricalYearOut + YoYDeltaOut. Sam's June 2026 ask: "Institutional
// IC analysts will not approve a deal without seeing the multi-year
// trend." Every numeric is ``number | null`` — null means the
// extractor didn't ship that line (UI renders an em-dash).
export interface HistoricalYear {
  fiscal_year: number;
  occupancy: number | null;
  adr: number | null;
  revpar: number | null;
  rooms_revenue: number | null;
  fnb_revenue: number | null;
  /** Other Operated Departments + Miscellaneous Income (Wave 5). */
  other_revenue: number | null;
  other_operated_revenue?: number | null;
  misc_income?: number | null;
  total_revenue: number | null;
  rooms_dept_expense: number | null;
  fnb_dept_expense: number | null;
  other_dept_expense: number | null;
  /** A&G + sales/mkt + utilities + prop_ops + info/telecom. */
  undistributed: number | null;
  gop: number | null;
  /** mgmt fee + FF&E reserve + property tax + insurance + rent + other
   *  non-operating expense (Wave 5). */
  fixed_expenses: number | null;
  ffe_reserve?: number | null;
  rent?: number | null;
  other_nonop_expense?: number | null;
  /** Non-operating income signed by the statement's own convention; null when
   *  ``nonop_income_basis`` is ``unresolved``. */
  nonop_income?: number | null;
  nonop_income_basis?: 'income_positive' | 'expense_signed' | 'zero' | 'unresolved' | null;
  noi: number | null;
  source_document_ids: string[];
}

export interface YoYDelta {
  line: string;
  year: number;
  value: number;
  yoy_abs: number | null;
  /** Signed decimal — ``-0.05`` = down 5%. ``null`` for the first
   *  year of the series (no prior to compare). The walk is sorted by
   *  ``abs(yoy_pct) DESC`` with ``null`` entries pushed to the end. */
  yoy_pct: number | null;
}

export interface HistoricalBaselineResponse {
  deal_id: string;
  years: HistoricalYear[];
  /** Missing fiscal years between min and max (inclusive). */
  gaps: number[];
  look_back_years: number;
  /** ``years.length / look_back_years`` — UI hides the panel at 0. */
  coverage_pct: number;
  /** YoY walk projection; biggest abs(yoy_pct) first. */
  walk: YoYDelta[];
}

// ─── STR Forward Forecast (Wave 3 W3.3) ─────────────────────────────
// Mirrors apps/worker/app/api/documents.py _STRForecastResultOut.

export type STRForecastScenarioName = 'downside' | 'base' | 'upside';

export interface STRMonth {
  /** YYYY-MM. */
  period: string;
  /** 0..1 (NOT a percent). */
  occupancy: number;
  adr: number;
  revpar: number;
  comp_set_revpar: number;
  /** subject revpar / comp_set_revpar. */
  revpar_index: number;
  /** True for ingested STR Trend rows, False for forecast rows. */
  is_historical: boolean;
}

export interface STRForecastScenario {
  name: STRForecastScenarioName;
  revpar_cagr_pct: number;
  revpar_index_target: number;
  occupancy_floor: number;
  /** Multiplier on trailing-12 ADR. */
  adr_floor: number;
  notes: string[];
}

export interface STRForecastResponse {
  deal_id: string;
  historical_months: STRMonth[];
  /** Keyed by scenario name → 24 forward months. */
  forecast_months: Record<string, STRMonth[]>;
  scenario_settings: STRForecastScenario[];
  coverage_quality: 'high' | 'medium' | 'low';
}

export interface STRForecastScenarioOverride {
  name: STRForecastScenarioName;
  revpar_cagr_pct?: number;
  revpar_index_target?: number;
  occupancy_floor?: number;
  adr_floor?: number;
  notes?: string[];
}

export interface STRForecastScenariosRequest {
  scenarios: STRForecastScenarioOverride[];
}

// ─── Due Diligence ──────────────────────────────────────────────────
// Mirrors apps/worker/app/api/due_diligence.py shapes.

export type DueDiligencePriority = 'high' | 'medium' | 'low';
export type DueDiligenceCategory =
  | 'revenue'
  | 'expenses'
  | 'operations'
  | 'market'
  | 'capex';
export type DueDiligenceStatus = 'pending' | 'sent' | 'answered';

export interface DueDiligenceQuestion {
  id: string;
  deal_id: string;
  question: string;
  narrative: string;
  priority: DueDiligencePriority;
  category: DueDiligenceCategory;
  source: string;
  supporting_metric_key: string | null;
  supporting_metric_value: string | null;
  status: DueDiligenceStatus;
  created_at: string;
  sent_at: string | null;
}

export interface DueDiligencePacket {
  deal_id: string;
  questions: DueDiligenceQuestion[];
  total: number;
  high_priority: number;
  pending: number;
  answered: number;
  note: string | null;
}

// ─── Deal completeness (Wave 1 #1) ──────────────────────────────────
// Mirrors apps/worker/app/api/documents.py CompletenessResponse.

export interface CompletenessCategory {
  /** Stable id — matches WizardCategory above. */
  id: WizardCategory;
  /** Display label ("Offering Memorandum", "Property Taxes", …). */
  label: string;
  /** At least one document of any matching doc_type has been uploaded. */
  covered: boolean;
  /** Total document count contributing to this category. */
  doc_count: number;
  /** Categories with ``required_for_ic=false`` count as Recommended
   *  rather than Missing — currently only Surveys & Reviews. */
  required_for_ic: boolean;
}

/** FON-31 Tier 1 — the minimum-to-run-the-model gate. The engines only
 *  need Financials (a T-12 OR any Annual / YTD / Monthly P&L) to produce
 *  an underwrite; everything else sharpens it but doesn't block a run. */
export interface ModelGate {
  met: boolean;
  /** Which financial bucket cleared the gate ('t12' | 'historical_pnl'),
   *  or null when unmet. Prefers 't12' when both are present. */
  satisfied_by: WizardCategory | null;
}

export interface CompletenessResponse {
  deal_id: string;
  /** 0-100 percent over the 10 required-for-IC categories (Surveys
   *  excluded). Rounded server-side. */
  completeness_pct: number;
  /** FON-31 — convenience mirror of ``model_gate.met``. */
  can_run_model: boolean;
  /** FON-31 — the run-the-model gate (Tier 1). */
  model_gate: ModelGate;
  categories: CompletenessCategory[];
}
