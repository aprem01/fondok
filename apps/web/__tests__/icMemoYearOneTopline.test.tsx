/**
 * IC Memo — the topline highlight names the year it is read from (Sam QA
 * round 5, 2026-12-07, deal b67bfdee / run a9ff1b5d).
 *
 * The highlight "In-place RevPAR of $175 at 70% occupancy ($251 ADR)" was built
 * from the PROJECTED, renovation-displaced Year 1 (69.7% / $251.46 / $175.37)
 * and read as the hotel's current trading. The projected figures are now
 * labelled "Year 1"; the run's T-12 reference occupancy and ADR print in a
 * separate "In-place (T-12)" sentence ONLY when the run published them
 * (`revenue.topline_by_year[0].t12_occupancy / t12_adr` — the loader's
 * `_t12_reference`, built from the T-12 P&L revenue actuals; live 83.21% /
 * $232.77 — not the STR report's `ttm_performance` line, 82.9% / $233.45).
 * Nothing is derived: no T-12 RevPAR is printed because the run publishes none.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import React from 'react';
import type { EngineOutputsResponse } from '@/lib/api';

vi.mock('next/navigation', () => ({
  useParams: () => ({ id: 'deal-b67bfdee' }),
}));

const row = (engine: string, outputs: Record<string, unknown>) => ({
  deal_id: 'deal-b67bfdee', engine, status: 'complete', summary: '', outputs,
  inputs: {}, error: null, runtime_ms: 1, started_at: null, completed_at: null, run_id: 'r1',
});

/** The live run: projected Year 1 69.7% / $251.46 / $175.37; T-12 reference (P&L actuals) 83.21% / $232.77. */
function outputs(revenueExtra: Record<string, unknown>): EngineOutputsResponse {
  return {
    deal_id: 'deal-b67bfdee',
    engines: {
      capital: row('capital', {
        purchase_price: 36_400_000, price_per_key: 275_758, equity_amount: 20_622_900,
        uses: [{ label: 'Purchase Price', amount: 36_400_000 }, { label: 'Renovation Budget', amount: 4_620_000 }],
      }),
      returns: row('returns', { levered_irr: 0.066, unlevered_irr: 0.06, equity_multiple: 1.36, hold_years: 5, gross_sale_price: 52_000_000 }),
      expense: row('expense', { years: [{ year: 1, noi: 1_210_000, noi_institutional: 1_650_000 }] }),
      revenue: row('revenue', {
        years: [{ year: 1, revpar: 175.37, adr: 251.46, occupancy: 0.697, total_revenue: 11_000_000 }],
        total_revenue_cagr: 0.08,
        ...revenueExtra,
      }),
      debt: row('debt', { year_one_dscr: 1.2, year_one_debt_yield: 0.09, interest_rate: 0.0766 }),
    },
  } as unknown as EngineOutputsResponse;
}

const fx = vi.hoisted(() => ({ outputs: null as unknown, overview: {} as Record<string, unknown> }));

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
      market: { ...actual.api.market, overview: vi.fn(async () => fx.overview) },
      deals: { ...actual.api.deals, update: vi.fn(async () => ({ id: 'deal-b67bfdee' })), setStatus: vi.fn(async () => ({ id: 'deal-b67bfdee' })) },
      scenarios: { ...actual.api.scenarios, list: vi.fn(async () => []), compare: vi.fn(async () => ({ deal_id: 'deal-b67bfdee', base_scenario_id: null, scenarios: [] })) },
    },
  };
});

import ICMemoTab, { IN_PLACE_SOURCE } from '@/components/project/ICMemoTab';
import type { Project } from '@/lib/project';

const PROJECT = { id: 0, name: 'Kimpton Hotel' } as unknown as Project;

beforeEach(() => {
  cleanup();
  fx.overview = {};
});

describe('ICMemoTab — projected Year-1 topline is labelled Year 1, never "In-place"', () => {
  it('relabels the projected 70% / $251 / $175 as Year 1 and prints no in-place sentence when the run published no T-12', async () => {
    fx.outputs = outputs({});
    render(<ICMemoTab project={PROJECT} />);

    expect(await screen.findByText('Year 1 RevPAR of $175 at 70% occupancy ($251 ADR).')).toBeInTheDocument();
    expect(screen.queryByText(/In-place RevPAR/)).not.toBeInTheDocument();
    expect(screen.queryByText(/In-place occupancy/)).not.toBeInTheDocument();
    expect(screen.queryByText(/In-place \(T-12\)/)).not.toBeInTheDocument();
  });

  it('adds the run\'s T-12 reference (P&L actuals 83.21% / $232.77) as a separate in-place sentence when published, and the limited-upside risk names Year 1', async () => {
    fx.outputs = outputs({
      years: [{ year: 1, revpar: 194.35, adr: 236.6, occupancy: 0.8214, total_revenue: 13_809_969 }],
      topline_by_year: [{ year: 1, t12_occupancy: 0.8321, t12_adr: 232.77 }],
    });
    render(<ICMemoTab project={PROJECT} />);

    expect(await screen.findByText('Year 1 RevPAR of $194 ($237 ADR).')).toBeInTheDocument();
    // Review 13 (nit D): the sentence names its source, like the Overview row and the deck.
    expect(await screen.findByText('In-place (T-12) occupancy of 83% at $233 ADR, per the T-12 P&L.')).toBeInTheDocument();
    expect(IN_PLACE_SOURCE.pnl).toBe(', per the T-12 P&L');
    // The risk line reads the same projected Year 1 and says so.
    expect(screen.getByText(/Year 1 occupancy of 82% leaves limited occupancy upside/)).toBeInTheDocument();
    expect(screen.queryByText(/In-place occupancy of/)).not.toBeInTheDocument();
    // No T-12 RevPAR is published on the run, so none is printed (nothing derived).
    expect(screen.queryByText(/In-place \(T-12\) RevPAR/)).not.toBeInTheDocument();
  });

  it('FON-130: quotes the Overview\'s STR trailing twelve, by name, when the report states both figures', async () => {
    fx.outputs = outputs({ topline_by_year: [{ year: 1, t12_occupancy: 0.8321, t12_adr: 232.77 }] });
    fx.overview = { trailing_12_occupancy: 0.829, trailing_12_adr: 233.4, trailing_12_basis: 'str_ttm' };
    render(<ICMemoTab project={PROJECT} />);
    // Until the read answers there is no sentence, so it never changes source on screen.
    expect(screen.queryByText(/In-place \(T-12\)/)).not.toBeInTheDocument();
    expect(await screen.findByText('In-place (T-12) occupancy of 83% at $233 ADR, per the STR TTM.')).toBeInTheDocument();
  });
});
