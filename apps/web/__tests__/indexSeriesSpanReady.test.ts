/**
 * QA round 6 review pass 2 (F10) — `indexSeriesSpanReady` is the ONE gate the
 * Market tab (Index Summary link, sub-tab caption) and the Index Analysis
 * subtitle pass before printing the index series span.
 */
import { describe, it, expect } from 'vitest';
import { indexSeriesSpanReady } from '@/components/project/pl/indexAnalysisModel';

const READY = { marketSettled: true, outputsSettled: true, outputsLoading: false, baselineSettled: true, baselineLoading: false };

describe('indexSeriesSpanReady', () => {
  it('is true only when all three sources have settled and neither hook is mid-refresh', () => {
    expect(indexSeriesSpanReady(READY)).toBe(true);
  });
  it.each([
    ['market fetch pending', { marketSettled: false }],
    ['engine outputs not settled', { outputsSettled: false }],
    ['engine outputs re-fetching (a re-run)', { outputsLoading: true }],
    ['historical baseline not settled', { baselineSettled: false }],
    ['historical baseline loading', { baselineLoading: true }],
  ])('is false while %s', (_label, patch) => {
    expect(indexSeriesSpanReady({ ...READY, ...patch })).toBe(false);
  });
});
