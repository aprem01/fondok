/**
 * Cross-language parity fixture for the IC Memo narrative.
 *
 * The web builds the memo's AI-drafted thesis, highlights and risks in the
 * browser (`buildRecommendation`, ICMemoTab.tsx). The worker's exports (memo
 * PDF, deck) print the SAME narrative from a Python port
 * (`apps/worker/app/export/memo_narrative.py`). Both read this one fixture:
 * the web test regenerates it from the TypeScript rules and fails if the
 * committed file drifts; the worker test asserts the port reproduces every
 * expected string byte for byte.
 *
 * Regenerate after an intentional rule change:
 *   WRITE_MEMO_NARRATIVE_FIXTURE=1 pnpm vitest run __tests__/memoNarrativeParity.test.ts
 * then re-run the worker's tests/test_memo_narrative_parity.py.
 */
import { describe, expect, it } from 'vitest';
import { readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { buildRecommendation, type DealMetrics } from '@/components/project/ICMemoTab';

export const FIXTURE_PATH = path.resolve(__dirname, '../../worker/tests/fixtures/memo_narrative_parity.json');

const base: DealMetrics = {
  propertyName: 'Fixture Hotel',
  location: null,
  propertyType: null,
  keys: 132,
  purchasePrice: null,
  pricePerKey: null,
  noi: null,
  capRate: null,
  capNa: null,
  capOnRunRate: false,
  entryBasis: 'held_index',
  entryNoi: null,
  inPlaceCap: null,
  t12Ebitda: null,
  t12OutOfDate: null,
  revpar: null,
  adr: null,
  occupancy: null,
  t12Occupancy: null,
  t12Adr: null,
  leveredIrr: null,
  unleveredIrr: null,
  equityMultiple: null,
  dscr: null,
  debtYield: null,
  equity: null,
  holdYears: null,
  renovation: null,
  revenueCagr: null,
  totalRevenue: null,
  totalCost: null,
  loanAmount: null,
  interestRate: null,
  noiMargin: null,
  exitValue: null,
  hasModel: true,
};

/** Every branch of the rule set, plus the Kimpton QA copy as the web rendered it (2026-12-08). */
export const CASES: { name: string; metrics: DealMetrics }[] = [
  {
    // b67bfdee on 6614c498 — the strings the live IC Memo tab printed.
    name: 'kimpton_b67_do_not_proceed_held_index',
    metrics: {
      ...base,
      purchasePrice: 36_400_000,
      pricePerKey: 275_757.5757575758,
      noi: 1_645_780.2,
      capRate: 0.06772,
      capOnRunRate: true,
      entryBasis: 'held_index',
      entryNoi: 2_465_238.377908856,
      inPlaceCap: 0.06447,
      t12Ebitda: 2_346_714.13,
      revpar: 175.21,
      adr: 250.93,
      occupancy: 0.6982,
      t12Occupancy: 0.8321,
      t12Adr: 232.77,
      leveredIrr: 0.06596549323317713,
      unleveredIrr: 0.068062224347751,
      equityMultiple: 1.358321363590246,
      dscr: 0.6237767812183493,
      debtYield: 0.04879869545624088,
      equity: 20_622_900,
      holdYears: 5,
      renovation: 6_300_000,
      revenueCagr: 0.0834,
      totalRevenue: 12_292_000,
      totalCost: 44_282_900,
      loanAmount: 23_660_000,
      interestRate: 0.068,
      noiMargin: 0.134,
      exitValue: 47_047_037.76,
    },
  },
  {
    name: 'proceed_projected_year1_ample_coverage',
    metrics: {
      ...base,
      purchasePrice: 81_000_000,
      pricePerKey: 405_000,
      keys: 200,
      noi: 6_480_000,
      capRate: 0.08,
      capOnRunRate: false,
      entryBasis: 'projected',
      entryNoi: null,
      revpar: 310.4,
      adr: 388,
      occupancy: 0.8,
      leveredIrr: 0.182,
      equityMultiple: 2.05,
      dscr: 1.62,
      debtYield: 0.112,
      holdYears: 7,
      renovation: 0,
      revenueCagr: 0.031,
    },
  },
  {
    name: 'conditions_earlier_run_basis_no_dscr',
    metrics: {
      ...base,
      purchasePrice: 18_250_000,
      pricePerKey: 182_500,
      keys: 100,
      noi: 1_200_000,
      capRate: 0.0712,
      capOnRunRate: false,
      entryBasis: 'earlier_run',
      entryNoi: 1_300_000,
      revpar: 118,
      adr: 160,
      occupancy: 0.7375,
      leveredIrr: 0.138,
      equityMultiple: 1.55,
      dscr: null,
      debtYield: 0.095,
      holdYears: 5,
      renovation: 1_100_000,
      revenueCagr: null,
    },
  },
  {
    name: 'irr_only_no_cap_no_basis_fallback_risks',
    metrics: {
      ...base,
      leveredIrr: 0.09,
      equityMultiple: null,
      revpar: 95.5,
      adr: 140,
      occupancy: 0.682,
      holdYears: null,
    },
  },
  {
    name: 'entry_noi_zero_prints_zero',
    metrics: {
      ...base,
      purchasePrice: 11_000_000,
      pricePerKey: 110_000,
      capRate: 0.0,
      capOnRunRate: false,
      entryBasis: 'held_index',
      entryNoi: 0,
      noi: 0,
      leveredIrr: 0.151,
      equityMultiple: 1.81,
      dscr: 1.31,
      revpar: 80,
      occupancy: 0.5,
      adr: 160,
      debtYield: 0.1,
      holdYears: 3,
    },
  },
  {
    name: 'adr_null_occupancy_null_revpar_only',
    metrics: { ...base, revpar: 142, leveredIrr: 0.125, equityMultiple: 1.42, dscr: 1.25, debtYield: 0.09, holdYears: 10 },
  },
  {
    // Review pass 3 (F22): a closed hotel with a stamped entry NOI equal to the
    // projected Year 1 and no purchase price — closedAtEntry() says normalized
    // (closed) and "n/a, no purchase price"; the worker reads the payload's
    // closed_at_entry stamp to reach the same DealMetrics.
    name: 'closed_no_price_entry_noi_equals_year1_run_rate_note',
    metrics: {
      ...base,
      keys: 120,
      purchasePrice: null,
      pricePerKey: null,
      noi: 2_000_000,
      capRate: null,
      capNa: 'n/a, no purchase price',
      capOnRunRate: true,
      entryBasis: 'held_index',
      entryNoi: 2_000_000,
      inPlaceCap: null,
      t12Ebitda: 1_900_000,
      revpar: 150,
      adr: 210,
      occupancy: 0.714,
      leveredIrr: 0.14,
      equityMultiple: 1.6,
      dscr: 1.25,
      debtYield: 0.1,
      holdYears: 5,
      renovation: 2_000_000,
      revenueCagr: 0.04,
    },
  },
  { name: 'no_model_returns_null', metrics: { ...base, hasModel: false } },
];

type Fixture = { cases: { name: string; metrics: DealMetrics; expected: ReturnType<typeof buildRecommendation> }[] };

function generate(): Fixture {
  return { cases: CASES.map((c) => ({ name: c.name, metrics: c.metrics, expected: buildRecommendation(c.metrics) })) };
}

describe('memo narrative parity fixture', () => {
  it('the committed fixture equals what the TypeScript rules produce today', () => {
    const generated = generate();
    if (process.env.WRITE_MEMO_NARRATIVE_FIXTURE === '1') {
      writeFileSync(FIXTURE_PATH, JSON.stringify(generated, null, 2) + '\n');
    }
    const committed = JSON.parse(readFileSync(FIXTURE_PATH, 'utf8')) as Fixture;
    expect(committed).toEqual(generated);
  });

  it('the Kimpton case reproduces the strings the live tab rendered on 2026-12-08', () => {
    const rec = buildRecommendation(CASES[0].metrics);
    expect(rec?.verdict).toBe('Do Not Proceed');
    expect(rec?.thesis).toBe(
      'At a $36.4M basis ($276K/key), the deal underwrites to a 6.6% levered IRR and a 1.36x equity multiple over a 5-year hold, entering on a 6.8% entry cap against $2.5M of entry NOI (Year 1 at T-12 occupancy and ADR · no displacement · before FF&E reserve), not the $1.6M projected Year-1 NOI. On the current underwriting the deal does not clear our return or coverage hurdles; it should be repriced or restructured before it can be advanced.',
    );
    expect(rec?.highlights).toEqual([
      'Levered IRR of 6.6% sits below a 15% target over a 5-year hold.',
      'Equity multiple of 1.36x returns 1.36× invested capital across the hold.',
      'Entry basis of $276K/key ($36.4M total).',
      'Year-1 DSCR of 0.62x provides thin debt-service coverage.',
      'Year 1 RevPAR of $175 at 70% occupancy ($251 ADR).',
      'In-place (T-12) occupancy of 83% at $233 ADR, per the T-12 P&L.',
    ]);
    expect(rec?.risks).toEqual([
      'Levered IRR of 6.6% is below our return hurdle — limited margin for underwriting slippage.',
      'Year-1 DSCR of 0.62x is tight; a NOI shortfall would pressure debt service.',
      'Business plan requires $6.3M of renovation — execution, timing, and displacement risk to the ramp.',
      'Pro forma assumes an 8.3% revenue CAGR — a softer demand environment compresses returns.',
      'Debt yield of 4.9% is thin — refinance risk if rates stay elevated at exit.',
    ]);
  });

  it('omits the hold clause when the returns engine published no hold (review pass 4, F26)', () => {
    const noHold = CASES.find((c) => c.name === 'irr_only_no_cap_no_basis_fallback_risks')!;
    expect(noHold.metrics.holdYears).toBeNull();
    const rec = buildRecommendation(noHold.metrics)!;
    expect(rec.thesis).toBe(
      'The deal underwrites to a 9.0% levered IRR. On the current underwriting the deal does not clear our return or coverage hurdles; it should be repriced or restructured before it can be advanced.',
    );
    expect(rec.highlights[0]).toBe('Levered IRR of 9.0% sits below a 15% target.');
    expect(JSON.stringify(rec)).not.toMatch(/\d-year hold/);
  });

  it('capitalises the first thesis bit when there is no purchase price (review pass 4, F27)', () => {
    const noPrice = CASES.find((c) => c.name === 'adr_null_occupancy_null_revpar_only')!;
    const rec = buildRecommendation(noPrice.metrics)!;
    expect(rec.thesis.startsWith('The deal underwrites to a 12.5% levered IRR and a 1.42x equity multiple over a 10-year hold. ')).toBe(true);
    const capOnly = buildRecommendation({ ...noPrice.metrics, leveredIrr: null, equityMultiple: null, capRate: 0.07 })!;
    expect(capOnly.thesis.startsWith('Entering on a 7.0% entry cap')).toBe(true);
  });
});
