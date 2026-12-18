/**
 * Overview tab — canonical v3 rebuild (design/canonical/Overview Tab v3.dc.html).
 *
 * Contracts locked here:
 *
 *  1. ENGINE-SOURCED RENDER — the 5 deal-type-aware KPI tiles, the Sources &
 *     Uses columns, and the milestone timeline all resolve from a single mocked
 *     worker engine-outputs envelope (the real `getEngineField` runs). No
 *     prototype placeholders.
 *
 *  2. DEAL-TYPE-AWARE SECTIONS — an `acquisition · value-add` deal renders the
 *     Property / Entry Valuation / Renovation / Capitalization / Stabilization /
 *     Exit set; flipping `deal_type` to `development` swaps to the Land / Site,
 *     Development Budget, Construction Financing and Development Timeline set.
 *
 *  3. WHERE THIS CAME FROM — clicking a provenance-bearing row (Purchase Price)
 *     opens the shared `WhereThisCameFrom` popover with the calculation formula.
 *
 *  5. FON-68 RETURN TARGETS — Target Levered IRR / Target MOIC are analyst
 *     inputs on the Investment Profile (`api.deals.update({ target_irr })` /
 *     `{ target_moic }`, no model re-run). Unset renders "—" + an explicit
 *     "Use profile midpoint (15%)" action — the profile band is never applied
 *     implicitly. The Return benchmark strip compares the calculated levered
 *     IRR to the deal's target: Below / Within / Above target.
 *
 *  4. FON-59 PROJECT NAME vs PROPERTY NAME — Project Name (deals.name) renders
 *     directly above Property Name; Property Name never falls back to the
 *     deal name; Override writes `field_overrides['property_overview.name'] =
 *     { value, note }`, flips the row to the assumption state, the popover
 *     cites the original + Restore deletes the key; Rename writes
 *     `api.deals.update({ name })` and never touches property_overview.name.
 *
 *  6. FON-59 TESTER ROUND (Eshan / Rani) — R-052 Unlevered IRR tile beside
 *     Levered IRR (every KPI set, '—' when absent); R-053 KPI tiles share one
 *     baseline (fixed label slot + pinned value metrics); R-054 Property Type
 *     from the market overview's `property_type`, Floors a reasoned dash;
 *     R-055 no Management / Franchise Fee rows in the Property summary;
 *     R-056 Sources & Uses directly under Property (Sources left, Uses right);
 *     R-058 Exit NOI on the Exit section (`terminal_noi_usd` ?? `terminal_noi`).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, fireEvent, cleanup, waitFor, within } from '@testing-library/react';
import React from 'react';
import type { EngineOutputsResponse, TimelineResponse } from '@/lib/api';

const nav = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn(), params: new URLSearchParams('tab=overview') }));
vi.mock('next/navigation', () => ({
  useParams: () => ({ id: 'deal-uuid-1' }),
  useRouter: () => ({ push: nav.push, replace: nav.replace }),
  // R-061 — the Returns section (now on Overview) reads `?sub=`.
  useSearchParams: () => nav.params,
  usePathname: () => '/projects/deal-uuid-1',
}));

// The worker outputs under test — the whole tab reads from these.
const OUTPUTS = {
  deal_id: 'deal-uuid-1',
  engines: {
    capital: {
      deal_id: 'deal-uuid-1', engine: 'capital', status: 'complete', summary: '',
      outputs: {
        purchase_price: 34_000_000,
        price_per_key: 257_576,
        entry_cap_rate: 0.075,
        total_capital_usd: 43_000_000,
        total_capital_per_key: 325_758,
        equity_amount: 17_000_000,
        debt_amount: 26_000_000,
        senior_loan_fee_usd: 354_900,
        uses: [
          { label: 'Purchase Price', amount: 34_000_000, pct: 0.79 },
          { label: 'Closing Costs', amount: 680_000, pct: 0.016 },
          { label: 'Renovation Budget', amount: 4_620_000, pct: 0.107 },
          { label: 'Senior Loan Origination Fee', amount: 354_900, pct: 0.008 },
          { label: 'Total Uses', amount: 43_000_000, pct: 1, is_total: true },
        ],
        sources: [
          { label: 'Senior Loan', amount: 26_000_000, pct: 0.6 },
          { label: 'Equity', amount: 17_000_000, pct: 0.4 },
          { label: 'Total Sources', amount: 43_000_000, pct: 1, is_total: true },
        ],
      },
      inputs: {}, error: null, runtime_ms: 10, started_at: null, completed_at: null, run_id: 'run-1',
    },
    returns: {
      deal_id: 'deal-uuid-1', engine: 'returns', status: 'complete', summary: '',
      outputs: {
        gross_sale_price: 52_000_000,
        exit_cap_rate: 0.07,
        terminal_noi: 3_640_000,
        selling_costs: 520_000,
        hold_years: 5,
        levered_irr: 0.198,
        unlevered_irr: 0.142,
      },
      inputs: {}, error: null, runtime_ms: 9, started_at: null, completed_at: null, run_id: 'run-1',
    },
    debt: {
      deal_id: 'deal-uuid-1', engine: 'debt', status: 'complete', summary: '',
      outputs: { loan_amount: 26_000_000, interest_rate: 0.0725 },
      inputs: {}, error: null, runtime_ms: 4, started_at: null, completed_at: null, run_id: 'run-1',
    },
    expense: {
      deal_id: 'deal-uuid-1', engine: 'expense', status: 'complete', summary: '',
      outputs: { years: [{ year: 1, noi: 2_550_000, noi_institutional: 3_100_000 }] },
      inputs: {}, error: null, runtime_ms: 5, started_at: null, completed_at: null, run_id: 'run-1',
    },
  },
} as unknown as EngineOutputsResponse;

const TIMELINE = {
  deal_id: 'deal-uuid-1',
  close_date: '2027-03-31',
  exit_date: '2032-03-31',
  stabilization_date: '2029-06-30',
  events: [
    { event: 'Hotel Purchase', start: '2027-03-31', duration_months: 0, finish: '2027-03-31', basis: 'derived' },
    { event: 'Renovation', start: '2027-06-30', duration_months: 12, finish: '2028-06-30', basis: 'assumption' },
    { event: 'Stabilized (FTM NOI, Value)', start: '2029-06-30', duration_months: 0, finish: '2029-06-30', basis: 'derived' },
    { event: 'Disposition', start: '2032-03-31', duration_months: 0, finish: '2032-03-31', basis: 'derived' },
  ],
} as unknown as TimelineResponse;

// Mutable engine outputs so a test can add / drop one returns field.
const outputsRef: { value: EngineOutputsResponse } = { value: OUTPUTS };

/** OUTPUTS with the returns engine's outputs patched (`undefined` drops a key). */
function withReturns(patch: Record<string, number | undefined>): EngineOutputsResponse {
  const base = OUTPUTS as unknown as { engines: { returns: { outputs: Record<string, unknown> } } };
  const outputs: Record<string, unknown> = { ...base.engines.returns.outputs };
  for (const [k, v] of Object.entries(patch)) {
    if (v === undefined) delete outputs[k];
    else outputs[k] = v;
  }
  return {
    ...(OUTPUTS as unknown as Record<string, unknown>),
    engines: { ...base.engines, returns: { ...base.engines.returns, outputs } },
  } as unknown as EngineOutputsResponse;
}

// Mutable deal so tests can flip the deal type between renders.
const mockDealRef: { deal: Record<string, unknown> } = {
  deal: {
    id: 'deal-uuid-1', keys: 132, deal_type: 'acquisition', return_profile: 'value-add',
    positioning: 'default', brand: 'Kimpton Hotels & Restaurants', field_overrides: {},
  },
};

// Keep the REAL getEngineField; only swap the hook to serve our fixture.
vi.mock('@/lib/hooks/useEngineOutputs', async () => {
  const actual = await vi.importActual<typeof import('@/lib/hooks/useEngineOutputs')>(
    '@/lib/hooks/useEngineOutputs',
  );
  return {
    ...actual,
    useEngineOutputs: () => ({
      outputs: outputsRef.value, previous: null, loading: false, lastRunAt: null, refresh: vi.fn(async () => {}),
    }),
  };
});

vi.mock('@/lib/hooks/useDeal', () => ({
  useDeal: () => ({
    deal: mockDealRef.deal, status: null, loading: false, error: null, workerConfigured: true, refresh: vi.fn(),
  }),
}));

const engineRunSpy = vi.fn(async () => {});
vi.mock('@/lib/hooks/useEngineRun', () => ({
  useEngineRun: () => ({ run: engineRunSpy, running: false, error: null }),
}));

// api surface — serve the timeline + a configurable market overview; spy the PATCH.
const updateSpy = vi.fn(async () => ({ id: 'deal-uuid-1' }));
const timelineSpy = vi.fn(async () => TIMELINE);
const overviewRef: { value: Record<string, unknown> } = { value: {} };
// R-051 — the asking-vs-bid payload; `null` = the call never resolves (the
// Bidding set stays in its pending state, the Asking set is the canonical run).
const askBidRef: { value: unknown } = { value: null };
const askBidSpy = vi.fn(() => (askBidRef.value ? Promise.resolve(askBidRef.value) : new Promise(() => {})));
vi.mock('@/lib/api', async () => {
  const actual = await vi.importActual<typeof import('@/lib/api')>('@/lib/api');
  return {
    ...actual,
    isWorkerConnected: () => true,
    api: {
      ...actual.api,
      deals: { ...actual.api.deals, update: (...a: unknown[]) => updateSpy(...(a as [])) },
      engines: { ...actual.api.engines, timeline: (...a: unknown[]) => timelineSpy(...(a as [])) },
      market: { ...actual.api.market, overview: async () => overviewRef.value },
      // Sam #6 — STR's market list is not loaded (the state until STR's file arrives).
      reference: { strMarkets: async () => [] },
      analysis: {
        ...actual.api.analysis,
        pricing: { ...actual.api.analysis.pricing, askingVsBid: () => askBidSpy() },
      },
    },
  };
});

vi.mock('@/components/ui/Toast', () => ({ useToast: () => ({ toast: vi.fn() }) }));

// Phase 4.4 — the deal's refusal codes ride the assumption_sources payload
// (`reasons[key]`, a bare ReasonCode) beside the source tags. EMPTY unless a
// test sets one, which is exactly what a provider-free render resolved to
// before, so every pre-existing expectation below is untouched.
let mockReasons: Record<string, string> = {};
vi.mock('@/lib/hooks/useDealProvenance', () => ({
  useSource: (key: string | undefined) =>
    key && mockReasons[key] ? { source: '', value: null, reason: mockReasons[key] } : null,
}));

import { ENTRY_CAP_BARE_LABEL, ENTRY_CAP_EARLIER_RUN_LABEL, ENTRY_CAP_EARLIER_RUN_SUB, ENTRY_CAP_LABEL, ENTRY_CAP_NO_PRICE_DEFINITION, ENTRY_CAP_NOT_YET_OPEN_DEFINITION, ENTRY_CAP_PROJECTED_LABEL, ENTRY_CAP_PROJECTED_SUB, ENTRY_CAP_SUB, ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION, ENTRY_NOI_BASIS, ENTRY_NOI_BASIS_STAMP, ENTRY_NOI_EARLIER_RUN_LABEL, ENTRY_NOI_EARLIER_RUN_NOTE, ENTRY_NOI_PROJECTED_LABEL, ENTRY_NOI_PROJECTED_NOTE, IN_PLACE_CAP_LABEL, IN_PLACE_CAP_SUB, NOT_YET_OPEN, NO_PRICE_NA, ON_EARLIER_RUN, ON_UNDISPLACED_YEAR_ONE, closedAtEntry, entryCapSub, entryNoiInputLabel, entryNoiNote, inPlaceCap, t12OutOfDate } from '@/lib/purchasePrice';
import OverviewTab, { EXIT_NOI_LABEL, exitNoiLabel, FUTURE_PL_REVENUE_LABEL, FUTURE_PL_LINK_LABEL, TARGET_LIRR_LABEL, TARGET_YOC_LABEL, TARGET_YOC_KEY, TRAILING_12_BASIS_LABEL, TRAILING_12_NO_STR_SOURCE, trailing12HalfStatedNote, trailing12ShortHistoryLabel } from '@/components/project/OverviewTab';
import { REASONS } from '@/lib/ontology/reasons.generated';
import { NOI_BEFORE_RESERVE_DEFINITION } from '@/lib/engines/noi';
import { calDealYears, calExitYear } from './fixtures/dealYears';

beforeEach(() => {
  cleanup();
  updateSpy.mockClear();
  timelineSpy.mockClear();
  engineRunSpy.mockClear();
  nav.push.mockClear();
  nav.replace.mockClear();
  mockReasons = {};
  overviewRef.value = {};
  askBidRef.value = null;
  askBidSpy.mockClear();
  nav.params = new URLSearchParams('tab=overview');
  outputsRef.value = OUTPUTS;
  mockDealRef.deal = {
    id: 'deal-uuid-1', keys: 132, deal_type: 'acquisition', return_profile: 'value-add',
    positioning: 'default', brand: 'Kimpton Hotels & Restaurants', field_overrides: {},
  };
});

// ─── FON-59 helpers ──────────────────────────────────────────────────────
const EXTRACTED = "Kimpton Angler's South Beach";
const OVERRIDE_KEY = 'property_overview.name';
const OVERVIEW_EXTRACTED = {
  property_name: EXTRACTED,
  property_name_source: 'document',
  property_name_original: { value: EXTRACTED, doc_name: 'Anglers OM.pdf', page: 1 },
};

/** The Overview row element for a General-Information label (label span → left span → row div).
 *  Scoped outside the popover, whose header repeats the label text. */
function rowFor(label: string): HTMLElement {
  // QA round 6 (F42): the entry cap ROW now carries the same label as the KPI
  // tile above it (`entryCapLabel`), so a row lookup skips the tiles as well
  // as any open popover.
  const span = screen.getAllByText(label).find((el) => !el.closest('[role="dialog"]') && !el.closest('[data-testid^="overview-kpis"]'));
  if (!span) throw new Error(`no Overview row labelled ${label}`);
  return span.parentElement!.parentElement!;
}
/** The value cell text of a row (the right-hand span's last child). */
function rowValue(label: string): string {
  const right = rowFor(label).lastElementChild as HTMLElement;
  return (right.lastElementChild as HTMLElement).textContent ?? '';
}
/** The provenance popover's accessible name for a row label (labels carry parentheses). */
function whereFrom(label: string): RegExp {
  return new RegExp(`Where ${label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')} came from`, 'i');
}
/** The provenance dot's accessible label on a row (null when no dot). */
function rowDotLabel(label: string): string | null {
  const dot = (rowFor(label).lastElementChild as HTMLElement).querySelector('[aria-label]');
  return dot?.getAttribute('aria-label') ?? null;
}

describe('OverviewTab — engine-sourced KPI tiles (value-add)', () => {
  it('renders the 6 deal-type-aware KPI tiles from the mocked engine outputs', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);

    expect(screen.getByText('Total Capitalization')).toBeInTheDocument();
    expect(screen.getByText('Renovation')).toBeInTheDocument();
    // R-061 — the Returns section (now on Overview) also shows a Levered IRR
    // hero tile, so scope the KPI-label checks to the KPI strip.
    const kpiStrip = within(screen.getByTestId('overview-kpis'));
    expect(kpiStrip.getByText('Levered IRR')).toBeInTheDocument();
    expect(kpiStrip.getByText('Unlevered IRR')).toBeInTheDocument(); // R-052
    expect(screen.getByText('14.2%')).toBeInTheDocument();         // returns.unlevered_irr
    // KPI labels also appear elsewhere → assert at least one match.
    expect(screen.getAllByText('Purchase Price').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Stabilized NOI (after FF&E reserve)').length).toBeGreaterThan(0);

    // Values are the $M engine figures, not prototype placeholders.
    expect(screen.getByText('$34.00M')).toBeInTheDocument(); // purchase price
    expect(screen.getByText('$43.00M')).toBeInTheDocument(); // total capitalization
    expect(screen.getByText('$4.62M')).toBeInTheDocument();  // renovation
    // Stabilized NOI tile is an honest dash until a Stabilization Year exists (FON-59 #1);
    // the $3.64M reversion figure is no longer shown as stabilized.
    expect(screen.queryByText('$3.64M')).toBeNull();
    expect(screen.getByText('published after the next model run')).toBeInTheDocument();
    expect(screen.getAllByText('19.8%').length).toBeGreaterThan(0); // levered IRR (shown in >1 place)
  });
});

describe('OverviewTab — value-add section set + benchmark strip', () => {
  it('renders the acquisition/value-add sections, S&U columns and the return benchmark', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);

    for (const title of ['Property', 'Entry Valuation', 'Renovation / CapEx', 'Capitalization', 'Stabilization', 'Exit', 'Transaction Sources & Uses']) {
      expect(screen.getByText(title)).toBeInTheDocument();
    }
    // Development-only sections are absent for a value-add deal.
    expect(screen.queryByText('Development Budget')).not.toBeInTheDocument();
    expect(screen.queryByText('Construction Financing')).not.toBeInTheDocument();

    // Sources & Uses — the "equity is the plug" note + Amount / Key / % headers.
    expect(screen.getByText(/Equity is the calculated plug/i)).toBeInTheDocument();
    expect(screen.getAllByText('/ Key').length).toBe(2);

    // Return benchmark strip — FON-68: no target on the deal → "—" + "No target";
    // the value-add band (12-18%) is only offered as an explicit action.
    expect(screen.getByText('Return benchmark')).toBeInTheDocument();
    expect(screen.getByText('Target levered IRR')).toBeInTheDocument();
    expect(screen.getByText('No target')).toBeInTheDocument();
    expect(screen.getByText('Set Target LIRR above')).toBeInTheDocument();
    expect(screen.getByText('Benchmark only — it does not drive the model')).toBeInTheDocument();
    // FON-100 — Value Add is 11–17% (Eshan's bands); midpoint 14%.
    expect(screen.getByRole('button', { name: 'Use profile midpoint (14%)' })).toBeInTheDocument();
    expect(screen.queryByText('11-17%')).not.toBeInTheDocument();
    expect(updateSpy).not.toHaveBeenCalled();
  });
});

describe('OverviewTab — FON-68 return targets on the Investment Profile', () => {
  it('"Use profile midpoint" writes the band midpoint explicitly and never re-runs the model', async () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    fireEvent.click(screen.getByRole('button', { name: 'Use profile midpoint (14%)' }));
    await waitFor(() => expect(updateSpy).toHaveBeenCalledTimes(1));
    expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', { target_irr: 0.14 });
    expect(engineRunSpy).not.toHaveBeenCalled();
  });

  it('offers the band floor for an open-ended profile (opportunistic → 18%+)', () => {
    mockDealRef.deal = { ...mockDealRef.deal, return_profile: 'opportunistic' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.getByRole('button', { name: 'Use profile floor (18%)' })).toBeInTheDocument();
  });

  it('editing Target Levered IRR / Target MOIC writes target_irr / target_moic (no re-run)', async () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    const irr = screen.getByRole('spinbutton', { name: 'Target LIRR (levered IRR) value' });
    expect(irr).toHaveValue(null); // unset → "—" placeholder, no invented number
    fireEvent.change(irr, { target: { value: '16' } });
    fireEvent.blur(irr);
    await waitFor(() => expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', { target_irr: 0.16 }));

    const moic = screen.getByRole('spinbutton', { name: 'Target MOIC value' });
    expect(moic).toHaveValue(null);
    fireEvent.change(moic, { target: { value: '1.8' } });
    fireEvent.keyDown(moic, { key: 'Enter' });
    fireEvent.blur(moic);
    await waitFor(() => expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', { target_moic: 1.8 }));
    expect(engineRunSpy).not.toHaveBeenCalled();
    expect(JSON.stringify(updateSpy.mock.calls)).not.toContain('field_overrides');
  });

  it('shows the set targets and clears one back to null', async () => {
    mockDealRef.deal = { ...mockDealRef.deal, target_irr: 0.15, target_moic: 1.8 };
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.getByRole('spinbutton', { name: 'Target LIRR (levered IRR) value' })).toHaveValue(15);
    expect(screen.getByRole('spinbutton', { name: 'Target MOIC value' })).toHaveValue(1.8);
    // The midpoint action disappears once a target is set.
    expect(screen.queryByRole('button', { name: /Use profile/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Clear Target MOIC' }));
    await waitFor(() => expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', { target_moic: null }));
  });

  it('benchmark strip classifies the calculated levered IRR against the deal target', () => {
    // Calculated 19.8% (mocked returns run). Target 15% → more than 200bp over → Above.
    mockDealRef.deal = { ...mockDealRef.deal, target_irr: 0.15 };
    const { rerender } = render(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.getByText('15.0%')).toBeInTheDocument();
    expect(screen.getByText('Above target')).toBeInTheDocument();
    expect(screen.queryByText('No target')).not.toBeInTheDocument();
    expect(screen.queryByText('Set Target LIRR above')).not.toBeInTheDocument();

    // Target 19% → within 200bp → Within.
    mockDealRef.deal = { ...mockDealRef.deal, target_irr: 0.19 };
    rerender(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.getByText('Within target')).toBeInTheDocument();

    // Target 21% → calculated falls short → Below.
    mockDealRef.deal = { ...mockDealRef.deal, target_irr: 0.21 };
    rerender(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.getByText('Below target')).toBeInTheDocument();
  });
});

describe('OverviewTab — milestone timeline (GET /engines/timeline)', () => {
  it('fetches and renders the transaction timeline rail', async () => {
    render(<OverviewTab projectId="deal-uuid-1" />);

    await waitFor(() => expect(timelineSpy).toHaveBeenCalled());

    expect(await screen.findByText('Transaction Timeline')).toBeInTheDocument();
    // A milestone from the endpoint + its "N-year hold" caption.
    expect(screen.getByText('Hotel Purchase')).toBeInTheDocument();
    // R-061 — the Returns section's IRR tile also says "…over the 5-year hold".
    expect(within(screen.getByTestId('overview-section-transaction-timeline')).getByText(/5-year hold/)).toBeInTheDocument();
  });
});

describe('OverviewTab — "Where this came from" popover', () => {
  it('opens the anchored provenance popover on the Purchase Price input row', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);

    // The Entry Valuation "Purchase Price" row shows the full-dollar value.
    // It also appears in the Transaction Sources & Uses table — which (R-056)
    // now renders BEFORE Entry Valuation — so scope to the section itself.
    // The value itself is now the inline editor (W5 "price"); the row label
    // opens the popover.
    const entry = screen.getByTestId('overview-section-entry-valuation');
    expect(within(entry).getByTestId('overview-purchase-price')).toHaveTextContent('$34,000,000');
    fireEvent.click(within(entry).getByText('Purchase Price'));

    // The shared WhereThisCameFrom popover (role=dialog, aria-labelled by field).
    expect(screen.getByRole('dialog', { name: /Where Purchase Price came from/i })).toBeInTheDocument();
    // W5 "price" — the Purchase Price is an INPUT: no formula, never
    // "Entry NOI ÷ Entry Cap Rate" (the two labels used to point at each other).
    expect(screen.queryByText('Entry NOI ÷ Entry Cap Rate')).not.toBeInTheDocument();
  });

  it('the entry cap is calculated from the Purchase Price input — one way, never circular', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    const entry = screen.getByTestId('overview-section-entry-valuation');
    // The default fixture publishes no entry NOI: the row carries the projected label (F42).
    fireEvent.click(within(entry).getByText(ENTRY_CAP_PROJECTED_LABEL));
    expect(screen.getByRole('dialog', { name: whereFrom(ENTRY_CAP_PROJECTED_LABEL) })).toBeInTheDocument();
    expect(screen.getByText('Entry NOI ÷ Purchase Price')).toBeInTheDocument();
    // Its Purchase Price input is named as an input, not "Calculated".
    expect(screen.getByText('Input · Overview / CAPEX ↗')).toBeInTheDocument();
  });

  it('review 2026-11-27 — the Entry Cap popover states the basis once (or, on a projected fallback, says so); the brief sub sits under the label', () => {
    const base = OUTPUTS as unknown as { engines: Record<string, { outputs: Record<string, unknown> }> };
    const withEntryNoi = (runRate: number) => ({
      ...OUTPUTS,
      engines: {
        ...base.engines,
        expense: { ...base.engines.expense, outputs: { ...base.engines.expense.outputs, run_rate_noi_at_entry: runRate, run_rate_noi_basis: ENTRY_NOI_BASIS_STAMP } },
      },
    } as unknown as EngineOutputsResponse);
    // F42: the row's label follows the entry basis — the stamped label by default, the projected one in (c).
    const openEntryCap = (label: string = ENTRY_CAP_LABEL) => {
      const entry = screen.getByTestId('overview-section-entry-valuation');
      fireEvent.click(within(entry).getByText(label));
      return screen.getByRole('dialog', { name: whereFrom(label) }).textContent ?? '';
    };
    const count = (hay: string, needle: string) => hay.split(needle).length - 1;

    // The label-sub is the brief formula, not the 70-character basis sentence.
    expect(ENTRY_CAP_SUB).toBe('Entry NOI ÷ price');
    expect(ENTRY_CAP_SUB).not.toBe(ENTRY_NOI_BASIS);

    // (a) the engine's entry NOI equals Year 1: the basis, once; the formula is the bare one.
    outputsRef.value = withEntryNoi(3_100_000);
    render(<OverviewTab projectId="deal-uuid-1" />);
    let dialog = openEntryCap();
    expect(count(dialog, ENTRY_NOI_BASIS)).toBe(1);
    expect(count(dialog, 'Entry NOI ÷ Purchase Price')).toBe(1);
    expect(dialog).not.toContain(`Entry NOI (${ENTRY_NOI_BASIS}) ÷ Purchase Price`);
    expect(dialog).not.toContain(ENTRY_CAP_PROJECTED_SUB);
    cleanup();

    // (b) normalized (Year 1 displaced): one statement about what was taken out — the basis sentence stays on the Entry NOI row.
    outputsRef.value = withEntryNoi(3_400_000);
    render(<OverviewTab projectId="deal-uuid-1" />);
    dialog = openEntryCap();
    expect(dialog).toContain(`Struck ${ON_UNDISPLACED_YEAR_ONE}.`);
    expect(count(dialog, ENTRY_NOI_BASIS)).toBe(0);
    expect(count(dialog, ON_UNDISPLACED_YEAR_ONE)).toBe(1);
    cleanup();

    // (c) a run that published no entry NOI (pre-FON-122): the cap is on the projected Year 1 and says so.
    outputsRef.value = OUTPUTS;
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(rowValue(ENTRY_CAP_PROJECTED_LABEL)).toBe('9.12%'); // 3.1M ÷ 34M, the projected Year 1
    dialog = openEntryCap(ENTRY_CAP_PROJECTED_LABEL);
    expect(dialog).toContain(ENTRY_CAP_PROJECTED_SUB);
    expect(count(dialog, ENTRY_NOI_BASIS)).toBe(0);
    // Review round 2 (nit 4): the label-sub under the row says the same — not the bare formula.
    expect(screen.getAllByText(ENTRY_CAP_PROJECTED_SUB).length).toBeGreaterThan(0);
    expect(screen.queryByText(ENTRY_CAP_SUB)).toBeNull();
  });

  it('fix 2026-11-28 — an entry NOI WITHOUT the engine stamp is an earlier run: every line says so and none claims the basis; with the stamp the basis is back', () => {
    const base = OUTPUTS as unknown as { engines: Record<string, { outputs: Record<string, unknown> }> };
    const withExpense = (patch: Record<string, unknown>) => ({
      ...OUTPUTS,
      engines: { ...base.engines, expense: { ...base.engines.expense, outputs: { ...base.engines.expense.outputs, ...patch } } },
    } as unknown as EngineOutputsResponse);
    // The live scenario (deal b67bfdee, last run 2026-11-24): the run published an entry NOI
    // above the displaced Year 1 — and no `run_rate_noi_basis`, because it predates the stamp.
    outputsRef.value = withExpense({ run_rate_noi_at_entry: 3_400_000, t12_ebitda: 2_720_000 });
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(rowValue('Run-Rate / Entry NOI (before FF&E reserve)')).toBe('$3,400,000'); // the figure itself is untouched
    expect(rowValue(ENTRY_CAP_EARLIER_RUN_LABEL)).toBe('10.00%'); // F42: the row is labelled "(earlier run)" like the tile
    // The label-sub under the cap row is the earlier-run sentence, not the brief formula, not the projected one.
    expect(screen.getAllByText(ENTRY_CAP_EARLIER_RUN_SUB).length).toBeGreaterThan(0);
    expect(ENTRY_CAP_EARLIER_RUN_SUB).toBe('Entry NOI ÷ price · from a model run before the entry basis · re-run the model');
    expect(screen.queryByText(ENTRY_CAP_SUB)).toBeNull();
    expect(screen.queryByText(ENTRY_CAP_PROJECTED_SUB)).toBeNull();
    // Nothing on the page claims the basis or says "without the closure, displacement or ramp".
    expect(screen.queryAllByText(ENTRY_NOI_BASIS, { exact: false })).toHaveLength(0);
    expect(screen.queryAllByText(ON_UNDISPLACED_YEAR_ONE, { exact: false })).toHaveLength(0);
    // The KPI tiles' going-in sentence says what the cap is on.
    expect(screen.getAllByText(ON_EARLIER_RUN, { exact: false }).length).toBeGreaterThan(0);
    // The Entry Cap popover: the earlier-run sentence; the input named as the earlier run's figure.
    const entry = screen.getByTestId('overview-section-entry-valuation');
    fireEvent.click(within(entry).getByText(ENTRY_CAP_EARLIER_RUN_LABEL));
    let dialog = screen.getByRole('dialog', { name: whereFrom(ENTRY_CAP_EARLIER_RUN_LABEL) }).textContent ?? '';
    expect(dialog).toContain(ENTRY_CAP_EARLIER_RUN_SUB);
    expect(dialog).toContain(ENTRY_NOI_EARLIER_RUN_LABEL);
    expect(ENTRY_NOI_EARLIER_RUN_LABEL).toBe('Entry NOI (earlier run)');
    expect(dialog).not.toContain(ENTRY_NOI_BASIS);
    expect(dialog).not.toContain(ON_UNDISPLACED_YEAR_ONE);
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
    cleanup();

    // The Entry NOI row's own popover: the earlier-run note, never the basis.
    render(<OverviewTab projectId="deal-uuid-1" />);
    const label = 'Run-Rate / Entry NOI (before FF&E reserve)';
    fireEvent.click(rowFor(label).lastElementChild as HTMLElement);
    dialog = screen.getByRole('dialog', { name: /Where Run-Rate \/ Entry NOI \(before FF&E reserve\) came from/i }).textContent ?? '';
    expect(dialog).toContain(ENTRY_NOI_EARLIER_RUN_NOTE);
    expect(ENTRY_NOI_EARLIER_RUN_NOTE).toBe('Entry NOI from a model run before the entry basis · re-run the model');
    expect(dialog).not.toContain(ENTRY_NOI_BASIS);
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
    cleanup();

    // The same figure WITH the engine's stamp: the basis, "Struck on …", and nothing says earlier run.
    outputsRef.value = withExpense({ run_rate_noi_at_entry: 3_400_000, run_rate_noi_basis: ENTRY_NOI_BASIS_STAMP, t12_ebitda: 2_720_000 });
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(rowValue(ENTRY_CAP_LABEL)).toBe('10.00%');
    expect(screen.getByText(ENTRY_CAP_SUB)).toBeInTheDocument();
    expect(screen.queryAllByText(ENTRY_CAP_EARLIER_RUN_SUB)).toHaveLength(0);
    expect(screen.queryAllByText(ENTRY_NOI_EARLIER_RUN_NOTE, { exact: false })).toHaveLength(0);
    expect(screen.queryAllByText(ON_EARLIER_RUN, { exact: false })).toHaveLength(0);
    expect(screen.getAllByText(ON_UNDISPLACED_YEAR_ONE, { exact: false }).length).toBeGreaterThan(0);
    fireEvent.click(rowFor(label).lastElementChild as HTMLElement);
    dialog = screen.getByRole('dialog', { name: /Where Run-Rate \/ Entry NOI \(before FF&E reserve\) came from/i }).textContent ?? '';
    expect(dialog).toContain(ENTRY_NOI_BASIS);
    expect(dialog).not.toContain(ENTRY_NOI_EARLIER_RUN_NOTE);
    outputsRef.value = OUTPUTS;
  });

  it('review 2026-11-27 round 2 (nit 4) — a projected fallback is labelled projected on every line: label-sub, the cap input, the Entry NOI popover', () => {
    // The default fixture publishes no `run_rate_noi_at_entry`: an open hotel's pre-FON-122 run.
    outputsRef.value = OUTPUTS;
    render(<OverviewTab projectId="deal-uuid-1" />);
    const entry = screen.getByTestId('overview-section-entry-valuation');
    expect(rowValue(ENTRY_CAP_PROJECTED_LABEL)).toBe('9.12%');
    // The label-subs: the Entry NOI definition, the PROJECTED cap sub, the in-place sub.
    expect(screen.getAllByTestId('overview-row-label-sub').map((el) => el.textContent)).toEqual([
      'After property tax and insurance, before the FF&E reserve', ENTRY_CAP_PROJECTED_SUB, IN_PLACE_CAP_SUB,
    ]);
    // The cap popover names its input as the projected figure, never "Entry NOI" bare.
    fireEvent.click(within(entry).getByText(ENTRY_CAP_PROJECTED_LABEL));
    let dialog = screen.getByRole('dialog', { name: whereFrom(ENTRY_CAP_PROJECTED_LABEL) }).textContent ?? '';
    expect(dialog).toContain(ENTRY_NOI_PROJECTED_LABEL);
    expect(ENTRY_NOI_PROJECTED_LABEL).toBe('Entry NOI (projected Year 1)');
    expect(dialog).not.toContain(ENTRY_NOI_BASIS);
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
    cleanup();

    // The Entry NOI row's own popover says what the figure is and asks for a re-run — not the basis.
    render(<OverviewTab projectId="deal-uuid-1" />);
    const label = 'Run-Rate / Entry NOI (before FF&E reserve)';
    fireEvent.click(rowFor(label).lastElementChild as HTMLElement);
    dialog = screen.getByRole('dialog', { name: /Where Run-Rate \/ Entry NOI \(before FF&E reserve\) came from/i }).textContent ?? '';
    expect(dialog).toContain(ENTRY_NOI_PROJECTED_NOTE);
    expect(ENTRY_NOI_PROJECTED_NOTE).toBe('Projected Year 1 NOI · re-run the model for the entry basis');
    expect(dialog).not.toContain(ENTRY_NOI_BASIS);
    cleanup();

    // With the engine's entry NOI on the run nothing is "projected" anywhere.
    const base = OUTPUTS as unknown as { engines: Record<string, { outputs: Record<string, unknown> }> };
    outputsRef.value = {
      ...OUTPUTS,
      engines: { ...base.engines, expense: { ...base.engines.expense, outputs: { ...base.engines.expense.outputs, run_rate_noi_at_entry: 3_100_000, run_rate_noi_basis: ENTRY_NOI_BASIS_STAMP } } },
    } as unknown as EngineOutputsResponse;
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.getByText(ENTRY_CAP_SUB)).toBeInTheDocument();
    expect(screen.queryByText(ENTRY_CAP_PROJECTED_SUB)).toBeNull();
    expect(screen.queryByText(ENTRY_NOI_PROJECTED_LABEL)).toBeNull();
    // The basis itself: open + no entry NOI → projected; an entry NOI → stamped or an earlier run's; closed with none → closed.
    expect(closedAtEntry(0, null, 34_000_000).entryBasis).toBe('projected');
    expect(closedAtEntry(0, 3_100_000, 34_000_000, null, null, null, ENTRY_NOI_BASIS_STAMP).entryBasis).toBe('held_index');
    expect(closedAtEntry(0, 3_100_000, 34_000_000).entryBasis).toBe('earlier_run');
    expect(closedAtEntry(6, null, 34_000_000).entryBasis).toBe('closed');
    outputsRef.value = OUTPUTS;
  });
});

describe('OverviewTab — W5 "price": the Purchase Price is editable here', () => {
  function withoutCapital(): EngineOutputsResponse {
    const engines = { ...(OUTPUTS as unknown as { engines: Record<string, unknown> }).engines };
    engines.capital = {
      deal_id: 'deal-uuid-1', engine: 'capital', status: 'failed', summary: '', outputs: null, inputs: null,
      error: 'The deal has no purchase price.',
      failure: { engine: 'capital', reason: 'missing_identity_inputs', message: 'The deal has no purchase price.', missing: ['purchase_price'] },
      runtime_ms: null, started_at: null, completed_at: null, run_id: 'run-2',
    };
    return { ...OUTPUTS, engines } as unknown as EngineOutputsResponse;
  }

  it('saving writes the analyst override {value, note} and runs the model', async () => {
    outputsRef.value = withoutCapital();
    render(<OverviewTab projectId="deal-uuid-1" />);
    const entry = screen.getByTestId('overview-section-entry-valuation');
    fireEvent.click(within(entry).getByTestId('overview-purchase-price'));
    fireEvent.change(screen.getByLabelText('Purchase price'), { target: { value: '36400000' } });
    fireEvent.change(screen.getByLabelText('Override justification'), { target: { value: 'Our bid' } });
    fireEvent.click(screen.getByLabelText('Save'));

    await waitFor(() => expect(updateSpy).toHaveBeenCalledTimes(1));
    const [, body] = updateSpy.mock.calls[0] as unknown as [string, { field_overrides: Record<string, unknown> }];
    expect(body.field_overrides.purchase_price).toEqual({ value: 36_400_000, note: 'Our bid' });
    await waitFor(() => expect(engineRunSpy).toHaveBeenCalled());
    // Editing the value never opened the provenance popover.
    expect(screen.queryByRole('dialog', { name: /Where Purchase Price came from/i })).not.toBeInTheDocument();
  });

  it('with no price the entry cap is a dash carrying the missing-price reason', () => {
    outputsRef.value = withoutCapital();
    render(<OverviewTab projectId="deal-uuid-1" />);
    const entry = screen.getByTestId('overview-section-entry-valuation');
    const row = within(entry).getByText(ENTRY_CAP_PROJECTED_LABEL).closest('div') as HTMLElement; // open, no entry NOI: projected
    const dash = row.querySelector('[data-refused]') as HTMLElement;
    expect(dash).toBeTruthy();
    expect(dash.getAttribute('data-refused')).toBe('missing_identity_inputs');
    expect(dash).toHaveTextContent('—');
    expect(within(entry).getByTestId('overview-purchase-price')).toHaveTextContent('—');
  });

  it('a never-run deal with a price reads Entry Cap "not run yet" (stale_run), not "engine skipped"', () => {
    mockDealRef.deal = { ...mockDealRef.deal, field_overrides: { purchase_price: { value: 36_400_000, note: 'Our bid' } } };
    outputsRef.value = { deal_id: 'deal-uuid-1', engines: {} } as unknown as EngineOutputsResponse;
    render(<OverviewTab projectId="deal-uuid-1" />);
    const entry = screen.getByTestId('overview-section-entry-valuation');
    const row = within(entry).getByText(ENTRY_CAP_PROJECTED_LABEL).closest('div') as HTMLElement;
    expect((row.querySelector('[data-refused]') as HTMLElement).getAttribute('data-refused')).toBe('stale_run');
  });

  it('a failed expense engine carries its own reason onto the Entry Cap dash', () => {
    mockDealRef.deal = { ...mockDealRef.deal, field_overrides: { purchase_price: { value: 36_400_000, note: 'Our bid' } } };
    const engines = { ...(OUTPUTS as unknown as { engines: Record<string, unknown> }).engines };
    engines.expense = {
      deal_id: 'deal-uuid-1', engine: 'expense', status: 'failed', summary: '', outputs: null, inputs: null,
      error: 'boom', failure: { engine: 'expense', reason: 'engine_error', message: 'The expense engine failed.' },
      runtime_ms: null, started_at: null, completed_at: null, run_id: 'run-2',
    };
    outputsRef.value = { ...OUTPUTS, engines } as unknown as EngineOutputsResponse;
    render(<OverviewTab projectId="deal-uuid-1" />);
    const entry = screen.getByTestId('overview-section-entry-valuation');
    const row = within(entry).getByText(ENTRY_CAP_PROJECTED_LABEL).closest('div') as HTMLElement;
    expect((row.querySelector('[data-refused]') as HTMLElement).getAttribute('data-refused')).toBe('engine_error');
  });

  it('Price / Key reads the saved price before the re-run lands', () => {
    // Engine still on $34.0M; the analyst just saved $39.6M (132 keys → $300,000 / key).
    mockDealRef.deal = { ...mockDealRef.deal, field_overrides: { purchase_price: { value: 39_600_000, note: 'Revised bid' } } };
    render(<OverviewTab projectId="deal-uuid-1" />);
    const entry = screen.getByTestId('overview-section-entry-valuation');
    expect(within(entry).getByText('$300,000')).toBeInTheDocument();
  });

  it('an analyst price shows with its Override badge', () => {
    mockDealRef.deal = { ...mockDealRef.deal, field_overrides: { purchase_price: { value: 36_400_000, note: 'Our bid' } } };
    outputsRef.value = withoutCapital();
    render(<OverviewTab projectId="deal-uuid-1" />);
    const entry = screen.getByTestId('overview-section-entry-valuation');
    expect(within(entry).getByTestId('overview-purchase-price')).toHaveTextContent('$36,400,000');
    expect(within(entry).getByTestId('overview-purchase-price-source')).toHaveTextContent('Override');
  });
});

describe('OverviewTab — deal-type-aware (development)', () => {
  it('swaps to the development section set + KPI tiles when deal_type is development', () => {
    mockDealRef.deal = { ...mockDealRef.deal, deal_type: 'development' };
    render(<OverviewTab projectId="deal-uuid-1" />);

    for (const title of ['Project', 'Land / Site Acquisition', 'Development Budget', 'Construction Financing', 'Opening & Stabilization', 'Development Timeline']) {
      expect(screen.getByText(title)).toBeInTheDocument();
    }
    // Value-add-only sections are gone.
    expect(screen.queryByText('Renovation / CapEx')).not.toBeInTheDocument();

    // Development KPI tiles.
    expect(screen.getByText('Total Dev. Cost')).toBeInTheDocument();
    expect(screen.getByText('Cost / Key')).toBeInTheDocument();
    expect(screen.getByText('$43.00M')).toBeInTheDocument(); // total development cost
  });
});

describe('OverviewTab — FON-41 R-047 Adaptive Reuse deal type', () => {
  it('reads adaptive_reuse (and legacy "redevelopment") as Adaptive Reuse with the development section set', () => {
    for (const stored of ['adaptive_reuse', 'redevelopment']) {
      cleanup();
      mockDealRef.deal = { ...mockDealRef.deal, deal_type: stored };
      render(<OverviewTab projectId="deal-uuid-1" />);
      expect(screen.getByRole('button', { name: 'Adaptive Reuse' })).toBeInTheDocument();
      expect(screen.getByText('Development Budget')).toBeInTheDocument();
      expect(screen.getByText('Construction Financing')).toBeInTheDocument();
      expect(screen.queryByText('Renovation / CapEx')).not.toBeInTheDocument();
    }
  });

  it('switching an Acquisition to Adaptive Reuse confirms and persists deal_type "adaptive_reuse"', async () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    fireEvent.click(screen.getByRole('button', { name: 'Adaptive Reuse' }));
    const dialog = screen.getByRole('dialog', { name: 'Change deal type' });
    expect(dialog.textContent).toContain('Change deal type to Adaptive Reuse?');
    expect(dialog.textContent).toContain('Development Budget');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Update model' }));
    await waitFor(() => expect(updateSpy).toHaveBeenCalledTimes(1));
    expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', { deal_type: 'adaptive_reuse' });
  });
});

describe('OverviewTab — FON-59 Project Name vs Property Name', () => {
  it('renders Project Name (deal.name) directly above Property Name, which never falls back to the deal name', async () => {
    mockDealRef.deal = { ...mockDealRef.deal, name: 'Project Unicorn' };
    overviewRef.value = {}; // nothing extracted yet
    render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(timelineSpy).toHaveBeenCalled());

    const projectLabel = screen.getByText('Project Name');
    const propertyLabel = screen.getByText('Property Name');
    // Project Name precedes Property Name in DOM order (directly above it).
    expect(projectLabel.compareDocumentPosition(propertyLabel) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(rowFor('Project Name').nextElementSibling).toBe(rowFor('Property Name'));

    expect(rowValue('Project Name')).toBe('Project Unicorn');
    // The deal name appears exactly once — never as the Property Name.
    expect(screen.getAllByText('Project Unicorn')).toHaveLength(1);
    expect(rowValue('Property Name')).toBe('—');
  });

  it('shows both rows on a development deal too (Property Name "—" when none extracted)', async () => {
    mockDealRef.deal = { ...mockDealRef.deal, deal_type: 'development', name: 'Project Gulch' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(timelineSpy).toHaveBeenCalled());
    expect(rowValue('Project Name')).toBe('Project Gulch');
    expect(rowValue('Property Name')).toBe('—');
    expect(screen.getAllByText('Project Gulch')).toHaveLength(1);
  });

  it('overrides Property Name via field_overrides, flips the row to the assumption state, cites the original and restores', async () => {
    mockDealRef.deal = { ...mockDealRef.deal, name: 'Project Unicorn' };
    overviewRef.value = OVERVIEW_EXTRACTED;
    const { rerender } = render(<OverviewTab projectId="deal-uuid-1" />);
    expect(await screen.findByText(EXTRACTED)).toBeInTheDocument();
    expect(rowDotLabel('Property Name')).toMatch(/document/i);

    // Open the popover on the extracted value → Override → type → Save value.
    fireEvent.click(screen.getByText(EXTRACTED));
    let dialog = screen.getByRole('dialog', { name: /Where Property Name came from/i });
    expect(within(dialog).getByText('Document sourced')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Override' }));
    const input = within(dialog).getByRole('textbox', { name: /Property Name value/i });
    fireEvent.change(input, { target: { value: 'The Anglers Hotel' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save value' }));

    await waitFor(() => expect(updateSpy).toHaveBeenCalledTimes(1));
    // FON-74 — the Property Name is a NAME, not a number an engine runs on, so
    // no justification is demanded. What it must NOT carry is a note Fondok
    // wrote for the analyst: the row used to persist
    // `Analyst override — Overview · Property Name`, software prose sitting in
    // the provenance card where a human justification belongs.
    expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', {
      field_overrides: { [OVERRIDE_KEY]: { value: 'The Anglers Hotel' } },
    });
    expect(JSON.stringify(updateSpy.mock.calls)).not.toContain('note');
    // The override never writes the project name.
    expect(JSON.stringify(updateSpy.mock.calls)).not.toContain('"name"');

    // Simulate the deal refresh + worker read-back (override wins, original kept).
    mockDealRef.deal = {
      ...mockDealRef.deal,
      field_overrides: { [OVERRIDE_KEY]: { value: 'The Anglers Hotel', note: 'Renamed post-rebrand per the JV' } },
    };
    overviewRef.value = { ...OVERVIEW_EXTRACTED, property_name: 'The Anglers Hotel', property_name_source: 'analyst_override' };
    rerender(<OverviewTab projectId="deal-uuid-1" />);

    // Row flips: override value, blue assumption dot; Project Name untouched.
    expect(rowValue('Property Name')).toBe('The Anglers Hotel');
    expect(rowDotLabel('Property Name')).toMatch(/assumption/i);
    expect(rowValue('Project Name')).toBe('Project Unicorn');

    // Popover (still open, resolved live) shows Overridden + "Original: <extracted> · <doc> p.<n>" + Restore.
    dialog = screen.getByRole('dialog', { name: /Where Property Name came from/i });
    expect(within(dialog).getByText('Overridden')).toBeInTheDocument();
    expect(within(dialog).getByText('Original')).toBeInTheDocument();
    expect(within(dialog).getByText(`${EXTRACTED} · Anglers OM.pdf p.1`)).toBeInTheDocument();
    // FON-74 — the popover's `Note` line renders the ANALYST's justification
    // when one is stored, verbatim, and nothing when none is.
    expect(within(dialog).getByText('Note')).toBeInTheDocument();
    expect(within(dialog).getByText('Renamed post-rebrand per the JV')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Restore sourced value' }));

    await waitFor(() => expect(updateSpy).toHaveBeenCalledTimes(2));
    // Restore deletes the key (the extracted value comes back from the worker).
    expect(updateSpy).toHaveBeenLastCalledWith('deal-uuid-1', { field_overrides: {} });
  });

  it('renames the project via api.deals.update({ name }) and never writes property_overview.name', async () => {
    mockDealRef.deal = { ...mockDealRef.deal, name: 'Project Unicorn' };
    overviewRef.value = OVERVIEW_EXTRACTED;
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(await screen.findByText(EXTRACTED)).toBeInTheDocument();

    fireEvent.click(screen.getByText('Project Unicorn'));
    const dialog = screen.getByRole('dialog', { name: /Where Project Name came from/i });
    // An analyst input, not a document row — no Override / View source here.
    expect(within(dialog).getByText('Assumption')).toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: 'Override' })).not.toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: /View source/ })).not.toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole('button', { name: 'Rename' }));
    const input = within(dialog).getByRole('textbox', { name: /Project Name value/i });
    fireEvent.change(input, { target: { value: 'Project Pelican' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save name' }));

    await waitFor(() => expect(updateSpy).toHaveBeenCalledTimes(1));
    expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', { name: 'Project Pelican' });
    expect(JSON.stringify(updateSpy.mock.calls)).not.toContain(OVERRIDE_KEY);
    expect(JSON.stringify(updateSpy.mock.calls)).not.toContain('field_overrides');
    // Property Name is untouched by the rename.
    expect(rowValue('Property Name')).toBe(EXTRACTED);
    // No model re-run for a rename — names feed no engine.
    expect(engineRunSpy).not.toHaveBeenCalled();
  });
});

// ── Phase 4.4 — the bare dash learns to say why ──────────────────────────
// An Overview row whose dash is attributable to exactly ONE assumption key
// now reads the worker's `assumption_sources.reasons` entry for that key and
// carries it on hover. With no code (every worker build today) the row's
// markup is unchanged — the same em dash, the same DOM, no tooltip.
describe('OverviewTab — a dash carries the worker\'s refusal code', () => {
  // Rows the engine fixture leaves empty — a dash today, and the key that
  // explains it. (Hold Period / Exit Cap Rate / LTV are wired too, but this
  // fixture gives them values, so they are exercised by the "never turned
  // into a refusal" case below instead. Management Fee left the Property
  // summary in R-055, so it is no longer an Overview row at all.)
  const WIRED: [label: string, key: string][] = [
    ['Stabilized Occupancy', 'starting_occupancy'],
    ['Stabilized ADR', 'starting_adr'],
  ];

  it.each(WIRED)('%s reads the code on `%s` and still renders the em dash', (label, key) => {
    mockReasons = { [key]: 'no_document' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    const cell = rowFor(label).lastElementChild as HTMLElement;
    const refusal = cell.querySelector('[data-refused]') as HTMLElement;
    expect(refusal).toBeTruthy();
    expect(refusal.getAttribute('data-refused')).toBe('no_document');
    expect(refusal.getAttribute('aria-label')).toBe(REASONS.no_document.label);
    // The value a tester reads is unchanged.
    expect(rowValue(label)).toBe('—');
  });

  it.each(WIRED)('%s renders a plain dash with no code on `%s`', (label, key) => {
    mockReasons = {}; // the worker has said nothing
    render(<OverviewTab projectId="deal-uuid-1" />);
    const cell = rowFor(label).lastElementChild as HTMLElement;
    expect(cell.querySelector('[data-refused]')).toBeNull();
    expect(rowValue(label)).toBe('—');
    expect(key).toBeTruthy();
  });

  it.each([
    ['Keys', 'keys', '132'],
    ['Hold Period', 'hold_years', '5 years'],
    ['Exit Cap Rate', 'exit_cap_rate', '7.00%'],
  ])('%s HAS a value, so a code on `%s` never turns it into a refusal', (label, key, shown) => {
    mockReasons = { [key]: 'no_document' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(rowValue(label)).toBe(shown);
    expect((rowFor(label).lastElementChild as HTMLElement).querySelector('[data-refused]')).toBeNull();
  });

  it('an unwired dash row is left exactly as it was — no code is invented for it', () => {
    // Benchmark (Capitalization) has no single attributable assumption key,
    // so it stays a bare dash even while other keys are refused.
    mockReasons = { mgmt_fee_pct: 'no_source', starting_adr: 'no_source' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    const cell = rowFor('Benchmark').lastElementChild as HTMLElement;
    expect(cell.querySelector('[data-refused]')).toBeNull();
    expect(rowValue('Benchmark')).toBe('—');
  });
});

// FON-59 #4 — Overview emitted only a top-level tab id, so every
// "→ Financials (projections)" row and CTA landed on Financials → Historicals
// (the target's default). The emitters now carry the sub-tab half of the
// `?tab=<tab>&sub=<subtab>` convention.
describe('OverviewTab — deep links name the target sub-tab', () => {
  it('Stabilized NOI is a reasoned dash, never the exit-year reversion NOI (FON-59 #1)', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);

    // `returns.terminal_noi` ($3,640,000) is the year hold+1 reversion figure.
    // Until a Stabilization Year exists it appears ONLY on the Exit row, and
    // the Stabilization row explains its dash.
    expect(screen.getAllByText('$3,640,000')).toHaveLength(1);
    // The KPI tile shares the label, so pick the section row by its reasoned dash.
    const rows = screen
      .getAllByText('Stabilized NOI (after FF&E reserve)')
      .filter((el) => !el.closest('[role="dialog"]'))
      .map((el) => el.parentElement!.parentElement!);
    const stabRow = rows.find((r) => r.querySelector('[data-refused]'));
    expect(stabRow).toBeTruthy();
    expect(stabRow!.querySelector('[data-refused="awaiting_analyst"]')).not.toBeNull();
  });

  it('Entry NOI reads the before-reserve basis and no row is labelled a bare "NOI"', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(rowValue('Run-Rate / Entry NOI (before FF&E reserve)')).toBe('$3,100,000');
    expect(screen.queryByText('NOI')).toBeNull();
  });

  it('FON-44 / FON-82 — the Entry NOI row carries its definition in the DOM, under the label (not only on hover)', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    const row = rowFor('Run-Rate / Entry NOI (before FF&E reserve)');
    const sub = within(row).getByTestId('overview-row-label-sub');
    expect(sub).toHaveTextContent(NOI_BEFORE_RESERVE_DEFINITION);
    expect(NOI_BEFORE_RESERVE_DEFINITION).toBe('After property tax and insurance, before the FF&E reserve');
    // FON-122 (Sam, 2026-11-23) — the two cap rows carry their basis the same way; no other row does.
    // (The default fixture publishes no entry NOI, so the cap's sub is the projected one — nit 4.)
    expect(screen.getAllByTestId('overview-row-label-sub').map((el) => el.textContent)).toEqual([
      NOI_BEFORE_RESERVE_DEFINITION, ENTRY_CAP_PROJECTED_SUB, IN_PLACE_CAP_SUB,
    ]);
    expect(rowValue('Run-Rate / Entry NOI (before FF&E reserve)')).toBe('$3,100,000');
  });

  it('the Stabilization section\'s "View Future P&L →" routes to ?tab=pl&sub=projections', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);

    fireEvent.click(screen.getByText('View Future P&L →'));
    expect(nav.push).toHaveBeenCalledWith('/projects/deal-uuid-1?tab=pl&sub=projections');
  });

  it('the Exit NOI popover (Exit) names Projections', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);

    const cells = screen.getAllByText('$3,640,000');
    fireEvent.click(cells[cells.length - 1]);
    const dialog = screen.getByRole('dialog', { name: /Where Exit NOI \(forward 12-month, after FF&E reserve\) came from/i });

    fireEvent.click(within(dialog).getByRole('button', { name: 'Open module →' }));
    expect(nav.push).toHaveBeenCalledWith('/projects/deal-uuid-1?tab=pl&sub=projections');
  });

  it('a Financials row that belongs on Historicals says so explicitly', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);

    const label = 'Run-Rate / Entry NOI (before FF&E reserve)';
    fireEvent.click(rowFor(label).lastElementChild as HTMLElement);
    const dialog = screen.getByRole('dialog', { name: /Where Run-Rate \/ Entry NOI \(before FF&E reserve\) came from/i });

    fireEvent.click(within(dialog).getByRole('button', { name: 'Open module →' }));
    expect(nav.push).toHaveBeenCalledWith('/projects/deal-uuid-1?tab=pl&sub=historicals');
  });

  it('a non-Financials link is unchanged — no sub is invented', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);

    fireEvent.click(screen.getByText('View Financing details →'));
    expect(nav.push).toHaveBeenCalledWith('/projects/deal-uuid-1?tab=debt');
  });
});

// ── FON-63 — the provenance popover's override editor ────────────────────
describe('OverviewTab — an unchanged override is not an override', () => {
  it('Save value on the value already on screen writes nothing', async () => {
    overviewRef.value = OVERVIEW_EXTRACTED;
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(await screen.findByText(EXTRACTED)).toBeInTheDocument();

    fireEvent.click(screen.getByText(EXTRACTED));
    const dialog = screen.getByRole('dialog', { name: /Where Property Name came from/i });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Override' }));
    // The editor opens pre-filled with the extracted name — saving it back
    // must not mint an override (it would flip the row's lineage to blue).
    const input = within(dialog).getByRole('textbox', { name: /Property Name value/i });
    expect((input as HTMLInputElement).value).toBe(EXTRACTED);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save value' }));

    await waitFor(() =>
      expect(within(dialog).queryByRole('textbox', { name: /Property Name value/i })).toBeNull(),
    );
    expect(updateSpy).not.toHaveBeenCalled();
    // The row still reads as document-sourced.
    expect(rowDotLabel('Property Name')).toMatch(/document/i);
  });

  it('Cancel exits the editor without writing', async () => {
    overviewRef.value = OVERVIEW_EXTRACTED;
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(await screen.findByText(EXTRACTED)).toBeInTheDocument();

    fireEvent.click(screen.getByText(EXTRACTED));
    const dialog = screen.getByRole('dialog', { name: /Where Property Name came from/i });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Override' }));
    const input = within(dialog).getByRole('textbox', { name: /Property Name value/i });
    fireEvent.change(input, { target: { value: 'The Anglers Hotel' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));

    await waitFor(() =>
      expect(within(dialog).queryByRole('textbox', { name: /Property Name value/i })).toBeNull(),
    );
    expect(updateSpy).not.toHaveBeenCalled();
    expect(rowValue('Property Name')).toBe(EXTRACTED);
  });
});


// ── FON-63 / FON-59 — Capitalization "Financing Costs" is the senior fee ──
// Sam, 2026-09-11: "Overview Capitalization shows Financing Costs = — …
// These should reconcile to a single authoritative Debt assumption."

describe('OverviewTab — Financing Costs is the senior origination fee', () => {
  it('reads capital.senior_loan_fee_usd instead of rendering a dash', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.getByText('Financing Costs')).toBeInTheDocument();
    // $354,900 — 1.50% of the senior loan, the same number the Debt tab shows
    // and the same number the S&U "Senior Loan Origination Fee" line carries.
    expect(screen.getAllByText('$354,900').length).toBeGreaterThan(0);
    // The renamed Sources & Uses line carries the same number on the same page.
    expect(screen.getByText('Senior Loan Origination Fee')).toBeInTheDocument();
  });
});

// ─────────────────────────────────────────────────────────────────────────
// FON-74 — the provenance popover shows the analyst's own words, or nothing.
// ─────────────────────────────────────────────────────────────────────────
describe('OverviewTab — FON-74 provenance note', () => {
  it('an override stored WITHOUT a note renders no Note line (never a generated one)', async () => {
    mockDealRef.deal = {
      ...mockDealRef.deal,
      field_overrides: { [OVERRIDE_KEY]: { value: 'The Anglers Hotel' } },
    };
    overviewRef.value = {
      ...OVERVIEW_EXTRACTED,
      property_name: 'The Anglers Hotel',
      property_name_source: 'analyst_override',
    };
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(await screen.findByText('The Anglers Hotel')).toBeInTheDocument();

    fireEvent.click(screen.getByText('The Anglers Hotel'));
    const dialog = screen.getByRole('dialog', { name: /Where Property Name came from/i });
    expect(within(dialog).getByText('Overridden')).toBeInTheDocument();
    expect(within(dialog).queryByText('Note')).not.toBeInTheDocument();
  });
});

// ─────────────────────────────────────────────────────────────────────────
// FON-59 tester round (Eshan / Rani) — R-052 · R-053 · R-054 · R-055 · R-056 · R-058
// ─────────────────────────────────────────────────────────────────────────

/** DOM-order helper: does `a` come before `b`? */
const precedes = (a: Element, b: Element): boolean =>
  !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);

describe('OverviewTab — R-052 Unlevered IRR beside Levered IRR', () => {
  it('renders returns.unlevered_irr on its own clearly labelled tile, directly after Levered IRR (value-add)', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    const levered = screen.getByTestId('overview-kpi-levered-irr');
    const unlevered = screen.getByTestId('overview-kpi-unlevered-irr');
    expect(within(unlevered).getByText('Unlevered IRR')).toBeInTheDocument();
    expect(within(unlevered).getByText('14.2%')).toBeInTheDocument();
    expect(within(unlevered).getByText('asset return, before debt')).toBeInTheDocument();
    expect(within(levered).getByText('19.8%')).toBeInTheDocument();
    expect(within(levered).getByText('equity return, after debt')).toBeInTheDocument();
    // Side by side, in the KPI strip.
    expect(levered.nextElementSibling).toBe(unlevered);
    expect(screen.getByTestId('overview-kpis')).toContainElement(unlevered);
  });

  it.each([
    ['core', 'acquisition', 'core'],
    ['development', 'development', 'value-add'],
  ])('is present in the %s KPI set too', (_name, dealType, profile) => {
    mockDealRef.deal = { ...mockDealRef.deal, deal_type: dealType, return_profile: profile };
    render(<OverviewTab projectId="deal-uuid-1" />);
    const levered = screen.getByTestId('overview-kpi-levered-irr');
    const unlevered = screen.getByTestId('overview-kpi-unlevered-irr');
    expect(levered.nextElementSibling).toBe(unlevered);
    expect(within(unlevered).getByText('14.2%')).toBeInTheDocument();
  });

  it('renders the refusal glyph — never a number — when the engine did not emit unlevered_irr', () => {
    outputsRef.value = withReturns({ unlevered_irr: undefined });
    render(<OverviewTab projectId="deal-uuid-1" />);
    const unlevered = screen.getByTestId('overview-kpi-unlevered-irr');
    expect(within(unlevered).getByText('—')).toBeInTheDocument();
    expect(within(unlevered).queryByText('14.2%')).toBeNull();
    // Levered IRR is untouched.
    expect(within(screen.getByTestId('overview-kpi-levered-irr')).getByText('19.8%')).toBeInTheDocument();
  });
});

describe('OverviewTab — R-053 KPI numbers share one baseline', () => {
  it('every tile reserves the same two-line label slot and pins the value metrics', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    const tiles = Array.from(screen.getByTestId('overview-kpis').children) as HTMLElement[];
    expect(tiles).toHaveLength(6);
    const labelSlots = tiles.map((t) => t.querySelector('[data-kpi-label]') as HTMLElement);
    const values = tiles.map((t) => t.querySelector('[data-kpi-value]') as HTMLElement);
    // One reserved slot height for all six labels — a label that wraps
    // ("Total Capitalization") sits in the same box as one that does not.
    const slotHeights = new Set(labelSlots.map((l) => l.style.minHeight));
    expect(slotHeights).toEqual(new Set(['26px']));
    for (const l of labelSlots) {
      expect(l.style.display).toBe('flex');
      expect(l.style.alignItems).toBe('flex-end');
      expect(l.style.lineHeight).toBe('1.3');
    }
    // Identical size / weight / line-height on every primary number.
    for (const v of values) {
      expect(v.style.fontSize).toBe('19px');
      expect(v.style.fontWeight).toBe('700');
      expect(v.style.lineHeight).toBe('1.15');
      expect(v.style.whiteSpace).toBe('nowrap');
    }
  });
});

describe('OverviewTab — R-055 fee rows left the Property summary', () => {
  it('Property shows neither Management Fee nor Franchise / Brand Fee (they stay in the P&L)', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    const property = screen.getByTestId('overview-section-property');
    expect(within(property).queryByText('Management Fee')).toBeNull();
    expect(within(property).queryByText('Franchise / Brand Fee')).toBeNull();
    expect(screen.queryByText('Management Fee')).toBeNull();
    expect(screen.queryByText(/Franchise/)).toBeNull();
    // The rest of the summary is intact.
    for (const label of ['Project Name', 'Property Name', 'Property Type', 'Location', 'Year Built', 'Keys', 'Floors', 'Total SF', 'Existing brand', 'Proposed brand', 'Positioning']) {
      expect(within(property).getByText(label)).toBeInTheDocument();
    }
  });

  it('nor does the development Project section', () => {
    mockDealRef.deal = { ...mockDealRef.deal, deal_type: 'development' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    const project = screen.getByTestId('overview-section-project');
    expect(within(project).queryByText('Management Fee')).toBeNull();
    expect(within(project).queryByText('Franchise / Brand Fee')).toBeNull();
    expect(screen.queryByText('Management Fee')).toBeNull();
  });
});

describe('OverviewTab — R-056 Sources & Uses directly under Property', () => {
  const SU = 'overview-section-transaction-sources-uses';

  it('is the section right after Property and before Entry Valuation; Sources left, Uses right', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    const property = screen.getByTestId('overview-section-property');
    const su = screen.getByTestId(SU);
    const entry = screen.getByTestId('overview-section-entry-valuation');
    expect(property.nextElementSibling).toBe(su);
    expect(precedes(su, entry)).toBe(true);
    // Column order: Sources, then Uses.
    const headings = within(su).getAllByText(/^(Sources|Uses)$/);
    expect(headings.map((h) => h.textContent)).toEqual(['Sources', 'Uses']);
    expect(within(su).getByText(/Equity is the calculated plug/)).toBeInTheDocument();
    // Both columns still carry the engine lines.
    expect(within(su).getByText('Senior Loan')).toBeInTheDocument();
    expect(within(su).getByText('Renovation Budget')).toBeInTheDocument();
  });

  it('the core and development sets follow the same rule', () => {
    mockDealRef.deal = { ...mockDealRef.deal, return_profile: 'core' };
    const { unmount } = render(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.getByTestId('overview-section-property').nextElementSibling).toBe(screen.getByTestId(SU));
    expect(precedes(screen.getByTestId(SU), screen.getByTestId('overview-section-entry'))).toBe(true);
    unmount();

    mockDealRef.deal = { ...mockDealRef.deal, deal_type: 'development' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.getByTestId('overview-section-project').nextElementSibling).toBe(screen.getByTestId(SU));
    expect(precedes(screen.getByTestId(SU), screen.getByTestId('overview-section-land-site-acquisition'))).toBe(true);
  });

  it('the deal-type confirmation lists the new order', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    fireEvent.click(screen.getByRole('button', { name: 'Development' }));
    const dialog = screen.getByRole('dialog', { name: 'Change deal type' });
    expect(within(dialog).getByText(
      'Project · Sources & Uses · Land / Site Acquisition · Development Budget · Construction Financing · Opening & Stabilization · Exit · Development Timeline',
    )).toBeInTheDocument();
  });
});

describe('OverviewTab — R-054 Property Type from the OM, Floors a reasoned dash', () => {
  const OM_TYPE = 'Boutique Lifestyle Full-Service';

  it('renders property_overview.property_type off the market overview payload as a document-sourced row', async () => {
    overviewRef.value = { ...OVERVIEW_EXTRACTED, property_type: OM_TYPE };
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(await screen.findByText(OM_TYPE)).toBeInTheDocument();
    expect(rowValue('Property Type')).toBe(OM_TYPE);
    expect(rowDotLabel('Property Type')).toMatch(/document/i);
    // The popover cites the OM.
    fireEvent.click(screen.getByText(OM_TYPE));
    const dialog = screen.getByRole('dialog', { name: /Where Property Type came from/i });
    expect(within(dialog).getByText('Document sourced')).toBeInTheDocument();
  });

  it("the deal's filed property type wins and the OM's phrase explains it (FON-115, Sam QA 2026-10-28)", async () => {
    // deals.service is the taxonomy value the OM phrase was normalised to —
    // the header shows it, so the row shows it too; the OM's own wording is
    // kept in the explanation rather than shown as a second property type.
    mockDealRef.deal = { ...mockDealRef.deal, service: 'Full-Service' };
    overviewRef.value = { ...OVERVIEW_EXTRACTED, property_type: OM_TYPE };
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(await screen.findByText(EXTRACTED)).toBeInTheDocument();
    expect(rowValue('Property Type')).toBe('Full-Service');
    // The OM phrase is explanation (hover / provenance), never a second value.
    expect(screen.queryByText(OM_TYPE)).toBeNull();
  });

  it('falls back to deal.service when the OM did not state a type, and to a dash when neither exists', async () => {
    mockDealRef.deal = { ...mockDealRef.deal, service: 'Full Service' };
    overviewRef.value = OVERVIEW_EXTRACTED;
    const { unmount } = render(<OverviewTab projectId="deal-uuid-1" />);
    expect(await screen.findByText(EXTRACTED)).toBeInTheDocument();
    expect(rowValue('Property Type')).toBe('Full Service');
    unmount();

    mockDealRef.deal = { ...mockDealRef.deal, service: null };
    overviewRef.value = {};
    render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(timelineSpy).toHaveBeenCalled());
    expect(rowValue('Property Type')).toBe('—');
    // Nothing is borrowed for it — the brand on the deal is not a type.
    expect(rowValue('Property Type')).not.toContain('Kimpton');
  });

  it('Floors is a dash that says why — the OM does not state it', async () => {
    overviewRef.value = { ...OVERVIEW_EXTRACTED, property_type: OM_TYPE };
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(await screen.findByText(OM_TYPE)).toBeInTheDocument();
    expect(rowValue('Floors')).toBe('—');
    const cell = rowFor('Floors').lastElementChild as HTMLElement;
    const refusal = cell.querySelector('[data-refused]') as HTMLElement;
    expect(refusal).toBeTruthy();
    expect(refusal.getAttribute('data-refused')).toBe('no_source');
    expect(refusal.getAttribute('aria-label')).toBe(REASONS.no_source.label);
    // The tooltip carries the structural reason verbatim.
    fireEvent.focus(refusal);
    const tip = await screen.findByRole('tooltip');
    expect(tip).toHaveTextContent(/not stated in the OM/i);
    expect(tip).toHaveTextContent(/no floors \/ stories field/i);
    // Buildings are not floors — the OM's number_of_buildings is never shown here.
    expect(screen.queryByText(/buildings/i)).toBeNull();
  });
});

describe('OverviewTab — R-058 Exit NOI in the Exit section', () => {
  it('renders returns.terminal_noi_usd on the Exit NOI row, inside the Exit section', () => {
    outputsRef.value = withReturns({ terminal_noi_usd: 3_900_000, terminal_noi: 3_640_000 });
    render(<OverviewTab projectId="deal-uuid-1" />);
    const exit = screen.getByTestId('overview-section-exit');
    expect(within(exit).getByText(EXIT_NOI_LABEL)).toBeInTheDocument();
    expect(rowValue(EXIT_NOI_LABEL)).toBe('$3,900,000');
    // ONE row carries the reversion figure — it is not shown twice under two names.
    expect(screen.getAllByText('$3,900,000')).toHaveLength(1);
    expect(screen.queryByText('$3,640,000')).toBeNull();
    expect(screen.queryByText(/Forward 12-Month Cash NOI/)).toBeNull();
  });

  it('falls back to returns.terminal_noi when the run predates terminal_noi_usd', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(rowValue(EXIT_NOI_LABEL)).toBe('$3,640,000');
  });

  // FON-44 (R-059) — the label names the basis + period the run reports.
  it('labels the row from returns.exit_noi_period_label when the run carries it', () => {
    outputsRef.value = withReturns({
      terminal_noi_usd: 3_900_000,
      exit_noi_basis: 'stabilized',
      exit_noi_period_label: 'stabilized, Year 3 grown to Year 6',
    } as unknown as Record<string, number | undefined>);
    render(<OverviewTab projectId="deal-uuid-1" />);
    const exit = screen.getByTestId('overview-section-exit');
    expect(exitNoiLabel('stabilized, Year 3 grown to Year 6')).toBe('Exit NOI (stabilized, Year 3 grown to Year 6)');
    expect(within(exit).getByText('Exit NOI (stabilized, Year 3 grown to Year 6)')).toBeInTheDocument();
    expect(within(exit).queryByText(EXIT_NOI_LABEL)).toBeNull();
    expect(rowValue('Exit NOI (stabilized, Year 3 grown to Year 6)')).toBe('$3,900,000');
  });

  it('keeps today’s label when the run has no period label', () => {
    expect(exitNoiLabel(undefined)).toBe(EXIT_NOI_LABEL);
    expect(exitNoiLabel('  ')).toBe(EXIT_NOI_LABEL);
  });

  it('is a dash when the returns engine emitted neither', () => {
    outputsRef.value = withReturns({ terminal_noi: undefined, terminal_noi_usd: undefined });
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(rowValue(EXIT_NOI_LABEL)).toBe('—');
  });

  it('Gross Exit Value explains itself as Exit NOI ÷ Exit Cap Rate', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    fireEvent.click(within(screen.getByTestId('overview-section-exit')).getByText('$52,000,000'));
    const dialog = screen.getByRole('dialog', { name: /Where Gross Exit Value came from/i });
    expect(within(dialog).getByText('Exit NOI ÷ Exit Cap Rate')).toBeInTheDocument();
  });
});

// ── FON-41 R-060 — the Future P&L summary card ───────────────────────
// One compact card: Total revenue and NOI (before FF&E reserve) per projected
// year, read from `revenue.years` / `expense.years`, with a "→ P&L" link to the
// Future P&L sub-tab. A dash for anything the engines have not emitted.

/** OUTPUTS with one or more engines' outputs replaced (an engine not in the
 *  base fixture is added; `null` removes one). */
function withEngines(patch: Record<string, Record<string, unknown> | null>): EngineOutputsResponse {
  const base = OUTPUTS as unknown as { engines: Record<string, Record<string, unknown>> };
  const engines: Record<string, Record<string, unknown>> = { ...base.engines };
  for (const [name, outputs] of Object.entries(patch)) {
    if (outputs === null) { delete engines[name]; continue; }
    engines[name] = {
      deal_id: 'deal-uuid-1', engine: name, status: 'complete', summary: '',
      outputs, inputs: {}, error: null, runtime_ms: 1, started_at: null, completed_at: null, run_id: 'run-1',
    };
  }
  return { ...(OUTPUTS as unknown as Record<string, unknown>), engines } as unknown as EngineOutputsResponse;
}

const futurePlCells = (rowTestId: string): HTMLTableCellElement[] =>
  Array.from(screen.getByTestId(rowTestId).querySelectorAll<HTMLTableCellElement>('td')).slice(1);

describe('OverviewTab — Future P&L summary card (R-060)', () => {
  it('reads Total revenue and NOI (before FF&E reserve) per year from the engines, a dash where absent', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    const card = screen.getByTestId('overview-future-pl');

    // The base fixture has ONE expense year and no revenue engine.
    expect(within(card).getByText('Future P&L · Year 1')).toBeInTheDocument();
    expect(within(card).getByTestId('overview-future-pl-col-0')).toHaveTextContent('Year 1');
    expect(within(card).getByTestId('overview-future-pl-revenue')).toHaveTextContent(FUTURE_PL_REVENUE_LABEL);
    expect(futurePlCells('overview-future-pl-revenue').map((c) => c.textContent)).toEqual(['—']);
    expect(within(card).getByTestId('overview-future-pl-noi')).toHaveTextContent('NOI (before FF&E reserve)');
    // FON-44 / FON-82 — the definition is rendered under the label, not only in the title.
    expect(within(card).getByTestId('overview-future-pl-noi-sub')).toHaveTextContent(NOI_BEFORE_RESERVE_DEFINITION);
    expect(within(card).getByText(NOI_BEFORE_RESERVE_DEFINITION)).toBeInTheDocument();
    const noi = futurePlCells('overview-future-pl-noi');
    expect(noi.map((c) => c.textContent)).toEqual(['$3,100,000']);
    // E-025 — the full value rides the title too.
    expect(noi[0].getAttribute('title')).toBe('$3,100,000');
    // Never zeros for missing data.
    expect(card.textContent).not.toContain('$0');
  });

  it('with revenue + expense years and a calendar it heads "Years 1–N" and "Year N · <calendar>"', () => {
    outputsRef.value = withEngines({
      revenue: {
        years: [{ year: 1, total_revenue: 13_600_000 }, { year: 2, total_revenue: 1_200_000_000 }],
        projection_deal_years: calDealYears([2027, 2028]), exit_noi_deal_year: calExitYear([2027, 2028]),
      },
      expense: {
        years: [
          { year: 1, noi: 2_550_000, noi_institutional: 3_100_000 },
          { year: 2, noi: 2_700_000, noi_institutional: 3_300_000 },
        ],
      },
    });
    render(<OverviewTab projectId="deal-uuid-1" />);
    const card = screen.getByTestId('overview-future-pl');

    expect(within(card).getByText('Future P&L · Years 1–2')).toBeInTheDocument();
    expect(within(card).getByTestId('overview-future-pl-col-0')).toHaveTextContent('Year 1 · Jan–Dec 2027');
    expect(within(card).getByTestId('overview-future-pl-col-1')).toHaveTextContent('Year 2 · Jan–Dec 2028');
    // Full dollars with separators — never scientific notation (E-025).
    expect(futurePlCells('overview-future-pl-revenue').map((c) => c.textContent)).toEqual(['$13,600,000', '$1,200,000,000']);
    expect(futurePlCells('overview-future-pl-noi').map((c) => c.textContent)).toEqual(['$3,100,000', '$3,300,000']);
    expect(card.textContent).not.toMatch(/\d[eE][+-]?\d/);
  });

  it('caps at five years and names the basis honestly on a pre-upgrade run', () => {
    outputsRef.value = withEngines({
      revenue: { years: Array.from({ length: 7 }, (_, i) => ({ year: i + 1, total_revenue: 10_000_000 + i })) },
      // Legacy rows: after-reserve `noi` only → the label must not claim "before".
      expense: { years: Array.from({ length: 7 }, (_, i) => ({ year: i + 1, noi: 2_000_000 + i })) },
    });
    render(<OverviewTab projectId="deal-uuid-1" />);
    const card = screen.getByTestId('overview-future-pl');
    expect(within(card).getByText('Future P&L · Years 1–5')).toBeInTheDocument();
    expect(futurePlCells('overview-future-pl-revenue')).toHaveLength(5);
    expect(within(card).queryByTestId('overview-future-pl-col-5')).toBeNull();
    expect(within(card).getByTestId('overview-future-pl-noi')).toHaveTextContent('basis unconfirmed');
  });

  it('with no revenue or expense output the card is a reasoned dash, not zeros', () => {
    outputsRef.value = withEngines({ expense: null });
    render(<OverviewTab projectId="deal-uuid-1" />);
    const card = screen.getByTestId('overview-future-pl');
    expect(within(card).getByText('Future P&L')).toBeInTheDocument();
    const empty = within(card).getByTestId('overview-future-pl-empty');
    expect(empty).toHaveTextContent('—');
    expect(empty).toHaveTextContent(/awaiting a model run/i);
    expect(within(card).queryByTestId('overview-future-pl-revenue')).toBeNull();
    expect(card.textContent).not.toContain('$');
  });

  it('"→ P&L" opens P&L → Future P&L (?tab=pl&sub=projections)', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    const link = screen.getByTestId('overview-future-pl-link');
    expect(link).toHaveTextContent(FUTURE_PL_LINK_LABEL);
    fireEvent.click(link);
    expect(nav.push).toHaveBeenCalledWith('/projects/deal-uuid-1?tab=pl&sub=projections');
  });
});

describe('OverviewTab — R-048 Existing brand vs Proposed brand (Sam decision 4)', () => {
  it('renders deal.brand as Existing brand and deal.proposed_brand as Proposed brand, read-only', () => {
    mockDealRef.deal = { ...mockDealRef.deal, brand: 'Kimpton', proposed_brand: 'Thompson Hotels' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    const property = screen.getByTestId('overview-section-property');
    expect(within(property).getByText('Existing brand')).toBeInTheDocument();
    expect(within(property).getByText('Proposed brand')).toBeInTheDocument();
    expect(within(property).queryByText('Brand')).toBeNull();
    expect(rowValue('Existing brand')).toBe('Kimpton');
    expect(rowValue('Proposed brand')).toBe('Thompson Hotels');

    // Read-only: the popover explains the value and offers no editor.
    fireEvent.click(within(property).getByText('Thompson Hotels'));
    const dialog = screen.getByRole('dialog', { name: /Where Proposed brand came from/i });
    expect(within(dialog).getByText(/never set or changed by a document/i)).toBeInTheDocument();
    expect(within(dialog).getByText(/Read-only on the Overview/)).toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: /Save|Override|Rename/ })).toBeNull();
    expect(updateSpy).not.toHaveBeenCalled();
  });

  it('empty Existing brand is a dash carrying the no_source refusal', async () => {
    mockDealRef.deal = { ...mockDealRef.deal, brand: null, proposed_brand: 'Thompson Hotels' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(rowValue('Existing brand')).toBe('—');
    const refusal = (rowFor('Existing brand').lastElementChild as HTMLElement).querySelector('[data-refused]') as HTMLElement;
    expect(refusal).toBeTruthy();
    expect(refusal.getAttribute('data-refused')).toBe('no_source');
    expect(refusal.getAttribute('aria-label')).toBe(REASONS.no_source.label);
    fireEvent.focus(refusal);
    expect(await screen.findByRole('tooltip')).toHaveTextContent(/Offering Memorandum/);
  });

  it('empty Proposed brand is a dash that says "None selected" (absent or null on older workers)', async () => {
    mockDealRef.deal = { ...mockDealRef.deal, brand: 'Kimpton' };
    delete (mockDealRef.deal as Record<string, unknown>).proposed_brand;
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(rowValue('Existing brand')).toBe('Kimpton');
    expect(rowValue('Proposed brand')).toBe('—');
    const refusal = (rowFor('Proposed brand').lastElementChild as HTMLElement).querySelector('[data-refused]') as HTMLElement;
    expect(refusal).toBeTruthy();
    fireEvent.focus(refusal);
    expect(await screen.findByRole('tooltip')).toHaveTextContent('None selected');
  });

  it('the development Project section carries the same two rows', () => {
    mockDealRef.deal = { ...mockDealRef.deal, deal_type: 'development', brand: null, proposed_brand: 'Thompson Hotels' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    const project = screen.getByTestId('overview-section-project');
    expect(within(project).getByText('Existing brand')).toBeInTheDocument();
    expect(within(project).getByText('Proposed brand')).toBeInTheDocument();
    expect(rowValue('Proposed brand')).toBe('Thompson Hotels');
  });
});

describe('OverviewTab — R-025 Operating Model on the Property rows', () => {
  it('shows the captured operating model as an analyst input', () => {
    mockDealRef.deal = { ...mockDealRef.deal, operating_model: 'brand_managed' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    const property = screen.getByTestId('overview-section-property');
    expect(within(property).getByText('Operating Model')).toBeInTheDocument();
    expect(rowValue('Operating Model')).toBe('Brand-managed / brand-operated');
  });

  it('is a dash saying it was not captured when absent (older workers)', async () => {
    delete (mockDealRef.deal as Record<string, unknown>).operating_model;
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(rowValue('Operating Model')).toBe('—');
    const refusal = (rowFor('Operating Model').lastElementChild as HTMLElement).querySelector('[data-refused]') as HTMLElement;
    expect(refusal).toBeTruthy();
    fireEvent.focus(refusal);
    expect(await screen.findByRole('tooltip')).toHaveTextContent('Not captured at deal creation');
  });
});

// ── R-049 — ONE target control: Target LIRR (levered IRR) + preset ───────
describe('OverviewTab — R-049 one Target LIRR control', () => {
  it('renders a single "Target LIRR (levered IRR)" control and no separate Returns Profile field', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(TARGET_LIRR_LABEL).toBe('Target LIRR (levered IRR)');
    expect(screen.getAllByText(TARGET_LIRR_LABEL)).toHaveLength(1);
    expect(screen.queryByText('Returns Profile')).not.toBeInTheDocument();
    expect(screen.queryByText('Target Levered IRR')).not.toBeInTheDocument();
    // The preset lives ON the target control (one combobox, one number input).
    const preset = screen.getByRole('combobox', { name: `${TARGET_LIRR_LABEL} preset` });
    expect(preset).toHaveValue('value-add');
    // FON-100 — Eshan's four bands, in order.
    expect(within(preset).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Core (5-10%)', 'Core Plus (7-12%)', 'Value Add (11-17%)', 'Opportunistic (18%+)',
    ]);
    expect(screen.getAllByRole('spinbutton', { name: `${TARGET_LIRR_LABEL} value` })).toHaveLength(1);
  });

  it('choosing a preset writes the return_profile tag AND fills target_irr in one PATCH (no re-run)', async () => {
    mockDealRef.deal = { ...mockDealRef.deal, target_irr: 0.16 };
    render(<OverviewTab projectId="deal-uuid-1" />);
    fireEvent.change(screen.getByRole('combobox', { name: `${TARGET_LIRR_LABEL} preset` }), { target: { value: 'core' } });
    await waitFor(() => expect(updateSpy).toHaveBeenCalledTimes(1));
    // Core 5–10% → midpoint 7.5%.
    expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', { return_profile: 'core', target_irr: 0.075 });
    expect(engineRunSpy).not.toHaveBeenCalled();
  });

  it('FON-100 — Core Plus (7–12%) is a preset too and fills its midpoint (9.5%) only on an explicit pick', async () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(updateSpy).not.toHaveBeenCalled(); // nothing auto-fills a target
    fireEvent.change(screen.getByRole('combobox', { name: `${TARGET_LIRR_LABEL} preset` }), { target: { value: 'core-plus' } });
    await waitFor(() => expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', { return_profile: 'core-plus', target_irr: 0.095 }));
    expect(engineRunSpy).not.toHaveBeenCalled();
  });

  it('FON-100 — a legacy stored profile id keeps resolving and its band is offered as the explicit action', () => {
    mockDealRef.deal = { ...mockDealRef.deal, return_profile: 'core' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.getByRole('combobox', { name: `${TARGET_LIRR_LABEL} preset` })).toHaveValue('core');
    expect(screen.getByRole('button', { name: 'Use profile midpoint (7.5%)' })).toBeInTheDocument();
  });

  it('an open band preset (Opportunistic 18%+) fills its floor', async () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    fireEvent.change(screen.getByRole('combobox', { name: `${TARGET_LIRR_LABEL} preset` }), { target: { value: 'opportunistic' } });
    await waitFor(() => expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', { return_profile: 'opportunistic', target_irr: 0.18 }));
  });

  it('the analyst can still edit the number after a preset (writes target_irr only)', async () => {
    mockDealRef.deal = { ...mockDealRef.deal, return_profile: 'core', target_irr: 0.1 };
    render(<OverviewTab projectId="deal-uuid-1" />);
    const irr = screen.getByRole('spinbutton', { name: `${TARGET_LIRR_LABEL} value` });
    expect(irr).toHaveValue(10);
    fireEvent.change(irr, { target: { value: '11.5' } });
    fireEvent.blur(irr);
    await waitFor(() => expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', { target_irr: 0.115 }));
  });
});

// ── R-050 — Target Stabilized Yield on Cost ──────────────────────────────
describe('OverviewTab — R-050 Target Stabilized Yield on Cost', () => {
  /** OUTPUTS plus a published stabilization block: stabilized Cash NOI $4.3M (after
   *  the FF&E reserve; $4.8M before it — FON-82 reads the after-reserve figure) over
   *  the fixture's $43.0M total capital → a 10.00% stabilized yield on cost. */
  const withStab = (): EngineOutputsResponse => {
    const base = OUTPUTS as unknown as { engines: Record<string, { outputs: Record<string, unknown> }> };
    return {
      ...OUTPUTS,
      engines: {
        ...base.engines,
        expense: {
          ...base.engines.expense,
          outputs: {
            ...base.engines.expense.outputs,
            stabilization: { stabilized_year_index: 0, stabilized_year: 1, stabilized_noi_before_reserve: 4_800_000, stabilized_cash_noi: 4_300_000 },
          },
        },
      },
    } as unknown as EngineOutputsResponse;
  };

  it('saving the target persists field_overrides.target_stabilized_yoc (no note, no re-run)', async () => {
    mockDealRef.deal = { ...mockDealRef.deal, field_overrides: { 'property_overview.name': { value: 'Keep me' } } };
    render(<OverviewTab projectId="deal-uuid-1" />);
    const input = screen.getByRole('spinbutton', { name: `${TARGET_YOC_LABEL} value` });
    expect(input).toHaveValue(null);
    fireEvent.change(input, { target: { value: '9.5' } });
    fireEvent.blur(input);
    await waitFor(() => expect(updateSpy).toHaveBeenCalledTimes(1));
    expect(TARGET_YOC_KEY).toBe('target_stabilized_yoc');
    expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', {
      field_overrides: { 'property_overview.name': { value: 'Keep me' }, target_stabilized_yoc: { value: 0.095 } },
    });
    expect(engineRunSpy).not.toHaveBeenCalled();
  });

  it('reads the saved target back and clearing it deletes the key', async () => {
    mockDealRef.deal = { ...mockDealRef.deal, field_overrides: { target_stabilized_yoc: { value: 0.09 } } };
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.getByRole('spinbutton', { name: `${TARGET_YOC_LABEL} value` })).toHaveValue(9);
    expect(screen.getByTestId('yoc-target')).toHaveTextContent('9.00%');
    fireEvent.click(screen.getByRole('button', { name: `Clear ${TARGET_YOC_LABEL}` }));
    await waitFor(() => expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', { field_overrides: {} }));
  });

  it('with no stabilized year the actual is "—" and the badge never claims a pass', () => {
    mockDealRef.deal = { ...mockDealRef.deal, field_overrides: { target_stabilized_yoc: { value: 0.09 } } };
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.getByTestId('yoc-actual')).toHaveTextContent('—');
    expect(screen.getByTestId('yoc-status')).toHaveTextContent('Pending');
  });

  it('compares the derived stabilized yield on cost to the target: Pass at/above, Short below', () => {
    outputsRef.value = withStab();
    mockDealRef.deal = { ...mockDealRef.deal, field_overrides: { target_stabilized_yoc: { value: 0.09 } } };
    const { rerender } = render(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.getByTestId('yoc-actual')).toHaveTextContent('10.00%');
    expect(screen.getByTestId('yoc-status')).toHaveTextContent('Pass');

    mockDealRef.deal = { ...mockDealRef.deal, field_overrides: { target_stabilized_yoc: { value: 0.11 } } };
    rerender(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.getByTestId('yoc-status')).toHaveTextContent('Short');
  });

  it('no target → "No target set", the actual still shown', () => {
    outputsRef.value = withStab();
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.getByTestId('yoc-target')).toHaveTextContent('—');
    expect(screen.getByTestId('yoc-status')).toHaveTextContent('No target set');
  });
});

// ─────────────────────────────────────────────────────────────────────────
// Tester round R-061 (Returns folded into Overview) · R-051 (Asking vs Bidding)
// ─────────────────────────────────────────────────────────────────────────

const ASK_BID_BASE = {
  deal_id: 'deal-uuid-1',
  target_irr: 0.15,
  model_purchase_price: 34_000_000,
  model_price_source: 'deal_row',
  om_asking_price: null,
  asking_price_source: 'model_purchase_price',
  asking_price_label: 'Deal record purchase price',
  asking_is_model_price: true,
  asking: {
    purchase_price: 34_000_000, price_per_key: 257_576, total_capitalization: 43_000_000, equity: 17_000_000,
    renovation: 4_620_000, levered_irr: 0.198, unlevered_irr: 0.142, equity_multiple: 2.1,
  },
  bidding: {
    purchase_price: 39_500_000, price_per_key: 299_242, total_capitalization: 48_500_000, equity: 22_500_000,
    renovation: 4_620_000, levered_irr: 0.1502, unlevered_irr: 0.121, equity_multiple: 1.8,
  },
  bid_status: 'converged',
  bid_message: null,
  bid_vs_asking: 5_500_000,
  rooms: 132,
};

describe('OverviewTab — R-061 the Returns section lives on Overview', () => {
  it('renders the former Returns tab content as a section at the foot of Overview', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    const section = screen.getByTestId('overview-returns');
    expect(section.id).toBe('overview-returns');
    // The three views keep their names; Summary is open by default.
    for (const v of ['Returns Summary', 'Sensitivities', 'Pricing']) {
      expect(within(section).getByText(v)).toBeInTheDocument();
    }
    expect(within(section).getByText('Equity Multiple')).toBeInTheDocument();
    expect(within(section).getByText('Exit Assumptions')).toBeInTheDocument();
    expect(within(section).getByText('Return Bridge')).toBeInTheDocument();
    // It sits after every deal-type section.
    expect(precedes(screen.getByTestId('overview-section-transaction-timeline'), section)).toBe(true);
  });

  it('opens the requested view and scrolls to it on ?sub=sensitivities (a redirected ?tab=returns link)', () => {
    const spy = vi.fn();
    const orig = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = spy;
    try {
      nav.params = new URLSearchParams('tab=overview&sub=sensitivities');
      render(<OverviewTab projectId="deal-uuid-1" />);
      const section = screen.getByTestId('overview-returns');
      expect(within(section).getByText('Live Assumptions')).toBeInTheDocument();
      expect(spy).toHaveBeenCalled();
    } finally {
      Element.prototype.scrollIntoView = orig;
    }
  });

  it('does not scroll to Returns on a plain Overview visit', () => {
    const spy = vi.fn();
    const orig = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = spy;
    try {
      render(<OverviewTab projectId="deal-uuid-1" />);
      expect(spy).not.toHaveBeenCalled();
    } finally {
      Element.prototype.scrollIntoView = orig;
    }
  });

  it('shows a reasoned placeholder (no numbers) when the returns engine has not run', () => {
    outputsRef.value = withReturns({ levered_irr: undefined });
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.getByTestId('overview-returns-unavailable')).toHaveTextContent(/Returns engine unavailable/);
  });
});

describe('OverviewTab — R-051 Asking vs Bidding price', () => {
  it('labels two comparable sets; with no Target LIRR the Bidding set says "Set Target LIRR to solve" and shows no numbers', async () => {
    askBidRef.value = {
      ...ASK_BID_BASE, target_irr: null, bid_status: 'no_target', bid_message: 'Set Target LIRR to solve',
      bidding: { purchase_price: null, price_per_key: null, total_capitalization: null, equity: null, renovation: null, levered_irr: null, unlevered_irr: null, equity_multiple: null },
      bid_vs_asking: null,
    };
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(within(screen.getByTestId('overview-asking-set')).getByText('Asking price')).toBeInTheDocument();
    expect(within(screen.getByTestId('overview-bidding-set')).getByText('Bidding price')).toBeInTheDocument();
    const pending = screen.getByTestId('overview-bid-pending');
    expect(pending).toHaveTextContent('Set Target LIRR to solve');
    expect(pending.textContent).not.toMatch(/\$|%/);
    expect(screen.queryByTestId('overview-kpis-bid')).toBeNull();
    // The Asking set is the canonical run.
    expect(within(screen.getByTestId('overview-kpi-purchase-price')).getByText('$34.00M')).toBeInTheDocument();
    await waitFor(() => expect(within(screen.getByTestId('overview-asking-set')).getByText(/Deal record purchase price/)).toBeInTheDocument());
  });

  it('renders the solved bid on the same tile labels as the Asking set', async () => {
    mockDealRef.deal = { ...mockDealRef.deal, target_irr: 0.15 };
    askBidRef.value = ASK_BID_BASE;
    render(<OverviewTab projectId="deal-uuid-1" />);
    const bid = await screen.findByTestId('overview-kpis-bid');
    const askLabels = Array.from(screen.getByTestId('overview-kpis').children).map((t) => t.querySelector('[data-kpi-label]')?.textContent);
    const bidLabels = Array.from(bid.children).map((t) => t.querySelector('[data-kpi-label]')?.textContent);
    expect(bidLabels).toEqual(askLabels);
    expect(within(screen.getByTestId('overview-bid-kpi-purchase-price')).getByText('$39.50M')).toBeInTheDocument();
    expect(within(screen.getByTestId('overview-bid-kpi-total-capitalization')).getByText('$48.50M')).toBeInTheDocument();
    expect(within(screen.getByTestId('overview-bid-kpi-levered-irr')).getByText('15.0%')).toBeInTheDocument();
    expect(within(screen.getByTestId('overview-bid-kpi-unlevered-irr')).getByText('12.1%')).toBeInTheDocument();
    // Price-invariant: renovation reads the same in both sets.
    expect(within(screen.getByTestId('overview-bid-kpi-renovation')).getByText('$4.62M')).toBeInTheDocument();
    expect(within(screen.getByTestId('overview-bidding-set')).getByText(/Solved backward to the 15\.0% Target LIRR/)).toBeInTheDocument();
  });

  it('re-prices the Asking set at the OM asking price when it differs from the modeled price', async () => {
    askBidRef.value = {
      ...ASK_BID_BASE,
      om_asking_price: 36_000_000,
      asking_price_source: 'om_asking_price',
      asking_price_label: 'OM asking price',
      asking_is_model_price: false,
      asking: { ...ASK_BID_BASE.asking, purchase_price: 36_000_000, total_capitalization: 45_000_000, levered_irr: 0.181 },
    };
    render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(within(screen.getByTestId('overview-kpi-purchase-price')).getByText('$36.00M')).toBeInTheDocument());
    expect(within(screen.getByTestId('overview-kpi-levered-irr')).getByText('18.1%')).toBeInTheDocument();
    expect(within(screen.getByTestId('overview-asking-set')).getByText('OM asking price · re-priced from the modeled $34.00M, with the loan and equity re-sized')).toBeInTheDocument();
    // The loan and equity ARE re-sized at the asking price: never "all else held".
    expect(screen.getByTestId('overview-asking-set')).not.toHaveTextContent('all else held');
  });

  it('a development deal keeps its single KPI set and never asks for a bid', () => {
    mockDealRef.deal = { ...mockDealRef.deal, deal_type: 'development' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.queryByTestId('overview-price-sets')).toBeNull();
    expect(askBidSpy).not.toHaveBeenCalled();
  });
});

// ── FON-98 — stabilization anchor: reopening / opening date ──────────────
describe('OverviewTab — FON-98 stabilization anchor (reopening / opening date)', () => {
  /** OUTPUTS with a published stabilization block. */
  const withStabBlock = (block: Record<string, unknown>): EngineOutputsResponse => {
    const base = OUTPUTS as unknown as { engines: Record<string, { outputs: Record<string, unknown> }> };
    return {
      ...OUTPUTS,
      engines: {
        ...base.engines,
        expense: {
          ...base.engines.expense,
          outputs: { ...base.engines.expense.outputs, stabilization: { stabilized_noi_before_reserve: 4_800_000, stabilized_cash_noi: 4_300_000, ...block } },
        },
      },
    } as unknown as EngineOutputsResponse;
  };

  it('names the anchor in use — "Year 3 after reopening (Mar 2027)" — when the worker anchored on the reopening', () => {
    outputsRef.value = withStabBlock({
      stabilized_year_index: 5, stabilized_year: 6, source: 'default_year_3_reopening', anchor: 'reopening',
      default_year: 3, clamped: false, reopening_date: '2027-03-15',
    });
    mockDealRef.deal = { ...mockDealRef.deal, reopening_date: '2027-03-15' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(rowValue('Stabilization Anchor')).toBe('Year 3 after reopening (Mar 2027)');
    expect(rowValue('Stabilization Year')).toBe('Year 6 — Year 3 after reopening (Mar 2027) (default)');
    // The editor echoes the anchor the run resolved.
    expect(screen.getByTestId('reopening-date-field')).toHaveTextContent('Year 3 after reopening (Mar 2027)');
    expect(screen.getByLabelText('Reopening / opening date')).toHaveValue('2027-03-15');
  });

  it('reads "Year 3 after close" with no reopening date', () => {
    outputsRef.value = withStabBlock({
      stabilized_year_index: 2, stabilized_year: 3, source: 'default_year_3', anchor: 'acquisition_close', default_year: 3, clamped: false,
    });
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(rowValue('Stabilization Anchor')).toBe('Year 3 after close');
    expect(rowValue('Stabilization Year')).toBe('Year 3 after close (default)');
    expect(screen.getByLabelText('Reopening / opening date')).toHaveValue('');
  });

  it('a reopening date the worker could not place keeps the close anchor and says why', () => {
    outputsRef.value = withStabBlock({
      stabilized_year_index: 2, stabilized_year: 3, source: 'default_year_3', anchor: 'acquisition_close', default_year: 3,
      clamped: false, reopening_date: '2027-03-15', anchor_fallback_reason: 'no_close_date',
    });
    mockDealRef.deal = { ...mockDealRef.deal, reopening_date: '2027-03-15' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(rowValue('Stabilization Anchor')).toBe('Year 3 after close');
    expect(screen.getByTestId('reopening-date-field')).toHaveTextContent(
      /could not be placed on the projection because the deal has no acquisition close date/,
    );
  });

  it('saving a changed date asks why, then PATCHes deals.reopening_date with reopening_date_note (review I-6)', async () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    const input = screen.getByLabelText('Reopening / opening date');
    fireEvent.change(input, { target: { value: '2027-03-15' } });
    fireEvent.blur(input);
    // The date moves the default stabilization year, which ends the topline
    // ramp — nothing is written until the analyst says why.
    expect(updateSpy).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText('Reopening date — override justification'), {
      target: { value: 'PIP closes the hotel Q1 2027' },
    });
    fireEvent.click(within(screen.getByTestId('reopening-date-field')).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(updateSpy).toHaveBeenCalledTimes(1));
    expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', {
      reopening_date: '2027-03-15',
      reopening_date_note: 'PIP closes the hotel Q1 2027',
    });
    // A second Save / stray blur while the PATCH is in flight (the deal has not
    // refreshed yet, so the prop still reads blank) must not send it again.
    fireEvent.click(within(screen.getByTestId('reopening-date-field')).getByRole('button', { name: 'Save' }));
    fireEvent.blur(screen.getByLabelText('Reopening / opening date'));
    await new Promise((r) => setTimeout(r, 0));
    expect(updateSpy).toHaveBeenCalledTimes(1);
  });

  it('Save without a justification writes nothing; Cancel restores the saved date', async () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    const input = screen.getByLabelText('Reopening / opening date') as HTMLInputElement;
    input.focus();
    fireEvent.change(input, { target: { value: '2027-03-15' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    const field = screen.getByTestId('reopening-date-field');
    fireEvent.click(within(field).getByRole('button', { name: 'Save' }));
    await new Promise((r) => setTimeout(r, 0));
    expect(updateSpy).not.toHaveBeenCalled();
    fireEvent.click(within(field).getByRole('button', { name: 'Cancel' }));
    expect((screen.getByLabelText('Reopening / opening date') as HTMLInputElement).value).toBe('');
    expect(screen.queryByLabelText('Reopening date — override justification')).not.toBeInTheDocument();
  });

  it('× asks why, then clears the date (writes null) so the default returns to Year 3 after close', async () => {
    mockDealRef.deal = { ...mockDealRef.deal, reopening_date: '2027-03-15' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    fireEvent.click(screen.getByRole('button', { name: 'Clear reopening / opening date' }));
    expect(updateSpy).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText('Reopening date — override justification'), {
      target: { value: 'Hotel stays open' },
    });
    fireEvent.click(within(screen.getByTestId('reopening-date-field')).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', {
      reopening_date: null, reopening_date_note: 'Hotel stays open',
    }));
  });

  it('a half-typed year is never a date, and undoing the edit closes the note row without a PATCH', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    const input = screen.getByLabelText('Reopening / opening date') as HTMLInputElement;
    fireEvent.change(input, { target: { value: '0002-03-15' } });
    fireEvent.blur(input);
    expect(input.value).toBe('');
    fireEvent.change(input, { target: { value: '2027-03-15' } });
    fireEvent.blur(input);
    fireEvent.change(input, { target: { value: '' } });
    fireEvent.change(screen.getByLabelText('Reopening date — override justification'), { target: { value: 'x' } });
    fireEvent.click(within(screen.getByTestId('reopening-date-field')).getByRole('button', { name: 'Save' }));
    expect(updateSpy).not.toHaveBeenCalled();
    expect(screen.queryByLabelText('Reopening date — override justification')).not.toBeInTheDocument();
  });

  it('a hotel not yet open shows no entry cap and points to yield on cost', () => {
    const base = OUTPUTS as unknown as { engines: Record<string, unknown> };
    outputsRef.value = {
      ...OUTPUTS,
      engines: { ...base.engines, revenue: { status: 'complete', outputs: { closed_months: 18 } } },
    } as unknown as EngineOutputsResponse;
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(rowValue(ENTRY_CAP_BARE_LABEL)).toBe('n/a, not yet open'); // F42: no figure → the bare label
    // Review 2026-11-28 (item 3) — the Entry NOI row reads "n/a, not yet open" too, and its
    // popover states the NOI definition alone: no basis is claimed for a figure that is not there.
    const label = 'Run-Rate / Entry NOI (before FF&E reserve)';
    expect(rowValue(label)).toBe(NOT_YET_OPEN);
    fireEvent.click(rowFor(label).lastElementChild as HTMLElement);
    const dialog = screen.getByRole('dialog', { name: /Where Run-Rate \/ Entry NOI \(before FF&E reserve\) came from/i }).textContent ?? '';
    expect(dialog).toContain('After property tax and insurance, before the FF&E reserve');
    expect(dialog).not.toContain(ENTRY_NOI_BASIS);
    expect(dialog).not.toContain(ENTRY_NOI_EARLIER_RUN_NOTE);
    expect(dialog).not.toContain(ENTRY_NOI_PROJECTED_NOTE);
    expect(screen.queryAllByText(ENTRY_NOI_BASIS, { exact: false })).toHaveLength(0);
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
    // Review pass 8 (F51): the cap's own popover states the not-yet-open refusal from the
    // shared constant (word for word with the worker), not the old inline sentence.
    const entry = screen.getByTestId('overview-section-entry-valuation');
    fireEvent.click(within(entry).getByText(ENTRY_CAP_BARE_LABEL));
    const capDialog = screen.getByRole('dialog', { name: whereFrom(ENTRY_CAP_BARE_LABEL) }).textContent ?? '';
    expect(capDialog).toContain(`${ENTRY_CAP_NOT_YET_OPEN_DEFINITION}. See Yield on Cost on Returns.`);
    expect(ENTRY_CAP_NOT_YET_OPEN_DEFINITION).toBe('Closed at purchase: no entry NOI to quote a cap on');
    expect(capDialog).not.toContain('earns nothing at purchase');
    outputsRef.value = OUTPUTS;
  });

  it('THE RULE on the Overview rows — closed + dated T-12 + earlier run: "(earlier run)" labels, the refusal as the cap sub, the earlier-run note on the figure', () => {
    const base = OUTPUTS as unknown as { engines: Record<string, { outputs: Record<string, unknown> }> };
    outputsRef.value = {
      ...OUTPUTS,
      engines: {
        ...base.engines,
        revenue: { status: 'complete', outputs: { closed_months: 6 } },
        expense: { ...base.engines.expense, outputs: { ...base.engines.expense.outputs, run_rate_noi_at_entry: 3_400_000, t12_period_end: '2025-03-31', t12_months_before_close: 14 } },
      },
    } as unknown as EngineOutputsResponse;
    render(<OverviewTab projectId="deal-uuid-1" />);
    const na = 'n/a, T-12 ends Mar 2025, 14 months before close';
    expect(rowValue(ENTRY_CAP_EARLIER_RUN_LABEL)).toBe(na); // rule (a): the cap's label follows the figure's basis
    expect(rowValue('Run-Rate / Entry NOI (before FF&E reserve)')).toBe('$3,400,000'); // the figure stays (rule a)
    // Rule (b): the cap's label-sub is the refusal — not the earlier-run sub, not the formula.
    expect(screen.getAllByTestId('overview-row-label-sub').map((el) => el.textContent)).toEqual([
      'After property tax and insurance, before the FF&E reserve', ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION, IN_PLACE_CAP_SUB,
    ]);
    expect(screen.queryAllByText(ENTRY_NOI_BASIS, { exact: false })).toHaveLength(0);
    // The cap popover names its input as the earlier run's figure (rule a) and leads with the refusal.
    const entry = screen.getByTestId('overview-section-entry-valuation');
    fireEvent.click(within(entry).getByText(ENTRY_CAP_EARLIER_RUN_LABEL));
    let dialog = screen.getByRole('dialog', { name: whereFrom(ENTRY_CAP_EARLIER_RUN_LABEL) }).textContent ?? '';
    expect(dialog).toContain(ENTRY_NOI_EARLIER_RUN_LABEL);
    // Review pass 8 (F51): the sub is built from the shared constant (word for word with the worker), not re-typed.
    expect(dialog).toContain(`${ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION} (T-12 ends Mar 2025, 14 months before close). See Yield on Cost on Returns.`);
    expect(ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION).toBe('The T-12 is out of date for an entry cap'); // QA round 6: one name
    expect(dialog).not.toContain(ENTRY_NOI_BASIS);
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
    cleanup();
    // The figure's own popover: the earlier-run note (rule a), untouched by the refusal.
    render(<OverviewTab projectId="deal-uuid-1" />);
    const label = 'Run-Rate / Entry NOI (before FF&E reserve)';
    fireEvent.click(rowFor(label).lastElementChild as HTMLElement);
    dialog = screen.getByRole('dialog', { name: /Where Run-Rate \/ Entry NOI \(before FF&E reserve\) came from/i }).textContent ?? '';
    expect(dialog).toContain(ENTRY_NOI_EARLIER_RUN_NOTE);
    expect(dialog).not.toContain(ENTRY_NOI_BASIS);
    outputsRef.value = OUTPUTS;
  });

  it('THE RULE on the Overview rows — closed + no price + stamped figure: the cap is refused for the price, the figure keeps its basis', () => {
    const base = OUTPUTS as unknown as { engines: Record<string, { outputs: Record<string, unknown> }> };
    const capital = { ...base.engines.capital.outputs } as Record<string, unknown>;
    delete capital.purchase_price;
    delete capital.price_per_key;
    capital.uses = (capital.uses as Array<{ label: string }>).filter((u) => !/purchase/i.test(u.label));
    outputsRef.value = {
      ...OUTPUTS,
      engines: {
        ...base.engines,
        capital: { ...base.engines.capital, outputs: capital },
        revenue: { status: 'complete', outputs: { closed_months: 6 } },
        expense: { ...base.engines.expense, outputs: { ...base.engines.expense.outputs, run_rate_noi_at_entry: 3_400_000, run_rate_noi_basis: ENTRY_NOI_BASIS_STAMP } },
      },
    } as unknown as EngineOutputsResponse;
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(rowValue(ENTRY_CAP_LABEL)).toBe(NO_PRICE_NA); // rule (c): its own reason, never "not yet open"
    expect(rowValue('Run-Rate / Entry NOI (before FF&E reserve)')).toBe('$3,400,000');
    expect(screen.getAllByTestId('overview-row-label-sub').map((el) => el.textContent)).toEqual([
      'After property tax and insurance, before the FF&E reserve', ENTRY_CAP_NO_PRICE_DEFINITION, IN_PLACE_CAP_SUB,
    ]);
    expect(screen.queryByText(NOT_YET_OPEN)).toBeNull();
    // The figure's note is its basis (rule a), refused cap or not.
    const label = 'Run-Rate / Entry NOI (before FF&E reserve)';
    fireEvent.click(rowFor(label).lastElementChild as HTMLElement);
    const dialog = screen.getByRole('dialog', { name: /Where Run-Rate \/ Entry NOI \(before FF&E reserve\) came from/i }).textContent ?? '';
    expect(dialog).toContain(ENTRY_NOI_BASIS);
    outputsRef.value = OUTPUTS;
  });

  it('a closed hotel quotes the cap on its entry NOI, not on the closed Year 1 (FON-122)', () => {
    expect(closedAtEntry(9, 4_000_000, 50_000_000, '2025-06-30', 3, null, ENTRY_NOI_BASIS_STAMP)).toEqual({
      closed: true, entryNoi: 4_000_000, cap: 0.08, outOfDate: undefined, notYetOpen: false, na: undefined, normalized: true, entryBasis: 'held_index', noPrice: false,
    });
    // An undated current T-12 says nothing about staleness: the cap reads.
    expect(closedAtEntry(9, 4_000_000, 50_000_000).cap).toBe(0.08);
    // "n/a, not yet open" only when no entry NOI can be built at all.
    expect(closedAtEntry(9, null, 50_000_000)).toMatchObject({ notYetOpen: true, na: NOT_YET_OPEN, cap: undefined });
  });

  it('every deal prefers the undisplaced entry NOI; it is "normalized" only when it differs from Year 1 (FON-122, Sam 2026-11-23)', () => {
    // An open, displaced deal: the entry NOI is Year 1 with the displacement taken out.
    expect(closedAtEntry(0, 4_000_000, 50_000_000, null, null, 3_500_000, ENTRY_NOI_BASIS_STAMP)).toEqual({
      closed: false, entryNoi: 4_000_000, cap: 0.08, outOfDate: undefined, notYetOpen: false, na: undefined, normalized: true, entryBasis: 'held_index', noPrice: false,
    });
    // Nothing suppressed Year 1: the same figure, nothing to say about it.
    expect(closedAtEntry(0, 4_000_000, 50_000_000, null, null, 4_000_000, ENTRY_NOI_BASIS_STAMP)).toMatchObject({ cap: 0.08, normalized: false, entryBasis: 'held_index' });
    // A run before the rule (no entry NOI on an open hotel): the caller falls back to Year 1.
    expect(closedAtEntry(0, null, 50_000_000, null, null, 4_000_000)).toEqual({
      closed: false, entryNoi: undefined, cap: undefined, outOfDate: undefined, notYetOpen: false, na: undefined, normalized: false, entryBasis: 'projected', noPrice: false,
    });
    // Fix 2026-11-28 — the same entry NOI WITHOUT the engine's stamp is an earlier run's: the cap is
    // struck on it (the figure is what it is) but nothing is "normalized" and no basis is claimed.
    expect(closedAtEntry(0, 4_000_000, 50_000_000, null, null, 3_500_000)).toMatchObject({ cap: 0.08, normalized: false, entryBasis: 'earlier_run' });
    expect(closedAtEntry(0, 4_000_000, 50_000_000, null, null, 3_500_000, 'some_other_stamp')).toMatchObject({ entryBasis: 'earlier_run' });
    expect(closedAtEntry(9, 4_000_000, 50_000_000, '2025-06-30', 3)).toMatchObject({ cap: 0.08, normalized: false, entryBasis: 'earlier_run' });
    expect(closedAtEntry(9, null, 50_000_000)).toMatchObject({ entryBasis: 'closed' });
    expect(ENTRY_NOI_BASIS_STAMP).toBe('year1_t12_index');
  });

  it('THE RULE (2026-11-28) — closedAtEntry over {stamped, unstamped, none} × {open, closed, closed + dated T-12, closed + no price}', () => {
    const S = ENTRY_NOI_BASIS_STAMP;
    const dated = ['2025-03-31', 14] as const;
    const cases: Array<[string, ReturnType<typeof closedAtEntry>, Partial<ReturnType<typeof closedAtEntry>>, string | null, string | null, string]> = [
      // name, result, expected flags, figure note (rule a), cap sub (rule b), cap input label (rule a)
      ['stamped open', closedAtEntry(0, 4e6, 5e7, null, null, 3.5e6, S), { entryBasis: 'held_index', cap: 0.08, noPrice: false, notYetOpen: false, na: undefined }, ENTRY_NOI_BASIS, null, 'Entry NOI'],
      ['stamped closed ok', closedAtEntry(9, 4e6, 5e7, null, null, null, S), { entryBasis: 'held_index', cap: 0.08, normalized: true, na: undefined }, ENTRY_NOI_BASIS, null, 'Entry NOI'],
      ['stamped closed dated', closedAtEntry(9, 4e6, 5e7, ...dated, null, S), { entryBasis: 'held_index', cap: undefined, na: 'n/a, T-12 ends Mar 2025, 14 months before close', noPrice: false }, ENTRY_NOI_BASIS, ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION, 'Entry NOI'],
      ['stamped closed no price', closedAtEntry(9, 4e6, null, null, null, null, S), { entryBasis: 'held_index', cap: undefined, noPrice: true, notYetOpen: false, na: NO_PRICE_NA }, ENTRY_NOI_BASIS, ENTRY_CAP_NO_PRICE_DEFINITION, 'Entry NOI'],
      ['unstamped open', closedAtEntry(0, 4e6, 5e7, null, null, 3.5e6), { entryBasis: 'earlier_run', cap: 0.08, normalized: false }, ENTRY_NOI_EARLIER_RUN_NOTE, ENTRY_CAP_EARLIER_RUN_SUB, ENTRY_NOI_EARLIER_RUN_LABEL],
      ['unstamped closed ok', closedAtEntry(9, 4e6, 5e7), { entryBasis: 'earlier_run', cap: 0.08, normalized: false }, ENTRY_NOI_EARLIER_RUN_NOTE, ENTRY_CAP_EARLIER_RUN_SUB, ENTRY_NOI_EARLIER_RUN_LABEL],
      ['unstamped closed dated', closedAtEntry(9, 4e6, 5e7, ...dated), { entryBasis: 'earlier_run', na: 'n/a, T-12 ends Mar 2025, 14 months before close' }, ENTRY_NOI_EARLIER_RUN_NOTE, ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION, ENTRY_NOI_EARLIER_RUN_LABEL],
      ['unstamped closed no price', closedAtEntry(9, 4e6, 0), { entryBasis: 'earlier_run', noPrice: true, na: NO_PRICE_NA }, ENTRY_NOI_EARLIER_RUN_NOTE, ENTRY_CAP_NO_PRICE_DEFINITION, ENTRY_NOI_EARLIER_RUN_LABEL],
      ['no figure open', closedAtEntry(0, null, 5e7, null, null, 4e6), { entryBasis: 'projected', cap: undefined, notYetOpen: false, noPrice: false }, ENTRY_NOI_PROJECTED_NOTE, ENTRY_CAP_PROJECTED_SUB, ENTRY_NOI_PROJECTED_LABEL],
      ['no figure closed', closedAtEntry(9, null, 5e7), { entryBasis: 'closed', notYetOpen: true, na: NOT_YET_OPEN, noPrice: false }, null, 'Closed at purchase: no entry NOI to quote a cap on', 'Entry NOI'],
      ['no figure closed dated', closedAtEntry(9, null, 5e7, ...dated), { entryBasis: 'closed', notYetOpen: false, na: 'n/a, T-12 ends Mar 2025, 14 months before close' }, null, ENTRY_CAP_T12_OUT_OF_DATE_DEFINITION, 'Entry NOI'],
      ['no figure closed no price', closedAtEntry(9, null, null), { entryBasis: 'closed', notYetOpen: true, noPrice: false, na: NOT_YET_OPEN }, null, 'Closed at purchase: no entry NOI to quote a cap on', 'Entry NOI'],
    ];
    for (const [name, result, flags, note, sub, input] of cases) {
      expect(result, name).toMatchObject(flags);
      expect(entryNoiNote(result), name).toBe(note);
      expect(entryCapSub(result), name).toBe(sub);
      expect(entryNoiInputLabel(result), name).toBe(input);
    }
    // Rule (c): "not yet open" is never said of a figure; a figure with no price is its own refusal.
    expect(closedAtEntry(9, 4e6, null, null, null, null, S).notYetOpen).toBe(false);
    expect(closedAtEntry(0, 4e6, null, null, null, null, S)).toMatchObject({ noPrice: true, na: undefined }); // open: the reasoned dash says it
    // The in-place cap: the T-12's own NOI before reserve ÷ price, nothing without both.
    expect(inPlaceCap(3_000_000, 50_000_000)).toBe(0.06);
    expect(inPlaceCap(null, 50_000_000)).toBeUndefined();
    expect(inPlaceCap(3_000_000, 0)).toBeUndefined();
    expect(inPlaceCap(3_000_000, undefined)).toBeUndefined();
  });

  it('renders the entry cap on the undisplaced Year 1 and the in-place (T-12) cap beside it; "—" without a T-12 NOI', () => {
    const base = OUTPUTS as unknown as { engines: Record<string, { outputs: Record<string, unknown> }> };
    outputsRef.value = {
      ...OUTPUTS,
      engines: {
        ...base.engines,
        // Year 1 is displaced ($3.1M); the entry NOI with the displacement out is $3.4M; the T-12 states $2.72M.
        expense: { ...base.engines.expense, outputs: { ...base.engines.expense.outputs, run_rate_noi_at_entry: 3_400_000, run_rate_noi_basis: ENTRY_NOI_BASIS_STAMP, t12_ebitda: 2_720_000 } },
      },
    } as unknown as EngineOutputsResponse;
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(rowValue('Run-Rate / Entry NOI (before FF&E reserve)')).toBe('$3,400,000');
    // QA round 6 (F42) — the live-b67 shape (an entry NOI stamped `held_index`): the row is
    // called exactly ENTRY_CAP_LABEL, the one name the memo tile, the PDF and the workbook
    // print; "Entry Cap Rate" is gone from the page.
    expect(ENTRY_CAP_LABEL).toBe('Entry Cap (Year 1, undisplaced)');
    expect(rowValue(ENTRY_CAP_LABEL)).toBe('10.00%'); // 3.4M ÷ 34M, not 3.1M ÷ 34M
    expect(screen.queryByText('Entry Cap Rate')).toBeNull();
    expect(screen.queryByText(/Going-In/i)).toBeNull();
    expect(rowValue(IN_PLACE_CAP_LABEL)).toBe('8.00%'); // 2.72M ÷ 34M
    expect(screen.getByText(IN_PLACE_CAP_SUB)).toBeInTheDocument();
    expect(screen.getByText(ENTRY_CAP_SUB)).toBeInTheDocument();
    cleanup();

    // No T-12 NOI before reserve on the basis statement: a dash, never a derived figure.
    outputsRef.value = {
      ...OUTPUTS,
      engines: {
        ...base.engines,
        expense: { ...base.engines.expense, outputs: { ...base.engines.expense.outputs, run_rate_noi_at_entry: 3_100_000, run_rate_noi_basis: ENTRY_NOI_BASIS_STAMP } },
      },
    } as unknown as EngineOutputsResponse;
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(rowValue(ENTRY_CAP_LABEL)).toBe('9.12%'); // 3.1M ÷ 34M: nothing suppressed Year 1
    expect(rowValue(IN_PLACE_CAP_LABEL)).toBe('—');
    outputsRef.value = OUTPUTS;
  });

  it('a T-12 ending more than twelve months before the close is n/a with the date; exactly twelve still reads', () => {
    const stale = closedAtEntry(9, 4_000_000, 50_000_000, '2025-03-31', 14);
    expect(stale.outOfDate).toBe('T-12 ends Mar 2025, 14 months before close');
    expect(stale.na).toBe('n/a, T-12 ends Mar 2025, 14 months before close');
    expect(stale.cap).toBeUndefined();
    expect(stale.notYetOpen).toBe(false);
    expect(stale.entryNoi).toBe(4_000_000);
    // Boundary, same side as the worker: twelve is the newest full year a seller hands over at that close.
    expect(closedAtEntry(9, 4_000_000, 50_000_000, '2025-06-30', 12)).toMatchObject({ cap: 0.08, outOfDate: undefined, na: undefined });
    expect(t12OutOfDate('2025-06-30', 13)).toBe('T-12 ends Jun 2025, 13 months before close');
    expect(t12OutOfDate('2025-06-30', 12)).toBeUndefined();
    expect(t12OutOfDate(null, 13)).toBe('T-12 ends, 13 months before close');
    // An open hotel never carries the flag.
    expect(closedAtEntry(0, 4_000_000, 50_000_000, '2025-03-31', 14).na).toBeUndefined();
  });

  it('Tab on a changed date asks why, because Chrome keeps focus inside the input', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    const input = screen.getByLabelText('Reopening / opening date');
    fireEvent.change(input, { target: { value: '0002-03-15' } });
    fireEvent.keyDown(input, { key: 'Tab' });
    expect(screen.queryByLabelText('Reopening date — override justification')).not.toBeInTheDocument();
    fireEvent.change(input, { target: { value: '2027-03-15' } });
    fireEvent.keyDown(input, { key: 'Tab' });
    expect(screen.getByLabelText('Reopening date — override justification')).toBeInTheDocument();
  });

  it('re-saving the same date is a no-op (no PATCH)', () => {
    mockDealRef.deal = { ...mockDealRef.deal, reopening_date: '2027-03-15' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    const input = screen.getByLabelText('Reopening / opening date');
    fireEvent.change(input, { target: { value: '2027-03-15' } });
    fireEvent.blur(input);
    expect(updateSpy).not.toHaveBeenCalled();
  });
});

// ── Review I-5 — no Year-1 revenue basis ─────────────────────────────────
describe('OverviewTab — no Year-1 occupancy / ADR basis (review I-5)', () => {
  const message =
    'The deal has no Year-1 occupancy basis — no T-12, no STR or market benchmark and no analyst value sets it. Upload a T-12 or STR report, or enter Year-1 occupancy and ADR on the Future P&L, and run the model again — the model never substitutes a placeholder rate.';
  it('prints the worker’s message and saves the missing rate as a noted override, then re-runs', async () => {
    outputsRef.value = {
      ...OUTPUTS,
      failures: [{ engine: 'revenue', reason: 'no_revenue_basis', message, missing: ['starting_occupancy'] }],
    } as unknown as EngineOutputsResponse;
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.getByTestId('revenue-basis-message')).toHaveTextContent('Upload a T-12 or STR report, or enter Year-1 occupancy and ADR');
    expect(screen.queryByLabelText('Year-1 ADR ($)')).toBeNull();
    fireEvent.change(screen.getByLabelText('Year-1 occupancy (%)'), { target: { value: '68' } });
    fireEvent.change(screen.getByLabelText('Year-1 occupancy and ADR — override justification'), { target: { value: 'Operator budget' } });
    fireEvent.click(screen.getByTestId('revenue-basis-save'));
    await waitFor(() => expect(updateSpy).toHaveBeenCalledTimes(1));
    expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', {
      field_overrides: { starting_occupancy: { value: 0.68, note: 'Operator budget' } },
    });
  });

  it('no refusal → no entry', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.queryByTestId('revenue-basis-refusal')).toBeNull();
  });
});

// ── Sam #6 — Market / Submarket, editable after creation ─────────────────
describe('OverviewTab — Sam #6 Market / Submarket', () => {
  it('shows "—" for a deal with none and saves a typed market with no key (no re-run)', async () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    const field = screen.getByTestId('market-submarket-field');
    expect(within(field).getByTestId('market-value')).toHaveTextContent('—');
    expect(within(field).getByTestId('submarket-value')).toHaveTextContent('—');
    expect(within(field).getByTestId('market-source-line')).toHaveTextContent('Not set');
    fireEvent.click(within(field).getByRole('button', { name: 'Edit market and submarket' }));
    // The CoStar list is not available → public name-only fallback, labelled so.
    await waitFor(() =>
      expect(within(field).getByTestId('market-source-line')).toHaveTextContent('the CoStar market list is not available to this workspace'),
    );
    fireEvent.change(within(field).getByLabelText('Market'), { target: { value: '  Typed   Market ' } });
    fireEvent.change(within(field).getByLabelText('Submarket'), { target: { value: 'Riverfront' } });
    fireEvent.click(within(field).getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(updateSpy).toHaveBeenCalledTimes(1));
    expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', {
      market: 'Typed Market', str_market_id: null, submarket: 'Riverfront', submarket_id: null,
    });
    expect(engineRunSpy).not.toHaveBeenCalled();
  });

  it('renders a saved CoStar market / submarket by label — the key is never shown', () => {
    mockDealRef.deal = {
      ...mockDealRef.deal, market: 'Northhaven - TS USA', submarket: 'Riverside',
      str_market_id: 'costar:northhaven-ts-usa', submarket_id: 'costar:northhaven-ts-usa/riverside',
      market_source: 'om_exact_match',
    };
    render(<OverviewTab projectId="deal-uuid-1" />);
    const field = screen.getByTestId('market-submarket-field');
    expect(within(field).getByTestId('market-value')).toHaveTextContent('Northhaven - TS USA');
    expect(within(field).getByTestId('submarket-value')).toHaveTextContent('Riverside');
    const line = within(field).getByTestId('market-source-line');
    expect(line).toHaveTextContent('CoStar market · CoStar submarket of Northhaven - TS USA · matched from the Offering Memorandum');
    expect(line).not.toHaveTextContent('costar:');
    expect(line).not.toHaveTextContent('STR id');
  });

  it('labels a typed market as analyst-entered', () => {
    mockDealRef.deal = { ...mockDealRef.deal, market: 'Typed Market', submarket: null, str_market_id: null };
    render(<OverviewTab projectId="deal-uuid-1" />);
    const field = screen.getByTestId('market-submarket-field');
    expect(within(field).getByTestId('market-source-line')).toHaveTextContent('Analyst-entered · not in the CoStar list');
  });
});

// ── R-024 / Sam #1 — the Current flag never overwrites a stored positioning ──
describe('OverviewTab — Current flag vs stored positioning', () => {
  /** The two selects inside the Brand and Positioning control: [Current flag, Positioning]. */
  const selects = () => within(screen.getByTestId('brand-and-positioning')).getAllByRole('combobox');

  it('changing the Current flag on a deal with a stored tier writes ONLY the brand', async () => {
    mockDealRef.deal = { ...mockDealRef.deal, positioning: 'upscale' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    const [flag, tier] = selects();
    expect(tier).toHaveValue('upscale');
    fireEvent.change(flag, { target: { value: 'Hampton by Hilton' } });
    await waitFor(() => expect(updateSpy).toHaveBeenCalledTimes(1));
    expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', { brand: 'Hampton by Hilton' });
    expect(JSON.stringify(updateSpy.mock.calls)).not.toContain('positioning');
  });

  // Sam 2026-10-15 — the flag's STR scale is a SUGGESTION. The worker records
  // any tier this PATCH carries as the analyst's (`positioning_source =
  // 'analyst'`) and then blocks the OM's brand → STR-scale suggestion, so a
  // deal with no tier must stay at "Default" until the analyst selects one.
  it('a deal with no tier ("Default"): changing the flag writes ONLY the brand and shows the scale as a suggestion', async () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    const [flag, tier] = selects();
    expect(tier).toHaveValue('default');
    // Kimpton is the fixture's flag — its STR scale is offered, not written.
    expect(screen.getByTestId('positioning-suggestion')).toHaveTextContent('Kimpton Hotels & Restaurants suggests STR Upper Upscale');
    fireEvent.change(flag, { target: { value: 'Hampton by Hilton' } });
    await waitFor(() => expect(updateSpy).toHaveBeenCalledTimes(1));
    expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', { brand: 'Hampton by Hilton' });
    expect(JSON.stringify(updateSpy.mock.calls)).not.toContain('positioning');
  });

  it('"Use <scale>" on the suggestion is the explicit selection — it PATCHes positioning alone', async () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    fireEvent.click(screen.getByTestId('positioning-suggestion-apply'));
    // FON-107 — nothing is written until the prefilled, editable note is saved.
    expect(updateSpy).not.toHaveBeenCalled();
    const note = screen.getByTestId('positioning-note') as HTMLTextAreaElement;
    expect(note.value).toContain('Kimpton Hotels & Restaurants');
    fireEvent.click(screen.getByTestId('positioning-save'));
    await waitFor(() => expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', {
      positioning: 'upper-upscale',
      positioning_note: note.value.trim(),
    }));
  });

  it('a stored tier shows no suggestion line', () => {
    mockDealRef.deal = { ...mockDealRef.deal, positioning: 'upscale' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.queryByTestId('positioning-suggestion')).toBeNull();
  });

  it('the Positioning select still changes the tier explicitly', async () => {
    mockDealRef.deal = { ...mockDealRef.deal, positioning: 'upscale' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    fireEvent.change(selects()[1], { target: { value: 'luxury' } });
    // FON-107 — the choice waits for its justification.
    expect(updateSpy).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('positioning-save'));
    expect(updateSpy).not.toHaveBeenCalled();
    // Refused where the analyst is looking, and cleared once they start typing.
    expect(screen.getByTestId('positioning-note-error')).toHaveTextContent('Add a short note');
    fireEvent.change(screen.getByTestId('positioning-note'), { target: { value: 'Repositioned to a luxury flag.' } });
    expect(screen.queryByTestId('positioning-note-error')).toBeNull();
    fireEvent.click(screen.getByTestId('positioning-save'));
    await waitFor(() => expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', {
      positioning: 'luxury',
      positioning_note: 'Repositioned to a luxury flag.',
    }));
  });

  it('back to Default is a return to source and saves with no note', async () => {
    mockDealRef.deal = { ...mockDealRef.deal, positioning: 'upscale' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    fireEvent.change(selects()[1], { target: { value: 'default' } });
    await waitFor(() => expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', { positioning: 'default' }));
    expect(screen.queryByTestId('positioning-note')).toBeNull();
  });
});

describe('OverviewTab — Sam 2026-10-15 positioning source chip', () => {
  const OM_DEAL = {
    positioning: 'upper-upscale',
    positioning_source: 'om_brand_str_scale',
    positioning_source_detail: {
      document_id: 'doc-1', document_filename: 'Anglers OM.pdf', page: 7, doc_type: 'OM',
      om_brand: 'Kimpton', catalog_brand: 'Kimpton Hotels & Restaurants', str_scale: 'Upper Upscale',
      match: 'short_form',
    },
  };

  it('shows the OM brand → STR scale with its document and page beside Positioning', () => {
    mockDealRef.deal = { ...mockDealRef.deal, ...OM_DEAL };
    render(<OverviewTab projectId="deal-uuid-1" />);
    const box = screen.getByTestId('brand-and-positioning');
    const chip = within(box).getByTestId('positioning-source');
    expect(chip).toHaveAttribute('data-source', 'om_brand_str_scale');
    expect(chip).toHaveTextContent('From OM brand Kimpton → STR Upper Upscale (Anglers OM.pdf, p.7)');
    expect(within(box).getAllByRole('combobox')[1]).toHaveValue('upper-upscale');
  });

  it('choosing another tier overrides the OM, with a justification', async () => {
    mockDealRef.deal = { ...mockDealRef.deal, ...OM_DEAL };
    render(<OverviewTab projectId="deal-uuid-1" />);
    fireEvent.change(within(screen.getByTestId('brand-and-positioning')).getAllByRole('combobox')[1], { target: { value: 'luxury' } });
    fireEvent.change(screen.getByTestId('positioning-note'), { target: { value: 'Luxury after the re-flag.' } });
    fireEvent.click(screen.getByTestId('positioning-save'));
    await waitFor(() => expect(updateSpy).toHaveBeenCalledWith('deal-uuid-1', {
      positioning: 'luxury',
      positioning_note: 'Luxury after the re-flag.',
    }));
  });

  it('an analyst tier reads "Analyst"; Default shows no chip', () => {
    mockDealRef.deal = { ...mockDealRef.deal, positioning: 'luxury', positioning_source: 'analyst' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.getByTestId('positioning-source')).toHaveTextContent('Analyst');
    cleanup();
    mockDealRef.deal = { ...mockDealRef.deal, positioning: 'default', positioning_source: null };
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.queryByTestId('positioning-source')).toBeNull();
  });

  // The positioning_source columns were added without a backfill, so a tier
  // stored before them (the existing Kimpton deal) has a null source. The chip
  // says so instead of asserting a provenance nobody recorded.
  it('a tier stored before the source was recorded reads "Source not recorded"', () => {
    mockDealRef.deal = { ...mockDealRef.deal, positioning: 'upper-upscale', positioning_source: null, positioning_source_detail: null };
    render(<OverviewTab projectId="deal-uuid-1" />);
    const chip = screen.getByTestId('positioning-source');
    expect(chip).toHaveAttribute('data-source', 'unrecorded');
    expect(chip).toHaveTextContent('Source not recorded');
    expect(chip.getAttribute('title')).toContain('before Fondok recorded where positioning came from');
  });
});

describe('OverviewTab — Capitalization states each leverage basis (R2-I-1)', () => {
  it('the loan row is the senior; LTC is on all debt and says so; the PACE loan is its own row', () => {
    const cap = (OUTPUTS as unknown as { engines: { capital: { outputs: Record<string, unknown> } } })
      .engines.capital.outputs;
    outputsRef.value = withEngines({
      capital: {
        ...cap, debt_amount: 26_000_000, junior_debt_amount: 5_000_000,
        equity_amount: 12_000_000, ltc: 31_000_000 / 43_000_000, senior_ltc: 26_000_000 / 43_000_000,
      },
      // The debt engine's loan_amount is the whole stack — never the senior row.
      debt: { loan_amount: 31_000_000, interest_rate: 0.0725, debt_stack: { ltv: 31_000_000 / 34_000_000 } },
    });
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(rowValue('Acquisition Loan')).toBe('$26,000,000');
    expect(rowValue('PACE / Junior Loan')).toBe('$5,000,000');
    expect(rowValue('LTC (all debt)')).toBe('72.1%');
    // Each LTV names its basis: the senior alone, and all debt (= Debt tab).
    expect(rowValue('Senior LTV')).toBe('76.5%');
    expect(rowValue('LTV (all debt)')).toBe('91.2%');
    expect(screen.queryByText('LTV')).toBeNull();
  });

  it('a senior-only deal shows no junior row', () => {
    render(<OverviewTab projectId="deal-uuid-1" />);
    expect(screen.queryByText('PACE / Junior Loan')).toBeNull();
    expect(screen.getAllByText('LTC (all debt)').length).toBeGreaterThan(0);
  });
});

// QA round 5 (Sam, 2026-12-07, deal b67bfdee): the Overview printed the
// unweighted mean of the twelve STR monthly rows (83.0% / $229) while Index
// Analysis printed the report's stated TTM line (82.9% / $233). The worker now
// resolves ONE trailing-twelve and names its basis; the row prints that basis
// under its label so the two tabs can never be read as a contradiction.
describe('OverviewTab — Trailing-12 Occupancy / ADR names its basis', () => {
  const trailingSub = () =>
    rowFor('Trailing-12 Occupancy / ADR').querySelector('[data-testid="overview-row-label-sub"]')?.textContent ?? null;
  // The row's `sub` is the popover line: click the row label, read the dialog.
  const trailingPopover = () => {
    const row = rowFor('Trailing-12 Occupancy / ADR');
    fireEvent.click(within(row).getByText('Trailing-12 Occupancy / ADR'));
    return screen.getByRole('dialog', { name: /Where Trailing-12 Occupancy \/ ADR came from/i }).textContent ?? '';
  };

  it('prints the STR report\'s stated TTM line (82.9% / $233) with the "STR TTM" basis', async () => {
    overviewRef.value = { trailing_12_occupancy: 0.829, trailing_12_adr: 233.45, trailing_12_basis: 'str_ttm' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(rowValue('Trailing-12 Occupancy / ADR')).toBe('82.9% / $233'));
    expect(trailingSub()).toBe(TRAILING_12_BASIS_LABEL.str_ttm);
    expect(TRAILING_12_BASIS_LABEL.str_ttm).toBe('STR TTM — the report\'s stated trailing-twelve-month subject line');
  });

  it('prints the worker\'s own basis wording when it sends one, and its local copy only for an older worker (review-11 nit D)', async () => {
    overviewRef.value = { trailing_12_occupancy: 0.829, trailing_12_adr: 233.45, trailing_12_basis: 'str_ttm', trailing_12_basis_label: 'STR TTM — worded by the worker' };
    const { unmount } = render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(rowValue('Trailing-12 Occupancy / ADR')).toBe('82.9% / $233'));
    expect(trailingSub()).toBe('STR TTM — worded by the worker');
    expect(trailingPopover()).toContain('STR TTM — worded by the worker');
    expect(trailingPopover()).not.toContain(TRAILING_12_BASIS_LABEL.str_ttm);
    unmount();
    // Blank / missing label → the local copy (an older worker).
    overviewRef.value = { trailing_12_occupancy: 0.829, trailing_12_adr: 233.45, trailing_12_basis: 'str_ttm', trailing_12_basis_label: '   ' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(trailingSub()).toBe(TRAILING_12_BASIS_LABEL.str_ttm));
  });

  it('falls back to the monthly mean only when the worker says so, and names that basis', async () => {
    overviewRef.value = { trailing_12_occupancy: 0.83, trailing_12_adr: 229, trailing_12_basis: 'monthly_average' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(rowValue('Trailing-12 Occupancy / ADR')).toBe('83.0% / $229'));
    expect(trailingSub()).toBe(TRAILING_12_BASIS_LABEL.monthly_average);
    // Review 7 (nit E): a count of rows, never a "12-month window" claim the worker does not check.
    expect(TRAILING_12_BASIS_LABEL.monthly_average).toBe('mean of the latest 12 monthly STR rows with both occupancy and ADR (no stated TTM line)');
    expect(TRAILING_12_BASIS_LABEL.monthly_average).toContain('with both occupancy and ADR'); // review-13 nit C: complete rows, not rows on file
    expect(TRAILING_12_BASIS_LABEL.monthly_average).not.toMatch(/window|12-month average/);
  });

  it('a half-stated STR TTM line prints the stated metric and a dash for the other — as Index Analysis does (review-2 nit E)', async () => {
    overviewRef.value = { trailing_12_occupancy: 0.829, trailing_12_adr: null, trailing_12_basis: 'str_ttm' };
    const { unmount } = render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(rowValue('Trailing-12 Occupancy / ADR')).toBe('82.9% / —'));
    expect(trailingSub()).toBe(TRAILING_12_BASIS_LABEL.str_ttm);
    // Review-6 nit C: the popover names the metric the TTM line lacks; the basis stays under the label.
    expect(trailingPopover()).toContain(trailing12HalfStatedNote('adr'));
    expect(trailing12HalfStatedNote('adr')).toBe('ADR not stated on the TTM line');
    unmount();

    overviewRef.value = { trailing_12_occupancy: null, trailing_12_adr: 233.45, trailing_12_basis: 'str_ttm' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(rowValue('Trailing-12 Occupancy / ADR')).toBe('— / $233'));
    expect(trailingSub()).toBe(TRAILING_12_BASIS_LABEL.str_ttm);
    expect(trailingPopover()).toContain(trailing12HalfStatedNote('occupancy'));
    expect(trailing12HalfStatedNote('occupancy')).toBe('Occupancy not stated on the TTM line');
  });

  it('a fully stated TTM line keeps the basis as its popover line — no missing-metric note (review-6 nit C)', async () => {
    overviewRef.value = { trailing_12_occupancy: 0.829, trailing_12_adr: 233.45, trailing_12_basis: 'str_ttm' };
    render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(rowValue('Trailing-12 Occupancy / ADR')).toBe('82.9% / $233'));
    const popover = trailingPopover();
    expect(popover).toContain(TRAILING_12_BASIS_LABEL.str_ttm);
    expect(popover).not.toContain('not stated on the TTM line');
  });

  it('fewer than twelve monthly STR rows (and no stated line) print a dash that names the count — never a shorter average (review-4 important B)', async () => {
    overviewRef.value = { trailing_12_occupancy: null, trailing_12_adr: null, trailing_12_basis: null, trailing_12_months: 5 };
    const { unmount } = render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(timelineSpy).toHaveBeenCalled());
    await waitFor(() => expect(trailingSub()).toBe(trailing12ShortHistoryLabel(5)));
    expect(rowValue('Trailing-12 Occupancy / ADR')).toBe('—');
    // Review-5 nit D: the dash is a Refused glyph carrying `short_history`, so hovering it explains (like the Floors row).
    const trigger = rowFor('Trailing-12 Occupancy / ADR').querySelector('[data-refused]') as HTMLElement | null;
    expect(trigger?.getAttribute('data-refused')).toBe('short_history');
    expect(trigger?.getAttribute('aria-label')).toBe('Short history');
    expect(trailing12ShortHistoryLabel(5)).toBe('5 monthly STR rows on file — no twelve-month window to average, and no stated TTM line');
    expect(trailing12ShortHistoryLabel(1)).toBe('1 monthly STR row on file — no twelve-month window to average, and no stated TTM line');
    unmount();

    // A stated line with a short history is the report's own figure — the stated basis, not the short-history line.
    overviewRef.value = { trailing_12_occupancy: 0.829, trailing_12_adr: 233.45, trailing_12_basis: 'str_ttm', trailing_12_months: 5 };
    render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(rowValue('Trailing-12 Occupancy / ADR')).toBe('82.9% / $233'));
    expect(trailingSub()).toBe(TRAILING_12_BASIS_LABEL.str_ttm);
  });

  it('twelve RevPAR-only rows read "0 of 12 monthly STR rows carry both occupancy and ADR" — never "0 rows on file" (review-10 important C)', async () => {
    overviewRef.value = { trailing_12_occupancy: null, trailing_12_adr: null, trailing_12_basis: null, trailing_12_months: 0, trailing_12_rows_on_file: 12 };
    const { unmount } = render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(timelineSpy).toHaveBeenCalled());
    await waitFor(() => expect(trailingSub()).toBe(trailing12ShortHistoryLabel(0, 12)));
    expect(trailing12ShortHistoryLabel(0, 12)).toBe('0 of 12 monthly STR rows carry both occupancy and ADR — no twelve-month window to average, and no stated TTM line');
    expect(trailingSub()).not.toContain('rows on file');
    expect(rowValue('Trailing-12 Occupancy / ADR')).toBe('—');
    const trigger = rowFor('Trailing-12 Occupancy / ADR').querySelector('[data-refused]') as HTMLElement | null;
    expect(trigger?.getAttribute('data-refused')).toBe('short_history');
    unmount();

    // Five complete of seven on file.
    overviewRef.value = { trailing_12_occupancy: null, trailing_12_adr: null, trailing_12_basis: null, trailing_12_months: 5, trailing_12_rows_on_file: 7 };
    const second = render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(trailingSub()).toBe('5 of 7 monthly STR rows carry both occupancy and ADR — no twelve-month window to average, and no stated TTM line'));
    second.unmount();

    // An older worker sends no on-file count: the plain count line stands.
    overviewRef.value = { trailing_12_occupancy: null, trailing_12_adr: null, trailing_12_basis: null, trailing_12_months: 5 };
    render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(trailingSub()).toBe('5 monthly STR rows on file — no twelve-month window to average, and no stated TTM line'));
    expect(trailing12ShortHistoryLabel(1, 1)).toBe('1 of 1 monthly STR row carries both occupancy and ADR — no twelve-month window to average, and no stated TTM line');
  });

  it('an older worker (figures, no basis) and a deal with no STR source carry no basis line', async () => {
    overviewRef.value = { trailing_12_occupancy: 0.83, trailing_12_adr: 229 };
    const { unmount } = render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(rowValue('Trailing-12 Occupancy / ADR')).toBe('83.0% / $229'));
    expect(trailingSub()).toBeNull();
    unmount();

    overviewRef.value = {};
    render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(timelineSpy).toHaveBeenCalled());
    expect(rowValue('Trailing-12 Occupancy / ADR')).toBe('—');
    expect(trailingSub()).toBeNull();
    // Review 7 (important B): no `trailing_12_basis` key = the worker did not answer; a plain dash, no reason.
    expect(rowFor('Trailing-12 Occupancy / ADR').querySelector('[data-refused]')).toBeNull();
  });

  it('a pending or failed overview fetch keeps the plain dash — "no STR source" is claimed only when the worker answered with a null basis (review-7 important B)', async () => {
    // The overview call never resolves (the state until the worker answers).
    overviewRef.value = new Promise<never>(() => {}) as unknown as Record<string, unknown>;
    const { unmount } = render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(timelineSpy).toHaveBeenCalled());
    expect(rowValue('Trailing-12 Occupancy / ADR')).toBe('—');
    expect(rowFor('Trailing-12 Occupancy / ADR').querySelector('[data-refused]')).toBeNull();
    expect(document.body.textContent).not.toContain(TRAILING_12_NO_STR_SOURCE);
    unmount();

    // A null response body (older worker / empty payload) is not an answer either.
    overviewRef.value = null as unknown as Record<string, unknown>;
    const second = render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(timelineSpy).toHaveBeenCalled());
    expect(rowValue('Trailing-12 Occupancy / ADR')).toBe('—');
    expect(rowFor('Trailing-12 Occupancy / ADR').querySelector('[data-refused]')).toBeNull();
    second.unmount();

    // The explicit answer is the only shape that carries the reason.
    overviewRef.value = { trailing_12_occupancy: null, trailing_12_adr: null, trailing_12_basis: null };
    render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(rowFor('Trailing-12 Occupancy / ADR').querySelector('[data-refused]')).not.toBeNull());
    expect(rowFor('Trailing-12 Occupancy / ADR').querySelector('[data-refused]')?.getAttribute('data-refused')).toBe('no_source');
  });

  it('a failed STR read on the worker (`trailing_12_read_failed: true`) keeps the plain dash — neither "no STR report" nor "short history" (review-8 important A)', async () => {
    // The worker serializes basis null and may carry a month count from before the failure.
    overviewRef.value = { trailing_12_occupancy: null, trailing_12_adr: null, trailing_12_basis: null, trailing_12_months: 5, trailing_12_read_failed: true };
    render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(timelineSpy).toHaveBeenCalled());
    const row = rowFor('Trailing-12 Occupancy / ADR');
    expect(rowValue('Trailing-12 Occupancy / ADR')).toBe('—');
    expect(row.querySelector('[data-refused]')).toBeNull();
    expect(trailingSub()).toBeNull();
    expect(document.body.textContent).not.toContain(TRAILING_12_NO_STR_SOURCE);
    expect(document.body.textContent).not.toContain(trailing12ShortHistoryLabel(5));
  });

  it('no STR source at all: the dash is a reasoned Refused glyph (`no_source`) whose tooltip says there is no trailing-twelve to read — like the Floors row (review-6 nit C)', async () => {
    // Review 7 (important B): the worker ANSWERED — `trailing_12_basis` is present and null.
    overviewRef.value = { trailing_12_occupancy: null, trailing_12_adr: null, trailing_12_basis: null, trailing_12_months: null };
    render(<OverviewTab projectId="deal-uuid-1" />);
    await waitFor(() => expect(timelineSpy).toHaveBeenCalled());
    const row = rowFor('Trailing-12 Occupancy / ADR');
    expect(rowValue('Trailing-12 Occupancy / ADR')).toBe('—');
    const trigger = row.querySelector('[data-refused]') as HTMLElement | null;
    expect(trigger?.getAttribute('data-refused')).toBe('no_source');
    expect(trigger?.getAttribute('aria-label')).toBe(REASONS.no_source.label);
    expect(REASONS.no_source.label).toBe('No matching field');
    vi.useFakeTimers();
    try {
      fireEvent.mouseEnter(trigger!);
      act(() => { vi.advanceTimersByTime(400); });
      const tip = screen.getByRole('tooltip').textContent ?? '';
      expect(tip).toContain(TRAILING_12_NO_STR_SOURCE);
      expect(TRAILING_12_NO_STR_SOURCE).toBe('No STR report with a stated TTM subject line or a monthly series is on the deal, so there is no trailing-twelve to read.');
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('OverviewTab — a deal that cannot be re-priced (dated equity draw schedule)', () => {
  const REASON =
    "Not available: this deal uses a dated equity draw schedule, and the schedule's dollar amounts do not re-size with price.";
  const EMPTY = { purchase_price: null, price_per_key: null, total_capitalization: null, equity: null, renovation: null, levered_irr: null, unlevered_irr: null, equity_multiple: null };

  it('the Bidding set shows the reason and no number; the off-model Asking set shows its price, dashes and the reason', async () => {
    mockDealRef.deal = { ...mockDealRef.deal, target_irr: 0.15 };
    askBidRef.value = {
      ...ASK_BID_BASE,
      om_asking_price: 38_000_000,
      asking_price_source: 'om_asking_price',
      asking_price_label: 'OM asking price',
      asking_is_model_price: false,
      asking: { ...EMPTY, purchase_price: 38_000_000, price_per_key: 287_879 },
      asking_message: REASON,
      bidding: EMPTY,
      bid_status: 'not_available',
      bid_message: REASON,
      bid_vs_asking: null,
    };
    render(<OverviewTab projectId="deal-uuid-1" />);
    const pending = await screen.findByTestId('overview-bid-pending');
    await waitFor(() => expect(pending).toHaveTextContent(REASON));
    expect(pending.textContent).not.toMatch(/\$|%/);
    expect(screen.queryByTestId('overview-kpis-bid')).toBeNull();
    const bidding = screen.getByTestId('overview-bidding-set');
    expect(bidding).not.toHaveTextContent('re-sized at the bid');
    expect(bidding).toHaveTextContent('no bid solved');
    const asking = screen.getByTestId('overview-asking-set');
    expect(asking).toHaveTextContent(REASON);
    expect(within(asking).getByTestId('overview-kpi-purchase-price')).toHaveTextContent('$38.00M');
    expect(within(asking).getByTestId('overview-kpi-levered-irr')).toHaveTextContent('—');
    expect(within(asking).getByTestId('overview-kpi-levered-irr').textContent).not.toMatch(/\d%/);
  });

  it('an asking price the deal cannot be sized at shows that reason, not "re-priced ... all else held"', async () => {
    const SIZING_REASON =
      'Not available: at this asking price the loan would exceed the total cost, so the deal cannot be sized.';
    mockDealRef.deal = { ...mockDealRef.deal, target_irr: 0.15 };
    askBidRef.value = {
      ...ASK_BID_BASE,
      om_asking_price: 25_000_000,
      asking_price_source: 'om_asking_price',
      asking_price_label: 'OM asking price',
      asking_is_model_price: false,
      asking: { ...EMPTY, purchase_price: 25_000_000, price_per_key: 189_394 },
      asking_message: SIZING_REASON,
    };
    render(<OverviewTab projectId="deal-uuid-1" />);
    const asking = await screen.findByTestId('overview-asking-set');
    await waitFor(() => expect(asking).toHaveTextContent(SIZING_REASON));
    expect(asking).not.toHaveTextContent('all else held');
    expect(within(asking).getByTestId('overview-kpi-levered-irr').textContent).not.toMatch(/\d%/);
  });
});
