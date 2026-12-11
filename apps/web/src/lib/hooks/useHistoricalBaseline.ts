'use client';

import { useEffect, useState } from 'react';
import { api, isWorkerConnected } from '@/lib/api';
import type { HistoricalBaselineResponse } from '@/lib/api';

/**
 * Fetch the 3-5 year historical baseline for one deal — Wave 2 P2.6.
 *
 * Returns ``null`` on:
 *   * Numeric deal ids (mock-data only — the worker only knows UUIDs).
 *   * Worker not connected (env-flagged off, or no NEXT_PUBLIC_WORKER_URL).
 *   * Any fetch error (logged to console — the panel is non-blocking).
 *
 * The HistoricalBaselinePanel component already hides itself when
 * ``coverage_pct === 0`` so we don't need to filter at the hook level.
 *
 * QA round 6 review (F7) — ``settled`` is true once the hook has an answer
 * for THIS deal id: the fetch resolved (baseline or null), or there was
 * nothing to fetch (no id, worker not connected, a numeric mock id). It starts
 * false and resets when the id changes, so a consumer gating a derived value
 * on "the baseline inputs are known" (the Market tab's index series span)
 * never reads a null baseline as "no documents" during the first render or
 * while the request is in flight — `loading` alone starts false and cannot
 * tell those two states apart.
 */
export function useHistoricalBaseline(
  dealId: string | null | undefined,
): {
  baseline: HistoricalBaselineResponse | null;
  loading: boolean;
  settled: boolean;
} {
  const [baseline, setBaseline] = useState<HistoricalBaselineResponse | null>(
    null,
  );
  const [loading, setLoading] = useState(false);
  const [settled, setSettled] = useState(false);

  useEffect(() => {
    setSettled(false);
    if (!dealId) {
      setBaseline(null);
      setSettled(true);
      return;
    }
    if (!isWorkerConnected()) {
      setBaseline(null);
      setSettled(true);
      return;
    }
    // Numeric ids are mock projects — skip the worker call.
    if (/^\d+$/.test(dealId)) {
      setBaseline(null);
      setSettled(true);
      return;
    }
    const ctrl = new AbortController();
    setLoading(true);
    api.validation
      .historicalBaseline(dealId, ctrl.signal)
      .then((b: HistoricalBaselineResponse) => {
        setBaseline(b);
      })
      .catch((err: unknown) => {
        if ((err as { name?: string })?.name === 'AbortError') return;
        // Non-blocking — the panel hides on null. Log so a real
        // worker fault still surfaces in the console.
        console.warn('useHistoricalBaseline:', err);
        setBaseline(null);
      })
      .finally(() => {
        setLoading(false);
        // An aborted request (id changed / unmounted) settles nothing: the
        // effect run for the new id owns `settled` from here.
        if (!ctrl.signal.aborted) setSettled(true);
      });
    return () => ctrl.abort();
  }, [dealId]);

  return { baseline, loading, settled };
}
