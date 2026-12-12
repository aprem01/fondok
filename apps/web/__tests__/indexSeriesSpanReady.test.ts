/**
 * QA round 6 review pass 2 (F10) — `indexSeriesSpanReady` is the ONE gate the
 * Market tab (Index Summary link, sub-tab caption) and the Index Analysis
 * subtitle pass before printing the index series span.
 *
 * Review pass 4 (F31): the gate reads the three SETTLED flags only. A hook's
 * `loading` is a same-deal refresh (a re-run), and the span the settled inputs
 * already gave must stay on the page through it; `settled` goes false on a
 * first load and on a deal-id switch, which is when the span hides.
 */
import { describe, it, expect } from 'vitest';
import { indexSeriesSpanReady, type IndexSeriesGateFlags } from '@/components/project/pl/indexAnalysisModel';

const READY: IndexSeriesGateFlags = { marketSettled: true, outputsSettled: true, baselineSettled: true };

describe('indexSeriesSpanReady', () => {
  it('is true when all three sources have settled', () => {
    expect(indexSeriesSpanReady(READY)).toBe(true);
  });
  it.each([
    ['market fetch pending', { marketSettled: false }],
    ['engine outputs not settled (first load / id switch)', { outputsSettled: false }],
    ['historical baseline not settled (first load / id switch)', { baselineSettled: false }],
  ])('is false while %s', (_label, patch) => {
    expect(indexSeriesSpanReady({ ...READY, ...patch })).toBe(false);
  });
  it('F31: reads no loading flag — a same-deal refresh keeps the span', () => {
    // The flag type carries only the three settled booleans; extra `loading`
    // fields a caller might still pass are not read.
    const refreshing = { ...READY, outputsLoading: true, baselineLoading: true } as IndexSeriesGateFlags;
    expect(indexSeriesSpanReady(refreshing)).toBe(true);
    expect(Object.keys(READY).sort()).toEqual(['baselineSettled', 'marketSettled', 'outputsSettled']);
  });
});
