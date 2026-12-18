/**
 * What a stored sensitivity grid may be shown as: drawn, replaced by a re-run
 * note, or replaced by the engine's stated reason. One rule, shared by every
 * surface that draws a sensitivity grid (Scenario Analysis, Returns).
 *
 *  - The engine publishes `sensitivity.price_basis: "resized"` on every run
 *    since purchase-price flexes re-size the loan and equity. A stored run
 *    WITHOUT that key predates it: its purchase-price grids are flat, and its
 *    loan grids may have been computed against a dated equity draw schedule
 *    the loan did not re-size. Neither is drawn; the re-run note stands in.
 *  - A grid the engine was asked for and did not compute is listed in
 *    `sensitivity.unavailable_matrices` with its reason. The reason is shown;
 *    no cell is.
 */
import { getEngineField } from '@/lib/hooks/useEngineOutputs';

type Outputs = Parameters<typeof getEngineField>[0];

/** A grid the engine was asked for and did not compute, with the reason. */
export interface SensUnavailable {
  key: string;
  label: string;
  reason: string;
}

/** Shown IN PLACE OF a purchase-price grid stored by a run that predates
 *  re-sizing: its flat cells are never drawn. */
export const STALE_PRICE_GRID_NOTE =
  'This grid was saved before price changes re-sized the loan and equity. Re-run the model to refresh it.';
/** Shown in place of a loan grid stored by a run that predates the marker. */
export const STALE_LOAN_GRID_NOTE =
  'This grid was saved by an earlier version of the model. Re-run the model to refresh it.';
/** Shown over a purchase-price grid the engine computed on the re-sized basis. */
export const RESIZED_PRICE_GRID_NOTE =
  'Each purchase price is a re-sized deal: closing costs, the loan (by this deal’s own sizing rule) and the equity move with the price; NOI, renovation and the sale value do not.';

/** True when the stored run carries the engine's re-sizing marker. */
export function priceBasisResized(outputs: Outputs): boolean {
  return getEngineField<string>(outputs, 'sensitivity', 'price_basis') === 'resized';
}

/** The grids the engine did not compute, each with its reason. */
export function unavailableGrids(outputs: Outputs): SensUnavailable[] {
  const raw = getEngineField<SensUnavailable[]>(outputs, 'sensitivity', 'unavailable_matrices');
  return Array.isArray(raw) ? raw.filter((u) => u && typeof u.reason === 'string') : [];
}

/** The stated reason grid `key` was not computed, or null when it was. */
export function unavailableReason(outputs: Outputs, key: string): string | null {
  return unavailableGrids(outputs).find((u) => u.key === key)?.reason ?? null;
}

/**
 * The note that replaces a stored grid's cells, or null when the grid may be
 * drawn. Only price and loan grids from a run without the marker are replaced.
 */
export function staleGridNote(
  grid: { row_variable: string; col_variable: string },
  resized: boolean,
): string | null {
  if (resized) return null;
  const on = (v: string) => grid.row_variable === v || grid.col_variable === v;
  if (on('purchase_price')) return STALE_PRICE_GRID_NOTE;
  if (on('loan_amount')) return STALE_LOAN_GRID_NOTE;
  return null;
}
