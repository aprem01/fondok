/**
 * Scenario Analysis — the purchase-price grids say what they are.
 *
 *  1. A run whose sensitivity output carries `price_basis: "resized"` shows the
 *     "each purchase price is a re-sized deal" sentence over a price grid.
 *  2. A STORED run without that marker predates the re-sizing (fixed-loan
 *     flex, flat rows): the tab must NOT claim the grid is re-sized; it says
 *     the grid was saved before the change and asks for a re-run.
 *  3. Grids the engine did not compute (a deal with a dated equity draw
 *     schedule) are listed with the reason and a dash; never drawn, never a
 *     number, never a crash, including when no price grid exists at all.
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent, within } from '@testing-library/react';
import React from 'react';

const fx = vi.hoisted(() => ({ sensitivity: {} as Record<string, unknown> }));

vi.mock('@/lib/api', async (importOriginal) => {
  const actual = (await importOriginal()) as typeof import('@/lib/api');
  return { ...actual, isWorkerConnected: () => false };
});

vi.mock('@/lib/hooks/useEngineOutputs', async (importOriginal) => {
  const actual = (await importOriginal()) as typeof import('@/lib/hooks/useEngineOutputs');
  return {
    ...actual,
    useEngineOutputs: () => ({
      outputs: {
        deal_id: 'deal-1',
        engines: { sensitivity: { status: 'complete', outputs: fx.sensitivity } },
      } as unknown as import('@/lib/api').EngineOutputsResponse,
      previous: null,
      loading: false,
      lastRunAt: null,
      error: null,
      refresh: async () => {},
    }),
  };
});

import ScenarioAnalysisTab, {
  RESIZED_PRICE_GRID_NOTE,
  STALE_PRICE_GRID_NOTE,
} from '@/components/project/ScenarioAnalysisTab';

const grid = (key: string, label: string, rowVar: string, rows: number[], value: (r: number) => number) => ({
  key, label, metric: 'levered_irr', row_variable: rowVar, col_variable: 'exit_cap_rate',
  rows, cols: [0.07, 0.075],
  cells: rows.flatMap((r) => [0.07, 0.075].map((c) => ({
    row_value: r, col_value: c, value: value(r) - (c - 0.07), is_base: r === rows[1] && c === 0.07,
  }))),
});
const EXIT = grid('irr_exit_revpar', 'Levered IRR — Exit Cap × RevPAR Growth', 'revpar_growth', [0.02, 0.03], () => 0.1);
const PRICE = grid('irr_price_exit', 'Levered IRR — Purchase Price × Exit Cap', 'purchase_price', [38e6, 40e6], (r) => 0.2 - r / 4e8);
const REASON =
  "Not available: this deal uses a dated equity draw schedule, and the schedule's dollar amounts do not re-size with price.";

const pick = (key: string) =>
  fireEvent.change(screen.getByLabelText('Select sensitivity'), { target: { value: key } });

afterEach(cleanup);

describe('Scenario Analysis — purchase-price grids', () => {
  it('the copy is the agreed copy', () => {
    expect(STALE_PRICE_GRID_NOTE).toBe(
      'This grid was saved before price changes re-sized the loan and equity. Re-run the model to refresh it.',
    );
    expect(RESIZED_PRICE_GRID_NOTE).toMatch(/^Each purchase price is a re-sized deal:/);
  });

  it('a run carrying the marker says each purchase price is a re-sized deal', () => {
    fx.sensitivity = { matrices: [EXIT, PRICE], price_basis: 'resized', unavailable_matrices: [] };
    render(<ScenarioAnalysisTab dealId="deal-1" />);
    // Not on a grid without a price axis.
    expect(screen.queryByTestId('price-grid-resized-note')).toBeNull();
    pick('irr_price_exit');
    expect(screen.getByTestId('price-grid-resized-note')).toHaveTextContent(RESIZED_PRICE_GRID_NOTE);
    expect(screen.queryByTestId('price-grid-stale-note')).toBeNull();
    expect(screen.queryByTestId('sensitivity-unavailable')).toBeNull();
  });

  it('a stored run WITHOUT the marker never claims re-sizing; it asks for a re-run', () => {
    fx.sensitivity = { matrices: [EXIT, PRICE] }; // a run saved before the change
    render(<ScenarioAnalysisTab dealId="deal-1" />);
    expect(screen.queryByTestId('price-grid-stale-note')).toBeNull(); // exit-cap grid: nothing to say
    pick('irr_price_exit');
    expect(screen.getByTestId('price-grid-stale-note')).toHaveTextContent(STALE_PRICE_GRID_NOTE);
    expect(screen.queryByTestId('price-grid-resized-note')).toBeNull();
    expect(document.body.textContent).not.toContain('Each purchase price is a re-sized deal');
  });

  it('grids the engine did not compute are listed with a dash and the reason, and are not selectable', () => {
    fx.sensitivity = {
      matrices: [EXIT],
      price_basis: 'resized',
      unavailable_matrices: [
        { key: 'irr_price_exit', label: 'Levered IRR — Purchase Price × Exit Cap', reason: REASON },
        { key: 'em_price_exit', label: 'Equity Multiple — Purchase Price × Exit Cap', reason: REASON },
      ],
    };
    render(<ScenarioAnalysisTab dealId="deal-1" />);
    const options = within(screen.getByLabelText('Select sensitivity')).getAllByRole('option');
    expect(options.map((o) => o.textContent)).toEqual([EXIT.label]);
    const items = within(screen.getByTestId('sensitivity-unavailable')).getAllByRole('listitem');
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent(`Levered IRR — Purchase Price × Exit Cap: — ${REASON}`);
    for (const li of items) expect(li.textContent).not.toMatch(/\d+(\.\d+)?%|\d\.\d+x|\$\d/);
  });
});
