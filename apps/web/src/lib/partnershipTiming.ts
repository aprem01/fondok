/**
 * FON-66 — the one sentence that sits wherever the deal IRR and the partner
 * IRRs show together, driven by the partnership engine's ``period`` field.
 *
 * The deal IRR is the monthly XIRR on the levered monthly flows (Returns
 * engine), on the nominal month grid (t = m / 12). The waterfall runs on
 * those same monthly flows and on that same grid whenever the Returns engine
 * published them (``period: 'monthly'``), so a partner IRR differs from the
 * deal IRR by the waterfall alone, never by timing — an LP can reconcile the
 * two. When the worker fell back to the annual waterfall (``period:
 * 'annual'`` — no monthly series) the partner IRRs are solved on year-end
 * flows and can differ from the deal IRR by timing alone. A run that predates
 * the field carries no ``period`` and gets no sentence — never a guessed one.
 */

export type WaterfallPeriod = 'annual' | 'monthly';

export const PARTNERSHIP_IRR_TIMING_MONTHLY =
  'Partner IRRs are solved on the same monthly cash flows and the same month grid as the deal IRR; they differ from it by the waterfall alone, not by timing.';

export const PARTNERSHIP_IRR_TIMING_ANNUAL =
  'Partner IRRs are computed on year-end cash flows; the deal IRR uses monthly flows, so they can differ by timing.';

/** The footnote for a run's waterfall period; null when the run does not say. */
export function partnershipIrrTimingNote(period: string | undefined | null): string | null {
  if (period === 'monthly') return PARTNERSHIP_IRR_TIMING_MONTHLY;
  if (period === 'annual') return PARTNERSHIP_IRR_TIMING_ANNUAL;
  return null;
}
