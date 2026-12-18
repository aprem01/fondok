/**
 * IC Memo — the entry cap tile shows the NOI it is struck on (FON-122, Sam's QA
 * 2026-11-26 on deal b67bfdee).
 *
 * Sam read the memo tile "Going-In Cap Rate 8.32%" beside "NOI (Y1) $1.65M" as
 * an error: 8.32% of the $36.4M price is $3.03M, not $1.65M. The cap is struck
 * on the ENTRY NOI (Year 1 with no closure or displacement, before
 * FF&E reserve — `expense.run_rate_noi_at_entry`), which the tile now prints
 * under the cap with that basis; the in-place cap (T-12) sits beside it with the
 * T-12 NOI behind it. Anything the run did not publish is "—", never derived.
 * The thesis names both figures and takes the article the number is read with
 * ("an 8.3%", never "a 8.3%").
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, cleanup, within } from '@testing-library/react';
import React from 'react';
import type { EngineOutputsResponse } from '@/lib/api';

vi.mock('next/navigation', () => ({
  useParams: () => ({ id: 'deal-b67bfdee' }),
}));

const row = (engine: string, outputs: Record<string, unknown>) => ({
  deal_id: 'deal-b67bfdee', engine, status: 'complete', summary: '', outputs,
  inputs: {}, error: null, runtime_ms: 1, started_at: null, completed_at: null, run_id: 'r1',
});

/** Sam's deal: price $36.4M, projected Year 1 NOI $1.65M (displaced), entry NOI $3,028,877 → 8.32%; T-12 NOI $2,347,800 → 6.45%. */
function outputs(expense: Record<string, unknown>): EngineOutputsResponse {
  return {
    deal_id: 'deal-b67bfdee',
    engines: {
      capital: row('capital', {
        purchase_price: 36_400_000, price_per_key: 275_758, entry_cap_rate: 0.0832,
        total_capital: 45_000_000, equity_amount: 18_000_000, debt_amount: 27_000_000,
        uses: [{ label: 'Purchase Price', amount: 36_400_000 }, { label: 'Renovation Budget', amount: 4_620_000 }],
      }),
      returns: row('returns', { levered_irr: 0.16, unlevered_irr: 0.10, equity_multiple: 1.9, hold_years: 5, gross_sale_price: 52_000_000 }),
      expense: row('expense', expense),
      revenue: row('revenue', {
        years: [{ year: 1, revpar: 178.77, adr: 254.04, occupancy: 0.7037, total_revenue: 11_000_000 }],
        total_revenue_cagr: 0.08,
      }),
      debt: row('debt', { year_one_dscr: 1.2, year_one_debt_yield: 0.09, interest_rate: 0.0766 }),
    },
  } as unknown as EngineOutputsResponse;
}

const fx = vi.hoisted(() => ({
  outputs: null as unknown,
}));

vi.mock('@/lib/hooks/useEngineOutputs', async () => {
  const actual = await vi.importActual<typeof import('@/lib/hooks/useEngineOutputs')>('@/lib/hooks/useEngineOutputs');
  return {
    ...actual,
    useEngineOutputs: () => ({ outputs: fx.outputs, previous: null, loading: false, lastRunAt: null, refresh: vi.fn(async () => {}) }),
  };
});

vi.mock('@/lib/hooks/useDeal', () => ({
  useDeal: () => ({
    deal: { id: 'deal-b67bfdee', name: 'Kimpton Angler', city: 'Miami Beach, FL', keys: 132, brand: 'Kimpton', status: 'In Progress', field_overrides: {} },
    status: null, loading: false, error: null, workerConfigured: true, refresh: vi.fn(),
  }),
}));

vi.mock('@/lib/hooks/useVariance', () => ({
  useVariance: () => ({ flags: [], critical: 0, warn: 0, info: 0, note: null, loading: false, error: null }),
}));

vi.mock('@/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api')>('@/lib/api');
  return {
    ...actual,
    isWorkerConnected: () => true,
    api: {
      ...actual.api,
      // The memo's in-place pair (FON-130): no STR source on this deal.
      market: { ...actual.api.market, overview: vi.fn(async () => ({})) },
      deals: { ...actual.api.deals, update: vi.fn(async () => ({ id: 'deal-b67bfdee' })), setStatus: vi.fn(async () => ({ id: 'deal-b67bfdee' })) },
      scenarios: { ...actual.api.scenarios, list: vi.fn(async () => []), compare: vi.fn(async () => ({ deal_id: 'deal-b67bfdee', base_scenario_id: null, scenarios: [] })) },
    },
  };
});

import ICMemoTab from '@/components/project/ICMemoTab';
import { ENTRY_CAP_BARE_LABEL, ENTRY_CAP_EARLIER_RUN_LABEL, ENTRY_CAP_LABEL, ENTRY_CAP_PROJECTED_LABEL, ENTRY_CAP_PROJECTED_SUB, ENTRY_NOI_BASIS, ENTRY_NOI_BASIS_STAMP, ENTRY_NOI_EARLIER_RUN_NOTE, IN_PLACE_CAP_LABEL, IN_PLACE_CAP_SUB, entryCapLabel } from '@/lib/purchasePrice';
import type { Project } from '@/lib/project';

const PROJECT = { id: 0, name: 'Kimpton Hotel' } as unknown as Project;

/** The Deal-snapshot tile for a label (the button whose aria-label traces it). */
function tile(label: string): HTMLElement {
  return screen.getByRole('button', { name: `Trace ${label} to source` });
}

beforeEach(() => {
  cleanup();
});

describe('ICMemoTab — the entry cap shows the entry NOI it is struck on (FON-122, b67bfdee)', () => {
  it('prints 8.32% over the $3.03M entry NOI with its basis, the $1.65M Year-1 NOI stays its own tile, and the T-12 cap sits beside it', () => {
    fx.outputs = outputs({
      years: [{ year: 1, noi: 1_210_000, noi_institutional: 1_650_000 }],
      run_rate_noi_at_entry: 3_028_877,
      run_rate_noi_basis: ENTRY_NOI_BASIS_STAMP, // the engine's stamp (fix 2026-11-28): the basis is said of THIS
      t12_ebitda: 2_347_800,
    });
    render(<ICMemoTab project={PROJECT} />);

    // QA round 6 (Sam, 2026-12-11) — ONE name: the tile is "Entry Cap (Year 1,
    // undisplaced)", the PDF's and the workbook's label, chosen by the mirror of
    // the worker's `entry_cap_label`; "Going-In Cap Rate" is gone from the memo.
    expect(ENTRY_CAP_LABEL).toBe('Entry Cap (Year 1, undisplaced)');
    expect(entryCapLabel({ entryBasis: 'held_index' })).toBe(ENTRY_CAP_LABEL);
    const cap = tile(ENTRY_CAP_LABEL);
    expect(within(cap).getByText('8.32%')).toBeInTheDocument(); // 3,028,877 ÷ 36,400,000
    expect(screen.queryByText(/Going-In/i)).toBeNull();
    // The Capitalization row in the underwriting summary carries the same name.
    expect(screen.getAllByText(ENTRY_CAP_LABEL).length).toBeGreaterThanOrEqual(2);
    expect(within(cap).getByText('Entry NOI $3.03M')).toBeInTheDocument();
    expect(within(cap).getByText(ENTRY_NOI_BASIS)).toBeInTheDocument();
    expect(ENTRY_NOI_BASIS).toBe('Year 1 with no closure or displacement · before FF&E reserve');

    // The projected Year 1 is a different figure and keeps its own tile — no longer read as a contradiction.
    expect(within(tile('NOI (Y1)')).getByText('$1.65M')).toBeInTheDocument();

    const inPlace = tile(IN_PLACE_CAP_LABEL);
    expect(within(inPlace).getByText('6.45%')).toBeInTheDocument(); // 2,347,800 ÷ 36,400,000
    expect(within(inPlace).getByText('T-12 NOI $2.35M')).toBeInTheDocument();
    expect(within(inPlace).getByText(IN_PLACE_CAP_SUB)).toBeInTheDocument();

    // The underwriting summary carries the same two rows.
    expect(screen.getByText('8.32% · Entry NOI $3.03M')).toBeInTheDocument();
    expect(screen.getByText('6.45% · T-12 NOI $2.35M')).toBeInTheDocument();

    // The thesis names both figures, with the article the number is read with.
    const thesis = screen.getByText(/entering on an 8\.3% entry cap/).textContent ?? '';
    expect(thesis).toContain(`against $3.0M of entry NOI (${ENTRY_NOI_BASIS})`);
    expect(thesis).toMatch(/not the \$1\.[67]M projected Year-1 NOI/);
    expect(thesis).not.toMatch(/\ba 8\.3%/);
    // ...and so does the revenue-CAGR risk ("an 8.0%", never "a 8.0%").
    expect(screen.getByText(/Pro forma assumes an 8\.0% revenue CAGR/)).toBeInTheDocument();
    expect(screen.queryByText(/\ba 8\.0% revenue CAGR/)).not.toBeInTheDocument();
  });

  it('pre-FON-122 run (no entry NOI published): the cap on the projected Year 1 says so, claims no basis, prints no "Entry NOI —"; the T-12 cap is "—"', () => {
    fx.outputs = outputs({ years: [{ year: 1, noi: 1_210_000, noi_institutional: 1_650_000 }] });
    render(<ICMemoTab project={PROJECT} />);

    // No entry NOI on the run: the cap falls back to Year 1 ÷ price (4.53%) and
    // (review 2026-11-27) says which NOI that is instead of attaching the
    // T-12-index basis to a figure not struck on it.
    // QA round 6 — a cap on the projected Year 1 is called what the exports call it.
    expect(entryCapLabel({ entryBasis: 'projected' })).toBe('Entry Cap (projected Year 1)');
    const cap = tile(ENTRY_CAP_PROJECTED_LABEL);
    expect(within(cap).getByText('4.53%')).toBeInTheDocument();
    expect(screen.queryByText(ENTRY_CAP_LABEL)).toBeNull(); // "undisplaced" is not claimed of it
    expect(screen.queryByText(/Going-In/i)).toBeNull();
    expect(within(cap).getByText(ENTRY_CAP_PROJECTED_SUB)).toBeInTheDocument();
    expect(ENTRY_CAP_PROJECTED_SUB).toBe('Projected Year 1 NOI ÷ price · re-run the model for the entry basis');
    expect(within(cap).queryByText(ENTRY_NOI_BASIS)).toBeNull();
    expect(within(cap).queryByText('Entry NOI —')).toBeNull();
    expect(screen.queryByText(/Entry NOI —/)).toBeNull();
    // The underwriting summary row carries the cap without a dashed entry NOI.
    expect(screen.getByText('4.53% · projected Year 1 NOI')).toBeInTheDocument();

    const inPlace = tile(IN_PLACE_CAP_LABEL);
    expect(within(inPlace).getByText('—')).toBeInTheDocument();
    expect(within(inPlace).getByText('T-12 NOI —')).toBeInTheDocument();
    expect(screen.getByText('— · T-12 NOI —')).toBeInTheDocument();
    // The thesis quotes the Year-1 NOI the cap is actually on, with the right article.
    expect(screen.getByText(/entering on a 4\.5% entry cap against \$1\.[67]M of Year-1 NOI/)).toBeInTheDocument();
  });

  it('an entry NOI of exactly $0 is still an entry NOI: the tile prints "$0.00M" with its basis and the thesis "$0", never a dropped figure', () => {
    // Zero NOI shape: the run published the entry NOI (0) and Year 1 is 0 too,
    // so the cap is 0.00% and nothing was normalized out of it.
    fx.outputs = outputs({
      years: [{ year: 1, noi: -400_000, noi_institutional: 0 }],
      run_rate_noi_at_entry: 0,
      run_rate_noi_basis: ENTRY_NOI_BASIS_STAMP,
      t12_ebitda: 0,
    });
    render(<ICMemoTab project={PROJECT} />);

    const cap = tile(ENTRY_CAP_LABEL);
    expect(within(cap).getByText('0.00%')).toBeInTheDocument();
    expect(within(cap).getByText('Entry NOI $0.00M')).toBeInTheDocument();
    expect(within(cap).getByText(ENTRY_NOI_BASIS)).toBeInTheDocument();
    expect(within(cap).queryByText(ENTRY_CAP_PROJECTED_SUB)).toBeNull();
    expect(screen.getByText('0.00% · Entry NOI $0.00M')).toBeInTheDocument();
    expect(screen.getByText('0.00% · T-12 NOI $0.00M')).toBeInTheDocument();
    // The falsy-zero bug: `entryNoi ?? noi` of 0 used to drop the NOI from the thesis.
    expect(screen.getByText(/entering on a 0\.0% entry cap against \$0 of Year-1 NOI/)).toBeInTheDocument();
  });
});

describe('ICMemoTab — an entry NOI without the engine stamp is an earlier run (fix 2026-11-28, the live b67bfdee row)', () => {
  const live = {
    years: [{ year: 1, noi: 1_210_000, noi_institutional: 1_650_000 }],
    run_rate_noi_at_entry: 3_028_877, // published by the 2026-11-24 run — the OLD ramped figure — with no `run_rate_noi_basis`
    t12_ebitda: 2_347_800,
  };

  it('the tile prints 8.32% over "Entry NOI $3.03M" with the earlier-run note, the thesis says the same, and the basis string is nowhere on the memo', () => {
    fx.outputs = outputs(live);
    render(<ICMemoTab project={PROJECT} />);

    const cap = tile(ENTRY_CAP_EARLIER_RUN_LABEL);
    expect(within(cap).getByText('8.32%')).toBeInTheDocument(); // the figure itself is untouched
    expect(within(cap).getByText('Entry NOI $3.03M')).toBeInTheDocument();
    expect(within(cap).getByText(ENTRY_NOI_EARLIER_RUN_NOTE)).toBeInTheDocument();
    expect(ENTRY_NOI_EARLIER_RUN_NOTE).toBe('Entry NOI from a model run before the entry basis · re-run the model');
    expect(within(cap).queryByText(ENTRY_NOI_BASIS)).toBeNull();
    expect(within(cap).queryByText(ENTRY_CAP_PROJECTED_SUB)).toBeNull();
    expect(screen.getByText('8.32% · Entry NOI $3.03M')).toBeInTheDocument();

    const thesis = screen.getByText(/entering on an 8\.3% entry cap/).textContent ?? '';
    expect(thesis).toContain(`against $3.0M of entry NOI (${ENTRY_NOI_EARLIER_RUN_NOTE})`);
    expect(thesis).not.toContain(ENTRY_NOI_BASIS);
    expect(thesis).not.toContain('without the closure, displacement or ramp');
    expect(screen.queryAllByText(ENTRY_NOI_BASIS, { exact: false })).toHaveLength(0);
  });

  it('the same row WITH the stamp prints the basis exactly as before', () => {
    fx.outputs = outputs({ ...live, run_rate_noi_basis: ENTRY_NOI_BASIS_STAMP });
    render(<ICMemoTab project={PROJECT} />);
    const cap = tile(ENTRY_CAP_LABEL);
    expect(within(cap).getByText('8.32%')).toBeInTheDocument();
    expect(within(cap).getByText(ENTRY_NOI_BASIS)).toBeInTheDocument();
    expect(within(cap).queryByText(ENTRY_NOI_EARLIER_RUN_NOTE)).toBeNull();
    const thesis = screen.getByText(/entering on an 8\.3% entry cap/).textContent ?? '';
    expect(thesis).toContain(`against $3.0M of entry NOI (${ENTRY_NOI_BASIS})`);
    expect(screen.queryAllByText(ENTRY_NOI_EARLIER_RUN_NOTE, { exact: false })).toHaveLength(0);
  });
});

describe('ICMemoTab — a refused cap shows no basis (review 2026-11-27 round 2, finding 2)', () => {
  /** A closed-at-purchase hotel: `closedAtEntry` keeps the entry NOI even when the T-12 is out of date. */
  function closedOutputs(expense: Record<string, unknown>): EngineOutputsResponse {
    const o = outputs(expense) as unknown as { engines: { revenue: { outputs: Record<string, unknown> } } };
    o.engines.revenue.outputs = { ...o.engines.revenue.outputs, closed_months: 6 };
    return o as unknown as EngineOutputsResponse;
  }

  it('T-12 out of date: the tile reads "n/a, T-12 ends …" over the figure and "See Yield on Cost on Returns" — never the basis (rule d)', () => {
    fx.outputs = closedOutputs({
      years: [{ year: 1, noi: 1_200_000, noi_institutional: 1_646_245 }],
      run_rate_noi_at_entry: 3_028_877, // published, and NOT the cap's basis: the cap was refused
      t12_period_end: '2025-03-31',
      t12_months_before_close: 14,
      t12_ebitda: 2_347_800,
    });
    render(<ICMemoTab project={PROJECT} />);

    const na = 'n/a, T-12 ends Mar 2025, 14 months before close';
    const cap = tile(ENTRY_CAP_EARLIER_RUN_LABEL);
    expect(within(cap).getByText(na)).toBeInTheDocument();
    expect(within(cap).getByText('See Yield on Cost on Returns')).toBeInTheDocument();
    // Rule (d), 2026-11-28: the figure prints under a refused cap too — without any basis.
    expect(within(cap).getByText('Entry NOI $3.03M')).toBeInTheDocument();
    expect(within(cap).queryByText(ENTRY_NOI_BASIS)).toBeNull();
    expect(within(cap).queryByText(ENTRY_NOI_EARLIER_RUN_NOTE)).toBeNull();
    // The Capitalization row carries the refusal alone — no "· Entry NOI $3.03M" after it.
    expect(screen.getAllByText(na).length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByText(/n\/a, T-12 ends .* · Entry NOI/)).toBeNull();
    // The in-place cap beside it still reads (6.45% = $2.35M ÷ $36.4M).
    expect(within(tile(IN_PLACE_CAP_LABEL)).getByText('6.45%')).toBeInTheDocument();
  });

  it('not yet open: the same order — the refusal, then yield on cost, no figure', () => {
    fx.outputs = closedOutputs({
      years: [{ year: 1, noi: -400_000, noi_institutional: -200_000 }],
      t12_ebitda: 2_347_800,
    });
    render(<ICMemoTab project={PROJECT} />);
    const cap = tile(ENTRY_CAP_BARE_LABEL);
    expect(within(cap).getByText('n/a, not yet open')).toBeInTheDocument();
    expect(within(cap).getByText('See Yield on Cost on Returns')).toBeInTheDocument();
    expect(within(cap).queryByText(/Entry NOI/)).toBeNull();
    expect(within(cap).queryByText(ENTRY_CAP_PROJECTED_SUB)).toBeNull();
  });
});
