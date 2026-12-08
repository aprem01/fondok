/**
 * Partnership tab on a deal whose engine was Skipped (Sam QA round 5,
 * 2026-12-07, deal b67bfdee / run a9ff1b5d — no partnership terms, so the
 * worker reports `status: 'not_applicable'`).
 *
 * Four things read wrong on that tab:
 *   1. the Additional Contributions note told the analyst to "re-run the
 *      Partnership engine" — there is nothing to re-run until terms exist;
 *   2. the waterfall sentence printed "then the — preferred return";
 *   3. Initial Equity Required was "—" although the row's own note says it IS
 *      the CAPEX Sources & Uses equity line (capital.equity_amount, $20,622,900);
 *   4. the Deal-level Total profit was "—" although Returns publishes the
 *      levered cash flows it is struck from (Σ cash_flows[1:] − (−cash_flows[0])
 *      = $7,389,626 — the SAME selector ReturnsTab uses).
 *
 * LP / GP figures stay "—": the split does not exist without terms.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, cleanup, within } from '@testing-library/react';
import type { EngineOutputsResponse } from '@/lib/api';

const nav = vi.hoisted(() => ({
  params: new URLSearchParams(''),
  pathname: '/projects/deal-b67bfdee',
  push: vi.fn(),
  replace: vi.fn(),
}));
vi.mock('next/navigation', () => ({
  useParams: () => ({ id: 'deal-b67bfdee' }),
  useRouter: () => ({ push: nav.push, replace: nav.replace, prefetch: vi.fn(), back: vi.fn() }),
  useSearchParams: () => nav.params,
  usePathname: () => nav.pathname,
}));

const row = (engine: string, outputs: Record<string, unknown>, extra: Record<string, unknown> = {}) => ({
  deal_id: 'deal-b67bfdee', engine, status: 'complete', summary: '', outputs,
  inputs: {}, error: null, runtime_ms: 1, started_at: null, completed_at: null, run_id: 'r1', ...extra,
});

/** The live run's envelope: Partnership skipped, Capital and Returns complete. */
const CASH_FLOWS = [-20_622_900, -696_369, 865_178, 1_264_101, 1_334_763, 25_244_852];
const SKIPPED: EngineOutputsResponse = {
  deal_id: 'deal-b67bfdee',
  engines: {
    partnership: row('partnership', {}, {
      status: 'not_applicable',
      inputs: null,
      run_id: null,
      not_applicable: {
        engine: 'partnership',
        reason: 'not_applicable',
        message: 'no partnership terms on this deal',
        missing: ['split', 'pref_rate', 'tiers'],
        incomplete: [],
      },
    }),
    capital: row('capital', {
      equity_amount: 20_622_900,
      sources: [
        { label: 'Senior Loan', amount: 27_000_000 },
        { label: 'Equity', amount: 20_622_900 },
        { label: 'Total Sources', amount: 47_622_900, is_total: true },
      ],
    }),
    returns: row('returns', { levered_irr: 0.066, equity_multiple: 1.36, hold_years: 5, cash_flows: CASH_FLOWS }),
  },
} as unknown as EngineOutputsResponse;

vi.mock('@/lib/hooks/useEngineOutputs', async () => {
  const actual = await vi.importActual<typeof import('@/lib/hooks/useEngineOutputs')>('@/lib/hooks/useEngineOutputs');
  return {
    ...actual,
    useEngineOutputs: () => ({ outputs: SKIPPED, previous: null, loading: false, lastRunAt: null, refresh: vi.fn(async () => {}) }),
  };
});

const mockDeal = { id: 'deal-b67bfdee', keys: 132, field_overrides: {} };
vi.mock('@/lib/hooks/useDeal', () => ({
  useDeal: () => ({ deal: mockDeal, status: null, loading: false, error: null, workerConfigured: true, refresh: vi.fn() }),
}));
vi.mock('@/lib/hooks/useEngineRun', () => ({
  useEngineRun: () => ({ run: vi.fn(async () => {}), running: false, error: null }),
}));

/** No partnership terms are carried on the deal — the worker publishes none. */
const NO_TERMS = { id: 'deal-b67bfdee', sources: {}, values: {} };
vi.mock('@/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api')>('@/lib/api');
  return {
    ...actual,
    isWorkerConnected: () => true,
    api: {
      ...actual.api,
      deals: {
        ...actual.api.deals,
        update: vi.fn(async () => ({ id: 'deal-b67bfdee' })),
        assumptionSources: vi.fn(async () => NO_TERMS),
      },
    },
  };
});

vi.mock('@/components/project/EngineHeader', () => ({ default: () => null }));
vi.mock('@/components/project/EngineRightRail', () => ({ default: () => null }));
vi.mock('@/components/project/EngineRunHistory', () => ({ default: () => null }));
vi.mock('@/components/project/WhatJustHappened', () => ({ default: () => null }));
vi.mock('@/components/help/IntroCard', () => ({ IntroCard: () => null }));
vi.mock('@/components/ui/Toast', () => ({ useToast: () => ({ toast: vi.fn() }) }));

import PartnershipTab, { ADDITIONAL_CONTRIBUTIONS_AWAITING_TERMS } from '@/components/project/PartnershipTab';
import { resetRouter } from './helpers/mockRouter';

const summaryRow = (label: string) => screen.getByText(label).parentElement!.parentElement as HTMLElement;
/** A MetricCard line: label span → line div. */
const metricLine = (label: string) => screen.getByText(label).parentElement as HTMLElement;

beforeEach(() => {
  cleanup();
  resetRouter(nav);
});

describe('PartnershipTab — engine Skipped (not_applicable): what the Summary still knows', () => {
  it('shows the neutral empty state and keeps the sub-tabs', () => {
    render(<PartnershipTab />);
    expect(screen.getByTestId('partnership-not-applicable')).toHaveTextContent('no partnership terms on this deal');
    expect(screen.getByRole('tab', { name: 'Summary' })).toBeInTheDocument();
  });

  it('Additional Contributions says the calls are reported once terms are entered — never "re-run the Partnership engine"', () => {
    render(<PartnershipTab />);
    const additional = summaryRow('Additional Contributions');
    expect(within(additional).getByText('—')).toBeInTheDocument();
    expect(screen.queryByText(/re-run the Partnership engine/i)).not.toBeInTheDocument();
    expect(screen.getAllByText(ADDITIONAL_CONTRIBUTIONS_AWAITING_TERMS).length).toBeGreaterThan(0);
    expect(ADDITIONAL_CONTRIBUTIONS_AWAITING_TERMS).toBe(
      'Deficit-period capital calls (funded pro-rata GP/LP; the preferred return accrues on them) are reported once partnership terms are entered and the engine runs.',
    );
  });

  it('the waterfall sentence drops the unknown rate: "then the preferred return", never "then the — preferred return"', () => {
    render(<PartnershipTab />);
    const text = screen.getByTestId('summary-waterfall-tiers').textContent ?? '';
    expect(text).not.toContain('then the — preferred return');
    expect(text).toContain('capital back first, then the preferred return, then the promote splits');
  });

  it('Initial Equity Required falls back to capital.equity_amount — the CAPEX Sources & Uses equity line', () => {
    render(<PartnershipTab />);
    expect(within(summaryRow('Initial Equity Required')).getByText('$20,622,900')).toBeInTheDocument();
    // The link still lands on the very line the figure is read from.
    expect(within(summaryRow('Initial Equity Required')).getByRole('link', { name: '→ CAPEX' })).toBeInTheDocument();
  });

  it('Deal-level Total profit falls back to Returns (Σ cash_flows[1:] − (−cash_flows[0]) ≈ $7.39M); LP / GP stay "—"', () => {
    render(<PartnershipTab />);
    // The live run's $7,389,626 is struck on unrounded flows; the whole-dollar
    // fixture above foots to $7,389,625 — the figure the tab must print for it.
    const profit = CASH_FLOWS.slice(1).reduce((a, b) => a + b, 0) - -CASH_FLOWS[0];
    expect(profit).toBe(7_389_625);
    expect(within(metricLine('Total profit')).getByText('$7,389,625')).toBeInTheDocument();
    expect(within(metricLine('LP profit')).getByText('—')).toBeInTheDocument();
    expect(within(metricLine('Total GP profit')).getByText('—')).toBeInTheDocument();
    expect(within(metricLine('Promote / carry earned')).getByText('—')).toBeInTheDocument();
  });
});
