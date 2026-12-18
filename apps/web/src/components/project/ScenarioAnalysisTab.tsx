'use client';

/**
 * Scenario Analysis (FON-53) — the sensitivity experience, moved off Overview
 * into its own tab and reworked into a flexible, one-at-a-time explorer.
 *
 * The investor picks a sensitivity from the dropdown and sees a single compact
 * grid: the two driving assumptions on the axes, the resulting investment
 * metric in each cell, the base case highlighted, and a green → yellow → red
 * heat treatment (green = better outcome). No giant Excel-style wall of tables,
 * and no horizontal scrolling. Every value is live — the worker's sensitivity
 * engine re-runs the returns model across each grid, so this always reflects
 * the current underwriting.
 */

import { useMemo, useState } from 'react';
import { ChevronDown, Grid3x3 } from 'lucide-react';
import { Card } from '@/components/ui/Card';
import { cn, fmtPct, fmtCurrency } from '@/lib/format';
import { useEngineOutputs, getEngineField, refreshEngineOutputs } from '@/lib/hooks/useEngineOutputs';
import { EngineFailuresBanner, TAB_OWNED_ENGINES, engineFailures } from './EngineFailuresBanner';
import { EngineOutputsError } from './EngineOutputsError';

interface SensCell {
  row_value: number;
  col_value: number;
  value: number;
  is_base: boolean;
}
interface SensMatrix {
  key: string;
  label: string;
  metric: string;
  row_variable: string;
  col_variable: string;
  rows: number[];
  cols: number[];
  cells: SensCell[];
}
/** A grid the engine was asked for and did not compute, with the reason. */
interface SensUnavailable {
  key: string;
  label: string;
  reason: string;
}

/** Shown IN PLACE OF a purchase-price grid stored by a run that predates
 *  re-sizing: its flat cells are never drawn. */
export const STALE_PRICE_GRID_NOTE =
  'This grid was saved before price changes re-sized the loan and equity. Re-run the model to refresh it.';
/** Shown in place of a loan grid stored by a run that predates the marker:
 *  the saved cells may have been computed against a dated equity draw
 *  schedule the loan did not re-size. */
export const STALE_LOAN_GRID_NOTE =
  'This grid was saved by an earlier version of the model. Re-run the model to refresh it.';
/** Shown over a purchase-price grid the engine computed on the re-sized basis. */
export const RESIZED_PRICE_GRID_NOTE =
  'Each purchase price is a re-sized deal: closing costs, the loan (by this deal\u2019s own sizing rule) and the equity move with the price; NOI, renovation and the sale value do not.';

const VAR_LABEL: Record<string, string> = {
  exit_cap_rate: 'Exit Cap',
  revpar_growth: 'RevPAR Growth',
  purchase_price: 'Purchase Price',
  loan_amount: 'Loan Amount',
  ltv: 'Leverage (LTV)',
  interest_rate: 'Loan Rate',
  hold_years: 'Hold Period',
};

function fmtAxis(variable: string, v: number): string {
  if (variable === 'purchase_price' || variable === 'loan_amount') {
    return fmtCurrency(v, { compact: true });
  }
  if (variable === 'hold_years') return `${Math.round(v)}y`;
  // Exit cap wants 2 decimals (6.50%), growth 1 (3.5%).
  return fmtPct(v, variable === 'exit_cap_rate' ? 2 : 1);
}

function fmtMetric(metric: string, v: number): string {
  if (metric === 'equity_multiple') return `${v.toFixed(2)}x`;
  if (metric === 'gross_sale_price') return fmtCurrency(v, { compact: true });
  return fmtPct(v, 1); // levered_irr / unlevered_irr / year_one_coc
}

// Heat treatment — all supported metrics are "higher is better", so scale each
// cell's value across the matrix min..max onto a red(0) → yellow(60) → green(120)
// hue. Pastel background keeps the numbers readable in both themes.
function heatBg(v: number, min: number, max: number): string {
  if (!(max > min)) return 'hsl(140 45% 88%)';
  const t = Math.max(0, Math.min(1, (v - min) / (max - min)));
  const hue = t * 120;
  return `hsl(${hue.toFixed(0)} 62% 86%)`;
}

export default function ScenarioAnalysisTab({ dealId }: { dealId: string }) {
  const { outputs, error: outputsError } = useEngineOutputs(dealId);

  const matrices = useMemo<SensMatrix[]>(() => {
    const raw = getEngineField<SensMatrix[]>(outputs, 'sensitivity', 'matrices');
    return Array.isArray(raw) ? raw : [];
  }, [outputs]);

  // Grids the engine could not compute (e.g. purchase-price grids on a deal
  // with a dated equity draw schedule): listed with the reason, never drawn.
  const unavailable = useMemo<SensUnavailable[]>(() => {
    const raw = getEngineField<SensUnavailable[]>(outputs, 'sensitivity', 'unavailable_matrices');
    return Array.isArray(raw) ? raw.filter((u) => u && typeof u.reason === 'string') : [];
  }, [outputs]);
  // The engine's marker that its purchase-price grids are re-sized deals. A
  // stored run without it predates the re-sizing (fixed-loan flex, flat rows).
  const priceBasisResized =
    getEngineField<string>(outputs, 'sensitivity', 'price_basis') === 'resized';

  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const selected = useMemo(
    () => matrices.find((m) => m.key === selectedKey) ?? matrices[0] ?? null,
    [matrices, selectedKey],
  );

  if (matrices.length === 0 || !selected) {
    // D1 / D4 — a failed read and a failed engine are not "not computed":
    // each gets its own card (Retry; the engine and reason) before the
    // genuine not-run state below.
    const readFailed = outputsError != null && outputs == null;
    // Only the sensitivity engine's failure is this tab's to report; the
    // page-level banner carries the rest (and skips this one here).
    const ownedFailures = engineFailures(outputs, { only: TAB_OWNED_ENGINES.scenarios });
    return (
      <div className="space-y-4">
        <ScenarioIntroCard />
        {readFailed ? (
          <EngineOutputsError error={outputsError} onRetry={() => refreshEngineOutputs(dealId)} what="the sensitivity grids" />
        ) : ownedFailures.length > 0 ? (
          <EngineFailuresBanner outputs={outputs} dealId={dealId} engines={TAB_OWNED_ENGINES.scenarios} />
        ) : (
        <Card className="p-8 text-center">
          <div className="w-12 h-12 mx-auto rounded-lg bg-brand-50 flex items-center justify-center mb-3">
            <Grid3x3 size={20} className="text-brand-500" />
          </div>
          <h3 className="text-[14px] font-semibold text-ink-900 mb-1">Scenario analysis not computed</h3>
          <p className="text-[12.5px] text-ink-500 max-w-md mx-auto leading-relaxed">
            Run the underwriting engines on this deal and the sensitivity grids populate here —
            Levered IRR and Equity Multiple flexed across exit cap, RevPAR growth, and entry basis.
          </p>
        </Card>
        )}
      </div>
    );
  }

  // Index cells by (row,col) for O(1) lookup + compute the value range for heat.
  const values = selected.cells.map((c) => c.value);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const onPriceAxis =
    selected.row_variable === 'purchase_price' || selected.col_variable === 'purchase_price';
  const onLoanAxis =
    selected.row_variable === 'loan_amount' || selected.col_variable === 'loan_amount';
  // A price or loan grid from a run saved before the engine published its
  // marker is not drawn at all: the re-run note stands in its place.
  const staleGridNote = priceBasisResized
    ? null
    : onPriceAxis
      ? STALE_PRICE_GRID_NOTE
      : onLoanAxis
        ? STALE_LOAN_GRID_NOTE
        : null;
  const cellAt = (r: number, c: number) =>
    selected.cells.find((x) => x.row_value === r && x.col_value === c) ?? null;

  return (
    <div className="space-y-4">
      <ScenarioIntroCard />
      <Card className="p-5">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-1">
          <div>
            <span className="block text-[11px] font-bold uppercase tracking-[0.06em] text-ink-500">
              Sensitivity analysis — two-variable stress testing
            </span>
            <p className="text-[12px] text-ink-500 mt-1">
              How sensitive is this deal to its key underwriting assumptions? Pick a pairing;
              the Base Case cell is outlined.
            </p>
          </div>
          {/* Sensitivity selector */}
          <div className="relative">
            <select
              value={selected.key}
              onChange={(e) => setSelectedKey(e.target.value)}
              className="appearance-none pl-3 pr-9 py-2 text-[12.5px] font-medium rounded-md border border-border bg-white text-ink-900 focus:outline-none focus:ring-2 focus:ring-brand-100 focus:border-brand-500 cursor-pointer"
              aria-label="Select sensitivity"
            >
              {matrices.map((m) => (
                <option key={m.key} value={m.key}>
                  {m.label}
                </option>
              ))}
            </select>
            <ChevronDown
              size={15}
              className="absolute right-2.5 top-1/2 -translate-y-1/2 text-ink-400 pointer-events-none"
            />
          </div>
        </div>

        {staleGridNote ? (
          <p
            role="status"
            data-testid="price-grid-stale-note"
            className="text-[12px] text-warn-700 mt-4 leading-relaxed"
          >
            {staleGridNote}
          </p>
        ) : (
          <>
          {/* Axis legend */}
          <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-[11px] text-ink-500 mt-3 mb-4">
            <span>
              Rows: <span className="font-medium text-ink-700">{VAR_LABEL[selected.row_variable] ?? selected.row_variable}</span>
            </span>
            <span>
              Columns: <span className="font-medium text-ink-700">{VAR_LABEL[selected.col_variable] ?? selected.col_variable}</span>
            </span>
            <span>
              Cell: <span className="font-medium text-ink-700">{selected.label.split('—')[0].trim()}</span>
            </span>
            <span className="inline-flex items-center gap-1.5 ml-auto">
              <span className="inline-block w-3 h-3 rounded-sm" style={{ background: 'hsl(0 62% 86%)' }} /> worse
              <span className="inline-block w-3 h-3 rounded-sm" style={{ background: 'hsl(60 62% 86%)' }} />
              <span className="inline-block w-3 h-3 rounded-sm" style={{ background: 'hsl(120 62% 86%)' }} /> better
            </span>
          </div>

          {/* The grid — 1 corner + N columns; fits without horizontal scroll. */}
          <div className="w-full">
            <table className="w-full border-separate border-spacing-1 text-center">
              <thead>
                <tr>
                  <th className="w-[15%]">
                    <span className="block text-[9.5px] uppercase tracking-wide text-ink-400 font-medium text-right pr-1">
                      {VAR_LABEL[selected.row_variable] ?? selected.row_variable}
                      {'  ↓'}
                    </span>
                  </th>
                  {selected.cols.map((c) => (
                    <th
                      key={c}
                      className="text-[11px] font-semibold text-ink-700 tabular-nums pb-0.5"
                    >
                      {fmtAxis(selected.col_variable, c)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {selected.rows.map((r) => (
                  <tr key={r}>
                    <th className="text-[11px] font-semibold text-ink-700 tabular-nums text-right pr-1">
                      {fmtAxis(selected.row_variable, r)}
                    </th>
                    {selected.cols.map((c) => {
                      const cell = cellAt(r, c);
                      if (!cell) return <td key={c} />;
                      return (
                        <td
                          key={c}
                          className={cn(
                            'rounded-md py-2 text-[12px] font-semibold text-ink-900 tabular-nums transition-shadow',
                            cell.is_base && 'ring-2 ring-ink-900 ring-offset-1',
                          )}
                          style={{ background: heatBg(cell.value, min, max) }}
                          title={cell.is_base ? 'Base case' : undefined}
                        >
                          {fmtMetric(selected.metric, cell.value)}
                          {cell.is_base && (
                            <span className="block text-[8.5px] font-medium uppercase tracking-wide text-ink-500 leading-none mt-0.5">
                              base
                            </span>
                          )}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <p className="text-[11px] text-ink-400 mt-3 leading-relaxed">
            Each cell re-runs the full underwriting model — operating, financing, exit and equity —
            holding every other Base assumption constant. Nothing here changes the canonical underwriting.
            {onPriceAxis && priceBasisResized && (
              <span data-testid="price-grid-resized-note"> {RESIZED_PRICE_GRID_NOTE}</span>
            )}
          </p>
          </>
        )}
        {unavailable.length > 0 && (
          <div data-testid="sensitivity-unavailable" className="mt-3 pt-3 border-t border-border">
            <span className="block text-[11px] font-bold uppercase tracking-[0.06em] text-ink-500 mb-1">
              Not shown
            </span>
            <ul className="space-y-1">
              {unavailable.map((u) => (
                <li key={u.key} className="text-[11.5px] text-ink-500 leading-relaxed">
                  <span className="font-medium text-ink-700">{u.label}:</span> {u.reason}
                </li>
              ))}
            </ul>
          </div>
        )}
      </Card>
    </div>
  );
}

/**
 * Canonical intro card (Scenarios Tab.dc.html) — the tab's title + one-line
 * framing. The Base-is-canonical rule lives in the copy: comparisons never
 * change the Base Case.
 */
function ScenarioIntroCard() {
  return (
    <Card className="px-4 py-3">
      <div className="flex flex-col gap-1">
        <span className="text-[13.5px] font-bold text-ink-900">Scenario Analysis</span>
        <span className="text-[12.5px] text-ink-600 leading-relaxed max-w-[960px]">
          Stress-test the deal across key assumptions or compare named underwriting
          scenarios — without changing the Base Case.
        </span>
      </div>
    </Card>
  );
}
