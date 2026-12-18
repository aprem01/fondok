/**
 * Partnership tab on a deal whose engine was Skipped (Sam QA round 5,
 * 2026-12-07, deal b67bfdee / run a9ff1b5d — no partnership terms, so the
 * worker reports `status: 'not_applicable'`).
 *
 * Four things read wrong on that tab:
 *   1. the Additional Contributions note (Summary row AND the Cash Flows
 *      "Invested equity" card) told the analyst to "re-run the Partnership
 *      engine" — there is nothing to re-run until terms exist;
 *   2. the waterfall sentence printed "then the — preferred return";
 *   3. Initial Equity Required was "—" although the row's own note says it IS
 *      the CAPEX Sources & Uses equity line (capital.equity_amount, $20,622,900);
 *   4. the Deal-level Total profit was "—" although Returns publishes the
 *      levered cash flows it is struck from (Σ cash_flows[1:] − (−cash_flows[0])
 *      — the SAME selector ReturnsTab uses).
 *
 * LP / GP figures stay "—": the split does not exist without terms. The
 * Returns profit stands in ONLY on the Deal-level card of a Skipped engine:
 * the Cash Flows reconciliation's Net profit stays "total distributions less
 * total contributions" (or "—"), and a partnership run WITH terms that lacks
 * its totals prints "—", never a Returns figure dressed as the waterfall's.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, cleanup, within, fireEvent } from '@testing-library/react';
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
const CAPITAL = row('capital', {
  equity_amount: 20_622_900,
  sources: [
    { label: 'Senior Loan', amount: 27_000_000 },
    { label: 'Equity', amount: 20_622_900 },
    { label: 'Total Sources', amount: 47_622_900, is_total: true },
  ],
});
const RETURNS = row('returns', { levered_irr: 0.066, equity_multiple: 1.36, hold_years: 5, cash_flows: CASH_FLOWS });
const SKIPPED = {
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
    capital: CAPITAL,
    returns: RETURNS,
  },
} as unknown as EngineOutputsResponse;
/** A run WITH terms whose partnership envelope published no totals (older /
 *  errored run): contributed equity and IRRs only — no distributions, no
 *  total_distributable. */
const WITH_TERMS_NO_TOTALS = {
  deal_id: 'deal-b67bfdee',
  engines: {
    partnership: row('partnership', {
      gp: { partner: 'GP', contributed_equity: 2_062_290, irr: 0.09 },
      lp: { partner: 'LP', contributed_equity: 18_560_610, irr: 0.06 },
      lp_pref_pct: 0.08,
    }),
    capital: CAPITAL,
    returns: RETURNS,
  },
} as unknown as EngineOutputsResponse;

/** A run WITH terms whose partnership envelope published no GP / LP equity at
 *  all (IRRs and the pref only): Initial Equity is unknown here — "—", never
 *  the capital engine's line (review-2 nit C). */
const WITH_TERMS_NO_EQUITY = {
  deal_id: 'deal-b67bfdee',
  engines: {
    partnership: row('partnership', { gp_irr: 0.09, lp_irr: 0.06, lp_pref_pct: 0.08 }),
    capital: CAPITAL,
    returns: RETURNS,
  },
} as unknown as EngineOutputsResponse;

const fx = vi.hoisted(() => ({ outputs: null as unknown }));
vi.mock('@/lib/hooks/useEngineOutputs', async () => {
  const actual = await vi.importActual<typeof import('@/lib/hooks/useEngineOutputs')>('@/lib/hooks/useEngineOutputs');
  return {
    ...actual,
    useEngineOutputs: () => ({ outputs: fx.outputs, previous: null, loading: false, settled: true, error: null, lastRunAt: null, refresh: vi.fn(async () => {}) }),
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

/** Terms half-entered: the worker still reports `not_applicable`, with reason
 *  `awaiting_analyst` and a sentence naming the missing tier. */
const AWAITING_ANALYST = {
  deal_id: 'deal-b67bfdee',
  engines: {
    partnership: row('partnership', {}, {
      status: 'not_applicable',
      inputs: null,
      run_id: null,
      not_applicable: {
        engine: 'partnership',
        reason: 'awaiting_analyst',
        message: 'the preferred return is not entered',
        missing: ['pref_rate'],
        incomplete: ['tiers'],
      },
    }),
    capital: CAPITAL,
    returns: RETURNS,
  },
} as unknown as EngineOutputsResponse;

/** Review 4 (important A): Skipped, and the capital engine published no equity_amount. */
const SKIPPED_NO_CAPITAL = {
  ...(SKIPPED as { deal_id: string; engines: Record<string, unknown> }),
  engines: {
    ...(SKIPPED as { engines: Record<string, unknown> }).engines,
    capital: row('capital', { sources: [{ label: 'Senior Loan', amount: 27_000_000 }] }),
  },
} as unknown as EngineOutputsResponse;

/** Review 4 (nit E): the worker marked the engine not_applicable but sent no payload. */
const SKIPPED_NO_PAYLOAD = {
  deal_id: 'deal-b67bfdee',
  engines: {
    partnership: row('partnership', {}, { status: 'not_applicable', inputs: null, run_id: null, not_applicable: null }),
    capital: CAPITAL,
    returns: RETURNS,
  },
} as unknown as EngineOutputsResponse;

import PartnershipTab, {
  ADDITIONAL_CONTRIBUTIONS_AWAITING_TERMS,
  PARTNERSHIP_SKIPPED_GENERIC,
  TOTAL_INVESTED_EQUITY_AWAITING_TERMS,
  ALLOCATION_PREVIEW_AWAITING_TERMS,
  ALLOCATION_PREVIEW_AWAITING_TERMS_NOTE,
  DISTRIBUTIONS_AWAITING_TERMS_NOTE,
  DISTRIBUTIONS_RECONCILE_NOTE,
  GP_SHARE_AWAITING_TERMS_NOTE,
  GP_SHARE_NOT_PUBLISHED_NOTE,
  LP_SHARE_AWAITING_TERMS_NOTE,
  LP_SHARE_NOT_PUBLISHED_NOTE,
  PARTNER_CASH_FLOWS_AWAITING_TERMS,
  PARTNER_CASH_FLOWS_AWAITING_TERMS_NOTE,
  PARTNER_RETURNS_AWAITING_TERMS_NOTE,
  PARTNER_RETURNS_NOTE,
} from '@/components/project/PartnershipTab';
import { resetRouter } from './helpers/mockRouter';

const RERUN = /re-run the Partnership engine/i;
const summaryRow = (label: string) => screen.getByText(label).parentElement!.parentElement as HTMLElement;
/** A MetricCard line: label span → line div. */
const metricLine = (label: string) => screen.getByText(label).parentElement as HTMLElement;
/** A ReconCard (Cash Flows sub-tab) by its title (title span → header div → card); a row inside it by label. */
const reconCard = (title: string) => screen.getByText(title).parentElement!.parentElement as HTMLElement;
const reconRow = (card: HTMLElement, label: string) => within(card).getByText(label).parentElement as HTMLElement;
const openCashFlows = () => fireEvent.click(screen.getByRole('tab', { name: 'Cash Flows' }));

beforeEach(() => {
  cleanup();
  resetRouter(nav);
  fx.outputs = SKIPPED;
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
    expect(screen.queryByText(RERUN)).not.toBeInTheDocument();
    expect(screen.getAllByText(ADDITIONAL_CONTRIBUTIONS_AWAITING_TERMS).length).toBeGreaterThan(0);
    expect(ADDITIONAL_CONTRIBUTIONS_AWAITING_TERMS).toBe(
      'Deficit-period capital calls (funded pro-rata GP/LP; the preferred return accrues on them) are reported once partnership terms are entered and the engine runs.',
    );
  });

  it('the Cash Flows "Invested equity" card carries the same sentence — no "re-run" anywhere on the tab (review, important 1)', () => {
    render(<PartnershipTab />);
    openCashFlows();
    expect(screen.queryByText(RERUN)).not.toBeInTheDocument();
    const invested = reconCard('Invested equity');
    expect(within(invested).getByText(ADDITIONAL_CONTRIBUTIONS_AWAITING_TERMS)).toBeInTheDocument();
    expect(within(reconRow(invested, 'Initial equity required')).getByText('$20,622,900')).toBeInTheDocument();
  });

  it('the empty Allocation preview and Partner Cash Flows tables never say "Run the Partnership engine" on a Skipped engine — they say what makes the figures appear (post-deploy walk of 6614c498)', () => {
    const { container } = render(<PartnershipTab />);
    const RUN = /Run the Partnership engine/i;
    expect(container.textContent).not.toMatch(RUN);
    expect(screen.getAllByText(ALLOCATION_PREVIEW_AWAITING_TERMS).length).toBeGreaterThan(0);
    // Summary partner cards: no dash inside prose, no promote claimed (review 2 of the walk-fix).
    expect(screen.getByText(LP_SHARE_AWAITING_TERMS_NOTE)).toBeInTheDocument();
    expect(screen.getByText(GP_SHARE_AWAITING_TERMS_NOTE)).toBeInTheDocument();
    expect(container.textContent).not.toContain('— of the equity');
    expect(container.textContent).not.toContain('Co-invest of —');
    // No pref or waterfall is claimed anywhere on the Summary of a Skipped engine.
    expect(container.textContent).not.toContain('receives pref before any promote');
    expect(screen.getByText(PARTNER_RETURNS_AWAITING_TERMS_NOTE)).toBeInTheDocument();
    expect(screen.queryByText(PARTNER_RETURNS_NOTE)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'Waterfall' }));
    expect(container.textContent).not.toMatch(RUN);
    expect(screen.getByText(ALLOCATION_PREVIEW_AWAITING_TERMS)).toBeInTheDocument();
    // The card header must not assert a calculation that did not happen.
    expect(screen.getByText(ALLOCATION_PREVIEW_AWAITING_TERMS_NOTE)).toBeInTheDocument();
    expect(container.textContent).not.toContain('Calculated from the tiers above');
    openCashFlows();
    expect(container.textContent).not.toMatch(RUN);
    expect(screen.getByText(PARTNER_CASH_FLOWS_AWAITING_TERMS)).toBeInTheDocument();
    expect(screen.getByText(PARTNER_CASH_FLOWS_AWAITING_TERMS_NOTE)).toBeInTheDocument();
    expect(container.textContent).not.toContain('in year —');
    // The Distributions card cannot claim a reconciliation that never ran.
    expect(screen.getByText(DISTRIBUTIONS_AWAITING_TERMS_NOTE)).toBeInTheDocument();
    expect(screen.queryByText(DISTRIBUTIONS_RECONCILE_NOTE)).not.toBeInTheDocument();
    expect(PARTNER_CASH_FLOWS_AWAITING_TERMS).toBe('Partner cash flows are reported once partnership terms are entered and the engine runs.');
    expect(ALLOCATION_PREVIEW_AWAITING_TERMS).toBe('The allocation of projected proceeds is reported once partnership terms are entered and the engine runs.');
  });

  it('a complete run with no partner flows keeps the "Run the Partnership engine" line — the Skipped copy is gated on the engine status', () => {
    fx.outputs = WITH_TERMS_NO_EQUITY;
    const { container } = render(<PartnershipTab />);
    // Terms exist and the waterfall ran; the run just published no split —
    // so the cards say "not published", never "enter partnership terms".
    expect(screen.queryByText(LP_SHARE_AWAITING_TERMS_NOTE)).not.toBeInTheDocument();
    expect(screen.queryByText(GP_SHARE_AWAITING_TERMS_NOTE)).not.toBeInTheDocument();
    expect(screen.getByText(LP_SHARE_NOT_PUBLISHED_NOTE)).toBeInTheDocument();
    expect(screen.getByText(GP_SHARE_NOT_PUBLISHED_NOTE)).toBeInTheDocument();
    expect(screen.getByText(PARTNER_RETURNS_NOTE)).toBeInTheDocument();
    expect(container.textContent).not.toContain('— of the equity');
    expect(container.textContent).not.toContain('Co-invest of —');
    fireEvent.click(screen.getByRole('tab', { name: 'Waterfall' }));
    expect(screen.queryByText(ALLOCATION_PREVIEW_AWAITING_TERMS)).not.toBeInTheDocument();
    expect(screen.queryByText(ALLOCATION_PREVIEW_AWAITING_TERMS_NOTE)).not.toBeInTheDocument();
    // An empty table on a complete run keeps the "run the engine" body but no header claiming a calculation.
    expect(screen.getByText('Run the Partnership engine to populate the allocation of projected proceeds.')).toBeInTheDocument();
    expect(container.textContent).not.toContain('Calculated from the tiers above');
    openCashFlows();
    expect(screen.queryByText(PARTNER_CASH_FLOWS_AWAITING_TERMS)).not.toBeInTheDocument();
    expect(screen.queryByText(PARTNER_CASH_FLOWS_AWAITING_TERMS_NOTE)).not.toBeInTheDocument();
    expect(screen.queryByText(DISTRIBUTIONS_AWAITING_TERMS_NOTE)).not.toBeInTheDocument();
    expect(screen.queryByText(DISTRIBUTIONS_RECONCILE_NOTE)).not.toBeInTheDocument();
    expect(screen.getByText('Run the Partnership engine to populate partner cash flows.')).toBeInTheDocument();
    expect(container.textContent).not.toContain('By hold year');
    expect(container.textContent).not.toContain('in year —');
  });

  it('no "— preferred return" anywhere: the sentence, the Summary tier table and the Waterfall sub-tab drop the unknown rate (review-2 important B)', () => {
    const { container } = render(<PartnershipTab />);
    const summaryCard = screen.getByTestId('summary-waterfall-tiers').textContent ?? '';
    expect(summaryCard).toContain('capital back first, then the preferred return, then the promote tiers');
    // The structural tier row names the tier without a rate.
    expect(within(screen.getByTestId('summary-waterfall-tiers')).getByText('Preferred return')).toBeInTheDocument();
    expect(container.textContent).not.toContain('— preferred return');

    fireEvent.click(screen.getByRole('tab', { name: 'Waterfall' }));
    expect(container.textContent).not.toContain('— preferred return');
    expect(screen.getAllByText('Preferred return').length).toBeGreaterThan(0);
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

  it('the Cash Flows reconciliation keeps Net profit "—" beneath "—" contributions and distributions (review, important 2a)', () => {
    render(<PartnershipTab />);
    openCashFlows();
    const card = reconCard('Contributions, distributions and profit');
    expect(within(reconRow(card, 'Total contributions')).getByText('—')).toBeInTheDocument();
    expect(within(reconRow(card, 'Total distributions')).getByText('—')).toBeInTheDocument();
    expect(within(reconRow(card, 'Net profit')).getByText('—')).toBeInTheDocument();
    expect(within(card).queryByText('$7,389,625')).not.toBeInTheDocument();
  });
});

describe('PartnershipTab — one predicate gates every Skipped fallback; awaiting_analyst (half-entered terms) is INCLUDED (review-3 nit E)', () => {
  it('awaiting_analyst: the amber terms notice shows, and the same three fallbacks apply — capital equity, Returns profit, awaiting-terms note', () => {
    fx.outputs = AWAITING_ANALYST;
    render(<PartnershipTab />);
    expect(screen.getByTestId('partnership-terms-incomplete')).toHaveTextContent('the preferred return is not entered');
    expect(screen.queryByTestId('partnership-not-applicable')).not.toBeInTheDocument();
    expect(within(summaryRow('Initial Equity Required')).getByText('$20,622,900')).toBeInTheDocument();
    expect(within(metricLine('Total profit')).getByText('$7,389,625')).toBeInTheDocument();
    expect(screen.getAllByText(ADDITIONAL_CONTRIBUTIONS_AWAITING_TERMS).length).toBeGreaterThan(0);
    expect(screen.queryByText(RERUN)).not.toBeInTheDocument();
    expect(screen.getAllByText(ALLOCATION_PREVIEW_AWAITING_TERMS).length).toBeGreaterThan(0);
    // No promote or pref is claimed before a waterfall ran, whatever split the deal carries.
    expect(screen.getByText(LP_SHARE_AWAITING_TERMS_NOTE)).toBeInTheDocument();
    expect(screen.getByText(GP_SHARE_AWAITING_TERMS_NOTE)).toBeInTheDocument();
    openCashFlows();
    expect(screen.getByText(PARTNER_CASH_FLOWS_AWAITING_TERMS)).toBeInTheDocument();
    expect(screen.getByText(PARTNER_CASH_FLOWS_AWAITING_TERMS_NOTE)).toBeInTheDocument();
    const invested = reconCard('Invested equity');
    expect(within(invested).getByText(ADDITIONAL_CONTRIBUTIONS_AWAITING_TERMS)).toBeInTheDocument();
    expect(within(reconRow(invested, 'Initial equity required')).getByText('$20,622,900')).toBeInTheDocument();
  });

  it('ownership that does not add up to 100%: the worker\'s sentence is printed in the terms notice', () => {
    const base = AWAITING_ANALYST as unknown as { engines: Record<string, Record<string, unknown>> };
    fx.outputs = {
      ...base,
      engines: {
        ...base.engines,
        partnership: {
          ...base.engines.partnership,
          not_applicable: {
            engine: 'partnership',
            reason: 'awaiting_analyst',
            message: 'GP and LP ownership must add up to 100%. They add up to 90%.',
            missing: [],
            incomplete: [],
          },
        },
      },
    } as unknown as EngineOutputsResponse;
    render(<PartnershipTab />);
    expect(screen.getByTestId('partnership-terms-incomplete')).toHaveTextContent(
      'GP and LP ownership must add up to 100%. They add up to 90%.',
    );
    expect(screen.queryByTestId('partnership-not-applicable')).not.toBeInTheDocument();
  });

  it('a not_applicable row WITHOUT a payload still shows the empty-state card, in generic words, and takes the fallbacks (review-4 nit E)', () => {
    fx.outputs = SKIPPED_NO_PAYLOAD;
    render(<PartnershipTab />);
    const card = screen.getByTestId('partnership-not-applicable');
    expect(card).toHaveTextContent('The Partnership engine was skipped');
    expect(card).toHaveTextContent(PARTNERSHIP_SKIPPED_GENERIC);
    expect(card).not.toHaveTextContent('No partnership terms on this deal');
    expect(screen.queryByTestId('partnership-terms-incomplete')).not.toBeInTheDocument();
    expect(within(summaryRow('Initial Equity Required')).getByText('$20,622,900')).toBeInTheDocument();
    expect(within(metricLine('Total profit')).getByText('$7,389,625')).toBeInTheDocument();
    expect(screen.getAllByText(ADDITIONAL_CONTRIBUTIONS_AWAITING_TERMS).length).toBeGreaterThan(0);
  });

  it('a complete run takes none of the fallbacks, whatever it lacks (the predicate is the engine status, not the payload)', () => {
    fx.outputs = WITH_TERMS_NO_EQUITY;
    render(<PartnershipTab />);
    expect(within(summaryRow('Initial Equity Required')).getByText('—')).toBeInTheDocument();
    expect(within(metricLine('Total profit')).getByText('—')).toBeInTheDocument();
    expect(screen.queryByText(ADDITIONAL_CONTRIBUTIONS_AWAITING_TERMS)).not.toBeInTheDocument();
    expect(screen.queryByText(TOTAL_INVESTED_EQUITY_AWAITING_TERMS)).not.toBeInTheDocument();
  });
});

describe('PartnershipTab — Total invested equity under a known Initial equity on a Skipped engine (review-3 nit F)', () => {
  it('the Summary row stays "—" and its note says the total is not yet struck and the dash is not a zero', () => {
    render(<PartnershipTab />);
    const total = summaryRow('Total Invested Equity');
    expect(within(total).getByText('—')).toBeInTheDocument();
    expect(screen.getAllByText(TOTAL_INVESTED_EQUITY_AWAITING_TERMS).length).toBeGreaterThan(0);
    expect(TOTAL_INVESTED_EQUITY_AWAITING_TERMS).toMatch(/the dash is not a zero/);
    // The initial equity itself still prints — the two rows no longer read as a contradiction.
    expect(within(summaryRow('Initial Equity Required')).getByText('$20,622,900')).toBeInTheDocument();
    expect(within(total).queryByText('$20,622,900')).not.toBeInTheDocument();
  });

  it('the Cash Flows "Invested equity" card: Initial equity required $20,622,900, Total invested equity "—" with the note on that row', () => {
    render(<PartnershipTab />);
    openCashFlows();
    const invested = reconCard('Invested equity');
    expect(within(reconRow(invested, 'Initial equity required')).getByText('$20,622,900')).toBeInTheDocument();
    const total = reconRow(invested, 'Total invested equity');
    expect(within(total).getByText('—')).toBeInTheDocument();
    expect(within(total).getByText(TOTAL_INVESTED_EQUITY_AWAITING_TERMS)).toBeInTheDocument();
    // The deficit-period deal cash flow is real (year 1 is −$696,369), so the total is unknown, never the initial equity.
    expect(within(total).queryByText('$20,622,900')).not.toBeInTheDocument();
  });

  it('with no capital equity_amount the Initial equity is "—" too, and the "Initial equity is known" note is NOT shown (review-4 important A)', () => {
    fx.outputs = SKIPPED_NO_CAPITAL;
    render(<PartnershipTab />);
    expect(within(summaryRow('Initial Equity Required')).getByText('—')).toBeInTheDocument();
    expect(within(summaryRow('Total Invested Equity')).getByText('—')).toBeInTheDocument();
    expect(screen.queryByText(TOTAL_INVESTED_EQUITY_AWAITING_TERMS)).not.toBeInTheDocument();
    expect(screen.queryByText('$20,622,900')).not.toBeInTheDocument();
    openCashFlows();
    const invested = reconCard('Invested equity');
    expect(within(reconRow(invested, 'Initial equity required')).getByText('—')).toBeInTheDocument();
    expect(within(reconRow(invested, 'Total invested equity')).getByText('—')).toBeInTheDocument();
    expect(within(invested).queryByText(TOTAL_INVESTED_EQUITY_AWAITING_TERMS)).not.toBeInTheDocument();
  });

  it('a complete run that predates additional-contribution tracking keeps the legacy sentence and no "not yet struck" note', () => {
    fx.outputs = WITH_TERMS_NO_TOTALS;
    render(<PartnershipTab />);
    expect(screen.queryByText(TOTAL_INVESTED_EQUITY_AWAITING_TERMS)).not.toBeInTheDocument();
    openCashFlows();
    const invested = reconCard('Invested equity');
    expect(within(reconRow(invested, 'Total invested equity')).getByText('—')).toBeInTheDocument();
    expect(within(invested).queryByText(TOTAL_INVESTED_EQUITY_AWAITING_TERMS)).not.toBeInTheDocument();
    expect(within(invested).getByText(RERUN)).toBeInTheDocument();
  });
});

describe('PartnershipTab — a run WITH terms that lacks its totals never borrows the Returns profit (review, important 2b)', () => {
  it('Deal-level Total profit and the reconciliation Net profit are "—"; Initial Equity is the engine\'s own contributed equity', () => {
    fx.outputs = WITH_TERMS_NO_TOTALS;
    render(<PartnershipTab />);
    expect(screen.queryByTestId('partnership-not-applicable')).not.toBeInTheDocument();
    expect(within(metricLine('Total profit')).getByText('—')).toBeInTheDocument();
    expect(screen.queryByText('$7,389,625')).not.toBeInTheDocument();
    // 2,062,290 + 18,560,610 — the partnership engine's figure, not Capital's.
    expect(within(summaryRow('Initial Equity Required')).getByText('$20,622,900')).toBeInTheDocument();
    // This run is complete, not Skipped: the legacy tracking sentence is the honest one here.
    expect(screen.getAllByText(RERUN).length).toBeGreaterThan(0);

    openCashFlows();
    const card = reconCard('Contributions, distributions and profit');
    expect(within(reconRow(card, 'Total contributions')).getByText('$20,622,900')).toBeInTheDocument();
    expect(within(reconRow(card, 'Total distributions')).getByText('—')).toBeInTheDocument();
    expect(within(reconRow(card, 'Net profit')).getByText('—')).toBeInTheDocument();
  });

  it('a run WITH terms that published no GP / LP equity prints Initial Equity "—" — the capital line stands in only on a Skipped engine (review-2 nit C)', () => {
    fx.outputs = WITH_TERMS_NO_EQUITY;
    render(<PartnershipTab />);
    expect(screen.queryByTestId('partnership-not-applicable')).not.toBeInTheDocument();
    expect(within(summaryRow('Initial Equity Required')).getByText('—')).toBeInTheDocument();
    expect(screen.queryByText('$20,622,900')).not.toBeInTheDocument();
    // The pref rate IS carried on this run, so the tier row names it.
    expect(within(screen.getByTestId('summary-waterfall-tiers')).getByText('8% preferred return')).toBeInTheDocument();
    openCashFlows();
    expect(within(reconRow(reconCard('Invested equity'), 'Initial equity required')).getByText('—')).toBeInTheDocument();
    expect(screen.queryByText('$20,622,900')).not.toBeInTheDocument();
  });
});
