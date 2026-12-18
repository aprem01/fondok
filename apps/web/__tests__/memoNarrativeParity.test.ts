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
import { assessmentLine, buildRecommendation, inPlacePair, type DealMetrics } from '@/components/project/ICMemoTab';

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
  t12Source: null,
  targetIrr: null,
  targetMoic: null,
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
    // b67bfdee's figures. The deal sets no return target, so there is no verdict (FON-138).
    name: 'kimpton_b67_no_target_held_index',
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
      t12Source: 'pnl',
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
    name: 'proceed_both_targets_met_full_house',
    metrics: {
      ...base,
      targetIrr: 0.15,
      targetMoic: 1.8,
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
    name: 'conditions_irr_met_multiple_missed_earlier_run_basis_no_dscr',
    metrics: {
      ...base,
      targetIrr: 0.13,
      targetMoic: 1.8,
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
  {
    // Sam's test deal shape: the one target it sets is missed.
    name: 'do_not_proceed_only_target_missed_str_ttm',
    metrics: {
      ...base, targetIrr: 0.15, leveredIrr: 0.066, equityMultiple: 1.36, dscr: 0.62, debtYield: 0.049, holdYears: 5,
      pricePerKey: 275_758, purchasePrice: 36_400_000, revpar: 175, occupancy: 0.698, adr: 251,
      t12Occupancy: 0.829, t12Adr: 233.4, t12Source: 'str_ttm', renovation: 6_300_000, revenueCagr: 0.0834,
    },
  },
  {
    name: 'both_targets_missed_monthly_average',
    metrics: {
      ...base, targetIrr: 0.18, targetMoic: 2, leveredIrr: 0.11, equityMultiple: 1.5, dscr: 1.1, debtYield: 0.08, holdYears: 8,
      t12Occupancy: 0.75, t12Adr: 180, t12Source: 'monthly_average', revpar: 130,
    },
  },
  {
    name: 'targets_met_but_debt_service_uncovered',
    metrics: { ...base, targetIrr: 0.12, targetMoic: 1.7, leveredIrr: 0.16, equityMultiple: 1.9, dscr: 0.996, debtYield: 0.06, holdYears: 5 },
  },
  {
    name: 'one_target_met_the_other_has_no_figure',
    metrics: { ...base, targetIrr: 0.12, targetMoic: 1.7, leveredIrr: 0.16, dscr: 1.4, holdYears: 5 },
  },
  {
    name: 'target_set_but_no_return_published',
    metrics: { ...base, targetIrr: 0.12, revpar: 120, occupancy: 0.6, adr: 200 },
  },
  {
    // 14.96% against 15% must not read "15.0% is below the 15.0% target".
    name: 'near_miss_prints_the_decimal_that_tells_them_apart',
    metrics: { ...base, targetIrr: 0.15, targetMoic: 1.8, leveredIrr: 0.1496, equityMultiple: 1.797, dscr: 1.3, debtYield: 0.1, holdYears: 5 },
  },
  {
    name: 'exactly_on_target_meets_it',
    metrics: { ...base, targetIrr: 0.15, targetMoic: 1.8, leveredIrr: 0.15, equityMultiple: 1.8 - 1e-12, dscr: 1, holdYears: 5 },
  },
  {
    name: 'no_target_and_the_equity_does_not_come_back',
    metrics: { ...base, leveredIrr: -0.124, equityMultiple: 0.54, dscr: 1.26, debtYield: 0.098, holdYears: 5 },
  },
  {
    name: 'targets_met_on_a_negative_year_one_noi',
    metrics: { ...base, targetIrr: 0.12, targetMoic: 1.7, leveredIrr: 0.16, equityMultiple: 1.9, dscr: null, debtYield: -0.012, loanAmount: 20_000_000, holdYears: 5 },
  },
  {
    name: 'every_strength_is_listed_and_none_is_dropped',
    metrics: {
      ...base, targetIrr: 0.12, targetMoic: 1.7, leveredIrr: 0.16, equityMultiple: 1.9, dscr: 1.5, debtYield: 0.12, holdYears: 5,
      pricePerKey: 200_000, purchasePrice: 20_000_000, revpar: 150, adr: 200, occupancy: 0.75, t12Occupancy: 0.74, t12Adr: 198, t12Source: 'pnl',
    },
  },
  {
    name: 'just_under_both_coverage_lines',
    metrics: { ...base, leveredIrr: 0.12, equityMultiple: 1.6, dscr: 1.297, debtYield: 0.0996, holdYears: 5 },
  },
  {
    name: 'a_target_under_one_is_met_but_the_equity_does_not_come_back',
    metrics: { ...base, targetMoic: 0.9, leveredIrr: -0.01, equityMultiple: 0.95, dscr: 1.4, holdYears: 5 },
  },
  {
    name: 'a_hair_under_one_prints_one_way',
    metrics: { ...base, targetMoic: 0.9, leveredIrr: 0.001, equityMultiple: 0.997, dscr: 1.4, holdYears: 5 },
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

  const recOf = (name: string) => buildRecommendation(CASES.find((c) => c.name === name)!.metrics)!;

  it('FON-138: with no target on the Investment Profile there is no verdict and no hurdle in the prose', () => {
    const rec = recOf('kimpton_b67_no_target_held_index');
    expect(rec.verdict).toBeNull();
    expect(rec.tone).toBe('neutral');
    expect(rec.thesis).toBe(
      'At a $36.4M basis ($276K/key), the deal underwrites to a 6.6% levered IRR and a 1.36x equity multiple over a 5-year hold, entering on a 6.8% entry cap against $2.5M of entry NOI (Year 1 with no closure or displacement · before FF&E reserve), not the $1.6M projected Year-1 NOI. No return target is set on the Investment Profile, so the model gives the figures without a verdict.',
    );
    expect(rec.highlights).toEqual([
      'Entry basis of $276K/key ($36.4M total).',
      'Year 1 RevPAR of $175 at 70% occupancy ($251 ADR).',
      'In-place (T-12) occupancy of 83% at $233 ADR, per the T-12 P&L.',
    ]);
    expect(rec.risks).toEqual([
      'Year-1 DSCR of 0.62x does not cover debt service; a reserve or more equity has to carry the gap.',
      'Debt yield of 4.9% is thin — refinance risk if rates stay elevated at exit.',
      'Business plan requires $6.3M of renovation — execution, timing, and displacement risk to the ramp.',
      'Pro forma assumes an 8.3% revenue CAGR — a softer demand environment compresses returns.',
    ]);
  });

  it('FON-138: no rule names a hurdle the deal did not set', () => {
    for (const c of CASES) {
      const rec = buildRecommendation({ ...c.metrics, targetIrr: null, targetMoic: null });
      if (!rec) continue;
      expect(rec.verdict).toBeNull();
      expect(JSON.stringify(rec)).not.toMatch(/hurdle|% target|x target|below the|meets/);
    }
  });

  it('FON-138: the verdict follows the targets', () => {
    expect(recOf('proceed_both_targets_met_full_house').verdict).toBe('Proceed');
    expect(recOf('conditions_irr_met_multiple_missed_earlier_run_basis_no_dscr').verdict).toBe('Proceed with Conditions');
    expect(recOf('do_not_proceed_only_target_missed_str_ttm').verdict).toBe('Do Not Proceed');
    expect(recOf('both_targets_missed_monthly_average').verdict).toBe('Do Not Proceed');
    expect(recOf('one_target_met_the_other_has_no_figure').verdict).toBe('Proceed with Conditions');
    expect(recOf('exactly_on_target_meets_it').verdict).toBe('Proceed');
    const uncovered = recOf('targets_met_but_debt_service_uncovered');
    expect(uncovered.verdict).toBe('Proceed with Conditions');
    expect(uncovered.thesis).toContain('but does not cover Year-1 debt service (0.996x)');
    const unmeasured = recOf('target_set_but_no_return_published');
    expect(unmeasured.verdict).toBeNull();
    expect(unmeasured.thesis).toContain('published no return to measure');
  });

  it('a multiple under 1.00x is a risk with or without a target, and is said once', () => {
    const m = CASES.find((c) => c.name === 'no_target_and_the_equity_does_not_come_back')!.metrics;
    expect(buildRecommendation(m)!.risks[0]).toBe('Equity multiple of 0.54x returns less than the equity invested.');
    const withTarget = buildRecommendation({ ...m, targetMoic: 1.3 })!.risks.filter((r) => /Equity multiple/.test(r));
    expect(withTarget).toEqual(['Equity multiple of 0.54x is below the 1.30x target.']);
  });

  it('a Year-1 NOI of zero or less covers no debt service: never a clean Proceed (review, 2026-12-17)', () => {
    const rec = recOf('targets_met_on_a_negative_year_one_noi');
    expect(rec.verdict).toBe('Proceed with Conditions');
    expect(rec.thesis).toContain('but does not cover Year-1 debt service; that should');
    expect(rec.risks[0]).toMatch(/^Year-1 NOI after the FF&E reserve is zero or negative/);
    // All-equity: there is no debt service to cover.
    const m = CASES.find((c) => c.name === 'targets_met_on_a_negative_year_one_noi')!.metrics;
    expect(buildRecommendation({ ...m, loanAmount: 0, debtYield: null })!.verdict).toBe('Proceed');
  });

  it('every strength is listed; a figure beside its line prints the decimal that places it', () => {
    const all = recOf('every_strength_is_listed_and_none_is_dropped').highlights;
    expect(all).toHaveLength(7);
    expect(all[6]).toBe('Year-1 debt yield of 12.0% on the loan.');
    expect(recOf('just_under_both_coverage_lines').risks.slice(0, 2)).toEqual([
      'Year-1 DSCR of 1.297x is tight; a NOI shortfall would pressure debt service.',
      'Debt yield of 9.96% is thin — refinance risk if rates stay elevated at exit.',
    ]);
    const under = recOf('a_target_under_one_is_met_but_the_equity_does_not_come_back');
    expect(under.highlights.join(' ')).not.toMatch(/Equity multiple/);
    expect(under.risks).toContain('Equity multiple of 0.95x returns less than the equity invested.');
  });

  it('a multiple a hair under 1.00x has one spelling in the thesis and the risk', () => {
    const rec = recOf('a_hair_under_one_prints_one_way');
    expect(rec.thesis).toContain('a 0.997x equity multiple');
    expect(rec.risks).toContain('Equity multiple of 0.997x returns less than the equity invested.');
  });

  it('FON-138: a near miss never prints the same figure on both sides', () => {
    const rec = recOf('near_miss_prints_the_decimal_that_tells_them_apart');
    expect(rec.thesis).toContain('underwrites to a 14.96% levered IRR and a 1.797x equity multiple');
    expect(rec.risks.slice(0, 2)).toEqual([
      'Levered IRR of 14.96% is below the 15.00% target.',
      'Equity multiple of 1.797x is below the 1.800x target.',
    ]);
  });

  it('FON-138: the assessment line shows a target only beside a figure that has one', () => {
    const k = CASES[0].metrics;
    expect(assessmentLine(k)).toBe('Levered IRR 6.6% · Equity multiple 1.36x · DSCR 0.62x');
    expect(assessmentLine({ ...k, targetIrr: 0.15 })).toBe('Levered IRR 6.6% vs. 15.0% target · Equity multiple 1.36x · DSCR 0.62x');
  });

  it('FON-139: highlights carry no shortfall, and no point sits in both lists', () => {
    for (const c of CASES) {
      const rec = buildRecommendation(c.metrics);
      if (!rec) continue;
      expect(rec.highlights.join(' ')).not.toMatch(/below|thin|tight|does not|returns \d/);
      const topics: [string, RegExp][] = [
        ['irr', /^Levered IRR/], ['multiple', /^Equity multiple/], ['dscr', /DSCR/], ['debt yield', /debt yield/i], ['Year 1 occupancy', /Year 1 .*occupancy/],
      ];
      for (const [topic, re] of topics) {
        const both = rec.highlights.some((h) => re.test(h)) && rec.risks.some((r) => re.test(r));
        expect(both, `${c.name}: ${topic}`).toBe(false);
      }
    }
  });

  it('FON-130: the in-place pair is the STR trailing twelve when both figures are stated, else the T-12 P&L', () => {
    expect(inPlacePair({ occupancy: 0.829, adr: 233.4, basis: 'str_ttm' }, 0.832, 232.77)).toEqual({ t12Occupancy: 0.829, t12Adr: 233.4, t12Source: 'str_ttm' });
    expect(inPlacePair({ occupancy: 0.829, adr: null, basis: 'str_ttm' }, 0.832, 232.77)).toEqual({ t12Occupancy: 0.832, t12Adr: 232.77, t12Source: 'pnl' });
    expect(inPlacePair(null, 0.832, 232.77).t12Source).toBe('pnl');
    expect(inPlacePair(null, null, 232.77).t12Source).toBeNull();
    // Not answered yet: no sentence, rather than one that changes source.
    expect(inPlacePair(undefined, 0.832, 232.77)).toEqual({ t12Occupancy: null, t12Adr: null, t12Source: null });
  });

  it('omits the hold clause when the returns engine published no hold (review pass 4, F26)', () => {
    const noHold = CASES.find((c) => c.name === 'irr_only_no_cap_no_basis_fallback_risks')!;
    expect(noHold.metrics.holdYears).toBeNull();
    const rec = buildRecommendation({ ...noHold.metrics, targetIrr: 0.08 })!;
    expect(rec.thesis).toBe('The deal underwrites to a 9.0% levered IRR. The deal meets its target of an 8.0% levered IRR.');
    expect(rec.highlights[0]).toBe('Levered IRR of 9.0% meets the 8.0% target.');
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
