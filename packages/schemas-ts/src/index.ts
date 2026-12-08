import { z } from "zod";

// ─────────────────────────── Common ───────────────────────────

export const Severity = z.enum(["Critical", "Warn", "Info"]);
export type Severity = z.infer<typeof Severity>;

export const Risk = z.enum(["Low", "Medium", "High"]);
export type Risk = z.infer<typeof Risk>;

export const TenantScoped = z.object({
  tenant_id: z.string().min(1),
});
export type TenantScoped = z.infer<typeof TenantScoped>;

export const Money = z.object({
  amount: z.number(),
  currency: z.string().regex(/^[A-Z]{3}$/).default("USD"),
});
export type Money = z.infer<typeof Money>;

export const ModelCall = z.object({
  model: z.string(),
  input_tokens: z.number().int(),
  output_tokens: z.number().int(),
  cost_usd: z.number(),
  trace_id: z.string(),
  started_at: z.string().datetime(),
  completed_at: z.string().datetime(),
  cache_creation_input_tokens: z.number().int().nonnegative().default(0),
  cache_read_input_tokens: z.number().int().nonnegative().default(0),
  agent_name: z.string().nullable().optional(),
});
export type ModelCall = z.infer<typeof ModelCall>;

// ─────────────────────────── Confidence ───────────────────────────

export const ConfidenceReport = z.object({
  overall: z.number().min(0).max(1),
  by_field: z.record(z.string(), z.number().min(0).max(1)).default({}),
  low_confidence_fields: z.array(z.string()).default([]),
  requires_human_review: z.boolean().default(false),
});
export type ConfidenceReport = z.infer<typeof ConfidenceReport>;

// ─────────────────────────── Deal ───────────────────────────

// Wave 5 — the seven-status lifecycle (mirrors fondok_schemas.DealStatus).
// Draft / In Progress follow the wizard; the next four are set by the team;
// Archived has its own route.
export const DealStatus = z.enum([
  "Draft",
  "In Progress",
  "Ready for Review",
  "IC Ready",
  "IC Approved",
  "IC Not Approved",
  "Archived",
]);
export type DealStatus = z.infer<typeof DealStatus>;

export const DealStage = z.enum(["Teaser", "Under NDA", "LOI", "PSA"]);
export type DealStage = z.infer<typeof DealStage>;

// FON-115 — property type (standard hotel-RE taxonomy). Luxury / Lifestyle
// are positioning / brand concepts, not property types.
export const Service = z.enum([
  "Full-Service",
  "Select-Service",
  "Limited-Service",
  "Extended-Stay",
  "Resort",
]);
export type Service = z.infer<typeof Service>;

export const ReturnProfile = z.enum(["Core", "Value Add", "Opportunistic"]);
export type ReturnProfile = z.infer<typeof ReturnProfile>;

export const PositioningTier = z.enum(["Default", "Luxury", "Upscale", "Economy"]);
export type PositioningTier = z.infer<typeof PositioningTier>;

export const Deal = z.object({
  id: z.string().uuid(),
  tenant_id: z.string().min(1),
  name: z.string().min(1).max(200),
  city: z.string().min(1).max(120),
  keys: z.number().int().positive(),
  service: Service,
  status: DealStatus,
  deal_stage: DealStage,
  risk: Risk,
  ai_confidence: z.number().min(0).max(1),
  created_at: z.string().datetime(),
  updated_at: z.string().datetime(),
  assignee_id: z.string().uuid().nullable().optional(),
  return_profile: ReturnProfile.nullable().optional(),
  positioning: PositioningTier.nullable().optional(),
  brand: z.string().nullable().optional(),
  purchase_price: z.number().nonnegative().nullable().optional(),
});
export type Deal = z.infer<typeof Deal>;

export const DealSummary = z.object({
  id: z.string().uuid(),
  name: z.string(),
  city: z.string(),
  keys: z.number().int().positive(),
  service: Service,
  status: DealStatus,
  deal_stage: DealStage,
  risk: Risk,
  ai_confidence: z.number().min(0).max(1),
  revpar: z.number().nullable().optional(),
  irr: z.number().nullable().optional(),
  noi: z.number().nullable().optional(),
  docs_complete: z.number().int().nullable().optional(),
  docs_total: z.number().int().nullable().optional(),
  assignee_initials: z.string().nullable().optional(),
  updated_at: z.string().datetime(),
});
export type DealSummary = z.infer<typeof DealSummary>;

// ─────────────────────────── Document ───────────────────────────

export const DocType = z.enum([
  "OM",
  "T12",
  "STR",
  "PNL",
  "RENT_ROLL",
  "MARKET_STUDY",
  "CONTRACT",
]);
export type DocType = z.infer<typeof DocType>;

export const DocumentStatus = z.enum(["Pending", "Processing", "Extracted", "Failed"]);
export type DocumentStatus = z.infer<typeof DocumentStatus>;

export const ExtractionField = z.object({
  field_name: z.string().min(1).max(200),
  value: z.union([z.string(), z.number(), z.boolean(), z.null()]).optional(),
  unit: z.string().nullable().optional(),
  source_page: z.number().int().min(1),
  confidence: z.number().min(0).max(1),
  raw_text: z.string().max(4000).nullable().optional(),
});
export type ExtractionField = z.infer<typeof ExtractionField>;

export const Document = z.object({
  id: z.string().uuid(),
  deal_id: z.string().uuid(),
  filename: z.string().min(1).max(300),
  doc_type: DocType,
  status: DocumentStatus,
  size: z.number().int().nonnegative(),
  uploaded_at: z.string().datetime(),
  fields_extracted: z.number().int().nonnegative().default(0),
  confidence: z.number().min(0).max(1).default(0),
  populates: z.array(z.string()).default([]),
  fields: z.array(ExtractionField).default([]),
});
export type Document = z.infer<typeof Document>;

// ─────────────────────────── Financial (USALI) ───────────────────────────

// USALI 11th-edition F&B four-way split. Optional — populated when the
// source carries restaurant/room-service/mini-bar/banquet detail.
export const FoodBeverageDetail = z.object({
  venues: z.number().nonnegative().default(0),
  room_service: z.number().nonnegative().default(0),
  mini_bar: z.number().nonnegative().default(0),
  banquet: z.number().nonnegative().default(0),
});
export type FoodBeverageDetail = z.infer<typeof FoodBeverageDetail>;

// USALI 11th-edition utilities five-way split.
export const UtilitiesDetail = z.object({
  electricity: z.number().nonnegative().default(0),
  water_sewer: z.number().nonnegative().default(0),
  steam: z.number().nonnegative().default(0),
  gas_fuel: z.number().nonnegative().default(0),
  other: z.number().nonnegative().default(0),
});
export type UtilitiesDetail = z.infer<typeof UtilitiesDetail>;

// Per-department labor breakdown (CBRE Benchmarker columns).
export const LaborByDepartment = z.object({
  salaries_management: z.number().nonnegative().default(0),
  salaries_non_management: z.number().nonnegative().default(0),
  service_charge_distribution: z.number().nonnegative().default(0),
  contract_labor: z.number().nonnegative().default(0),
  bonuses_incentives: z.number().nonnegative().default(0),
  unassigned_salaries: z.number().nonnegative().default(0),
  payroll_related: z.number().nonnegative().default(0),
});
export type LaborByDepartment = z.infer<typeof LaborByDepartment>;

export const DepartmentalExpenses = z.object({
  rooms: z.number().nonnegative().default(0),
  food_beverage: z.number().nonnegative().default(0),
  other_operated: z.number().nonnegative().default(0),
  total: z.number().nonnegative().default(0),
  fb_detail: FoodBeverageDetail.nullable().optional(),
});
export type DepartmentalExpenses = z.infer<typeof DepartmentalExpenses>;

export const UndistributedExpenses = z.object({
  administrative_general: z.number().nonnegative().default(0),
  information_telecom: z.number().nonnegative().default(0),
  sales_marketing: z.number().nonnegative().default(0),
  property_operations: z.number().nonnegative().default(0),
  utilities: z.number().nonnegative().default(0),
  // USALI 11th edition standalone line — required for service-charge
  // hotels (resorts, all-inclusives). Defaults to 0 for backwards compat.
  service_charge_distribution: z.number().nonnegative().default(0),
  total: z.number().nonnegative().default(0),
  utilities_detail: UtilitiesDetail.nullable().optional(),
});
export type UndistributedExpenses = z.infer<typeof UndistributedExpenses>;

export const FixedCharges = z.object({
  property_taxes: z.number().nonnegative().default(0),
  insurance: z.number().nonnegative().default(0),
  rent: z.number().nonnegative().default(0),
  other_fixed: z.number().nonnegative().default(0),
  total: z.number().nonnegative().default(0),
});
export type FixedCharges = z.infer<typeof FixedCharges>;

export const USALIFinancials = z.object({
  period_label: z.string().min(1).max(80),
  rooms_revenue: z.number().nonnegative(),
  fb_revenue: z.number().nonnegative().default(0),
  // Resort Fees as a distinct USALI revenue line — kept separate from
  // misc / other income so a $1M+ resort-fee stream stays visible.
  resort_fees: z.number().nonnegative().default(0),
  other_revenue: z.number().nonnegative().default(0),
  total_revenue: z.number().nonnegative(),
  dept_expenses: DepartmentalExpenses.default({
    rooms: 0,
    food_beverage: 0,
    other_operated: 0,
    total: 0,
  }),
  undistributed: UndistributedExpenses.default({
    administrative_general: 0,
    information_telecom: 0,
    sales_marketing: 0,
    property_operations: 0,
    utilities: 0,
    service_charge_distribution: 0,
    total: 0,
  }),
  mgmt_fee: z.number().nonnegative().default(0),
  ffe_reserve: z.number().nonnegative().default(0),
  fixed_charges: FixedCharges.default({
    property_taxes: 0,
    insurance: 0,
    rent: 0,
    other_fixed: 0,
    total: 0,
  }),
  gop: z.number(),
  noi: z.number(),
  opex_ratio: z.number().min(0).max(2),
  occupancy: z.number().min(0).max(1).nullable().optional(),
  adr: z.number().nonnegative().nullable().optional(),
  revpar: z.number().nonnegative().nullable().optional(),
  // Optional per-department labor breakdown. Empty record when the
  // source only carries rolled-up labor numbers.
  labor_by_dept: z.record(z.string(), LaborByDepartment).default({}),
  // FON-22 — attribute paths the source does NOT state ("noi", "gop",
  // "opex_ratio", "fixed_charges.insurance" …): their 0 is a placeholder,
  // never a figure. Render "not stated".
  not_stated: z.array(z.string()).default([]),
  // FON-22 — path -> how a line was computed from stated ones (labelled).
  derived: z.record(z.string(), z.string()).default({}),
  // FON-22 — the statement these figures come from.
  source_statement: z.string().nullable().optional(),
});
export type USALIFinancials = z.infer<typeof USALIFinancials>;

export const ModelAssumptions = z.object({
  purchase_price: z.number().positive(),
  price_per_key: z.number().positive().nullable().optional(),
  ltv: z.number().min(0).max(1),
  interest_rate: z.number().min(0).max(1),
  amortization_years: z.number().int().min(0).max(40).default(30),
  loan_term_years: z.number().int().min(1).max(40).default(5),
  hold_years: z.number().int().min(1).max(20),
  exit_cap_rate: z.number().positive().max(0.3),
  entry_cap_rate: z.number().positive().max(0.3).nullable().optional(),
  revpar_growth: z.number().min(-0.5).max(0.5),
  expense_growth: z.number().min(-0.5).max(0.5).default(0.03),
  selling_costs_pct: z.number().min(0).max(0.1).default(0.02),
  // FON-67 — transfer/recordation tax on exit, separate from selling costs.
  transfer_tax_pct: z.number().min(0).max(0.1).default(0),
  closing_costs_pct: z.number().min(0).max(0.1).default(0.02),
});
export type ModelAssumptions = z.infer<typeof ModelAssumptions>;

// ─────────────────────────── Reasons (Phase 0.3) ───────────────────────────

// Mirror of fondok_schemas.reasons — the one vocabulary for "why is this a
// dash?". Hand-kept in lockstep with the Python enum until Phase 1, when
// apps/worker/scripts/gen_ontology.py generates this block. The web app's
// copy is apps/web/src/lib/ontology/reasons.generated.ts.

export const ReasonCode = z.enum([
  "no_document",        // required document type not on the deal
  "no_source",          // documents exist, no field resolves to the concept
  "unit_unknown",
  "period_mismatch",    // only a monthly/YTD slice where annual is required
  "basis_mismatch",     // >300% plausibility guard
  "basis_excluded",     // market segment / OM history not admitted as a broker claim
  "awaiting_analyst",   // "Pending analyst decision"
  "needs_review",
  "pin_active",         // noi_override_by_year / terminal_noi_override
  "str_unavailable",
  "not_knowable_as_of",
  "as_of_unknown",
  "stale_run",
  "engine_skipped",
  "inconclusive",       // USALI scorer < 5 applicable rules
  "not_applicable",
  // Wave 0 (2026-10-30) — engine-run failures.
  "missing_identity_inputs", // deal has no keys / purchase price
  "load_error",              // the loader could not read the deal's data
  "engine_error",            // the engine raised (bad input, bug)
  // Wave 1 (FON-118) — returns-by-exit-year row refusals.
  "under_construction",      // sale inside the stated construction window
  "capital_deploying",       // equity draws / deferred capital land after the sale
  "no_sale_value",           // exit NOI at that sale date is not positive
  "no_market_forecast",
  "no_benchmark",
  "license_withheld",
  "legacy_key_translated",
  "no_revenue_basis",
  "reextract_needed",
  "calendar_unknown",
  "listed_without_counts",   // QA round 5 (review 4) — pipeline stage listed without key counts
  "short_history",           // QA round 5 (review 5) — fewer than twelve monthly rows with both occupancy and ADR; no shorter-window average
]);
export type ReasonCode = z.infer<typeof ReasonCode>;

/** Presentation metadata for one ReasonCode (mirror of fondok_schemas.reasons.ReasonMeta). */
export interface ReasonMeta {
  /** Short human label — what a badge or a legend row says. */
  label: string;
  /** The glyph shown in place of the value. One glyph for every code today. */
  ui: string;
  /** One plain sentence for a tester: what the code means and what it implies. */
  explanation: string;
}

/** The single glyph every refusal renders as today. */
export const REFUSAL_GLYPH = "—";

export const REASON_META: Record<ReasonCode, ReasonMeta> = {
  no_document: {
    label: "No source document",
    ui: REFUSAL_GLYPH,
    explanation:
      "The document type this figure needs (for example a T-12 or an OM) has not been uploaded to the deal.",
  },
  no_source: {
    label: "No matching field",
    ui: REFUSAL_GLYPH,
    explanation:
      "Documents are on the deal, but none of their extracted fields resolves to this concept.",
  },
  unit_unknown: {
    label: "Unit unknown",
    ui: REFUSAL_GLYPH,
    explanation:
      "A value was found but its unit could not be established (for example an occupancy above 100), so it is not used.",
  },
  period_mismatch: {
    label: "Period mismatch",
    ui: REFUSAL_GLYPH,
    explanation:
      "Only a monthly or year-to-date slice exists where an annual figure is required, so nothing is compared.",
  },
  basis_mismatch: {
    label: "Basis mismatch — needs review",
    ui: REFUSAL_GLYPH,
    explanation:
      "The two figures are more than 300% apart, so they sit on different bases and are not compared as a variance.",
  },
  basis_excluded: {
    label: "Not admitted as a broker claim",
    ui: REFUSAL_GLYPH,
    explanation:
      "The row is a market-segment stat, an STR / CoStar reading or the OM's historical block, so it is not treated as the broker's claim.",
  },
  awaiting_analyst: {
    label: "Pending analyst decision",
    ui: REFUSAL_GLYPH,
    explanation:
      "This figure is a recorded decision the analyst has not yet made or confirmed.",
  },
  needs_review: {
    label: "Needs review",
    ui: REFUSAL_GLYPH,
    explanation:
      "A low-confidence read, a conflicting override or two disagreeing source statements need an analyst's review.",
  },
  pin_active: {
    label: "NOI pinned",
    ui: REFUSAL_GLYPH,
    explanation:
      "An analyst NOI schedule (noi_override_by_year / terminal_noi_override) is active, so the operating model's own figure is not shown.",
  },
  str_unavailable: {
    label: "STR unavailable",
    ui: REFUSAL_GLYPH,
    explanation:
      "STR rates were requested but could not populate (no STR Trend extraction, coverage too low or a loader failure); the model stays on the T-12 base.",
  },
  not_knowable_as_of: {
    label: "Not knowable as of this date",
    ui: REFUSAL_GLYPH,
    explanation:
      "The figure depends on information that did not exist as of the run's as-of date.",
  },
  as_of_unknown: {
    label: "As-of date unknown",
    ui: REFUSAL_GLYPH,
    explanation:
      "The reporting date of the source could not be established, so the figure cannot be placed in time.",
  },
  stale_run: {
    label: "Stale run",
    ui: REFUSAL_GLYPH,
    explanation:
      "Inputs changed after the last engine run, or the run predates a figure the model now publishes; re-run the model to refresh this figure.",
  },
  engine_skipped: {
    label: "Engine did not run",
    ui: REFUSAL_GLYPH,
    explanation:
      "The engine that produces this figure was skipped or failed, so there is no output to show.",
  },
  inconclusive: {
    label: "Inconclusive",
    ui: REFUSAL_GLYPH,
    explanation:
      "Fewer than 5 USALI rules applied to the statement, so a compliance score is not reported.",
  },
  not_applicable: {
    label: "Not applicable",
    ui: REFUSAL_GLYPH,
    explanation:
      "This figure does not apply to the deal as configured (for example a tranche that is not funded).",
  },
  missing_identity_inputs: {
    label: "Deal inputs missing",
    ui: REFUSAL_GLYPH,
    explanation:
      "The deal has no key count and/or no purchase price, so the engines that need them did not run. Enter the purchase price on the deal's Overview or CAPEX tab and the key count on its CAPEX tab, then run the model again; Fondok never substitutes a placeholder property, and never infers a price from a broker cap rate.",
  },
  load_error: {
    label: "Could not read deal data",
    ui: REFUSAL_GLYPH,
    explanation:
      "Reading the deal's data (its row, overrides or extracted documents) failed, so the model did not run rather than run on defaults. The failure has been reported; run the model again once it is resolved.",
  },
  engine_error: {
    label: "Engine failed",
    ui: REFUSAL_GLYPH,
    explanation:
      "The engine that produces this figure raised an error (for example an input outside its accepted range), so there is no output to show.",
  },
  under_construction: {
    label: "Under construction",
    ui: REFUSAL_GLYPH,
    explanation:
      "On a development deal this exit date falls inside the analyst-stated construction window, so a sale at that date is not modelled.",
  },
  capital_deploying: {
    label: "Capital still deploying",
    ui: REFUSAL_GLYPH,
    explanation:
      "Equity draws or deferred capital are still being deployed after this exit date, so a sale before the capital is fully in is not modelled.",
  },
  no_sale_value: {
    label: "No sale value",
    ui: REFUSAL_GLYPH,
    explanation:
      "The exit NOI at this sale date is not positive, so a direct-cap sale value does not exist.",
  },
  no_market_forecast: {
    label: "No market forecast",
    ui: REFUSAL_GLYPH,
    explanation:
      "No market forecast covers this year for this metric, so the model holds it flat (growth 0 is the absence of growth, not a rate) — set growth manually.",
  },
  no_benchmark: {
    label: "No benchmark",
    ui: REFUSAL_GLYPH,
    explanation:
      "No competitive-set, submarket or market occupancy / ADR is on the deal, so the subject is projected from its own starting figures.",
  },
  license_withheld: {
    label: "Withheld by data policy",
    ui: REFUSAL_GLYPH,
    explanation:
      "A CoStar-derived figure is on file but this workspace's data policy withholds it from the model — set the figure manually.",
  },
  legacy_key_translated: {
    label: "Legacy setting translated",
    ui: REFUSAL_GLYPH,
    explanation:
      "A setting written by a retired control is read under the current method (or ignored), and the status says how.",
  },
  no_revenue_basis: {
    label: "No Year-1 occupancy / ADR",
    ui: REFUSAL_GLYPH,
    explanation:
      "The deal has no Year-1 occupancy / ADR basis — no T-12, no analyst value and (when the benchmark topline is on) no STR or market benchmark — so the revenue model does not run; the model never substitutes a placeholder rate.",
  },
  reextract_needed: {
    label: "Re-extract needed",
    ui: REFUSAL_GLYPH,
    explanation:
      "The report is on file but was extracted before this figure was read (an older extraction pipeline) — re-extract it; the model does not substitute another series.",
  },
  calendar_unknown: {
    label: "Close date needed",
    ui: REFUSAL_GLYPH,
    explanation:
      "A market forecast is on file but the deal has no acquisition close date (and no underwriting as-of date), so the forecast cannot be placed on the model's years — set the acquisition close date to place it; the model never guesses a calendar.",
  },
  listed_without_counts: {
    label: "Listed without counts",
    ui: REFUSAL_GLYPH,
    explanation:
      "The report lists the items this figure would total but states no count for any of them, so there is nothing to sum — the figure is unknown, not zero.",
  },
  short_history: {
    label: "Short history",
    ui: REFUSAL_GLYPH,
    explanation:
      "Fewer than twelve monthly rows with both occupancy and ADR are on file, and the figure is not averaged over a shorter window.",
  },
};

/** A typed "no value" — mirror of fondok_schemas.reasons.Refusal. */
export const Refusal = z.object({
  code: ReasonCode,
  detail: z.string().nullable().optional(),
  concept: z.string().nullable().optional(),
  document_id: z.string().uuid().nullable().optional(),
  since: z.string().datetime().nullable().optional(),
});
export type Refusal = z.infer<typeof Refusal>;

// ─────────────────────────── Underwriting Engines ───────────────────────────

export const SourceUseLine = z.object({
  label: z.string().min(1).max(120),
  amount: z.number().nonnegative(),
  pct: z.number().min(0).max(1).nullable().optional(),
  is_total: z.boolean().default(false),
});
export type SourceUseLine = z.infer<typeof SourceUseLine>;

export const InvestmentEngineInput = z.object({
  deal_id: z.string().uuid(),
  purchase_price: z.number().positive(),
  keys: z.number().int().positive(),
  closing_costs: z.number().nonnegative().default(0),
  working_capital: z.number().nonnegative().default(0),
  renovation_budget: z.number().nonnegative().default(0),
  hard_costs_per_key: z.number().nonnegative().default(0),
  soft_costs: z.number().nonnegative().default(0),
  contingency: z.number().nonnegative().default(0),
});
export type InvestmentEngineInput = z.infer<typeof InvestmentEngineInput>;

export const InvestmentEngineOutput = z.object({
  deal_id: z.string().uuid(),
  total_capital: z.number().positive(),
  price_per_key: z.number().positive(),
  sources: z.array(SourceUseLine),
  uses: z.array(SourceUseLine),
});
export type InvestmentEngineOutput = z.infer<typeof InvestmentEngineOutput>;

// ─────────── FON-116 / FON-117 — topline drivers (benchmark × penetration × ramp) ───────────
// Mirror of fondok_schemas.underwriting.{ClassBucket, BenchmarkLevel, GrowthSource,
// GrowthYear, BenchmarkYear, ToplineReference, ToplineDrivers, IndexDriverYear}.

export const ClassBucket = z.enum([
  'luxury_upper_upscale',
  'upscale_upper_midscale',
  'midscale_economy',
  'all',
]);
export type ClassBucket = z.infer<typeof ClassBucket>;

export const BenchmarkLevel = z.enum(['comp_set', 'submarket', 'market', 'none']);
export type BenchmarkLevel = z.infer<typeof BenchmarkLevel>;

export const GrowthSource = z.enum([
  'analyst_override',
  'cbre_horizons',
  'costar_submarket_forecast',
  'carried_forward',
  'held_at_stabilization',
  'withheld_by_policy',
  'unavailable',
]);
export type GrowthSource = z.infer<typeof GrowthSource>;

export const BenchmarkBasis = z.enum(['actual', 'forecast', 'assumption']);
export type BenchmarkBasis = z.infer<typeof BenchmarkBasis>;

export const PenetrationSource = z.enum(['default', 'analyst_override', 'hold_index']);
export type PenetrationSource = z.infer<typeof PenetrationSource>;

/** How the ramp applied to ONE model year — see the Python docstring. */
export const ToplineRampState = z.enum([
  'ramped',
  'straight_line',
  'stabilized',
  'no_ramp',
  'undefined_for_stabilization_year',
  'stabilization_after_hold',
]);
export type ToplineRampState = z.infer<typeof ToplineRampState>;

/** `flat_no_growth`: the year had no growth figure for the metric — held, never seeded. */
export const IndexDriverStatus = z.enum([
  'driven',
  'no_target',
  'benchmark_unavailable',
  'scalar_year1_only',
  'flat_no_growth',
]);
export type IndexDriverStatus = z.infer<typeof IndexDriverStatus>;

export const IndexTargetSource = z.enum(['by_year', 'scalar']);
export type IndexTargetSource = z.infer<typeof IndexTargetSource>;

const GrowthFraction = z.number().min(-0.5).max(0.5);
const PenetrationPoints = z.number().min(25).max(250);
const RampFraction = z.number().gt(0).max(1.5);

/** Growth applied INTO one model year, per metric, with its source. */
export const GrowthYear = z.object({
  year: z.number().int().min(1),
  calendar_year: z.number().int().nullable().optional(),
  occupancy_growth: GrowthFraction.nullable().optional(),
  adr_growth: GrowthFraction.nullable().optional(),
  occupancy_source: GrowthSource,
  adr_source: GrowthSource,
  class_bucket: ClassBucket.nullable().optional(),
  bucket_label: z.string().nullable().optional(),
  doc_name: z.string().nullable().optional(),
  page: z.number().int().nullable().optional(),
  report_date: z.string().nullable().optional(),
  label: z.string(),
  reason: ReasonCode.nullable().optional(),
});
export type GrowthYear = z.infer<typeof GrowthYear>;

/** The benchmark level for one model year (Year 1 actual, later years grown). */
export const BenchmarkYear = z.object({
  year: z.number().int().min(1),
  calendar_year: z.number().int().nullable().optional(),
  occupancy: z.number().gt(0).max(1).nullable().optional(),
  adr: z.number().positive().nullable().optional(),
  revpar: z.number().nonnegative().nullable().optional(),
  basis: BenchmarkBasis.nullable().optional(),
  level: BenchmarkLevel,
  label: z.string(),
  doc_name: z.string().nullable().optional(),
  page: z.number().int().nullable().optional(),
});
export type BenchmarkYear = z.infer<typeof BenchmarkYear>;

/** The subject's own T-12 — a reference row; it moves no number. */
export const ToplineReference = z.object({
  occupancy: z.number().min(0).max(1).nullable().optional(),
  adr: z.number().positive().nullable().optional(),
  revpar: z.number().nonnegative().nullable().optional(),
  period_label: z.string().nullable().optional(),
  doc_name: z.string().nullable().optional(),
});
export type ToplineReference = z.infer<typeof ToplineReference>;

/**
 * The subject's topline basis: benchmark × stabilized penetration × ramp per
 * model year (topline-growth-plan.md §2.1 / §2.4). `ramp_by_year` null = the
 * engine's default ramp for S ([0.85, 0.95] for S = 3, [0.85] for S = 2,
 * undefined for years 3..S−1 when S ≥ 4).
 */
export const ToplineDrivers = z.object({
  methodology_version: z.number().int().min(2).default(2),
  benchmark_level: BenchmarkLevel,
  benchmark_label: z.string(),
  benchmark_fallback_reason: z.string().nullable().optional(),
  benchmark_by_year: z.array(BenchmarkYear).default([]),
  growth_by_year: z.array(GrowthYear).default([]),
  stabilization_year: z.number().int().min(1),
  penetration_occ: PenetrationPoints.default(100),
  penetration_adr: PenetrationPoints.default(100),
  penetration_occ_source: PenetrationSource.default('default'),
  penetration_adr_source: PenetrationSource.default('default'),
  // null = the engine's default ramp for S; a list = the analyst's ramp.
  ramp_by_year: z.array(RampFraction.nullable()).nullable().optional(),
  ramp_mode: z.enum(['operating', 'new_or_reopened']).default('new_or_reopened'),
  ramp_start_year: z.number().int().default(1),
  opening_offset: z.number().int().nullable().optional(),
  start_index_occ: z.number().nullable().optional(),
  start_index_adr: z.number().nullable().optional(),
  penetration_occ_by_year: z.array(PenetrationPoints.nullable()).default([]),
  penetration_adr_by_year: z.array(PenetrationPoints.nullable()).default([]),
  t12_reference: ToplineReference.nullable().optional(),
});
export type ToplineDrivers = z.infer<typeof ToplineDrivers>;

/** One model year's occupancy / ADR record (`revenue.topline_by_year[i]`). */
export const IndexDriverYear = z.object({
  year: z.number().int().min(1),
  calendar_year: z.number().int().nullable().optional(),
  method: z.string().nullable().optional(),
  benchmark_occupancy: z.number().nullable().optional(),
  benchmark_adr: z.number().nullable().optional(),
  benchmark_occupancy_source: z.string().nullable().optional(),
  benchmark_adr_source: z.string().nullable().optional(),
  benchmark_doc: z.string().nullable().optional(),
  benchmark_page: z.number().int().nullable().optional(),
  mpi_target: z.number().nullable().optional(),
  ari_target: z.number().nullable().optional(),
  mpi_target_source: IndexTargetSource.nullable().optional(),
  ari_target_source: IndexTargetSource.nullable().optional(),
  rgi_derived: z.number().nullable().optional(),
  occupancy: z.number().nullable().optional(),
  adr: z.number().nullable().optional(),
  occupancy_status: IndexDriverStatus.default('no_target'),
  adr_status: IndexDriverStatus.default('no_target'),
  reason: z.string().nullable().optional(),
  // FON-116 / FON-117 — topline methodology v2.
  benchmark_level: BenchmarkLevel.nullable().optional(),
  ramp_pct: z.number().nullable().optional(),
  ramp_state: ToplineRampState.nullable().optional(),
  mpi_start_index: z.number().nullable().optional(),
  ari_start_index: z.number().nullable().optional(),
  penetration_occ_source: PenetrationSource.nullable().optional(),
  penetration_adr_source: PenetrationSource.nullable().optional(),
  occupancy_growth_applied: z.number().nullable().optional(),
  adr_growth_applied: z.number().nullable().optional(),
  occupancy_growth_source: GrowthSource.nullable().optional(),
  adr_growth_source: GrowthSource.nullable().optional(),
  growth_label: z.string().nullable().optional(),
  t12_occupancy: z.number().nullable().optional(),
  t12_adr: z.number().nullable().optional(),
  capped_95: z.boolean().default(false),
});
export type IndexDriverYear = z.infer<typeof IndexDriverYear>;

export const RevenueEngineInput = z.object({
  deal_id: z.string().uuid(),
  keys: z.number().int().positive(),
  starting_occupancy: z.number().min(0).max(1),
  starting_adr: z.number().positive(),
  occupancy_growth: z.number().min(-0.5).max(0.5).default(0),
  adr_growth: z.number().min(-0.5).max(0.5).default(0.03),
  fb_revenue_per_occupied_room: z.number().nonnegative().default(0),
  other_revenue_pct_of_rooms: z.number().min(0).max(1).default(0),
  hold_years: z.number().int().min(1).max(20),
  // FON-116 / FON-117 — per-year growth (index y−1 = growth INTO year y; null =
  // held flat, `flat_no_growth`; the whole list null = the scalar) and the
  // topline basis (null = legacy path).
  occupancy_growth_by_year: z.array(GrowthFraction.nullable()).nullable().optional(),
  adr_growth_by_year: z.array(GrowthFraction.nullable()).nullable().optional(),
  topline: ToplineDrivers.nullable().optional(),
  // FON-116 staged rollout (temporary): growth_only = no topline, the growth
  // lists described per year by growth_provenance; benchmark = topline drives.
  topline_mode: z.enum(['growth_only', 'benchmark']).nullable().optional(),
  growth_provenance: z.array(GrowthYear).default([]),
});
export type RevenueEngineInput = z.infer<typeof RevenueEngineInput>;

export const RevenueProjectionYear = z.object({
  year: z.number().int().min(1),
  occupancy: z.number().min(0).max(1),
  adr: z.number().positive(),
  revpar: z.number().nonnegative(),
  rooms_revenue: z.number().nonnegative(),
  fb_revenue: z.number().nonnegative().default(0),
  other_revenue: z.number().nonnegative().default(0),
  total_revenue: z.number().nonnegative(),
});
export type RevenueProjectionYear = z.infer<typeof RevenueProjectionYear>;

// FON-25 / FON-27 — modeled-value provenance & calculation rationale.
// Sidecar to the assumption `__sources__` badge map; the UI reads both the
// same way. See packages/schemas-py/fondok_schemas/provenance.py.
export const ValueInput = z.object({
  name: z.string(),
  // null = the input had no value (e.g. a year held flat for lack of a growth
  // figure); a trace never writes 0 for an absence.
  value: z.number().nullable(),
  assumption_key: z.string().nullable().optional(),
  source: z.string().nullable().optional(),
  traces_to: z.string().nullable().optional(),
});
export type ValueInput = z.infer<typeof ValueInput>;

export const ValueTrace = z.object({
  value: z.number().nullable(), // None = no value (a refusal carries `reason`)
  formula: z.string().nullable().optional(),
  inputs: z.array(ValueInput).default([]),
  source: z.string().nullable().optional(),
  note: z.string().nullable().optional(),
  // Phase 0.4 — why this value is a dash, when it is one. Optional so every
  // persisted trace stays valid; see fondok_schemas.provenance.ValueTrace.
  reason: ReasonCode.nullable().optional(),
  // The `__sources__` key when the traced value IS an assumption rather than a
  // computation over one (a Sources & Uses input line). Asserted by the engine.
  assumption_key: z.string().nullable().optional(),
});
export type ValueTrace = z.infer<typeof ValueTrace>;

// Keyed by dotted output path, e.g. "years[0].rooms_revenue".
export const ProvenanceMap = z.record(z.string(), ValueTrace);
export type ProvenanceMap = z.infer<typeof ProvenanceMap>;

export const RevenueEngineOutput = z.object({
  deal_id: z.string().uuid(),
  years: z.array(RevenueProjectionYear),
  total_revenue_cagr: z.number(),
  provenance: ProvenanceMap.default({}),
  // FON-116 / FON-117 — one record per model year, and the topline method the
  // run used (2 = benchmark × penetration × ramp; 1 = legacy scalar / driver).
  closed_months: z.number().default(0),
  topline_by_year: z.array(IndexDriverYear).default([]),
  topline_methodology_version: z.number().int().min(1).default(1),
  // FON-116 staged rollout (temporary): the topline mode that ran.
  topline_mode: z.enum(['growth_only', 'benchmark']).nullable().optional(),
});
export type RevenueEngineOutput = z.infer<typeof RevenueEngineOutput>;

export const PLEngineInput = z.object({
  deal_id: z.string().uuid(),
  historical_periods: z.array(USALIFinancials).default([]),
  revenue_projection: RevenueEngineOutput.nullable().optional(),
  expense_growth: z.number().min(-0.5).max(0.5).default(0.03),
  mgmt_fee_pct: z.number().min(0).max(0.1).default(0.03),
  ffe_reserve_pct: z.number().min(0).max(0.1).default(0.04),
});
export type PLEngineInput = z.infer<typeof PLEngineInput>;

export const PLEngineOutput = z.object({
  deal_id: z.string().uuid(),
  projected_periods: z.array(USALIFinancials),
  noi_cagr: z.number(),
});
export type PLEngineOutput = z.infer<typeof PLEngineOutput>;

export const DebtEngineInput = z.object({
  deal_id: z.string().uuid(),
  loan_amount: z.number().positive(),
  ltv: z.number().min(0).max(1),
  interest_rate: z.number().min(0).max(1),
  term_years: z.number().int().min(1).max(40),
  amortization_years: z.number().int().min(0).max(40).default(30),
  interest_only_years: z.number().int().min(0).max(10).default(0),
});
export type DebtEngineInput = z.infer<typeof DebtEngineInput>;

export const DebtServiceYear = z.object({
  year: z.number().int().min(1),
  interest: z.number().nonnegative(),
  principal: z.number().nonnegative(),
  debt_service: z.number().nonnegative(),
  ending_balance: z.number().nonnegative(),
  // FON-63 — null ("N/A") on a year whose NOI is <= 0 or with no debt service.
  dscr: z.number().nullable().optional(),
  // FON-63 — max(0, debt_service − noi); 0 on every covered year.
  shortfall_usd: z.number().nonnegative().default(0),
});
export type DebtServiceYear = z.infer<typeof DebtServiceYear>;

export const DebtEngineOutput = z.object({
  deal_id: z.string().uuid(),
  annual_debt_service: z.number().nonnegative(),
  schedule: z.array(DebtServiceYear),
  avg_dscr: z.number().nonnegative().nullable().optional(),
  // FON-63 — negative NOI flows through instead of stopping the model.
  total_shortfall_usd: z.number().nonnegative().default(0),
  negative_noi_years: z.array(z.number().int().min(1)).default([]),
  noi_warning: z.string().nullable().optional(),
  // The loan matures before the sale (term < hold) and no refinance replaces
  // it: the model carries the maturity balance to the sale; this discloses it.
  maturity_warning: z.string().nullable().optional(),
  // A refinance the model does not run (in or after the sale year); this
  // discloses it.
  refi_warning: z.string().nullable().optional(),
  // A refinance short of the balance retired + costs: the shortfall is charged
  // to equity at the refinance month; this states it (a fact, not a warning).
  refi_equity_note: z.string().nullable().optional(),
  provenance: ProvenanceMap.default({}),
});
export type DebtEngineOutput = z.infer<typeof DebtEngineOutput>;

export const CashFlowEngineInput = z.object({
  deal_id: z.string().uuid(),
  pl: PLEngineOutput,
  debt: DebtEngineOutput,
});
export type CashFlowEngineInput = z.infer<typeof CashFlowEngineInput>;

export const CashFlowYear = z.object({
  year: z.number().int().min(1),
  noi: z.number(),
  debt_service: z.number(),
  cash_flow_after_debt: z.number(),
  capex: z.number().nonnegative().default(0),
});
export type CashFlowYear = z.infer<typeof CashFlowYear>;

export const CashFlowEngineOutput = z.object({
  deal_id: z.string().uuid(),
  years: z.array(CashFlowYear),
});
export type CashFlowEngineOutput = z.infer<typeof CashFlowEngineOutput>;

export const ReturnsEngineInput = z.object({
  deal_id: z.string().uuid(),
  assumptions: ModelAssumptions,
  cash_flow: CashFlowEngineOutput,
  terminal_noi: z.number().positive(),
});
export type ReturnsEngineInput = z.infer<typeof ReturnsEngineInput>;

// FON-44 (R-059) + FON-118 — the NOI the reversion caps (mirror of
// fondok_schemas.underwriting.ExitNoiBasisLiteral).
export const ExitNoiBasis = z.enum(["forward_12m", "stabilized", "sale_year", "override"]);
export type ExitNoiBasis = z.infer<typeof ExitNoiBasis>;

// FON-118 — one row of the returns-by-exit-year schedule (mirror of
// fondok_schemas.underwriting.ExitYearReturn). Field names are the web
// contract (returns-exit-plan.md §2.4).
export const ExitYearReturn = z.object({
  exit_year: z.number().int().min(1).nullable(),
  exit_month: z.number().int().min(1),
  is_selected: z.boolean(),
  is_peak_levered: z.boolean(),
  status: z.enum(["computed", "not_available"]),
  reason: ReasonCode.nullable().default(null),
  reason_detail: z.string().nullable().default(null),
  exit_noi_basis: ExitNoiBasis.nullable().default(null),
  exit_noi_period_label: z.string().default(""),
  terminal_noi: z.number().nullable().default(null),
  gross_sale_price: z.number().nullable().default(null),
  selling_costs: z.number().nullable().default(null),
  transfer_tax: z.number().nullable().default(null),
  loan_payoff: z.number().nullable().default(null),
  // Lender exit fees paid at this sale (tranches still outstanding).
  loan_exit_fee: z.number().nullable().default(null),
  refi_included: z.boolean().default(false),
  net_proceeds: z.number().nullable().default(null),
  levered_irr: z.number().nullable().default(null),
  unlevered_irr: z.number().nullable().default(null),
  equity_multiple: z.number().nullable().default(null),
});
export type ExitYearReturn = z.infer<typeof ExitYearReturn>;

export const ReturnsEngineOutput = z.object({
  deal_id: z.string().uuid(),
  levered_irr: z.number(),
  unlevered_irr: z.number(),
  equity_multiple: z.number(), // may be < 0 on a loss-making deal (mirror of schemas-py relax)
  year_one_coc: z.number(),
  avg_coc: z.number(),
  gross_sale_price: z.number().nonnegative(),
  selling_costs: z.number().nonnegative(),
  net_proceeds: z.number(),
  hold_years: z.number().int().min(1).max(20),
  // FON-44 (R-059) — which NOI the reversion capped, and its period label.
  exit_noi_basis: ExitNoiBasis.default("forward_12m"),
  exit_noi_period_label: z.string().default(""),
  // FON-118 — returns by exit year; the headline IS the is_selected row.
  exit_schedule: z.array(ExitYearReturn).default([]),
  selected_exit_month: z.number().int().min(1).nullable().default(null),
  selected_exit_year: z.number().int().min(1).nullable().default(null),
  peak_levered_exit_year: z.number().int().min(1).nullable().default(null),
  provenance: ProvenanceMap.default({}),
});
export type ReturnsEngineOutput = z.infer<typeof ReturnsEngineOutput>;

export const ScenarioName = z.object({
  name: z.string().min(1).max(80),
  probability: z.number().min(0).max(1).nullable().optional(),
  irr: z.number(),
  unlevered_irr: z.number().nullable().optional(),
  equity_multiple: z.number(), // may be < 0 on a loss-making deal (mirror of schemas-py relax)
  avg_coc: z.number(),
  exit_value: z.number().nonnegative().nullable().optional(),
  is_base: z.boolean().default(false),
});
export type ScenarioName = z.infer<typeof ScenarioName>;

// ─────────────────────────── Partnership ───────────────────────────

export const WaterfallTier = z
  .object({
    label: z.string().min(1).max(80),
    hurdle_rate: z.number().min(0).max(1),
    gp_split: z.number().min(0).max(1),
    lp_split: z.number().min(0).max(1),
  })
  .refine(
    (t) => Math.round((t.gp_split + t.lp_split) * 1_000_000) === 1_000_000,
    { message: "gp_split + lp_split must equal 1.0" },
  );
export type WaterfallTier = z.infer<typeof WaterfallTier>;

export const PartnershipInput = z.object({
  deal_id: z.string().uuid(),
  returns: ReturnsEngineOutput,
  total_equity: z.number().positive(),
  gp_equity_pct: z.number().min(0).max(1),
  lp_equity_pct: z.number().min(0).max(1),
  waterfall: z.array(WaterfallTier).min(1),
  catch_up: z.boolean().default(false),
});
export type PartnershipInput = z.infer<typeof PartnershipInput>;

export const PartnerReturn = z.object({
  partner: z.enum(["GP", "LP"]),
  contributed_equity: z.number().nonnegative(),
  distributions: z.number().nonnegative(),
  irr: z.number(),
  equity_multiple: z.number(), // may be < 0 on a loss-making deal (mirror of schemas-py relax)
});
export type PartnerReturn = z.infer<typeof PartnerReturn>;

export const PartnershipOutput = z.object({
  deal_id: z.string().uuid(),
  gp: PartnerReturn,
  lp: PartnerReturn,
  promote_earned: z.number().nonnegative().default(0),
});
export type PartnershipOutput = z.infer<typeof PartnershipOutput>;

// ─────────────────────────── Variance ───────────────────────────

export const VarianceFlag = z.object({
  id: z.string().uuid(),
  deal_id: z.string().uuid(),
  field: z.string().min(1).max(200),
  actual: z.number(),
  broker: z.number(),
  delta: z.number(),
  delta_pct: z.number().nullable().optional(),
  severity: Severity,
  rule_id: z.string().min(1).max(120),
  source_document_id: z.string().uuid().nullable().optional(),
  source_page: z.number().int().min(1).nullable().optional(),
  note: z.string().max(2000).nullable().optional(),
});
export type VarianceFlag = z.infer<typeof VarianceFlag>;

export const VarianceReport = z.object({
  deal_id: z.string().uuid(),
  flags: z.array(VarianceFlag).default([]),
  critical_count: z.number().int().nonnegative().default(0),
  warn_count: z.number().int().nonnegative().default(0),
  info_count: z.number().int().nonnegative().default(0),
});
export type VarianceReport = z.infer<typeof VarianceReport>;

// ─────────────────────────── Critic ───────────────────────────

export const CriticFinding = z.object({
  id: z.string().uuid(),
  deal_id: z.string().uuid(),
  rule_id: z.string().min(1).max(120),
  title: z.string().min(1).max(200),
  narrative: z.string().min(1).max(2000),
  severity: Severity,
  cited_fields: z.array(z.string()).default([]),
  cited_pages: z.array(z.number().int().min(1)).default([]),
  cited_document_ids: z.array(z.string().uuid()).default([]),
  impact_estimate_usd: z.number().nullable().optional(),
});
export type CriticFinding = z.infer<typeof CriticFinding>;

export const CriticReport = z.object({
  deal_id: z.string().uuid(),
  findings: z.array(CriticFinding).default([]),
  summary: z.string().max(2000).nullable().optional(),
  critical_count: z.number().int().nonnegative().default(0),
  warn_count: z.number().int().nonnegative().default(0),
  info_count: z.number().int().nonnegative().default(0),
});
export type CriticReport = z.infer<typeof CriticReport>;

// ─────────────────────────── Memo ───────────────────────────

export const SourceRegion = z.object({
  x0: z.number(),
  y0: z.number(),
  x1: z.number(),
  y1: z.number(),
});
export type SourceRegion = z.infer<typeof SourceRegion>;

export const Citation = z.object({
  document_id: z.string().uuid(),
  page: z.number().int().min(1),
  field: z.string().max(200).nullable().optional(),
  region: SourceRegion.nullable().optional(),
  excerpt: z.string().max(1000).nullable().optional(),
});
export type Citation = z.infer<typeof Citation>;

export const MemoSectionId = z.enum([
  "executive_summary",
  "deal_overview",
  "investment_thesis",
  "market_analysis",
  "financial_analysis",
  "debt_structure",
  "returns_summary",
  "partnership_terms",
  "risk_factors",
  "recommendation",
]);
export type MemoSectionId = z.infer<typeof MemoSectionId>;

export const MemoSection = z.object({
  section_id: MemoSectionId,
  title: z.string().min(1).max(200),
  body: z.string().min(1),
  citations: z.array(Citation).default([]),
  analyst_edits: z.string().nullable().optional(),
});
export type MemoSection = z.infer<typeof MemoSection>;

export const InvestmentMemo = z.object({
  deal_id: z.string().uuid(),
  sections: z.array(MemoSection),
  generated_at: z.string().datetime(),
  confidence: ConfidenceReport,
  analyst_id: z.string().uuid().nullable().optional(),
  version: z.number().int().min(1).default(1),
});
export type InvestmentMemo = z.infer<typeof InvestmentMemo>;

// ─────────────────────────── Market ───────────────────────────

export const BuyerType = z.enum([
  "REIT",
  "Institutional",
  "PE Fund",
  "Private",
  "Owner Operator",
  "Sovereign Wealth",
  "Family Office",
  "Other",
]);
export type BuyerType = z.infer<typeof BuyerType>;

export const MarketDataSource = z.enum(["STR", "Kalibri Labs", "CoStar", "Internal", "Other"]);
export type MarketDataSource = z.infer<typeof MarketDataSource>;

export const MarketData = z.object({
  submarket: z.string().min(1).max(200),
  market: z.string().min(1).max(200).nullable().optional(),
  occupancy: z.number().min(0).max(1),
  adr: z.number().nonnegative(),
  revpar: z.number().nonnegative(),
  supply_growth: z.number(),
  demand_growth: z.number(),
  yoy_revpar: z.number().nullable().optional(),
  inventory_rooms: z.number().int().nonnegative().nullable().optional(),
  inventory_hotels: z.number().int().nonnegative().nullable().optional(),
  as_of: z.string(), // ISO date
  source: MarketDataSource.default("STR"),
});
export type MarketData = z.infer<typeof MarketData>;

export const TransactionComp = z.object({
  name: z.string().min(1).max(200),
  market: z.string().min(1).max(200),
  date: z.string(), // ISO date
  keys: z.number().int().positive(),
  sale_price: z.number().positive(),
  price_per_key: z.number().positive(),
  cap_rate: z.number().min(0).max(0.3),
  buyer_type: BuyerType,
  buyer_name: z.string().nullable().optional(),
});
export type TransactionComp = z.infer<typeof TransactionComp>;

export const CompSet = z.object({
  id: z.string().uuid(),
  name: z.string().min(1).max(200),
  description: z.string().nullable().optional(),
  properties_count: z.number().int().nonnegative(),
  transactions: z.array(TransactionComp).default([]),
  used_in_deal_ids: z.array(z.string().uuid()).default([]),
  starred: z.boolean().default(false),
  hidden: z.boolean().default(false),
  updated_at: z.string(), // ISO date
});
export type CompSet = z.infer<typeof CompSet>;

// ─────────────────────── Comp Sales (Wave 3 W3.1) ───────────────
// Mirrors packages/schemas-py/fondok_schemas/comp_sales.py.

export const CompTransaction = z.object({
  property_name: z.string().nullable().optional(),
  city: z.string().nullable().optional(),
  state: z.string().nullable().optional(),
  sale_date: z.string().nullable().optional(), // ISO date
  keys: z.number().int().positive().nullable().optional(),
  sale_price_usd: z.number().nonnegative().nullable().optional(),
  sale_price_per_key_usd: z.number().nonnegative().nullable().optional(),
  noi_usd: z.number().nonnegative().nullable().optional(),
  cap_rate_pct: z.number().min(0).max(30).nullable().optional(),
  chain_scale: z.string().nullable().optional(),
  brand_family: z.string().nullable().optional(),
  flag: z.string().nullable().optional(),
  source_document_id: z.string(),
  source_page_number: z.number().int().nullable().optional(),
  note: z.string().nullable().optional(),
  transaction_id: z.string().nullable().optional(),
});
export type CompTransaction = z.infer<typeof CompTransaction>;

export const CompSalesSet = z.object({
  transactions: z.array(CompTransaction).default([]),
  total_count: z.number().int().nonnegative().default(0),
  derived_cap_rate_median: z.number().nullable().optional(),
  derived_cap_rate_weighted: z.number().nullable().optional(),
  derived_cap_rate_method: z.enum(["median", "weighted", "none"]).default("none"),
  weighting_notes: z.array(z.string()).default([]),
  coverage_quality: z.enum(["high", "medium", "low"]).default("low"),
  subject_market: z.string().nullable().optional(),
  subject_chain_scale: z.string().nullable().optional(),
  lookback_years: z.number().int().min(1).max(20).default(5),
});
export type CompSalesSet = z.infer<typeof CompSalesSet>;

// ─────────────────────────── Analysis ───────────────────────────

export const RiskTier = z.enum(["Low Risk", "Medium Risk", "High Risk"]);
export type RiskTier = z.infer<typeof RiskTier>;

export const RiskCategoryName = z.enum([
  "Overall",
  "RevPAR Volatility",
  "Market Supply Risk",
  "Operator Risk",
  "Capital Needs",
  "Debt Risk",
  "Brand Risk",
]);
export type RiskCategoryName = z.infer<typeof RiskCategoryName>;

export const RiskCategory = z.object({
  name: RiskCategoryName,
  tier: RiskTier,
  score: z.number().int().min(0).max(100),
  note: z.string().nullable().optional(),
});
export type RiskCategory = z.infer<typeof RiskCategory>;

export const RiskAssessment = z.object({
  deal_id: z.string().uuid(),
  overall: RiskTier,
  score: z.number().int().min(0).max(100),
  by_category: z.array(RiskCategory).default([]),
});
export type RiskAssessment = z.infer<typeof RiskAssessment>;

export const Insight = z.object({
  title: z.string().min(1).max(200),
  body: z.string().min(1).max(4000),
});
export type Insight = z.infer<typeof Insight>;

export const ScenarioSummary = z.object({
  name: z.string().min(1).max(80),
  probability: z.number().min(0).max(1),
  irr: z.number(),
  coc: z.number(),
  multiple: z.number().nonnegative(),
  exit_value: z.number().nonnegative(),
});
export type ScenarioSummary = z.infer<typeof ScenarioSummary>;

export const AnalysisReport = z.object({
  deal_id: z.string().uuid(),
  summary: z.array(z.string()).default([]),
  risks: RiskAssessment,
  insights: z.array(Insight).default([]),
  scenarios: z.array(ScenarioSummary).default([]),
});
export type AnalysisReport = z.infer<typeof AnalysisReport>;

// ─────────────────────────── Gates ───────────────────────────

const GateDecisionBase = z.object({
  deal_id: z.string().uuid(),
  tenant_id: z.string().min(1),
  decided_by: z.string().uuid(),
  decided_at: z.string().datetime(),
  approved: z.boolean(),
  decision: z.enum(["approve", "reject", "request_changes"]),
  comment: z.string().max(4000).nullable().optional(),
});
export const GateDecision = GateDecisionBase;
export type GateDecision = z.infer<typeof GateDecision>;

export const Gate1Decision = GateDecisionBase.extend({
  edits: z.record(z.string(), z.string()).default({}),
  reextract_documents: z.array(z.string().uuid()).default([]),
});
export type Gate1Decision = z.infer<typeof Gate1Decision>;

// ─────────────────────────── Cost ───────────────────────────

export const AgentCost = z.object({
  agent: z.string().min(1).max(80),
  calls: z.number().int().nonnegative().default(0),
  input_tokens: z.number().int().nonnegative().default(0),
  output_tokens: z.number().int().nonnegative().default(0),
  cache_read_tokens: z.number().int().nonnegative().default(0),
  cache_creation_tokens: z.number().int().nonnegative().default(0),
  // Decimals are serialized as strings by Pydantic; accept both.
  cost_usd: z.union([z.string(), z.number()]).transform((v) => Number(v)),
  avg_latency_ms: z.number().nonnegative().default(0),
});
export type AgentCost = z.infer<typeof AgentCost>;

export const DealCostReport = z.object({
  deal_id: z.string().uuid(),
  total_cost_usd: z.union([z.string(), z.number()]).transform((v) => Number(v)),
  budget_usd: z.union([z.string(), z.number()]).transform((v) => Number(v)),
  cache_hit_rate: z.number().min(0).max(1).default(0),
  by_agent: z.array(AgentCost).default([]),
  by_model: z.record(z.string(), AgentCost).default({}),
  timeline: z.array(ModelCall).default([]),
  generated_at: z.string().datetime(),
});
export type DealCostReport = z.infer<typeof DealCostReport>;

export const Gate2Decision = GateDecisionBase.extend({
  recommendation: z.enum([
    "Proceed_to_LOI",
    "Proceed_with_Conditions",
    "Pass",
    "Refer_Up",
  ]),
  edits: z.record(z.string(), z.string()).default({}),
  waivers_granted: z.array(z.string()).default([]),
  waiver_justification: z.string().max(2000).nullable().optional(),
}).superRefine((val, ctx) => {
  if (val.waivers_granted.length === 0) return;
  if (!val.waiver_justification || val.waiver_justification.trim().length < 50) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      path: ["waiver_justification"],
      message: "must be at least 50 characters when waivers_granted is non-empty",
    });
  }
});
export type Gate2Decision = z.infer<typeof Gate2Decision>;

// ─────────────────────────── Verification ───────────────────────────

// Mirror of fondok_schemas.verification.CitationStatus / VerificationCheck /
// VerificationReport. Drives the IC-grounding score the UI surfaces next
// to every memo: did the model's cited number actually appear in the
// cited page? `pass_rate` is computed client-side from `checks` so the
// persisted shape stays compact.

export const CitationStatus = z.enum([
  "match",
  "close",
  "mismatch",
  "unverifiable",
]);
export type CitationStatus = z.infer<typeof CitationStatus>;

export const VerificationCheck = z.object({
  field_name: z.string().min(1).max(200),
  cited_value: z.string().max(200),
  parsed_value: z.number().nullable().optional(),
  found_in_source: z.number().nullable().optional(),
  delta_abs: z.number().nullable().optional(),
  delta_pct: z.number().nullable().optional(),
  status: CitationStatus,
  source_doc_id: z.string().uuid().nullable().optional(),
  source_page: z.number().int().min(1).nullable().optional(),
  excerpt: z.string().max(400).nullable().optional(),
});
export type VerificationCheck = z.infer<typeof VerificationCheck>;

export const VerificationReport = z.object({
  deal_id: z.string().uuid(),
  checks: z.array(VerificationCheck).default([]),
  generated_at: z.string().datetime(),
});
export type VerificationReport = z.infer<typeof VerificationReport>;

/**
 * Share of verifiable checks where the cited number appeared in the
 * source page. Unverifiable checks (no parseable number on the cited
 * page) are excluded from the denominator. Returns 0.0 when nothing is
 * verifiable — the safe default for a deal with no grounding.
 */
export function verificationPassRate(report: VerificationReport): number {
  const verifiable = report.checks.filter((c) => c.status !== "unverifiable");
  if (verifiable.length === 0) return 0.0;
  const passed = verifiable.filter(
    (c) => c.status === "match" || c.status === "close",
  );
  return passed.length / verifiable.length;
}

// ─────────────────── Lineage — the evidence chain (Phase 2.3) ───────────────
//
// Mirror of packages/schemas-py/fondok_schemas/lineage.py, served by
// `GET /deals/{id}/lineage`. One graph joining the per-value provenance
// traces above, the assumption sources, the extraction rows and their pages,
// the analyst's overrides and the IC memo's citations.
//
// Edges read left to right as "src ⟨rel⟩ dst" and always descend: following
// the edges whose `src` is the current node walks a root DOWN toward the
// evidence, one step per level.

/** What a node is. The prefix on `LineageNode.id` mirrors it 1:1. */
export const NodeKind = z.enum([
  "kpi", // kpi:returns.levered_irr
  "engine_value", // engine:expense.years[0].noi
  "assumption", // assumption:starting_occupancy
  "normalized_line", // line:<extraction_result_id>:<concept> — reserved
  "extracted_field", // field:<extraction_result_id>:<field_name>
  "document", // doc:<document_id>
  "page", // page:<document_id>:<n>
  "override", // override:<assumption_key>
  "seed", // seed:<assumption_key>
  "benchmark", // benchmark:<assumption_key>
  "memo_section", // memo:<section_id>
]);
export type NodeKind = z.infer<typeof NodeKind>;

/** How a node relates to the node it points at. */
export const EdgeRel = z.enum([
  "computed_from",
  "seeded_from",
  "normalized_from",
  "extracted_from",
  "located_on",
  "overridden_by",
  "cited_in",
]);
export type EdgeRel = z.infer<typeof EdgeRel>;

/**
 * FON-65 grounding classification carried through from a value's trace.
 * Mirror of fondok_schemas.provenance.State — declared here because the TS
 * ValueTrace above predates the tag and does not carry it yet.
 */
export const LineageState = z.enum([
  "document_sourced",
  "linked",
  "assumption",
  "calculated",
  "awaiting_data",
  "needs_review",
]);
export type LineageState = z.infer<typeof LineageState>;

export const LineageNode = z.object({
  id: z.string(),
  kind: NodeKind,
  label: z.string(),
  value: z.union([z.number(), z.string()]).nullable().optional(),
  unit: z.string().nullable().optional(),
  concept: z.string().nullable().optional(),
  source: z.string().nullable().optional(),
  state: LineageState.nullable().optional(),
  reason: ReasonCode.nullable().optional(),
  meta: z.record(z.string(), z.unknown()).default({}),
});
export type LineageNode = z.infer<typeof LineageNode>;

export const LineageEdge = z.object({
  src: z.string(),
  dst: z.string(),
  rel: EdgeRel,
  formula: z.string().nullable().optional(),
  /**
   * `meta.link` says HOW the link was established: `"asserted"` /
   * `"traces_to"` (the engine said so) vs `"name_match"` / `"bridge"` (the
   * lineage service inferred it). See LineageRecord.meta.link_provenance.
   */
  meta: z.record(z.string(), z.unknown()).default({}),
});
export type LineageEdge = z.infer<typeof LineageEdge>;

export const LineageRecord = z.object({
  deal_id: z.string().uuid(),
  run_id: z.string().uuid().nullable().optional(),
  registry_version: z.number().int(),
  pipeline_version: z.string(),
  generated_at: z.string().datetime(),
  /** Node ids of the KPI roots — the entry points a UI offers. */
  roots: z.array(z.string()).default([]),
  nodes: z.array(LineageNode).default([]),
  edges: z.array(LineageEdge).default([]),
  /**
   * Every link the walk could not complete. `concept` holds either the
   * ontology concept id or the full node id the refusal belongs to, so a
   * consumer can attach each one to the exact step it broke on.
   */
  unresolved: z.array(Refusal).default([]),
  /** A document was uploaded — or the deal edited — after the run started. */
  stale: z.boolean().default(false),
  /**
   * `meta.link_provenance` tallies the edges' `link` kinds across the graph —
   * `{ asserted, traces_to, name_match, bridge }` — so how much of the chain
   * the engines assert (the first two) versus how much the lineage service
   * infers (the last two) is measurable per deal.
   */
  meta: z.record(z.string(), z.unknown()).default({}),
});
export type LineageRecord = z.infer<typeof LineageRecord>;
