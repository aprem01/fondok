/**
 * IC Memo — the "Scenario summary" card can never spin forever (Sam QA round
 * 5, 2026-12-07: "Loading scenarios…" never ended on the live deal; not
 * reproducible with a fresh session, where it resolves in 4–5 s).
 *
 * Locked here:
 *   1. the whole load is bounded (SCENARIO_LOAD_TIMEOUT_MS): a compare that
 *      never settles leaves the card in a "Scenarios could not be loaded"
 *      state with a Retry button, and the memo checklist is told the scenario
 *      analysis is NOT available (onLoaded(false)) — never "Loading…";
 *   2. Retry re-issues the load;
 *   3. a rejected compare shows the same failure state at once;
 *   4. the abort signal travels to `api.scenarios.compare` as well as `list`,
 *      so an unmount or the timeout cancels the in-flight request.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, cleanup, act, fireEvent } from '@testing-library/react';
import React from 'react';
import type { EngineOutputsResponse } from '@/lib/api';

vi.mock('next/navigation', () => ({
  useParams: () => ({ id: 'deal-b67bfdee' }),
}));

const row = (engine: string, outputs: Record<string, unknown>) => ({
  deal_id: 'deal-b67bfdee', engine, status: 'complete', summary: '', outputs,
  inputs: {}, error: null, runtime_ms: 1, started_at: null, completed_at: null, run_id: 'r1',
});

const OUTPUTS = {
  deal_id: 'deal-b67bfdee',
  engines: {
    capital: row('capital', { purchase_price: 36_400_000, equity_amount: 20_622_900, uses: [{ label: 'Purchase Price', amount: 36_400_000 }] }),
    returns: row('returns', { levered_irr: 0.066, equity_multiple: 1.36, hold_years: 5 }),
    expense: row('expense', { years: [{ year: 1, noi: 1_210_000 }] }),
    revenue: row('revenue', { years: [{ year: 1, revpar: 175.37, adr: 251.46, occupancy: 0.697 }] }),
    debt: row('debt', { year_one_dscr: 1.2 }),
  },
} as unknown as EngineOutputsResponse;

vi.mock('@/lib/hooks/useEngineOutputs', async () => {
  const actual = await vi.importActual<typeof import('@/lib/hooks/useEngineOutputs')>('@/lib/hooks/useEngineOutputs');
  return {
    ...actual,
    useEngineOutputs: () => ({ outputs: OUTPUTS, previous: null, loading: false, lastRunAt: null, refresh: vi.fn(async () => {}) }),
  };
});
vi.mock('@/lib/hooks/useDeal', () => ({
  useDeal: () => ({
    deal: { id: 'deal-b67bfdee', name: 'Kimpton Angler', city: 'Miami Beach, FL', keys: 132, status: 'In Progress', field_overrides: {} },
    status: null, loading: false, error: null, workerConfigured: true, refresh: vi.fn(),
  }),
}));
vi.mock('@/lib/hooks/useVariance', () => ({
  useVariance: () => ({ flags: [], critical: 0, warn: 0, info: 0, note: null, loading: false, error: null }),
}));

const BASE_SCENARIO = {
  id: 'scn-base', deal_id: 'deal-b67bfdee', tenant_id: 't', name: 'Base', description: null, is_base: true, in_memo: true,
  overrides: [], last_run_id: 'r1', created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z',
};
const fx = vi.hoisted(() => ({
  list: vi.fn(),
  compare: vi.fn(),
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
      scenarios: { ...actual.api.scenarios, list: (...a: unknown[]) => fx.list(...a), compare: (...a: unknown[]) => fx.compare(...a) },
    },
  };
});

import ICMemoTab, { SCENARIO_LOAD_TIMEOUT_MS, SCENARIOS_LOAD_FAILED } from '@/components/project/ICMemoTab';
import type { Project } from '@/lib/project';

const PROJECT = { id: 0, name: 'Kimpton Hotel' } as unknown as Project;

const flush = async () => { await act(async () => { await vi.advanceTimersByTimeAsync(0); }); };
const advance = async (ms: number) => { await act(async () => { await vi.advanceTimersByTimeAsync(ms); }); };

beforeEach(() => {
  cleanup();
  vi.useFakeTimers();
  fx.list.mockReset();
  fx.compare.mockReset();
  fx.list.mockImplementation(async () => [BASE_SCENARIO]);
});
afterEach(() => {
  vi.useRealTimers();
});

describe('ICMemoTab — Scenario summary cannot spin forever', () => {
  it('a compare that never settles ends in "Scenarios could not be loaded" + Retry after the bound, and the checklist says not available', async () => {
    fx.compare.mockImplementation(() => new Promise(() => {})); // never resolves, ignores the signal
    render(<ICMemoTab project={PROJECT} />);
    await flush();
    expect(screen.getByText('Loading scenarios…')).toBeInTheDocument();
    expect(fx.compare).toHaveBeenCalledTimes(1);

    // One millisecond short of the bound: still loading (the bound is the bound).
    await advance(SCENARIO_LOAD_TIMEOUT_MS - 1);
    expect(screen.getByText('Loading scenarios…')).toBeInTheDocument();

    await advance(1);
    expect(screen.queryByText('Loading scenarios…')).not.toBeInTheDocument();
    const failed = screen.getByTestId('memo-scenarios-failed');
    expect(failed).toHaveTextContent(SCENARIOS_LOAD_FAILED);
    expect(SCENARIOS_LOAD_FAILED).toBe('Scenarios could not be loaded');
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    // The memo checklist was told the scenario analysis is not available.
    expect(screen.getByText('Scenario analysis not yet available')).toBeInTheDocument();
    expect(screen.queryByText('No saved scenarios yet.', { exact: false })).not.toBeInTheDocument();
    expect(SCENARIO_LOAD_TIMEOUT_MS).toBe(25_000);
  });

  it('Retry re-issues the load, and a later success fills the card', async () => {
    let settle: ((v: unknown) => void) | null = null;
    fx.compare
      .mockImplementationOnce(() => new Promise(() => {}))
      .mockImplementationOnce(() => new Promise((resolve) => { settle = resolve; }));
    render(<ICMemoTab project={PROJECT} />);
    await flush();
    await advance(SCENARIO_LOAD_TIMEOUT_MS);
    expect(screen.getByTestId('memo-scenarios-failed')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await flush();
    expect(fx.list).toHaveBeenCalledTimes(2);
    expect(fx.compare).toHaveBeenCalledTimes(2);
    expect(screen.getByText('Loading scenarios…')).toBeInTheDocument();

    settle!({
      deal_id: 'deal-b67bfdee', base_scenario_id: 'scn-base',
      scenarios: [{ scenario_id: 'scn-base', scenario_name: 'Base', is_base: true, engines: { returns: { outputs: { levered_irr: 0.066, equity_multiple: 1.36 } } } }],
    });
    await flush();
    expect(screen.queryByText('Loading scenarios…')).not.toBeInTheDocument();
    expect(screen.queryByTestId('memo-scenarios-failed')).not.toBeInTheDocument();
    expect(screen.getByText('Scenario analysis available')).toBeInTheDocument();
  });

  it('a rejected compare shows the failure state at once, not the spinner', async () => {
    fx.compare.mockImplementation(async () => { throw new Error('502'); });
    render(<ICMemoTab project={PROJECT} />);
    await flush();
    expect(screen.queryByText('Loading scenarios…')).not.toBeInTheDocument();
    expect(screen.getByTestId('memo-scenarios-failed')).toBeInTheDocument();
    expect(screen.getByText('Scenario analysis not yet available')).toBeInTheDocument();
  });

  it('passes one abort signal to both /scenarios reads, and aborts it on the timeout', async () => {
    fx.compare.mockImplementation(() => new Promise(() => {}));
    render(<ICMemoTab project={PROJECT} />);
    await flush();
    const listSignal = fx.list.mock.calls[0][1] as AbortSignal;
    const compareSignal = fx.compare.mock.calls[0][2] as AbortSignal;
    expect(listSignal).toBeInstanceOf(AbortSignal);
    expect(compareSignal).toBe(listSignal);
    expect(compareSignal.aborted).toBe(false);
    await advance(SCENARIO_LOAD_TIMEOUT_MS);
    expect(compareSignal.aborted).toBe(true);
  });
});
