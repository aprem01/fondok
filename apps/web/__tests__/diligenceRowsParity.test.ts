/**
 * Cross-language parity fixture for the IC Memo tab's diligence rows.
 *
 * The web builds "Diligence & open items" in the browser
 * (`buildDiligenceRows`, lib/diligenceRows.ts) over the worker's variance
 * flags as `useVariance` maps them (`mapWorkerFlag`). The memo PDF prints
 * the SAME rows from a Python port (`apps/worker/app/export/diligence_rows.py`).
 * Both read this one fixture: the web test regenerates it from the
 * TypeScript rules and fails if the committed file drifts; the worker test
 * asserts the port reproduces every expected string byte for byte.
 *
 * Two sections:
 *  • `cases`  — VarianceFlag[] + status map → rows / open-critical / summary;
 *  • `mapped` — worker `VarianceFlagResult` → the web `VarianceFlag`
 *    (`format`, `field_label`, `noi_impact_usd`, `explanation` …), so the
 *    payload derives those fields exactly as the tab does. QA round-6 review:
 *    the PDF keyed "percent" on the substring "occupancy" and printed a
 *    gop_margin flag as "$0 against $0"; this section is what stops that.
 *
 * Regenerate after an intentional rule change:
 *   WRITE_DILIGENCE_ROWS_FIXTURE=1 pnpm vitest run __tests__/diligenceRowsParity.test.ts
 * then re-run the worker's tests/test_diligence_rows_parity.py.
 */
import { describe, expect, it } from 'vitest';
import { readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import {
  buildDiligenceRows,
  diligenceSummary,
  openCriticalCount,
  type DiligenceRow,
  type DiligenceStatusMap,
} from '@/lib/diligenceRows';
import { mapWorkerFlag } from '@/lib/hooks/useVariance';
import type { VarianceFlagResult } from '@/lib/api';
import type { VarianceFlag } from '@/lib/variance';

export const FIXTURE_PATH = path.resolve(__dirname, '../../worker/tests/fixtures/diligence_rows_parity.json');

const T12_FILE = 'Copy of The Angler_s - March 2025 Financials.xlsx';
const RULE = 'BROKER_VS_T12_NOI_VARIANCE';

/** A consolidated broker-vs-actual flag as `mapWorkerFlag` shapes it. */
function flag(over: Partial<VarianceFlag> & Pick<VarianceFlag, 'metric' | 'severity'>): VarianceFlag {
  const broker = over.broker_value;
  const actual = over.t12_value;
  const delta = broker != null && actual != null ? broker - actual : undefined;
  const concept = over.concept ?? over.metric;
  const basis = over.impact_basis ?? 'other';
  return {
    flag_id: `${RULE}-0`,
    rule_id: RULE,
    field_label: over.field_label ?? concept,
    broker_overstates: (broker ?? 0) > (actual ?? 0),
    variance_abs: delta,
    variance_pct: delta != null && actual ? delta / actual : undefined,
    format: 'currency',
    noi_impact_usd: basis === 'noi' ? Math.abs(delta ?? 0) : 0,
    explanation: `${over.field_label ?? concept}: broker vs the actual.`,
    recommended_action: 'Review the cited actual line and re-underwrite the broker assumption.',
    source_documents: [],
    concept,
    impact_basis: basis,
    basis_mismatch: false,
    unit_note: null,
    source_doc_type: null,
    actual_source: T12_FILE,
    actual_basis: null,
    raw_fields: [],
    ...over,
  };
}

/**
 * b67bfdee on 6614c498 — the six flags behind the rows the live IC Memo tab
 * printed on 2026-12-08, reconstructed from the rendered strings (the tab
 * showed $15.9M vs $13.8M at 15.3%, $17K vs $1.3M at 98.6%, …). Input order
 * is deliberately NOT the display order so the sort is exercised.
 */
const KIMPTON_FLAGS: VarianceFlag[] = [
  flag({ metric: 'noi', severity: 'CRITICAL', field_label: 'NOI', impact_basis: 'noi', broker_value: 3_355_801, t12_value: 2_346_714.13, source_documents: [{ document_id: 'b67bfdee', page: 12, field: 'noi' }] }),
  flag({ metric: 'rooms_dept_expense', severity: 'CRITICAL', field_label: 'Rooms dept expense', broker_value: 2_536_440, t12_value: 2_760_000 }),
  flag({
    metric: 'total_revenue',
    severity: 'CRITICAL',
    field_label: 'Total revenue',
    impact_basis: 'revenue',
    broker_value: 15_911_400,
    t12_value: 13_800_000,
    raw_fields: [
      { field: 'broker_proforma.total_revenue_usd', rule_id: RULE, severity: 'Critical', broker: 15_911_400, actual: 13_800_000, delta: 2_111_400, delta_pct: 0.153, source_page: 4, source_doc_type: 'OM', source_document: 'Anglers OM.pdf', unit_note: null, excluded_reason: null, basis_mismatch: false },
      { field: 'ttm_summary_per_om.total_revenue', rule_id: null, severity: 'Info', broker: 13_512_000, actual: null, delta: null, delta_pct: null, source_page: 9, source_doc_type: 'OM', source_document: 'Anglers OM.pdf', unit_note: null, excluded_reason: "the OM's own trailing history, not a broker projection", basis_mismatch: false },
    ],
  }),
  flag({ metric: 'departmental_expenses', severity: 'CRITICAL', field_label: 'Departmental expenses', impact_basis: 'expense', broker_value: 6_121_500, t12_value: 5_300_000 }),
  flag({ metric: 'other_revenue', severity: 'CRITICAL', field_label: 'Other revenue', impact_basis: 'revenue', broker_value: 17_400, t12_value: 1_254_000 }),
  flag({ metric: 'fb_dept_expense', severity: 'CRITICAL', field_label: 'F&B dept expense', broker_value: 3_594_100, t12_value: 2_540_000 }),
];

const PERCENT_GOP_MARGIN = flag({
  metric: 'gop_margin',
  severity: 'WARN',
  field_label: 'GOP margin',
  format: 'percent',
  broker_value: 0.42,
  t12_value: 0.38,
  actual_basis: 'derived: GOP ÷ total revenue',
  raw_fields: [
    { field: 'broker_proforma.gop_margin_pct', rule_id: RULE, severity: 'Warn', broker: 0.42, actual: 0.38, delta: 0.04, delta_pct: 0.10526315789473684, source_page: 6, source_doc_type: null, source_document: null, unit_note: 'percent read as a fraction', excluded_reason: null, basis_mismatch: false },
  ],
});

const BASIS_MISMATCH_OCCUPANCY = flag({
  metric: 'occupancy',
  severity: 'INFO',
  field_label: 'Occupancy',
  format: 'percent',
  impact_basis: 'revenue',
  broker_value: 83,
  t12_value: 0.716,
  basis_mismatch: true,
  explanation: 'Occupancy: the broker figure (8300.0%) and the actual (71.6%) are not on the same basis — needs review.',
  raw_fields: [
    { field: 'ttm_summary_per_om.occupancy_pct', rule_id: RULE, severity: 'Info', broker: 83, actual: 0.716, delta: 82.284, delta_pct: 114.93, source_page: null, source_doc_type: 'OM', source_document: 'Anglers OM.pdf', unit_note: null, excluded_reason: null, basis_mismatch: true },
    { field: 'str_trend.occupancy', rule_id: null, severity: 'Info', broker: 0.69, actual: null, delta: null, delta_pct: null, source_page: 2, source_doc_type: 'STR', source_document: 'STR Trend Mar-25.xlsx', unit_note: null, excluded_reason: 'an STR comp-set figure, not a broker claim', basis_mismatch: false },
  ],
});

const VS_MARKET_ADR_GROWTH = flag({
  metric: 'broker_adr_growth_vs_market',
  severity: 'WARN',
  rule_id: 'BROKER_VS_CBRE_ADR_GROWTH',
  field_label: 'Broker ADR growth vs market',
  broker_value: 0.06,
  t12_value: 0.03,
  explanation: 'Broker projects 6.0% Y1 ADR growth vs CBRE 3.0%',
  actual_source: null,
});

const NOI_WITH_IMPACT = flag({
  metric: 'noi',
  severity: 'CRITICAL',
  field_label: 'NOI',
  impact_basis: 'noi',
  broker_value: 5_200_000,
  t12_value: 4_181_000,
  actual_source: 'T-12 P&L Jan–Dec 2025.xlsx',
  source_documents: [{ document_id: 'deal-1', page: 3, field: 'noi' }],
});

/** Same severity, same |variance|, one with no variance_abs at all (the tab reads 0, never broker − actual). */
const SORT_TIES: VarianceFlag[] = [
  flag({ metric: 'insurance', severity: 'INFO', field_label: 'Insurance', broker_value: 500_000, t12_value: 400_000 }),
  flag({ metric: 'rooms_revenue', severity: 'WARN', field_label: 'Rooms revenue', impact_basis: 'revenue', broker_value: 12_950_000, t12_value: 12_300_000 }),
  flag({ metric: 'mgmt_fee', severity: 'WARN', field_label: 'Management fee', impact_basis: 'expense', broker_value: 900_000, t12_value: 1_550_000 }),
  // No variance_abs → sorts as 0 (after the two above) although broker − actual would be the largest.
  flag({ metric: 'utilities', severity: 'WARN', field_label: 'Utilities', impact_basis: 'expense', broker_value: 9_000_000, t12_value: 700_000, variance_abs: undefined, variance_pct: undefined }),
  flag({ metric: 'ffe_reserve', severity: 'CRITICAL', field_label: 'FF&E reserve', impact_basis: 'expense', broker_value: 300_000, t12_value: 450_000 }),
  flag({ metric: 'other_expense', severity: 'WARN', field_label: 'Other expense', impact_basis: 'expense', broker_value: 1_650_000, t12_value: 1_000_000 }),
  flag({ metric: 'gop', severity: 'CRITICAL', field_label: 'GOP', impact_basis: 'noi', broker_value: 6_000_000, t12_value: 5_850_000 }),
  flag({ metric: 'parking_revenue', severity: 'INFO', field_label: 'Parking revenue', impact_basis: 'revenue', broker_value: 240_000, t12_value: 140_000 }),
];

/**
 * Review pass 5 (F33): two Critical rows — one with a 50K delta, one whose
 * delta is absent although broker − actual would be 9M. The absent one sorts
 * as 0, after the 50K row, on both surfaces.
 */
const ABSENT_DELTA_SORT: VarianceFlag[] = [
  flag({ metric: 'noi', severity: 'CRITICAL', field_label: 'NOI', impact_basis: 'noi', broker_value: 10_000_000, t12_value: 1_000_000, variance_abs: undefined, variance_pct: undefined, noi_impact_usd: 0 }),
  flag({ metric: 'ffe_reserve', severity: 'CRITICAL', field_label: 'FF&E reserve', impact_basis: 'expense', broker_value: 300_000, t12_value: 350_000 }),
];

/**
 * Review pass 2 (F12): a flag with no broker figure, no actual, or neither
 * states no direction — the title is the label alone. The Kimpton export
 * fixture's "Insurance / Key" row (a value against a threshold band) is the
 * live example that printed "broker understates the actual".
 */
const THRESHOLD_BAND = flag({
  metric: 'insurance_per_key',
  severity: 'INFO',
  field_label: 'Insurance / Key',
  value: 3803,
  threshold_min: 2500,
  threshold_max: 8000,
  explanation: 'Acceptable for Miami Beach coastal exposure.',
  actual_source: null,
});
const NULL_BROKER = flag({ metric: 'adr', severity: 'WARN', field_label: 'ADR', t12_value: 385, explanation: 'ADR: the broker materials state no ADR.' });
const NULL_ACTUAL = flag({
  metric: 'revpar',
  severity: 'WARN',
  field_label: 'RevPAR',
  broker_value: 298.5,
  variance_pct: 0.05,
  explanation: 'RevPAR: no actual RevPAR is stated in the T-12.',
});

export const CASES: { name: string; flags: VarianceFlag[]; status: DiligenceStatusMap }[] = [
  { name: 'kimpton_b67_six_critical_all_open', flags: KIMPTON_FLAGS, status: {} },
  { name: 'percent_format_gop_margin', flags: [PERCENT_GOP_MARGIN], status: {} },
  { name: 'basis_mismatch_occupancy_no_severity', flags: [BASIS_MISMATCH_OCCUPANCY], status: {} },
  { name: 'vs_market_adr_growth', flags: [VS_MARKET_ADR_GROWTH], status: {} },
  { name: 'noi_impact_usd_resolved_with_note', flags: [NOI_WITH_IMPACT], status: { noi: { status: 'Resolved', note: 'Tied to the T-12' } } },
  { name: 'eight_flags_ties_and_missing_variance_abs_sliced_to_six', flags: SORT_TIES, status: {} },
  { name: 'absent_variance_abs_sorts_as_zero_after_a_small_delta', flags: ABSENT_DELTA_SORT, status: {} },
  {
    name: 'two_flags_resolved_and_accepted',
    flags: [KIMPTON_FLAGS[2], KIMPTON_FLAGS[0]],
    status: { total_revenue: { status: 'Accepted' }, noi: { status: 'Resolved' } },
  },
  {
    name: 'mixed_statuses_singular_count',
    flags: [KIMPTON_FLAGS[0], KIMPTON_FLAGS[1], PERCENT_GOP_MARGIN],
    status: { noi: { status: 'Accepted' }, gop_margin: { status: 'Resolved' } },
  },
  { name: 'threshold_band_flag_has_no_direction', flags: [THRESHOLD_BAND], status: {} },
  { name: 'null_broker_only_has_no_direction', flags: [NULL_BROKER], status: {} },
  { name: 'null_actual_only_has_no_direction_even_with_a_pct', flags: [NULL_ACTUAL], status: {} },
  { name: 'no_flags', flags: [], status: {} },
];

/** Worker rows (`GET /analysis/{id}/variance`) → the web flag the tab reads. */
export const MAPPED: { name: string; input: VarianceFlagResult; index: number; dealId: string }[] = [
  {
    // No note, no concept, no impact_basis — every derived field takes the fallback.
    name: 'noi_bare_row_derives_label_basis_impact_and_explanation',
    input: { field: 'noi', rule_id: 'USALI-NOI-01', severity: 'critical', actual: 4_181_000, broker: 5_200_000, delta: 1_019_000, delta_pct: -0.196, source_page: 3, note: null },
    index: 0,
    dealId: 'deal-1',
  },
  {
    name: 'occupancy_pct_path_is_percent_format',
    input: { field: 'ttm_summary_per_om.occupancy_pct', rule_id: null, severity: 'Warn', actual: 0.716, broker: 0.754, delta: 0.038, delta_pct: 0.0531, source_page: null, note: null, actual_source: 'STR Trend Mar-25.xlsx' },
    index: 1,
    dealId: 'deal-1',
  },
  {
    name: 'gop_margin_is_percent_format_on_the_web_too',
    input: { field: 'gop_margin', rule_id: RULE, severity: 'Warn', actual: 0.38, broker: 0.42, delta: 0.04, delta_pct: 0.10526315789473684, source_page: 6, note: 'GOP margin: broker 42.0% vs actual 38.0%.', concept: 'gop_margin', concept_label: 'GOP margin', impact_basis: 'other' },
    index: 2,
    dealId: 'deal-1',
  },
  {
    name: 'consolidated_rooms_revenue_with_raw_rows_and_mismatch',
    input: {
      field: 'rooms_revenue',
      rule_id: RULE,
      severity: 'Critical',
      actual: 12_300_000,
      broker: 12_950_000,
      delta: 650_000,
      delta_pct: 0.0528,
      source_page: 4,
      note: 'Rooms revenue: broker proforma $12,950,000 vs T-12 actual $12,300,000 — broker overstates the T-12 by 5.3%.',
      concept: 'rooms_revenue',
      concept_label: 'Rooms revenue',
      impact_basis: 'revenue',
      basis_mismatch: true,
      unit_note: 'thousands read as dollars',
      source_doc_type: 'OM',
      actual_source: T12_FILE,
      actual_basis: 'derived: RevPAR × 132 keys × 366 days',
      raw_fields: [
        { field: 'broker_proforma.rooms_revenue_usd', rule_id: RULE, severity: 'Critical', broker: 12_950_000, actual: 12_300_000, delta: 650_000, delta_pct: 0.0528, source_page: 4, source_doc_type: 'OM', source_document: 'Anglers OM.pdf' },
        { field: 'broker.rooms_revenue', severity: 'Warn', broker: 12_900, unit_note: 'thousands read as dollars', excluded_reason: 'unit could not be established', basis_mismatch: true },
      ],
    },
    index: 3,
    dealId: 'deal-2',
  },
  {
    name: 'vs_market_path_without_label_is_humanised_and_percent',
    input: { field: 'broker_adr_growth_vs_market', rule_id: 'BROKER_VS_CBRE_ADR_GROWTH', severity: 'Warn', actual: 0.03, broker: 0.06, delta: 0.03, delta_pct: 1.0, source_page: null, note: 'Broker projects 6.0% Y1 ADR growth vs CBRE 3.0%' },
    index: 4,
    dealId: 'deal-1',
  },
  {
    name: 'empty_row_omits_absent_numbers',
    input: { field: 'occupancy', rule_id: null, severity: 'info', actual: null, broker: null, delta: null, delta_pct: null, source_page: null, note: null },
    index: 5,
    dealId: 'deal-1',
  },
  {
    // Review pass 2 (F14): String(n) keeps fixed notation down to 1e-6 — "0.00001",
    // never "1e-05" — and Delta is toLocaleString('en-US') ("-0" for -0.00001).
    name: 'tiny_figures_print_as_javascript_string_does',
    input: { field: 'noi', rule_id: null, severity: 'Warn', actual: 0.00002, broker: 0.00001, delta: -0.00001, delta_pct: -0.5, source_page: null, note: null },
    index: 6,
    dealId: 'deal-1',
  },
  {
    // …and up to 1e21 — "200000000000000000", never "2e+17".
    name: 'huge_figures_print_as_javascript_string_does',
    input: { field: 'total_revenue', rule_id: null, severity: 'Info', actual: 1.5e17, broker: 2e17, delta: 5e16, delta_pct: 0.3333, source_page: null, note: null },
    index: 7,
    dealId: 'deal-1',
  },
  // Review pass 3 (F17): Intl rounds the SHORTEST decimal of the double, not its
  // exact binary value — 1.0005 sits a hair under in binary yet prints "1.001".
  // Each Delta below is what node printed for toLocaleString('en-US').
  {
    name: 'half_way_delta_rounds_up_as_intl_does',
    input: { field: 'adr', rule_id: null, severity: 'Info', actual: 250.0005, broker: 251.001, delta: 1.0005, delta_pct: 0.004, source_page: null, note: null },
    index: 8,
    dealId: 'deal-1',
  },
  {
    name: 'negative_half_way_delta_rounds_away_as_intl_does',
    input: { field: 'adr', rule_id: null, severity: 'Info', actual: 251.001, broker: 250.0005, delta: -1.0005, delta_pct: -0.004, source_page: null, note: null },
    index: 9,
    dealId: 'deal-1',
  },
  {
    name: 'exact_tie_delta_keeps_three_digits_then_strips',
    input: { field: 'revpar', rule_id: null, severity: 'Info', actual: 1232.0675, broker: 2466.635, delta: 1234.5675, delta_pct: 1.002, source_page: null, note: null },
    index: 10,
    dealId: 'deal-1',
  },
  {
    name: 'eighth_scaled_delta_and_a_two_point_five_broker',
    input: { field: 'occupancy', rule_id: null, severity: 'Info', actual: 2.4875, broker: 2.5, delta: 0.0125, delta_pct: 0.005, source_page: null, note: null },
    index: 11,
    dealId: 'deal-1',
  },
  // Review pass 4 (F29): with no impact_basis the web derives it from the concept —
  // 'noi' for the NOI_CONCEPTS list (noi, gop), 'other' for everything else. A
  // member and a non-member pin the list for the worker's adapter.
  {
    name: 'gop_without_basis_derives_noi_impact',
    input: { field: 'gop', rule_id: RULE, severity: 'Critical', actual: 5_850_000, broker: 6_000_000, delta: 150_000, delta_pct: 0.0256, source_page: 7, note: 'GOP: broker vs actual.' },
    index: 12,
    dealId: 'deal-1',
  },
  {
    name: 'rooms_revenue_without_basis_is_other',
    input: { field: 'rooms_revenue', rule_id: RULE, severity: 'Warn', actual: 12_300_000, broker: 12_950_000, delta: 650_000, delta_pct: 0.0528, source_page: 4, note: 'Rooms revenue: broker vs actual.' },
    index: 13,
    dealId: 'deal-1',
  },
  // Review pass 5 (F33): a flag with no delta keeps variance_abs absent and a
  // zero NOI impact — the web never derives broker − actual (9M here), and the
  // worker adapter must not either, or the two surfaces sort differently.
  {
    name: 'no_delta_keeps_variance_abs_absent_never_broker_minus_actual',
    input: { field: 'noi', rule_id: RULE, severity: 'Critical', actual: 1_000_000, broker: 10_000_000, delta: null, delta_pct: null, source_page: 3, note: 'NOI: broker vs actual.' },
    index: 14,
    dealId: 'deal-1',
  },
  // F33: a blank concept stamp falls through to conceptKey(field), like a
  // missing one — so the basis still derives as 'noi'.
  {
    name: 'blank_concept_falls_through_to_concept_key',
    input: { field: 'usali.noi_usd', rule_id: RULE, severity: 'Critical', actual: 4_181_000, broker: 5_200_000, delta: 1_019_000, delta_pct: -0.196, source_page: 3, note: 'NOI: broker vs actual.', concept: '' },
    index: 15,
    dealId: 'deal-1',
  },  // Review pass 18: an ADR spelled as a "rate" stays dollars; a share and an
  // occupancy rate are percent; a _usd path is dollars whatever its words.
  {
    name: 'average_daily_rate_is_currency_not_percent',
    input: { field: 'broker_proforma.average_daily_rate', rule_id: RULE, severity: 'Warn', actual: 270, broker: 285, delta: 15, delta_pct: 0.05555555555555555, source_page: 4, note: null },
    index: 16,
    dealId: 'deal-1',
  },
  {
    name: 'market_share_is_percent',
    input: { field: 'broker_proforma.market_share', rule_id: RULE, severity: 'Info', actual: 0.10, broker: 0.12, delta: 0.02, delta_pct: 0.2, source_page: 4, note: null },
    index: 17,
    dealId: 'deal-1',
  },
  // Review pass 19: the percent words are anchored at the END of the path.
  {
    name: 'occupancy_tax_is_currency',
    input: { field: 'broker_proforma.occupancy_tax', rule_id: RULE, severity: 'Info', actual: 400000, broker: 450000, delta: 50000, delta_pct: 0.125, source_page: 4, note: null },
    index: 19,
    dealId: 'deal-1',
  },
  {
    name: 'debt_service_coverage_ratio_is_not_percent',
    input: { field: 'broker_proforma.debt_service_coverage_ratio', rule_id: RULE, severity: 'Info', actual: 1.25, broker: 1.35, delta: 0.1, delta_pct: 0.08, source_page: 4, note: null },
    index: 20,
    dealId: 'deal-1',
  },
  {
    name: 'gop_margin_pct_path_is_percent',
    input: { field: 'broker_proforma.gop_margin_pct', rule_id: RULE, severity: 'Info', actual: 0.38, broker: 0.42, delta: 0.04, delta_pct: 0.105, source_page: 4, note: null },
    index: 21,
    dealId: 'deal-1',
  },
  {
    name: 'growth_usd_path_is_currency',
    input: { field: 'broker_proforma.noi_growth_usd', rule_id: RULE, severity: 'Info', actual: 100000, broker: 150000, delta: 50000, delta_pct: 0.5, source_page: 4, note: null },
    index: 18,
    dealId: 'deal-1',
  },
];

type Fixture = {
  cases: { name: string; flags: VarianceFlag[]; status: DiligenceStatusMap; expected: { rows: DiligenceRow[]; open_critical: number; summary: string } }[];
  mapped: { name: string; input: VarianceFlagResult; index: number; deal_id: string; expected: VarianceFlag }[];
};

function generate(): Fixture {
  return {
    cases: CASES.map((c) => {
      const rows = buildDiligenceRows(c.flags, c.status);
      const open_critical = openCriticalCount(rows);
      return { name: c.name, flags: c.flags, status: c.status, expected: { rows, open_critical, summary: diligenceSummary(open_critical) } };
    }),
    mapped: MAPPED.map((m) => ({ name: m.name, input: m.input, index: m.index, deal_id: m.dealId, expected: mapWorkerFlag(m.input, m.index, m.dealId) })),
  };
}

describe('diligence rows parity fixture', () => {
  it('the committed fixture equals what the TypeScript rules produce today', () => {
    const generated = generate();
    if (process.env.WRITE_DILIGENCE_ROWS_FIXTURE === '1') {
      writeFileSync(FIXTURE_PATH, JSON.stringify(generated, null, 2) + '\n');
    }
    const committed = JSON.parse(readFileSync(FIXTURE_PATH, 'utf8')) as Fixture;
    // JSON drops `undefined` members; compare through the same round trip.
    expect(committed).toEqual(JSON.parse(JSON.stringify(generated)));
  });

  it('the Kimpton case reproduces the six rows the live tab rendered on 2026-12-08', () => {
    const rows = buildDiligenceRows(CASES[0].flags, CASES[0].status);
    expect(rows.map((r) => r.title)).toEqual([
      'Total revenue — broker overstates the actual by 15.3%',
      'Other revenue — broker understates the actual by 98.6%',
      'F&B dept expense — broker overstates the actual by 41.5%',
      'NOI — broker overstates the actual by 43.0%',
      'Departmental expenses — broker overstates the actual by 15.5%',
      'Rooms dept expense — broker understates the actual by 8.1%',
    ]);
    expect(rows.map((r) => r.body)).toEqual([
      `Total revenue: broker materials report $15.9M against $13.8M in ${T12_FILE}.`,
      `Other revenue: broker materials report $17K against $1.3M in ${T12_FILE}.`,
      `F&B dept expense: broker materials report $3.6M against $2.5M in ${T12_FILE}.`,
      `NOI: broker materials report $3.4M against $2.3M in ${T12_FILE}.`,
      `Departmental expenses: broker materials report $6.1M against $5.3M in ${T12_FILE}.`,
      `Rooms dept expense: broker materials report $2.5M against $2.8M in ${T12_FILE}.`,
    ]);
    expect(rows.map((r) => r.impact)).toEqual([
      'Revenue-line variance — NOI impact not estimated',
      'Revenue-line variance — NOI impact not estimated',
      'NOI impact not estimated',
      'Estimated NOI impact $1.0M · broker figure taken at face vs. the actual',
      'Expense-line variance — NOI impact not estimated',
      'NOI impact not estimated',
    ]);
    expect(rows.every((r) => r.severity === 'Critical' && r.status === 'Open' && r.headline === r.title)).toBe(true);
    expect(diligenceSummary(openCriticalCount(rows))).toBe('6 critical diligence items remain open');
  });

  it('a percent-format flag prints percentages and points, never "$0 against $0"', () => {
    const [row] = buildDiligenceRows([PERCENT_GOP_MARGIN], {});
    expect(row.title).toBe('GOP margin — broker overstates the actual by 4.0 pts');
    expect(row.body).toBe(`GOP margin: broker materials report 42.0% against 38.0% (derived: GOP ÷ total revenue) in ${T12_FILE}.`);
    expect(row.severity).toBe('Minor');
  });

  it('a basis mismatch is reported for review with no variance severity', () => {
    const [row] = buildDiligenceRows([BASIS_MISMATCH_OCCUPANCY], {});
    expect(row.title).toBe('Occupancy — basis mismatch, needs review');
    expect(row.body).toBe(BASIS_MISMATCH_OCCUPANCY.explanation);
    expect(row.impact).toBe('Basis mismatch — the broker and actual figures are not on the same basis; no variance severity assigned');
    expect(row.raw).toContain('field ttm_summary_per_om.occupancy_pct · broker 8300.0% vs actual 71.6% · source OM Anglers OM.pdf · basis mismatch');
    expect(row.raw).toContain('excluded · field str_trend.occupancy · value 69.0% · source STR STR Trend Mar-25.xlsx · an STR comp-set figure, not a broker claim');
  });

  it('a _vs_market flag says the broker projects above the market forecast', () => {
    const [row] = buildDiligenceRows([VS_MARKET_ADR_GROWTH], {});
    expect(row.title).toBe('Broker ADR growth vs market — broker projects 100.0% above the market forecast');
    expect(row.body).toBe('Broker projects 6.0% Y1 ADR growth vs CBRE 3.0%');
    expect(row.impact).toBe('Market-forecast variance — NOI impact not estimated');
  });

  it('sorts by severity then |variance_abs| with a missing variance read as 0, and slices to six', () => {
    const rows = buildDiligenceRows(SORT_TIES, {});
    // Ties keep input order (stable sort): the three WARN flags at |$650K| stay as given.
    expect(rows.map((r) => r.id)).toEqual(['ffe_reserve', 'gop', 'rooms_revenue', 'mgmt_fee', 'other_expense', 'utilities']);
    expect(rows).toHaveLength(6);
  });

  it('statuses from memo_diligence drive the headline and the open-critical count', () => {
    const c = CASES.find((x) => x.name === 'mixed_statuses_singular_count')!;
    const rows = buildDiligenceRows(c.flags, c.status);
    expect(rows.map((r) => r.headline)).toEqual([
      'NOI — broker overstates the actual by 43.0% — variance accepted',
      'Rooms dept expense — broker understates the actual by 8.1%',
      'GOP margin — broker overstates the actual by 4.0 pts — resolved',
    ]);
    expect(diligenceSummary(openCriticalCount(rows))).toBe('1 critical diligence item remains open');
  });

  it('a flag with no broker figure or no actual is titled by its label alone — no direction, no percentage', () => {
    const [band] = buildDiligenceRows([THRESHOLD_BAND], {});
    expect(band.title).toBe('Insurance / Key');
    expect(band.body).toBe('Acceptable for Miami Beach coastal exposure.');
    expect(band.impact).toBe('NOI impact not estimated');
    const [noBroker] = buildDiligenceRows([NULL_BROKER], {});
    expect(noBroker.title).toBe('ADR');
    expect(noBroker.body).toBe(NULL_BROKER.explanation);
    const [noActual] = buildDiligenceRows([NULL_ACTUAL], {});
    expect(noActual.title).toBe('RevPAR');
    expect(noActual.title).not.toContain('by 5.0%');
    for (const row of [band, noBroker, noActual]) {
      expect(row.title).not.toMatch(/overstates|understates/);
    }
  });

  it('Technical detail and the mapped explanation format numbers in en-US, whatever the analyst locale', () => {
    const [row] = buildDiligenceRows([KIMPTON_FLAGS[2]], {});
    expect(row.raw).toContain('broker $15,911,400 vs actual $13,800,000');
    const tiny = MAPPED.find((m) => m.name === 'tiny_figures_print_as_javascript_string_does')!;
    expect(mapWorkerFlag(tiny.input, tiny.index, tiny.dealId).explanation).toBe('Broker pro forma 0.00001 vs the actual 0.00002 on NOI. Delta -0.');
    const huge = MAPPED.find((m) => m.name === 'huge_figures_print_as_javascript_string_does')!;
    expect(mapWorkerFlag(huge.input, huge.index, huge.dealId).explanation).toBe(
      'Broker pro forma 200000000000000000 vs the actual 150000000000000000 on Total Revenue. Delta 50,000,000,000,000,000.',
    );
  });

  it('Intl rounds the shortest decimal of a half-way delta, not its binary value', () => {
    const deltaOf = (name: string) => {
      const m = MAPPED.find((x) => x.name === name)!;
      return /Delta (.*)\.$/.exec(mapWorkerFlag(m.input, m.index, m.dealId).explanation)![1];
    };
    expect(deltaOf('half_way_delta_rounds_up_as_intl_does')).toBe('1.001');
    expect(deltaOf('negative_half_way_delta_rounds_away_as_intl_does')).toBe('-1.001');
    expect(deltaOf('exact_tie_delta_keeps_three_digits_then_strips')).toBe('1,234.568');
    expect(deltaOf('eighth_scaled_delta_and_a_two_point_five_broker')).toBe('0.013');
    expect(mapWorkerFlag(MAPPED[11].input, 11, 'deal-1').explanation).toContain('Broker pro forma 2.5 vs the actual 2.4875');
  });
});
