/**
 * Investment tab — canonical rebuild (design-match) + Move-2 step 4.
 *
 * Contracts locked here:
 *
 *  1. ENGINE-SOURCED RENDER — the 5 KPI tiles, the Sources & Uses balance
 *     banner, and the Transaction Timeline all resolve from a single mocked
 *     worker engine-outputs envelope (the real ``getEngineField`` is exercised).
 *     No fixtures, no prototype numbers.
 *
 *  2. PROVIDER-FREE — InvestmentTab renders with NO <AssumptionsProvider>
 *     present. The old ``ctx &&`` gate on Sources & Uses is gone, so the S&U
 *     view renders from engine output alone (Move-2 step 4 — Investment is off
 *     the page assumptions provider).
 *
 *  3. CANONICAL SAVE PATH — editing an assumption (Purchase Price) PATCHes
 *     ``field_overrides`` via api.deals.update — the same path Deal Summary
 *     already used — NOT the local assumptionsStore. This fixes the dual-store
 *     data-integrity bug.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { ENTRY_CAP_EARLIER_RUN_LABEL, ENTRY_CAP_EARLIER_RUN_SUB, ENTRY_CAP_LABEL, ENTRY_CAP_NO_PRICE_DEFINITION, ENTRY_CAP_PROJECTED_LABEL, ENTRY_CAP_PROJECTED_SUB, ENTRY_CAP_SUB, ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION, ENTRY_NOI_BASIS, ENTRY_NOI_BASIS_STAMP, ENTRY_NOI_EARLIER_RUN_NOTE, ENTRY_NOI_PROJECTED_NOTE, IN_PLACE_CAP_LABEL, IN_PLACE_CAP_MISSING, IN_PLACE_CAP_SUB, NO_PRICE_NA, NOT_YET_OPEN, ON_EARLIER_RUN, ON_UNDISPLACED_YEAR_ONE } from '@/lib/purchasePrice';
import { render, screen, fireEvent, cleanup, waitFor, act } from '@testing-library/react';
import React from 'react';
import type { EngineOutputsResponse, TimelineResponse } from '@/lib/api';

// Mutable routing state (FON-59 #4) - `params` is a REAL URLSearchParams, what
// Next's ReadonlyURLSearchParams behaves like, so `useSubTab`'s toString()
// round-trip is exercised rather than stubbed.
const nav = vi.hoisted(() => ({
  params: new URLSearchParams(''),
  pathname: '/projects/deal-uuid-1',
  push: vi.fn(),
  replace: vi.fn(),
}));
vi.mock('next/navigation', () => ({
  useParams: () => ({ id: 'deal-uuid-1' }),
  useRouter: () => ({ push: nav.push, replace: nav.replace, prefetch: vi.fn(), back: vi.fn() }),
  useSearchParams: () => nav.params,
  usePathname: () => nav.pathname,
}));

// The worker outputs under test — the whole tab reads from these.
const OUTPUTS = {
  deal_id: 'deal-uuid-1',
  engines: {
    capital: {
      deal_id: 'deal-uuid-1',
      engine: 'capital',
      status: 'complete',
      summary: '',
      outputs: {
        purchase_price: 34_000_000,
        price_per_key: 257_576,
        entry_cap_rate: 0.075,
        total_capital_usd: 43_000_000,
        total_capital_per_key: 325_758,
        equity_amount: 17_000_000,
        debt_amount: 26_000_000,
        // Labels are the capital engine's own (`capital.py` property_lines),
        // because `SU_LABEL_ASSUMPTION` mirrors its `_USE_LABEL_ASSUMPTIONS`
        // map by exact label.
        uses: [
          { label: 'Purchase Price', amount: 34_000_000, pct: 0.79 },
          { label: 'Closing Costs', amount: 680_000, pct: 0.016 },
          { label: 'Renovation', amount: 4_620_000, pct: 0.107 },
          { label: 'Working Capital', amount: 500_000, pct: 0.012 },
          { label: 'Total Uses', amount: 43_000_000, pct: 1, is_total: true },
        ],
        sources: [
          { label: 'Senior Loan', amount: 26_000_000, pct: 0.6 },
          { label: 'Equity', amount: 17_000_000, pct: 0.4 },
          { label: 'Total Sources', amount: 43_000_000, pct: 1, is_total: true },
        ],
      },
      inputs: {},
      error: null,
      runtime_ms: 10,
      started_at: null,
      completed_at: null,
      run_id: 'run-1',
    },
    returns: {
      deal_id: 'deal-uuid-1',
      engine: 'returns',
      status: 'complete',
      summary: '',
      outputs: {
        gross_sale_price: 52_000_000,
        exit_cap_rate: 0.07,
        terminal_noi: 3_640_000,
        selling_costs: 520_000,
        hold_years: 5,
      },
      inputs: {},
      error: null,
      runtime_ms: 9,
      started_at: null,
      completed_at: null,
      run_id: 'run-1',
    },
    expense: {
      deal_id: 'deal-uuid-1',
      engine: 'expense',
      status: 'complete',
      summary: '',
      // Two DIFFERENT NOI bases: `noi_institutional` is NOI before the FF&E
      // reserve (what Entry / Run-Rate NOI reads), `noi` is Cash NOI after it.
      outputs: { years: [{ year: 1, noi: 2_550_000, noi_institutional: 3_100_000 }] },
      inputs: {},
      error: null,
      runtime_ms: 5,
      started_at: null,
      completed_at: null,
      run_id: 'run-1',
    },
  },
} as unknown as EngineOutputsResponse;

const TIMELINE = {
  deal_id: 'deal-uuid-1',
  close_date: '2027-03-31',
  exit_date: '2032-03-31',
  stabilization_date: '2029-06-30',
  events: [
    // FON-44 §2 — the worker now stamps Hotel Purchase `linked`: it consumes
    // the editable Acquisition Date rather than calculating anything.
    { event: 'Hotel Purchase', start: '2027-03-31', duration_months: 0, finish: '2027-03-31', basis: 'linked' },
    { event: 'Renovation', start: '2027-06-30', duration_months: 12, finish: '2028-06-30', basis: 'assumption' },
    { event: 'Stabilized (FTM NOI, Value)', start: '2029-06-30', duration_months: 0, finish: '2029-06-30', basis: 'derived' },
    { event: 'Senior Loan Maturity', start: '2032-03-31', duration_months: 0, finish: '2032-03-31', basis: 'derived' },
  ],
} as unknown as TimelineResponse;

// Keep the REAL getEngineField; only swap the hook to serve our fixture.
vi.mock('@/lib/hooks/useEngineOutputs', async () => {
  const actual = await vi.importActual<typeof import('@/lib/hooks/useEngineOutputs')>(
    '@/lib/hooks/useEngineOutputs',
  );
  return {
    ...actual,
    useEngineOutputs: () => ({
      outputs: OUTPUTS,
      previous: null,
      loading: false,
      lastRunAt: null,
      refresh: vi.fn(async () => {}),
    }),
  };
});

const refreshDealSpy = vi.fn();
// The deal's saved `field_overrides` — EMPTY unless a test sets one, which is
// exactly what every pre-existing expectation rendered against.
let mockOverrides: Record<string, unknown> = {};
vi.mock('@/lib/hooks/useDeal', () => ({
  useDeal: () => ({
    deal: { id: 'deal-uuid-1', keys: 132, field_overrides: mockOverrides },
    status: null,
    loading: false,
    error: null,
    workerConfigured: true,
    refresh: refreshDealSpy,
  }),
}));

vi.mock('@/lib/hooks/useHistoricalBaseline', () => ({
  useHistoricalBaseline: () => ({ baseline: null }),
}));

const engineRunSpy = vi.fn(async () => {});
vi.mock('@/lib/hooks/useEngineRun', () => ({
  useEngineRun: () => ({ run: engineRunSpy, running: false, error: null }),
}));

// api surface — spy on the field_overrides PATCH; serve the timeline.
const updateSpy = vi.fn(async () => ({ id: 'deal-uuid-1' }));
const timelineSpy = vi.fn(async () => TIMELINE);
// E-020 — the deal's transaction comps (only the cap-rate range matters here).
let compsRange: unknown = { low_pct: 6.8, high_pct: 8.1, median_pct: 7.5, n: 3 };
const compsSpy = vi.fn(async () => ({
  deal_id: 'deal-uuid-1', comps: [], median_price_per_key: null, median_cap_rate_pct: null,
  cap_rate_range: compsRange, note: null,
}));
vi.mock('@/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api')>('@/lib/api');
  return {
    ...actual,
    isWorkerConnected: () => true,
    api: {
      ...actual.api,
      deals: { ...actual.api.deals, update: (...a: unknown[]) => updateSpy(...(a as [])) },
      engines: { ...actual.api.engines, timeline: (...a: unknown[]) => timelineSpy(...(a as [])) },
      market: { ...actual.api.market, transactionComps: (...a: unknown[]) => compsSpy(...(a as [])) },
    },
  };
});

// Trim the heavy chrome to nothing — the test only cares about the sub-tab bodies.
vi.mock('@/components/project/EngineHeader', () => ({ default: () => null }));
vi.mock('@/components/project/EngineRightRail', () => ({ default: () => null }));
vi.mock('@/components/project/EngineRunHistory', () => ({ default: () => null }));
vi.mock('@/components/project/WhatJustHappened', () => ({ default: () => null }));
vi.mock('@/components/project/CapexPlanPanel', () => ({
  default: () => null,
  DEFAULT_CAPEX_PLAN: {},
}));
vi.mock('@/components/project/HistoricalBaselinePanel', () => ({ default: () => null }));
// FON-101 — the "Renovation budget sources" disclosure has its own test file
// (renovationBudgetSources.test.tsx) with the worker payload mocked. Here it is
// a stub that records its props so the tab's wiring (live flag + the "Use this"
// save path) can be asserted without a network call.
let sourcesProps: { dealId: string; live: boolean; onUse: (v: number, note: string) => unknown } | null = null;
vi.mock('@/components/project/RenovationBudgetSources', () => ({
  default: (props: { dealId: string; live: boolean; onUse: (v: number, note: string) => unknown }) => {
    sourcesProps = props;
    return <div data-testid="renovation-budget-sources-stub" />;
  },
}));
vi.mock('@/components/help/IntroCard', () => ({ IntroCard: () => null }));
vi.mock('@/components/ui/Toast', () => ({ useToast: () => ({ toast: vi.fn() }) }));

// Phase 4.4 — the deal's refusal codes ride the assumption_sources payload
// (`reasons[key]`, a bare ReasonCode) beside the source tags. EMPTY unless a
// test sets one, which is exactly what this provider-free render resolved to
// before, so every pre-existing expectation below is untouched.
let mockReasons: Record<string, string> = {};
let mockSources: Record<string, string> = {};
// E-021 — the `assumption_sources.source_fields[key]` row behind a
// document-grounded key (field path, page, doc_type). EMPTY unless a test
// sets one.
let mockFields: Record<string, { field?: string | null; page?: number | null; doc_type?: string | null; filename?: string | null }> = {};
vi.mock('@/lib/hooks/useDealProvenance', () => ({
  useSource: (key: string | undefined) => {
    if (!key) return null;
    const source = mockSources[key];
    const reason = mockReasons[key];
    if (!source && !reason) return null;
    return { source: source ?? '', value: null, reason: reason ?? null, field: mockFields[key] ?? null };
  },
}));

// FON-44 §1 — the computed-value provenance graph. Empty by default, which is
// exactly what the provider-free render resolved to before, so every
// pre-existing expectation is untouched.
let mockTraces: Record<string, Record<string, unknown>> = {};
vi.mock('@/lib/hooks/useValueTrace', () => ({
  useTraceGraph: (engine: string | undefined) => ({
    get: (path: string) => (engine ? (mockTraces[engine]?.[path] ?? null) : null),
  }),
}));

import InvestmentTab, { compCapRangeHint } from '@/components/project/InvestmentTab';
import { DisplacementStatusContext } from '@/lib/hooks/useDisplacementStatus';
import type { DisplacementStatus } from '@/lib/api';
import { REASONS } from '@/lib/ontology/reasons.generated';
import { resetRouter } from './helpers/mockRouter';

beforeEach(() => {
  cleanup();
  resetRouter(nav);
  updateSpy.mockClear();
  timelineSpy.mockClear();
  engineRunSpy.mockClear();
  refreshDealSpy.mockClear();
  mockReasons = {};
  mockSources = {};
  mockTraces = {};
  mockOverrides = {};
  mockFields = {};
});

describe('InvestmentTab — engine-sourced KPI tiles (no provider present)', () => {
  it('renders all 5 KPI tiles from the mocked engine outputs', () => {
    // NOTE: rendered bare — NO <AssumptionsProvider>. Proves Move-2 step 4.
    render(<InvestmentTab />);
    // KPI labels (some also appear as section-row labels → use getAllByText).
    expect(screen.getByText('Total Cost Basis')).toBeInTheDocument();
    expect(screen.getByText('Required Equity')).toBeInTheDocument();
    expect(screen.getAllByText('Purchase Price').length).toBeGreaterThan(0);
    expect(screen.getByText('Renovation / PIP')).toBeInTheDocument();
    expect(screen.getAllByText('Gross Exit Value').length).toBeGreaterThan(0);

    // Values are the $M engine figures, not prototype placeholders.
    expect(screen.getByText('$43.00M')).toBeInTheDocument(); // total cost basis
    expect(screen.getByText('$34.00M')).toBeInTheDocument(); // purchase price
    expect(screen.getByText('$4.62M')).toBeInTheDocument();  // renovation / PIP
    expect(screen.getByText('$17.00M')).toBeInTheDocument(); // required equity
    expect(screen.getByText('$52.00M')).toBeInTheDocument(); // gross exit value
  });
});

describe('InvestmentTab — entry cap on the undisplaced Year 1 and the in-place (T-12) cap (FON-122, Sam 2026-11-23)', () => {
  const expense = (OUTPUTS as unknown as { engines: { expense: { outputs: Record<string, unknown> } } }).engines.expense.outputs;
  afterEach(() => {
    delete expense.run_rate_noi_at_entry;
    delete expense.run_rate_noi_basis;
    delete expense.t12_ebitda;
  });

  it('strikes the entry cap on the entry NOI (not the displaced Year 1) and prints the in-place cap row and tile beside it', () => {
    expense.run_rate_noi_at_entry = 3_400_000; // Year 1 ($3.1M) with its displacement taken out
    expense.run_rate_noi_basis = ENTRY_NOI_BASIS_STAMP; // ...and the engine's stamp that it was (fix 2026-11-28)
    expense.t12_ebitda = 2_720_000; // the basis statement's own NOI before reserve
    render(<InvestmentTab />);
    // QA round 6 (F42) — the live-b67 shape (an entry NOI stamped `held_index`): the Deal Summary
    // row is called exactly ENTRY_CAP_LABEL, the one name the IC Memo tile, the PDF and the
    // workbook print; "Entry Cap Rate" is gone from the page.
    expect(ENTRY_CAP_LABEL).toBe('Entry Cap (Year 1, undisplaced)');
    expect(screen.queryByText('Entry Cap Rate')).toBeNull();
    expect(screen.queryByText(/Going-In/i)).toBeNull();
    expect(rowValueCell(ENTRY_CAP_LABEL).textContent).toContain('10.00%'); // 3.4M ÷ 34M
    expect(screen.getAllByText(ON_UNDISPLACED_YEAR_ONE, { exact: false }).length).toBeGreaterThan(0);
    expect(rowValueCell(IN_PLACE_CAP_LABEL).textContent).toContain('8.00%'); // 2.72M ÷ 34M
    expect(screen.getAllByText(IN_PLACE_CAP_SUB, { exact: false }).length).toBeGreaterThan(0);
    // The Purchase Price tile carries both caps.
    expect(screen.getByText(`10.00% entry cap ${ON_UNDISPLACED_YEAR_ONE} · 8.00% in-place (T-12)`)).toBeInTheDocument();
  });

  it('review 2026-11-27 round 2 (nit 4) — a run with no entry NOI: the Entry Cap note says projected and the Entry NOI row names the figure, never the basis', () => {
    // No `run_rate_noi_at_entry` on the fixture: an open hotel's pre-FON-122 run.
    render(<InvestmentTab />);
    expect(rowValueCell(ENTRY_CAP_PROJECTED_LABEL).textContent).toContain('9.12%'); // 3.1M ÷ 34M, the projected Year 1 (F42: labelled so)
    expect(screen.getAllByText(ENTRY_CAP_PROJECTED_SUB, { exact: false }).length).toBeGreaterThan(0);
    expect(ENTRY_CAP_PROJECTED_SUB).toBe('Projected Year 1 NOI ÷ price · re-run the model for the entry basis');
    expect(screen.getAllByText(ENTRY_NOI_PROJECTED_NOTE, { exact: false }).length).toBeGreaterThan(0);
    expect(screen.queryAllByText(ENTRY_NOI_BASIS, { exact: false })).toHaveLength(0);
    expect(screen.queryAllByText(ENTRY_CAP_SUB, { exact: true })).toHaveLength(0);
    cleanup();
    // The engine's own entry NOI: the basis is back and nothing says projected.
    expense.run_rate_noi_at_entry = 3_100_000;
    expense.run_rate_noi_basis = ENTRY_NOI_BASIS_STAMP;
    render(<InvestmentTab />);
    expect(screen.getAllByText(ENTRY_NOI_BASIS, { exact: false }).length).toBeGreaterThan(0);
    expect(screen.queryAllByText(ENTRY_CAP_PROJECTED_SUB, { exact: false })).toHaveLength(0);
    expect(screen.queryAllByText(ENTRY_NOI_PROJECTED_NOTE, { exact: false })).toHaveLength(0);
  });

  it('fix 2026-11-28 — an entry NOI WITHOUT the engine stamp is an earlier run: the two rows and the tile say so, nothing claims the basis; with the stamp the basis is back', () => {
    // The live scenario (deal b67bfdee): the run published an entry NOI above the displaced
    // Year 1 and no `run_rate_noi_basis`, because it predates the stamp.
    expense.run_rate_noi_at_entry = 3_400_000;
    expense.t12_ebitda = 2_720_000;
    render(<InvestmentTab />);
    expect(rowValueCell(ENTRY_CAP_EARLIER_RUN_LABEL).textContent).toContain('10.00%'); // the figure itself is untouched; the row says "(earlier run)" (F42)
    expect(screen.getAllByText(ENTRY_NOI_EARLIER_RUN_NOTE, { exact: false }).length).toBeGreaterThan(0);
    expect(screen.getAllByText(ENTRY_CAP_EARLIER_RUN_SUB, { exact: false }).length).toBeGreaterThan(0);
    expect(screen.queryAllByText(ENTRY_NOI_BASIS, { exact: false })).toHaveLength(0);
    expect(screen.queryAllByText(ON_UNDISPLACED_YEAR_ONE, { exact: false })).toHaveLength(0);
    expect(screen.queryAllByText(ENTRY_CAP_PROJECTED_SUB, { exact: false })).toHaveLength(0);
    expect(screen.queryAllByText(ENTRY_NOI_PROJECTED_NOTE, { exact: false })).toHaveLength(0);
    // The Purchase Price tile says what the entry cap is on.
    expect(screen.getByText(`10.00% entry cap · ${ON_EARLIER_RUN} · 8.00% in-place (T-12)`)).toBeInTheDocument();
    cleanup();

    // The same figure WITH the engine's stamp: the basis and "without the closure, displacement or ramp".
    expense.run_rate_noi_basis = ENTRY_NOI_BASIS_STAMP;
    render(<InvestmentTab />);
    expect(screen.getAllByText(ENTRY_NOI_BASIS, { exact: false }).length).toBeGreaterThan(0);
    expect(screen.queryAllByText(ENTRY_NOI_EARLIER_RUN_NOTE, { exact: false })).toHaveLength(0);
    expect(screen.queryAllByText(ENTRY_CAP_EARLIER_RUN_SUB, { exact: false })).toHaveLength(0);
    expect(screen.queryAllByText(ON_EARLIER_RUN, { exact: false })).toHaveLength(0);
    expect(screen.getByText(`10.00% entry cap ${ON_UNDISPLACED_YEAR_ONE} · 8.00% in-place (T-12)`)).toBeInTheDocument();
  });

  it('an undisturbed deal reads its own Year 1 with nothing to say; no T-12 NOI → a dash, never a derived figure', () => {
    expense.run_rate_noi_at_entry = 3_100_000;
    expense.run_rate_noi_basis = ENTRY_NOI_BASIS_STAMP;
    render(<InvestmentTab />);
    expect(rowValueCell(ENTRY_CAP_LABEL).textContent).toContain('9.12%'); // 3.1M ÷ 34M
    expect(screen.queryAllByText(ON_UNDISPLACED_YEAR_ONE, { exact: false })).toHaveLength(0);
    expect(rowValueCell(IN_PLACE_CAP_LABEL).textContent).toContain('—');
    expect(screen.getAllByText(IN_PLACE_CAP_MISSING, { exact: false }).length).toBeGreaterThan(0);
    expect(screen.getByText('9.12% entry cap')).toBeInTheDocument();
  });
});

describe('InvestmentTab — Sources & Uses (ctx gate removed)', () => {
  it('renders the in-balance banner from engine sources/uses with no provider', () => {
    render(<InvestmentTab />);
    fireEvent.click(screen.getByText('Sources & Uses'));

    // Balance banner resolves from the engine totals (43M == 43M → In balance).
    expect(screen.getByText('In balance')).toBeInTheDocument();
    expect(
      screen.getByText(/Required equity is the plug — every other line is owned by/i),
    ).toBeInTheDocument();
    // The canonical Amount / Key / % column headers are present (Uses + Sources).
    expect(screen.getAllByText('/ Key').length).toBe(2);
  });

  it('does NOT render the removed editable LTV field', () => {
    render(<InvestmentTab />);
    fireEvent.click(screen.getByText('Sources & Uses'));
    // LTV is Debt-owned; it must not appear as an editable field here.
    expect(screen.queryByText('LTV')).not.toBeInTheDocument();
  });
});

describe('InvestmentTab — Transaction Timeline', () => {
  it('renders the rail, hold caption and the "Owned by" detail column', async () => {
    render(<InvestmentTab />);
    fireEvent.click(screen.getByText('Timeline'));

    await waitFor(() => expect(timelineSpy).toHaveBeenCalled());

    expect(await screen.findByText('Transaction Timeline')).toBeInTheDocument();
    // "X-year hold · <close> → <exit>" caption.
    expect(screen.getByText(/5-year hold/)).toBeInTheDocument();
    // A milestone from the endpoint.
    expect(screen.getAllByText('Renovation').length).toBeGreaterThan(0);
    // Detail table "Owned by" column + a derived owner label.
    expect(screen.getByText('Owned by')).toBeInTheDocument();
    expect(screen.getByText('CAPEX assumption')).toBeInTheDocument();
    expect(screen.getByText('Linked from Financing')).toBeInTheDocument();
  });
});

describe('InvestmentTab — canonical save path (field_overrides, not local store)', () => {
  /** Open the Purchase Price editor and type `value` into it. */
  function editPurchasePrice(value: string): HTMLInputElement {
    fireEvent.click(screen.getByText('$34,000,000'));
    const input = document.querySelector('input[type="number"]') as HTMLInputElement;
    expect(input).toBeTruthy();
    fireEvent.change(input, { target: { value } });
    return input;
  }

  // ── FON-74 / Slice A adoption ────────────────────────────────────────
  // Slice A's server gate 422s `override_note_required` on any engine-input
  // key written as a bare scalar. Every Investment assumption is an engine
  // input, so every Investment save writes the `{value, note}` envelope —
  // without this the whole Deal Summary is un-saveable.
  it('editing Purchase Price PATCHes field_overrides as {value, note}', async () => {
    render(<InvestmentTab />);
    editPurchasePrice('35000000');
    fireEvent.change(screen.getByLabelText('Override justification'), {
      target: { value: 'Broker confirmed the revised bid.' },
    });
    fireEvent.click(screen.getByLabelText('Save'));

    await waitFor(() => expect(updateSpy).toHaveBeenCalled());
    const [, body] = updateSpy.mock.calls[0] as unknown as [string, { field_overrides: Record<string, unknown> }];
    expect(body.field_overrides.purchase_price).toEqual({
      value: 35_000_000,
      note: 'Broker confirmed the revised bid.',
    });
  });

  it('refuses the save — and writes nothing — when no justification is typed', async () => {
    render(<InvestmentTab />);
    editPurchasePrice('35000000');
    fireEvent.click(screen.getByLabelText('Save'));

    await new Promise((r) => setTimeout(r, 0));
    expect(updateSpy).not.toHaveBeenCalled();
    // Still in edit mode with the draft intact — nothing was discarded.
    expect((document.querySelector('input[type="number"]') as HTMLInputElement).value).toBe('35000000');
  });

  it('a no-op edit short-circuits BEFORE the note check — no request, no demand', async () => {
    render(<InvestmentTab />);
    // Re-save the same number. `isNoOpEdit` runs first, so Save exits quietly
    // rather than asking the analyst to justify a change that isn't one.
    editPurchasePrice('34000000');
    fireEvent.click(screen.getByLabelText('Save'));

    await new Promise((r) => setTimeout(r, 0));
    expect(updateSpy).not.toHaveBeenCalled();
    // Edit mode closed (the no-op path), so there is no editor left open.
    expect(document.querySelector('input[type="number"]')).toBeNull();
  });

  it('the Acquisition Date is an engine input, so it carries a note too', async () => {
    render(<InvestmentTab />);
    await waitFor(() => expect(timelineSpy).toHaveBeenCalled());
    fireEvent.click(await screen.findByText('3/31/2027'));
    const input = document.querySelector('input[type="date"]') as HTMLInputElement;
    fireEvent.change(input, { target: { value: '2027-06-30' } });
    fireEvent.change(screen.getByLabelText('Override justification'), {
      target: { value: 'PSA amended — close pushed to the quarter end.' },
    });
    fireEvent.click(screen.getByLabelText('Save'));

    await waitFor(() => expect(updateSpy).toHaveBeenCalled());
    const [, body] = updateSpy.mock.calls[0] as unknown as [string, { field_overrides: Record<string, unknown> }];
    expect(body.field_overrides.acquisition_close_date).toEqual({
      value: '2027-06-30',
      note: 'PSA amended — close pushed to the quarter end.',
    });
  });

  // The room count is a deal COLUMN, not an override of a sourced value, so
  // `requiresNote` answers false and the editor must not grow a note row.
  it('the Keys column override asks for no justification', () => {
    render(<InvestmentTab />);
    fireEvent.click(screen.getByLabelText('Override room count'));
    expect(screen.queryByLabelText('Override justification')).toBeNull();
  });
});

// ─────────────────────────────────────────────────────────────────────────
// FON-44 §1 — Disposition Cost % is no longer hidden
//
// Sam (9/11): "The underlying 2.00% is currently hidden; only the calculated
// dollar amount is displayed. Please expose Disposition Cost % = 2.00% as an
// editable Investment assumption." The rate was always a real, routed engine
// assumption; it had no row.
// ─────────────────────────────────────────────────────────────────────────

/** The value cell of the Deal Summary row carrying this label. */
function rowValueCell(label: string): HTMLElement {
  const labelEl = screen.getAllByText(label)[0];
  const row = labelEl.closest('div') as HTMLElement;
  return row.lastElementChild as HTMLElement;
}
/** The dot of the Deal Summary row carrying this label. */
function rowDot(label: string): HTMLElement {
  const labelEl = screen.getAllByText(label)[0];
  const row = labelEl.closest('div') as HTMLElement;
  return row.querySelector('[role="img"]') as HTMLElement;
}

describe('InvestmentTab — Disposition Cost % (FON-44 §1)', () => {
  it('renders the rate from the returns engine trace input', () => {
    mockTraces = {
      returns: {
        selling_costs: {
          value: 520_000,
          inputs: [
            { name: 'gross_sale_price', value: 52_000_000 },
            { name: 'selling_costs_pct', value: 0.02, assumption_key: 'selling_costs_pct' },
          ],
        },
      },
    };
    render(<InvestmentTab />);
    expect(rowValueCell('Disposition Cost %').textContent).toContain('2.00%');
  });

  it('falls back to the ratio of two engine outputs, never a hard-coded 2%', () => {
    // No provenance sidecar. selling_costs 520,000 ÷ gross_sale 52,000,000.
    render(<InvestmentTab />);
    expect(rowValueCell('Disposition Cost %').textContent).toContain('1.00%');
  });

  it('badges as an analyst assumption and is editable, saving selling_costs_pct', async () => {
    render(<InvestmentTab />);
    expect(rowDot('Disposition Cost %').getAttribute('aria-label')).toBe('Assumption');

    fireEvent.click(screen.getByText('1.00%'));
    const input = document.querySelector('input[type="number"]') as HTMLInputElement;
    fireEvent.change(input, { target: { value: '2.5' } });
    fireEvent.change(screen.getByLabelText('Override justification'), {
      target: { value: 'Miami brokerage quoted 2.5% all-in.' },
    });
    fireEvent.click(screen.getByLabelText('Save'));

    await waitFor(() => expect(updateSpy).toHaveBeenCalled());
    const [, body] = updateSpy.mock.calls[0] as unknown as [string, { field_overrides: Record<string, unknown> }];
    expect(body.field_overrides.selling_costs_pct).toEqual({
      value: 0.025,
      note: 'Miami brokerage quoted 2.5% all-in.',
    });
  });

  // FON-69 (Sam, 2026-11-16, QA copy d0bfe816) — override 2.00% → 2.5% with a
  // note; the model re-ran and Disposition Costs moved to 2.5% of the exit,
  // but the % row kept showing 2.00% and the editor opened at 2.00, so the
  // override could not be reverted through the UI. The provenance graph is
  // fetched once per deal, so it still carried the PREVIOUS run's 0.02 while
  // `field_overrides` and the engine outputs carried 0.025. The saved override
  // is the analyst's own number, under the key the editor writes: read it
  // first.
  it('shows the SAVED override, and opens the editor at it, even while the trace still carries the previous run', () => {
    mockOverrides = {
      selling_costs_pct: { value: 0.025, note: 'QA test FON-69 — base input change' },
    };
    // The stale once-per-deal provenance sidecar (pre-override run).
    mockTraces = {
      returns: {
        selling_costs: {
          value: 1_040_000,
          inputs: [
            { name: 'gross_sale_price', value: 52_000_000 },
            { name: 'selling_costs_pct', value: 0.02, assumption_key: 'selling_costs_pct' },
          ],
        },
      },
    };
    render(<InvestmentTab />);
    const cell = rowValueCell('Disposition Cost %');
    expect(cell.textContent).toContain('2.50%');
    expect(cell.textContent).not.toContain('2.00%');
    expect(rowDot('Disposition Cost %').getAttribute('aria-label')).toBe('Assumption');

    // The inline editor's initial value is the override, so a revert to a
    // different number is a real edit (not a no-op against the stale 2.00).
    fireEvent.click(screen.getByText('2.50%'));
    const input = document.querySelector('input[type="number"]') as HTMLInputElement;
    expect(input.value).toBe('2.50');
  });

  it('says on the row that this is the EXIT-side cost, not the acquisition one', () => {
    // Sam asked explicitly that the two 2.00%s not read as the same number.
    render(<InvestmentTab />);
    expect(screen.getByText(/Blended cost of SELLING the asset/i).textContent)
      .toMatch(/Separate from the acquisition Closing Costs %/i);
    // Both rows exist, and they are different rows.
    expect(screen.getByText('Closing Costs %')).toBeInTheDocument();
    expect(screen.getByText('Disposition Cost %')).toBeInTheDocument();
  });
});

// ─────────────────────────────────────────────────────────────────────────
// FON-44 §2 — three lineage rows badged the wrong owner
// ─────────────────────────────────────────────────────────────────────────

describe('InvestmentTab — Sources & Uses lineage (FON-44 §2)', () => {
  /** The dot of the Sources & Uses line carrying this label. */
  function suDot(label: string): HTMLElement {
    const row = screen.getAllByText(label)[0].closest('div')!.parentElement as HTMLElement;
    return row.querySelector('[role="img"]') as HTMLElement;
  }

  it('Working Capital badges as an assumption, not Calculated', () => {
    // Sam: "shown with the gray Calculated indicator, but Atlas confirms it is
    // stored as an analyst `working_capital` assumption."
    render(<InvestmentTab />);
    fireEvent.click(screen.getByText('Sources & Uses'));
    expect(suDot('Working Capital').getAttribute('aria-label')).toBe('Assumption');
    expect(screen.getAllByText('Analyst assumption, not a calculated line').length).toBeGreaterThan(0);
  });

  it('a line the worker sources from a document badges document_sourced', () => {
    mockSources = { purchase_price: 'om_broker' }; // a `grounded` registry source
    render(<InvestmentTab />);
    fireEvent.click(screen.getByText('Sources & Uses'));
    expect(suDot('Purchase Price').getAttribute('aria-label')).toBe('Document sourced');
  });

  it('Closing Costs stays Calculated — the worker calls it a calculation', () => {
    render(<InvestmentTab />);
    fireEvent.click(screen.getByText('Sources & Uses'));
    expect(suDot('Closing Costs').getAttribute('aria-label')).toBe('Calculated');
  });

  it('Renovation badges as an assumption only while no contingency is folded in', () => {
    render(<InvestmentTab />);
    fireEvent.click(screen.getByText('Sources & Uses'));
    expect(suDot('Renovation').getAttribute('aria-label')).toBe('Assumption');
  });

  it('…and drops back to Calculated once the engine folds one in', () => {
    // `capital._property_line_input`: with a contingency the Renovation line
    // "is no longer the `renovation_budget` assumption — it is this engine's
    // own `renovation_total_usd`." The badge follows the worker.
    const capital = (OUTPUTS as unknown as {
      engines: { capital: { outputs: Record<string, unknown> } };
    }).engines.capital.outputs;
    capital.renovation_contingency_usd = 250_000;
    try {
      render(<InvestmentTab />);
      fireEvent.click(screen.getByText('Sources & Uses'));
      expect(suDot('Renovation').getAttribute('aria-label')).toBe('Calculated');
    } finally {
      delete capital.renovation_contingency_usd;
    }
  });
});

describe('InvestmentTab — the renovation window is an Investment assumption', () => {
  it('Renovation Start shows the resolved DATE but edits the month offset', async () => {
    render(<InvestmentTab />);
    await waitFor(() => expect(timelineSpy).toHaveBeenCalled());

    // Blue assumption dot, not the green "linked" one it used to carry.
    await waitFor(() => expect(rowDot('Renovation Start').getAttribute('aria-label')).toBe('Assumption'));
    // The DATE the worker resolved (close 3/31/2027 + 3 months).
    expect(rowValueCell('Renovation Start').textContent).toContain('6/30/2027');
    expect(screen.getByText(/Months after the acquisition close \(3\/31\/2027\)/)).toBeInTheDocument();

    // The editor opens on the OFFSET, in months.
    fireEvent.click(screen.getByText('6/30/2027'));
    const input = document.querySelector('input[type="number"]') as HTMLInputElement;
    expect(input.value).toBe('3');
    fireEvent.change(input, { target: { value: '6' } });
    fireEvent.change(screen.getByLabelText('Override justification'), {
      target: { value: 'Permit approval pushed the start two quarters.' },
    });
    fireEvent.click(screen.getByLabelText('Save'));

    await waitFor(() => expect(updateSpy).toHaveBeenCalled());
    const [, body] = updateSpy.mock.calls[0] as unknown as [string, { field_overrides: Record<string, unknown> }];
    expect(body.field_overrides.renovation_start_offset_months).toEqual({
      value: 6,
      note: 'Permit approval pushed the start two quarters.',
    });
    // Timeline-only key — it refetches the timeline rather than re-running.
    expect(engineRunSpy).not.toHaveBeenCalled();
  });

  it('Duration is editable and saves renovation_duration_months', async () => {
    render(<InvestmentTab />);
    await waitFor(() => expect(timelineSpy).toHaveBeenCalled());
    await waitFor(() => expect(rowDot('Duration').getAttribute('aria-label')).toBe('Assumption'));

    fireEvent.click(screen.getAllByText('12 months')[0]);
    const input = document.querySelector('input[type="number"]') as HTMLInputElement;
    fireEvent.change(input, { target: { value: '18' } });
    fireEvent.change(screen.getByLabelText('Override justification'), {
      target: { value: 'GC schedule extended to 18 months.' },
    });
    fireEvent.click(screen.getByLabelText('Save'));

    await waitFor(() => expect(updateSpy).toHaveBeenCalled());
    const [, body] = updateSpy.mock.calls[0] as unknown as [string, { field_overrides: Record<string, unknown> }];
    expect(body.field_overrides.renovation_duration_months).toEqual({
      value: 18,
      note: 'GC schedule extended to 18 months.',
    });
  });
});

// Sam, 2026-10-15 — the explicit renovation displacement schedule lives in the
// Initial Renovation / PIP section's footer, is OFF until a period is saved,
// and saves ONE `renovation_displacement_schedule` list override with ONE
// note through the same canonical PATCH path as every other assumption.
describe('InvestmentTab — renovation displacement schedule (Sam, 2026-10-15)', () => {
  it('renders OFF with no period saved and never shows a factor it did not get from the worker', async () => {
    render(<InvestmentTab />);
    await waitFor(() => expect(timelineSpy).toHaveBeenCalled());
    const box = screen.getByTestId('renovation-displacement-schedule');
    expect(box.getAttribute('data-schedule-state')).toBe('off');
    expect(screen.getByTestId('renovation-schedule-off').textContent).toContain('Off — no renovation period entered');
    expect(screen.queryByTestId('renovation-schedule-by-year')).toBeNull();
  });

  it('saves the schedule as {value: [periods], note} under renovation_displacement_schedule', async () => {
    render(<InvestmentTab />);
    await waitFor(() => expect(timelineSpy).toHaveBeenCalled());
    fireEvent.click(screen.getByTestId('renovation-schedule-edit'));
    fireEvent.change(screen.getByLabelText('Period 1 first month'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Period 1 last month'), { target: { value: '6' } });
    fireEvent.change(screen.getByLabelText('Period 1 rooms offline %'), { target: { value: '25' } });
    fireEvent.change(screen.getByLabelText('Period 1 rate discount %'), { target: { value: '10' } });
    fireEvent.change(screen.getByLabelText('Period 1 note'), { target: { value: 'Tower A guestrooms' } });

    // Refused without a justification — nothing is written.
    fireEvent.click(screen.getByLabelText('Save schedule'));
    expect(await screen.findByTestId('renovation-schedule-error')).toBeTruthy();
    expect(updateSpy).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText('Schedule justification'), {
      target: { value: 'GC phasing plan, rev 3.' },
    });
    fireEvent.click(screen.getByLabelText('Save schedule'));
    await waitFor(() => expect(updateSpy).toHaveBeenCalled());
    const [, body] = updateSpy.mock.calls[0] as unknown as [string, { field_overrides: Record<string, unknown> }];
    expect(body.field_overrides.renovation_displacement_schedule).toEqual({
      value: [{ start_month: 1, end_month: 6, rooms_offline_pct: 0.25, rate_discount_pct: 0.1, note: 'Tower A guestrooms' }],
      note: 'GC phasing plan, rev 3.',
    });
    // No dotted per-period keys ever reach the deal.
    expect(Object.keys(body.field_overrides).some((k) => k.startsWith('renovation_displacement_schedule.'))).toBe(false);
  });

  it('renders the saved periods and the WORKER\'s per-year factors, and clears without a note', async () => {
    mockOverrides = {
      renovation_displacement_schedule: {
        value: [{ start_month: 1, end_month: 6, rooms_offline_pct: 0.25, rate_discount_pct: 0.1 }],
        note: 'GC phasing plan',
      },
    };
    const status: DisplacementStatus = {
      active: true,
      state: 'on_schedule',
      source: 'seed',
      detail: 'Renovation impact on — analyst-set displacement schedule (months 1–6: 25% rooms offline, 10% rate discount). Year 1: occupancy ×0.875, ADR ×0.957.',
      renovation_budget: 5_280_000,
      renovation_budget_per_key: 40_000,
      y1_occupancy_displacement_pct: 0,
      y1_adr_displacement_pct: 0,
      schedule: [{ start_month: 1, end_month: 6, rooms_offline_pct: 0.25, rate_discount_pct: 0.1 }],
      schedule_by_year: [{ year: 1, entries: [0], months_in_period: 6, rooms_offline_share: 0.125, occupancy_factor: 0.875, adr_factor: 0.9571428571 }],
    };
    render(
      <DisplacementStatusContext.Provider value={status}>
        <InvestmentTab />
      </DisplacementStatusContext.Provider>,
    );
    await waitFor(() => expect(timelineSpy).toHaveBeenCalled());
    expect(screen.getByTestId('renovation-displacement-schedule').getAttribute('data-schedule-state')).toBe('on');
    const row = screen.getAllByTestId('renovation-schedule-row')[0];
    expect(row.textContent).toContain('1–6');
    expect(row.textContent).toContain('25%');
    expect(row.textContent).toContain('10%');
    // The per-year line is the worker's figure, formatted — not recomputed.
    expect(screen.getByTestId('renovation-schedule-by-year').textContent).toContain('occupancy ×0.875');
    expect(screen.getByTestId('renovation-schedule-by-year').textContent).toContain('ADR ×0.957');
    // The status line on the Renovation Budget row carries the on_schedule state.
    expect(screen.getByTestId('renovation-displacement-status').getAttribute('data-displacement-state')).toBe('on_schedule');

    // Remove the only period → "Clear schedule" writes the key away (no note).
    fireEvent.click(screen.getByTestId('renovation-schedule-edit'));
    fireEvent.click(screen.getByLabelText('Remove period 1'));
    fireEvent.click(screen.getByLabelText('Save schedule'));
    await waitFor(() => expect(updateSpy).toHaveBeenCalled());
    const [, body] = updateSpy.mock.calls[0] as unknown as [string, { field_overrides: Record<string, unknown> }];
    expect('renovation_displacement_schedule' in body.field_overrides).toBe(false);
  });
});

describe('InvestmentTab — Hotel Purchase is linked, not calculated', () => {
  it('reads the worker basis and names the Deal Summary as its owner', async () => {
    render(<InvestmentTab />);
    fireEvent.click(screen.getByText('Timeline'));
    await waitFor(() => expect(timelineSpy).toHaveBeenCalled());
    expect(await screen.findByText('Linked from Deal Summary')).toBeInTheDocument();
    // Anything genuinely arithmetic on that date stays Calculated — Sam said so
    // about the Exit explicitly, and Senior Loan Maturity is the same shape.
    expect(screen.getAllByText('Calculated').length).toBeGreaterThan(0);
  });
});

// ─────────────────────────────────────────────────────────────────────────
// FON-44 §3 — the two PIPs are different buckets, and say so
// ─────────────────────────────────────────────────────────────────────────

describe('InvestmentTab — Initial Renovation / PIP vs the hold-period plan', () => {
  it('states that the initial renovation is already in Sources & Uses, once', () => {
    render(<InvestmentTab />);
    expect(screen.getByText('Initial Renovation / PIP')).toBeInTheDocument();
    expect(screen.getByText('Day-one capital, funded at close')).toBeInTheDocument();
    expect(
      screen.getByText(/Already counted once in Sources & Uses, as the Renovation use line/i).textContent,
    ).toMatch(/not a duplicate of this one/i);
  });
});

// ── Phase 4.4 — the bare dash learns to say why ──────────────────────────
// Ongoing Capex → FF&E Reserve is the one Investment dash attributable to a
// single assumption key (`ffe_reserve_pct`), so it reads the worker's
// `assumption_sources.reasons` entry and carries it on hover. Everything else
// on the tab is left exactly as it was.
describe('InvestmentTab — the FF&E Reserve dash carries its refusal code', () => {
  /** The value cell of the section row with this label. */
  function valueCell(label: string): HTMLElement {
    const labelEl = screen.getAllByText(label)[0];
    const row = labelEl.closest('div') as HTMLElement; // dot · label · link | value
    return row.lastElementChild as HTMLElement;
  }

  it('renders the reason from the worker code, still showing the em dash', () => {
    mockReasons = { ffe_reserve_pct: 'no_document' };
    render(<InvestmentTab />);
    const cell = valueCell('FF&E Reserve');
    const refusal = cell.querySelector('[data-refused]') as HTMLElement;
    expect(refusal).toBeTruthy();
    expect(refusal.getAttribute('data-refused')).toBe('no_document');
    expect(refusal.getAttribute('aria-label')).toBe(REASONS.no_document.label);
    expect(cell.textContent).toBe('—');
  });

  it('with the code ABSENT renders a bare dash — no wrapper, no tooltip', () => {
    mockReasons = {}; // every worker build today
    render(<InvestmentTab />);
    const cell = valueCell('FF&E Reserve');
    expect(cell.querySelector('[data-refused]')).toBeNull();
    expect(cell.textContent).toBe('—');
  });

  it('leaves the unwired Ongoing Capex dashes exactly as they were', () => {
    mockReasons = { ffe_reserve_pct: 'no_source' };
    render(<InvestmentTab />);
    for (const label of ['ROI Projects', 'Other Recurring Capex', 'Transfer Tax']) {
      const cell = valueCell(label);
      expect(cell.querySelector('[data-refused]')).toBeNull();
      expect(cell.textContent).toBe('—');
    }
  });
});


// ─────────────────────────────────────────────────────────────────────────
// Sub-tab routing convention (FON-59 #4 / FON-61 §3)
//
// Every sub-tab is now a URL slug on the shared `useSubTab` hook, so a deep
// link lands where it says, the back button works, and `setSub` keeps every
// other query param (`doc`, `focus`, `reviewField`) intact.
// ─────────────────────────────────────────────────────────────────────────

describe('InvestmentTab — `?tab=investment&sub=<slug>` routing', () => {
  const tabEl = (name: string) => screen.getByRole('tab', { name });

  beforeEach(() => {
    cleanup();
    nav.params = new URLSearchParams('');
    nav.replace.mockClear();
  });

  // FON-66 (Sam, 09-11): "The → Investment link should ideally deep-link to
  // Investment → Sources & Uses, where the initial equity requirement lives."
  it('lands on Sources & Uses on ?sub=sources-and-uses (FON-66)', () => {
    nav.params = new URLSearchParams('tab=investment&sub=sources-and-uses');
    render(<InvestmentTab />);
    expect(tabEl('Sources & Uses')).toHaveAttribute('aria-selected', 'true');
    expect(tabEl('Deal Summary')).toHaveAttribute('aria-selected', 'false');
    expect(screen.getByText(/Sources & Uses/)).toBeInTheDocument();
  });

  it('opens Timeline on ?sub=timeline', () => {
    nav.params = new URLSearchParams('tab=investment&sub=timeline');
    render(<InvestmentTab />);
    expect(tabEl('Timeline')).toHaveAttribute('aria-selected', 'true');
  });

  it('falls back to Deal Summary on an unknown sub value', () => {
    nav.params = new URLSearchParams('tab=investment&sub=not-a-sub-tab');
    render(<InvestmentTab />);
    expect(tabEl('Deal Summary')).toHaveAttribute('aria-selected', 'true');
  });

  it('follows a param change while already mounted', () => {
    nav.params = new URLSearchParams('tab=investment&sub=sources-and-uses');
    const { rerender } = render(<InvestmentTab />);
    expect(tabEl('Sources & Uses')).toHaveAttribute('aria-selected', 'true');

    nav.params = new URLSearchParams('tab=investment&sub=timeline');
    rerender(<InvestmentTab />);
    expect(tabEl('Timeline')).toHaveAttribute('aria-selected', 'true');
  });

  it('setSub writes sub= and preserves doc / focus / reviewField', () => {
    nav.params = new URLSearchParams('tab=investment&doc=doc-9&focus=equity&reviewField=noi_usd');
    render(<InvestmentTab />);
    fireEvent.click(tabEl('Sources & Uses'));

    expect(nav.replace).toHaveBeenCalledTimes(1);
    const [url, opts] = nav.replace.mock.calls[0] as [string, { scroll: boolean }];
    expect(opts).toEqual({ scroll: false });
    const written = new URLSearchParams(url.split('?')[1]);
    expect(written.get('sub')).toBe('sources-and-uses');
    expect(written.get('doc')).toBe('doc-9');
    expect(written.get('focus')).toBe('equity');
    expect(written.get('reviewField')).toBe('noi_usd');
  });
});

// ── Sam, 2026-09-15: "base year / acquisition date ... not propagating" ──
// The close date is an engine input: `revenue.py::projection_start_year` reads
// it, and Financials → Projections renders the Base year from
// `revenue.projection_start_year` — an ENGINE OUTPUT. The save used to refetch
// the deal and the timeline only, so the Base year could never move until
// something else happened to re-run the model.
describe('InvestmentTab — saving the acquisition date re-runs the model', () => {
  it('schedules a run so the projection calendar can follow the new close date', async () => {
    vi.useFakeTimers();
    try {
      render(<InvestmentTab />);
      await vi.waitFor(() => expect(timelineSpy).toHaveBeenCalled());

      const cell = rowValueCell('Acquisition Date');
      fireEvent.click(cell.querySelector('span[style*="underline"]') ?? cell);
      const input = document.querySelector('input[type="date"]') as HTMLInputElement;
      fireEvent.change(input, { target: { value: '2028-03-31' } });
      fireEvent.change(screen.getByLabelText(/justification/i), {
        target: { value: 'Closing pushed to Q1 2028.' },
      });
      fireEvent.click(screen.getByLabelText('Save'));

      await vi.waitFor(() => expect(updateSpy).toHaveBeenCalled());
      const [, body] = updateSpy.mock.calls[0] as unknown as [
        string, { field_overrides: Record<string, unknown> },
      ];
      expect(body.field_overrides.acquisition_close_date).toEqual({
        value: '2028-03-31',
        note: 'Closing pushed to Q1 2028.',
      });

      // The engine run is debounced, exactly as the other assumption saves are.
      expect(engineRunSpy).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(1300);
      expect(engineRunSpy).toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });
});

// ─────────────────────────────────────────────────────────────────────────
// E-022 (FON-44) — Hold Period is the analyst's input, not the engine's echo
//
// A tester saved 5, Debt failed, Returns was skipped, and the row kept
// showing the last good run's `returns.hold_years`. The audit log proved the
// override had been saved; the screen said otherwise. The saved override
// wins; the engine value is the fallback; neither → a dash, never a default.
// ─────────────────────────────────────────────────────────────────────────

describe('InvestmentTab — Hold Period reads the saved override first (E-022 / FON-44)', () => {
  type ReturnsRow = { status: string; outputs: Record<string, unknown> | null };
  const engines = (OUTPUTS as unknown as { engines: Record<string, ReturnsRow | undefined> }).engines;
  const originalReturns = engines.returns as ReturnsRow;
  const withReturns = (patch: Partial<ReturnsRow>) => {
    engines.returns = { ...originalReturns, ...patch };
  };
  const SAVED_FIVE = { hold_years: { value: 5, note: 'IC asked for the five-year case.' } };

  afterEach(() => {
    engines.returns = originalReturns;
  });

  it('shows the saved 5 — not the stale 7 — and says Returns did not run when it failed', () => {
    mockOverrides = SAVED_FIVE;
    withReturns({ status: 'failed', outputs: { ...originalReturns.outputs, hold_years: 7 } });
    render(<InvestmentTab />);
    const cell = rowValueCell('Hold Period');
    expect(cell.textContent).toContain('5 years');
    expect(cell.textContent).not.toContain('7 years');
    expect(screen.getByTestId('hold-years-note').textContent).toBe('saved · Returns not run');
  });

  it('…and when Returns was skipped with no output at all (Debt failed → Returns skipped)', () => {
    mockOverrides = SAVED_FIVE;
    withReturns({ status: 'skipped', outputs: null });
    render(<InvestmentTab />);
    expect(rowValueCell('Hold Period').textContent).toContain('5 years');
    expect(screen.getByTestId('hold-years-note').textContent).toBe('saved · Returns not run');
  });

  it('drops the note once Returns has completed with the override in place', () => {
    mockOverrides = SAVED_FIVE;
    render(<InvestmentTab />); // fixture Returns: status complete, hold_years 5
    expect(rowValueCell('Hold Period').textContent).toContain('5 years');
    expect(screen.queryByTestId('hold-years-note')).toBeNull();
  });

  it('reads the engine value with no override, and carries no note', () => {
    withReturns({ outputs: { ...originalReturns.outputs, hold_years: 7 } });
    render(<InvestmentTab />);
    expect(rowValueCell('Hold Period').textContent).toContain('7 years');
    expect(screen.queryByTestId('hold-years-note')).toBeNull();
  });

  it('renders a dash with neither an override nor a Returns output — never a default', () => {
    delete engines.returns;
    render(<InvestmentTab />);
    expect(rowValueCell('Hold Period').textContent).toBe('—');
    expect(screen.queryByTestId('hold-years-note')).toBeNull();
  });
});

// ── E-021 (FON-44) — "the renovation placeholder could be adjusted, but the
// basis for the initial amount was unclear." A "Basis · …" line under the
// Renovation Budget states, from RECORDED data only, where the amount came
// from; clicking it opens the lineage drawer on `assumption:renovation_budget`.
describe('InvestmentTab — Renovation Budget states its basis (E-021 / FON-44)', () => {
  const basis = () => screen.getByTestId('renovation-basis');

  it('seed: reads the flat seed per key over THIS deal’s key count — engine use line ÷ deal-row keys, nothing invented', () => {
    mockSources = { renovation_budget: 'seed' };
    render(<InvestmentTab />);
    // $4.62M Renovation use line (capital engine) ÷ 132 keys (deal row).
    expect(basis().textContent).toContain('Basis · Per-key assumption · $35,000 / key × 132 keys (seed)');
    expect(basis().getAttribute('data-basis-kind')).toBe('seed');
  });

  it('OM: names the extracted field and page off the recorded source row — even though the worker leaves the label at "seed"', () => {
    mockSources = { renovation_budget: 'seed' };
    mockFields = { renovation_budget: { field: 'broker_proforma.renovation_budget_usd', page: 14, doc_type: 'OM', filename: 'OM.pdf' } };
    render(<InvestmentTab />);
    expect(basis().textContent).toContain('Basis · OM · broker_proforma.renovation_budget_usd p.14');
    expect(basis().getAttribute('data-basis-kind')).toBe('document');
  });

  it('CapEx document: a non-OM source document is named as such', () => {
    mockSources = { renovation_budget: 'seed' };
    mockFields = { renovation_budget: { field: 'capex.renovation_budget_usd', page: 3, doc_type: 'CAPEX', filename: 'PIP.pdf' } };
    render(<InvestmentTab />);
    expect(basis().textContent).toContain('Basis · CapEx document · capex.renovation_budget_usd p.3');
  });

  it('override: shows the analyst’s own note off the deal row’s {value, note} envelope', () => {
    mockOverrides = { renovation_budget: { value: 5_000_000, note: 'GC bid 2026-09' } };
    mockSources = { renovation_budget: 'analyst_override' };
    render(<InvestmentTab />);
    expect(basis().textContent).toContain('Basis · Your override (GC bid 2026-09)');
    expect(basis().getAttribute('data-basis-kind')).toBe('override');
  });

  it('nothing recorded: says so rather than guessing', () => {
    render(<InvestmentTab />);
    expect(basis().textContent).toContain('Basis · basis not recorded');
    expect(basis().getAttribute('data-basis-kind')).toBe('unrecorded');
  });

  it('appends the contingency % when the run carried one', () => {
    const capital = (OUTPUTS as unknown as {
      engines: { capital: { outputs: Record<string, unknown> } };
    }).engines.capital.outputs;
    capital.renovation_contingency_pct = 0.1;
    try {
      mockSources = { renovation_budget: 'seed' };
      render(<InvestmentTab />);
      expect(basis().textContent).toContain('· contingency 10.0%');
    } finally {
      delete capital.renovation_contingency_pct;
    }
  });

  it('clicking the basis opens the existing lineage drawer on assumption:renovation_budget', () => {
    mockSources = { renovation_budget: 'seed' };
    const onOpen = vi.fn();
    window.addEventListener('fondok:lineage-open', onOpen);
    try {
      render(<InvestmentTab />);
      fireEvent.click(basis());
      expect(onOpen).toHaveBeenCalledTimes(1);
      const detail = (onOpen.mock.calls[0][0] as CustomEvent<{ dealId: string; rootId: string[]; title: string }>).detail;
      expect(detail.dealId).toBe('deal-uuid-1');
      expect(detail.rootId).toContain('assumption:renovation_budget');
      expect(detail.title).toBe('Renovation Budget');
    } finally {
      window.removeEventListener('fondok:lineage-open', onOpen);
    }
  });

  it('keeps the manual adjustment working — the budget row still shows the engine amount as an editable assumption', () => {
    mockSources = { renovation_budget: 'seed' };
    render(<InvestmentTab />);
    expect(rowValueCell('Renovation Budget').textContent).toContain('$4,620,000');
    expect(rowDot('Renovation Budget').getAttribute('aria-label')).toBe('Assumption');
  });
});

// ─────────────────────────────────────────────────────────────────────────
// FON-44 (R-059) — Exit NOI basis: forward 12-month (default) | stabilized.
// A basis choice, not a number → saved with no justification note, through
// the same PATCH + debounced run-all as every other exit assumption. The NOI
// row's label is the engine's `exit_noi_period_label` when the run has one.
// ─────────────────────────────────────────────────────────────────────────
describe('InvestmentTab — Exit NOI basis (FON-44 / R-059)', () => {
  type ReturnsRow = { status: string; outputs: Record<string, unknown> | null };
  const engines = (OUTPUTS as unknown as { engines: Record<string, ReturnsRow | undefined> }).engines;
  const originalReturns = engines.returns as ReturnsRow;
  const withReturnsOutputs = (patch: Record<string, unknown>) => {
    engines.returns = { ...originalReturns, outputs: { ...originalReturns.outputs, ...patch } };
  };
  afterEach(() => {
    engines.returns = originalReturns;
    updateSpy.mockImplementation(async () => ({ id: 'deal-uuid-1' }));
  });

  const select = () => screen.getByTestId('exit-noi-basis') as HTMLSelectElement;

  it('defaults to Forward 12-month and offers Stabilized NOI and Sale-year NOI', () => {
    render(<InvestmentTab />);
    expect(select().value).toBe('forward_12m');
    const labels = Array.from(select().options).map((o) => o.textContent);
    expect(labels).toEqual(['Forward 12-month (default)', 'Stabilized NOI', 'Sale-year NOI (not grown)']);
  });

  // FON-118 / FON-44 §3.1 — the third basis round-trips like the other two.
  it('saves exit_noi_basis = sale_year with NO note and reads it back from the override and the run', async () => {
    render(<InvestmentTab />);
    fireEvent.change(select(), { target: { value: 'sale_year' } });
    expect(select().value).toBe('sale_year');
    await vi.waitFor(() => expect(updateSpy).toHaveBeenCalledTimes(1));
    const [, body] = updateSpy.mock.calls[0] as unknown as [string, { field_overrides: Record<string, unknown> }];
    expect(body.field_overrides.exit_noi_basis).toBe('sale_year');
    cleanup();

    mockOverrides = { exit_noi_basis: 'sale_year' };
    render(<InvestmentTab />);
    expect(select().value).toBe('sale_year');
    cleanup();
    mockOverrides = {};

    withReturnsOutputs({ exit_noi_basis: 'sale_year', exit_noi_period_label: 'Sale-year NOI (Year 5)' });
    render(<InvestmentTab />);
    expect(select().value).toBe('sale_year');
    expect(screen.getByText('Exit NOI (Sale-year NOI (Year 5))')).toBeInTheDocument();
  });

  it('saves exit_noi_basis with NO note, shows it at once, and debounces the run-all', async () => {
    vi.useFakeTimers();
    try {
      render(<InvestmentTab />);
      fireEvent.change(select(), { target: { value: 'stabilized' } });
      // Optimistic — the pick shows before the refetch lands.
      expect(select().value).toBe('stabilized');

      await vi.waitFor(() => expect(updateSpy).toHaveBeenCalledTimes(1));
      const [id, body] = updateSpy.mock.calls[0] as unknown as [
        string, { field_overrides: Record<string, unknown> },
      ];
      expect(id).toBe('deal-uuid-1');
      // Note-exempt → the bare scalar, never a software-authored note.
      expect(body.field_overrides.exit_noi_basis).toBe('stabilized');

      expect(engineRunSpy).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(1300);
      expect(engineRunSpy).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it('a failed save drops the optimistic pick', async () => {
    updateSpy.mockImplementation(async () => { throw new Error('boom'); });
    render(<InvestmentTab />);
    fireEvent.change(select(), { target: { value: 'stabilized' } });
    await waitFor(() => expect(updateSpy).toHaveBeenCalled());
    await waitFor(() => expect(select().value).toBe('forward_12m'));
    expect(engineRunSpy).not.toHaveBeenCalled();
  });

  it('reads the saved override, then the engine echo', () => {
    mockOverrides = { exit_noi_basis: 'stabilized' };
    render(<InvestmentTab />);
    expect(select().value).toBe('stabilized');
    cleanup();
    mockOverrides = {};
    withReturnsOutputs({ exit_noi_basis: 'stabilized' });
    render(<InvestmentTab />);
    expect(select().value).toBe('stabilized');
  });

  it('labels the NOI row with the engine period label', () => {
    withReturnsOutputs({ exit_noi_basis: 'stabilized', exit_noi_period_label: 'stabilized, Year 3 grown to Year 6' });
    render(<InvestmentTab />);
    expect(screen.getByText('Exit NOI (stabilized, Year 3 grown to Year 6)')).toBeInTheDocument();
    expect(screen.queryByText('Forward 12-Month NOI')).toBeNull();
    expect(rowValueCell('Exit NOI (stabilized, Year 3 grown to Year 6)').textContent).toContain('$3,640,000');
  });

  it('falls back to today’s wording on a run without the label', () => {
    render(<InvestmentTab />);
    expect(screen.getByText('Forward 12-Month NOI')).toBeInTheDocument();
    expect(rowValueCell('Forward 12-Month NOI').textContent).toContain('$3,640,000');
  });

  it('says so when an Exit NOI override is in effect', () => {
    withReturnsOutputs({ exit_noi_basis: 'override', exit_noi_period_label: 'analyst override' });
    render(<InvestmentTab />);
    expect(screen.getByText(/Exit NOI override is in effect/)).toBeInTheDocument();
    expect(select().value).toBe('forward_12m');
  });

  // FON-98 (2026-10-17) — with the Stabilized NOI basis in effect, the basis
  // row names the stabilized year WITH its anchor (the Overview's Stabilization
  // Year text) and the Sam #7 exception note when the fallback applies.
  describe('stabilized basis names the stabilization anchor', () => {
    type ExpenseRow = { outputs: Record<string, unknown> };
    const originalExpense = engines.expense as unknown as ExpenseRow;
    const withStabilization = (block: Record<string, unknown>) => {
      (engines as Record<string, unknown>).expense = {
        ...originalExpense,
        outputs: { ...originalExpense.outputs, stabilization: block },
      };
    };
    afterEach(() => { (engines as Record<string, unknown>).expense = originalExpense; });
    const CLOSE = {
      stabilized_year_index: 2, stabilized_year: 3, source: 'default_year_3', anchor: 'acquisition_close',
      default_year: 3, clamped: false, reopening_date: null, anchor_fallback_reason: null,
    };

    it('close anchor → "Year 3 after close (default)"', () => {
      withReturnsOutputs({ exit_noi_basis: 'stabilized', exit_noi_period_label: 'Stabilized NOI (Year 3, grown to Year 5)' });
      withStabilization(CLOSE);
      render(<InvestmentTab />);
      expect(screen.getByText('Stabilized year: Year 3 after close (default).')).toBeInTheDocument();
    });

    it('reopening anchor → names the year, the rule and the date', () => {
      withReturnsOutputs({ exit_noi_basis: 'stabilized', exit_noi_period_label: 'Stabilized NOI (Year 6, the exit year)' });
      withStabilization({
        ...CLOSE, stabilized_year_index: 5, stabilized_year: 6,
        source: 'default_year_3_reopening', anchor: 'reopening', reopening_date: '2027-03-15',
      });
      render(<InvestmentTab />);
      expect(screen.getByText('Stabilized year: Year 6 — Year 3 after reopening (Mar 2027) (default).')).toBeInTheDocument();
    });

    it('Sam #7 fallback → close caption plus the exception note', () => {
      withReturnsOutputs({ exit_noi_basis: 'stabilized', exit_noi_period_label: 'Stabilized NOI (Year 3, grown to Year 5)' });
      withStabilization({ ...CLOSE, reopening_date: '2019-06-01', anchor_fallback_reason: 'reopening_before_projection' });
      render(<InvestmentTab />);
      expect(screen.getByText(
        'Stabilized year: Year 3 after close (default). Exception: Year 3 after the reopening date (Jun 2019) falls before the first projected year, so stabilization is measured from the acquisition close instead.',
      )).toBeInTheDocument();
    });

    it('forward-12 basis carries no stabilization caption', () => {
      withStabilization(CLOSE);
      render(<InvestmentTab />);
      expect(screen.queryByText(/Stabilized year:/)).toBeNull();
    });
  });
});

// R-062 / R-069 — the tab is labelled CAPEX and debt lives on Financing; the
// cross-tab copy names the new labels while the ?tab= ids stay the same.
describe('InvestmentTab — cross-tab copy names CAPEX / Financing (R-062, R-069)', () => {
  it('Deal Summary points debt configuration at the Financing tab (?tab=debt unchanged)', () => {
    render(<InvestmentTab />);
    expect(screen.getByText('Debt configuration lives on the Financing tab.')).toBeInTheDocument();
    const link = screen.getByRole('link', { name: 'Open Financing tab →' });
    expect(link.getAttribute('href')).toBe('?tab=debt');
    expect(screen.queryByText(/Open Debt tab/)).toBeNull();
  });
});

describe('InvestmentTab — E-020 Entry Cap Rate comps range hint', () => {
  it('shows the range, median and deal count from comps that disclose a cap rate', async () => {
    compsRange = { low_pct: 6.8, high_pct: 8.1, median_pct: 7.5, n: 3 };
    render(<InvestmentTab />);
    // The hint shares the Entry Cap note with the basis line (on this fixture the projected sub, nit 4), so match the substring.
    expect(await screen.findByText('Comps range: 6.8%–8.1% (median 7.5%, 3 deals)', { exact: false })).toBeInTheDocument();
  });

  it('says so when fewer than two comps carry a cap rate', async () => {
    compsRange = null;
    render(<InvestmentTab />);
    expect(await screen.findByText('Comps range: no comparable cap rates extracted', { exact: false })).toBeInTheDocument();
  });
});

describe('compCapRangeHint', () => {
  it('renders nothing until loaded, says why when there is no range', () => {
    expect(compCapRangeHint(undefined)).toBeUndefined();
    expect(compCapRangeHint(null)).toBe('Comps range: no comparable cap rates extracted');
    expect(compCapRangeHint({ low_pct: 6, high_pct: 7, median_pct: 6.5, n: 2 })).toBe('Comps range: 6.0%–7.0% (median 6.5%, 2 deals)');
  });
});

describe('InvestmentTab — FON-101 renovation budget sources (OM vs PIP / CapEx documents)', () => {
  it('badges the Renovation Budget row and the KPI tile with the PIP document source when the worker says so', () => {
    mockSources = { renovation_budget: 'pip_document' };
    mockFields = {
      renovation_budget: { field: 'capex_plan.pip.total_usd', page: 4, doc_type: 'CAPEX', filename: 'Approved Capital Plan 2026.xlsx' },
    };
    render(<InvestmentTab />);
    const chip = screen.getByTestId('renovation-budget-source-chip');
    expect(chip).toHaveTextContent('PIP doc');
    // The basis line still names the document row the number was read off.
    expect(screen.getByTestId('renovation-basis')).toHaveTextContent('CapEx document · capex_plan.pip.total_usd p.4');
    // The KPI tile's sub-line names the source after the per-key figure.
    expect(screen.getByText(/\/ key · PIP \/ CapEx document$/)).toBeInTheDocument();
  });

  it('badges "OM" when the OM broker figure is the source, and shows no chip on the seed', () => {
    mockSources = { renovation_budget: 'om_broker' };
    render(<InvestmentTab />);
    expect(screen.getByTestId('renovation-budget-source-chip')).toHaveTextContent('OM');
    cleanup();
    mockSources = {};
    render(<InvestmentTab />);
    expect(screen.queryByTestId('renovation-budget-source-chip')).toBeNull();
  });

  it('mounts the sources disclosure live on the Initial Renovation / PIP section', () => {
    render(<InvestmentTab />);
    expect(screen.getByTestId('renovation-budget-sources-stub')).toBeInTheDocument();
    expect(sourcesProps?.dealId).toBe('deal-uuid-1');
    expect(sourcesProps?.live).toBe(true);
  });

  it('"Use this" writes renovation_budget as an analyst override WITH the prefilled note and re-runs the model', async () => {
    render(<InvestmentTab />);
    await act(async () => {
      await sourcesProps!.onUse(7_100_000, 'Selected Approved Capital Plan 2026.xlsx dated 2026-04-01 (Approved capital plan)');
    });
    await waitFor(() => expect(updateSpy).toHaveBeenCalled());
    const [, body] = updateSpy.mock.calls[0] as unknown as [string, { field_overrides: Record<string, unknown> }];
    expect(body.field_overrides.renovation_budget).toEqual({
      value: 7_100_000,
      note: 'Selected Approved Capital Plan 2026.xlsx dated 2026-04-01 (Approved capital plan)',
    });
    expect(refreshDealSpy).toHaveBeenCalled();
  });

  it('refuses a "Use this" without a justification — nothing is written', async () => {
    render(<InvestmentTab />);
    await act(async () => { await sourcesProps!.onUse(7_100_000, '   '); });
    await new Promise((r) => setTimeout(r, 0));
    expect(updateSpy).not.toHaveBeenCalled();
  });
});

// Sam, 2026-10-15 — Year-1 renovation impact comes ONLY from explicit
// assumptions. The two inputs live in the Initial Renovation / PIP section;
// with nothing set and no worker verdict they print "—", never a default.
describe('InvestmentTab — explicit Year-1 displacement inputs (no budget heuristic)', () => {
  const OCC = 'Y1 Rooms Offline (Occupancy Displacement)';
  const ADR = 'Y1 Rate (ADR) Displacement';

  it('renders both inputs as analyst assumptions showing a dash when nothing is known', async () => {
    render(<InvestmentTab />);
    await waitFor(() => expect(rowDot(OCC).getAttribute('aria-label')).toBe('Assumption'));
    expect(rowValueCell(OCC).textContent).toContain('—');
    expect(rowValueCell(ADR).textContent).toContain('—');
  });

  it('shows a saved override and saves an edit as {value, note}', async () => {
    mockOverrides = { y1_adr_displacement_pct: { value: 0.04, note: 'rate drag' } };
    render(<InvestmentTab />);
    await waitFor(() => expect(rowValueCell(ADR).textContent).toContain('4.0%'));

    fireEvent.click(rowValueCell(OCC).querySelector('span') as HTMLElement);
    const input = document.querySelector('input[type="number"]') as HTMLInputElement;
    fireEvent.change(input, { target: { value: '12' } });
    fireEvent.change(screen.getByLabelText('Override justification'), {
      target: { value: 'Brand PIP takes one wing offline for 6 months.' },
    });
    fireEvent.click(screen.getByLabelText('Save'));

    await waitFor(() => expect(updateSpy).toHaveBeenCalled());
    const [, body] = updateSpy.mock.calls[0] as unknown as [string, { field_overrides: Record<string, unknown> }];
    expect(body.field_overrides.y1_occupancy_displacement_pct).toEqual({
      value: 0.12,
      note: 'Brand PIP takes one wing offline for 6 months.',
    });
  });

  // `displacement_status` is fetched once per deal and is NOT refetched after a
  // save, and the loader seeds both keys to a number (0.0). With the loader
  // value first, a just-saved 10% showed as "0.0%" under an Analyst-override
  // badge until the page remounted. The persisted override must win.
  it('shows the persisted override over a stale loader value, and the loader value when nothing is overridden', async () => {
    const stale: DisplacementStatus = {
      active: false, state: 'off_no_assumption', source: 'pip_document',
      detail: 'No Year-1 renovation impact — set rooms offline / rate displacement assumptions to model one.',
      renovation_budget: 7_100_000, renovation_budget_per_key: 71_000,
      y1_occupancy_displacement_pct: 0, y1_adr_displacement_pct: 0.03,
    };
    mockOverrides = { y1_occupancy_displacement_pct: { value: 0.1, note: 'One wing offline' } };
    render(
      <DisplacementStatusContext.Provider value={stale}>
        <InvestmentTab />
      </DisplacementStatusContext.Provider>,
    );
    await waitFor(() => expect(rowValueCell(OCC).textContent).toContain('10.0%'));
    expect(rowValueCell(OCC).textContent).not.toMatch(/\b0\.0%/);
    // No override on ADR → the loader's own number is what shows.
    expect(rowValueCell(ADR).textContent).toContain('3.0%');
  });
});

describe('InvestmentTab — THE RULE on a refused cap (2026-11-28): the figure keeps its own label and note, the cap row leads with the refusal', () => {
  const engines = (OUTPUTS as unknown as { engines: Record<string, { outputs: Record<string, unknown> }> }).engines;
  const expense = engines.expense.outputs;
  const capital = engines.capital.outputs;
  const savedCapital = { ...capital };
  const hadRevenue = 'revenue' in engines;
  afterEach(() => {
    delete expense.run_rate_noi_at_entry;
    delete expense.run_rate_noi_basis;
    delete expense.t12_period_end;
    delete expense.t12_months_before_close;
    if (!hadRevenue) delete (engines as Record<string, unknown>).revenue;
    for (const k of Object.keys(capital)) delete capital[k];
    Object.assign(capital, savedCapital);
  });
  /** A closed-at-purchase hotel: the revenue engine reports the closed months. */
  const closeFor = (months: number) => {
    (engines as Record<string, unknown>).revenue = {
      deal_id: 'deal-uuid-1', engine: 'revenue', status: 'complete', summary: '', outputs: { closed_months: months },
      inputs: {}, error: null, runtime_ms: 1, started_at: null, completed_at: null, run_id: 'run-1',
    };
  };

  it('closed + dated T-12 + an unstamped entry NOI: the Entry NOI row carries the earlier-run note, the Entry Cap row the refusal (then yield on cost), never the basis', () => {
    closeFor(6);
    expense.run_rate_noi_at_entry = 3_400_000; // a run before the stamp
    expense.t12_period_end = '2025-03-31';
    expense.t12_months_before_close = 14;
    render(<InvestmentTab />);
    expect(rowValueCell(ENTRY_CAP_EARLIER_RUN_LABEL).textContent).toContain('n/a, T-12 ends Mar 2025, 14 months before close'); // rule (a): the label follows the figure's basis
    expect(screen.getAllByText(`${ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION} · See Yield on Cost on Returns`, { exact: false }).length).toBeGreaterThan(0);
    expect(screen.getAllByText(ENTRY_NOI_EARLIER_RUN_NOTE, { exact: false }).length).toBeGreaterThan(0); // rule (a): the figure's note stays
    expect(screen.queryAllByText(ENTRY_CAP_EARLIER_RUN_SUB, { exact: false })).toHaveLength(0); // rule (b): the refusal outranks the fallback sub
    expect(screen.queryAllByText(ENTRY_NOI_BASIS, { exact: false })).toHaveLength(0);
    expect(screen.queryAllByText(ON_UNDISPLACED_YEAR_ONE, { exact: false })).toHaveLength(0);
  });

  it('closed + no purchase price + a stamped entry NOI: the cap is refused for the price (its own reason, never "not yet open"); the figure keeps its basis', () => {
    closeFor(6);
    delete capital.purchase_price;
    delete capital.price_per_key;
    expense.run_rate_noi_at_entry = 3_400_000;
    expense.run_rate_noi_basis = ENTRY_NOI_BASIS_STAMP;
    render(<InvestmentTab />);
    expect(rowValueCell(ENTRY_CAP_LABEL).textContent).toContain(NO_PRICE_NA);
    expect(screen.queryAllByText(NOT_YET_OPEN, { exact: false })).toHaveLength(0);
    // Review pass 18: no yield-on-cost pointer for the no-price refusal (yield on cost needs the price too).
    expect(screen.getAllByText(ENTRY_CAP_NO_PRICE_DEFINITION, { exact: false }).length).toBeGreaterThan(0);
    expect(screen.queryByText(`${ENTRY_CAP_NO_PRICE_DEFINITION} · See Yield on Cost on Returns`, { exact: false })).toBeNull();
    expect(screen.getAllByText(ENTRY_NOI_BASIS, { exact: false }).length).toBeGreaterThan(0); // rule (a)
  });
});
